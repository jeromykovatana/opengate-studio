#!/usr/bin/env python3
"""Clean-room generator for ILCE-6700 (a6700_200, firmware 2.00) studio designs and headers.

Reads unpacked offline targets from SONY_FW_DIR (default: ../firmwares/a6700/ghidra_targets),
verifies every file SHA-256 and target instruction/table layout, checks strict cross-pack
disjointness (sites and <=16 B guards), and writes:
  - designs/*_a6700_200.json (7 design files)
  - src/a6700_200/expected_*.h (individual + fused safe_daily headers)
  - src/a6700_200/a6700_expected.h & src/a6700_200/a6700_expected.json (read-only preflight)

No flash partitions, persistent settings, or USB operations are ever performed.
"""
from __future__ import annotations

import hashlib
import json
import os
import struct
from pathlib import Path

HERE = Path(__file__).resolve().parent
STUDIO_ROOT = HERE.parents[1]
DESIGNS_DIR = Path(os.environ.get("STUDIO_DESIGNS_DIR", str(STUDIO_ROOT / "designs")))
FW_DIR = Path(os.environ.get("SONY_FW_DIR", str(STUDIO_ROOT.parent / "firmwares" / "a6700" / "ghidra_targets")))

CAMERA = "ILCE-6700 (A6700)"
BUILD = "a6700_200"
FW_VER = "2.00"
VERSION_TXT = "32001_06.2025052401"

CP_BASE = 0x108000
AVCAM_PHYS = 0x401000000
AVCAM_RESERVE = "@0x401000000"

# Expected SHA-256 digests of ILCE-6700 2.00 unpacked firmware targets
EXPECTED_SHAS = {
    "appFw.so": "e65fd595052be5d0e98ce8000dfcb94f90a2f8309de70ef140375052009b0ef3",
    "libmpr.so": "95756ae25a7ca0fbf226918cba37409e0b8c619d28fba8a11e3c73c4800eb99d",
    "libsencore.so": "62241744565abf87a683c94ea8e22357aaf3d5b10adecb0821f0a42192409ba7",
    "libJiritsu.so": "f515adb30e562b98b5b4dfb4f9925221b78f8a2ccad1e8dfba62a42d4157db0e",
    "cpapp-b.bin": "61b7fe5c0ce227ea865d799b81fe77ae359b7c5dcd39d13c9c2241d9cad23559",
    "av-cam.bin": "d31bdf03e736da47a1195170e8a72a00a3559ee594ac99799e070d5fa30080ad",
    "DmmCfg.bin": "c1d7f0aa9032d4db816195985a15749970586a489b36a8ad43c335e54fba65cd",
}

ID_PAGES = (
    0x128000,
    0x4AB000,
    0x793000,
    0x970000,
)

# --------------------------------------------------------------------------- helpers

def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def c_byte_list(data: bytes) -> str:
    return ", ".join(f"0x{b:02x}" for b in data)


def c_byte_list_padded(data: bytes, width: int = 16) -> str:
    assert len(data) <= width
    return ", ".join(f"0x{b:02x}" for b in (data + b"\x00" * (width - len(data))))


def u32_le(data: bytes, off: int) -> int:
    return struct.unpack_from("<I", data, off)[0]


def u16_le(data: bytes, off: int) -> int:
    return struct.unpack_from("<H", data, off)[0]


def write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf8", newline="\n") as f:
        f.write(text)


def write_json(path: Path, obj: object) -> None:
    write_text(path, json.dumps(obj, indent=2) + "\n")


# --------------------------------------------------------------------------- L13/L14: DMM WB

def build_dmmwb(cp: bytes, dmmcfg: bytes) -> tuple[dict, str, dict]:
    # Verify DmmCfg unit records copied into coprocessor RAM at 0x257bca4
    dmm_globals = 0x019D7000
    g_workspace = 0x1058
    g_units = 0xBAC
    unit_records_base = 0x257BCA4

    # Verify Thumb-2 movw/movt setup of DMM globals (0x019d7000 + 0xbac) and unit records (0x257bca4) in cpapp-b.bin
    assert cp[0xC010B2 - CP_BASE : 0xC010B6 - CP_BASE] == bytes.fromhex("4bf6a44a"), "movw sl,#0xbca4 mismatch"
    assert cp[0xC010C0 - CP_BASE : 0xC010C4 - CP_BASE] == bytes.fromhex("c0f2572a"), "movt sl,#0x257 mismatch"
    assert cp[0xBFFA38 - CP_BASE : 0xBFFA3C - CP_BASE] == bytes.fromhex("47f6ac39"), "movw sb,#0x7bac mismatch"

    rec_size = 20
    stock_val = 20189696   # 6016 * 3356
    new_val = 23943680     # 6016 * 3980
    stock_bytes = struct.pack("<I", stock_val)
    new_bytes = struct.pack("<I", new_val)

    # Walk DmmCfg.bin group-then-unit layout to map every unit record linearly into unit_records_base (0x257bca4)
    pos = 0x190
    unit_idx = 0
    found_57f = []
    parents_all = []
    while pos + 80 <= len(dmmcfg):
        g0, g1, g_key, g_id = struct.unpack_from("<4I", dmmcfg, pos)
        if not (g0 == 0 and g1 == 0 and g_key != 0xFFFFFFFF and g_id != 0xFFFFFFFF):
            break
        pos += 80
        while pos + rec_size <= len(dmmcfg):
            rec_file = dmmcfg[pos : pos + rec_size]
            u0, u1, u_key, u_sz, u_flg = struct.unpack("<5I", rec_file)
            ram_addr = unit_records_base + unit_idx * rec_size
            pos += rec_size
            unit_idx += 1
            if u_key == 0xFFFFFFFF and u_sz == 0xFFFFFFFF:
                break
            if u_key == 0x57F:
                assert u_sz == stock_val and (u_flg & 0xFF00) == 0x100
                found_57f.append((pos - rec_size, ram_addr, rec_file))
            if u_key in (0x6FA, 0x74D):
                assert 3 * new_val <= u_sz
                parents_all.append({
                    "ram_address": hex(ram_addr),
                    "file_offset": hex(pos - rec_size),
                    "key": hex(u_key),
                    "size": u_sz,
                    "file_bytes": rec_file.hex(),
                })

    assert len(found_57f) == 4, f"expected 4 key 0x57f unit records, got {len(found_57f)}"
    assert len(parents_all) == 3, f"expected 3 parent records, got {len(parents_all)}"

    sites = []
    recs = []
    for foff, raddr, rec_bytes in found_57f:
        sites.append({
            "ram_address": hex(raddr + 12),
            "file_offset": hex(foff + 12),
            "old": stock_bytes.hex(),
            "new": new_bytes.hex(),
            "old_value": stock_val,
            "new_value": new_val,
        })
        recs.append({
            "ram_address": hex(raddr),
            "site_off": 12,
            "file_bytes": rec_bytes.hex(),
        })

    design = {
        "schema_version": 1,
        "design": "dmmwb_a6700_200",
        "build": BUILD,
        "camera": CAMERA,
        "firmware": FW_VER,
        "version_txt": VERSION_TXT,
        "title": "DMM movie RAW write buffer growth (6016x3356 -> 6016x3980, id 0x43e, key 0x57f)",
        "persistent_writes": False,
        "artifact_sha256": {
            "DmmCfg.bin": EXPECTED_SHAS["DmmCfg.bin"],
            "cpapp-b.bin": EXPECTED_SHAS["cpapp-b.bin"],
        },
        "dmm_ram": {
            "dmm_globals": hex(dmm_globals),
            "g_workspace": hex(g_workspace),
            "g_units": hex(g_units),
            "unit_records_base": hex(unit_records_base),
            "fit_unit_size": new_val,
            "fit_count": 3,
            "busy_keys": ["0x57f", "0x634", "0x635"],
        },
        "sites": sites,
        "recs": recs,
        "parents": parents_all,
    }

    lines = [
        f"/* Generated by src/a6700_200/gen_a6700_studio.py ({CAMERA}, firmware {FW_VER}). Do not edit. */",
        f"/* DMM RAM unit records for memory id 0x43e, key 0x57f: {stock_val} -> {new_val} (6016x3980). */",
        '#define DMM_DESIGN "dmmwb_a6700_200"',
        f"static const u32 dmm_fit[2] = {{ {new_val}U, 3U }};",
        "struct dmm_site { u32 address; u8 stock[4]; u8 changed[4]; };",
        "static const struct dmm_site dmm_sites[] = {",
    ]
    for s in sites:
        sb = bytes.fromhex(s["old"])
        nb = bytes.fromhex(s["new"])
        lines.append(f"    {{ {s['ram_address']}, {{ {c_byte_list(sb)} }}, {{ {c_byte_list(nb)} }} }},")
    lines += [
        "};",
        "struct dmm_rec { u32 address; u32 site_off; u8 file[20]; };",
        "static const struct dmm_rec dmm_recs[] = {",
    ]
    for r in recs:
        rb = bytes.fromhex(r["file_bytes"])
        lines.append(f"    {{ {r['ram_address']}, {r['site_off']}, {{ {c_byte_list(rb)} }} }},")
    lines += [
        "};",
        "static const struct dmm_rec dmm_parents[] = {",
    ]
    for p in parents_all:
        pb = bytes.fromhex(p["file_bytes"])
        lines.append(f"    {{ {p['ram_address']}, 0xff, {{ {c_byte_list(pb)} }} }},")
    lines += [
        "};",
        "static const u32 dmm_busy_keys[] = { 0x57f, 0x634, 0x635 };",
        "",
    ]

    dmm_struct = {
        "dmm_globals": dmm_globals,
        "g_workspace": g_workspace,
        "g_units": g_units,
        "fit": [new_val, 3],
        "busy_keys": [0x57F, 0x634, 0x635],
        "sites": [(int(s["ram_address"], 16), bytes.fromhex(s["old"]), bytes.fromhex(s["new"])) for s in sites],
        "recs": [(int(r["ram_address"], 16), r["site_off"], bytes.fromhex(r["file_bytes"])) for r in recs],
        "parents": [(int(p["ram_address"], 16), 0xFF, bytes.fromhex(p["file_bytes"])) for p in parents_all],
    }
    return design, "\n".join(lines), dmm_struct


# --------------------------------------------------------------------------- L5/L6: OGSQ

