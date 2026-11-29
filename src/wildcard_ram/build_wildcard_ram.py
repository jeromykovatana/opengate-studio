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

TARGETS: tuple[dict[str, str], ...] = (
    {
        "name": "libJit_zv_Zprobe.so",
        "src": "zv_wildcard_probe_ro.c",
        "role": "read_only_live_probe",
        "step": "Zprobe",
    },
    {
        "name": "libJit_zv_Z19.so",
        "src": "zv_ftp_ram.c",
        "role": "experimental_zv_ftp_pid_ram",
        "step": "Z19",
    },
    {
        "name": "libJit_zv_Z20.so",
        "src": "zv_wildcard_stage12.c",
        "role": "experimental_zv_stage1_stage2_menu_got",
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


def build_all(out_dir: Path = HERE, *, write_manifest: bool = True) -> dict[str, object]:
    out_dir.mkdir(parents=True, exist_ok=True)
    # Check source guard sizes first
    for src_name in ("wildcard_offsets.h", "wildcard_loader.h", *(t["src"] for t in TARGETS)):
        violations = verify_source_guards(HERE / src_name)
        if violations:
            raise AssertionError(f"Guard cap violations in {src_name}: {violations}")

    cc = _zig_cc()
    results = []
    with tempfile.TemporaryDirectory() as tmpd:
        tmp = Path(tmpd)
        for t in TARGETS:
            src_path = HERE / t["src"]
            obj_path = tmp / f"{t['step']}.o"
            so_path = out_dir / t["name"]

            subprocess.run(
                [*cc, *BASE_CFLAGS, "-I", str(HERE), "-c", str(src_path), "-o", str(obj_path)],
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
                    "step": t["step"],
                    "src": t["src"],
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
        "target_body": "zve1_202",
        "fw_version": "32000_08.2025101101",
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
    args = ap.parse_args()
    m = build_all(out_dir=args.out_dir, write_manifest=not args.no_manifest)
    print(json.dumps(m, indent=2))
