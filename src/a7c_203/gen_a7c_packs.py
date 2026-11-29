#!/usr/bin/env python3
"""Generate C headers and expected JSON for Sony a7C Mark I (ILCE-7C v2.03) Kit v4 in OpenGate Studio."""
from __future__ import annotations

import hashlib
import json
import os
import struct
from pathlib import Path

HERE = Path(__file__).resolve().parent
STUDIO_ROOT = HERE.parents[1]
WORKSPACE_ROOT = STUDIO_ROOT.parent

FW_DIR = Path(os.environ.get("SONY_FW_DIR", str(WORKSPACE_ROOT / "firmwares/a7c/ghidra_targets")))

MODEL = "ILCE-7C"
FIRMWARE = "2.03"
BUILD = "a7c_203"
LABEL = "a7cread_v2"

AVCAM_PHYS = 0x035C6000
AVCAM_RESERVE = "@0x02E68000"

T14_OFF = 0x00CCA514
T14_STRIDE = 0x78
T14_HMAX_OFF = 8
HMAX_4K = 525

NORESTART_BR_OFF = 0x00376CE6  # VA 0x6393cce6 in S-Ele Refresh .text: 10d1 (bne #0x6393cd0a) -> 10e0 (b #0x6393cd0a)
NORESTART_STOCK = bytes.fromhex("10d1")
NORESTART_TARGET = bytes.fromhex("10e0")
DFELOG_OFF = 0x00B18242

GRP_OG_CORE = 1
GRP_DIAG = 2
GRP_OUTSZ = 3
GRP_OGFILE = 4
GRP_NR = 5
GRP_SCINE = 6
GRP_MP4_3X2 = 7
GRP_LCD32 = 8

DUMP_RANGES = (
    ("boottime", 0x03585000, 4),
    ("klog", 0x035A5000, 4),
    ("alog", 0x03525000, 4),
    ("sensor_geom", AVCAM_PHYS + 0x8BE000, 2),
    ("dfe_ports", AVCAM_PHYS + 0x8C4000, 3),
    ("t14_timing", AVCAM_PHYS + 0xCCB000, 2),
    ("readout_tbl", AVCAM_PHYS + 0xEFC000, 1),
    ("vdf_panel_state", 0x04587000, 1),
    ("refresh_guard0", 0x043E7000, 1),
    ("refresh_guard1", 0x040DE000, 1),
    ("refresh_guard2", 0x043FE000, 2),
    ("refresh_guard3", 0x04548000, 1),
)

ULOG_SUB_PHYS = 0x03173054
ULOG_SUB_TOTAL = 0xB68B8
CAMLOG_LAST_PHYS = 0x031B30E4
CAMLOG_LAST_SIZE = 0x2024
CAMLOG_FIRST_PHYS = 0x031D512C
CAMLOG_FIRST_SIZE = 0xA044

ID_FILES = {
    "/libmpr.so": "libmpr.so",
    "/libsencore.so": "libsencore.so",
    "/libJiritsu.so": "libJiritsu.so",
}

FE_REC_U16_RELS = (
    0x002, 0x00A, 0x012, 0x016, 0x01E, 0x026, 0x02A, 0x032, 0x03A, 0x03E, 0x046, 0x04E,
    0x082, 0x08A, 0x092, 0x0AA, 0x0B2, 0x0BA, 0x0BE, 0x0C6, 0x0CE, 0x108, 0x114, 0x11C,
    0x144, 0x14C, 0x154, 0x15C, 0x160, 0x190, 0x198, 0x1A0, 0x1A8, 0x1B0, 0x1B8, 0x1BC,
    0x1C0, 0x1C4, 0x1CC, 0x1D4, 0x1E4, 0x1EC, 0x202, 0x206, 0x20E, 0x218, 0x220, 0x228,
    0x22C, 0x230, 0x242, 0x250, 0x254, 0x3B8, 0x3C0, 0x3C8, 0x3CC, 0x3E6, 0x3F4, 0x3FC,
    0x404, 0x408, 0x40C, 0x426, 0x432,
)

DFE_IMG_U16_RELS = (
    0x014, 0x02C, 0x03C, 0x06C, 0x0BE, 0x0EE, 0x106, 0x136, 0x176, 0x19C, 0x1AE, 0x224,
)


def hx(b: bytes) -> str:
    return ", ".join(f"0x{x:02x}" for x in b)


def c_bytes(b: bytes) -> str:
    return "{" + ",".join(str(x) for x in b) + "}"


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def generate_analytic_scinetone_lut() -> bytes:
    """Clean-room analytic 1025 x uint16_t S-Cinetone transfer curve (0..65535, strictly monotonic)."""
    vals: list[int] = []
    for i in range(1025):
        t = i / 1024.0
        # Smooth rational filmic curve with natural midtone lift and highlight shoulder + 15% linear floor.
        y_filmic = (t * (0.68 + 1.32 * t)) / (0.68 + 0.52 * t + 0.80 * t * t)
        y = 0.85 * y_filmic + 0.15 * t
        v = int(round(65535.0 * y))
        if i == 0:
            v = 0
        elif i == 1024:
            v = 65535
        vals.append(v)
    assert vals[0] == 0 and vals[-1] == 65535
    assert all(vals[i] < vals[i + 1] for i in range(1024)), "S-Cinetone LUT must be strictly monotonic"
    return struct.pack("<1025H", *vals)


def build_dfediag_a7c(av: bytes):
    """Build dfediag_a7c_v1 (S1/S2): pure-.text S-Ele Refresh norestart (0x376ce6) + DFELOG_VA (0x00->0x0f)."""
    assert av[0x376CDE:0x376CF0] == bytes.fromhex("97f8ee7017f0400710d1dff8cc80f844d8f8")
    guards = [
        (0x0, av[0x0:0x10]),
        (0x1DB2D4, av[0x1DB2D4:0x1DB2E4]),
        (0x376C9C, av[0x376C9C:0x376CAC]),
        (0x376CDE, av[0x376CDE:0x376CE6]),
        (0x376CE8, av[0x376CE8:0x376CF0]),
        (0x10915CC, av[0x10915CC:0x10915DC]),
        (0x10966A0, av[0x10966A0:0x10966B0]),
    ]
    assert av[NORESTART_BR_OFF:NORESTART_BR_OFF + 2] == NORESTART_STOCK
    assert av[DFELOG_OFF:DFELOG_OFF + 1] == b"\x00"
    sites = [
        (NORESTART_BR_OFF, 1, 0, NORESTART_STOCK, NORESTART_TARGET),
        (DFELOG_OFF, 1, 0, b"\x00", b"\x0f"),
    ]
    return sites, guards


