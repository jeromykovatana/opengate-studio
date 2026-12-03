#!/usr/bin/env python3
"""Offline verification and mutual-exclusion tests for a6700_200 fhd60_oversample (L41/L42).

Credits: gudelgado1 (GPL-3.0, fx30-open-gate-test PR #34).
"""
from __future__ import annotations

import json
import re
import struct
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any

STUDIO_ROOT = Path(__file__).resolve().parent.parent
WORKSPACE_ROOT = STUDIO_ROOT.parent
CLI_DIR = STUDIO_ROOT / "cli"
if str(CLI_DIR) not in sys.path:
    sys.path.insert(0, str(CLI_DIR))

import studio_cli  # noqa: E402

try:
    from capstone import CS_ARCH_ARM, CS_MODE_THUMB, Cs
except ImportError:
    CS_ARCH_ARM = CS_MODE_THUMB = Cs = None  # type: ignore[assignment]

try:
    from unicorn import (
        UC_ARCH_ARM,
        UC_ARCH_ARM64,
        UC_HOOK_CODE,
        UC_HOOK_INTR,
        UC_MODE_ARM,
        UC_MODE_THUMB,
        Uc,
        arm64_const as A64,
        arm_const as A32,
    )
except ImportError:
    Uc = None  # type: ignore[assignment]
    UC_ARCH_ARM = UC_ARCH_ARM64 = UC_HOOK_CODE = UC_HOOK_INTR = UC_MODE_ARM = UC_MODE_THUMB = 0  # type: ignore[assignment]
    A64 = A32 = None  # type: ignore[assignment]

CP_BASE = 0x108000
EXPECTED_CP_SHA256 = "61b7fe5c0ce227ea865d799b81fe77ae359b7c5dcd39d13c9c2241d9cad23559"
REC_START, REC_END = 0x004B4434, 0x004B4670
LIVE_START, LIVE_END = 0x00B0D84A, 0x00B0D9BA
IMAGER_FN = 0x0096E94A
MODE_CHECK_FN = 0x0096EA8A
FATAL_LOG_FN = 0x00B287B4
IMAGER_OBJ = 0x017FAB08

ELF_BASE = 0x40000000
STUB_BASE = 0x41000000
STACK_BASE = 0x42000000
STACK_SIZE = 0x20000
DMM_PHYS_BASE = 0x440000000
DMM_BUF_PAGES = 4
RESULT_PATH = "/tmp_wbshd/readcheck_result.txt"

SC_OPENAT = 56
SC_CLOSE = 57
SC_WRITE = 64
SC_GETEUID = 175
SC_MUNMAP = 215
SC_MMAP = 222

DT_NEEDED = 1
DT_PLTRELSZ = 2
DT_STRTAB = 5
DT_SYMTAB = 6
DT_RELA = 7
DT_RELASZ = 8
DT_SONAME = 14
DT_JMPREL = 23
DT_INIT_ARRAY = 25
DT_INIT_ARRAYSZ = 27
R_AARCH64_RELATIVE = 1027
R_AARCH64_GLOB_DAT = 1025
R_AARCH64_JUMP_SLOT = 1026


def _load_cpapp() -> bytes | None:
    p = WORKSPACE_ROOT / "firmwares" / "a6700" / "ghidra_targets" / "cpapp-b.bin"
    return p.read_bytes() if p.is_file() else None


