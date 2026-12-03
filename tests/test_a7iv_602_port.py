#!/usr/bin/env python3
"""Offline Unicorn AArch64 + ARM Thumb-2 test suite for ILCE-7M4 6.02 (a7iv_602).

Covers:
  1. Manifest SHA-256, < 65,520 B size bound, clang 18.1.6 marker, reloc_guard, <= 16 B guard cap,
     4K & 5.7K cross-pack disjointness, og_57k mutual exclusion, clean-room audit, and SKIP_GEN=1
     reproducible rebuilds with stub libsencore.so.
  2. Unicorn AArch64 execution of all 25 compiled libJit_a7iv_*.so helpers (check/dump/cineprobe,
     L13/L14, L5/L6, L16/L17, L19/L20, V19/V20, S16/S17, N16/N17, K5/K6, K16/K17, K19/K20, Q19/Q20):
     apply, idempotence, putback, guard/busy-key refusal, mid-write DMA rollback, and end-to-end
     stock -> Q19 -> check (active) -> Q20 -> check (stock).
  3. Unicorn Thumb-2 and AArch64 functional emulation of patched cpapp-b.bin + libmpr.so paths
     (outsz constructor, VDF fill mode, CamNrv/CAMNRS NR off, CompareResolution, AVC/HEVC levels,
     MP4 track dimensions, playback validator, NrtMetaWrapper::Init gyro-preserving aspect clear,
     and 5.7K stsd + HEVC elst=0).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

try:
    import unicorn as uc
    from unicorn import arm64_const as c64
    from unicorn import arm_const as c32
    HAS_UNICORN = True
except ImportError:  # pragma: no cover
    uc = None  # type: ignore[assignment]
    c64 = None  # type: ignore[assignment]
    c32 = None  # type: ignore[assignment]
    HAS_UNICORN = False


def _has_zig() -> bool:
    if shutil.which("zig"):
        return True
    try:
        import ziglang  # noqa: F401
        return True
    except ImportError:
        return False


TESTS_DIR = Path(__file__).resolve().parent
STUDIO_ROOT = TESTS_DIR.parent
WORKSPACE_ROOT = STUDIO_ROOT.parent

sys.path.insert(0, str(STUDIO_ROOT / "src" / "common"))
sys.path.insert(0, str(STUDIO_ROOT / "scripts"))
sys.path.insert(0, str(STUDIO_ROOT / "cli"))
import reloc_guard  # noqa: E402
import studio_cli  # noqa: E402
import verify_clean_room  # noqa: E402

LOAD_BASE = 0x108000
STUB_C = """
__asm__(
".globl _Z8dmm_freej\\n.type _Z8dmm_freej,%function\\n_Z8dmm_freej: ret\\n"
".globl _end\\n_end = 0\\n"
".globl _edata\\n_edata = 0\\n"
".globl _Z9dmm_allocjPj\\n.type _Z9dmm_allocjPj,%function\\n_Z9dmm_allocjPj: ret\\n"
".globl __bss_start\\n__bss_start = 0\\n"
".globl sen_dma_transfer\\n.type sen_dma_transfer,%function\\nsen_dma_transfer: ret\\n"
);
""".lstrip()


def _xreg(idx: int) -> int:
    return getattr(c64, f"UC_ARM64_REG_X{idx}")


def _sha256(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def _parse_words_h(path: Path) -> tuple[list[tuple[int, bytes, bytes]], list[tuple[int, bytes]]]:
    txt = path.read_text(encoding="utf8")
    words, guards = [], []
    mode = None
    for line in txt.splitlines():
        if "ram_words[]" in line:
            mode = "w"
        elif "ram_guards[]" in line:
            mode = "g"
        elif "};" in line:
            mode = None
        elif mode == "w":
            nums = re.findall(r"0x[0-9a-fA-F]+", line)
            if nums:
                bs = bytes(int(x, 16) for x in nums[1:])
                words.append((int(nums[0], 16), bs[:4], bs[4:]))
        elif mode == "g":
            m = re.match(r"\s*\{\s*(0x[0-9a-fA-F]+)\s*,\s*(\d+)\s*,\s*\{([^}]+)\}", line)
            if m:
                ln = int(m.group(2))
                bs = bytes(int(x.strip(), 16) for x in m.group(3).split(","))[:ln]
                guards.append((int(m.group(1), 16), bs))
    return words, guards


def _run_aarch64_helper(
    so_path: Path,
    cp_ram: dict[int, bytearray],
    av_cam: bytearray | None = None,
    libmpr: bytearray | None = None,
    fw_dir: Path | None = None,
    fail_on_dma_write: int | None = None,
    appfw_blob: bytes | None = None,
) -> tuple[str, int, int]:
    """Load an AArch64 libJit_*.so into Unicorn and run its constructor cleanly."""
    elf = so_path.read_bytes()
    assert elf[:4] == b"\x7fELF" and elf[4] == 2 and elf[18] == 183
    phoff, = struct.unpack_from("<Q", elf, 32)
    phentsz, phnum = struct.unpack_from("<HH", elf, 54)
    phs = [struct.unpack_from("<IIQQQQQQ", elf, phoff + i * phentsz) for i in range(phnum)]
    loads = [p for p in phs if p[0] == 1]
    dyn = next(p for p in phs if p[0] == 2)
    va2off = lambda va: next(va - p[3] + p[2] for p in loads if p[3] <= va < p[3] + p[6])

    SOB = 0x10000000
    STUB = 0x20000000
    STACK = 0x30000000
    BUF = 0x40000000
    PHYS = 0x410000000
    STOP = 0x20001000
    MPR_VA = 0x7000000000
    SEN_VA = 0x7010000000
    JIT_VA = 0x7020000000
    APP_VA = 0x7030000000
    AV_PHYS = 0x401000000

    mu = uc.Uc(uc.UC_ARCH_ARM64, uc.UC_MODE_ARM)
    cpacr = mu.reg_read(c64.UC_ARM64_REG_CPACR_EL1)
    mu.reg_write(c64.UC_ARM64_REG_CPACR_EL1, cpacr | (3 << 20))
    max_end = max(p[3] + p[6] for p in loads)
    mu.mem_map(SOB, ((max_end + 0xFFF) & ~0xFFF) + 0x10000)
    mu.mem_map(STUB, 0x10000)
    mu.mem_map(STACK, 0x100000)
    mu.mem_map(BUF, 0x20000)
    for _, _, p_off, p_va, _, p_fsz, _, _ in loads:
        if p_fsz:
            mu.mem_write(SOB + p_va, elf[p_off : p_off + p_fsz])

    if libmpr is not None:
        mpr_sz = ((len(libmpr) + 0xFFF) & ~0xFFF) + 0x10000
        mu.mem_map(MPR_VA, mpr_sz)
        mu.mem_write(MPR_VA, bytes(libmpr))
    if appfw_blob is not None:
        app_sz = ((len(appfw_blob) + 0xFFF) & ~0xFFF) + 0x10000
        mu.mem_map(APP_VA, app_sz)
        mu.mem_write(APP_VA, appfw_blob[: min(len(appfw_blob), 0x100000)])

    tags: dict[int, int] = {}
    for o in range(dyn[2], dyn[2] + dyn[5], 16):
        t, v = struct.unpack_from("<qQ", elf, o)
        if t == 0:
            break
        if t != 1:
            tags[t] = v

    cstr = lambda o: elf[o : elf.index(b"\0", o)].decode("ascii", "replace")
    sym_name = lambda i: cstr(va2off(tags[5]) + struct.unpack_from("<I", elf, va2off(tags[6]) + 24 * i)[0])
    stubs = {"_Z9dmm_allocjPj": STUB, "_Z8dmm_freej": STUB + 16, "sen_dma_transfer": STUB + 32}
    for addr in stubs.values():
        mu.mem_write(addr, struct.pack("<I", 0xD65F03C0))

    for t, s in ((7, 8), (23, 2)):
        if t in tags:
            for o in range(va2off(tags[t]), va2off(tags[t]) + tags[s], 24):
                where, info, add = struct.unpack_from("<QQq", elf, o)
                val = SOB + add if (info & 0xFFFFFFFF) == 1027 else stubs[sym_name(info >> 32)]
                mu.mem_write(SOB + where, struct.pack("<Q", val))

    ctor = struct.unpack("<Q", mu.mem_read(SOB + tags[25], 8))[0]

    maps_lines = []
    if libmpr is not None:
        maps_lines.append(f"{MPR_VA:012x}-{MPR_VA + len(libmpr):012x} r-xp 00000000 00:00 0 /usr/lib/libmpr.so\n")
    if appfw_blob is not None:
        maps_lines.append(f"{APP_VA:012x}-{APP_VA + len(appfw_blob):012x} r-xp 00000000 00:00 0 /usr/lib/appFw.so\n")
    maps_lines.append(f"{SEN_VA:012x}-{SEN_VA + 0x10000:012x} r-xp 00000000 00:00 0 /usr/lib/libsencore.so\n")
    maps_lines.append(f"{JIT_VA:012x}-{JIT_VA + 0x10000:012x} r-xp 00000000 00:00 0 /usr/lib/libJiritsu.so\n")

    ro_files: dict[str, bytes] = {
        "/proc/cmdline": b"console=ttyAMA0 mem=976M@0x401000000\n",
        "/proc/self/maps": "".join(maps_lines).encode(),
        "/proc/version": b"Linux 5.10\n",
        "/proc/iomem": b"",
        "/proc/mounts": b"",
        "/proc/modules": b"",
        "/proc/meminfo": b"",
        "/proc/self/status": b"",
    }
    if fw_dir is not None:
        for nm in ("libmpr.so", "libsencore.so", "libJiritsu.so"):
            p = fw_dir / nm
            if p.is_file():
                ro_files[f"/usr/lib/{nm}"] = p.read_bytes()
        if appfw_blob is not None:
            ro_files["/usr/lib/appFw.so"] = appfw_blob

    state: dict = {
        "out": bytearray(),
        "files": {},
        "next_fd": 10,
        "reads": 0,
        "writes": 0,
        "next_va": 0x50000000,
        "mmaps": [],
    }

    def read_cp(addr: int, n: int) -> bytes:
        res = bytearray()
        for off in range(n):
            a = addr + off
            pg = cp_ram.get(a & ~0xFFF)
            res.append(pg[a & 0xFFF] if pg is not None else 0)
        return bytes(res)

    def write_cp(addr: int, data: bytes) -> None:
        for off, b in enumerate(data):
            a = addr + off
            pg = cp_ram.setdefault(a & ~0xFFF, bytearray(0x1000))
            pg[a & 0xFFF] = b

    def cstr_mem(va: int) -> str:
        out = bytearray()
        while (ch := mu.mem_read(va + len(out), 1)[0]) != 0:
            out.append(ch)
        return out.decode("utf8", "replace")

    def hook_code(uc_inst, addr, _sz, _ud):
        if addr == stubs["_Z9dmm_allocjPj"]:
            uc_inst.mem_write(uc_inst.reg_read(_xreg(1)), struct.pack("<I", 1))
            uc_inst.reg_write(_xreg(0), PHYS)
        elif addr == stubs["_Z8dmm_freej"]:
            uc_inst.reg_write(_xreg(0), 0)
        elif addr == stubs["sen_dma_transfer"]:
            d, src, dst, sz = (uc_inst.reg_read(_xreg(i)) for i in range(4))
            if d == 0:
                state["reads"] += 1
                uc_inst.mem_write(BUF + (dst - PHYS), read_cp(src, sz))
                uc_inst.reg_write(_xreg(0), 0)
            else:
                state["writes"] += 1
                if fail_on_dma_write is not None and state["writes"] == fail_on_dma_write:
                    uc_inst.reg_write(_xreg(0), 0xE1)
                else:
                    write_cp(dst, bytes(uc_inst.mem_read(BUF + (src - PHYS), sz)))
                    uc_inst.reg_write(_xreg(0), 0)

    def hook_intr(uc_inst, intno, _ud):
        assert intno == 2
        nr = uc_inst.reg_read(_xreg(8))
        a = [uc_inst.reg_read(_xreg(i)) for i in range(6)]
        ret = 0
        if nr == 56:  # openat
            p = cstr_mem(a[1])
            fd = state["next_fd"]
            state["next_fd"] += 1
            if p.endswith("readcheck_result.txt"):
                state["files"][fd] = ["RESULT", p]
                ret = fd
            elif p == "/dev/mem":
                state["files"][fd] = ["DEVMEM", p]
                ret = fd
            elif p == "/proc/self/mem":
                state["files"][fd] = ["PROCMEM", p]
                ret = fd
            elif p in ro_files:
                state["files"][fd] = ["RO", ro_files[p], 0]
                ret = fd
            else:
                ret = (-2) & 0xFFFFFFFFFFFFFFFF
        elif nr == 57:  # close
            state["files"].pop(a[0], None)
        elif nr == 61:  # getdents64
            ret = 0
        elif nr == 63:  # read
            f = state["files"][a[0]]
            if f[0] == "RO":
                pos = f[2]
                chunk = f[1][pos : pos + a[2]]
                if chunk:
                    uc_inst.mem_write(a[1], chunk)
                f[2] += len(chunk)
                ret = len(chunk)
            else:
                ret = 0
        elif nr == 64:  # write
            assert state["files"][a[0]][0] == "RESULT"
            state["out"] += uc_inst.mem_read(a[1], a[2])
            ret = a[2]
        elif nr == 67:  # pread64
            f = state["files"][a[0]]
            if f[0] == "PROCMEM":
                va, ln = a[3], a[2]
                if MPR_VA <= va and libmpr is not None and va + ln <= MPR_VA + len(libmpr):
                    uc_inst.mem_write(a[1], bytes(libmpr[va - MPR_VA : va - MPR_VA + ln]))
                    ret = ln
                else:
                    uc_inst.mem_write(a[1], bytes(uc_inst.mem_read(va, ln)))
                    ret = ln
            elif f[0] == "DEVMEM":
                phys, ln = a[3], a[2]
                assert av_cam is not None and AV_PHYS <= phys
                off = phys - AV_PHYS
                hit = next(((mva, mln, mav) for mva, mln, mav in state["mmaps"] if mav <= off and off + ln <= mav + mln), None)
                if hit is not None:
                    mva, _mln, mav = hit
                    uc_inst.mem_write(a[1], bytes(uc_inst.mem_read(mva + (off - mav), ln)))
                else:
                    uc_inst.mem_write(a[1], bytes(av_cam[off : off + ln]))
                ret = ln
            else:
                ret = (-9) & 0xFFFFFFFFFFFFFFFF
        elif nr == 68:  # pwrite64
            f = state["files"][a[0]]
            assert f[0] == "PROCMEM" and libmpr is not None
            va, ln = a[3], a[2]
            data = bytes(uc_inst.mem_read(a[1], ln))
            uc_inst.mem_write(va, data)
            assert MPR_VA <= va and va + ln <= MPR_VA + len(libmpr)
            libmpr[va - MPR_VA : va - MPR_VA + ln] = data
            ret = ln
        elif nr == 113:  # clock_gettime
            uc_inst.mem_write(a[1], b"\x00" * 16)
            ret = 0
        elif nr == 175:  # geteuid
            ret = 0
        elif nr == 222:  # mmap
            va_req, ln, _prot, flags, fd, off = a
            if (flags & 0x20) and fd == 0xFFFFFFFFFFFFFFFF:
                va = state["next_va"]
                aligned = (va + 0x1FFFFF) & ~0x1FFFFF
                map_ln = ((ln + 0xFFF) & ~0xFFF)
                uc_inst.mem_map(aligned, map_ln)
                state["next_va"] = aligned + map_ln + 0x200000
                ret = aligned
            else:
                f = state["files"][fd]
                assert f[0] == "DEVMEM"
                if off == PHYS:
                    ret = BUF
                else:
                    assert av_cam is not None and AV_PHYS <= off
                    av_off = off - AV_PHYS
                    va = state["next_va"]
                    map_ln = ((ln + 0xFFF) & ~0xFFF)
                    uc_inst.mem_map(va, map_ln)
                    uc_inst.mem_write(va, bytes(av_cam[av_off : av_off + ln]))
                    state["next_va"] += map_ln + 0x10000
                    state["mmaps"].append((va, ln, av_off))
                    ret = va
        elif nr == 215:  # munmap
            va_u, _ln_u = a[0], a[1]
            kept_maps = []
            for mva, mln, av_off in state["mmaps"]:
                if mva == va_u:
                    if av_cam is not None:
                        av_cam[av_off : av_off + mln] = bytes(uc_inst.mem_read(mva, mln))
                else:
                    kept_maps.append((mva, mln, av_off))
            state["mmaps"] = kept_maps
            ret = 0
        else:
            raise AssertionError(f"Unexpected syscall {nr}")
        uc_inst.reg_write(_xreg(0), ret & 0xFFFFFFFFFFFFFFFF)

    mu.hook_add(uc.UC_HOOK_CODE, hook_code, begin=STUB, end=STUB + 64)
    mu.hook_add(uc.UC_HOOK_INTR, hook_intr)
    mu.reg_write(c64.UC_ARM64_REG_SP, STACK + 0xF0000)
    mu.reg_write(c64.UC_ARM64_REG_LR, STOP)
    mu.emu_start(ctor, STOP, count=0)
    return state["out"].decode("utf8", "replace"), state["reads"], state["writes"]


def _new_cp_thumb_uc(cp_img: bytes) -> uc.Uc:
    mu = uc.Uc(uc.UC_ARCH_ARM, uc.UC_MODE_THUMB)
    mu.mem_map(0x100000, 0x2000000)
    mu.mem_write(LOAD_BASE, cp_img)
    cpacr = mu.reg_read(c32.UC_ARM_REG_C1_C0_2)
    mu.reg_write(c32.UC_ARM_REG_C1_C0_2, cpacr | (0xF << 20))
    mu.reg_write(c32.UC_ARM_REG_FPEXC, 0x40000000)
    return mu


def _seed_cp_ram(cp_img: bytes) -> dict[int, bytearray]:
    ram: dict[int, bytearray] = {}
    for off in range(0, len(cp_img), 0x1000):
        chunk = cp_img[off : off + 0x1000]
        if any(chunk):
            pg = bytearray(0x1000)
            pg[: len(chunk)] = chunk
            ram[LOAD_BASE + off] = pg
    return ram


def _run_libmpr_emu(lm: bytearray, pc: int, regs: dict[int, int], mem_init: dict[int, bytes], stop_va: int) -> uc.Uc:
    mu = uc.Uc(uc.UC_ARCH_ARM64, uc.UC_MODE_ARM)
    cpacr = mu.reg_read(c64.UC_ARM64_REG_CPACR_EL1)
    mu.reg_write(c64.UC_ARM64_REG_CPACR_EL1, cpacr | (3 << 20))
    mu.mem_map(0x0, 0x400000)
    mu.mem_write(0x0, bytes(lm[: min(len(lm), 0x400000)]))
    mu.mem_map(0x10000000, 0x100000)
    mu.mem_map(0x20000000, 0x100000)
    mu.reg_write(c64.UC_ARM64_REG_SP, 0x20080000)
    for addr, data in mem_init.items():
        mu.mem_write(addr, data)
    for r, v in regs.items():
        mu.reg_write(_xreg(r), v)
    mu.emu_start(pc, stop_va, count=500)
    return mu


class TestA7iv602(unittest.TestCase):
    FW_DIR = WORKSPACE_ROOT / "firmwares" / "a7iv" / "ghidra_targets"
    KIT_DIR = STUDIO_ROOT / "kits" / "a7iv_602"
    SRC_DIR = STUDIO_ROOT / "src" / "a7iv_602"

    def test_manifest_clean_room_reloc_and_reproducible_rebuild(self) -> None:
        man = json.loads((self.KIT_DIR / "manifest.json").read_text(encoding="utf8"))
        self.assertEqual(man["body_id"], "a7iv_602")
        self.assertEqual(man["camera"], "ILCE-7M4 (A7 IV)")
        self.assertEqual(man["firmware"], "6.02")
        self.assertEqual(man["version_txt"], "30181_18.2026041801")
        self.assertFalse(man["persistent_writes"])

        dev_sha = _sha256((self.KIT_DIR / "DeviceInfo.xml").read_bytes())
        self.assertEqual(dev_sha, man["device_info"]["sha256"])
        ext_dev = WORKSPACE_ROOT / "firmwares" / "a7iv" / "extracted" / "nflasha15_usr" / "share" / "pmbp" / "DeviceInfo.xml"
        if ext_dev.is_file():
            self.assertEqual(dev_sha, _sha256(ext_dev.read_bytes()))

        all_entries = list(man["readonly"].values()) + list(man["steps"].values())
        self.assertEqual(len(all_entries), 29)
        for e in all_entries:
            p = self.KIT_DIR / e["file"]
            raw = p.read_bytes()
            self.assertEqual(_sha256(raw), e["sha256"])
            self.assertEqual(len(raw), e["size"])
            self.assertLess(len(raw), reloc_guard.MAX_BINARY_BYTES)
            self.assertIn(b"clang version 18.1.6", raw)
            rep = reloc_guard.assert_no_abs_relocs(p, max_bytes=reloc_guard.MAX_BINARY_BYTES)
            self.assertTrue(rep["ok"], f"{e['file']}: {rep}")

        # Verify pack plans, fallback steps, and og_57k mutual exclusion
        self.assertEqual(man["packs"]["mp4_3x2"]["fallback_apply_steps"], ["L19"])
        self.assertEqual(man["packs"]["mp4_3x2"]["fallback_putback_steps"], ["L20"])
        self.assertTrue(man["packs"]["og_57k"]["standalone"])
        self.assertEqual(man["packs"]["og_57k"]["conflicts_with"], ["core_open_gate", "mp4_3x2"])
        self.assertEqual(man["fused_presets"]["safe_daily"]["apply_step"], "Q19")
        self.assertEqual(man["fused_presets"]["safe_daily"]["putback_step"], "Q20")

        plan_daily, active_daily = studio_cli.resolve_pack_plan(man, "apply", "core_open_gate,mp4_3x2,screen_3x2")
        self.assertEqual(plan_daily, ["L13", "L5", "L16", "V19", "S16"])
        self.assertEqual(active_daily, ["core_open_gate", "mp4_3x2", "screen_3x2"])
        fused = studio_cli.resolve_fused_preset(man, self.KIT_DIR, "apply", active_daily)
        self.assertEqual(fused, ("safe_daily", "Q19"))
        self.assertEqual(man["packs"]["og_57k"]["apply_steps"], ["L13", "K5", "K16", "K19"])
        self.assertEqual(man["packs"]["og_57k"]["putback_steps"], ["K20", "K17", "K6", "L14"])
        with self.assertRaises(ValueError):
            studio_cli._validate_pack_selection(
                man["packs"], ["core_open_gate", "og_57k"], raw_requested={"core_open_gate", "og_57k"}
            )
        with self.assertRaises(ValueError):
            studio_cli._validate_pack_selection(
                man["packs"], ["og_57k", "screen_3x2"], raw_requested={"og_57k", "screen_3x2"}
            )

        # Verify <= 16 B guard cap and disjointness across both stacks
        def check_cp_headers(tags: list[tuple[str, str]]) -> None:
            parsed = []
            for tag, fn in tags:
                ws, gs = _parse_words_h(self.SRC_DIR / fn)
                for ga, gb in gs:
                    self.assertLessEqual(len(gb), 16, f"{tag} guard at {ga:#x} > 16B")
                parsed.append((tag, [(w, w + 4) for w, _, _ in ws], [(ga, ga + len(gb)) for ga, gb in gs]))
            for i, (ta, wa, ga) in enumerate(parsed):
                for tb, wb, gb in parsed[i + 1 :]:
                    for a0, a1 in wa + ga:
                        for b0, b1 in wb + gb:
                            self.assertFalse(a0 < b1 and b0 < a1, f"{ta} vs {tb} overlap")

        check_cp_headers([
            ("L16", "expected_words_outsz2560_a7iv_602.h"),
            ("S16", "expected_words_lcdfill_a7iv_602.h"),
            ("N16", "expected_words_nr_off_a7iv_602.h"),
        ])
        check_cp_headers([
            ("K16", "expected_words_og57cp_a7iv_602.h"),
            ("S16", "expected_words_lcdfill_a7iv_602.h"),
            ("N16", "expected_words_nr_off_a7iv_602.h"),
        ])

        # Clean-room audit (0 violations)
        self.assertEqual(verify_clean_room.main([]), 0)

        # Deterministic SKIP_GEN=1 rebuild with stub libsencore.so
        if _has_zig():
            with tempfile.TemporaryDirectory() as td:
                tdp = Path(td)
                stub_c = tdp / "sencore_stub.c"
                stub_so = tdp / "libsencore.so"
                stub_c.write_text(STUB_C, encoding="utf8")
                subprocess.run(
                    [sys.executable, "-m", "ziglang", "cc", "-target", "aarch64-linux-gnu", "-std=gnu11",
                     "-fPIC", "-shared", "-nostdlib", "-ffreestanding", "-Wl,-soname,libsencore.so",
                     str(stub_c), "-o", str(stub_so)],
                    check=True,
                )
                out_dir = tdp / "out"
                env = dict(os.environ, SKIP_GEN="1", SKIP_EMIT_MANIFEST="1", KIT_OUT_DIR=str(out_dir),
                           SEN_SO_PATH=str(stub_so), ZIG_PY=sys.executable)
                subprocess.run(["bash", str(self.SRC_DIR / "build_a7iv_studio.sh")], env=env, check=True, stdout=subprocess.DEVNULL)
                for e in all_entries:
                    self.assertEqual(_sha256((out_dir / e["file"]).read_bytes()), e["sha256"], e["file"])

    @unittest.skipUnless(HAS_UNICORN, "unicorn not installed")
    def test_aarch64_readonly_and_apply_putback_all_steps(self) -> None:
        if not (self.FW_DIR / "cpapp-b.bin").is_file():
            self.skipTest("Offline a7iv firmware missing")
        cp_stock = (self.FW_DIR / "cpapp-b.bin").read_bytes()
        av_stock = (self.FW_DIR / "av-cam.bin").read_bytes()
        lm_stock = (self.FW_DIR / "libmpr.so").read_bytes()
        app_blob = (self.FW_DIR / "appFw.so").read_bytes()

        cp_ram = _seed_cp_ram(cp_stock)

        def write_cp_u32(addr: int, val: int) -> None:
            pg = cp_ram.setdefault(addr & ~0xFFF, bytearray(0x1000))
            struct.pack_into("<I", pg, addr & 0xFFF, val)

        # Seed outsz + og57cp runtime BSS (0x143c7b4..0x143c7c4, 0x143c9b8, 0x1faeb08..0x1faeb10)
        for addr, val in (
            (0x143C7B4, bytes.fromhex("000f7008")),
            (0x143C7B8, bytes.fromhex("3e040000")),
            (0x143C7BC, bytes.fromhex("000f7008")),
            (0x143C7C0, bytes.fromhex("d9020000")),
            (0x143C9B8, bytes.fromhex("00000000")),
            (0x1FAEB08, bytes.fromhex("46040000")),
            (0x1FAEB0C, bytes.fromhex("080bfb01")),
        ):
            pg = cp_ram.setdefault(addr & ~0xFFF, bytearray(0x1000))
            pg[addr & 0xFFF : (addr & 0xFFF) + 4] = val

        # Seed DMM globals (DMM_GLOBALS=0x01472000, G_WORKSPACE=0xabc, G_UNITS=0x610, WS_UNITS_AT=0x107e0)
        ws_va = 0x2B00000
        write_cp_u32(0x01472000 + 0xABC, ws_va)
        write_cp_u32(0x01472000 + 0x610, ws_va + 0x107E0)
        d_dmm = json.loads((STUDIO_ROOT / "designs" / "dmmwb_a7iv_602.json").read_text(encoding="utf8"))
        for entry in d_dmm["recs"] + d_dmm["parents"]:
            ra_e = int(entry["ram_address"], 16)
            for b_i, b_v in enumerate(bytes.fromhex(entry["file_bytes"])):
                ra = ra_e + b_i
                cp_ram.setdefault(ra & ~0xFFF, bytearray(0x1000))[ra & 0xFFF] = b_v

        # Seed IMAGER=0x12b9ce0 -> ctrl -> CTRL_DRVPARAM(+0x684) -> obj -> 0x8c0 & 0x880 NTSC stored records (0x15c B)
        d_og = json.loads((STUDIO_ROOT / "designs" / "ogsq_a7iv_602.json").read_text(encoding="utf8"))
        rec_offs = [int(x, 16) for x in d_og["rec_offs"]]
        modes = [0x8C0, 0x880]
        ctrl_va, obj_va, ids_va, rec_base = 0x29D0000, 0x29D1000, 0x29D2000, 0x29DF000
        write_cp_u32(0x12B9CE0, ctrl_va)
        write_cp_u32(ctrl_va + 0x684, obj_va)
        write_cp_u32(obj_va + 4, len(modes))
        write_cp_u32(obj_va + 8, ids_va)
        write_cp_u32(obj_va + 0x10, rec_base)
        for idx, mid in enumerate(modes):
            write_cp_u32(ids_va + 4 * idx, mid)
            raw_sparse = bytes.fromhex(d_og["stored_records"][f"0x{mid:x}"]["ntsc"][0])
            rec_buf = bytearray(0x15C)
            for k_i, off_b in enumerate(rec_offs):
                rec_buf[off_b] = raw_sparse[k_i]
            for b_i, b_v in enumerate(rec_buf):
                ra = rec_base + idx * 0x15C + b_i
                cp_ram.setdefault(ra & ~0xFFF, bytearray(0x1000))[ra & 0xFFF] = b_v

        av = bytearray(av_stock)
        lm = bytearray(lm_stock)

        # 1. check / dump / cineprobe on stock state
        out_chk, _, w_chk = _run_aarch64_helper(self.KIT_DIR / "libJit_a7iv_check.so", cp_ram, av, lm, self.FW_DIR, appfw_blob=app_blob)
        self.assertEqual(w_chk, 0)
        self.assertIn("VERDICT READY (stock preflight)", out_chk)
        self.assertIn("places not as the 6.02 update or not read: 0", out_chk)

        out_dmp, _, w_dmp = _run_aarch64_helper(self.KIT_DIR / "libJit_a7iv_dump.so", cp_ram, av, lm, self.FW_DIR, appfw_blob=app_blob)
        self.assertEqual(w_dmp, 0)
        self.assertIn("VERDICT READY (stock preflight)", out_dmp)

        out_cpb, _, w_cpb = _run_aarch64_helper(self.KIT_DIR / "libJit_a7iv_cineprobe.so", cp_ram, av, lm, self.FW_DIR, appfw_blob=app_blob)
        self.assertEqual(w_cpb, 0)
        self.assertIn("VERDICT CINEPROBE COMPLETE (read-only)", out_cpb)

        # 2. L13/L14 DMM (27,864,320 -> 33,003,520 in grp 0x8a + key 0x57f -> 0x8fe in grp 0x89)
        snap_dmm = {k: bytearray(v) for k, v in cp_ram.items()}
        o13, _, w13 = _run_aarch64_helper(self.KIT_DIR / "libJit_a7iv_L13.so", snap_dmm)
        self.assertEqual(w13, 4, o13)
        _, _, w13_id = _run_aarch64_helper(self.KIT_DIR / "libJit_a7iv_L13.so", snap_dmm)
        self.assertEqual(w13_id, 0)
        o14, _, w14 = _run_aarch64_helper(self.KIT_DIR / "libJit_a7iv_L14.so", snap_dmm)
        self.assertEqual(w14, 4, o14)

        bad_dmm = {k: bytearray(v) for k, v in cp_ram.items()}
        units_va = ws_va + 0x107E0
        pg_u = bad_dmm.setdefault(units_va & ~0xFFF, bytearray(0x1000))
        struct.pack_into("<I", pg_u, (units_va & 0xFFF) + 0x24, 0x57F)
        struct.pack_into("<I", pg_u, (units_va & 0xFFF) + 0x14, 27864320)
        o_busy, _, w_busy = _run_aarch64_helper(self.KIT_DIR / "libJit_a7iv_L13.so", bad_dmm)
        self.assertEqual(w_busy, 0, o_busy)

        # 3. L5/L6 & K5/K6 MULTI_REC (0x8c0 + 0x880)
        for app_c, pb_c in (("L5", "L6"), ("K5", "K6")):
            snap = {k: bytearray(v) for k, v in cp_ram.items()}
            o_a, _, w_a = _run_aarch64_helper(self.KIT_DIR / f"libJit_a7iv_{app_c}.so", snap)
            self.assertGreater(w_a, 0, o_a)
            _, _, w_id = _run_aarch64_helper(self.KIT_DIR / f"libJit_a7iv_{app_c}.so", snap)
            self.assertEqual(w_id, 0, f"{app_c} not idempotent")
            o_b, _, w_b = _run_aarch64_helper(self.KIT_DIR / f"libJit_a7iv_{pb_c}.so", snap)
            self.assertGreater(w_b, 0, o_b)

        # 4. Word packs (L16/L17, S16/S17, N16/N17, K16/K17)
        for app_c, pb_c, hdr in (
            ("L16", "L17", "expected_words_outsz2560_a7iv_602.h"),
            ("S16", "S17", "expected_words_lcdfill_a7iv_602.h"),
            ("N16", "N17", "expected_words_nr_off_a7iv_602.h"),
            ("K16", "K17", "expected_words_og57cp_a7iv_602.h"),
        ):
            ws, gs = _parse_words_h(self.SRC_DIR / hdr)
            snap = {k: bytearray(v) for k, v in cp_ram.items()}
            o1, _, w1 = _run_aarch64_helper(self.KIT_DIR / f"libJit_a7iv_{app_c}.so", snap)
            self.assertGreater(w1, 0, o1)
            for w, _, ch in ws:
                self.assertEqual(bytes(snap.get(w & ~0xFFF, b"\x00" * 0x1000)[w & 0xFFF : (w & 0xFFF) + 4]), ch)
            _, _, w2 = _run_aarch64_helper(self.KIT_DIR / f"libJit_a7iv_{app_c}.so", snap)
            self.assertEqual(w2, 0)
            o3, _, w3 = _run_aarch64_helper(self.KIT_DIR / f"libJit_a7iv_{pb_c}.so", snap)
            self.assertGreater(w3, 0, o3)
            for w, st, _ in ws:
                self.assertEqual(bytes(snap.get(w & ~0xFFF, b"\x00" * 0x1000)[w & 0xFFF : (w & 0xFFF) + 4]), st)

            # Guard refusal + mid-write DMA rollback
            bad = {k: bytearray(v) for k, v in cp_ram.items()}
            ga = gs[0][0]
            bad.setdefault(ga & ~0xFFF, bytearray(0x1000))[ga & 0xFFF] ^= 0xFF
            og, _, wg = _run_aarch64_helper(self.KIT_DIR / f"libJit_a7iv_{app_c}.so", bad)
            self.assertEqual(wg, 0, f"{app_c} wrote despite bad guard: {og}")

            rb = {k: bytearray(v) for k, v in cp_ram.items()}
            _run_aarch64_helper(self.KIT_DIR / f"libJit_a7iv_{app_c}.so", rb, fail_on_dma_write=1)
            for w, st, _ in ws:
                self.assertEqual(bytes(rb.get(w & ~0xFFF, b"\x00" * 0x1000)[w & 0xFFF : (w & 0xFFF) + 4]), st)

        # 5. MP packs (L19/L20, V19/V20, K19/K20)
        for app_c, pb_c in (("L19", "L20"), ("V19", "V20"), ("K19", "K20")):
            av_m, lm_m = bytearray(av_stock), bytearray(lm_stock)
            o1, _, _ = _run_aarch64_helper(self.KIT_DIR / f"libJit_a7iv_{app_c}.so", cp_ram, av_m, lm_m)
            self.assertTrue(av_m != av_stock and lm_m != lm_stock, o1)
            o2, _, _ = _run_aarch64_helper(self.KIT_DIR / f"libJit_a7iv_{pb_c}.so", cp_ram, av_m, lm_m)
            self.assertEqual(bytes(av_m), av_stock, o2)
            self.assertEqual(bytes(lm_m), lm_stock, o2)

        # 6. Q19/Q20 Fused Safe Daily preset + post-apply/post-putback check verification
        snap_q = {k: bytearray(v) for k, v in cp_ram.items()}
        av_q, lm_q = bytearray(av_stock), bytearray(lm_stock)
        oq, _, wq = _run_aarch64_helper(self.KIT_DIR / "libJit_a7iv_Q19.so", snap_q, av_q, lm_q, self.FW_DIR)
        self.assertGreater(wq, 0, oq)
        self.assertNotEqual(bytes(av_q), av_stock)
        self.assertNotEqual(bytes(lm_q), lm_stock)

        out_act, _, _ = _run_aarch64_helper(self.KIT_DIR / "libJit_a7iv_check.so", snap_q, av_q, lm_q, self.FW_DIR, appfw_blob=app_blob)
        self.assertIn("VERDICT READY (open-gate target active)", out_act)

        op, _, wp = _run_aarch64_helper(self.KIT_DIR / "libJit_a7iv_Q20.so", snap_q, av_q, lm_q, self.FW_DIR)
        self.assertGreater(wp, 0, op)
        self.assertEqual(bytes(av_q), av_stock)
        self.assertEqual(bytes(lm_q), lm_stock)

        out_rest, _, _ = _run_aarch64_helper(self.KIT_DIR / "libJit_a7iv_check.so", snap_q, av_q, lm_q, self.FW_DIR, appfw_blob=app_blob)
        self.assertIn("VERDICT READY (stock preflight)", out_rest)

    @unittest.skipUnless(HAS_UNICORN, "unicorn not installed")
    def test_thumb2_and_aarch64_functional_paths(self) -> None:
        if not (self.FW_DIR / "cpapp-b.bin").is_file():
            self.skipTest("Offline a7iv firmware missing")
        cp_stock = (self.FW_DIR / "cpapp-b.bin").read_bytes()
        lm_stock = (self.FW_DIR / "libmpr.so").read_bytes()

        # 1. L16 outsz constructor 0x4293d0..0x42947c
        mu = _new_cp_thumb_uc(cp_stock)
        mu.mem_map(0x20000000, 0x10000)
        mu.reg_write(c32.UC_ARM_REG_SP, 0x20008000)
        mu.mem_write(0x478220, struct.pack("<H", 0x4770))  # bx lr stub
        mu.emu_start(0x4293D0 | 1, 0x42947C)
        self.assertEqual(struct.unpack("<HHI", bytes(mu.mem_read(0x143C7B4, 8))), (3840, 2160, 0x43E))
        self.assertEqual(struct.unpack("<HHI", bytes(mu.mem_read(0x143C7BC, 8))), (3840, 2160, 0x2D9))

        # 2. S16 VDF rear LCD fit mode (0x1e4ba0, table at 0x1e4bcc): 3 letterbox -> 0 fill
        cp_s = bytearray(cp_stock)
        cp_s[0x1E4BCC - LOAD_BASE : 0x1E4BCC - LOAD_BASE + 4] = bytes.fromhex("00000000")
        for img, want in ((cp_stock, 3), (bytes(cp_s), 0)):
            mu_s = _new_cp_thumb_uc(img)
            mu_s.mem_map(0x20000000, 0x10000)
            mu_s.reg_write(c32.UC_ARM_REG_R2, 1)
            mu_s.reg_write(c32.UC_ARM_REG_LR, 0x20001000)
            mu_s.emu_start(0x1E4BA0 | 1, 0x20001000)
            self.assertEqual(mu_s.reg_read(c32.UC_ARM_REG_R0), want)

        # 3. N16 nr_off temporal CamNrv (0x431738..0x431768) + spatial CAMNRS caller (0x843d4c..0x843d5a)
        mu_n = _new_cp_thumb_uc(cp_stock)
        mu_n.mem_map(0x20000000, 0x10000)
        mu_n.mem_write(0x143CA54, bytes.fromhex("00010000"))
        mu_n.reg_write(c32.UC_ARM_REG_R10, 0x20002000)
        mu_n.reg_write(c32.UC_ARM_REG_R3, 0x100)
        mu_n.reg_write(c32.UC_ARM_REG_R4, 0x104)
        mu_n.reg_write(c32.UC_ARM_REG_R0, 1)
        mu_n.reg_write(c32.UC_ARM_REG_R1, 1)
        mu_n.mem_write(0x20002100, b"\x77" * 16)
        mu_n.emu_start(0x431738 | 1, 0x431768)
        self.assertEqual(mu_n.mem_read(0x20002100, 1)[0], 0)

        mu_sp = _new_cp_thumb_uc(cp_stock)
        mu_sp.mem_map(0x20000000, 0x10000)
        mu_sp.mem_write(0x1A39188, bytes.fromhex("00010000"))
        mu_sp.reg_write(c32.UC_ARM_REG_R6, 0x1A39080)
        mu_sp.reg_write(c32.UC_ARM_REG_R5, 0x20001000)
        mu_sp.emu_start(0x843D4C | 1, 0x843D5A)
        self.assertEqual(mu_sp.reg_read(c32.UC_ARM_REG_R1), 1)
        self.assertEqual(mu_sp.reg_read(c32.UC_ARM_REG_R2), 0x1A39080)

        # 4. V19 libmpr.so AArch64 paths
        d_v19 = json.loads((STUDIO_ROOT / "designs" / "mp4_3x2_a7iv_602.json").read_text(encoding="utf8"))
        lm_v = bytearray(lm_stock)
        for p in d_v19["patches"]:
            if p["binary"] == "libmpr.so":
                off = int(p["file_off"], 16)
                lm_v[off : off + len(p["new"]) // 2] = bytes.fromhex(p["new"])

        # CompareResolution(w1=2560, w3=3840) -> 0 stock vs 1 patched
        m_cmp0 = _run_libmpr_emu(bytearray(lm_stock), 0x182F30, {1: 2560, 3: 3840, 30: 0x20001000}, {}, 0x20001000)
        self.assertEqual(m_cmp0.reg_read(_xreg(0)), 0)
        m_cmp1 = _run_libmpr_emu(lm_v, 0x182F30, {1: 2560, 3: 3840, 30: 0x20001000}, {}, 0x20001000)
        self.assertEqual(m_cmp1.reg_read(_xreg(0)), 1)

        # AVC & HEVC level branches take the high-res path at height=2560
        m_avc = _run_libmpr_emu(lm_v, 0x22274C, {0: 2560}, {}, 0x2227D4)
        self.assertEqual(m_avc.reg_read(c64.UC_ARM64_REG_PC), 0x2227D4)
        m_hevc = _run_libmpr_emu(lm_v, 0x2228A4, {1: 0x10000000}, {0x10000000: b"\x00" * 0x28 + struct.pack("<H", 2560)}, 0x222924)
        self.assertEqual(m_hevc.reg_read(c64.UC_ARM64_REG_PC), 0x222924)

        # MP4 track dimensions (w6=height, w7=width)
        m_mp4a = _run_libmpr_emu(lm_v, 0x222B84, {2: 2}, {}, 0x222B98)
        self.assertEqual((m_mp4a.reg_read(_xreg(6)), m_mp4a.reg_read(_xreg(7))), (2560, 3840))
        m_mp4h = _run_libmpr_emu(lm_v, 0x222BD0, {2: 2}, {}, 0x222BE4)
        self.assertEqual((m_mp4h.reg_read(_xreg(6)), m_mp4h.reg_read(_xreg(7))), (2560, 3840))

        # Playback validator recognizes packed (2560 << 16) | 3840
        m_pb = _run_libmpr_emu(lm_v, 0x224F98, {0: (2560 << 16) | 3840}, {}, 0x224F78)
        self.assertEqual(m_pb.reg_read(c64.UC_ARM64_REG_PC), 0x224F78)

        # NrtMetaWrapper::Init guarded block: 3840x2160 asp=1 -> (2560, 0), else preserve height & aspect
        for w, h, asp, exp_h, exp_bvalid in (
            (3840, 2160, 1, 2560, 0),
            (4096, 2160, 2, 2160, 1),
            (1920, 1080, 1, 1080, 1),
            (1280, 720, 1, 720, 1),
        ):
            param_mem = bytearray(0x80)
            struct.pack_into("<I", param_mem, 0x48, asp)
            struct.pack_into("<HH", param_mem, 0x5C, w, h)
            mem_nrt = {0x10000000: bytes(param_mem), 0x10001000: b"\x00" * 0xC0}
            m_nrt = _run_libmpr_emu(
                lm_v,
                0x252FC4,
                {0: 4, 20: 0x10000000, 21: 0x10001070, 26: 0, 29: 0x10001000},
                mem_nrt,
                0x253000,
            )
            out_obj = bytes(m_nrt.mem_read(0x10001000, 0xB0))
            self.assertEqual(struct.unpack_from("<I", out_obj, 0x70)[0], w)
            self.assertEqual(struct.unpack_from("<I", out_obj, 0x74)[0], exp_h)
            self.assertEqual(out_obj[0x78], exp_bvalid)
            self.assertEqual(struct.unpack_from("<I", out_obj, 0x7C)[0], asp)

        # 5. K19 (5.7K) libmpr.so paths (stsd 5760, MP4 5760x3840, HEVC elst=0)
        d_k19 = json.loads((STUDIO_ROOT / "designs" / "ogfile57r300m1_a7iv_602.json").read_text(encoding="utf8"))
        lm_k = bytearray(lm_stock)
        for p in d_k19["patches"]:
            if p["binary"] == "libmpr.so":
                off = int(p["file_off"], 16)
                lm_k[off : off + len(p["new"]) // 2] = bytes.fromhex(p["new"])

        m_kmp4 = _run_libmpr_emu(lm_k, 0x222BD0, {2: 2}, {}, 0x222BE4)
        self.assertEqual((m_kmp4.reg_read(_xreg(6)), m_kmp4.reg_read(_xreg(7))), (3840, 5760))
        m_elst = _run_libmpr_emu(lm_k, 0x11F4DC, {0: 1, 29: 0x10001000}, {0x10001000: b"\xff" * 0xC00}, 0x11F4E8)
        self.assertEqual(struct.unpack_from("<I", bytes(m_elst.mem_read(0x10001000 + 0xB40, 4)), 0)[0], 0)


if __name__ == "__main__":
    unittest.main()
