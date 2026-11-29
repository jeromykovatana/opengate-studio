#!/usr/bin/env python3
"""Generate ZV-E1 2.02 synthetic Shutter Angle AArch64 caves, design JSONs, and C header."""

from __future__ import annotations

import json
import os
import struct
from typing import Dict, List, Tuple

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
ZV_APPFW = os.path.join(ROOT, "firmwares/zve1/ghidra_targets/appFw.so")
OUT_JSON_DOCS = os.path.join(ROOT, "docs/designs/shutter_angle_zv_202.json")
OUT_JSON_STUDIO = os.path.join(ROOT, "sony-opengate-studio/designs/shutter_angle_zv_202.json")
OUT_HEADER = os.path.join(ROOT, "sony-opengate-studio/src/zve1_202/expected_ap_shutter_zv_v1.h")

ZV_SHA256 = "88146fa5f5844b45de9f20ab5f1750aa6e821e10658af37f88ce7d4d76a833f8"
ZV_SIZE = 99_762_272

# Reserved memory caves (strictly disjoint from cine-ei, lcdcycle_zv_v1, cineprobe)
RX_CAVE_BASE = 0x017d2000
RX_CAVE_LIMIT = 0x017d4000  # 8192 B max
RW_STATE_BASE = 0x09691f00
RW_STATE_SIZE = 256         # 0x09691f00..0x09691fff

# State struct offsets at RW_STATE_BASE
OFF_MAGIC        = 0x00  # u32 0x5A565341 ('ZVSA')
OFF_ENABLED      = 0x04  # u32 0/1 (default 1 on apply)
OFF_ANGLE_IDX    = 0x08  # u32 0..18 (default 6 -> 180.0 deg)
OFF_GUARD        = 0x0c  # u32 re-entrancy guard
OFF_LAST_FPS     = 0x10  # u32 fps_x100
OFF_TGT_NUMER    = 0x14  # u32 computed shutter numer
OFF_TGT_DENOM    = 0x18  # u32 computed shutter denom
OFF_ACT_NUMER    = 0x1c  # u32 matched valid entry numer
OFF_ACT_DENOM    = 0x20  # u32 matched valid entry denom
OFF_MODE_OK      = 0x24  # u32 cached Movie/S&Q Manual-Tv gate
OFF_TOGGLE_CNT   = 0x28  # u32 key toggle counter
OFF_APPLY_CNT    = 0x2c  # u32 shutter apply counter
OFF_LAST_KEY     = 0x30  # u32 last seen key code
OFF_OSD_BUF      = 0x40  # char[32] formatted live angle UTF-8 ("180°", etc.)

STATE_MAGIC = 0x5A565341
DEFAULT_ANGLE_IDX = 6  # 180.0 deg
TOGGLE_KEY_C1 = 0x02150002  # C1 (Product Showcase/Custom1) - conflict-free with C2 (0x2150003)
OSD_SENTINEL = 0x41         # 'A' in x1_out + 0x40 (bulb byte slot)
OSD_RAW_STR_PAT = 0x0200a0c2  # ZV-E1 stock "%1" verbatim string pattern ID

# ZV-E1 2.02 verified firmware addresses
ADDR_DIAL_TV             = 0x01c42874
ADDR_DIAL_WHEEL          = 0x01c4e28c
ADDR_FPS_SYNC            = 0x025d7728
ADDR_SQ_FPS_SYNC         = 0x026b15f0
ADDR_KEY_DISPATCH_BL     = 0x01f7c7b8
ADDR_KEY_DISPATCH_INNER  = 0x01f7b6ac
ADDR_OSD_FORMAT          = 0x0248c674
ADDR_OSD_VIEW_MP         = 0x01990fb0
ADDR_OSD_LIVEVIEW        = 0x022449b4

ADDR_SET_SHUT_SEQ        = 0x0268e8d0
ADDR_BUILD_VALID_LIST    = 0x02d13e28
ADDR_IS_MANUAL_A         = 0x01cac648
ADDR_IS_MANUAL_B         = 0x01cac670
ADDR_GET_SYSMODE         = 0x028bf4a8
ADDR_SYSMODE_IS_STILL    = 0x02d0e1a8
ADDR_SYSMODE_IS_MOVIE    = 0x02d0e278
ADDR_SYSMODE_IS_SQ       = 0x02d0e364
ADDR_GET_CUR_SHUTTER     = 0x028aada4
ADDR_GET_EXP_MODE        = 0x028b06a8
ADDR_GET_LIMIT_MODE      = 0x028d4ddc
ADDR_GET_MOVIE_FPS       = 0x028a6a34
ADDR_GET_NTSC_PAL        = 0x025b79f0
ADDR_GET_SQ_FPS          = 0x028a9b60
ADDR_LOCK_ACQUIRE        = 0x02dba780
ADDR_LOCK_RELEASE        = 0x02dba38c
ADDR_CTRL_LOCK           = 0x025b4624
ADDR_CTRL_UNLOCK         = 0x025b4634
ADDR_OSD_TOKENS_INIT     = 0x0192a608
ADDR_OSD_TOKEN_SLOT      = 0x019acb68
ADDR_OSD_TOKEN_SET_STR   = 0x01953bbc
ADDR_SHUTTER_TABLE       = 0x045b0f98
ADDR_VTABLE_PTR_GOT      = 0x05619d90

# 19 Sony cinema angles (mdeg) matching FX3 7.02 @ 0x3975f90
ANGLES_MDEG = [
    360000, 300000, 270000, 240000, 216000, 210000, 180000, 172800, 150000,
    144000, 120000, 90000, 86400, 72000, 45000, 30000, 22500, 11250, 5600,
]

ANGLES_OSD = [
    "360\u00b0", "300\u00b0", "270\u00b0", "240\u00b0",
    "216\u00b0", "210\u00b0", "180\u00b0", "172.8\u00b0",
    "150\u00b0", "144\u00b0", "120\u00b0", "90\u00b0",
    "86.4\u00b0", "72\u00b0", "45\u00b0", "30\u00b0",
    "22.5\u00b0", "11.25\u00b0", "5.6\u00b0",
]

# FX3 7.02 verified FPS tables
MOVIE_FPS_X100 = [5994, 5000, 2997, 2500, 2398, 11988, 10000, 2400]
SQ_FPS_LIST = [240, 200, 120, 100, 60, 50, 30, 25, 15, 12, 8, 6, 4, 3, 2, 1]


# --- Minimal deterministic AArch64 assembler ---
COND = {
    "eq": 0x0, "ne": 0x1, "hs": 0x2, "cs": 0x2, "lo": 0x3, "cc": 0x3,
    "mi": 0x4, "pl": 0x5, "vs": 0x6, "vc": 0x7, "hi": 0x8, "ls": 0x9,
    "ge": 0xa, "lt": 0xb, "gt": 0xc, "le": 0xd, "al": 0xe,
}


def _reg(name: str) -> Tuple[int, int]:
    name = name.strip().lower()
    if name == "sp" or name == "xzr" or name == "wzr":
        return (1 if name[0] != "w" else 0, 31)
    is64 = 1 if name[0] == "x" else 0
    return (is64, int(name[1:]))


