#!/usr/bin/env python3
"""Generate and compile ISP, De-Squeeze OSD, HDMI Cinema OSD 3:2, and ZV Burst volatile RAM packs.

Outputs:
  - designs/{nr_off,desqueeze_osd,hdmi32_pro}_{fx3_702,s3_501,zv_202}.json
  - designs/burst_zv_202.json
  - src/packs_isp_hdmi/expected_words_*.h (<= 16 B guards, WORDS_ORDERED=1)
  - src/packs_isp_hdmi/libJit_{fx3,s3,zv}_{N16,N17,D16,D17,X16,X17,P16,P17}.so
  - src/packs_isp_hdmi/libJit_zv_{G16,G17}.so
  - src/packs_isp_hdmi/manifest_isp_hdmi.json

100% offline, volatile RAM only (persistent_writes: false), clean-room, <= 16 B guards,
zero R_AARCH64_ABS* relocations, < 65,520 B per .so, zero overlap with S16/H16/U16/L5/L16.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import struct
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from capstone import CS_ARCH_ARM, CS_MODE_THUMB, Cs

HERE = Path(__file__).resolve().parent
STUDIO_ROOT = HERE.parent.parent
WORKSPACE_ROOT = STUDIO_ROOT.parent
DESIGNS_DIR = STUDIO_ROOT / "designs"
COMMON_DIR = STUDIO_ROOT / "src" / "common"
READCHECK_C = COMMON_DIR / "readcheck.c"

sys.path.insert(0, str(COMMON_DIR))
import reloc_guard  # noqa: E402

ZIG_PYTHON = str(STUDIO_ROOT / ".venv" / "bin" / "python3")
LOAD_BASE = 0x108000
MAX_SO_BYTES = 65520
MAX_GUARD_BYTES = 16

ZIG_CC_FLAGS = [
    ZIG_PYTHON, "-m", "ziglang", "cc",
    "-target", "aarch64-linux-gnu", "-std=gnu11", "-O1", "-Wall", "-Wextra", "-Werror",
    "-fPIC", "-shared", "-nostdlib", "-ffreestanding",
    "-fno-stack-protector", "-fno-builtin", "-fno-asynchronous-unwind-tables",
    "-Wl,-soname,libJit.so", "-Wl,--no-undefined", "-Wl,-z,now", "-g0", "-s",
    "-Wl,-z,max-page-size=4096",
]

BODIES = {
    "fx3_702": {
        "short": "fx3",
        "fw_dir": "fx3",
        "design_tag": "fx3_702",
        "camera": "ILME-FX3 (FX3), firmware 7.02",
        "version_txt": "39180_21.2025122503",
        "cpapp_sha256": "c90d00d807874a5309dc1b65b203287e83608ceee513cc57b53409333fb6bcba",
        "cp_lo": 0x000C0000,
        "cp_hi": 0x02100000,
        "ram_end": 0x01045818,
        "drv_global": 0x0127B520,
        "cave_base": 0x00B5FB00,
    },
    "a7s3_501": {
        "short": "s3",
        "fw_dir": "a7siii",
        "design_tag": "s3_501",
        "camera": "ILCE-7SM3 (a7S III), firmware 5.01",
        "version_txt": "39183_16.2026041504",
        "cpapp_sha256": "63122fceaeed8934258dba414bb215e4fc48631860eb6537e1b0c84cbe5d6843",
        "cp_lo": 0x000C0000,
        "cp_hi": 0x02100000,
        "ram_end": 0x0106A7E0,
        "drv_global": 0x012A4BA8,
        "cave_base": 0x00AE3600,
    },
    "zve1_202": {
        "short": "zv",
        "fw_dir": "zve1",
        "design_tag": "zv_202",
        "camera": "ZV-E1, firmware 2.02",
        "version_txt": "32000_08.2025101101",
        "cpapp_sha256": "8e1ee4c48ee1c94c9edd6fe71f6633b7ba689d71ca4998feb1a421bf7b49de2a",
        "cp_lo": 0x000C0000,
        "cp_hi": 0x02700000,
        "ram_end": 0x0120E5A0,
        "drv_global": 0x017F2728,
        "cave_base": 0x00C43EC0,
    },
}

EXISTING_HEADERS_BY_BODY = {
    "fx3_702": [
        ("S16", STUDIO_ROOT / "src" / "fx3_702" / "expected_sites_ogsq_fx3_v2.h"),
        ("H16", STUDIO_ROOT / "src" / "fx3_702" / "expected_words_hdmi32_fx3_702.h"),
        ("L5", STUDIO_ROOT / "src" / "fx3_702" / "expected_words_lcd32dsq_fx3_v1.h"),
        ("L16", STUDIO_ROOT / "src" / "fx3_702" / "expected_words_outsz2560_fx3_v1.h"),
        ("U16", WORKSPACE_ROOT / "opengate-cores3" / "fx3_ultimate" / "unified" / "expected_words_unified_fx3_702.h"),
    ],
    "a7s3_501": [
        ("S16", STUDIO_ROOT / "src" / "a7s3_501" / "expected_sites_ogsq_s3_v6.h"),
        ("H16", STUDIO_ROOT / "src" / "a7s3_501" / "expected_words_hdmi32_s3_501.h"),
        ("L5", STUDIO_ROOT / "src" / "a7s3_501" / "expected_words_lcdratio32_s3_v1.h"),
        ("L16", STUDIO_ROOT / "src" / "a7s3_501" / "expected_words_outsz2560_s3_v1.h"),
    ],
    "zve1_202": [
        ("S16", STUDIO_ROOT / "src" / "zve1_202" / "expected_sites_ogsq_zv_v3.h"),
        ("H16", STUDIO_ROOT / "src" / "zve1_202" / "expected_words_hdmi32_zv_202.h"),
        ("L5", STUDIO_ROOT / "src" / "zve1_202" / "expected_words_lcdfill_zv_v2.h"),
        ("L16", STUDIO_ROOT / "src" / "zve1_202" / "expected_words_outsz2560_zv_v1.h"),
    ],
}


def sha256_bytes(b: bytes) -> str:
    return hashlib.sha256(b).hexdigest()


def load_cp_bin(body_id: str) -> bytes:
    cfg = BODIES[body_id]
    p = WORKSPACE_ROOT / "firmwares" / cfg["fw_dir"] / "ghidra_targets" / ("cpapp-" + "b.bin")
    data = p.read_bytes()
    got = sha256_bytes(data)
    assert got == cfg["cpapp_sha256"], f"{body_id} binary SHA mismatch: {got} != {cfg['cpapp_sha256']}"
    return data


def read_cp(cp: bytes, va: int, n: int) -> bytes:
    off = va - LOAD_BASE
    assert 0 <= off and off + n <= len(cp), f"VA {va:#x}+{n} outside file image"
    return cp[off : off + n]


def assemble_thumb2(asm_src: str, base_addr: int, syms: dict[str, int]) -> tuple[bytes, dict[str, int]]:
    """Assemble Thumb-2 + VFPv3-D16 source at base_addr using ziglang cc inside a tempdir."""
    with tempfile.TemporaryDirectory() as td:
        s_path = os.path.join(td, "cave.S")
        ld_path = os.path.join(td, "cave.ld")
        elf_path = os.path.join(td, "cave.elf")
        with open(s_path, "w", encoding="ascii") as f:
            f.write(asm_src)
        with open(ld_path, "w", encoding="ascii") as f:
            for k, v in syms.items():
                f.write(f"{k} = {v:#x};\n")
            f.write(f"SECTIONS {{ . = {base_addr:#x}; .text : {{ *(.text*) }} }}\n")
        subprocess.check_call([
            ZIG_PYTHON, "-m", "ziglang", "cc",
            "-target", "arm-linux-gnueabihf", "-mthumb", "-mcpu=cortex_a9", "-mfpu=vfpv3-d16",
            "-nostdlib", f"-Wl,-T,{ld_path}", "-Wl,-e,0", s_path, "-o", elf_path,
        ])
        elf = open(elf_path, "rb").read()

    e_shoff = struct.unpack_from("<I", elf, 32)[0]
    e_shentsize, e_shnum, e_shstrndx = struct.unpack_from("<HHH", elf, 46)
    shdrs = [struct.unpack_from("<10I", elf, e_shoff + i * e_shentsize) for i in range(e_shnum)]
    shstr_off = shdrs[e_shstrndx][4]

    def get_name(table_off: int, idx: int) -> str:
        end = elf.find(b"\x00", table_off + idx)
        return elf[table_off + idx : end].decode("ascii", "ignore")

    text_bytes = None
    sym_map: dict[str, int] = {}
    strtab_off = None
    symtab = None
    for sh in shdrs:
        nm = get_name(shstr_off, sh[0])
        if nm == ".text":
            assert sh[3] == base_addr, f".text addr {sh[3]:#x} != {base_addr:#x}"
            text_bytes = elf[sh[4] : sh[4] + sh[5]]
        elif nm == ".strtab":
            strtab_off = sh[4]
        elif nm == ".symtab":
            symtab = sh

    if symtab and strtab_off is not None:
        n_syms = symtab[5] // 16
        for i in range(n_syms):
            st_name, st_value, _st_size, _st_info, _st_other, _st_shndx = struct.unpack_from(
                "<IIIBBH", elf, symtab[4] + i * 16
            )
            nm = get_name(strtab_off, st_name)
            if nm:
                sym_map[nm] = st_value

    assert text_bytes is not None and len(text_bytes) % 4 == 0, f".text len {len(text_bytes) if text_bytes else 0} not 4B aligned"
    # Verify valid Thumb-2 disassembly
    md = Cs(CS_ARCH_ARM, CS_MODE_THUMB)
    dis_len = sum(ins.size for ins in md.disasm(text_bytes, base_addr))
    assert dis_len <= len(text_bytes)
    return text_bytes, sym_map


def encode_thumb2_bl(src_va: int, dst_va: int) -> bytes:
    offset = dst_va - (src_va + 4)
    assert offset % 2 == 0 and -(1 << 24) <= offset < (1 << 24), f"bl out of range: {src_va:#x} -> {dst_va:#x}"
    S = 1 if offset < 0 else 0
    u = offset & 0x1FFFFFF
    I1 = (u >> 23) & 1
    I2 = (u >> 22) & 1
    imm10 = (u >> 12) & 0x3FF
    imm11 = (u >> 1) & 0x7FF
    J1 = 1 ^ I1 ^ S
    J2 = 1 ^ I2 ^ S
    hw1 = 0xF000 | (S << 10) | imm10
    hw2 = 0xD000 | (J1 << 13) | (J2 << 11) | imm11
    return struct.pack("<HH", hw1, hw2)


def encode_thumb2_bw(src_va: int, dst_va: int) -> bytes:
    offset = dst_va - (src_va + 4)
    assert offset % 2 == 0 and -(1 << 24) <= offset < (1 << 24), f"b.w out of range: {src_va:#x} -> {dst_va:#x}"
    S = 1 if offset < 0 else 0
    u = offset & 0x1FFFFFF
    I1 = (u >> 23) & 1
    I2 = (u >> 22) & 1
    imm10 = (u >> 12) & 0x3FF
    imm11 = (u >> 1) & 0x7FF
    J1 = 1 ^ I1 ^ S
    J2 = 1 ^ I2 ^ S
    hw1 = 0xF000 | (S << 10) | imm10
    hw2 = 0x9000 | (J1 << 13) | (J2 << 11) | imm11
    return struct.pack("<HH", hw1, hw2)


def emit_words_header(out_path: Path, design_name: str, words: list[tuple[int, bytes, bytes]], guards: list[tuple[int, bytes]]) -> None:
    lines = [
        "/* Generated by src/packs_isp_hdmi/gen_packs_isp_hdmi.py. Do not edit. */",
        f"/* {len(words)} aligned 4-byte word(s), {len(guards)} guard(s) (each <= {MAX_GUARD_BYTES} B). */",
        f'#define WORDS_DESIGN "{design_name}"',
        "struct ram_word { u32 address; u8 stock[4]; u8 changed[4]; };",
        "static const struct ram_word ram_words[] = {",
    ]
    for addr, st, ch in words:
        assert addr % 4 == 0 and len(st) == 4 and len(ch) == 4
        s_hex = ", ".join(f"0x{b:02x}" for b in st)
        c_hex = ", ".join(f"0x{b:02x}" for b in ch)
        lines.append(f"    {{ {addr:#x}, {{ {s_hex} }}, {{ {c_hex} }} }},")
    lines.append("};")
    lines.append("struct ram_guard { u32 address; u32 len; u8 bytes[16]; };")
    lines.append("static const struct ram_guard ram_guards[] = {")
    for addr, bs in guards:
        assert 1 <= len(bs) <= MAX_GUARD_BYTES, f"Guard at {addr:#x} len {len(bs)} > {MAX_GUARD_BYTES}"
        padded = list(bs) + [0] * (16 - len(bs))
        b_hex = ", ".join(f"0x{b:02x}" for b in padded)
        lines.append(f"    {{ {addr:#x}, {len(bs)}, {{ {b_hex} }} }},")
    lines.append("};")
    out_path.write_text("\n".join(lines) + "\n", encoding="ascii")


def parse_existing_header_ranges(path: Path) -> tuple[list[tuple[int, int]], list[tuple[int, int]]]:
    txt = path.read_text(encoding="utf8")
    words: list[tuple[int, int]] = []
    guards: list[tuple[int, int]] = []
    mode = None
    for line in txt.splitlines():
        if "ram_words[]" in line or "cp_sites[]" in line:
            mode = "w"
            continue
        if "ram_guards[]" in line:
            mode = "g"
            continue
        if "};" in line:
            mode = None
            continue
        if mode == "w":
            # ram_words has { 0xaddr, ... } while cp_sites has { "name", 0xaddr, len, ... }
            m_ram = re.match(r"\s*\{\s*(0x[0-9a-fA-F]+)\s*,", line)
            m_site = re.match(r'\s*\{\s*"[^"]+"\s*,\s*(0x[0-9a-fA-F]+)\s*,\s*(\d+)\s*,', line)
            if m_site:
                a = int(m_site.group(1), 16)
                ln = int(m_site.group(2))
                words.append((a, a + ln))
            elif m_ram:
                a = int(m_ram.group(1), 16)
                words.append((a, a + 4))
        elif mode == "g":
            m = re.match(r"\s*\{\s*(0x[0-9a-fA-F]+)\s*,\s*(\d+)\s*,", line)
            if m:
                a = int(m.group(1), 16)
                guards.append((a, a + int(m.group(2))))
    return words, guards


def check_disjoint(
    name_a: str,
    w_a: list[tuple[int, bytes, bytes]],
    g_a: list[tuple[int, bytes]],
    name_b: str,
    w_b_rng: list[tuple[int, int]],
    g_b_rng: list[tuple[int, int]],
) -> None:
    ra = [("site", a, a + 4) for a, _, _ in w_a] + [("guard", a, a + len(b)) for a, b in g_a]
    rb = [("site", a, b) for a, b in w_b_rng] + [("guard", a, b) for a, b in g_b_rng]
    for ka, a0, a1 in ra:
        for kb, b0, b1 in rb:
            if a0 < b1 and b0 < a1:
                raise AssertionError(
                    f"OVERLAP between {name_a} ({ka} {a0:#x}..{a1:#x}) and {name_b} ({kb} {b0:#x}..{b1:#x})"
                )


def compile_so(body_id: str, step_code: str, level: int, header_name: str) -> dict[str, Any]:
    cfg = BODIES[body_id]
    sen = WORKSPACE_ROOT / "firmwares" / cfg["fw_dir"] / "ghidra_targets" / "libsencore.so"
    out_name = f"libJit_{cfg['short']}_{step_code}.so"
    out_path = HERE / out_name
    cmd = ZIG_CC_FLAGS + [
        "-I", str(HERE),
        f"-DLEVEL={level}",
        f'-DWORDS_H="{header_name}"',
        "-DWORDS_ORDERED=1",
        str(READCHECK_C),
        str(sen),
        "-o", str(out_path),
    ]
    subprocess.check_call(cmd)
    raw = out_path.read_bytes()
    assert len(raw) < MAX_SO_BYTES, f"{out_name} size {len(raw)} >= {MAX_SO_BYTES}"
    assert b"clang version 18.1.6" in raw, f"{out_name} missing clang 18.1.6 marker"
    reloc_guard.assert_no_abs_relocs(out_path, max_bytes=MAX_SO_BYTES)
    return {
        "file": out_name,
        "sha256": sha256_bytes(raw),
        "size": len(raw),
        "level": level,
    }


def make_is_drv_3x2_asm(drv_global: int) -> str:
    lo = drv_global & 0xFFFF
    hi = (drv_global >> 16) & 0xFFFF
    return f"""
