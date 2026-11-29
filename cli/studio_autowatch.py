#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""OpenGate Studio autowatch: passive camera detection with explicitly-approved re-apply.

What it does
------------
``studio_autowatch.py`` watches for a connected Sony camera by shelling out to the
existing CLI's read-only detector
(``cli/studio_cli.py detect-usb-camera --json``, which only reads macOS ``ioreg``).
When a supported body is present and the operator explicitly allows a write, it
shells out to ``cli/studio_cli.py express-apply --body <body> --live-usb`` so the CLI
stays the single authority for every USB and RAM operation. This module never imports
``studio_cli`` / ``studio_live_apply`` internals (they are mid-edit) and never opens a
USB device, libusb, sudo, or a camera connection itself.

Safety model
------------
* **Default is read-only.** Detection is passive; nothing is written on a normal
  detection cycle. A RAM write happens only in live mode, and only after an
  interactive ``y`` or an explicit ``--yes``.
* **Explicit consent.** Live mode refuses to run when stdin is not a TTY and
  ``--yes`` was not given, and otherwise prompts
  ``Apply Open Gate to <body>? [y/N]`` with No as the default. ``--dry-run`` prints
  the exact command and never runs ``express-apply``.
* **Volatile RAM only, never persistent.** The CLI's ``express-apply`` path applies
  volatile RAM patches; pulling the battery restores stock state. This watcher writes
  no files in the repository and never flashes firmware or menu settings.
* **The CLI's own guard wins.** The current CLI deliberately refuses
  ``express-apply --live-usb`` (``_require_offline_mode`` unconditionally returns a
  non-zero error for that flag; the interactive live session is orchestrated
  elsewhere). This watcher only reports that refusal and exits with the child's exit
  code; it does not bypass, retry, elevate, or re-implement any USB step.
* **No ``--json`` is passed to ``express-apply``.** In the current CLI every
  subcommand prints its result payload with ``print(json.dumps(payload, indent=2))``
  inside ``main()`` and the ``express-apply`` dispatch ignores ``args.json``, so
  adding ``--json`` would not change output or unlock streaming. Omitting it keeps
  the child command minimal and leaves the CLI's own verdict output untouched.

Usage
-----
::

    # Preview: one passive detection, print the command that would run, never apply.
    python3 cli/studio_autowatch.py --dry-run

    # One-shot, explicitly approved live re-apply with the README's recommended
    # "Safe Daily 3:2" profile (core_open_gate + mp4_3x2 + screen_3x2).
    python3 cli/studio_autowatch.py --yes

    # Continuous watcher: re-applies once per camera connect, not on every cycle.
    python3 cli/studio_autowatch.py --watch --interval 3

