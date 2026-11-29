#!/usr/bin/env python3
"""Generate clean-room bisection headers, compile quarantined AArch64 RAM-only
bisection .so helpers, check relocations/size/symbols, and write manifest_research_4224.json.

Strictly 100% offline & volatile RAM only (zero flash, zero pwrite64, zero ABS relocs).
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
COMMON_DIR = STUDIO_ROOT / "src" / "common"
if str(COMMON_DIR) not in sys.path:
    sys.path.insert(0, str(COMMON_DIR))

import reloc_guard  # noqa: E402

MAX_HELPER_BYTES = 65520
HELPER_SRC = HERE / "cp_bisect_ram.c"

ZIG_CC_OBJ_FLAGS = [
    "-target", "aarch64-linux-gnu",
    "-std=gnu11",
    "-O1",
    "-Wall",
    "-Wextra",
    "-Werror",
    "-fPIC",
    "-fno-plt",
    "-fno-jump-tables",
    "-ffreestanding",
    "-fno-stack-protector",
    "-fno-builtin",
    "-fno-asynchronous-unwind-tables",
    "-fvisibility=hidden",
]

ZIG_LD_FLAGS = [
    "-target", "aarch64-linux-gnu",
    "-shared",
    "-nostdlib",
    "-Wl,-soname,libJit.so",
    "-Wl,--allow-shlib-undefined",
    "-Wl,-z,now",
    "-Wl,-z,max-page-size=4096",
    "-s",
]

# Exact verified BIONZ XR CP RAM tables:
# - Entry prologue at 0x00108000 (shared across fx3_702, a7s3_501, zve1_202)
CP_ENTRY_PROLOGUE = bytes.fromhex("04109fe5041081e201f0a0e10c801000")

# - Pool record bytes: [0x00000000, 0x00000014, pool_id, size_le32]
def _rec16(fl1: int, key: int, val: int) -> bytes:
    return struct.pack("<IIII", 0, fl1, key, val)

def _le32(v: int) -> bytes:
    return struct.pack("<I", v)

TERM_BYTES = struct.pack("<IIII", 0, 4, 0xFFFFFFFF, 0xFFFFFFFF)
TRAIL_10F = struct.pack("<I", 0x10F)


def build_fx3_702_spec() -> dict[str, Any]:
    hd_3f1_rec = 0x1F829F4
    k4_base = 0x1F82A58
    pool_039_0 = 0x1F82350

    # groups: 0=HD anchor, 1=4K slots 0..6, 2=4K slot 7 key+size (M1-only),
    #         3=4K slot 7 size (M2-solved), 4=0x031 pool rebalance (M2-solved)
    words: list[tuple[int, int, int, int]] = [
        (hd_3f1_rec + 0x0C, 0, 0x00CA8000, 0x00CA8000),  # HD anchor: MUST stay stock
    ]
    for i in range(7):
        words.append((k4_base + i * 20 + 0x0C, 1, 0x00CA8000, 0x00E40000))
    # M1-only slot 7 key->0x7fd, size->0x100000
    words.append((k4_base + 7 * 20 + 0x08, 2, 0x000003F1, 0x000007FD))
    words.append((k4_base + 7 * 20 + 0x0C, 2, 0x00CA8000, 0x00100000))
    # M2-solved slot 7 full size->0xe40000 (keeps 0x3f1 valid)
    words.append((k4_base + 7 * 20 + 0x0C, 3, 0x00CA8000, 0x00E40000))
    # M2-solved 0x031 pool rebalance (FX3: 0x039#0 directly under 0x031; 0x047 untouched)
    words.append((pool_039_0 + 0x0C, 4, 0x06600000, 0x072C0000))
    for i in range(3):
        p2ac = pool_039_0 + (i + 1) * 20
        words.append((p2ac + 0x0C, 4, 0x01B00000, 0x016C0000))

    guards: list[tuple[int, bytes]] = [
        (0x00108000, CP_ENTRY_PROLOGUE),
        (hd_3f1_rec, struct.pack("<III", 0, 7, 0x3F1)),
        (hd_3f1_rec + 0x10, TRAIL_10F),
        (0x1F82A44, TERM_BYTES),
        (0x1F82AF8, TERM_BYTES),
        (0x1F823B4, _rec16(0x14, 0x39, 0x06600000)),
        (0x1F823C8, _rec16(0x14, 0x39, 0x06600000)),
        (pool_039_0, struct.pack("<III", 0, 0x14, 0x39)),
        (pool_039_0 + 0x10, TRAIL_10F),
    ]
    for i in range(7):
        rec = k4_base + i * 20
        guards.append((rec, struct.pack("<III", 0, 7, 0x3F1)))
        guards.append((rec + 0x10, TRAIL_10F))
    rec7 = k4_base + 7 * 20
    guards.append((rec7, struct.pack("<II", 0, 7)))
    guards.append((rec7 + 0x10, TRAIL_10F))
    for i in range(3):
        p2ac = pool_039_0 + (i + 1) * 20
        guards.append((p2ac, struct.pack("<III", 0, 0x14, 0x2AC)))
        guards.append((p2ac + 0x10, TRAIL_10F))

    return {
        "body": "fx3_702",
        "prefix": "fx3",
        "fw_version": "39180_21.2025122503",
        "design": "research_4224_bisect_fx3_702",
        "header": "expected_bisect_fx3_702.h",
        "can_write": 1,
        "cp_lo": 0x00108000,
        "cp_hi": 0x04000000,
        "words": words,
        "guards": guards,
    }


def build_zv_202_spec() -> dict[str, Any]:
    hd_3f1_rec = 0x257E114
    k4_base = 0x257E178
    pool_047 = 0x257D8F4
    pool_039_0 = 0x257D958

    words: list[tuple[int, int, int, int]] = [
        (hd_3f1_rec + 0x0C, 0, 0x00CA8000, 0x00CA8000),
    ]
    for i in range(7):
        words.append((k4_base + i * 20 + 0x0C, 1, 0x00CA8000, 0x00E40000))
    words.append((k4_base + 7 * 20 + 0x08, 2, 0x000003F1, 0x000007FD))
    words.append((k4_base + 7 * 20 + 0x0C, 2, 0x00CA8000, 0x00100000))
    words.append((k4_base + 7 * 20 + 0x0C, 3, 0x00CA8000, 0x00E40000))
    # ZV-E1 places all 3x 0x039 inside 0x047 (306 MiB), so 0x047 bumps +0x00cc0000 too
    words.append((pool_047 + 0x0C, 4, 0x13200000, 0x13EC0000))
    words.append((pool_039_0 + 0x0C, 4, 0x06600000, 0x072C0000))
    for i in range(3):
        p2ac = pool_047 + (i + 1) * 20
        words.append((p2ac + 0x0C, 4, 0x01B00000, 0x016C0000))

    guards: list[tuple[int, bytes]] = [
        (0x00108000, CP_ENTRY_PROLOGUE),
        (hd_3f1_rec, struct.pack("<III", 0, 7, 0x3F1)),
        (hd_3f1_rec + 0x10, TRAIL_10F),
        (0x257E164, TERM_BYTES),
        (0x257E218, TERM_BYTES),
        (0x257D96C, _rec16(0x14, 0x39, 0x06600000)),
        (0x257D980, _rec16(0x14, 0x39, 0x06600000)),
        (pool_047, struct.pack("<III", 0, 0x14, 0x47)),
        (pool_047 + 0x10, TRAIL_10F),
        (pool_039_0, struct.pack("<III", 0, 0x14, 0x39)),
        (pool_039_0 + 0x10, TRAIL_10F),
    ]
    for i in range(7):
        rec = k4_base + i * 20
        guards.append((rec, struct.pack("<III", 0, 7, 0x3F1)))
        guards.append((rec + 0x10, TRAIL_10F))
    rec7 = k4_base + 7 * 20
    guards.append((rec7, struct.pack("<II", 0, 7)))
    guards.append((rec7 + 0x10, TRAIL_10F))
    for i in range(3):
        p2ac = pool_047 + (i + 1) * 20
        guards.append((p2ac, struct.pack("<III", 0, 0x14, 0x2AC)))
        guards.append((p2ac + 0x10, TRAIL_10F))

    return {
        "body": "zve1_202",
        "prefix": "zv",
        "fw_version": "32000_08.2025101101",
        "design": "research_4224_bisect_zv_202",
        "header": "expected_bisect_zv_202.h",
        "can_write": 1,
        "cp_lo": 0x00108000,
        "cp_hi": 0x04000000,
        "words": words,
        "guards": guards,
    }


def build_s3_501_spec() -> dict[str, Any]:
    """Fail-closed read-only spec for a7s3_501 (CP DMM RAM base pending live probe)."""
    return {
        "body": "a7s3_501",
        "prefix": "s3",
        "fw_version": "39183_16.2026041504",
        "design": "research_4224_ro_s3_501",
        "header": "expected_bisect_s3_501.h",
        "can_write": 0,
        "cp_lo": 0x00108000,
        "cp_hi": 0x04000000,
        "words": [(0x00108000, 0, 0xE59F1004, 0xE59F1004)],
        "guards": [(0x00108000, CP_ENTRY_PROLOGUE)],
    }


def fmt_c_bytes(b: bytes) -> str:
    return ", ".join(f"0x{x:02x}" for x in b)


def emit_header(spec: dict[str, Any], out_path: Path) -> None:
    lines = [
        "/* Generated by research_4224/gen_research_4224.py. Do not edit. */",
        f"/* Quarantined bisection tables for {spec['body']} ({spec['fw_version']}). */",
        f'#define CP_DESIGN "{spec["design"]}"',
        f'#define CP_BODY   "{spec["body"]}"',
        f"#define CP_CAN_WRITE {spec['can_write']}",
        f"#define CP_LO 0x{spec['cp_lo']:08x}ULL",
        f"#define CP_HI 0x{spec['cp_hi']:08x}ULL",
        "",
        "static const struct bisect_word bisect_words[] = {",
    ]
    for addr, grp, stk, chg in spec["words"]:
        lines.append(
            f"    {{ 0x{addr:08x}U, {grp}U, {{ {fmt_c_bytes(_le32(stk))} }}, {{ {fmt_c_bytes(_le32(chg))} }} }},"
        )
    lines.extend(["};", "", "static const struct bisect_guard bisect_guards[] = {"])
    for addr, gbytes in spec["guards"]:
        assert 1 <= len(gbytes) <= 16, f"Guard at 0x{addr:x} exceeds 16 bytes"
        padded = gbytes + b"\x00" * (16 - len(gbytes))
        lines.append(
            f"    {{ 0x{addr:08x}U, {len(gbytes)}U, {{ {fmt_c_bytes(padded)} }} }},"
        )
    lines.extend(["};", ""])
    out_path.write_text("\n".join(lines), encoding="utf8", newline="\n")


def compile_helper(
    py_exe: str, header_name: str, r_mode: int, is_apply: int, out_so: Path
) -> dict[str, Any]:
    with tempfile.TemporaryDirectory() as tmpdir:
        obj = Path(tmpdir) / "helper.o"
        cmd_obj = [
            py_exe, "-m", "ziglang", "cc",
            *ZIG_CC_OBJ_FLAGS,
            "-c",
            "-I", str(HERE),
            f"-DR_MODE={r_mode}",
            f"-DIS_APPLY={is_apply}",
            f'-DR_HEADER="{header_name}"',
            str(HELPER_SRC),
            "-o", str(obj),
        ]
        subprocess.run(cmd_obj, check=True)
        reloc_guard.assert_no_abs_relocs(obj, max_bytes=MAX_HELPER_BYTES)

        cmd_ld = [
            py_exe, "-m", "ziglang", "cc",
            *ZIG_LD_FLAGS,
            str(obj),
            "-o", str(out_so),
        ]
        subprocess.run(cmd_ld, check=True)

    reloc_guard.assert_no_abs_relocs(out_so, max_bytes=MAX_HELPER_BYTES)
    raw = out_so.read_bytes()
    assert b"clang version 18.1.6" in raw, f"{out_so.name}: missing clang 18.1.6 marker"
    sha = hashlib.sha256(raw).hexdigest()
    return {
        "filename": out_so.name,
        "sha256": sha,
        "bytes": len(raw),
    }


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--build-only", action="store_true", help="Compile from existing headers without re-emitting")
    args = ap.parse_args(argv)

    specs = [build_fx3_702_spec(), build_zv_202_spec(), build_s3_501_spec()]
    if not args.build_only:
        for spec in specs:
            emit_header(spec, HERE / spec["header"])

    for spec in specs:
        hdr = HERE / spec["header"]
        if not hdr.is_file():
            raise FileNotFoundError(f"Missing header {hdr}")
        reloc_guard.check_guard_caps(hdr)

    py_exe = sys.executable
    targets: list[tuple[dict[str, Any], str, int, int, str]] = [
        (specs[0], "libJit_fx3_R40ro.so", 0, 1, "read_only_cp_dmm_probe"),
        (specs[0], "libJit_fx3_R41m1.so", 1, 1, "bisect_m1_hd_stock_7slot_apply"),
        (specs[0], "libJit_fx3_R41pb.so", 1, 0, "bisect_m1_hd_stock_7slot_putback"),
        (specs[0], "libJit_fx3_R42m2.so", 2, 1, "bisect_m2_solved_8slot_rebalance_apply"),
        (specs[0], "libJit_fx3_R42pb.so", 2, 0, "bisect_m2_solved_8slot_rebalance_putback"),
        (specs[1], "libJit_zv_R40ro.so", 0, 1, "read_only_cp_dmm_probe"),
        (specs[1], "libJit_zv_R41m1.so", 1, 1, "bisect_m1_hd_stock_7slot_apply"),
        (specs[1], "libJit_zv_R41pb.so", 1, 0, "bisect_m1_hd_stock_7slot_putback"),
        (specs[1], "libJit_zv_R42m2.so", 2, 1, "bisect_m2_solved_8slot_rebalance_apply"),
        (specs[1], "libJit_zv_R42pb.so", 2, 0, "bisect_m2_solved_8slot_rebalance_putback"),
        (specs[2], "libJit_s3_R40ro.so", 0, 1, "read_only_fail_closed_probe"),
    ]

    manifest_entries: list[dict[str, Any]] = []
    for spec, fname, r_mode, is_apply, role in targets:
        info = compile_helper(py_exe, spec["header"], r_mode, is_apply, HERE / fname)
        info.update({
            "body": spec["body"],
            "fw_version": spec["fw_version"],
            "role": role,
            "r_mode": r_mode,
            "is_apply": bool(is_apply),
            "persistent_writes": False,
        })
        manifest_entries.append(info)
        print(f"  built {fname} ({info['bytes']} B, sha256={info['sha256'][:16]}...)")

    manifest = {
        "quarantined": True,
        "persistent_writes": False,
        "toolchain": "clang version 18.1.6 (ziglang cc)",
        "helpers": manifest_entries,
    }
    (HERE / "manifest_research_4224.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf8", newline="\n"
    )
    print(f"Wrote manifest_research_4224.json ({len(manifest_entries)} helpers)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
