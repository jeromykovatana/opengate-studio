#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Clean-room generator for ddxbase (open-gate dead/hot-pixel BASE redirect) designs & C headers.

Credits:
  Root cause discovery, Thumb-2 BASE (0x8000) redirect design, and hardware A/B proof on
  ZV-E1 2.02 by Maximapple (GPL-3.0-or-later; jeromykovatana/opengate-studio#10).

Generates:
  - designs/ddxbase_{zv_202,fx3_702,s3_501,a7iv_602,fx30_601}.json
  - src/ddxbase/expected_words_ddxbase_{zv_202,fx3_702,s3_501,a7iv_602,fx30_601}_{cave,commit}.h

Strictly volatile RAM only (persistent_writes: false). Enforces atomic 2-step order:
  - Apply:   U16 (write dead-zero cave) -> W16 (write single 4B-aligned commit word)
  - Putback: W17 (revert commit word first) -> U17 (zero cave second)
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import struct
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
STUDIO_ROOT = HERE.parents[1]
DESIGNS_DIR = STUDIO_ROOT / "designs"
LOAD_BASE = 0x108000

BODIES: dict[str, dict[str, Any]] = {
    "zve1_202": {
        "tag": "zv_202",
        "fw_dir": "zve1",
        "camera": "ZV-E1, firmware 2.02",
        "version_txt": "32000_08.2025101101",
        "sensor": "IMX510_12MP",
        "cp_sha256": "8e1ee4c48ee1c94c9edd6fe71f6633b7ba689d71ca4998feb1a421bf7b49de2a",
        "upstream_pr": "ArcaneLantern/zve1-open-gate-test#49",
        "hw_verified": True,
        "y_off_2848_fix": True,
        "status": (
            "hardware A/B verified on 3840x2560 PAL ZV-E1 2.02 (zve1#34 dark-frame ISO 12800: "
            "92->0 very bright, 301->1 bright, 729->7 medium, 1352->32 faint, peak 64824->22953); "
            "4224x2816 (h=2832) +8-row rect.y_off fix (zve1#49@b8ad165) is offline-emulated."
        ),
        "cave_note": (
            "Relocated from upstream 0xc0ff40 to 0xc44500 in dead-zero .text tail (44 words + 16 B zero guard) to guarantee "
            "zero overlap with og_fhd60_3x2_zv_202 (K16 @ 0xc0ff30..0xc0ff80) and hdmi32_pro_zv_202 (P16 @ 0xc44380..0xc44488)."
        ),
        "variant": "s3_a7iv",
        "stock_rect_h": 2408,
        "open_gate_rect_h": [2848, 2832],
        "drive_modes_masked": ["0x08c0", "0x0820"],
        "drive_modes_all": ["0x08c0", "0x28c0", "0x0820", "0x2820"],
        "symbols": {
            "caller_sig": 0x8C1B8C,
            "start_entry": 0x8C1B8C,
            "live_commit": 0x8C1BB8,
            "resume": 0x8C1BBE,
            "cave": 0xC44500,
            "fn_lookup_desc": 0x8C1D1E,
            "fn_load_ddx": 0x8C10B0,
            "fn_rect": 0x8C1BE4,
            "fn_get_ctx": 0x8C0DC8,
            "tbl_factory": 0x17B5100,
            "tbl_user": 0x17B71F0,
            "enable_flag": 0x17B4DE0,
            "disable_byte": 0x1A43713,
            "gen_byte": 0x19ED25A,
            "sens_cfg_byte": 0x1FC7BD0,
        },
        "live_old": "2b46fff7",
        "live_guards": [
            (0x8C1BA8, "1df84046b6f655fcfff70af941465a46"),
            (0x8C1BBC, "79fa0fb0bde8000ff0bdb0b502af0546"),
        ],
    },
    "fx3_702": {
        "tag": "fx3_702",
        "fw_dir": "fx3",
        "camera": "ILME-FX3 (FX3), firmware 7.02",
        "version_txt": "39180_21.2025122503",
        "sensor": "IMX510_12MP",
        "cp_sha256": "c90d00d807874a5309dc1b65b203287e83608ceee513cc57b53409333fb6bcba",
        "upstream_pr": "ArcaneLantern/fx3-open-gate-test#24",
        "hw_verified": False,
        "y_off_2848_fix": True,
        "status": (
            "offline byte + AArch64 + ARM32 Thumb-2 Unicorn verified (incl. 4224x2816 +8-row fix @ d9b3363); "
            "awaiting physical FX3 capture (identical IMX510 mechanism HW A/B proven on ZV-E1 2.02)"
        ),
        "cave_note": "Dead-zero .text tail 0xacaf40..0xacaff0 (44 words + 16 B zero guard < 0xacb000; matches upstream fx3#24 + d9b3363).",
        "variant": "fx3_direct_bl",
        "stock_rect_h": 2408,
        "open_gate_rect_h": [2848, 2832],
        "drive_modes_masked": ["0x08c0", "0x0820"],
        "drive_modes_all": ["0x08c0", "0x28c0", "0x0820", "0x2820"],
        "symbols": {
            "caller_sig": 0x796502,
            "start_entry": 0x79652E,
            "live_commit": 0x79655C,
            "resume": 0x796560,
            "cave": 0xACAF40,
            "fn_lookup_desc": 0x796690,
            "fn_load_ddx": 0x795B4C,
            "fn_rect": 0x796568,
            "fn_get_ctx": 0x795864,
            "tbl_factory": 0x1237940,
            "tbl_user": 0x1239A30,
            "enable_flag": 0x1237624,
            "disable_byte": 0x146D029,
            "gen_byte": 0x141A8AE,
            "sens_cfg_byte": 0x19C12B0,
        },
        "live_old": "fff7f6fa",
        "live_guards": [
            (0x79654C, "404620f79ffdfff787f941465a462b46"),
            (0x796560, "0fb0bde8000ff0bdf0b503af4df8048d"),
        ],
    },
    "a7s3_501": {
        "tag": "s3_501",
        "fw_dir": "a7siii",
        "camera": "ILCE-7SM3 (a7S III), firmware 5.01",
        "version_txt": "39183_16.2026041504",
        "sensor": "IMX510_12MP",
        "cp_sha256": "63122fceaeed8934258dba414bb215e4fc48631860eb6537e1b0c84cbe5d6843",
        "upstream_pr": "ArcaneLantern/a7siii-open-gate-test#14",
        "hw_verified": False,
        "y_off_2848_fix": True,
        "status": (
            "offline byte + AArch64 + ARM32 Thumb-2 Unicorn verified (incl. 4224x2816 +8-row fix @ 59d887f); "
            "awaiting physical a7S III capture (identical IMX510 mechanism HW A/B proven on ZV-E1 2.02)"
        ),
        "cave_note": "Dead-zero .text tail 0xae3f40..0xae3ff0 (44 words + 16 B zero guard < 0xae4000; matches upstream a7siii#14 + 59d887f).",
        "variant": "s3_a7iv",
        "stock_rect_h": 2408,
        "open_gate_rect_h": [2848, 2832],
        "drive_modes_masked": ["0x08c0", "0x0820"],
        "drive_modes_all": ["0x08c0", "0x28c0", "0x0820", "0x2820"],
        "symbols": {
            "caller_sig": 0x7ABDDC,
            "start_entry": 0x7ABE08,
            "live_commit": 0x7ABE34,
            "resume": 0x7ABE3A,
            "cave": 0xAE3F40,
            "fn_lookup_desc": 0x7ABF6A,
            "fn_load_ddx": 0x7AB426,
            "fn_rect": 0x7ABE42,
            "fn_get_ctx": 0x7AB13E,
            "tbl_factory": 0x1260FC8,
            "tbl_user": 0x12630B8,
            "enable_flag": 0x1260CAC,
            "disable_byte": 0x1496984,
            "gen_byte": 0x1443EE2,
            "sens_cfg_byte": 0x19C16B0,
        },
        "live_old": "2b46fff7",
        "live_guards": [
            (0x7ABE24, "0ef8404620f7eefafff787f941465a46"),
            (0x7ABE38, "f6fa0fb0bde8000ff0bdf0b503af4df8"),
        ],
    },
    "a7iv_602": {
        "tag": "a7iv_602",
        "fw_dir": "a7iv",
        "camera": "ILCE-7M4 (a7 IV), firmware 6.02",
        "version_txt": "30181_18.2026041801",
        "sensor": "IMX554_33MP",
        "cp_sha256": "7b9b137d696e5972d20db7f9119076172ed8e0730805d7f0b4c31b87689e2c2b",
        "upstream_pr": "ArcaneLantern/a7iv-open-gate-test#20",
        "hw_verified": False,
        "y_off_2848_fix": False,
        "status": (
            "offline byte + AArch64 Unicorn verified (matches upstream a7iv#20; "
            "identical mechanism HW A/B proven on ZV-E1 2.02)"
        ),
        "cave_note": "Dead-zero .text tail 0xb10f40..0xb10fdc (matches upstream a7iv#20).",
        "variant": "s3_a7iv",
        "stock_rect_h": 3958,
        "open_gate_rect_h": [4688],
        "drive_modes_masked": ["0x08c0", "0x0880"],
        "drive_modes_all": ["0x08c0", "0x28c0", "0x0880", "0x2880"],
        "symbols": {
            "caller_sig": 0x7D9E4C,
            "start_entry": 0x7D9E78,
            "live_commit": 0x7D9EA4,
            "resume": 0x7D9EAA,
            "cave": 0xB10F40,
            "fn_lookup_desc": 0x7D9FDA,
            "fn_load_ddx": 0x7D9472,
            "fn_rect": 0x7D9EB2,
            "fn_get_ctx": 0x7D9178,
            "tbl_factory": 0x127C100,
            "tbl_user": 0x127E1F0,
            "enable_flag": 0x127BDE0,
            "disable_byte": 0x14EC000,
            "gen_byte": 0x1495000,
            "sens_cfg_byte": 0x1A60000,
        },
        "live_old": "2b46fff7",
        "live_guards": [
            (0x7D9E94, "0ef8404603f7fefefff775f941465a46"),
            (0x7D9EA8, "e4fa0fb0bde8000ff0bdf0b503af4df8"),
        ],
    },
    "fx30_601": {
        "tag": "fx30_601",
        "fw_dir": "fx30",
        "camera": "ILME-FX30 (FX30), firmware 6.01",
        "version_txt": "31182_15.2025122501",
        "sensor": "APS-C_26MP",
        "cp_sha256": "2877ba56332e9157bfea7610b2ac8561e6edfbea9c26ff8bafa0531f8fe3a247",
        "upstream_pr": "ArcaneLantern/fx30-open-gate-test#35",
        "hw_verified": True,
        "y_off_2848_fix": False,
        "status": (
            "hardware A/B + 61-min endurance verified on NTSC ILME-FX30 6.01 for 4K 3840x2560 (y_off=96) and "
            "5.7K (y_off=94) open gate (ArcaneLantern/fx30-open-gate-test#46, PR #35) + offline byte / ARM64 / Thumb-2 Unicorn verified"
        ),
        "cave_note": (
            "Dead-zero .text tail 0xb79dc0..0xb79fd4 (133 words: Cave 1 BASE redirect 0xb79dc0..0xb79e68 + "
            "Cave 2 sub-quad x_off shifter 0xb79e68..0xb79fd4; matches upstream fx30#35 @ 796ed5c)."
        ),
        "variant": "fx30",
        "stock_rect_h": 3356,
        "open_gate_rect_h": [3976],
        "drive_modes_masked": ["0x0820", "0x0880", "0x0890", "0x08c0", "0x08d0"],
        "drive_modes_all": [
            "0x0820", "0x0880", "0x0890", "0x08c0", "0x08d0",
            "0x2820", "0x2880", "0x2890", "0x28c0", "0x28d0",
        ],
        "symbols": {
            "caller_sig": 0x825B5C,
            "start_entry": 0x825B88,
            "live_commit": 0x825BB4,
            "resume": 0x825BBA,
            "cave": 0xB79DC0,
            "cave1_redirect": 0xB79DC0,
            "cave2_shift": 0xB79E68,
            "fn_lookup_desc": 0x825CEA,
            "fn_load_ddx": 0x82512E,
            "fn_rect": 0x825BC2,
            "fn_get_ctx": 0x824E46,
            "hw_sram_writer": 0x723C8C,
            "live_commit_hw": 0x723C8C,
            "hw_resume": 0x723C90,
            "tbl_factory": 0x137850C,
            "tbl_user": 0x137A5FC,
            "enable_flag": 0x13781EC,
            "disable_byte": 0x1605F8A,
            "gen_byte": 0x15B13A0,
            "sens_cfg_byte": 0x1AC5E30,
        },
        "extra_commits": [
            {
                "live_commit": 0x723C8C,
                "target": 0xB79E68,
                "live_old": "f0b503af",
                "note": "COMMIT 1: b.w 0xb79e68 (sub-quad x_off shifter in hw_sram_writer)",
                "guards": [
                    (0x723C7C, "406850f80c2061f3114240f80c2080bd"),
                    (0x723C90, "2de9000b4668002500200024cff25135"),
                ],
            }
        ],
        "live_commit_note": "COMMIT 2: b.w 0xb79dc0 (BASE defect redirect)",
        "live_old": "2b46fff7",
        "live_guards": [
            (0x825BA4, "0ef84046fef6bbf8fff74bf941465a46"),
            (0x825BB8, "bafa0fb0bde8000ff0bdf0b503af4df8"),
        ],
    },
}


def enc_thumb_bw(src: int, dst: int, *, link: bool = False) -> bytes:
    """Encode a 32-bit Thumb-2 B.W (link=False) or BL (link=True) from src to dst."""
    off = dst - (src + 4)
    if not (-(1 << 24) <= off < (1 << 24) and (off & 1) == 0):
        raise ValueError(f"Thumb-2 branch out of range: {src:#x} -> {dst:#x}")
    s = (off >> 24) & 1
    i1 = (off >> 23) & 1
    i2 = (off >> 22) & 1
    j1 = (~(i1 ^ s)) & 1
    j2 = (~(i2 ^ s)) & 1
    imm10 = (off >> 12) & 0x3FF
    imm11 = (off >> 1) & 0x7FF
    hw1 = 0xF000 | (s << 10) | imm10
    hw2 = (0xD000 if link else 0x9000) | (j1 << 13) | (j2 << 11) | imm11
    return struct.pack("<HH", hw1, hw2)


def assemble_cave(cfg: dict[str, Any], zig_py: str) -> bytes:
    """Assemble the clean-room Thumb-2 BASE redirect cave for a body using ziglang cc."""
    syms = cfg["symbols"]
    variant = cfg["variant"]
    stock_h = int(cfg["stock_rect_h"])
    cave = int(syms["cave"])
    resume = int(syms["resume"])
    fn_lookup = int(syms["fn_lookup_desc"])
    fn_load = int(syms["fn_load_ddx"])

    if variant == "fx3_direct_bl":
        entry_check = """
    ldr     ip, [r6, #0]
    bic     ip, ip, #0x2000
    cmp     ip, #0x08c0
    beq     .Lcheck
    cmp     ip, #0x0820
    bne     .Lfast"""
    elif variant == "s3_a7iv":
        dm1, dm2 = (int(x, 16) for x in cfg["drive_modes_masked"])
        entry_check = f"""
    mov     r3, r5
    ldr     ip, [r6, #0]
    bic     ip, ip, #0x2000
    cmp     ip, #{dm1:#x}
    beq     .Lcheck
    cmp     ip, #{dm2:#x}
    bne     .Lfast"""
    elif variant == "fx30":
        entry_check = """
    mov     r3, r5
    ldr     ip, [r6, #0]
    bic     ip, ip, #0x2000
    cmp     ip, #0x0820
    beq     .Lcheck
    bic     ip, ip, #0x10
    cmp     ip, #0x0880
    beq     .Lcheck
    cmp     ip, #0x08c0
    bne     .Lfast"""
    else:
        raise ValueError(f"Unknown cave variant: {variant}")

    y_off_fix = bool(cfg.get("y_off_2848_fix", False))
    hwid2_block = (
        """    ldrb    r0, [r6, #4]
    movs    r1, #0x60
    ands    r0, r1
    adds    r0, #0x10
    strb    r0, [sp, #0x24]"""
        if (y_off_fix and variant == "s3_a7iv")
        else """    ldrb    r0, [r6, #4]
    and     r0, r0, #0x60
    orr     r0, r0, #0x10
    strb    r0, [sp, #0x24]"""
    )
    post_lookup_block = (
        """    ldrb    ip, [sp, #0x14]
    tst     ip, #2
    beq     .Lrestore
    ldrh    r0, [r5, #0]
    movw    r1, #0x0b20
    subs    r1, r1, r0
    ble     .Lbase_ok
    ldr     r0, [r5, #4]
    add     r0, r0, r1, lsr #1
    str     r0, [r5, #4]
.Lbase_ok:
    movs    r0, #1
.Lrestore:
    add     lr, sp, #0x28
    ldm     lr, {r0, r1, r2, r3}
    it      ne
    movne   r2, sp"""
        if y_off_fix
        else """    ldrb    ip, [sp, #0x14]
    add     lr, sp, #0x28
    ldm     lr, {r0, r1, r2, r3}
    tst     ip, #2
    it      ne
    movne   r2, sp"""
    )
    fx30_cave2_block = (
        """
    .balign 4
.Lhw_shift_cave:
    push    {r4, r5, r6, r7, lr}
    add     r7, sp, #0x0c
    cmp     r3, #0
    beq.w   .Lhw_bail
    sub.w   ip, r1, r6
    bics.w  ip, ip, #4
    bne.w   .Lhw_bail
    ldr.w   ip, [r6, #0x10]
    ldr.w   lr, [r7, #0x10]
    cmp.w   lr, ip, lsr #2
    bne.w   .Lhw_bail
    ands.w  ip, ip, #3
    beq.w   .Lhw_bail
    push.w  {r8, r9, r10, r11}
    ldr     r6, [r0, #4]
    movs    r5, #0
    movs    r4, #0
    movt    r5, #0xf351
    cmp     r6, r5
    add.w   r5, r5, #0x700000
    it      eq
    moveq   r4, #1
    cmp     r6, r5
    it      eq
    moveq   r4, #2
    movw    r6, #0x653c
    movt    r6, #0x00c7
    add.w   r4, r4, r4, lsl #1
    add.w   r4, r6, r4, lsl #2
    ldr     r5, [r4, #0]
    ldr     r3, [r4, #4]
    ldr     r4, [r4, #8]
    ldr.w   r9, [r7, #0x14]
    add     r4, r9
    str     r4, [r1, #0]
    add.w   r1, r5, r9
    subs.w  r3, r3, r9
    it      lo
    movlo   r3, #0
    ldr     r5, [r7, #8]
    ldr     r4, [r7, #0x0c]
    ldr     r6, [r7, #0x10]
    add.w   r7, r6, r5, lsr #16
    uxtah   r5, r4, r5
    mov     r9, ip
    rsb.w   r10, ip, #4
    movs    r0, #0
    mov.w   r8, #0

.Lhw_loop:
    ldr     r11, [r2], #4
    ubfx    ip, r11, #16, #14
    cmp     ip, r5
    bhi     .Lhw_end
    cmp     ip, r4
    blo     .Lhw_loop

    and     ip, r11, #0x0f
    lsl.w   ip, ip, r10
    ands    ip, ip, #0x0f
    beq     .Lhw_try_curr
    ubfx    lr, r11, #4, #12
    sub.w   lr, lr, #1
    cmp     lr, r6
    blo     .Lhw_try_curr
    cmp     lr, r7
    bhs     .Lhw_try_curr
    lsl.w   lr, lr, #4
    orr.w   ip, ip, lr
    lsr.w   lr, r11, #16
    bfi     ip, lr, #16, #14
    cmp.w   r8, #0
    beq     .Lhw_prev_set
    eor.w   lr, r8, ip
    lsrs.w  lr, lr, #4
    bne     .Lhw_prev_flush
    orr.w   r8, r8, ip
    b       .Lhw_try_curr
.Lhw_prev_flush:
    cmp     r0, r3
    bhs     .Lhw_prev_set
    str     r8, [r1], #4
    adds    r0, #4
.Lhw_prev_set:
    mov     r8, ip

.Lhw_try_curr:
    and     ip, r11, #0x0f
    lsr.w   ip, ip, r9
    ands    ip, ip, #0x0f
    beq     .Lhw_loop
    ubfx    lr, r11, #4, #12
    cmp     lr, r6
    blo     .Lhw_loop
    cmp     lr, r7
    bhs     .Lhw_loop
    lsls.w  lr, lr, #4
    orr.w   ip, ip, lr
    lsr.w   lr, r11, #16
    bfi     ip, lr, #16, #14
    cmp.w   r8, #0
    beq     .Lhw_curr_set
    eor.w   lr, r8, ip
    lsrs.w  lr, lr, #4
    bne     .Lhw_curr_flush
    orr.w   r8, r8, ip
    b       .Lhw_loop
.Lhw_curr_flush:
    cmp     r0, r3
    bhs     .Lhw_curr_set
    str     r8, [r1], #4
    adds    r0, #4
.Lhw_curr_set:
    mov     r8, ip
    b       .Lhw_loop

.Lhw_end:
    cmp.w   r8, #0
    beq     .Lhw_pad
    cmp     r0, r3
    bhs     .Lhw_pad
    str     r8, [r1], #4
    adds    r0, #4
.Lhw_pad:
    tst.w   r0, #4
    beq     .Lhw_done
    cmp     r0, r3
    bhs     .Lhw_done
    mov.w   ip, #-1
    str     ip, [r1], #4
    adds    r0, #4
.Lhw_done:
    pop.w   {r8, r9, r10, r11}
    pop     {r4, r5, r6, r7, pc}
.Lhw_bail:
.global _p_bw_hw_resume
_p_bw_hw_resume:
    nop.w"""
        if variant == "fx30"
        else ""
    )

    asm_src = f"""
    .syntax unified
    .thumb
    .text
    .global _start
_start:
{entry_check}

.Lcheck:
    ldr     ip, [r2, #0]
    movw    lr, #0xffff
    cmp     ip, lr
    beq     .Lfast
    ldrb    ip, [r2, #0x14]
    tst     ip, #2
    bne     .Lfast
    ldrh    ip, [r3, #0]
    movw    lr, #{stock_h:#x}
    cmp     ip, lr
    bls     .Lfast
    ldrh    lr, [r2, #0x1c]
    cmp     ip, lr
    beq     .Lfast

    push    {{r0, r1, r2, r3}}
    sub     sp, #0x28
    movs    r0, #0
    movs    r1, #0
    strd    r0, r1, [sp, #0x00]
    strd    r0, r1, [sp, #0x08]
    strd    r0, r1, [sp, #0x10]
    strd    r0, r1, [sp, #0x18]
    mov.w   r0, #0x8000
    str     r0, [sp, #0x20]
{hwid2_block}

    mov     r0, sp
    add     r1, sp, #0x20
    mov     r2, sb
.global _p_bl_lookup
_p_bl_lookup:
    nop.w

{post_lookup_block}
.global _p_bl_load_base
_p_bl_load_base:
    nop.w
    add     sp, #0x38
.global _p_bw_resume_base
_p_bw_resume_base:
    nop.w

.Lfast:
.global _p_bl_load_fast
_p_bl_load_fast:
    nop.w
.global _p_bw_resume_fast
_p_bw_resume_fast:
    nop.w
{fx30_cave2_block}
    .balign 4
"""
    with tempfile.TemporaryDirectory(prefix="og_ddx_asm_") as td:
        s_file = Path(td) / "cave.s"
        o_file = Path(td) / "cave.o"
        s_file.write_text(asm_src, encoding="ascii")
        subprocess.run(
            [
                zig_py,
                "-m",
                "ziglang",
                "cc",
                "-target",
                "thumb-freestanding-eabi",
                "-mcpu=cortex_a9",
                "-c",
                str(s_file),
                "-o",
                str(o_file),
            ],
            check=True,
            capture_output=True,
            text=True,
        )
        elf = o_file.read_bytes()

    e_shoff = struct.unpack_from("<I", elf, 32)[0]
    e_shentsize, e_shnum, e_shstrndx = struct.unpack_from("<HHH", elf, 46)
    shdrs = [struct.unpack_from("<10I", elf, e_shoff + i * e_shentsize) for i in range(e_shnum)]
    shstr_off = shdrs[e_shstrndx][4]

    def cstr(table_off: int, idx: int) -> str:
        end = elf.index(b"\x00", table_off + idx)
        return elf[table_off + idx : end].decode("ascii", "replace")

    secs = {cstr(shstr_off, sh[0]): sh for sh in shdrs}
    text_sh = secs[".text"]
    text = bytearray(elf[text_sh[4] : text_sh[4] + text_sh[5]])
    strtab_off = secs[".strtab"][4]
    sym_sh = secs[".symtab"]
    sym_map: dict[str, int] = {}
    for idx in range(sym_sh[5] // 16):
        st_name, st_value = struct.unpack_from("<II", elf, sym_sh[4] + idx * 16)
        sym_map[cstr(strtab_off, st_name)] = st_value & ~1

    patches = [
        ("_p_bl_lookup", fn_lookup, True),
        ("_p_bl_load_base", fn_load, True),
        ("_p_bw_resume_base", resume, False),
        ("_p_bl_load_fast", fn_load, True),
        ("_p_bw_resume_fast", resume, False),
    ]
    if variant == "fx30":
        patches.append(("_p_bw_hw_resume", int(syms["hw_resume"]), False))
    for name, target, is_bl in patches:
        off = sym_map[name]
        assert text[off : off + 4] == b"\xaf\xf3\x00\x80", f"Expected nop.w at {name}"
        text[off : off + 4] = enc_thumb_bw(cave + off, target, link=is_bl)

    while len(text) % 4:
        text.extend(b"\x00\xbf")
    return bytes(text)


def _hx(raw: bytes) -> str:
    return ", ".join(f"0x{b:02x}" for b in raw)


def write_words_header(
    out_path: Path,
    *,
    design_name: str,
    cp_sha256: str,
    note: str,
    words: list[tuple[int, bytes, bytes, str]],
    guards: list[tuple[int, bytes]],
) -> None:
    lines = [
        "/* SPDX-License-Identifier: GPL-3.0-or-later */",
        f"/* Auto-generated by src/ddxbase/gen_ddxbase.py (cpapp sha256 {cp_sha256[:16]}). {note} */",
        f'#define WORDS_DESIGN "{design_name}"',
        "struct ram_word { u32 address; u8 stock[4]; u8 changed[4]; };",
        "static const struct ram_word ram_words[] = {",
    ]
    for addr, old_b, new_b, comment in words:
        lines.append(f"    {{ 0x{addr:x}, {{ {_hx(old_b)} }}, {{ {_hx(new_b)} }} }}, /* {comment} */")
    lines.extend([
        "};",
        "struct ram_guard { u32 address; u32 len; u8 bytes[16]; };",
        "static const struct ram_guard ram_guards[] = {",
    ])
    for addr, gbytes in guards:
        assert len(gbytes) <= 16
        lines.append(f"    {{ 0x{addr:x}, {len(gbytes)}, {{ {_hx(gbytes)} }} }},")
    lines.append("};")
    out_path.write_text("\n".join(lines) + "\n", encoding="ascii")


def build_design_doc(body_id: str, cfg: dict[str, Any], zig_py: str, fw_root: Path | None) -> dict[str, Any]:
    syms = cfg["symbols"]
    cave = int(syms["cave"])
    live = int(syms["live_commit"])
    cave_bytes = assemble_cave(cfg, zig_py)
    assert len(cave_bytes) % 4 == 0
    cave_guards = [
        (cave - 16, b"\x00" * 16),
        (cave + len(cave_bytes), b"\x00" * 16),
    ]
    live_old = bytes.fromhex(cfg["live_old"])
    commit_entries: list[tuple[int, int, bytes, str, list[tuple[int, bytes]]]] = []
    for ec in cfg.get("extra_commits", ()):
        commit_entries.append((
            int(ec["live_commit"]),
            int(ec["target"]),
            bytes.fromhex(ec["live_old"]),
            str(ec["note"]),
            [(a, bytes.fromhex(h)) for a, h in ec["guards"]],
        ))
    commit_entries.append((
        live,
        cave,
        live_old,
        str(cfg.get("live_commit_note", f"COMMIT: b.w {cave:#x}")),
        [(addr, bytes.fromhex(h)) for addr, h in cfg["live_guards"]],
    ))

    live_guards = [g for _, _, _, _, gs in commit_entries for g in gs]

    if fw_root is not None:
        cp_path = fw_root / cfg["fw_dir"] / "ghidra_targets" / ("cpapp-" + "b.bin")
        if cp_path.is_file():
            cp = cp_path.read_bytes()
            got_sha = hashlib.sha256(cp).hexdigest()
            assert got_sha == cfg["cp_sha256"], f"{body_id} SHA mismatch: {got_sha} != {cfg['cp_sha256']}"
            assert not any(cp[cave - LOAD_BASE - 16 : cave - LOAD_BASE + len(cave_bytes) + 16]), (
                f"{body_id} cave/guard region is not all zeros"
            )
            for c_addr, _c_tgt, c_old, _c_note, _c_gs in commit_entries:
                assert cp[c_addr - LOAD_BASE : c_addr - LOAD_BASE + 4] == c_old, f"{body_id} live_old @ {c_addr:#x} mismatch"
            for addr, gbytes in live_guards:
                got_g = cp[addr - LOAD_BASE : addr - LOAD_BASE + len(gbytes)]
                assert got_g == gbytes, f"{body_id} guard {addr:#x} mismatch: {got_g.hex()} != {gbytes.hex()}"

    cave_sites = [
        {
            "ram_address": f"{cave + off:#x}",
            "old": "00000000",
            "new": cave_bytes[off : off + 4].hex(),
            "note": f"cave word {idx}",
        }
        for idx, off in enumerate(range(0, len(cave_bytes), 4))
    ]
    commit_sites = [
        {
            "ram_address": f"{c_addr:#x}",
            "old": c_old.hex(),
            "new": enc_thumb_bw(c_addr, c_tgt, link=False).hex(),
            "note": c_note,
        }
        for c_addr, c_tgt, c_old, c_note, _c_gs in commit_entries
    ]
    all_guards = [
        {
            "ram_address": f"{addr:#x}",
            "len": len(gbytes),
            "bytes": gbytes.hex(),
            "note": "16-byte dead-zero guard bracketing cave",
        }
        for addr, gbytes in cave_guards
    ] + [
        {
            "ram_address": f"{addr:#x}",
            "len": len(gbytes),
            "bytes": gbytes.hex(),
            "note": f"16-byte stock code guard bracketing commit site",
        }
        for addr, gbytes in live_guards
    ]

    return {
        "schema_version": 1,
        "design": f"ddxbase_{cfg['tag']}",
        "build": body_id,
        "version_txt": cfg["version_txt"],
        "camera": cfg["camera"],
        "sensor": cfg["sensor"],
        "title": "Open-gate dead/hot-pixel BASE defect-table redirect (volatile RAM)",
        "credit": "Maximapple (GPL-3.0-or-later)",
        "upstream_pr": cfg["upstream_pr"],
        "hw_verified": cfg["hw_verified"],
        "status": cfg["status"],
        "cave_note": cfg["cave_note"],
        "persistent_writes": False,
        "cpapp_base": f"{LOAD_BASE:#x}",
        "cpapp_sha256": cfg["cp_sha256"],
        "trigger": {
            "drive_modes_masked_0x2000": cfg["drive_modes_masked"],
            "drive_modes_all": cfg["drive_modes_all"],
            "stock_rect_h_threshold": cfg["stock_rect_h"],
            "open_gate_rect_h": cfg["open_gate_rect_h"],
            "base_lookup_mode": "0x8000",
            "base_lookup_hwid2_rule": "(img5[4] & 0x60) | 0x10",
        },
        "ddx_symbols": {k: f"{v:#x}" for k, v in syms.items()} | {
            "cave_bytes": len(cave_bytes),
            "cave_words": len(cave_bytes) // 4,
        },
        "steps": {
            "cave_apply": "U16",
            "commit_apply": "W16",
            "commit_putback": "W17",
            "cave_putback": "U17",
        },
        "step1_cave": {
            "design": f"ddxbase_{cfg['tag']}_cave",
            "description": f"Write {len(cave_bytes) // 4}-word Thumb-2 cave into dead-zero .text tail {cave:#x}..{cave + len(cave_bytes):#x} (unreachable until W16)",
            "guards": [
                {"ram_address": f"{addr:#x}", "len": len(gbytes), "bytes": gbytes.hex()}
                for addr, gbytes in cave_guards
            ],
            "sites": cave_sites,
        },
        "step2_commit": {
            "design": f"ddxbase_{cfg['tag']}_commit",
            "description": (
                f"Commit {len(commit_sites)} atomic 4-byte branch words "
                + " + ".join(s["ram_address"] for s in commit_sites)
                if len(commit_sites) > 1
                else f"Single atomic 4-byte-aligned commit word at {live:#x} -> b.w {cave:#x}"
            ),
            "guards": [
                {"ram_address": f"{addr:#x}", "len": len(gbytes), "bytes": gbytes.hex()}
                for addr, gbytes in live_guards
            ],
            "sites": commit_sites,
        },
        "guards": all_guards,
    }


def emit_headers_from_doc(doc: dict[str, Any], tag: str) -> None:
    cp_sha = doc["cpapp_sha256"]
    for step_key, suffix, note in (
        ("step1_cave", "cave", "Step 1 (U16/U17): Thumb-2 BASE redirect cave in dead-zero .text tail."),
        ("step2_commit", "commit", "Step 2 (W16/W17): single atomic 4-byte-aligned commit word."),
    ):
        sec = doc[step_key]
        words = [
            (int(s["ram_address"], 16), bytes.fromhex(s["old"]), bytes.fromhex(s["new"]), s["note"])
            for s in sec["sites"]
        ]
        guards = [
            (int(g["ram_address"], 16), bytes.fromhex(g["bytes"]))
            for g in sec["guards"]
        ]
        write_words_header(
            HERE / f"expected_words_ddxbase_{tag}_{suffix}.h",
            design_name=sec["design"],
            cp_sha256=cp_sha,
            note=note,
            words=words,
            guards=guards,
        )


def _select_zig_python() -> str:
    for cand in (
        os.environ.get("ZIG_PYTHON"),
        os.environ.get("ZIG_PY"),
        sys.executable,
        str(STUDIO_ROOT / ".venv" / "bin" / "python"),
        str(STUDIO_ROOT.parent / "sony-opengate-studio" / ".venv" / "bin" / "python"),
    ):
        if not cand:
            continue
        try:
            proc = subprocess.run([cand, "-m", "ziglang", "version"], capture_output=True, text=True)
        except OSError:
            continue
        if proc.returncode == 0:
            return cand
    raise RuntimeError("Could not locate a Python interpreter with ziglang installed")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument(
        "--from-designs",
        action="store_true",
        help="Emit C headers from committed designs/ddxbase_*.json without re-writing JSONs",
    )
    ap.add_argument(
        "--fw-root",
        type=Path,
        default=None,
        help="Optional local firmware root to cross-check unpacked target bytes and guards",
    )
    args = ap.parse_args(argv)

    DESIGNS_DIR.mkdir(parents=True, exist_ok=True)
    if args.from_designs:
        for cfg in BODIES.values():
            tag = cfg["tag"]
            doc = json.loads((DESIGNS_DIR / f"ddxbase_{tag}.json").read_text(encoding="utf8"))
            emit_headers_from_doc(doc, tag)
        print(f"Generated 10 ddxbase C headers from designs/ under {HERE}")
        return 0

    zig_py = _select_zig_python()
    for body_id, cfg in BODIES.items():
        tag = cfg["tag"]
        doc = build_design_doc(body_id, cfg, zig_py, args.fw_root)
        design_path = DESIGNS_DIR / f"ddxbase_{tag}.json"
        design_path.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf8")
        emit_headers_from_doc(doc, tag)
        print(
            f"Generated {design_path.name} ({doc['ddx_symbols']['cave_words']} cave words @ {doc['ddx_symbols']['cave']}, "
            f"commit @ {doc['ddx_symbols']['live_commit']})"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