def _parse_a64_elf(so_bytes: bytes) -> dict[str, Any]:
    e_phoff = struct.unpack_from("<Q", so_bytes, 32)[0]
    e_phentsize, e_phnum = struct.unpack_from("<HH", so_bytes, 54)
    loads = []
    dyn_off = dyn_size = 0
    for i in range(e_phnum):
        p_type, p_flags, p_off, p_vaddr, _, p_filesz, p_memsz, _ = struct.unpack_from(
            "<IIQQQQQQ", so_bytes, e_phoff + i * e_phentsize
        )
        if p_type == 1:
            loads.append((p_vaddr, p_off, p_filesz, p_memsz, p_flags))
        elif p_type == 2:
            dyn_off, dyn_size = p_off, p_filesz

    dyn: dict[int, int] = {}
    needed: list[int] = []
    for off in range(dyn_off, dyn_off + dyn_size, 16):
        tag, val = struct.unpack_from("<qQ", so_bytes, off)
        if tag == 0:
            break
        if tag == DT_NEEDED:
            needed.append(val)
        else:
            dyn[tag] = val

    def vaddr_to_off(va: int) -> int:
        for lv, lo, lfsz, _, _ in loads:
            if lv <= va < lv + lfsz:
                return lo + (va - lv)
        raise ValueError(f"vaddr 0x{va:x} not mapped")

    strtab_off = vaddr_to_off(dyn[DT_STRTAB])
    symtab_off = vaddr_to_off(dyn[DT_SYMTAB])

    def cstr(str_off: int) -> str:
        s = strtab_off + str_off
        return so_bytes[s : so_bytes.index(0, s)].decode("ascii")

    relas = []
    for tag_ptr, tag_sz in ((DT_RELA, DT_RELASZ), (DT_JMPREL, DT_PLTRELSZ)):
        if tag_ptr in dyn and tag_sz in dyn:
            roff = vaddr_to_off(dyn[tag_ptr])
            rsz = dyn[tag_sz]
            for pos in range(roff, roff + rsz, 24):
                r_off, r_info, r_add = struct.unpack_from("<QQq", so_bytes, pos)
                relas.append((r_off, r_info & 0xFFFFFFFF, r_info >> 32, r_add))

    def sym_name(idx: int) -> str:
        st_name = struct.unpack_from("<I", so_bytes, symtab_off + idx * 24)[0]
        return cstr(st_name)

    return {
        "loads": loads,
        "dyn": dyn,
        "relas": relas,
        "sym_name": sym_name,
        "soname": cstr(dyn[DT_SONAME]) if DT_SONAME in dyn else "",
        "needed": [cstr(x) for x in needed],
    }


