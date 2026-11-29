#!/usr/bin/env python3
"""Clean-room DMM pool accounting, M1/M2 root-cause verifier, and rebalance solver.

All constants are verified structural properties of the BIONZ XR CXD90057 DMM
pool tree across fx3_702, a7s3_501, and zve1_202. Strictly 100% offline.
"""
from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import Any

MiB = 1024 * 1024
KiB = 1024

POOL_ROOT_031_BYTES = 0x18300000  # 387.00 MiB (3*0x039 + 3*0x2ac)
POOL_039_STOCK_BYTES = 0x06600000  # 102.00 MiB (106,954,752 B)
POOL_2AC_STOCK_BYTES = 0x01B00000  # 27.00 MiB each (3x = 81.00 MiB)
LAYOUT_039_TOTAL_STOCK = 0x06540000  # 101.25 MiB (106,168,320 B)
POOL_039_SLACK_BYTES = POOL_039_STOCK_BYTES - LAYOUT_039_TOTAL_STOCK  # 768 KiB (0xc0000)

SLOT_03F6_STOCK_BYTES = 0x0032A000  # 3,317,760 B
SLOT_03F1_STOCK_BYTES = 0x00CA8000  # 13,271,040 B
SLOT_03F1_4224_BYTES = 0x00E40000   # 14,942,208 B
SLOT_07FD_SHRINK_BYTES = 0x00100000  # 1,048,576 B (1.00 MiB)

STILL_075F_BYTES = 0x03F48000  # 63.28 MiB (66,355,200 B) in 3x 0x2ac (S3 / ZV-E1)
MOVIE_0580_BYTES = 0x032A0000  # 50.625 MiB (53,084,160 B) in 0x2ac / 0x039