class Asm:
    def __init__(self, base: int):
        self.base = base
        self.code = bytearray()
        self.labels: Dict[str, int] = {}
        self.fixups: List[Tuple[int, str, str, int]] = []  # (off, kind, target, extra)

    @property
    def pc(self) -> int:
        return self.base + len(self.code)

    def align(self, n: int) -> None:
        while len(self.code) % n:
            self.code += b"\x00"

    def label(self, name: str) -> int:
        assert name not in self.labels, f"Duplicate label {name}"
        self.labels[name] = self.pc
        return self.pc

    def emit32(self, word: int) -> None:
        self.code += struct.pack("<I", word & 0xffffffff)

    def bytes_data(self, b: bytes) -> None:
        self.code += b

    def nop(self) -> None:
        self.emit32(0xd503201f)

    def ret(self) -> None:
        self.emit32(0xd65f03c0)

    def b(self, target) -> None:
        if isinstance(target, int):
            delta = (target - self.pc) >> 2
            assert -(1 << 25) <= delta < (1 << 25)
            self.emit32(0x14000000 | (delta & 0x3ffffff))
        else:
            self.fixups.append((len(self.code), "b26", target, 0))
            self.emit32(0x14000000)

    def bl(self, target) -> None:
        if isinstance(target, int):
            delta = (target - self.pc) >> 2
            assert -(1 << 25) <= delta < (1 << 25)
            self.emit32(0x94000000 | (delta & 0x3ffffff))
        else:
            self.fixups.append((len(self.code), "b26", target, 0x80000000))
            self.emit32(0x94000000)

    def b_cond(self, cond: str, target) -> None:
        c = COND[cond]
        if isinstance(target, int):
            delta = (target - self.pc) >> 2
            assert -(1 << 18) <= delta < (1 << 18)
            self.emit32(0x54000000 | ((delta & 0x7ffff) << 5) | c)
        else:
            self.fixups.append((len(self.code), "b19", target, c))
            self.emit32(0x54000000 | c)

    def cbz(self, rt: str, target) -> None:
        sf, r = _reg(rt)
        self.fixups.append((len(self.code), "b19", target, 0))
        self.emit32((sf << 31) | 0x34000000 | r)

    def cbnz(self, rt: str, target) -> None:
        sf, r = _reg(rt)
        self.fixups.append((len(self.code), "b19", target, 0))
        self.emit32((sf << 31) | 0x35000000 | r)

    def adr(self, rd: str, target) -> None:
        _, r = _reg(rd)
        if isinstance(target, int):
            imm = target - self.pc
            assert -(1 << 20) <= imm < (1 << 20)
            immlo = imm & 3
            immhi = (imm >> 2) & 0x7ffff
            self.emit32(0x10000000 | (immlo << 29) | (immhi << 5) | r)
        else:
            self.fixups.append((len(self.code), "adr", target, r))
            self.emit32(0x10000000 | r)

    def adrp_add(self, rd: str, target) -> None:
        _, r = _reg(rd)
        if isinstance(target, int):
            pc_page = self.pc & ~0xfff
            tgt_page = target & ~0xfff
            delta_pages = (tgt_page - pc_page) >> 12
            immlo = delta_pages & 3
            immhi = (delta_pages >> 2) & 0x7ffff
            self.emit32(0x90000000 | (immlo << 29) | (immhi << 5) | r)
            self.add_imm(f"x{r}", f"x{r}", target & 0xfff)
        else:
            self.fixups.append((len(self.code), "adrp_add", target, r))
            self.emit32(0x90000000 | r)
            self.emit32(0x91000000 | (r << 5) | r)

    def mov_reg(self, rd: str, rm: str) -> None:
        sf, d = _reg(rd)
        _, m = _reg(rm)
        if d == 31 or m == 31:
            # add rd, rm, #0 (handles sp!)
            self.emit32((sf << 31) | 0x11000000 | (m << 5) | d)
        else:
            # orr rd, wzr/xzr, rm
            self.emit32((sf << 31) | 0x2a0003e0 | (m << 16) | d)

    def movz(self, rd: str, imm16: int, shift: int = 0) -> None:
        sf, d = _reg(rd)
        hw = shift // 16
        self.emit32((sf << 31) | 0x52800000 | (hw << 21) | ((imm16 & 0xffff) << 5) | d)

    def movk(self, rd: str, imm16: int, shift: int = 0) -> None:
        sf, d = _reg(rd)
        hw = shift // 16
        self.emit32((sf << 31) | 0x72800000 | (hw << 21) | ((imm16 & 0xffff) << 5) | d)

    def mov_imm(self, rd: str, val: int) -> None:
        sf, _ = _reg(rd)
        val &= 0xffffffffffffffff if sf else 0xffffffff
        self.movz(rd, val & 0xffff, 0)
        for sh in (16, 32, 48):
            if sh >= (64 if sf else 32):
                break
            part = (val >> sh) & 0xffff
            if part:
                self.movk(rd, part, sh)

    def add_imm(self, rd: str, rn: str, imm12: int, lsl12: int = 0) -> None:
        sf, d = _reg(rd)
        _, n = _reg(rn)
        assert 0 <= imm12 < 4096
        self.emit32((sf << 31) | 0x11000000 | (lsl12 << 22) | (imm12 << 10) | (n << 5) | d)

    def sub_imm(self, rd: str, rn: str, imm12: int, lsl12: int = 0) -> None:
        sf, d = _reg(rd)
        _, n = _reg(rn)
        assert 0 <= imm12 < 4096
        self.emit32((sf << 31) | 0x51000000 | (lsl12 << 22) | (imm12 << 10) | (n << 5) | d)

    def add_reg(self, rd: str, rn: str, rm: str, lsl: int = 0) -> None:
        sf, d = _reg(rd)
        _, n = _reg(rn)
        _, m = _reg(rm)
        self.emit32((sf << 31) | 0x0b000000 | (m << 16) | (lsl << 10) | (n << 5) | d)

    def add_uxtw(self, rd: str, rn: str, rm: str, lsl: int = 0) -> None:
        sf, d = _reg(rd)
        _, n = _reg(rn)
        _, m = _reg(rm)
        self.emit32((sf << 31) | 0x0b204000 | (m << 16) | (lsl << 10) | (n << 5) | d)

    def sub_reg(self, rd: str, rn: str, rm: str) -> None:
        sf, d = _reg(rd)
        _, n = _reg(rn)
        _, m = _reg(rm)
        self.emit32((sf << 31) | 0x4b000000 | (m << 16) | (n << 5) | d)

    def cmp_imm(self, rn: str, imm12: int) -> None:
        sf, n = _reg(rn)
        assert 0 <= imm12 < 4096
        self.emit32((sf << 31) | 0x7100001f | (imm12 << 10) | (n << 5))

    def cmp_reg(self, rn: str, rm: str) -> None:
        sf, n = _reg(rn)
        _, m = _reg(rm)
        self.emit32((sf << 31) | 0x6b00001f | (m << 16) | (n << 5))

    def tst_imm1(self, rn: str, bit_n: int = 0) -> None:
        # Simplified for tst w0, #1 / tst w0, #0xff
        sf, n = _reg(rn)
        if bit_n == 1:
            self.emit32((sf << 31) | 0x7200001f | (n << 5))  # tst rn, #1
        elif bit_n == 0xff:
            self.emit32((sf << 31) | 0x72001c1f | (n << 5))  # tst rn, #0xff
        else:
            raise ValueError(bit_n)

    def and_imm(self, rd: str, rn: str, mask: int) -> None:
        sf, d = _reg(rd)
        _, n = _reg(rn)
        if mask == 0xff:
            self.emit32((sf << 31) | 0x12001c00 | (n << 5) | d)
        elif mask == 1:
            self.emit32((sf << 31) | 0x12000000 | (n << 5) | d)
        elif mask == 0x1f:
            self.emit32((sf << 31) | 0x12001000 | (n << 5) | d)
        else:
            raise ValueError(mask)

    def orr_reg(self, rd: str, rn: str, rm: str, lsl: int = 0) -> None:
        sf, d = _reg(rd)
        _, n = _reg(rn)
        _, m = _reg(rm)
        self.emit32((sf << 31) | 0x2a000000 | (m << 16) | (lsl << 10) | (n << 5) | d)

    def eor_imm1(self, rd: str, rn: str) -> None:
        sf, d = _reg(rd)
        _, n = _reg(rn)
        self.emit32((sf << 31) | 0x52000000 | (n << 5) | d)

    def mul(self, rd: str, rn: str, rm: str) -> None:
        sf, d = _reg(rd)
        _, n = _reg(rn)
        _, m = _reg(rm)
        self.emit32((sf << 31) | 0x1b007c00 | (m << 16) | (n << 5) | d)

    def umull(self, xd: str, wn: str, wm: str) -> None:
        _, d = _reg(xd)
        _, n = _reg(wn)
        _, m = _reg(wm)
        self.emit32(0x9ba07c00 | (m << 16) | (n << 5) | d)

    def udiv(self, rd: str, rn: str, rm: str) -> None:
        sf, d = _reg(rd)
        _, n = _reg(rn)
        _, m = _reg(rm)
        self.emit32((sf << 31) | 0x1ac00800 | (m << 16) | (n << 5) | d)

    def lsr_imm(self, rd: str, rn: str, sh: int) -> None:
        sf, d = _reg(rd)
        _, n = _reg(rn)
        imms = 63 if sf else 31
        nbit = 1 if sf else 0
        self.emit32((sf << 31) | (nbit << 22) | 0x53000000 | (sh << 16) | (imms << 10) | (n << 5) | d)

    def lsl_imm(self, rd: str, rn: str, sh: int) -> None:
        sf, d = _reg(rd)
        _, n = _reg(rn)
        bits = 64 if sf else 32
        immr = (-sh) % bits
        imms = bits - 1 - sh
        nbit = 1 if sf else 0
        self.emit32((sf << 31) | (nbit << 22) | 0x53000000 | (immr << 16) | (imms << 10) | (n << 5) | d)

    def blr(self, rn: str) -> None:
        _, n = _reg(rn)
        self.emit32(0xd63f0000 | (n << 5))

    def csel(self, rd: str, rn: str, rm: str, cond: str) -> None:
        sf, d = _reg(rd)
        _, n = _reg(rn)
        _, m = _reg(rm)
        c = COND[cond]
        self.emit32((sf << 31) | 0x1a800000 | (m << 16) | (c << 12) | (n << 5) | d)

    def ldr_uoff(self, rt: str, rn: str, imm: int = 0) -> None:
        sf, t = _reg(rt)
        _, n = _reg(rn)
        scale = 3 if sf else 2
        assert imm >= 0 and imm % (1 << scale) == 0
        imm12 = imm >> scale
        assert imm12 < 4096
        size = 3 if sf else 2
        self.emit32((size << 30) | 0x39400000 | (imm12 << 10) | (n << 5) | t)

    def str_uoff(self, rt: str, rn: str, imm: int = 0) -> None:
        sf, t = _reg(rt)
        _, n = _reg(rn)
        scale = 3 if sf else 2
        assert imm >= 0 and imm % (1 << scale) == 0
        imm12 = imm >> scale
        assert imm12 < 4096
        size = 3 if sf else 2
        self.emit32((size << 30) | 0x39000000 | (imm12 << 10) | (n << 5) | t)

    def ldrh_uoff(self, wt: str, rn: str, imm: int = 0) -> None:
        _, t = _reg(wt)
        _, n = _reg(rn)
        assert imm >= 0 and imm % 2 == 0
        self.emit32(0x79400000 | ((imm >> 1) << 10) | (n << 5) | t)

    def ldrh_idx(self, wt: str, xn: str, wm: str) -> None:
        _, t = _reg(wt)
        _, n = _reg(xn)
        _, m = _reg(wm)
        self.emit32(0x78605800 | (m << 16) | (n << 5) | t)  # ldrh wt, [xn, wm, uxtw #1]

    def ldrb_uoff(self, wt: str, rn: str, imm: int = 0) -> None:
        _, t = _reg(wt)
        _, n = _reg(rn)
        assert 0 <= imm < 4096
        self.emit32(0x39400000 | (imm << 10) | (n << 5) | t)

    def ldrb_idx(self, wt: str, xn: str, wm: str) -> None:
        _, t = _reg(wt)
        _, n = _reg(xn)
        _, m = _reg(wm)
        self.emit32(0x38604800 | (m << 16) | (n << 5) | t)  # ldrb wt, [xn, wm, uxtw]

    def strb_uoff(self, wt: str, rn: str, imm: int = 0) -> None:
        _, t = _reg(wt)
        _, n = _reg(rn)
        assert 0 <= imm < 4096
        self.emit32(0x39000000 | (imm << 10) | (n << 5) | t)

    def strh_uoff(self, wt: str, rn: str, imm: int = 0) -> None:
        _, t = _reg(wt)
        _, n = _reg(rn)
        assert imm >= 0 and imm % 2 == 0
        self.emit32(0x79000000 | ((imm >> 1) << 10) | (n << 5) | t)

    def ldr_w_idx(self, wt: str, xn: str, wm: str) -> None:
        _, t = _reg(wt)
        _, n = _reg(xn)
        _, m = _reg(wm)
        self.emit32(0xb8605800 | (m << 16) | (n << 5) | t)  # ldr wt, [xn, wm, uxtw #2]

    def ldr_x_idx(self, xt: str, xn: str, xm: str) -> None:
        _, t = _reg(xt)
        _, n = _reg(xn)
        _, m = _reg(xm)
        self.emit32(0xf8607800 | (m << 16) | (n << 5) | t)  # ldr xt, [xn, xm, lsl #3]

    def stp_pre(self, rt1: str, rt2: str, rn: str, imm: int) -> None:
        sf, t1 = _reg(rt1)
        _, t2 = _reg(rt2)
        _, n = _reg(rn)
        scale = 3 if sf else 2
        assert imm % (1 << scale) == 0
        s_imm = imm >> scale
        assert -64 <= s_imm <= 63, f"stp_pre imm out of range: {imm}"
        imm7 = s_imm & 0x7f
        opc = 2 if sf else 0
        self.emit32((opc << 30) | 0x29800000 | (imm7 << 15) | (t2 << 10) | (n << 5) | t1)

    def ldp_post(self, rt1: str, rt2: str, rn: str, imm: int) -> None:
        sf, t1 = _reg(rt1)
        _, t2 = _reg(rt2)
        _, n = _reg(rn)
        scale = 3 if sf else 2
        assert imm % (1 << scale) == 0
        s_imm = imm >> scale
        assert -64 <= s_imm <= 63, f"ldp_post imm out of range: {imm}"
        imm7 = s_imm & 0x7f
        opc = 2 if sf else 0
        self.emit32((opc << 30) | 0x28c00000 | (imm7 << 15) | (t2 << 10) | (n << 5) | t1)

    def stp_uoff(self, rt1: str, rt2: str, rn: str, imm: int) -> None:
        sf, t1 = _reg(rt1)
        _, t2 = _reg(rt2)
        _, n = _reg(rn)
        scale = 3 if sf else 2
        assert imm % (1 << scale) == 0
        s_imm = imm >> scale
        assert -64 <= s_imm <= 63, f"stp_uoff imm out of range: {imm}"
        imm7 = s_imm & 0x7f
        opc = 2 if sf else 0
        self.emit32((opc << 30) | 0x29000000 | (imm7 << 15) | (t2 << 10) | (n << 5) | t1)

    def ldp_uoff(self, rt1: str, rt2: str, rn: str, imm: int) -> None:
        sf, t1 = _reg(rt1)
        _, t2 = _reg(rt2)
        _, n = _reg(rn)
        scale = 3 if sf else 2
        assert imm % (1 << scale) == 0
        s_imm = imm >> scale
        assert -64 <= s_imm <= 63, f"ldp_uoff imm out of range: {imm}"
        imm7 = s_imm & 0x7f
        opc = 2 if sf else 0
        self.emit32((opc << 30) | 0x29400000 | (imm7 << 15) | (t2 << 10) | (n << 5) | t1)

    def finalize(self) -> bytes:
        for off, kind, target, extra in self.fixups:
            pc = self.base + off
            tgt = self.labels[target] if isinstance(target, str) else target
            if kind == "b26":
                delta = (tgt - pc) >> 2
                assert -(1 << 25) <= delta < (1 << 25), f"b26 range error to {target}"
                word = struct.unpack_from("<I", self.code, off)[0]
                word = (word & 0xfc000000) | (delta & 0x3ffffff)
                struct.pack_into("<I", self.code, off, word)
            elif kind == "b19":
                delta = (tgt - pc) >> 2
                assert -(1 << 18) <= delta < (1 << 18), f"b19 range error to {target}"
                word = struct.unpack_from("<I", self.code, off)[0]
                word = (word & 0xff00001f) | ((delta & 0x7ffff) << 5)
                struct.pack_into("<I", self.code, off, word)
            elif kind == "adr":
                imm = tgt - pc
                assert -(1 << 20) <= imm < (1 << 20)
                immlo = imm & 3
                immhi = (imm >> 2) & 0x7ffff
                word = 0x10000000 | (immlo << 29) | (immhi << 5) | extra
                struct.pack_into("<I", self.code, off, word)
            elif kind == "adrp_add":
                pc_page = pc & ~0xfff
                tgt_page = tgt & ~0xfff
                dp = (tgt_page - pc_page) >> 12
                immlo = dp & 3
                immhi = (dp >> 2) & 0x7ffff
                w0 = 0x90000000 | (immlo << 29) | (immhi << 5) | extra
                w1 = 0x91000000 | ((tgt & 0xfff) << 10) | (extra << 5) | extra
                struct.pack_into("<II", self.code, off, w0, w1)
            else:
                raise ValueError(kind)
        return bytes(self.code)


