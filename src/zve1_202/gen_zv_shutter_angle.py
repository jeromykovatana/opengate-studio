#!/usr/bin/env python3
"""Generate ZV-E1 2.02 synthetic Shutter Angle AArch64 caves, design JSONs, and C header."""

from __future__ import annotations

import json
import os
import struct
from typing import Dict, List, Tuple

STUDIO_SRC = os.path.dirname(os.path.abspath(__file__))
STUDIO_ROOT = os.path.dirname(os.path.dirname(STUDIO_SRC))
ROOT = os.environ.get("STUDIO_WS_ROOT") or os.path.dirname(STUDIO_ROOT)
ZV_APPFW = (
    os.path.join(os.environ["SONY_FW_DIR"], "appFw.so")
    if os.environ.get("SONY_FW_DIR")
    else os.path.join(ROOT, "firmwares/zve1/ghidra_targets/appFw.so")
)
OUT_JSON_DOCS = os.path.join(ROOT, "docs/designs/shutter_angle_zv_202.json")
OUT_JSON_STUDIO = os.path.join(STUDIO_ROOT, "designs/shutter_angle_zv_202.json")
OUT_HEADER = os.path.join(STUDIO_SRC, "expected_ap_shutter_zv_v1.h")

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
TOGGLE_KEY_C1 = 0x02150000         # EVENT_INPUT_KEY_TACT_CUSTOM_ON (top C1 / Background Defocus; conflict-free with C2 0x02150003)
TOGGLE_KEY_C1_OFF = 0x02150001     # EVENT_INPUT_KEY_TACT_CUSTOM_OFF
TOGGLE_KEY_C1_REPEAT = 0x02150002  # EVENT_INPUT_KEY_TACT_CUSTOM_REPEAT
KEY_NONE = 0x20000001
KEY_CUR_SHUTTER = 0x037F
OSD_SENTINEL = 0x41         # 'A' in x1_out + 0x3f (unused pad byte before u32 numer @ +0x40)
OSD_RAW_STR_PAT = 0x0200a0c2  # ZV-E1 stock "%1" verbatim string pattern ID

# ZV-E1 2.02 verified firmware addresses
ADDR_SET_SHUT_SEQ        = 0x0268e8d0  # unified shutter dial/wheel/touch/Fn stepper
RET_BYPASS_MODE_SYNC     = 0x01d68ca4  # internal mode-switch reset caller (bl 0x0268e8d0 @ 0x01d68ca0)
RET_BYPASS_ABS_A         = 0x01c44bb8  # internal abs caller A (bl 0x0268e8d0 @ 0x01c44bb4)
RET_BYPASS_ABS_B         = 0x01c44c40  # internal abs caller B (bl 0x0268e8d0 @ 0x01c44c3c)
ADDR_MOVIE_FPS_SYNC      = 0x0266cf54  # model::detail::set_movie_rec_frame_rate outer
ADDR_FILE_FORMAT_SYNC    = 0x026f482c  # model::detail::set_file_format outer
ADDR_SQ_FPS_SYNC         = 0x026b15f0  # model::detail::set_sq_frame_rate outer
ADDR_KEY_REMAP_BL        = 0x01f7c718  # bl 0x01910cd8 (pre-remap raw key, conflict-free with C2 @ 0x01f7c61c)
ADDR_KEY_REMAP_FN        = 0x01910cd8
ADDR_OSD_FORMAT          = 0x0248cc54  # inside real shutter OSD formatter 0x0248cb6c
ADDR_OSD_FORMAT_EPILOGUE = 0x0248cd1c
ADDR_OSD_VIEW_MP         = 0x01990fb0
ADDR_OSD_VIEW_MP_JOIN    = 0x01991008
ADDR_VIEW_MP_UPDATE      = 0x01991080  # ldrb w0, [x19, #0x2b4] inside view_mp_shutter_speed::update
ADDR_VIEW_MP_UPDATE_DRAW = 0x01991088  # Linux UX position/size/0x01990e3c draw path
ADDR_VIEW_MP_UPDATE_RET  = 0x01991130  # view_mp_shutter_speed::update epilogue
ADDR_MP_DESC_MODE_BL     = 0x01991d80  # bl 0x017dd820 inside fill_mp_descriptor (check w0 == 3 HIDDEN)
ADDR_MP_SYNC_MODE_BL     = 0x01991f6c  # bl 0x017dd820 inside send_rect_if_changed (check w0 == 3 HIDDEN)
ADDR_OSD_LV1             = 0x0224484c
ADDR_OSD_LV1_JOIN        = 0x022447d4
ADDR_OSD_LV2             = 0x0224a048
ADDR_OSD_LV2_JOIN        = 0x02249fd0
ADDR_OSD_LV3             = 0x02250c58
ADDR_OSD_LV3_JOIN        = 0x02250be0

