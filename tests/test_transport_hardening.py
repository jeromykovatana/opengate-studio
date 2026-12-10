#!/usr/bin/env python3
"""Offline unit/mock tests for transport hardening, privacy, pinning, and recovery."""
from __future__ import annotations

import contextlib
import hashlib
import importlib
import io
import json
import os
import posixpath
import re
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

REPO_ROOT = Path(__file__).resolve().parent.parent
CLI_DIR = REPO_ROOT / "cli"
CT1_DIR = REPO_ROOT / "transport" / "camera_tests" / "CT1_usb_first_contact"
CT6_DIR = REPO_ROOT / "transport" / "camera_tests" / "CT6_memory_read_check"

for p in (CLI_DIR, CT1_DIR, CT6_DIR):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import ct1_common as c  # noqa: E402
import ct1_sim  # noqa: E402
import ct1_stage2_service as s2  # noqa: E402
import ct6_level1_run as R  # noqa: E402


class TestPrivacyAndPinning(unittest.TestCase):
    def test_print_pnp_masks_instance_id_before_session_log_and_transcript(self) -> None:
        raw_serial = "SN1234567890SECRET"
        fake_rows = [
            {
                "instance_id": f"USB\\VID_054C&PID_0336\\{raw_serial}",
                "class": "USBDevice",
                "name": "Sony USB Device",
                "service": "WinUSB",
                "status": "OK",
            },
            {"error": "partial listing note"},
        ]
        with tempfile.TemporaryDirectory() as td:
            with (
                mock.patch.object(c, "pnp_sony_devices", return_value=fake_rows),
                contextlib.redirect_stdout(io.StringIO()) as out,
            ):
                with c.Session("pnp_mask_test", write=True, root=td, test="CT1") as sess:
                    returned = c.print_pnp(sess, "start")

            self.assertEqual(returned[0]["instance_id"], "USB\\VID_054C&PID_0336\\***ET")
            pnp_events = [e for e in sess.events if e.get("kind") == "pnp"]
            self.assertEqual(len(pnp_events), 1)
            self.assertEqual(pnp_events[0]["devices"][0]["instance_id"], "USB\\VID_054C&PID_0336\\***ET")

            transcript_text = (sess.dir / "transcript.jsonl").read_text(encoding="utf-8")
            self.assertNotIn(raw_serial, transcript_text)
            self.assertIn("***ET", transcript_text)
            self.assertNotIn(raw_serial, out.getvalue())

    def test_check_pmca_pins_pinned_json_and_rejects_stray_files(self) -> None:
        # Real vendored PMCA-RE must pass and match PINNED_JSON_SHA256
        self.assertEqual(c.check_pmca(), c.PMCA_COMMIT)
        real_pinned = c.PMCA_ROOT / "PINNED.json"
        self.assertEqual(c.sha256(real_pinned.read_bytes()), c.PINNED_JSON_SHA256)

        with tempfile.TemporaryDirectory() as td:
            copy_root = Path(td) / "sony-pmca-re"
            shutil.copytree(c.PMCA_ROOT, copy_root)

            with mock.patch.object(c, "PMCA_ROOT", copy_root):
                self.assertEqual(c.check_pmca(), c.PMCA_COMMIT)

                # 1. Stray .so/.pyd/.py or sibling package anywhere under PMCA_ROOT is rejected
                for stray_rel in (
                    "pmca/evil.so",
                    "pmca/evil.pyd",
                    "pmca/__pycache__/evil.py",
                    "sibling_pkg/__init__.py",
                ):
                    stray = copy_root / stray_rel
                    stray.parent.mkdir(parents=True, exist_ok=True)
                    stray.write_bytes(b"stray")
                    try:
                        with self.assertRaises(c.StopTest) as ctx:
                            c.check_pmca()
                        self.assertIn(stray_rel, str(ctx.exception))
                    finally:
                        stray.unlink()
                        if stray.parent.name == "sibling_pkg":
                            stray.parent.rmdir()

                # 2. Modifying PINNED.json (even adding whitespace) is rejected by PINNED_JSON_SHA256
                pj = copy_root / "PINNED.json"
                orig_bytes = pj.read_bytes()
                pj.write_bytes(orig_bytes + b"\n")
                with self.assertRaises(c.StopTest) as ctx_pj:
                    c.check_pmca()
                self.assertIn("PINNED.json", str(ctx_pj.exception))
                pj.write_bytes(orig_bytes)
                self.assertEqual(c.check_pmca(), c.PMCA_COMMIT)

    def test_requirements_hashes_valid_and_setup_command_enforces_binary_hashes(self) -> None:
        req_text = (REPO_ROOT / "requirements.txt").read_text(encoding="utf-8")
        # Join backslash-continued requirement entries and verify every entry has >=1 valid 64-char sha256 hash
        joined = req_text.replace("\\\n", " ")
        entries = [ln.strip() for ln in joined.splitlines() if ln.strip() and not ln.strip().startswith("#")]
        self.assertEqual(len(entries), 6)
        total_hashes = 0
        for entry in entries:
            self.assertIn("==", entry, f"Unpinned requirement: {entry}")
            entry_hashes = re.findall(r"--hash=sha256:([0-9a-f]+)", entry)
            self.assertGreater(len(entry_hashes), 0, f"Missing sha256 hashes on: {entry}")
            for digest in entry_hashes:
                self.assertEqual(len(digest), 64, f"Invalid SHA-256 hash length: {digest}")
            total_hashes += len(entry_hashes)
        self.assertGreaterEqual(total_hashes, 60)

        # Also verify pip's own parser accepts requirements.txt cleanly when pip is available in the interpreter
        try:
            from pip._internal.network.session import PipSession
            from pip._internal.req import parse_requirements
        except ImportError:
            pass
        else:
            reqs = list(parse_requirements(str(REPO_ROOT / "requirements.txt"), session=PipSession()))
            self.assertEqual(len(reqs), 6)
            for req in reqs:
                self.assertGreater(len(req.options.get("hashes", {}).get("sha256", [])), 0)

        setup_cmd = (REPO_ROOT / "setup_and_open_mac.command").read_text(encoding="utf-8")
        self.assertIn("--require-hashes --only-binary=:all:", setup_cmd)