REBALANCE_DELTA_BYTES = 0x00CC0000  # 12.75 MiB (8*0xe40000 + 768KiB slack - 0x6600000)
POOL_039_SOLVED_BYTES = POOL_039_STOCK_BYTES + REBALANCE_DELTA_BYTES  # 0x072c0000 (114.75 MiB)
POOL_2AC_SOLVED_BYTES = POOL_2AC_STOCK_BYTES - (REBALANCE_DELTA_BYTES // 3)  # 0x016c0000 (22.75 MiB)


@dataclass(frozen=True)
class PoolSimulationResult:
    scenario: str
    hd_total_bytes: int
    hd_pool_limit_bytes: int
    hd_overflow_bytes: int
    k4_total_bytes: int
    k4_pool_limit_bytes: int
    k4_overflow_bytes: int
    k4_valid_03f1_slots: int
    k4_phantom_07fd_slots: int
    root_031_sum_bytes: int
    sib_2ac_total_bytes: int
    sib_2ac_fits_075f: bool
    sib_2ac_fits_0580: bool

    @property
    def ok_all(self) -> bool:
        return (
            self.hd_overflow_bytes <= 0
            and self.k4_overflow_bytes <= 0
            and self.k4_phantom_07fd_slots == 0
            and self.k4_valid_03f1_slots == 8
            and self.root_031_sum_bytes == POOL_ROOT_031_BYTES
            and self.sib_2ac_fits_075f
            and self.sib_2ac_fits_0580
        )


def simulate_dmm_scenario(scenario: str) -> PoolSimulationResult:
    """Simulate pool accounting for stock, dmm7slot_broken, bisect_m1, bisect_m2_solved, m4_stock."""
    if scenario == "stock" or scenario == "m4_stock":
        hd_tot = 28 * SLOT_03F6_STOCK_BYTES + SLOT_03F1_STOCK_BYTES
        k4_tot = 8 * SLOT_03F1_STOCK_BYTES
        p039_hd = POOL_039_STOCK_BYTES
        p039_4k = POOL_039_STOCK_BYTES
        p2ac = POOL_2AC_STOCK_BYTES
        valid_slots = 8
        phantom_slots = 0
    elif scenario == "dmm7slot_broken":
        hd_tot = 28 * SLOT_03F6_STOCK_BYTES + SLOT_03F1_4224_BYTES
        k4_tot = 7 * SLOT_03F1_4224_BYTES + SLOT_07FD_SHRINK_BYTES
        p039_hd = POOL_039_STOCK_BYTES
        p039_4k = POOL_039_STOCK_BYTES
        p2ac = POOL_2AC_STOCK_BYTES
        valid_slots = 7
        phantom_slots = 1
    elif scenario == "bisect_r41_m1_fixed":
        hd_tot = 28 * SLOT_03F6_STOCK_BYTES + SLOT_03F1_STOCK_BYTES
        k4_tot = 7 * SLOT_03F1_4224_BYTES + SLOT_07FD_SHRINK_BYTES
        p039_hd = POOL_039_STOCK_BYTES
        p039_4k = POOL_039_STOCK_BYTES
        p2ac = POOL_2AC_STOCK_BYTES
        valid_slots = 7
        phantom_slots = 1
    elif scenario == "bisect_r42_m2_solved":
        hd_tot = 28 * SLOT_03F6_STOCK_BYTES + SLOT_03F1_STOCK_BYTES
        k4_tot = 8 * SLOT_03F1_4224_BYTES
        p039_hd = POOL_039_STOCK_BYTES
        p039_4k = POOL_039_SOLVED_BYTES
        p2ac = POOL_2AC_SOLVED_BYTES
        valid_slots = 8
        phantom_slots = 0
    else:
        raise ValueError(f"Unknown scenario: {scenario}")

    root_sum = p039_4k + 2 * p039_hd + 3 * p2ac
    sib2ac_tot = 3 * p2ac
    return PoolSimulationResult(
        scenario=scenario,
        hd_total_bytes=hd_tot,
        hd_pool_limit_bytes=p039_hd,
        hd_overflow_bytes=hd_tot - p039_hd,
        k4_total_bytes=k4_tot,
        k4_pool_limit_bytes=p039_4k,
        k4_overflow_bytes=k4_tot - p039_4k,
        k4_valid_03f1_slots=valid_slots,
        k4_phantom_07fd_slots=phantom_slots,
        root_031_sum_bytes=root_sum,
        sib_2ac_total_bytes=sib2ac_tot,
        sib_2ac_fits_075f=sib2ac_tot >= STILL_075F_BYTES,
        sib_2ac_fits_0580=sib2ac_tot >= MOVIE_0580_BYTES,
    )


def parse_dmmcfg_summary(blob: bytes) -> dict[str, Any]:
    """Parse an unpacked DmmCfg container blob (optional offline verification)."""
    # Find root pool 0x031 (base=0x21c00000, size=0x18300000)
    pat_031 = struct.pack("<IIII", 0x21C00000, 0x00080014, 0x00000031, POOL_ROOT_031_BYTES)
    off_031 = blob.find(pat_031)
    assert off_031 >= 0, "Root pool 0x031 not found"

    def find_pool_recs(pid: int, size: int) -> list[int]:
        pat = struct.pack("<III", 0x14, pid, size)
        res: list[int] = []
        pos = 0
        while True:
            idx = blob.find(pat, pos)
            if idx < 0:
                break
            res.append(idx - 4)
            pos = idx + 4
        return res

    offs_039 = find_pool_recs(0x039, POOL_039_STOCK_BYTES)
    offs_2ac = find_pool_recs(0x2AC, POOL_2AC_STOCK_BYTES)
    offs_047_204 = find_pool_recs(0x047, 2 * POOL_039_STOCK_BYTES)
    offs_047_306 = find_pool_recs(0x047, 3 * POOL_039_STOCK_BYTES)

    # Locate HD (28x 0x3f6 + 1x 0x3f1) and 4K (8x 0x3f1)
    hd_tail = struct.pack("<5I", 0, 7, 0x3F6, SLOT_03F6_STOCK_BYTES, 0x10F) + struct.pack(
        "<5I", 0, 7, 0x3F1, SLOT_03F1_STOCK_BYTES, 0x10F
    )
    hd_03f1_off = blob.find(hd_tail)
    assert hd_03f1_off >= 0, "HD 0x3f6+0x3f1 boundary not found"
    hd_03f1_off += 20

    k4_block = struct.pack("<5I", 0, 7, 0x3F1, SLOT_03F1_STOCK_BYTES, 0x10F) * 8
    k4_start_off = blob.find(k4_block)
    assert k4_start_off >= 0, "4K 8x 0x3f1 block not found"

    # Count phantom 0x7fd entries across entire blob (fl1=7 or fl1=0)
    phantom_07fd_slots = 0
    for fl1 in (7, 4, 0, 0x14):
        p = struct.pack("<II", fl1, 0x7FD)
        pos = 0
        while True:
            idx = blob.find(p, pos)
            if idx < 0:
                break
            phantom_07fd_slots += 1
            pos = idx + 4

    pat_2d9_map = struct.pack("<III", 0x2D9, 0, 0x3F1)
    map_2d9_off = blob.find(pat_2d9_map)
    assert map_2d9_off >= 0, "0x2d9 -> 0x3f1 unit mapping not found"

    return {
        "root_031_off": off_031,
        "pool_039_offs": offs_039,
        "pool_2ac_offs": offs_2ac,
        "pool_047_offs": offs_047_204 + offs_047_306,
        "hd_03f1_off": hd_03f1_off,
        "k4_slots_start_off": k4_start_off,
        "k4_slots_offs": [k4_start_off + i * 20 for i in range(8)],
        "phantom_07fd_count": phantom_07fd_slots,
        "map_2d9_to_3f1_off": map_2d9_off,
    }
