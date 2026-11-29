#!/usr/bin/env python3
"""Generate clean-room C headers, reproducible AArch64 .so helpers, and manifest
for pal25_hevc_422 (J19 apply / J20 putback across fx3_702, a7s3_501, zve1_202).

Strictly 100% offline, volatile RAM only (COW mprotect + dc cvau/ic ivau, <=16 B guards).
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import struct
import subprocess
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
STUDIO_ROOT = HERE.parents[1]
WORKSPACE_ROOT = STUDIO_ROOT.parent
COMMON_DIR = STUDIO_ROOT / "src" / "common"
if str(COMMON_DIR) not in sys.path:
    sys.path.insert(0, str(COMMON_DIR))

import reloc_guard  # noqa: E402

MAX_HELPER_BYTES = 65520
HELPER_SRC = HERE / "pal25_hevc_422.c"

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

MOV_W0_2 = bytes.fromhex("40008052")  # 0x52800040: mov w0, #2 (AVC / VPC=2)
MOV_W0_7 = bytes.fromhex("e0008052")  # 0x528000e0: mov w0, #7 (HEVC 4:2:2 10-bit / VPC=7)

BODIES: dict[str, dict[str, Any]] = {
    "fx3_702": {
        "fw_dir": "fx3",
        "prefix": "fx3",
        "tag": "fx3_702",
        "camera": "ILME-FX3 (FX3), firmware 7.02",
        "version_txt": "39180_21.2025122503",
        "conv_va": 0x2E69EB0,
        "conv_fn": (0x2E68048, 0x2E69ED8),
        "mpr_va": 0x2E6EDB0,
        "mpr_fn": (0x2E6E5B8, 0x2E6F830),
    },
    "a7s3_501": {
        "fw_dir": "a7siii",
        "prefix": "s3",
        "tag": "s3_501",
        "camera": "ILCE-7SM3 (a7S III), firmware 5.01",
        "version_txt": "39183_16.2026041504",
        "conv_va": 0x357FFA0,
        "conv_fn": (0x357E848, 0x357FFC8),
        "mpr_va": 0x35846C0,
        "mpr_fn": (0x3584228, 0x3584D58),
    },
    "zve1_202": {
        "fw_dir": "zve1",
        "prefix": "zv",
        "tag": "zv_202",
        "camera": "ZV-E1, firmware 2.02",
        "version_txt": "39184_07.2025122502",
        "conv_va": 0x3443984,
        "conv_fn": (0x3441364, 0x34439AC),
        "mpr_va": 0x344814C,
        "mpr_fn": (0x3447950, 0x344896C),
    },
}


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def hx(b: bytes) -> str:
    return ", ".join(f"0x{x:02x}" for x in b)


def parse_pt_load0(elf_bytes: bytes) -> tuple[int, int]:
    if elf_bytes[:4] != b"\x7fELF" or elf_bytes[4] != 2:
        raise ValueError("Expected ELF64 little-endian binary")
    phoff = struct.unpack_from("<Q", elf_bytes, 32)[0]
    phentsz, phnum = struct.unpack_from("<HH", elf_bytes, 54)
    for i in range(phnum):
        off = phoff + i * phentsz
        ptype, _pflags, p_off, p_vaddr, _p_paddr, p_filesz, p_memsz, _align = struct.unpack_from(
            "<IIQQQQQQ", elf_bytes, off
        )
        if ptype == 1:
            if p_off != 0 or p_vaddr != 0:
                raise ValueError(f"Unexpected PT_LOAD[0] base: off=0x{p_off:x} va=0x{p_vaddr:x}")
            return p_filesz, p_memsz
    raise ValueError("PT_LOAD[0] missing")


def collect_appfw_existing_ranges(body_id: str) -> list[tuple[int, int, str]]:
    """Collect existing app-binary patch/guard ranges from C19, Z*, A*, E* for overlap audit."""
    out: list[tuple[int, int, str]] = []
    src_dir = STUDIO_ROOT / "src" / body_id
    for p in sorted(src_dir.glob("expected_*.h")):
        txt = p.read_text(encoding="utf8")
        # ap_site / lcd_site / mpr-vs-app headers: extract struct arrays targeting main app binary
        for m in re.finditer(r"static const struct (\w+) (\w+)\[\] = \{(.*?)\};", txt, re.S):
            sname, arr, body = m.group(1), m.group(2), m.group(3)
            is_app = (
                "ap_" in arr
                or "ap_" in sname
                or "lcd" in p.name
                or "shutter" in p.name
                or "cineei" in p.name
            )
            if not is_app:
                continue
            for a, ln in re.findall(r"\{\s*0x([0-9a-fA-F]+),\s*(\d+)", body):
                start = int(a, 16)
                out.append((start, start + int(ln), f"{p.name}:{arr}"))
    # Also scan wildcard_offsets.h for matching body define blocks
    wc_h = STUDIO_ROOT / "src" / "wildcard_ram" / "wildcard_offsets.h"
    if wc_h.is_file():
        wc_txt = wc_h.read_text(encoding="utf8")
        for hx_s in re.findall(r"0x([0-9a-fA-F]{5,8})", wc_txt):
            val = int(hx_s, 16)
            out.append((val, val + 4, "wildcard_offsets.h"))
    return out


def aligned_guard_offsets(site_off: int) -> tuple[int, int]:
    pre = (site_off - 16) & ~15
    if pre + 16 > site_off:
        pre -= 16
    post = (site_off + 4 + 15) & ~15
    assert pre + 16 <= site_off and site_off + 4 <= post
    return pre, post


def build_body_entries(body_id: str) -> tuple[str, list[tuple[int, int, bytes, bytes]], str]:
    cfg = BODIES[body_id]
    fw_root = WORKSPACE_ROOT / "firmwares" / cfg["fw_dir"]
    manifest = json.loads((fw_root / "MANIFEST.json").read_text(encoding="utf8"))
    if not manifest["matched_known_build"].startswith(body_id):
        raise ValueError(f"Unexpected firmware manifest: {manifest['matched_known_build']}")
    fw_path = fw_root / "ghidra_targets" / "appFw.so"
    fw = fw_path.read_bytes()
    fw_sha = sha256_bytes(fw)
    if fw_sha != manifest["extracted_sha256"]["appFw.so"]:
        raise ValueError(f"{body_id} appFw.so SHA-256 mismatch")

    pt_filesz, _ = parse_pt_load0(fw)
    conv_va = cfg["conv_va"]
    mpr_va = cfg["mpr_va"]
    entries: list[tuple[int, int, bytes, bytes]] = [(0, 0, fw[0:16], b"")]

    for label, s_off in (("convert2MovieMainParams", conv_va), ("mpr_SetMovieRecParam", mpr_va)):
        assert s_off + 4 <= pt_filesz
        got = fw[s_off : s_off + 4]
        assert got == MOV_W0_2, f"{body_id} {label} @ 0x{s_off:x}: expected {MOV_W0_2.hex()}, got {got.hex()}"
        pre, post = aligned_guard_offsets(s_off)
        assert post + 16 <= pt_filesz
        entries.append((pre, 0, fw[pre : pre + 16], b""))
        entries.append((s_off, 1, MOV_W0_2, MOV_W0_7))
        entries.append((post, 0, fw[post : post + 16], b""))

    entries.sort(key=lambda e: (e[0], e[1]))
    for a, b in zip(entries, entries[1:]):
        assert a[0] + len(a[2]) <= b[0], f"{body_id} internal overlap at 0x{a[0]:x}"

    existing = collect_appfw_existing_ranges(body_id)
    for off, kind, o, _ in entries:
        s0, s1 = off, off + len(o)
        if kind == 1:
            for e0, e1, tag in existing:
                assert not (s0 < e1 and e0 < s1), (
                    f"{body_id} J19 site 0x{s0:x}..0x{s1:x} overlaps {tag} 0x{e0:x}..0x{e1:x}"
                )

    design_name = f"pal25_hevc_422_{cfg['tag']}"
    return design_name, entries, fw_sha


def emit_header(out_path: Path, design_name: str, body_id: str, entries: list[tuple[int, int, bytes, bytes]], fw_sha: str) -> None:
    lines = [
        "/* Generated by packs_codec_media/gen_pal25_hevc_422.py. Do not edit. */",
        f"/* PAL 25p HEVC 4:2:2 10-bit (XAVC S 4K 4:2:2 VPC 2->7) for {body_id}; sha256 {fw_sha[:16]}... */",
        f'#define MP_DESIGN "{design_name}"',
        "#define MP_MAX 32",
        "struct mp_site { u32 off; u8 len; u8 kind; u8 stock[16]; u8 changed[16]; };",
        "static const struct mp_site mp_fw[] = {",
    ]
    for off, kind, o, n in entries:
        assert len(o) <= 16
        lines.append(f"    {{ 0x{off:x}, {len(o)}, {kind}, {{ {hx(o)} }}, {{ {hx(n)} }} }},")
    lines.append("};")
    out_path.write_text("\n".join(lines) + "\n", encoding="utf8", newline="\n")


def compile_helper(py_exe: str, header_name: str, level: int, out_so: Path) -> tuple[str, int]:
    cmd = [
        py_exe, "-m", "ziglang", "cc",
        *ZIG_CC_FLAGS,
        "-I", str(HERE),
        f"-DLEVEL={level}",
        f'-DMP_H="{header_name}"',
        str(HELPER_SRC),
        "-o", str(out_so),
    ]
    subprocess.run(cmd, check=True)
    raw = out_so.read_bytes()
    reloc_guard.assert_no_abs_relocs(out_so, max_bytes=MAX_HELPER_BYTES)
    return sha256_bytes(raw), len(raw)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--python", default=sys.executable, help="Python executable with ziglang")
    ap.add_argument("--build-only", action="store_true", help="Compile from committed headers only")
    args = ap.parse_args()

    if not args.build_only:
        for body_id, cfg in BODIES.items():
            design_name, entries, fw_sha = build_body_entries(body_id)
            emit_header(
                HERE / f"expected_fw_{design_name}.h",
                design_name,
                body_id,
                entries,
                fw_sha,
            )

    manifest: dict[str, Any] = {
        "schema_version": 1,
        "pack_id": "pal25_hevc_422",
        "label": "PAL 25p HEVC 4:2:2 10-bit (XAVC S 4K 4:2:2 VPC 2 -> 7)",
        "toolchain": "ziglang 0.13.0 (clang 18.1.6)",
        "persistent_writes": False,
        "bodies": {},
    }

    for body_id, cfg in BODIES.items():
        p = cfg["prefix"]
        tag = cfg["tag"]
        hname = f"expected_fw_pal25_hevc_422_{tag}.h"
        steps: dict[str, Any] = {}
        for lvl, step in ((19, "J19"), (20, "J20")):
            fname = f"libJit_{p}_{step}.so"
            sha, sz = compile_helper(args.python, hname, lvl, HERE / fname)
            steps[step] = {
                "file": fname,
                "sha256": sha,
                "size": sz,
                "level": lvl,
                "summary": (
                    f"{'Apply' if lvl == 19 else 'Put back'} PAL 25p HEVC 4:2:2 10-bit "
                    f"pal25_hevc_422_{tag} (VPC 2 -> 7 via COW mprotect)"
                ),
            }
        manifest["bodies"][body_id] = {
            "apply_steps": ["J19"],
            "putback_steps": ["J20"],
            "design": f"pal25_hevc_422_{tag}",
            "steps": steps,
        }

    (HERE / "manifest_pal25_422.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf8")
    print("=== pal25_hevc_422 ===")
    for body_id, bmeta in manifest["bodies"].items():
        for step, smeta in bmeta["steps"].items():
            print(f"  {body_id} {step}: {smeta['file']} ({smeta['size']} B) {smeta['sha256']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