def build_ogdfe_a7c_v5(av: bytes):
    """Build ogdfe_a7c_v5 (L5/L6): D=+624 full 6000x4000 readout (y0=53, ny=2018) + LnkSGC + NTSC/PAL timing."""
    D = 624
    sites: list[tuple[int, int, int, bytes, bytes]] = []
    guards: list[tuple[int, int, bytes]] = []

    def add_guard(off: int, data: bytes, tv_sys: int = 0) -> None:
        guards.append((off, tv_sys, data))

    def add_site(off: int, old: bytes, new: bytes, tv_sys: int = 0) -> None:
        sites.append((off, 1, tv_sys, old, new))

    add_guard(0x0, av[0x0:0x10])

    # 1. IMX410 sensor register list A0 (0x101e3b4, stride 24, col 14 = +18):
    # Match m3og Test 2 exact: r12=0x34, r2c=0x00, r2e=0x15, y0=53 (0x0035), ny=2018 (0x07e2 -> 4036 lines).
    a0_off = 0x101E3B4
    for row_idx, reg_id, exp_ptr, old_b, new_b in (
        (18, 0x0012, 0x64643824, 0x30, 0x34),
        (34, 0x002C, 0x64643678, 0x04, 0x00),
        (35, 0x002E, 0x64643830, 0x11, 0x15),
        (186, 0x0728, 0x646434FC, 0x75, 0x35),
        (187, 0x0729, 0x64643858, 0x01, 0x00),
        (188, 0x072A, 0x6464341C, 0xAA, 0xE2),
        (189, 0x072B, 0x6464379C, 0x06, 0x07),
    ):
        row_off = a0_off + row_idx * 24
        assert struct.unpack_from("<I", av, row_off)[0] == exp_ptr
        assert struct.unpack_from("<H", av, exp_ptr - 0x635C6000 - 2)[0] == reg_id
        assert av[row_off + 18] == old_b
        add_guard(row_off, av[row_off:row_off + 4])
        add_site(row_off + 18, bytes([old_b]), bytes([new_b]))

    # 2. Front-End 1,344B scaler records (fe_rec_0a, fe_rec_19): full 2-byte <H sites
    for base in (0x8B706C, 0x8BC46C):
        add_guard(base + 0x100, av[base + 0x100:base + 0x108])
        for rel in FE_REC_U16_RELS:
            w0 = struct.unpack_from("<H", av, base + rel)[0]
            if rel in (0x1E4, 0x1EC):
                w1 = w0 + D // 2
            elif rel in (0x250, 0x254):
                w1 = w0 + D // 4
            elif rel == 0x20E:
                w1 = (2 * (3392 + D) * 4096 + 2388) // (2 * 2388)
            else:
                w1 = w0 + D
            add_site(base + rel, struct.pack("<H", w0), struct.pack("<H", w1))

    # 3. DFE receiver & link lists (+50 V-shift on a7C; apply +D delta onto a7C stock words)
    for base, stock_words in (
        (0x8C539C, ((0x14, 3569), (0x44, 3569), (0x74, 3567))),  # dfe_rcv0
        (0x8C69E4, ((0x14, 3569), (0x44, 3569), (0x74, 3567))),  # dfe_rcv1
        (0x8C4CC4, ((0x1C, 3555), (0x54, 3555), (0xA4, 3539), (0x126, 3555))),  # dfe_lnk0
        (0x8C5AB4, ((0x1C, 3555), (0x54, 3555), (0xA4, 3539), (0x126, 3555))),  # dfe_lnk1
    ):
        add_guard(base, av[base:base + 8])
        for rel, w_stock in stock_words:
            old = struct.pack("<H", w_stock)
            new = struct.pack("<H", w_stock + D)
            assert av[base + rel:base + rel + 2] == old, f"dfe rcv/lnk stock mismatch @ {hex(base + rel)}"
            add_site(base + rel, old, new)

    # 3b. DFE LnkSGC -> ImgSGC active window-end overlays (0x101df08 / 0x101e048 sub-mode lists: 3555 -> 3555 + D)
    for base, reg0, reg1 in (
        (0x8C6F1C, 0xFC0A1350, 0xFC0A1354),
        (0x8C7944, 0xFC0A2350, 0xFC0A2354),
        (0x8C2A18, 0xFC0A1350, 0xFC0A1354),
        (0x8C66EC, 0xFC0A2350, 0xFC0A2354),
    ):
        assert struct.unpack_from("<4I", av, base)[:3] == (reg0, 0x72, reg1)
        assert struct.unpack_from("<H", av, base + 0x0C)[0] == 3555
        add_guard(base, av[base:base + 12])
        add_site(base + 0x0C, struct.pack("<H", 3555), struct.pack("<H", 3555 + D))

    # 4. DFE image generators, output format, mux, ports 5/6/9: full 2-byte <H sites
    for base in (0x8C0318, 0x8C111C):  # dfe_img0, dfe_img1
        add_guard(base, av[base:base + 8])
        for rel in DFE_IMG_U16_RELS:
            w0 = struct.unpack_from("<H", av, base + rel)[0]
            add_site(base + rel, struct.pack("<H", w0), struct.pack("<H", w0 + D))

    # dfe_of0
    add_guard(0x8C0BC4, av[0x8C0BC4:0x8C0BC4 + 8])
    for rel, w_stock in ((0x14, 3436), (0x24, 3436), (0x34, 3426)):
        old = struct.pack("<H", w_stock)
        new = struct.pack("<H", w_stock + D)
        assert av[0x8C0BC4 + rel:0x8C0BC4 + rel + 2] == old
        add_site(0x8C0BC4 + rel, old, new)
    of_old = struct.pack("<I", 326514)[:3]
    of_new = struct.pack("<I", 326514 + 95 * D)[:3]
    assert av[0x8C0BC4 + 0x94:0x8C0BC4 + 0x97] == of_old
    add_site(0x8C0BC4 + 0x94, of_old, of_new)

    # dfe_mux0
    add_guard(0x8C4290, av[0x8C4290:0x8C4290 + 16])
    mux_old = struct.pack("<I", 2603760)[:3]
    mux_new = struct.pack("<I", 2603760 + 760 * D)[:3]
    assert av[0x8C4290 + 0x1C:0x8C4290 + 0x1F] == mux_old
    add_site(0x8C4290 + 0x1C, mux_old, mux_new)

    # dfe_port5/6/9 (+8: 3437 -> 3437 + D = 4061, within DmmConfig 0x324 cap of 4139 lines)
    for base in (0x8C4F9C, 0x8C5D4C, 0x8C6494):
        add_guard(base, av[base:base + 8])
        assert av[base + 8:base + 12] == bytes.fromhex("6d0d0000")
        add_site(base + 8, struct.pack("<H", 3437), struct.pack("<H", 3437 + D))

    # 5. TV-system-conditional camera-core timing & transfer cycle (VMAX = 1718 + D // 2 = 2030)
    # NTSC (tv_sys=1): HMAX 836 -> 726, VMAX 1718 -> 2030, derived 0x26 -> 0x21, dfe_trs_ntsc
    assert av[0x8CBCD0:0x8CBCD8] == struct.pack("<4H", 836, 0, 1718, 0)
    assert av[0x8CCB98:0x8CCB9C] == struct.pack("<I", 3376)
    add_guard(0x8CBCC4, av[0x8CBCC4:0x8CBCCC], tv_sys=1)
    add_guard(0x8CCB98, struct.pack("<I", 3376), tv_sys=1)
    add_guard(0xCCB284, struct.pack("<I", 3376), tv_sys=1)
    add_guard(0xEFCCD0, struct.pack("<H", 6302), tv_sys=1)
    add_guard(0xEFCCDA, struct.pack("<H", 6302), tv_sys=1)
    for base in (0x8CBCD0, 0xCCB29C):  # timing_rom_ntsc, timing_rt_ntsc
        add_site(base + 0, struct.pack("<H", 836), struct.pack("<H", 726), tv_sys=1)
        add_site(base + 4, struct.pack("<H", 1718), struct.pack("<H", 2030), tv_sys=1)
    add_site(0xCCC080, b"\x26", b"\x21", tv_sys=1)  # timing_derived_ntsc
    add_guard(0x8C3C38, av[0x8C3C38:0x8C3C38 + 8], tv_sys=1)  # dfe_trs_ntsc
    for rel, w_old, w_new in ((0x1C, 3436, 4060), (0x1E, 835, 725), (0x96, 3436, 4060)):
        old, new = struct.pack("<H", w_old), struct.pack("<H", w_new)
        assert av[0x8C3C38 + rel:0x8C3C38 + rel + 2] == old
        add_site(0x8C3C38 + rel, old, new, tv_sys=1)

    # PAL (tv_sys=2): HMAX 823 -> 696, VMAX 1718 -> 2030, derived 0x26 -> 0x20, dfe_trs_pal
    assert av[0x8CC120:0x8CC128] == struct.pack("<4H", 823, 0, 1718, 0)
    assert av[0x8CCB4C:0x8CCB50] == struct.pack("<I", 3376)
    add_guard(0x8CC114, av[0x8CC114:0x8CC11C], tv_sys=2)
    add_guard(0x8CCB4C, struct.pack("<I", 3376), tv_sys=2)
    add_guard(0xCCB20C, struct.pack("<I", 3376), tv_sys=2)
    add_guard(0xEFCCBC, struct.pack("<H", 6308), tv_sys=2)
    add_guard(0xEFCCC6, struct.pack("<H", 6308), tv_sys=2)
    for base in (0x8CC120, 0xCCB224):  # timing_rom_pal, timing_rt_pal
        add_site(base + 0, struct.pack("<H", 823), struct.pack("<H", 696), tv_sys=2)
        add_site(base + 4, struct.pack("<H", 1718), struct.pack("<H", 2030), tv_sys=2)
    add_site(0xCCC050, b"\x26", b"\x20", tv_sys=2)  # timing_derived_pal
    add_guard(0x8C4558, av[0x8C4558:0x8C4558 + 8], tv_sys=2)  # dfe_trs_pal
    for rel, w_old, w_new in ((0x1C, 3436, 4060), (0x1E, 822, 695), (0x96, 3436, 4060)):
        old, new = struct.pack("<H", w_old), struct.pack("<H", w_new)
        assert av[0x8C4558 + rel:0x8C4558 + rel + 2] == old
        add_site(0x8C4558 + rel, old, new, tv_sys=2)

    # 6. Pure-.text S-Ele Refresh norestart branch & DFELOG_VA (never touch BK4 CamShadow 0x643e7982)
    assert av[0x376CDE:0x376CF0] == bytes.fromhex("97f8ee7017f0400710d1dff8cc80f844d8f8")
    assert av[NORESTART_BR_OFF:NORESTART_BR_OFF + 2] == NORESTART_STOCK
    assert av[DFELOG_OFF:DFELOG_OFF + 1] == b"\x00"
    add_guard(0x376CDE, av[0x376CDE:0x376CE6])
    add_guard(0x376CE8, av[0x376CE8:0x376CF0])
    sites.append((NORESTART_BR_OFF, 1, 0, NORESTART_STOCK, NORESTART_TARGET))
    add_site(DFELOG_OFF, b"\x00", b"\x0f")

    return sites, guards


