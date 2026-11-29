#!/usr/bin/env python3
"""
Tests for src/wildcard_ram/:
  1. Pre-link (.o) & post-link (.so) relocation checks (positive + negative ABS64/MOVW/pwrite64).
  2. Artifact integrity (< 65,520 B, manifest SHA-256, reproducible rebuild, clean-room).
  3. Unicorn AArch64 emulation of:
     - libJit_zv_Zprobe.so (100% read-only live probe)
     - libJit_zv_Z19.so (ZV-E1 static FTP PID + .rodata COW Pass-0/1/2/3, idempotence, fail-closed)
     - libJit_zv_Z20.so (Stage-1 -> /tmp_wbshd/libWcStage2.so dlopen+unlink -> Stage-2 GOT hook + dlclose on abort)
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

try:
    from unicorn import (  # type: ignore
        UC_ARCH_ARM64,
        UC_HOOK_INTR,
        UC_MODE_ARM,
        UC_PROT_ALL,
        UC_PROT_EXEC,
        UC_PROT_READ,
        UC_PROT_WRITE,
        Uc,
    )
    from unicorn.arm64_const import (  # type: ignore
        UC_ARM64_REG_CPACR_EL1,
        UC_ARM64_REG_LR,
        UC_ARM64_REG_PC,
        UC_ARM64_REG_SP,
        UC_ARM64_REG_X0,
        UC_ARM64_REG_X1,
        UC_ARM64_REG_X2,
        UC_ARM64_REG_X3,
        UC_ARM64_REG_X8,
    )
    HAS_UNICORN = True
except ImportError:  # pragma: no cover
    UC_ARCH_ARM64 = UC_HOOK_INTR = UC_MODE_ARM = UC_PROT_ALL = UC_PROT_EXEC = UC_PROT_READ = UC_PROT_WRITE = Uc = None  # type: ignore[assignment]
    UC_ARM64_REG_CPACR_EL1 = UC_ARM64_REG_LR = UC_ARM64_REG_PC = UC_ARM64_REG_SP = 0  # type: ignore[assignment]
    UC_ARM64_REG_X0 = UC_ARM64_REG_X1 = UC_ARM64_REG_X2 = UC_ARM64_REG_X3 = UC_ARM64_REG_X8 = 0  # type: ignore[assignment]
    HAS_UNICORN = False


def _has_zig() -> bool:
    if shutil.which("zig"):
        return True
    try:
        import ziglang  # noqa: F401
        return True
    except ImportError:
        return False

from src.common.reloc_guard import MAX_BINARY_BYTES, assert_no_abs_relocs
from src.wildcard_ram.build_wildcard_ram import build_all
from src.wildcard_ram.wildcard_reloc_check import (
    inspect_prelink_or_shared,
    verify_source_guards,
)

WILDCARD_DIR = REPO_ROOT / "src/wildcard_ram"
MANIFEST_PATH = WILDCARD_DIR / "manifest_wildcard.json"

APPFW_BASE = 0x10000000
LIBJIT_BASE = 0x20000000
STAGE1_BASE = 0x30000000
STAGE2_BASE = 0x40000000
STACK_BASE = 0x50000000
STACK_SIZE = 0x20000
STUB_RET_ADDR = 0x5001E000

# Verified ZV-E1 2.02 offsets (matching wildcard_offsets.h)
ZV_LIBJIT_PLT_DLOPEN = 0x63F0
ZV_LIBJIT_PLT_DLCLOSE = 0x64B0
ZV_GOT_MENU_TABLE = 0x5641048
ZV_MENU_TABLE_OFF = 0x4B30F18
ZV_MENU_TABLE_SIZE = 0x12148
ZV_CUSTOM_GROUP_OFF = 0x10200
ZV_CUSTOM_GROUP_ID = 0x32
ZV_CUSTOM_GROUP_RID = 0x02006065
ZV_CUSTOM_STOCK_CNT = 17
ZV_CUSTOM_FREE_SLOT_OFF = 0x103A8
ZV_GOT_PAGE_TABLE = 0x5610870
ZV_PAGE_TABLE_OFF = 0x4B454C0
ZV_GOT_SET_STRING_CSTR = 0x567D010
ZV_GOT_SET_STRING_RID = 0x567DF48
ZV_GOT_NONSETTING_TREE = 0x565C260
ZV_VISIBILITY_OK_OFF = 0x1D2DCF4
ZV_PID_TABLE_OFF = 0x4FF4C00
ZV_PID_FN_ALWAYS_1_OFF = 0x28F8E48
ZV_PID_FN_SENTINEL_OFF = 0x28F8E50
ZV_MODEL_INDEX_OFF = 0x567F480
ZV_MODEL_FTP_TBL_OFF = 0x35732A8
ZV_FTP_MENU_BSS_STATE_OFF = 0x7E45B80
ZV_RUNTIME_PID_MAP_OFF = 0x7E2A260

ZV_FTP_PIDS = (
    0x05A5, 0x05A6, 0x05A7, 0x05A8, 0x05A9,
    0x05AA, 0x05AB, 0x05AC, 0x05AD, 0x05AF, 0x086B,
)

# Stock ZV-E1 instructions
INSN_ALWAYS_1 = bytes.fromhex("20008052c0035fd6")  # mov w0, #1; ret
INSN_SENTINEL = bytes.fromhex("ff4300d120008052ff0f00b9ff430091c0035fd6")
INSN_PLT_DLOPEN = bytes.fromhex("100200f011aa41f910420d9120021fd6")
INSN_PLT_DLCLOSE = bytes.fromhex("100200f011da41f910c20e9120021fd6")
INSN_RET = bytes.fromhex("c0035fd6")

BODY_EMU_SPECS: dict[str, dict[str, object]] = {
    "zve1_202": {
        "plt_dlopen": ZV_LIBJIT_PLT_DLOPEN,
        "plt_dlclose": ZV_LIBJIT_PLT_DLCLOSE,
        "got_dlopen": 0x49350,
        "got_dlclose": 0x493B0,
        "got_page_base": 0x49000,
        "insn_dlopen": INSN_PLT_DLOPEN,
        "insn_dlclose": INSN_PLT_DLCLOSE,
        "got_menu": ZV_GOT_MENU_TABLE,
        "menu_off": ZV_MENU_TABLE_OFF,
        "menu_size": ZV_MENU_TABLE_SIZE,
        "custom_group_off": ZV_CUSTOM_GROUP_OFF,
        "custom_gid": ZV_CUSTOM_GROUP_ID,
        "custom_rid": ZV_CUSTOM_GROUP_RID,
        "custom_cnt": ZV_CUSTOM_STOCK_CNT,
        "custom_free_off": ZV_CUSTOM_FREE_SLOT_OFF,
        "got_page": ZV_GOT_PAGE_TABLE,
        "page_off": ZV_PAGE_TABLE_OFF,
        "page_stride": 0x60,
        "got_cstr": ZV_GOT_SET_STRING_CSTR,
        "got_rid": ZV_GOT_SET_STRING_RID,
        "got_tree": ZV_GOT_NONSETTING_TREE,
        "nonsetting_tree_off": 0x75CA318,
        "vis_ok_off": ZV_VISIBILITY_OK_OFF,
        "desc_vis_off": 0x70,
    },
    "fx3_702": {
        "plt_dlopen": 0x6120,
        "plt_dlclose": 0x61F0,
        "got_dlopen": 0x46358,
        "got_dlclose": 0x463C0,
        "got_page_base": 0x46000,
        "insn_dlopen": bytes.fromhex("1002009011ae41f910620d9120021fd6"),
        "insn_dlclose": bytes.fromhex("1002009011e241f910020f9120021fd6"),
        "got_menu": 0x4755AD0,
        "menu_off": 0x3D24150,
        "menu_size": 0xD988,
        "custom_group_off": 0xC248,
        "custom_gid": 0x2F,
        "custom_rid": 0x020061C4,
        "custom_cnt": 12,
        "custom_free_off": 0xC378,
        "got_page": 0x46F62E8,
        "page_off": 0x3D33B18,
        "page_stride": 0x58,
        "got_cstr": 0x47CC010,
        "got_rid": 0x47CCD40,
        "got_tree": 0x47ABE48,
        "nonsetting_tree_off": 0x78AB070,
        "vis_ok_off": 0x1E34B14,
        "desc_vis_off": 0x50,
        "slot_num": 12,
        "probe_so": "libJit_fx3_Zprobe.so",
        "probe_log": "/tmp/jiritsu/fx3_wc_probe.txt",
        "probe_banner": "FX3_WILDCARD_PROBE_RO_V1",
        "z20_so": "libJit_fx3_Z20.so",
        "s1_log": "/tmp/jiritsu/fx3_wc_stage1.txt",
        "s2_log": "/tmp/jiritsu/fx3_wc_stage2.txt",
        "abort_slot_line": "RESULT=ABORT_SLOT12_NONEMPTY",
    },
    "a7s3_501": {
        "plt_dlopen": 0x60E0,
        "plt_dlclose": 0x61B0,
        "got_dlopen": 0x47358,
        "got_dlclose": 0x473C0,
        "got_page_base": 0x47000,
        "insn_dlopen": bytes.fromhex("100200b011ae41f910620d9120021fd6"),
        "insn_dlclose": bytes.fromhex("100200b011e241f910020f9120021fd6"),
        "got_menu": 0x59617B0,
        "menu_off": 0x5062538,
        "menu_size": 0x17088,
        "custom_group_off": 0x14848,
        "custom_gid": 0x34,
        "custom_rid": 0x02006065,
        "custom_cnt": 18,
        "custom_free_off": 0x14A08,
        "got_page": 0x592C668,
        "page_off": 0x50846D8,
        "page_stride": 0x60,
        "got_cstr": 0x59A3010,
        "got_rid": 0x59A40B0,
        "got_tree": 0x597F078,
        "nonsetting_tree_off": 0x75AAFB8,
        "vis_ok_off": 0x1C5DD98,
        "desc_vis_off": 0x70,
        "slot_num": 18,
        "probe_so": "libJit_s3_Zprobe.so",
        "probe_log": "/tmp/jiritsu/s3_wc_probe.txt",
        "probe_banner": "A7S3_WILDCARD_PROBE_RO_V1",
        "z20_so": "libJit_s3_Z20.so",
        "s1_log": "/tmp/jiritsu/s3_wc_stage1.txt",
        "s2_log": "/tmp/jiritsu/s3_wc_stage2.txt",
        "abort_slot_line": "RESULT=ABORT_SLOT18_NONEMPTY",
    },
}


def _parse_elf_loads_and_init(elf_bytes: bytes) -> tuple[list[tuple[int, int, int, int]], int]:
    e_phoff = struct.unpack_from("<Q", elf_bytes, 32)[0]
    e_phentsize, e_phnum = struct.unpack_from("<HH", elf_bytes, 54)
    loads = []
    dt_init = None
    for i in range(e_phnum):
        off = e_phoff + i * e_phentsize
        pt, pf, po, pva, _, pfsz, pmsz, _ = struct.unpack_from("<IIQQQQQQ", elf_bytes, off)
        if pt == 1:
            loads.append((po, pva, pfsz, pmsz))
        elif pt == 2:
            for j in range(0, pfsz, 16):
                tag, val = struct.unpack_from("<qQ", elf_bytes, po + j)
                if tag == 12:
                    dt_init = val
                elif tag == 0:
                    break
    if dt_init is None:
        raise AssertionError("ELF missing DT_INIT")
    return loads, dt_init


def _map_elf(uc: Uc, base: int, elf_bytes: bytes) -> tuple[int, int]:
    loads, dt_init = _parse_elf_loads_and_init(elf_bytes)
    min_va = min(pva for _, pva, _, _ in loads) & ~0xFFF
    max_va = max((pva + pmsz + 0xFFF) & ~0xFFF for _, pva, _, pmsz in loads)
    span = max_va - min_va
    uc.mem_map(base + min_va, span, UC_PROT_ALL)
    uc.mem_write(base + min_va, b"\x00" * span)
    for po, pva, pfsz, _ in loads:
        uc.mem_write(base + pva, elf_bytes[po : po + pfsz])
    return base + dt_init, base + max_va


def _page_map(uc: Uc, addr: int, size: int = 0x1000, perms: int = UC_PROT_ALL) -> None:
    lo = addr & ~0xFFF
    hi = (addr + size + 0xFFF) & ~0xFFF
    for p in range(lo, hi, 0x1000):
        try:
            uc.mem_map(p, 0x1000, perms)
        except Exception:
            uc.mem_protect(p, 0x1000, perms)


class WildcardEmuHarness:
    """Self-contained Unicorn AArch64 runtime for cross-body wildcard RAM helper testing."""

    def __init__(self, body: str = "zve1_202", *, stock_set_string_hook=None):
        self.body = body
        self.spec = BODY_EMU_SPECS[body]
        self.uc = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
        # Enable NEON/FP
        cpacr = self.uc.reg_read(UC_ARM64_REG_CPACR_EL1)
        self.uc.reg_write(UC_ARM64_REG_CPACR_EL1, cpacr | (3 << 20))

        self.uc.mem_map(STACK_BASE, STACK_SIZE, UC_PROT_READ | UC_PROT_WRITE)
        # Sentinel return stub (`ret` trap via LR == STUB_RET_ADDR)
        self.uc.mem_protect(STUB_RET_ADDR & ~0xFFF, 0x1000, UC_PROT_ALL)

        self.vfs: dict[str, bytearray] = {}
        self.fds: dict[int, tuple[str, int, int]] = {}
        self.next_fd = 10
        self.syscalls: list[int] = []
        self.mprotects: list[tuple[int, int, int]] = []
        self.dlopen_calls: list[tuple[str, int]] = []
        self.dlclose_calls: list[int] = []
        self.stock_cstr_calls: list[str] = []
        self.stage2_resident = False
        self.stage2_fail_after_load = False
        self._stock_cstr_cb = stock_set_string_hook

        self._setup_appfw_and_libjit()
        self.uc.hook_add(UC_HOOK_INTR, self._on_intr)

    def _setup_appfw_and_libjit(self) -> None:
        uc = self.uc
        sp = self.spec
        # libJiritsu.so PLT stubs (0x5000..0x7000)
        _page_map(uc, LIBJIT_BASE, 0x2000, UC_PROT_READ | UC_PROT_EXEC)
        _page_map(uc, LIBJIT_BASE + int(sp["plt_dlopen"]), 0x1000, UC_PROT_READ | UC_PROT_EXEC)
        uc.mem_write(LIBJIT_BASE + int(sp["plt_dlopen"]), bytes(sp["insn_dlopen"]))
        uc.mem_write(LIBJIT_BASE + int(sp["plt_dlclose"]), bytes(sp["insn_dlclose"]))
        # Hook magic trap target at libjit + got_page_base (used by PLT `ldr x17`)
        got_page_base = int(sp["got_page_base"])
        _page_map(uc, LIBJIT_BASE + got_page_base, 0x1000, UC_PROT_READ | UC_PROT_EXEC)
        self.dlopen_tramp = LIBJIT_BASE + got_page_base + 0x800
        self.dlclose_tramp = LIBJIT_BASE + got_page_base + 0x810
        # svc #0x1001 for dlopen, svc #0x1002 for dlclose, then ret
        uc.mem_write(self.dlopen_tramp, struct.pack("<II", 0xD4020021, 0xD65F03C0))
        uc.mem_write(self.dlclose_tramp, struct.pack("<II", 0xD4020041, 0xD65F03C0))
        uc.mem_write(LIBJIT_BASE + int(sp["got_dlopen"]), struct.pack("<Q", self.dlopen_tramp))
        uc.mem_write(LIBJIT_BASE + int(sp["got_dlclose"]), struct.pack("<Q", self.dlclose_tramp))

        # appFw.so slices needed by Zprobe, Z19, Z20
        vis_ok_off = int(sp["vis_ok_off"])
        pages_ro = [APPFW_BASE + vis_ok_off]
        if self.body == "zve1_202":
            pages_ro.extend([
                APPFW_BASE + ZV_PID_FN_ALWAYS_1_OFF,
                APPFW_BASE + ZV_PID_FN_SENTINEL_OFF,
                APPFW_BASE + ZV_MODEL_FTP_TBL_OFF,
            ])
        for p in pages_ro:
            _page_map(uc, p, 0x1000, UC_PROT_READ | UC_PROT_EXEC)
        uc.mem_write(APPFW_BASE + vis_ok_off, INSN_ALWAYS_1)
        if self.body == "zve1_202":
            uc.mem_write(APPFW_BASE + ZV_PID_FN_ALWAYS_1_OFF, INSN_ALWAYS_1)
            uc.mem_write(APPFW_BASE + ZV_PID_FN_SENTINEL_OFF, INSN_SENTINEL)
            uc.mem_write(APPFW_BASE + ZV_MODEL_FTP_TBL_OFF + 0x18 * 4, struct.pack("<I", 0))

        # Stock TextSprite::setString(void* sprite, const char* s) stub
        self.orig_cstr_fn = APPFW_BASE + 0x1D2E000
        _page_map(uc, self.orig_cstr_fn, 0x1000, UC_PROT_READ | UC_PROT_EXEC)
        # svc #0x1003; ret
        uc.mem_write(self.orig_cstr_fn, struct.pack("<II", 0xD4020061, 0xD65F03C0))

        # MENU_TABLE + PAGE_TABLE + GOTs
        menu_off = int(sp["menu_off"])
        menu_size = int(sp["menu_size"])
        page_off = int(sp["page_off"])
        _page_map(uc, APPFW_BASE + menu_off, menu_size + 0x2000, UC_PROT_READ)
        _page_map(uc, APPFW_BASE + page_off, 0x2000, UC_PROT_READ)
        if self.body == "zve1_202":
            _page_map(uc, APPFW_BASE + ZV_PID_TABLE_OFF, 0xE000, UC_PROT_READ)
        got_addrs = [
            int(sp["got_menu"]),
            int(sp["got_page"]),
            int(sp["got_cstr"]),
            int(sp["got_rid"]),
            int(sp["got_tree"]),
        ]
        if self.body == "zve1_202":
            got_addrs.extend([ZV_MODEL_INDEX_OFF, ZV_FTP_MENU_BSS_STATE_OFF, ZV_RUNTIME_PID_MAP_OFF])
        for g in got_addrs:
            _page_map(uc, APPFW_BASE + g, 0x1000, UC_PROT_READ | UC_PROT_WRITE)

        # Populate stock Operation Customize & free slot
        cgrp = APPFW_BASE + menu_off + int(sp["custom_group_off"])
        uc.mem_protect(cgrp & ~0xFFF, 0x2000, UC_PROT_READ | UC_PROT_WRITE)
        uc.mem_write(cgrp, struct.pack("<III", int(sp["custom_gid"]), int(sp["custom_rid"]), int(sp["custom_cnt"])))
        uc.mem_protect(cgrp & ~0xFFF, 0x2000, UC_PROT_READ)

        # Populate stock GOTs
        uc.mem_write(APPFW_BASE + int(sp["got_menu"]), struct.pack("<Q", APPFW_BASE + menu_off))
        uc.mem_write(APPFW_BASE + int(sp["got_page"]), struct.pack("<Q", APPFW_BASE + page_off))
        uc.mem_write(APPFW_BASE + int(sp["got_cstr"]), struct.pack("<Q", self.orig_cstr_fn))
        uc.mem_write(APPFW_BASE + int(sp["got_rid"]), struct.pack("<Q", APPFW_BASE + 0x1D2E100))
        uc.mem_write(APPFW_BASE + int(sp["got_tree"]), struct.pack("<Q", APPFW_BASE + int(sp["nonsetting_tree_off"])))
        if self.body == "zve1_202":
            uc.mem_write(APPFW_BASE + ZV_MODEL_INDEX_OFF, struct.pack("<I", 0x18))
            uc.mem_write(APPFW_BASE + ZV_FTP_MENU_BSS_STATE_OFF, struct.pack("<I", 1))
            uc.mem_write(APPFW_BASE + ZV_RUNTIME_PID_MAP_OFF, struct.pack("<Q", 0x12345678))

            # Populate 11 FTP PID slots cleanly (fn_sentinel, 0, 0)
            uc.mem_protect((APPFW_BASE + ZV_PID_TABLE_OFF) & ~0xFFF, 0xE000, UC_PROT_READ | UC_PROT_WRITE)
            for pid in ZV_FTP_PIDS:
                va = APPFW_BASE + ZV_PID_TABLE_OFF + pid * 0x18
                uc.mem_write(va, struct.pack("<QQQ", APPFW_BASE + ZV_PID_FN_SENTINEL_OFF, 0, 0))
            uc.mem_protect((APPFW_BASE + ZV_PID_TABLE_OFF) & ~0xFFF, 0xE000, UC_PROT_READ)

    def _build_maps_bytes(self) -> bytes:
        lines = [
            f"{APPFW_BASE:08x}-{APPFW_BASE + 0x8000000:08x} r-xp 00000000 00:00 1 /usr/lib/appFw.so",
            f"{LIBJIT_BASE:08x}-{LIBJIT_BASE + 0x60000:08x} r-xp 00000000 00:00 2 /usr/lib/libJiritsu.so",
            f"{STAGE1_BASE:08x}-{STAGE1_BASE + 0x30000:08x} r-xp 00000000 00:00 3 /tmp/jiritsu/libJit.so",
        ]
        if self.stage2_resident:
            lines.append(
                f"{STAGE2_BASE:08x}-{STAGE2_BASE + 0x30000:08x} r-xp 00000000 00:00 4 /tmp_wbshd/libWcStage2.so"
            )
        return ("\n".join(lines) + "\n").encode("ascii")

    def _read_cstr(self, addr: int, maxlen: int = 256) -> str:
        buf = bytes(self.uc.mem_read(addr, maxlen))
        end = buf.find(b"\x00")
        return (buf[:end] if end >= 0 else buf).decode("ascii", "replace")

    def _call(self, fn_addr: int, x0: int = 0, x1: int = 0) -> int:
        sp = STACK_BASE + STACK_SIZE - 0x2000
        self.uc.reg_write(UC_ARM64_REG_SP, sp)
        self.uc.reg_write(UC_ARM64_REG_LR, STUB_RET_ADDR)
        self.uc.reg_write(UC_ARM64_REG_X0, x0)
        self.uc.reg_write(UC_ARM64_REG_X1, x1)
        self.uc.emu_start(fn_addr, STUB_RET_ADDR)
        return self.uc.reg_read(UC_ARM64_REG_X0)

    def _on_intr(self, uc: Uc, intno: int, _user_data) -> None:
        pc = uc.reg_read(UC_ARM64_REG_PC)
        insn = struct.unpack("<I", bytes(uc.mem_read(pc - 4, 4)))[0]
        imm16 = (insn >> 5) & 0xFFFF

        # Magic traps from PLT/GOT stubs (imm16 != 0)
        if imm16 == 0x1001:  # dlopen(path, flags)
            path = self._read_cstr(uc.reg_read(UC_ARM64_REG_X0))
            flags = uc.reg_read(UC_ARM64_REG_X1)
            self.dlopen_calls.append((path, flags))
            if path not in self.vfs:
                uc.reg_write(UC_ARM64_REG_X0, 0)
                return
            stage2_bytes = bytes(self.vfs[path])
            # Map Stage-2 ELF in volatile memory and invoke its DT_INIT!
            saved_sp = uc.reg_read(UC_ARM64_REG_SP)
            saved_lr = uc.reg_read(UC_ARM64_REG_LR)
            self.stage2_resident = True
            self.vfs["/proc/self/maps"] = bytearray(self._build_maps_bytes())
            init2, _ = _map_elf(uc, STAGE2_BASE, stage2_bytes)
            # Nested Unicorn run cleanly via separate call or direct trampoline?
            # Inside UC_HOOK_INTR we cannot call uc.emu_start reentrantly; instead run Stage-2
            # on a fresh sub-harness sharing state OR execute via return-addr chain!
            # Better: execute Stage-2 synchronously via nested UC or return to Stage-2 first!
            # Cleanest: push Stage-1 return frame on stack and redirect PC -> init2!
            new_sp = saved_sp - 16
            uc.mem_write(new_sp, struct.pack("<QQ", saved_lr, 0xCAFE0001))
            # Save LR in x30 -> small trampoline that sets x0=0xCAFE0001 and returns to Stage-1!
            tramp = STAGE2_BASE + 0x2F000
            _page_map(uc, tramp, 0x1000, UC_PROT_READ | UC_PROT_EXEC)
            # ldr x0, [sp, #8]; ldr x30, [sp], #16; ret
            uc.mem_write(tramp, struct.pack("<III", 0xF94007E0, 0xF84107FE, 0xD65F03C0))
            uc.reg_write(UC_ARM64_REG_SP, new_sp)
            uc.reg_write(UC_ARM64_REG_LR, tramp)
            uc.reg_write(UC_ARM64_REG_PC, init2)
            return

        if imm16 == 0x1002:  # dlclose(handle)
            h = uc.reg_read(UC_ARM64_REG_X0)
            self.dlclose_calls.append(h)
            self.stage2_resident = False
            uc.reg_write(UC_ARM64_REG_X0, 0)
            return

        if imm16 == 0x1003:  # stock TextSprite::setString(sprite, s)
            s = self._read_cstr(uc.reg_read(UC_ARM64_REG_X1))
            self.stock_cstr_calls.append(s)
            return

        # Standard Linux AArch64 syscalls (svc #0)
        num = uc.reg_read(UC_ARM64_REG_X8)
        self.syscalls.append(num)
        a0 = uc.reg_read(UC_ARM64_REG_X0)
        a1 = uc.reg_read(UC_ARM64_REG_X1)
        a2 = uc.reg_read(UC_ARM64_REG_X2)
        a3 = uc.reg_read(UC_ARM64_REG_X3)

        if num == 56:  # openat(dirfd, path, flags, mode)
            path = self._read_cstr(a1)
            if path == "/proc/self/maps":
                self.vfs[path] = bytearray(self._build_maps_bytes())
            if (a2 & 0x40):  # O_CREAT
                if (a2 & 0x200) or path not in self.vfs:
                    self.vfs[path] = bytearray()
            if path not in self.vfs:
                uc.reg_write(UC_ARM64_REG_X0, (-2) & 0xFFFFFFFFFFFFFFFF)
                return
            fd = self.next_fd
            self.next_fd += 1
            self.fds[fd] = (path, 0, a2)
            uc.reg_write(UC_ARM64_REG_X0, fd)
        elif num == 57:  # close(fd)
            self.fds.pop(a0, None)
            uc.reg_write(UC_ARM64_REG_X0, 0)
        elif num == 63:  # read(fd, buf, len)
            if a0 not in self.fds:
                uc.reg_write(UC_ARM64_REG_X0, (-9) & 0xFFFFFFFFFFFFFFFF)
                return
            path, pos, _ = self.fds[a0]
            data = self.vfs[path][pos : pos + a2]
            uc.mem_write(a1, bytes(data))
            self.fds[a0] = (path, pos + len(data), self.fds[a0][2])
            uc.reg_write(UC_ARM64_REG_X0, len(data))
        elif num == 64:  # write(fd, buf, len)
            if a0 not in self.fds:
                uc.reg_write(UC_ARM64_REG_X0, (-9) & 0xFFFFFFFFFFFFFFFF)
                return
            path, pos, _ = self.fds[a0]
            chunk = bytes(uc.mem_read(a1, a2))
            buf = self.vfs[path]
            if pos + len(chunk) > len(buf):
                buf.extend(b"\x00" * (pos + len(chunk) - len(buf)))
            buf[pos : pos + len(chunk)] = chunk
            self.fds[a0] = (path, pos + len(chunk), self.fds[a0][2])
            uc.reg_write(UC_ARM64_REG_X0, len(chunk))
        elif num == 35:  # unlinkat(dirfd, path, flags)
            path = self._read_cstr(a1)
            self.vfs.pop(path, None)
            uc.reg_write(UC_ARM64_REG_X0, 0)
        elif num == 226:  # mprotect(addr, len, prot)
            self.mprotects.append((a0, a1, a2))
            uc.mem_protect(a0, a1, a2 & 7)
            uc.reg_write(UC_ARM64_REG_X0, 0)
        else:
            raise AssertionError(f"Unexpected syscall {num} at {pc - 4:#x}")


class TestWildcardRam(unittest.TestCase):
    def test_artifacts_relocs_and_reproducibility(self) -> None:
        manifest = json.loads(MANIFEST_PATH.read_text())
        self.assertFalse(manifest["persistent_writes"])
        self.assertEqual(len(manifest["artifacts"]), 7)
        zv_pinned = {
            "libJit_zv_Zprobe.so": "727b7829edd74e53a97818db777c680a55ea6a4905359d50a1eb6c902c542525",
            "libJit_zv_Z19.so": "25d3e6b8ecc8a302d20067854827ab91447d35b73b204d0f3c21527b4f9eba5f",
            "libJit_zv_Z20.so": "32244e88758c10db7f76aa21f5d4f0d414176562391b13eb7d4efd906bb3cdef",
        }
        for item in manifest["artifacts"]:
            so_path = WILDCARD_DIR / item["name"]
            self.assertTrue(so_path.exists())
            self.assertLess(so_path.stat().st_size, MAX_BINARY_BYTES)
            actual_sha = hashlib.sha256(so_path.read_bytes()).hexdigest()
            self.assertEqual(actual_sha, item["sha256"])
            if item["name"] in zv_pinned:
                self.assertEqual(actual_sha, zv_pinned[item["name"]])
            info = inspect_prelink_or_shared(so_path)
            self.assertEqual(info["forbidden_relocs"], [])
            self.assertEqual(info["pwrite64_hits"], [])
            self.assertTrue(info["clang_18_1_6"])
            assert_no_abs_relocs(so_path)

        for fname in (
            "wildcard_offsets.h",
            "wildcard_loader.h",
            "zv_wildcard_probe_ro.c",
            "zv_ftp_ram.c",
            "zv_wildcard_stage12.c",
            "wc_probe_ro.c",
            "wc_stage12.c",
        ):
            self.assertEqual(verify_source_guards(WILDCARD_DIR / fname), [])

        if _has_zig():
            with tempfile.TemporaryDirectory() as tmpd:
                rebuilt = build_all(Path(tmpd))
                for orig, reb in zip(manifest["artifacts"], rebuilt["artifacts"]):
                    self.assertEqual(orig["sha256"], reb["sha256"])
                    self.assertEqual(orig["size"], reb["size"])

        # Also run clean-room script cleanly
        proc = subprocess.run(
            [sys.executable, str(REPO_ROOT / "scripts/verify_clean_room.py")],
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertIn("CLEAN-ROOM PASS", proc.stdout)

    @unittest.skipUnless(_has_zig(), "zig/ziglang not installed")
    def test_prelink_reloc_checker_rejects_abs64_movw_and_pwrite64(self) -> None:
        with tempfile.TemporaryDirectory() as tmpd:
            td = Path(tmpd)
            # 1. R_AARCH64_ABS64 in .o data
            bad_abs = td / "bad_abs.c"
            bad_abs.write_text('static const char s[] = "hello"; const char *ptr = s;\n')
            bad_o = td / "bad_abs.o"
            subprocess.run(
                [sys.executable, "-m", "ziglang", "cc", "-target", "aarch64-linux-gnu", "-fPIC", "-c", str(bad_abs), "-o", str(bad_o)],
                check=True,
            )
            with self.assertRaises(AssertionError) as ctx:
                inspect_prelink_or_shared(bad_o, max_bytes=None)
            self.assertIn("R_AARCH64_ABS64", str(ctx.exception))

            # 2. R_AARCH64_MOVW_UABS_G0 & R_AARCH64_MOVW_SABS_G0 in .o .text
            bad_movw = td / "bad_movw.S"
            bad_movw.write_text(".text\n.globl f\nf:\n  movz x0, #:abs_g0:ext_sym\n  movz x1, #:abs_g0_s:ext_sym\n  ret\n")
            bad_movw_o = td / "bad_movw.o"
            subprocess.run(
                [sys.executable, "-m", "ziglang", "cc", "-target", "aarch64-linux-gnu", "-c", str(bad_movw), "-o", str(bad_movw_o)],
                check=True,
            )
            with self.assertRaises(AssertionError) as ctx2:
                inspect_prelink_or_shared(bad_movw_o, max_bytes=None)
            self.assertIn("MOVW_UABS_G0", str(ctx2.exception))
            self.assertIn("MOVW_SABS_G0", str(ctx2.exception))

            # 3. Synthetic pwrite64 syscall rejection
            bad_pw = td / "bad_pw.c"
            bad_pw.write_text(
                'long pw(int fd) { register long x8 __asm__("x8") = 68; register long x0 __asm__("x0") = fd; '
                '__asm__ volatile("svc #0" : "+r"(x0) : "r"(x8)); return x0; }\n'
            )
            bad_pw_so = td / "bad_pw.so"
            subprocess.run(
                [sys.executable, "-m", "ziglang", "cc", "-target", "aarch64-linux-gnu", "-shared", "-nostdlib", "-O1", str(bad_pw), "-o", str(bad_pw_so)],
                check=True,
            )
            with self.assertRaises(AssertionError) as ctx3:
                inspect_prelink_or_shared(bad_pw_so)
            self.assertIn("pwrite64", str(ctx3.exception))

    @unittest.skipUnless(HAS_UNICORN, "unicorn not installed")
    def test_emu_zprobe_read_only(self) -> None:
        h = WildcardEmuHarness()
        so = (WILDCARD_DIR / "libJit_zv_Zprobe.so").read_bytes()
        h.vfs["/tmp/jiritsu/libJit.so"] = bytearray(so)
        init_va, _ = _map_elf(h.uc, STAGE1_BASE, so)
        h._call(init_va)

        report = bytes(h.vfs["/tmp/jiritsu/zv_wc_probe.txt"]).decode("ascii")
        self.assertIn("RESULT=PROBE_OK", report)
        self.assertIn("PLT_OK=0x1", report)
        self.assertIn("MODEL_IDX=0x18", report)
        self.assertIn("MODEL_FTP_TBL=0x0", report)
        self.assertIn("FTP_SENTINELS=0xb", report)
        self.assertIn("CUSTOM_CNT=0x11", report)
        self.assertIn("SLOT17_FREE=0x1", report)
        self.assertIn("FTP_BSS_STATE=0x1", report)
        self.assertEqual(h.mprotects, [])
        self.assertNotIn(68, h.syscalls)

    @unittest.skipUnless(HAS_UNICORN, "unicorn not installed")
    def test_emu_z19_ftp_pass0_1_2_3_and_fail_closed(self) -> None:
        so = (WILDCARD_DIR / "libJit_zv_Z19.so").read_bytes()

        # Pass-0/1/2/3 happy path + idempotence
        h = WildcardEmuHarness()
        h.vfs["/tmp/jiritsu/libJit.so"] = bytearray(so)
        init_va, _ = _map_elf(h.uc, STAGE1_BASE, so)
        h._call(init_va)
        rep = bytes(h.vfs["/tmp/jiritsu/zv_ftp_ram.txt"]).decode("ascii")
        self.assertIn("RESULT=APPLY_OK feature=zv_ftp_pid_ram", rep)
        self.assertNotIn(68, h.syscalls)
        for pid in ZV_FTP_PIDS:
            q0 = struct.unpack("<Q", bytes(h.uc.mem_read(APPFW_BASE + ZV_PID_TABLE_OFF + pid * 0x18, 8)))[0]
            self.assertEqual(q0, APPFW_BASE + ZV_PID_FN_ALWAYS_1_OFF)
        mflag = struct.unpack("<I", bytes(h.uc.mem_read(APPFW_BASE + ZV_MODEL_FTP_TBL_OFF + 0x18 * 4, 4)))[0]
        self.assertEqual(mflag, 1)

        # Second invocation -> idempotent ALREADY_ACTIVE
        h._call(init_va)
        rep2 = bytes(h.vfs["/tmp/jiritsu/zv_ftp_ram.txt"]).decode("ascii")
        self.assertIn("RESULT=ALREADY_ACTIVE", rep2)

        # Pass-1 preimage mismatch -> fail closed with ZERO writes
        h_bad = WildcardEmuHarness()
        h_bad.vfs["/tmp/jiritsu/libJit.so"] = bytearray(so)
        _page_map(h_bad.uc, APPFW_BASE + ZV_PID_TABLE_OFF + 0x05AF * 0x18, 0x1000, UC_PROT_READ | UC_PROT_WRITE)
        h_bad.uc.mem_write(APPFW_BASE + ZV_PID_TABLE_OFF + 0x05AF * 0x18, struct.pack("<Q", 0xDEADBEEF))
        init_bad, _ = _map_elf(h_bad.uc, STAGE1_BASE, so)
        h_bad._call(init_bad)
        rep_bad = bytes(h_bad.vfs["/tmp/jiritsu/zv_ftp_ram.txt"]).decode("ascii")
        self.assertIn("RESULT=ABORT_PASS1_PREIMAGE", rep_bad)
        self.assertEqual(h_bad.mprotects, [])
        mflag_bad = struct.unpack("<I", bytes(h_bad.uc.mem_read(APPFW_BASE + ZV_MODEL_FTP_TBL_OFF + 0x18 * 4, 4)))[0]
        self.assertEqual(mflag_bad, 0)

        # Pass-0 executable preimage mismatch -> fail closed with ZERO writes
        h_p0 = WildcardEmuHarness()
        h_p0.vfs["/tmp/jiritsu/libJit.so"] = bytearray(so)
        _page_map(h_p0.uc, APPFW_BASE + ZV_PID_FN_ALWAYS_1_OFF, 0x1000, UC_PROT_READ | UC_PROT_WRITE)
        h_p0.uc.mem_write(APPFW_BASE + ZV_PID_FN_ALWAYS_1_OFF, b"\x00\x00\x00\x00")
        init_p0, _ = _map_elf(h_p0.uc, STAGE1_BASE, so)
        h_p0._call(init_p0)
        self.assertIn("RESULT=ABORT_PASS0_FN_PREIMAGE", bytes(h_p0.vfs["/tmp/jiritsu/zv_ftp_ram.txt"]).decode("ascii"))
        self.assertEqual(h_p0.mprotects, [])

    @unittest.skipUnless(HAS_UNICORN, "unicorn not installed")
    def test_emu_z20_stage1_stage2_dlopen_unlink_and_abort_dlclose(self) -> None:
        so = (WILDCARD_DIR / "libJit_zv_Z20.so").read_bytes()

        # 1. Happy path: Stage-1 copies to /tmp_wbshd/libWcStage2.so -> dlopen -> unlinkat -> Stage-2 pins & hooks GOT
        h = WildcardEmuHarness()
        h.vfs["/tmp/jiritsu/libJit.so"] = bytearray(so)
        init1, _ = _map_elf(h.uc, STAGE1_BASE, so)
        h._call(init1)

        self.assertEqual(h.dlopen_calls, [("/tmp_wbshd/libWcStage2.so", 2)])
        self.assertNotIn("/tmp_wbshd/libWcStage2.so", h.vfs)
        self.assertEqual(h.dlclose_calls, [])
        self.assertTrue(h.stage2_resident)
        self.assertNotIn(68, h.syscalls)

        s1_log = bytes(h.vfs["/tmp/jiritsu/zv_wc_stage1.txt"]).decode("ascii")
        s2_log = bytes(h.vfs["/tmp/jiritsu/zv_wc_stage2.txt"]).decode("ascii")
        self.assertIn("RESULT=STAGE1_PIN_OK", s1_log)
        self.assertIn("RESULT=APPLY_OK stage=2 slot=Setup/OperationCustomize/17", s2_log)

        # Verify cloned MENU_TABLE published & slot 17 wired cleanly
        got_menu = struct.unpack("<Q", bytes(h.uc.mem_read(APPFW_BASE + ZV_GOT_MENU_TABLE, 8)))[0]
        self.assertGreaterEqual(got_menu, STAGE2_BASE)
        self.assertLess(got_menu, STAGE2_BASE + 0x30000)

        clone_cgrp = got_menu + ZV_CUSTOM_GROUP_OFF
        cnt = struct.unpack("<I", bytes(h.uc.mem_read(clone_cgrp + 8, 4)))[0]
        self.assertEqual(cnt, ZV_CUSTOM_STOCK_CNT + 1)

        slot17_id, _, slot17_desc = struct.unpack("<IIQ", bytes(h.uc.mem_read(got_menu + ZV_CUSTOM_FREE_SLOT_OFF, 16)))
        self.assertEqual(slot17_id, 0x1F00)
        vis_fn = struct.unpack("<Q", bytes(h.uc.mem_read(slot17_desc + 0x70, 8)))[0]
        self.assertEqual(vis_fn, APPFW_BASE + ZV_VISIBILITY_OK_OFF)

        # Execute hooked TextSprite::setString(sprite, cstr) via GOT in Unicorn!
        hook_fn = struct.unpack("<Q", bytes(h.uc.mem_read(APPFW_BASE + ZV_GOT_SET_STRING_CSTR, 8)))[0]
        self.assertGreaterEqual(hook_fn, STAGE2_BASE)
        s_tag = STACK_BASE + 0x400
        s_norm = STACK_BASE + 0x500
        h.uc.mem_write(s_tag, b"WC_:OG\x00")
        h.uc.mem_write(s_norm, b"Movie Set.\x00")
        h._call(hook_fn, 0x1234, s_tag)
        h._call(hook_fn, 0x1234, s_norm)
        self.assertEqual(h.stock_cstr_calls, ["Wildcard Menu", "Movie Set."])

        # 2. Fail-closed Stage-2 abort -> Stage-1 MUST call libJiritsu .plt dlclose and unlink /tmp_wbshd/libWcStage2.so!
        h_abort = WildcardEmuHarness()
        h_abort.vfs["/tmp/jiritsu/libJit.so"] = bytearray(so)
        slot17_stock = APPFW_BASE + ZV_MENU_TABLE_OFF + ZV_CUSTOM_FREE_SLOT_OFF
        _page_map(h_abort.uc, slot17_stock, 0x1000, UC_PROT_READ | UC_PROT_WRITE)
        h_abort.uc.mem_write(slot17_stock, struct.pack("<Q", 0x9999))  # non-empty slot 17!
        init_ab, _ = _map_elf(h_abort.uc, STAGE1_BASE, so)
        h_abort._call(init_ab)

        self.assertNotIn("/tmp_wbshd/libWcStage2.so", h_abort.vfs)
        self.assertEqual(h_abort.dlclose_calls, [0xCAFE0001])
        self.assertFalse(h_abort.stage2_resident)
        self.assertIn("RESULT=ABORT_SLOT17_NONEMPTY", bytes(h_abort.vfs["/tmp/jiritsu/zv_wc_stage2.txt"]).decode("ascii"))
        self.assertIn("RESULT=ABORT_STAGE1_PIN_FAIL", bytes(h_abort.vfs["/tmp/jiritsu/zv_wc_stage1.txt"]).decode("ascii"))
        got_menu_ab = struct.unpack("<Q", bytes(h_abort.uc.mem_read(APPFW_BASE + ZV_GOT_MENU_TABLE, 8)))[0]
        self.assertEqual(got_menu_ab, APPFW_BASE + ZV_MENU_TABLE_OFF)

    @unittest.skipUnless(HAS_UNICORN, "unicorn not installed")
    def test_emu_fx3_and_a7s3_zprobe_read_only(self) -> None:
        for body in ("fx3_702", "a7s3_501"):
            sp = BODY_EMU_SPECS[body]
            h = WildcardEmuHarness(body)
            so = (WILDCARD_DIR / str(sp["probe_so"])).read_bytes()
            h.vfs["/tmp/jiritsu/libJit.so"] = bytearray(so)
            init_va, _ = _map_elf(h.uc, STAGE1_BASE, so)
            h._call(init_va)

            report = bytes(h.vfs[str(sp["probe_log"])]).decode("ascii")
            self.assertIn(str(sp["probe_banner"]), report)
            self.assertIn("RESULT=PROBE_OK", report)
            self.assertIn("PLT_OK=0x1", report)
            self.assertIn("VIS_OK=0x1", report)
            self.assertIn(f"PAGE_STRIDE={hex(int(sp['page_stride']))}", report)
            self.assertIn(f"CUSTOM_GID={hex(int(sp['custom_gid']))}", report)
            self.assertIn(f"CUSTOM_RID={hex(int(sp['custom_rid']))}", report)
            self.assertIn(f"CUSTOM_CNT={hex(int(sp['custom_cnt']))}", report)
            self.assertIn(f"SLOT{int(sp['slot_num'])}_FREE=0x1", report)
            self.assertEqual(h.mprotects, [])
            self.assertNotIn(68, h.syscalls)

    @unittest.skipUnless(HAS_UNICORN, "unicorn not installed")
    def test_emu_fx3_and_a7s3_z20_pass0_1_2_3_and_fail_closed(self) -> None:
        for body in ("fx3_702", "a7s3_501"):
            sp = BODY_EMU_SPECS[body]
            so = (WILDCARD_DIR / str(sp["z20_so"])).read_bytes()
            slot_num = int(sp["slot_num"])

            # 1. Happy path Pass-0/1/2/3: Stage-1 -> /tmp_wbshd/libWcStage2.so -> dlopen -> unlink -> Stage-2 GOT hook
            h = WildcardEmuHarness(body)
            h.vfs["/tmp/jiritsu/libJit.so"] = bytearray(so)
            init1, _ = _map_elf(h.uc, STAGE1_BASE, so)
            h._call(init1)

            self.assertEqual(h.dlopen_calls, [("/tmp_wbshd/libWcStage2.so", 2)])
            self.assertNotIn("/tmp_wbshd/libWcStage2.so", h.vfs)
            self.assertEqual(h.dlclose_calls, [])
            self.assertTrue(h.stage2_resident)
            self.assertNotIn(68, h.syscalls)

            s1_log = bytes(h.vfs[str(sp["s1_log"])]).decode("ascii")
            s2_log = bytes(h.vfs[str(sp["s2_log"])]).decode("ascii")
            self.assertIn("RESULT=STAGE1_PIN_OK", s1_log)
            self.assertIn(f"RESULT=APPLY_OK stage=2 slot=Setup/OperationCustomize/{slot_num}", s2_log)

            got_menu = struct.unpack("<Q", bytes(h.uc.mem_read(APPFW_BASE + int(sp["got_menu"]), 8)))[0]
            self.assertGreaterEqual(got_menu, STAGE2_BASE)
            self.assertLess(got_menu, STAGE2_BASE + 0x30000)

            clone_cgrp = got_menu + int(sp["custom_group_off"])
            cnt = struct.unpack("<I", bytes(h.uc.mem_read(clone_cgrp + 8, 4)))[0]
            self.assertEqual(cnt, int(sp["custom_cnt"]) + 1)

            slot_id, _, slot_desc = struct.unpack("<IIQ", bytes(h.uc.mem_read(got_menu + int(sp["custom_free_off"]), 16)))
            self.assertEqual(slot_id, 0x1F00)
            vis_fn = struct.unpack("<Q", bytes(h.uc.mem_read(slot_desc + int(sp["desc_vis_off"]), 8)))[0]
            self.assertEqual(vis_fn, APPFW_BASE + int(sp["vis_ok_off"]))

            # Execute hooked TextSprite::setString(sprite, cstr) via GOT in Unicorn
            hook_fn = struct.unpack("<Q", bytes(h.uc.mem_read(APPFW_BASE + int(sp["got_cstr"]), 8)))[0]
            self.assertGreaterEqual(hook_fn, STAGE2_BASE)
            s_tag = STACK_BASE + 0x400
            s_norm = STACK_BASE + 0x500
            h.uc.mem_write(s_tag, b"WC_:OG\x00")
            h.uc.mem_write(s_norm, b"Custom Key\x00")
            h._call(hook_fn, 0x1234, s_tag)
            h._call(hook_fn, 0x1234, s_norm)
            self.assertEqual(h.stock_cstr_calls, ["Wildcard Menu", "Custom Key"])

            # Second invocation -> idempotent ALREADY_INSTALLED
            h._call(init1)
            self.assertIn("RESULT=ALREADY_INSTALLED", bytes(h.vfs[str(sp["s1_log"])]).decode("ascii"))

            # 2. Pass-0 VIS_PREIMAGE mismatch -> Stage-2 aborts, Stage-1 dlclose + unlink
            h_p0 = WildcardEmuHarness(body)
            h_p0.vfs["/tmp/jiritsu/libJit.so"] = bytearray(so)
            _page_map(h_p0.uc, APPFW_BASE + int(sp["vis_ok_off"]), 0x1000, UC_PROT_READ | UC_PROT_WRITE)
            h_p0.uc.mem_write(APPFW_BASE + int(sp["vis_ok_off"]), b"\x00\x00\x00\x00")
            init_p0, _ = _map_elf(h_p0.uc, STAGE1_BASE, so)
            h_p0._call(init_p0)
            self.assertEqual(h_p0.dlclose_calls, [0xCAFE0001])
            self.assertFalse(h_p0.stage2_resident)
            self.assertIn("RESULT=ABORT_VIS_PREIMAGE", bytes(h_p0.vfs[str(sp["s2_log"])]).decode("ascii"))
            self.assertIn("RESULT=ABORT_STAGE1_PIN_FAIL", bytes(h_p0.vfs[str(sp["s1_log"])]).decode("ascii"))

            # 3. Pass-1 non-empty free slot -> Stage-2 aborts, Stage-1 dlclose + unlink, GOT unchanged
            h_ab = WildcardEmuHarness(body)
            h_ab.vfs["/tmp/jiritsu/libJit.so"] = bytearray(so)
            slot_stock = APPFW_BASE + int(sp["menu_off"]) + int(sp["custom_free_off"])
            _page_map(h_ab.uc, slot_stock, 0x1000, UC_PROT_READ | UC_PROT_WRITE)
            h_ab.uc.mem_write(slot_stock, struct.pack("<Q", 0x9999))
            init_ab, _ = _map_elf(h_ab.uc, STAGE1_BASE, so)
            h_ab._call(init_ab)
            self.assertNotIn("/tmp_wbshd/libWcStage2.so", h_ab.vfs)
            self.assertEqual(h_ab.dlclose_calls, [0xCAFE0001])
            self.assertFalse(h_ab.stage2_resident)
            self.assertIn(str(sp["abort_slot_line"]), bytes(h_ab.vfs[str(sp["s2_log"])]).decode("ascii"))
            self.assertIn("RESULT=ABORT_STAGE1_PIN_FAIL", bytes(h_ab.vfs[str(sp["s1_log"])]).decode("ascii"))
            got_menu_ab = struct.unpack("<Q", bytes(h_ab.uc.mem_read(APPFW_BASE + int(sp["got_menu"]), 8)))[0]
            self.assertEqual(got_menu_ab, APPFW_BASE + int(sp["menu_off"]))


if __name__ == "__main__":
    unittest.main()