def encode_b(from_va: int, to_va: int) -> bytes:
    delta = (to_va - from_va) >> 2
    assert -(1 << 25) <= delta < (1 << 25)
    return struct.pack("<I", 0x14000000 | (delta & 0x3ffffff))


def encode_bl(from_va: int, to_va: int) -> bytes:
    delta = (to_va - from_va) >> 2
    assert -(1 << 25) <= delta < (1 << 25)
    return struct.pack("<I", 0x94000000 | (delta & 0x3ffffff))


def build_cave() -> Tuple[bytes, Dict[str, int]]:
    a = Asm(RX_CAVE_BASE)

    # --- Static tables at start of RX cave ---
    a.label("tbl_angles_mdeg")
    for mdeg in ANGLES_MDEG:
        a.bytes_data(struct.pack("<I", mdeg))

    a.label("tbl_movie_fps_x100")
    for fps in MOVIE_FPS_X100:
        a.bytes_data(struct.pack("<H", fps))

    a.label("tbl_sq_fps")
    a.bytes_data(bytes(SQ_FPS_LIST))

    a.label("tbl_angles_osd")
    for s in ANGLES_OSD:
        raw = s.encode("utf-8")
        assert len(raw) < 12
        a.bytes_data(raw.ljust(12, b"\x00"))

    a.align(4)

    # --- Helper: zvsa_state() -> x0 = RW_STATE_BASE ---
    # Also initializes default state if magic != STATE_MAGIC (safety)
    a.label("fn_get_state")
    a.adrp_add("x0", RW_STATE_BASE)
    a.ldr_uoff("w1", "x0", OFF_MAGIC)
    a.mov_imm("w2", STATE_MAGIC)
    a.cmp_reg("w1", "w2")
    a.b_cond("eq", "get_state_ok")
    a.str_uoff("w2", "x0", OFF_MAGIC)
    a.movz("w1", 1)
    a.str_uoff("w1", "x0", OFF_ENABLED)
    a.movz("w1", DEFAULT_ANGLE_IDX)
    a.str_uoff("w1", "x0", OFF_ANGLE_IDX)
    a.str_uoff("wzr", "x0", OFF_GUARD)
    a.label("get_state_ok")
    a.ret()

    # --- Helper: zvsa_is_movie_manual_tv() -> w0 = 0/1 ---
    # Strictly checks:
    #   1) NOT Still mode (sysmode_is_still == 0)
    #   2) Either Movie Manual-Tv (is_manual_a() | is_manual_b()),
    #      OR S&Q Manual-Tv (is_manual_b() || (sysmode_is_sq() && vtable+0xae8 == 4))
    a.label("fn_is_movie_manual_tv")
    a.stp_pre("x29", "x30", "sp", -0x30)
    a.mov_reg("x29", "sp")
    a.stp_uoff("x19", "x20", "sp", 0x10)
    a.add_imm("x19", "x29", 0x28)
    a.mov_reg("x0", "x19")
    a.bl(ADDR_LOCK_ACQUIRE)
    a.bl(ADDR_GET_SYSMODE)
    a.ldr_uoff("w20", "x0", 0)
    a.mov_reg("x0", "x19")
    a.bl(ADDR_LOCK_RELEASE)
    # Gate out Still mode explicitly
    a.mov_reg("w0", "w20")
    a.bl(ADDR_SYSMODE_IS_STILL)
    a.tst_imm1("w0", 0xff)
    a.b_cond("ne", "manual_tv_false")
    # Check Movie or S&Q system mode
    a.mov_reg("w0", "w20")
    a.bl(ADDR_SYSMODE_IS_MOVIE)
    a.tst_imm1("w0", 0xff)
    a.b_cond("ne", "manual_tv_check_pred")
    a.mov_reg("w0", "w20")
    a.bl(ADDR_SYSMODE_IS_SQ)
    a.tst_imm1("w0", 0xff)
    a.b_cond("eq", "manual_tv_false")
    a.label("manual_tv_check_pred")
    a.bl(ADDR_IS_MANUAL_A)
    a.and_imm("w19", "w0", 1)
    a.cbnz("w19", "manual_tv_true")
    a.bl(ADDR_IS_MANUAL_B)
    a.and_imm("w19", "w0", 1)
    a.cbnz("w19", "manual_tv_true")
    # Also support S&Q Tv-Priority (S mode: vtable+0xae8 == 4)
    a.mov_reg("w0", "w20")
    a.bl(ADDR_SYSMODE_IS_SQ)
    a.tst_imm1("w0", 0xff)
    a.b_cond("eq", "manual_tv_false")
    a.adrp_add("x0", ADDR_VTABLE_PTR_GOT)
    a.ldr_uoff("x0", "x0", 0)
    a.cbz("x0", "manual_tv_false")
    a.add_imm("x0", "x0", 0x10)
    a.str_uoff("x0", "x29", 0x28)
    a.ldr_uoff("x1", "x0", 0xae8)
    a.add_imm("x0", "x29", 0x28)
    a.blr("x1")
    a.cmp_imm("w0", 4)
    a.b_cond("eq", "manual_tv_true")
    a.label("manual_tv_false")
    a.movz("w0", 0)
    a.b("manual_tv_done")
    a.label("manual_tv_true")
    a.movz("w0", 1)
    a.label("manual_tv_done")
    a.mov_reg("w19", "w0")
    a.adrp_add("x1", RW_STATE_BASE)
    a.str_uoff("w19", "x1", OFF_MODE_OK)
    a.mov_reg("w0", "w19")
    a.ldp_uoff("x19", "x20", "sp", 0x10)
    a.ldp_post("x29", "x30", "sp", 0x30)
    a.ret()

    # --- Helper: zvsa_get_effective_fps_x100() -> w0 = fps_x100 ---
    # Reads sysmode -> if S&Q: get_sq_fps() -> tbl_sq_fps[idx]*100
    #               else:     get_movie_rec_fps()[get_ntsc_pal()] -> tbl_movie_fps_x100[idx]
    a.label("fn_get_fps_x100")
    a.stp_pre("x29", "x30", "sp", -0x30)
    a.mov_reg("x29", "sp")
    a.stp_uoff("x19", "x20", "sp", 0x10)
    a.add_imm("x19", "x29", 0x28)
    a.mov_reg("x0", "x19")
    a.bl(ADDR_LOCK_ACQUIRE)
    a.bl(ADDR_GET_SYSMODE)
    a.ldr_uoff("w20", "x0", 0)
    a.mov_reg("x0", "w20" if False else "x19")
    a.bl(ADDR_LOCK_RELEASE)
    a.mov_reg("w0", "w20")
    a.bl(ADDR_SYSMODE_IS_SQ)
    a.tst_imm1("w0", 0xff)
    a.b_cond("eq", "fps_is_movie")
    # S&Q path
    a.mov_reg("x0", "x19")
    a.bl(ADDR_LOCK_ACQUIRE)
    a.bl(ADDR_GET_SQ_FPS)
    a.ldr_uoff("w20", "x0", 0)
    a.mov_reg("x0", "x19")
    a.bl(ADDR_LOCK_RELEASE)
    a.cmp_imm("w20", 15)
    a.b_cond("hi", "fps_fallback_2398")
    a.adr("x1", "tbl_sq_fps")
    a.ldrb_idx("w0", "x1", "w20")
    a.movz("w1", 100)
    a.mul("w0", "w0", "w1")
    a.b("fps_done")
    a.label("fps_is_movie")
    a.bl(ADDR_GET_NTSC_PAL)
    a.mov_reg("w20", "w0")
    a.mov_reg("x0", "x19")
    a.bl(ADDR_LOCK_ACQUIRE)
    a.bl(ADDR_GET_MOVIE_FPS)
    a.ldr_w_idx("w20", "x0", "w20")
    a.mov_reg("x0", "x19")
    a.bl(ADDR_LOCK_RELEASE)
    a.cmp_imm("w20", 7)
    a.b_cond("hi", "fps_fallback_2398")
    a.adr("x1", "tbl_movie_fps_x100")
    a.ldrh_idx("w0", "x1", "w20")
    a.b("fps_done")
    a.label("fps_fallback_2398")
    a.movz("w0", 2398)
    a.label("fps_done")
    a.ldp_uoff("x19", "x20", "sp", 0x10)
    a.ldp_post("x29", "x30", "sp", 0x30)
    a.ret()

    # --- Helper: zvsa_apply_shutter_for_angle(x0 = ctrl_obj_or_null) ---
    # Computes t_target = angle_mdeg / (fps_x100 * 3600) sec,
    # calls ZV-E1's 0x2d13e28 to obtain the exact valid shutter list for current mode,
    # finds current entry index and nearest valid entry index minimizing max(p/q, q/p),
    # and drives ADDR_SET_SHUT_SEQ(ctrl_obj, delta, 0) with OFF_GUARD=1.
    a.label("fn_apply_shutter")
    a.stp_pre("x29", "x30", "sp", -0x70)
    a.mov_reg("x29", "sp")
    a.stp_uoff("x19", "x20", "sp", 0x10)
    a.stp_uoff("x21", "x22", "sp", 0x20)
    a.stp_uoff("x23", "x24", "sp", 0x30)
    a.stp_uoff("x25", "x26", "sp", 0x40)
    a.stp_uoff("x27", "x28", "sp", 0x50)
    a.sub_imm("sp", "sp", 0x480)  # stack buffer for 0x2d13e28 (0x440B) + cur_shutter (0x20B)
    a.mov_reg("x28", "x0")  # ctrl_obj (or stack dummy if null)

    a.bl("fn_get_state")
    a.mov_reg("x19", "x0")
    a.ldr_uoff("w0", "x19", OFF_GUARD)
    a.cbnz("w0", "apply_ret")
    a.ldr_uoff("w0", "x19", OFF_ENABLED)
    a.cbz("w0", "apply_ret")

    a.bl("fn_is_movie_manual_tv")
    a.cbz("w0", "apply_ret")

    # Set re-entrancy guard
    a.movz("w0", 1)
    a.str_uoff("w0", "x19", OFF_GUARD)

    # Get fps_x100 & angle_mdeg
    a.bl("fn_get_fps_x100")
    a.mov_reg("w20", "w0")  # w20 = fps_x100
    a.str_uoff("w20", "x19", OFF_LAST_FPS)
    a.ldr_uoff("w21", "x19", OFF_ANGLE_IDX)
    a.cmp_imm("w21", 18)
    a.b_cond("ls", "apply_idx_ok")
    a.movz("w21", DEFAULT_ANGLE_IDX)
    a.str_uoff("w21", "x19", OFF_ANGLE_IDX)
    a.label("apply_idx_ok")
    a.adr("x0", "tbl_angles_mdeg")
    a.ldr_w_idx("w21", "x0", "w21")  # w21 = angle_mdeg (t_num)
    a.movz("w0", 3600)
    a.umull("x22", "w20", "w0")      # x22 = fps_x100 * 3600 (t_den)

    # Store human-readable target shutter in state: denom = (t_den + t_num/2) / t_num
    a.lsr_imm("x0", "x21", 1)
    a.add_reg("x0", "x22", "x0")
    a.udiv("x0", "x0", "x21")
    a.movz("w1", 1)
    a.str_uoff("w1", "x19", OFF_TGT_NUMER)
    a.str_uoff("w0", "x19", OFF_TGT_DENOM)

    # Read current shutter + mode args for 0x2d13e28 (mirrors 0x25cd5bc)
    a.add_imm("x20", "sp", 0x440)  # lock token & 32B shutter struct copy at sp+0x440..0x460
    a.mov_reg("x0", "x20")
    a.bl(ADDR_LOCK_ACQUIRE)
    a.bl(ADDR_GET_CUR_SHUTTER)
    a.ldp_uoff("x2", "x3", "x0", 0)
    a.str_uoff("x2", "sp", 0x440)
    a.str_uoff("x3", "sp", 0x448)
    a.ldp_uoff("x4", "x5", "x0", 0x10)
    a.str_uoff("x4", "sp", 0x450)
    a.str_uoff("x5", "sp", 0x458)
    a.ldr_uoff("w23", "x0", 0)      # cur_numer
    a.ldr_uoff("w24", "x0", 4)      # cur_denom
    a.bl(ADDR_GET_EXP_MODE)
    a.ldr_uoff("w25", "x0", 0)
    a.bl(ADDR_GET_LIMIT_MODE)
    a.ldr_uoff("w26", "x0", 0)
    a.mov_reg("x0", "x20")
    a.bl(ADDR_LOCK_RELEASE)

    # Normalize x27 = cur_val64 for list comparison (matches 0x25cd648..0x25cd6f8)
    a.movz("x27", 0)
    a.mov_imm("w0", 0xffff)
    a.cmp_reg("w23", "w0")
    a.b_cond("eq", "cur_norm_done")
    a.add_reg("w0", "w23", "w23", lsl=1)  # 3 * cur_numer
    a.cmp_reg("w0", "w24")
    a.b_cond("hi", "cur_gt_third")
    a.lsl_imm("x0", "x23", 32)
    a.add_reg("x27", "x24", "x0")
    a.b("cur_norm_done")
    a.label("cur_gt_third")
    a.movz("w0", 10)
    a.umull("x0", "w23", "w0")
    a.udiv("x0", "x0", "x24")
    a.lsl_imm("x0", "x0", 32)
    a.add_imm("x27", "x0", 10)
    a.label("cur_norm_done")

    # Call ADDR_IS_MANUAL_A & ADDR_IS_MANUAL_B
    a.bl(ADDR_IS_MANUAL_A)
    a.mov_reg("w23", "w0")
    a.bl(ADDR_IS_MANUAL_B)
    a.mov_reg("w4", "w0")
    a.mov_reg("w3", "w23")
    a.mov_reg("w1", "w25")
    a.mov_reg("w2", "w26")
    a.mov_reg("x8", "sp")          # x8 = list_buf (0x440B)
    a.add_imm("x0", "sp", 0x440)   # x0 = shutter struct copy
    a.bl(ADDR_BUILD_VALID_LIST)

    # Scan valid list: count at [sp+8], entries[i] at [sp+0x158 + 8*i]
    # entry u64 = (e_num << 32) | e_den
    a.ldr_uoff("x20", "sp", 8)     # count
    a.cbz("x20", "apply_clear_guard")
    a.add_imm("x23", "sp", 0x158)  # entries ptr
    a.movz("x24", 0)               # loop index i
    a.mov_imm("w25", 0xffffffff)   # cur_idx = -1
    a.movz("w26", 0)               # best_idx = 0
    a.mov_imm("x10", 0x7fffffffffffffff)  # best_err = MAX
    a.movz("x11", 10000)

    a.label("scan_loop")
    a.ldr_x_idx("x0", "x23", "x24")  # x0 = entries[i]
    a.cmp_reg("x0", "x27")
    a.b_cond("ne", "scan_not_cur")
    a.mov_reg("w25", "w24")
    a.label("scan_not_cur")
    # p = e_num * t_den (x22), q = e_den * t_num (x21)
    a.lsr_imm("x1", "x0", 32)      # x1 = e_num
    a.and_imm("x2", "x0", 0xffffffff) if False else None
    # mask lower 32 bits cleanly via mov w2, w0
    a.mov_reg("w2", "w0")          # x2 = e_den (zero-extended)
    a.mul("x3", "x1", "x22")       # p = e_num * t_den
    a.mul("x4", "x2", "x21")       # q = e_den * t_num
    a.cbz("x3", "scan_next")
    a.cbz("x4", "scan_next")
    a.cmp_reg("x3", "x4")
    a.csel("x5", "x3", "x4", "hs")  # hi = max(p, q)
    a.csel("x6", "x4", "x3", "hs")  # lo = min(p, q)
    a.mul("x5", "x5", "x11")        # hi * 10000
    a.udiv("x5", "x5", "x6")        # err = (hi * 10000) / lo
    a.cmp_reg("x5", "x10")
    a.b_cond("hs", "scan_next")
    a.mov_reg("x10", "x5")
    a.mov_reg("w26", "w24")
    a.str_uoff("w1", "x19", OFF_ACT_NUMER)
    a.str_uoff("w2", "x19", OFF_ACT_DENOM)
    a.label("scan_next")
    a.add_imm("x24", "x24", 1)
    a.cmp_reg("x24", "x20")
    a.b_cond("lo", "scan_loop")

    # If cur_idx == -1, skip delta drive (or do not overshoot)
    a.cmp_imm("w25", 0)
    a.b_cond("lt", "apply_clear_guard")
    a.sub_reg("w1", "w26", "w25")   # signed delta = best_idx - cur_idx
    a.cbz("w1", "apply_clear_guard")
    # Drive ADDR_SET_SHUT_SEQ(ctrl_obj, w1_delta, 0)
    a.mov_reg("x20", "x1")          # save delta in w20
    a.cbnz("x28", "have_ctrl_obj")
    a.add_imm("x28", "sp", 0x468)
    a.label("have_ctrl_obj")
    a.str_uoff("xzr", "sp", 0x468)
    a.mov_reg("x0", "x28")
    a.bl(ADDR_CTRL_LOCK)
    a.mov_reg("x0", "x28")
    a.mov_reg("w1", "w20")
    a.movz("w2", 0)
    a.bl(ADDR_SET_SHUT_SEQ)
    a.mov_reg("x0", "x28")
    a.bl(ADDR_CTRL_UNLOCK)

    a.ldr_uoff("w0", "x19", OFF_APPLY_CNT)
    a.add_imm("w0", "w0", 1)
    a.str_uoff("w0", "x19", OFF_APPLY_CNT)

    a.label("apply_clear_guard")
    a.str_uoff("wzr", "x19", OFF_GUARD)
    a.label("apply_ret")
    a.add_imm("sp", "sp", 0x480)
    a.ldp_uoff("x19", "x20", "sp", 0x10)
    a.ldp_uoff("x21", "x22", "sp", 0x20)
    a.ldp_uoff("x23", "x24", "sp", 0x30)
    a.ldp_uoff("x25", "x26", "sp", 0x40)
    a.ldp_uoff("x27", "x28", "sp", 0x50)
    a.ldp_post("x29", "x30", "sp", 0x70)
    a.ret()

    # =========================================================================
    # HOOK 1: ADDR_DIAL_TV (0x01c42874): stp x29, x30, [sp, #-0x30]!
    # x0 = this, x1 = dial_msg ([x1+0x10] = signed direction <0 / >0)
    # =========================================================================
    a.label("hook_dial_tv")
    a.stp_pre("x29", "x30", "sp", -0x30)
    a.mov_reg("x29", "sp")
    a.stp_uoff("x19", "x20", "sp", 0x10)
    a.mov_reg("x19", "x0")
    a.mov_reg("x20", "x1")
    a.bl("fn_get_state")
    a.ldr_uoff("w0", "x0", OFF_ENABLED)
    a.cbz("w0", "dial_tv_stock")
    a.bl("fn_is_movie_manual_tv")
    a.cbz("w0", "dial_tv_stock")

    # Active Movie/S&Q Manual-Tv: step angle_idx
    a.ldr_uoff("w20", "x20", 0x10)  # signed dial dir (preserved across fn_get_state)
    a.cbz("w20", "dial_tv_consumed")
    a.bl("fn_get_state")
    a.ldr_uoff("w2", "x0", OFF_ANGLE_IDX)
    a.cmp_imm("w20", 0)
    a.b_cond("lt", "dial_tv_slower")
    # Faster shutter -> smaller angle -> angle_idx + 1 (clamp 18)
    a.cmp_imm("w2", 18)
    a.b_cond("hs", "dial_tv_apply")
    a.add_imm("w2", "w2", 1)
    a.b("dial_tv_store")
    a.label("dial_tv_slower")
    # Slower shutter -> larger angle -> angle_idx - 1 (clamp 0)
    a.cbz("w2", "dial_tv_apply")
    a.sub_imm("w2", "w2", 1)
    a.label("dial_tv_store")
    a.str_uoff("w2", "x0", OFF_ANGLE_IDX)
    a.label("dial_tv_apply")
    a.movz("x0", 0)
    a.bl("fn_apply_shutter")
    a.label("dial_tv_consumed")
    a.movz("w0", 1)
    a.ldp_uoff("x19", "x20", "sp", 0x10)
    a.ldp_post("x29", "x30", "sp", 0x30)
    a.ret()

    a.label("dial_tv_stock")
    # Restore x0, x1 and jump past patched prologue (mov x29, sp @ 0x01c42878)
    a.mov_reg("x0", "x19")
    a.mov_reg("x1", "x20")
    a.ldp_uoff("x19", "x20", "sp", 0x10)
    a.ldp_post("x29", "x30", "sp", 0x30)
    a.stp_pre("x29", "x30", "sp", -0x30)
    a.b(ADDR_DIAL_TV + 4)

    # =========================================================================
    # HOOK 2: ADDR_DIAL_WHEEL (0x01c4e28c): stp x29, x30, [sp, #-0x50]!
    # x0 = obj, w1 = signed delta clicks, w2 = drive_type
    # =========================================================================
    a.label("hook_dial_wheel")
    a.stp_pre("x29", "x30", "sp", -0x30)
    a.mov_reg("x29", "sp")
    a.stp_uoff("x19", "x20", "sp", 0x10)
    a.str_uoff("w2", "sp", 0x20)  # preserve full w2 across fn_get_state/fn_is_movie_manual_tv
    a.mov_reg("x19", "x0")
    a.mov_reg("w20", "w1")
    a.and_imm("w2", "w2", 0xff)
    a.cbnz("w2", "dial_wheel_stock_restore")  # pass non-0 drive_type through
    a.bl("fn_get_state")
    a.ldr_uoff("w0", "x0", OFF_ENABLED)
    a.cbz("w0", "dial_wheel_stock_restore")
    a.bl("fn_is_movie_manual_tv")
    a.cbz("w0", "dial_wheel_stock_restore")

    a.cbz("w20", "dial_wheel_done")
    a.bl("fn_get_state")
    a.ldr_uoff("w2", "x0", OFF_ANGLE_IDX)
    a.cmp_imm("w20", 0)
    a.b_cond("lt", "dial_wheel_slower")
    a.add_reg("w2", "w2", "w20")
    a.cmp_imm("w2", 18)
    a.b_cond("ls", "dial_wheel_store")
    a.movz("w2", 18)
    a.b("dial_wheel_store")
    a.label("dial_wheel_slower")
    a.add_reg("w2", "w2", "w20")
    a.cmp_imm("w2", 0)
    a.b_cond("ge", "dial_wheel_store")
    a.movz("w2", 0)
    a.label("dial_wheel_store")
    a.str_uoff("w2", "x0", OFF_ANGLE_IDX)
    a.movz("x0", 0)
    a.bl("fn_apply_shutter")
    a.label("dial_wheel_done")
    a.movz("w0", 1)
    a.ldp_uoff("x19", "x20", "sp", 0x10)
    a.ldp_post("x29", "x30", "sp", 0x30)
    a.ret()

    a.label("dial_wheel_stock_restore")
    a.mov_reg("x0", "x19")
    a.mov_reg("w1", "w20")
    a.ldr_uoff("w2", "sp", 0x20)
    a.ldp_uoff("x19", "x20", "sp", 0x10)
    a.ldp_post("x29", "x30", "sp", 0x30)
    a.stp_pre("x29", "x30", "sp", -0x50)
    a.b(ADDR_DIAL_WHEEL + 4)

    # =========================================================================
    # HOOK 3: ADDR_FPS_SYNC (0x025d7728): stp x29, x30, [sp, #-0x40]!
    # Runs stock FPS/rec-mode update first, then re-applies Shutter Angle if active.
    # =========================================================================
    a.label("tramp_fps_sync")
    a.stp_pre("x29", "x30", "sp", -0x40)
    a.b(ADDR_FPS_SYNC + 4)

    a.label("hook_fps_sync")
    a.stp_pre("x29", "x30", "sp", -0x20)
    a.mov_reg("x29", "sp")
    a.bl("tramp_fps_sync")
    a.bl("fn_get_state")
    a.ldr_uoff("w0", "x0", OFF_ENABLED)
    a.cbz("w0", "fps_sync_ret")
    a.movz("x0", 0)
    a.bl("fn_apply_shutter")
    a.label("fps_sync_ret")
    a.ldp_post("x29", "x30", "sp", 0x20)
    a.ret()

    # =========================================================================
    # HOOK 4: ADDR_SQ_FPS_SYNC (0x026b15f0): stp x29, x30, [sp, #-0x70]!
    # Runs stock S&Q FPS update first, then re-applies Shutter Angle if active.
    # =========================================================================
    a.label("tramp_sq_fps_sync")
    a.stp_pre("x29", "x30", "sp", -0x70)
    a.b(ADDR_SQ_FPS_SYNC + 4)

    a.label("hook_sq_fps_sync")
    a.stp_pre("x29", "x30", "sp", -0x20)
    a.mov_reg("x29", "sp")
    a.str_uoff("x0", "sp", 0x10)
    a.bl("tramp_sq_fps_sync")
    a.str_uoff("w0", "sp", 0x18)
    a.bl("fn_get_state")
    a.ldr_uoff("w0", "x0", OFF_ENABLED)
    a.cbz("w0", "sq_fps_ret")
    a.movz("x0", 0)
    a.bl("fn_apply_shutter")
    a.label("sq_fps_ret")
    a.ldr_uoff("w0", "sp", 0x18)
    a.ldp_post("x29", "x30", "sp", 0x20)
    a.ret()

    # =========================================================================
    # HOOK 5: ADDR_KEY_DISPATCH_BL (0x01f7c7b8): bl #0x1f7b6ac
    # Conflict-free with C2 (0x2150003 @ 0x1f7c61c).
    # Toggles Shutter Angle on C1 (0x2150002) press (action==0) in Movie/S&Q Manual-Tv.
    # =========================================================================
    a.label("hook_key_dispatch")
    a.stp_pre("x29", "x30", "sp", -0x30)
    a.mov_reg("x29", "sp")
    a.stp_uoff("x19", "x20", "sp", 0x10)
    a.mov_reg("x19", "x0")
    a.mov_reg("x20", "x1")
    a.ldr_uoff("w2", "x20", 8)  # key_code
    a.mov_imm("w3", TOGGLE_KEY_C1)
    a.cmp_reg("w2", "w3")
    a.b_cond("ne", "key_pass")
    a.ldr_uoff("w2", "x20", 0)  # action (0=ON)
    a.cbnz("w2", "key_pass")
    a.bl("fn_is_movie_manual_tv")
    a.cbz("w0", "key_pass")

    a.bl("fn_get_state")
    a.mov_imm("w3", TOGGLE_KEY_C1)
    a.str_uoff("w3", "x0", OFF_LAST_KEY)
    a.ldr_uoff("w1", "x0", OFF_ENABLED)
    a.eor_imm1("w1", "w1")
    a.str_uoff("w1", "x0", OFF_ENABLED)
    a.ldr_uoff("w2", "x0", OFF_TOGGLE_CNT)
    a.add_imm("w2", "w2", 1)
    a.str_uoff("w2", "x0", OFF_TOGGLE_CNT)
    a.cbz("w1", "key_consumed")
    a.movz("x0", 0)
    a.bl("fn_apply_shutter")
    a.label("key_consumed")
    a.movz("w0", 1)
    a.ldp_uoff("x19", "x20", "sp", 0x10)
    a.ldp_post("x29", "x30", "sp", 0x30)
    a.ret()

    a.label("key_pass")
    a.mov_reg("x0", "x19")
    a.mov_reg("x1", "x20")
    a.ldp_uoff("x19", "x20", "sp", 0x10)
    a.ldp_post("x29", "x30", "sp", 0x30)
    a.b(ADDR_KEY_DISPATCH_INNER)

    # =========================================================================
    # HOOK 6: ADDR_OSD_FORMAT (0x0248c674): stp x29, x30, [sp, #-0x40]!
    # Calls original 0x248c674; if Shutter Angle ON + Movie/S&Q Manual-Tv:
    # sets tok0 = "180°" (via 0x192a608/0x19acb68/0x1953bbc) and marks
    # [x1_out+0x40] = OSD_SENTINEL (0x41).
    # =========================================================================
    a.label("tramp_osd_format")
    a.stp_pre("x29", "x30", "sp", -0x40)
    a.b(ADDR_OSD_FORMAT + 4)

    a.label("hook_osd_format")
    a.stp_pre("x29", "x30", "sp", -0x30)
    a.mov_reg("x29", "sp")
    a.stp_uoff("x19", "x20", "sp", 0x10)
    a.mov_reg("x19", "x1")  # x1_out struct ptr
    a.bl("tramp_osd_format")

    a.bl("fn_get_state")
    a.mov_reg("x20", "x0")
    a.ldr_uoff("w0", "x20", OFF_ENABLED)
    a.cbz("w0", "osd_fmt_done")
    a.bl("fn_is_movie_manual_tv")
    a.cbz("w0", "osd_fmt_done")

    # Format active angle string in state OFF_OSD_BUF and write Token 0
    a.ldr_uoff("w1", "x20", OFF_ANGLE_IDX)
    a.cmp_imm("w1", 18)
    a.b_cond("ls", "osd_idx_ok")
    a.movz("w1", DEFAULT_ANGLE_IDX)
    a.label("osd_idx_ok")
    a.adr("x2", "tbl_angles_osd")
    a.movz("w3", 12)
    a.mul("w1", "w1", "w3")
    a.add_uxtw("x1", "x2", "w1")
    # Copy 12 bytes to x20 + OFF_OSD_BUF (3 words)
    a.ldr_uoff("w2", "x1", 0)
    a.ldr_uoff("w3", "x1", 4)
    a.str_uoff("w2", "x20", OFF_OSD_BUF)
    a.str_uoff("w3", "x20", OFF_OSD_BUF + 4)
    a.ldr_uoff("w2", "x1", 8)
    a.str_uoff("w2", "x20", OFF_OSD_BUF + 8)

    a.add_imm("x0", "x19", 0x4c)
    a.bl(ADDR_OSD_TOKENS_INIT)
    a.add_imm("x0", "x19", 0x4c)
    a.movz("w1", 0)
    a.bl(ADDR_OSD_TOKEN_SLOT)
    a.add_imm("x1", "x20", OFF_OSD_BUF)
    a.bl(ADDR_OSD_TOKEN_SET_STR)

    a.movz("w0", OSD_SENTINEL)
    a.strb_uoff("w0", "x19", 0x40)
    a.movz("w0", 1)
    a.strh_uoff("w0", "x19", 0x42)
    a.strb_uoff("wzr", "x19", 0x48)
    a.strb_uoff("wzr", "x19", 0x49)

    a.label("osd_fmt_done")
    a.ldp_uoff("x19", "x20", "sp", 0x10)
    a.ldp_post("x29", "x30", "sp", 0x30)
    a.ret()

    # =========================================================================
    # HOOK 7: ADDR_OSD_VIEW_MP (0x01990fb0): ldrb w0, [x20, #0x2c1]
    # Note x1_out = x20 + 0x278, so [x1_out+0x40] = [x20+0x2b8], [x1_out+0x49] = [x20+0x2c1].
    # If [x20+0x2b8] == 0x41 ('A'), set w0 = OSD_RAW_STR_PAT (0x0200a0c2) and branch -> 0x199100c
    # =========================================================================
    a.label("hook_osd_view_mp")
    a.ldrb_uoff("w0", "x20", 0x2b8)
    a.cmp_imm("w0", OSD_SENTINEL)
    a.b_cond("ne", "view_mp_stock")
    a.mov_imm("w0", OSD_RAW_STR_PAT)
    a.b(0x0199100c)
    a.label("view_mp_stock")
    a.ldrb_uoff("w0", "x20", 0x2c1)
    a.b(ADDR_OSD_VIEW_MP + 4)

    # =========================================================================
    # HOOK 8: ADDR_OSD_LIVEVIEW (0x022449b4): ldrb w1, [x29, #0x89]
    # If [x29+0x80] == 0x41 ('A'), set w0 = OSD_RAW_STR_PAT (0x0200a0c2) and branch -> 0x22449d8
    # (0x22449d8 executes `add x1, x21, #0x4c` before `0x22449dc: str w0, [x19, #0x30]`).
    # =========================================================================
    a.label("hook_osd_liveview")
    a.ldrb_uoff("w1", "x29", 0x80)
    a.cmp_imm("w1", OSD_SENTINEL)
    a.b_cond("ne", "lv_stock")
    a.mov_imm("w0", OSD_RAW_STR_PAT)
    a.b(0x022449d8)
    a.label("lv_stock")
    a.ldrb_uoff("w1", "x29", 0x89)
    a.b(ADDR_OSD_LIVEVIEW + 4)

    cave_bytes = a.finalize()
    assert len(cave_bytes) <= (RX_CAVE_LIMIT - RX_CAVE_BASE), (
        f"RX cave overflow: {len(cave_bytes)} > {RX_CAVE_LIMIT - RX_CAVE_BASE}"
    )
    return cave_bytes, a.labels


