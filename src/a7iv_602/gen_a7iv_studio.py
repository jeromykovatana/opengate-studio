#!/usr/bin/env python3
"""Clean-room generator for ILCE-7M4 (A7 IV) 6.02 (a7iv_602) designs and C headers.

Reads unpacked offline targets from SONY_FW_DIR (default: ../firmwares/a7iv/ghidra_targets),
verifies every file SHA-256 and target instruction/table layout, checks strict cross-pack
disjointness (4K stack mutually disjoint; 5.7K standalone stack mutually disjoint), and writes:
  - designs/*_a7iv_602.json (10 design files)
  - src/a7iv_602/expected_*.h (individual + fused safe_daily headers)
  - src/a7iv_602/a7iv_expected.h & src/a7iv_602/a7iv_expected.json (read-only preflight)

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
FW_DIR = Path(os.environ.get("SONY_FW_DIR", str(STUDIO_ROOT.parent / "firmwares" / "a7iv" / "ghidra_targets")))

CAMERA = "ILCE-7M4 (A7 IV)"
BUILD = "a7iv_602"
FW_VER = "6.02"
VERSION_TXT = "30181_18.2026041801"

CP_BASE = 0x108000
AVCAM_PHYS = 0x401000000
AVCAM_RESERVE = "@0x401000000"

EXPECTED_SHAS = {
    "appFw.so": "1e1b9202eaa69198f20df03dbfdab2f103b206cc4ebcd2e7bd817e6a710018a2",
    "libmpr.so": "1a7a8007828810f948eb4fb95b9a269176355553a69977f6d8f2ae59516f5532",
    "libsencore.so": "f58b97548062b8c5ab819f109e7cd64b57b1724e7885ca066358a0dc4849f742",
    "libJiritsu.so": "3b19665f84bcd1b837a3b9377b40a91893010ff9732be71a430f3d0265c72c69",
    "cpapp-b.bin": "7b9b137d696e5972d20db7f9119076172ed8e0730805d7f0b4c31b87689e2c2b",
    "av-cam.bin": "d70ea2d700bc5fb7aa1bcfdb46eb5adb45e7d8ed703f2167fb7526f89d177d3f",
    "DmmCfg.bin": "7e7c09a3bb6922d5a1e5cfbddd29600b2fbc709264ac40bbde35b3f5ea2c54fd",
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
    dmm_globals = 0x01472000
    g_workspace = 0xABC
    g_units = 0x610
    unit_records_base = 0x1F735BC

    # Verify Thumb-2 movw/movt setup in cpapp-b.bin (0xaff14a + 0xaffcb4)
    assert cp[0xAFF14A - CP_BASE : 0xAFF15A - CP_BASE].hex() == "43f2bc5ac0f2471506604bf21860c0f2"
    assert cp[0xAFFCB4 - CP_BASE : 0xAFFCBC - CP_BASE].hex() == "42f6bc2640f2fe31"

    rec_size = 20
    stock_val = 27864320   # 7040 * 3958
    new_val = 33003520     # 7040 * 4688
    stock_bytes = struct.pack("<I", stock_val)
    new_bytes = struct.pack("<I", new_val)

    pos = 0x190
    unit_idx = 0
    recs_grp8a = []
    recs_grp89 = []
    parents_all = []
    while pos + 80 <= len(dmmcfg):
        g0, g1, g_key, g_id = struct.unpack_from("<4I", dmmcfg, pos)
        if not (g0 == 0 and g1 == 0 and g_key != 0xFFFFFFFF and g_id != 0xFFFFFFFF):
            break
        pos += 80
        while pos + rec_size <= len(dmmcfg):
            rec_file = dmmcfg[pos : pos + rec_size]
            _u0, _u1, u_key, u_sz, u_flg = struct.unpack("<5I", rec_file)
            ram_addr = unit_records_base + unit_idx * rec_size
            pos += rec_size
            unit_idx += 1
            if u_key == 0xFFFFFFFF and u_sz == 0xFFFFFFFF:
                break
            if u_key == 0x57F:
                assert u_sz == stock_val and (u_flg & 0xFF00) == 0x100
                grp = g_id
                if grp == 0x8A:
                    recs_grp8a.append((pos - rec_size, ram_addr, rec_file))
                elif grp == 0x89:
                    recs_grp89.append((pos - rec_size, ram_addr, rec_file))
                else:
                    raise AssertionError(f"unexpected group 0x{grp:x} for key 0x57f")
            if u_key == 0x6FA:
                assert 2 * new_val <= u_sz
                parents_all.append({
                    "ram_address": hex(ram_addr),
                    "file_offset": hex(pos - rec_size),
                    "key": hex(u_key),
                    "size": u_sz,
                    "file_bytes": rec_file.hex(),
                })

    assert len(recs_grp8a) == 2 and len(recs_grp89) == 2, f"got 8a={len(recs_grp8a)} 89={len(recs_grp89)}"
    assert len(parents_all) == 4, f"expected 4 parent 0x6fa records, got {len(parents_all)}"

    sites = []
    recs = []
    # 2 size-growth sites in group 0x8a (offset +12)
    for foff, raddr, rec_bytes in recs_grp8a:
        sites.append({
            "ram_address": hex(raddr + 12),
            "file_offset": hex(foff + 12),
            "old": stock_bytes.hex(),
            "new": new_bytes.hex(),
            "old_value": stock_val,
            "new_value": new_val,
            "note": "key 0x57f size in group 0x8a (27,864,320 -> 33,003,520)",
        })
        recs.append({
            "ram_address": hex(raddr),
            "site_off": 12,
            "file_bytes": rec_bytes.hex(),
        })
    # 2 key-rebind sites in group 0x89 (offset +8: 0x57f -> 0x8fe)
    key_old = struct.pack("<I", 0x57F)
    key_new = struct.pack("<I", 0x8FE)
    for foff, raddr, rec_bytes in recs_grp89:
        sites.append({
            "ram_address": hex(raddr + 8),
            "file_offset": hex(foff + 8),
            "old": key_old.hex(),
            "new": key_new.hex(),
            "old_value": "0x57f",
            "new_value": "0x8fe",
            "note": "key 0x57f rebind in group 0x89 (0x57f -> 0x8fe)",
        })
        recs.append({
            "ram_address": hex(raddr),
            "site_off": 8,
            "file_bytes": rec_bytes.hex(),
        })

    busy_keys = [0x57F, 0x634, 0x635, 0x8FE]
    design = {
        "schema_version": 1,
        "design": "dmmwb_a7iv_602",
        "build": BUILD,
        "camera": CAMERA,
        "firmware": FW_VER,
        "version_txt": VERSION_TXT,
        "title": "DMM movie RAW write buffer growth (27,864,320 -> 33,003,520 B in grp 0x8a + key 0x57f->0x8fe in grp 0x89)",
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
            "fit_count": 2,
            "busy_keys": [hex(k) for k in busy_keys],
        },
        "sites": sites,
        "recs": recs,
        "parents": parents_all,
    }

    lines = [
        f"/* Generated by src/a7iv_602/gen_a7iv_studio.py ({CAMERA}, firmware {FW_VER}). Do not edit. */",
        f"/* DMM RAM unit records: grp 0x8a size {stock_val}->{new_val}, grp 0x89 key 0x57f->0x8fe. */",
        '#define DMM_DESIGN "dmmwb_a7iv_602"',
        f"static const u32 dmm_fit[2] = {{ {new_val}U, 2U }};",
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
        "static const u32 dmm_busy_keys[] = { " + ", ".join(f"0x{k:x}" for k in busy_keys) + " };",
        "",
    ]

    dmm_struct = {
        "dmm_globals": dmm_globals,
        "g_workspace": g_workspace,
        "g_units": g_units,
        "fit": [new_val, 2],
        "busy_keys": busy_keys,
        "sites": [(int(s["ram_address"], 16), bytes.fromhex(s["old"]), bytes.fromhex(s["new"])) for s in sites],
        "recs": [(int(r["ram_address"], 16), r["site_off"], bytes.fromhex(r["file_bytes"])) for r in recs],
        "parents": [(int(p["ram_address"], 16), 0xFF, bytes.fromhex(p["file_bytes"])) for p in parents_all],
    }
    return design, "\n".join(lines), dmm_struct


# --------------------------------------------------------------------------- L5/L6 (ogsq) & K5/K6 (og57n)

# 180 sparse u16 rules applied to all four 3000B picture records for 4K 3:2 (ogsq)
SQ_PICTURE_U16_RULES = [
    (6, 3984, 4720), (10, 26, 32), (14, 3958, 4688), (18, 34, 40), (22, 3942, 4672), (42, 3958, 4688),
    (50, 3958, 4688), (58, 3942, 4672), (78, 3958, 4688), (86, 3958, 4688), (94, 3942, 4672), (102, 3958, 4688),
    (110, 3958, 4688), (118, 3942, 4672), (138, 3984, 4720), (142, 26, 32), (146, 3958, 4688), (150, 34, 40),
    (154, 3942, 4672), (174, 3958, 4688), (182, 3958, 4688), (190, 3942, 4672), (198, 3958, 4688), (206, 3958, 4688),
    (214, 3942, 4672), (222, 3958, 4688), (230, 3958, 4688), (238, 3942, 4672), (254, 3958, 4688), (262, 3958, 4688),
    (270, 3942, 4672), (278, 3958, 4688), (286, 3958, 4688), (294, 3942, 4672), (302, 3958, 4688), (310, 3958, 4688),
    (318, 3942, 4672), (330, 3958, 4688), (338, 3958, 4688), (346, 3942, 4672), (354, 3958, 4688), (362, 3958, 4688),
    (370, 3942, 4672), (478, 85, 101), (486, 81, 97), (494, 81, 97), (520, 81, 97), (528, 81, 97),
    (536, 81, 97), (568, 3984, 4720), (656, 106, 122), (672, 4125, 4883), (694, 166, 188), (768, 4124, 4876),
    (780, 4123, 4875), (784, 140, 156), (788, 165, 187), (792, 166, 188), (796, 4123, 4875), (800, 140, 156),
    (814, 4123, 4875), (900, 3983, 4719), (908, 25, 31), (912, 26, 32), (916, 3983, 4719), (924, 3983, 4719),
    (928, 3983, 4719), (1020, 3990, 4726), (1028, 3983, 4719), (1032, 26, 32), (1036, 3983, 4719), (1040, 26, 32),
    (1044, 3983, 4719), (1048, 26, 32), (1052, 3983, 4719), (1056, 26, 32), (1060, 3983, 4719), (1068, 3990, 4726),
    (1072, 3990, 4726), (1076, 3985, 4721), (1080, 3985, 4721), (1084, 3985, 4721), (1088, 3985, 4721), (1092, 26, 32),
    (1096, 3983, 4719), (1100, 3990, 4726), (1104, 3990, 4726), (1166, 3954, 4684), (1176, 13, 16), (1180, 1992, 2360),
    (1192, 13, 16), (1196, 1992, 2360), (1208, 13, 16), (1212, 1992, 2360), (1216, 3958, 4688), (1224, 3957, 4687),
    (1232, 3957, 4687), (1240, 3958, 4688), (1248, 3957, 4687), (1256, 3957, 4687), (1272, 3958, 4688), (1276, 3958, 4688),
    (1360, 3973, 4703), (1368, 3957, 4687), (1376, 3957, 4687), (1380, 3960, 4690), (1384, 3959, 4689), (1388, 3959, 4689),
    (1392, 3973, 4703), (1410, 3944, 4674), (1424, 989, 1172), (1428, 989, 1172), (1580, 3958, 4688), (1588, 3957, 4687),
    (1596, 3957, 4687), (1604, 3957, 4687), (1612, 3957, 4687), (1616, 3958, 4688), (1624, 3958, 4688), (1632, 3958, 4688),
    (1640, 3957, 4687), (1688, 1984, 2349), (1716, 1979, 2344), (1724, 1979, 2344), (1736, 3971, 4701), (1744, 3957, 4687),
    (1752, 3957, 4687), (1756, 3962, 4692), (1760, 3959, 4689), (1764, 3958, 4688), (1802, 3958, 4688), (1818, 3958, 4688),
    (1828, 3964, 4694), (1836, 3957, 4687), (1844, 3957, 4687), (1848, 3958, 4688), (1852, 3960, 4690), (1874, 3958, 4688),
    (1886, 3958, 4688), (1916, 3958, 4688), (1924, 6623, 7849), (1932, 7318, 3573), (2398, 366, 0), (2524, 3968, 4698),
    (2532, 3957, 4687), (2540, 3957, 4687), (2548, 3957, 4687), (2556, 3957, 4687), (2560, 3968, 4698), (2568, 3968, 4698),
    (2576, 3958, 4688), (2584, 3967, 4697), (2632, 1984, 2349), (2660, 1979, 2344), (2668, 1979, 2344), (2684, 3968, 4698),
    (2692, 3957, 4687), (2700, 3957, 4687), (2708, 3957, 4687), (2716, 3957, 4687), (2720, 3968, 4698), (2728, 3968, 4698),
    (2736, 3958, 4688), (2744, 3967, 4697), (2792, 1984, 2349), (2820, 1979, 2344), (2828, 1979, 2344), (2844, 3986, 4716),
    (2852, 3957, 4687), (2860, 3957, 4687), (2868, 3957, 4687), (2876, 3957, 4687), (2880, 3986, 4716), (2884, 3975, 4705),
    (2888, 3986, 4716), (2896, 3958, 4688), (2904, 3985, 4715), (2952, 1984, 2349), (2980, 1979, 2344), (2988, 1979, 2344),
]

# 330 L-rules + 341 R-rules for 5760x3840 1:1 sensor readout (og57n)
OG57_L_U16_RULES = [
    (6, 3984, 4720), (10, 26, 32), (14, 3958, 4688), (18, 34, 40), (22, 3942, 4672), (42, 3958, 4688),
    (50, 3958, 4688), (58, 3942, 4672), (78, 3958, 4688), (86, 3958, 4688), (94, 3942, 4672), (102, 3958, 4688),
    (110, 3958, 4688), (118, 3942, 4672), (138, 3984, 4720), (142, 26, 32), (146, 3958, 4688), (150, 34, 40),
    (154, 3942, 4672), (174, 3958, 4688), (182, 3958, 4688), (190, 3942, 4672), (198, 3958, 4688), (206, 3958, 4688),
    (214, 3942, 4672), (222, 3958, 4688), (230, 3958, 4688), (238, 3942, 4672), (254, 3958, 4688), (262, 3958, 4688),
    (270, 3942, 4672), (278, 3958, 4688), (286, 3958, 4688), (294, 3942, 4672), (300, 3648, 3584), (302, 3958, 4688),
    (308, 3648, 3584), (310, 3958, 4688), (316, 3636, 3572), (318, 3942, 4672), (328, 3604, 3580), (330, 3958, 4688),
    (336, 3588, 3564), (338, 3958, 4688), (344, 3576, 3552), (346, 3942, 4672), (352, 3572, 3548), (354, 3958, 4688),
    (360, 3572, 3548), (362, 3958, 4688), (368, 3560, 3536), (370, 3942, 4672), (376, 2204, 2912), (378, 2446, 3852),
    (384, 2204, 2912), (386, 2446, 3852), (388, 6, 10), (390, 4, 6), (392, 2198, 2902), (394, 2438, 3840),
    (396, 16, 12), (404, 2176, 2880), (406, 2438, 3840), (412, 2176, 2880), (414, 2438, 3840), (420, 2176, 2880),
    (422, 2438, 3840), (428, 544, 720), (430, 609, 960), (436, 544, 720), (438, 609, 960), (444, 544, 720),
    (446, 609, 960), (452, 560, 736), (454, 609, 960), (460, 556, 732), (462, 609, 960), (468, 550, 726),
    (470, 609, 960), (478, 85, 101), (486, 81, 97), (494, 81, 97), (520, 81, 97), (528, 81, 97),
    (536, 81, 97), (568, 3984, 4720), (656, 106, 122), (672, 4125, 4883), (694, 166, 188), (768, 4124, 4876),
    (780, 4123, 4875), (784, 140, 156), (788, 165, 187), (792, 166, 188), (796, 4123, 4875), (800, 140, 156),
    (814, 4123, 4875), (900, 3983, 4719), (908, 25, 31), (912, 26, 32), (916, 3983, 4719), (924, 3983, 4719),
    (928, 3983, 4719), (1020, 3990, 4726), (1028, 3983, 4719), (1032, 26, 32), (1036, 3983, 4719), (1040, 26, 32),
    (1044, 3983, 4719), (1048, 26, 32), (1052, 3983, 4719), (1056, 26, 32), (1060, 3983, 4719), (1068, 3990, 4726),
    (1072, 3990, 4726), (1076, 3985, 4721), (1080, 3985, 4721), (1084, 3985, 4721), (1088, 3985, 4721), (1092, 26, 32),
    (1096, 3983, 4719), (1100, 3990, 4726), (1104, 3990, 4726), (1166, 3954, 4684), (1176, 13, 16), (1180, 1992, 2360),
    (1192, 13, 16), (1196, 1992, 2360), (1208, 13, 16), (1212, 1992, 2360), (1216, 3958, 4688), (1224, 3957, 4687),
    (1232, 3957, 4687), (1240, 3958, 4688), (1248, 3957, 4687), (1256, 3957, 4687), (1272, 3958, 4688), (1276, 3958, 4688),
    (1360, 3973, 4703), (1368, 3957, 4687), (1376, 3957, 4687), (1380, 3960, 4690), (1384, 3959, 4689), (1388, 3959, 4689),
    (1392, 3973, 4703), (1410, 3944, 4674), (1424, 989, 1172), (1428, 989, 1172), (1580, 3958, 4688), (1588, 3957, 4687),
    (1596, 3957, 4687), (1604, 3957, 4687), (1612, 3957, 4687), (1614, 1823, 1791), (1616, 3958, 4688), (1624, 3958, 4688),
    (1632, 3958, 4688), (1640, 3957, 4687), (1688, 1984, 2349), (1716, 1979, 2344), (1724, 1979, 2344), (1736, 3971, 4701),
    (1738, 1839, 1807), (1744, 3957, 4687), (1746, 1839, 1807), (1752, 3957, 4687), (1754, 1809, 1797), (1756, 3962, 4692),
    (1758, 1835, 1803), (1760, 3959, 4689), (1762, 1763, 1731), (1764, 3958, 4688), (1766, 1750, 1718), (1778, 1839, 1807),
    (1796, 3680, 3616), (1802, 3958, 4688), (1818, 3958, 4688), (1828, 3964, 4694), (1830, 1801, 1789), (1836, 3957, 4687),
    (1838, 1801, 1789), (1844, 3957, 4687), (1846, 1793, 1781), (1848, 3958, 4688), (1850, 1740, 1728), (1852, 3960, 4690),
    (1854, 1754, 1742), (1866, 1801, 1789), (1868, 3604, 3580), (1874, 3958, 4688), (1886, 3958, 4688), (1896, 1744, 1742),
    (1916, 3958, 4688), (1918, 3572, 3548), (1920, 2446, 3852), (1922, 2204, 2912), (1924, 6623, 4983), (1926, 6620, 4983),
    (1928, 10918, 1109), (1932, 7318, 4209), (1936, 2451, 3857), (1938, 1109, 1461), (1944, 2445, 3851), (1946, 1109, 1461),
    (1948, 4, 6), (1952, 2441, 3845), (1954, 1109, 1461), (1956, 4, 6), (1960, 2441, 3845), (1962, 1098, 1450),
    (1972, 4, 6), (1976, 2441, 3845), (1978, 1098, 1450), (1996, 2450, 3857), (1998, 769, 11), (2004, 2450, 3856),
    (2006, 726, 1430), (2008, 2450, 3856), (2010, 686, 1390), (2012, 2448, 3854), (2014, 669, 1373), (2028, 7, 5),
    (2030, 1109, 1461), (2032, 2451, 3857), (2044, 2220, 2924), (2052, 16376, 16378), (2056, 16376, 16378), (2060, 16376, 16378),
    (2064, 16376, 16378), (2068, 16376, 16378), (2074, 2444, 3850), (2084, 8, 6), (2086, 1088, 1440), (2100, 6, 10),
    (2102, 4, 6), (2104, 2181, 2889), (2106, 2441, 3845), (2116, 2451, 3857), (2118, 1109, 1461), (2124, 2445, 3851),
    (2126, 1109, 1461), (2128, 4, 6), (2132, 2441, 3845), (2134, 1109, 1461), (2136, 4, 6), (2140, 2441, 3845),
    (2142, 1098, 1450), (2152, 4, 6), (2156, 2441, 3845), (2158, 1098, 1450), (2176, 2450, 3857), (2178, 769, 11),
    (2184, 2450, 3856), (2186, 726, 1430), (2188, 2450, 3856), (2190, 686, 1390), (2192, 2448, 3854), (2194, 669, 1373),
    (2208, 7, 5), (2210, 1109, 1461), (2212, 2451, 3857), (2224, 2220, 2924), (2232, 16376, 16378), (2236, 16376, 16378),
    (2240, 16376, 16378), (2244, 16376, 16378), (2248, 16376, 16378), (2254, 2444, 3850), (2264, 8, 6), (2266, 1088, 1440),
    (2280, 6, 10), (2282, 4, 6), (2284, 2181, 2889), (2286, 2441, 3845), (2296, 615, 966), (2298, 555, 731),
    (2304, 608, 959), (2306, 555, 731), (2312, 608, 959), (2314, 549, 725), (2316, 610, 961), (2320, 609, 960),
    (2322, 546, 722), (2330, 603, 954), (2348, 550, 726), (2350, 609, 960), (2352, 2198, 2902), (2354, 2438, 3840),
    (2364, 556, 732), (2398, 366, 0), (2524, 3968, 4698), (2532, 3957, 4687), (2540, 3957, 4687), (2548, 3957, 4687),
    (2556, 3957, 4687), (2558, 1823, 1791), (2560, 3968, 4698), (2568, 3968, 4698), (2576, 3958, 4688), (2584, 3967, 4697),
    (2632, 1984, 2349), (2660, 1979, 2344), (2668, 1979, 2344), (2684, 3968, 4698), (2692, 3957, 4687), (2700, 3957, 4687),
    (2708, 3957, 4687), (2716, 3957, 4687), (2718, 1823, 1791), (2720, 3968, 4698), (2728, 3968, 4698), (2736, 3958, 4688),
    (2744, 3967, 4697), (2792, 1984, 2349), (2820, 1979, 2344), (2828, 1979, 2344), (2844, 3986, 4716), (2852, 3957, 4687),
    (2860, 3957, 4687), (2868, 3957, 4687), (2876, 3957, 4687), (2878, 1823, 1791), (2880, 3986, 4716), (2884, 3975, 4705),
    (2888, 3986, 4716), (2896, 3958, 4688), (2904, 3985, 4715), (2952, 1984, 2349), (2980, 1979, 2344), (2988, 1979, 2344),
]

OG57_R_U16_RULES = [
    (6, 3984, 4720), (10, 26, 32), (14, 3958, 4688), (18, 34, 40), (22, 3942, 4672), (42, 3958, 4688),
    (50, 3958, 4688), (58, 3942, 4672), (78, 3958, 4688), (86, 3958, 4688), (94, 3942, 4672), (102, 3958, 4688),
    (110, 3958, 4688), (118, 3942, 4672), (138, 3984, 4720), (142, 26, 32), (146, 3958, 4688), (150, 34, 40),
    (154, 3942, 4672), (174, 3958, 4688), (182, 3958, 4688), (190, 3942, 4672), (198, 3958, 4688), (206, 3958, 4688),
    (214, 3942, 4672), (222, 3958, 4688), (230, 3958, 4688), (238, 3942, 4672), (254, 3958, 4688), (262, 3958, 4688),
    (270, 3942, 4672), (278, 3958, 4688), (286, 3958, 4688), (294, 3942, 4672), (296, 3456, 3392), (300, 3584, 3648),
    (302, 3958, 4688), (304, 3456, 3392), (308, 3576, 3640), (310, 3958, 4688), (312, 3456, 3392), (316, 3564, 3628),
    (318, 3942, 4672), (324, 3488, 3484), (328, 3576, 3580), (330, 3958, 4688), (332, 3488, 3484), (336, 3560, 3564),
    (338, 3958, 4688), (340, 3488, 3484), (344, 3548, 3552), (346, 3942, 4672), (348, 3488, 3484), (352, 3544, 3548),
    (354, 3958, 4688), (356, 3488, 3484), (360, 3544, 3548), (362, 3958, 4688), (364, 3488, 3484), (368, 3532, 3536),
    (370, 3942, 4672), (372, 2160, 2868), (376, 2188, 2912), (378, 2446, 3852), (380, 2160, 2868), (384, 2188, 2912),
    (386, 2446, 3852), (388, 2160, 2868), (390, 4, 6), (392, 2182, 2902), (394, 2438, 3840), (398, 16, 12),
    (400, 2176, 2880), (404, 2160, 2880), (406, 2438, 3840), (408, 2176, 2880), (412, 2160, 2880), (414, 2438, 3840),
    (416, 2176, 2880), (420, 2160, 2880), (422, 2438, 3840), (424, 544, 720), (428, 544, 720), (430, 609, 960),
    (432, 544, 720), (436, 540, 720), (438, 609, 960), (440, 544, 720), (444, 540, 720), (446, 609, 960),
    (448, 528, 704), (452, 560, 736), (454, 609, 960), (456, 532, 708), (460, 552, 732), (462, 609, 960),
    (464, 538, 714), (468, 546, 726), (470, 609, 960), (478, 85, 101), (486, 81, 97), (494, 81, 97),
    (520, 81, 97), (528, 81, 97), (536, 81, 97), (568, 3984, 4720), (656, 106, 122), (672, 4125, 4883),
    (694, 166, 188), (768, 4124, 4876), (780, 4123, 4875), (784, 140, 156), (788, 165, 187), (792, 166, 188),
    (796, 4123, 4875), (800, 140, 156), (814, 4123, 4875), (900, 3983, 4719), (908, 25, 31), (912, 26, 32),
    (916, 3983, 4719), (924, 3983, 4719), (928, 3983, 4719), (1020, 3990, 4726), (1028, 3983, 4719), (1032, 26, 32),
    (1036, 3983, 4719), (1040, 26, 32), (1044, 3983, 4719), (1048, 26, 32), (1052, 3983, 4719), (1056, 26, 32),
    (1060, 3983, 4719), (1068, 3990, 4726), (1072, 3990, 4726), (1076, 3985, 4721), (1080, 3985, 4721), (1084, 3985, 4721),
    (1088, 3985, 4721), (1092, 26, 32), (1096, 3983, 4719), (1100, 3990, 4726), (1104, 3990, 4726), (1166, 3954, 4684),
    (1176, 13, 16), (1180, 1992, 2360), (1192, 13, 16), (1196, 1992, 2360), (1208, 13, 16), (1212, 1992, 2360),
    (1216, 3958, 4688), (1224, 3957, 4687), (1232, 3957, 4687), (1240, 3958, 4688), (1248, 3957, 4687), (1256, 3957, 4687),
    (1272, 3958, 4688), (1276, 3958, 4688), (1360, 3973, 4703), (1368, 3957, 4687), (1376, 3957, 4687), (1380, 3960, 4690),
    (1384, 3959, 4689), (1388, 3959, 4689), (1392, 3973, 4703), (1410, 3944, 4674), (1424, 989, 1172), (1428, 989, 1172),
    (1580, 3958, 4688), (1588, 3957, 4687), (1596, 3957, 4687), (1604, 3957, 4687), (1612, 3957, 4687), (1614, 1951, 1983),
    (1616, 3958, 4688), (1624, 3958, 4688), (1632, 3958, 4688), (1640, 3957, 4687), (1688, 1984, 2349), (1716, 1979, 2344),
    (1724, 1979, 2344), (1736, 3971, 4701), (1738, 1803, 1835), (1744, 3957, 4687), (1746, 1803, 1835), (1750, 8, 38),
    (1752, 3957, 4687), (1754, 1795, 1827), (1756, 3962, 4692), (1758, 1799, 1831), (1760, 3959, 4689), (1762, 1727, 1759),
    (1764, 3958, 4688), (1766, 1714, 1746), (1778, 1791, 1823), (1796, 3608, 3672), (1802, 3958, 4688), (1818, 3958, 4688),
    (1828, 3964, 4694), (1830, 1787, 1789), (1836, 3957, 4687), (1838, 1787, 1789), (1844, 3957, 4687), (1846, 1779, 1781),
    (1848, 3958, 4688), (1850, 1726, 1728), (1852, 3960, 4690), (1854, 1740, 1742), (1866, 1787, 1789), (1868, 3576, 3580),
    (1874, 3958, 4688), (1886, 3958, 4688), (1916, 3958, 4688), (1918, 3544, 3548), (1920, 2446, 3852), (1922, 2188, 2912),
    (1924, 6623, 4983), (1926, 6620, 4983), (1928, 23270, 21889), (1932, 7318, 4209), (1936, 2451, 3857), (1938, 1101, 1461),
    (1944, 2445, 3851), (1946, 1101, 1461), (1948, 4, 6), (1952, 2441, 3845), (1954, 1090, 1450), (1956, 4, 6),
    (1960, 2441, 3845), (1962, 1090, 1450), (1972, 4, 6), (1976, 2441, 3845), (1978, 1090, 1450), (1996, 2450, 3857),
    (1998, 753, 11), (2004, 2450, 3856), (2006, 710, 1430), (2008, 2450, 3856), (2010, 670, 1390), (2012, 2448, 3854),
    (2014, 653, 1373), (2030, 1093, 1455), (2032, 2451, 3857), (2044, 2204, 2924), (2052, 1080, 1434), (2060, 1080, 1434),
    (2064, 1080, 1434), (2074, 2444, 3850), (2100, 2182, 2890), (2102, 4, 6), (2104, 4341, 5769), (2106, 2441, 3845),
    (2116, 2451, 3857), (2118, 1101, 1461), (2124, 2445, 3851), (2126, 1101, 1461), (2128, 4, 6), (2132, 2441, 3845),
    (2134, 1090, 1450), (2136, 4, 6), (2140, 2441, 3845), (2142, 1090, 1450), (2152, 4, 6), (2156, 2441, 3845),
    (2158, 1090, 1450), (2176, 2450, 3857), (2178, 753, 11), (2184, 2450, 3856), (2186, 710, 1430), (2188, 2450, 3856),
    (2190, 670, 1390), (2192, 2448, 3854), (2194, 653, 1373), (2210, 1093, 1455), (2212, 2451, 3857), (2224, 2204, 2924),
    (2232, 1080, 1434), (2240, 1080, 1434), (2244, 1080, 1434), (2254, 2444, 3850), (2280, 2182, 2890), (2282, 4, 6),
    (2284, 4341, 5769), (2286, 2441, 3845), (2296, 615, 966), (2298, 551, 731), (2304, 608, 959), (2306, 551, 731),
    (2312, 608, 959), (2314, 551, 731), (2316, 610, 961), (2320, 609, 960), (2322, 542, 722), (2330, 603, 954),
    (2344, 532, 708), (2348, 546, 726), (2350, 609, 960), (2352, 2182, 2902), (2354, 2438, 3840), (2364, 552, 732),
    (2398, 366, 0), (2524, 3968, 4698), (2532, 3957, 4687), (2540, 3957, 4687), (2548, 3957, 4687), (2556, 3957, 4687),
    (2558, 1951, 1983), (2560, 3968, 4698), (2568, 3968, 4698), (2576, 3958, 4688), (2584, 3967, 4697), (2632, 1984, 2349),
    (2660, 1979, 2344), (2668, 1979, 2344), (2684, 3968, 4698), (2692, 3957, 4687), (2700, 3957, 4687), (2708, 3957, 4687),
    (2716, 3957, 4687), (2718, 1951, 1983), (2720, 3968, 4698), (2728, 3968, 4698), (2736, 3958, 4688), (2744, 3967, 4697),
    (2792, 1984, 2349), (2820, 1979, 2344), (2828, 1979, 2344), (2844, 3986, 4716), (2852, 3957, 4687), (2860, 3957, 4687),
    (2868, 3957, 4687), (2876, 3957, 4687), (2878, 1951, 1983), (2880, 3986, 4716), (2884, 3975, 4705), (2888, 3986, 4716),
    (2896, 3958, 4688), (2904, 3985, 4715), (2952, 1984, 2349), (2980, 1979, 2344), (2988, 1979, 2344),
]

SENSOR_CELLS_8C0 = [
    (0xC3DC92, bytes.fromhex("6e01"), bytes.fromhex("0000"), "S4 geometry row V offset (mode 0x8c0)"),
    (0xC98476, bytes.fromhex("6e01"), bytes.fromhex("0000"), "S2 crop V offset (mode 0x8c0)"),
    (0xD95C3E, bytes.fromhex("0200"), bytes.fromhex("0800"), "S5 window field 11 (mode 0x8c0)"),
    (0xD95C42, bytes.fromhex("660f"), bytes.fromhex("4012"), "S1 stream-0 active height (mode 0x8c0)"),
    (0xD95C46, bytes.fromhex("0200"), bytes.fromhex("0800"), "S6 window field 15 (mode 0x8c0)"),
    (0xD960B6, bytes.fromhex("5100"), bytes.fromhex("6100"), "S10 aux/PDAF stream-1 rows (mode 0x8c0)"),
    (0xD96428, bytes.fromhex("6e01"), bytes.fromhex("0000"), "S7 LC table V offset (mode 0x8c0)"),
    (0xD9642C, bytes.fromhex("9301"), bytes.fromhex("1300"), "S8 LC field 6 (DrvParam+0x156, mode 0x8c0)"),
    (0xD965F4, bytes.fromhex("3300"), bytes.fromhex("3b00"), "S9 field 4 (sensor reg 0x19, mode 0x8c0)"),
    (0xD965FC, bytes.fromhex("db07"), bytes.fromhex("4e09"), "S3 readout length in line periods (mode 0x8c0)"),
    (0xFB4044, bytes.fromhex("06000000"), bytes.fromhex("05000000"), "S0 register-matrix col (sensor mode 16 -> 2, 0x8c0)"),
]

SENSOR_CELLS_880 = [
    (0xC3DC86, bytes.fromhex("6e01"), bytes.fromhex("0000"), "S4 geometry row V offset (mode 0x880)"),
    (0xC98462, bytes.fromhex("6e01"), bytes.fromhex("0000"), "S2 crop V offset (mode 0x880)"),
    (0xD95C18, bytes.fromhex("0200"), bytes.fromhex("0800"), "S5 window field 11 (mode 0x880)"),
    (0xD95C1C, bytes.fromhex("660f"), bytes.fromhex("4012"), "S1 stream-0 active height (mode 0x880)"),
    (0xD95C20, bytes.fromhex("0200"), bytes.fromhex("0800"), "S6 window field 15 (mode 0x880)"),
    (0xD96090, bytes.fromhex("5100"), bytes.fromhex("6100"), "S10 aux/PDAF stream-1 rows (mode 0x880)"),
    (0xD9641A, bytes.fromhex("6e01"), bytes.fromhex("0000"), "S7 LC table V offset (mode 0x880)"),
    (0xD9641E, bytes.fromhex("9301"), bytes.fromhex("1300"), "S8 LC field 6 (DrvParam+0x156, mode 0x880)"),
    (0xD965E2, bytes.fromhex("3300"), bytes.fromhex("3b00"), "S9 field 4 (sensor reg 0x19, mode 0x880)"),
    (0xD965EA, bytes.fromhex("db07"), bytes.fromhex("4e09"), "S3 readout length in line periods (mode 0x880)"),
    (0xFB4040, bytes.fromhex("06000000"), bytes.fromhex("05000000"), "S0 register-matrix col (sensor mode 16 -> 2, 0x880)"),
]

REC_MODES = (0x8C0, 0x880)
REC_OFFS = [
    0x06, 0x07, 0x5E, 0x62, 0x63, 0x66, 0x88, 0xB8, 0xB9, 0xBA, 0xE6, 0xE8, 0xE9,
    0xEA, 0xEC, 0xED, 0xF2, 0xF3, 0xFE, 0xFF, 0x13E, 0x13F, 0x14C, 0x150, 0x156, 0x157,
]

_NTSC_STOCK = bytes.fromhex("010102660f025108aa033dcc1a3dcc1a6e016e01db078d8d9301")
_NTSC_NEW = bytes.fromhex("1b200840120861ca160463c21f63c21f000000004e09a9a91300")
_PAL_STOCK = bytes.fromhex("010102660f025198a7033cba1a3cba1a6e016e01db078d8d9301")
_PAL_NEW = bytes.fromhex("1b20084012086112140462ad1f62ad1f000000004e09a8a81300")

STORED_REC_SPECS = {
    0x8C0: (_NTSC_STOCK, _NTSC_NEW, _PAL_STOCK, _PAL_NEW),
    0x880: (_NTSC_STOCK, _NTSC_NEW, _PAL_STOCK, _PAL_NEW),
}


def apply_picture_rules(cp: bytes, base_va: int, rules: list[tuple[int, int, int]]) -> tuple[bytes, bytes]:
    old = bytearray(cp[base_va - CP_BASE : base_va - CP_BASE + 3000])
    new = bytearray(old)
    for off, va, vb in rules:
        cur = u16_le(old, off)
        assert cur == va, f"pic @0x{base_va:x}+0x{off:x}: got {cur}, expected {va}"
        struct.pack_into("<H", new, off, vb)
    return bytes(old), bytes(new)


def _build_sensor_pack(cp: bytes, design_name: str, title: str,
                       l_rules: list[tuple[int, int, int]], r_rules: list[tuple[int, int, int]],
                       is_57k: bool = False) -> tuple[dict, str, dict]:
    imager = 0x12B9CE0
    ctrl_drvparam = 0x684
    rec_off = 0x15C

    # Verify Thumb-2 IMAGER + REC references in cpapp-b.bin
    assert cp[0x8981F2 - CP_BASE : 0x8981FA - CP_BASE].hex() == "49f6e040c0f22b10"
    assert cp[0x8A3234 - CP_BASE : 0x8A3238 - CP_BASE].hex() == "4fea5c01"

    patches = []
    pic_specs = (
        (0x0BF7638, l_rules, "L picture record (mode 0x8c0)"),
        (0x0BF81F0, r_rules, "R picture record (mode 0x8c0)"),
        (0x0BF5EC8, l_rules, "L picture record (mode 0x880)"),
        (0x0BF6A80, r_rules, "R picture record (mode 0x880)"),
    )
    for pic_addr, rules, side in pic_specs:
        old, new = apply_picture_rules(cp, pic_addr, rules)
        patches.append((pic_addr, old, new, "R", side))

    for addr, old, new, note in SENSOR_CELLS_8C0 + SENSOR_CELLS_880:
        off = addr - CP_BASE
        assert cp[off : off + len(old)] == old, f"{design_name} stock mismatch at 0x{addr:x}"
        patches.append((addr, old, new, "S", note))

    for mode, (ns, nd, ps, pd) in STORED_REC_SPECS.items():
        assert len(ns) == len(nd) == len(ps) == len(pd) == len(REC_OFFS)

    design = {
        "schema_version": 1,
        "design": design_name,
        "build": BUILD,
        "camera": CAMERA,
        "firmware": FW_VER,
        "version_txt": VERSION_TXT,
        "title": title,
        "persistent_writes": False,
        "artifact_sha256": {"cpapp-b.bin": EXPECTED_SHAS["cpapp-b.bin"]},
        "imager": hex(imager),
        "ctrl_drvparam": hex(ctrl_drvparam),
        "rec_off": hex(rec_off),
        "modes": [hex(m) for m in REC_MODES],
        "summary": {
            "window": [7040, 4672],
            "crop": [7040, 4672] if not is_57k else [5760, 3840],
            "first_stage": [7040, 4688],
            "front_end": [3840, 2160] if not is_57k else [5760, 3840],
            "readout_length": 2382,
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
        f"/* Generated by src/a7iv_602/gen_a7iv_studio.py ({CAMERA}, firmware {FW_VER}). Do not edit. */",
        f"/* {len(patches)} sites, MULTI_REC (0x8c0, 0x880). */",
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
        lines.append(f"    {{ 0x{addr:x}UL, {len(old)}, site{i}_old, site{i}_new, 0, 0 }},")
    lines += [
        "};",
        "static const u32 cp_nsites = sizeof cp_sites / sizeof cp_sites[0];",
        "",
    ]

    og_struct = {
        "imager": imager,
        "ctrl_drvparam": ctrl_drvparam,
        "rec_off": rec_off,
        "patches": patches,
    }
    return design, "\n".join(lines), og_struct


def build_ogsq(cp: bytes) -> tuple[dict, str, dict]:
    return _build_sensor_pack(
        cp,
        "ogsq_a7iv_602",
        "Exact 3:2 (7040x4672 -> 3840x2560) sensor readout across modes 0x8c0 & 0x880 (MULTI_REC NTSC/PAL)",
        SQ_PICTURE_U16_RULES,
        SQ_PICTURE_U16_RULES,
        is_57k=False,
    )


def build_og57n(cp: bytes) -> tuple[dict, str, dict]:
    return _build_sensor_pack(
        cp,
        "og57n_a7iv_602",
        "Native 1:1 5.7K (7040x4672 -> 5760x3840) sensor readout across modes 0x8c0 & 0x880 (MULTI_REC NTSC/PAL)",
        OG57_L_U16_RULES,
        OG57_R_U16_RULES,
        is_57k=True,
    )


# --------------------------------------------------------------------------- L16/L17, S16/S17, N16/N17, K16/K17: CP RAM words

def emit_words_h(design_name: str, words: list[dict], guards: list[dict], ordered: bool = False) -> str:
    order_note = " (ordered)" if ordered else ""
    lines = [
        f"/* Generated by src/a7iv_602/gen_a7iv_studio.py from {design_name}. Do not edit. */",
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
    # Verify movw r4,#0xc734 / movt r4,#0x143 at 0x4293ec
    assert cp[0x4293EC - CP_BASE : 0x4293FC - CP_BASE].hex() == "4cf23474294604223346c0f243142060"
    words = [{
        "ram_address": "0x143c7bc",
        "old": "000f7008",
        "new": "000f000a",
        "note": "size class 3, second entry: output 3840x2160 -> 3840x2560",
    }]
    guards = [
        {"ram_address": "0x143c7b4", "bytes": "000f70083e040000", "note": "entry before: 3840x2160, memory id 0x43e"},
        {"ram_address": "0x143c7c0", "bytes": "d9020000", "note": "class 3 second entry memory id 0x2d9"},
    ]
    design = {
        "schema_version": 1,
        "design": "outsz2560_a7iv_602",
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
    return design, emit_words_h("outsz2560_a7iv_602", words, guards)


def build_lcdfill(cp: bytes) -> tuple[dict, str]:
    word_specs = [
        (0x01E4BCC, "03000000", "00000000", "VDF fit mode for 16:9 picture on 3:2 panel: 3 letterbox -> 0 fill"),
        (0x0D7B5A0, "00002600", "00000000", "cpActAfWindow (0x128438): x,y (0,38) -> (0,0)"),
        (0x0D7B5A4, "80029401", "8002e001", "cpActAfWindow (0x128438): w,h (640,404) -> (640,480)"),
        (0x0D7B618, "00002600", "00000000", "cpActAfWindowRemoteSend (0x128d60): x,y (0,38) -> (0,0)"),
        (0x0D7B61C, "80029401", "8002e001", "cpActAfWindowRemoteSend (0x128d60): w,h (640,404) -> (640,480)"),
        (0x0D7B690, "00002600", "00000000", "cpActTrackingFrame (0x1297e8): x,y (0,38) -> (0,0)"),
        (0x0D7B694, "80029401", "8002e001", "cpActTrackingFrame (0x1297e8): w,h (640,404) -> (640,480)"),
    ]
    words = []
    for addr, old_h, new_h, note in word_specs:
        off = addr - CP_BASE
        assert cp[off : off + 4] == bytes.fromhex(old_h), hex(addr)
        words.append({"ram_address": hex(addr), "old": old_h, "new": new_h, "note": note})

    guard_specs = [
        (0x01E4BBC, 16, "VDF table routine + prev entry"),
        (0x01E4BD0, 16, "VDF table trailing entries"),
        (0x0D7B590, 16, "cpActAfWindow row 1 columns before 0x2600"),
        (0x0D7B5A8, 16, "cpActAfWindow row 1 columns after 0x194"),
        (0x0D7B608, 16, "cpActAfWindowRemoteSend row 1 columns before"),
        (0x0D7B620, 16, "cpActAfWindowRemoteSend row 1 columns after"),
        (0x0D7B680, 16, "cpActTrackingFrame row 1 columns before"),
        (0x0D7B698, 16, "cpActTrackingFrame row 1 columns after"),
    ]
    guards = []
    for addr, ln, note in guard_specs:
        off = addr - CP_BASE
        guards.append({"ram_address": hex(addr), "bytes": cp[off : off + ln].hex(), "note": note})

    design = {
        "schema_version": 1,
        "design": "lcdfill_a7iv_602",
        "build": BUILD,
        "camera": CAMERA,
        "firmware": FW_VER,
        "version_txt": VERSION_TXT,
        "title": "Rear LCD 3:2 fill (VDF 0x1e4bcc) & AF/tracking frame tables (0xd7b5a0/618/690)",
        "persistent_writes": False,
        "artifact_sha256": {"cpapp-b.bin": EXPECTED_SHAS["cpapp-b.bin"]},
        "sites": words,
        "guards": guards,
    }
    return design, emit_words_h("lcdfill_a7iv_602", words, guards)


def build_nr_off(cp: bytes) -> tuple[dict, str]:
    assert cp[0x431748 - CP_BASE : 0x431758 - CP_BASE].hex() == "c0f2431250440aeb040192f8ad20032a"
    assert cp[0x32B754 - CP_BASE : 0x32B764 - CP_BASE].hex() == "49f28002c0f2a31292f88020002a7dd0"
    words = [
        {
            "ram_address": "0x143ca54",
            "old": "00000000",
            "new": "00010000",
            "note": "Temporal NR CamNrv bypass byte (0x0143ca55 = 1)",
        },
        {
            "ram_address": "0x1a39188",
            "old": "00000000",
            "new": "00010000",
            "note": "Spatial NR CAMNRS bypass byte (0x01a39189 = 1)",
        },
    ]
    guards = [
        {"ram_address": "0x0431748", "bytes": cp[0x431748 - CP_BASE : 0x431758 - CP_BASE].hex(), "note": "CamNrv ldrb [0x0143c9a8 + 0xad]"},
        {"ram_address": "0x032b754", "bytes": cp[0x32B754 - CP_BASE : 0x32B764 - CP_BASE].hex(), "note": "sjob_IsCamNrsDisabled load/compare"},
        {"ram_address": "0x0339d78", "bytes": cp[0x339D78 - CP_BASE : 0x339D88 - CP_BASE].hex(), "note": "CAMNRS::job_YC_CalcParam prologue"},
    ]
    design = {
        "schema_version": 1,
        "design": "nr_off_a7iv_602",
        "build": BUILD,
        "camera": CAMERA,
        "firmware": FW_VER,
        "version_txt": VERSION_TXT,
        "title": "Spatial NR (CAMNRS) + Temporal NR (CamNrv) Off",
        "persistent_writes": False,
        "artifact_sha256": {"cpapp-b.bin": EXPECTED_SHAS["cpapp-b.bin"]},
        "sites": words,
        "guards": guards,
    }
    return design, emit_words_h("nr_off_a7iv_602", words, guards, ordered=True)


def build_og57cp(cp: bytes) -> tuple[dict, str]:
    assert cp[0x430D5C - CP_BASE : 0x430D6C - CP_BASE].hex() == "b0b502af14460d46002b4dd195f238fb"
    assert cp[0xB00C8E - CP_BASE : 0xB00C9E - CP_BASE].hex() == "4ef2803840f280344ff000090026c0f2"
    words = [
        {
            "ram_address": "0x143c9b8",
            "old": "00000000",
            "new": "03000000",
            "note": "split rule unit count 0 -> 3 (4 units, 0x430d5c)",
        },
        {
            "ram_address": "0x1faeb0c",
            "old": "080bfb01",
            "new": "e00bfb01",
            "note": "id table row 241 key-list pointer -> 0x01fb0be0 (key 0x5f2, 30,824,400 B)",
        },
        {
            "ram_address": "0x1faeb08",
            "old": "46040000",
            "new": "3f040000",
            "note": "id table row 241 id 0x446 -> 0x43f",
        },
        {
            "ram_address": "0x143c7c0",
            "old": "d9020000",
            "new": "3f040000",
            "note": "size class 3 second entry output buffer id 0x2d9 -> 0x43f",
        },
        {
            "ram_address": "0x143c7bc",
            "old": "000f7008",
            "new": "8016000f",
            "note": "size class 3 second entry output 3840x2160 -> 5760x3840",
        },
    ]
    guards = [
        {"ram_address": "0x143c7b4", "bytes": "000f70083e040000", "note": "entry before: 3840x2160, memory id 0x43e"},
        {"ram_address": "0x0430d5c", "bytes": cp[0x430D5C - CP_BASE : 0x430D6C - CP_BASE].hex(), "note": "split rule function prologue"},
        {"ram_address": "0x0b00c8e", "bytes": cp[0xB00C8E - CP_BASE : 0xB00C9E - CP_BASE].hex(), "note": "id table setup function prologue"},
    ]
    design = {
        "schema_version": 1,
        "design": "og57cp_a7iv_602",
        "build": BUILD,
        "camera": CAMERA,
        "firmware": FW_VER,
        "version_txt": VERSION_TXT,
        "title": "Coprocessor 5760x3840 split-rule + output buffer 0x43f + size class 3",
        "persistent_writes": False,
        "artifact_sha256": {"cpapp-b.bin": EXPECTED_SHAS["cpapp-b.bin"]},
        "sites": words,
        "guards": guards,
    }
    return design, emit_words_h("og57cp_a7iv_602", words, guards, ordered=True)


# --------------------------------------------------------------------------- L19/L20, V19/V20, K19/K20: MP packs

def emit_mp_h(design_name: str, summary_comment: str, av_first: int, av_bytes: int,
              av_entries: list[tuple[int, int, int, bytes, bytes]],
              lm_entries: list[tuple[int, int, int, bytes, bytes]],
              mp_max: int | None = None) -> str:
    lines = [
        f"/* Generated by src/a7iv_602/gen_a7iv_studio.py ({CAMERA}, firmware {FW_VER}). Do not edit. */",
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


def _find_4k_descs(av: bytes) -> list[dict]:
    desc_off = 0x38393C
    dsize = 0x90
    ndesc = 690
    profiles = ((0x39BCCC, 373), (0x3B2BCC, 317))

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
        key_users.setdefault(key, []).append(i)
        if infr == 0 and codfr in (3, 5) and (w, h) == (3840, 2160) and ((codec == 4) or (codec == 14 and bitl == 1)):
            descs.append({
                "idx": i,
                "desc_off": doff,
                "codec": codec,
                "codfr": codfr,
                "f10": f10,
                "chroma": chroma,
                "bitl": bitl,
                "key": key,
                "prof_off": prof_by_key[key],
            })

    changed_idx = {d["idx"] for d in descs}
    for d in descs:
        others = [u for u in key_users[d["key"]] if u not in changed_idx]
        assert not others, f"key {d['key']} shared with untouched descriptors {others}"
    assert len(descs) == 29
    return descs


def _build_ogfile2560_base_av(av: bytes) -> tuple[list, int]:
    clip_off = 0x381AF0
    unit_off = 0x38389C
    descs = _find_4k_descs(av)

    av_sites = []
    # A3-clip: row 1 (8192, 4320, 1) -> (3840, 2560, 16)
    clip_row1 = clip_off + 0x14
    clip_old = struct.pack("<III", 8192, 4320, 1)
    clip_new = struct.pack("<III", 3840, 2560, 16)
    assert av[clip_row1 : clip_row1 + 12] == clip_old
    av_sites.append((clip_row1, 12, 1, clip_old, clip_new, "A3-clip", "clip-format row 1 -> 3840x2560 class 16"))
    av_sites.append((0x381B54, 16, 0, av[0x381B54 : 0x381B64], b"", "guard", "clip-format row 5 guard"))

    # A0-unit: row 3 -> (0x486, 0x474, 0x477, 0x47a) matching row 2 (4K two-core class)
    unit_row3 = unit_off + 0x30
    unit_old = struct.pack("<4I", 0, 0x473, 0x476, 0x479)
    unit_new = struct.pack("<4I", 0x486, 0x474, 0x477, 0x47A)
    assert av[unit_row3 : unit_row3 + 16] == unit_old
    av_sites.append((unit_row3, 16, 1, unit_old, unit_new, "A0-unit", "unit-type row 3 -> (0x486,0x474,0x477,0x47a)"))
    av_sites.append((0x3838DC, 16, 0, av[0x3838DC : 0x3838EC], b"", "guard", "unit-type row 4 guard"))

    h_old = struct.pack("<H", 2160)
    h_new = struct.pack("<H", 2560)
    h32_old = struct.pack("<I", 2160)
    h32_new = struct.pack("<I", 2560)

    seen_prof = set()
    for d in descs:
        doff = d["desc_off"]
        assert av[doff + 0x80 : doff + 0x82] == h_old
        av_sites.append((doff, 16, 0, av[doff : doff + 16], b"", "guard", f"desc #{d['idx']} header guard"))
        av_sites.append((doff + 0x80, 2, 1, h_old, h_new, "A1-desc", f"desc #{d['idx']} height 2160->2560"))

        po = d["prof_off"]
        key = d["key"]
        if key in seen_prof:
            continue
        seen_prof.add(key)
        assert av[po + 0x06 : po + 0x08] == h_old
        assert av[po + 0x38 : po + 0x3C] == h32_old
        av_sites.append((po + 0x06, 2, 1, h_old, h_new, "A2-profile", f"prof key {key} +0x06 height"))
        av_sites.append((po + 0x38, 4, 1, h32_old, h32_new, "A2-profile", f"prof key {key} +0x38 height"))
        if d["codec"] == 14:
            assert av[po + 0x8C : po + 0x8E] == h_old
            av_sites.append((po + 0x8C, 2, 1, h_old, h_new, "A2-profile", f"prof key {key} +0x8c height"))

    return av_sites, len(descs)


def _format_mp_design(design_name: str, title: str, av_sites: list, lm_sites: list,
                      extra: dict | None = None) -> tuple[dict, str, list, list]:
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
        "design": design_name,
        "build": BUILD,
        "camera": CAMERA,
        "firmware": FW_VER,
        "version_txt": VERSION_TXT,
        "title": title,
        "persistent_writes": False,
        "artifact_sha256": {
            "av-cam.bin": EXPECTED_SHAS["av-cam.bin"],
            "libmpr.so": EXPECTED_SHAS["libmpr.so"],
        },
        **(extra or {}),
        "summary": {
            "av-cam.bin": {"sites": write_cnt_av, "bytes": sum(x[1] for x in av_sites if x[2] == 1), "guards": len(av_sites) - write_cnt_av},
            "libmpr.so": {"sites": write_cnt_lm, "bytes": sum(x[1] for x in lm_sites if x[2] == 1), "guards": len(lm_sites) - write_cnt_lm},
        },
        "patches": [
            {"binary": "av-cam.bin", "kind": k, "file_off": hex(o), "old": s.hex(), "new": t.hex(), "note": n}
            for o, l, kf, s, t, k, n in av_sites if kf == 1
        ] + [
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
    hdr = emit_mp_h(design_name, title, av_min, av_bytes, av_h, lm_h, mp_max=mp_max)
    return design, hdr, av_sites, lm_sites


def build_ogfile2560_nometa(av: bytes, lm: bytes) -> tuple[dict, str, list, list]:
    comb_off = 0x2D32B8
    av_sites, ndesc = _build_ogfile2560_base_av(av)
    h_old, h_new = struct.pack("<H", 2160), struct.pack("<H", 2560)

    lm_sites = [(0x0, 16, 0, lm[0x0:0x10], b"", "guard", "libmpr ELF header anchor")]
    for row in (0, 2, 5, 7):
        ro = comb_off + row * 0x18
        assert lm[ro + 4 : ro + 8] == struct.pack("<HH", 3840, 2160)
        lm_sites.append((ro, 6, 0, lm[ro : ro + 6], b"", "guard", f"COMB row {row} prefix guard"))
        lm_sites.append((ro + 6, 2, 1, h_old, h_new, "L1-comb", f"COMB row {row} height 2160->2560"))

    return _format_mp_design(
        "ogfile2560_nometa_a7iv_602",
        "XAVC HS/S 3840x2560 (23.98p/25p/29.97p) base COMB + av-cam.bin tables (16:9 container tags untouched)",
        av_sites,
        lm_sites,
        {"rates": ["23.98p", "25p", "29.97p"], "descriptor_count": ndesc},
    )


def build_mp4_3x2(av: bytes, lm: bytes) -> tuple[dict, str, list, list]:
    comb_off = 0x2D32B8
    av_sites, ndesc = _build_ogfile2560_base_av(av)
    h_old, h_new = struct.pack("<H", 2160), struct.pack("<H", 2560)

    lm_sites = [(0x0, 16, 0, lm[0x0:0x10], b"", "guard", "libmpr ELF header anchor")]
    for row in (0, 2, 5, 7):
        ro = comb_off + row * 0x18
        assert lm[ro + 4 : ro + 8] == struct.pack("<HH", 3840, 2160)
        lm_sites.append((ro, 6, 0, lm[ro : ro + 6], b"", "guard", f"COMB row {row} prefix guard"))
        lm_sites.append((ro + 6, 2, 1, h_old, h_new, "L1-comb", f"COMB row {row} height 2160->2560"))

    code_specs = [
        (0x182F34, "e0179f1a", "e0379f1a", "L5-mediaprofile", "CompareResolution 3840x2160 cset eq -> cset hs",
         [(0x182F24, 16), (0x182F38, 16)]),
        (0x222750, "20040054", "22040054", "L4-level-avc", "AVC level calc b.eq -> b.hs (2160+)",
         [(0x222740, 16), (0x222754, 16)]),
        (0x2228AC, "c0030054", "c2030054", "L4-level-hevc", "HEVC level calc b.eq -> b.hs (2160+)",
         [(0x22289C, 16), (0x2228B0, 16)]),
        (0x222B90, "060e8152", "06408152", "L4-mp4size", "AVC MP4 track height mov w6,#0x870 -> #0xa00",
         [(0x222B80, 16), (0x222B94, 16)]),
        (0x222BDC, "060e8152", "06408152", "L4-mp4size", "HEVC MP4 track height mov w6,#0x870 -> #0xa00",
         [(0x222BCC, 16), (0x222BE0, 16)]),
        (0x224F98, "01c08352", "01e08152", "L5-playback", "Playback validator width 0x1e00 -> 0xf00",
         [(0x224F88, 16)]),
        (0x224F9C, "011ca272", "0140a172", "L5-playback", "Playback validator height 0x10e0 -> 0xa00",
         [(0x224FA0, 16)]),
        (0x252FC4, "a0ff08a9", "bf0308a9", "L4-nrt", "NrtMetaWrapper::Init zeroes b_pixelAspectValid + empty string ptr",
         [(0x252FBC, 8), (0x252FD0, 4), (0x253000, 4), (0x253008, 12)]),
        (0x252FC8, "e20315aa", "bf7f09a9", "L4-nrt", "NrtMetaWrapper::Init zeroes string length + SSO NUL", []),
        (0x252FCC, "80ba4079", "84ba4079", "L4-nrt", "NrtMetaWrapper::Init loads pixel width into w4", []),
        (0x252FD4, "bf630239", "e20315aa", "L4-nrt", "NrtMetaWrapper::Init sets arg2 x2 = x21 (&VideoLayout)", []),
        (0x252FD8, "a07300b9", "80be4079", "L4-nrt", "NrtMetaWrapper::Init loads stock height into w0", []),
        (0x252FDC, "80be4079", "874a40b9", "L4-nrt", "NrtMetaWrapper::Init loads aspectRatio enum into w7", []),
        (0x252FE0, "bf030239", "1fc02171", "L4-nrt", "NrtMetaWrapper::Init tests height == 2160 (0x870)", []),
        (0x252FE4, "a07700b9", "e008417a", "L4-nrt", "NrtMetaWrapper::Init ccmp w7, #1, #0, eq (2160 && 16:9)", []),
        (0x252FE8, "20008052", "e5079f1a", "L4-nrt", "NrtMetaWrapper::Init cset w5, ne (b_aspectValid)", []),
        (0x252FEC, "bfa30239", "06408152", "L4-nrt", "NrtMetaWrapper::Init mov w6, #0xa00 (2560)", []),
        (0x252FF0, "a0e30139", "c000801a", "L4-nrt", "NrtMetaWrapper::Init csel w0, w6, w0, eq (numOfVerticalLine)", []),
        (0x252FF4, "804a40b9", "a4030e29", "L4-nrt", "NrtMetaWrapper::Init stores VideoLayout pixel + vertical line", []),
        (0x252FF8, "bfaf00b9", "a51f0f29", "L4-nrt", "NrtMetaWrapper::Init stores b_aspectValid + aspectRatio", []),
        (0x252FFC, "a07f00b9", "bf5700f9", "L4-nrt", "NrtMetaWrapper::Init zeroes trailing VideoLayout optional field", []),
    ]
    for off, old_h, new_h, kind, note, g_list in code_specs:
        old_b, new_b = bytes.fromhex(old_h), bytes.fromhex(new_h)
        assert lm[off : off + 4] == old_b, f"libmpr mismatch at 0x{off:x}"
        lm_sites.append((off, 4, 1, old_b, new_b, kind, note))
        for goff, gln in g_list:
            assert 1 <= gln <= 16
            lm_sites.append((goff, gln, 0, lm[goff : goff + gln], b"", "guard", f"code guard near 0x{off:x}"))

    return _format_mp_design(
        "mp4_3x2_a7iv_602",
        "XAVC HS/S 3840x2560 (23.98p/25p/29.97p) + Native 3:2 MP4/NrtMetaWrapper/Playback",
        av_sites,
        lm_sites,
        {"rates": ["23.98p", "25p", "29.97p"], "descriptor_count": ndesc},
    )


def build_ogfile57(av: bytes, lm: bytes) -> tuple[dict, str, list, list]:
    clip_off = 0x381AF0
    unit_off = 0x38389C
    comb_off = 0x2D32B8
    descs = _find_4k_descs(av)

    av_sites = []
    # A3-clip: row 1 (8192, 4320, 1) -> (5760, 3840, 16)
    clip_row1 = clip_off + 0x14
    clip_old = struct.pack("<III", 8192, 4320, 1)
    clip_new = struct.pack("<III", 5760, 3840, 16)
    assert av[clip_row1 : clip_row1 + 12] == clip_old
    av_sites.append((clip_row1, 12, 1, clip_old, clip_new, "A3-clip", "clip-format row 1 -> 5760x3840 class 16"))
    av_sites.append((0x381B54, 16, 0, av[0x381B54 : 0x381B64], b"", "guard", "clip-format row 5 guard"))

    # A0-unit: row 3 -> (0x486, 0x474, 0x477, 0x47a)
    unit_row3 = unit_off + 0x30
    unit_old = struct.pack("<4I", 0, 0x473, 0x476, 0x479)
    unit_new = struct.pack("<4I", 0x486, 0x474, 0x477, 0x47A)
    assert av[unit_row3 : unit_row3 + 16] == unit_old
    av_sites.append((unit_row3, 16, 1, unit_old, unit_new, "A0-unit", "unit-type row 3 -> (0x486,0x474,0x477,0x47a)"))
    av_sites.append((0x3838DC, 16, 0, av[0x3838DC : 0x3838EC], b"", "guard", "unit-type row 4 guard"))

    wh16_old = struct.pack("<HH", 3840, 2160)
    wh16_new = struct.pack("<HH", 5760, 3840)
    wh32_old = struct.pack("<II", 3840, 2160)
    wh32_new = struct.pack("<II", 5760, 3840)

    seen_prof = set()
    for d in descs:
        doff = d["desc_off"]
        av_sites.append((doff, 16, 0, av[doff : doff + 16], b"", "guard", f"desc #{d['idx']} header guard"))

        f38_old = struct.pack("<II", 0, 1)
        f38_new = struct.pack("<II", 2, 6)
        assert av[doff + 0x38 : doff + 0x40] == f38_old
        av_sites.append((doff + 0x38, 8, 1, f38_old, f38_new, "A1-desc", f"desc #{d['idx']} f38 (0,1)->(2,6)"))

        uc_wh_old = av[doff + 0x78 : doff + 0x82]
        assert uc_wh_old[0] == 0 and uc_wh_old[6:10] == wh16_old
        uc_wh_new = bytes([2]) + uc_wh_old[1:6] + wh16_new
        av_sites.append((doff + 0x78, 10, 1, uc_wh_old, uc_wh_new, "A1-desc", f"desc #{d['idx']} UseCore=2 + 5760x3840"))

        assert av[doff + 0x85] == 3
        av_sites.append((doff + 0x85, 1, 1, b"\x03", b"\x01", "A4-pred", f"desc #{d['idx']} PredMode 3->1"))

        po = d["prof_off"]
        key = d["key"]
        if key in seen_prof:
            continue
        seen_prof.add(key)

        assert av[po + 0x04 : po + 0x08] == wh16_old
        assert av[po + 0x34 : po + 0x3C] == wh32_old
        av_sites.append((po + 0x04, 4, 1, wh16_old, wh16_new, "A2-profile", f"prof key {key} +0x04 5760x3840"))
        av_sites.append((po + 0x34, 8, 1, wh32_old, wh32_new, "A2-profile", f"prof key {key} +0x34 5760x3840"))

        p4c_old = av[po + 0x4C : po + 0x58]
        w4c, unk14, m1, m2, m3, m4, z4 = struct.unpack("<IH4BH", p4c_old)
        assert w4c == 5760 and unk14 == 14 and z4 == 0
        p4c_new = struct.pack("<IH4BH", 8640, unk14, m1, m2, m3, m4, 1920)
        av_sites.append((po + 0x4C, 12, 1, p4c_old, p4c_new, "A2-profile", f"prof key {key} +0x4c 8640/1920"))

        is_hi = d["f10"] in (21, 24, 26)
        if d["codec"] == 14:
            assert av[po + 0x8A : po + 0x8E] == wh16_old
            assert av[po + 0x97] == 3
            assert av[po + 0x9E] == 0x96
            av_sites.append((po + 0x8A, 4, 1, wh16_old, wh16_new, "A2-profile", f"prof key {key} +0x8a 5760x3840"))
            av_sites.append((po + 0x97, 1, 1, b"\x03", b"\x01", "A4-mparam", f"prof key {key} MParam 0x97 3->1"))
            av_sites.append((po + 0x9E, 1, 1, b"\x96", bytes([0xB7 if is_hi else 0xB4]), "A2-level", f"prof key {key} HEVC level"))
            if is_hi:
                for roff, new_val in (
                    (0xAC, bytes.fromhex("02000000a2e11100")),
                    (0xB4, bytes.fromhex("0900000086280000")),
                    (0xBC, bytes.fromhex("070000007e880200")),
                ):
                    av_sites.append((po + roff, 8, 1, av[po + roff : po + roff + 8], new_val, "A2-rate", f"prof key {key} +0x{roff:x} 300M"))
        else:
            assert av[po + 0x8E : po + 0x92] == wh16_old
            assert av[po + 0x9B] == 3
            assert av[po + 0xA7] == 0x33
            av_sites.append((po + 0x8E, 4, 1, wh16_old, wh16_new, "A2-profile", f"prof key {key} +0x8e 5760x3840"))
            av_sites.append((po + 0x9B, 1, 1, b"\x03", b"\x01", "A4-mparam", f"prof key {key} MParam 0x9b 3->1"))
            av_sites.append((po + 0xA7, 1, 1, b"\x33", bytes([0x3D if is_hi else 0x3C]), "A2-level", f"prof key {key} AVC level"))
            if is_hi:
                for roff, new_val in (
                    (0xB0, bytes.fromhex("02000000a2e11100")),
                    (0xB8, bytes.fromhex("0900000086280000")),
                    (0xC0, bytes.fromhex("070000007e880200")),
                ):
                    av_sites.append((po + roff, 8, 1, av[po + roff : po + roff + 8], new_val, "A2-rate", f"prof key {key} +0x{roff:x} 300M"))

    # libmpr.so: 4 COMB + 10 AArch64 code sites (v4 layout) + adjacent <=16 B guards
    lm_sites = [(0x0, 16, 0, lm[0x0:0x10], b"", "guard", "libmpr ELF header anchor")]
    for row in (0, 2, 5, 7):
        ro = comb_off + row * 0x18
        assert lm[ro + 4 : ro + 8] == wh16_old
        lm_sites.append((ro, 4, 0, lm[ro : ro + 4], b"", "guard", f"COMB row {row} prefix guard"))
        lm_sites.append((ro + 4, 4, 1, wh16_old, wh16_new, "L1-comb", f"COMB row {row} 5760x3840"))

    code_specs = [
        (0x11F4E0, "2090801a", "00008052", "L3-elst", "HEVC elst start frames -> 0 (M=1)",
         [(0x11F4D0, 16), (0x11F4E4, 16)]),
        (0x222B90, "060e8152", "06e08152", "L4-mp4size", "AVC MP4 track height -> 3840",
         [(0x222B80, 16)]),
        (0x222B94, "07e08152", "07d08252", "L4-mp4size", "AVC MP4 track width -> 5760",
         [(0x222B98, 16)]),
        (0x222BDC, "060e8152", "06e08152", "L4-mp4size", "HEVC MP4 track height -> 3840",
         [(0x222BCC, 16)]),
        (0x222BE0, "07e08152", "07d08252", "L4-mp4size", "HEVC MP4 track width -> 5760",
         [(0x222BE4, 16)]),
        (0x224174, "01c08352", "01d08252", "L4-mp4size", "stsd entry setup 7680 -> 5760",
         [(0x224164, 16), (0x224178, 16)]),
        (0x225728, "23544079", "03e08152", "L4-mp4size", "PROF AVC width read -> const 3840",
         [(0x225718, 16), (0x22572C, 16)]),
        (0x225B64, "20544079", "00e08152", "L4-mp4size", "PROF HEVC chroma 2 width -> const 3840",
         [(0x225B54, 16), (0x225B68, 16)]),
        (0x225BA8, "20544079", "00e08152", "L4-mp4size", "PROF HEVC chroma 1 width -> const 3840",
         [(0x225B98, 16), (0x225BAC, 16)]),
        (0x225D88, "00c08352", "00d08252", "L4-mp4size", "PROF pixel aspect 7680 -> 5760",
         [(0x225D78, 16), (0x225D8C, 16)]),
    ]
    for off, old_h, new_h, kind, note, g_list in code_specs:
        old_b, new_b = bytes.fromhex(old_h), bytes.fromhex(new_h)
        assert lm[off : off + 4] == old_b, f"libmpr mismatch at 0x{off:x}"
        lm_sites.append((off, 4, 1, old_b, new_b, kind, note))
        for goff, gln in g_list:
            assert 1 <= gln <= 16
            lm_sites.append((goff, gln, 0, lm[goff : goff + gln], b"", "guard", f"code guard near 0x{off:x}"))

    return _format_mp_design(
        "ogfile57r300m1_a7iv_602",
        "Native 5.7K (5760x3840) XAVC S/HS 300M M=1 + stsd/PROF/elst",
        av_sites,
        lm_sites,
        {"rates": ["23.98p", "25p", "29.97p"], "descriptor_count": len(descs)},
    )


# --------------------------------------------------------------------------- Q19/Q20: Fused safe_daily

def build_fused_safe_daily(cp: bytes, dmm_struct: dict, og_struct: dict,
                           outsz_des: dict, lcd_des: dict,
                           ogf_av: list, ogf_lm: list) -> str:
    id_files = [
        ("/libmpr.so", bytes.fromhex(EXPECTED_SHAS["libmpr.so"])),
        ("/libsencore.so", bytes.fromhex(EXPECTED_SHAS["libsencore.so"])),
        ("/libJiritsu.so", bytes.fromhex(EXPECTED_SHAS["libJiritsu.so"])),
    ]
    id_pages = [(pg, hashlib.sha256(cp[pg - CP_BASE : pg - CP_BASE + 4096]).digest()) for pg in ID_PAGES]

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

    mp_av_ents = []
    for off, ln, kind, st, tg, _kname, _note in ogf_av:
        poff = pool_add((st + tg) if kind == 1 else st)
        mp_av_ents.append((off, poff, ln, kind))

    mp_lm_ents = []
    for off, ln, kind, st, tg, _kname, _note in ogf_lm:
        poff = pool_add((st + tg) if kind == 1 else st)
        mp_lm_ents.append((off, poff, ln, kind))

    assert len(mp_pool) <= 8192, f"mp_pool {len(mp_pool)} exceeds 8192 clean-room limit"

    ram_words = outsz_des["sites"] + lcd_des["sites"]
    ram_guards = outsz_des["guards"] + lcd_des["guards"]

    av_first = min(x[0] for x in ogf_av) & ~0xFFF
    av_last = (max(x[0] + x[1] for x in ogf_av) + 0xFFF) & ~0xFFF

    lines = [
        f"/* Generated by src/a7iv_602/gen_a7iv_studio.py fused safe_daily ({CAMERA}, firmware {FW_VER}). Do not edit. */",
        '#define FUSED_LABEL "safe_daily_a7iv"',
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
    for addr, _soff, fb in dmm_struct["parents"]:
        lines.append(f"    {{ 0x{addr:x}U, 0xffU, {{ {c_byte_list(fb)} }} }},")
    lines.append("};")
    lines.append("static const u32 dmm_busy_keys[] = { " + ", ".join(f"0x{k:x}U" for k in dmm_struct["busy_keys"]) + " };")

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

    lines.append("static const struct ram_word ram_words[] = {")
    for w in ram_words:
        lines.append(f"    {{ {w['ram_address']}U, {{ {c_byte_list(bytes.fromhex(w['old']))} }}, {{ {c_byte_list(bytes.fromhex(w['new']))} }} }},")
    lines.append("};")
    lines.append("static const struct ram_guard ram_guards[] = {")
    for g in ram_guards:
        gb = bytes.fromhex(g["bytes"])
        lines.append(f"    {{ {g['ram_address']}U, {len(gb)}U, {{ {c_byte_list_padded(gb, 16)} }} }},")
    lines.append("};")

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

def build_read_expected(cp: bytes, av: bytes,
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

    blobs: list[bytes] = []
    blob_map: dict[bytes, str] = {}

    def ref_blob(b: bytes) -> str:
        if b not in blob_map:
            name = f"B{len(blobs)}"
            blobs.append(b)
            blob_map[b] = name
        return blob_map[b]

    cp_rows = []
    for i, (addr, old, new, kind, _note) in enumerate(og_struct["patches"]):
        nm = f"og_pic_{i}" if kind == "R" else f"og_cell_{i}"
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
        ("unit_rows_0_2", 0x38389C, 48, hashlib.sha256(av[0x38389C : 0x38389C + 48]).digest()),
        ("clip_rows_2_5", 0x381B10, 84, hashlib.sha256(av[0x381B10 : 0x381B10 + 84]).digest()),
    ]
    av_lo = min(o for o, *_ in av_sites_ro) & ~0xFFF
    av_hi = max(o + l for o, l, *_ in av_sites_ro)
    lm_hdr_offs = sorted(
        off for off, _ln, k, _st, _tg, kind, _note in ogf_lm
        if k == 1 and kind != "L1-comb"
    )

    dump_ranges = [
        ("shadow", 0x0BF4000, 2),
        ("context", 0x0D94000, 4),
        ("kprint", 0x00C0000, 8),
        ("sizetable", 0x143C000, 1),
        ("dmm_units", 0x1F73000, 6),
        ("display", 0x01E4000, 1),
        ("frametab", 0x0D7B000, 1),
    ]

    lines = [
        f"/* Generated by src/a7iv_602/gen_a7iv_studio.py ({CAMERA}, firmware {FW_VER}). Do not edit. */",
        "#ifndef DUMP",
        "#define DUMP 0",
        "#endif",
    ]
    for i, b in enumerate(blobs):
        assert len(b) <= 8192
        lines.append(f"static const unsigned char B{i}[] = {{{','.join(str(x) for x in b)}}};")
    lines.append(f"static const unsigned char ro_mp_pool[{len(ro_mp_pool)}] = {{{','.join(str(x) for x in ro_mp_pool)}}};")

    lines += [
        '#define A7IV_LABEL "a7ivread_v1"',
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

def _check_cp_stack(writes: list[tuple[str, int, int]], guards: list[tuple[str, int, int]]) -> None:
    writes_sorted = sorted(writes, key=lambda x: x[1])
    for (t1, s1, e1), (t2, s2, e2) in zip(writes_sorted, writes_sorted[1:]):
        assert e1 <= s2, f"CP site overlap: {t1} [0x{s1:x}..0x{e1:x}) vs {t2} [0x{s2:x}..0x{e2:x})"
    for gt, gs, ge in guards:
        for wt, ws, we in writes_sorted:
            assert ge <= ws or gs >= we, f"CP guard {gt} [0x{gs:x}..0x{ge:x}) overlaps write {wt} [0x{ws:x}..0x{we:x})"


def _check_mp_stack(av_lists: list[tuple[str, list]], lm_lists: list[tuple[str, list]]) -> None:
    for bname, lists in (("av-cam.bin", av_lists), ("libmpr.so", lm_lists)):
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


def verify_cross_pack_disjointness(dmm_s: dict, og_s: dict, outsz_d: dict, lcd_d: dict, nr_d: dict,
                                     ogf_av: list, ogf_lm: list,
                                     og57n_s: dict, og57cp_d: dict,
                                     og57_av: list, og57_lm: list) -> None:
    dmm_w = [("L13", addr, addr + len(sb)) for addr, sb, _nb in dmm_s["sites"]]
    s16_w = [("S16", int(w["ram_address"], 16), int(w["ram_address"], 16) + 4) for w in lcd_d["sites"]]
    n16_w = [("N16", int(w["ram_address"], 16), int(w["ram_address"], 16) + 4) for w in nr_d["sites"]]
    l5_w = [("L5", addr, addr + len(old)) for addr, old, _new, _k, _n in og_s["patches"]]
    l16_w = [("L16", int(w["ram_address"], 16), int(w["ram_address"], 16) + 4) for w in outsz_d["sites"]]
    k5_w = [("K5", addr, addr + len(old)) for addr, old, _new, _k, _n in og57n_s["patches"]]
    k16_w = [("K16", int(w["ram_address"], 16), int(w["ram_address"], 16) + 4) for w in og57cp_d["sites"]]

    def _g(tag: str, d: dict) -> list[tuple[str, int, int]]:
        out = []
        for g in d["guards"]:
            a = int(g["ram_address"], 16)
            ln = len(bytes.fromhex(g["bytes"]))
            assert ln <= 16, f"{tag} guard > 16 B"
            out.append((tag, a, a + ln))
        return out

    # 1. Verify 4K stack (L13 + L5 + L16 + S16 + N16 + L19/V19) is strictly disjoint
    _check_cp_stack(dmm_w + l5_w + l16_w + s16_w + n16_w, _g("L16", outsz_d) + _g("S16", lcd_d) + _g("N16", nr_d))
    _check_mp_stack([("V19", ogf_av)], [("V19", ogf_lm)])

    # 2. Verify 5.7K standalone stack (L13 + K5 + K16 + S16 + N16 + K19) is strictly disjoint
    _check_cp_stack(dmm_w + k5_w + k16_w + s16_w + n16_w, _g("K16", og57cp_d) + _g("S16", lcd_d) + _g("N16", nr_d))
    _check_mp_stack([("K19", og57_av)], [("K19", og57_lm)])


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
    nometa_des, nometa_h, _nm_av, _nm_lm = build_ogfile2560_nometa(av, lm)
    ogf_des, ogf_h, ogf_av, ogf_lm = build_mp4_3x2(av, lm)

    og57n_des, og57n_h, og57n_s = build_og57n(cp)
    og57cp_des, og57cp_h = build_og57cp(cp)
    og57mp_des, og57mp_h, og57_av, og57_lm = build_ogfile57(av, lm)

    verify_cross_pack_disjointness(
        dmm_s, og_s, outsz_des, lcd_des, nr_des, ogf_av, ogf_lm,
        og57n_s, og57cp_des, og57_av, og57_lm,
    )

    fused_h = build_fused_safe_daily(cp, dmm_s, og_s, outsz_des, lcd_des, ogf_av, ogf_lm)
    read_h, read_json = build_read_expected(cp, av, dmm_s, og_s, outsz_des, lcd_des, ogf_av, ogf_lm)

    write_json(DESIGNS_DIR / "dmmwb_a7iv_602.json", dmm_des)
    write_json(DESIGNS_DIR / "ogsq_a7iv_602.json", og_des)
    write_json(DESIGNS_DIR / "outsz2560_a7iv_602.json", outsz_des)
    write_json(DESIGNS_DIR / "lcdfill_a7iv_602.json", lcd_des)
    write_json(DESIGNS_DIR / "nr_off_a7iv_602.json", nr_des)
    write_json(DESIGNS_DIR / "ogfile2560_nometa_a7iv_602.json", nometa_des)
    write_json(DESIGNS_DIR / "mp4_3x2_a7iv_602.json", ogf_des)
    write_json(DESIGNS_DIR / "og57n_a7iv_602.json", og57n_des)
    write_json(DESIGNS_DIR / "og57cp_a7iv_602.json", og57cp_des)
    write_json(DESIGNS_DIR / "ogfile57r300m1_a7iv_602.json", og57mp_des)

    write_text(HERE / "expected_dmm_dmmwb_a7iv_602.h", dmm_h)
    write_text(HERE / "expected_sites_ogsq_a7iv_602.h", og_h)
    write_text(HERE / "expected_words_outsz2560_a7iv_602.h", outsz_h)
    write_text(HERE / "expected_words_lcdfill_a7iv_602.h", lcd_h)
    write_text(HERE / "expected_words_nr_off_a7iv_602.h", nr_h)
    write_text(HERE / "expected_mp_ogfile2560_nometa_a7iv_602.h", nometa_h)
    write_text(HERE / "expected_mp_ogfile2560_a7iv_602.h", ogf_h)
    write_text(HERE / "expected_sites_og57n_a7iv_602.h", og57n_h)
    write_text(HERE / "expected_words_og57cp_a7iv_602.h", og57cp_h)
    write_text(HERE / "expected_mp_ogfile57r300m1_a7iv_602.h", og57mp_h)
    write_text(HERE / "expected_fused_safe_daily_a7iv_602.h", fused_h)
    write_text(HERE / "a7iv_expected.h", read_h)
    write_json(HERE / "a7iv_expected.json", read_json)

    print(
        f"gen_a7iv_studio.py: OK | DMM={len(dmm_des['sites'])}, OGSQ={len(og_des['patches'])}, "
        f"OUTSZ={len(outsz_des['sites'])}, LCD={len(lcd_des['sites'])}, NR={len(nr_des['sites'])}, "
        f"L19=(av:{nometa_des['summary']['av-cam.bin']['sites']},lm:{nometa_des['summary']['libmpr.so']['sites']}), "
        f"V19=(av:{ogf_des['summary']['av-cam.bin']['sites']},lm:{ogf_des['summary']['libmpr.so']['sites']}), "
        f"K5={len(og57n_des['patches'])}, K16={len(og57cp_des['sites'])}, "
        f"K19=(av:{og57mp_des['summary']['av-cam.bin']['sites']},lm:{og57mp_des['summary']['libmpr.so']['sites']})"
    )


if __name__ == "__main__":
    main()
