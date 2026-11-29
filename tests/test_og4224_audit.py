#!/usr/bin/env python3
"""Tests for the 4224x2816 freeze root-cause audit (M1-M4), DMM solver, M4 sweet spots,
and Unicorn emulation of cpapp / av-cam / quarantined volatile bisection helpers.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
import unittest
from pathlib import Path
from typing import Any

try:
    from capstone import Cs, CS_ARCH_ARM, CS_MODE_THUMB
    HAS_CAPSTONE = True
except ImportError:  # pragma: no cover
    Cs = CS_ARCH_ARM = CS_MODE_THUMB = None  # type: ignore[assignment]
    HAS_CAPSTONE = False

try:
    from unicorn import Uc, UC_ARCH_ARM, UC_ARCH_ARM64, UC_HOOK_CODE, UC_HOOK_INTR, UC_MODE_ARM, UC_MODE_THUMB
    from unicorn.arm_const import (
        UC_ARM_REG_LR,
        UC_ARM_REG_PC,
        UC_ARM_REG_R0,
        UC_ARM_REG_R1,
        UC_ARM_REG_R2,
        UC_ARM_REG_SP,
    )
    from unicorn.arm64_const import (
        UC_ARM64_REG_LR,
        UC_ARM64_REG_PC,
        UC_ARM64_REG_SP,
        UC_ARM64_REG_W8,
        UC_ARM64_REG_W9,
        UC_ARM64_REG_X0,
        UC_ARM64_REG_X1,
        UC_ARM64_REG_X2,
        UC_ARM64_REG_X3,
        UC_ARM64_REG_X8,
        UC_ARM64_REG_X19,
        UC_ARM64_REG_X28,
    )
    HAS_UNICORN = True
except ImportError:  # pragma: no cover
    Uc = UC_ARCH_ARM = UC_ARCH_ARM64 = UC_HOOK_CODE = UC_HOOK_INTR = UC_MODE_ARM = UC_MODE_THUMB = None  # type: ignore[assignment]
    HAS_UNICORN = False


def _has_zig() -> bool:
    if shutil.which("zig"):
        return True
    try:
        import ziglang  # noqa: F401
        return True
    except ImportError:
        return False

STUDIO_ROOT = Path(__file__).resolve().parents[1]
WORKSPACE_ROOT = STUDIO_ROOT.parent
R4224_DIR = STUDIO_ROOT / "src" / "research_4224"
FW_ROOT = WORKSPACE_ROOT / "firmwares"

for p in (str(STUDIO_ROOT), str(STUDIO_ROOT / "src" / "common")):
    if p not in sys.path:
        sys.path.insert(0, p)

import reloc_guard  # noqa: E402
from scripts import verify_clean_room  # noqa: E402
from src.research_4224 import dmm_solver, gen_research_4224, raster_search  # noqa: E402


def _has_firmwares() -> bool:
    return all(
        (FW_ROOT / b / "extracted" / "nflasha8_cp" / "DmmCfg.bin").is_file()
        and (FW_ROOT / b / "extracted" / "nflasha8_cp" / "cpapp-b.bin").is_file()
        and (FW_ROOT / b / "extracted" / "nflasha3_system" / "av-cam.bin").is_file()
        for b in ("fx3", "a7siii", "zve1")
    )


def _cstr(mem: bytes, off: int) -> str:
    end = mem.find(b"\x00", off, off + 256)
    return mem[off : end if end != -1 else off + 256].decode("utf8", "replace")


def _emulate_so_jni(
    so_path: Path,
    cp_ram: bytearray,
    fail_write_after_n: int | None = None,
) -> dict[str, Any]:
    """Load ELF64 AArch64 .so in Unicorn and run JNI_OnLoad against virtual CP RAM."""
    raw = so_path.read_bytes()
    assert raw[:4] == b"\x7fELF" and raw[4] == 2
    (
        e_phoff,
        e_shoff,
        _flags,
        _ehsize,
        e_phentsize,
        e_phnum,
        e_shentsize,
        e_shnum,
        e_shstrndx,
    ) = struct.unpack_from("<QQIHHHHHH", raw, 32)

    LOAD_BASE = 0x10000000
    STUB_BASE = 0x20000000
    SP_TOP = 0x18000000
    DMA_PHYS_BASE = 0x40000000
    SENTINEL = 0x30000000

    uc = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
    uc.mem_map(LOAD_BASE, 0x00100000)
    uc.mem_map(SP_TOP - 0x40000, 0x80000)
    uc.mem_map(STUB_BASE, 0x10000)
    uc.mem_map(DMA_PHYS_BASE, 0x40000)
    uc.mem_map(SENTINEL, 0x1000)

    # Map PT_LOAD segments
    for i in range(e_phnum):
        p_type, _p_flags, p_offset, p_vaddr, _p_paddr, p_filesz, p_memsz, _align = struct.unpack_from(
            "<IIQQQQQQ", raw, e_phoff + i * e_phentsize
        )
        if p_type == 1 and p_memsz > 0:
            uc.mem_write(LOAD_BASE + p_vaddr, raw[p_offset : p_offset + p_filesz])

    # Parse sections for .dynsym, .dynstr, .rela.*
    secs = []
    for i in range(e_shnum):
        sh = struct.unpack_from("<IIQQQQIIQQ", raw, e_shoff + i * e_shentsize)
        secs.append(sh)

    dynsym_sh = next(s for s in secs if s[1] == 11)
    dynstr_sh = secs[dynsym_sh[6]]
    dynstr = raw[dynstr_sh[4] : dynstr_sh[4] + dynstr_sh[5]]

    sym_addrs: dict[int, tuple[str, int]] = {}
    jni_va = None
    stub_slots: dict[str, int] = {}
    next_stub = STUB_BASE
    ent_sz = dynsym_sh[9] or 24
    for idx in range(dynsym_sh[5] // ent_sz):
        st_name, _info, _other, st_shndx, st_value, _sz = struct.unpack_from(
            "<IBBHQQ", raw, dynsym_sh[4] + idx * ent_sz
        )
        name = _cstr(dynstr, st_name)
        if st_shndx != 0:
            va = LOAD_BASE + st_value
            if name == "JNI_OnLoad":
                jni_va = va
        else:
            if name and name not in stub_slots:
                stub_slots[name] = next_stub
                # RET (0xd65f03c0)
                uc.mem_write(next_stub, struct.pack("<I", 0xD65F03C0))
                next_stub += 16
            va = stub_slots.get(name, 0)
        sym_addrs[idx] = (name, va)

    assert jni_va is not None, f"{so_path.name} missing JNI_OnLoad"

    # Apply RELA relocations
    for sh in secs:
        if sh[1] == 4:  # SHT_RELA
            rela_ent = sh[9] or 24
            for off in range(sh[4], sh[4] + sh[5], rela_ent):
                r_offset, r_info, r_addend = struct.unpack_from("<QQq", raw, off)
                r_type = r_info & 0xFFFFFFFF
                r_sym = r_info >> 32
                if r_type == 1027:  # R_AARCH64_RELATIVE
                    uc.mem_write(LOAD_BASE + r_offset, struct.pack("<Q", LOAD_BASE + r_addend))
                elif r_type in (1025, 1026):  # GLOB_DAT / JUMP_SLOT
                    _name, target_va = sym_addrs[r_sym]
                    uc.mem_write(LOAD_BASE + r_offset, struct.pack("<Q", target_va + r_addend))
                else:
                    raise AssertionError(f"Unexpected runtime reloc type {r_type}")

    stub_by_va = {va: name for name, va in stub_slots.items()}
    dma_reads = 0
    dma_writes = 0
    syscalls: list[int] = []
    files: dict[int, str] = {}
    logs: dict[str, bytearray] = {}
    next_fd = [10]
    alloc_cursor = [DMA_PHYS_BASE]
    live_handles: dict[int, tuple[int, int]] = {}
    next_handle = [1]

    def hook_code(u: Uc, addr: int, _sz: int, _ud: Any) -> None:
        nonlocal dma_reads, dma_writes
        if addr == SENTINEL:
            u.emu_stop()
            return
        name = stub_by_va.get(addr)
        if not name:
            return
        if name == "_Z9dmm_allocjPj":
            size = u.reg_read(UC_ARM64_REG_X0) & 0xFFFFFFFF
            h_ptr = u.reg_read(UC_ARM64_REG_X1)
            phys = alloc_cursor[0]
            alloc_cursor[0] += ((size + 0xFFF) & ~0xFFF)
            h = next_handle[0]
            next_handle[0] += 1
            live_handles[h] = (phys, size)
            u.mem_write(h_ptr, struct.pack("<I", h))
            u.reg_write(UC_ARM64_REG_X0, phys)
            u.reg_write(UC_ARM64_REG_PC, u.reg_read(UC_ARM64_REG_LR))
        elif name == "_Z8dmm_freej":
            h = u.reg_read(UC_ARM64_REG_X0) & 0xFFFFFFFF
            live_handles.pop(h, None)
            u.reg_write(UC_ARM64_REG_X0, 0)
            u.reg_write(UC_ARM64_REG_PC, u.reg_read(UC_ARM64_REG_LR))
        elif name == "sen_dma_transfer":
            d = u.reg_read(UC_ARM64_REG_X0) & 0xFFFFFFFF
            src = u.reg_read(UC_ARM64_REG_X1)
            dst = u.reg_read(UC_ARM64_REG_X2)
            size = u.reg_read(UC_ARM64_REG_X3) & 0xFFFFFFFF
            if d == 0:
                # CP -> AP DMA phys
                dma_reads += 1
                u.mem_write(dst, bytes(cp_ram[src : src + size]))
                u.reg_write(UC_ARM64_REG_X0, 0)
            elif d == 1:
                dma_writes += 1
                data = bytes(u.mem_read(src, size))
                if fail_write_after_n is not None and dma_writes == fail_write_after_n:
                    # Simulate write/readback fault by dropping the 3rd DMA write (leaves old bytes)
                    pass
                else:
                    cp_ram[dst : dst + size] = data
                u.reg_write(UC_ARM64_REG_X0, 0)
            else:
                u.reg_write(UC_ARM64_REG_X0, 1)
            u.reg_write(UC_ARM64_REG_PC, u.reg_read(UC_ARM64_REG_LR))

    def hook_intr(u: Uc, intno: int, _ud: Any) -> None:
        if intno != 2:  # SVC
            return
        nr = u.reg_read(UC_ARM64_REG_X8)
        syscalls.append(nr)
        assert nr != 68, "Forbidden NR_pwrite64 syscall detected!"
        if nr == 56:  # openat
            p = _cstr(bytes(u.mem_read(u.reg_read(UC_ARM64_REG_X1), 160)), 0)
            fd = next_fd[0]
            next_fd[0] += 1
            files[fd] = p
            if p.startswith("/tmp"):
                logs[p] = bytearray()
            u.reg_write(UC_ARM64_REG_X0, fd)
        elif nr == 57:  # close
            u.reg_write(UC_ARM64_REG_X0, 0)
        elif nr == 64:  # write
            fd = u.reg_read(UC_ARM64_REG_X0)
            buf = bytes(u.mem_read(u.reg_read(UC_ARM64_REG_X1), u.reg_read(UC_ARM64_REG_X2)))
            p = files.get(fd, "")
            if p in logs:
                logs[p].extend(buf)
            u.reg_write(UC_ARM64_REG_X0, len(buf))
        elif nr == 222:  # mmap(/dev/mem @ dma_phys): map identity VA==PA
            off = u.reg_read(UC_ARM64_REG_X0 + 5)  # X5
            u.reg_write(UC_ARM64_REG_X0, off)
        elif nr == 215:  # munmap
            u.reg_write(UC_ARM64_REG_X0, 0)
        else:
            u.reg_write(UC_ARM64_REG_X0, 0)

    uc.hook_add(UC_HOOK_CODE, hook_code)
    uc.hook_add(UC_HOOK_INTR, hook_intr)
    uc.reg_write(UC_ARM64_REG_SP, SP_TOP)
    uc.reg_write(UC_ARM64_REG_X0, 0)
    uc.reg_write(UC_ARM64_REG_X1, 0)
    uc.reg_write(UC_ARM64_REG_LR, SENTINEL)
    uc.emu_start(jni_va, SENTINEL, count=200000)

    return {
        "ret": uc.reg_read(UC_ARM64_REG_X0),
        "dma_reads": dma_reads,
        "dma_writes": dma_writes,
        "syscalls": syscalls,
        "leaked_handles": len(live_handles),
        "log": next(iter(logs.values()), bytearray()).decode("utf8", "replace"),
    }


def _seed_cp_ram(body: str) -> bytearray:
    """Create a 64 MiB virtual CP RAM image populated with verified stock table bytes."""
    ram = bytearray(0x04000000)
    ram[0x00108000:0x00108010] = gen_research_4224.CP_ENTRY_PROLOGUE
    spec = (
        gen_research_4224.build_fx3_702_spec()
        if body == "fx3_702"
        else gen_research_4224.build_zv_202_spec()
        if body == "zve1_202"
        else gen_research_4224.build_s3_501_spec()
    )
    for addr, gbytes in spec["guards"]:
        ram[addr : addr + len(gbytes)] = gbytes
    for addr, _grp, stk, _chg in spec["words"]:
        ram[addr : addr + 4] = struct.pack("<I", stk)
    return ram


class TestOG4224Audit(unittest.TestCase):
    def test_dmm_solver_scenarios(self) -> None:
        stock = dmm_solver.simulate_dmm_scenario("stock")
        self.assertTrue(stock.ok_all)
        self.assertEqual(stock.hd_overflow_bytes, -786432)
        self.assertEqual(stock.k4_overflow_bytes, -786432)

        broken = dmm_solver.simulate_dmm_scenario("dmm7slot_broken")
        self.assertFalse(broken.ok_all)
        # M1: HD 0x28/0x29 overflows 0x039 by exactly +884,736 B
        self.assertEqual(broken.hd_overflow_bytes, 884736)
        # M2: slot 8 uses phantom 0x7fd (1 MiB) -> 7 valid 0x3f1 slots
        self.assertEqual(broken.k4_phantom_07fd_slots, 1)
        self.assertEqual(broken.k4_valid_03f1_slots, 7)

        r41 = dmm_solver.simulate_dmm_scenario("bisect_r41_m1_fixed")
        self.assertEqual(r41.hd_overflow_bytes, -786432)
        self.assertEqual(r41.k4_phantom_07fd_slots, 1)

        r42 = dmm_solver.simulate_dmm_scenario("bisect_r42_m2_solved")
        self.assertTrue(r42.ok_all)
        self.assertEqual(r42.hd_overflow_bytes, -786432)
        self.assertEqual(r42.k4_pool_limit_bytes, 0x072C0000)
        self.assertEqual(r42.k4_overflow_bytes, -786432)
        self.assertEqual(r42.root_031_sum_bytes, dmm_solver.POOL_ROOT_031_BYTES)
        self.assertTrue(r42.sib_2ac_fits_075f)
        self.assertTrue(r42.sib_2ac_fits_0580)

    def test_m4_raster_enumeration(self) -> None:
        cands = raster_search.enumerate_m4_sweet_spots()
        dims = {(c.width, c.height) for c in cands}
        self.assertIn((3968, 2656), dims)
        self.assertIn((3968, 2640), dims)
        self.assertIn((4096, 2560), dims)
        self.assertIn((3968, 2624), dims)

        ctrl = raster_search.evaluate_raster(3840, 2560)
        self.assertTrue(ctrl.slack_under_stock_03f1 >= 0)
        self.assertTrue(ctrl.w_mod128 and ctrl.half_w_mod128)

        full4224 = raster_search.evaluate_raster(4224, 2816)
        self.assertLess(full4224.slack_under_stock_03f1, 0)
        self.assertTrue(full4224.passes_cpapp_32px and full4224.passes_avcam_64px)
        self.assertFalse(full4224.half_w_mod128)

        bad4240 = raster_search.evaluate_raster(4240, 2816)
        self.assertFalse(bad4240.passes_cpapp_32px)
        self.assertFalse(bad4240.passes_avcam_64px)

    @unittest.skipUnless(_has_firmwares(), "Unpacked firmwares/ not present on disk")
    def test_unpacked_dmm_binary_facts(self) -> None:
        for body, exp_47_count in (("fx3", 1), ("a7siii", 1), ("zve1", 1)):
            blob = (FW_ROOT / body / "extracted" / "nflasha8_cp" / "DmmCfg.bin").read_bytes()
            summary = dmm_solver.parse_dmmcfg_summary(blob)
            self.assertEqual(len(summary["pool_039_offs"]), 3, body)
            self.assertEqual(len(summary["pool_2ac_offs"]), 3, body)
            self.assertEqual(len(summary["pool_047_offs"]), exp_47_count, body)
            self.assertEqual(summary["phantom_07fd_count"], 0, body)

    @unittest.skipUnless(HAS_UNICORN and _has_firmwares(), "unicorn or unpacked firmwares/ not present")
    def test_unicorn_cpapp_and_avcam_alignment(self) -> None:
        CP_BASE = 0x108000
        AV_BASE = 0xFFFFFFC001000000
        # 1. Verify cpapp tcalc_isp across fx3, a7siii, zve1
        cp_meta = [
            ("fx3", 0x9DBF36, 0x5579D4, 0x43A4F4, 0x436530, 0x9E6684, 0x558AF4, 0x53CFA8, 0x4EDA7C),
            ("a7siii", 0x9F02D2, 0x565348, 0x444A74, 0x440AB0, 0x9FAA12, 0x566468, None, None),
            ("zve1", 0xB16286, 0x611C3C, 0x4E80E8, 0x4E3F80, 0xB268AC, 0x612D5C, None, None),
        ]
        for body, ctor, atexit, div_va, chk_va, log_va, memset_va, stub_a, stub_b in cp_meta:
            cp = (FW_ROOT / body / "extracted" / "nflasha8_cp" / "cpapp-b.bin").read_bytes()
            uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
            uc.mem_map(0x00100000, 0x01F00000)
            uc.mem_write(CP_BASE, cp)
            SP_TOP, SENT = 0x01E80000, 0x00FFFF00

            def mk_hk(lv: int, mv: int, av: int, sa: int | None, sb: int | None):
                def hk(u: Uc, addr: int, _sz: int, _ud: Any) -> None:
                    if addr in (lv, av, sa, sb):
                        u.reg_write(UC_ARM_REG_R0, 0)
                        u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
                    elif addr == mv:
                        dst, n = u.reg_read(UC_ARM_REG_R0), u.reg_read(UC_ARM_REG_R1)
                        if 0 < n < 0x10000:
                            u.mem_write(dst, b"\x00" * n)
                        u.reg_write(UC_ARM_REG_R0, dst)
                        u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))
                return hk

            uc.hook_add(UC_HOOK_CODE, mk_hk(log_va, memset_va, atexit, stub_a, stub_b))
            uc.reg_write(UC_ARM_REG_SP, SP_TOP)
            uc.reg_write(UC_ARM_REG_LR, SENT | 1)
            uc.emu_start(ctor | 1, SENT, count=60000)

            REQ, OUT, CFG = 0x01D00000, 0x01D01000, 0x01D02000
            for w, h, want_rc in [
                (3840, 2560, 0),
                (3968, 2640, 0),
                (4096, 2560, 0),
                (4224, 2816, 0),
                (4240, 2816, 1),
            ]:
                buf = bytearray(0x200)
                struct.pack_into("<IIIIIII", buf, 0x00, 2, w, h, w, h, 0, 0)
                struct.pack_into("<II", buf, 0x1C, w, h)
                struct.pack_into("<IIII", buf, 0x3C, w, h, w, h)
                struct.pack_into("<I", buf, 0x4C, h)
                struct.pack_into("<III", buf, 0x50, 1, 1, w)
                struct.pack_into("<II", buf, 0x60, 0, w << 12)
                struct.pack_into("<II", buf, 0x70, 0, w << 12)
                struct.pack_into("<IIII", buf, 0xD0, 1, w, 0, h)
                struct.pack_into("<II", buf, 0x13C, 1, 1)
                buf[0x144] = 1
                buf[0x147] = 1
                buf[0x14D] = 1
                uc.mem_write(REQ, bytes(buf))
                uc.mem_write(OUT, b"\x00" * 0x800)
                uc.mem_write(CFG, struct.pack("<I", 1) + b"\x00" * 0xFC)
                uc.reg_write(UC_ARM_REG_SP, SP_TOP)
                uc.reg_write(UC_ARM_REG_R0, REQ)
                uc.reg_write(UC_ARM_REG_R1, OUT)
                uc.reg_write(UC_ARM_REG_R2, CFG)
                uc.reg_write(UC_ARM_REG_LR, SENT | 1)
                uc.emu_start(div_va | 1, SENT, count=100000)
                self.assertEqual(uc.reg_read(UC_ARM_REG_R0), want_rc, f"{body} {w}x{h}")

        # 2. Verify av-cam INPUT_BUFFER_WIDTH_RESTRICTION across fx3, a7siii, zve1
        for body, check_start, ok_end, fail_at in [
            ("fx3", 0x221D4C, 0x221DF0, 0x221D70),
            ("a7siii", 0x21BBA8, 0x21BC4C, 0x21BBCC),
            ("zve1", 0x21CDD0, 0x21CE74, 0x21CDF4),
        ]:
            av = (FW_ROOT / body / "extracted" / "nflasha3_system" / "av-cam.bin").read_bytes()
            uc64 = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
            uc64.mem_map(AV_BASE, 0x00D00000)
            uc64.mem_write(AV_BASE, av[:0x500000])
            SCRATCH = 0xFFFFFFC001A00000
            state = [None]

            def hk64(u: Uc, addr: int, _sz: int, _ud: Any) -> None:
                if addr == AV_BASE + fail_at:
                    state[0] = "FAIL"
                    u.emu_stop()
                elif addr == AV_BASE + ok_end:
                    state[0] = "PASS"
                    u.emu_stop()

            uc64.hook_add(UC_HOOK_CODE, hk64)
            for w, want in [(3840, "PASS"), (3968, "PASS"), (4096, "PASS"), (4224, "PASS"), (4240, "FAIL")]:
                state[0] = None
                uc64.mem_write(SCRATCH, b"\x00" * 0x200)
                uc64.reg_write(UC_ARM64_REG_SP, SCRATCH + 0x100)
                uc64.reg_write(UC_ARM64_REG_X19, SCRATCH)
                uc64.reg_write(UC_ARM64_REG_X28, SCRATCH)
                uc64.reg_write(UC_ARM64_REG_W8, w)
                uc64.reg_write(UC_ARM64_REG_W9, 13)  # YcCompress=5 10-bit 4:2:0 (align=64)
                uc64.emu_start(AV_BASE + check_start, AV_BASE + ok_end + 8, count=30)
                self.assertEqual(state[0], want, f"{body} av-cam w={w}")

    def test_reproducibility_reloc_quarantine_and_clean_room(self) -> None:
        manifest_path = R4224_DIR / "manifest_research_4224.json"
        before = json.loads(manifest_path.read_text(encoding="utf8"))
        self.assertTrue(before["quarantined"])
        self.assertFalse(before["persistent_writes"])
        self.assertEqual(len(before["helpers"]), 11)

        # Ensure quarantined helpers are NOT copied into active release kits/
        kits_dir = STUDIO_ROOT / "kits"
        if kits_dir.is_dir():
            for entry in before["helpers"]:
                matches = list(kits_dir.rglob(entry["filename"]))
                self.assertEqual(matches, [], f"Quarantined helper leaked to kits/: {matches}")

        # Rebuild --build-only and verify bit-identical SHA-256 + ELF dynsym + reloc_guard
        if _has_zig():
            subprocess.run(
                [sys.executable, str(R4224_DIR / "gen_research_4224.py"), "--build-only"],
                check=True,
                capture_output=True,
                text=True,
            )
        for entry in before["helpers"]:
            so = R4224_DIR / entry["filename"]
            self.assertTrue(so.is_file())
            raw = so.read_bytes()
            self.assertEqual(hashlib.sha256(raw).hexdigest(), entry["sha256"], entry["filename"])
            self.assertLessEqual(len(raw), reloc_guard.MAX_BINARY_BYTES)
            self.assertIn(b"clang version 18.1.6", raw)
            reloc_guard.assert_no_abs_relocs(so, max_bytes=reloc_guard.MAX_BINARY_BYTES)
            undef, defined = verify_clean_room.parse_elf_dynsym(raw)
            self.assertEqual([s for s in defined if s not in verify_clean_room.ALLOWED_DEFINED_SYMBOLS], [])
            self.assertEqual([s for s in undef if s not in verify_clean_room.ALLOWED_UNDEFINED_SYMBOLS], [])

    @unittest.skipUnless(HAS_UNICORN and HAS_CAPSTONE, "unicorn/capstone not installed")
    def test_unicorn_bisect_helpers_pass_0_1_2_3_and_rollback(self) -> None:
        # 1. Fail-closed read-only check on a7s3_501
        s3_ram = _seed_cp_ram("a7s3_501")
        res_s3 = _emulate_so_jni(R4224_DIR / "libJit_s3_R40ro.so", s3_ram)
        self.assertEqual(res_s3["dma_writes"], 0)
        self.assertIn("RESULT=PROBE_OK_FAIL_CLOSED_NO_WRITE", res_s3["log"])

        # 2. FX3 7.02 & ZV-E1 2.02 full Pass-0 / Pass-1 / Pass-2 / Pass-3 + guard fail + rollback
        for body, pfx, hd_addr, k4_base, slot7_off in (
            ("fx3_702", "fx3", 0x1F829F4 + 0x0C, 0x1F82A58, 7 * 20),
            ("zve1_202", "zv", 0x257E114 + 0x0C, 0x257E178, 7 * 20),
        ):
            ram_stock = _seed_cp_ram(body)

            # Pass 0: R40ro (zero writes)
            ram = bytearray(ram_stock)
            res0 = _emulate_so_jni(R4224_DIR / f"libJit_{pfx}_R40ro.so", ram)
            self.assertEqual(res0["dma_writes"], 0)
            self.assertIn("RESULT=PROBE_OK", res0["log"])
            self.assertEqual(res0["leaked_handles"], 0)

            # Pass 1/2/3: R41m1 (M1 fix only) -> idempotent -> R41pb -> exact stock
            res_m1 = _emulate_so_jni(R4224_DIR / f"libJit_{pfx}_R41m1.so", ram)
            self.assertGreater(res_m1["dma_writes"], 0)
            self.assertIn("RESULT=BISECT_OK", res_m1["log"])
            # HD 0x3f1 must remain strictly stock
            self.assertEqual(struct.unpack_from("<I", ram, hd_addr)[0], 0x00CA8000)
            # Slot 7 became 0x7fd / 0x100000
            self.assertEqual(struct.unpack_from("<I", ram, k4_base + slot7_off + 8)[0], 0x000007FD)
            self.assertEqual(struct.unpack_from("<I", ram, k4_base + slot7_off + 12)[0], 0x00100000)

            res_m1_idem = _emulate_so_jni(R4224_DIR / f"libJit_{pfx}_R41m1.so", ram)
            self.assertEqual(res_m1_idem["dma_writes"], 0)
            self.assertIn("RESULT=BISECT_OK", res_m1_idem["log"])

            res_m1_pb = _emulate_so_jni(R4224_DIR / f"libJit_{pfx}_R41pb.so", ram)
            self.assertIn("RESULT=BISECT_OK", res_m1_pb["log"])
            self.assertEqual(ram, ram_stock)

            # Pass 1/2/3: R42m2 (M2 solved 8-slot DMM + pool rebalance) -> idempotent -> R42pb -> stock
            res_m2 = _emulate_so_jni(R4224_DIR / f"libJit_{pfx}_R42m2.so", ram)
            self.assertIn("RESULT=BISECT_OK", res_m2["log"])
            self.assertEqual(struct.unpack_from("<I", ram, hd_addr)[0], 0x00CA8000)
            for s in range(8):
                self.assertEqual(struct.unpack_from("<I", ram, k4_base + s * 20 + 8)[0], 0x000003F1)
                self.assertEqual(struct.unpack_from("<I", ram, k4_base + s * 20 + 12)[0], 0x00E40000)
            res_m2_idem = _emulate_so_jni(R4224_DIR / f"libJit_{pfx}_R42m2.so", ram)
            self.assertEqual(res_m2_idem["dma_writes"], 0)
            res_m2_pb = _emulate_so_jni(R4224_DIR / f"libJit_{pfx}_R42pb.so", ram)
            self.assertIn("RESULT=BISECT_OK", res_m2_pb["log"])
            self.assertEqual(ram, ram_stock)

            # Negative 1: Guard mismatch refuses with 0 writes
            ram_bad = bytearray(ram_stock)
            ram_bad[0x00108000] = 0xFF
            res_guard = _emulate_so_jni(R4224_DIR / f"libJit_{pfx}_R42m2.so", ram_bad)
            self.assertEqual(res_guard["dma_writes"], 0)
            self.assertIn("RESULT=GUARD_MISMATCH", res_guard["log"])

            # Negative 2: Write/readback failure on 3rd word rolls back everything touched
            ram_rb = bytearray(ram_stock)
            res_rb = _emulate_so_jni(R4224_DIR / f"libJit_{pfx}_R42m2.so", ram_rb, fail_write_after_n=3)
            self.assertIn("RESULT=ROLLED_BACK", res_rb["log"])
            self.assertEqual(ram_rb, ram_stock)


if __name__ == "__main__":
    unittest.main()