def build_nrmovoff_a7c(av: bytes):
    """Build nrmovoff_a7c_v1 (M1/M2): force CAMNRMOV bypass branches unconditional."""
    assert av[0x400CA0:0x400CA8] == bytes.fromhex("9bf80010012903d0")
    assert av[0x4011CC:0x4011D2] == bytes.fromhex("117801290bd0")
    guards = [
        (0x0, av[0x0:0x10]),
        (0x400CA0, av[0x400CA0:0x400CA6]),
        (0x4011CC, av[0x4011CC:0x4011D0]),
    ]
    sites = [
        (0x400CA6, 1, 0, bytes.fromhex("03d0"), bytes.fromhex("03e0")),
        (0x4011D0, 1, 0, bytes.fromhex("0bd0"), bytes.fromhex("0be0")),
    ]
    return sites, guards


def build_scinetone_gamma_a7c(av: bytes):
    """Build scinetone_gamma_a7c_v1 (C1/C2): analytic S-Cinetone 1025 x u16 LUT on GOT[0xa3d0] Slot 1."""
    got_ptr_bytes = av[0x105A964:0x105A974]
    assert struct.unpack("<4I", got_ptr_bytes) == (0x63F019D2, 0x63EF98F0, 0x63F001CC, 0x63F051E2)
    b0_stock = av[0x93A1CC:0x93A1CC + 2050]
    b1_stock = av[0x93F1E2:0x93F1E2 + 2050]
    scine_target = generate_analytic_scinetone_lut()
    assert b0_stock != scine_target and b1_stock != scine_target
    guards = [
        (0x0, av[0x0:0x10]),
        (0x105A964, got_ptr_bytes),
    ]
    bulks = [
        (0x93A1CC, 0, b0_stock, scine_target),
        (0x93F1E2, 0, b1_stock, scine_target),
    ]
    return guards, bulks