ADDR_WIDGET_GET_MODE     = 0x017dd820  # ux::wgtsys::Widget::getMode() -> 0=VISIBLE..3=HIDDEN
ADDR_WIDGET_SET_MODE     = 0x017e0310  # ux::wgtsys::Widget::setMode(WidgetMode)
ADDR_BUILD_VALID_LIST    = 0x02d13e28
ADDR_IS_MANUAL_A         = 0x01cac648  # is_2398p_mode (used as w3 arg to ADDR_BUILD_VALID_LIST only!)
ADDR_IS_MANUAL_B         = 0x01cac670  # is_2400p_mode (used as w4 arg to ADDR_BUILD_VALID_LIST only!)
ADDR_GET_FLEX_TV_MANUAL  = 0x028b05b8  # Flex-Exp Tv Manual (1) vs Auto (0), verified @ 0x01c4f144
ADDR_GET_SYSMODE         = 0x028bf4a8
ADDR_SYSMODE_IS_STILL    = 0x02d0e1a8
ADDR_SYSMODE_IS_MOVIE    = 0x02d0e278
ADDR_SYSMODE_IS_SQ       = 0x02d0e364
ADDR_GET_CUR_SHUTTER     = 0x028aada4
ADDR_GET_EXP_MODE        = 0x028b06a8
ADDR_GET_LIMIT_MODE      = 0x028d4ddc
ADDR_GET_FILE_FORMAT     = 0x028ad6b4
ADDR_GET_FILE_FORMAT_ATTR= 0x028ad6c8
ADDR_GET_MOVIE_FPS_BASE  = 0x028ad704  # per-format table stride +0x28, attr at [ptr+8] if val==7
ADDR_GET_SQ_FPS          = 0x028a9b60  # +0x28 = 0x028a9b88 for DCI 4K S&Q, attr at [ptr+8] if val==16
ADDR_MODEL_NOTIFY        = 0x0259ec3c  # cur_shutter notify(0x37f), called with zero locks held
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