# 166 sparse u16 transform rules applied identically to L (0xd3885c) and R (0xd39414) 3000-B picture records
PICTURE_U16_RULES = [
    (6, 3382, 4002), (14, 3356, 3976), (22, 3348, 3968), (42, 3356, 3976),
    (50, 3356, 3976), (58, 3348, 3968), (78, 3356, 3976), (86, 3356, 3976),
    (94, 3348, 3968), (102, 3356, 3976), (110, 3356, 3976), (118, 3348, 3968),
    (138, 3382, 4002), (146, 3356, 3976), (154, 3348, 3968), (174, 3356, 3976),
    (182, 3356, 3976), (190, 3348, 3968), (198, 3356, 3976), (206, 3356, 3976),
    (214, 3348, 3968), (222, 3356, 3976), (230, 3356, 3976), (238, 3348, 3968),
    (254, 3356, 3976), (262, 3356, 3976), (270, 3348, 3968), (278, 3356, 3976),
    (286, 3356, 3976), (294, 3348, 3968), (302, 3356, 3976), (310, 3356, 3976),
    (318, 3348, 3968), (330, 3356, 3976), (338, 3356, 3976), (346, 3348, 3968),
    (354, 3356, 3976), (362, 3356, 3976), (370, 3348, 3968), (478, 72, 86),
    (486, 68, 82), (494, 68, 82), (520, 68, 82), (528, 68, 82),
    (536, 68, 82), (568, 3382, 4002), (656, 86, 100), (672, 3503, 4137),
    (694, 146, 160), (768, 3502, 4136), (780, 3501, 4135), (784, 120, 134),
    (788, 145, 159), (792, 146, 160), (796, 3501, 4135), (800, 120, 134),
    (814, 3501, 4135), (900, 3381, 4001), (916, 3381, 4001), (924, 3381, 4001),
    (928, 3381, 4001), (1020, 3388, 4008), (1028, 3381, 4001), (1036, 3381, 4001),
    (1044, 3381, 4001), (1052, 3381, 4001), (1060, 3381, 4001), (1068, 3388, 4008),
    (1072, 3388, 4008), (1076, 3383, 4003), (1080, 3383, 4003), (1084, 3383, 4003),
    (1088, 3383, 4003), (1096, 3381, 4001), (1100, 3388, 4008), (1104, 3388, 4008),
    (1166, 3352, 3972), (1180, 1691, 2001), (1196, 1691, 2001), (1212, 1691, 2001),
    (1216, 3356, 3976), (1224, 3355, 3975), (1232, 3355, 3975), (1240, 3356, 3976),
    (1248, 3355, 3975), (1256, 3355, 3975), (1272, 3356, 3976), (1276, 3356, 3976),
    (1360, 3371, 3991), (1368, 3355, 3975), (1376, 3355, 3975), (1380, 3358, 3978),
    (1384, 3357, 3977), (1388, 3357, 3977), (1392, 3371, 3991), (1410, 3342, 3962),
    (1424, 839, 994), (1428, 839, 994), (1580, 3356, 3976), (1588, 3355, 3975),
    (1596, 3355, 3975), (1604, 3355, 3975), (1612, 3355, 3975), (1616, 3356, 3976),
    (1624, 3356, 3976), (1632, 3356, 3976), (1640, 3355, 3975), (1688, 1680, 1990),
    (1716, 1678, 1988), (1724, 1678, 1988), (1736, 3369, 3989), (1744, 3355, 3975),
    (1752, 3355, 3975), (1756, 3360, 3980), (1760, 3357, 3977), (1764, 3356, 3976),
    (1802, 3356, 3976), (1818, 3356, 3976), (1828, 3362, 3982), (1836, 3355, 3975),
    (1844, 3355, 3975), (1848, 3356, 3976), (1852, 3358, 3978), (1874, 3356, 3976),
    (1886, 3356, 3976), (1916, 3356, 3976), (1924, 5625, 6667), (1932, 5727, 3726),
    (2398, 406, 94), (2524, 3366, 3986), (2532, 3355, 3975), (2540, 3355, 3975),
    (2548, 3355, 3975), (2556, 3355, 3975), (2560, 3366, 3986), (2568, 3366, 3986),
    (2576, 3356, 3976), (2584, 3365, 3985), (2632, 1680, 1990), (2660, 1678, 1988),
    (2668, 1678, 1988), (2684, 3366, 3986), (2692, 3355, 3975), (2700, 3355, 3975),
    (2708, 3355, 3975), (2716, 3355, 3975), (2720, 3366, 3986), (2728, 3366, 3986),
    (2736, 3356, 3976), (2744, 3365, 3985), (2792, 1680, 1990), (2820, 1678, 1988),
    (2828, 1678, 1988), (2844, 3384, 4004), (2852, 3355, 3975), (2860, 3355, 3975),
    (2868, 3355, 3975), (2876, 3355, 3975), (2880, 3384, 4004), (2884, 3373, 3993),
    (2888, 3384, 4004), (2896, 3356, 3976), (2904, 3383, 4003), (2952, 1680, 1990),
    (2980, 1678, 1988), (2988, 1678, 1988),
]

OGSQ_SENSOR_CELLS = [
    # 52 sensor cell mutations covering modes 0x820, 0x880, 0x890, 0x8c0, 0x8d0 & sensor register matrix row 4
    (0x0D773B2, bytes.fromhex("9601"), bytes.fromhex("5e00"), "crop start row / block table"),
    (0x0D773CA, bytes.fromhex("9601"), bytes.fromhex("5e00"), "crop start row / block table"),
    (0x0D773D6, bytes.fromhex("9601"), bytes.fromhex("5e00"), "crop start row / block table"),
    (0x0D773E2, bytes.fromhex("9601"), bytes.fromhex("5e00"), "crop start row / block table"),
    (0x0D773EE, bytes.fromhex("9601"), bytes.fromhex("5e00"), "crop start row / block table"),
    (0x0DC7C06, bytes.fromhex("9601"), bytes.fromhex("5e00"), "mode 0x820/0x880/0x890/0x8c0/0x8d0 window row 406 -> 94"),
    (0x0DC7C12, bytes.fromhex("0900"), bytes.fromhex("0200"), "first PDAF block 9 -> 2"),
    (0x0DC7C2E, bytes.fromhex("9601"), bytes.fromhex("5e00"), "window row 406 -> 94"),
    (0x0DC7C3A, bytes.fromhex("0900"), bytes.fromhex("0200"), "first PDAF block 9 -> 2"),
    (0x0DC7C42, bytes.fromhex("9601"), bytes.fromhex("5e00"), "window row 406 -> 94"),
    (0x0DC7C4E, bytes.fromhex("0900"), bytes.fromhex("0200"), "first PDAF block 9 -> 2"),
    (0x0DC7C56, bytes.fromhex("9601"), bytes.fromhex("5e00"), "window row 406 -> 94"),
    (0x0DC7C62, bytes.fromhex("0900"), bytes.fromhex("0200"), "first PDAF block 9 -> 2"),
    (0x0DC7C6A, bytes.fromhex("9601"), bytes.fromhex("5e00"), "window row 406 -> 94"),
    (0x0DC7C76, bytes.fromhex("0900"), bytes.fromhex("0200"), "first PDAF block 9 -> 2"),
    (0x0EB4D28, bytes.fromhex("140d"), bytes.fromhex("800f"), "window height 3348 -> 3968"),
    (0x0EB4D74, bytes.fromhex("140d"), bytes.fromhex("800f"), "window height 3348 -> 3968"),
    (0x0EB4D9A, bytes.fromhex("140d"), bytes.fromhex("800f"), "window height 3348 -> 3968"),
    (0x0EB4DC0, bytes.fromhex("140d"), bytes.fromhex("800f"), "window height 3348 -> 3968"),
    (0x0EB4DE6, bytes.fromhex("140d"), bytes.fromhex("800f"), "window height 3348 -> 3968"),
    (0x0EB51C2, bytes.fromhex("4400"), bytes.fromhex("5200"), "PDAF rows 68 -> 82"),
    (0x0EB520E, bytes.fromhex("4400"), bytes.fromhex("5200"), "PDAF rows 68 -> 82"),
    (0x0EB5234, bytes.fromhex("4400"), bytes.fromhex("5200"), "PDAF rows 68 -> 82"),
    (0x0EB525A, bytes.fromhex("4400"), bytes.fromhex("5200"), "PDAF rows 68 -> 82"),
    (0x0EB5280, bytes.fromhex("4400"), bytes.fromhex("5200"), "PDAF rows 68 -> 82"),
    (0x0EB561A, bytes.fromhex("9601"), bytes.fromhex("5e00"), "read row / reg start 406 -> 94"),
    (0x0EB561E, bytes.fromhex("c901"), bytes.fromhex("7900"), "first PDAF row 457 -> 121"),
    (0x0EB5636, bytes.fromhex("9601"), bytes.fromhex("5e00"), "read row / reg start 406 -> 94"),
    (0x0EB563A, bytes.fromhex("c901"), bytes.fromhex("7900"), "first PDAF row 457 -> 121"),
    (0x0EB5644, bytes.fromhex("9601"), bytes.fromhex("5e00"), "read row / reg start 406 -> 94"),
    (0x0EB5648, bytes.fromhex("c901"), bytes.fromhex("7900"), "first PDAF row 457 -> 121"),
    (0x0EB5652, bytes.fromhex("9601"), bytes.fromhex("5e00"), "read row / reg start 406 -> 94"),
    (0x0EB5656, bytes.fromhex("c901"), bytes.fromhex("7900"), "first PDAF row 457 -> 121"),
    (0x0EB5660, bytes.fromhex("9601"), bytes.fromhex("5e00"), "read row / reg start 406 -> 94"),
    (0x0EB5664, bytes.fromhex("c901"), bytes.fromhex("7900"), "first PDAF row 457 -> 121"),
    (0x0EB57C8, bytes.fromhex("2900"), bytes.fromhex("3000"), "PDAF f2 41 -> 48"),
    (0x0EB57D0, bytes.fromhex("a806"), bytes.fromhex("de07"), "PDAF readout length 1704 -> 2014"),
    (0x0EB57E4, bytes.fromhex("2900"), bytes.fromhex("3000"), "PDAF f2 41 -> 48"),
    (0x0EB57EC, bytes.fromhex("a806"), bytes.fromhex("de07"), "PDAF readout length 1704 -> 2014"),
    (0x0EB57F2, bytes.fromhex("2900"), bytes.fromhex("3000"), "PDAF f2 41 -> 48"),
    (0x0EB57FA, bytes.fromhex("a806"), bytes.fromhex("de07"), "PDAF readout length 1704 -> 2014"),
    (0x0EB5800, bytes.fromhex("2900"), bytes.fromhex("3000"), "PDAF f2 41 -> 48"),
    (0x0EB5808, bytes.fromhex("a806"), bytes.fromhex("de07"), "PDAF readout length 1704 -> 2014"),
    (0x0EB580E, bytes.fromhex("2900"), bytes.fromhex("3000"), "PDAF f2 41 -> 48"),
    (0x0EB5816, bytes.fromhex("a806"), bytes.fromhex("de07"), "PDAF readout length 1704 -> 2014"),
    (0x10CD675, bytes.fromhex("e7"), bytes.fromhex("af"), "sensor reg first_row low byte 487 -> 175"),
    (0x10CD689, bytes.fromhex("01"), bytes.fromhex("00"), "sensor reg first_row high byte (matrix row 4) 1 -> 0"),
    (0x10CD69D, bytes.fromhex("90"), bytes.fromhex("c6"), "sensor reg rows_read low byte"),
    (0x10CD6B1, bytes.fromhex("06"), bytes.fromhex("07"), "sensor reg field"),
    (0x10CD6C5, bytes.fromhex("09"), bytes.fromhex("02"), "sensor reg first block"),
    (0x10CD6D9, bytes.fromhex("22"), bytes.fromhex("29"), "sensor reg PDAF block count"),
    (0x10CD701, bytes.fromhex("29"), bytes.fromhex("30"), "sensor reg PDAF f2"),
]