Exit codes
----------
0    success, no camera detected, dry-run preview, or operator declined
2    live apply requested but stdin is not a TTY and ``--yes`` was not given
3    camera detection failed (traceback-safe: non-zero exit, timeout, bad JSON, ...)
4    camera detected but not in USB Mass Storage mode (apply pre-check refused)
5    camera detected but no supported/known body id (pass ``--body`` if known)
127  the ``express-apply`` subprocess could not be started
N    any other non-zero exit code of the child ``express-apply`` process
"""

from __future__ import annotations

import argparse
import json
import shlex
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent
CLI_RELATIVE_PATH = Path("cli") / "studio_cli.py"

# README "Recommended profile for field use: Safe Daily 3:2"
# (core_open_gate + mp4_3x2 + screen_3x2; express-apply always applies core_open_gate).
DEFAULT_PACKS = "mp4_3x2,screen_3x2"
DEFAULT_INTERVAL_SECONDS = 3.0
DETECTION_TIMEOUT_SECONDS = 20.0

# detect-usb-camera reports one of "service", "msc", "other". The express-apply path
# documented in the README needs the camera mounted as USB Mass Storage.
APPLICABLE_USB_MODES = frozenset({"msc"})

EXIT_OK = 0
EXIT_REFUSED_NO_CONFIRMATION = 2
EXIT_DETECTION_FAILED = 3
EXIT_USB_MODE_NOT_APPLICABLE = 4
EXIT_BODY_NOT_APPLICABLE = 5
EXIT_APPLY_LAUNCH_FAILED = 127

RECOVERY_HINT = (
    "Recovery: see docs/TROUBLESHOOTING.md (or docs/SAFETY_AND_CLEANROOM.md); "
    "if the camera is unresponsive, pull the battery for >= 10 s to restore stock "
    "volatile RAM."
)
MASS_STORAGE_HINT = (
    "Set Setup > USB > USB Connection = Mass Storage (with a formatted card in Slot 1), "
    "then re-run. No RAM write was attempted."
)
SAFE_TO_UNPLUG_HINT = (
    "Per the README 5-gate workflow, unplug only after the live session reports "
    "'SAFE TO UNPLUG USB-C', then switch the camera to Movie mode and shoot."
)


class DetectionError(RuntimeError):
    """Raised when passive camera detection cannot produce a usable result."""


def _message(text: str, json_mode: bool) -> None:
    """Human-readable progress line: stdout normally, stderr when stdout is JSON."""
    print(text, file=sys.stderr if json_mode else sys.stdout)


def _error(text: str) -> None:
    """Errors always go to stderr so ``--json`` stdout stays parseable."""
    print(text, file=sys.stderr)


def _emit_json(payload: dict[str, Any]) -> None:
    """Emit exactly one JSON object (one line) for one action."""
    print(json.dumps(payload, sort_keys=True))


def run_detection(
    python: str,
    cli_path: Path,
    studio_root: Path,
    timeout: float = DETECTION_TIMEOUT_SECONDS,
) -> "subprocess.CompletedProcess[str]":
    """Run the CLI's passive detector and return the completed process.

    This is a thin, patchable subprocess runner: no camera, USB, or network access.
    """
    return subprocess.run(
        [python, str(cli_path), "detect-usb-camera", "--json"],
        cwd=str(studio_root),
        capture_output=True,
        text=True,
        encoding="utf8",
        errors="replace",
        timeout=timeout,
    )


def parse_detection(proc: "subprocess.CompletedProcess[str]") -> dict[str, Any]:
    """Validate the detector's completed process and return its JSON object.

    Raises :class:`DetectionError` for a non-zero exit, empty/invalid JSON, or a
    payload that does not contain the expected detection keys.
    """
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip()
        raise DetectionError(
            f"detect-usb-camera exited {proc.returncode}: {detail or 'no output'}"
        )
    raw = (proc.stdout or "").strip()
    if not raw:
        raise DetectionError("detect-usb-camera returned no output")
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as err:
        raise DetectionError(f"detect-usb-camera returned invalid JSON: {err}") from err
    if not isinstance(payload, dict) or not isinstance(payload.get("detected"), bool):
        raise DetectionError(
            "detect-usb-camera JSON is missing a boolean 'detected' field"
        )
    if payload.get("ok") is False:
        raise DetectionError(
            f"detect-usb-camera reported failure: {payload.get('error') or payload}"
        )
    if not payload["detected"]:
        return payload
    for key in ("body_id", "usb_product_name", "usb_mode"):
        if key not in payload:
            raise DetectionError(f"detect-usb-camera JSON is missing {key!r}")
    return payload


def build_apply_argv(
    python: str, cli_path: Path, body_id: str, packs: str | None
) -> list[str]:
    """Build the exact ``express-apply`` argv (no ``--json``, see module docstring)."""
    argv = [python, str(cli_path), "express-apply", "--body", body_id, "--live-usb"]
    if packs:
        argv.extend(["--packs", packs])
    return argv


def _stderr_stream() -> Any | None:
    """Return ``sys.stderr`` when it is a real stream (captured streams lack fileno)."""
    try:
        sys.stderr.fileno()
    except (AttributeError, OSError, ValueError):
        return None
    return sys.stderr


def run_apply(apply_argv: list[str], studio_root: Path, json_mode: bool) -> int:
    """Run ``express-apply``, streaming its output, and return its exit code.

    In ``--json`` mode the child's stdout/stderr are routed to this process's stderr
    so stdout carries only the watcher's single JSON object. Otherwise the child
    inherits this process's streams, so the CLI's output is visible as it is produced.
    """
    if json_mode:
        target = _stderr_stream()
        if target is not None:
            proc = subprocess.run(
                apply_argv,
                cwd=str(studio_root),
                stdout=target,
                stderr=target,
            )
            return proc.returncode
        proc = subprocess.run(
            apply_argv,
            cwd=str(studio_root),
            capture_output=True,
            text=True,
            encoding="utf8",
            errors="replace",
        )
        for text in (proc.stdout, proc.stderr):
            if text:
                print(text, end="" if text.endswith("\n") else "\n", file=sys.stderr)
        return proc.returncode
    proc = subprocess.run(apply_argv, cwd=str(studio_root))
    return proc.returncode


def stdin_is_tty() -> bool:
    """Whether stdin is an interactive terminal (patchable for tests)."""
    stream = sys.stdin
    try:
        return bool(stream is not None and stream.isatty())
    except (AttributeError, OSError, ValueError):
        return False


def prompt_apply(body_id: str) -> bool:
    """Ask the operator for explicit consent; No is the default on empty/EOF."""
    try:
        answer = input(f"Apply Open Gate to {body_id}? [y/N] ")
    except EOFError:
        return False
    return answer.strip().lower() in ("y", "yes")


def _guidance_json(
    payload: dict[str, Any],
    reason: str,
    guidance: str,
    *,
    body_id: str | None,
    usb_mode: str | None,
) -> dict[str, Any]:
    return {
        "type": "guidance",
        "ok": True,
        "detected": True,
        "body_id": body_id,
        "usb_product_name": payload.get("usb_product_name"),
        "usb_mode": usb_mode,
        "reason": reason,
        "guidance": guidance,
        "applied": False,
    }


def run_cycle(
    args: argparse.Namespace,
    studio_root: Path,
    cli_path: Path,
    last_applied: tuple[str, str, str] | None,
    json_mode: bool,
) -> tuple[int, tuple[str, str, str] | None]:
    """Run one detection (and, if allowed, one apply) cycle.

    Returns ``(exit_code, last_applied_key)``. ``last_applied_key`` is cleared whenever
    no camera is detected so a disconnect/reconnect triggers a fresh apply.
    """
    try:
        payload = parse_detection(run_detection(args.python, cli_path, studio_root))
    except Exception as err:  # noqa: BLE001 - any detection failure must fail closed
        _error(f"ERROR: camera detection failed: {err}")
        if json_mode:
            _emit_json(
                {
                    "type": "detect",
                    "ok": False,
                    "detected": None,
                    "applied": False,
                    "error": str(err),
                }
            )
        return EXIT_DETECTION_FAILED, last_applied

    if not payload["detected"]:
        _message("No supported Sony camera detected on USB.", json_mode)
        if json_mode:
            _emit_json({"type": "detect", "ok": True, "detected": False, "applied": False})
        return EXIT_OK, None

    detected_body = payload.get("body_id")
    body_id = args.body or detected_body
    usb_mode = payload.get("usb_mode")
    product = payload.get("usb_product_name") or "unknown product"
    if payload.get("warning"):
        _message(f"WARNING: {payload['warning']}", json_mode)
    _message(
        f"Detected Sony camera: body={body_id or 'unmapped'} "
        f"product={product} usb_mode={usb_mode or 'unknown'}",
        json_mode,
    )
    if args.body and detected_body and args.body != detected_body:
        _message(
            f"Using --body override {args.body} (detection mapped {detected_body}).",
            json_mode,
        )

    if payload.get("is_fx3a_blocked"):
        blocked_hint = (
            payload.get("warning")
            or "This product is not supported by the current kits"
        )
        _error(f"ERROR: {blocked_hint}; refusing to apply.")
        _message("Nothing was applied.", json_mode)
        if json_mode:
            _emit_json(
                _guidance_json(
                    payload,
                    "body-blocked",
                    f"{blocked_hint}; nothing was applied.",
                    body_id=body_id,
                    usb_mode=usb_mode,
                )
            )
        return (
            EXIT_OK if args.dry_run else EXIT_BODY_NOT_APPLICABLE,
            last_applied,
        )

    if not body_id:
        _error(
            "ERROR: camera detected but no supported body id was mapped "
            f"(product={product!r})."
        )
        _message(
            "Pass --body with a kit body id if you know it; nothing was applied.",
            json_mode,
        )
        if json_mode:
            _emit_json(
                _guidance_json(
                    payload,
                    "body-unmapped",
                    "Pass --body with a supported kit body id; nothing was applied.",
                    body_id=None,
                    usb_mode=usb_mode,
                )
            )
        return (
            EXIT_OK if args.dry_run else EXIT_BODY_NOT_APPLICABLE,
            last_applied,
        )

    if usb_mode not in APPLICABLE_USB_MODES:
        _message(
            f"The camera reports USB mode {usb_mode!r}; express-apply expects Mass Storage.",
            json_mode,
        )
        _message(MASS_STORAGE_HINT, json_mode)
        if json_mode:
            _emit_json(
                _guidance_json(
                    payload,
                    "usb-mode",
                    f"The camera reports USB mode {usb_mode!r}; {MASS_STORAGE_HINT}",
                    body_id=body_id,
                    usb_mode=usb_mode,
                )
            )
        return (
            EXIT_OK if args.dry_run else EXIT_USB_MODE_NOT_APPLICABLE,
            last_applied,
        )

    packs = args.packs
    apply_key = (body_id, str(usb_mode), str(packs))
    if last_applied == apply_key:
        _message(
            f"Already applied for body={body_id} usb_mode={usb_mode} packs={packs}; "
            "waiting for the camera to disappear and reappear before re-applying.",
            json_mode,
        )
        if json_mode:
            _emit_json(
                {
                    "type": "watch",
                    "ok": True,
                    "detected": True,
                    "skipped": True,
                    "applied": False,
                    "body_id": body_id,
                    "usb_mode": usb_mode,
                    "packs": packs,
                }
            )
        return EXIT_OK, last_applied

    apply_argv = build_apply_argv(args.python, cli_path, body_id, packs)

    if args.dry_run:
        _message("DRY RUN: no USB or RAM write will happen.", json_mode)
        _message("Would run: " + shlex.join(apply_argv), json_mode)
        if json_mode:
            _emit_json(
                {
                    "type": "dry_run",
                    "ok": True,
                    "detected": True,
                    "applied": False,
                    "body_id": body_id,
                    "usb_product_name": product,
                    "usb_mode": usb_mode,
                    "packs": packs,
                    "apply_command": apply_argv,
                }
            )
        return EXIT_OK, last_applied

    if not args.yes:
        if not stdin_is_tty():
            _error(
                "ERROR: refusing live apply: stdin is not a TTY and --yes was not given."
            )
            _message(
                "Nothing was applied. Re-run with --dry-run to preview or --yes to "
                "confirm non-interactively.",
                json_mode,
            )
            if json_mode:
                _emit_json(
                    {
                        "type": "confirm",
                        "ok": False,
                        "detected": True,
                        "applied": False,
                        "body_id": body_id,
                        "usb_mode": usb_mode,
                        "error": "stdin is not a TTY and --yes was not given",
                    }
                )
            return EXIT_REFUSED_NO_CONFIRMATION, last_applied
        if not prompt_apply(body_id):
            _message("Declined. Nothing was applied.", json_mode)
            if json_mode:
                _emit_json(
                    {
                        "type": "confirm",
                        "ok": True,
                        "detected": True,
                        "applied": False,
                        "body_id": body_id,
                        "usb_mode": usb_mode,
                        "declined": True,
                    }
                )
            return EXIT_OK, last_applied

    _message("Applying Open Gate (volatile RAM) via: " + shlex.join(apply_argv), json_mode)
    try:
        child_rc = run_apply(apply_argv, studio_root, json_mode)
    except OSError as err:
        _error(f"ERROR: could not start express-apply: {err}")
        if json_mode:
            _emit_json(
                {
                    "type": "apply",
                    "ok": False,
                    "detected": True,
                    "applied": False,
                    "body_id": body_id,
                    "usb_mode": usb_mode,
                    "error": f"could not start express-apply: {err}",
                }
            )
        return EXIT_APPLY_LAUNCH_FAILED, last_applied

    if child_rc != 0:
        _error(
            f"ERROR: express-apply exited {child_rc}; the RAM patch was not confirmed "
            "applied. Treat RAM state as unknown and recover before shooting."
        )
        _error(RECOVERY_HINT)
        if json_mode:
            _emit_json(
                {
                    "type": "apply",
                    "ok": False,
                    "detected": True,
                    "applied": False,
                    "body_id": body_id,
                    "usb_mode": usb_mode,
                    "packs": packs,
                    "exit_code": child_rc,
                }
            )
        return child_rc, last_applied

    _message(f"Applied Open Gate for {body_id} (volatile RAM). {SAFE_TO_UNPLUG_HINT}", json_mode)
    if json_mode:
        _emit_json(
            {
                "type": "apply",
                "ok": True,
                "detected": True,
                "applied": True,
                "body_id": body_id,
                "usb_mode": usb_mode,
                "packs": packs,
                "apply_command": apply_argv,
                "exit_code": 0,
            }
        )
    return EXIT_OK, apply_key


def build_parser() -> argparse.ArgumentParser:
    epilog = (
        f"Default --packs: {DEFAULT_PACKS} (the README's recommended 'Safe Daily 3:2' "
        "profile: core_open_gate + mp4_3x2 + screen_3x2; express-apply always applies "
        "core_open_gate). Patches are volatile RAM only; no firmware or menu writes. "
        "Detection uses the CLI's passive ioreg read; this watcher never opens USB, "
        "libusb, sudo, or a camera connection itself. "
        "Exit codes: 0 ok/no-op/dry-run/declined, 2 live apply needs --yes when stdin "
        "is not a TTY, 3 detection failed, 4 camera not in USB Mass Storage mode, "
        "5 no supported body id, 127 express-apply could not start, N = propagated "
        "express-apply exit code. In --watch mode a non-zero express-apply exit ends "
        "the watcher (fail closed)."
    )
    parser = argparse.ArgumentParser(
        prog="studio_autowatch.py",
        description=(
            "Passive Sony camera watcher for OpenGate Studio: detect a connected body "
            "and, only with explicit approval, re-apply the volatile RAM open-gate "
            "patch by shelling out to cli/studio_cli.py."
        ),
        epilog=epilog,
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--once",
        action="store_true",
        default=True,
        help="Run a single detection cycle (default).",
    )
    mode.add_argument(
        "--watch",
        action="store_true",
        help=(
            "Keep detecting every --interval seconds; re-apply only after a camera "
            "disappears and reappears."
        ),
    )
    parser.add_argument(
        "--interval",
        type=float,
        default=DEFAULT_INTERVAL_SECONDS,
        metavar="SECONDS",
        help=f"Detect interval for --watch (default: {DEFAULT_INTERVAL_SECONDS:g}).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the exact express-apply command and exit; never runs it.",
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help=(
            "Confirm a live apply without the interactive prompt (required when stdin "
            "is not a TTY)."
        ),
    )
    parser.add_argument(
        "--body",
        default=None,
        metavar="BODY",
        help=(
            "Override the detected body id (e.g. zve1_202) when the product name cannot "
            "be mapped by detect-usb-camera."
        ),
    )
    parser.add_argument(
        "--packs",
        default=DEFAULT_PACKS,
        metavar="PACKS",
        help=(
            f"Comma-separated packs passed to express-apply "
            f"(default: {DEFAULT_PACKS} = README 'Safe Daily 3:2' profile: "
            "core_open_gate + mp4_3x2 + screen_3x2)."
        ),
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help=(
            "Emit one JSON object per action on stdout; child process output and "
            "human messages go to stderr."
        ),
    )
    parser.add_argument(
        "--studio-root",
        default=str(REPO_ROOT),
        metavar="PATH",
        help="Repo root containing cli/studio_cli.py (default: repo root of this file).",
    )
    parser.add_argument(
        "--python",
        default=sys.executable,
        metavar="PATH",
        help="Python interpreter used for CLI subprocesses (default: this interpreter).",
    )
    parser.add_argument(
        "--max-cycles",
        type=int,
        default=0,
        metavar="N",
        help=argparse.SUPPRESS,
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if args.interval < 0:
        parser.error("--interval must be >= 0")
    max_cycles = max(0, args.max_cycles)

    studio_root = Path(args.studio_root).resolve()
    cli_path = studio_root / CLI_RELATIVE_PATH
    json_mode = bool(args.json)
    last_applied: tuple[str, str, str] | None = None
    cycle = 0

    try:
        while True:
            cycle += 1
            exit_code, last_applied = run_cycle(
                args, studio_root, cli_path, last_applied, json_mode
            )
            if exit_code != EXIT_OK:
                return exit_code
            if not args.watch:
                return EXIT_OK
            if max_cycles and cycle >= max_cycles:
                return EXIT_OK
            time.sleep(args.interval)
    except KeyboardInterrupt:
        _error("Interrupted; nothing further was applied.")
        return 130


if __name__ == "__main__":
    sys.exit(main())
