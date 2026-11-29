#!/usr/bin/env python3
"""
Compile and validate ZV-E1 experimental wildcard/pro-feature zero-flash RAM helpers.

Steps per target:
  1. Compile C -> temporary .o (-target aarch64-linux-gnu -O1 -fPIC -fno-plt -fno-jump-tables).
  2. Run pre-link relocation & safety checker on .o (zero ABS64/32/16, zero MOVW_UABS/SABS).
  3. Link .o -> libJit_zv_*.so (-shared -nostdlib -fvisibility=hidden -Wl,-init,wc_init ...).
  4. Remove temporary .o (never leave object files inside clean-room tree).
  5. Run post-link reloc_guard + wildcard_reloc_check on .so (< 65,520 B, zero pwrite64, clang 18.1.6).
  6. Emit reproducible manifest_wildcard.json.
"""
from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from src.wildcard_ram.wildcard_reloc_check import (  # noqa: E402
    inspect_prelink_or_shared,
    verify_source_guards,
)

TARGETS: tuple[dict[str, object], ...] = (
    {
        "name": "libJit_zv_Zprobe.so",
        "body": "zve1_202",
        "fw_version": "32000_08.2025101101",
        "src": "zv_wildcard_probe_ro.c",
        "role": "read_only_live_probe",
        "step": "Zprobe",
    },
    {
        "name": "libJit_zv_Z19.so",
        "body": "zve1_202",
        "fw_version": "32000_08.2025101101",
        "src": "zv_ftp_ram.c",
        "role": "experimental_zv_ftp_pid_ram",
        "step": "Z19",
    },
    {
        "name": "libJit_zv_Z20.so",
        "body": "zve1_202",
        "fw_version": "32000_08.2025101101",
        "src": "zv_wildcard_stage12.c",
        "role": "experimental_zv_stage1_stage2_menu_got",
        "step": "Z20",
    },
    {
        "name": "libJit_fx3_Zprobe.so",
        "body": "fx3_702",
        "fw_version": "39180_21.2025122503",
        "src": "wc_probe_ro.c",
        "cflags": ["-DWC_BODY_FX3"],
        "role": "read_only_live_probe_fx3",
        "step": "Zprobe",
    },
    {
        "name": "libJit_fx3_Z20.so",
        "body": "fx3_702",
        "fw_version": "39180_21.2025122503",
        "src": "wc_stage12.c",
        "cflags": ["-DWC_BODY_FX3"],
        "role": "experimental_fx3_stage1_stage2_menu_got",
        "step": "Z20",
    },
    {
        "name": "libJit_s3_Zprobe.so",
        "body": "a7s3_501",
        "fw_version": "39183_16.2026041504",
        "src": "wc_probe_ro.c",
        "cflags": ["-DWC_BODY_A7S3"],
        "role": "read_only_live_probe_a7s3",
        "step": "Zprobe",
    },
    {
        "name": "libJit_s3_Z20.so",
        "body": "a7s3_501",
        "fw_version": "39183_16.2026041504",
        "src": "wc_stage12.c",
        "cflags": ["-DWC_BODY_A7S3"],
        "role": "experimental_a7s3_stage1_stage2_menu_got",
        "step": "Z20",
    },
)

BASE_CFLAGS = [
    "-target", "aarch64-linux-gnu",
    "-std=gnu11",
    "-O1",
    "-fPIC",
    "-fPIE",
    "-fno-plt",
    "-fno-jump-tables",
    "-fno-asynchronous-unwind-tables",
    "-fno-unwind-tables",
    "-fvisibility=hidden",
    "-ffreestanding",
    "-Wall",
    "-Wextra",
    "-Werror",
    "-g0",
]

LDFLAGS = [
    "-target", "aarch64-linux-gnu",
    "-shared",
    "-nostdlib",
    "-Wl,-soname,libJit.so",
    "-Wl,-Bsymbolic",
    "-Wl,--no-undefined",
    "-Wl,-z,now",
    "-Wl,-z,max-page-size=4096",
    "-s",
]


def _zig_cc() -> list[str]:
    import os
    zig_py = os.environ.get("ZIG_PYTHON") or os.environ.get("ZIG_PY")
    if zig_py:
        return [zig_py, "-m", "ziglang", "cc"]
    try:
        import ziglang  # noqa: F401
        return [sys.executable, "-m", "ziglang", "cc"]
    except ImportError:
        pass
    zig_bin = shutil.which("zig")
    if zig_bin:
        return [zig_bin, "cc"]
    return [sys.executable, "-m", "ziglang", "cc"]


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def build_all(out_dir: Path = HERE, *, write_manifest: bool = True, body: str = "all") -> dict[str, object]:
    out_dir.mkdir(parents=True, exist_ok=True)
    selected_targets = [t for t in TARGETS if body in ("all", t["body"])]
    if not selected_targets:
        raise ValueError(f"Unknown body filter for wildcard_ram: {body!r}")
    # Check source guard sizes first
    src_files = sorted({"wildcard_offsets.h", "wildcard_loader.h", *(str(t["src"]) for t in selected_targets)})
    for src_name in src_files:
        violations = verify_source_guards(HERE / src_name)
        if violations:
            raise AssertionError(f"Guard cap violations in {src_name}: {violations}")

    cc = _zig_cc()
    results = []
    with tempfile.TemporaryDirectory() as tmpd:
        tmp = Path(tmpd)
        for t in selected_targets:
            src_name = str(t["src"])
            extra_cflags = list(t.get("cflags", ()))
            src_path = HERE / src_name
            obj_path = tmp / f"{t['body']}_{t['step']}.o"
            so_path = out_dir / str(t["name"])

            subprocess.run(
                [*cc, *BASE_CFLAGS, *extra_cflags, "-I", str(HERE), "-c", str(src_path), "-o", str(obj_path)],
                check=True,
            )
            prelink = inspect_prelink_or_shared(obj_path, max_bytes=None)

            subprocess.run(
                [*cc, *LDFLAGS, str(obj_path), "-o", str(so_path)],
                check=True,
            )
            postlink = inspect_prelink_or_shared(so_path)
            if not postlink["clang_18_1_6"]:
                raise AssertionError(f"{t['name']}: missing clang version 18.1.6 .comment")

            results.append(
                {
                    "name": t["name"],
                    "body": t["body"],
                    "fw_version": t["fw_version"],
                    "step": t["step"],
                    "src": src_name,
                    "role": t["role"],
                    "size": postlink["size"],
                    "sha256": _sha256(so_path),
                    "persistent_writes": False,
                    "prelink_alloc_relocs": prelink["alloc_rela_count"],
                    "postlink_alloc_relocs": postlink["alloc_rela_count"],
                    "pwrite64_hits": postlink["pwrite64_hits"],
                }
            )

    manifest = {
        "schema": "sony_wildcard_ram_manifest_v1",
        "target_body": body,
        "persistent_writes": False,
        "compiler": "ziglang 0.13.0 / clang version 18.1.6",
        "artifacts": results,
    }
    if write_manifest:
        manifest_path = out_dir / "manifest_wildcard.json"
        manifest_path.write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


if __name__ == "__main__":
    import argparse
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--out-dir", type=Path, default=HERE)
    ap.add_argument("--no-manifest", action="store_true")
    ap.add_argument(
        "--body",
        choices=("all", "zve1_202", "fx3_702", "a7s3_501"),
        default="all",
        help="Optional body filter so per-body studio build scripts emit only that body's .so files.",
    )
    args = ap.parse_args()
    m = build_all(out_dir=args.out_dir, write_manifest=not args.no_manifest, body=args.body)
    print(json.dumps(m, indent=2))
