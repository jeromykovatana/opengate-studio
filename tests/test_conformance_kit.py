#!/usr/bin/env python3
"""Tests for hardware conformance bundle audit, live_usb verification, calibration export, and CLI round-trip."""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
CLI_DIR = REPO_ROOT / "cli"
if str(CLI_DIR) not in sys.path:
    sys.path.insert(0, str(CLI_DIR))

import bionz_clip_check as bcc  # noqa: E402
import studio_cli  # noqa: E402
import studio_conformance as sconf  # noqa: E402
import studio_conformance_plan as sconf_plan  # noqa: E402

SCRIPTS_DIR = REPO_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))
import verify_clean_room  # noqa: E402


def _sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_synthetic_bundle(clips_dir: Path, *, include_25p: bool = False) -> dict[str, str]:
    """Create valid 3:2 open-gate + stock baseline clips with matching *M01.XML sidecars."""
    clip_root = clips_dir / "PRIVATE" / "M4ROOT" / "CLIP"
    clip_root.mkdir(parents=True, exist_ok=True)
    hashes: dict[str, str] = {}

    # 1. Open-gate 23.976p
    og_24 = clip_root / "C0001.MP4"
    og_24_xml = clip_root / "C0001M01.XML"
    xml_24 = bcc.build_synthetic_xml(3840, 2560, "hvc1", "23.976p", aspect_ratio="3:2")
    og_24.write_bytes(
        bcc.build_synthetic_mp4(3840, 2560, "hvc1", 24000, 1001, embedded_xml=xml_24)
    )
    og_24_xml.write_text(xml_24, encoding="utf8")
    hashes["C0001.MP4"] = _sha256_file(og_24)

    # 2. Optional 25.000p open-gate
    if include_25p:
        og_25 = clip_root / "C0002.MP4"
        og_25_xml = clip_root / "C0002M01.XML"
        xml_25 = bcc.build_synthetic_xml(3840, 2560, "hvc1", "25.000p", aspect_ratio="3:2")
        og_25.write_bytes(
            bcc.build_synthetic_mp4(3840, 2560, "hvc1", 25000, 1000, embedded_xml=xml_25)
        )
        og_25_xml.write_text(xml_25, encoding="utf8")
        hashes["C0002.MP4"] = _sha256_file(og_25)

    # 3. Stock 16:9 baseline
    stock_dir = clips_dir / "STOCK"
    stock_dir.mkdir(parents=True, exist_ok=True)
    st_mp4 = stock_dir / "C0007_stock.MP4"
    st_xml = stock_dir / "C0007_stockM01.XML"
    xml_st = bcc.build_synthetic_xml(3840, 2160, "hvc1", "23.976p", aspect_ratio="16:9")
    st_mp4.write_bytes(
        bcc.build_synthetic_mp4(3840, 2160, "hvc1", 24000, 1001, embedded_xml=xml_st)
    )
    st_xml.write_text(xml_st, encoding="utf8")
    hashes["C0007_stock.MP4"] = _sha256_file(st_mp4)
    return hashes


def _write_verified_live_sessions(
    session_dir: Path,
    body_id: str = "zve1_202",
    *,
    active_packs: list[str] | None = None,
    include_ct6_dump_trap: bool = False,
) -> None:
    session_dir.mkdir(parents=True, exist_ok=True)
    kit_dir, man = studio_cli._load_manifests()[body_id]
    manifest_sha = studio_cli.compute_kit_manifest_sha256(kit_dir)
    dev_sha = man["device_info"]["sha256"]
    now = time.time()

    pre = {
        "session_id": "session_0001_live_preflight",
        "timestamp": now - 60.0,
        "expires_at": now + 840.0,
        "kind": "preflight",
        "mode": "live_usb",
        "body_id": body_id,
        "state": "stock",
        "ready": True,
        "verified": True,
        "pins_ok": True,
        "manifest_sha256": manifest_sha,
        "boot_nonce": "SECRET_BOOT_NONCE_VALUE_1234",
        "preflight_result_sha256": "a" * 64,
        "ct6_session": "CT6_PRIVATE_DUMP_TRAP_0001",
        "camera_identity": {
            "device_info_sha256": dev_sha,
            "msc_usb_id": "054c:0da8",
            "serial_sha256": "deadbeef" * 8,
            "kernel_command_line": "console=ttyAMA0 secret_cmdline",
        },
        "steps_run": ["check"],
        "active_packs": [],
    }
    (session_dir / "session_0001_live_preflight.json").write_text(
        json.dumps(pre, indent=2), encoding="utf8"
    )

    closing = {
        "session_id": "session_0002_live_closing",
        "timestamp": now - 30.0,
        "kind": "closing_dump",
        "mode": "live_usb",
        "body_id": body_id,
        "state": "applied",
        "ready": True,
        "verified": True,
        "pins_ok": True,
        "manifest_sha256": manifest_sha,
        "active_packs": active_packs or ["core_open_gate", "mp4_3x2", "screen_3x2"],
        "steps_run": ["L13", "L5", "L16", "V19", "H16", "B19", "I19", "S16", "C19"],
    }
    (session_dir / "session_0002_live_closing.json").write_text(
        json.dumps(closing, indent=2), encoding="utf8"
    )

    if include_ct6_dump_trap:
        trap_dir = session_dir / "camera_private" / "CT6_PRIVATE_DUMP_TRAP_0001"
        trap_dir.mkdir(parents=True, exist_ok=True)
        (trap_dir / "raw_ram_dump.bin").write_bytes(b"\x00\x01\x02SECRET_RAW_CT6_BYTES")