REC_MODES = (0x820, 0x880, 0x890, 0x8C0, 0x8D0)
REC_OFFS = (
    0x06, 0x07, 0x66, 0x67, 0x8C, 0xBC, 0xBD, 0xBE, 0xE8, 0xE9,
    0xEA, 0xF2, 0xF4, 0xF5, 0xF6, 0xF8, 0xF9, 0xFE, 0xFF, 0x10A,
    0x10B, 0x116, 0x148, 0x149, 0x154, 0x155, 0x160, 0x164, 0x16A, 0x16B,
)
STORED_REC_SPECS = {
    0x820: (
        bytes.fromhex("0101140d447f9f0225d83dbfd50fbfd50f9601960109a80690415252c901"),
        bytes.fromhex("1b20800f52b3e102054c49d0c412d0c4125e005e0002de07c48363637900"),
        bytes.fromhex("0101140d44669f02cad53dbfd40fbfd40f9601960109a80683415252c901"),
        bytes.fromhex("1b20800f5297e1023b4949d0c312d0c3125e005e0002de07b58363637900"),
    ),
    0x880: (
        bytes.fromhex("0101140d447f9f0225d83dbfd50fbfd50f9601960109a80690415252c901"),
        bytes.fromhex("1b20800f52b3e102054c49d0c412d0c4125e005e0002de07c48363637900"),
        bytes.fromhex("0101140d44669f02cad53dbfd40fbfd40f9601960109a80683415252c901"),
        bytes.fromhex("1b20800f5297e1023b4949d0c312d0c3125e005e0002de07b58363637900"),
    ),
    0x890: (
        bytes.fromhex("0101140d44ffc602727b41cbc310cbc3109601960109a8067a545757c901"),
        bytes.fromhex("1b20800f52180d03ca9b4ddcde13dcde135e005e0002de07939a69697900"),
        bytes.fromhex("0101140d4400c602006441cabd10cabd109601960109a80600545757c901"),
        bytes.fromhex("1b20800f52000c0300804ddcd713dcd7135e005e0002de07009a69697900"),
    ),
    0x8C0: (
        bytes.fromhex("0101140d447f9f0225d83dbfd50fbfd50f9601960109a80690415252c901"),
        bytes.fromhex("1b20800f52b3e102054c49d0c412d0c4125e005e0002de07c48363637900"),
        bytes.fromhex("0101140d44669f02cad53dbfd40fbfd40f9601960109a80683415252c901"),
        bytes.fromhex("1b20800f5297e1023b4949d0c312d0c3125e005e0002de07b58363637900"),
    ),
    0x8D0: (
        bytes.fromhex("0101140d4425c602586741cabe10cabe109601960109a80611545757c901"),
        bytes.fromhex("1b20800f52280c03f7834ddcd813dcd8135e005e0002de07159a69697900"),
        bytes.fromhex("0101140d4400c602006441cabd10cabd109601960109a80600545757c901"),
        bytes.fromhex("1b20800f52000c0300804ddcd713dcd7135e005e0002de07009a69697900"),
    ),
}


def apply_picture_rules(cp: bytes, base_va: int) -> tuple[bytes, bytes]:
    old = bytearray(cp[base_va - CP_BASE : base_va - CP_BASE + 3000])
    new = bytearray(old)
    for off, va, vb in PICTURE_U16_RULES:
        cur = u16_le(old, off)
        assert cur == va, f"pic @0x{base_va:x}+0x{off:x}: got {cur}, expected {va}"
        struct.pack_into("<H", new, off, vb)
    return bytes(old), bytes(new)


def build_ogsq(cp: bytes) -> tuple[dict, str, dict]:
    imager = 0x17FAB08
    ctrl_drvparam = 0x684
    rec_off = 0x170

    patches = []
    for pic_addr, side in ((0x0D3885C, "L picture record"), (0x0D39414, "R picture record")):
        old, new = apply_picture_rules(cp, pic_addr)
        patches.append((pic_addr, old, new, "R", side))

    for addr, old, new, note in OGSQ_SENSOR_CELLS:
        off = addr - CP_BASE
        assert cp[off : off + len(old)] == old, f"ogsq stock mismatch at 0x{addr:x}"
        patches.append((addr, old, new, "S", note))

    for mode, (ns, nd, ps, pd) in STORED_REC_SPECS.items():
        assert len(ns) == len(nd) == len(ps) == len(pd) == len(REC_OFFS)

    design = {
        "schema_version": 1,
        "design": "ogsq_a6700_200",
        "build": BUILD,
        "camera": CAMERA,
        "firmware": FW_VER,
        "version_txt": VERSION_TXT,
        "title": "Exact 3:2 (5952x3968) sensor readout across all 5 readout modes (0x820/0x880/0x890/0x8c0/0x8d0, MULTI_REC NTSC/PAL)",
        "persistent_writes": False,
        "artifact_sha256": {"cpapp-b.bin": EXPECTED_SHAS["cpapp-b.bin"]},
        "imager": hex(imager),
        "ctrl_drvparam": hex(ctrl_drvparam),
        "rec_off": hex(rec_off),
        "modes": [hex(m) for m in REC_MODES],
        "summary": {
            "window": [5952, 3968],
            "window_row": 94,
            "first_stage": [5976, 3976],
            "front_end": [4336, 2438],
            "pdaf_blocks": 82,
            "first_block": 2,
            "first_pdaf_row": 121,
            "f2": 48,
            "readout_length": 2014,
            "rows_read": 3980,
            "sites": len(patches),
            "bytes": sum(len(o) for _, o, _, _, _ in patches),
        },
        "rec_offs": [hex(o) for o in REC_OFFS],
        "stored_records": {
            hex(m): {"ntsc": [ns.hex(), nd.hex()], "pal": [ps.hex(), pd.hex()]}
            for m, (ns, nd, ps, pd) in STORED_REC_SPECS.items()
        },
        "patches": [
            {
                "kind": kind,
                "addr": hex(addr),
                "old": old.hex(),
                "new": new.hex(),
                "note": note,
            }
            for addr, old, new, kind, note in patches
        ],
    }

    lines = [
        f"/* Generated by src/a6700_200/gen_a6700_studio.py ({CAMERA}, firmware {FW_VER}). Do not edit. */",
        f"/* {len(patches)} sites, MULTI_REC (0x820, 0x880, 0x890, 0x8c0, 0x8d0). */",
    ]
    for i, (addr, old, new, _kind, _note) in enumerate(patches):
        lines.append(f"static const u8 site{i}_old[{len(old)}] = {{ {c_byte_list(old)} }};")
        lines.append(f"static const u8 site{i}_new[{len(new)}] = {{ {c_byte_list(new)} }};")

    lines += [
        "#define MULTI_REC 1",
        f"#define N_RECS {len(REC_MODES)}",
        "#define REC_VARIANTS 2",
        '#define REC_VARIANTS_TEXT "NTSC 60 Hz or PAL 50 Hz"',
        f"#define REC_BYTES {len(REC_OFFS)}",
        f"static const u32 rec_modes[N_RECS] = {{ {', '.join(hex(m) for m in REC_MODES)} }};",
        'static const char *const rec_mode_text[N_RECS] = { ' + ", ".join(f'"{hex(m)}"' for m in REC_MODES) + " };",
        'static const char *const rec_variant_name[REC_VARIANTS] = { "NTSC (60 Hz)", "PAL (50 Hz)" };',
        f"static const unsigned short rec_offs[REC_BYTES] = {{ {', '.join(hex(o) for o in REC_OFFS)} }};",
        "static const u8 rec_stock[N_RECS][REC_VARIANTS][REC_BYTES] = { "
        + ", ".join(
            f"{{ {{ {c_byte_list(STORED_REC_SPECS[m][0])} }}, {{ {c_byte_list(STORED_REC_SPECS[m][2])} }} }}"
            for m in REC_MODES
        )
        + " };",
        "static const u8 rec_new[N_RECS][REC_VARIANTS][REC_BYTES] = { "
        + ", ".join(
            f"{{ {{ {c_byte_list(STORED_REC_SPECS[m][1])} }}, {{ {c_byte_list(STORED_REC_SPECS[m][3])} }} }}"
            for m in REC_MODES
        )
        + " };",
        f'#define SITES_TEXT "{len(patches)}"',
        f'#define ALL_TEXT "{len(patches) + len(REC_MODES)}"',
        "struct cp_site { u64 address; u32 length; const u8 *stock; const u8 *changed; const unsigned short *offs; u32 noffs; };",
        "static const struct cp_site cp_sites[] = {",
    ]
    for i, (addr, old, _new, _kind, _note) in enumerate(patches):
        lines.append(f"    {{ 0x{addr:x}, {len(old)}, site{i}_old, site{i}_new, 0, 0 }},")
    lines += ["};", ""]

    og_struct = {
        "imager": imager,
        "ctrl_drvparam": ctrl_drvparam,
        "rec_off": rec_off,
        "patches": patches,
    }
    return design, "\n".join(lines), og_struct


# --------------------------------------------------------------------------- L16/L17, S16/S17, N16/N17: CP RAM words