def build_outsz_a7c(av: bytes):
    """Build outsz2560_a7c_v1 (L16/L17): movie output height 2160 -> 2560 at all 9 av-cam.bin sites."""
    offs = [0x89262C, 0x892634, 0x8926D4, 0x8926DC, 0x892C70, 0x892C7C, 0x10150D0, 0x10150D8, 0x10449F4]
    old = bytes.fromhex("70080000")
    new = bytes.fromhex("000a0000")
    sites, guards = [], [(0x0, av[0x0:0x10])]
    for off in offs:
        assert av[off - 4:off] == bytes.fromhex("000f0000"), f"a7C outsz guard mismatch @ {hex(off - 4)}"
        assert av[off:off + 4] == old, f"a7C outsz stock mismatch @ {hex(off)}"
        guards.append((off - 4, av[off - 4:off]))
        sites.append((off, 1, 0, old, new))
    return sites, guards


COMB_24 = (
    0xC43B4C, 0xC43BE4, 0xC43C7C, 0xC43D14, 0xC44B18, 0xC44BB0, 0xC44C48, 0xC44CE0,
    0xC45238, 0xC452D0, 0xC45368, 0xC45400, 0xC488D8, 0xC48970, 0xC49AA8, 0xC49B40,
    0xC4D508, 0xC4D5A0, 0xC4D638, 0xC4D6D0,
)
COMB_25 = (
    0xC435F4, 0xC4368C, 0xC43724, 0xC437BC, 0xC448B8, 0xC44950, 0xC449E8, 0xC44A80,
    0xC44FD8, 0xC45070, 0xC45108, 0xC451A0, 0xC487A8, 0xC48840, 0xC49978, 0xC49A10,
    0xC4D048, 0xC4D0E0, 0xC4D178, 0xC4D210,
)


def build_ogfile_a7c(av: bytes, lm: bytes):
    """Build ogfile2560_a7c_v1 (L19/L20): A3-clip + A1-desc + A2-profile in av-cam.bin, L1-comb in libmpr.so."""
    av_sites, av_guards = [], [(0x0, av[0x0:0x10])]
    for off in (0x8B2412, 0x8B2422):
        assert av[off - 2:off] == bytes.fromhex("000f")
        assert av[off:off + 2] == bytes.fromhex("7008")
        av_guards.append((off - 2, av[off - 2:off]))
        av_sites.append((off, 1, 0, bytes.fromhex("7008"), bytes.fromhex("000a")))
    assert struct.unpack_from("<HH", av, 0x8B2430) == (4096, 2160)
    av_guards.append((0x8B2430, av[0x8B2430:0x8B2438]))

    desc_rows = [
        0x8E4324, 0x8E434C, 0x8E4374, 0x8E439C, 0x8E43C4, 0x8E43EC,
        0x8E48EC, 0x8E4914, 0x8E493C, 0x8E4964, 0x8E498C, 0x8E49B4,
        0x8E51AC, 0x8E51D4,
    ]
    for row in desc_rows:
        off = row + 0x22
        assert av[off - 2:off] == bytes.fromhex("000f")
        assert av[off:off + 2] == bytes.fromhex("7008")
        av_guards.append((off - 2, av[off - 2:off]))
        av_sites.append((off, 1, 0, bytes.fromhex("7008"), bytes.fromhex("000a")))

    for base in (0x8B29FC, 0x8B36C0):
        assert struct.unpack_from("<6I", av, base) == (1984, 2160, 1984, 540, 496, 135)
        av_guards.append((base, av[base:base + 4]))
        av_sites.append((base + 4, 1, 0, bytes.fromhex("70080000"), bytes.fromhex("000a0000")))
        av_guards.append((base + 8, av[base + 8:base + 12]))
        av_sites.append((
            base + 12,
            1,
            0,
            bytes.fromhex("1c020000f001000087000000"),
            bytes.fromhex("80020000f0010000a0000000"),
        ))

    lm_sites, lm_guards = [], [(0x0, lm[:16])]
    for off in sorted(COMB_24 + COMB_25):
        assert lm[off:off + 4] == bytes.fromhex("7008000f"), f"libmpr mismatch @ {hex(off)}"
        lm_sites.append((off, 1, 0, bytes.fromhex("7008"), bytes.fromhex("000a")))
        lm_guards.append((off + 2, lm[off + 2:off + 4]))
    assert len(lm_sites) == 40
    return av_sites, av_guards, lm_sites, lm_guards