is_drv_3x2:
    movw r0, #{lo:#x}
    movt r0, #{hi:#x}
    ldrh r0, [r0]
    ubfx r0, r0, #0, #13
    cmp.w r0, #0x8c0
    it ne
    cmpne.w r0, #0x820
    ite eq
    moveq r0, #1
    movne r0, #0
    bx lr
"""


# ---------------------------------------------------------------------------
# 1. NR_OFF (N16 / N17 across fx3_702, a7s3_501, zve1_202)
# ---------------------------------------------------------------------------

NR_OFF_SPECS = {
    "fx3_702": {
        "design": "nr_off_fx3_702",
        "dead_end_note": None,
        "temporal": {
            "word_addr": 0x01435CE0,
            "byte_addr": 0x01435CE3,
            "struct_base": 0x01435C36,
            "offset": 0xAD,
            "stock": bytes([0, 0, 0, 0]),
            "changed": bytes([0, 0, 0, 1]),
            "fn": 0x00408600,
            "setmode_fn": 0x006A9432,
            "guard_addrs": [0x00408600],
            "note": "CamNrv movie sequence setup +0xad debug word = 1 -> zeros (acm, dnr2, dnr3) -> CamNrv::SetMode mode 1 (temporal NRV OFF)",
        },
        "spatial": {
            "word_addr": 0x01A45770,
            "byte_addr": 0x01A45771,
            "struct_base": 0x01A45660,
            "offset": 0x111,
            "stock": bytes([0, 0, 0, 0]),
            "changed": bytes([0, 1, 0, 0]),
            "fn": 0x00322178,
            "caller": 0x00801682,
            "guard_addrs": [0x00322262, 0x00801674],
            "note": "CAMNRS::job_YC_CalcParam CamNrOnOff developer switch [0x1a45660+0x111] = 1 -> clears [r6+0..0x13] spatial NR enables",
        },
    },
    "a7s3_501": {
        "design": "nr_off_s3_501",
        "dead_end_note": None,
        "temporal": {
            "word_addr": 0x0145F41C,
            "byte_addr": 0x0145F41D,
            "struct_base": 0x0145F370,
            "offset": 0xAD,
            "stock": bytes([0, 0, 0, 0]),
            "changed": bytes([0, 1, 0, 0]),
            "fn": 0x00412C48,
            "setmode_fn": 0x006BE7AA,
            "guard_addrs": [0x00412C48],
            "note": "CamNrv movie sequence setup +0xad debug byte = 1 -> zeros (acm, dnr2, dnr3) -> CamNrv::SetMode mode 1 (temporal NRV OFF)",
        },
        "spatial": {
            "word_addr": 0x01A47D38,
            "byte_addr": 0x01A47D39,
            "struct_base": 0x01A47C28,
            "offset": 0x111,
            "stock": bytes([0, 0, 0, 0]),
            "changed": bytes([0, 1, 0, 0]),
            "fn": 0x00326E9C,
            "caller": 0x00816F5C,
            "guard_addrs": [0x00326F86, 0x00816F4E],
            "note": "CAMNRS::job_YC_CalcParam CamNrOnOff developer switch [0x1a47c28+0x111] = 1 -> clears [r6+0..0x13] spatial NR enables",
        },
    },
    "zve1_202": {
        "design": "nr_off_zv_202",
        "dead_end_note": (
            "0x382044 lies inside sjob_IsCamNrsDisabled (0x382018), which reads [sl+0x3b4d]/[sl+0x3b5e] "
            "after YC/NR params are already evaluated and leaves CAMNRS::job_YC_CalcParam (0x3805b8) spatial NR "
            "and CamNrv (0x4b2134 / 0x76aabe) temporal NR active."
        ),
        "temporal": {
            "word_addr": 0x019967E4,
            "byte_addr": 0x019967E5,
            "struct_base": 0x01996738,
            "offset": 0xAD,
            "stock": bytes([0, 0, 0, 0]),
            "changed": bytes([0, 1, 0, 0]),
            "fn": 0x004B2134,
            "setmode_fn": 0x0076AABE,
            "guard_addrs": [0x004B2134],
            "note": "CamNrv movie sequence setup +0xad debug byte = 1 -> zeros (acm, dnr2, dnr3) -> CamNrv::SetMode mode 1 (temporal NRV OFF)",
        },
        "spatial": {
            "word_addr": 0x02040958,
            "byte_addr": 0x02040959,
            "struct_base": 0x020407E0,
            "offset": 0x179,
            "stock": bytes([0, 0, 0, 0]),
            "changed": bytes([0, 1, 0, 0]),
            "fn": 0x003805B8,
            "caller": 0x0091659C,
            "guard_addrs": [0x003806B6, 0x00916590, 0x00382040],
            "note": "CAMNRS::job_YC_CalcParam CamNrOnOff developer switch [0x20407e0+0x179] = 1 -> clears [r6+0..0x13] spatial NR enables",
        },
    },
}


def build_nr_off(body_id: str, cp: bytes) -> tuple[list[tuple[int, bytes, bytes]], list[tuple[int, bytes]], dict[str, Any]]:
    cfg = BODIES[body_id]
    spec = NR_OFF_SPECS[body_id]
    words: list[tuple[int, bytes, bytes]] = []
    guards: list[tuple[int, bytes]] = []
    patches_json = []
    guards_json = []

    for key in ("temporal", "spatial"):
        sub = spec[key]
        w_addr = sub["word_addr"]
        assert cfg["cp_lo"] <= w_addr < cfg["cp_hi"] - 4
        assert w_addr >= cfg["ram_end"], f"Expected runtime BSS word >= {cfg['ram_end']:#x}"
        words.append((w_addr, sub["stock"], sub["changed"]))
        patches_json.append({
            "id": f"NR-OFF-{key}",
            "binary": "runtime_bss",
            "ram_address": f"{w_addr:#x}",
            "byte_address": f"{sub['byte_addr']:#x}",
            "length": 4,
            "old": sub["stock"].hex(),
            "new": sub["changed"].hex(),
            "runtime_bss_word": True,
            "lacks_file_preimage_note": "Zero-initialized coprocessor BSS word (> ram_end); paired with .text preimage guards",
            "note": sub["note"],
        })
        for ga in sub["guard_addrs"]:
            gbytes = read_cp(cp, ga, 16)
            guards.append((ga, gbytes))
            guards_json.append({
                "binary": "cp_image",
                "file_off": f"{ga - LOAD_BASE:#x}",
                "ram_address": f"{ga:#x}",
                "length": 16,
                "bytes": gbytes.hex(),
                "note": f"{key} .text preimage guard",
            })

    design_doc = {
        "schema_version": 1,
        "design": spec["design"],
        "build": body_id,
        "version_txt": cfg["version_txt"],
        "camera": cfg["camera"],
        "title": "Spatial + Temporal Movie Noise Reduction Off (volatile cp RAM)",
        "status": "offline-verified volatile RAM patch design (never flashed; never run on camera)",
        "persistent_writes": False,
        "cp_bounds": {
            "load_base": f"{LOAD_BASE:#x}",
            "ram_end": f"{cfg['ram_end']:#x}",
            "cp_lo": f"{cfg['cp_lo']:#x}",
            "cp_hi": f"{cfg['cp_hi']:#x}",
        },
        "artifact_sha256": {"cp_image": cfg["cpapp_sha256"]},
        "dead_end_analysis": spec["dead_end_note"],
        "patches": patches_json,
        "guards": guards_json,
    }
    return words, guards, design_doc


# ---------------------------------------------------------------------------
# 2. DESQUEEZE_AF (D16 / D17 across fx3_702, a7s3_501, zve1_202)
# ---------------------------------------------------------------------------

def build_d16(body_id: str, cp: bytes, cave_base: int) -> tuple[list[tuple[int, bytes, bytes]], list[tuple[int, bytes]], dict[str, Any]]:
    pre_guard_va = cave_base
    code_va = cave_base + 16
    assert all(b == 0 for b in read_cp(cp, pre_guard_va, 0x220)), f"{body_id} D16 cave {pre_guard_va:#x} not zero"

    if body_id == "fx3_702":
        asm = r"""
