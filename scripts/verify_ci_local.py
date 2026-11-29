#!/usr/bin/env python3
"""Local parity runner for GitHub Actions `Clean-Room & Python Suite`.

Exports a clean `git archive` snapshot (excluding dirty WIP files and sibling
`../firmwares` directories) and blocks site-packages outside `requirements.txt`
via `OPENGATE_STRICT_CI_DEPS=1` so optional packages like `capstone` or
`unicorn` cannot mask missing SkipTest/ImportError guards locally.
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent

ALLOWED_SITE_PACKAGES = (
    "usb",
    "Cryptodome",
    "Crypto",
    "libusb_package",
    "importlib_resources",
    "zipp",
    "_distutils_hack",
    "pip",
    "pkg_resources",
    "setuptools",
)

SITECUSTOMIZE_TEMPLATE = f"""\
import importlib.abc
import importlib.machinery
import os
import sys

_ALLOWED = frozenset({ALLOWED_SITE_PACKAGES!r})


class _StrictCiDepFinder(importlib.abc.MetaPathFinder):
    def find_spec(self, fullname, path=None, target=None):
        if "." in fullname or fullname in _ALLOWED:
            return None
        spec = importlib.machinery.PathFinder.find_spec(fullname)
        if spec is None:
            return None
        locs = []
        if spec.origin:
            locs.append(spec.origin)
        if spec.submodule_search_locations:
            locs.extend(spec.submodule_search_locations)
        for loc in locs:
            if "site-packages" in loc or "dist-packages" in loc:
                raise ModuleNotFoundError(
                    f"No module named {{fullname!r}} (blocked by OPENGATE_STRICT_CI_DEPS=1: "
                    f"add to requirements.txt or guard with try/except ImportError)"
                )
        return None


if os.environ.get("OPENGATE_STRICT_CI_DEPS") == "1":
    sys.meta_path.insert(0, _StrictCiDepFinder())
"""


def _can_import_usb(python_exe: str) -> bool:
    proc = subprocess.run(
        [python_exe, "-c", "import usb.core, usb.backend.libusb0"],
        capture_output=True,
        text=True,
        check=False,
    )
    return proc.returncode == 0


def _select_python(repo_root: Path) -> str:
    if _can_import_usb(sys.executable):
        return sys.executable

    candidates: list[Path] = [repo_root / ".venv" / "bin" / "python"]
    common_proc = subprocess.run(
        ["git", "-C", str(repo_root), "rev-parse", "--path-format=absolute", "--git-common-dir"],
        capture_output=True,
        text=True,
        check=False,
    )
    if common_proc.returncode == 0 and common_proc.stdout.strip():
        candidates.append(Path(common_proc.stdout.strip()).parent / ".venv" / "bin" / "python")

    for cand in candidates:
        if cand.is_file() and os.access(cand, os.X_OK) and _can_import_usb(str(cand)):
            return str(cand)
    return sys.executable


def _ci_commands(py: str) -> list[tuple[str, list[str]]]:
    return [
        ("Verify clean-room policy", [py, "scripts/verify_clean_room.py"]),
        ("Verify support matrix sync", [py, "scripts/generate_support_matrix.py", "--check"]),
        ("Verify helper SHA-256 pins", [py, "cli/studio_cli.py", "verify-pins", "--json"]),
        ("Clip checker self-test", [py, "cli/bionz_clip_check.py", "--selftest"]),
        ("Android runtime self-test", [py, "android/python/opengate_android/runtime.py", "--selftest", "--json"]),
        ("Android kit packager dry-run", [py, "scripts/build_android_kit.py", "--dry-run", "--json"]),
        (
            "Python unit & integration suite",
            [py, "-W", "error::ResourceWarning", "-B", "-m", "unittest", "discover", "-s", "tests", "-v"],
        ),
    ]


def _run_suite(work_dir: Path, py: str, guard_dir: Path, *, emit_json: bool) -> dict[str, Any]:
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["OPENGATE_STRICT_CI_DEPS"] = "1"
    existing_py_path = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = f"{guard_dir}{os.pathsep}{existing_py_path}" if existing_py_path else str(guard_dir)

    results: list[dict[str, Any]] = []
    for label, cmd in _ci_commands(py):
        if not emit_json:
            print(f"==> {label}: {' '.join(cmd)}", flush=True)
        proc = subprocess.run(
            cmd,
            cwd=str(work_dir),
            env=env,
            capture_output=emit_json,
            text=True,
            check=False,
        )
        step_rec: dict[str, Any] = {
            "label": label,
            "cmd": cmd,
            "returncode": proc.returncode,
        }
        if emit_json:
            step_rec["stdout_tail"] = (proc.stdout or "")[-4000:]
            step_rec["stderr_tail"] = (proc.stderr or "")[-4000:]
        results.append(step_rec)
        if proc.returncode != 0:
            if not emit_json:
                print(f"FAIL [{proc.returncode}] {label}: {' '.join(cmd)}", file=sys.stderr)
            return {
                "ok": False,
                "python": py,
                "work_dir": str(work_dir),
                "failed_step": label,
                "steps": results,
            }

    return {
        "ok": True,
        "python": py,
        "work_dir": str(work_dir),
        "steps": results,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run strict Clean-Room & Python CI suite locally.")
    parser.add_argument("--rev", default="HEAD", help="Git revision to archive and test cleanly (default: HEAD).")
    parser.add_argument("--in-tree", action="store_true", help="Run directly in repo root instead of a git archive export.")
    parser.add_argument("--json", action="store_true", help="Emit structured JSON summary.")
    args = parser.parse_args(argv)

    py = _select_python(REPO_ROOT)

    with tempfile.TemporaryDirectory(prefix="opengate_ci_guard_") as guard_tmp:
        guard_dir = Path(guard_tmp)
        (guard_dir / "sitecustomize.py").write_text(SITECUSTOMIZE_TEMPLATE, encoding="utf8")

        if args.in_tree:
            report = _run_suite(REPO_ROOT, py, guard_dir, emit_json=args.json)
        else:
            with tempfile.TemporaryDirectory(prefix="opengate_ci_src_") as src_tmp:
                src_dir = Path(src_tmp)
                arch = subprocess.run(
                    ["git", "-C", str(REPO_ROOT), "archive", "--format=tar", args.rev],
                    capture_output=True,
                    check=False,
                )
                if arch.returncode != 0:
                    err = arch.stderr.decode("utf8", "replace")
                    if args.json:
                        print(json.dumps({"ok": False, "error": f"git archive failed for {args.rev}: {err}"}, indent=2))
                    else:
                        print(f"git archive failed for {args.rev}: {err}", file=sys.stderr)
                    return 2
                untar = subprocess.run(
                    ["tar", "-xf", "-", "-C", str(src_dir)],
                    input=arch.stdout,
                    capture_output=True,
                    check=False,
                )
                if untar.returncode != 0:
                    err = untar.stderr.decode("utf8", "replace")
                    if args.json:
                        print(json.dumps({"ok": False, "error": f"tar extract failed: {err}"}, indent=2))
                    else:
                        print(f"tar extract failed: {err}", file=sys.stderr)
                    return 2
                report = _run_suite(src_dir, py, guard_dir, emit_json=args.json)

    report["rev"] = args.rev
    report["in_tree"] = args.in_tree
    if args.json:
        print(json.dumps(report, indent=2))
    elif report["ok"]:
        print(f"CI PARITY OK ({args.rev}, python={py})")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