def build_mp4_3x2_a7c(lm: bytes):
    """Build mp4_3x2_a7c_v1 (V19/V20): VPRF SAR 27:32, tkhd 3240x2160, XML aspectRatio='3:2', comb SAR."""
    code_sites = [
        (0x8006D8, "01229a81da81", "00f0c4b800bf"),
        (0x800D36, "14bf4fea09494ff0f069", "fff7a1bd00bf00bf00bf"),
        (0x800862, "b2f5f05f4dd1bb69032b4ad00f2b49d1", "4fe05a89b2f5076f0cbf1b2201229a81"),
        (0x800872, "04f50c53012140f27b129981d98104f5", "08bf2022da81fff731bf0bd0b9f5706f"),
        (0x800882, "0a531a673a695a2a06dc592a0cda562a", "08bfbcf5076f4fea094908bfc0f6a849"),
        (0x800892, "06d0582a35d105e05b2a07d0", "00f055ba4ff0f06900f051ba"),
        (0x9248FC, "042880b5", "c8f6c2bc"),
        (0x7ED284, "b0b500af0446fff7cfff2046bde8b040", "012808bf198b08bfb1f5706f05d143f6"),
        (0x7ED294, "fff7babfb0b500af0446fff7c5ff2046", "fe60c0f2210078447047042880b537f1"),
        (0x7ED2A4, "bde8", "2dbb"),
    ]
    code_guards = [
        (0x000000, "7f454c46010101000000000000000000"),
        (0x8006C8, "01219981d9811ae1b2f5706f40f09a80"),
        (0x800D26, "ee46b5f864900fccb9f5b46fb5f866c0"),
        (0x800852, "04f50a534ff4fa62da674ff47a72f1e7"),
        (0x80089E, "c32a30d1114a46e7134a44e7134a42e7"),
        (0x924900, "00af96bf024b034853f8200080bd00bf"),
        (0x7ED274, "68f7eef4002cf4d107f11407bd46f0bd"),
        (0x7ED2AC, "b0b500af0c46fff791ff034620461946"),
    ]
    lm_sites: list[tuple[int, int, int, bytes, bytes]] = []
    lm_guards: list[tuple[int, bytes]] = []
    for off, old_hx, new_hx in code_sites:
        old, new = bytes.fromhex(old_hx), bytes.fromhex(new_hx)
        assert lm[off:off + len(old)] == old, f"mp4_3x2 code stock mismatch @ {hex(off)}"
        lm_sites.append((off, 1, 0, old, new))
    for off, g_hx in code_guards:
        g = bytes.fromhex(g_hx)
        assert lm[off:off + len(g)] == g, f"mp4_3x2 code guard mismatch @ {hex(off)}"
        lm_guards.append((off, g))
    for off in sorted(COMB_24 + COMB_25):
        old, new = bytes.fromhex("01000100"), bytes.fromhex("20001b00")
        guard = bytes.fromhex("2c00000046525041")
        assert lm[off + 4:off + 8] == old, f"mp4_3x2 comb stock mismatch @ {hex(off + 4)}"
        assert lm[off + 8:off + 16] == guard, f"mp4_3x2 comb guard mismatch @ {hex(off + 8)}"
        lm_sites.append((off + 4, 1, 0, old, new))
        lm_guards.append((off + 8, guard))
    assert len(lm_sites) == 50
    return lm_sites, lm_guards


def build_lcd32_a7c(av: bytes):
    """Build lcd32_a7c_v1 (S16/S17): 3:2 rear LCD (640x428), EVF (1024x684) & AF box mapping in Movie mode."""
    spec_sites = [
        (0x164982, "fff771fa", "20f0bdfb"),
        (0x1649AC, "fff75cfa", "20f0a8fb"),
        (0x17EC76, "ddf75dfa", "06f03dfa"),
        (0x17ECDA, "ddf72bfa", "06f00bfa"),
        (0x1850F0, "0b6808462de9f04fadf5ae6d9b6881b0", "00207047022808bf0120d7f71bb800bf"),
        (0x185100, "0c4615469847dff820647e4403788046", "f0b585b004460e46174603689b689847"),
        (0x185110, "502b00f0678552d80d2b00f08a8124d8", "0546281d0fc88de80f004ff4701c40f2"),
        (0x185120, "072b00f030810ed8022b00f0a68003d8", "802ec0f2681e604508bf714504bf4ff4"),
        (0x185130, "012b41f02c829be0042b00f0a480052b", "d010c0f2ac11624508bf734504bf4ff4"),
        (0x185140, "41f025820de10a2b00f0378106d8082b", "d012c0f2ac1305f1040c8ce80f002046"),
        (0x185150, "00f02581092b41f01a8224e10b2b00f0", "31463a46def788fe9de80f0005f1040c"),
        (0x185160, "36810c2b41f01382", "8ce80f0005b0f0bd"),
    ]
    spec_guards = [
        (0x000000, "0a0000ea4f52494c0400000044605c63"),
        (0x164972, "20460021d3f8d0329847384601212246"),
        (0x16499C, "20460021d3f8d8329847384602212246"),
        (0x17EC66, "082201462846b8f39eef17e002a93046"),
        (0x17ECCA, "082201462846b8f36cef24e0304602a9"),
        (0x1850E0, "35fc00b905980ab010bd00bf41009100"),
        (0x185168, "51e1212b00f0158411d8112b00f0ba83"),
    ]
    sites: list[tuple[int, int, int, bytes, bytes]] = []
    guards: list[tuple[int, bytes]] = []
    for off, old_hx, new_hx in spec_sites:
        old, new = bytes.fromhex(old_hx), bytes.fromhex(new_hx)
        assert av[off:off + len(old)] == old, f"lcd32 stock mismatch @ {hex(off)}"
        sites.append((off, 1, 0, old, new))
    for off, g_hx in spec_guards:
        g = bytes.fromhex(g_hx)
        assert av[off:off + len(g)] == g, f"lcd32 guard mismatch @ {hex(off)}"
        guards.append((off, g))
    return sites, guards