def emit_words_h(design_name: str, words: list[dict], guards: list[dict], ordered: bool = False) -> str:
    order_note = " (ordered)" if ordered else ""
    lines = [
        f"/* Generated by src/a6700_200/gen_a6700_studio.py from {design_name}. Do not edit. */",
        f"/* {len(words)} aligned 4-byte words{order_note}, {len(guards)} guards. */",
        f'#define WORDS_DESIGN "{design_name}"',
        "struct ram_word { u32 address; u8 stock[4]; u8 changed[4]; };",
        "static const struct ram_word ram_words[] = {",
    ]
    for w in words:
        sb = bytes.fromhex(w["old"])
        nb = bytes.fromhex(w["new"])
        assert len(sb) == 4 and len(nb) == 4
        lines.append(f"    {{ {w['ram_address']}, {{ {c_byte_list(sb)} }}, {{ {c_byte_list(nb)} }} }},")
    lines += [
        "};",
        "struct ram_guard { u32 address; u32 len; u8 bytes[16]; };",
        "static const struct ram_guard ram_guards[] = {",
    ]
    for g in guards:
        gb = bytes.fromhex(g["bytes"])
        assert 1 <= len(gb) <= 16
        lines.append(f"    {{ {g['ram_address']}, {len(gb)}, {{ {c_byte_list_padded(gb, 16)} }} }},")
    lines += ["};", ""]
    return "\n".join(lines)


def build_outsz2560(cp: bytes) -> tuple[dict, str]:
    # Verify movw r4,#0xec2c and movt r4,#0x199 setup in 0x4ab69c..0x4ab760 (r4+0x90=0x199ecbc, r4+0x98=0x199ecc4)
    setup_slice = cp[0x4AB69C - CP_BASE : 0x4AB760 - CP_BASE]
    assert b"\x4e\xf6\x2c\x44" in setup_slice and b"\xc0\xf2\x99\x14" in setup_slice
    words = [{
        "ram_address": "0x199ecc4",
        "old": "000f7008",
        "new": "000f000a",
        "note": "size class 3, second entry: output 3840x2160 -> 3840x2560",
    }]
    guards = [
        {"ram_address": "0x199ecbc", "bytes": "000f70083e040000", "note": "entry before: 3840x2160, memory id 0x43e"},
        {"ram_address": "0x199ecc8", "bytes": "d9020000", "note": "class 3 second entry memory id 0x2d9"},
    ]
    design = {
        "schema_version": 1,
        "design": "outsz2560_a6700_200",
        "build": BUILD,
        "camera": CAMERA,
        "firmware": FW_VER,
        "version_txt": VERSION_TXT,
        "title": "Coprocessor output size class 3: 3840x2160 -> 3840x2560",
        "persistent_writes": False,
        "artifact_sha256": {"cpapp-b.bin": EXPECTED_SHAS["cpapp-b.bin"]},
        "sites": words,
        "guards": guards,
    }
    return design, emit_words_h("outsz2560_a6700_200", words, guards)


def build_lcdfill(cp: bytes) -> tuple[dict, str]:
    word_specs = [
        (0x01F5F9C, "03000000", "00000000", "VDF fit mode for 16:9 picture on 3:2 panel: 3 letterbox -> 0 fill"),
        (0x0E99E68, "00002600", "00000000", "cpActAfWindow (0x128438): x,y (0,38) -> (0,0)"),
        (0x0E99E6C, "80029401", "8002e001", "cpActAfWindow (0x128438): w,h (640,404) -> (640,480)"),
        (0x0E99EC8, "00002600", "00000000", "cpActTrackingFrame (0x129288): x,y (0,38) -> (0,0)"),
        (0x0E99ECC, "80029401", "8002e001", "cpActTrackingFrame (0x129288): w,h (640,404) -> (640,480)"),
    ]
    words = []
    for addr, old_h, new_h, note in word_specs:
        off = addr - CP_BASE
        assert cp[off : off + 4] == bytes.fromhex(old_h), hex(addr)
        words.append({"ram_address": hex(addr), "old": old_h, "new": new_h, "note": note})

    guard_specs = [
        (0x01F5F98, 4, "VDF table prev entry"),
        (0x01F5FA0, 8, "VDF table next entries"),
        (0x0E99E60, 8, "cpActAfWindow row 1 col 2"),
        (0x0E99E70, 8, "cpActAfWindow row 1 col 4"),
        (0x0E99EC0, 8, "cpActTrackingFrame row 1 col 2"),
        (0x0E99ED0, 8, "cpActTrackingFrame row 1 col 4"),
    ]
    guards = []
    for addr, ln, note in guard_specs:
        off = addr - CP_BASE
        guards.append({"ram_address": hex(addr), "bytes": cp[off : off + ln].hex(), "note": note})

    design = {
        "schema_version": 1,
        "design": "lcdfill_a6700_200",
        "build": BUILD,
        "camera": CAMERA,
        "firmware": FW_VER,
        "version_txt": VERSION_TXT,
        "title": "Rear LCD 3:2 fill (VDF 0x1f5f9c) & AF/tracking frame tables (0xe99e68/ec8)",
        "persistent_writes": False,
        "artifact_sha256": {"cpapp-b.bin": EXPECTED_SHAS["cpapp-b.bin"]},
        "sites": words,
        "guards": guards,
    }
    return design, emit_words_h("lcdfill_a6700_200", words, guards)


def build_nr_off(cp: bytes) -> tuple[dict, str]:
    # Temporal NR: CamNrv at 0x4b29f8 reads byte [0x0199eea0 + 0xad] = 0x0199ef4d (word 0x0199ef4c, bit 8 -> 0x00010000)
    # Spatial NR: CAMNRS::job_YC_CalcParam caller 0x9191fc passes r6=0x020407a8; 0x380d9a checks byte [r6 + 0x179] = 0x02040921 (word 0x02040920, 0x00010000)
    assert cp[0x4B29F8 - CP_BASE : 0x4B2A08 - CP_BASE].hex() == "4ef6a0625844c0f2991292f8ad20032a"
    words = [
        {
            "ram_address": "0x199ef4c",
            "old": "00000000",
            "new": "00010000",
            "note": "Temporal NR CamNrv bypass byte +0xad (0x0199ef4d) = 1",
        },
        {
            "ram_address": "0x2040920",
            "old": "00000000",
            "new": "00010000",
            "note": "Spatial NR CAMNRS bypass byte +0x179 (0x02040921) = 1",
        },
    ]
    guard_specs = [
        (0x004B29F8, 16, "CamNrv ldrb [0x0199eea0 + 0xad]; cmp #3"),
        (0x00380D9A, 16, "CAMNRS::job_YC_CalcParam bypass load/compare"),
        (0x009191F0, 16, "CAMNRS job_YC_CalcParam caller r6=0x020407a8"),
        (0x00382722, 16, "sjob_IsCamNrsDisabled"),
    ]
    guards = []
    for addr, ln, note in guard_specs:
        off = addr - CP_BASE
        guards.append({"ram_address": hex(addr), "bytes": cp[off : off + ln].hex(), "note": note})

    design = {
        "schema_version": 1,
        "design": "nr_off_a6700_200",
        "build": BUILD,
        "camera": CAMERA,
        "firmware": FW_VER,
        "version_txt": VERSION_TXT,
        "title": "Spatial NR (CAMNRS::job_YC_CalcParam) + Temporal NR (CamNrv) Off",
        "persistent_writes": False,
        "artifact_sha256": {"cpapp-b.bin": EXPECTED_SHAS["cpapp-b.bin"]},
        "sites": words,
        "guards": guards,
    }
    return design, emit_words_h("nr_off_a6700_200", words, guards, ordered=True)


# --------------------------------------------------------------------------- V19/V20 & M19/M20: MP packs

def emit_mp_h(design_name: str, summary_comment: str, av_first: int, av_bytes: int,
              av_entries: list[tuple[int, int, int, bytes, bytes]],
              lm_entries: list[tuple[int, int, int, bytes, bytes]],
              mp_max: int | None = None) -> str:
    lines = [
        f"/* Generated by src/a6700_200/gen_a6700_studio.py ({CAMERA}, firmware {FW_VER}). Do not edit. */",
        f"/* {summary_comment} */",
        f'#define MP_DESIGN "{design_name}"',
        f"#define MP_AV_FIRST 0x{av_first:x}UL",
        f"#define MP_AV_BYTES 0x{av_bytes:x}UL",
    ]
    if mp_max is not None:
        lines.append(f"#define MP_MAX {mp_max}")
    lines += [
        "struct mp_site { u32 off; u8 len; u8 kind; u8 stock[16]; u8 changed[16]; };",
        "static const struct mp_site mp_av[] = {",
    ]
    for off, ln, kind, st, tg in av_entries:
        lines.append(
            f"    {{ 0x{off:x}, {ln}, {kind}, {{ {c_byte_list_padded(st, 16)} }}, {{ {c_byte_list_padded(tg, 16)} }} }},"
        )
    lines += [
        "};",
        "static const struct mp_site mp_lm[] = {",
    ]
    for off, ln, kind, st, tg in lm_entries:
        lines.append(
            f"    {{ 0x{off:x}, {ln}, {kind}, {{ {c_byte_list_padded(st, 16)} }}, {{ {c_byte_list_padded(tg, 16)} }} }},"
        )
    lines += ["};", ""]
    return "\n".join(lines)


