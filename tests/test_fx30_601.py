#!/usr/bin/env python3
"""Offline Unicorn AArch64 + ARM Thumb-2 + CLI test suite for ILME-FX30 6.01 (fx30_601)."""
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


TESTS_DIR = Path(__file__).resolve().parent
STUDIO_ROOT = TESTS_DIR.parent
WORKSPACE_ROOT = STUDIO_ROOT.parent

sys.path.insert(0, str(STUDIO_ROOT / "src" / "common"))
sys.path.insert(0, str(STUDIO_ROOT / "scripts"))
sys.path.insert(0, str(STUDIO_ROOT / "cli"))
import reloc_guard  # noqa: E402
import studio_cli  # noqa: E402
import verify_clean_room  # noqa: E402
import verify_reproducible_build  # noqa: E402

LOAD_BASE = 0x108000
RECS = 0x20D93A4
REC_SZ = 0x160
IMAGER = 0x13BD0D8
CTRL_DRVPARAM = 0x690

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


def _has_zig() -> bool:
    if shutil.which("zig"):
        return True
    try:
        import ziglang  # noqa: F401
        return True
    except ImportError:
        return False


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
    """Load an AArch64 libJit_fx30_*.so into Unicorn and run its constructor cleanly."""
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
                    if flags & 0x10:  # MAP_FIXED inside an anonymous reservation
                        va = va_req
                        uc_inst.mem_write(va, bytes(av_cam[av_off : av_off + ln]))
                    else:
                        va = state["next_va"]
                        map_ln = ((ln + 0xFFF) & ~0xFFF)
                        uc_inst.mem_map(va, map_ln)
                        uc_inst.mem_write(va, bytes(av_cam[av_off : av_off + ln]))
                        state["next_va"] += map_ln + 0x10000
                    state["mmaps"].append((va, ln, av_off))
                    ret = va
        elif nr == 215:  # munmap
            va_u, ln_u = a[0], a[1]
            kept_maps = []
            for mva, mln, av_off in state["mmaps"]:
                if va_u <= mva and mva + mln <= va_u + ln_u:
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