def emit_mp_header(
    out_path: Path,
    design_name: str,
    av_sha: str,
    lm_sha: str,
    av_entries,
    lm_entries,
    av_len: int,
    lm_len: int,
    *,
    needs_tv_sys: bool = False,
    bulk_entries=(),
):
    av_sorted = sorted(av_entries, key=lambda e: (e[0], e[2]))
    lm_sorted = sorted(lm_entries, key=lambda e: (e[0], e[2]))
    for i in range(len(av_sorted) - 1):
        assert av_sorted[i][0] + len(av_sorted[i][3]) <= av_sorted[i + 1][0], (
            f"{design_name} av overlap at {hex(av_sorted[i][0])}"
        )
    for i in range(len(lm_sorted) - 1):
        assert lm_sorted[i][0] + len(lm_sorted[i][3]) <= lm_sorted[i + 1][0], (
            f"{design_name} lm overlap at {hex(lm_sorted[i][0])}"
        )
    assert all(off + len(old) <= ((av_len + 0xFFF) & ~0xFFF) for off, _, _, old, _ in av_sorted)
    assert all(off + len(old) <= lm_len for off, _, _, old, _ in lm_sorted)

    h16 = lambda b: hx(b.ljust(16, b"\0"))
    longest = max(len(av_sorted), len(lm_sorted), 1)
    lines = [
        f"/* Generated by gen_a7c_packs.py for {MODEL} {FIRMWARE} ({design_name}). Do not edit. */",
        f"/* av-cam.bin {av_sha[:16]}..., libmpr.so {lm_sha[:16]}... */",
        f'#define MP_DESIGN "{design_name}"',
        f"#define AVCAM_PHYS {AVCAM_PHYS:#x}U",
        f'#define AVCAM_RESERVE "{AVCAM_RESERVE}"',
        f"#define MP_NEEDS_TV_SYS {1 if needs_tv_sys else 0}",
        f"#define T14_OFF {T14_OFF:#x}U",
        f"#define T14_STRIDE {T14_STRIDE:#x}U",
        f"#define T14_HMAX_OFF {T14_HMAX_OFF}U",
        f"#define HMAX_4K {HMAX_4K}U",
        f"#define MP_MAX {max(96, (longest + 31) & ~31)}",
        f"#define MP_NUM_BULK {len(bulk_entries)}",
        "static const struct mp_site mp_av[] = {",
    ]
    for off, kind, tv_sys, old, new in av_sorted:
        assert len(old) <= 16
        lines.append(f"    {{ {off:#x}U, {len(old)}, {kind}, {tv_sys}, 0, {{ {h16(old)} }}, {{ {h16(new)} }} }},")
    lines.append("};")
    lines.append("static const struct mp_site mp_lm[] = {")
    for off, kind, tv_sys, old, new in lm_sorted:
        assert len(old) <= 16
        lines.append(f"    {{ {off:#x}U, {len(old)}, {kind}, {tv_sys}, 0, {{ {h16(old)} }}, {{ {h16(new)} }} }},")
    lines.append("};")

    if bulk_entries:
        shared_target_name = None
        if len(bulk_entries) == 2 and bulk_entries[0][3] == bulk_entries[1][3]:
            shared_target_name = "mp_bulk_target_shared"
            lines.append(f"static const u8 {shared_target_name}[{len(bulk_entries[0][3])}] = {c_bytes(bulk_entries[0][3])};")
        for idx, (off, tv_sys, old, new) in enumerate(bulk_entries):
            assert len(old) == len(new) and len(old) <= 4096
            lines.append(f"static const u8 mp_bulk_s_{idx}[{len(old)}] = {c_bytes(old)};")
            if shared_target_name is None:
                lines.append(f"static const u8 mp_bulk_t_{idx}[{len(new)}] = {c_bytes(new)};")
        lines.append("static const struct mp_bulk mp_bulk[] = {")
        for idx, (off, tv_sys, old, _new) in enumerate(bulk_entries):
            tname = shared_target_name or f"mp_bulk_t_{idx}"
            lines.append(f"    {{ {off:#x}U, {len(old)}U, {tv_sys}, 0, mp_bulk_s_{idx}, {tname} }},")
        lines.append("};")

    out_path.write_text("\n".join(lines) + "\n", encoding="utf8", newline="\n")
    return {
        "design": design_name,
        "av_sites": sum(1 for e in av_sorted if e[1] == 1),
        "av_guards": sum(1 for e in av_sorted if e[1] == 0),
        "av_bulks": len(bulk_entries),
        "lm_sites": sum(1 for e in lm_sorted if e[1] == 1),
        "lm_guards": sum(1 for e in lm_sorted if e[1] == 0),
    }