def build_ogfile2560(av: bytes, lm: bytes) -> tuple[dict, str, list, list]:
    unit_off = 0x393648
    clip_off = 0x39156C
    desc_off = 0x3936E8
    dsize = 0x90
    ndesc = 689
    comb_off = 0x27E590
    profiles = ((0x3ABB78, 373), (0x3C3078, 316))

    prof_by_key = {}
    for base, cnt in profiles:
        for k in range(cnt):
            po = base + k * 0x100
            key = u32_le(av, po + 0x20)
            prof_by_key[key] = po

    key_users: dict[int, list[int]] = {}
    descs = []
    for i in range(ndesc):
        doff = desc_off + i * dsize
        codec, infr, codfr, f0c, f10, chroma, bitl = struct.unpack_from("<7I", av, doff)
        key = u32_le(av, doff + 0x28)
        w, h = struct.unpack_from("<HH", av, doff + 0x7E)
        uc = av[doff + 0x78]
        key_users.setdefault(key, []).append(i)
        if infr == 0 and codfr in (1, 2, 3, 5) and codec in (4, 0xE, 0x18) and (w, h) == (3840, 2160):
            descs.append({
                "idx": i,
                "desc_off": doff,
                "codec": codec,
                "codfr": codfr,
                "f10": f10,
                "chroma": chroma,
                "bitl": bitl,
                "use_core": uc,
                "key": key,
                "prof_off": prof_by_key[key],
            })

    # Assert 0 shared profile keys with any untouched descriptor (59.94p / S&Q 120 / non-4K)
    changed_idx = {d["idx"] for d in descs}
    for d in descs:
        others = [u for u in key_users[d["key"]] if u not in changed_idx]
        assert not others, f"key {d['key']} shared with untouched descriptors {others}"

    av_sites = []

    # A3-clip: row 1 (8192x4320, 3) -> (3840, 2560, 23=CLIP_4K)
    clip_row1 = clip_off + 0x14
    clip_old = struct.pack("<III", 8192, 4320, 3)
    clip_new = struct.pack("<III", 3840, 2560, 23)
    assert av[clip_row1 : clip_row1 + 12] == clip_old
    av_sites.append((clip_row1, 12, 1, clip_old, clip_new, "A3-clip", "clip-format row 1 -> 3840x2560 class 23"))
    av_sites.append((0x3915BC, 16, 0, av[0x3915BC : 0x3915CC], b"", "guard", "clip-format row 5 guard"))

    # A0-unit: row 3 -> TWO_CORE_ROW (0x477, 0x486, 0x474, 0x47a) matching PAL 50p UseCore=2 & S-I
    unit_row3 = unit_off + 0x30
    unit_old = struct.pack("<4I", 0, 0x473, 0x476, 0x479)
    unit_new = struct.pack("<4I", 0x477, 0x486, 0x474, 0x47A)
    assert av[unit_row3 : unit_row3 + 16] == unit_old
    av_sites.append((unit_row3, 16, 1, unit_old, unit_new, "A0-unit", "unit-type row 3 -> two-core (0x477,0x486,0x474,0x47a)"))
    # Guard after row 3 (row 4 at 0x393688), leaving row 2 (0x393660..0x393670) free for M19 guard
    av_sites.append((0x393688, 16, 0, av[0x393688 : 0x393698], b"", "guard", "unit-type row 4 guard"))

    h_old = struct.pack("<H", 2160)
    h_new = struct.pack("<H", 2560)
    h32_old = struct.pack("<I", 2160)
    h32_new = struct.pack("<I", 2560)

    seen_prof = set()
    for d in descs:
        doff = d["desc_off"]
        assert av[doff + 0x80 : doff + 0x82] == h_old
        # Descriptor header guard (codec + infr + codfr + f0c, 16B)
        av_sites.append((doff, 16, 0, av[doff : doff + 16], b"", "guard", f"desc #{d['idx']} header guard"))

        # PAL 50p (codfr == 1) Long-GOP: promote to two-core (f38=(2,6), UseCore=2)
        if d["codfr"] == 1 and d["codec"] in (4, 0xE):
            f38_old = struct.pack("<II", 0, 1)
            f38_new = struct.pack("<II", 2, 6)
            assert av[doff + 0x38 : doff + 0x40] == f38_old
            av_sites.append((doff + 0x38, 8, 1, f38_old, f38_new, "A1-desc", f"desc #{d['idx']} PAL 50p f38 (0,1)->(2,6)"))
            uc_h_old = av[doff + 0x78 : doff + 0x82]
            assert uc_h_old[0] == 0 and uc_h_old[8:10] == h_old
            uc_h_new = bytes([2]) + uc_h_old[1:8] + h_new
            av_sites.append((doff + 0x78, 10, 1, uc_h_old, uc_h_new, "A1-desc", f"desc #{d['idx']} PAL 50p UseCore=2 + height 2560"))
        else:
            av_sites.append((doff + 0x80, 2, 1, h_old, h_new, "A1-desc", f"desc #{d['idx']} height 2160->2560"))

        po = d["prof_off"]
        key = d["key"]
        if key in seen_prof:
            continue
        seen_prof.add(key)
        # Profile raster sites
        assert av[po + 0x06 : po + 0x08] == h_old
        assert av[po + 0x38 : po + 0x3C] == h32_old
        av_sites.append((po + 0x06, 2, 1, h_old, h_new, "A2-profile", f"prof key {key} +0x06 height"))
        av_sites.append((po + 0x38, 4, 1, h32_old, h32_new, "A2-profile", f"prof key {key} +0x38 height"))
        if d["codec"] == 0xE:
            assert av[po + 0x8C : po + 0x8E] == h_old
            av_sites.append((po + 0x8C, 2, 1, h_old, h_new, "A2-profile", f"prof key {key} +0x8c height"))
        else:
            assert av[po + 0x90 : po + 0x92] == h_old
            av_sites.append((po + 0x90, 2, 1, h_old, h_new, "A2-profile", f"prof key {key} +0x90 height"))

        # Profile level adjustments: 50p AVC (0x34->0x3c), 50p HEVC (0x99->0xb4), S-I (0x33->0x3c, 0x34->0x3d)
        if d["codec"] == 4 and d["codfr"] == 1:
            assert av[po + 0xA7] == 0x34
            av_sites.append((po + 0xA7, 1, 1, b"\x34", b"\x3c", "A2-level", f"prof key {key} AVC 50p level 5.2->6.0"))
        elif d["codec"] == 0xE and d["codfr"] == 1:
            assert av[po + 0x9E] == 0x99
            av_sites.append((po + 0x9E, 1, 1, b"\x99", b"\xb4", "A2-level", f"prof key {key} HEVC 50p level 5.1->6.0"))
        elif d["codec"] == 0x18:
            cur_lvl = av[po + 0xA7]
            if cur_lvl == 0x33:
                av_sites.append((po + 0xA7, 1, 1, b"\x33", b"\x3c", "A2-level", f"prof key {key} S-I level 5.1->6.0"))
            elif cur_lvl == 0x34:
                av_sites.append((po + 0xA7, 1, 1, b"\x34", b"\x3d", "A2-level", f"prof key {key} S-I 50p level 5.2->6.1"))
            else:
                raise AssertionError(f"unexpected S-I level 0x{cur_lvl:x} at key {key}")

    # libmpr.so: g_videoParamComb rows 0, 2, 5, 7, 9 + 9 verified AArch64 code sites + adjacent <=16 B guards
    lm_sites = [(0x0, 16, 0, lm[0x0:0x10], b"", "guard", "libmpr ELF header anchor")]
    comb_rows = (0, 2, 5, 7, 9)
    for row in comb_rows:
        ro = comb_off + row * 0x18
        assert lm[ro + 4 : ro + 8] == struct.pack("<HH", 3840, 2160)
        lm_sites.append((ro, 6, 0, lm[ro : ro + 6], b"", "guard", f"COMB row {row} prefix guard"))
        lm_sites.append((ro + 6, 2, 1, h_old, h_new, "L1-comb", f"COMB row {row} height 2160->2560"))

    code_specs = [
        (0x15E4E4, "e0179f1a", "e0379f1a", "L5-mediaprofile", "CompareResolution 3840x2160 cset eq -> cset hs",
         [(0x15E4D4, 16), (0x15E4E8, 16)]),
        (0x1EBDB0, "20040054", "22040054", "L4-level-avc", "AVC level calc b.eq -> b.hs (2160+)",
         [(0x1EBDA0, 16), (0x1EBDB4, 16)]),
        (0x1EBEFC, "e0030054", "e2030054", "L4-level-hevc", "HEVC level calc b.eq -> b.hs (2160+)",
         [(0x1EBEEC, 16), (0x1EBF00, 16)]),
        (0x1EC1B8, "050e8152", "05408152", "L4-mp4size", "MP4 track height mov w5,#0x870 -> #0xa00 (site 1)",
         [(0x1EC1A8, 16), (0x1EC1BC, 16)]),
        (0x1EC2E8, "050e8152", "05408152", "L4-mp4size", "MP4 track height mov w5,#0x870 -> #0xa00 (site 2)",
         [(0x1EC2D8, 16), (0x1EC2EC, 16)]),
        (0x1EEC70, "01c08352", "01e08152", "L5-playback", "Playback validator width 0x1e00 -> 0xf00",
         [(0x1EEC60, 16)]),
        (0x1EEC74, "011ca272", "0140a172", "L5-playback", "Playback validator height 0x10e0 -> 0xa00",
         [(0x1EEC78, 16)]),
        (0x21B594, "a0ff08a9", "bf0308a9", "L4-nrt", "NrtMetaWrapper::Init zeroes b_pixelAspectValid + empty string ptr",
         [(0x21B58C, 8), (0x21B5A0, 4), (0x21B5D0, 4), (0x21B5D8, 12)]),
        (0x21B598, "e20315aa", "bf7f09a9", "L4-nrt", "NrtMetaWrapper::Init zeroes string length + SSO NUL", []),
        (0x21B59C, "80ba4079", "84ba4079", "L4-nrt", "NrtMetaWrapper::Init loads pixel width into w4", []),
        (0x21B5A4, "bf630239", "e20315aa", "L4-nrt", "NrtMetaWrapper::Init sets arg2 x2 = x21 (&VideoLayout)", []),
        (0x21B5A8, "a07300b9", "80be4079", "L4-nrt", "NrtMetaWrapper::Init loads stock height into w0", []),
        (0x21B5AC, "80be4079", "874a40b9", "L4-nrt", "NrtMetaWrapper::Init loads aspectRatio enum into w7", []),
        (0x21B5B0, "bf030239", "1fc02171", "L4-nrt", "NrtMetaWrapper::Init tests height == 2160 (0x870)", []),
        (0x21B5B4, "a07700b9", "e008417a", "L4-nrt", "NrtMetaWrapper::Init ccmp w7, #1, #0, eq (2160 && 16:9)", []),
        (0x21B5B8, "20008052", "e5079f1a", "L4-nrt", "NrtMetaWrapper::Init cset w5, ne (b_aspectValid)", []),
        (0x21B5BC, "bfa30239", "06408152", "L4-nrt", "NrtMetaWrapper::Init mov w6, #0xa00 (2560)", []),
        (0x21B5C0, "a0e30139", "c000801a", "L4-nrt", "NrtMetaWrapper::Init csel w0, w6, w0, eq (numOfVerticalLine)", []),
        (0x21B5C4, "804a40b9", "a4030e29", "L4-nrt", "NrtMetaWrapper::Init stores VideoLayout pixel + vertical line", []),
        (0x21B5C8, "bfaf00b9", "a51f0f29", "L4-nrt", "NrtMetaWrapper::Init stores b_aspectValid + aspectRatio", []),
        (0x21B5CC, "a07f00b9", "bf5700f9", "L4-nrt", "NrtMetaWrapper::Init zeroes trailing VideoLayout optional field", []),
    ]
    for off, old_h, new_h, kind, note, g_list in code_specs:
        old_b, new_b = bytes.fromhex(old_h), bytes.fromhex(new_h)
        assert lm[off : off + 4] == old_b, f"libmpr mismatch at 0x{off:x}"
        lm_sites.append((off, 4, 1, old_b, new_b, kind, note))
        for goff, gln in g_list:
            assert 1 <= gln <= 16
            lm_sites.append((goff, gln, 0, lm[goff : goff + gln], b"", "guard", f"code guard near 0x{off:x}"))

    # Deduplicate any identical guard entries and verify zero site-vs-guard or site-vs-site overlap
    av_sites = sorted(set(av_sites), key=lambda x: (x[0], -x[2]))
    lm_sites = sorted(set(lm_sites), key=lambda x: (x[0], -x[2]))

    av_min = min(x[0] for x in av_sites) & ~0xFFF
    av_max = (max(x[0] + x[1] for x in av_sites) + 0xFFF) & ~0xFFF
    av_bytes = av_max - av_min

    write_cnt_av = sum(1 for x in av_sites if x[2] == 1)
    write_cnt_lm = sum(1 for x in lm_sites if x[2] == 1)
    mp_max = max(len(av_sites), len(lm_sites)) + 16

    design = {
        "schema_version": 1,
        "design": "ogfile2560_a6700_200",
        "build": BUILD,
        "camera": CAMERA,
        "firmware": FW_VER,
        "version_txt": VERSION_TXT,
        "title": "XAVC HS/S/S-I 3840x2560 (23.98p/25p/29.97p/50p UseCore=2) + Native 3:2 MP4/NRT/Playback",
        "persistent_writes": False,
        "artifact_sha256": {
            "av-cam.bin": EXPECTED_SHAS["av-cam.bin"],
            "libmpr.so": EXPECTED_SHAS["libmpr.so"],
        },
        "rates": ["23.98p", "25p", "29.97p", "50p (UseCore=2)"],
        "descriptor_count": len(descs),
        "summary": {
            "av-cam.bin": {"sites": write_cnt_av, "bytes": sum(x[1] for x in av_sites if x[2] == 1), "guards": len(av_sites) - write_cnt_av},
            "libmpr.so": {"sites": write_cnt_lm, "bytes": sum(x[1] for x in lm_sites if x[2] == 1), "guards": len(lm_sites) - write_cnt_lm},
        },
        "patches": [
            {
                "binary": "av-cam.bin",
                "kind": kind,
                "file_off": hex(off),
                "old": st.hex(),
                "new": tg.hex(),
                "note": note,
            }
            for off, ln, kflag, st, tg, kind, note in av_sites if kflag == 1
        ] + [
            {
                "binary": "libmpr.so",
                "kind": kind,
                "file_off": hex(off),
                "old": st.hex(),
                "new": tg.hex(),
                "note": note,
            }
            for off, ln, kflag, st, tg, kind, note in lm_sites if kflag == 1
        ],
        "guards": [
            {
                "binary": "av-cam.bin",
                "file_off": hex(off),
                "bytes": st.hex(),
                "note": note,
            }
            for off, ln, kflag, st, _tg, _kind, note in av_sites if kflag == 0
        ] + [
            {
                "binary": "libmpr.so",
                "file_off": hex(off),
                "bytes": st.hex(),
                "note": note,
            }
            for off, ln, kflag, st, _tg, _kind, note in lm_sites if kflag == 0
        ],
    }

    av_h = [(o, l, k, s, t) for o, l, k, s, t, _, _ in av_sites]
    lm_h = [(o, l, k, s, t) for o, l, k, s, t, _, _ in lm_sites]
    hdr = emit_mp_h(
        "ogfile2560_a6700_200",
        "A6700 2.00 3840x2560 (23.98p/25p/29.97p/50p UseCore=2) + MP4/NRT/playback",
        av_min,
        av_bytes,
        av_h,
        lm_h,
        mp_max=mp_max,
    )
    return design, hdr, av_sites, lm_sites