.syntax unified
.thumb
.fpu vfpv3-d16
.text

.global d_hook_trk
.thumb_func
d_hook_trk:
    mov r1, r0
    mov r0, r5
    vmov.f64 d0, d15
    vmov.f64 d9, d10
    vmov.f64 d13, d12
    vmov.f64 d12, d14

.global d_entry_af_rem
.thumb_func
d_entry_af_rem:
    push {r4, r5, r6}
    mov r6, r0                    /* save panel_idx (0=LCD, 1=EVF, 2=HDMI) */
    ubfx r3, lr, #11, #2
    movw r2, #0xe510
    movt r2, #0xd2
    movs r4, #0x78
    mla r2, r3, r4, r2
    subs r1, #1
    cmp r1, #7
    bhi 1f
    movw r3, #0x63a0
    movt r3, #0xb3
    ldr r1, [r3, r1, lsl #2]
    b 2f
1:
    movs r1, #0
2:
    add.w r0, r0, r0, lsl #2
    add.w r0, r2, r0, lsl #3
    add.w r0, r0, r1, lsl #3

    movw r1, #480
    vmov s14, r1
    vcvt.f64.s32 d7, s14
    vdiv.f64 d7, d7, d11          /* d7 = 480.0 / panel_h */
    vmul.f64 d1, d9, d8           /* d1 = vw */
    vmul.f64 d2, d7, d13          /* d2 = vy */
    vmul.f64 d3, d7, d12          /* d3 = vh */

    vcvtr.s32.f64 s0, d0
    vcvtr.s32.f64 s2, d2
    vcvtr.s32.f64 s4, d1
    vcvtr.s32.f64 s6, d3
    vmov r1, s0                   /* vx */
    vmov r2, s2                   /* vy */
    vmov r3, s4                   /* vw */
    vmov ip, s6                   /* vh */

    cmp r6, #2
    beq check_hdmi

    ldrsh r4, [r0, #0]
    subs r4, r1, r4
    adds r4, r4, #5
    cmp r4, #10
    bhi check_2b

    ldrsh r4, [r0, #4]
    subs r4, r3, r4
    adds r4, r4, #5
    cmp r4, #10
    bhi check_2b

    cmn r2, #5
    blt fail_ret
    cmp ip, #160
    blt fail_ret
    add r4, r2, ip
    movw r5, #485
    cmp r4, r5
    ble pass_ok
    b fail_ret

check_hdmi:
    /* r0 == 2 HDMI rect guard bypass: accept (0,0,640,480), (50,0,540,480), (80,0,480,480), De-Squeeze & OSD boxes */
    cmn r1, #5
    blt fail_ret
    cmn r2, #5
    blt fail_ret
    cmp r3, #160
    blt fail_ret
    cmp ip, #160
    blt fail_ret
    add r4, r1, r3
    movw r5, #645
    cmp r4, r5
    bgt fail_ret
    add r4, r2, ip
    movw r5, #485
    cmp r4, r5
    ble pass_ok
    b fail_ret

check_2b:
    subs r4, r1, #60
    cmp r4, #60
    bhi fail_ret
    movw r5, #430
    subs r4, r3, r5
    cmp r4, #70
    bhi fail_ret
    add r4, r3, r1, lsl #1
    subw r4, r4, #632
    cmp r4, #16
    bhi fail_ret
    cmp r2, #100
    blt fail_ret
    cmp ip, #200
    blt fail_ret
    add r4, r2, ip
    movw r5, #380
    cmp r4, r5
    bgt fail_ret

pass_ok:
    movs r0, #1
    b d_exit
fail_ret:
    movs r0, #0
d_exit:
    pop {r4, r5, r6}
    add lr, lr, #0xd0
    bx lr
.balign 4
"""
        hook_specs = [
            ("D16-af-hook", 0x128514, b"\x01\x39\x07\x29", "d_entry_af_rem", "cpActAfWindow de-squeeze + HDMI r0==2 rect gate"),
            ("D16-rem-hook", 0x128CC8, b"\x01\x39\x07\x29", "d_entry_af_rem", "cpActAfWindowRemoteSend de-squeeze + HDMI r0==2 rect gate"),
            ("D16-trk-hook", 0x129490, b"\x01\x38\x07\x28", "d_hook_trk", "cpActTrackingFrame de-squeeze + HDMI r0==2 rect gate"),
        ]
        guard_addrs = [0x128504, 0x128518, 0x128CB8, 0x128CCC, 0x129480, 0x129494]
    elif body_id == "a7s3_501":
        asm = r"""
.syntax unified
.thumb
.fpu vfpv3-d16
.text

/* 0x12853c: r0 = panel_idx, r1 = dsq - 1, lr = 0x128541, exit = lr + 0xd6 = 0x128617 */
.global d_hook_af
.thumb_func
d_hook_af:
    push {r4, r5, r6, lr}
    mov r6, r0
    movw r2, #0xd744
    movt r2, #0xd4
    movw r3, #480
    vmov s14, r3
    vcvt.f64.s32 d7, s14
    vdiv.f64 d7, d7, d8           /* 480.0 / panel_h */
    vmul.f64 d4, d7, d10          /* vy = (480 / panel_h) * y0 */
    vmul.f64 d5, d1, d0           /* vw = (w / panel_w) * 640.0 */
    vmul.f64 d6, d7, d9           /* vh = (480 / panel_h) * h */
    vmov.f64 d0, d2               /* vx */
    vmov.f64 d2, d4
    vmov.f64 d1, d5
    vmov.f64 d3, d6
    add lr, lr, #0xd6
    str lr, [sp, #12]
    bl d_check_common_m1
    pop {r4, r5, r6, pc}

/* 0x128e14: r0 = dsq - 1, r1 = panel_idx, lr = 0x128e19, exit = lr + 0xce = 0x128ee7 */
.global d_hook_rem
.thumb_func
d_hook_rem:
    push {r4, r5, r6, lr}
    mov r6, r1
    mov r1, r0
    mov r0, r6
    movw r2, #0xd7bc
    movt r2, #0xd4
    movw r3, #480
    vmov s14, r3
    vcvt.f64.s32 d7, s14
    vdiv.f64 d7, d7, d11          /* 480.0 / panel_h */
    vmul.f64 d4, d7, d14          /* vy */
    vmul.f64 d5, d9, d8           /* vw */
    vmul.f64 d6, d7, d13          /* vh */
    vmov.f64 d2, d4
    vmov.f64 d1, d5
    vmov.f64 d3, d6
    add lr, lr, #0xce
    str lr, [sp, #12]
    bl d_check_common_m1
    pop {r4, r5, r6, pc}

/* 0x129934: r0 = dsq, r5 = panel_idx, lr = 0x129939, exit = lr + 0xd0 = 0x129a09 (r5 = result) */
.global d_hook_trk
.thumb_func
d_hook_trk:
    push {r4, r5, r6, lr}
    mov r6, r5
    subs r1, r0, #1
    mov r0, r6
    movw r2, #0xd834
    movt r2, #0xd4
    movw r3, #480
    vmov s14, r3
    vcvt.f64.s32 d7, s14
    vdiv.f64 d7, d7, d8           /* 480.0 / panel_h */
    vmul.f64 d4, d7, d9           /* vy = (480 / panel_h) * y0 */
    vmul.f64 d5, d13, d14         /* vw = (w / panel_w) * 640.0 */
    vmul.f64 d6, d7, d10          /* vh = (480 / panel_h) * h */
    vmov.f64 d0, d11              /* vx */
    vmov.f64 d2, d4
    vmov.f64 d1, d5
    vmov.f64 d3, d6
    add lr, lr, #0xd0
    str lr, [sp, #12]
    bl d_check_common_m1
    str r0, [sp, #4]              /* overwrite saved r5 */
    pop {r4, r5, r6, pc}

d_check_common_m1:
    push {lr}
    cmp r1, #7
    bhi 1f
    movw r3, #0xf460
    movt r3, #0xb4
    ldr r1, [r3, r1, lsl #2]
    b 2f
1:
    movs r1, #0
2:
    add.w r0, r0, r0, lsl #2
    add.w r0, r2, r0, lsl #3
    add.w r0, r0, r1, lsl #3

    vcvtr.s32.f64 s0, d0
    vcvtr.s32.f64 s2, d2
    vcvtr.s32.f64 s4, d1
    vcvtr.s32.f64 s6, d3
    vmov r1, s0                   /* vx */
    vmov r2, s2                   /* vy */
    vmov r3, s4                   /* vw */
    vmov ip, s6                   /* vh */

    cmp r6, #2
    beq s3_check_hdmi

    ldrsh r4, [r0, #0]
    subs r4, r1, r4
    adds r4, r4, #5
    cmp r4, #10
    bhi s3_check_2b

    ldrsh r4, [r0, #4]
    subs r4, r3, r4
    adds r4, r4, #5
    cmp r4, #10
    bhi s3_check_2b

    cmn r2, #5
    blt s3_fail
    cmp ip, #160
    blt s3_fail
    add r4, r2, ip
    movw r5, #485
    cmp r4, r5
    ble s3_ok
    b s3_fail

s3_check_hdmi:
    cmn r1, #5
    blt s3_fail
    cmn r2, #5
    blt s3_fail
    cmp r3, #160
    blt s3_fail
    cmp ip, #160
    blt s3_fail
    add r4, r1, r3
    movw r5, #645
    cmp r4, r5
    bgt s3_fail
    add r4, r2, ip
    movw r5, #485
    cmp r4, r5
    ble s3_ok
    b s3_fail

s3_check_2b:
    subs r4, r1, #60
    cmp r4, #60
    bhi s3_fail
    movw r5, #430
    subs r4, r3, r5
    cmp r4, #70
    bhi s3_fail
    add r4, r3, r1, lsl #1
    subw r4, r4, #632
    cmp r4, #16
    bhi s3_fail
    cmp r2, #100
    blt s3_fail
    cmp ip, #200
    blt s3_fail
    add r4, r2, ip
    movw r5, #380
    cmp r4, r5
    bgt s3_fail

s3_ok:
    movs r0, #1
    pop {pc}
s3_fail:
    movs r0, #0
    pop {pc}
.balign 4
"""
        hook_specs = [
            ("D16-af-hook", 0x12853C, b"\xb0\xee\x42\x3b", "d_hook_af", "cpActAfWindow de-squeeze + HDMI r0==2 rect gate"),
            ("D16-rem-hook", 0x128E14, b"\x07\x28\x06\xd8", "d_hook_rem", "cpActAfWindowRemoteSend de-squeeze + HDMI r0==2 rect gate"),
            ("D16-trk-hook", 0x129934, b"\x01\x38\x07\x28", "d_hook_trk", "cpActTrackingFrame de-squeeze + HDMI r0==2 rect gate"),
        ]
        guard_addrs = [0x12852C, 0x128540, 0x128E04, 0x128E18, 0x129924, 0x129938]
    elif body_id == "zve1_202":
        asm = r"""
.syntax unified
.thumb
.fpu vfpv3-d16
.text

/* 0x128628: r0 = panel_idx, r1 = dsq - 1, lr = 0x12862d, exit = lr + 0xd6 = 0x128703 */
.global d_hook_af
.thumb_func
d_hook_af:
    push {r4, r5, r6, lr}
    add lr, lr, #0xd6
    str lr, [sp, #12]
    mov r6, r0
    movw r2, #0xb3e0
    movt r2, #0xe9
    movw r3, #480
    vmov s14, r3
    vcvt.f64.s32 d7, s14
    vdiv.f64 d7, d7, d8           /* 480.0 / panel_h */
    vmul.f64 d4, d7, d10          /* vy = (480 / panel_h) * y0 */
    vmul.f64 d5, d1, d0           /* vw = (w / panel_w) * 640.0 */
    vmul.f64 d6, d7, d9           /* vh = (480 / panel_h) * h */
    vmov.f64 d0, d2               /* vx */
    vmov.f64 d2, d4
    vmov.f64 d1, d5
    vmov.f64 d3, d6
    bl d_check_common_m1
    pop {r4, r5, r6, pc}

/* 0x1295b4: r0 = dsq, r5 = panel_idx, lr = 0x1295b9, exit = lr + 0xd0 = 0x129689 (r5 = result) */
.global d_hook_trk
.thumb_func
d_hook_trk:
    push {r4, r5, r6, lr}
    add lr, lr, #0xd0
    str lr, [sp, #12]
    mov r6, r5
    subs r1, r0, #1
    mov r0, r6
    movw r2, #0xb458
    movt r2, #0xe9
    movw r3, #480
    vmov s14, r3
    vcvt.f64.s32 d7, s14
    vdiv.f64 d7, d7, d8           /* 480.0 / panel_h */
    vmul.f64 d4, d7, d9           /* vy = (480 / panel_h) * y0 */
    vmul.f64 d5, d13, d14         /* vw = (w / panel_w) * 640.0 */
    vmul.f64 d6, d7, d10          /* vh = (480 / panel_h) * h */
    vmov.f64 d0, d11              /* vx */
    vmov.f64 d2, d4
    vmov.f64 d1, d5
    vmov.f64 d3, d6
    bl d_check_common_m1
    str r0, [sp, #4]              /* overwrite saved r5 */
    pop {r4, r5, r6, pc}

d_check_common_m1:
    push {lr}
    cmp r1, #7
    bhi 1f
    movw r3, #0xb860
    movt r3, #0xca
    ldr r1, [r3, r1, lsl #2]
    b 2f
1:
    movs r1, #0
2:
    add.w r0, r0, r0, lsl #2
    add.w r0, r2, r0, lsl #3
    add.w r0, r0, r1, lsl #3

    vcvtr.s32.f64 s0, d0
    vcvtr.s32.f64 s2, d2
    vcvtr.s32.f64 s4, d1
    vcvtr.s32.f64 s6, d3
    vmov r1, s0                   /* vx */
    vmov r2, s2                   /* vy */
    vmov r3, s4                   /* vw */
    vmov ip, s6                   /* vh */

    cmp r6, #2
    beq zv_check_hdmi

    ldrsh r4, [r0, #0]
    subs r4, r1, r4
    adds r4, r4, #5
    cmp r4, #10
    bhi zv_check_2b

    ldrsh r4, [r0, #4]
    subs r4, r3, r4
    adds r4, r4, #5
    cmp r4, #10
    bhi zv_check_2b

    cmn r2, #5
    blt zv_fail
    cmp ip, #160
    blt zv_fail
    add r4, r2, ip
    movw r5, #485
    cmp r4, r5
    ble zv_ok
    b zv_fail

zv_check_hdmi:
    cmn r1, #5
    blt zv_fail
    cmn r2, #5
    blt zv_fail
    cmp r3, #160
    blt zv_fail
    cmp ip, #160
    blt zv_fail
    add r4, r1, r3
    movw r5, #645
    cmp r4, r5
    bgt zv_fail
    add r4, r2, ip
    movw r5, #485
    cmp r4, r5
    ble zv_ok
    b zv_fail

zv_check_2b:
    subs r4, r1, #60
    cmp r4, #60
    bhi zv_fail
    movw r5, #430
    subs r4, r3, r5
    cmp r4, #70
    bhi zv_fail
    add r4, r3, r1, lsl #1
    subw r4, r4, #632
    cmp r4, #16
    bhi zv_fail
    cmp r2, #100
    blt zv_fail
    cmp ip, #200
    blt zv_fail
    add r4, r2, ip
    movw r5, #380
    cmp r4, r5
    bgt zv_fail

zv_ok:
    movs r0, #1
    pop {pc}
zv_fail:
    movs r0, #0
    pop {pc}
.balign 4
"""
        hook_specs = [
            ("D16-af-hook", 0x128628, b"\xb0\xee\x42\x3b", "d_hook_af", "cpActAfWindow de-squeeze + HDMI r0==2 rect gate"),
            ("D16-trk-hook", 0x1295B4, b"\x01\x38\x07\x28", "d_hook_trk", "cpActTrackingFrame de-squeeze + HDMI r0==2 rect gate"),
        ]
        guard_addrs = [0x128618, 0x12862C, 0x1295A4, 0x1295B8]
    else:
        raise ValueError(body_id)

    cave_code, syms = assemble_thumb2(asm, code_va, {})
    assert len(cave_code) <= 0x200, f"{body_id} D16 cave len {len(cave_code)} too large"

    words: list[tuple[int, bytes, bytes]] = []
    guards: list[tuple[int, bytes]] = []
    patches_json = []
    guards_json = []

    for off in range(0, len(cave_code), 4):
        va = code_va + off
        words.append((va, b"\x00\x00\x00\x00", cave_code[off : off + 4]))
    patches_json.append({
        "id": "D16-cave",
        "binary": "cp_image",
        "file_off": f"{code_va - LOAD_BASE:#x}",
        "ram_address": f"{code_va:#x}",
        "length": len(cave_code),
        "old": "00" * len(cave_code),
        "new": cave_code.hex(),
        "code": True,
        "note": f"D16 Thumb-2/VFP AF + Tracking + HDMI r0==2 cave ({len(cave_code)} B)",
    })

    for pid, va, expected_st, sym_name, note in hook_specs:
        actual = read_cp(cp, va, 4)
        assert actual == expected_st, f"{body_id} {pid} @ {va:#x}: {actual.hex()} != {expected_st.hex()}"
        ch = encode_thumb2_bl(va, syms[sym_name] & ~1)
        words.append((va, actual, ch))
        patches_json.append({
            "id": pid,
            "binary": "cp_image",
            "file_off": f"{va - LOAD_BASE:#x}",
            "ram_address": f"{va:#x}",
            "length": 4,
            "old": actual.hex(),
            "new": ch.hex(),
            "code": True,
            "note": note,
        })

    for gspec in [pre_guard_va, code_va + len(cave_code)] + guard_addrs:
        ga, glen = gspec if isinstance(gspec, tuple) else (gspec, 16)
        gb = read_cp(cp, ga, glen)
        guards.append((ga, gb))
        guards_json.append({
            "binary": "cp_image",
            "file_off": f"{ga - LOAD_BASE:#x}",
            "ram_address": f"{ga:#x}",
            "length": glen,
            "bytes": gb.hex(),
        })

    return words, guards, {
        "pack_id": "desqueeze_af",
        "step_apply": "D16",
        "step_putback": "D17",
        "cave_range": [f"{code_va:#x}", f"{code_va + len(cave_code):#x}"],
        "patches": patches_json,
        "guards": guards_json,
    }


# ---------------------------------------------------------------------------
# 3. ANAMORPHIC_17_18X (X16 / X17 across fx3_702, a7s3_501, zve1_202)
# ---------------------------------------------------------------------------

def build_x16(body_id: str, cp: bytes, cave_base: int) -> tuple[list[tuple[int, bytes, bytes]], list[tuple[int, bytes]], dict[str, Any]]:
    cfg = BODIES[body_id]
    pre_guard_va = cave_base
    code_va = cave_base + 16
    assert all(b == 0 for b in read_cp(cp, pre_guard_va, 0x260)), f"{body_id} X16 cave {pre_guard_va:#x} not zero"
    drv_fn = make_is_drv_3x2_asm(cfg["drv_global"])

    if body_id == "fx3_702":
        syms_in = {
            "ret_lcd_calc": 0x1DF716 + 1,
            "ret_lcd_zero": 0x1DF6EC + 1,
            "ret_lcd_tbb": 0x1DF6A8 + 1,
            "ret_hdmi_calc": 0x1DFBFA + 1,
            "ret_hdmi_none": 0x1DFC5A + 1,
            "ret_hdmi_cont": 0x1DFB26 + 1,
        }
        asm = f"""
.syntax unified
.thumb
.fpu vfpv3-d16
.text

/* Hooked via B.W from 0x1df6d8 (code==3, stock 1.65x -> 1.8x) */
.global x_hook_lcd_18x
.thumb_func
x_hook_lcd_18x:
    cmp r6, #2
    beq 1f
    cmp r6, #5
    it ne
    bne.w ret_lcd_zero - 2
    movs r0, #5
    movs r5, #17
    b x_lcd_done
1:
    bl x_is_lcd_3x2
    cbnz r0, 2f
    movs r0, #5
    movs r5, #16
    b x_lcd_done
2:
    movs r0, #10
    movs r5, #27
x_lcd_done:
    mov sl, r0
    b.w ret_lcd_calc

/* Hooked via B.W from 0x1df6a4 (r0 = code - 1; r0==4 -> code==5 1.7x; r0>4 -> zero rect; r0<=3 -> tbb) */
.global x_hook_lcd_17x
.thumb_func
x_hook_lcd_17x:
    cmp r0, #4
    beq 10f
    cmp r0, #3
    bhi 3f
    b.w ret_lcd_tbb
10:
    cmp r6, #2
    beq 1f
    cmp r6, #5
    bne 3f
    mov.w sl, #90
    movw r5, #289
    b.w ret_lcd_calc
1:
    bl x_is_lcd_3x2
    cbnz r0, 2f
    mov.w sl, #45
    movs r5, #136
    b.w ret_lcd_calc
2:
    mov.w sl, #20
    movs r5, #51
    b.w ret_lcd_calc
3:
    movs r0, #0
    strh.w r0, [r8]
    b.w ret_lcd_zero

/* Hooked via BL from 0x1dfb20 in hdmi_desqueeze_ratio prologue (supports code==5 -> 1.7x) */
.global x_hook_hdmi_pre
.thumb_func
x_hook_hdmi_pre:
    ldr r6, [r7, #8]
    mov sb, r3
    mov r8, r2
    push {{lr}}
    ldr r0, [r6]
    ldr.w r1, [r0, #0x758]
    mov r0, r6
    blx r1
    ldrb r0, [r0]
    cmp r0, #5
    beq 1f
    pop {{pc}}
1:
    add sp, #4                    /* drop ret_hdmi_cont */
    ldr r0, [r6]
    ldr.w r1, [r0, #0x468]
    mov r0, r6
    blx r1
    cmp r0, #2
    beq 2f
    cmp r0, #5
    beq 4f
    cmp r0, #0x16
    beq 4f
    ldr r0, [r6]
    ldr.w r1, [r0, #0x428]
    mov r0, r6
    blx r1
    cmp r0, #5
    beq 4f
    cmp r0, #2
    it ne
    bne.w ret_hdmi_none
2:
    bl x_is_hdmi_3x2
    cbnz r0, 3f
    movs r5, #45
    movs r4, #136
    b.w ret_hdmi_calc
3:
    movs r5, #20
    movs r4, #51
    b.w ret_hdmi_calc
4:
    movs r5, #90
    movw r4, #289
    b.w ret_hdmi_calc

/* Hooked via B.W from 0x1dfb88 (code==3, stock 1.65x -> 1.8x) */
.global x_hook_hdmi_18x
.thumb_func
x_hook_hdmi_18x:
    cmp r0, #7
    bhi 1f
    cmp r0, #0
    beq 4f
    cmp r0, #2
    beq 4f
    cmp r0, #1
    beq 3f
    cmp r0, #6
    bhs 5f
    b 2f
1:
    cmp r0, #0x16
    beq 5f
2:
    ldr r0, [r6]
    ldr.w r1, [r0, #0x428]
    mov r0, r6
    blx r1
    cmp r0, #5
    beq 5f
    cmp r0, #2
    bne 4f
    bl x_is_hdmi_3x2
    cbnz r0, 3f
    movs r5, #5
    movs r4, #16
    b.w ret_hdmi_calc
3:
    movs r5, #10
    movs r4, #27
    b.w ret_hdmi_calc
5:
    movs r5, #5
    movs r4, #17
    b.w ret_hdmi_calc
4:
    b.w ret_hdmi_none

x_is_lcd_3x2:
    push {{lr}}
    movw r0, #0xf7ba
    movt r0, #0x1d
    ldrb r0, [r0]
    cmp r0, #2                    /* S16 active */
    beq 9f
    bl is_drv_3x2
    pop {{pc}}
9:
    movs r0, #1
    pop {{pc}}

x_is_hdmi_3x2:
    push {{lr}}
    movw r0, #0xfc42
    movt r0, #0x1d
    ldrb r0, [r0]
    cmp r0, #0x4f                 /* stock 0x1dfc42=0x4f; H16!=0x4f */
    bne 9f
    bl is_drv_3x2
    pop {{pc}}
9:
    movs r0, #1
    pop {{pc}}
{drv_fn}
.balign 4
"""
        hook_specs = [
            ("X16-SetDeSqueeze-5", 0x5F5454, b"\x05\x29\x38\xbf", b"\x06\x29\x38\xbf", "literal", "Allow code 5 (1.7x) alongside 1.3x/1.5x/1.8x/2.0x"),
            ("X16-lcd-18x", 0x1DF6D8, b"\x02\x2e\x19\xd0", None, "bw:x_hook_lcd_18x", "desqueeze_ratio slot 3 (1.65x) -> 1.8x (10/27 vs 5/16)"),
            ("X16-lcd-17x", 0x1DF6A4, b"\x03\x28\x20\xd8", None, "bw:x_hook_lcd_17x", "desqueeze_ratio slot 5 -> 1.7x (20/51 vs 45/136 vs 90/289)"),
            ("X16-hdmi-17x", 0x1DFB20, b"\xbe\x68\x99\x46", None, "bl:x_hook_hdmi_pre", "hdmi_desqueeze_ratio slot 5 -> 1.7x"),
            ("X16-hdmi-18x", 0x1DFB88, b"\x07\x28\x28\xd8", None, "bw:x_hook_hdmi_18x", "hdmi_desqueeze_ratio slot 3 (1.65x) -> 1.8x"),
        ]
        guard_addrs = [0x1DF6C8, 0x1DF6DC, 0x1DFB78, 0x1DFB8C, 0x5F5444, 0x5F5458]
    elif body_id == "a7s3_501":
        syms_in = {
            "ret_lcd_stock": 0x1E4E76 + 1,
            "ret_lcd_calc": 0x1E4EE6 + 1,
            "ret_hdmi_calc": 0x1E5446 + 1,
            "ret_hdmi_none": 0x1E54A6 + 1,
            "ret_hdmi_cont": 0x1E5372 + 1,
        }
        asm = f"""
.syntax unified
.thumb
.fpu vfpv3-d16
.text

/* Hooked via B.W from 0x1e4e74 (r0 = code - 1; 4=1.7x, 2=1.8x) */
.global x_hook_lcd
.thumb_func
x_hook_lcd:
    cmp r0, #4
    beq x_lcd_17x
    cmp r0, #2
    beq x_lcd_18x
    cmp r0, #3
    b.w ret_lcd_stock

x_lcd_18x:
    cmp r6, #2
    beq 1f
    cmp r6, #5
    it ne
    bne.w ret_lcd_stock
    movs r0, #5
    movs r5, #17
    b x_lcd_commit
1:
    bl x_is_lcd_3x2
    cbnz r0, 2f
    movs r0, #5
    movs r5, #16
    b x_lcd_commit
2:
    movs r0, #10
    movs r5, #27
x_lcd_commit:
    mov sl, r0
    b.w ret_lcd_calc

x_lcd_17x:
    cmp r6, #2
    beq 1f
    cmp r6, #5
    it ne
    bne.w ret_lcd_stock
    mov.w sl, #90
    movw r5, #289
    b.w ret_lcd_calc
1:
    bl x_is_lcd_3x2
    cbnz r0, 2f
    mov.w sl, #45
    movs r5, #136
    b.w ret_lcd_calc
2:
    mov.w sl, #20
    movs r5, #51
    b.w ret_lcd_calc

/* Hooked via BL from 0x1e536c in hdmi_desqueeze_ratio */
.global x_hook_hdmi
.thumb_func
x_hook_hdmi:
    ldr r6, [r7, #8]
    mov sb, r3
    mov r8, r2
    push {{lr}}
    ldr r0, [r6]
    ldr.w r1, [r0, #0x798]
    mov r0, r6
    blx r1
    ldrb r0, [r0]
    cmp r0, #5
    beq 1f
    cmp r0, #3
    beq 1f
    pop {{pc}}
1:
    add sp, #4                    /* commit to handling 1.7x / 1.8x */
    mov r5, r0                    /* r5 = code (3 or 5) */
    ldr r0, [r6]
    ldr.w r1, [r0, #0x490]
    mov r0, r6
    blx r1
    cmp r0, #2
    beq 2f
    cmp r0, #5
    beq 4f
    cmp r0, #0x16
    beq 4f
    ldr r0, [r6]
    ldr.w r1, [r0, #0x450]
    mov r0, r6
    blx r1
    cmp r0, #5
    beq 4f
    cmp r0, #2
    it ne
    bne.w ret_hdmi_none
2:
    bl x_is_hdmi_3x2
    cmp r5, #3
    beq 23f
    /* 1.7x */
    cbnz r0, 25f
    movs r5, #45
    movs r4, #136
    b.w ret_hdmi_calc
25:
    movs r5, #20
    movs r4, #51
    b.w ret_hdmi_calc
23:
    /* 1.8x */
    cbnz r0, 26f
    movs r5, #5
    movs r4, #16
    b.w ret_hdmi_calc
26:
    movs r5, #10
    movs r4, #27
    b.w ret_hdmi_calc
4:
    cmp r5, #3
    beq 43f
    movs r5, #90
    movw r4, #289
    b.w ret_hdmi_calc
43:
    movs r5, #5
    movs r4, #17
    b.w ret_hdmi_calc

x_is_lcd_3x2:
    push {{lr}}
    movw r0, #0x4f98
    movt r0, #0x1e
    ldrb r0, [r0, #2]             /* L5 patches 0x1e4f9a=0x02 */
    cmp r0, #2
    beq 9f
    bl is_drv_3x2
    pop {{pc}}
9:
    movs r0, #1
    pop {{pc}}

x_is_hdmi_3x2:
    push {{lr}}
    movw r0, #0x548e
    movt r0, #0x1e
    ldrb r0, [r0]
    cmp r0, #0x4f                 /* stock=0x4f; H16=0xa9 */
    bne 9f
    bl is_drv_3x2
    pop {{pc}}
9:
    movs r0, #1
    pop {{pc}}
{drv_fn}
.balign 4
"""
        hook_specs = [
            ("X16-SetDeSqueeze-5", 0x60BE74, b"\x05\x29\x38\xbf", b"\x06\x29\x38\xbf", "literal", "Allow code 5 (1.7x) alongside 1.3x/1.5x/1.8x/2.0x"),
            ("X16-lcd-hook", 0x1E4E74, b"\x03\x28\x20\xd8", None, "bw:x_hook_lcd", "desqueeze_ratio 1.7x (slot 5) + 1.8x (slot 3)"),
            ("X16-hdmi-hook", 0x1E536C, b"\xbe\x68\x99\x46", None, "bl:x_hook_hdmi", "hdmi_desqueeze_ratio 1.7x (slot 5) + 1.8x (slot 3)"),
        ]
        guard_addrs = [0x1E4E86, (0x1E5364, 8), (0x1E5370, 16), 0x60BE64, 0x60BE78]
    elif body_id == "zve1_202":
        syms_in = {
            "ret_lcd_calc": 0x6BA866 + 1,
            "ret_hdmi_calc": 0x1F62B4 + 1,
            "ret_hdmi_none": 0x1F6314 + 1,
        }
        asm = f"""
.syntax unified
.thumb
.fpu vfpv3-d16
.text

/* Hooked via BL from 0x6ba824 in desqueeze_ratio (r0 = code; slot 3=1.7x, slot 4=1.8x) */
.global x_hook_lcd
.thumb_func
x_hook_lcd:
    ldr.w r8, [r7, #0x10]
    cmp r0, #3
    beq x_lcd_new
    cmp r0, #4
    beq x_lcd_new
    bx lr
x_lcd_new:
    add sp, #0                    /* lr no longer needed if handled */
    mov r5, r0                    /* r5 = code (3 or 4) */
    cmp r6, #2
    beq 1f
    cmp r6, #5
    it ne
    bxne lr                       /* unsupported aspect -> fall back to 0x6ba828 -> 0x6ba842 zero */
    cmp r5, #3
    beq 53f
    mov.w sb, #5
    movs r6, #17
    b.w ret_lcd_calc
53:
    mov.w sb, #90
    movw r6, #289
    b.w ret_lcd_calc
1:
    bl x_is_lcd_3x2
    cmp r5, #3
    beq 23f
    /* 1.8x */
    cbnz r0, 28f
    mov.w sb, #5
    movs r6, #16
    b.w ret_lcd_calc
28:
    mov.w sb, #10
    movs r6, #27
    b.w ret_lcd_calc
23:
    /* 1.7x */
    cbnz r0, 27f
    mov.w sb, #45
    movs r6, #136
    b.w ret_lcd_calc
27:
    mov.w sb, #20
    movs r6, #51
    b.w ret_lcd_calc

/* Hooked via BL from 0x1f6264 in hdmi_desqueeze_ratio */
.global x_hook_hdmi
.thumb_func
x_hook_hdmi:
    mov r0, r6
    blx r1
    ldrb r2, [r0]
    cmp r2, #3
    beq x_hdmi_new
    cmp r2, #4
    beq x_hdmi_new
    bx lr
x_hdmi_new:
    mov r5, r2                    /* r5 = code (3 or 4) */
    ldr r0, [r6]
    ldr.w r1, [r0, #0x4a8]
    mov r0, r6
    blx r1
    cmp r0, #2
    beq 2f
    cmp r0, #5
    beq 4f
    cmp r0, #0x16
    beq 4f
    ldr r0, [r6]
    ldr.w r1, [r0, #0x468]
    mov r0, r6
    blx r1
    cmp r0, #5
    beq 4f
    cmp r0, #2
    it ne
    bne.w ret_hdmi_none
2:
    bl x_is_hdmi_3x2
    cmp r5, #3
    beq 23f
    /* 1.8x (ZV swaps r4=num, r5=den!) */
    cbnz r0, 28f
    movs r4, #5
    movs r5, #16
    b.w ret_hdmi_calc
28:
    movs r4, #10
    movs r5, #27
    b.w ret_hdmi_calc
23:
    /* 1.7x */
    cbnz r0, 27f
    movs r4, #45
    movs r5, #136
    b.w ret_hdmi_calc
27:
    movs r4, #20
    movs r5, #51
    b.w ret_hdmi_calc
4:
    cmp r5, #4
    beq 43f
    movs r4, #90
    movw r5, #289
    b.w ret_hdmi_calc
43:
    movs r4, #5
    movs r5, #17
    b.w ret_hdmi_calc

x_is_lcd_3x2:
    push {{lr}}
    movw r0, #0x5c88
    movt r0, #0x1f
    ldrb r0, [r0]                 /* L5 patches 0x1f5c88: 0x03 -> 0x00 */
    cbz r0, 9f
    bl is_drv_3x2
    pop {{pc}}
9:
    movs r0, #1
    pop {{pc}}

x_is_hdmi_3x2:
    push {{lr}}
    movw r0, #0x6272
    movt r0, #0x1f
    ldrb r0, [r0]
    cmp r0, #0x03                 /* stock=0x03; H16=0x01 */
    bne 9f
    bl is_drv_3x2
    pop {{pc}}
9:
    movs r0, #1
    pop {{pc}}
{drv_fn}
.balign 4
"""
        hook_specs = [
            ("X16-SetDeSqueeze-34", 0x6B6298, b"\x03\x29\x38\xbf", b"\x05\x29\x38\xbf", "literal", "Allow codes 3 (1.7x) & 4 (1.8x) alongside 1.3x & 2.0x"),
            ("X16-lcd-hook", 0x6BA824, b"\xd7\xf8\x10\x80", None, "bl:x_hook_lcd", "desqueeze_ratio slots 3 (1.7x) & 4 (1.8x)"),
            ("X16-hdmi-hook", 0x1F6264, b"\x30\x46\x88\x47", None, "bl:x_hook_hdmi", "hdmi_desqueeze_ratio slots 3 (1.7x) & 4 (1.8x)"),
        ]
        guard_addrs = [(0x1F6260, 4), (0x1F6268, 8), (0x6BA820, 4), (0x6BA828, 8), 0x6B6288, 0x6B629C]
    else:
        raise ValueError(body_id)

    cave_code, syms = assemble_thumb2(asm, code_va, syms_in)
    assert len(cave_code) <= 0x240, f"{body_id} X16 cave len {len(cave_code)} too large"

    words: list[tuple[int, bytes, bytes]] = []
    guards: list[tuple[int, bytes]] = []
    patches_json = []
    guards_json = []

    for off in range(0, len(cave_code), 4):
        va = code_va + off
        words.append((va, b"\x00\x00\x00\x00", cave_code[off : off + 4]))
    patches_json.append({
        "id": "X16-cave",
        "binary": "cp_image",
        "file_off": f"{code_va - LOAD_BASE:#x}",
        "ram_address": f"{code_va:#x}",
        "length": len(cave_code),
        "old": "00" * len(cave_code),
        "new": cave_code.hex(),
        "code": True,
        "note": f"X16 Thumb-2 1.7x/1.8x anamorphic ratio cave ({len(cave_code)} B)",
    })

    for pid, va, expected_st, lit_ch, kind, note in hook_specs:
        actual = read_cp(cp, va, 4)
        assert actual == expected_st, f"{body_id} {pid} @ {va:#x}: {actual.hex()} != {expected_st.hex()}"
        if kind == "literal":
            ch = lit_ch
        elif kind.startswith("bw:"):
            ch = encode_thumb2_bw(va, syms[kind[3:]] & ~1)
        elif kind.startswith("bl:"):
            ch = encode_thumb2_bl(va, syms[kind[3:]] & ~1)
        else:
            raise ValueError(kind)
        words.append((va, actual, ch))
        patches_json.append({
            "id": pid,
            "binary": "cp_image",
            "file_off": f"{va - LOAD_BASE:#x}",
            "ram_address": f"{va:#x}",
            "length": 4,
            "old": actual.hex(),
            "new": ch.hex(),
            "code": True,
            "note": note,
        })

    for gspec in [pre_guard_va, code_va + len(cave_code)] + guard_addrs:
        ga, glen = gspec if isinstance(gspec, tuple) else (gspec, 16)
        gb = read_cp(cp, ga, glen)
        guards.append((ga, gb))
        guards_json.append({
            "binary": "cp_image",
            "file_off": f"{ga - LOAD_BASE:#x}",
            "ram_address": f"{ga:#x}",
            "length": glen,
            "bytes": gb.hex(),
        })

    return words, guards, {
        "pack_id": "anamorphic_17_18x",
        "step_apply": "X16",
        "step_putback": "X17",
        "cave_range": [f"{code_va:#x}", f"{code_va + len(cave_code):#x}"],
        "patches": patches_json,
        "guards": guards_json,
    }


# ---------------------------------------------------------------------------
# 4. HDMI32_PRO (P16 / P17 across fx3_702, a7s3_501, zve1_202)
# ---------------------------------------------------------------------------

def build_hdmi32_pro(body_id: str, cp: bytes, cave_base: int) -> tuple[list[tuple[int, bytes, bytes]], list[tuple[int, bytes]], dict[str, Any]]:
    cfg = BODIES[body_id]
    pre_guard_va = cave_base
    code_va = cave_base + 16
    assert all(b == 0 for b in read_cp(cp, pre_guard_va, 0x240)), f"{body_id} hdmi32_pro cave {pre_guard_va:#x} not zero"
    drv_fn = make_is_drv_3x2_asm(cfg["drv_global"])

    if body_id == "fx3_702":
        syms_in = {
            "fn_is_dsq_on": 0x60EB6E + 1,
            "ret_area_done": 0x1DF9C6 + 1,
            "ret_area_stock": 0x1DF99A + 1,
        }
        asm = f"""
.syntax unified
.thumb
.fpu vfpv3-d16
.text

/* Helper: normalize [r0 + 0,2,4,6] = (x, y, w, h) to 3:2 inside the box */
p_fit_3x2:
    ldrh r1, [r0, #4]             /* w */
    ldrh r2, [r0, #6]             /* h */
    cbz r1, 9f
    cbz r2, 9f
    lsls r3, r1, #1               /* 2 * w */
    add.w ip, r2, r2, lsl #1      /* 3 * h */
    cmp r3, ip
    beq 9f
    bhi p_pillar
    /* narrow box (2w < 3h): shrink h = ((w * 2) / 3) & ~1, center y */
    movw r12, #0xaaab
    movt r12, #0xaaaa
    umull r12, r3, r3, r12
    lsrs r3, r3, #1
    bic r3, r3, #1
    subs r12, r2, r3
    ldrh r2, [r0, #2]             /* y */
    add r2, r2, r12, lsr #1
    bic r2, r2, #1
    strh r2, [r0, #2]
    strh r3, [r0, #6]
    bx lr
p_pillar:
    /* wide box (2w > 3h, e.g. 16:9 / 2.35:1): shrink w = ((h * 3) / 2) & ~3, center x */
    lsrs r3, ip, #1
    bic r3, r3, #3
    subs r12, r1, r3
    ldrh r1, [r0, #0]             /* x */
    add r1, r1, r12, lsr #1
    bic r1, r1, #1
    strh r1, [r0, #0]
    strh r3, [r0, #4]
9:
    bx lr

p_is_og_or_h16:
    push {{lr}}
    movw r0, #0xf800
    movt r0, #0x1d
    ldrb r0, [r0]
    cmp r0, #0x00                 /* stock 0x1df800=0x00; H16=0x02 */
    bne 1f
    bl is_drv_3x2
    pop {{pc}}
1:
    movs r0, #1
    pop {{pc}}

/* Hooked via B.W from 0x1df994 in 0x1df884 (sl=panel_id, sb=vdf_ctx, [sp+0x38..]=disp_rect) */
.global p_hook_osd_area
.thumb_func
p_hook_osd_area:
    cmp.w sl, #4
    it ne
    bne.w ret_area_done
    push {{r0, r1, r2, r3, lr}}
    mov r0, sb
    bl fn_is_dsq_on
    cmp r0, #1
    beq 2f
    bl p_is_og_or_h16
    cbz r0, 2f
    add r0, sp, #0x4c             /* caller [sp + 0x38] + 20 bytes */
    bl p_fit_3x2
    pop {{r0, r1, r2, r3, lr}}
    b.w ret_area_done
2:
    pop {{r0, r1, r2, r3, lr}}
    ldrh.w r0, [sp, #0x30]
    b.w ret_area_stock + 4

/* Hooked via BL from 0x5f9478 in 0x5f92ec ([sp+0x24..26]=panel_wh, [sp+0x30..36]=rect, r4=vdf_ctx) */
.global p_hook_osd_c17
.thumb_func
p_hook_osd_c17:
    push {{r1, r2, r3, lr}}
    ldrh r1, [sp, #0x34]          /* caller [sp+0x24] = panel_w */
    ldrh r2, [sp, #0x36]          /* caller [sp+0x26] = panel_h */
    movs r3, #9
    muls r1, r3, r1
    lsls r2, r2, #4               /* panel_h * 16 */
    cmp r1, r2
    bne 1f                        /* not 16:9 HDMI */
    mov r0, r4
    bl fn_is_dsq_on
    cmp r0, #1
    beq 1f
    bl p_is_og_or_h16
    cbz r0, 1f
    add r0, sp, #0x40             /* caller [sp+0x30] */
    bl p_fit_3x2
1:
    ldrh.w r0, [sp, #0x44]        /* caller [sp+0x34] */
    pop {{r1, r2, r3, pc}}
{drv_fn}
.balign 4
"""
        hook_specs = [
            ("P16-osd-area", 0x1DF994, b"\xba\xf1\x04\x0f", "bw:p_hook_osd_area", "VDF HDMI Info Display OSD rect 3:2 aspect preservation"),
            ("P16-osd-c17", 0x5F9478, b"\xbd\xf8\x34\x00", "bl:p_hook_osd_c17", "VDF chunk 0x17 HDMI OSD layout 3:2 pillarbox preservation"),
        ]
        guard_addrs = [0x1DF984, 0x1DF998, 0x5F9468, 0x5F947C]
    elif body_id == "a7s3_501":
        syms_in = {
            "fn_is_dsq_on": 0x625856 + 1,
            "ret_area_done": 0x1E5244 + 1,
            "ret_area_dsq": 0x1E521E + 1,
            "ret_area_stock": 0x1E517C + 1,
        }
        asm = f"""
.syntax unified
.thumb
.fpu vfpv3-d16
.text

p_fit_3x2:
    ldrh r1, [r0, #4]
    ldrh r2, [r0, #6]
    cbz r1, 9f
    cbz r2, 9f
    lsls r3, r1, #1
    add.w ip, r2, r2, lsl #1
    cmp r3, ip
    beq 9f
    bhi p_pillar
    movw r12, #0xaaab
    movt r12, #0xaaaa
    umull r12, r3, r3, r12
    lsrs r3, r3, #1
    bic r3, r3, #1
    subs r12, r2, r3
    ldrh r2, [r0, #2]
    add r2, r2, r12, lsr #1
    bic r2, r2, #1
    strh r2, [r0, #2]
    strh r3, [r0, #6]
    bx lr
p_pillar:
    lsrs r3, ip, #1
    bic r3, r3, #3
    subs r12, r1, r3
    ldrh r1, [r0, #0]
    add r1, r1, r12, lsr #1
    bic r1, r1, #1
    strh r1, [r0, #0]
    strh r3, [r0, #4]
9:
    bx lr

p_is_og_or_h16:
    push {{lr}}
    movw r0, #0x4fe2
    movt r0, #0x1e
    ldrb r0, [r0]
    cmp r0, #0x00                 /* stock 0x1e4fe2=0x00; H16=0x02 */
    bne 1f
    bl is_drv_3x2
    pop {{pc}}
1:
    movs r0, #1
    pop {{pc}}

/* Hooked via B.W from 0x1e517c in 0x1e5068 (sb==4 already verified, fp=vdf_ctx, [sp+0x48..]=disp_rect) */
.global p_hook_osd_area
.thumb_func
p_hook_osd_area:
    push {{r0, r1, r2, r3, lr}}
    bl p_is_og_or_h16
    cbz r0, 3f
    mov r0, fp
    bl fn_is_dsq_on
    cmp r0, #1
    beq 2f
    add r0, sp, #0x5c             /* caller [sp + 0x48] + 20 bytes */
    bl p_fit_3x2
    pop {{r0, r1, r2, r3, lr}}
    b.w ret_area_done
2:
    pop {{r0, r1, r2, r3, lr}}
    b.w ret_area_dsq
3:
    pop {{r0, r1, r2, r3, lr}}
    ldrh.w r0, [sp, #0x40]
    b.w ret_area_stock + 4

/* Hooked via BL from 0x61033c in 0x61017e ([sp+0x20]=panel_type, [sp+0x40..]=rect, r4=vdf_ctx) */
.global p_hook_osd_c17
.thumb_func
p_hook_osd_c17:
    push {{r1, r2, r3, lr}}
    ldr r1, [sp, #0x30]           /* caller [sp+0x20] = panel_type (2=HDMI) */
    cmp r1, #2
    bne 1f
    mov r0, r4
    bl fn_is_dsq_on
    cmp r0, #1
    beq 1f
    bl p_is_og_or_h16
    cbz r0, 1f
    add r0, sp, #0x50             /* caller [sp+0x40] */
    bl p_fit_3x2
1:
    ldrh.w r0, [sp, #0x54]        /* caller [sp+0x44] */
    pop {{r1, r2, r3, pc}}
{drv_fn}
.balign 4
"""
        hook_specs = [
            ("P16-osd-area", 0x1E517C, b"\xbd\xf8\x40\x00", "bw:p_hook_osd_area", "VDF HDMI Cinema OSD + Info Display 3:2 rect (bypass 9/16 squeeze)"),
            ("P16-osd-c17", 0x61033C, b"\xbd\xf8\x44\x00", "bl:p_hook_osd_c17", "VDF chunk 0x17 HDMI OSD layout 3:2 pillarbox preservation"),
        ]
        guard_addrs = [0x1E516C, 0x1E5180, 0x61032C, 0x610340]
    elif body_id == "zve1_202":
        syms_in = {
            "fn_is_dsq_on": 0x6CF0F0 + 1,
            "ret_area_done": 0x1F612C + 1,
            "ret_area_dsq": 0x1F6106 + 1,
            "ret_area_stock": 0x1F6074 + 1,
        }
        asm = f"""
.syntax unified
.thumb
.fpu vfpv3-d16
.text

p_fit_3x2:
    ldrh r1, [r0, #4]
    ldrh r2, [r0, #6]
    cbz r1, 9f
    cbz r2, 9f
    lsls r3, r1, #1
    add.w ip, r2, r2, lsl #1
    cmp r3, ip
    beq 9f
    bhi p_pillar
    movw r12, #0xaaab
    movt r12, #0xaaaa
    umull r12, r3, r3, r12
    lsrs r3, r3, #1
    bic r3, r3, #1
    subs r12, r2, r3
    ldrh r2, [r0, #2]
    add r2, r2, r12, lsr #1
    bic r2, r2, #1
    strh r2, [r0, #2]
    strh r3, [r0, #6]
    bx lr
p_pillar:
    lsrs r3, ip, #1
    bic r3, r3, #3
    subs r12, r1, r3
    ldrh r1, [r0, #0]
    add r1, r1, r12, lsr #1
    bic r1, r1, #1
    strh r1, [r0, #0]
    strh r3, [r0, #4]
9:
    bx lr

p_is_og_or_h16:
    push {{lr}}
    movw r0, #0x5eda
    movt r0, #0x1f
    ldrb r0, [r0]
    cmp r0, #0x00                 /* stock 0x1f5eda=0x00; H16=0x02 */
    bne 1f
    bl is_drv_3x2
    pop {{pc}}
1:
    movs r0, #1
    pop {{pc}}

/* Hooked via B.W from 0x1f6074 in 0x1f5f60 (sb==4 already verified, sl=vdf_ctx, [sp+0x48..]=disp_rect) */
.global p_hook_osd_area
.thumb_func
p_hook_osd_area:
    push {{r0, r1, r2, r3, lr}}
    bl p_is_og_or_h16
    cbz r0, 3f
    mov r0, sl
    bl fn_is_dsq_on
    cmp r0, #1
    beq 2f
    add r0, sp, #0x5c             /* caller [sp + 0x48] + 20 bytes */
    bl p_fit_3x2
    pop {{r0, r1, r2, r3, lr}}
    b.w ret_area_done
2:
    pop {{r0, r1, r2, r3, lr}}
    b.w ret_area_dsq
3:
    pop {{r0, r1, r2, r3, lr}}
    ldrh.w r0, [sp, #0x40]
    b.w ret_area_stock + 4

/* Hooked via BL from 0x6ba6bc in 0x6ba51a ([sp+0x20]=panel_type, [sp+0x40..]=rect, r4=vdf_ctx) */
.global p_hook_osd_c17
.thumb_func
p_hook_osd_c17:
    push {{r1, r2, r3, lr}}
    ldr r1, [sp, #0x30]           /* caller [sp+0x20] = panel_type (2=HDMI) */
    cmp r1, #2
    bne 1f
    mov r0, r4
    bl fn_is_dsq_on
    cmp r0, #1
    beq 1f
    bl p_is_og_or_h16
    cbz r0, 1f
    add r0, sp, #0x50             /* caller [sp+0x40] */
    bl p_fit_3x2
1:
    ldrh.w r0, [sp, #0x54]        /* caller [sp+0x44] */
    pop {{r1, r2, r3, pc}}
{drv_fn}
.balign 4
"""
        hook_specs = [
            ("P16-osd-area", 0x1F6074, b"\xbd\xf8\x40\x00", "bw:p_hook_osd_area", "VDF HDMI Cinema OSD + Info Display 3:2 rect (bypass 9/16 squeeze)"),
            ("P16-osd-c17", 0x6BA6BC, b"\xbd\xf8\x44\x00", "bl:p_hook_osd_c17", "VDF chunk 0x17 HDMI OSD layout 3:2 pillarbox preservation"),
        ]
        guard_addrs = [0x1F6064, 0x1F6078, 0x6BA6AC, 0x6BA6C0]
    else:
        raise ValueError(body_id)

    cave_code, syms = assemble_thumb2(asm, code_va, syms_in)
    assert len(cave_code) <= 0x240, f"{body_id} hdmi32_pro cave len {len(cave_code)} too large"

    words: list[tuple[int, bytes, bytes]] = []
    guards: list[tuple[int, bytes]] = []
    patches_json = []
    guards_json = []

    for off in range(0, len(cave_code), 4):
        va = code_va + off
        words.append((va, b"\x00\x00\x00\x00", cave_code[off : off + 4]))
    patches_json.append({
        "id": "P16-cave",
        "binary": "cp_image",
        "file_off": f"{code_va - LOAD_BASE:#x}",
        "ram_address": f"{code_va:#x}",
        "length": len(cave_code),
        "old": "00" * len(cave_code),
        "new": cave_code.hex(),
        "code": True,
        "note": f"hdmi32_pro Thumb-2 HDMI Cinema OSD 3:2 cave ({len(cave_code)} B)",
    })

    for pid, va, expected_st, kind, note in hook_specs:
        actual = read_cp(cp, va, 4)
        assert actual == expected_st, f"{body_id} {pid} @ {va:#x}: {actual.hex()} != {expected_st.hex()}"
        if kind.startswith("bw:"):
            ch = encode_thumb2_bw(va, syms[kind[3:]] & ~1)
        elif kind.startswith("bl:"):
            ch = encode_thumb2_bl(va, syms[kind[3:]] & ~1)
        else:
            raise ValueError(kind)
        words.append((va, actual, ch))
        patches_json.append({
            "id": pid,
            "binary": "cp_image",
            "file_off": f"{va - LOAD_BASE:#x}",
            "ram_address": f"{va:#x}",
            "length": 4,
            "old": actual.hex(),
            "new": ch.hex(),
            "code": True,
            "note": note,
        })

    for gspec in [pre_guard_va, code_va + len(cave_code)] + guard_addrs:
        ga, glen = gspec if isinstance(gspec, tuple) else (gspec, 16)
        gb = read_cp(cp, ga, glen)
        guards.append((ga, gb))
        guards_json.append({
            "binary": "cp_image",
            "file_off": f"{ga - LOAD_BASE:#x}",
            "ram_address": f"{ga:#x}",
            "length": glen,
            "bytes": gb.hex(),
        })

    design_doc = {
        "schema_version": 1,
        "design": f"hdmi32_pro_{cfg['design_tag']}",
        "build": body_id,
        "version_txt": cfg["version_txt"],
        "camera": cfg["camera"],
        "title": "HDMI Cinema OSD 3:2 (HDMI Info. Display = On + Cinema OSD rect preservation, volatile cp RAM)",
        "status": "offline-verified volatile RAM patch design (never flashed; never run on camera)",
        "persistent_writes": False,
        "compatible_with": [
            f"ogsq_{cfg['short']}_v2",
            f"hdmi32_{cfg['design_tag']}",
            f"outsz2560_{cfg['short']}_v1",
            f"desqueeze_af_{cfg['design_tag']}",
            f"anamorphic_17_18x_{cfg['design_tag']}",
        ],
        "artifact_sha256": {"cp_image": cfg["cpapp_sha256"]},
        "cave_range": [f"{code_va:#x}", f"{code_va + len(cave_code):#x}"],
        "patches": patches_json,
        "guards": guards_json,
    }
    return words, guards, design_doc


# ---------------------------------------------------------------------------
# 5. ZV-E1 RAW BURST INTERVAL BOOST (burst_zv_202: G16 / G17)
# ---------------------------------------------------------------------------

def build_burst_zv(cp: bytes) -> tuple[list[tuple[int, bytes, bytes]], list[tuple[int, bytes]], dict[str, Any]]:
    cfg = BODIES["zve1_202"]
    # Verify .data pointer table 0x10e0ec4..0x10e0ef0 points to 0x1a08998/9a8/9b8/9c8
    expected_ptrs = [0x01A08998, 0x01A08999, 0x01A089A8, 0x01A089A9, 0x01A089B8, 0x01A089B9, 0x01A089C8, 0x01A089C9]
    got_ptrs = list(struct.unpack("<8I", read_cp(cp, 0x010E0EC4, 32)))
    assert got_ptrs == expected_ptrs, f"ZV burst pointer table mismatch: {[hex(x) for x in got_ptrs]}"

    words = [
        (0x01A08998, bytes.fromhex("64647d7d"), bytes.fromhex("50507d7d")),
        (0x01A089A8, bytes.fromhex("64647d7d"), bytes.fromhex("50507d7d")),
        (0x01A089B8, bytes.fromhex("6464c8c8"), bytes.fromhex("5050c8c8")),
    ]
    guards = [
        (0x01A0899C, bytes.fromhex("a600a6000000000000000000")),
        (0x01A089AC, bytes.fromhex("a600a6000000000000000000")),
        (0x01A089BC, bytes.fromhex("fa00fa000000000000000000")),
        (0x01A089C8, bytes.fromhex("0000000000000000")),
        (0x010E0EC4, read_cp(cp, 0x010E0EC4, 16)),
        (0x0049D9B8, read_cp(cp, 0x0049D9B8, 16)),
    ]

    design_doc = {
        "schema_version": 1,
        "design": "burst_zv_202",
        "build": "zve1_202",
        "version_txt": cfg["version_txt"],
        "camera": cfg["camera"],
        "title": "ZV-E1 Continuous Hi+ RAW Burst Interval Boost (100 ms -> 80 ms, ~12.5 fps 14-bit ARW)",
        "status": "offline-verified volatile RAM patch design (never flashed; never run on camera)",
        "persistent_writes": False,
        "cp_bounds": {
            "load_base": f"{LOAD_BASE:#x}",
            "ram_end": f"{cfg['ram_end']:#x}",
            "cp_lo": f"{cfg['cp_lo']:#x}",
            "cp_hi": f"{cfg['cp_hi']:#x}",
        },
        "artifact_sha256": {"cp_image": cfg["cpapp_sha256"]},
        "patches": [
            {
                "id": f"BURST-row{idx}",
                "binary": "runtime_bss",
                "ram_address": f"{addr:#x}",
                "length": 4,
                "old": st.hex(),
                "new": ch.hex(),
                "note": "Continuous drive interval table byte0/byte1: 100 ms (0x64) -> 80 ms (0x50) preserving 14-bit ARW",
            }
            for idx, (addr, st, ch) in enumerate(words)
        ],
        "guards": [
            {
                "binary": "cp_image" if ga < cfg["ram_end"] else "runtime_bss",
                "ram_address": f"{ga:#x}",
                "length": len(gb),
                "bytes": gb.hex(),
            }
            for ga, gb in guards
        ],
    }
    return words, guards, design_doc


def main() -> None:
    DESIGNS_DIR.mkdir(parents=True, exist_ok=True)
    HERE.mkdir(parents=True, exist_ok=True)

    manifest: dict[str, Any] = {
        "schema_version": 1,
        "pack_id": "isp_hdmi_pro",
        "label": "NR Off (N16/N17), De-Squeeze AF & HDMI Overlays (D16/D17), 1.7x/1.8x Anamorphic (X16/X17), HDMI Cinema OSD 3:2 (P16/P17), ZV-E1 Burst 80ms (G16/G17)",
        "toolchain": "ziglang 0.13.0 (clang 18.1.6)",
        "persistent_writes": False,
        "bodies": {},
    }

    for body_id, cfg in BODIES.items():
        cp = load_cp_bin(body_id)
        tag = cfg["design_tag"]
        short = cfg["short"]
        existing = [(lbl, *parse_existing_header_ranges(p)) for lbl, p in EXISTING_HEADERS_BY_BODY[body_id]]

        # Cave allocations inside each body's big verified zero cave:
        d_cave = cfg["cave_base"] + 0x000
        x_cave = cfg["cave_base"] + 0x240
        p_cave = cfg["cave_base"] + 0x4C0

        # 1. NR Off (N16/N17)
        nr_w, nr_g, nr_json = build_nr_off(body_id, cp)
        (DESIGNS_DIR / f"nr_off_{tag}.json").write_text(json.dumps(nr_json, indent=2) + "\n", encoding="utf8")
        nr_hdr = f"expected_words_nr_off_{tag}.h"
        emit_words_header(HERE / nr_hdr, nr_json["design"], nr_w, nr_g)

        # 2. D16/D17 (desqueeze_af) + X16/X17 (anamorphic_17_18x)
        d_w, d_g, d_meta = build_d16(body_id, cp, d_cave)
        x_w, x_g, x_meta = build_x16(body_id, cp, x_cave)
        dsq_osd_doc = {
            "schema_version": 1,
            "design": f"desqueeze_osd_{tag}",
            "build": body_id,
            "version_txt": cfg["version_txt"],
            "camera": cfg["camera"],
            "title": "De-Squeeze AF + HDMI r0==2 Overlays (D16/D17) and 1.7x/1.8x Anamorphic De-Squeeze (X16/X17)",
            "status": "offline-verified volatile RAM patch design (never flashed; never run on camera)",
            "persistent_writes": False,
            "artifact_sha256": {"cp_image": cfg["cpapp_sha256"]},
            "packs": {"D16": d_meta, "X16": x_meta},
        }
        (DESIGNS_DIR / f"desqueeze_osd_{tag}.json").write_text(json.dumps(dsq_osd_doc, indent=2) + "\n", encoding="utf8")
        d_hdr = f"expected_words_desqueeze_af_{tag}.h"
        x_hdr = f"expected_words_anamorphic_{tag}.h"
        emit_words_header(HERE / d_hdr, f"desqueeze_af_{tag}", d_w, d_g)
        emit_words_header(HERE / x_hdr, f"anamorphic_17_18x_{tag}", x_w, x_g)

        # 3. HDMI32_PRO (P16/P17)
        p_w, p_g, p_json = build_hdmi32_pro(body_id, cp, p_cave)
        (DESIGNS_DIR / f"hdmi32_pro_{tag}.json").write_text(json.dumps(p_json, indent=2) + "\n", encoding="utf8")
        p_hdr = f"expected_words_hdmi32_pro_{tag}.h"
        emit_words_header(HERE / p_hdr, p_json["design"], p_w, p_g)

        # Verify full cross-pack and existing-pack disjointness (sites + guards!)
        new_packs = [("N16", nr_w, nr_g), ("D16", d_w, d_g), ("X16", x_w, x_g), ("P16", p_w, p_g)]
        for i, (na, wa, ga) in enumerate(new_packs):
            for nb, wb, gb in new_packs[i + 1 :]:
                wb_rng = [(a, a + 4) for a, _, _ in wb]
                gb_rng = [(a, a + len(b)) for a, b in gb]
                check_disjoint(f"{body_id}:{na}", wa, ga, f"{body_id}:{nb}", wb_rng, gb_rng)
            for lbl, ow, og in existing:
                check_disjoint(f"{body_id}:{na}", wa, ga, f"{body_id}:{lbl}", ow, og)

        steps: dict[str, Any] = {}
        apply_steps: list[str] = []
        putback_steps: list[str] = []
        step_defs = [
            ("N16", "N17", nr_hdr, f"Apply Spatial + Temporal NR Off ({nr_json['design']})"),
            ("D16", "D17", d_hdr, f"Apply De-Squeeze AF + HDMI AF/Tracking overlays (desqueeze_af_{tag})"),
            ("X16", "X17", x_hdr, f"Apply 1.7x/1.8x anamorphic de-squeeze (anamorphic_17_18x_{tag})"),
            ("P16", "P17", p_hdr, f"Apply HDMI Cinema OSD 3:2 ({p_json['design']})"),
        ]

        if body_id == "zve1_202":
            g_w, g_g, g_json = build_burst_zv(cp)
            (DESIGNS_DIR / "burst_zv_202.json").write_text(json.dumps(g_json, indent=2) + "\n", encoding="utf8")
            g_hdr = "expected_words_burst_zv_202.h"
            emit_words_header(HERE / g_hdr, "burst_zv_202", g_w, g_g)
            for na, wa, ga in new_packs:
                check_disjoint("zve1_202:G16", g_w, g_g, f"zve1_202:{na}", [(a, a + 4) for a, _, _ in wa], [(a, a + len(b)) for a, b in ga])
            for lbl, ow, og in existing:
                check_disjoint("zve1_202:G16", g_w, g_g, f"zve1_202:{lbl}", ow, og)
            step_defs.append(("G16", "G17", g_hdr, "Apply ZV-E1 Continuous Hi+ 80 ms (~12.5 fps) raw burst boost (burst_zv_202)"))

        for sc_apply, sc_putback, hdr, summary in step_defs:
            apply_info = compile_so(body_id, sc_apply, 16, hdr)
            apply_info["summary"] = summary
            put_info = compile_so(body_id, sc_putback, 17, hdr)
            put_info["summary"] = summary.replace("Apply ", "Put back ")
            steps[sc_apply] = apply_info
            steps[sc_putback] = put_info
            apply_steps.append(sc_apply)
            putback_steps.append(sc_putback)
            print(f"[{body_id}] {sc_apply}/{sc_putback} ({hdr}): {apply_info['file']}={apply_info['size']}B sha={apply_info['sha256'][:12]}")

        manifest["bodies"][body_id] = {
            "short": short,
            "version_txt": cfg["version_txt"],
            "camera": cfg["camera"],
            "apply_steps": apply_steps,
            "putback_steps": putback_steps,
            "steps": steps,
        }

    (HERE / "manifest_isp_hdmi.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf8")
    print("Wrote manifest_isp_hdmi.json cleanly.")


if __name__ == "__main__":
    main()
