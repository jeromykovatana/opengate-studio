#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline unit tests for opt-in V8 persistent open-gate tools and safety gates."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
CLI_DIR = REPO_ROOT / "cli"
SCRIPTS_DIR = REPO_ROOT / "scripts"
for _p in (CLI_DIR, SCRIPTS_DIR):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import studio_cli  # noqa: E402
import studio_persistent  # noqa: E402
import verify_clean_room  # noqa: E402


class PersistentOpenGateTests(unittest.TestCase):
    def test_all_12_helpers_pinned_and_under_size_cap(self) -> None:
        checked = 0
        for body_id in ("zve1_202", "fx3_702"):
            for mode in studio_persistent.MODES:
                lib_path, want_sha, data = studio_persistent.verify_helper(body_id, mode)
                self.assertTrue(lib_path.is_file())
                self.assertEqual(len(want_sha), 64)
                self.assertLessEqual(len(data), studio_persistent.LIB_MAX)
                checked += 1
        self.assertEqual(checked, 12)

    def test_cli_persistent_list_reports_verification_status(self) -> None:
        proc = subprocess.run(
            [sys.executable, "-B", str(CLI_DIR / "studio_cli.py"), "persistent", "--list", "--json"],
            cwd=str(REPO_ROOT),
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        data = json.loads(proc.stdout)
        self.assertTrue(data["ok"], data)
        self.assertIs(data["default_studio_kits_persistent_writes"], False)
        by_id = {t["body_id"]: t for t in data["targets"]}
        self.assertEqual(set(by_id), {"zve1_202", "fx3_702"})
        self.assertIs(by_id["zve1_202"]["hardware_verified"], True)
        self.assertEqual(by_id["zve1_202"]["status"], "hardware_verified")
        self.assertIs(by_id["fx3_702"]["hardware_verified"], False)
        self.assertEqual(by_id["fx3_702"]["status"], "awaiting_live_hw_test")
        for t in by_id.values():
            self.assertTrue(t["pins_ok"], t)
            self.assertEqual(set(t["helpers"]), set(studio_persistent.MODES))

    def test_all_12_selftests_and_deploy_wrappers(self) -> None:
        for body_id in ("zve1_202", "fx3_702"):
            for mode in studio_persistent.MODES:
                res = studio_persistent.run_selftest(body_id, mode)
                self.assertTrue(res["ok"], res)
                self.assertTrue(res["selftest_passed"], res)
                self.assertEqual(res["refusals_passed"], 15)

        wrappers = (
            ("zve1_202", REPO_ROOT / "persistent" / "zve1_202" / "run_deploy_zve1.py"),
            ("fx3_702", REPO_ROOT / "persistent" / "fx3_702" / "run_deploy_fx3.py"),
        )
        for body_id, script in wrappers:
            self.assertTrue(script.is_file(), script)
            for mode in studio_persistent.MODES:
                proc = subprocess.run(
                    [sys.executable, "-I", "-B", str(script), mode, "--selftest"],
                    cwd=str(REPO_ROOT),
                    capture_output=True,
                    text=True,
                    check=False,
                )
                self.assertEqual(proc.returncode, 0, f"{body_id} {mode}: {proc.stderr}\n{proc.stdout}")
                self.assertIn("15/15 USB safety refusals passed", proc.stdout)

    def test_install_go_aborts_on_missing_or_wrong_confirmation_without_usb(self) -> None:
        for body_id in ("zve1_202", "fx3_702"):
            proc_eof = subprocess.run(
                [sys.executable, "-B", str(CLI_DIR / "studio_cli.py"), "persistent", "--body", body_id, "--mode", "install", "--go", "--json"],
                cwd=str(REPO_ROOT),
                input="",
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(proc_eof.returncode, 0)
            payload_eof = json.loads(proc_eof.stdout)
            self.assertIs(payload_eof["ok"], False)
            self.assertIs(payload_eof["usb_touched"], False)

            proc_bad = subprocess.run(
                [sys.executable, "-B", str(CLI_DIR / "studio_cli.py"), "persistent", "--body", body_id, "--mode", "install", "--go", "--confirm", "WRONG PHRASE", "--json"],
                cwd=str(REPO_ROOT),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertNotEqual(proc_bad.returncode, 0)
            payload_bad = json.loads(proc_bad.stdout)
            self.assertIs(payload_bad["ok"], False)
            self.assertIs(payload_bad["usb_touched"], False)

        # Missing --body without --list returns rc=2
        rc_missing, payload_missing = studio_cli.cmd_persistent(
            type("Args", (), {"list": False, "body": None, "mode": "compat", "go": False, "selftest": True, "confirm": None, "session_dir": None})()
        )
        self.assertEqual(rc_missing, 2)
        self.assertIs(payload_missing["ok"], False)

    def test_clean_room_and_default_kits_remain_volatile_only(self) -> None:
        cr = verify_clean_room.verify_clean_room(REPO_ROOT)
        self.assertTrue(cr["ok"], cr["errors"])
        self.assertEqual(cr["errors"], [])

        manifests = sorted((REPO_ROOT / "kits").glob("*/manifest.json"))
        self.assertGreaterEqual(len(manifests), 9)
        for mp in manifests:
            man = json.loads(mp.read_text(encoding="utf8"))
            self.assertIs(man["persistent_writes"], False, mp)

    def test_host_og_safety_rules_a_to_e(self) -> None:
        cc = shutil.which("cc") or shutil.which("clang") or shutil.which("gcc")
        if not cc:
            self.skipTest("No host C compiler available")
        common = REPO_ROOT / "persistent" / "common"
        with tempfile.TemporaryDirectory() as tmp:
            bin_path = Path(tmp) / "test_og_safety_host"
            comp = subprocess.run(
                [
                    cc,
                    "-O2",
                    "-Wall",
                    "-Wextra",
                    "-Werror",
                    "-I",
                    str(common),
                    str(common / "test_og_safety.c"),
                    str(common / "og_safety.c"),
                    "-o",
                    str(bin_path),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(comp.returncode, 0, comp.stderr)
            run = subprocess.run([str(bin_path)], capture_output=True, text=True, check=False)
            self.assertEqual(run.returncode, 0, run.stderr + run.stdout)
            self.assertIn("PASS", run.stdout)


if __name__ == "__main__":
    unittest.main()