def _run_a64_helper(
    so_bytes: bytes,
    cp_pages: dict[int, bytearray],
    *,
    dma_fail_fn=None,
) -> tuple[bytes | None, dict[int, bytearray], list[tuple]]:
    info = _parse_a64_elf(so_bytes)
    assert info["soname"] == "libJit.so"
    assert info["needed"] == ["libsencore.so"]

    uc = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
    uc.reg_write(A64.UC_ARM64_REG_CPACR_EL1, 3 << 20)

    max_va = max(v + msz for v, _, _, msz, _ in info["loads"])
    uc.mem_map(ELF_BASE, ((max_va + 0xFFF) & ~0xFFF) + 0x2000)
    for vaddr, foff, filesz, _, _ in info["loads"]:
        if filesz:
            uc.mem_write(ELF_BASE + vaddr, so_bytes[foff : foff + filesz])

    uc.mem_map(STUB_BASE, 0x2000)
    ret_sentinel = STUB_BASE + 0x1000
    stubs = {
        "_Z9dmm_allocjPj": STUB_BASE + 0x100,
        "_Z8dmm_freej": STUB_BASE + 0x110,
        "sen_dma_transfer": STUB_BASE + 0x120,
    }
    for addr in list(stubs.values()) + [ret_sentinel]:
        uc.mem_write(addr, struct.pack("<I", 0xD4200000))

    for r_off, r_type, r_sym, r_add in info["relas"]:
        target_va = ELF_BASE + r_off
        if r_type == R_AARCH64_RELATIVE:
            uc.mem_write(target_va, struct.pack("<Q", ELF_BASE + r_add))
        elif r_type in (R_AARCH64_GLOB_DAT, R_AARCH64_JUMP_SLOT):
            sname = info["sym_name"](r_sym)
            uc.mem_write(target_va, struct.pack("<Q", stubs[sname]))
        else:
            raise AssertionError(f"unsupported reloc type {r_type}")

    init_va = info["dyn"][DT_INIT_ARRAY]
    init_sz = info["dyn"][DT_INIT_ARRAYSZ]
    ctor_addrs = [
        struct.unpack("<Q", uc.mem_read(ELF_BASE + init_va + i, 8))[0]
        for i in range(0, init_sz, 8)
    ]
    assert len(ctor_addrs) == 1

    uc.mem_map(STACK_BASE, STACK_SIZE)
    uc.reg_write(A64.UC_ARM64_REG_SP, STACK_BASE + STACK_SIZE - 0x100)

    dmm_backing = bytearray(DMM_BUF_PAGES * 4096)
    dmm_mapped_va = 0x50000000
    dmm_is_mapped = False
    files: dict[str, bytearray] = {}
    next_fd = 3
    open_fds: dict[int, str] = {}
    dma_log: list[tuple] = []

    def read_cstr(va: int) -> str:
        out = bytearray()
        while True:
            b = uc.mem_read(va + len(out), 1)[0]
            if b == 0:
                return out.decode("utf-8", "replace")
            out.append(b)

    def hook_intr(emu, _intno, _user_data):
        nonlocal next_fd, dmm_is_mapped
        pc = emu.reg_read(A64.UC_ARM64_REG_PC)
        if pc == ret_sentinel:
            emu.emu_stop()
            return
        if pc == stubs["_Z9dmm_allocjPj"]:
            sz = emu.reg_read(A64.UC_ARM64_REG_X0) & 0xFFFFFFFF
            h_ptr = emu.reg_read(A64.UC_ARM64_REG_X1)
            if sz > DMM_BUF_PAGES * 4096:
                emu.reg_write(A64.UC_ARM64_REG_X0, 0)
            else:
                emu.mem_write(h_ptr, struct.pack("<I", 0x1234))
                emu.reg_write(A64.UC_ARM64_REG_X0, DMM_PHYS_BASE)
            emu.reg_write(A64.UC_ARM64_REG_PC, emu.reg_read(A64.UC_ARM64_REG_X30))
            return
        if pc == stubs["_Z8dmm_freej"]:
            emu.reg_write(A64.UC_ARM64_REG_X0, 0)
            emu.reg_write(A64.UC_ARM64_REG_PC, emu.reg_read(A64.UC_ARM64_REG_X30))
            return
        if pc == stubs["sen_dma_transfer"]:
            direction = emu.reg_read(A64.UC_ARM64_REG_X0) & 0xFFFFFFFF
            src = emu.reg_read(A64.UC_ARM64_REG_X1)
            dst = emu.reg_read(A64.UC_ARM64_REG_X2)
            sz = emu.reg_read(A64.UC_ARM64_REG_X3) & 0xFFFFFFFF
            assert sz == 4096 and (sz & 63) == 0
            dma_log.append((direction, src, dst, sz))
            seq = len(dma_log) - 1
            if dma_fail_fn and dma_fail_fn(seq, direction, src, dst, sz):
                emu.reg_write(A64.UC_ARM64_REG_X0, 1)
                emu.reg_write(A64.UC_ARM64_REG_PC, emu.reg_read(A64.UC_ARM64_REG_X30))
                return
            if direction == 0:
                page = bytes(cp_pages[src])
                if dmm_is_mapped:
                    emu.mem_write(dmm_mapped_va, page)
                else:
                    dmm_backing[:4096] = page
            elif direction == 1:
                buf = bytes(emu.mem_read(dmm_mapped_va, 4096)) if dmm_is_mapped else bytes(dmm_backing[:4096])
                cp_pages[dst][:] = buf
            else:
                raise AssertionError(f"bad DMA direction {direction}")
            emu.reg_write(A64.UC_ARM64_REG_X0, 0)
            emu.reg_write(A64.UC_ARM64_REG_PC, emu.reg_read(A64.UC_ARM64_REG_X30))
            return

        sc_num = emu.reg_read(A64.UC_ARM64_REG_X8)
        x0 = emu.reg_read(A64.UC_ARM64_REG_X0)
        x1 = emu.reg_read(A64.UC_ARM64_REG_X1)
        x2 = emu.reg_read(A64.UC_ARM64_REG_X2)
        x5 = emu.reg_read(A64.UC_ARM64_REG_X5)
        if sc_num == SC_OPENAT:
            path = read_cstr(x1)
            if path == RESULT_PATH and (x2 & 0xC0) == 0xC0 and path in files:
                emu.reg_write(A64.UC_ARM64_REG_X0, (-17) & 0xFFFFFFFFFFFFFFFF)
            else:
                fd = next_fd
                next_fd += 1
                open_fds[fd] = path
                if path == RESULT_PATH:
                    files[path] = bytearray()
                emu.reg_write(A64.UC_ARM64_REG_X0, fd)
        elif sc_num == SC_WRITE:
            data = bytes(emu.mem_read(x1, x2))
            files[open_fds[x0]].extend(data)
            emu.reg_write(A64.UC_ARM64_REG_X0, len(data))
        elif sc_num == SC_CLOSE:
            open_fds.pop(x0, None)
            emu.reg_write(A64.UC_ARM64_REG_X0, 0)
        elif sc_num == SC_GETEUID:
            emu.reg_write(A64.UC_ARM64_REG_X0, 0)
        elif sc_num == SC_MMAP:
            assert x5 == DMM_PHYS_BASE
            if not dmm_is_mapped:
                emu.mem_map(dmm_mapped_va, ((x1 + 0xFFF) & ~0xFFF))
                dmm_is_mapped = True
            emu.reg_write(A64.UC_ARM64_REG_X0, dmm_mapped_va)
        elif sc_num == SC_MUNMAP:
            emu.reg_write(A64.UC_ARM64_REG_X0, 0)
        else:
            raise AssertionError(f"unexpected syscall {sc_num}")

    uc.hook_add(UC_HOOK_INTR, hook_intr)
    uc.reg_write(A64.UC_ARM64_REG_X30, ret_sentinel)
    uc.emu_start(ctor_addrs[0], ret_sentinel, count=5000000)
    assert uc.reg_read(A64.UC_ARM64_REG_PC) == ret_sentinel
    return (bytes(files[RESULT_PATH]) if RESULT_PATH in files else None), cp_pages, dma_log