# ZV-E1 2.02 verified Movie & S&Q FPS tables (note idx 7 = INVALID fallback, idx 8 = 24.00p DCI 4K)
MOVIE_FPS_X100 = [5994, 5000, 2997, 2500, 2398, 11988, 10000, 2398, 2400]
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

    a.align(4)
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
    # Mirrors execute_shutter_speed (0x01c4f034, jump table 0x03a5a5c0) 1-for-1:
    #   Active ONLY for:
    #     - Movie S (15), Movie M (16)
    #     - S&Q S (20), S&Q M (21)
    #     - Movie Flex-Exp (27) / S&Q Flex-Exp (28) when Flex-Tv-Manual (0x028b05b8) == 1
    #   All Still (0..11), Movie/S&Q Auto/P/A (12..14, 17..19), Time-Lapse (22..26,29),
    #   and Flex-Exp Tv-Auto (== 0) return 0 and pass cleanly to stock.
    a.label("fn_is_movie_manual_tv")
    a.stp_pre("x29", "x30", "sp", -0x40)
    a.mov_reg("x29", "sp")
    a.stp_uoff("x19", "x20", "sp", 0x10)
    a.stp_uoff("x21", "x22", "sp", 0x20)
    a.add_imm("x19", "x29", 0x30)
    a.mov_reg("x0", "x19")
    a.bl(ADDR_LOCK_ACQUIRE)
    a.bl(ADDR_GET_SYSMODE)
    a.ldr_uoff("w20", "x0", 0)
    a.bl(ADDR_GET_FLEX_TV_MANUAL)
    a.ldr_uoff("w21", "x0", 0)
    a.mov_reg("x0", "x19")
    a.bl(ADDR_LOCK_RELEASE)

    a.cmp_imm("w20", 15)
    a.b_cond("eq", "manual_tv_true")
    a.cmp_imm("w20", 16)
    a.b_cond("eq", "manual_tv_true")
    a.cmp_imm("w20", 20)
    a.b_cond("eq", "manual_tv_true")
    a.cmp_imm("w20", 21)
    a.b_cond("eq", "manual_tv_true")
    a.cmp_imm("w20", 27)
    a.b_cond("eq", "manual_tv_check_flex")
    a.cmp_imm("w20", 28)
    a.b_cond("ne", "manual_tv_false")
    a.label("manual_tv_check_flex")
    a.cmp_imm("w21", 1)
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
    a.ldp_uoff("x21", "x22", "sp", 0x20)
    a.ldp_uoff("x19", "x20", "sp", 0x10)
    a.ldp_post("x29", "x30", "sp", 0x40)
    a.ret()

    # --- Helper: zvsa_get_effective_fps_x100() -> w0 = fps_x100 ---
    # Reads sysmode + file_format (fallback attr @ 0x028ad6c8 if == 0xb).
    #   S&Q:   get_sq_fps() (+0x28 if file_format == 12 DCI 4K), fallback [x0+8] if == 16
    #   Movie: get_movie_fps_base() + tbl_idx * 0x28, fallback [x0+8] if == 7 -> tbl_movie_fps_x100[idx]
    a.label("fn_get_fps_x100")
    a.stp_pre("x29", "x30", "sp", -0x40)
    a.mov_reg("x29", "sp")
    a.stp_uoff("x19", "x20", "sp", 0x10)
    a.stp_uoff("x21", "x22", "sp", 0x20)
    a.add_imm("x19", "x29", 0x30)
    a.mov_reg("x0", "x19")
    a.bl(ADDR_LOCK_ACQUIRE)
    a.bl(ADDR_GET_SYSMODE)
    a.ldr_uoff("w20", "x0", 0)
    a.bl(ADDR_GET_FILE_FORMAT)
    a.ldr_uoff("w21", "x0", 0)
    a.cmp_imm("w21", 0xb)
    a.b_cond("ne", "fps_ff_ok")
    a.bl(ADDR_GET_FILE_FORMAT_ATTR)
    a.ldr_uoff("w21", "x0", 0)
    a.label("fps_ff_ok")
    a.mov_reg("x0", "x19")
    a.bl(ADDR_LOCK_RELEASE)

    a.mov_reg("w0", "w20")
    a.bl(ADDR_SYSMODE_IS_SQ)
    a.tst_imm1("w0", 0xff)
    a.b_cond("eq", "fps_is_movie")

    # S&Q path
    a.mov_reg("x0", "x19")
    a.bl(ADDR_LOCK_ACQUIRE)
    a.bl(ADDR_GET_SQ_FPS)
    a.cmp_imm("w21", 12)
    a.b_cond("ne", "sq_fps_std")
    a.add_imm("x0", "x0", 0x28)
    a.label("sq_fps_std")
    a.ldr_uoff("w20", "x0", 0)
    a.cmp_imm("w20", 16)
    a.b_cond("ne", "sq_fps_val_ok")
    a.ldr_uoff("w20", "x0", 8)
    a.label("sq_fps_val_ok")
    a.mov_reg("x0", "x19")
    a.bl(ADDR_LOCK_RELEASE)
    a.cmp_imm("w20", 15)
    a.b_cond("hi", "fps_fallback_2398")
    a.adr("x1", "tbl_sq_fps")
    a.ldrb_idx("w0", "x1", "w20")
    a.movz("w1", 100)
    a.mul("w0", "w0", "w1")
    a.b("fps_done")

    # Movie path (file_format 5..10 -> 0..5, 12 -> 6)
    a.label("fps_is_movie")
    a.sub_imm("w21", "w21", 5)
    a.cmp_imm("w21", 7)
    a.b_cond("hi", "fps_fallback_2398")
    a.cmp_imm("w21", 6)
    a.b_cond("eq", "fps_fallback_2398")
    a.cmp_imm("w21", 7)
    a.b_cond("ne", "fps_tbl_idx_ok")
    a.movz("w21", 6)
    a.label("fps_tbl_idx_ok")
    a.mov_reg("x0", "x19")
    a.bl(ADDR_LOCK_ACQUIRE)
    a.bl(ADDR_GET_MOVIE_FPS_BASE)
    a.movz("w1", 0x28)
    a.mul("w1", "w21", "w1")
    a.add_uxtw("x0", "x0", "w1")
    a.ldr_uoff("w20", "x0", 0)
    a.cmp_imm("w20", 7)
    a.b_cond("ne", "movie_fps_val_ok")
    a.ldr_uoff("w20", "x0", 8)
    a.label("movie_fps_val_ok")
    a.mov_reg("x0", "x19")
    a.bl(ADDR_LOCK_RELEASE)
    a.cmp_imm("w20", 8)
    a.b_cond("hi", "fps_fallback_2398")
    a.adr("x1", "tbl_movie_fps_x100")
    a.ldrh_idx("w0", "x1", "w20")
    a.b("fps_done")

    a.label("fps_fallback_2398")
    a.movz("w0", 2398)
    a.label("fps_done")
    a.ldp_uoff("x21", "x22", "sp", 0x20)
    a.ldp_uoff("x19", "x20", "sp", 0x10)
    a.ldp_post("x29", "x30", "sp", 0x40)
    a.ret()

    # --- Helper: zvsa_apply_shutter_for_angle() ---
    # Computes t_target = angle_mdeg / (fps_x100 * 3600) sec,
    # calls ZV-E1's 0x2d13e28 to obtain the exact valid shutter list for current mode,
    # finds current entry index and nearest valid entry index minimizing max(p/q, q/p),
    # drives tramp_set_shut_seq(ctrl_obj, delta, 0) with OFF_GUARD=1 if delta != 0,
    # and always notifies KEY_CUR_SHUTTER (0x37f) so UI OSD redraws even on delta==0.
    a.label("fn_apply_shutter")
    a.stp_pre("x29", "x30", "sp", -0x70)
    a.mov_reg("x29", "sp")
    a.stp_uoff("x19", "x20", "sp", 0x10)
    a.stp_uoff("x21", "x22", "sp", 0x20)
    a.stp_uoff("x23", "x24", "sp", 0x30)
    a.stp_uoff("x25", "x26", "sp", 0x40)
    a.stp_uoff("x27", "x28", "sp", 0x50)
    # sp+0x000..0x43f: list_buf (0x440B), sp+0x440..0x45f: cur_shutter (0x20B),
    # sp+0x460..0x46f: local ctrl_obj, sp+0x470..0x48f: lock token (disjoint from cur_shutter!)
    a.sub_imm("sp", "sp", 0x490)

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

    # Read current shutter + mode args for 0x2d13e28 (mirrors 0x25cd5bc; lock token at sp+0x470)
    a.add_imm("x20", "sp", 0x470)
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
    a.cbz("x20", "apply_notify_and_clear")
    a.add_imm("x23", "sp", 0x158)  # entries ptr
    a.movz("x24", 0)               # loop index i
    a.mov_imm("w25", 0xffffffff)   # cur_idx = -1
    a.movz("w26", 0)               # best_idx = 0
    a.mov_imm("x10", 0x7fffffffffffffff)  # best_err = MAX
    a.movz("x11", 10000)
    a.mov_imm("x12", 0x7fffffffffffffff)  # cur_near_err = MAX
    a.mov_imm("w13", 0xffffffff)   # cur_near_idx = -1
    a.lsr_imm("x14", "x27", 32)    # c_num = cur_val64 >> 32
    a.mov_reg("w15", "w27")        # c_den = cur_val64 & 0xffffffff

    a.label("scan_loop")
    a.ldr_x_idx("x0", "x23", "x24")  # x0 = entries[i]
    a.cmp_reg("x0", "x27")
    a.b_cond("ne", "scan_not_cur")
    a.mov_reg("w25", "w24")
    a.label("scan_not_cur")
    # p = e_num * t_den (x22), q = e_den * t_num (x21)
    a.lsr_imm("x1", "x0", 32)      # x1 = e_num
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
    a.b_cond("hs", "scan_check_cur_near")
    a.mov_reg("x10", "x5")
    a.mov_reg("w26", "w24")
    a.str_uoff("w1", "x19", OFF_ACT_NUMER)
    a.str_uoff("w2", "x19", OFF_ACT_DENOM)

    a.label("scan_check_cur_near")
    a.mul("x3", "x1", "x15")       # pc = e_num * c_den
    a.mul("x4", "x2", "x14")       # qc = e_den * c_num
    a.cbz("x3", "scan_next")
    a.cbz("x4", "scan_next")
    a.cmp_reg("x3", "x4")
    a.csel("x5", "x3", "x4", "hs")
    a.csel("x6", "x4", "x3", "hs")
    a.mul("x5", "x5", "x11")
    a.udiv("x5", "x5", "x6")
    a.cmp_reg("x5", "x12")
    a.b_cond("hs", "scan_next")
    a.mov_reg("x12", "x5")
    a.mov_reg("w13", "w24")

    a.label("scan_next")
    a.add_imm("x24", "x24", 1)
    a.cmp_reg("x24", "x20")
    a.b_cond("lo", "scan_loop")

    # Fall back to nearest valid entry if cur_shutter wasn't an exact bitwise list match
    a.cmp_imm("w25", 0)
    a.b_cond("ge", "apply_have_cur")
    a.mov_reg("w25", "w13")
    a.cmp_imm("w25", 0)
    a.b_cond("lt", "apply_notify_and_clear")
    a.label("apply_have_cur")
    a.sub_reg("w1", "w26", "w25")   # signed delta = best_idx - cur_idx
    a.cbz("w1", "apply_notify_and_clear")
    # Drive tramp_set_shut_seq(ctrl_obj, w1_delta, 0) via stock ctrl_lock/unlock
    a.mov_reg("x20", "x1")          # save delta in w20
    a.add_imm("x28", "sp", 0x460)
    a.str_uoff("xzr", "sp", 0x460)
    a.mov_reg("x0", "x28")
    a.bl(ADDR_CTRL_LOCK)
    a.mov_reg("x0", "x28")
    a.mov_reg("w1", "w20")
    a.movz("w2", 0)
    a.bl("tramp_set_shut_seq")
    a.mov_reg("x0", "x28")
    a.bl(ADDR_CTRL_UNLOCK)

    a.ldr_uoff("w0", "x19", OFF_APPLY_CNT)
    a.add_imm("w0", "w0", 1)
    a.str_uoff("w0", "x19", OFF_APPLY_CNT)

    a.label("apply_notify_and_clear")
    a.movz("w0", KEY_CUR_SHUTTER)
    a.bl(ADDR_MODEL_NOTIFY)
    a.str_uoff("wzr", "x19", OFF_GUARD)
    a.label("apply_ret")
    a.add_imm("sp", "sp", 0x490)
    a.ldp_uoff("x19", "x20", "sp", 0x10)
    a.ldp_uoff("x21", "x22", "sp", 0x20)
    a.ldp_uoff("x23", "x24", "sp", 0x30)
    a.ldp_uoff("x25", "x26", "sp", 0x40)
    a.ldp_uoff("x27", "x28", "sp", 0x50)
    a.ldp_post("x29", "x30", "sp", 0x70)
    a.ret()

    # =========================================================================
    # HOOK 1: ADDR_SET_SHUT_SEQ (0x0268e8d0): stp x29, x30, [sp, #-0x70]!
    # Unified dial/wheel/touchscreen/Fn shutter hook.
    # x0 = ctrl, w1 = signed delta, w2 = drive_type
    # =========================================================================
    a.label("tramp_set_shut_seq")
    a.stp_pre("x29", "x30", "sp", -0x70)
    a.b(ADDR_SET_SHUT_SEQ + 4)

    a.label("hook_set_shut_seq")
    a.cbz("w1", "tramp_set_shut_seq")
    a.adrp_add("x9", RET_BYPASS_MODE_SYNC)
    a.cmp_reg("x30", "x9")
    a.b_cond("eq", "tramp_set_shut_seq")
    a.adrp_add("x9", RET_BYPASS_ABS_A)
    a.cmp_reg("x30", "x9")
    a.b_cond("eq", "tramp_set_shut_seq")
    a.adrp_add("x9", RET_BYPASS_ABS_B)
    a.cmp_reg("x30", "x9")
    a.b_cond("eq", "tramp_set_shut_seq")

    a.adrp_add("x9", RW_STATE_BASE)
    a.ldr_uoff("w10", "x9", OFF_MAGIC)
    a.mov_imm("w11", STATE_MAGIC)
    a.cmp_reg("w10", "w11")
    a.b_cond("ne", "shut_seq_slow")
    a.ldr_uoff("w10", "x9", OFF_GUARD)
    a.cbnz("w10", "tramp_set_shut_seq")
    a.ldr_uoff("w10", "x9", OFF_ENABLED)
    a.cbz("w10", "tramp_set_shut_seq")

    a.label("shut_seq_slow")
    a.stp_pre("x29", "x30", "sp", -0x30)
    a.mov_reg("x29", "sp")
    a.stp_uoff("x19", "x20", "sp", 0x10)
    a.str_uoff("w2", "sp", 0x20)
    a.mov_reg("x19", "x0")
    a.mov_reg("w20", "w1")

    a.bl("fn_get_state")
    a.ldr_uoff("w1", "x0", OFF_GUARD)
    a.cbnz("w1", "shut_seq_restore_tramp")
    a.ldr_uoff("w1", "x0", OFF_ENABLED)
    a.cbz("w1", "shut_seq_restore_tramp")
    a.bl("fn_is_movie_manual_tv")
    a.cbz("w0", "shut_seq_restore_tramp")

    a.bl("fn_get_state")
    a.ldr_uoff("w2", "x0", OFF_ANGLE_IDX)
    a.cmp_imm("w2", 18)
    a.b_cond("ls", "shut_seq_idx_ok")
    a.movz("w2", DEFAULT_ANGLE_IDX)
    a.label("shut_seq_idx_ok")
    a.cmp_imm("w20", 0)
    a.b_cond("lt", "shut_seq_slower")
    # Faster shutter -> smaller angle -> angle_idx + delta (clamped to [0..18])
    a.cmp_imm("w20", 18)
    a.b_cond("ls", "shut_seq_add_ok")
    a.movz("w20", 18)
    a.label("shut_seq_add_ok")
    a.add_reg("w2", "w2", "w20")
    a.cmp_imm("w2", 18)
    a.b_cond("ls", "shut_seq_store")
    a.movz("w2", 18)
    a.b("shut_seq_store")

    a.label("shut_seq_slower")
    a.sub_reg("w20", "wzr", "w20")
    a.cmp_imm("w20", 18)
    a.b_cond("ls", "shut_seq_sub_ok")
    a.movz("w20", 18)
    a.label("shut_seq_sub_ok")
    a.cmp_reg("w2", "w20")
    a.b_cond("lo", "shut_seq_zero")
    a.sub_reg("w2", "w2", "w20")
    a.b("shut_seq_store")
    a.label("shut_seq_zero")
    a.movz("w2", 0)

    a.label("shut_seq_store")
    a.str_uoff("w2", "x0", OFF_ANGLE_IDX)
    a.bl("fn_apply_shutter")
    a.movz("w0", 1)
    a.ldp_uoff("x19", "x20", "sp", 0x10)
    a.ldp_post("x29", "x30", "sp", 0x30)
    a.ret()

    a.label("shut_seq_restore_tramp")
    a.mov_reg("x0", "x19")
    a.mov_reg("w1", "w20")
    a.ldr_uoff("w2", "sp", 0x20)
    a.ldp_uoff("x19", "x20", "sp", 0x10)
    a.ldp_post("x29", "x30", "sp", 0x30)
    a.b("tramp_set_shut_seq")

    # =========================================================================
    # HOOK 2: ADDR_MOVIE_FPS_SYNC (0x0266cf54): stp x29, x30, [sp, #-0x60]!
    # Runs stock set_movie_rec_frame_rate first, then re-applies Shutter Angle if active.
    # =========================================================================
    a.label("tramp_movie_fps_sync")
    a.stp_pre("x29", "x30", "sp", -0x60)
    a.b(ADDR_MOVIE_FPS_SYNC + 4)

    a.label("hook_movie_fps_sync")
    a.stp_pre("x29", "x30", "sp", -0x20)
    a.mov_reg("x29", "sp")
    a.bl("tramp_movie_fps_sync")
    a.bl("fn_get_state")
    a.ldr_uoff("w0", "x0", OFF_ENABLED)
    a.cbz("w0", "movie_fps_sync_ret")
    a.bl("fn_apply_shutter")
    a.label("movie_fps_sync_ret")
    a.ldp_post("x29", "x30", "sp", 0x20)
    a.ret()

    # =========================================================================
    # HOOK 3: ADDR_FILE_FORMAT_SYNC (0x026f482c): stp x29, x30, [sp, #-0x60]!
    # Runs stock set_file_format first, then re-applies Shutter Angle if active.
    # =========================================================================
    a.label("tramp_file_format_sync")
    a.stp_pre("x29", "x30", "sp", -0x60)
    a.b(ADDR_FILE_FORMAT_SYNC + 4)

    a.label("hook_file_format_sync")
    a.stp_pre("x29", "x30", "sp", -0x20)
    a.mov_reg("x29", "sp")
    a.bl("tramp_file_format_sync")
    a.bl("fn_get_state")
    a.ldr_uoff("w0", "x0", OFF_ENABLED)
    a.cbz("w0", "file_format_sync_ret")
    a.bl("fn_apply_shutter")
    a.label("file_format_sync_ret")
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
    a.bl("tramp_sq_fps_sync")
    a.str_uoff("w0", "sp", 0x10)
    a.bl("fn_get_state")
    a.ldr_uoff("w0", "x0", OFF_ENABLED)
    a.cbz("w0", "sq_fps_ret")
    a.bl("fn_apply_shutter")
    a.label("sq_fps_ret")
    a.ldr_uoff("w0", "sp", 0x10)
    a.ldp_post("x29", "x30", "sp", 0x20)
    a.ret()

    # =========================================================================
    # HOOK 5: ADDR_KEY_REMAP_BL (0x01f7c718): bl #0x01910cd8
    # Pre-remap raw key intercept (conflict-free with C2 0x02150003 @ 0x01f7c61c
    # and Delete/Product Showcase 0x02030000).
    # Toggles Shutter Angle on C1 ON (0x02150000) in Movie/S&Q Manual-Tv and
    # suppresses C1 ON/OFF/REPEAT (0x02150000..0x02150002) as KEY_NONE (0x20000001)
    # so stock Background Defocus never fires.
    # =========================================================================
    a.label("hook_key_remap")
    a.ldr_uoff("w9", "x1", 0)
    a.mov_imm("w10", TOGGLE_KEY_C1)
    a.sub_reg("w11", "w9", "w10")       # 0=ON, 1=OFF, 2=REPEAT, >2=other key
    a.cmp_imm("w11", 2)
    a.b_cond("hi", "key_pass_fast")

    a.stp_pre("x29", "x30", "sp", -0x40)
    a.mov_reg("x29", "sp")
    a.stp_uoff("x19", "x20", "sp", 0x10)
    a.stp_uoff("x21", "x22", "sp", 0x20)
    a.str_uoff("w4", "sp", 0x30)
    a.str_uoff("w11", "sp", 0x34)
    a.mov_reg("x19", "x0")
    a.mov_reg("x20", "x1")
    a.mov_reg("x21", "x2")
    a.mov_reg("x22", "x3")

    a.bl("fn_is_movie_manual_tv")
    a.cbz("w0", "key_pass_restore")

    a.ldr_uoff("w11", "sp", 0x34)
    a.cbnz("w11", "key_consumed")       # Suppress C1 OFF / REPEAT without toggling

    a.bl("fn_get_state")
    a.mov_imm("w3", TOGGLE_KEY_C1)
    a.str_uoff("w3", "x0", OFF_LAST_KEY)
    a.ldr_uoff("w1", "x0", OFF_ENABLED)
    a.eor_imm1("w1", "w1")
    a.str_uoff("w1", "x0", OFF_ENABLED)
    a.ldr_uoff("w2", "x0", OFF_TOGGLE_CNT)
    a.add_imm("w2", "w2", 1)
    a.str_uoff("w2", "x0", OFF_TOGGLE_CNT)
    a.cbz("w1", "key_toggled_off")
    a.bl("fn_apply_shutter")
    a.b("key_consumed")

    a.label("key_toggled_off")
    a.movz("w0", KEY_CUR_SHUTTER)
    a.bl(ADDR_MODEL_NOTIFY)

    a.label("key_consumed")
    a.mov_imm("w1", KEY_NONE)
    a.str_uoff("w1", "x20", 0)
    a.ldp_uoff("x21", "x22", "sp", 0x20)
    a.ldp_uoff("x19", "x20", "sp", 0x10)
    a.ldp_post("x29", "x30", "sp", 0x40)
    a.ret()

    a.label("key_pass_restore")
    a.mov_reg("x0", "x19")
    a.mov_reg("x1", "x20")
    a.mov_reg("x2", "x21")
    a.mov_reg("x3", "x22")
    a.ldr_uoff("w4", "sp", 0x30)
    a.ldp_uoff("x21", "x22", "sp", 0x20)
    a.ldp_uoff("x19", "x20", "sp", 0x10)
    a.ldp_post("x29", "x30", "sp", 0x40)
    a.label("key_pass_fast")
    a.b(ADDR_KEY_REMAP_FN)

    # =========================================================================
    # HOOK 6: ADDR_OSD_FORMAT (0x0248cc54 inside 0x0248cb6c): ldrb w0, [x19, #0x49]
    # Note: 0x0248cc50 just zero-initialized x21 = x19 + 0x4c, and [x19 + 0x40..0x47]
    # already holds numer/denom (left untouched for numeric callers).
    # Clears [x19 + 0x3f]; if active, writes tok0 = "180°", sets [x19 + 0x3f] = 0x41,
    # and jumps to 0x0248cd1c epilogue; else executes displaced ldrb and resumes.
    # =========================================================================
    a.label("hook_osd_format")
    a.stp_pre("x29", "x30", "sp", -0x20)
    a.mov_reg("x29", "sp")
    a.str_uoff("x20", "sp", 0x10)

    a.strb_uoff("wzr", "x19", 0x3f)
    a.bl("fn_get_state")
    a.mov_reg("x20", "x0")
    a.ldr_uoff("w0", "x20", OFF_ENABLED)
    a.cbz("w0", "osd_fmt_stock")
    a.bl("fn_is_movie_manual_tv")
    a.cbz("w0", "osd_fmt_stock")

    # Copy active angle UTF-8 string into RW_STATE + OFF_OSD_BUF and set Token 0
    a.ldr_uoff("w1", "x20", OFF_ANGLE_IDX)
    a.cmp_imm("w1", 18)
    a.b_cond("ls", "osd_idx_ok")
    a.movz("w1", DEFAULT_ANGLE_IDX)
    a.label("osd_idx_ok")
    a.adr("x2", "tbl_angles_osd")
    a.movz("w3", 12)
    a.mul("w1", "w1", "w3")
    a.add_uxtw("x1", "x2", "w1")
    a.ldr_uoff("w2", "x1", 0)
    a.ldr_uoff("w3", "x1", 4)
    a.str_uoff("w2", "x20", OFF_OSD_BUF)
    a.str_uoff("w3", "x20", OFF_OSD_BUF + 4)
    a.ldr_uoff("w2", "x1", 8)
    a.str_uoff("w2", "x20", OFF_OSD_BUF + 8)

    a.mov_reg("x0", "x21")
    a.movz("w1", 0)
    a.bl(ADDR_OSD_TOKEN_SLOT)
    a.add_imm("x1", "x20", OFF_OSD_BUF)
    a.bl(ADDR_OSD_TOKEN_SET_STR)

    a.strb_uoff("wzr", "x19", 0x3c)  # Enable Linux UX text draw of shutter angle on ZV-E1
    a.movz("w0", OSD_SENTINEL)
    a.strb_uoff("w0", "x19", 0x3f)

    a.ldr_uoff("x20", "sp", 0x10)
    a.ldp_post("x29", "x30", "sp", 0x20)
    a.b(ADDR_OSD_FORMAT_EPILOGUE)

    a.label("osd_fmt_stock")
    a.ldr_uoff("x20", "sp", 0x10)
    a.ldp_post("x29", "x30", "sp", 0x20)
    a.ldrb_uoff("w0", "x19", 0x49)
    a.b(ADDR_OSD_FORMAT + 4)

    # =========================================================================
    # HOOK 7: ADDR_OSD_VIEW_MP (0x01990fb0): ldrb w0, [x20, #0x2c1]
    # x1_out = x20 + 0x278, so [x1_out+0x3f] = [x20+0x2b7].
    # If == 0x41, set w0 = 0xa0c2 and jump -> 0x01991008 (`movk w0, #0x200, lsl #16`).
    # =========================================================================
    a.label("hook_osd_view_mp")
    a.ldrb_uoff("w0", "x20", 0x2b7)
    a.cmp_imm("w0", OSD_SENTINEL)
    a.b_cond("ne", "view_mp_stock")
    a.movz("w0", OSD_RAW_STR_PAT & 0xffff)
    a.b(ADDR_OSD_VIEW_MP_JOIN)
    a.label("view_mp_stock")
    a.ldrb_uoff("w0", "x20", 0x2c1)
    a.b(ADDR_OSD_VIEW_MP + 4)

    # =========================================================================
    # HOOKS 8-10: LiveView widgets 1/2/3 (`ldrb w0, [x29, #0x81]`)
    # x21 = x29 + 0x38, so [x21+0x3f] = [x29+0x77].
    # If == 0x41, set w0 = 0xa0c2 and jump -> JOIN (`movk w0, #0x200, lsl #16`).
    # =========================================================================
    for lbl, va, join_va in (
        ("lv1", ADDR_OSD_LV1, ADDR_OSD_LV1_JOIN),
        ("lv2", ADDR_OSD_LV2, ADDR_OSD_LV2_JOIN),
        ("lv3", ADDR_OSD_LV3, ADDR_OSD_LV3_JOIN),
    ):
        a.label(f"hook_osd_{lbl}")
        a.ldrb_uoff("w0", "x29", 0x77)
        a.cmp_imm("w0", OSD_SENTINEL)
        a.b_cond("ne", f"{lbl}_stock")
        a.movz("w0", OSD_RAW_STR_PAT & 0xffff)
        a.b(join_va)
        a.label(f"{lbl}_stock")
        a.ldrb_uoff("w0", "x29", 0x81)
        a.b(va + 4)

    # =========================================================================
    # HOOK 11: ADDR_VIEW_MP_UPDATE (0x01991080): ldrb w0, [x19, #0x2b4]
    # On ZV-E1 (feature_manager == 0), stock jumps straight to ret when [x19+0x2b4]==1
    # without hiding child Linux text widget. When widget is hidden ([x19+0x2a4]==0)
    # or toggled OFF via C1 ([x19+0x2b4]!=0), explicitly hide child text widget (x19 + 0x5a0)
    # before returning so Menu/Playback/clean DISP and stock RTOS "1/48" take over cleanly.
    # When visible ([x19+0x2a4]!=0) and active ([x19+0x2b4]==0), draw Linux UX at 0x01991088.
    # =========================================================================
    a.label("hook_view_mp_update")
    a.ldrb_uoff("w0", "x19", 0x2a4)
    a.cbz("w0", "view_mp_update_hide")
    a.ldrb_uoff("w0", "x19", 0x2b4)
    a.cbz("w0", "view_mp_update_draw")
    a.label("view_mp_update_hide")
    a.add_imm("x0", "x19", 0x5a0)
    a.movz("w1", 3)
    a.bl(ADDR_WIDGET_SET_MODE)
    a.b(ADDR_VIEW_MP_UPDATE_RET)
    a.label("view_mp_update_draw")
    a.b(ADDR_VIEW_MP_UPDATE_DRAW)

    # =========================================================================
    # HOOKS 12-13: ADDR_MP_DESC_MODE_BL (0x01991d80) & ADDR_MP_SYNC_MODE_BL (0x01991f6c)
    # Both originally call ux::wgtsys::Widget::getMode() (0x017dd820) to decide whether
    # the RTOS/MP hardware plane renders a widget (mode != 3 -> drawn by RTOS).
    # For view_mp_shutter_speed ONLY ([x0+0x208] == 5) when Shutter Angle wrote OSD_SENTINEL
    # ([x0+0x2b7] == 0x41), return 3 (HIDDEN) so RTOS suppresses "1/50" while Linux UX draws "180°".
    # All other widgets or inactive/Still/Auto-Tv states tail-call stock 0x017dd820.
    # =========================================================================
    a.label("hook_mp_get_mode")
    a.ldr_uoff("w9", "x0", 0x208)
    a.cmp_imm("w9", 5)
    a.b_cond("ne", "mp_get_mode_stock")
    a.ldrb_uoff("w9", "x0", 0x2b7)
    a.cmp_imm("w9", OSD_SENTINEL)
    a.b_cond("ne", "mp_get_mode_stock")
    a.movz("w0", 3)
    a.ret()
    a.label("mp_get_mode_stock")
    a.b(ADDR_WIDGET_GET_MODE)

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
        ("hook_set_shut_seq",     ADDR_SET_SHUT_SEQ,     encode_b(ADDR_SET_SHUT_SEQ,     labels["hook_set_shut_seq"])),
        ("hook_movie_fps_sync",   ADDR_MOVIE_FPS_SYNC,   encode_b(ADDR_MOVIE_FPS_SYNC,   labels["hook_movie_fps_sync"])),
        ("hook_file_format_sync", ADDR_FILE_FORMAT_SYNC, encode_b(ADDR_FILE_FORMAT_SYNC, labels["hook_file_format_sync"])),
        ("hook_sq_fps_sync",      ADDR_SQ_FPS_SYNC,      encode_b(ADDR_SQ_FPS_SYNC,      labels["hook_sq_fps_sync"])),
        ("hook_key_remap_bl",     ADDR_KEY_REMAP_BL,     encode_bl(ADDR_KEY_REMAP_BL,    labels["hook_key_remap"])),
        ("hook_osd_format",       ADDR_OSD_FORMAT,       encode_b(ADDR_OSD_FORMAT,       labels["hook_osd_format"])),
        ("hook_osd_view_mp",      ADDR_OSD_VIEW_MP,      encode_b(ADDR_OSD_VIEW_MP,      labels["hook_osd_view_mp"])),
        ("hook_osd_lv1",          ADDR_OSD_LV1,          encode_b(ADDR_OSD_LV1,          labels["hook_osd_lv1"])),
        ("hook_osd_lv2",          ADDR_OSD_LV2,          encode_b(ADDR_OSD_LV2,          labels["hook_osd_lv2"])),
        ("hook_osd_lv3",          ADDR_OSD_LV3,          encode_b(ADDR_OSD_LV3,          labels["hook_osd_lv3"])),
        ("hook_view_mp_update",   ADDR_VIEW_MP_UPDATE,   encode_b(ADDR_VIEW_MP_UPDATE,   labels["hook_view_mp_update"])),
        ("hook_mp_desc_mode",     ADDR_MP_DESC_MODE_BL,  encode_bl(ADDR_MP_DESC_MODE_BL, labels["hook_mp_get_mode"])),
        ("hook_mp_sync_mode",     ADDR_MP_SYNC_MODE_BL,  encode_bl(ADDR_MP_SYNC_MODE_BL, labels["hook_mp_get_mode"])),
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
            "toggle_key_name": "EVENT_INPUT_KEY_TACT_CUSTOM_ON (top C1 / Background Defocus; suppresses OFF 0x02150001 & REPEAT 0x02150002; conflict-free with C2 0x02150003)",
            "angles_deg": [m / 1000.0 for m in ANGLES_MDEG],
            "gate": "Movie & S&Q Manual-Tv only (M, S, Flex-Exp Tv-Manual; Still & Auto-Tv pass-through)",
        },
        "labels": {k: f"0x{v:08x}" for k, v in labels.items()},
        "patches": patches,
    }

    design_dir = os.environ.get("STUDIO_DESIGNS_DIR")
    out_paths = (
        (os.path.join(design_dir, "shutter_angle_zv_202.json"),)
        if design_dir
        else (OUT_JSON_DOCS, OUT_JSON_STUDIO)
    )
    for out_p in out_paths:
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
