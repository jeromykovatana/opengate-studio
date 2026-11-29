#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Tests for cli/studio_autowatch.py (no hardware, no network, no repo writes).

The watcher module is loaded by path so the tests do not need tests/__init__.py and
do not import any mid-edit project module. Camera detection and the express-apply
subprocess runner are both replaced with fakes, so nothing here can touch USB,
run sudo, or write a session.
"""

from __future__ import annotations

import contextlib
import importlib.util
import io
import json
import subprocess
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
MODULE_PATH = REPO_ROOT / "cli" / "studio_autowatch.py"
CLI_PATH = REPO_ROOT / "cli" / "studio_cli.py"


def _load_autowatch():
    spec = importlib.util.spec_from_file_location("studio_autowatch", MODULE_PATH)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"cannot load {MODULE_PATH}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


autowatch = _load_autowatch()


def completed(payload=None, *, returncode=0, stdout=None, stderr=""):
    if stdout is None:
        stdout = json.dumps(payload) if payload is not None else ""
    return subprocess.CompletedProcess(
        args=["detect"], returncode=returncode, stdout=stdout, stderr=stderr
    )


def detected_payload(**overrides):
    payload = {
        "ok": True,
        "detected": True,
        "body_id": "a7c_203",
        "usb_product_name": "ILCE-7C",
        "usb_mode": "msc",
        "is_fx3a_blocked": False,
        "warning": None,
    }
    payload.update(overrides)
    return payload


def not_detected_payload():
    return {
        "ok": True,
        "detected": False,
        "body_id": None,
        "usb_product_name": None,
        "usb_mode": None,
        "is_fx3a_blocked": False,
        "warning": None,
    }


class AutowatchTests(unittest.TestCase):
    def _run(self, argv, detect, *, apply_rc=0, stdin_tty=False, stdin_answer="n"):
        """Run main() with detection/apply/TTY mocked; return captured results."""
        detect_calls = []
        apply_calls = []
        if not isinstance(detect, list):
            results = [detect]
        else:
            results = list(detect)
        input_mock = None

        def fake_detection(python, cli_path, studio_root):
            detect_calls.append((python, str(cli_path), str(studio_root)))
            item = results[min(len(detect_calls) - 1, len(results) - 1)]
            if isinstance(item, BaseException):
                raise item
            return item

        def fake_apply(cmd, studio_root, json_mode):
            apply_calls.append(
                {
                    "cmd": list(cmd),
                    "studio_root": Path(studio_root),
                    "json_mode": json_mode,
                }
            )
            return apply_rc

        out, err = io.StringIO(), io.StringIO()
        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch.object(autowatch, "run_detection", fake_detection))
            stack.enter_context(mock.patch.object(autowatch, "run_apply", fake_apply))
            stack.enter_context(mock.patch.object(autowatch, "stdin_is_tty", lambda: stdin_tty))
            if stdin_tty:
                input_mock = stack.enter_context(
                    mock.patch("builtins.input", return_value=stdin_answer)
                )
            stack.enter_context(contextlib.redirect_stdout(out))
            stack.enter_context(contextlib.redirect_stderr(err))
            code = autowatch.main(list(argv))
        return SimpleNamespace(
            code=code,
            out=out.getvalue(),
            err=err.getvalue(),
            apply_calls=apply_calls,
            detect_calls=detect_calls,
            input_mock=input_mock,
        )

    # ------------------------------------------------------------------ detection

    def test_no_camera_detected_exits_zero_without_apply(self):
        result = self._run([], completed(not_detected_payload()), stdin_tty=False)
        self.assertEqual(0, result.code)
        self.assertEqual([], result.apply_calls)
        self.assertIn("No supported Sony camera detected", result.out)

    def test_no_camera_detected_json_exits_zero(self):
        result = self._run(
            ["--json"], completed(not_detected_payload()), stdin_tty=False
        )
        self.assertEqual(0, result.code)
        self.assertEqual([], result.apply_calls)
        payload = json.loads(result.out)
        self.assertIs(payload["detected"], False)

    def test_detection_failure_exits_three_with_clear_error(self):
        cases = {
            "runner raises OSError": OSError("python3 missing"),
            "runner raises timeout": subprocess.TimeoutExpired(cmd="detect", timeout=20),
            "non-zero exit": completed(
                returncode=2, stdout="", stderr="ioreg failed"
            ),
            "invalid json": completed(stdout="{not json"),
            "missing detected": completed(payload={"ok": True}),
            "empty stdout": completed(stdout=""),
        }
        for label, detect_result in cases.items():
            with self.subTest(label):
                result = self._run(["--dry-run"], detect_result, stdin_tty=False)
                self.assertEqual(3, result.code)
                self.assertEqual([], result.apply_calls)
                self.assertIn("ERROR:", result.err)
                self.assertIn("camera detection failed", result.err)

    # ------------------------------------------------------------------ dry run

    def test_dry_run_prints_command_and_never_applies(self):
        result = self._run(
            ["--dry-run"], completed(detected_payload()), stdin_tty=False
        )
        self.assertEqual(0, result.code)
        self.assertEqual([], result.apply_calls)
        self.assertIn("DRY RUN", result.out)
        self.assertIn(str(CLI_PATH), result.out)
        self.assertIn("express-apply", result.out)
        self.assertIn("--body a7c_203", result.out)
        self.assertIn("--live-usb", result.out)
        self.assertIn(autowatch.DEFAULT_PACKS, result.out)
        self.assertEqual(autowatch.DEFAULT_PACKS, "mp4_3x2,screen_3x2")

    def test_dry_run_json_is_single_object_on_stdout(self):
        result = self._run(
            ["--dry-run", "--json"], completed(detected_payload()), stdin_tty=False
        )
        self.assertEqual(0, result.code)
        self.assertEqual([], result.apply_calls)
        self.assertEqual(1, len(result.out.strip().splitlines()))
        payload = json.loads(result.out)
        self.assertEqual("dry_run", payload["type"])
        self.assertIs(payload["detected"], True)
        self.assertIs(payload["applied"], False)
        self.assertEqual("a7c_203", payload["body_id"])
        self.assertEqual("msc", payload["usb_mode"])
        self.assertEqual("express-apply", payload["apply_command"][2])
        self.assertIn(str(CLI_PATH), payload["apply_command"][1])

    # ------------------------------------------------------------------ consent

    def test_live_without_yes_and_not_a_tty_exits_two(self):
        result = self._run([], completed(detected_payload()), stdin_tty=False)
        self.assertEqual(2, result.code)
        self.assertEqual([], result.apply_calls)
        self.assertIn("--yes", result.err)
        self.assertIn("not a TTY", result.err)

    def test_interactive_decline_does_not_apply(self):
        result = self._run(
            [], completed(detected_payload()), stdin_tty=True, stdin_answer="n"
        )
        self.assertEqual(0, result.code)
        self.assertEqual([], result.apply_calls)
        self.assertIn("Declined", result.out)
        self.assertIsNotNone(result.input_mock)
        prompt = result.input_mock.call_args[0][0]
        self.assertIn("Apply Open Gate to a7c_203? [y/N]", prompt)

    def test_interactive_accept_applies(self):
        result = self._run(
            [], completed(detected_payload()), stdin_tty=True, stdin_answer="y"
        )
        self.assertEqual(0, result.code)
        self.assertEqual(1, len(result.apply_calls))
        self.assertIn("--live-usb", result.apply_calls[0]["cmd"])

    # ------------------------------------------------------------------ apply

    def test_live_yes_apply_uses_expected_argv(self):
        result = self._run(
            ["--yes", "--packs", "mp4_3x2,screen_3x2"],
            completed(detected_payload()),
            stdin_tty=False,
        )
        self.assertEqual(0, result.code)
        self.assertEqual(1, len(result.apply_calls))
        call = result.apply_calls[0]
        self.assertEqual(
            [
                sys.executable,
                str(CLI_PATH),
                "express-apply",
                "--body",
                "a7c_203",
                "--live-usb",
                "--packs",
                "mp4_3x2,screen_3x2",
            ],
            call["cmd"],
        )
        self.assertNotIn("--json", call["cmd"])
        self.assertEqual(REPO_ROOT, call["studio_root"])
        self.assertIs(False, call["json_mode"])
        self.assertIn("Applied Open Gate", result.out)

    def test_live_yes_apply_uses_default_packs(self):
        result = self._run(["--yes"], completed(detected_payload()), stdin_tty=False)
        self.assertEqual(0, result.code)
        cmd = result.apply_calls[0]["cmd"]
        self.assertEqual(["--packs", "mp4_3x2,screen_3x2"], cmd[-2:])

    def test_child_failure_propagates_exit_code_and_recovery_hint(self):
        result = self._run(
            ["--yes"], completed(detected_payload()), apply_rc=7, stdin_tty=False
        )
        self.assertEqual(7, result.code)
        self.assertEqual(1, len(result.apply_calls))
        self.assertIn("express-apply exited 7", result.err)
        self.assertIn("docs/TROUBLESHOOTING.md", result.err)

    def test_json_mode_passes_json_flag_to_watcher_only(self):
        result = self._run(
            ["--yes", "--json"], completed(detected_payload()), stdin_tty=False
        )
        self.assertEqual(0, result.code)
        self.assertIs(True, result.apply_calls[0]["json_mode"])
        payload = json.loads(result.out)
        self.assertEqual("apply", payload["type"])
        self.assertIs(payload["applied"], True)
        self.assertIs(payload["ok"], True)

    # ------------------------------------------------------------------ usability gates

    def test_non_mass_storage_mode_gives_guidance_and_does_not_apply(self):
        for usb_mode in ("service", "other"):
            with self.subTest(usb_mode=usb_mode):
                payload = completed(detected_payload(usb_mode=usb_mode))
                dry = self._run(["--dry-run"], payload, stdin_tty=False)
                self.assertEqual(0, dry.code)
                self.assertEqual([], dry.apply_calls)
                self.assertIn("Mass Storage", dry.out)
                self.assertIn("USB Connection", dry.out)
                self.assertNotIn("Would run:", dry.out)

                live = self._run(["--yes"], payload, stdin_tty=False)
                self.assertEqual(4, live.code)
                self.assertEqual([], live.apply_calls)

    def test_unknown_body_exits_five_without_override(self):
        payload = completed(
            detected_payload(body_id=None, usb_product_name="ILCE-7M4")
        )
        live = self._run(["--yes"], payload, stdin_tty=False)
        self.assertEqual(5, live.code)
        self.assertEqual([], live.apply_calls)
        self.assertIn("--body", live.out)

        dry = self._run(["--dry-run"], payload, stdin_tty=False)
        self.assertEqual(0, dry.code)
        self.assertEqual([], dry.apply_calls)
        self.assertIn("--body", dry.out)

    def test_body_override_is_used_for_apply_command(self):
        payload = completed(detected_payload(body_id=None, usb_product_name="ILCE-7M4"))
        result = self._run(
            ["--dry-run", "--body", "zve1_202"], payload, stdin_tty=False
        )
        self.assertEqual(0, result.code)
        self.assertEqual([], result.apply_calls)
        self.assertIn("--body zve1_202", result.out)

    def test_blocked_body_is_not_applied(self):
        payload = completed(
            detected_payload(
                body_id=None,
                usb_product_name="ILME-FX3A",
                is_fx3a_blocked=True,
                warning="ILME-FX3A is not supported by FX3 7.02 kits",
            )
        )
        result = self._run(["--yes"], payload, stdin_tty=False)
        self.assertEqual(5, result.code)
        self.assertEqual([], result.apply_calls)
        self.assertIn("not supported", result.err)

    # ------------------------------------------------------------------ watch mode

    def test_watch_skips_reapply_until_camera_reappears(self):
        payload = completed(detected_payload())
        result = self._run(
            ["--watch", "--interval", "0", "--max-cycles", "3", "--yes"],
            [payload, payload, payload],
            stdin_tty=False,
        )
        self.assertEqual(0, result.code)
        self.assertEqual(3, len(result.detect_calls))
        self.assertEqual(1, len(result.apply_calls))
        self.assertIn("Already applied", result.out)

    def test_watch_reapplies_after_disconnect_and_reconnect(self):
        detected = completed(detected_payload())
        absent = completed(not_detected_payload())
        result = self._run(
            ["--watch", "--interval", "0", "--max-cycles", "3", "--yes"],
            [detected, absent, detected],
            stdin_tty=False,
        )
        self.assertEqual(0, result.code)
        self.assertEqual(3, len(result.detect_calls))
        self.assertEqual(2, len(result.apply_calls))

    # ------------------------------------------------------------------ runner details

    def test_run_apply_routes_child_output_to_stderr_in_json_mode(self):
        fake = subprocess.CompletedProcess(
            args=[], returncode=0, stdout="", stderr=""
        )
        sentinel = object()
        cmd = ["python", "cli/studio_cli.py", "express-apply"]
        with mock.patch.object(autowatch, "_stderr_stream", return_value=sentinel):
            with mock.patch.object(
                autowatch.subprocess, "run", return_value=fake
            ) as run_mock:
                rc = autowatch.run_apply(cmd, REPO_ROOT, True)
        self.assertEqual(0, rc)
        kwargs = run_mock.call_args.kwargs
        self.assertIs(sentinel, kwargs.get("stdout"))
        self.assertIs(sentinel, kwargs.get("stderr"))
        self.assertEqual(str(REPO_ROOT), kwargs.get("cwd"))

    def test_run_apply_inherits_streams_when_not_json(self):
        fake = subprocess.CompletedProcess(
            args=[], returncode=0, stdout="", stderr=""
        )
        cmd = ["python", "cli/studio_cli.py", "express-apply"]
        with mock.patch.object(
            autowatch.subprocess, "run", return_value=fake
        ) as run_mock:
            rc = autowatch.run_apply(cmd, REPO_ROOT, False)
        self.assertEqual(0, rc)
        kwargs = run_mock.call_args.kwargs
        self.assertNotIn("stdout", kwargs)
        self.assertNotIn("stderr", kwargs)
        self.assertEqual(str(REPO_ROOT), kwargs.get("cwd"))

    # ------------------------------------------------------------------ help/docs

    def test_help_documents_default_profile_and_flags(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            with self.assertRaises(SystemExit) as caught:
                autowatch.main(["--help"])
        self.assertEqual(0, caught.exception.code)
        text = " ".join(out.getvalue().split())
        self.assertIn("usage: studio_autowatch.py", text)
        self.assertIn("mp4_3x2,screen_3x2", text)
        self.assertIn("Safe Daily 3:2", text)
        self.assertIn("--dry-run", text)
        self.assertIn("--yes", text)
        self.assertNotIn("--max-cycles", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