class TestA6700Fhd60Oversample(unittest.TestCase):
    def test_manifest_and_strict_mutual_exclusion_with_core_open_gate(self) -> None:
        man = json.loads((STUDIO_ROOT / "kits" / "a6700_200" / "manifest.json").read_text(encoding="utf-8"))
        packs = man["packs"]
        self.assertIn("fhd60_oversample", packs)
        meta = packs["fhd60_oversample"]
        self.assertTrue(meta.get("standalone"))
        self.assertFalse(meta.get("default_enabled", True))
        self.assertIn("core_open_gate", meta.get("conflicts_with", []))
        self.assertIn("gudelgado1", meta.get("credit", ""))
        self.assertEqual(meta["apply_steps"], ["L41"])
        self.assertEqual(meta["putback_steps"], ["L42"])

        # Default pack selection must NOT include standalone fhd60_oversample
        def_steps, def_active = studio_cli.resolve_pack_plan(man, "apply", None)
        self.assertNotIn("fhd60_oversample", def_active)
        self.assertIn("core_open_gate", def_active)
        self.assertNotIn("L41", def_steps)

        # Standalone resolve: strictly L41 / L42 and NEVER core_open_gate
        steps_app, active_app = studio_cli.resolve_pack_plan(man, "apply", "fhd60_oversample")
        self.assertEqual(steps_app, ["L41"])
        self.assertEqual(active_app, ["fhd60_oversample"])
        steps_put, _ = studio_cli.resolve_pack_plan(man, "putback", "fhd60_oversample")
        self.assertEqual(steps_put, ["L42"])
        saved_put, _ = studio_cli.resolve_pack_plan(man, "putback", None, saved_active_packs=["fhd60_oversample"])
        self.assertEqual(saved_put, ["L42"])

        # Mutual exclusion with core_open_gate and all other packs
        for bad_combo in (
            "fhd60_oversample,core_open_gate",
            "core_open_gate,fhd60_oversample",
            "fhd60_oversample,mp4_3x2",
            "fhd60_oversample,screen_3x2",
            "fhd60_oversample,v60_cardspeed",
            "fhd60_oversample,nr_off",
        ):
            with self.assertRaises(ValueError, msg=bad_combo):
                studio_cli.resolve_pack_plan(man, "apply", bad_combo)

        # Direct _validate_pack_selection check if core_open_gate is ever passed in selected
        with self.assertRaises(ValueError):
            studio_cli._validate_pack_selection(packs, ["fhd60_oversample", "core_open_gate"])

        # Mock CLI workflow: conflict rejected non-zero; standalone apply/putback succeeds
        with tempfile.TemporaryDirectory() as tmp:
            rc_pre, pre = studio_cli.cmd_preflight("a6700_200", "stock", Path(tmp), False)
            self.assertEqual(rc_pre, 0, pre)

            rc_bad, bad = studio_cli.cmd_apply("a6700_200", "fhd60_oversample,core_open_gate", Path(tmp), False)
            self.assertNotEqual(rc_bad, 0)
            self.assertFalse(bad["ok"])

            rc_bad2, bad2 = studio_cli.cmd_express_apply("a6700_200", "fhd60_oversample,core_open_gate", "stock", Path(tmp), False)
            self.assertNotEqual(rc_bad2, 0)
            self.assertFalse(bad2["ok"])

            rc_ok, ok_app = studio_cli.cmd_apply("a6700_200", "fhd60_oversample", Path(tmp), False)
            self.assertEqual(rc_ok, 0, ok_app)
            self.assertEqual(ok_app["active_packs"], ["fhd60_oversample"])

            rc_put, ok_put = studio_cli.cmd_putback("a6700_200", "fhd60_oversample", Path(tmp), False)
            self.assertEqual(rc_put, 0, ok_put)

    @unittest.skipIf(Uc is None, "unicorn required for AArch64 L41/L42 ELF emulation")
    def test_aarch64_elf_apply_putback_guards_and_rollback(self) -> None:
        design = json.loads((STUDIO_ROOT / "designs" / "fhd60_oversample_a6700_200.json").read_text(encoding="utf-8"))
        cp_bytes = _load_cpapp()
        if cp_bytes is not None:
            self.assertEqual(__import__("hashlib").sha256(cp_bytes).hexdigest(), EXPECTED_CP_SHA256)

        l41 = (STUDIO_ROOT / "kits" / "a6700_200" / "libJit_a6700_L41.so").read_bytes()
        l42 = (STUDIO_ROOT / "kits" / "a6700_200" / "libJit_a6700_L42.so").read_bytes()
        self.assertLess(len(l41), 65520)
        self.assertLess(len(l42), 65520)

        stock: dict[int, bytearray] = {}
        needed = {int(p["page"], 16) for p in design["patches"]} | {int(g["page"], 16) for g in design["guards"]}
        for paddr in needed:
            if cp_bytes is not None:
                stock[paddr] = bytearray(cp_bytes[paddr - CP_BASE : paddr - CP_BASE + 4096])
            else:
                buf = bytearray(b"\xaa" * 4096)
                for p in design["patches"]:
                    if int(p["page"], 16) == paddr:
                        o = int(p["ram_address"], 16) & 0xFFF
                        buf[o : o + 4] = bytes.fromhex(p["old"])
                for g in design["guards"]:
                    if int(g["page"], 16) == paddr:
                        o = int(g["ram_address"], 16) & 0xFFF
                        gb = bytes.fromhex(g["bytes"])
                        buf[o : o + len(gb)] = gb
                stock[paddr] = buf

        def clone(m):
            return {k: bytearray(v) for k, v in m.items()}

        # Apply -> DONE, only 4 site diffs
        mem = clone(stock)
        res, mem, _ = _run_a64_helper(l41, mem)
        assert res is not None
        txt = res.decode("utf-8")
        self.assertIn("readcheck 1 level 41", txt)
        self.assertIn("DONE: every site holds the target bytes", txt)
        changed = {paddr + i for paddr in stock for i in range(4096) if mem[paddr][i] != stock[paddr][i]}
        expected = {
            int(p["ram_address"], 16) + i
            for p in design["patches"]
            for i in range(4)
            if bytes.fromhex(p["old"])[i] != bytes.fromhex(p["new"])[i]
        }
        self.assertEqual(changed, expected)
        patched_snap = clone(mem)

        # Idempotent L41 -> NOTHING TO DO + zero DMA writes
        res2, mem2, dlog2 = _run_a64_helper(l41, clone(patched_snap))
        assert res2 is not None
        self.assertIn("NOTHING TO DO:", res2.decode("utf-8"))
        self.assertEqual(mem2, patched_snap)
        self.assertTrue(all(d == 0 for d, *_ in dlog2))

        # Putback L42 -> DONE + exact stock restore
        res3, mem3, _ = _run_a64_helper(l42, clone(patched_snap))
        assert res3 is not None
        self.assertIn("readcheck 1 level 42", res3.decode("utf-8"))
        self.assertIn("DONE: every site holds the stock bytes", res3.decode("utf-8"))
        self.assertEqual(mem3, stock)

        # Sensor-window guard refusal when Open Gate L5/T5 is active -> zero DMA writes
        mem_t5 = clone(stock)
        mem_t5[0x00EB4000][0xD28 : 0xD2A] = b"\x80\x0f"
        mem_t5[0x00DC7000][0xC06 : 0xC08] = b"\x5e\x00"
        mem_t5[0x00EB5000][0x61A : 0x61C] = b"\x5e\x00"
        mem_t5[0x010CD000][0x675] = 0xAF
        res_t5, mem_t5_after, dlog_t5 = _run_a64_helper(l41, clone(mem_t5))
        assert res_t5 is not None
        self.assertIn("NOT DONE: stock sensor-window guard refused", res_t5.decode("utf-8"))
        self.assertEqual(mem_t5_after, mem_t5)
        self.assertTrue(all(d == 0 for d, *_ in dlog_t5))

        # DMA second-page write failure -> atomic rollback restores stock
        writes = 0

        def fail_second(_seq, direction, _src, _dst, _sz):
            nonlocal writes
            if direction == 1:
                writes += 1
                return writes == 2
            return False

        res_rb, mem_rb, _ = _run_a64_helper(l41, clone(stock), dma_fail_fn=fail_second)
        assert res_rb is not None
        self.assertIn("NOT DONE: original pages restored and verified", res_rb.decode("utf-8"))
        self.assertEqual(mem_rb, stock)

    @unittest.skipIf(Uc is None or Cs is None, "unicorn and capstone required for Thumb-2 emulation")
    def test_cpapp_thumb2_rec_and_live_getmode_when_firmware_present(self) -> None:
        cp_bytes = _load_cpapp()
        if cp_bytes is None:
            self.skipTest("a6700 cpapp-b.bin not present in local firmwares/")

        design = json.loads((STUDIO_ROOT / "designs" / "fhd60_oversample_a6700_200.json").read_text(encoding="utf-8"))
        patched = bytearray(cp_bytes)
        for p in design["patches"]:
            foff = int(p["file_off"], 16)
            self.assertEqual(cp_bytes[foff : foff + 4], bytes.fromhex(p["old"]))
            patched[foff : foff + 4] = bytes.fromhex(p["new"])
        for g in design["guards"]:
            foff = int(g["file_off"], 16)
            gb = bytes.fromhex(g["bytes"])
            self.assertEqual(cp_bytes[foff : foff + len(gb)], gb)

        # Verify Thumb-2 disassembly differs ONLY at the 4 mov.w #0xb20 -> #0x820 instructions
        md = Cs(CS_ARCH_ARM, CS_MODE_THUMB)
        patch_addrs = {int(p["ram_address"], 16) for p in design["patches"]}
        for start, end, count in ((REC_START, REC_END, 2), (LIVE_START, LIVE_END, 2)):
            diffs = []
            for s_i, p_i in zip(
                md.disasm(cp_bytes[start - CP_BASE : end - CP_BASE], start),
                md.disasm(bytes(patched[start - CP_BASE : end - CP_BASE]), start),
            ):
                if s_i.bytes != p_i.bytes:
                    self.assertIn(s_i.address, patch_addrs)
                    self.assertEqual(s_i.mnemonic, "mov.w")
                    self.assertEqual(p_i.mnemonic, "mov.w")
                    self.assertIn("#0xb20", s_i.op_str)
                    self.assertIn("#0x820", p_i.op_str)
                    diffs.append(s_i.address)
            self.assertEqual(len(diffs), count)

        def run_thumb(img: bytes, fn_addr: int, r1: int, r3: int, allowed: set[int]) -> int:
            uc = Uc(UC_ARCH_ARM, UC_MODE_THUMB)
            uc.mem_map(0x100000, 0x1200000)
            uc.mem_write(CP_BASE, img)
            uc.mem_map(0x20000000, 0x10000)
            sp = 0x20008000
            ret_addr = 0x2000FF00
            uc.reg_write(A32.UC_ARM_REG_SP, sp)
            uc.reg_write(A32.UC_ARM_REG_LR, ret_addr | 1)
            uc.reg_write(A32.UC_ARM_REG_R1, r1)
            uc.reg_write(A32.UC_ARM_REG_R3, r3)

            def hook(emu, addr, _sz, _ud):
                if addr == IMAGER_FN:
                    emu.reg_write(A32.UC_ARM_REG_R0, IMAGER_OBJ)
                    emu.reg_write(A32.UC_ARM_REG_PC, emu.reg_read(A32.UC_ARM_REG_LR))
                elif addr == MODE_CHECK_FN:
                    mode = emu.reg_read(A32.UC_ARM_REG_R1)
                    emu.reg_write(A32.UC_ARM_REG_R0, 1 if mode in allowed else 0)
                    emu.reg_write(A32.UC_ARM_REG_PC, emu.reg_read(A32.UC_ARM_REG_LR))
                elif addr == FATAL_LOG_FN:
                    raise AssertionError("unexpected fatal log call")

            uc.hook_add(UC_HOOK_CODE, hook)
            uc.emu_start(fn_addr | 1, ret_addr, count=2000)
            return uc.reg_read(A32.UC_ARM_REG_R0)

        high_fps = {0x0520, 0x0820, 0x0B20, 0x2820, 0x0521, 0x0821, 0x0B21}
        low_fps = high_fps | {0x0580, 0x0880, 0x0B80, 0x2880}
        for fn, args, allowed, exp_s, exp_p in (
            (LIVE_START, (4, 0), high_fps, 0x0B20, 0x0820),
            (REC_START, (4, 0), high_fps, 0x0B20, 0x0820),
            (REC_START, (4, 0), low_fps, 0x0B80, 0x0B80),
            (LIVE_START, (3, 0), high_fps, 0x0820, 0x0820),
            (REC_START, (3, 0), high_fps, 0x0820, 0x0820),
        ):
            self.assertEqual(run_thumb(cp_bytes, fn, *args, allowed), exp_s)
            self.assertEqual(run_thumb(bytes(patched), fn, *args, allowed), exp_p)


if __name__ == "__main__":
    unittest.main()