class TestStopPhaseAAndInterruptSafety(unittest.TestCase):
    def test_auth_stop_failure_does_not_print_stop_request_sent(self) -> None:
        c.use_pmca()
        from pmca.usb.driver.generic import GenericUsbException

        class _FailingStopSim(ct1_sim.SimDriver):
            def __init__(self) -> None:
                super().__init__("senser")

            def vendorRequestOut(self, request, value, index, data=b""):
                super().vendorRequestOut(request, value, index, data)
                if (request, value, index) == (1, 0xC800, 0x2855):
                    raise GenericUsbException("USB control write failed")

        sim = _FailingStopSim()
        sess = c.Session("stop_fail_test", write=False, test="CT1")
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            s2.service_session(sess, sim, lambda _cam: None)

        self.assertIs(sess.results["stop_request_sent"], False)
        self.assertNotIn("Stop request sent", buf.getvalue())
        self.assertIn("Stop request failed", buf.getvalue())
        self.assertTrue(any(e.get("kind") == "usb_vendor_out_failed" for e in sess.events))
        self.assertTrue(any(e.get("kind") == "stop_request_failed" for e in sess.events))

        # Succeeding stop DOES print "Stop request sent" and sets stop_request_sent=True
        sim_ok = ct1_sim.SimDriver("senser")
        sess_ok = c.Session("stop_ok_test", write=False, test="CT1")
        buf_ok = io.StringIO()
        with contextlib.redirect_stdout(buf_ok):
            s2.service_session(sess_ok, sim_ok, lambda _cam: None)
        self.assertIs(sess_ok.results["stop_request_sent"], True)
        self.assertIn("Stop request sent", buf_ok.getvalue())

        # CT6 service_session and service_session_multi also detect stop failure
        lib = b"dummy-lib"
        for fn in (
            lambda s, drv: R.service_session(s, drv, lambda _cam: None, lib),
            lambda s, drv: R.service_session_multi(s, drv, lambda _cam, _g: None),
        ):
            sim_ct6_fail = _FailingStopSim()
            sess_ct6 = c.Session("ct6_stop_fail", write=False, test="CT6")
            buf_ct6 = io.StringIO()
            with contextlib.redirect_stdout(buf_ct6):
                fn(sess_ct6, sim_ct6_fail)
            self.assertIs(sess_ct6.results["stop_request_sent"], False)
            self.assertNotIn("Stop request sent", buf_ct6.getvalue())

    def test_phase_a_reraises_guard_refusal_and_emits_battery_pull_on_no_0336(self) -> None:
        c.use_pmca()
        sess = c.Session("phase_a_guard", write=False, test="CT1")
        sim = ct1_sim.SimDriver("msc")
        with (
            mock.patch("pmca.usb.sony.SonySenserAuthDevice.authenticate", side_effect=c.GuardRefusal("blocked")),
            contextlib.redirect_stdout(io.StringIO()),
            self.assertRaises(c.GuardRefusal),
        ):
            s2.phase_a(sess, sim)

        # Early phase_a end + no 054C:0336 -> explicit 10-second battery pull cold boot message
        fake_handle = mock.Mock(idVendor=0x054C, idProduct=0x0DA5)
        fake_msc_dev = mock.Mock()
        fake_msc_dev.getDeviceInfo.return_value = types.SimpleNamespace(manufacturer="Sony", model="DSC")
        fake_msc_ctx = mock.Mock()
        fake_msc_ctx.openDevice.return_value = ct1_sim.SimDriver("msc")

        sess2 = c.Session("phase_a_coldboot", write=False, test="CT1")

        def _early_fail_auth(_self):
            raise RuntimeError("bus drop during phase_a")

        with (
            mock.patch.object(sys, "platform", "linux"),
            mock.patch.object(c, "use_pmca"),
            mock.patch.object(c, "print_pnp", return_value=[]),
            mock.patch.object(s2, "libusb_devices", return_value=([fake_handle], [])),
            mock.patch("pmca.usb.driver.generic.libusb.MscContext", return_value=fake_msc_ctx),
            mock.patch("pmca.usb.MscDevice", return_value=fake_msc_dev),
            mock.patch("pmca.usb.sony.isSonyMscCamera", return_value=True),
            mock.patch("pmca.usb.sony.SonySenserAuthDevice.authenticate", side_effect=_early_fail_auth),
            mock.patch.object(s2, "wait_for_service_device", return_value=None),
            contextlib.redirect_stdout(io.StringIO()),
            self.assertRaises(c.StopTest) as cm,
        ):
            s2.connect(sess2)

        msg = str(cm.exception).lower()
        self.assertIn("10-second battery pull", msg)
        self.assertIn("cold boot", msg)
        self.assertIn("cable replug", msg)

    def test_ct6_keyboard_interrupt_during_upload_runs_remove_and_stop(self) -> None:
        c.use_pmca()
        lib = b"HARDENING-CTRL-C-TEST-LIB"
        sha = c.sha256(lib)
        dev_info = b"<DeviceInfo/>"

        class _CtrlCSim(ct1_sim.SimDriver):
            def __init__(self) -> None:
                super().__init__("senser", rules=R.rules_for(lib, sha))
                self.fs = {"/usr/share/pmbp/DeviceInfo.xml": dev_info}

            def _handle(self, pfunc, body):
                name = c.classify_service_packet(pfunc, body, self.rules)
                st = lambda v: v.to_bytes(4, "little")
                if name == "SET_FILE_PATH":
                    p = body[5:].decode()
                    self._path = p if p.startswith("/tmp/jiritsu") else posixpath.normpath("/tmp/jiritsu/" + p)
                    return 0, st(R.ST_OK)
                path, self._path = self._path, None
                if name == "GET_FILE2":
                    return (0, st(R.ST_OK) + self.fs[path]) if path in self.fs else (0, st(R.ST_NO_FILE))
                if name == "SET_FILE2":
                    # Simulate libJit.so written on camera right before Ctrl+C during dlopen
                    self.fs[path] = body[7:]
                    raise KeyboardInterrupt("user pressed Ctrl+C")
                if name == "FILE_DELETE2":
                    if path in self.fs:
                        del self.fs[path]
                        return 0, st(R.ST_OK)
                    return 0, st(R.ST_REMOVE_FAILED)
                raise AssertionError(name)

        sim = _CtrlCSim()
        saved_sha, saved_known, saved_known_answer = R.LIB_SHA256, R.KNOWN_LIBS, R.known_answer
        R.LIB_SHA256 = sha
        R.KNOWN_LIBS = {sha: "ctrlc_test"}

        def _fake_known_answer(session, camera):
            there, data = R.read(camera, R.KNOWN_PATH)
            assert there and data == dev_info

        R.known_answer = _fake_known_answer
        try:
            with tempfile.TemporaryDirectory() as td:
                sess = c.Session("ctrlc_test", write=True, root=td, test="CT6")
                with (
                    contextlib.redirect_stdout(io.StringIO()),
                    self.assertRaises(KeyboardInterrupt),
                ):
                    with sess:
                        R.service_session(sess, sim, lambda cam: R.body_run(sess, cam, lib), lib)

                self.assertEqual(sess.status, "failed")
                self.assertTrue(sess.results["ct6"].get("interrupted"))
                self.assertIs(sess.results["ct6"].get("library_on_camera_after"), False)
                self.assertNotIn(R.LIB_PATH.decode(), sim.fs)
                self.assertEqual(sim.vendor_requests[-1][:3], (1, 0xC800, 0x2855))
                self.assertIs(sess.results.get("stop_request_sent"), True)
                self.assertIn("FILE_DELETE2", R.sent(sess))
                self.assertTrue(any(e.get("kind") == "interrupted" for e in sess.events))
                manifest = json.loads((sess.dir / "manifest.json").read_text(encoding="utf-8"))
                self.assertEqual(manifest["status"], "failed")
                self.assertIn("KeyboardInterrupt", manifest["error"])
        finally:
            R.LIB_SHA256, R.KNOWN_LIBS, R.known_answer = saved_sha, saved_known, saved_known_answer

    def test_session_exit_and_standalone_cli_exit_codes(self) -> None:
        # Default Session preserves StopTest suppression for studio_step_run.py compatibility
        stopped_reason = None
        with contextlib.redirect_stdout(io.StringIO()):
            with c.Session("compat_stop", write=False, test="CT6") as sess:
                try:
                    raise c.StopTest("expected stop")
                except c.StopTest as exc:
                    stopped_reason = str(exc)
                    raise
        self.assertEqual(stopped_reason, "expected stop")
        self.assertEqual(sess.status, "stopped")

        # Opt-in raise_on_stop=True propagates StopTest
        with contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(c.StopTest):
                with c.Session("opt_in_stop", write=False, test="CT6", raise_on_stop=True) as sess_opt:
                    raise c.StopTest("propagate me")
        self.assertEqual(sess_opt.status, "stopped")

        # Standalone ct1_stage2_service.main() exits non-zero on stopped session
        real_sess = c.Session("stage2_service", write=False)
        with (
            mock.patch.object(sys, "argv", ["ct1_stage2_service.py", "--go", "--firmware-shown", c.EXPECTED_FIRMWARE]),
            mock.patch.object(s2, "live", side_effect=c.StopTest("no camera")),
            mock.patch.object(c, "Session", return_value=real_sess),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            with self.assertRaises(SystemExit) as cm_s2:
                s2.main()
        self.assertEqual(cm_s2.exception.code, 1)
        self.assertEqual(real_sess.status, "stopped")

        # Standalone ct6_level1_run.main() exits non-zero on stopped session
        fake_lib = b"fake-lib"
        fake_sha = c.sha256(fake_lib)
        fake_ct6_sess = c.Session("level1_run", write=False, test="CT6")
        with (
            mock.patch.object(
                sys,
                "argv",
                ["ct6_level1_run.py", "--go", "--firmware-shown", c.EXPECTED_FIRMWARE, "--library-sha256", fake_sha],
            ),
            mock.patch.object(R, "library", return_value=fake_lib),
            mock.patch.object(R, "refusals", return_value=[]),
            mock.patch.object(R, "selftest", return_value=[]),
            mock.patch.object(s2, "connect", side_effect=c.StopTest("no camera")),
            mock.patch.object(c, "print_pnp", return_value=[]),
            mock.patch("time.sleep"),
            mock.patch.object(c, "Session", return_value=fake_ct6_sess),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            saved_sha = R.LIB_SHA256
            try:
                with self.assertRaises(SystemExit) as cm_ct6:
                    # main() overwrites R.LIB_SHA256 from LIBS[1], so patch LIBS[1]
                    with mock.patch.dict(R.LIBS, {1: ("libJit_level1.so", fake_sha)}):
                        R.main()
            finally:
                R.LIB_SHA256 = saved_sha
        self.assertEqual(cm_ct6.exception.code, 1)
        self.assertEqual(fake_ct6_sess.status, "stopped")


class TestMacosResetUnmountAndAutoMount(unittest.TestCase):
    def test_first_msc_contact_retries_with_bomsr_and_clear_halt_on_macos(self) -> None:
        c.use_pmca()
        from pmca.usb.driver.generic import GenericUsbException

        class _FakeBackend:
            def __init__(self) -> None:
                self.ctrl_calls: list[tuple[int, int, int]] = []
                self.clear_halt_calls: list[int] = []

            def classInterfaceRequestOut(self, req: int, val: int, idx: int, data: bytes = b"") -> None:
                self.ctrl_calls.append((req, val, idx))

            def clearHalt(self, ep: int) -> None:
                self.clear_halt_calls.append(ep)

        inner = types.SimpleNamespace(backend=_FakeBackend(), epIn=[0x81], epOut=[0x02])
        expected_info = types.SimpleNamespace(manufacturer="Sony", model="DSC")

        # 1. Succeeds on 2nd retry after two GenericUsbException failures
        calls = {"n": 0}

        def _flaky_info():
            calls["n"] += 1
            if calls["n"] <= 2:
                raise GenericUsbException("MSC timeout")
            return expected_info

        fake_msc_dev = mock.Mock()
        fake_msc_dev.getDeviceInfo.side_effect = _flaky_info
        sess = c.Session("msc_retry_ok", write=False, test="CT1")
        with (
            mock.patch.object(sys, "platform", "darwin"),
            mock.patch("pmca.usb.MscDevice", return_value=fake_msc_dev),
            mock.patch("time.sleep") as mock_sleep,
            contextlib.redirect_stdout(io.StringIO()),
        ):
            info = s2.first_msc_contact(sess, inner)

        self.assertIs(info, expected_info)
        self.assertEqual(calls["n"], 3)
        self.assertEqual(inner.backend.ctrl_calls, [(0xFF, 0, 0), (0xFF, 0, 0)])
        self.assertEqual(inner.backend.clear_halt_calls, [0x81, 0x02, 0x81, 0x02])
        self.assertEqual(mock_sleep.call_args_list, [mock.call(2), mock.call(2)])

        # 2. Exhausts all 3 retry attempts and re-raises
        inner2 = types.SimpleNamespace(backend=_FakeBackend(), epIn=[0x81], epOut=[0x02])
        fake_msc_fail = mock.Mock()
        fake_msc_fail.getDeviceInfo.side_effect = GenericUsbException("persistent stall")
        sess_fail = c.Session("msc_retry_fail", write=False, test="CT1")
        with (
            mock.patch.object(sys, "platform", "darwin"),
            mock.patch("pmca.usb.MscDevice", return_value=fake_msc_fail),
            mock.patch("time.sleep") as mock_sleep2,
            contextlib.redirect_stdout(io.StringIO()),
            self.assertRaises(GenericUsbException),
        ):
            s2.first_msc_contact(sess_fail, inner2)

        self.assertEqual(fake_msc_fail.getDeviceInfo.call_count, 4)
        self.assertEqual(len(inner2.backend.ctrl_calls), 3)
        self.assertEqual(mock_sleep2.call_args_list, [mock.call(2), mock.call(2), mock.call(2)])

        # 3. TimeoutError on darwin also triggers BOMSR + clear_halt + retry; non-darwin does not retry
        inner3 = types.SimpleNamespace(backend=_FakeBackend(), epIn=[0x81], epOut=[0x02])
        to_calls = {"n": 0}

        def _timeout_once():
            to_calls["n"] += 1
            if to_calls["n"] == 1:
                raise TimeoutError("timed out")
            return expected_info

        fake_msc_to = mock.Mock()
        fake_msc_to.getDeviceInfo.side_effect = _timeout_once
        with (
            mock.patch.object(sys, "platform", "darwin"),
            mock.patch("pmca.usb.MscDevice", return_value=fake_msc_to),
            mock.patch("time.sleep"),
            contextlib.redirect_stdout(io.StringIO()),
        ):
            self.assertIs(s2.first_msc_contact(c.Session("msc_to", write=False), inner3), expected_info)
        self.assertEqual(inner3.backend.ctrl_calls, [(0xFF, 0, 0)])

        inner_win = types.SimpleNamespace(backend=_FakeBackend(), epIn=[0x81], epOut=[0x02])
        fake_msc_win = mock.Mock()
        fake_msc_win.getDeviceInfo.side_effect = GenericUsbException("win err")
        with (
            mock.patch.object(sys, "platform", "win32"),
            mock.patch("pmca.usb.MscDevice", return_value=fake_msc_win),
            self.assertRaises(GenericUsbException),
        ):
            s2.first_msc_contact(c.Session("msc_win", write=False), inner_win)
        self.assertEqual(inner_win.backend.ctrl_calls, [])

    def test_unmount_sony_disks_runs_mdutil_off_and_retries_when_root(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            vols_root = Path(td) / "Volumes"
            sony_vol = vols_root / "Untitled"
            (sony_vol / "PRIVATE" / "M4ROOT").mkdir(parents=True)
            other_vol = vols_root / "Macintosh HD"
            other_vol.mkdir(parents=True)

            ioreg_rows = [{"instance_id": "USB 054C:0DA5 at 0x01000000", "class": "8", "name": "DSC",
                           "service": "IOUSBMassStorage", "status": None, "disks": ["disk99"]}]

            run_calls: list[list[str]] = []

            def _fake_run(cmd, **_kwargs):
                run_calls.append(list(cmd))
                if cmd[:2] == ["diskutil", "unmountDisk"]:
                    if sum(1 for c_ in run_calls if c_[:2] == ["diskutil", "unmountDisk"]) == 1:
                        return subprocess.CompletedProcess(cmd, 1, "", "Volume Untitled on disk99 failed to unmount")
                    return subprocess.CompletedProcess(cmd, 0, "Unmount of all volumes on disk99 was successful", "")
                if cmd[:3] == ["mdutil", "-i", "off"]:
                    return subprocess.CompletedProcess(cmd, 0, "Indexing disabled.", "")
                raise AssertionError(cmd)

            sess = c.Session("unmount_ok", write=False, test="CT1")
            with (
                mock.patch.object(sys, "platform", "darwin"),
                mock.patch.object(c, "VOLUMES_ROOT", vols_root),
                mock.patch.object(c, "ioreg_sony_devices", return_value=ioreg_rows),
                mock.patch("os.geteuid", return_value=0),
                mock.patch("subprocess.run", side_effect=_fake_run),
                mock.patch("time.sleep") as mock_sleep,
                contextlib.redirect_stdout(io.StringIO()),
            ):
                c.unmount_sony_disks(sess)

            self.assertEqual(
                run_calls,
                [
                    ["diskutil", "unmountDisk", "/dev/disk99"],
                    ["mdutil", "-i", "off", str(sony_vol)],
                    ["diskutil", "unmountDisk", "/dev/disk99"],
                ],
            )
            mock_sleep.assert_called_once_with(2)
            self.assertTrue(any(e.get("kind") == "mdutil_off" for e in sess.events))

            # When euid != 0, mdutil is NOT invoked and StopTest is raised
            run_calls_nonroot: list[list[str]] = []

            def _fail_diskutil(cmd, **_kwargs):
                run_calls_nonroot.append(list(cmd))
                return subprocess.CompletedProcess(cmd, 1, "", "busy")

            sess_nonroot = c.Session("unmount_nonroot", write=False, test="CT1")
            with (
                mock.patch.object(sys, "platform", "darwin"),
                mock.patch.object(c, "VOLUMES_ROOT", vols_root),
                mock.patch.object(c, "ioreg_sony_devices", return_value=ioreg_rows),
                mock.patch("os.geteuid", return_value=501),
                mock.patch("subprocess.run", side_effect=_fail_diskutil),
                self.assertRaises(c.StopTest),
            ):
                c.unmount_sony_disks(sess_nonroot)

            self.assertEqual(run_calls_nonroot, [["diskutil", "unmountDisk", "/dev/disk99"]])

            # When root and retry also fails, raises StopTest after exactly 1 retry
            run_calls_still_fail: list[list[str]] = []

            def _still_fail(cmd, **_kwargs):
                run_calls_still_fail.append(list(cmd))
                if cmd[:2] == ["diskutil", "unmountDisk"]:
                    return subprocess.CompletedProcess(cmd, 1, "", "still busy")
                return subprocess.CompletedProcess(cmd, 0, "", "")

            sess_fail2 = c.Session("unmount_still_fail", write=False, test="CT1")
            with (
                mock.patch.object(sys, "platform", "darwin"),
                mock.patch.object(c, "VOLUMES_ROOT", vols_root),
                mock.patch.object(c, "ioreg_sony_devices", return_value=ioreg_rows),
                mock.patch("os.geteuid", return_value=0),
                mock.patch("subprocess.run", side_effect=_still_fail),
                mock.patch("time.sleep"),
                self.assertRaises(c.StopTest),
            ):
                c.unmount_sony_disks(sess_fail2)

            self.assertEqual(
                run_calls_still_fail,
                [
                    ["diskutil", "unmountDisk", "/dev/disk99"],
                    ["mdutil", "-i", "off", str(sony_vol)],
                    ["diskutil", "unmountDisk", "/dev/disk99"],
                ],
            )

    def test_ct6_auto_mounts_on_0x10000004_when_guard_permits_and_unmounts_in_finally(self) -> None:
        c.use_pmca()
        # Earlier tests in unittest discover may call studio_step_run.use(), which
        # monkey-patches R.known_answer in-place. Reload ct6_level1_run cleanly and
        # restore prior attributes afterward.
        prev_attrs = {
            name: getattr(R, name)
            for name in ("LEVEL", "DESIGN", "LIB", "LIB_SHA256", "KNOWN_LIBS",
                         "known_answer", "check_result", "run_helper", "make_sim")
        }
        importlib.reload(R)
        lib = b"HARDENING-AUTOMOUNT-LIB"
        sha = c.sha256(lib)
        dev_info = b"<DeviceInfo>6.02</DeviceInfo>"
        result_bytes = b"readcheck 1 level 1\neuid 0\n== done, bytes written before this line: 30\n"

        class _MountSim(ct1_sim.SimDriver):
            def __init__(self, allow_mount: bool, sticky_unmounted: bool = False) -> None:
                super().__init__("senser", rules=R.rules_for(lib, sha, allow_mount=allow_mount))
                self.fs = {"/usr/share/pmbp/DeviceInfo.xml": dev_info}
                self.mounted = False
                self.sticky_unmounted = sticky_unmounted
                self.mount_calls: list[bytes] = []

            def _handle(self, pfunc, body):
                name = c.classify_service_packet(pfunc, body, self.rules)
                st = lambda v: v.to_bytes(4, "little")
                if name == "JIRITSU_MOUNT":
                    payload = bytes(body[4:])
                    self.mount_calls.append(payload)
                    if payload == R.MOUNT_WORK_AREA and not self.sticky_unmounted:
                        self.mounted = True
                    elif payload == R.UNMOUNT_WORK_AREA:
                        self.mounted = False
                    return 0, st(R.ST_OK)
                if name == "SET_FILE_PATH":
                    p = body[5:].decode()
                    self._path = p if p.startswith("/tmp/jiritsu") else posixpath.normpath("/tmp/jiritsu/" + p)
                    return 0, st(R.ST_OK)
                path, self._path = self._path, None
                if not self.mounted:
                    return 0, st(R.WORK_AREA_UNMOUNTED)
                if name == "GET_FILE2":
                    return (0, st(R.ST_OK) + self.fs[path]) if path in self.fs else (0, st(R.ST_NO_FILE))
                if name == "SET_FILE2":
                    self.fs[path] = body[7:]
                    self.fs["/tmp_wbshd/readcheck_result.txt"] = result_bytes
                    return 0, st(R.ST_OK)
                if name == "FILE_DELETE2":
                    del self.fs[path]
                    return 0, st(R.ST_OK)
                raise AssertionError(name)

        saved_sha, saved_known, saved_extract = R.LIB_SHA256, R.KNOWN_LIBS, R.known_answer
        R.LIB_SHA256 = sha
        R.KNOWN_LIBS = {sha: "automount_test"}
        try:
            with tempfile.TemporaryDirectory() as td:
                fake_ext = Path(td) / "ext"
                known_target = fake_ext / R.KNOWN_FILE
                known_target.parent.mkdir(parents=True)
                known_target.write_bytes(dev_info)

                with mock.patch.object(c, "EXTRACTED", fake_ext):
                    # 1. allow_mount=True, not pre-mounted -> auto-mounts on 0x10000004, succeeds, unmounts in finally
                    sim_ok = _MountSim(allow_mount=True)
                    sess_ok = c.Session("automount_ok", write=False, test="CT6")
                    with contextlib.redirect_stdout(io.StringIO()):
                        R.service_session(
                            sess_ok,
                            sim_ok,
                            lambda cam: R.body_run(sess_ok, cam, lib),
                            lib,
                            allow_mount=True,
                        )
                    self.assertEqual(sim_ok.mount_calls, [R.MOUNT_WORK_AREA, R.UNMOUNT_WORK_AREA])
                    self.assertFalse(sim_ok.mounted)
                    self.assertTrue(any(e.get("kind") == "auto_mount_on_0x10000004" for e in sess_ok.events))

                    # 2. allow_mount=False -> guard forbids JIRITSU_MOUNT -> stops without mounting
                    sim_no = _MountSim(allow_mount=False)
                    sess_no = c.Session("automount_forbidden", write=False, test="CT6")
                    with (
                        contextlib.redirect_stdout(io.StringIO()),
                        self.assertRaises(c.StopTest) as cm_no,
                    ):
                        R.service_session(
                            sess_no,
                            sim_no,
                            lambda cam: R.body_run(sess_no, cam, lib),
                            lib,
                            allow_mount=False,
                        )
                    self.assertIn("0x10000004", str(cm_no.exception))
                    self.assertEqual(sim_no.mount_calls, [])

                    # 3. One-shot only: if still 0x10000004 after mount, stops and still unmounts in finally
                    sim_sticky = _MountSim(allow_mount=True, sticky_unmounted=True)
                    sess_sticky = c.Session("automount_sticky", write=False, test="CT6")
                    with (
                        contextlib.redirect_stdout(io.StringIO()),
                        self.assertRaises(c.StopTest) as cm_sticky,
                    ):
                        R.service_session(
                            sess_sticky,
                            sim_sticky,
                            lambda cam: R.body_run(sess_sticky, cam, lib),
                            lib,
                            allow_mount=True,
                        )
                    self.assertIn("0x10000004", str(cm_sticky.exception))
                    self.assertEqual(sim_sticky.mount_calls, [R.MOUNT_WORK_AREA, R.UNMOUNT_WORK_AREA])
        finally:
            for name, val in prev_attrs.items():
                setattr(R, name, val)

    def test_bionz_xr_lazy_jiritsu_mount_fallback_and_failure_paths(self) -> None:
        import studio_step_run as ssr  # noqa: E402

        # 1. Verify mount modes across all bodies
        for bid in ("zve1_202", "a7s3_501", "fx3_702", "fx3a_200", "fx3a_202", "fx30_601", "a6700_200", "a7iv_602"):
            self.assertEqual(ssr._body_mount_mode(bid), "fallback")
            self.assertTrue(ssr._body_allow_mount(bid))
            self.assertFalse(ssr._body_proactive_mount(bid))
        for bid in ("a7c_203", "zve10_203"):
            self.assertEqual(ssr._body_mount_mode(bid), "always")
            self.assertTrue(ssr._body_allow_mount(bid))
            self.assertTrue(ssr._body_proactive_mount(bid))

        kit_dir, man = ssr.load_body_manifest("zve1_202")
        check_entry = man["readonly"]["check"]
        lib_bytes = (kit_dir / check_entry["file"]).read_bytes()
        lib_sha = check_entry["sha256"]
        result_paths = ssr._body_result_paths("zve1_202", ["check"])

        # 2. Pre-mounted ZV-E1 batch run sends zero JIRITSU_MOUNT packets
        sim_pre = ssr.make_sim_multi({"check": lib_bytes}, body_id="zve1_202")
        with contextlib.redirect_stdout(io.StringIO()):
            res_pre = ssr.run_batch_single_session(
                "zve1_202",
                ["check"],
                "2.02",
                writes_memory=False,
                express=True,
                sim_driver=sim_pre,
                settle_seconds=0.0,
            )
        self.assertTrue(res_pre["ok"])
        self.assertEqual(sim_pre.mount_calls, [])
        self.assertEqual(sim_pre.loads, 1)

        # 3. Unmounted ZV-E1 batch run auto-mounts on 0x10000004, completes, and unmounts in finally
        sim_unmounted = ssr.make_sim_multi({"check": lib_bytes}, body_id="zve1_202", start_unmounted=True)
        with contextlib.redirect_stdout(io.StringIO()):
            res_unmounted = ssr.run_batch_single_session(
                "zve1_202",
                ["check"],
                "2.02",
                writes_memory=False,
                express=True,
                sim_driver=sim_unmounted,
                settle_seconds=0.0,
            )
        self.assertTrue(res_unmounted["ok"])
        self.assertEqual(sim_unmounted.mount_calls, [R.MOUNT_WORK_AREA, R.UNMOUNT_WORK_AREA])
        self.assertFalse(sim_unmounted.mounted)
        self.assertEqual(sim_unmounted.loads, 1)
        self.assertNotIn(R.LIB_PATH.decode(), sim_unmounted.fs)

        # 4. Unmounted ZV-E1 where JIRITSU_MOUNT itself fails (0x10000004 / 0x1000000D) stops cleanly with no bogus unmount
        for fail_code, expected_text in (
            (0x10000004, "service partition /tmp/jiritsu did not mount"),
            (0x1000000D, "service partition mountpoint create failed"),
        ):
            sim_fail = ssr.make_sim_multi(
                {"check": lib_bytes},
                body_id="zve1_202",
                start_unmounted=True,
                mount_fail_status=fail_code,
            )
            with contextlib.redirect_stdout(io.StringIO()):
                res_fail = ssr.run_batch_single_session(
                    "zve1_202",
                    ["check"],
                    "2.02",
                    writes_memory=False,
                    express=True,
                    sim_driver=sim_fail,
                    settle_seconds=0.0,
                )
            self.assertFalse(res_fail["ok"])
            msg = str(res_fail.get("stopped") or "")
            self.assertIn("Jiritsu MOUNT failed", msg)
            self.assertIn(expected_text, msg)
            self.assertEqual(sim_fail.loads, 0)
            self.assertEqual(sim_fail.mount_calls, [R.MOUNT_WORK_AREA])

        # 5. Unmounted ZV-E1 single-step body_remove_only auto-mounts, removes leftover libJit.so, and unmounts
        prev_ssr = {
            name: getattr(ssr, name)
            for name in (
                "CURRENT_BODY", "CURRENT_WHICH", "CURRENT_KIT_DIR",
                "CURRENT_MANIFEST", "CURRENT_EXPECTED", "CURRENT_WRITE_STEPS",
            )
        }
        prev_r = {
            name: getattr(R, name)
            for name in (
                "LEVEL", "DESIGN", "LIB", "LIB_SHA256", "KNOWN_LIBS",
                "check_result", "known_answer", "run_helper", "make_sim",
            )
        }
        prev_c = {
            name: getattr(c, name)
            for name in ("EXPECTED_FIRMWARE", "PRIVATE_ROOT")
        }
        try:
            ssr.use("zve1_202", "check")
            c.use_pmca()
            sess_rm = c.Session("zve1_lazy_remove_only", write=False, test="CT6")
            sim_rm = ssr.make_sim(
                lib_bytes,
                files={R.LIB_PATH.decode(): lib_bytes},
                allow_mount=True,
                start_unmounted=True,
                result_paths=result_paths,
            )
            with contextlib.redirect_stdout(io.StringIO()):
                R.service_session(
                    sess_rm,
                    sim_rm,
                    lambda cam: ssr.body_remove_only(sess_rm, cam, lib_bytes),
                    lib_bytes,
                    allow_mount=True,
                    result_paths=result_paths,
                )
            self.assertEqual(sim_rm.mount_calls, [R.MOUNT_WORK_AREA, R.UNMOUNT_WORK_AREA])
            self.assertFalse(sim_rm.mounted)
            self.assertNotIn(R.LIB_PATH.decode(), sim_rm.fs)
            self.assertTrue(any(e.get("kind") == "auto_mount_on_0x10000004" for e in sess_rm.events))
        finally:
            for name, val in prev_ssr.items():
                setattr(ssr, name, val)
            for name, val in prev_r.items():
                setattr(R, name, val)
            for name, val in prev_c.items():
                setattr(c, name, val)

        # 6. Guard refusals for zve1_202 still reject memory-card mount, invalid payloads, and format
        ssr._check_batch_guard_refusals(lib_bytes, lib_sha, allow_mount=True, result_paths=result_paths)


class TestWindowsEolListerStopAndMacOs27Hardening(unittest.TestCase):
    def test_gitattributes_and_pinned_json_crlf_diagnostics(self) -> None:
        ga = (REPO_ROOT / ".gitattributes").read_text(encoding="utf-8")
        self.assertIn("*.json text eol=lf", ga)
        self.assertIn("*.py text eol=lf", ga)
        self.assertIn("transport/third_party/sony-pmca-re/PINNED.json text eol=lf", ga)
        self.assertIn("transport/third_party/sony-pmca-re/pmca/** -text", ga)
        self.assertIn("kits/*/DeviceInfo.xml -text", ga)

        with tempfile.TemporaryDirectory() as td:
            copy_root = Path(td) / "sony-pmca-re"
            shutil.copytree(c.PMCA_ROOT, copy_root)

            with mock.patch.object(c, "PMCA_ROOT", copy_root):
                # 1. CRLF-converted PINNED.json still raises StopTest with exact prefix + CRLF recovery guidance
                pj = copy_root / "PINNED.json"
                orig_pj = pj.read_bytes()
                self.assertNotIn(b"\r\n", orig_pj)
                pj.write_bytes(orig_pj.replace(b"\n", b"\r\n"))
                with self.assertRaises(c.StopTest) as cm_pj:
                    c.check_pmca()
                msg_pj = str(cm_pj.exception)
                self.assertIn("PMCA-RE PINNED.json is missing or modified", msg_pj)
                self.assertIn("CRLF", msg_pj)
                self.assertIn("core.autocrlf", msg_pj)
                pj.write_bytes(orig_pj)
                self.assertEqual(c.check_pmca(), c.PMCA_COMMIT)

                # 2. LF-converted vendored pmca file (originally CRLF) gives line-ending mismatch guidance
                sony_py = copy_root / "pmca" / "usb" / "sony.py"
                orig_sony = sony_py.read_bytes()
                self.assertIn(b"\r\n", orig_sony)
                sony_py.write_bytes(orig_sony.replace(b"\r\n", b"\n"))
                with self.assertRaises(c.StopTest) as cm_py:
                    c.check_pmca()
                msg_py = str(cm_py.exception)
                self.assertIn("PMCA-RE file pmca/usb/sony.py is missing or modified", msg_py)
                self.assertIn("line-ending mismatch", msg_py)
                sony_py.write_bytes(orig_sony)
                self.assertEqual(c.check_pmca(), c.PMCA_COMMIT)

    def test_live_apply_lister_stderr_fails_fast_instead_of_spinning(self) -> None:
        import studio_live_apply as sla

        # 1. ct1_stage2_service.py --list exits 1 and writes StopTest to stderr (e.g., PINNED.json CRLF)
        err_buf = io.StringIO()
        with (
            mock.patch.object(sys, "argv", ["ct1_stage2_service.py", "--list"]),
            mock.patch.object(c, "use_pmca", side_effect=c.StopTest("PMCA-RE PINNED.json is missing or modified (CRLF)")),
            contextlib.redirect_stderr(err_buf),
            self.assertRaises(SystemExit) as cm_list,
        ):
            s2.main()
        self.assertEqual(cm_list.exception.code, 1)
        self.assertIn("PINNED.json", err_buf.getvalue())

        # 2. studio_live_apply.usb_state() & wait_for_drive() raise ListerError immediately without sleeping
        fake_proc = subprocess.CompletedProcess(
            args=["python", "-I", "-B", "ct1_stage2_service.py", "--list"],
            returncode=1,
            stdout="",
            stderr="PMCA-RE PINNED.json is missing or modified (detected Windows CRLF line endings)\n",
        )
        with (
            mock.patch.object(sla.subprocess, "run", return_value=fake_proc),
            mock.patch.object(sla.time, "sleep") as m_sleep,
        ):
            with self.assertRaises(sla.ListerError) as cm_state:
                sla.usb_state()
            self.assertIn("PINNED.json", cm_state.exception.message)
            self.assertIn("CRLF", cm_state.exception.message)

            out_wait = io.StringIO()
            with contextlib.redirect_stdout(out_wait), self.assertRaises(sla.ListerError) as cm_wait:
                sla.wait_for_drive("zve10_203", first=True, timeout=60, step_index=1, step_id="check")
            self.assertEqual(cm_wait.exception.step_index, 1)
            self.assertEqual(cm_wait.exception.step_id, "check")
            self.assertNotIn("Waiting for the camera", out_wait.getvalue())
            self.assertEqual(m_sleep.call_count, 0)

        # 3. studio_live_apply.main() surfaces stderr, emits JSON error event, and exits 1 cleanly
        with tempfile.TemporaryDirectory() as td:
            out_main = io.StringIO()
            err_main = io.StringIO()
            with (
                mock.patch.object(sla.subprocess, "run", return_value=fake_proc),
                contextlib.redirect_stdout(out_main),
                contextlib.redirect_stderr(err_main),
            ):
                rc = sla.main([
                    "--body", "zve10_203",
                    "preflight",
                    "--session-dir", td,
                    "--firmware-confirmed", "2.03",
                    "--json-events",
                ])
            self.assertEqual(rc, 1)
            self.assertIn("PINNED.json", err_main.getvalue())
            self.assertIn("CRLF", err_main.getvalue())
            self.assertNotIn("Waiting for the camera", out_main.getvalue())
            events = [
                json.loads(line[len("@OG_EVENT "):])
                for line in out_main.getvalue().splitlines()
                if line.startswith("@OG_EVENT ")
            ]
            err_events = [e for e in events if e.get("type") == "error"]
            self.assertEqual(len(err_events), 1, events)
            self.assertIn("PINNED.json", err_events[0]["message"])

    def test_bare_generic_usb_exception_on_libusb0_stop_is_clarified(self) -> None:
        c.use_pmca()
        from pmca.usb.driver.generic import GenericUsbException

        class _BareDisconnectStopSim(ct1_sim.SimDriver):
            def __init__(self) -> None:
                super().__init__("senser")

            def vendorRequestOut(self, request, value, index, data=b""):
                super().vendorRequestOut(request, value, index, data)
                if (request, value, index) == (1, 0xC800, 0x2855):
                    raise GenericUsbException()

        # Windows libusb0 backend
        sess0 = c.Session("stop_bare_libusb0", write=False, test="CT1")
        sess0.results["libusb_backend"] = "usb.backend.libusb0"
        buf0 = io.StringIO()
        with contextlib.redirect_stdout(buf0):
            s2.service_session(sess0, _BareDisconnectStopSim(), lambda _cam: None)
        out0 = buf0.getvalue()
        self.assertIs(sess0.results["stop_request_sent"], False)
        self.assertNotIn("Stop request sent", out0)
        self.assertNotIn("GenericUsbException: )", out0)
        self.assertIn("Stop request failed (GenericUsbException", out0)
        self.assertIn("libusb0", out0)
        self.assertIn("Mass Storage", out0)
        stop_ev0 = [e for e in sess0.events if e.get("kind") == "stop_request_failed"]
        self.assertEqual(len(stop_ev0), 1)
        self.assertIs(stop_ev0[0].get("likely_disconnect"), True)
        self.assertEqual(stop_ev0[0].get("error"), "GenericUsbException")

        # Non-libusb0 backend
        sess1 = c.Session("stop_bare_libusb1", write=False, test="CT1")
        sess1.results["libusb_backend"] = "usb.backend.libusb1"
        buf1 = io.StringIO()
        with contextlib.redirect_stdout(buf1):
            s2.service_session(sess1, _BareDisconnectStopSim(), lambda _cam: None)
        out1 = buf1.getvalue()
        self.assertIs(sess1.results["stop_request_sent"], False)
        self.assertNotIn("Stop request sent", out1)
        self.assertIn("Stop request failed (GenericUsbException", out1)
        self.assertNotIn("libusb0", out1)
        self.assertIn("Mass Storage", out1)

    def test_macos_takeover_detects_silent_kernel_driver_active_and_notimplemented(self) -> None:
        class _FakeUSBError(Exception):
            pass

        class _FakeDev:
            def __init__(self, active_result: Any) -> None:
                self._active_result = active_result
                self.checked_ifaces: list[int] = []
                self.events: list[str] = []

            def is_kernel_driver_active(self, iface: int) -> bool:
                self.checked_ifaces.append(iface)
                self.events.append("verify")
                if isinstance(self._active_result, BaseException):
                    raise self._active_result
                return bool(self._active_result)

        class _FakeDriver:
            def __init__(self, dev: Any) -> None:
                self.backend = types.SimpleNamespace(dev=dev)
                self.reset_calls = 0

            def reset(self) -> None:
                self.reset_calls += 1

        fake_usb_core = types.ModuleType("usb.core")
        fake_usb_core.USBError = _FakeUSBError
        fake_usb_util = types.ModuleType("usb.util")
        claim_calls = {"n": 0}
        release_calls = {"n": 0}
        hook_state: dict[str, Any] = {"claim_error": None, "release_error": None}

        def _claim(dev: Any, iface: int) -> None:
            claim_calls["n"] += 1
            dev.events.append("claim")
            if hook_state["claim_error"] is not None:
                raise hook_state["claim_error"]

        def _release(dev: Any, iface: int) -> None:
            release_calls["n"] += 1
            dev.events.append("release")
            if hook_state["release_error"] is not None:
                raise hook_state["release_error"]

        fake_usb_util.claim_interface = _claim
        fake_usb_util.release_interface = _release
        fake_usb_util.dispose_resources = lambda dev: None
        fake_usb_pkg = types.ModuleType("usb")
        fake_usb_pkg.core = fake_usb_core
        fake_usb_pkg.util = fake_usb_util

        with (
            mock.patch.dict(
                sys.modules,
                {"usb": fake_usb_pkg, "usb.core": fake_usb_core, "usb.util": fake_usb_util},
            ),
            mock.patch("os.geteuid", return_value=0),
            mock.patch.object(c, "unmount_sony_disks"),
            mock.patch.object(c, "ioreg_sony_devices", return_value=[{"service": "none"}]),
            mock.patch("time.sleep"),
        ):
            # 1. Silent detach no-op (macOS 27.2 non-Terminal): stops immediately without claiming or saying released
            dev_active = _FakeDev(True)
            sess_active = c.Session("macos27_active", write=False, test="CT1")
            buf_active = io.StringIO()
            with contextlib.redirect_stdout(buf_active), self.assertRaises(c.StopTest) as cm_active:
                s2.take_over_from_macos(sess_active, _FakeDriver(dev_active))
            msg_active = str(cm_active.exception)
            self.assertEqual(dev_active.checked_ifaces, [0])
            self.assertEqual(claim_calls["n"], 0)
            self.assertEqual(release_calls["n"], 0)
            self.assertNotIn("macOS let go of the camera", buf_active.getvalue())
            self.assertIn("macOS 27+", msg_active)
            self.assertIn("Terminal.app", msg_active)
            self.assertIn("Use Terminal Instead", msg_active)
            self.assertIn("Removable Volumes", msg_active)
            self.assertIn("Nothing was sent", msg_active)
            self.assertTrue(
                any(e.get("kind") == "macos_detach_still_active" and e.get("interface") == 0 for e in sess_active.events)
            )

            # 2. Clean detach (is_kernel_driver_active(0) == False): probes claim+release in order and reports release
            dev_ok = _FakeDev(False)
            sess_ok = c.Session("macos27_ok", write=False, test="CT1")
            buf_ok = io.StringIO()
            drv_ok = _FakeDriver(dev_ok)
            with contextlib.redirect_stdout(buf_ok):
                ret_ok = s2.take_over_from_macos(sess_ok, drv_ok)
            self.assertIs(ret_ok, drv_ok)
            self.assertEqual(dev_ok.checked_ifaces, [0])
            self.assertEqual(dev_ok.events, ["verify", "claim", "release"])
            self.assertEqual(claim_calls["n"], 1)
            self.assertEqual(release_calls["n"], 1)
            self.assertIn("macOS let go of the camera", buf_ok.getvalue())

            # 3. NotImplementedError from is_kernel_driver_active: falls through to claim_interface + release_interface
            dev_ni = _FakeDev(NotImplementedError("unsupported"))
            sess_ni = c.Session("macos27_ni", write=False, test="CT1")
            buf_ni = io.StringIO()
            with contextlib.redirect_stdout(buf_ni):
                s2.take_over_from_macos(sess_ni, _FakeDriver(dev_ni))
            self.assertEqual(claim_calls["n"], 2)
            self.assertEqual(release_calls["n"], 2)
            self.assertIn("macOS let go of the camera", buf_ni.getvalue())

            # 4. USBError during is_kernel_driver_active: logs macos_detach_check_failed and stops cleanly
            dev_err = _FakeDev(_FakeUSBError("access denied"))
            sess_err = c.Session("macos27_err", write=False, test="CT1")
            buf_err = io.StringIO()
            with contextlib.redirect_stdout(buf_err), self.assertRaises(c.StopTest) as cm_err:
                s2.take_over_from_macos(sess_err, _FakeDriver(dev_err))
            self.assertEqual(claim_calls["n"], 2)
            self.assertEqual(release_calls["n"], 2)
            self.assertNotIn("macOS let go of the camera", buf_err.getvalue())
            self.assertIn("Terminal.app", str(cm_err.exception))
            self.assertIn("Nothing was sent", str(cm_err.exception))
            self.assertTrue(any(e.get("kind") == "macos_detach_check_failed" for e in sess_err.events))

            # 5. False-negative is_kernel_driver_active(0) == False with claim_interface failing (out of resources)
            dev_claim_fail = _FakeDev(False)
            sess_claim_fail = c.Session("macos27_claim_fail", write=False, test="CT1")
            buf_claim_fail = io.StringIO()
            hook_state["claim_error"] = _FakeUSBError("IOCreatePlugInInterfaceForService: out of resources")
            try:
                with (
                    mock.patch.object(s2, "libusb_devices", return_value=([], [])),
                    contextlib.redirect_stdout(buf_claim_fail),
                    self.assertRaises(c.StopTest) as cm_claim,
                ):
                    s2.take_over_from_macos(sess_claim_fail, _FakeDriver(dev_claim_fail))
            finally:
                hook_state["claim_error"] = None
            msg_claim = str(cm_claim.exception)
            self.assertEqual(dev_claim_fail.checked_ifaces, [0])
            self.assertEqual(release_calls["n"], 2)
            self.assertNotIn("macOS let go of the camera", buf_claim_fail.getvalue())
            self.assertIn("out of resources", msg_claim)
            self.assertIn("Terminal.app", msg_claim)
            self.assertIn("Use Terminal Instead", msg_claim)
            self.assertIn("Removable Volumes", msg_claim)
            self.assertIn("Nothing was sent", msg_claim)
            self.assertTrue(
                any(
                    e.get("kind") == "macos_claim_failed"
                    and e.get("interface") == 0
                    and "out of resources" in e.get("error", "")
                    for e in sess_claim_fail.events
                )
            )

            # 6. release_interface(0) raising USBError after successful claim_interface(0) logs note and continues
            dev_rel_err = _FakeDev(False)
            sess_rel_err = c.Session("macos27_rel_err", write=False, test="CT1")
            buf_rel_err = io.StringIO()
            hook_state["release_error"] = _FakeUSBError("busy")
            try:
                with contextlib.redirect_stdout(buf_rel_err):
                    s2.take_over_from_macos(sess_rel_err, _FakeDriver(dev_rel_err))
            finally:
                hook_state["release_error"] = None
            self.assertEqual(dev_rel_err.events, ["verify", "claim", "release"])
            self.assertIn("macOS let go of the camera", buf_rel_err.getvalue())
            self.assertTrue(
                any(e.get("kind") == "note" and "release" in e.get("text", "") for e in sess_rel_err.events)
            )


if __name__ == "__main__":
    unittest.main()