class ConformanceKitTests(unittest.TestCase):
    def test_mock_session_rejected_as_hardware_proof(self) -> None:
        matrix_before = _sha256_file(sconf.SUPPORT_MATRIX_PATH)
        with tempfile.TemporaryDirectory(prefix="og_conf_mock_") as tmp:
            root = Path(tmp)
            clips_dir = root / "clips"
            session_dir = root / "sessions"
            session_dir.mkdir(parents=True)
            _write_synthetic_bundle(clips_dir)

            # Write a READY mock session (must NEVER qualify as hardware proof)
            mock_rec = {
                "session_id": "session_0001_mock",
                "timestamp": time.time(),
                "kind": "closing_dump",
                "mode": "mock",
                "body_id": "zve1_202",
                "ready": True,
                "verified": True,
                "pins_ok": True,
                "state": "applied",
                "active_packs": ["core_open_gate", "mp4_3x2", "screen_3x2"],
            }
            (session_dir / "session_0001_mock.json").write_text(
                json.dumps(mock_rec, indent=2), encoding="utf8"
            )

            res = sconf.audit_conformance_bundle(
                clips_dir=clips_dir,
                body_id="zve1_202",
                session_dir=session_dir,
                gyroflow_ok=True,
                catalyst_ok=True,
                nle_ok=True,
            )
            self.assertTrue(res["ok"])
            self.assertFalse(res["hardware_proof_ok"])
            self.assertFalse(res["conformance_ready"])
            self.assertEqual(res["session_validation"]["mock_sessions_rejected"], 1)
            self.assertEqual(res["session_validation"]["verified_live_sessions_count"], 0)
            self.assertEqual(res["matrix_recommendations"]["eligible_promotions"], [])
            self.assertFalse(res["matrix_recommendations"]["matrix_mutated"])
            self.assertTrue(res["conformance_slots"]["open_gate_23_976p"]["passed"])
            self.assertTrue(res["conformance_slots"]["stock_baseline"]["passed"])
            self.assertTrue(res["conformance_slots"]["untouched_sha256"]["passed"])

        self.assertEqual(matrix_before, _sha256_file(sconf.SUPPORT_MATRIX_PATH))

    def test_invalid_live_usb_session_rejected(self) -> None:
        with tempfile.TemporaryDirectory(prefix="og_conf_badlive_") as tmp:
            root = Path(tmp)
            clips_dir = root / "clips"
            session_dir = root / "sessions"
            session_dir.mkdir(parents=True)
            _write_synthetic_bundle(clips_dir)

            # Live USB session missing boot_nonce / invalid device_info / verified=False
            bad_live = {
                "session_id": "session_0001_bad_live",
                "timestamp": time.time(),
                "kind": "preflight",
                "mode": "live_usb",
                "body_id": "fx3_702",
                "ready": True,
                "verified": False,
                "pins_ok": True,
                "state": "stock",
                "manifest_sha256": "0" * 64,
                "boot_nonce": "",
                "preflight_result_sha256": "not-hex",
                "camera_identity": {"device_info_sha256": "f" * 64},
            }
            (session_dir / "session_0001_bad_live.json").write_text(
                json.dumps(bad_live, indent=2), encoding="utf8"
            )

            res = sconf.audit_conformance_bundle(
                clips_dir=clips_dir,
                body_id="fx3_702",
                session_dir=session_dir,
            )
            self.assertFalse(res["hardware_proof_ok"])
            self.assertEqual(res["session_validation"]["invalid_live_sessions_rejected"], 1)
            self.assertEqual(res["matrix_recommendations"]["eligible_promotions"], [])

    def test_verified_live_usb_promotion_and_clean_room_report_redaction(self) -> None:
        matrix_before = _sha256_file(sconf.SUPPORT_MATRIX_PATH)
        with tempfile.TemporaryDirectory(prefix="og_conf_live_") as tmp:
            root = Path(tmp)
            clips_dir = root / "clips"
            session_dir = root / "sessions"
            out_dir = root / "out"
            hashes = _write_synthetic_bundle(clips_dir, include_25p=True)
            _write_verified_live_sessions(
                session_dir,
                body_id="zve1_202",
                active_packs=["core_open_gate", "mp4_3x2", "screen_3x2"],
                include_ct6_dump_trap=True,
            )

            res = sconf.audit_conformance_bundle(
                clips_dir=clips_dir,
                body_id="zve1_202",
                session_dir=session_dir,
                out_dir=out_dir,
                measured_readout_ms=10.45,
                gyroflow_ok=True,
                catalyst_ok=True,
                nle_ok=True,
                playback_ok=True,
                thermal_ok=True,
            )

            self.assertTrue(res["ok"])
            self.assertTrue(res["hardware_proof_ok"])
            self.assertTrue(res["required_slots_ok"])
            self.assertTrue(res["conformance_ready"])
            self.assertTrue(res["conformance_slots"]["open_gate_23_976p"]["passed"])
            self.assertTrue(res["conformance_slots"]["open_gate_25_000p"]["passed"])
            self.assertTrue(res["conformance_slots"]["stock_baseline"]["passed"])
            self.assertTrue(res["conformance_slots"]["rtmd_cadence"]["passed"])
            self.assertTrue(res["conformance_slots"]["vprf_and_xml"]["passed"])
            self.assertTrue(res["conformance_slots"]["untouched_sha256"]["passed"])

            # Untouched SHA-256 preserved
            by_name = {c["filename"]: c for c in res["clips"]}
            self.assertEqual(by_name["C0001.MP4"]["mp4_sha256"], hashes["C0001.MP4"])

            # Eligible promotions computed (dry-run only)
            promos = res["matrix_recommendations"]["eligible_promotions"]
            self.assertFalse(res["matrix_recommendations"]["matrix_mutated"])
            self.assertTrue(promos)
            promo_pairs = {(p["pack"], p["dimension"], p["to"]) for p in promos}
            self.assertIn(("core_open_gate + mp4_3x2", "clip_xml_validated", "yes"), promo_pairs)
            self.assertIn(("mp4_3x2", "catalyst_verified", "yes"), promo_pairs)
            self.assertIn(("mp4_3x2", "nle_verified", "yes"), promo_pairs)
            self.assertIn(("mp4_3x2", "playback_verified", "yes"), promo_pairs)
            self.assertIn(("mp4_3x2", "field_ready", "yes"), promo_pairs)
            self.assertIn(("core_open_gate + mp4_3x2", "hardware_recorded", "yes"), promo_pairs)
            self.assertIn(("core_open_gate + mp4_3x2", "gyroflow_verified", "yes"), promo_pairs)

            # Clean-room report files written and redacted
            md_path = out_dir / "CONFORMANCE_REPORT.md"
            man_path = out_dir / "conformance_manifest.json"
            self.assertTrue(md_path.is_file())
            self.assertTrue(man_path.is_file())
            self.assertEqual(len(list(out_dir.iterdir())), 2)

            md_text = md_path.read_text(encoding="utf8")
            man_text = man_path.read_text(encoding="utf8")
            for forbidden_secret in (
                "deadbeef" * 8,
                "SECRET_BOOT_NONCE_VALUE_1234",
                "CT6_PRIVATE_DUMP_TRAP_0001",
                "SECRET_RAW_CT6_BYTES",
                "secret_cmdline",
            ):
                self.assertNotIn(forbidden_secret, md_text)
                self.assertNotIn(forbidden_secret, man_text)

        self.assertEqual(matrix_before, _sha256_file(sconf.SUPPORT_MATRIX_PATH))

    def test_export_calibration_patch_without_mutating_repo(self) -> None:
        cal_before = _sha256_file(sconf.CALIBRATION_PROFILES_PATH)
        patch = sconf.export_calibration_patch(
            body_id="fx3",
            fps="23.976p",
            measured_readout_ms=10.42,
            evidence_note="Measured on untouched 3840x2560 fast pan test clip C0004.MP4",
        )
        self.assertTrue(patch["ok"])
        self.assertTrue(patch["dry_run_only"])
        self.assertEqual(patch["body_id"], "fx3_702")
        self.assertEqual(patch["previous_evidence_level"], "estimated_from_imx510_line_ratio")
        self.assertEqual(patch["previous_frame_readout_time_ms"], 10.3)
        self.assertEqual(patch["new_evidence_level"], "hardware_measured")
        self.assertEqual(patch["measured_frame_readout_time_ms"], 10.42)
        self.assertAlmostEqual(patch["delta_ms"], 0.12, places=3)
        self.assertEqual(patch["patch_entry"]["evidence_level"], "hardware_measured")
        self.assertEqual(patch["gyroflow_preset_patch"]["frame_readout_time"], 10.42)

        with self.assertRaises(ValueError):
            sconf.export_calibration_patch("zve1_202", "23.976p", -1.0, "bad")
        with self.assertRaises(ValueError):
            sconf.export_calibration_patch("unknown_cam", "23.976p", 10.4, "bad")

        self.assertEqual(cal_before, _sha256_file(sconf.CALIBRATION_PROFILES_PATH))

    def test_cli_conformance_audit_json_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory(prefix="og_conf_cli_") as tmp:
            root = Path(tmp)
            clips_dir = root / "clips"
            session_dir = root / "sessions"
            out_dir = root / "report_out"
            _write_synthetic_bundle(clips_dir)
            _write_verified_live_sessions(session_dir, body_id="a7s3_501")

            cli_path = REPO_ROOT / "cli" / "studio_cli.py"
            proc = subprocess.run(
                [
                    sys.executable,
                    str(cli_path),
                    "conformance-audit",
                    "--body",
                    "a7s3_501",
                    "--clips-dir",
                    str(clips_dir),
                    "--session-dir",
                    str(session_dir),
                    "--out-dir",
                    str(out_dir),
                    "--measured-readout-ms",
                    "10.38",
                    "--gyroflow-ok",
                    "--nle-ok",
                    "--json",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            data = json.loads(proc.stdout)
            self.assertTrue(data["ok"])
            self.assertTrue(data["hardware_proof_ok"])
            self.assertTrue(data["conformance_ready"])
            self.assertEqual(data["metadata"]["body_id"], "a7s3_501")
            self.assertEqual(data["calibration_patch"]["new_evidence_level"], "hardware_measured")
            cli_promo_pairs = {
                (p["pack"], p["dimension"], p["to"])
                for p in data["matrix_recommendations"]["eligible_promotions"]
            }
            self.assertIn(("mp4_3x2", "clip_xml_validated", "yes"), cli_promo_pairs)
            self.assertTrue((out_dir / "CONFORMANCE_REPORT.md").is_file())
            self.assertTrue((out_dir / "conformance_manifest.json").is_file())

    def test_conformance_plan_cli_body_and_json(self) -> None:
        plan_script = REPO_ROOT / "cli" / "studio_conformance_plan.py"
        # 1. --body all --json
        proc_all = subprocess.run(
            [sys.executable, "-W", "error::ResourceWarning", "-B", str(plan_script), "--body", "all", "--json"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc_all.returncode, 0, proc_all.stderr)
        data = json.loads(proc_all.stdout)
        self.assertTrue(data["ok"])
        self.assertFalse(data["persistent_writes"])
        self.assertEqual([b["body_id"] for b in data["bodies"]], ["zve1_202", "a7s3_501", "fx3_702"])
        self.assertEqual(data["priority_queue"][0]["priority"], 1)
        self.assertEqual(data["priority_queue"][0]["body_id"], "zve1_202")
        zv = data["bodies"][0]
        zv_manifest = json.loads((REPO_ROOT / "kits" / "zve1_202" / "manifest.json").read_text(encoding="utf8"))
        v19_prefix = zv_manifest["steps"]["V19"]["sha256"][:8]
        self.assertEqual(zv["v19_helper"]["sha256_prefix"], v19_prefix)
        self.assertEqual(zv["priorities"][0]["target_design"], "ogfile2560_hs_s_zv_v3")
        self.assertEqual(zv["priorities"][0]["matrix_promotion"]["dimension"], "clip_xml_validated")
        self.assertGreaterEqual(data["section5_ct6_targets_count"], 9)
        zv_sec5 = zv["priorities"][1]["section5_verified_ct6_targets"]
        self.assertGreaterEqual(len(zv_sec5), 9)
        self.assertTrue(any("0x17f2728" in t["address_or_ptr"] for t in zv_sec5))
        self.assertTrue(any("0x199655c" in t["address_or_ptr"] for t in zv_sec5))

        # 2. --body fx3_702 --json + markdown output
        proc_fx3 = subprocess.run(
            [sys.executable, "-W", "error::ResourceWarning", "-B", str(plan_script), "--body", "fx3_702", "--json"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc_fx3.returncode, 0, proc_fx3.stderr)
        fx3_data = json.loads(proc_fx3.stdout)
        self.assertEqual([b["body_id"] for b in fx3_data["bodies"]], ["fx3_702"])
        fx3_p2 = fx3_data["bodies"][0]["priorities"][0]
        self.assertEqual(fx3_p2["priority"], 2)
        self.assertEqual(fx3_p2["optional_playback_pack"]["pack_id"], "fx3_playback")
        self.assertEqual(fx3_p2["optional_playback_pack"]["apply_steps"], ["P29"])

        proc_md = subprocess.run(
            [sys.executable, "-W", "error::ResourceWarning", "-B", str(plan_script), "--body", "zve1_202"],
            capture_output=True,
            text=True,
            check=False,
        )
        zv_manifest = json.loads((REPO_ROOT / "kits" / "zve1_202" / "manifest.json").read_text(encoding="utf8"))
        self.assertEqual(proc_md.returncode, 0, proc_md.stderr)
        self.assertIn(zv_manifest["steps"]["V19"]["sha256"][:8], proc_md.stdout)
        self.assertIn("Setup Guide…", proc_md.stdout)
        self.assertIn("Restore Stock RAM", proc_md.stdout)

    def test_conformance_plan_offline_selftest_and_clean_room(self) -> None:
        # In-process call ensures ResourceWarning / handle coverage under -W error::ResourceWarning
        res_direct = sconf_plan.run_offline_selftest()
        self.assertTrue(res_direct["ok"])
        self.assertEqual(res_direct["bodies_checked"], ["zve1_202", "a7s3_501", "fx3_702"])
        for bid in ("zve1_202", "a7s3_501", "fx3_702"):
            b_res = res_direct["results"][bid]
            self.assertTrue(b_res["ok"])
            self.assertTrue(b_res["clip_check_ok"])
            self.assertTrue(b_res["nrt_xml_complete"])
            self.assertEqual(b_res["embedded_nrt_tags"], ["<Device>", "<VideoLayout>", "<VideoFrame>"])
            self.assertEqual(b_res["sidecar_nrt_tags"], ["<Device>", "<VideoLayout>", "<VideoFrame>"])
            self.assertTrue(b_res["report_ok"])
            self.assertEqual(b_res["clips_scanned"], 2)
            self.assertEqual(b_res["clips_passed"], 2)
            self.assertEqual(b_res["clips_failed"], 0)

        # CLI --offline-selftest --json round-trip
        plan_script = REPO_ROOT / "cli" / "studio_conformance_plan.py"
        proc = subprocess.run(
            [sys.executable, "-W", "error::ResourceWarning", "-B", str(plan_script), "--offline-selftest", "--json"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        cli_res = json.loads(proc.stdout)
        self.assertTrue(cli_res["ok"])
        self.assertTrue(cli_res["selftest"])
        self.assertEqual(sconf.normalize_body_id("ILME-FX3A"), "fx3a_200")
        self.assertEqual(sconf.normalize_body_id("fx3a_202"), "fx3a_202")
        self.assertEqual(sconf.normalize_body_id("ILME-FX30"), "fx30_601")
        self.assertEqual(sconf.normalize_body_id("ILCE-6700"), "a6700_200")
        self.assertEqual(sconf.normalize_body_id("ILCE-7M4"), "a7iv_602")

        # Clean-room compliance check
        cr_res = verify_clean_room.verify_clean_room(REPO_ROOT)
        self.assertTrue(cr_res["ok"], cr_res.get("errors"))

    def test_conformance_plan_tracks_1_2_3_and_office_guide(self) -> None:
        plan = sconf_plan.build_conformance_plan(body="all")
        self.assertTrue(plan["ok"])
        for bp in plan["bodies"]:
            bid = bp["body_id"]
            self.assertIn("qualification_trials", bp)
            trials = bp["qualification_trials"]
            self.assertEqual(trials["trial_a_track2"]["apply_steps"], ["T19"])
            self.assertEqual(trials["trial_a_track2"]["putback_steps"], ["T20"])
            self.assertEqual(trials["trial_b_track1"]["apply_steps"], ["R16", "R19"])
            self.assertEqual(trials["trial_b_track1"]["putback_steps"], ["R20", "R17"])
            self.assertIn("screen_3x2", trials["trial_b_track1"]["incompatible_packs"])
            self.assertIn("hdmi32", trials["trial_b_track1"]["incompatible_packs"])
            self.assertIn("mp4_3x2", trials["trial_b_track1"]["incompatible_packs"])
            self.assertTrue(trials["trial_c_track3"]["standalone"])
            self.assertEqual(trials["trial_c_track3"]["apply_steps"], ["K5", "K16", "K29", "K19"])
            self.assertEqual(trials["trial_c_track3"]["putback_steps"], ["K20", "K30", "K17", "K6"])
            p4 = next((p for p in bp["priorities"] if p["priority"] == 4), None)
            self.assertIsNotNone(p4, f"Missing Priority 4 qualification entry for {bid}")
            self.assertEqual(p4["id"], f"{bid}_tracks_1_2_3_qualification")

        md = sconf_plan.render_plan_markdown(plan)
        self.assertIn("Tracks 1–3 Qualification Trials Matrix", md)
        self.assertIn("1920x1280 3:2", md)

        guide = (REPO_ROOT / "docs" / "OFFICE_CAMERA_TEST_GUIDE.md").read_text(encoding="utf8")
        for needle in (
            "Gate 2A",
            "studio_live_apply.py",
            "Gate 2B",
            "Trial A (Lowest Risk)",
            "high_bitrate_30p",
            "12.344 ms",
            "12.314 ms",
            "sr_runtime = 1",
            "Trial B (Daily Fallback)",
            "hfr_fallback",
            "R16",
            "R19",
            "59.94p",
            "119.88p",
            "Trial C (Experimental R&D)",
            "fhd60_3x2",
            "K5",
            "K16",
            "K29",
            "K19",
            "1920x1280",
            "LRC",
            "NV12",
            "S35",
            "bionz_clip_check.py",
            "studio_gyro.py",
        ):
            self.assertIn(needle, guide)

    def test_trial_a_2997p_25p_high_bitrate_30p_bundle(self) -> None:
        matrix_before = _sha256_file(sconf.SUPPORT_MATRIX_PATH)
        with tempfile.TemporaryDirectory(prefix="og_conf_trial_a_") as tmp:
            root = Path(tmp)
            clips_dir = root / "clips"
            session_dir = root / "sessions"
            (clips_dir / "OPEN_GATE").mkdir(parents=True)
            (clips_dir / "STOCK").mkdir(parents=True)

            xml_30 = bcc.build_synthetic_xml(3840, 2560, "hvc1", "29.970p", aspect_ratio="3:2", model_name="ILME-FX3")
            (clips_dir / "OPEN_GATE" / "C0101.MP4").write_bytes(
                bcc.build_synthetic_mp4(
                    3840, 2560, "hvc1", 30000, 1001, frame_count=30,
                    hvcc_level_idc=183, mdat_bytes=26_000_000, embedded_xml=xml_30,
                )
            )
            (clips_dir / "OPEN_GATE" / "C0101M01.XML").write_text(xml_30, encoding="utf8")

            xml_25 = bcc.build_synthetic_xml(3840, 2560, "hvc1", "25.000p", aspect_ratio="3:2", model_name="ILME-FX3")
            (clips_dir / "OPEN_GATE" / "C0102.MP4").write_bytes(
                bcc.build_synthetic_mp4(3840, 2560, "hvc1", 25000, 1000, frame_count=25, embedded_xml=xml_25)
            )
            (clips_dir / "OPEN_GATE" / "C0102M01.XML").write_text(xml_25, encoding="utf8")

            xml_st = bcc.build_synthetic_xml(3840, 2160, "hvc1", "29.970p", aspect_ratio="16:9", model_name="ILME-FX3")
            (clips_dir / "STOCK" / "C0103_stock.MP4").write_bytes(
                bcc.build_synthetic_mp4(3840, 2160, "hvc1", 30000, 1001, frame_count=30, embedded_xml=xml_st)
            )
            (clips_dir / "STOCK" / "C0103_stockM01.XML").write_text(xml_st, encoding="utf8")

            _write_verified_live_sessions(
                session_dir,
                body_id="fx3_702",
                active_packs=["core_open_gate", "mp4_3x2", "screen_3x2", "high_bitrate_30p"],
            )

            res = sconf.audit_conformance_bundle(
                clips_dir=clips_dir,
                body_id="fx3_702",
                session_dir=session_dir,
                gyroflow_ok=True,
                catalyst_ok=True,
                nle_ok=True,
            )
            self.assertTrue(res["ok"])
            self.assertTrue(res["hardware_proof_ok"])
            self.assertTrue(res["required_slots_ok"])
            self.assertTrue(res["conformance_ready"])
            self.assertTrue(res["conformance_slots"]["open_gate_29_970p"]["passed"])
            self.assertTrue(res["conformance_slots"]["open_gate_25_000p"]["passed"])
            self.assertTrue(res["conformance_slots"]["high_bitrate_30p_29_970p"]["passed"])
            promo_packs = {p["pack"] for p in res["matrix_recommendations"]["eligible_promotions"]}
            self.assertIn("high_bitrate_30p", promo_packs)
            self.assertIn("core_open_gate + mp4_3x2", promo_packs)
            self.assertNotIn("fhd60_3x2", promo_packs)
            self.assertNotIn("hfr_fallback", promo_packs)

        self.assertEqual(matrix_before, _sha256_file(sconf.SUPPORT_MATRIX_PATH))

    def test_trial_b_hfr_fallback_bundle(self) -> None:
        with tempfile.TemporaryDirectory(prefix="og_conf_trial_b_") as tmp:
            root = Path(tmp)
            clips_dir = root / "clips"
            session_dir = root / "sessions"
            (clips_dir / "OPEN_GATE").mkdir(parents=True)
            (clips_dir / "FALLBACK").mkdir(parents=True)

            xml_24 = bcc.build_synthetic_xml(3840, 2560, "hvc1", "23.976p", aspect_ratio="3:2", model_name="ILCE-7SM3")
            (clips_dir / "OPEN_GATE" / "C0201.MP4").write_bytes(
                bcc.build_synthetic_mp4(3840, 2560, "hvc1", 24000, 1001, frame_count=24, embedded_xml=xml_24)
            )
            (clips_dir / "OPEN_GATE" / "C0201M01.XML").write_text(xml_24, encoding="utf8")

            for fn, fps_lbl, ts, sd, fc in (
                ("C0202_fb60p", "59.940p", 60000, 1001, 60),
                ("C0203_fb120p", "119.880p", 120000, 1001, 120),
            ):
                x_fb = bcc.build_synthetic_xml(3840, 2160, "hvc1", fps_lbl, aspect_ratio="16:9", model_name="ILCE-7SM3")
                (clips_dir / "FALLBACK" / f"{fn}.MP4").write_bytes(
                    bcc.build_synthetic_mp4(3840, 2160, "hvc1", ts, sd, frame_count=fc, rtmd_samples=fc, embedded_xml=x_fb)
                )
                (clips_dir / "FALLBACK" / f"{fn}M01.XML").write_text(x_fb, encoding="utf8")

            _write_verified_live_sessions(
                session_dir,
                body_id="a7s3_501",
                active_packs=["core_open_gate", "hfr_fallback"],
            )

            res = sconf.audit_conformance_bundle(
                clips_dir=clips_dir,
                body_id="a7s3_501",
                session_dir=session_dir,
                gyroflow_ok=True,
                catalyst_ok=True,
                nle_ok=True,
            )
            self.assertTrue(res["ok"])
            self.assertTrue(res["hardware_proof_ok"])
            self.assertTrue(res["required_slots_ok"])
            self.assertTrue(res["conformance_ready"])
            self.assertEqual(res["clips_failed"], 0)
            self.assertTrue(res["conformance_slots"]["open_gate_23_976p"]["passed"])
            self.assertTrue(res["conformance_slots"]["hfr_fallback_16x9"]["passed"])
            self.assertEqual(res["conformance_slots"]["hfr_fallback_16x9"]["count"], 2)
            promo_packs = {p["pack"] for p in res["matrix_recommendations"]["eligible_promotions"]}
            self.assertIn("hfr_fallback", promo_packs)
            self.assertNotIn("mp4_3x2", promo_packs)
            self.assertNotIn("fhd60_3x2", promo_packs)

    def test_trial_c_fhd60_3x2_standalone_1920x1280_bundle(self) -> None:
        with tempfile.TemporaryDirectory(prefix="og_conf_trial_c_") as tmp:
            root = Path(tmp)
            clips_dir = root / "clips"
            session_dir = root / "sessions"
            (clips_dir / "FHD60").mkdir(parents=True)
            (clips_dir / "STOCK").mkdir(parents=True)

            for fn, fps_lbl, ts, sd, fc in (
                ("C0301_fhd60", "59.940p", 60000, 1001, 60),
                ("C0302_fhd50", "50.000p", 50000, 1000, 50),
            ):
                x_fhd = bcc.build_synthetic_xml(1920, 1280, "hvc1", fps_lbl, aspect_ratio="3:2", model_name="ZV-E1")
                (clips_dir / "FHD60" / f"{fn}.MP4").write_bytes(
                    bcc.build_synthetic_mp4(
                        1920, 1280, "hvc1", ts, sd, frame_count=fc, rtmd_samples=fc,
                        hvcc_level_idc=153, embedded_xml=x_fhd,
                    )
                )
                (clips_dir / "FHD60" / f"{fn}M01.XML").write_text(x_fhd, encoding="utf8")

            x_st = bcc.build_synthetic_xml(1920, 1080, "hvc1", "59.940p", aspect_ratio="16:9", model_name="ZV-E1")
            (clips_dir / "STOCK" / "C0303_stock.MP4").write_bytes(
                bcc.build_synthetic_mp4(1920, 1080, "hvc1", 60000, 1001, frame_count=60, rtmd_samples=60, embedded_xml=x_st)
            )
            (clips_dir / "STOCK" / "C0303_stockM01.XML").write_text(x_st, encoding="utf8")

            _write_verified_live_sessions(
                session_dir,
                body_id="zve1_202",
                active_packs=["fhd60_3x2"],
            )

            res = sconf.audit_conformance_bundle(
                clips_dir=clips_dir,
                body_id="zve1_202",
                session_dir=session_dir,
                gyroflow_ok=True,
                catalyst_ok=True,
                nle_ok=True,
            )
            self.assertTrue(res["ok"])
            self.assertTrue(res["hardware_proof_ok"])
            self.assertTrue(res["required_slots_ok"])
            self.assertTrue(res["conformance_ready"])
            self.assertEqual(res["clips_failed"], 0)
            self.assertTrue(res["conformance_slots"]["open_gate_23_976p"]["optional"])
            self.assertFalse(res["conformance_slots"]["fhd60_3x2_1920x1280"]["optional"])
            self.assertTrue(res["conformance_slots"]["fhd60_3x2_1920x1280"]["passed"])
            self.assertEqual(res["conformance_slots"]["fhd60_3x2_1920x1280"]["count"], 2)
            promo_packs = {p["pack"] for p in res["matrix_recommendations"]["eligible_promotions"]}
            self.assertEqual(promo_packs, {"fhd60_3x2"})

    def test_conformance_plan_tracks_selftest_cli(self) -> None:
        res_direct = sconf_plan.run_track_trials_selftest()
        self.assertTrue(res_direct["ok"])
        self.assertEqual(res_direct["bodies_checked"], ["zve1_202", "a7s3_501", "fx3_702"])
        for bid in ("zve1_202", "a7s3_501", "fx3_702"):
            self.assertTrue(res_direct["results"][bid]["ok"])
            self.assertTrue(res_direct["results"][bid]["trial_a_ok"])
            self.assertTrue(res_direct["results"][bid]["trial_b_ok"])
            self.assertTrue(res_direct["results"][bid]["trial_c_ok"])

        plan_script = REPO_ROOT / "cli" / "studio_conformance_plan.py"
        proc = subprocess.run(
            [sys.executable, "-W", "error::ResourceWarning", "-B", str(plan_script), "--tracks-selftest", "--json"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        cli_res = json.loads(proc.stdout)
        self.assertTrue(cli_res["ok"])
        self.assertTrue(cli_res["selftest"])
        self.assertEqual(sconf.normalize_body_id("ILME-FX3A"), "fx3a_200")
        self.assertEqual(sconf.normalize_body_id("fx3a_202"), "fx3a_202")
        self.assertEqual(sconf.normalize_body_id("ILME-FX30"), "fx30_601")
        self.assertEqual(sconf.normalize_body_id("ILCE-6700"), "a6700_200")
        self.assertEqual(sconf.normalize_body_id("ILCE-7M4"), "a7iv_602")


if __name__ == "__main__":
    unittest.main()
