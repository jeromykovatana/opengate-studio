#!/usr/bin/env python3
"""Unit tests for the clean-room Android USB-OTG companion runtime & packager."""
from __future__ import annotations

import hashlib
import importlib
import json
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = REPO_ROOT / "scripts"
ANDROID_PY_ROOT = REPO_ROOT / "android" / "python"

for p in (SCRIPTS_DIR, ANDROID_PY_ROOT):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import build_android_kit  # type: ignore[import-not-found]
from opengate_android.crypto_shim import (  # type: ignore[import-not-found]
    install_cryptodome_sha256_fallback,
    uninstall_cryptodome_sha256_fallback,
)
from opengate_android.live_runner import (  # type: ignore[import-not-found]
    SERVICE_WAIT_TIMEOUT_SECONDS,
    bootstrap_kit,
    execute_companion_run,
    export_companion_bundle,
    query_companion_state,
)
from opengate_android.quick_reapply import QuickReapplyDecision, plan_quick_reapply  # type: ignore[import-not-found]
from opengate_android.runtime import export_session_zip, run_selftest, verify_unpacked_payload  # type: ignore[import-not-found]
from opengate_android.usb_bridge_shim import AndroidUsbError, install_usb_shim, uninstall_usb_shim  # type: ignore[import-not-found]


class _DummyBridge:
    def __init__(self) -> None:
        self.calls: list[str] = []

    def findDevices(self, vid: int | None) -> list[dict]:
        self.calls.append(f"find:{vid}")
        return [{
            "deviceId": 7,
            "idVendor": 0x054C,
            "idProduct": 0x0336,
            "serialNumber": "TESTSERIAL",
            "interfaces": [{
                "number": 0,
                "interfaceClass": 255,
                "interfaceProtocol": 0,
                "endpoints": [
                    {"address": 0x81, "attributes": 2, "maxPacketSize": 512},
                    {"address": 0x02, "attributes": 2, "maxPacketSize": 512},
                ],
            }],
        }]

    def openAndClaim(self, dev_id: int, timeout_ms: int) -> str:
        self.calls.append(f"claim:{dev_id}:{timeout_ms}")
        return f"h{dev_id}"

    def bulkRead(self, handle: str, ep: int, length: int, timeout_ms: int) -> bytes:
        self.calls.append(f"read:{handle}:{ep}:{length}")
        return b"\xaa\xbb"

    def bulkWrite(self, handle: str, ep: int, data: bytes, timeout_ms: int) -> int:
        self.calls.append(f"write:{handle}:{ep}:{len(data)}")
        return len(data)

    def controlTransfer(self, handle: str, req_type: int, req: int, val: int, idx: int, data_or_len: object, timeout_ms: int) -> object:
        self.calls.append(f"ctrl:{handle}:{req}")
        return b"\x01" if isinstance(data_or_len, int) else len(data_or_len)  # type: ignore[arg-type]

    def close(self, handle: str) -> None:
        self.calls.append(f"close:{handle}")