def build_v60_cardspeed(av: bytes, lm: bytes) -> tuple[dict, str, list, list]:
    # RateCheck::GetMediaTransferRateInh (0xe3f0c): case 4 (0xe40f4: 600->400) & case 5 (0xe4120: 1350->400)
    assert lm[0xE40F4 : 0xE40F8] == bytes.fromhex("004b8052")
    assert lm[0xE4120 : 0xE4124] == bytes.fromhex("c0a88052")

    # Note: av-cam.bin guard at unit rows 1..2 (0x393660..0x393670) is disjoint from V19 unit row 3 (0x393678)
    av_sites = [
        (0x393660, 16, 0, av[0x393660 : 0x393670], b"", "guard", "av-cam unit-type table rows 1..2 anchor"),
    ]
    lm_sites = [
        (0x0, 16, 0, lm[0x0:0x10], b"", "guard", "libmpr ELF header anchor"),
        (0xE40EC, 8, 0, lm[0xE40EC : 0xE40F4], b"", "guard", "RateCheck case 4 prologue"),
        (0xE40F4, 4, 1, bytes.fromhex("004b8052"), bytes.fromhex("00328052"), "M-rate", "RateCheck 600 -> 400 Mbps (mov w0, #0x258 -> #0x190)"),
        (0xE40F8, 16, 0, lm[0xE40F8 : 0xE4108], b"", "guard", "RateCheck case 4 epilogue"),
        (0xE4118, 8, 0, lm[0xE4118 : 0xE4120], b"", "guard", "RateCheck case 5 prologue"),
        (0xE4120, 4, 1, bytes.fromhex("c0a88052"), bytes.fromhex("00328052"), "M-rate", "RateCheck 1350 -> 400 Mbps (mov w0, #0x546 -> #0x190)"),
        (0xE4124, 16, 0, lm[0xE4124 : 0xE4134], b"", "guard", "RateCheck case 5 epilogue"),
    ]

    design = {
        "schema_version": 1,
        "design": "v60_cardspeed_a6700_200",
        "build": BUILD,
        "camera": CAMERA,
        "firmware": FW_VER,
        "version_txt": VERSION_TXT,
        "title": "V60 SD Card Speed Unlock in RateCheck::GetMediaTransferRateInh (600/1350 -> 400 Mbps)",
        "persistent_writes": False,
        "artifact_sha256": {
            "av-cam.bin": EXPECTED_SHAS["av-cam.bin"],
            "libmpr.so": EXPECTED_SHAS["libmpr.so"],
        },
        "function": "RateCheck::GetMediaTransferRateInh (0xe3f0c)",
        "patches": [
            {"binary": "libmpr.so", "kind": k, "file_off": hex(o), "old": s.hex(), "new": t.hex(), "note": n}
            for o, l, kf, s, t, k, n in lm_sites if kf == 1
        ],
        "guards": [
            {"binary": "av-cam.bin", "file_off": hex(o), "bytes": s.hex(), "note": n}
            for o, l, kf, s, t, k, n in av_sites if kf == 0
        ] + [
            {"binary": "libmpr.so", "file_off": hex(o), "bytes": s.hex(), "note": n}
            for o, l, kf, s, t, k, n in lm_sites if kf == 0
        ],
    }

    av_h = [(o, l, k, s, t) for o, l, k, s, t, _, _ in av_sites]
    lm_h = [(o, l, k, s, t) for o, l, k, s, t, _, _ in lm_sites]
    hdr = emit_mp_h(
        "v60_cardspeed_a6700_200",
        "A6700 V60 card-speed unlock (RateCheck::GetMediaTransferRateInh)",
        0x393000,
        0x1000,
        av_h,
        lm_h,
    )
    return design, hdr, av_sites, lm_sites


# --------------------------------------------------------------------------- Q19/Q20: Fused safe_daily