def main() -> int:
    zv = open(ZV_APPFW, "rb").read()
    assert len(zv) == ZV_SIZE

    cave_bytes, labels = build_cave()

    # Initial RW state (256 B): magic='ZVSA', enabled=1, angle_idx=6 (180.0 deg), osd="180°"
    rw_new = bytearray(RW_STATE_SIZE)
    struct.pack_into("<III", rw_new, OFF_MAGIC, STATE_MAGIC, 1, DEFAULT_ANGLE_IDX)
    osd0 = ANGLES_OSD[DEFAULT_ANGLE_IDX].encode("utf-8")
    rw_new[OFF_OSD_BUF : OFF_OSD_BUF + len(osd0)] = osd0
    rw_orig = b"\x00" * RW_STATE_SIZE

    # Read original bytes at RX cave & hook sites from appFw.so
    cave_orig = zv[RX_CAVE_BASE : RX_CAVE_BASE + len(cave_bytes)]

    hook_specs = [
        ("hook_dial_tv",         ADDR_DIAL_TV,        encode_b(ADDR_DIAL_TV, labels["hook_dial_tv"])),
        ("hook_dial_wheel",      ADDR_DIAL_WHEEL,     encode_b(ADDR_DIAL_WHEEL, labels["hook_dial_wheel"])),
        ("hook_fps_sync",        ADDR_FPS_SYNC,       encode_b(ADDR_FPS_SYNC, labels["hook_fps_sync"])),
        ("hook_sq_fps_sync",     ADDR_SQ_FPS_SYNC,    encode_b(ADDR_SQ_FPS_SYNC, labels["hook_sq_fps_sync"])),
        ("hook_key_dispatch_bl", ADDR_KEY_DISPATCH_BL, encode_bl(ADDR_KEY_DISPATCH_BL, labels["hook_key_dispatch"])),
        ("hook_osd_format",      ADDR_OSD_FORMAT,     encode_b(ADDR_OSD_FORMAT, labels["hook_osd_format"])),
        ("hook_osd_view_mp",     ADDR_OSD_VIEW_MP,    encode_b(ADDR_OSD_VIEW_MP, labels["hook_osd_view_mp"])),
        ("hook_osd_liveview",    ADDR_OSD_LIVEVIEW,   encode_b(ADDR_OSD_LIVEVIEW, labels["hook_osd_liveview"])),
    ]

    patches = [
        {
            "name": "rx_cave_shutter_angle",
            "kind": "cave",
            "lib": "appFw.so",
            "va": f"0x{RX_CAVE_BASE:08x}",
            "size": len(cave_bytes),
            "orig": cave_orig.hex(),
            "new": cave_bytes.hex(),
        },
        {
            "name": "rw_state_shutter_angle",
            "kind": "data",
            "lib": "appFw.so",
            "va": f"0x{RW_STATE_BASE:08x}",
            "size": RW_STATE_SIZE,
            "orig": rw_orig.hex(),
            "new": bytes(rw_new).hex(),
        },
    ]
    for name, va, new_b in hook_specs:
        orig_b = zv[va : va + 4]
        assert len(orig_b) == 4 and len(new_b) == 4
        patches.append({
            "name": name,
            "kind": "text",
            "lib": "appFw.so",
            "va": f"0x{va:08x}",
            "size": 4,
            "orig": orig_b.hex(),
            "new": new_b.hex(),
        })

    design = {
        "schema": "shutter_angle_zv_202_v1",
        "target": {
            "model": "ZV-E1",
            "firmware": "2.02",
            "lib": "appFw.so",
            "file_size": ZV_SIZE,
            "sha256": ZV_SHA256,
        },
        "caves": {
            "rx": {"start": f"0x{RX_CAVE_BASE:08x}", "end": f"0x{RX_CAVE_LIMIT:08x}", "used": len(cave_bytes)},
            "rw": {"start": f"0x{RW_STATE_BASE:08x}", "end": f"0x{RW_STATE_BASE + RW_STATE_SIZE:08x}", "used": RW_STATE_SIZE},
        },
        "ux": {
            "default_enabled": True,
            "default_angle_deg": 180.0,
            "toggle_key": f"0x{TOGGLE_KEY_C1:08x}",
            "toggle_key_name": "EVENT_INPUT_KEY_TACT_CUSTOM_ON (C1, conflict-free with C2 0x02150003)",
            "angles_deg": [m / 1000.0 for m in ANGLES_MDEG],
            "gate": "Movie & S&Q Manual-Tv only (M, S, Flex-Exp Tv-Manual; Still & Auto-Tv pass-through)",
        },
        "labels": {k: f"0x{v:08x}" for k, v in labels.items()},
        "patches": patches,
    }

    for out_p in (OUT_JSON_DOCS, OUT_JSON_STUDIO):
        os.makedirs(os.path.dirname(out_p), exist_ok=True)
        with open(out_p, "w") as f:
            json.dump(design, f, indent=2)
            f.write("\n")

    # Generate freestanding C header for zv_shutter_angle.c
    def c_arr(name: str, data: bytes) -> str:
        vals = ", ".join(f"0x{b:02x}" for b in data)
        return f"static const unsigned char {name}[] = {{ {vals} }};"

    lines = [
        "/* Auto-generated by gen_zv_shutter_angle.py -- DO NOT EDIT */",
        "#ifndef EXPECTED_AP_SHUTTER_ZV_V1_H",
        "#define EXPECTED_AP_SHUTTER_ZV_V1_H",
        "",
        f'#define SA_LIB_NAME "appFw.so"',
        f"#define SA_EXPECTED_FILE_SIZE {ZV_SIZE}ULL",
        f"#define SA_PT0_FILESZ 0x04afa87dULL",
        f"#define SA_PT1_VADDR  0x04b0a8f8ULL",
        f"#define SA_PT1_OFFSET 0x04afa8f8ULL",
        f"#define SA_RX_CAVE_VA 0x{RX_CAVE_BASE:08x}ULL",
        f"#define SA_RW_STATE_VA 0x{RW_STATE_BASE:08x}ULL",
        "",
    ]
    for i, p in enumerate(patches):
        orig_b = bytes.fromhex(p["orig"])
        new_b = bytes.fromhex(p["new"])
        lines.append(c_arr(f"sa_orig_{i}", orig_b))
        lines.append(c_arr(f"sa_new_{i}", new_b))
    lines.append("")
    lines.append("typedef struct {")
    lines.append("    const char *name;")
    lines.append("    unsigned long long va;")
    lines.append("    unsigned int len;")
    lines.append("    int kind; /* 0=cave, 1=data, 2=text */")
    lines.append("    const unsigned char *orig;")
    lines.append("    const unsigned char *rep;")
    lines.append("} sa_patch_t;")
    lines.append("")
    lines.append(f"#define SA_PATCH_COUNT {len(patches)}")
    lines.append("static const sa_patch_t SA_PATCHES[SA_PATCH_COUNT] = {")
    kind_map = {"cave": 0, "data": 1, "text": 2}
    for i, p in enumerate(patches):
        lines.append(
            f'    {{ "{p["name"]}", {p["va"]}ULL, {p["size"]}U, {kind_map[p["kind"]]}, sa_orig_{i}, sa_new_{i} }},'
        )
    lines.append("};")
    lines.append("")
    lines.append("#endif /* EXPECTED_AP_SHUTTER_ZV_V1_H */")

    os.makedirs(os.path.dirname(OUT_HEADER), exist_ok=True)
    with open(OUT_HEADER, "w") as f:
        f.write("\n".join(lines) + "\n")

    print(f"OK generated {len(cave_bytes)}B RX cave ({len(patches)} patches) -> {OUT_HEADER}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
