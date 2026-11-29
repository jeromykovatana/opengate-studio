#!/usr/bin/env python3
"""Generate designs, C headers, reproducible AArch64 .so helpers, and manifests for:
  1. v60_cardspeed (M19 apply / M20 putback across fx3_702, a7s3_501, zve1_202)
  2. pal25_hevc    (Y19 apply / Y20 putback across zve1_202, a7s3_501, fx3_702)

Strictly 100% offline, volatile RAM only (persistent_writes: false, <= 16 B guards).
Compiled with ziglang 0.13.0 (clang 18.1.6).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import struct
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
STUDIO_ROOT = HERE.parents[1]
WORKSPACE_ROOT = STUDIO_ROOT.parent
DESIGNS_DIR = STUDIO_ROOT / "designs"
READCHECK_C = STUDIO_ROOT / "src" / "common" / "readcheck.c"

MAX_HELPER_BYTES = 65520
NOP = 0xD503201F

ZIG_CC_FLAGS = [
    "-target", "aarch64-linux-gnu",
    "-std=gnu11",
    "-O1",
    "-Wall",
    "-Wextra",
    "-Werror",
    "-fPIC",
    "-shared",
    "-nostdlib",
    "-ffreestanding",
    "-fno-stack-protector",
    "-fno-builtin",
    "-fno-asynchronous-unwind-tables",
    "-Wl,-soname,libJit.so",
    "-Wl,--no-undefined",
    "-Wl,-z,now",
    "-g0",
    "-s",
    "-Wl,-z,max-page-size=4096",
]

BODIES: dict[str, dict[str, Any]] = {
    "fx3_702": {
        "fw_dir": "fx3",
        "kit_dir": "fx3_702",
        "prefix": "fx3",
        "camera": "ILME-FX3 (FX3), firmware 7.02",
        "version_txt": "39180_21.2025122503",
        "av_guard": 0x395080,
        "v60": {
            "fn_va": 0x103C88,
            "fn_size": 604,
            "rc4_off": 0x103E7C,
            "rc5_off": 0x103EA8,
            "guards": [0x0, 0x103E60, 0x103E80, 0x103EB0],
        },
        "pal25": {
            "cave": 0x6F300,
            "cave_limit": 0x6F488,
            "memcpy_plt": 0x7B9D0,
            "norm_fps": 0x1032EC,
            "hook_param": 0xF1094,
            "hook_rate": 0x1035B4,
            "hook_hvcc": 0x21FC64,
            "hvcc_mode": "cmp_entry",
            "vpc_off": 0x170,
            "vq_off": 0x174,
            "fps_off": 0x178,
            "hvcc_guards": [0x21FC50, 0x21FC6C],
        },
    },
    "a7s3_501": {
        "fw_dir": "a7siii",
        "kit_dir": "a7s3_501",
        "prefix": "s3",
        "camera": "ILCE-7SM3 (a7S III), firmware 5.01",
        "version_txt": "39183_16.2026041504",
        "av_guard": 0x38D8E0,
        "v60": {
            "fn_va": 0x105E88,
            "fn_size": 604,
            "rc4_off": 0x10607C,
            "rc5_off": 0x1060A8,
            "guards": [0x0, 0x106060, 0x106080, 0x1060B0],
        },
        "pal25": {
            "cave": 0x6E000,
            "cave_limit": 0x6EBA8,
            "memcpy_plt": 0x7B610,
            "norm_fps": 0x1054E4,
            "hook_param": 0xF3368,
            "hook_rate": 0x1057AC,
            "hook_hvcc": 0x2239E4,
            "hvcc_mode": "post_branch",
            "hvcc_hit_target": 0x223A58,
            "vpc_off": 0x178,
            "vq_off": 0x17C,
            "fps_off": 0x180,
            "hvcc_guards": [0x2239D0, 0x2239E8],
        },
    },
    "zve1_202": {
        "fw_dir": "zve1",
        "kit_dir": "zve1_202",
        "prefix": "zv",
        "camera": "ZV-E1, firmware 2.02",
        "version_txt": "32000_08.2025101101",
        "av_guard": 0x38F860,
        "v60": {
            "fn_va": 0xF1F98,
            "fn_size": 604,
            "rc4_off": 0xF218C,
            "rc5_off": 0xF21B8,
            "guards": [0x0, 0xF2170, 0xF2190, 0xF21C0],
        },
        "pal25": {
            "cave": 0x67600,
            "cave_limit": 0x678F8,
            "memcpy_plt": 0x735A0,
            "norm_fps": 0xF15F4,
            "hook_param": 0xE1BC0,
            "hook_rate": 0xF18BC,
            "hook_hvcc": 0x207AA4,
            "hvcc_mode": "cmp_entry",
            "vpc_off": 0x178,
            "vq_off": 0x17C,
            "fps_off": 0x180,
            "hvcc_guards": [0x207A94, 0x207AB0],
            "hvcc_guard2_len": 12,
        },
    },
}

AVCAM_RAM_BASE = 0xFFFFFFC001000000


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def hx(b: bytes) -> str:
    return ", ".join(f"0x{x:02x}" for x in b.ljust(16, b"\x00"))


def parse_pt_load0(elf: bytes) -> tuple[int, int]:
    e_phoff = struct.unpack_from("<Q", elf, 0x20)[0]
    p_type, _pf, p_off, p_va, _pa, p_filesz, p_memsz, _al = struct.unpack_from("<IIQQQQQQ", elf, e_phoff)
    if p_type != 1 or p_off != 0 or p_va != 0:
        raise ValueError("Unexpected PT_LOAD[0] layout")
    return p_filesz, p_memsz


def encode_branch(op: str, src: int, dst: int) -> bytes:
    delta = dst - src
    if delta % 4 != 0 or not (-(1 << 27) <= delta < (1 << 27)):
        raise ValueError(f"Branch out of range: {op} 0x{src:x} -> 0x{dst:x}")
    base = 0x94000000 if op == "bl" else 0x14000000
    return struct.pack("<I", base | ((delta >> 2) & 0x3FFFFFF))


def extract_text_section(obj_bytes: bytes) -> bytes:
    e_shoff = struct.unpack_from("<Q", obj_bytes, 0x28)[0]
    e_shentsize, e_shnum, e_shstrndx = struct.unpack_from("<HHH", obj_bytes, 0x3A)
    shdrs = [struct.unpack_from("<IIQQQQIIQQ", obj_bytes, e_shoff + i * e_shentsize) for i in range(e_shnum)]
    str_off = shdrs[e_shstrndx][4]
    for sh in shdrs:
        end = obj_bytes.find(b"\x00", str_off + sh[0])
        name = obj_bytes[str_off + sh[0] : end].decode("ascii", "replace")
        if name == ".text":
            return obj_bytes[sh[4] : sh[4] + sh[5]]
    raise RuntimeError("No .text section in assembled stub")


def check_elf64_aarch64_no_abs_relocs(elf: bytes, label: str) -> None:
    if elf[:4] != b"\x7fELF" or elf[4] != 2 or struct.unpack_from("<H", elf, 18)[0] != 183:
        raise ValueError(f"{label}: not ELF64 AArch64")
    if len(elf) > MAX_HELPER_BYTES:
        raise ValueError(f"{label}: size {len(elf)} > {MAX_HELPER_BYTES}")
    if b"clang version 18.1.6" not in elf:
        raise ValueError(f"{label}: missing clang version 18.1.6")

    e_shoff = struct.unpack_from("<Q", elf, 0x28)[0]
    e_shentsize, e_shnum, _ = struct.unpack_from("<HHH", elf, 0x3A)
    if e_shoff and e_shnum:
        shdrs = [struct.unpack_from("<IIQQQQIIQQ", elf, e_shoff + i * e_shentsize) for i in range(e_shnum)]
        for sh in shdrs:
            if sh[1] == 4:  # SHT_RELA
                entsz = sh[9] or 24
                for off in range(sh[4], sh[4] + sh[5], entsz):
                    _r_off, r_info, _r_add = struct.unpack_from("<QQq", elf, off)
                    rtype = r_info & 0xFFFFFFFF
                    if rtype != 1027:  # only R_AARCH64_RELATIVE allowed
                        raise ValueError(f"{label}: forbidden relocation type {rtype} (ABS/GOT relocs prohibited)")

    # Also inspect PT_DYNAMIC DT_RELA / DT_JMPREL directly in case sections are stripped
    e_phoff = struct.unpack_from("<Q", elf, 0x20)[0]
    e_phentsize, e_phnum = struct.unpack_from("<HH", elf, 0x36)
    phs = [struct.unpack_from("<IIQQQQQQ", elf, e_phoff + i * e_phentsize) for i in range(e_phnum)]
    loads = [p for p in phs if p[0] == 1]
    dyn = next((p for p in phs if p[0] == 2), None)
    if dyn:
        tags: dict[int, int] = {}
        for off in range(dyn[2], dyn[2] + dyn[5], 16):
            tag, val = struct.unpack_from("<qQ", elf, off)
            if tag == 0:
                break
            if tag == 1:
                raise ValueError(f"{label}: unexpected DT_NEEDED")
            tags[tag] = val

        def va2off(va: int) -> int:
            for p in loads:
                if p[3] <= va < p[3] + p[5]:
                    return p[2] + (va - p[3])
            raise ValueError(f"{label}: VA 0x{va:x} not in PT_LOAD")

        for ptr_tag, sz_tag in ((7, 8), (23, 2)):
            if ptr_tag in tags and sz_tag in tags:
                base = va2off(tags[ptr_tag])
                for off in range(base, base + tags[sz_tag], 24):
                    _w, info, _a = struct.unpack_from("<QQq", elf, off)
                    rtype = info & 0xFFFFFFFF
                    if rtype != 1027:
                        raise ValueError(f"{label}: forbidden dynamic relocation type {rtype}")


def collect_existing_ranges(body_id: str) -> tuple[list[tuple[int, int, str]], list[tuple[int, int, str]], list[tuple[int, int, str]], list[tuple[int, int, str]]]:
    """Collect (av_sites, av_guards, lm_sites, lm_guards) from committed studio src/<body_id>/ and FX3 U19/U20."""
    src_dir = STUDIO_ROOT / "src" / body_id
    av_sites: list[tuple[int, int, str]] = []
    av_guards: list[tuple[int, int, str]] = []
    lm_sites: list[tuple[int, int, str]] = []
    lm_guards: list[tuple[int, int, str]] = []

    def add_mp_text(txt: str, label: str) -> None:
        # Ignore appFw.so tables (they live in appFw address space, not libmpr.so)
        if 'MP_LIB "appFw.so"' in txt:
            return
        for m in re.finditer(r"static const struct (?:mp_site|ad_site) (\w+)\[\] = \{(.*?)\};", txt, re.S):
            arr, body = m.group(1), m.group(2)
            for a, ln, k in re.findall(r"\{\s*0x([0-9a-fA-F]+),\s*(\d+),\s*(\d+),", body):
                start, end = int(a, 16), int(a, 16) + int(ln)
                kind = int(k)
                if "av" in arr or "ad_" in arr:
                    (av_sites if kind == 1 else av_guards).append((start, end, label))
                elif "lm" in arr:
                    (lm_sites if kind == 1 else lm_guards).append((start, end, label))

    def add_mp_file(path: Path, tag_prefix: str = "") -> None:
        if not path.is_file():
            return
        add_mp_text(path.read_text(encoding="utf8"), f"{tag_prefix}{path.name}")

    for p in sorted(src_dir.glob("expected_*.h")):
        add_mp_file(p)
    if body_id == "fx3_702":
        u19_h = WORKSPACE_ROOT / "opengate-cores3" / "fx3_ultimate" / "unified" / "expected_mp_unified_fx3_702.h"
        add_mp_file(u19_h, tag_prefix="unified/")
    # Also check wip/hfr-fhd60-30p-20261128 headers (K5..K30, R16..R20, T19/T20) when present
    wip_ref = "wip/hfr-fhd60-30p-20261128"
    has_wip = subprocess.run(
        ["git", "-C", str(STUDIO_ROOT), "rev-parse", "--verify", "--quiet", wip_ref],
        capture_output=True,
    )
    if has_wip.returncode == 0:
        ls = subprocess.check_output(
            ["git", "-C", str(STUDIO_ROOT), "ls-tree", "--name-only", wip_ref, f"src/{body_id}/"]
        ).decode().splitlines()
        for rel in ls:
            if rel.endswith(".h") and Path(rel).name.startswith("expected_"):
                txt = subprocess.check_output(["git", "-C", str(STUDIO_ROOT), "show", f"{wip_ref}:{rel}"]).decode()
                add_mp_text(txt, f"wip:{Path(rel).name}")
    return av_sites, av_guards, lm_sites, lm_guards


def assert_no_overlap(
    body_id: str,
    pack_name: str,
    our_av: list[tuple[int, int, bytes, bytes]],
    our_lm: list[tuple[int, int, bytes, bytes]],
) -> None:
    av_sites, av_guards, lm_sites, lm_guards = collect_existing_ranges(body_id)
    for tag, ours, ex_sites, ex_guards in (
        ("av-cam.bin", our_av, av_sites, av_guards),
        ("libmpr.so", our_lm, lm_sites, lm_guards),
    ):
        for off, kind, old_b, _ in ours:
            s0, s1 = off, off + len(old_b)
            if kind == 1:
                for b0, b1, name in ex_sites + ex_guards:
                    if s0 < b1 and b0 < s1:
                        raise AssertionError(
                            f"{body_id} {pack_name} {tag} site 0x{s0:x}..0x{s1:x} overlaps {name} 0x{b0:x}..0x{b1:x}"
                        )
            else:
                for b0, b1, name in ex_sites:
                    if s0 < b1 and b0 < s1:
                        raise AssertionError(
                            f"{body_id} {pack_name} {tag} guard 0x{s0:x}..0x{s1:x} overlaps {name} site 0x{b0:x}..0x{b1:x}"
                        )


def load_fw_bins(body_id: str) -> tuple[bytes, bytes]:
    cfg = BODIES[body_id]
    fw_root = WORKSPACE_ROOT / "firmwares" / cfg["fw_dir"]
    manifest = json.loads((fw_root / "MANIFEST.json").read_text(encoding="utf8"))
    if not manifest["matched_known_build"].startswith(body_id):
        raise ValueError(f"Unexpected firmware manifest build: {manifest['matched_known_build']}")
    av = (fw_root / "ghidra_targets" / "av-cam.bin").read_bytes()
    lm = (fw_root / "ghidra_targets" / "libmpr.so").read_bytes()
    if sha256_bytes(av) != manifest["extracted_sha256"]["av-cam.bin"]:
        raise ValueError(f"{body_id} av-cam.bin SHA-256 mismatch")
    if sha256_bytes(lm) != manifest["extracted_sha256"]["libmpr.so"]:
        raise ValueError(f"{body_id} libmpr.so SHA-256 mismatch")
    return av, lm


def build_v60(body_id: str, av: bytes, lm: bytes) -> tuple[dict[str, Any], list[tuple[int, int, bytes, bytes]], list[tuple[int, int, bytes, bytes]]]:
    cfg = BODIES[body_id]
    v = cfg["v60"]
    pt_filesz, pt_memsz = parse_pt_load0(lm)
    mov_400 = bytes.fromhex("00328052")  # mov w0, #0x190
    specs = [
        (
            "M19-rc4-v90-to-v60",
            v["rc4_off"],
            bytes.fromhex("004b8052"),  # mov w0, #0x258
            mov_400,
            "mov w0, #0x258",
            "mov w0, #0x190",
            "RateCheck::GetMediaTransferRateInh rateClass=4 (XAVC S-I Normal 4K/HD): 600 Mbps -> 400 Mbps (V60)",
        ),
        (
            "M19-rc5-cfx-to-v60",
            v["rc5_off"],
            bytes.fromhex("c0a88052"),  # mov w0, #0x546
            mov_400,
            "mov w0, #0x546",
            "mov w0, #0x190",
            "RateCheck::GetMediaTransferRateInh rateClass=5 (XAVC S-I + Proxy / SnQ): 1350 Mbps -> 400 Mbps (V60)",
        ),
    ]

    patches: list[dict[str, Any]] = []
    lm_entries: list[tuple[int, int, bytes, bytes]] = []
    for pid, off, old_b, new_b, old_asm, new_asm, note in specs:
        assert off + 4 <= pt_filesz
        assert lm[off : off + 4] == old_b, f"{body_id} stock mismatch at 0x{off:x}: {lm[off:off+4].hex()}"
        patches.append({
            "id": pid,
            "binary": "libmpr.so",
            "kind": "rate-threshold",
            "file_off": f"0x{off:x}",
            "va": f"0x{off:x}",
            "length": 4,
            "old": old_b.hex(),
            "new": new_b.hex(),
            "code": True,
            "old_asm": old_asm,
            "new_asm": new_asm,
            "note": note,
        })
        lm_entries.append((off, 1, old_b, new_b))

    guards: list[dict[str, Any]] = []
    for goff in v["guards"]:
        assert goff % 16 == 0 and goff + 16 <= pt_filesz
        gb = lm[goff : goff + 16]
        guards.append({
            "binary": "libmpr.so",
            "file_off": f"0x{goff:x}",
            "va": f"0x{goff:x}",
            "length": 16,
            "bytes": gb.hex(),
        })
        lm_entries.append((goff, 0, gb, b""))

    av_goff = cfg["av_guard"]
    assert av_goff % 16 == 0
    av_gb = av[av_goff : av_goff + 16]
    guards.append({
        "binary": "av-cam.bin",
        "file_off": f"0x{av_goff:x}",
        "va": f"0x{AVCAM_RAM_BASE + av_goff:x}",
        "length": 16,
        "bytes": av_gb.hex(),
    })
    av_entries = [(av_goff, 0, av_gb, b"")]
    lm_entries.sort(key=lambda e: (e[0], e[1]))

    assert_no_overlap(body_id, "v60_cardspeed", av_entries, lm_entries)
    design_name = f"v60_cardspeed_{cfg['prefix']}_{body_id.split('_')[1]}"
    design = {
        "schema_version": 1,
        "design": design_name,
        "build": body_id,
        "version_txt": cfg["version_txt"],
        "camera": cfg["camera"],
        "title": "V60 SD Card Unlock for XAVC S-I All-Intra (RateCheck::GetMediaTransferRateInh 600/1350 -> 400 Mbps)",
        "status": "offline-verified volatile RAM patch design (never flashed; zero camera contact)",
        "persistent_writes": False,
        "target_mode": "volatile RAM only (/proc/self/mem libmpr.so PT_LOAD[0]; battery pull restores stock)",
        "function": {
            "symbol": "_ZN9RateCheck23GetMediaTransferRateInhEcN3mpr13movieRecParamERbRNS0_6InhBitE",
            "va": f"0x{v['fn_va']:x}",
            "size": v["fn_size"],
        },
        "elf_segment_check": {
            "pt_load0_file_offset": "0x0",
            "pt_load0_vaddr": "0x0",
            "pt_load0_filesz": f"0x{pt_filesz:x}",
            "pt_load0_memsz": f"0x{pt_memsz:x}",
            "all_libmpr_patches_and_guards_in_pt_load0": True,
        },
        "artifact_sha256": {
            "av-cam.bin": sha256_bytes(av),
            "libmpr.so": sha256_bytes(lm),
        },
        "patches": patches,
        "guards": guards,
    }
    return design, av_entries, lm_entries


def assemble_pal25_stubs(py_exe: str, body_id: str) -> tuple[bytes, dict[str, int]]:
    p = BODIES[body_id]["pal25"]
    stubs: dict[str, list[Any]] = {
        "param": [
            "stp x29, x30, [sp, #-16]!",
            "mov x29, sp",
            ("bl", p["memcpy_plt"]),
            f"ldr w9, [x23, #0x{p['vpc_off']:x}]",
            "cbnz w9, 1f",
            f"ldr w9, [x23, #0x{p['vq_off']:x}]",
            "cmp w9, #12",
            "b.ne 1f",
            f"ldr w9, [x23, #0x{p['fps_off']:x}]",
            "cmp w9, #2",
            "b.ne 1f",
            "mov w9, #5",
            f"str w9, [x23, #0x{p['vpc_off']:x}]",
            "1: ldp x29, x30, [sp], #16",
            "ret",
        ],
        "rate": [
            "stp x29, x30, [sp, #-16]!",
            "mov x29, sp",
            ("bl", p["norm_fps"]),
            "cmp w0, #2",
            "b.ne 1f",
            "mov w0, #3",
            "1: ldp x29, x30, [sp], #16",
            "ret",
        ],
    }
    if p["hvcc_mode"] == "cmp_entry":
        stubs["hvcc"] = [
            "cmp w0, #0x870",
            "b.eq 1f",
            "cmp w0, #0xa00",
            ("1: b", p["hook_hvcc"] + 4),
        ]
    else:
        # Hooked at `mov w2, #0x10e0` right after V19's `b.eq/b.hs` at hook_hvcc-4
        stubs["hvcc"] = [
            "cmp w0, #0xa00",
            "b.ne 1f",
            ("b", p["hvcc_hit_target"]),
            "1: mov w2, #0x10e0",
            ("b", p["hook_hvcc"] + 4),
        ]

    code = bytearray()
    entry: dict[str, int] = {}
    with tempfile.TemporaryDirectory() as tmp:
        tdir = Path(tmp)
        for name, lines in stubs.items():
            entry[name] = p["cave"] + len(code)
            src: list[str] = [".text"]
            fixes: list[tuple[int, str, int]] = []
            for idx, ln in enumerate(lines):
                if isinstance(ln, tuple):
                    op = ln[0].split()[-1]
                    prefix = "1: " if ln[0].startswith("1:") else ""
                    src.append(f"{prefix}nop")
                    fixes.append((idx, op, ln[1]))
                else:
                    src.append(ln)
            s_path = tdir / f"stub_{name}.s"
            o_path = tdir / f"stub_{name}.o"
            s_path.write_text("\n".join(src) + "\n", encoding="ascii")
            subprocess.run(
                [py_exe, "-m", "ziglang", "cc", "-target", "aarch64-linux-gnu", "-c", str(s_path), "-o", str(o_path)],
                check=True,
            )
            txt = bytearray(extract_text_section(o_path.read_bytes())[: 4 * len(lines)])
            for idx, op, dst in fixes:
                assert struct.unpack_from("<I", txt, 4 * idx)[0] == NOP
                txt[4 * idx : 4 * idx + 4] = encode_branch(op, entry[name] + 4 * idx, dst)
            code += txt
    assert p["cave"] + len(code) <= p["cave_limit"]
    return bytes(code), entry


def build_pal25(
    py_exe: str, body_id: str, av: bytes, lm: bytes
) -> tuple[dict[str, Any], list[tuple[int, int, bytes, bytes]], list[tuple[int, int, bytes, bytes]]]:
    cfg = BODIES[body_id]
    p = cfg["pal25"]
    pt_filesz, pt_memsz = parse_pt_load0(lm)
    code, entry = assemble_pal25_stubs(py_exe, body_id)
    assert p["cave"] + len(code) <= pt_filesz

    sites: list[tuple[str, int, bytes, bytes, str]] = []
    for k in range(0, len(code), 16):
        chunk = code[k : k + 16]
        off = p["cave"] + k
        sites.append(("cave", off, lm[off : off + len(chunk)], chunk, f".rela.dyn cave +{k:#x}"))

    hook_specs = [
        (
            "hook-param",
            p["hook_param"],
            encode_branch("bl", p["hook_param"], p["memcpy_plt"]),
            encode_branch("bl", p["hook_param"], entry["param"]),
            "SetMovieRecParam bl memcpy -> param stub (VPC 0 + 100M + 25p -> VPC 5 HEVC 4:2:0 10-bit)",
        ),
        (
            "hook-rate",
            p["hook_rate"],
            encode_branch("bl", p["hook_rate"], p["norm_fps"]),
            encode_branch("bl", p["hook_rate"], entry["rate"]),
            "RateCheck Normal_HEVC_Long_4K bl norm_fps -> rate stub (class 2 -> 3)",
        ),
        (
            "hook-hvcc",
            p["hook_hvcc"],
            bytes.fromhex("1fc02171") if p["hvcc_mode"] == "cmp_entry" else bytes.fromhex("021c8252"),
            encode_branch("b", p["hook_hvcc"], entry["hvcc"]),
            "hvcC level calculator -> hvcc stub (accept height 2560 alongside 2160)",
        ),
    ]
    for kind, off, old_b, new_b, note in hook_specs:
        assert lm[off : off + 4] == old_b, f"{body_id} {kind} stock mismatch at 0x{off:x}: {lm[off:off+4].hex()}"
        sites.append((kind, off, old_b, new_b, note))

    # Guards (every guard <= 16 bytes, zero overlap with any write site or V19/U19/B19/I19/C19)
    cave_end_aligned = (p["cave"] + len(code) + 15) & ~15
    guard_specs: list[tuple[int, int]] = [
        (0x0, 16),
        (p["cave"] - 16, 16),
        (cave_end_aligned, 16),
        (p["memcpy_plt"], 16),
        (p["norm_fps"], 16),
        (p["hook_param"] - 16, 16),
        (p["hook_param"] + 4, 16),
        (p["hook_rate"] - 16, 16),
        (p["hook_rate"] + 4, 16),
        (p["hvcc_guards"][0], 16),
        (p["hvcc_guards"][1], p.get("hvcc_guard2_len", 8 if p["hvcc_mode"] == "post_branch" else 16)),
    ]
    guards_lm: list[tuple[int, int, bytes, bytes]] = []
    guards_json: list[dict[str, Any]] = []
    for goff, gln in guard_specs:
        assert gln <= 16 and goff + gln <= pt_filesz
        gb = lm[goff : goff + gln]
        guards_lm.append((goff, 0, gb, b""))
        guards_json.append({
            "binary": "libmpr.so",
            "file_off": f"0x{goff:x}",
            "va": f"0x{goff:x}",
            "length": gln,
            "bytes": gb.hex(),
        })

    av_goff = cfg["av_guard"]
    assert av_goff % 16 == 0
    av_gb = av[av_goff : av_goff + 16]
    av_entries = [(av_goff, 0, av_gb, b"")]
    guards_json.append({
        "binary": "av-cam.bin",
        "file_off": f"0x{av_goff:x}",
        "va": f"0x{AVCAM_RAM_BASE + av_goff:x}",
        "length": 16,
        "bytes": av_gb.hex(),
    })

    # MP_LM_ORDERED: guards first, then cave chunks, then hooks last (putback reverses)
    lm_entries: list[tuple[int, int, bytes, bytes]] = sorted(guards_lm, key=lambda e: e[0]) + [
        (off, 1, old_b, new_b) for _kind, off, old_b, new_b, _note in sites
    ]
    # Verify internal disjointness
    ordered = sorted(lm_entries, key=lambda e: (e[0], e[1]))
    for a, b in zip(ordered, ordered[1:]):
        assert a[0] + len(a[2]) <= b[0], f"{body_id} pal25 internal overlap at 0x{a[0]:x}"

    assert_no_overlap(body_id, "pal25_hevc", av_entries, lm_entries)
    design_name = f"pal25_hevc_{cfg['prefix']}_{body_id.split('_')[1]}"
    design = {
        "schema_version": 1,
        "design": design_name,
        "build": body_id,
        "version_txt": cfg["version_txt"],
        "camera": cfg["camera"],
        "title": "PAL 25p HEVC 10-bit (XAVC S 4K 25p 100M 4:2:0 8-bit -> HEVC 4:2:0 10-bit)",
        "status": "offline-verified volatile RAM patch design (never flashed; zero camera contact)",
        "persistent_writes": False,
        "target_mode": "volatile RAM only (/proc/self/mem libmpr.so PT_LOAD[0]; battery pull restores stock)",
        "ordered_apply": True,
        "cave_range": [f"0x{p['cave']:x}", f"0x{p['cave'] + len(code):x}"],
        "entry": {k: f"0x{v:x}" for k, v in entry.items()},
        "struct_offsets": {
            "vpc": f"0x{p['vpc_off']:x}",
            "vquality": f"0x{p['vq_off']:x}",
            "fps": f"0x{p['fps_off']:x}",
        },
        "elf_segment_check": {
            "pt_load0_file_offset": "0x0",
            "pt_load0_vaddr": "0x0",
            "pt_load0_filesz": f"0x{pt_filesz:x}",
            "pt_load0_memsz": f"0x{pt_memsz:x}",
            "all_libmpr_patches_and_guards_in_pt_load0": True,
        },
        "artifact_sha256": {
            "av-cam.bin": sha256_bytes(av),
            "libmpr.so": sha256_bytes(lm),
        },
        "patches": [
            {
                "id": f"Y19-{kind}-{off:x}",
                "binary": "libmpr.so",
                "kind": kind,
                "file_off": f"0x{off:x}",
                "va": f"0x{off:x}",
                "length": len(old_b),
                "old": old_b.hex(),
                "new": new_b.hex(),
                "code": True,
                "note": note,
            }
            for kind, off, old_b, new_b, note in sites
        ],
        "guards": guards_json,
    }
    return design, av_entries, lm_entries


def emit_mp_header(
    out_path: Path,
    design_name: str,
    comment: str,
    av_entries: list[tuple[int, int, bytes, bytes]],
    lm_entries: list[tuple[int, int, bytes, bytes]],
    av: bytes,
    lm: bytes,
    ordered_lm: bool,
) -> None:
    av_sorted = sorted(av_entries, key=lambda e: (e[0], e[1]))
    first = av_sorted[0][0] & ~0xFFF
    last = max(a + len(o) for a, _, o, _ in av_sorted)
    span = ((last - first) + 0xFFF) & ~0xFFF
    mp_max = max(96, ((max(len(av_sorted), len(lm_entries)) + 31) & ~31))

    lines = [
        "/* Generated by packs_codec_media/gen_packs_codec_media.py. Do not edit. */",
        f"/* {comment} */",
        f"/* av-cam.bin {sha256_bytes(av)[:16]}..., libmpr.so {sha256_bytes(lm)[:16]}... */",
        f'#define MP_DESIGN "{design_name}"',
    ]
    if ordered_lm:
        lines.append("#define MP_LM_ORDERED 1")
    lines.extend([
        f"#define MP_AV_FIRST 0x{first:x}UL",
        f"#define MP_AV_BYTES 0x{span:x}UL",
    ])
    if mp_max > 96:
        lines.append(f"#define MP_MAX {mp_max}")
    lines.append("struct mp_site { u32 off; u8 len; u8 kind; u8 stock[16]; u8 changed[16]; };")
    for var, entries in (("mp_av", av_sorted), ("mp_lm", lm_entries)):
        lines.append(f"static const struct mp_site {var}[] = {{")
        for a, kind, o, n in entries:
            assert len(o) <= 16
            lines.append(f"    {{ 0x{a:x}, {len(o)}, {kind}, {{ {hx(o)} }}, {{ {hx(n)} }} }},")
        lines.append("};")
    out_path.write_text("\n".join(lines) + "\n", encoding="utf8", newline="\n")


def compile_helper(py_exe: str, header_name: str, level: int, out_so: Path) -> tuple[str, int]:
    cmd = [
        py_exe, "-m", "ziglang", "cc",
        *ZIG_CC_FLAGS,
        "-I", str(HERE),
        f"-DLEVEL={level}",
        f'-DMP_H="{header_name}"',
        "-DAVCAM_PHYS=0x401000000UL",
        str(READCHECK_C),
        "-o", str(out_so),
    ]
    subprocess.run(cmd, check=True)
    raw = out_so.read_bytes()
    check_elf64_aarch64_no_abs_relocs(raw, out_so.name)
    return sha256_bytes(raw), len(raw)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--python", default=sys.executable, help="Python executable with ziglang module")
    ap.add_argument("--build-only", action="store_true", help="Compile .so helpers from committed headers only")
    args = ap.parse_args()

    py_exe = args.python
    DESIGNS_DIR.mkdir(parents=True, exist_ok=True)

    if not args.build_only:
        for body_id, cfg in BODIES.items():
            av, lm = load_fw_bins(body_id)

            v_design, v_av, v_lm = build_v60(body_id, av, lm)
            v_name = v_design["design"]
            (DESIGNS_DIR / f"{v_name}.json").write_text(json.dumps(v_design, indent=2) + "\n", encoding="utf8")
            emit_mp_header(
                HERE / f"expected_mp_{v_name}.h",
                v_name,
                f"V60 SD card unlock for XAVC S-I All-Intra ({body_id}, 2 libmpr.so PT_LOAD[0] sites).",
                v_av, v_lm, av, lm, ordered_lm=False,
            )

            e_design, e_av, e_lm = build_pal25(py_exe, body_id, av, lm)
            e_name = e_design["design"]
            (DESIGNS_DIR / f"{e_name}.json").write_text(json.dumps(e_design, indent=2) + "\n", encoding="utf8")
            emit_mp_header(
                HERE / f"expected_mp_{e_name}.h",
                e_name,
                f"PAL 25p HEVC 10-bit ({body_id}, cave + 3 hooks in libmpr.so PT_LOAD[0]).",
                e_av, e_lm, av, lm, ordered_lm=True,
            )

    v60_manifest: dict[str, Any] = {
        "schema_version": 1,
        "pack_id": "v60_cardspeed",
        "label": "V60 SD Card Unlock for XAVC S-I All-Intra",
        "toolchain": "ziglang 0.13.0 (clang 18.1.6)",
        "persistent_writes": False,
        "bodies": {},
    }
    pal25_manifest: dict[str, Any] = {
        "schema_version": 1,
        "pack_id": "pal25_hevc",
        "label": "PAL 25p HEVC 10-bit (XAVC S 4K 25p 100M -> HEVC 4:2:0 10-bit)",
        "toolchain": "ziglang 0.13.0 (clang 18.1.6)",
        "persistent_writes": False,
        "bodies": {},
    }

    for body_id, cfg in BODIES.items():
        p = cfg["prefix"]
        tag = body_id.split("_")[1]

        m_steps: dict[str, Any] = {}
        for lvl, step in ((19, "M19"), (20, "M20")):
            fname = f"libJit_{p}_{step}.so"
            sha, sz = compile_helper(py_exe, f"expected_mp_v60_cardspeed_{p}_{tag}.h", lvl, HERE / fname)
            m_steps[step] = {
                "file": fname,
                "sha256": sha,
                "size": sz,
                "level": lvl,
                "summary": f"{'Apply' if lvl == 19 else 'Put back'} V60 card-speed unlock v60_cardspeed_{p}_{tag} (600/1350 -> 400 Mbps)",
            }
        v60_manifest["bodies"][body_id] = {
            "apply_steps": ["M19"],
            "putback_steps": ["M20"],
            "design": f"v60_cardspeed_{p}_{tag}",
            "steps": m_steps,
        }

        e_steps: dict[str, Any] = {}
        for lvl, step in ((19, "Y19"), (20, "Y20")):
            fname = f"libJit_{p}_{step}.so"
            sha, sz = compile_helper(py_exe, f"expected_mp_pal25_hevc_{p}_{tag}.h", lvl, HERE / fname)
            e_steps[step] = {
                "file": fname,
                "sha256": sha,
                "size": sz,
                "level": lvl,
                "summary": f"{'Apply' if lvl == 19 else 'Put back'} PAL 25p HEVC 10-bit pal25_hevc_{p}_{tag}",
            }
        pal25_manifest["bodies"][body_id] = {
            "apply_steps": ["Y19"],
            "putback_steps": ["Y20"],
            "design": f"pal25_hevc_{p}_{tag}",
            "steps": e_steps,
        }

    (HERE / "manifest_v60.json").write_text(json.dumps(v60_manifest, indent=2) + "\n", encoding="utf8")
    (HERE / "manifest_pal25_hevc.json").write_text(json.dumps(pal25_manifest, indent=2) + "\n", encoding="utf8")

    for label, man in (("v60_cardspeed", v60_manifest), ("pal25_hevc", pal25_manifest)):
        print(f"=== {label} ===")
        for body_id, bmeta in man["bodies"].items():
            for step, smeta in bmeta["steps"].items():
                print(f"  {body_id} {step}: {smeta['file']} ({smeta['size']} B) {smeta['sha256']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