class AndroidCompanionTests(unittest.TestCase):
    def test_build_android_kit_dry_run_and_verify_zip(self) -> None:
        with tempfile.TemporaryDirectory(prefix="og_android_kit_") as tmp:
            out_dir = Path(tmp)
            dry = build_android_kit.build_android_kit(out_dir=out_dir, repo_root=REPO_ROOT, dry_run=True)
            self.assertTrue(dry["ok"])
            self.assertTrue(dry["dry_run"])
            self.assertGreater(dry["file_count"], 80)
            self.assertFalse(Path(dry["zip_path"]).exists())

            built = build_android_kit.build_android_kit(out_dir=out_dir, repo_root=REPO_ROOT, dry_run=False)
            self.assertTrue(built["ok"])
            zip_path = Path(built["zip_path"])
            self.assertTrue(zip_path.is_file())

            verified = build_android_kit.verify_android_kit_zip(zip_path)
            self.assertTrue(verified["ok"], verified)
            self.assertEqual(verified["checked_files"], built["file_count"])

            # Unpack & verify fail-closed on unpinned .so injection
            unpack_dir = out_dir / "unpacked"
            with zipfile.ZipFile(zip_path, "r") as zf:
                zf.extractall(unpack_dir)
            ok_res = verify_unpacked_payload(unpack_dir)
            self.assertTrue(ok_res["ok"], ok_res)
            self.assertTrue((unpack_dir / "kits" / "fx3a_200" / "manifest.json").is_file())
            self.assertTrue((unpack_dir / "kits" / "fx3a_202" / "manifest.json").is_file())
            self.assertTrue((unpack_dir / "kits" / "fx30_601" / "manifest.json").is_file())
            self.assertTrue((unpack_dir / "kits" / "a6700_200" / "manifest.json").is_file())
            self.assertTrue((unpack_dir / "kits" / "a7iv_602" / "manifest.json").is_file())

            rogue_so = unpack_dir / "kits" / "zve1_202" / "rogue.so"
            rogue_so.write_bytes(b"rogue")
            bad_res = verify_unpacked_payload(unpack_dir)
            self.assertFalse(bad_res["ok"])
            self.assertTrue(any("Unpinned .so helper" in e for e in bad_res["errors"]))

    def test_quick_reapply_planner_parity(self) -> None:
        self.assertEqual(
            plan_quick_reapply(pins_verified=False, selected_body_id="zve1_202").decision,
            QuickReapplyDecision.BLOCKED_PINS_UNVERIFIED,
        )
        self.assertEqual(
            plan_quick_reapply(pins_verified=True, selected_body_id="fx3_702", left_behind_warning=True).decision,
            QuickReapplyDecision.RUN_RECOVERY_PREFLIGHT_FIRST,
        )
        # Mock READY never unlocks live apply
        self.assertEqual(
            plan_quick_reapply(
                pins_verified=True,
                selected_body_id="zve1_202",
                offline_mock_camera=False,
                preflight_result={"ok": True, "ready": True, "state": "stock", "body_id": "zve1_202"},
                latest_session={"found": True, "mode": "mock", "ok": True, "ready": True, "state": "stock", "body_id": "zve1_202"},
                result_source="mock",
            ).decision,
            QuickReapplyDecision.RUN_PREFLIGHT_THEN_SAFE_DAILY_APPLY,
        )
        # Verified live stock unlocks Safe Daily 3:2
        ready = plan_quick_reapply(
            pins_verified=True,
            selected_body_id="a7s3_501",
            offline_mock_camera=False,
            preflight_result={"ok": True, "ready": True, "state": "stock", "body_id": "a7s3_501"},
            latest_session={
                "found": True,
                "mode": "live_usb",
                "kind": "preflight",
                "ok": True,
                "ready": True,
                "verified": True,
                "state": "stock",
                "body_id": "a7s3_501",
            },
            result_source="android_usb",
        )
        self.assertEqual(ready.decision, QuickReapplyDecision.READY_FOR_SAFE_DAILY_APPLY)
        self.assertEqual(ready.packs, ("mp4_3x2", "screen_3x2"))

        # Verified live express_apply counts as ALREADY_APPLIED; unverified express_apply forces recovery
        exp_applied = plan_quick_reapply(
            pins_verified=True,
            selected_body_id="zve1_202",
            offline_mock_camera=False,
            latest_session={
                "found": True,
                "mode": "live_usb",
                "kind": "express_apply",
                "ok": True,
                "ready": True,
                "verified": True,
                "state": "applied",
                "body_id": "zve1_202",
            },
            result_source="android_usb",
        )
        self.assertEqual(exp_applied.decision, QuickReapplyDecision.ALREADY_APPLIED)

        exp_unverified = plan_quick_reapply(
            pins_verified=True,
            selected_body_id="zve1_202",
            offline_mock_camera=False,
            latest_session={
                "found": True,
                "mode": "live_usb",
                "kind": "express_apply",
                "ok": False,
                "ready": False,
                "verified": False,
                "state": "unverified",
                "body_id": "zve1_202",
            },
            result_source="android_usb",
        )
        self.assertEqual(exp_unverified.decision, QuickReapplyDecision.RUN_RECOVERY_PREFLIGHT_FIRST)

    def test_usb_bridge_shim_and_cancel(self) -> None:
        bridge = _DummyBridge()
        cancelled = False

        try:
            install_usb_shim(bridge, cancel_check=lambda: cancelled)
            import usb.core  # type: ignore[import-not-found]
            import usb.util  # type: ignore[import-not-found]

            dev = usb.core.find(idVendor=0x054C)
            self.assertIsNotNone(dev)
            dev.detach_kernel_driver(0)
            self.assertEqual(usb.util.get_string(dev, dev.iSerialNumber), "TESTSERIAL")
            self.assertEqual(dev.read(0x81, 64).tobytes(), b"\xaa\xbb")
            self.assertEqual(dev.write(0x02, b"1234"), 4)
            self.assertEqual(dev.ctrl_transfer(usb.util.CTRL_IN, 0x01, 0, 0, 1).tobytes(), b"\x01")
            usb.util.dispose_resources(dev)
            self.assertIn("claim:7:30000", bridge.calls)
            self.assertIn("close:h7", bridge.calls)

            cancelled = True
            self.assertEqual(usb.core.find(find_all=True, idVendor=0x054C), [])
            with self.assertRaises(AndroidUsbError):
                dev.read(0x81, 16)
        finally:
            uninstall_usb_shim()

        libusb0_mod = importlib.import_module("usb.backend.libusb0")
        self.assertTrue(hasattr(libusb0_mod, "get_backend"))

    def test_crypto_shim_fallback_powers_sony_pmca(self) -> None:
        pmca_root = REPO_ROOT / "transport" / "third_party" / "sony-pmca-re"
        saved_pmca = str(pmca_root) in sys.path
        if not saved_pmca:
            sys.path.insert(0, str(pmca_root))

        # Clear any pre-existing Cryptodome/sony module so fallback is exercised cleanly
        removed = {k: sys.modules.pop(k) for k in list(sys.modules) if k == "Cryptodome" or k.startswith("Cryptodome.")}
        sys.modules.pop("pmca.usb.sony", None)
        try:
            installed = install_cryptodome_sha256_fallback(force=True)
            self.assertTrue(installed)

            from Cryptodome.Hash import SHA256  # type: ignore[import-not-found]

            h1 = SHA256.new(b"opengate")
            h1.update(b"-studio")
            h2 = h1.copy()
            want = hashlib.sha256(b"opengate-studio").digest()
            self.assertEqual(h1.digest(), want)
            self.assertEqual(h2.hexdigest(), hashlib.sha256(b"opengate-studio").hexdigest())

            sony_mod = importlib.import_module("pmca.usb.sony")
            self.assertEqual(sony_mod.SHA256.new(b"sony-auth").digest(), hashlib.sha256(b"sony-auth").digest())
        finally:
            sys.modules.pop("pmca.usb.sony", None)
            uninstall_cryptodome_sha256_fallback()
            sys.modules.update(removed)
            if not saved_pmca and str(pmca_root) in sys.path:
                sys.path.remove(str(pmca_root))

    def test_live_runner_bootstrap_mock_isolation_and_gates(self) -> None:
        self.assertEqual(SERVICE_WAIT_TIMEOUT_SECONDS, 30.0)
        with tempfile.TemporaryDirectory(prefix="og_live_runner_") as tmp:
            tmp_path = Path(tmp)
            kit_dir = tmp_path / "assets"
            unpack_dir = tmp_path / "unpacked"
            sessions_dir = tmp_path / "sessions"
            built = build_android_kit.build_android_kit(out_dir=kit_dir, repo_root=REPO_ROOT)

            boot = json.loads(bootstrap_kit(built["zip_path"], unpack_dir))
            self.assertTrue(boot["ok"], boot)
            self.assertEqual(boot["checked_files"], built["file_count"])

            # Initial state requires preflight
            state0 = json.loads(query_companion_state(unpack_dir, sessions_dir, "zve1_202", offline_mock=False))
            self.assertTrue(state0["ok"])
            self.assertTrue(state0["pins_verified"])
            self.assertEqual(state0["decision"], QuickReapplyDecision.RUN_PREFLIGHT_THEN_SAFE_DAILY_APPLY.value)

            # Offline mock preflight -> apply -> dump -> putback
            mock_events: list[dict] = []
            pre = json.loads(execute_companion_run(
                unpack_dir,
                sessions_dir,
                "preflight",
                "zve1_202",
                offline_mock=True,
                usb_bridge=None,
                firmware_confirmed="2.02",
                confirm_volatile_ram=False,
                cancel_file=None,
                on_event=mock_events.append,
            ))
            self.assertTrue(pre["ok"], pre)
            self.assertEqual(pre["mode"], "mock")
            self.assertEqual(pre["state"], "stock")
            self.assertTrue(any(ev.get("type") == "complete" for ev in mock_events))

            app = json.loads(execute_companion_run(
                unpack_dir,
                sessions_dir,
                "apply",
                "zve1_202",
                offline_mock=True,
                usb_bridge=None,
                firmware_confirmed="2.02",
                confirm_volatile_ram=True,
                cancel_file=None,
                on_event=mock_events.append,
                packs="mp4_3x2,screen_3x2",
            ))
            self.assertTrue(app["ok"], app)
            self.assertEqual(app["mode"], "mock")

            # Mock session MUST NEVER unlock live USB apply
            state_live = json.loads(query_companion_state(unpack_dir, sessions_dir, "zve1_202", offline_mock=False))
            self.assertFalse(state_live["live_preflight_valid"])
            self.assertEqual(state_live["decision"], QuickReapplyDecision.RUN_PREFLIGHT_THEN_SAFE_DAILY_APPLY.value)

            refused_apply = json.loads(execute_companion_run(
                unpack_dir,
                sessions_dir,
                "apply",
                "zve1_202",
                offline_mock=False,
                usb_bridge=_DummyBridge(),
                firmware_confirmed="2.02",
                confirm_volatile_ram=True,
                cancel_file=None,
                on_event=None,
            ))
            self.assertFalse(refused_apply["ok"])
            self.assertIn("Refusing live apply", refused_apply["error"])

            # Safety gate checks: missing usb_bridge, wrong firmware, missing volatile-ram confirm
            no_usb = json.loads(execute_companion_run(
                unpack_dir, sessions_dir, "preflight", "zve1_202", False, None, "2.02", False, None, None
            ))
            self.assertFalse(no_usb["ok"])

            bad_fw = json.loads(execute_companion_run(
                unpack_dir, sessions_dir, "preflight", "zve1_202", False, _DummyBridge(), "9.99", False, None, None
            ))
            self.assertFalse(bad_fw["ok"])
            self.assertIn("Not 2.02", bad_fw["error"])

            no_confirm = json.loads(execute_companion_run(
                unpack_dir, sessions_dir, "putback", "zve1_202", False, _DummyBridge(), "2.02", False, None, None
            ))
            self.assertFalse(no_confirm["ok"])
            self.assertIn("confirm-volatile-ram", no_confirm["error"])

            # Cooperative cancellation via cancel_file before USB packets
            cancel_flag = tmp_path / "cancel.flag"
            cancel_flag.write_text("cancel\n", encoding="utf8")
            live_events: list[dict] = []
            bridge = _DummyBridge()
            cancelled_run = json.loads(execute_companion_run(
                unpack_dir,
                sessions_dir,
                "preflight",
                "zve1_202",
                offline_mock=False,
                usb_bridge=bridge,
                firmware_confirmed="2.02",
                confirm_volatile_ram=False,
                cancel_file=cancel_flag,
                on_event=live_events.append,
            ))
            self.assertFalse(cancelled_run["ok"])
            self.assertTrue(cancelled_run["cancelled"])
            self.assertEqual(bridge.calls, [])
            self.assertTrue(any(ev.get("type") == "cancelled" for ev in live_events))

            # Mock dump + putback + privacy-filtered export
            dmp = json.loads(execute_companion_run(
                unpack_dir, sessions_dir, "dump", "zve1_202", True, None, "2.02", False, None, None
            ))
            self.assertTrue(dmp["ok"], dmp)
            put = json.loads(execute_companion_run(
                unpack_dir, sessions_dir, "putback", "zve1_202", True, None, "2.02", True, None, None
            ))
            self.assertTrue(put["ok"], put)

            # Express-apply & express-putback in offline mock mode + mixed_powerswitch block + volatile RAM gate
            exp_events: list[dict] = []
            exp_app = json.loads(execute_companion_run(
                unpack_dir,
                sessions_dir,
                "express-apply",
                "zve1_202",
                offline_mock=True,
                usb_bridge=None,
                firmware_confirmed="2.02",
                confirm_volatile_ram=True,
                cancel_file=None,
                on_event=exp_events.append,
                packs="mp4_3x2,screen_3x2",
                mock_state="stock",
            ))
            self.assertTrue(exp_app["ok"], exp_app)
            self.assertEqual(exp_app["state"], "applied")
            self.assertTrue(any(ev.get("type") == "complete" and ev.get("action") == "express-apply" for ev in exp_events))

            exp_blocked = json.loads(execute_companion_run(
                unpack_dir,
                sessions_dir,
                "express-apply",
                "zve1_202",
                offline_mock=True,
                usb_bridge=None,
                firmware_confirmed="2.02",
                confirm_volatile_ram=True,
                cancel_file=None,
                on_event=None,
                packs="mp4_3x2,screen_3x2",
                mock_state="mixed_powerswitch",
            ))
            self.assertFalse(exp_blocked["ok"])

            exp_put = json.loads(execute_companion_run(
                unpack_dir,
                sessions_dir,
                "express-putback",
                "zve1_202",
                offline_mock=True,
                usb_bridge=None,
                firmware_confirmed="2.02",
                confirm_volatile_ram=True,
                cancel_file=None,
                on_event=None,
                mock_state="applied",
            ))
            self.assertTrue(exp_put["ok"], exp_put)
            self.assertEqual(exp_put["state"], "stock")

            no_confirm_exp = json.loads(execute_companion_run(
                unpack_dir, sessions_dir, "express-apply", "zve1_202", False, _DummyBridge(), "2.02", False, None, None
            ))
            self.assertFalse(no_confirm_exp["ok"])
            self.assertIn("confirm-volatile-ram", no_confirm_exp["error"])

            (sessions_dir / "camera_private" / "CT6_mock").mkdir(parents=True, exist_ok=True)
            (sessions_dir / "camera_private" / "CT6_mock" / "raw.bin").write_bytes(b"SECRET")
            out_zip = tmp_path / "exported_bundle.zip"
            exp = json.loads(export_companion_bundle(sessions_dir, out_zip))
            self.assertTrue(exp["ok"])
            self.assertGreaterEqual(exp["exported_count"], 3)
            self.assertEqual(exp["skipped_private"], 1)
            with zipfile.ZipFile(out_zip, "r") as ezf:
                names = ezf.namelist()
                self.assertFalse(any("camera_private" in n or n.endswith(".bin") for n in names))

            # Tamper 1 byte -> query & execute fail closed
            (unpack_dir / "cli" / "studio_cli.py").write_bytes(b"# tampered\n")
            tampered_state = json.loads(query_companion_state(unpack_dir, sessions_dir, "zve1_202", offline_mock=False))
            self.assertFalse(tampered_state["pins_verified"])
            self.assertEqual(tampered_state["decision"], QuickReapplyDecision.BLOCKED_PINS_UNVERIFIED.value)
            tampered_run = json.loads(execute_companion_run(
                unpack_dir, sessions_dir, "preflight", "zve1_202", True, None, "2.02", False, None, None
            ))
            self.assertFalse(tampered_run["ok"])

    def test_runtime_selftest_and_export_privacy(self) -> None:
        res = run_selftest(REPO_ROOT)
        self.assertTrue(res["ok"], res)
        self.assertGreaterEqual(res["check_count"], 12)

        with tempfile.TemporaryDirectory(prefix="og_android_export_") as tmp:
            tmp_path = Path(tmp)
            sess_dir = tmp_path / "sessions"
            (sess_dir / "camera_private" / "CT6_test").mkdir(parents=True)
            (sess_dir / "camera_private" / "CT6_test" / "dump.bin").write_bytes(b"PRIVATE")
            (sess_dir / "session_1.json").write_text(json.dumps({"ok": True}), encoding="utf8")
            out_zip = tmp_path / "bundle.zip"
            exp = export_session_zip(sess_dir, out_zip)
            self.assertEqual(exp["exported_count"], 1)
            self.assertEqual(exp["skipped_private"], 1)
            with zipfile.ZipFile(out_zip, "r") as zf:
                self.assertEqual(zf.namelist(), ["session_1.json"])

    def test_usb_bridge_chaquopy_proxies_and_json_swap(self) -> None:
        class _JavaInt:
            def __init__(self, val: int) -> None:
                self._val = val

            def intValue(self) -> int:
                return self._val

        class _JavaMap:
            def __init__(self, data: dict) -> None:
                self._data = data

            def get(self, key: str):
                return self._data.get(key)

        class _JavaList:
            def __init__(self, items: list) -> None:
                self._items = items

            def size(self) -> int:
                return len(self._items)

            def get(self, idx: int):
                return self._items[idx]

            def toArray(self):
                return tuple(self._items)

        class _JavaListNoToArray:
            def __init__(self, items: list) -> None:
                self._items = items

            def size(self) -> _JavaInt:
                return _JavaInt(len(self._items))

            def get(self, idx: int):
                return self._items[idx]

        class _ProxyBridge:
            def findDevices(self, vid: int | None):
                return _JavaList([
                    _JavaMap({
                        "deviceId": _JavaInt(11),
                        "idVendor": _JavaInt(0x054C),
                        "idProduct": _JavaInt(0x0D2C),
                        "productName": "ILCE-7SM3",
                        "serialNumber": "HIDDEN_SERIAL",
                        "hasPermission": True,
                        "interfaces": _JavaListNoToArray([
                            _JavaMap({
                                "number": _JavaInt(0),
                                "interfaceClass": _JavaInt(8),
                                "interfaceSubclass": _JavaInt(6),
                                "interfaceProtocol": _JavaInt(0x50),
                                "endpoints": _JavaList([
                                    _JavaMap({
                                        "address": _JavaInt(0x81),
                                        "attributes": _JavaInt(2),
                                        "maxPacketSize": _JavaInt(512),
                                    }),
                                    _JavaMap({
                                        "address": _JavaInt(0x02),
                                        "attributes": _JavaInt(2),
                                        "maxPacketSize": _JavaInt(512),
                                    }),
                                ]),
                            }),
                        ]),
                    })
                ])

        class _JsonServiceBridge:
            def findDevicesJson(self, vid: int | None) -> str:
                del vid
                return json.dumps([{
                    "deviceId": 22,
                    "idVendor": 0x054C,
                    "idProduct": 0x0336,
                    "productName": "Sony USB Device",
                    "serialNumber": "",
                    "hasPermission": True,
                    "interfaces": [{
                        "number": 0,
                        "interfaceClass": 255,
                        "interfaceSubclass": 0,
                        "interfaceProtocol": 0,
                        "endpoints": [
                            {"address": 0x81, "attributes": 2, "maxPacketSize": 512},
                            {"address": 0x02, "attributes": 2, "maxPacketSize": 512},
                        ],
                    }],
                }])

        ct1_dir = REPO_ROOT / "transport" / "camera_tests" / "CT1_usb_first_contact"
        pmca_dir = REPO_ROOT / "transport" / "third_party" / "sony-pmca-re"
        saved_path = sys.path[:]
        try:
            sys.path.insert(0, str(pmca_dir))
            sys.path.insert(0, str(ct1_dir))
            import ct1_stage2_service  # type: ignore[import-not-found]

            install_usb_shim(_ProxyBridge())
            msc, senser = ct1_stage2_service.libusb_devices()
            self.assertEqual(len(msc), 1)
            self.assertEqual(len(senser), 0)
            self.assertEqual(msc[0].idProduct, 0x0D2C)

            # Re-install with JSON service bridge and ensure pmca does not hold stale usb.core
            install_usb_shim(_JsonServiceBridge())
            msc2, senser2 = ct1_stage2_service.libusb_devices()
            self.assertEqual(len(msc2), 0)
            self.assertEqual(len(senser2), 1)
            self.assertEqual(senser2[0].idProduct, 0x0336)
        finally:
            uninstall_usb_shim()
            sys.path[:] = saved_path

    def test_live_runner_surfaces_usb_diagnostics_and_exports_nonempty_bundle(self) -> None:
        class _BoomBridge:
            def findDevices(self, vid: int | None):
                del vid
                raise RuntimeError("chaquopy boom")

        class _MtpBridge:
            def findDevicesJson(self, vid: int | None) -> str:
                del vid
                return json.dumps([{
                    "deviceId": 9,
                    "idVendor": 0x054C,
                    "idProduct": 0x0D2C,
                    "productName": "ILCE-7SM3",
                    "serialNumber": "SECRET_SERIAL_123",
                    "hasPermission": True,
                    "interfaces": [{
                        "number": 0,
                        "interfaceClass": 6,
                        "interfaceSubclass": 1,
                        "interfaceProtocol": 1,
                        "endpoints": [],
                    }],
                }])

        with tempfile.TemporaryDirectory(prefix="og_diag_bundle_") as tmp:
            tmp_path = Path(tmp)
            kit_dir = tmp_path / "assets"
            unpack_dir = tmp_path / "unpacked"
            built = build_android_kit.build_android_kit(out_dir=kit_dir, repo_root=REPO_ROOT)
            boot = json.loads(bootstrap_kit(built["zip_path"], unpack_dir))
            self.assertTrue(boot["ok"], boot)

            # 1. Swallowed exception case
            sessions_boom = tmp_path / "sessions_boom"
            cancel_boom = tmp_path / "cancel_boom.flag"
            boom_events: list[dict] = []

            def _on_boom_ev(ev: dict) -> None:
                boom_events.append(ev)
                if ev.get("type") == "wait_drive":
                    cancel_boom.write_text("cancel\n", encoding="utf8")

            res_boom = json.loads(execute_companion_run(
                unpack_dir,
                sessions_boom,
                "express-apply",
                "a7s3_501",
                offline_mock=False,
                usb_bridge=_BoomBridge(),
                firmware_confirmed="5.01",
                confirm_volatile_ram=True,
                cancel_file=cancel_boom,
                on_event=_on_boom_ev,
            ))
            self.assertTrue(res_boom["cancelled"], res_boom)
            diag_evs = [e for e in boom_events if e.get("type") == "usb_diagnostic"]
            wait_evs = [e for e in boom_events if e.get("type") == "wait_drive"]
            self.assertTrue(diag_evs, boom_events)
            self.assertIn("RuntimeError: chaquopy boom", diag_evs[0]["message"])
            self.assertTrue(wait_evs, boom_events)
            self.assertIn("RuntimeError: chaquopy boom", wait_evs[0].get("diagnostic", ""))

            boom_zip = tmp_path / "boom_bundle.zip"
            exp_boom = json.loads(export_companion_bundle(sessions_boom, boom_zip))
            self.assertTrue(exp_boom["ok"], exp_boom)
            self.assertGreaterEqual(exp_boom["exported_count"], 2)
            self.assertGreater(boom_zip.stat().st_size, 22)
            with zipfile.ZipFile(boom_zip, "r") as zf:
                combined = "\n".join(zf.read(n).decode("utf8", errors="replace") for n in zf.namelist())
                self.assertIn("chaquopy boom", combined)
                self.assertFalse(any("camera_private" in n for n in zf.namelist()))

            # 2. Non-MSC device diagnostic + serial number privacy check
            sessions_mtp = tmp_path / "sessions_mtp"
            cancel_mtp = tmp_path / "cancel_mtp.flag"
            mtp_events: list[dict] = []

            def _on_mtp_ev(ev: dict) -> None:
                mtp_events.append(ev)
                if ev.get("type") == "wait_drive":
                    cancel_mtp.write_text("cancel\n", encoding="utf8")

            res_mtp = json.loads(execute_companion_run(
                unpack_dir,
                sessions_mtp,
                "express-apply",
                "a7s3_501",
                offline_mock=False,
                usb_bridge=_MtpBridge(),
                firmware_confirmed="5.01",
                confirm_volatile_ram=True,
                cancel_file=cancel_mtp,
                on_event=_on_mtp_ev,
            ))
            self.assertTrue(res_mtp["cancelled"], res_mtp)
            mtp_diag = [e for e in mtp_events if e.get("type") == "usb_diagnostic"]
            self.assertTrue(mtp_diag, mtp_events)
            self.assertIn("054c:0d2c", mtp_diag[0]["message"])
            self.assertIn("cls6", mtp_diag[0]["message"])
            self.assertNotIn("SECRET_SERIAL_123", json.dumps(mtp_events))

            mtp_zip = tmp_path / "mtp_bundle.zip"
            exp_mtp = json.loads(export_companion_bundle(sessions_mtp, mtp_zip))
            self.assertGreaterEqual(exp_mtp["exported_count"], 2)
            with zipfile.ZipFile(mtp_zip, "r") as zf:
                for n in zf.namelist():
                    self.assertNotIn("SECRET_SERIAL_123", zf.read(n).decode("utf8", errors="replace"))

    def test_known_answer_uses_expected_firmware_string(self) -> None:
        ct1_dir = REPO_ROOT / "transport" / "camera_tests" / "CT1_usb_first_contact"
        ct6_dir = REPO_ROOT / "transport" / "camera_tests" / "CT6_memory_read_check"
        saved_path = sys.path[:]
        try:
            sys.path.insert(0, str(ct1_dir))
            sys.path.insert(0, str(ct6_dir))
            import ct1_common as c  # type: ignore[import-not-found]
            import ct6_level1_run as R  # type: ignore[import-not-found]

            prev_attrs = {
                name: getattr(R, name)
                for name in ("LEVEL", "DESIGN", "LIB", "LIB_SHA256", "KNOWN_LIBS",
                             "known_answer", "check_result", "run_helper", "make_sim")
            }
            importlib.reload(R)
            saved_fw = c.EXPECTED_FIRMWARE
            saved_extracted = c.EXTRACTED
            try:
                with tempfile.TemporaryDirectory(prefix="og_known_answer_") as tmp:
                    ext_dir = Path(tmp)
                    want = b"<DeviceInfo>test-device-info</DeviceInfo>"
                    known_path = ext_dir / R.KNOWN_FILE
                    known_path.parent.mkdir(parents=True, exist_ok=True)
                    known_path.write_bytes(want)
                    c.EXTRACTED = ext_dir
                    c.EXPECTED_FIRMWARE = "5.01"

                    class _FakeSession:
                        def __init__(self) -> None:
                            self.messages: list[str] = []

                        def say(self, msg: str) -> None:
                            self.messages.append(msg)

                        def log(self, *_args, **_kwargs) -> None:
                            pass

                    class _FakeCamera:
                        def __init__(self, payload: bytes) -> None:
                            self._payload = payload

                        def _sendAdjustControlPacket(self, _a: int, cmd: int, _data: bytes) -> bytes:
                            if cmd == R.GET_FILE2:
                                return b"\x00\x00\x00\x00" + self._payload
                            return b"\x00\x00\x00\x00"

                    sess_ok = _FakeSession()
                    R.known_answer(sess_ok, _FakeCamera(want))
                    self.assertTrue(any("5.01" in m and "6.02" not in m for m in sess_ok.messages), sess_ok.messages)

                    sess_bad = _FakeSession()
                    with self.assertRaises(c.StopTest) as ctx:
                        R.known_answer(sess_bad, _FakeCamera(b"wrong"))
                    self.assertIn("5.01", str(ctx.exception))
                    self.assertNotIn("6.02", str(ctx.exception))
            finally:
                c.EXPECTED_FIRMWARE = saved_fw
                c.EXTRACTED = saved_extracted
                for name, val in prev_attrs.items():
                    setattr(R, name, val)
        finally:
            sys.path[:] = saved_path


if __name__ == "__main__":
    unittest.main()