class TestFx30601(unittest.TestCase):
    FW_DIR = WORKSPACE_ROOT / "firmwares" / "fx30" / "ghidra_targets"
    KIT_DIR = STUDIO_ROOT / "kits" / "fx30_601"
    SRC_DIR = STUDIO_ROOT / "src" / "fx30_601"
    DESIGNS_DIR = STUDIO_ROOT / "designs"

    def test_manifest_pins_sizes_relocs_and_disjointness(self) -> None:
        man = json.loads((self.KIT_DIR / "manifest.json").read_text(encoding="utf8"))
        self.assertEqual(man["body_id"], "fx30_601")
        self.assertEqual(man["version_txt"], "31182_15.2025122501")
        self.assertFalse(man["persistent_writes"])

        di = self.KIT_DIR / man["device_info"]["file"]
        self.assertEqual(_sha256(di.read_bytes()), man["device_info"]["sha256"])

        all_helpers = list(man["readonly"].values()) + list(man["steps"].values())
        self.assertEqual(len(all_helpers), 27)
        self.assertNotIn("og_57k", man["packs"])
        for step_code in ("K5", "K6", "K16", "K17", "K19", "K20"):
            self.assertNotIn(step_code, man["steps"])
        for info in all_helpers:
            p = self.KIT_DIR / info["file"]
            raw = p.read_bytes()
            self.assertEqual(_sha256(raw), info["sha256"], info["file"])
            self.assertEqual(len(raw), info["size"], info["file"])
            self.assertLessEqual(len(raw), 65520, info["file"])
            self.assertIn(b"clang version 18.1.6", raw, info["file"])
            rep = reloc_guard.assert_no_abs_relocs(p, max_bytes=reloc_guard.MAX_BINARY_BYTES)
            self.assertTrue(rep["ok"], f"{info['file']}: {rep}")

        # Guard caps <= 16B on all fx30_601 design JSONs and word headers
        for dp in sorted(self.DESIGNS_DIR.glob("*fx30_601*.json")):
            obj = json.loads(dp.read_text(encoding="utf8"))
            for g in obj.get("guards", []):
                ln = len(g["bytes"]) // 2
                self.assertTrue(0 < ln <= 16, f"{dp.name} guard len {ln}")

        # Word-disjointness across orthogonal CP packs (L16, S16, H16, N16)
        cp_word_sets = []
        for hdr_name in (
            "expected_words_outsz2560_fx30_601.h",
            "expected_words_lcdfill_fx30_601.h",
            "expected_words_hdmi32_fx30_601.h",
            "expected_words_nr_off_fx30_601.h",
        ):
            ws, gs = _parse_words_h(self.SRC_DIR / hdr_name)
            w_set = {w for w, _, _ in ws}
            for prev_name, prev_set in cp_word_sets:
                self.assertEqual(w_set & prev_set, set(), f"overlap between {hdr_name} and {prev_name}")
            for ga, gb in gs:
                self.assertLessEqual(len(gb), 16)
            cp_word_sets.append((hdr_name, w_set))

        # Clean-room audit passes with zero violations
        cr = verify_clean_room.verify_clean_room(STUDIO_ROOT)
        self.assertTrue(cr["ok"], cr)

    def test_cli_plans_usb_mapping_and_mock_workflows(self) -> None:
        self.assertEqual(studio_cli._map_sony_usb_product("ILME-FX30"), ("fx30_601", False, None))
        self.assertEqual(studio_cli._map_sony_usb_product("FX30"), ("fx30_601", False, None))

        bodies = studio_cli._load_manifests()
        self.assertIn("fx30_601", bodies)
        _, man = bodies["fx30_601"]

        # Core Open Gate omits DMM step (stock 0x57f fits 5952x3968)
        steps_core, active_core = studio_cli.resolve_pack_plan(man, "apply", "mp4_3x2,screen_3x2")
        self.assertEqual(steps_core, ["L5", "L16", "V19", "S16"])
        self.assertEqual(active_core, ["core_open_gate", "mp4_3x2", "screen_3x2"])

        # Standalone fhd60_oversample mutual exclusion (og_57k intentionally omitted — CamShadow NVRAM K16 hazard)
        with self.assertRaises(ValueError):
            studio_cli.resolve_pack_plan(man, "apply", "fhd60_oversample,mp4_3x2")
        with self.assertRaises(ValueError):
            studio_cli.resolve_pack_plan(man, "apply", "og_57k")

        steps_os, active_os = studio_cli.resolve_pack_plan(man, "apply", "fhd60_oversample")
        self.assertEqual(steps_os, ["G16"])
        self.assertEqual(active_os, ["fhd60_oversample"])
        put_os, _ = studio_cli.resolve_pack_plan(man, "putback", None, saved_active_packs=["fhd60_oversample"])
        self.assertEqual(put_os, ["G17"])

        # Mock-camera end-to-end express apply/putback & optional pack apply
        with tempfile.TemporaryDirectory() as tmp:
            rc_pre, pre = studio_cli.cmd_preflight("fx30_601", "stock", Path(tmp), False)
            self.assertEqual(rc_pre, 0, pre)
            rc_exp, exp = studio_cli.cmd_express_apply("fx30_601", "mp4_3x2,screen_3x2", "stock", Path(tmp), False)
            self.assertEqual(rc_exp, 0, exp)
            self.assertEqual(exp["steps_run"], ["Q19"])
            rc_epb, epb = studio_cli.cmd_express_putback("fx30_601", "mp4_3x2,screen_3x2", None, Path(tmp), False)
            self.assertEqual(rc_epb, 0, epb)
            self.assertEqual(epb["steps_run"], ["Q20"])

        with tempfile.TemporaryDirectory() as tmp2:
            studio_cli.cmd_preflight("fx30_601", "stock", Path(tmp2), False)
            rc_app, app = studio_cli.cmd_apply(
                "fx30_601",
                "mp4_3x2,screen_3x2,hdmi32,fx30_playback,xavc_si,v60_cardspeed,nr_off",
                Path(tmp2),
                False,
            )
            self.assertEqual(rc_app, 0, app)
            self.assertEqual(app["steps_run"], ["L5", "L16", "V19", "H16", "I19", "M19", "N16", "S16", "P29"])

    @unittest.skipUnless(_has_zig(), "zig/ziglang not installed")
    def test_reproducible_skip_gen_build_fx30(self) -> None:
        man = json.loads((self.KIT_DIR / "manifest.json").read_text(encoding="utf8"))
        with tempfile.TemporaryDirectory() as td:
            tpath = Path(td)
            stub_so = verify_reproducible_build.build_stub_sencore(sys.executable, tpath)
            out_dir = tpath / "kit_out"
            env = os.environ.copy()
            env.update({
                "KIT_OUT_DIR": str(out_dir),
                "SKIP_GEN": "1",
                "SKIP_EMIT_MANIFEST": "1",
                "SEN_SO_PATH": str(stub_so),
                "ZIG_PY": sys.executable,
            })
            subprocess.run(["bash", str(self.SRC_DIR / "build_fx30_studio.sh")], env=env, check=True, stdout=subprocess.DEVNULL)
            for info in list(man["readonly"].values()) + list(man["steps"].values()):
                rebuilt = (out_dir / info["file"]).read_bytes()
                self.assertEqual(_sha256(rebuilt), info["sha256"], f"non-reproducible {info['file']}")

    @unittest.skipUnless(
        HAS_UNICORN and (WORKSPACE_ROOT / "firmwares" / "fx30" / "ghidra_targets" / "cpapp-b.bin").is_file(),
        "FX30 6.01 firmware or Unicorn not available",
    )
    def test_unicorn_all_helpers_and_guards(self) -> None:
        cp_stock = (self.FW_DIR / "cpapp-b.bin").read_bytes()
        av_stock = (self.FW_DIR / "av-cam.bin").read_bytes()
        lm_stock = (self.FW_DIR / "libmpr.so").read_bytes()
        app_blob = (self.FW_DIR / "appFw.so").read_bytes()

        cp_ram = _seed_cp_ram(cp_stock)

        def write_cp_u32(addr: int, val: int) -> None:
            pg = cp_ram.setdefault(addr & ~0xFFF, bytearray(0x1000))
            struct.pack_into("<I", pg, addr & 0xFFF, val)

        # Seed outsz runtime BSS (including guards)
        for addr, val in (
            (0x155D43C, bytes.fromhex("000f7008")),
            (0x155D440, bytes.fromhex("3e040000")),
            (0x155D444, bytes.fromhex("000f7008")),
            (0x155D448, bytes.fromhex("d9020000")),
        ):
            pg = cp_ram.setdefault(addr & ~0xFFF, bytearray(0x1000))
            pg[addr & 0xFFF : (addr & 0xFFF) + 4] = val

        # Seed IMAGER -> ctrl -> CTRL_DRVPARAM(+0x690) -> obj -> 5 NTSC stored records
        d_og = json.loads((self.DESIGNS_DIR / "ogsq_fx30_601.json").read_text(encoding="utf8"))
        ctrl_va, obj_va, ids_va = 0x29D0000, 0x29D1000, 0x29D2000
        write_cp_u32(IMAGER, ctrl_va)
        write_cp_u32(ctrl_va + CTRL_DRVPARAM, obj_va)
        write_cp_u32(obj_va + 4, 31)
        write_cp_u32(obj_va + 8, ids_va)
        write_cp_u32(obj_va + 0x10, RECS)
        for m, sr in d_og["stored_records"].items():
            mid = int(m, 16)
            idx = sr["index"]
            write_cp_u32(ids_va + 4 * idx, mid)
            raw = bytes.fromhex(sr["ntsc"]["stock"])
            for b_i, b_v in enumerate(raw):
                ra = RECS + idx * REC_SZ + b_i
                cp_ram.setdefault(ra & ~0xFFF, bytearray(0x1000))[ra & 0xFFF] = b_v

        av = bytearray(av_stock)
        lm = bytearray(lm_stock)

        # 1. Read-only helpers on stock
        out_chk, _, w_chk = _run_aarch64_helper(self.KIT_DIR / "libJit_fx30_check.so", cp_ram, av, lm, self.FW_DIR, appfw_blob=app_blob)
        self.assertEqual(w_chk, 0)
        self.assertIn("VERDICT READY (stock preflight)", out_chk)
        self.assertIn("places not as the 6.01 update or not read: 0", out_chk)

        out_dmp, _, w_dmp = _run_aarch64_helper(self.KIT_DIR / "libJit_fx30_dump.so", cp_ram, av, lm, self.FW_DIR, appfw_blob=app_blob)
        self.assertEqual(w_dmp, 0)
        self.assertIn("VERDICT READY (stock preflight)", out_dmp)

        out_cpb, _, w_cpb = _run_aarch64_helper(self.KIT_DIR / "libJit_fx30_cineprobe.so", cp_ram, av, lm, self.FW_DIR, appfw_blob=app_blob)
        self.assertEqual(w_cpb, 0)
        self.assertIn("VERDICT CINEPROBE COMPLETE (read-only)", out_cpb)

        # 2. Sensor MULTI_REC steps L5/L6
        snap = {k: bytearray(v) for k, v in cp_ram.items()}
        o_a, _, w_a = _run_aarch64_helper(self.KIT_DIR / "libJit_fx30_L5.so", snap)
        self.assertEqual(w_a, 14, o_a)
        o_b, _, w_b = _run_aarch64_helper(self.KIT_DIR / "libJit_fx30_L6.so", snap)
        self.assertEqual(w_b, 14, o_b)

        # 3. Standalone fhd60_oversample G16/G17 + guard refusal when Open Gate L5 is active
        snap_g = {k: bytearray(v) for k, v in cp_ram.items()}
        o_g16, _, w_g16 = _run_aarch64_helper(self.KIT_DIR / "libJit_fx30_G16.so", snap_g)
        self.assertEqual(w_g16, 4, o_g16)
        o_g17, _, w_g17 = _run_aarch64_helper(self.KIT_DIR / "libJit_fx30_G17.so", snap_g)
        self.assertEqual(w_g17, 4, o_g17)

        snap_og = {k: bytearray(v) for k, v in cp_ram.items()}
        _run_aarch64_helper(self.KIT_DIR / "libJit_fx30_L5.so", snap_og)
        o_ref, _, w_ref = _run_aarch64_helper(self.KIT_DIR / "libJit_fx30_G16.so", snap_og)
        self.assertEqual(w_ref, 0, o_ref)
        self.assertIn("not as expected; nothing is written", o_ref.lower())

        # 4. Word-patch pairs L16/L17, S16/S17, H16/H17, N16/N17 + mid-write rollback
        for app_c, pb_c, hdr in (
            ("L16", "L17", "expected_words_outsz2560_fx30_601.h"),
            ("S16", "S17", "expected_words_lcdfill_fx30_601.h"),
            ("H16", "H17", "expected_words_hdmi32_fx30_601.h"),
            ("N16", "N17", "expected_words_nr_off_fx30_601.h"),
        ):
            ws, _ = _parse_words_h(self.SRC_DIR / hdr)
            snap = {k: bytearray(v) for k, v in cp_ram.items()}
            o1, _, w1 = _run_aarch64_helper(self.KIT_DIR / f"libJit_fx30_{app_c}.so", snap)
            self.assertEqual(w1, len(ws), o1)
            o_id, _, w_id = _run_aarch64_helper(self.KIT_DIR / f"libJit_fx30_{app_c}.so", snap)
            self.assertEqual(w_id, 0, o_id)
            o2, _, w2 = _run_aarch64_helper(self.KIT_DIR / f"libJit_fx30_{pb_c}.so", snap)
            self.assertEqual(w2, len(ws), o2)

        snap_rb = {k: bytearray(v) for k, v in cp_ram.items()}
        o_rb, _, _ = _run_aarch64_helper(self.KIT_DIR / "libJit_fx30_H16.so", snap_rb, fail_on_dma_write=3)
        self.assertIn("put back", o_rb)
        self.assertEqual(snap_rb[0x1E3000], cp_ram[0x1E3000])

        # 5. MP pairs L19/L20, V19/V20, I19/I20, M19/M20 (plus layered V19 + I19 + M19)
        for app_c, pb_c in (("L19", "L20"), ("V19", "V20"), ("M19", "M20")):
            av_m, lm_m = bytearray(av_stock), bytearray(lm_stock)
            oa, _, _ = _run_aarch64_helper(self.KIT_DIR / f"libJit_fx30_{app_c}.so", cp_ram, av_m, lm_m)
            self.assertIn("DONE:", oa)
            self.assertTrue((bytes(av_m) != av_stock) or (bytes(lm_m) != lm_stock))
            op, _, _ = _run_aarch64_helper(self.KIT_DIR / f"libJit_fx30_{pb_c}.so", cp_ram, av_m, lm_m)
            self.assertIn("DONE:", op)
            self.assertEqual(bytes(av_m), av_stock)
            self.assertEqual(bytes(lm_m), lm_stock)

        av_layer, lm_layer = bytearray(av_stock), bytearray(lm_stock)
        for st in ("V19", "I19", "M19"):
            ol, _, _ = _run_aarch64_helper(self.KIT_DIR / f"libJit_fx30_{st}.so", cp_ram, av_layer, lm_layer)
            self.assertIn("DONE:", ol)
        for st in ("M20", "I20", "V20"):
            ol, _, _ = _run_aarch64_helper(self.KIT_DIR / f"libJit_fx30_{st}.so", cp_ram, av_layer, lm_layer)
            self.assertIn("DONE:", ol)
        self.assertEqual(bytes(av_layer), av_stock)
        self.assertEqual(bytes(lm_layer), lm_stock)

        # 6. P29/P30 multi-page avdec32 playback patch (7 code pages + data page)
        av_p = bytearray(av_stock)
        op29, _, _ = _run_aarch64_helper(self.KIT_DIR / "libJit_fx30_P29.so", cp_ram, av_p, lm_stock)
        self.assertIn("DONE: every site holds the target bytes", op29)
        self.assertNotEqual(bytes(av_p), av_stock)
        op30, _, _ = _run_aarch64_helper(self.KIT_DIR / "libJit_fx30_P30.so", cp_ram, av_p, lm_stock)
        self.assertIn("DONE: every site holds the target bytes", op30)
        self.assertEqual(bytes(av_p), av_stock)

        # 7. Fused Q19/Q20 end-to-end with check
        snap_q = {k: bytearray(v) for k, v in cp_ram.items()}
        av_q, lm_q = bytearray(av_stock), bytearray(lm_stock)
        oq19, _, wq19 = _run_aarch64_helper(self.KIT_DIR / "libJit_fx30_Q19.so", snap_q, av_q, lm_q, self.FW_DIR)
        self.assertIn("DONE: every site holds the target bytes (fused safe_daily_fx30_601)", oq19)
        self.assertGreater(wq19, 0)
        ochk_q, _, _ = _run_aarch64_helper(self.KIT_DIR / "libJit_fx30_check.so", snap_q, av_q, lm_q, self.FW_DIR, appfw_blob=app_blob)
        self.assertIn("VERDICT READY (open gate applied)", ochk_q)
        oq20, _, _ = _run_aarch64_helper(self.KIT_DIR / "libJit_fx30_Q20.so", snap_q, av_q, lm_q, self.FW_DIR)
        self.assertIn("DONE: every site holds the target bytes (fused safe_daily_fx30_601)", oq20)
        ochk_rst, _, _ = _run_aarch64_helper(self.KIT_DIR / "libJit_fx30_check.so", snap_q, av_q, lm_q, self.FW_DIR, appfw_blob=app_blob)
        self.assertIn("VERDICT READY (stock preflight)", ochk_rst)
        self.assertEqual(bytes(av_q), av_stock)
        self.assertEqual(bytes(lm_q), lm_stock)

    @unittest.skipUnless(
        HAS_UNICORN and (WORKSPACE_ROOT / "firmwares" / "fx30" / "ghidra_targets" / "cpapp-b.bin").is_file(),
        "FX30 6.01 firmware or Unicorn not available",
    )
    def test_unicorn_functional_fx30_firmware_paths(self) -> None:
        cp_stock = (self.FW_DIR / "cpapp-b.bin").read_bytes()
        av_stock = (self.FW_DIR / "av-cam.bin").read_bytes()
        lm_stock = (self.FW_DIR / "libmpr.so").read_bytes()

        # 1. H16 hdmi32 Thumb-2 picture_ratio (0x1e3024) & hdmi_desqueeze_ratio (0x1e33a8)
        d_hd = json.loads((self.DESIGNS_DIR / "hdmi32_fx30_601.json").read_text(encoding="utf8"))
        cp_hd = bytearray(cp_stock)
        for p in d_hd["patches"]:
            a = int(p["ram_address"], 16)
            cp_hd[a - LOAD_BASE : a - LOAD_BASE + len(p["new"]) // 2] = bytes.fromhex(p["new"])

        mu_h = _new_cp_thumb_uc(bytes(cp_hd))
        mu_h.mem_map(0x20000000, 0x100000)
        sp_h, out_r, stop_h = 0x20080000, 0x20081000, 0x20090000
        mu_h.mem_write(out_r, b"\xee" * 8)
        mu_h.mem_write(sp_h, struct.pack("<II", 2, out_r))
        mu_h.reg_write(c32.UC_ARM_REG_SP, sp_h)
        mu_h.reg_write(c32.UC_ARM_REG_R0, 0)
        mu_h.reg_write(c32.UC_ARM_REG_R1, (1080 << 16) | 1920)
        mu_h.reg_write(c32.UC_ARM_REG_R2, 1)
        mu_h.reg_write(c32.UC_ARM_REG_R3, 1)
        mu_h.reg_write(c32.UC_ARM_REG_LR, stop_h | 1)
        mu_h.emu_start(0x1E3024 | 1, stop_h, count=400)
        self.assertEqual(mu_h.reg_read(c32.UC_ARM_REG_PC), stop_h)
        self.assertEqual(mu_h.reg_read(c32.UC_ARM_REG_SP), sp_h)
        self.assertEqual(struct.unpack("<HHHH", bytes(mu_h.mem_read(out_r, 8))), (150, 0, 1620, 1080))

        # 1b. H16 hdmi_desqueeze_ratio (0x1e33a8) Thumb-2 epilogue & strict PC == stop / balanced SP
        def call_hdsq(img: bytes, dsq: int, asp1: int, asp2: int, w: int, h: int, stride: int = 0) -> tuple[int, int, int, int]:
            mu_d = _new_cp_thumb_uc(img)
            mu_d.mem_map(0x20000000, 0x100000)
            stub_d, vt_d, obj_d, dsq_val, stop_d = 0x20004000, 0x20005000, 0x20005800, 0x20005C00, 0x20090000
            mu_d.mem_write(stop_d, b"\x00\xbf\x00\xbf")
            mu_d.mem_write(dsq_val, bytes([dsq, 0, 0, 0]))
            mu_d.mem_write(obj_d, struct.pack("<I", vt_d))
            for vt_off, stub_off in ((0x758, 0x00), (0x468, 0x10), (0x428, 0x20), (0x698, 0x30)):
                mu_d.mem_write(vt_d + vt_off, struct.pack("<I", (stub_d + stub_off) | 1))
                mu_d.mem_write(stub_d + stub_off, b"\x70\x47")

            def hook_d(uc_i, addr, _sz, _ud):
                if addr == stub_d + 0x00:
                    uc_i.reg_write(c32.UC_ARM_REG_R0, dsq_val)
                elif addr == stub_d + 0x10:
                    uc_i.reg_write(c32.UC_ARM_REG_R0, asp1)
                elif addr == stub_d + 0x20:
                    uc_i.reg_write(c32.UC_ARM_REG_R0, asp2)
                elif addr == stub_d + 0x30:
                    uc_i.reg_write(c32.UC_ARM_REG_R0, stride)

            mu_d.hook_add(uc.UC_HOOK_CODE, hook_d, begin=stub_d, end=stub_d + 0x40)
            sp_d, out_d = 0x20080000, 0x20081000
            mu_d.mem_write(out_d, struct.pack("<4H", 0, 0, w, h))
            mu_d.mem_write(sp_d, struct.pack("<I", obj_d))
            mu_d.reg_write(c32.UC_ARM_REG_SP, sp_d)
            mu_d.reg_write(c32.UC_ARM_REG_R0, 0)
            mu_d.reg_write(c32.UC_ARM_REG_R1, 0)
            mu_d.reg_write(c32.UC_ARM_REG_R2, (h << 16) | w)
            mu_d.reg_write(c32.UC_ARM_REG_R3, out_d)
            mu_d.reg_write(c32.UC_ARM_REG_LR, stop_d | 1)
            mu_d.emu_start(0x1E33A8 | 1, stop_d, count=500)
            self.assertEqual(mu_d.reg_read(c32.UC_ARM_REG_PC), stop_d, f"hdmi_desqueeze_ratio hung for dsq={dsq}")
            self.assertEqual(mu_d.reg_read(c32.UC_ARM_REG_SP), sp_d, f"hdmi_desqueeze_ratio SP unbalanced for dsq={dsq}")
            return struct.unpack("<4H", bytes(mu_d.mem_read(out_d, 8)))

        for dsq, exp_st, exp_nw in ((1, 832, 984), (2, 720, 852), (3, 656, 776), (4, 720, 640)):
            self.assertEqual(call_hdsq(cp_stock, dsq, 10, 2, 1920, 1080)[3], exp_st)
            r_nw = call_hdsq(bytes(cp_hd), dsq, 10, 2, 1920, 1080)
            self.assertEqual(r_nw[3], exp_nw)
            self.assertEqual(r_nw[1], (1080 - exp_nw) >> 1)
        for dsq, exp_nw in ((1, 1968), (2, 1708), (3, 1552), (4, 1280)):
            self.assertEqual(call_hdsq(bytes(cp_hd), dsq, 10, 2, 3840, 2160)[3], exp_nw)
        self.assertEqual(call_hdsq(bytes(cp_hd), 2, 10, 2, 1920, 1080, stride=8)[3], 856)
        self.assertEqual(call_hdsq(bytes(cp_hd), 0, 10, 2, 1920, 1080), (0, 0, 1920, 1080))
        self.assertEqual(call_hdsq(bytes(cp_hd), 2, 10, 5, 1920, 1080), call_hdsq(cp_stock, 2, 10, 5, 1920, 1080))

        # 2. G16 fhd60_oversample Thumb-2 RecGetMode (0x46bd9c) & LiveGetMode (0xa7c2b8)
        d_os = json.loads((self.DESIGNS_DIR / "fhd60_oversample_fx30_601.json").read_text(encoding="utf8"))
        cp_os = bytearray(cp_stock)
        for s in d_os["sites"]:
            a = int(s["ram_address"], 16)
            cp_os[a - LOAD_BASE : a - LOAD_BASE + 4] = bytes.fromhex(s["new"])
        mu_g = _new_cp_thumb_uc(bytes(cp_os))
        mu_g.mem_map(0x20000000, 0x10000)
        mu_g.reg_write(c32.UC_ARM_REG_R1, 0xBEEF)
        mu_g.reg_write(c32.UC_ARM_REG_R6, 0xBEEF)
        mu_g.emu_start(0x46BD9C | 1, 0x46BDA4)
        self.assertEqual((mu_g.reg_read(c32.UC_ARM_REG_R6), mu_g.reg_read(c32.UC_ARM_REG_R1)), (0x820, 0x820))

        # 3. V19 libmpr.so branchless guarded NrtMetaWrapper::Init (0x250290..0x2502cc)
        d_mp4 = json.loads((self.DESIGNS_DIR / "mp4_3x2_fx30_601.json").read_text(encoding="utf8"))
        lm_v = bytearray(lm_stock)
        for p in d_mp4["patches"]:
            off = int(p["file_off"], 16)
            lm_v[off : off + len(p["new"]) // 2] = bytes.fromhex(p["new"])

        for w_in, h_in, asp_in, want_h, want_valid in (
            (3840, 2160, 1, 2560, 0),
            (1920, 1080, 1, 1080, 1),
            (4096, 2160, 2, 2160, 1),
        ):
            in_buf = bytearray(0x80)
            struct.pack_into("<I", in_buf, 0x48, asp_in)
            struct.pack_into("<HH", in_buf, 0x5C, w_in, h_in)
            mem_nrt = {
                0x10000000: bytes(in_buf),
                0x10001000: b"\x00" * 0xC0,
            }
            m_nrt = _run_libmpr_emu(
                lm_v,
                0x250290,
                {0: 0x10001098, 20: 0x10000000, 21: 0x10001070, 22: 0x10002000, 29: 0x10001000},
                mem_nrt,
                0x2502CC,
            )
            out_obj = bytes(m_nrt.mem_read(0x10001000, 0xB0))
            self.assertEqual(struct.unpack_from("<I", out_obj, 0x74)[0], want_h)
            self.assertEqual(struct.unpack_from("<I", out_obj, 0x78)[0], want_valid)

        # 4. P29 av-cam.bin get_aspect_ratio (0x23e0c0) -> 1 (3:2)
        d_ad = json.loads((self.DESIGNS_DIR / "avdec32_fx30_601.json").read_text(encoding="utf8"))
        av_p = bytearray(av_stock)
        for s in d_ad["code_sites"]:
            o = int(s["file_off"], 16)
            av_p[o : o + 4] = bytes.fromhex(s["new"])
        mu_p = uc.Uc(uc.UC_ARCH_ARM64, uc.UC_MODE_ARM)
        mu_p.mem_map(0x200000, 0x40000)
        mu_p.mem_write(0x200000, bytes(av_p[0x200000:0x240000]))
        mu_p.mem_map(0x20000000, 0x10000)
        mu_p.reg_write(c64.UC_ARM64_REG_SP, 0x20008000)
        mu_p.reg_write(c64.UC_ARM64_REG_LR, 0x20001000)
        mu_p.reg_write(_xreg(0), 0)
        mu_p.reg_write(_xreg(1), 3840)
        mu_p.reg_write(_xreg(2), 2560)
        mu_p.emu_start(0x23E0C0, 0x20001000, count=200)
        self.assertEqual(mu_p.reg_read(_xreg(0)), 1)


if __name__ == "__main__":
    unittest.main()