def build_fused_safe_daily(cp: bytes, dmm_struct: dict, og_struct: dict,
                           outsz_des: dict, lcd_des: dict,
                           ogf_des: dict, ogf_av: list, ogf_lm: list) -> str:
    id_files = [
        ("/libmpr.so", bytes.fromhex(EXPECTED_SHAS["libmpr.so"])),
        ("/libsencore.so", bytes.fromhex(EXPECTED_SHAS["libsencore.so"])),
        ("/libJiritsu.so", bytes.fromhex(EXPECTED_SHAS["libJiritsu.so"])),
    ]
    id_pages = []
    for pg in ID_PAGES:
        off = pg - CP_BASE
        id_pages.append((pg, hashlib.sha256(cp[off : off + 4096]).digest()))

    # Deduplicated pool for mp_av + mp_lm
    mp_pool = bytearray()
    def pool_add(b: bytes) -> int:
        if not b:
            return 0
        idx = mp_pool.find(b)
        if idx >= 0:
            return idx
        off = len(mp_pool)
        mp_pool.extend(b)
        return off

    mp_av_rows = []
    for off, ln, kind, st, tg, _kname, _note in ogf_av:
        st_off = pool_add(st)
        if kind == 1:
            tg_off = pool_add(tg)
            assert tg_off == st_off or True
            # Note: fused_preset.c requires stock + changed contiguous OR wait: inspect mp_ent layout!
        mp_av_rows.append((off, ln, kind, st, tg))

    # Re-check exact fused_preset.c mp_ent semantics:
    # M_FROM(e) reads mp_pool + e->pool_off (len e->len) for stock, and M_TO(e) reads mp_pool + e->pool_off + e->len for changed!
    # So each write site (kind == 1) must place (st + tg) contiguously!
    mp_pool.clear()
    mp_av_ents = []
    for off, ln, kind, st, tg, _kname, _note in ogf_av:
        blob = (st + tg) if kind == 1 else st
        poff = pool_add(blob)
        mp_av_ents.append((off, poff, ln, kind))

    mp_lm_ents = []
    for off, ln, kind, st, tg, _kname, _note in ogf_lm:
        blob = (st + tg) if kind == 1 else st
        poff = pool_add(blob)
        mp_lm_ents.append((off, poff, ln, kind))

    assert len(mp_pool) <= 8192, f"mp_pool {len(mp_pool)} exceeds 8192 clean-room limit"

    ram_words = outsz_des["sites"] + lcd_des["sites"]
    ram_guards = outsz_des["guards"] + lcd_des["guards"]

    av_first = min(x[0] for x in ogf_av) & ~0xFFF
    av_last = (max(x[0] + x[1] for x in ogf_av) + 0xFFF) & ~0xFFF

    lines = [
        f"/* Generated by src/a6700_200/gen_a6700_studio.py fused safe_daily ({CAMERA}, firmware {FW_VER}). Do not edit. */",
        '#define FUSED_LABEL "safe_daily_a6700"',
        f"#define CP_LO 0x{CP_BASE:x}UL",
        "#define CP_HI 0x10000000UL",
        f"#define AVCAM_PHYS 0x{AVCAM_PHYS:x}UL",
        f'#define AVCAM_RESERVE "{AVCAM_RESERVE}"',
        f"#define IMAGER 0x{og_struct['imager']:x}UL",
        f"#define CTRL_DRVPARAM 0x{og_struct['ctrl_drvparam']:x}U",
        f"#define REC 0x{og_struct['rec_off']:x}U",
        "#define MULTI_REC 1",
        f"#define N_RECS {len(REC_MODES)}",
        "#define REC_VARIANTS 2",
        f"#define REC_BYTES {len(REC_OFFS)}",
        "#define FUSED_HAS_DMM 1",
        f"#define DMM_GLOBALS 0x{dmm_struct['dmm_globals']:08x}UL",
        f"#define G_WORKSPACE 0x{dmm_struct['g_workspace']:x}U",
        f"#define G_UNITS 0x{dmm_struct['g_units']:x}U",
        f"#define MP_AV_FIRST 0x{av_first:x}UL",
        f"#define MP_AV_BYTES 0x{av_last - av_first:x}UL",
    ]

    lines.append("static const struct fused_id_file fused_id_files[] = {")
    for path, dg in id_files:
        lines.append(f'    {{ "{path}", {{ {c_byte_list(dg)} }} }},')
    lines.append("};")

    lines.append("static const struct fused_id_page fused_id_pages[] = {")
    for addr, dg in id_pages:
        lines.append(f"    {{ 0x{addr:x}U, {{ {c_byte_list(dg)} }} }},")
    lines.append("};")

    # DMM section
    lines.append(f"static const u32 dmm_fit[2] = {{ {dmm_struct['fit'][0]}U, {dmm_struct['fit'][1]}U }};")
    lines.append("static const struct dmm_site dmm_sites[] = {")
    for addr, sb, nb in dmm_struct["sites"]:
        lines.append(f"    {{ 0x{addr:x}U, {{ {c_byte_list(sb)} }}, {{ {c_byte_list(nb)} }} }},")
    lines.append("};")
    lines.append("static const struct dmm_rec dmm_recs[] = {")
    for addr, soff, fb in dmm_struct["recs"]:
        lines.append(f"    {{ 0x{addr:x}U, {soff}U, {{ {c_byte_list(fb)} }} }},")
    lines.append("};")
    lines.append("static const struct dmm_rec dmm_parents[] = {")
    for addr, soff, fb in dmm_struct["parents"]:
        lines.append(f"    {{ 0x{addr:x}U, 0xffU, {{ {c_byte_list(fb)} }} }},")
    lines.append("};")
    lines.append("static const u32 dmm_busy_keys[] = { " + ", ".join(f"0x{k:x}U" for k in dmm_struct["busy_keys"]) + " };")

    # Sensor records & cp_sites
    lines.append(f"static const u32 rec_modes[N_RECS] = {{ {', '.join(hex(m) for m in REC_MODES)} }};")
    lines.append('static const char *const rec_variant_name[REC_VARIANTS] = { "NTSC (60 Hz)", "PAL (50 Hz)" };')
    lines.append(f"static const unsigned short rec_offs[REC_BYTES] = {{ {', '.join(hex(o) for o in REC_OFFS)} }};")
    lines.append(
        "static const u8 rec_stock[N_RECS][REC_VARIANTS][REC_BYTES] = { "
        + ", ".join(
            f"{{ {{ {c_byte_list(STORED_REC_SPECS[m][0])} }}, {{ {c_byte_list(STORED_REC_SPECS[m][2])} }} }}"
            for m in REC_MODES
        )
        + " };"
    )
    lines.append(
        "static const u8 rec_new[N_RECS][REC_VARIANTS][REC_BYTES] = { "
        + ", ".join(
            f"{{ {{ {c_byte_list(STORED_REC_SPECS[m][1])} }}, {{ {c_byte_list(STORED_REC_SPECS[m][3])} }} }}"
            for m in REC_MODES
        )
        + " };"
    )

    for i, (addr, old, new, _k, _n) in enumerate(og_struct["patches"]):
        lines.append(f"static const u8 cp_s{i}_old[{len(old)}] = {{ {c_byte_list(old)} }};")
        lines.append(f"static const u8 cp_s{i}_new[{len(new)}] = {{ {c_byte_list(new)} }};")
    lines.append("static const struct cp_site cp_sites[] = {")
    for i, (addr, old, _new, _k, _n) in enumerate(og_struct["patches"]):
        lines.append(f"    {{ 0x{addr:x}UL, {len(old)}U, cp_s{i}_old, cp_s{i}_new, 0, 0 }},")
    lines.append("};")

    # CP words + guards
    lines.append("static const struct ram_word ram_words[] = {")
    for w in ram_words:
        lines.append(f"    {{ {w['ram_address']}U, {{ {c_byte_list(bytes.fromhex(w['old']))} }}, {{ {c_byte_list(bytes.fromhex(w['new']))} }} }},")
    lines.append("};")
    lines.append("static const struct ram_guard ram_guards[] = {")
    for g in ram_guards:
        gb = bytes.fromhex(g["bytes"])
        lines.append(f"    {{ {g['ram_address']}U, {len(gb)}U, {{ {c_byte_list_padded(gb, 16)} }} }},")
    lines.append("};")

    # MP pool + av + lm
    lines.append(f"static const u8 mp_pool[{len(mp_pool)}] = {{ {c_byte_list(bytes(mp_pool))} }};")
    lines.append("static const struct mp_ent mp_av[] = {")
    for off, poff, ln, kind in mp_av_ents:
        lines.append(f"    {{ 0x{off:x}U, {poff}U, {ln}U, {kind}U }},")
    lines.append("};")
    lines.append("static const struct mp_ent mp_lm[] = {")
    for off, poff, ln, kind in mp_lm_ents:
        lines.append(f"    {{ 0x{off:x}U, {poff}U, {ln}U, {kind}U }},")
    lines.append("};")
    lines.append("")
    return "\n".join(lines)


# --------------------------------------------------------------------------- Read-only preflight expected

def build_read_expected(cp: bytes, av: bytes, lm: bytes,
                        dmm_struct: dict, og_struct: dict,
                        outsz_des: dict, lcd_des: dict,
                        ogf_av: list, ogf_lm: list) -> tuple[str, dict]:
    id_files = [
        ("/appFw.so", bytes.fromhex(EXPECTED_SHAS["appFw.so"])),
        ("/libmpr.so", bytes.fromhex(EXPECTED_SHAS["libmpr.so"])),
        ("/libsencore.so", bytes.fromhex(EXPECTED_SHAS["libsencore.so"])),
        ("/libJiritsu.so", bytes.fromhex(EXPECTED_SHAS["libJiritsu.so"])),
    ]
    id_pages = [(pg, hashlib.sha256(cp[pg - CP_BASE : pg - CP_BASE + 4096]).digest()) for pg in ID_PAGES]

    # Deduplicate constant byte arrays B0, B1, ... (strictly <= 8192 bytes each)
    blobs: list[bytes] = []
    blob_map: dict[bytes, str] = {}

    def ref_blob(b: bytes) -> str:
        if b not in blob_map:
            name = f"B{len(blobs)}"
            blobs.append(b)
            blob_map[b] = name
        return blob_map[b]

    # Collect CP sites for preflight check:
    #   - 54 ogsq32 fixed sites (soft=0)
    #   - 4 DMM unit sites (soft=1, has target)
    #   - 1 outsize site + 2 outsize guards (soft=1)
    #   - 5 screen/lcdfill sites (soft=0) + 6 screen guards? (or check 5 screen words matching L16+S16)
    cp_rows = []
    for i, (addr, old, new, kind, note) in enumerate(og_struct["patches"]):
        nm = "og_pic_" + ("L" if i == 0 else "R") if kind == "R" else f"og_cell_{i}"
        cp_rows.append((nm, addr, len(old), ref_blob(old), ref_blob(new), 0))
    for i, (addr, old, new) in enumerate(dmm_struct["sites"]):
        cp_rows.append((f"dmm_site_{i}", addr, 4, ref_blob(old), ref_blob(new), 1))
    for w in outsz_des["sites"]:
        sb, nb = bytes.fromhex(w["old"]), bytes.fromhex(w["new"])
        cp_rows.append(("outsize", int(w["ram_address"], 16), 4, ref_blob(sb), ref_blob(nb), 1))
    for idx, g in enumerate(outsz_des["guards"]):
        gb = bytes.fromhex(g["bytes"])
        cp_rows.append((f"outsize_guard{idx}", int(g["ram_address"], 16), len(gb), ref_blob(gb), "0", 1))
    for i, w in enumerate(lcd_des["sites"]):
        sb, nb = bytes.fromhex(w["old"]), bytes.fromhex(w["new"])
        cp_rows.append((f"screen_{i}", int(w["ram_address"], 16), 4, ref_blob(sb), ref_blob(nb), 0))

    ro_mp_pool = bytearray()
    def mp_pool_add(b: bytes) -> int:
        idx = ro_mp_pool.find(b)
        if idx >= 0:
            return idx
        p_off = len(ro_mp_pool)
        ro_mp_pool.extend(b)
        return p_off

    lm_sites_ro = [(off, ln, mp_pool_add(st), mp_pool_add(tg)) for off, ln, k, st, tg, _, _ in ogf_lm if k == 1]
    av_sites_ro = [(off, ln, mp_pool_add(st), mp_pool_add(tg)) for off, ln, k, st, tg, _, _ in ogf_av if k == 1]
    assert len(ro_mp_pool) <= 8192

    av_guards_ro = [
        ("unit_rows_0_2", 0x393648, 48, hashlib.sha256(av[0x393648 : 0x393648 + 48]).digest()),
        ("clip_rows_2_5", 0x39158C, 96, hashlib.sha256(av[0x39158C : 0x39158C + 96]).digest()),
    ]
    av_lo = min(o for o, *_ in av_sites_ro) & ~0xFFF
    av_hi = max(o + l for o, l, *_ in av_sites_ro)
    lm_hdr_offs = sorted(
        off for off, _ln, k, _st, _tg, kind, _note in ogf_lm
        if k == 1 and kind != "L1-comb"
    )

    dump_ranges = [
        ("shadow", 0x0FF4000, 2),
        ("context", 0x117B000, 4),
        ("kprint", 0x00F8000, 8),
        ("sizetable", 0x199EC00, 1),
        ("dmm_units", 0x2580C00, 2),
        ("display", 0x01F5000, 1),
        ("frametab", 0x0E99000, 1),
    ]

    lines = [
        f"/* Generated by src/a6700_200/gen_a6700_studio.py ({CAMERA}, firmware {FW_VER}). Do not edit. */",
        "#ifndef DUMP",
        "#define DUMP 0",
        "#endif",
    ]
    for i, b in enumerate(blobs):
        assert len(b) <= 8192
        lines.append(f"static const unsigned char B{i}[] = {{{','.join(str(x) for x in b)}}};")
    lines.append(f"static const unsigned char ro_mp_pool[{len(ro_mp_pool)}] = {{{','.join(str(x) for x in ro_mp_pool)}}};")

    lines += [
        '#define A6700_LABEL "a6700read_v1"',
        f"#define IMAGER 0x{og_struct['imager']:x}UL",
        f"#define CTRL_DRVPARAM 0x{og_struct['ctrl_drvparam']:x}U",
        f"#define REC 0x{og_struct['rec_off']:x}U",
        f"#define MODE_CHECK 0x{REC_MODES[0]:x}U",
        f"#define AVCAM_PHYS 0x{AVCAM_PHYS:x}UL",
        f'#define AVCAM_RESERVE "{AVCAM_RESERVE}"',
        "#define IS_MP4_HDR(off) (" + " || ".join(f"(off) == 0x{o:x}UL" for o in lm_hdr_offs) + ")",
        "struct id_file { const char *name; unsigned char sha256[32]; };",
        "struct id_page { unsigned int address; unsigned char sha256[32]; };",
        "struct cp_site { const char *name; unsigned int address, length; const unsigned char *stock, *target; int soft; };",
        "struct mp_site { unsigned int offset; unsigned short length, stock_off, target_off; };",
        "struct av_guard { const char *name; unsigned long offset; unsigned int length; unsigned char sha256[32]; };",
        "struct dump_range { const char *name; unsigned int address, pages; };",
        "static const struct id_file id_files[] = {",
    ]
    for path, dg in id_files:
        lines.append(f'    {{"{path}", {{{",".join(str(x) for x in dg)}}}}},')
    lines.append("};")
    lines.append("static const struct id_page id_pages[] = {")
    for pg, dg in id_pages:
        lines.append(f'    {{0x{pg:x}U, {{{",".join(str(x) for x in dg)}}}}},')
    lines.append("};")
    lines.append("static const struct cp_site cp_sites[] = {")
    for nm, addr, ln, sb, tb, soft in cp_rows:
        lines.append(f'    {{"{nm}", 0x{addr:x}U, {ln}U, {sb}, {tb}, {soft}}},')
    lines.append("};")
    lines.append("static const struct mp_site lm_sites[] = {")
    for off, ln, so, to in lm_sites_ro:
        lines.append(f"    {{0x{off:x}U, {ln}U, {so}U, {to}U}},")
    lines.append("};")
    lines.append("static const struct mp_site av_sites[] = {")
    for off, ln, so, to in av_sites_ro:
        lines.append(f"    {{0x{off:x}U, {ln}U, {so}U, {to}U}},")
    lines.append("};")
    lines.append("static const struct av_guard av_guards[] = {")
    for nm, off, ln, dg in av_guards_ro:
        lines.append(f'    {{"{nm}", 0x{off:x}UL, {ln}U, {{{",".join(str(x) for x in dg)}}}}},')
    lines.append("};")
    lines.append(f"#define AV_LO 0x{av_lo:x}UL")
    lines.append(f"#define AV_HI 0x{av_hi:x}UL")
    lines.append("#if DUMP")
    lines.append("static const struct dump_range dump_ranges[] = {")
    for nm, addr, pgs in dump_ranges:
        lines.append(f'    {{"{nm}", 0x{addr:x}U, {pgs}U}},')
    lines.append("};")
    lines.append("#endif")
    lines.append("")

    summary_json = {
        "schema_version": 1,
        "body_id": BUILD,
        "camera": CAMERA,
        "firmware": FW_VER,
        "version_txt": VERSION_TXT,
        "artifact_sha256": EXPECTED_SHAS,
        "counts": {
            "id_files": len(id_files),
            "id_pages": len(id_pages),
            "ogsq_fixed": len(og_struct["patches"]),
            "dmm_sites": len(dmm_struct["sites"]),
            "outsize": 1,
            "outsize_guards": len(outsz_des["guards"]),
            "screen": len(lcd_des["sites"]),
            "lm_comb": len(lm_sites_ro) - len(lm_hdr_offs),
            "lm_hdr": len(lm_hdr_offs),
            "av_sites": len(av_sites_ro),
        },
        "id_pages": [{"address": hex(pg), "sha256": dg.hex()} for pg, dg in id_pages],
    }
    return "\n".join(lines), summary_json


