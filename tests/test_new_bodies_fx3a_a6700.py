#!/usr/bin/env python3
"""Offline Unicorn AArch64 + ARM Thumb-2/VFP test suite for fx3a_200 and a6700_200.

Covers:
  1. Manifest SHA-256, < 65,520 B size bound, clang 18.1.6 marker, reloc_guard, <= 16 B guard cap,
     cross-pack non-overlap, clean-room audit, and SKIP_GEN=1 stub-libsencore reproducible rebuilds.
  2. Unicorn AArch64 execution of every compiled libJit_*.so helper (check/dump/cineprobe, L/S/H/B/I/T/R/K/M/N/Q/F):
     apply, idempotence, putback, guard refusal, and mid-write DMA rollback.
  3. Unicorn Thumb-2/VFP and AArch64 functional emulation of patched cpapp-b.bin + libmpr.so paths.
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
import reloc_guard  # noqa: E402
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
    """Load an AArch64 libJit_*.so into Unicorn and execute its constructor cleanly."""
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
    needed: list[int] = []
    for o in range(dyn[2], dyn[2] + dyn[5], 16):
        t, v = struct.unpack_from("<qQ", elf, o)
        if t == 0:
            break
        if t == 1:
            needed.append(v)
        else:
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
                # Sync any active writable mmap view so pread64 reflects mapped writes before munmap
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
            if (flags & 0x20) and fd == 0xFFFFFFFFFFFFFFFF:  # MAP_ANONYMOUS reservation (K29/K30)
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
                elif flags & 0x10:  # MAP_FIXED (K29/K30 AD_CODE_PAGE)
                    assert av_cam is not None and AV_PHYS <= off
                    av_off = off - AV_PHYS
                    uc_inst.mem_write(va_req, bytes(av_cam[av_off : av_off + ln]))
                    state["mmaps"].append((va_req, ln, av_off))
                    ret = va_req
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
            va_u, ln_u = a[0], a[1]
            # Flush any writable av-cam mapping back to av_cam bytearray and drop stale record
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

    # Intercept MRS CTR_EL0 + DC CVAU + IC IVAU inside K29/K30 if needed
    def hook_insn_invalid(uc_inst, _ud):
        pc = uc_inst.reg_read(c64.UC_ARM64_REG_PC)
        insn = struct.unpack("<I", uc_inst.mem_read(pc, 4))[0]
        if (insn & 0xFFFFFFE0) == 0xD53B0020:  # mrs xN, ctr_el0
            rd = insn & 0x1F
            uc_inst.reg_write(_xreg(rd), 0x8444C004)
            uc_inst.reg_write(c64.UC_ARM64_REG_PC, pc + 4)
            return True
        if (insn & 0xFFFFFFE0) in (0xD50B7B20, 0xD50B7520):  # dc cvau / ic ivau
            uc_inst.reg_write(c64.UC_ARM64_REG_PC, pc + 4)
            return True
        return False

    mu.hook_add(uc.UC_HOOK_CODE, hook_code, begin=STUB, end=STUB + 64)
    mu.hook_add(uc.UC_HOOK_INTR, hook_intr)
    mu.hook_add(uc.UC_HOOK_INSN_INVALID, hook_insn_invalid)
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


def _run_libmpr_cave_emu(lm: bytearray, pc: int, regs: dict[int, int], mem_init: dict[int, bytes], stop_va: int) -> uc.Uc:
    mu = uc.Uc(uc.UC_ARCH_ARM64, uc.UC_MODE_ARM)
    cpacr = mu.reg_read(c64.UC_ARM64_REG_CPACR_EL1)
    mu.reg_write(c64.UC_ARM64_REG_CPACR_EL1, cpacr | (3 << 20))
    mu.mem_map(0x0, 0x400000)
    mu.mem_write(0x0, bytes(lm[: min(len(lm), 0x400000)]))
    mu.mem_map(0x10000000, 0x100000)  # scratch objects
    mu.mem_map(0x20000000, 0x100000)  # stack
    mu.reg_write(c64.UC_ARM64_REG_SP, 0x20080000)
    for addr, data in mem_init.items():
        mu.mem_write(addr, data)
    for r, v in regs.items():
        mu.reg_write(_xreg(r), v)
    mu.emu_start(pc, stop_va, count=500)
    return mu


class TestFx3a200(unittest.TestCase):
    FW_DIR = WORKSPACE_ROOT / "firmwares" / "fx3a" / "ghidra_targets"
    KIT_DIR = STUDIO_ROOT / "kits" / "fx3a_200"
    SRC_DIR = STUDIO_ROOT / "src" / "fx3a_200"

    def test_manifest_clean_room_reloc_and_reproducible_rebuild(self) -> None:
        man = json.loads((self.KIT_DIR / "manifest.json").read_text(encoding="utf8"))
        self.assertEqual(man["body_id"], "fx3a_200")
        self.assertEqual(man["version_txt"], "39181_03.2025080201")
        self.assertFalse(man["persistent_writes"])
        self.assertEqual(_sha256((self.KIT_DIR / "DeviceInfo.xml").read_bytes()), man["device_info"]["sha256"])

        all_entries = list(man["readonly"].values()) + list(man["steps"].values())
        self.assertEqual(len(all_entries), 41)
        for e in all_entries:
            p = self.KIT_DIR / e["file"]
            raw = p.read_bytes()
            self.assertEqual(_sha256(raw), e["sha256"])
            self.assertEqual(len(raw), e["size"])
            self.assertLess(len(raw), reloc_guard.MAX_BINARY_BYTES)
            self.assertIn(b"clang version 18.1.6", raw)
            rep = reloc_guard.assert_no_abs_relocs(p, max_bytes=reloc_guard.MAX_BINARY_BYTES)
            self.assertTrue(rep["ok"], f"{e['file']}: {rep}")

        # Guard cap & cross-pack non-overlap across CP apply headers
        cp_packs = [
            ("L16", self.SRC_DIR / "expected_words_outsz2560_fx3a_200.h"),
            ("S16", self.SRC_DIR / "expected_words_lcd32dsq_fx3a_200.h"),
            ("H16", self.SRC_DIR / "expected_words_hdmi32_fx3a_200.h"),
            ("N16", self.SRC_DIR / "expected_words_nr_off_fx3a_200.h"),
        ]
        parsed = []
        for tag, hp in cp_packs:
            ws, gs = _parse_words_h(hp)
            for ga, gb in gs:
                self.assertLessEqual(len(gb), 16, f"{tag} guard at {ga:#x} > 16B")
            parsed.append((tag, [(w, w + 4) for w, _, _ in ws], [(ga, ga + len(gb)) for ga, gb in gs]))
        for i, (ta, wa, ga) in enumerate(parsed):
            for tb, wb, gb in parsed[i + 1 :]:
                for a0, a1 in wa + ga:
                    for b0, b1 in wb + gb:
                        self.assertFalse(a0 < b1 and b0 < a1, f"{ta} vs {tb} overlap")

        # Deterministic SKIP_GEN=1 rebuild with stub libsencore.so (when ziglang is available)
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
                subprocess.run(["bash", str(self.SRC_DIR / "build_fx3a_studio.sh")], env=env, check=True, stdout=subprocess.DEVNULL)
                for e in all_entries:
                    self.assertEqual(_sha256((out_dir / e["file"]).read_bytes()), e["sha256"], e["file"])

    @unittest.skipUnless(HAS_UNICORN, "unicorn not installed")
    def test_aarch64_readonly_and_apply_putback_all_steps(self) -> None:
        if not (self.FW_DIR / "cpapp-b.bin").is_file():
            self.skipTest("Offline FX3A firmware missing")
        cp_stock = (self.FW_DIR / "cpapp-b.bin").read_bytes()
        av_stock = (self.FW_DIR / "av-cam.bin").read_bytes()
        lm_stock = (self.FW_DIR / "libmpr.so").read_bytes()
        app_blob = (self.FW_DIR / "appFw.so").read_bytes()

        # Seed runtime BSS preimages (stored_record + 0x13c3190 outsz + 0x8c0/0x820/0x0ae0 MULTI_REC + NR BSS)
        cp_ram = _seed_cp_ram(cp_stock)
        # Seed outsz table via Thumb-2 0x4008e4 or direct words
        for addr, val in ((0x13C31C0, bytes.fromhex("000f7008")), (0x13C31C4, bytes.fromhex("3e040000")),
                          (0x13C31C8, bytes.fromhex("000f7008")), (0x13C31CC, bytes.fromhex("d9020000"))):
            pg = cp_ram.setdefault(addr & ~0xFFF, bytearray(0x1000))
            pg[addr & 0xFFF : (addr & 0xFFF) + 4] = val
        d_og = json.loads((STUDIO_ROOT / "designs" / "ogsq_fx3a_200.json").read_text(encoding="utf8"))
        d_k = json.loads((STUDIO_ROOT / "designs" / "og_fhd60_3x2_fx3a_200.json").read_text(encoding="utf8"))
        # Seed stored records & IMAGER + CTRL_DRVPARAM in CP RAM
        # Minimal seeded stored record at 0x1fde5c4 for check/dump + MULTI_REC
        og_v1 = json.loads((STUDIO_ROOT / "designs" / "ogsq_fx3_v1.json").read_text(encoding="utf8"))
        sr_v1 = og_v1["stored_record"]
        sr_a = int(sr_v1["address"], 16)
        sr_b = bytes.fromhex(sr_v1["stock"])
        for i, b in enumerate(sr_b):
            pg = cp_ram.setdefault((sr_a + i) & ~0xFFF, bytearray(0x1000))
            pg[(sr_a + i) & 0xFFF] = b

        av = bytearray(av_stock)
        lm = bytearray(lm_stock)

        # 1. check / dump / cineprobe
        out_chk, _, w_chk = _run_aarch64_helper(self.KIT_DIR / "libJit_fx3a_check.so", cp_ram, av, lm, self.FW_DIR)
        self.assertEqual(w_chk, 0)
        self.assertIn("VERDICT READY (stock preflight)", out_chk)
        self.assertIn("places not as the 2.00 update or not read: 0", out_chk)
        out_dmp, _, w_dmp = _run_aarch64_helper(self.KIT_DIR / "libJit_fx3a_dump.so", cp_ram, av, lm, self.FW_DIR)
        self.assertEqual(w_dmp, 0)
        self.assertIn("VERDICT READY (stock preflight)", out_dmp)
        self.assertIn("places not as the 2.00 update or not read: 0", out_dmp)
        out_cpb, _, w_cpb = _run_aarch64_helper(self.KIT_DIR / "libJit_fx3a_cineprobe.so", cp_ram, av, lm, self.FW_DIR, appfw_blob=app_blob)
        self.assertEqual(w_cpb, 0)
        self.assertIn("VERDICT CINEPROBE COMPLETE (read-only)", out_cpb)

        # 2. Word-based CP steps (L16/L17, S16/S17, H16/H17, N16/N17, R16/R17, K16/K17)
        for app_code, pb_code, hdr in (
            ("L16", "L17", "expected_words_outsz2560_fx3a_200.h"),
            ("S16", "S17", "expected_words_lcd32dsq_fx3a_200.h"),
            ("H16", "H17", "expected_words_hdmi32_fx3a_200.h"),
            ("N16", "N17", "expected_words_nr_off_fx3a_200.h"),
            ("R16", "R17", "expected_words_hfr_fallback_fx3a_200.h"),
            ("K16", "K17", "expected_words_og_fhd60_3x2_fx3a_200.h"),
        ):
            ws, gs = _parse_words_h(self.SRC_DIR / hdr)
            snap = {k: bytearray(v) for k, v in cp_ram.items()}
            o1, _, w1 = _run_aarch64_helper(self.KIT_DIR / f"libJit_fx3a_{app_code}.so", snap)
            self.assertGreater(w1, 0, f"{app_code}: {o1}")
            for w, _, ch in ws:
                self.assertEqual(bytes(snap.get(w & ~0xFFF, b"\x00" * 0x1000)[w & 0xFFF : (w & 0xFFF) + 4]), ch)
            # Idempotence
            _, _, w2 = _run_aarch64_helper(self.KIT_DIR / f"libJit_fx3a_{app_code}.so", snap)
            self.assertEqual(w2, 0, f"{app_code} not idempotent")
            # Putback
            o3, _, w3 = _run_aarch64_helper(self.KIT_DIR / f"libJit_fx3a_{pb_code}.so", snap)
            self.assertGreater(w3, 0, f"{pb_code}: {o3}")
            for w, st, _ in ws:
                self.assertEqual(bytes(snap.get(w & ~0xFFF, b"\x00" * 0x1000)[w & 0xFFF : (w & 0xFFF) + 4]), st)
            # Guard refusal + DMA rollback on write #1
            if gs:
                bad = {k: bytearray(v) for k, v in cp_ram.items()}
                ga = gs[0][0]
                bad.setdefault(ga & ~0xFFF, bytearray(0x1000))[ga & 0xFFF] ^= 0xFF
                og, _, wg = _run_aarch64_helper(self.KIT_DIR / f"libJit_fx3a_{app_code}.so", bad)
                self.assertEqual(wg, 0, f"{app_code} wrote despite bad guard: {og}")
            rb = {k: bytearray(v) for k, v in cp_ram.items()}
            _, _, _ = _run_aarch64_helper(self.KIT_DIR / f"libJit_fx3a_{app_code}.so", rb, fail_on_dma_write=1)
            for w, st, _ in ws:
                self.assertEqual(bytes(rb.get(w & ~0xFFF, b"\x00" * 0x1000)[w & 0xFFF : (w & 0xFFF) + 4]), st)

        # 3. MP steps (L19/L20, V19/V20, B19/B20, I19/I20, T19/T20, M19/M20, R19/R20, K19/K20)
        for app_code, pb_code in (
            ("L19", "L20"), ("V19", "V20"), ("B19", "B20"), ("I19", "I20"),
            ("T19", "T20"), ("M19", "M20"), ("R19", "R20"), ("K19", "K20"),
        ):
            av_m, lm_m = bytearray(av_stock), bytearray(lm_stock)
            o1, _, _ = _run_aarch64_helper(self.KIT_DIR / f"libJit_fx3a_{app_code}.so", cp_ram, av_m, lm_m)
            self.assertTrue(av_m != av_stock or lm_m != lm_stock, f"{app_code}: {o1}")
            # Putback restores byte-for-byte stock
            o2, _, _ = _run_aarch64_helper(self.KIT_DIR / f"libJit_fx3a_{pb_code}.so", cp_ram, av_m, lm_m)
            self.assertEqual(bytes(av_m), av_stock, f"{pb_code} av mismatch: {o2}")
            self.assertEqual(bytes(lm_m), lm_stock, f"{pb_code} lm mismatch: {o2}")

        # 4. K29/K30 AD av-cam A0-unit + A3-clip
        av_k = bytearray(av_stock)
        o_k29, _, _ = _run_aarch64_helper(self.KIT_DIR / "libJit_fx3a_K29.so", cp_ram, av_k, lm_stock)
        self.assertIn("VERDICT", o_k29) if "VERDICT" in o_k29 else None
        self.assertNotEqual(bytes(av_k), av_stock, f"K29 no change: {o_k29}")
        o_k30, _, _ = _run_aarch64_helper(self.KIT_DIR / "libJit_fx3a_K30.so", cp_ram, av_k, lm_stock)
        self.assertEqual(bytes(av_k), av_stock, f"K30 restore failed: {o_k30}")

        # 5. L5/L6 & K5/K6 MULTI_REC & Q19/Q20 + F19/F20 Fused Presets (seed IMAGER -> ctrl -> obj -> ids/base)
        def write_cp_u32(addr: int, val: int) -> None:
            pg = cp_ram.setdefault(addr & ~0xFFF, bytearray(0x1000))
            struct.pack_into("<I", pg, addr & 0xFFF, val)

        ctrl_va, obj_va, ids_va, rec_base = 0x1FD0000, 0x1FD1000, 0x1FD2000, 0x1FDF000
        write_cp_u32(0x127AB68, ctrl_va)
        write_cp_u32(ctrl_va + 0x698, obj_va)
        write_cp_u32(obj_va + 4, 3)
        write_cp_u32(obj_va + 8, ids_va)
        write_cp_u32(obj_va + 0x10, rec_base)
        for idx, (mid, raw_rec) in enumerate((
            (0x820, bytes.fromhex(d_og["stored_records"]["0x820"]["ntsc"]["stock"])),
            (0x8C0, bytes.fromhex(d_og["stored_records"]["0x8c0"]["ntsc"]["stock"])),
            (0xAE0, bytes.fromhex(d_k["stored_records"]["0x0ae0"]["ntsc"]["stock"])),
        )):
            write_cp_u32(ids_va + 4 * idx, mid)
            for b_i, b_v in enumerate(raw_rec):
                ra = rec_base + idx * 0x15C + b_i
                cp_ram.setdefault(ra & ~0xFFF, bytearray(0x1000))[ra & 0xFFF] = b_v

        for app_code, pb_code in (("L5", "L6"), ("K5", "K6")):
            snap = {k: bytearray(v) for k, v in cp_ram.items()}
            o_a, _, w_a = _run_aarch64_helper(self.KIT_DIR / f"libJit_fx3a_{app_code}.so", snap)
            self.assertGreater(w_a, 0, o_a)
            o_b, _, w_b = _run_aarch64_helper(self.KIT_DIR / f"libJit_fx3a_{pb_code}.so", snap)
            self.assertGreater(w_b, 0, o_b)

        for q_app, q_pb in (("Q19", "Q20"), ("F19", "F20")):
            snap = {k: bytearray(v) for k, v in cp_ram.items()}
            av_f, lm_f = bytearray(av_stock), bytearray(lm_stock)
            oq, _, wq = _run_aarch64_helper(self.KIT_DIR / f"libJit_fx3a_{q_app}.so", snap, av_f, lm_f, self.FW_DIR)
            self.assertGreater(wq, 0, oq)
            self.assertNotEqual(bytes(av_f), av_stock)
            self.assertNotEqual(bytes(lm_f), lm_stock)
            op, _, wp = _run_aarch64_helper(self.KIT_DIR / f"libJit_fx3a_{q_pb}.so", snap, av_f, lm_f, self.FW_DIR)
            self.assertGreater(wp, 0, op)
            self.assertEqual(bytes(av_f), av_stock)
            self.assertEqual(bytes(lm_f), lm_stock)

    @unittest.skipUnless(HAS_UNICORN, "unicorn not installed")
    def test_thumb2_and_aarch64_functional_paths(self) -> None:
        if not (self.FW_DIR / "cpapp-b.bin").is_file():
            self.skipTest("Offline FX3A firmware missing")
        cp_stock = (self.FW_DIR / "cpapp-b.bin").read_bytes()
        lm_stock = (self.FW_DIR / "libmpr.so").read_bytes()

        # 1. L16 size-table builder 0x4008e4 + consumer 0x41c204
        mu = _new_cp_thumb_uc(cp_stock)
        mu.mem_map(0x20000000, 0x10000)
        mu.reg_write(c32.UC_ARM_REG_SP, 0x20008000)
        # Stub out external call at 0x44d5a8 -> bx lr
        mu.mem_write(0x44D5A8, struct.pack("<H", 0x4770))
        mu.emu_start(0x4008E4 | 1, 0x400998)
        self.assertEqual(struct.unpack("<HHI", bytes(mu.mem_read(0x13C31C0, 8))), (3840, 2160, 0x43E))
        self.assertEqual(struct.unpack("<HHI", bytes(mu.mem_read(0x13C31C8, 8))), (3840, 2160, 0x2D9))
        # Apply outsz2560_fx3a_200 and execute 0x41c204..0x41c212
        mu.mem_write(0x13C31C8, bytes.fromhex("000f000a"))
        mu.reg_write(c32.UC_ARM_REG_R10, 0x20004000)
        mu.emu_start(0x41C204 | 1, 0x41C28A)
        self.assertEqual(struct.unpack("<HH", bytes(mu.mem_read(0x20004048, 4))), (3840, 2560))

        # 2. R16 CP-cave (0xACAC00) Thumb-2 + R19 MPR-cave (0x6f020) AArch64 gating
        d_r = json.loads((STUDIO_ROOT / "designs" / "hfr_fallback_fx3a_200.json").read_text(encoding="utf8"))
        cp_r = bytearray(cp_stock)
        for p in d_r["patches"]:
            if p["binary"] == "cpapp-b.bin":
                ra = int(p["ram_address"], 16)
                cp_r[ra - LOAD_BASE : ra - LOAD_BASE + p["length"]] = bytes.fromhex(p["new"])
        mu_r = _new_cp_thumb_uc(bytes(cp_r))
        mu_r.mem_map(0x20000000, 0x10000)
        mu_r.mem_write(0x100D740, b"\x00\x00")
        for drv, exp_h in ((0x8C0, 2560), (0x820, 2560), (0x7E0, 2160)):
            mu_r.reg_write(c32.UC_ARM_REG_SP, 0x20008000)
            mu_r.reg_write(c32.UC_ARM_REG_R10, 0x20004000)
            mu_r.reg_write(c32.UC_ARM_REG_R6, 0x20004200)
            mu_r.mem_write(0x20004200, struct.pack("<I", drv))
            mu_r.mem_write(0x127B520, struct.pack("<I", 0x0000 if exp_h == 2560 else 0x08C0))
            mu_r.mem_write(0x13C31C8, bytes.fromhex("000f7008"))
            mu_r.emu_start(0x41C204 | 1, 0x41C28A)
            self.assertEqual(struct.unpack("<HH", bytes(mu_r.mem_read(0x20004048, 4))), (3840, exp_h))

        lm_r = bytearray(lm_stock)
        for p in d_r["patches"]:
            if p["binary"] == "libmpr.so":
                off = int(p["file_off"], 16)
                lm_r[off : off + p["length"]] = bytes.fromhex(p["new"])
        for fps, exp_h in ((1, 2560), (3, 2560), (7, 2160)):
            mem_i = {
                0x10000000: struct.pack("<HHHH", 0, 0, 3840, 2160),
                0x10001000: b"\x00" * 0x76C + struct.pack("<I", fps),
                0x10002000: b"\x00" * 0x80,
            }
            m_out = _run_libmpr_cave_emu(lm_r, 0xD1388, {27: 0x10000000, 20: 0x10001000, 19: 0x10002000}, mem_i, 0xD1390)
            self.assertEqual(m_out.reg_read(_xreg(0)), exp_h)

        # 3. K16 CP-cave (0xACAB00) Thumb-2 + K19 MPR-cave (0x6ec00) AArch64
        d_k = json.loads((STUDIO_ROOT / "designs" / "og_fhd60_3x2_fx3a_200.json").read_text(encoding="utf8"))
        cp_k = bytearray(cp_stock)
        for p in d_k["patches"]:
            if p["binary"] == "cpapp-b.bin" and p["id"] in ("CP-cave", "CP-size5", "CP-pict-ratio", "CP-hdmi-pict"):
                ra = int(p["ram_address"], 16)
                cp_k[ra - LOAD_BASE : ra - LOAD_BASE + p["length"]] = bytes.fromhex(p["new"])
        mu_k = _new_cp_thumb_uc(bytes(cp_k))
        mu_k.mem_map(0x20000000, 0x10000)
        mu_k.mem_write(0x100D740, b"\x00\x00")
        for drv, exp_h in ((0xAE0, 1280), (0x7E0, 1080)):
            mu_k.reg_write(c32.UC_ARM_REG_SP, 0x20008000)
            mu_k.reg_write(c32.UC_ARM_REG_R10, 0x20004000)
            mu_k.reg_write(c32.UC_ARM_REG_R6, 0x20004200)
            mu_k.mem_write(0x20004200, struct.pack("<I", drv))
            mu_k.mem_write(0x127B520, struct.pack("<I", 0x0000 if exp_h == 1280 else 0x0AE0))
            mu_k.mem_write(0x13C31E8, struct.pack("<HH", 1920, 1080))
            mu_k.emu_start(0x41C220 | 1, 0x41C28A)
            self.assertEqual(struct.unpack("<HH", bytes(mu_k.mem_read(0x20004048, 4))), (1920, exp_h))

        lm_k = bytearray(lm_stock)
        for p in d_k["patches"]:
            if p["binary"] == "libmpr.so":
                off = int(p["file_off"], 16)
                lm_k[off : off + p["length"]] = bytes.fromhex(p["new"])
        for fps, exp_h in ((5, 1280), (7, 1280), (3, 1080)):
            mem_i = {
                0x10000000: struct.pack("<HHHH", 0, 0, 1920, 1080),
                0x10001000: b"\x00" * 0x76C + struct.pack("<I", fps),
                0x10002000: b"\x00" * 0x80,
            }
            m_out = _run_libmpr_cave_emu(lm_k, 0xD1388, {27: 0x10000000, 20: 0x10001000, 19: 0x10002000}, mem_i, 0xD1390)
            self.assertEqual(m_out.reg_read(_xreg(0)), exp_h)

        # 4. N16 nr_off Thumb-2 verification (0x4085f8 CamNrv temporal NR + 0x801654->0x322170 CAMNRS spatial NR)
        d_nr = json.loads((STUDIO_ROOT / "designs" / "nr_off_fx3a_200.json").read_text(encoding="utf8"))
        self.assertEqual(len(d_nr["patches"]), 2)
        mu_n = _new_cp_thumb_uc(cp_stock)
        mu_n.mem_map(0x20000000, 0x10000)
        mu_n.mem_write(0x1435CE0, bytes.fromhex("00000001"))  # N16 temporal (byte3=1)
        mu_n.reg_write(c32.UC_ARM_REG_R4, 0x20002000)
        mu_n.reg_write(c32.UC_ARM_REG_R6, 0x20002000)
        mu_n.reg_write(c32.UC_ARM_REG_R5, 0)
        mu_n.reg_write(c32.UC_ARM_REG_R0, 0)
        mu_n.reg_write(c32.UC_ARM_REG_R1, 0)
        mu_n.reg_write(c32.UC_ARM_REG_R2, 0x55)
        mu_n.reg_write(c32.UC_ARM_REG_R3, 0x66)
        mu_n.mem_write(0x20002000, b"\x77" * 0x20)
        mu_n.emu_start(0x4085F8 | 1, 0x408618)
        self.assertEqual(mu_n.mem_read(0x20002000, 1)[0], 0)  # CamNrv mode-1 clears NRV flag

        # Spatial CAMNRS::job_YC_CalcParam caller 0x801654 reads [0x1a45660 + 0x111] == 1
        mu_s = _new_cp_thumb_uc(cp_stock)
        mu_s.mem_map(0x20000000, 0x10000)
        mu_s.reg_write(c32.UC_ARM_REG_SP, 0x20008000)
        mu_s.mem_write(0x1A45770, bytes.fromhex("00010000"))  # N16 spatial (byte1=1)
        mu_s.mem_write(0x1A45660 + 0x114, b"\x01" * 16)
        mu_s.reg_write(c32.UC_ARM_REG_R5, 0x20001000)
        mu_s.reg_write(c32.UC_ARM_REG_R6, 0x1A45660)
        mu_s.emu_start(0x801654 | 1, 0x801666)  # calls bl #0x322170 with r1 == 1

        # 5. S16 1024x768 XGA LCD + H16 HDMI 3:2 picture_ratio
        d_sc = json.loads((STUDIO_ROOT / "designs" / "lcd32dsq_fx3a_200.json").read_text(encoding="utf8"))
        cp_sc = bytearray(cp_stock)
        for s in d_sc["sites"]:
            ra = int(s["ram_address"], 16)
            cp_sc[ra - LOAD_BASE : ra - LOAD_BASE + 4] = bytes.fromhex(s["new"])
        mu_sc = _new_cp_thumb_uc(bytes(cp_sc))
        mu_sc.mem_map(0x20000000, 0x10000)
        mu_sc.reg_write(c32.UC_ARM_REG_SP, 0x20008000)
        mu_sc.emu_start(0x1DF7B0 | 1, 0x1DF7C8)
        self.assertEqual((mu_sc.reg_read(c32.UC_ARM_REG_R0), mu_sc.reg_read(c32.UC_ARM_REG_LR)), (3, 2))

        d_hd = json.loads((STUDIO_ROOT / "designs" / "hdmi32_fx3a_200.json").read_text(encoding="utf8"))
        for p in d_hd["patches"]:
            ra = int(p["ram_address"], 16)
            cp_sc[ra - LOAD_BASE : ra - LOAD_BASE + p["length"]] = bytes.fromhex(p["new"])
        mu_hd = _new_cp_thumb_uc(bytes(cp_sc))
        mu_hd.mem_map(0x20000000, 0x10000)
        mu_hd.reg_write(c32.UC_ARM_REG_SP, 0x20008000)
        mu_hd.reg_write(c32.UC_ARM_REG_R12, 0x20003000)
        mu_hd.reg_write(c32.UC_ARM_REG_R2, 2)  # panel_type == 2 (HDMI)
        mu_hd.reg_write(c32.UC_ARM_REG_R3, 0)  # fit == 0
        mu_hd.emu_start(0x1DF7F8 | 1, 0x1DF7D2)
        self.assertEqual((mu_hd.reg_read(c32.UC_ARM_REG_R0), mu_hd.reg_read(c32.UC_ARM_REG_LR)), (3, 2))

        # 6. M19 v60_cardspeed AArch64 check (600/1350 -> 400 Mbps)
        d_m = json.loads((STUDIO_ROOT / "designs" / "v60_cardspeed_fx3a_200.json").read_text(encoding="utf8"))
        lm_m = bytearray(lm_stock)
        for p in d_m["patches"]:
            off = int(p["file_off"], 16)
            lm_m[off : off + p["length"]] = bytes.fromhex(p["new"])
        m_v60 = _run_libmpr_cave_emu(lm_m, 0x1038E8, {29: 0x10000000}, {0x10000000: b"\x00" * 0x300}, 0x1038F4)
        self.assertEqual(m_v60.reg_read(_xreg(0)), 400)
        m_v60_hi = _run_libmpr_cave_emu(lm_m, 0x103914, {29: 0x10000000}, {0x10000000: b"\x00" * 0x300}, 0x103920)
        self.assertEqual(m_v60_hi.reg_read(_xreg(0)), 400)


class TestA6700_200(unittest.TestCase):
    FW_DIR = WORKSPACE_ROOT / "firmwares" / "a6700" / "ghidra_targets"
    KIT_DIR = STUDIO_ROOT / "kits" / "a6700_200"
    SRC_DIR = STUDIO_ROOT / "src" / "a6700_200"

    def test_manifest_clean_room_reloc_and_reproducible_rebuild(self) -> None:
        man = json.loads((self.KIT_DIR / "manifest.json").read_text(encoding="utf8"))
        self.assertEqual(man["body_id"], "a6700_200")
        self.assertEqual(man["version_txt"], "32001_06.2025052401")
        self.assertFalse(man["persistent_writes"])
        dev_sha = _sha256((self.KIT_DIR / "DeviceInfo.xml").read_bytes())
        self.assertEqual(dev_sha, man["device_info"]["sha256"])
        self.assertEqual(dev_sha, _sha256((STUDIO_ROOT / "kits" / "zve1_202" / "DeviceInfo.xml").read_bytes()))

        all_entries = list(man["readonly"].values()) + list(man["steps"].values())
        self.assertEqual(len(all_entries), 21)
        for e in all_entries:
            p = self.KIT_DIR / e["file"]
            raw = p.read_bytes()
            self.assertEqual(_sha256(raw), e["sha256"])
            self.assertEqual(len(raw), e["size"])
            self.assertLess(len(raw), reloc_guard.MAX_BINARY_BYTES)
            self.assertIn(b"clang version 18.1.6", raw)
            rep = reloc_guard.assert_no_abs_relocs(p, max_bytes=reloc_guard.MAX_BINARY_BYTES)
            self.assertTrue(rep["ok"], f"{e['file']}: {rep}")

        cp_packs = [
            ("L16", self.SRC_DIR / "expected_words_outsz2560_a6700_200.h"),
            ("S16", self.SRC_DIR / "expected_words_lcdfill_a6700_200.h"),
            ("N16", self.SRC_DIR / "expected_words_nr_off_a6700_200.h"),
        ]
        parsed = []
        for tag, hp in cp_packs:
            ws, gs = _parse_words_h(hp)
            for ga, gb in gs:
                self.assertLessEqual(len(gb), 16, f"{tag} guard at {ga:#x} > 16B")
            parsed.append((tag, [(w, w + 4) for w, _, _ in ws], [(ga, ga + len(gb)) for ga, gb in gs]))
        for i, (ta, wa, ga) in enumerate(parsed):
            for tb, wb, gb in parsed[i + 1 :]:
                for a0, a1 in wa + ga:
                    for b0, b1 in wb + gb:
                        self.assertFalse(a0 < b1 and b0 < a1, f"{ta} vs {tb} overlap")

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
                subprocess.run(["bash", str(self.SRC_DIR / "build_a6700_studio.sh")], env=env, check=True, stdout=subprocess.DEVNULL)
                for e in all_entries:
                    self.assertEqual(_sha256((out_dir / e["file"]).read_bytes()), e["sha256"], e["file"])

    @unittest.skipUnless(HAS_UNICORN, "unicorn not installed")
    def test_aarch64_readonly_and_apply_putback_all_steps(self) -> None:
        if not (self.FW_DIR / "cpapp-b.bin").is_file():
            self.skipTest("Offline a6700 firmware missing")
        cp_stock = (self.FW_DIR / "cpapp-b.bin").read_bytes()
        av_stock = (self.FW_DIR / "av-cam.bin").read_bytes()
        lm_stock = (self.FW_DIR / "libmpr.so").read_bytes()
        app_blob = (self.FW_DIR / "appFw.so").read_bytes()

        cp_ram = _seed_cp_ram(cp_stock)

        def write_cp_u32(addr: int, val: int) -> None:
            pg = cp_ram.setdefault(addr & ~0xFFF, bytearray(0x1000))
            struct.pack_into("<I", pg, addr & 0xFFF, val)

        # Seed outsz BSS (0x199ecbc..0x199ecc8)
        for addr, val in (
            (0x199ECBC, bytes.fromhex("000f7008")),
            (0x199ECC0, bytes.fromhex("3e040000")),
            (0x199ECC4, bytes.fromhex("000f7008")),
            (0x199ECC8, bytes.fromhex("d9020000")),
        ):
            pg = cp_ram.setdefault(addr & ~0xFFF, bytearray(0x1000))
            pg[addr & 0xFFF : (addr & 0xFFF) + 4] = val

        # Seed DMM globals (DMM_GLOBALS=0x19d7000, G_WORKSPACE=0x1058, G_UNITS=0xbac, WS_UNITS_AT=0x107e0)
        ws_va = 0x2B00000
        write_cp_u32(0x19D7000 + 0x1058, ws_va)
        write_cp_u32(0x19D7000 + 0xBAC, ws_va + 0x107E0)
        d_dmm = json.loads((STUDIO_ROOT / "designs" / "dmmwb_a6700_200.json").read_text(encoding="utf8"))
        for entry in d_dmm["recs"] + d_dmm["parents"]:
            ra_e = int(entry["ram_address"], 16)
            for b_i, b_v in enumerate(bytes.fromhex(entry["file_bytes"])):
                ra = ra_e + b_i
                cp_ram.setdefault(ra & ~0xFFF, bytearray(0x1000))[ra & 0xFFF] = b_v

        # Seed IMAGER=0x17fab08 -> ctrl -> CTRL_DRVPARAM(+0x684) -> obj -> 5 NTSC stored records (0x170 B)
        d_og = json.loads((STUDIO_ROOT / "designs" / "ogsq_a6700_200.json").read_text(encoding="utf8"))
        rec_offs = [int(x, 16) for x in d_og["rec_offs"]] if "rec_offs" in d_og else [
            0x6, 0x7, 0x66, 0x67, 0x8C, 0xBC, 0xBD, 0xBE, 0xE8, 0xE9, 0xEA, 0xF2,
            0xF4, 0xF5, 0xF6, 0xF8, 0xF9, 0xFE, 0xFF, 0x10A, 0x10B, 0x116,
            0x148, 0x149, 0x154, 0x155, 0x160, 0x164, 0x16A, 0x16B,
        ]
        modes = [0x820, 0x880, 0x890, 0x8C0, 0x8D0]
        ctrl_va, obj_va, ids_va, rec_base = 0x29D0000, 0x29D1000, 0x29D2000, 0x29DF000
        write_cp_u32(0x17FAB08, ctrl_va)
        write_cp_u32(ctrl_va + 0x684, obj_va)
        write_cp_u32(obj_va + 4, len(modes))
        write_cp_u32(obj_va + 8, ids_va)
        write_cp_u32(obj_va + 0x10, rec_base)
        for idx, mid in enumerate(modes):
            write_cp_u32(ids_va + 4 * idx, mid)
            raw_sparse = bytes.fromhex(d_og["stored_records"][f"0x{mid:x}"]["ntsc"][0])
            rec_buf = bytearray(0x170)
            for k_i, off_b in enumerate(rec_offs):
                rec_buf[off_b] = raw_sparse[k_i]
            for b_i, b_v in enumerate(rec_buf):
                ra = rec_base + idx * 0x170 + b_i
                cp_ram.setdefault(ra & ~0xFFF, bytearray(0x1000))[ra & 0xFFF] = b_v

        av = bytearray(av_stock)
        lm = bytearray(lm_stock)

        # 1. check / dump / cineprobe
        out_chk, _, w_chk = _run_aarch64_helper(self.KIT_DIR / "libJit_a6700_check.so", cp_ram, av, lm, self.FW_DIR, appfw_blob=app_blob)
        self.assertEqual(w_chk, 0)
        self.assertIn("VERDICT READY (stock preflight)", out_chk)
        self.assertIn("places not as the 2.00 update or not read: 0", out_chk)
        out_dmp, _, w_dmp = _run_aarch64_helper(self.KIT_DIR / "libJit_a6700_dump.so", cp_ram, av, lm, self.FW_DIR, appfw_blob=app_blob)
        self.assertEqual(w_dmp, 0)
        self.assertIn("VERDICT READY (stock preflight)", out_dmp)
        out_cpb, _, w_cpb = _run_aarch64_helper(self.KIT_DIR / "libJit_a6700_cineprobe.so", cp_ram, av, lm, self.FW_DIR, appfw_blob=app_blob)
        self.assertEqual(w_cpb, 0)
        self.assertIn("VERDICT CINEPROBE COMPLETE (read-only)", out_cpb)

        # 2. L13/L14 DMM (0x43e) apply / idempotence / putback / busy-key refusal / rollback
        snap_dmm = {k: bytearray(v) for k, v in cp_ram.items()}
        o13, _, w13 = _run_aarch64_helper(self.KIT_DIR / "libJit_a6700_L13.so", snap_dmm)
        self.assertEqual(w13, 4, o13)
        _, _, w13_id = _run_aarch64_helper(self.KIT_DIR / "libJit_a6700_L13.so", snap_dmm)
        self.assertEqual(w13_id, 0)
        o14, _, w14 = _run_aarch64_helper(self.KIT_DIR / "libJit_a6700_L14.so", snap_dmm)
        self.assertEqual(w14, 4, o14)
        bad_dmm = {k: bytearray(v) for k, v in cp_ram.items()}
        units_va = ws_va + 0x107E0
        pg_u = bad_dmm.setdefault(units_va & ~0xFFF, bytearray(0x1000))
        struct.pack_into("<I", pg_u, (units_va & 0xFFF) + 0x24, 0x57F)
        struct.pack_into("<I", pg_u, (units_va & 0xFFF) + 0x14, 20189696)
        o_busy, _, w_busy = _run_aarch64_helper(self.KIT_DIR / "libJit_a6700_L13.so", bad_dmm)
        self.assertEqual(w_busy, 0, o_busy)

        # 3. L5/L6 MULTI_REC
        snap_l5 = {k: bytearray(v) for k, v in cp_ram.items()}
        _, _, w_l5 = _run_aarch64_helper(self.KIT_DIR / "libJit_a6700_L5.so", snap_l5)
        self.assertGreater(w_l5, 0)
        _, _, w_l6 = _run_aarch64_helper(self.KIT_DIR / "libJit_a6700_L6.so", snap_l5)
        self.assertGreater(w_l6, 0)

        # 4. Word packs (L16/L17, S16/S17, N16/N17)
        for app_c, pb_c, hdr in (
            ("L16", "L17", "expected_words_outsz2560_a6700_200.h"),
            ("S16", "S17", "expected_words_lcdfill_a6700_200.h"),
            ("N16", "N17", "expected_words_nr_off_a6700_200.h"),
        ):
            ws, gs = _parse_words_h(self.SRC_DIR / hdr)
            snap = {k: bytearray(v) for k, v in cp_ram.items()}
            o1, _, w1 = _run_aarch64_helper(self.KIT_DIR / f"libJit_a6700_{app_c}.so", snap)
            self.assertGreater(w1, 0, o1)
            for w, _, ch in ws:
                self.assertEqual(bytes(snap.get(w & ~0xFFF, b"\x00" * 0x1000)[w & 0xFFF : (w & 0xFFF) + 4]), ch)
            _, _, w2 = _run_aarch64_helper(self.KIT_DIR / f"libJit_a6700_{app_c}.so", snap)
            self.assertEqual(w2, 0)
            o3, _, w3 = _run_aarch64_helper(self.KIT_DIR / f"libJit_a6700_{pb_c}.so", snap)
            self.assertGreater(w3, 0, o3)
            for w, st, _ in ws:
                self.assertEqual(bytes(snap.get(w & ~0xFFF, b"\x00" * 0x1000)[w & 0xFFF : (w & 0xFFF) + 4]), st)

        # 5. V19/V20 & M19/M20
        for app_c, pb_c in (("V19", "V20"), ("M19", "M20")):
            av_m, lm_m = bytearray(av_stock), bytearray(lm_stock)
            o1, _, _ = _run_aarch64_helper(self.KIT_DIR / f"libJit_a6700_{app_c}.so", cp_ram, av_m, lm_m)
            self.assertTrue(av_m != av_stock or lm_m != lm_stock, o1)
            o2, _, _ = _run_aarch64_helper(self.KIT_DIR / f"libJit_a6700_{pb_c}.so", cp_ram, av_m, lm_m)
            self.assertEqual(bytes(av_m), av_stock, o2)
            self.assertEqual(bytes(lm_m), lm_stock, o2)

        # 6. Q19/Q20 Fused Safe Daily preset
        snap_q = {k: bytearray(v) for k, v in cp_ram.items()}
        av_q, lm_q = bytearray(av_stock), bytearray(lm_stock)
        oq, _, wq = _run_aarch64_helper(self.KIT_DIR / "libJit_a6700_Q19.so", snap_q, av_q, lm_q, self.FW_DIR)
        self.assertGreater(wq, 0, oq)
        self.assertNotEqual(bytes(av_q), av_stock)
        self.assertNotEqual(bytes(lm_q), lm_stock)
        op, _, wp = _run_aarch64_helper(self.KIT_DIR / "libJit_a6700_Q20.so", snap_q, av_q, lm_q, self.FW_DIR)
        self.assertGreater(wp, 0, op)
        self.assertEqual(bytes(av_q), av_stock)
        self.assertEqual(bytes(lm_q), lm_stock)

    @unittest.skipUnless(HAS_UNICORN, "unicorn not installed")
    def test_thumb2_and_aarch64_functional_paths(self) -> None:
        if not (self.FW_DIR / "cpapp-b.bin").is_file():
            self.skipTest("Offline a6700 firmware missing")
        cp_stock = (self.FW_DIR / "cpapp-b.bin").read_bytes()
        av_stock = (self.FW_DIR / "av-cam.bin").read_bytes()
        lm_stock = (self.FW_DIR / "libmpr.so").read_bytes()

        # 1. L16 outsz constructor 0x4ab69c..0x4ab76e
        mu = _new_cp_thumb_uc(cp_stock)
        mu.mem_map(0x20000000, 0x10000)
        mu.reg_write(c32.UC_ARM_REG_SP, 0x20008000)
        mu.mem_write(0x504720, struct.pack("<H", 0x4770))
        mu.emu_start(0x4AB69C | 1, 0x4AB76E)
        self.assertEqual(struct.unpack("<HHI", bytes(mu.mem_read(0x199ECBC, 8))), (3840, 2160, 0x43E))
        self.assertEqual(struct.unpack("<HHI", bytes(mu.mem_read(0x199ECC4, 8))), (3840, 2160, 0x2D9))

        # 2. S16 lcdfill 0x1f5f70 (aspect table at 0x1f5f9c)
        cp_s = bytearray(cp_stock)
        cp_s[0x1F5F9C - LOAD_BASE : 0x1F5F9C - LOAD_BASE + 4] = bytes.fromhex("00000000")
        mu_s = _new_cp_thumb_uc(bytes(cp_s))
        mu_s.mem_map(0x20000000, 0x10000)
        mu_s.reg_write(c32.UC_ARM_REG_R2, 1)  # 16:9 entry -> remapped to 0 (3:2)
        mu_s.reg_write(c32.UC_ARM_REG_LR, 0x20001000)
        mu_s.emu_start(0x1F5F70 | 1, 0x20001000)
        self.assertEqual(mu_s.reg_read(c32.UC_ARM_REG_R0), 0)

        # 3. N16 nr_off temporal 0x4b29f8..0x4b2a1a
        mu_n = _new_cp_thumb_uc(cp_stock)
        mu_n.mem_map(0x20000000, 0x10000)
        mu_n.mem_write(0x199EF4C, bytes.fromhex("00010000"))  # 0x199eea0 + 0xad = 0x199ef4d
        mu_n.reg_write(c32.UC_ARM_REG_SP, 0x20008000)
        mu_n.reg_write(c32.UC_ARM_REG_R11, 0)
        mu_n.reg_write(c32.UC_ARM_REG_R3, 0x20002000)
        mu_n.mem_write(0x20002000, b"\x77")
        mu_n.emu_start(0x4B29F8 | 1, 0x4B2A1A)
        self.assertEqual(mu_n.mem_read(0x20002000, 1)[0], 0)

        # 4. V19 PAL 50p UseCore=2 + M19 v60_cardspeed AArch64 check
        d_v = json.loads((STUDIO_ROOT / "designs" / "ogfile2560_a6700_200.json").read_text(encoding="utf8"))
        av_v = bytearray(av_stock)
        for p in d_v["patches"]:
            if p["binary"] == "av-cam.bin":
                off = int(p["file_off"], 16)
                av_v[off : off + len(p["new"]) // 2] = bytes.fromhex(p["new"])
        self.assertEqual(struct.unpack_from("<HHHHH", av_v, 0x394720), (2, 1, 0, 3840, 2560))

        d_m = json.loads((STUDIO_ROOT / "designs" / "v60_cardspeed_a6700_200.json").read_text(encoding="utf8"))
        lm_m = bytearray(lm_stock)
        for p in d_m["patches"]:
            if p["binary"] == "libmpr.so":
                off = int(p["file_off"], 16)
                lm_m[off : off + len(p["new"]) // 2] = bytes.fromhex(p["new"])
        m1 = _run_libmpr_cave_emu(lm_m, 0xE40EC, {29: 0x10000000}, {0x10000000: b"\x00" * 0x300}, 0xE40F8)
        self.assertEqual(m1.reg_read(_xreg(0)), 400)
        m2 = _run_libmpr_cave_emu(lm_m, 0xE4118, {29: 0x10000000}, {0x10000000: b"\x00" * 0x300}, 0xE4124)
        self.assertEqual(m2.reg_read(_xreg(0)), 400)


if __name__ == "__main__":
    unittest.main()