def main() -> None:
    av = (FW_DIR / "av-cam.bin").resolve().read_bytes()
    lm = (FW_DIR / "libmpr.so").resolve().read_bytes()
    av_sha, lm_sha = sha256_bytes(av), sha256_bytes(lm)

    dg_sites, dg_guards = build_dfediag_a7c(av)
    og_sites, og_guards = build_ogdfe_a7c_v5(av)
    nr_sites, nr_guards = build_nrmovoff_a7c(av)
    sc_guards, sc_bulks = build_scinetone_gamma_a7c(av)
    oz_sites, oz_guards = build_outsz_a7c(av)
    fl_av_sites, fl_av_guards, fl_lm_sites, fl_lm_guards = build_ogfile_a7c(av, lm)
    v19_lm_sites, v19_lm_guards = build_mp4_3x2_a7c(lm)
    lcd_sites, lcd_guards = build_lcd32_a7c(av)

    meta_dg = emit_mp_header(
        HERE / "expected_mp_dfediag_a7c_v1.h",
        "dfediag_a7c_v1", av_sha, lm_sha,
        dg_sites + [(a, 0, 0, g, b"") for a, g in dg_guards],
        [(0, 0, 0, lm[:16], b"")],
        len(av), len(lm),
    )
    meta_og = emit_mp_header(
        HERE / "expected_mp_ogdfe_a7c_v5.h",
        "ogdfe_a7c_v5", av_sha, lm_sha,
        og_sites + [(a, 0, tv, g, b"") for a, tv, g in og_guards],
        [(0, 0, 0, lm[:16], b"")],
        len(av), len(lm),
        needs_tv_sys=True,
    )
    meta_nr = emit_mp_header(
        HERE / "expected_mp_nrmovoff_a7c_v1.h",
        "nrmovoff_a7c_v1", av_sha, lm_sha,
        nr_sites + [(a, 0, 0, g, b"") for a, g in nr_guards],
        [(0, 0, 0, lm[:16], b"")],
        len(av), len(lm),
    )
    meta_sc = emit_mp_header(
        HERE / "expected_mp_scinetone_gamma_a7c_v1.h",
        "scinetone_gamma_a7c_v1", av_sha, lm_sha,
        [(a, 0, 0, g, b"") for a, g in sc_guards],
        [(0, 0, 0, lm[:16], b"")],
        len(av), len(lm),
        bulk_entries=sc_bulks,
    )
    meta_oz = emit_mp_header(
        HERE / "expected_mp_outsz2560_a7c_v1.h",
        "outsz2560_a7c_v1", av_sha, lm_sha,
        oz_sites + [(a, 0, 0, g, b"") for a, g in oz_guards],
        [(0, 0, 0, lm[:16], b"")],
        len(av), len(lm),
    )
    meta_fl = emit_mp_header(
        HERE / "expected_mp_ogfile2560_a7c_v1.h",
        "ogfile2560_a7c_v1", av_sha, lm_sha,
        fl_av_sites + [(a, 0, 0, g, b"") for a, g in fl_av_guards],
        fl_lm_sites + [(a, 0, 0, g, b"") for a, g in fl_lm_guards],
        len(av), len(lm),
    )
    meta_v19 = emit_mp_header(
        HERE / "expected_mp_mp4_3x2_a7c_v1.h",
        "mp4_3x2_a7c_v1", av_sha, lm_sha,
        [(0, 0, 0, av[:16], b"")],
        v19_lm_sites + [(a, 0, 0, g, b"") for a, g in v19_lm_guards],
        len(av), len(lm),
    )
    meta_lcd = emit_mp_header(
        HERE / "expected_mp_lcd32_a7c_v1.h",
        "lcd32_a7c_v1", av_sha, lm_sha,
        lcd_sites + [(a, 0, 0, g, b"") for a, g in lcd_guards],
        [(0, 0, 0, lm[:16], b"")],
        len(av), len(lm),
    )

    # Structural invariant: NO write site or bulk region may overlap any of the 170 BK4 CamShadow buffers.
    cam_shadow_ptrs = sorted(struct.unpack_from("<I", av, 0x1034EE4 + i * 4)[0] for i in range(0xAA))
    cam_shadow_ranges = [
        (
            cam_shadow_ptrs[i],
            min(
                cam_shadow_ptrs[i + 1] if i + 1 < len(cam_shadow_ptrs) else cam_shadow_ptrs[i] + 0x2000,
                cam_shadow_ptrs[i] + 0x2000,
            ),
        )
        for i in range(len(cam_shadow_ptrs))
    ]
    for label, site_list in (("dg", dg_sites), ("og", og_sites), ("lcd", lcd_sites), ("nr", nr_sites), ("oz", oz_sites), ("fl", fl_av_sites)):
        for off, _kind, _tv, old, _new in site_list:
            va = 0x635C6000 + off
            for lo, hi in cam_shadow_ranges:
                assert va + len(old) <= lo or va >= hi, f"CamShadow overlap in {label} @ {hex(off)} (VA {hex(va)})"
    for off, _tv, old, _new in sc_bulks:
        va = 0x635C6000 + off
        for lo, hi in cam_shadow_ranges:
            assert va + len(old) <= lo or va >= hi, f"CamShadow overlap in sc_bulk @ {hex(off)} (VA {hex(va)})"

    # Combine all read-only check sites (norestart/DFELOG_VA appear once in GRP_DIAG; shared by S1 & L5).
    ro_av_sites: list[tuple[int, str, int, int, bytes, bytes]] = []
    og_idx = 0
    for off, _, tv, old, new in og_sites:
        if off in (NORESTART_BR_OFF, DFELOG_OFF):
            ro_av_sites.append((off, "diag_norestart" if off == NORESTART_BR_OFF else "diag_dfelog", GRP_DIAG, tv, old, new))
        else:
            ro_av_sites.append((off, f"og_{og_idx}", GRP_OG_CORE, tv, old, new))
            og_idx += 1
    for i, (off, _, tv, old, new) in enumerate(lcd_sites):
        ro_av_sites.append((off, f"lcd32_{i}", GRP_LCD32, tv, old, new))
    for i, (off, _, tv, old, new) in enumerate(oz_sites):
        ro_av_sites.append((off, f"outsz_{i}", GRP_OUTSZ, tv, old, new))
    for i, (off, _, tv, old, new) in enumerate(fl_av_sites):
        ro_av_sites.append((off, f"ogfile_{i}", GRP_OGFILE, tv, old, new))
    for i, (off, _, tv, old, new) in enumerate(nr_sites):
        ro_av_sites.append((off, f"nrmov_{i}", GRP_NR, tv, old, new))
    ro_av_sites.sort(key=lambda s: (s[0], s[3]))

    # Assert non-overlap per TV system view (common + NTSC, and common + PAL)
    for check_tv in (1, 2):
        view = [s for s in ro_av_sites if s[3] in (0, check_tv)]
        for i in range(len(view) - 1):
            assert view[i][0] + len(view[i][4]) <= view[i + 1][0], f"ro av overlap tv={check_tv} @ {hex(view[i][0])}"

    all_lm_sites = sorted(
        [(off, f"comb_{i}", GRP_OGFILE, tv, old, new) for i, (off, _, tv, old, new) in enumerate(fl_lm_sites)]
        + [(off, f"mp4_{i}", GRP_MP4_3X2, tv, old, new) for i, (off, _, tv, old, new) in enumerate(v19_lm_sites)],
        key=lambda s: (s[0], s[3]),
    )
    for i in range(len(all_lm_sites) - 1):
        assert all_lm_sites[i][0] + len(all_lm_sites[i][4]) <= all_lm_sites[i + 1][0], (
            f"ro lm overlap @ {hex(all_lm_sites[i][0])}"
        )

    av_guard_pages = (
        ("av_hdr", 0x0, 0xD8),
        ("av_code0", 0x1000, 0x1000),
        ("av_nrmov0", 0x400C00, 0x90),
        ("av_outsz0", 0x892000, 0x600),
        ("av_fe_rec0", 0x8B7000, 0x60),
        ("av_sensor0", 0x8BE000, 0x800),
        ("av_desc0", 0x8E4000, 0x300),
        ("av_a0_hdr", 0x101E3B4, 0x100),
        ("av_gamma_got", 0x105A960, 0x40),
    )
    lm_guard_pages = (
        ("lm_hdr", 0x0, 0x1000),
        ("lm_comb0", 0xC42000, 0x1000),
    )
    # Ensure no guard page overlaps any mutable site or bulk region
    for _gname, goff, glen in av_guard_pages:
        gend = goff + glen
        for off, _, _, _, old, _ in ro_av_sites:
            assert off + len(old) <= goff or off >= gend, f"guard {_gname} overlaps site {hex(off)}"
        for off, _, old, _ in sc_bulks:
            assert off + len(old) <= goff or off >= gend, f"guard {_gname} overlaps bulk {hex(off)}"
    for _gname, goff, glen in lm_guard_pages:
        gend = goff + glen
        for off, _, _, _, old, _ in all_lm_sites:
            assert off + len(old) <= goff or off >= gend, f"lm guard {_gname} overlaps site {hex(off)}"

    ntsc_or_pal_site_count = sum(1 for s in ro_av_sites if s[3] in (0, 1)) + len(sc_bulks)
    assert ntsc_or_pal_site_count == sum(1 for s in ro_av_sites if s[3] in (0, 2)) + len(sc_bulks)

    h16 = lambda b: hx(b.ljust(16, b"\0"))
    out = [
        f"/* Generated by gen_a7c_packs.py from {MODEL} {FIRMWARE}. Do not edit. */",
        "#ifndef DUMP",
        "#define DUMP 0",
        "#endif",
        f'#define MODEL_LABEL "{LABEL}"',
        f"#define AVCAM_PHYS {AVCAM_PHYS:#x}U",
        f'#define AVCAM_RESERVE "{AVCAM_RESERVE}"',
        "#define PHYS_DELTA 0x60000000U",
        f"#define T14_OFF {T14_OFF:#x}U",
        f"#define T14_STRIDE {T14_STRIDE:#x}U",
        f"#define T14_HMAX_OFF {T14_HMAX_OFF}U",
        f"#define HMAX_4K {HMAX_4K}U",
        f"#define GRP_OG_CORE {GRP_OG_CORE}U",
        f"#define GRP_DIAG {GRP_DIAG}U",
        f"#define GRP_OUTSZ {GRP_OUTSZ}U",
        f"#define GRP_OGFILE {GRP_OGFILE}U",
        f"#define GRP_NR {GRP_NR}U",
        f"#define GRP_SCINE {GRP_SCINE}U",
        f"#define GRP_MP4_3X2 {GRP_MP4_3X2}U",
        f"#define GRP_LCD32 {GRP_LCD32}U",
        f"#define ULOG_SUB_PHYS {ULOG_SUB_PHYS:#x}U",
        f"#define ULOG_SUB_TOTAL {ULOG_SUB_TOTAL:#x}U",
        f"#define CAMLOG_LAST_PHYS {CAMLOG_LAST_PHYS:#x}U",
        f"#define CAMLOG_LAST_SIZE {CAMLOG_LAST_SIZE:#x}U",
        f"#define CAMLOG_FIRST_PHYS {CAMLOG_FIRST_PHYS:#x}U",
        f"#define CAMLOG_FIRST_SIZE {CAMLOG_FIRST_SIZE:#x}U",
        f"static const u8 LIROHDR_BYTES[16] = {c_bytes(av[:16])};",
        "static const struct id_file id_files[] = {",
    ]
    id_hashes = {}
    for name, fn in ID_FILES.items():
        dig = hashlib.sha256((FW_DIR / fn).resolve().read_bytes()).digest()
        id_hashes[name] = dig.hex()
        out.append(f'    {{ "{name}", {c_bytes(dig)} }},')
    out.append("};")

    out.append("static const struct page_guard av_guards[] = {")
    for gname, goff, glen in av_guard_pages:
        dig = hashlib.sha256(av[goff:goff + glen]).digest()
        out.append(f'    {{ "{gname}", {goff:#x}U, {glen:#x}U, {c_bytes(dig)} }},')
    out.append("};")

    out.append("static const struct page_guard lm_guards[] = {")
    for gname, goff, glen in lm_guard_pages:
        dig = hashlib.sha256(lm[goff:goff + glen]).digest()
        out.append(f'    {{ "{gname}", {goff:#x}U, {glen:#x}U, {c_bytes(dig)} }},')
    out.append("};")

    out.append("static const struct mp_ro_site av_sites[] = {")
    for off, sname, grp, tv, old, new in ro_av_sites:
        out.append(f'    {{ "{sname}", {off:#x}U, {len(old)}, {grp}, {tv}, 0, {{ {h16(old)} }}, {{ {h16(new)} }} }},')
    out.append("};")

    out.append(f"static const u8 ro_scine_t[{len(sc_bulks[0][3])}] = {c_bytes(sc_bulks[0][3])};")
    for idx, (_off, _tv, old, _new) in enumerate(sc_bulks):
        out.append(f"static const u8 ro_scine_s_{idx}[{len(old)}] = {c_bytes(old)};")
    out.append("static const struct mp_ro_bulk av_bulks[] = {")
    for idx, (off, tv, old, _new) in enumerate(sc_bulks):
        out.append(f'    {{ "scine_b{idx}", {off:#x}U, {len(old)}U, {GRP_SCINE}, {tv}, ro_scine_s_{idx}, ro_scine_t }},')
    out.append("};")

    out.append("static const struct mp_ro_site lm_sites[] = {")
    for off, sname, grp, tv, old, new in all_lm_sites:
        out.append(f'    {{ "{sname}", {off:#x}U, {len(old)}, {grp}, {tv}, 0, {{ {h16(old)} }}, {{ {h16(new)} }} }},')
    out.append("};")

    out.append("#if DUMP")
    out.append("static const struct dump_range dump_ranges[] = {")
    for dname, dphys, dpages in DUMP_RANGES:
        out.append(f'    {{ "{dname}", {dphys:#x}U, {dpages}U }},')
    out.append("};")
    out.append("#endif")

    (HERE / "a7c_expected.h").write_text("\n".join(out) + "\n", encoding="utf8", newline="\n")

    exp_json = {
        "model": MODEL,
        "firmware": FIRMWARE,
        "build": BUILD,
        "label": LABEL,
        "avcam_phys": hex(AVCAM_PHYS),
        "avcam_reserve": AVCAM_RESERVE,
        "id_files": id_hashes,
        "id_pages": {},
        "cp_sites": [],
        "av_sites": ntsc_or_pal_site_count,
        "lm_sites": len(all_lm_sites),
        "av_guards": [g[0] for g in lm_guard_pages] + [g[0] for g in av_guard_pages],
        "dump_ranges": [[n, hex(a), k] for n, a, k in DUMP_RANGES],
        "designs": {
            "dfe_diag_guard": meta_dg,
            "core_open_gate": meta_og,
            "anamorphic_3x2": meta_v19,
            "screen_3x2": meta_lcd,
            "movie_nr_off": meta_nr,
            "scinetone_gamma": meta_sc,
            "outsz2560": meta_oz,
            "ogfile2560": meta_fl,
        },
    }
    (HERE / "a7c_expected.json").write_text(json.dumps(exp_json, indent=2) + "\n", encoding="utf8", newline="\n")
    print(
        f"a7C Kit v4 generated: av_sites_per_tv={ntsc_or_pal_site_count}, lm_sites={len(all_lm_sites)}, "
        f"ogdfe={meta_og['av_sites']}, mp4_3x2={meta_v19['lm_sites']}, lcd32={meta_lcd['av_sites']}, "
        f"dfediag={meta_dg['av_sites']}, nrmov={meta_nr['av_sites']}, scine_bulk={meta_sc['av_bulks']}"
    )


if __name__ == "__main__":
    main()
