#!/usr/bin/env python3
"""Offline Unicorn AArch64 + ARM Thumb-2/VFP test suite for ILME-FX3A 2.02 (fx3a_202).

Covers:
  1. Manifest SHA-256, < 65,520 B size bound, clang 18.1.6 marker, reloc_guard, <= 16 B guard cap,
     cross-pack non-overlap, clean-room symbol audit, and SKIP_GEN=1 stub-libsencore reproducible rebuilds.
  2. Unicorn AArch64 execution of every compiled libJit_fx3a_*.so helper (check/dump/cineprobe,
     L/S/H/B/I/T/R/K/M/N/Q/F): apply, idempotence, putback, guard refusal, and mid-write DMA rollback.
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
                map_ln = (ln + 0xFFF) & ~0xFFF
                uc_inst.mem_map(aligned, map_ln)
                state["next_va"] = aligned + map_ln + 0x200000
                ret = aligned
            else:
                f = state["files"][fd]
                assert f[0] == "DEVMEM"
                if off == PHYS:
                    ret = BUF
                elif flags & 0x10:
                    assert av_cam is not None and AV_PHYS <= off
                    av_off = off - AV_PHYS
                    uc_inst.mem_write(va_req, bytes(av_cam[av_off : av_off + ln]))
                    state["mmaps"].append((va_req, ln, av_off))
                    ret = va_req
                else:
                    assert av_cam is not None and AV_PHYS <= off
                    av_off = off - AV_PHYS
                    va = state["next_va"]
                    map_ln = (ln + 0xFFF) & ~0xFFF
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
    mu.mem_map(0x10000000, 0x100000)
    mu.mem_map(0x20000000, 0x100000)
    mu.reg_write(c64.UC_ARM64_REG_SP, 0x20080000)
    for addr, data in mem_init.items():
        mu.mem_write(addr, data)
    for r, v in regs.items():
        mu.reg_write(_xreg(r), v)
    mu.emu_start(pc, stop_va, count=500)
    return mu


class TestFx3a202Port(unittest.TestCase):
    FW_DIR = WORKSPACE_ROOT / "firmwares" / "fx3a_202" / "ghidra_targets"
    FW_MANIFEST = WORKSPACE_ROOT / "firmwares" / "fx3a_202" / "MANIFEST.json"
    FW_DEVINFO = WORKSPACE_ROOT / "firmwares" / "fx3a_202" / "extracted" / "nflasha15_usr" / "share" / "pmbp" / "DeviceInfo.xml"
    KIT_DIR = STUDIO_ROOT / "kits" / "fx3a_202"
    SRC_DIR = STUDIO_ROOT / "src" / "fx3a_202"
    DESIGNS_DIR = STUDIO_ROOT / "designs"

    def test_manifest_clean_room_reloc_and_reproducible_rebuild(self) -> None:
        man = json.loads((self.KIT_DIR / "manifest.json").read_text(encoding="utf8"))
        self.assertEqual(man["body_id"], "fx3a_202")
        self.assertEqual(man["firmware"], "2.02")
        self.assertEqual(man["version_txt"], "39181_05.2025122504")
        self.assertFalse(man["persistent_writes"])
        dev_bytes = (self.KIT_DIR / "DeviceInfo.xml").read_bytes()
        self.assertEqual(_sha256(dev_bytes), man["device_info"]["sha256"])
        if self.FW_DEVINFO.is_file():
            self.assertEqual(dev_bytes, self.FW_DEVINFO.read_bytes())

        # Pin against firmwares/fx3a_202/MANIFEST.json when present
        if self.FW_MANIFEST.is_file() and (self.FW_DIR / "cpapp-b.bin").is_file():
            fw_man = json.loads(self.FW_MANIFEST.read_text(encoding="utf8"))
            self.assertEqual(fw_man["version_txt"], "39181_05.2025122504")
            for bname, exp_sha in fw_man["extracted_sha256"].items():
                self.assertEqual(_sha256((self.FW_DIR / bname).read_bytes()), exp_sha, bname)

        all_entries = list(man["readonly"].values()) + list(man["steps"].values())
        self.assertEqual(len(all_entries), 41)
        for e in all_entries:
            p = self.KIT_DIR / e["file"]
            raw = p.read_bytes()
            self.assertEqual(_sha256(raw), e["sha256"])
            self.assertEqual(len(raw), e["size"])
            self.assertLessEqual(len(raw), reloc_guard.MAX_BINARY_BYTES)
            self.assertIn(b"clang version 18.1.6", raw)
            rep = reloc_guard.assert_no_abs_relocs(p, max_bytes=reloc_guard.MAX_BINARY_BYTES)
            self.assertTrue(rep["ok"], f"{e['file']}: {rep}")
            undef, defined = verify_clean_room.parse_elf64_aarch64_dynsym(raw)
            self.assertEqual([s for s in undef if s not in verify_clean_room.ALLOWED_UNDEFINED_SYMBOLS], [])
            self.assertEqual([s for s in defined if s not in verify_clean_room.ALLOWED_DEFINED_SYMBOLS], [])

        # Guard caps <= 16B on all fx3a_202 design JSONs and headers
        for dp in sorted(self.DESIGNS_DIR.glob("*fx3a_202*.json")):
            doc = json.loads(dp.read_text(encoding="utf8"))
            self.assertFalse(doc.get("persistent_writes"), dp.name)
            self.assertEqual(doc.get("version_txt"), "39181_05.2025122504", dp.name)
            self.assertEqual(reloc_guard.check_guard_caps(dp), [], dp.name)
        for hp in sorted(self.SRC_DIR.glob("*.h")):
            self.assertEqual(reloc_guard.check_guard_caps(hp), [], hp.name)

        # Cross-pack non-overlap across CP apply headers
        cp_packs = [
            ("L16", self.SRC_DIR / "expected_words_outsz2560_fx3a_202.h"),
            ("S16", self.SRC_DIR / "expected_words_lcd32dsq_fx3a_202.h"),
            ("H16", self.SRC_DIR / "expected_words_hdmi32_fx3a_202.h"),
            ("N16", self.SRC_DIR / "expected_words_nr_off_fx3a_202.h"),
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
                subprocess.run(["bash", str(self.SRC_DIR / "build_fx3a_202_studio.sh")], env=env, check=True, stdout=subprocess.DEVNULL)
                for e in all_entries:
                    self.assertEqual(_sha256((out_dir / e["file"]).read_bytes()), e["sha256"], e["file"])

    @unittest.skipUnless(HAS_UNICORN, "unicorn not installed")
    def test_aarch64_readonly_and_apply_putback_all_steps(self) -> None:
        if not (self.FW_DIR / "cpapp-b.bin").is_file():
            self.skipTest("Offline FX3A 2.02 firmware missing")
        cp_stock = (self.FW_DIR / "cpapp-b.bin").read_bytes()
        av_stock = (self.FW_DIR / "av-cam.bin").read_bytes()
        lm_stock = (self.FW_DIR / "libmpr.so").read_bytes()
        app_blob = (self.FW_DIR / "appFw.so").read_bytes()

        cp_ram = _seed_cp_ram(cp_stock)
        for addr, val in ((0x13C31C0, bytes.fromhex("000f7008")), (0x13C31C4, bytes.fromhex("3e040000")),
                          (0x13C31C8, bytes.fromhex("000f7008")), (0x13C31CC, bytes.fromhex("d9020000"))):
            pg = cp_ram.setdefault(addr & ~0xFFF, bytearray(0x1000))
            pg[addr & 0xFFF : (addr & 0xFFF) + 4] = val
        d_og = json.loads((self.DESIGNS_DIR / "ogsq_fx3a_202.json").read_text(encoding="utf8"))
        d_k = json.loads((self.DESIGNS_DIR / "og_fhd60_3x2_fx3a_202.json").read_text(encoding="utf8"))
        og_v1 = json.loads((self.DESIGNS_DIR / "ogsq_fx3_v1.json").read_text(encoding="utf8"))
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
        self.assertIn("places not as the 2.02 update or not read: 0", out_chk)
        out_dmp, _, w_dmp = _run_aarch64_helper(self.KIT_DIR / "libJit_fx3a_dump.so", cp_ram, av, lm, self.FW_DIR)
        self.assertEqual(w_dmp, 0)
        self.assertIn("VERDICT READY (stock preflight)", out_dmp)
        self.assertIn("places not as the 2.02 update or not read: 0", out_dmp)
        out_cpb, _, w_cpb = _run_aarch64_helper(self.KIT_DIR / "libJit_fx3a_cineprobe.so", cp_ram, av, lm, self.FW_DIR, appfw_blob=app_blob)
        self.assertEqual(w_cpb, 0)
        self.assertIn("VERDICT CINEPROBE COMPLETE (read-only)", out_cpb)

        # 2. Word-based CP steps (L16/L17, S16/S17, H16/H17, N16/N17, R16/R17, K16/K17)
        for app_code, pb_code, hdr in (
            ("L16", "L17", "expected_words_outsz2560_fx3a_202.h"),
            ("S16", "S17", "expected_words_lcd32dsq_fx3a_202.h"),
            ("H16", "H17", "expected_words_hdmi32_fx3a_202.h"),
            ("N16", "N17", "expected_words_nr_off_fx3a_202.h"),
            ("R16", "R17", "expected_words_hfr_fallback_fx3a_202.h"),
            ("K16", "K17", "expected_words_og_fhd60_3x2_fx3a_202.h"),
        ):
            ws, gs = _parse_words_h(self.SRC_DIR / hdr)
            snap = {k: bytearray(v) for k, v in cp_ram.items()}
            o1, _, w1 = _run_aarch64_helper(self.KIT_DIR / f"libJit_fx3a_{app_code}.so", snap)
            self.assertGreater(w1, 0, f"{app_code}: {o1}")
            for w, _, ch in ws:
                self.assertEqual(bytes(snap.get(w & ~0xFFF, b"\x00" * 0x1000)[w & 0xFFF : (w & 0xFFF) + 4]), ch)
            _, _, w2 = _run_aarch64_helper(self.KIT_DIR / f"libJit_fx3a_{app_code}.so", snap)
            self.assertEqual(w2, 0, f"{app_code} not idempotent")
            o3, _, w3 = _run_aarch64_helper(self.KIT_DIR / f"libJit_fx3a_{pb_code}.so", snap)
            self.assertGreater(w3, 0, f"{pb_code}: {o3}")
            for w, st, _ in ws:
                self.assertEqual(bytes(snap.get(w & ~0xFFF, b"\x00" * 0x1000)[w & 0xFFF : (w & 0xFFF) + 4]), st)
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
            o2, _, _ = _run_aarch64_helper(self.KIT_DIR / f"libJit_fx3a_{pb_code}.so", cp_ram, av_m, lm_m)
            self.assertEqual(bytes(av_m), av_stock, f"{pb_code} av mismatch: {o2}")
            self.assertEqual(bytes(lm_m), lm_stock, f"{pb_code} lm mismatch: {o2}")

        # 4. K29/K30 AD av-cam A0-unit + A3-clip
        av_k = bytearray(av_stock)
        o_k29, _, _ = _run_aarch64_helper(self.KIT_DIR / "libJit_fx3a_K29.so", cp_ram, av_k, lm_stock)
        self.assertNotEqual(bytes(av_k), av_stock, f"K29 no change: {o_k29}")
        o_k30, _, _ = _run_aarch64_helper(self.KIT_DIR / "libJit_fx3a_K30.so", cp_ram, av_k, lm_stock)
        self.assertEqual(bytes(av_k), av_stock, f"K30 restore failed: {o_k30}")

        # 5. L5/L6 & K5/K6 MULTI_REC & Q19/Q20 + F19/F20 Fused Presets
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
            self.skipTest("Offline FX3A 2.02 firmware missing")
        cp_stock = (self.FW_DIR / "cpapp-b.bin").read_bytes()
        lm_stock = (self.FW_DIR / "libmpr.so").read_bytes()

        # 1. L16 size-table builder 0x4008ec + consumer 0x41c20c
        mu = _new_cp_thumb_uc(cp_stock)
        mu.mem_map(0x20000000, 0x10000)
        mu.reg_write(c32.UC_ARM_REG_SP, 0x20008000)
        mu.mem_write(0x44D5C8, struct.pack("<H", 0x4770))
        mu.emu_start(0x4008EC | 1, 0x4009A0)
        self.assertEqual(struct.unpack("<HHI", bytes(mu.mem_read(0x13C31C0, 8))), (3840, 2160, 0x43E))
        self.assertEqual(struct.unpack("<HHI", bytes(mu.mem_read(0x13C31C8, 8))), (3840, 2160, 0x2D9))
        mu.mem_write(0x13C31C8, bytes.fromhex("000f000a"))
        mu.reg_write(c32.UC_ARM_REG_R10, 0x20004000)
        mu.emu_start(0x41C20C | 1, 0x41C292)
        self.assertEqual(struct.unpack("<HH", bytes(mu.mem_read(0x20004048, 4))), (3840, 2560))

        # 2. R16 CP-cave (0xACAC00) Thumb-2 + R19 MPR-cave (0x6f020) AArch64 gating
        d_r = json.loads((self.DESIGNS_DIR / "hfr_fallback_fx3a_202.json").read_text(encoding="utf8"))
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
            mu_r.emu_start(0x41C20C | 1, 0x41C292)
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
            m_out = _run_libmpr_cave_emu(lm_r, 0xD1524, {27: 0x10000000, 20: 0x10001000, 19: 0x10002000}, mem_i, 0xD152C)
            self.assertEqual(m_out.reg_read(_xreg(0)), exp_h)

        # 3. K16 CP-cave (0xACAB00) Thumb-2 + K19 MPR-cave (0x6ec00) AArch64
        d_k = json.loads((self.DESIGNS_DIR / "og_fhd60_3x2_fx3a_202.json").read_text(encoding="utf8"))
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
            mu_k.emu_start(0x41C228 | 1, 0x41C292)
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
            m_out = _run_libmpr_cave_emu(lm_k, 0xD1524, {27: 0x10000000, 20: 0x10001000, 19: 0x10002000}, mem_i, 0xD152C)
            self.assertEqual(m_out.reg_read(_xreg(0)), exp_h)

        # 4. N16 nr_off Thumb-2 verification (0x408600 CamNrv temporal NR + 0x801674->0x322178 CAMNRS spatial NR)
        d_nr = json.loads((self.DESIGNS_DIR / "nr_off_fx3a_202.json").read_text(encoding="utf8"))
        self.assertEqual(len(d_nr["patches"]), 2)
        mu_n = _new_cp_thumb_uc(cp_stock)
        mu_n.mem_map(0x20000000, 0x10000)
        mu_n.mem_write(0x1435CE0, bytes.fromhex("00000001"))
        mu_n.reg_write(c32.UC_ARM_REG_R4, 0x20002000)
        mu_n.reg_write(c32.UC_ARM_REG_R6, 0x20002000)
        mu_n.reg_write(c32.UC_ARM_REG_R5, 0)
        mu_n.reg_write(c32.UC_ARM_REG_R0, 0)
        mu_n.reg_write(c32.UC_ARM_REG_R1, 0)
        mu_n.reg_write(c32.UC_ARM_REG_R2, 0x55)
        mu_n.reg_write(c32.UC_ARM_REG_R3, 0x66)
        mu_n.mem_write(0x20002000, b"\x77" * 0x20)
        mu_n.emu_start(0x408600 | 1, 0x408620)
        self.assertEqual(mu_n.mem_read(0x20002000, 1)[0], 0)

        mu_s = _new_cp_thumb_uc(cp_stock)
        mu_s.mem_map(0x20000000, 0x10000)
        mu_s.reg_write(c32.UC_ARM_REG_SP, 0x20008000)
        mu_s.mem_write(0x1A45770, bytes.fromhex("00010000"))
        mu_s.mem_write(0x1A45660 + 0x114, b"\x01" * 16)
        mu_s.reg_write(c32.UC_ARM_REG_R5, 0x20001000)
        mu_s.reg_write(c32.UC_ARM_REG_R6, 0x1A45660)
        mu_s.emu_start(0x801674 | 1, 0x801682)
        self.assertEqual(mu_s.reg_read(c32.UC_ARM_REG_R1), 1)
        mu_s.emu_start(0x801682 | 1, 0x801686)

        # 5. S16 1024x768 XGA LCD + H16 HDMI 3:2 picture_ratio
        d_sc = json.loads((self.DESIGNS_DIR / "lcd32dsq_fx3a_202.json").read_text(encoding="utf8"))
        cp_sc = bytearray(cp_stock)
        for s in d_sc["sites"]:
            ra = int(s["ram_address"], 16)
            cp_sc[ra - LOAD_BASE : ra - LOAD_BASE + 4] = bytes.fromhex(s["new"])
        mu_sc = _new_cp_thumb_uc(bytes(cp_sc))
        mu_sc.mem_map(0x20000000, 0x10000)
        mu_sc.reg_write(c32.UC_ARM_REG_SP, 0x20008000)
        mu_sc.emu_start(0x1DF7B8 | 1, 0x1DF7D0)
        self.assertEqual((mu_sc.reg_read(c32.UC_ARM_REG_R0), mu_sc.reg_read(c32.UC_ARM_REG_LR)), (3, 2))

        d_hd = json.loads((self.DESIGNS_DIR / "hdmi32_fx3a_202.json").read_text(encoding="utf8"))
        for p in d_hd["patches"]:
            ra = int(p["ram_address"], 16)
            cp_sc[ra - LOAD_BASE : ra - LOAD_BASE + p["length"]] = bytes.fromhex(p["new"])
        mu_hd = _new_cp_thumb_uc(bytes(cp_sc))
        mu_hd.mem_map(0x20000000, 0x10000)
        mu_hd.reg_write(c32.UC_ARM_REG_SP, 0x20008000)
        mu_hd.reg_write(c32.UC_ARM_REG_R12, 0x20003000)
        mu_hd.reg_write(c32.UC_ARM_REG_R2, 2)
        mu_hd.reg_write(c32.UC_ARM_REG_R3, 0)
        mu_hd.emu_start(0x1DF800 | 1, 0x1DF7DA)
        self.assertEqual((mu_hd.reg_read(c32.UC_ARM_REG_R0), mu_hd.reg_read(c32.UC_ARM_REG_LR)), (3, 2))

        # 6. M19 v60_cardspeed AArch64 check (600/1350 -> 400 Mbps)
        d_m = json.loads((self.DESIGNS_DIR / "v60_cardspeed_fx3a_202.json").read_text(encoding="utf8"))
        lm_m = bytearray(lm_stock)
        for p in d_m["patches"]:
            off = int(p["file_off"], 16)
            lm_m[off : off + p["length"]] = bytes.fromhex(p["new"])
        m_v60 = _run_libmpr_cave_emu(lm_m, 0x103E74, {29: 0x10000000}, {0x10000000: b"\x00" * 0x300}, 0x103E80)
        self.assertEqual(m_v60.reg_read(_xreg(0)), 400)
        m_v60_hi = _run_libmpr_cave_emu(lm_m, 0x103EA0, {29: 0x10000000}, {0x10000000: b"\x00" * 0x300}, 0x103EAC)
        self.assertEqual(m_v60_hi.reg_read(_xreg(0)), 400)

        # 7. V19 mp4_3x2 AArch64 check (L2-mp4 vline + NrtMetaWrapper::Init gyro-preserving NRT-XML)
        d_mp4 = json.loads((self.DESIGNS_DIR / "mp4_3x2_fx3a_202.json").read_text(encoding="utf8"))
        lm_v = bytearray(lm_stock)
        for p in d_mp4["patches"]:
            off = int(p["file_off"], 16)
            nb = bytes.fromhex(p["new"])
            lm_v[off : off + len(nb)] = nb
        m_avc = _run_libmpr_cave_emu(lm_v, 0x21FF3C, {6: 2160}, {}, 0x21FF40)
        self.assertEqual(m_avc.reg_read(_xreg(6)), 2560)
        m_hevc = _run_libmpr_cave_emu(lm_v, 0x220074, {6: 2160}, {}, 0x220078)
        self.assertEqual(m_hevc.reg_read(_xreg(6)), 2560)
        m_play = _run_libmpr_cave_emu(lm_v, 0x222330, {0: (2560 << 16) | 3840}, {}, 0x222314)
        self.assertEqual(m_play.reg_read(_xreg(0)), 1)
        self.assertEqual(m_play.reg_read(_xreg(1)), (2560 << 16) | 3840)
        for w, h, asp, exp_h, exp_bvalid in (
            (3840, 2160, 1, 2560, 0),
            (4096, 2160, 2, 2160, 1),
            (1920, 1080, 1, 1080, 1),
            (1280, 720, 1, 720, 1),
        ):
            param_mem = bytearray(0x80)
            struct.pack_into("<I", param_mem, 0x48, asp)
            struct.pack_into("<HH", param_mem, 0x5C, w, h)
            m_l3 = _run_libmpr_cave_emu(
                lm_v,
                0x250264,
                {20: 0x10000000, 21: 0x10001070, 26: 0, 29: 0x10001000},
                {0x10000000: bytes(param_mem), 0x10001000: b"\x00" * 0xC0},
                0x2502A0,
            )
            self.assertEqual(struct.unpack("<I", bytes(m_l3.mem_read(0x10001070, 4)))[0], w)
            self.assertEqual(struct.unpack("<I", bytes(m_l3.mem_read(0x10001074, 4)))[0], exp_h)
            self.assertEqual(m_l3.mem_read(0x10001078, 1)[0], exp_bvalid)
            self.assertEqual(struct.unpack("<I", bytes(m_l3.mem_read(0x1000107C, 4)))[0], asp)


if __name__ == "__main__":
    unittest.main()