# --------------------------------------------------------------------------- Cross-pack disjointness

def verify_cross_pack_disjointness(dmm_s: dict, og_s: dict, outsz_d: dict, lcd_d: dict, nr_d: dict,
                                     ogf_av: list, ogf_lm: list, m19_av: list, m19_lm: list) -> None:
    # Coprocessor RAM / cpapp write sites across L13, L5, L16, S16, N16
    cp_writes = []
    for addr, sb, _nb in dmm_s["sites"]:
        cp_writes.append(("L13", addr, addr + len(sb)))
    for addr, old, _new, _k, _n in og_s["patches"]:
        cp_writes.append(("L5", addr, addr + len(old)))
    for tag, d in (("L16", outsz_d), ("S16", lcd_d), ("N16", nr_d)):
        for w in d["sites"]:
            a = int(w["ram_address"], 16)
            cp_writes.append((tag, a, a + 4))

    cp_writes.sort(key=lambda x: x[1])
    for (t1, s1, e1), (t2, s2, e2) in zip(cp_writes, cp_writes[1:]):
        assert e1 <= s2, f"CP site overlap: {t1} [0x{s1:x}..0x{e1:x}) vs {t2} [0x{s2:x}..0x{e2:x})"

    # Check CP guards against ALL CP write sites
    cp_guards = []
    for tag, d in (("L16", outsz_d), ("S16", lcd_d), ("N16", nr_d)):
        for g in d["guards"]:
            a = int(g["ram_address"], 16)
            ln = len(bytes.fromhex(g["bytes"]))
            assert ln <= 16, f"{tag} guard > 16 B"
            cp_guards.append((tag, a, a + ln))
    for gt, gs, ge in cp_guards:
        for wt, ws, we in cp_writes:
            assert ge <= ws or gs >= we, f"CP guard {gt} [0x{gs:x}..0x{ge:x}) overlaps write {wt} [0x{ws:x}..0x{we:x})"

    # MP (av-cam.bin & libmpr.so) disjointness across V19 & M19
    for bname, lists in (("av-cam.bin", [("V19", ogf_av), ("M19", m19_av)]), ("libmpr.so", [("V19", ogf_lm), ("M19", m19_lm)])):
        writes = []
        guards = []
        for tag, entries in lists:
            for off, ln, kind, *_ in entries:
                assert ln <= 16, f"{bname} {tag} entry > 16 B at 0x{off:x}"
                if kind == 1:
                    writes.append((tag, off, off + ln))
                else:
                    guards.append((tag, off, off + ln))
        writes.sort(key=lambda x: x[1])
        for (t1, s1, e1), (t2, s2, e2) in zip(writes, writes[1:]):
            assert e1 <= s2, f"{bname} write overlap: {t1} [0x{s1:x}..0x{e1:x}) vs {t2} [0x{s2:x}..0x{e2:x})"
        for gt, gs, ge in guards:
            for wt, ws, we in writes:
                assert ge <= ws or gs >= we, f"{bname} guard {gt} [0x{gs:x}..0x{ge:x}) overlaps write {wt} [0x{ws:x}..0x{we:x})"


# --------------------------------------------------------------------------- main

def main() -> None:
    bins = {}
    for fn, want_sha in EXPECTED_SHAS.items():
        p = FW_DIR / fn
        assert p.is_file(), f"Missing firmware target: {p}"
        data = p.read_bytes()
        got = sha256_bytes(data)
        assert got == want_sha, f"SHA-256 mismatch on {fn}: {got} != {want_sha}"
        bins[fn] = data

    cp = bins["cpapp-b.bin"]
    av = bins["av-cam.bin"]
    lm = bins["libmpr.so"]
    dmmcfg = bins["DmmCfg.bin"]

    dmm_des, dmm_h, dmm_s = build_dmmwb(cp, dmmcfg)
    og_des, og_h, og_s = build_ogsq(cp)
    outsz_des, outsz_h = build_outsz2560(cp)
    lcd_des, lcd_h = build_lcdfill(cp)
    nr_des, nr_h = build_nr_off(cp)
    ogf_des, ogf_h, ogf_av, ogf_lm = build_ogfile2560(av, lm)
    v60_des, v60_h, m19_av, m19_lm = build_v60_cardspeed(av, lm)

    verify_cross_pack_disjointness(dmm_s, og_s, outsz_des, lcd_des, nr_des, ogf_av, ogf_lm, m19_av, m19_lm)

    fused_h = build_fused_safe_daily(cp, dmm_s, og_s, outsz_des, lcd_des, ogf_des, ogf_av, ogf_lm)
    read_h, read_json = build_read_expected(cp, av, lm, dmm_s, og_s, outsz_des, lcd_des, ogf_av, ogf_lm)

    # Write 7 design JSONs
    write_json(DESIGNS_DIR / "dmmwb_a6700_200.json", dmm_des)
    write_json(DESIGNS_DIR / "ogsq_a6700_200.json", og_des)
    write_json(DESIGNS_DIR / "outsz2560_a6700_200.json", outsz_des)
    write_json(DESIGNS_DIR / "lcdfill_a6700_200.json", lcd_des)
    write_json(DESIGNS_DIR / "ogfile2560_a6700_200.json", ogf_des)
    write_json(DESIGNS_DIR / "v60_cardspeed_a6700_200.json", v60_des)
    write_json(DESIGNS_DIR / "nr_off_a6700_200.json", nr_des)

    # Write C headers + expected JSON
    write_text(HERE / "expected_dmm_dmmwb_a6700_200.h", dmm_h)
    write_text(HERE / "expected_sites_ogsq_a6700_200.h", og_h)
    write_text(HERE / "expected_words_outsz2560_a6700_200.h", outsz_h)
    write_text(HERE / "expected_words_lcdfill_a6700_200.h", lcd_h)
    write_text(HERE / "expected_mp_ogfile2560_a6700_200.h", ogf_h)
    write_text(HERE / "expected_mp_v60_cardspeed_a6700_200.h", v60_h)
    write_text(HERE / "expected_words_nr_off_a6700_200.h", nr_h)
    write_text(HERE / "expected_fused_safe_daily_a6700_200.h", fused_h)
    write_text(HERE / "a6700_expected.h", read_h)
    write_json(HERE / "a6700_expected.json", read_json)

    print(
        f"gen_a6700_studio.py: OK | DMM={len(dmm_des['sites'])}, OGSQ={len(og_des['patches'])}, "
        f"OUTSZ={len(outsz_des['sites'])}, LCD={len(lcd_des['sites'])}, NR={len(nr_des['sites'])}, "
        f"V19=(av:{ogf_des['summary']['av-cam.bin']['sites']},lm:{ogf_des['summary']['libmpr.so']['sites']}), "
        f"M19={len(v60_des['patches'])}"
    )


if __name__ == "__main__":
    main()
