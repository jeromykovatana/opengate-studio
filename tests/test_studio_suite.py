#!/usr/bin/env python3
"""Unit and integration test suite for opengate-studio."""
from __future__ import annotations

import json
import os
import stat
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
CLI_DIR = REPO_ROOT / "cli"
SCRIPTS_DIR = REPO_ROOT / "scripts"
CT1_DIR = REPO_ROOT / "transport" / "camera_tests" / "CT1_usb_first_contact"
for p in (CLI_DIR, SCRIPTS_DIR, CT1_DIR):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import bionz_clip_check as bcc  # noqa: E402
import verify_clean_room as vcr  # noqa: E402

STUDIO_CLI = CLI_DIR / "studio_cli.py"
STEP_RUN = CLI_DIR / "studio_step_run.py"
LIVE_APPLY = CLI_DIR / "studio_live_apply.py"
RUN_LIVE_SH = REPO_ROOT / "macos" / "run_live_terminal.sh"
RUN_LIVE_INAPP_SH = REPO_ROOT / "macos" / "run_live_inapp.sh"
SETUP_CMD = REPO_ROOT / "setup_and_open_mac.command"


def _find_transport_python() -> str:
    for cand in (
        Path(sys.executable),
        REPO_ROOT / ".venv" / "bin" / "python",
        REPO_ROOT.parent / ".venv" / "bin" / "python",
    ):
        if cand.is_file():
            chk = subprocess.run(
                [str(cand), "-B", "-c", "import Cryptodome"],
                capture_output=True,
                text=True,
            )
            if chk.returncode == 0:
                return str(cand)
    return sys.executable


TRANSPORT_PYTHON = _find_transport_python()


def run_cli(*args: str) -> tuple[int, dict]:
    proc = subprocess.run(
        [sys.executable, "-B", str(STUDIO_CLI), *args],
        capture_output=True,
        text=True,
        encoding="utf8",
    )
    data = json.loads(proc.stdout) if proc.stdout.strip() else {}
    return proc.returncode, data


class ClipCheckTests(unittest.TestCase):
    def test_selftest_all_cases(self) -> None:
        self.assertTrue(bcc.run_selftest(verbose=False))

    def test_codecs_fps_xml_and_rtmd_variants(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # 1. ZV-E1 hvc1 23.976p + embedded XML + M01.XML + rtmd
            p1 = root / "C0001.MP4"
            x1 = root / "C0001M01.XML"
            xml1 = bcc.build_synthetic_xml(3840, 2560, "hvc1", "23.976p")
            p1.write_bytes(bcc.build_synthetic_mp4(3840, 2560, "hvc1", 24000, 1001, embedded_xml=xml1))
            x1.write_text(xml1, encoding="utf8")
            rep1, _ = bcc.inspect_clip(p1, body="zve1")
            self.assertTrue(rep1["ok"])
            self.assertEqual(rep1["display_aspect"], "3:2")
            self.assertEqual(rep1["codec"], "hvc1")
            self.assertEqual(rep1["fps"], "23.976p")
            self.assertTrue(rep1["vprf_3x2"])
            self.assertTrue(rep1["xml_3x2"])
            self.assertTrue(rep1["rtmd_gyro_present"])
            self.assertEqual(rep1["rtmd_samples"], 24)

            # 2. FX3 avc1 (XAVC S-I) 25.000p
            p2 = root / "C0002.MP4"
            p2.write_bytes(bcc.build_synthetic_mp4(3840, 2560, "avc1", 25000, 1000))
            rep2, _ = bcc.inspect_clip(p2, body="fx3")
            self.assertTrue(rep2["ok"])
            self.assertEqual(rep2["codec"], "avc1")
            self.assertEqual(rep2["fps"], "25.000p")
            self.assertIsNone(rep2["xml_3x2"])

            # 3. Squeezed 16:9 XML must fail
            p3 = root / "C0003.MP4"
            x3 = root / "C0003M01.XML"
            p3.write_bytes(bcc.build_synthetic_mp4(3840, 2560, "hvc1", 24000, 1001))
            x3.write_text(bcc.build_synthetic_xml(3840, 2560, "hvc1", "23.976p", aspect_ratio="16:9"), encoding="utf8")
            rep3, _ = bcc.inspect_clip(p3, xml_path=x3, body="s3")
            self.assertFalse(rep3["ok"])
            self.assertFalse(rep3["xml_3x2"])

            # 4. Stripped rtmd (cdsc missing) must fail
            p4 = root / "C0004.MP4"
            p4.write_bytes(bcc.build_synthetic_mp4(3840, 2560, "hvc1", 24000, 1001, rtmd_cdsc=False))
            rep4, _ = bcc.inspect_clip(p4, body="zve1")
            self.assertFalse(rep4["ok"])
            self.assertFalse(rep4["rtmd_gyro_present"])

            # 5. 29.970p + AVC L5.1 MB warning + duration/bitrate/cadence telemetry
            p5 = root / "C0005.MP4"
            p5.write_bytes(
                bcc.build_synthetic_mp4(
                    3840, 2560, "avc1", 30000, 1001,
                    frame_count=30, avcc_level_idc=51, mdat_bytes=100000,
                )
            )
            rep5, _ = bcc.inspect_clip(p5, body="fx3")
            self.assertTrue(rep5["ok"])
            self.assertEqual(rep5["fps"], "29.970p")
            self.assertEqual(rep5["frame_count"], 30)
            self.assertGreater(rep5["duration_sec"], 0.9)
            self.assertGreater(rep5["avg_bitrate_mbps"], 0.0)
            self.assertTrue(rep5["cadence_constant"])
            self.assertTrue(rep5["avc_l51_mb_warning"])
            self.assertIn("L5.1", rep5["codec_profile_level"])

            # 6. Directory batch scan with stock + open-gate clips
            batch_dir = root / "batch"
            batch_dir.mkdir()
            (batch_dir / "A1_stock.MP4").write_bytes(bcc.build_synthetic_mp4(3840, 2160, "hvc1", 24000, 1001))
            (batch_dir / "B1_og.MP4").write_bytes(bcc.build_synthetic_mp4(3840, 2560, "hvc1", 24000, 1001))
            batch = bcc.inspect_directory(batch_dir, expect="auto", body="fx3")
            self.assertTrue(batch["ok"])
            self.assertEqual(batch["clips_scanned"], 2)
            self.assertEqual(batch["clips_passed"], 2)
            self.assertEqual(batch["clips_failed"], 0)

    def test_top_level_sony_uuid_prof_and_meta_xml_boxes(self) -> None:
        import struct
        import studio_gyro as sg

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            raw = bytearray(bcc.build_synthetic_mp4(3840, 2560, "hvc1", 24000, 1001, hvcc_level_idc=150))
            # Move embedded uuid(SONY_PROF_UUID) out of moov to top level (replace inside moov with 'free')
            idx = raw.find(bcc.SONY_PROF_UUID)
            self.assertGreater(idx, 8)
            box_start = idx - 8
            (box_len,) = struct.unpack_from(">I", raw, box_start)
            top_uuid_prof = bytes(raw[box_start : box_start + box_len])
            raw[box_start + 4 : box_start + 8] = b"free"
            raw[box_start + 8 : box_start + box_len] = b"\x00" * (box_len - 8)

            hdlr_xml = bcc._fullbox(b"hdlr", 0, 0, struct.pack(">4s4sIII", b"\x00\x00\x00\x00", b"nrtm", 0, 0, 0) + b"\x00")

            # 1. Truncated XML (<VideoFrame/> without <VideoLayout> or <Device manufacturer='Sony'>) must fail
            trunc_xml = (
                '<?xml version="1.0" encoding="UTF-8"?>\n'
                '<NonRealTimeMeta xmlns="urn:schemas-professionalDisc:nonRealTimeMeta:ver.2.20">\n'
                '  <VideoFormat><VideoRecPort port="DIRECT"/><VideoFrame/></VideoFormat>\n'
                '  <Lens modelName="FE 24mm F1.4 GM"/>\n'
                '</NonRealTimeMeta>\n'
            )
            trunc_meta = bcc._fullbox(b"meta", 0, 0, hdlr_xml + bcc._fullbox(b"xml ", 0, 0, trunc_xml.encode("utf8")))
            mp4_trunc = root / "TRUNCATED_SONY.MP4"
            mp4_trunc.write_bytes(bytes(raw) + top_uuid_prof + trunc_meta)

            rep_bad, _ = bcc.inspect_clip(mp4_trunc, expect="open-gate", body="zve1_202")
            self.assertFalse(rep_bad["ok"], rep_bad)
            self.assertFalse(rep_bad["xml_3x2"], rep_bad)
            self.assertTrue(any("Device manufacturer='Sony'" in msg for msg in rep_bad["issues"]), rep_bad["issues"])

            gd_bad = sg.diagnose_clip_gyro(mp4_trunc, body="zve1_202", expect="open-gate")
            self.assertFalse(gd_bad["ready_for_gyroflow"], gd_bad)

            # 2. repair_nrt_xml_copy must produce a valid 3:2 copy with identical prefix & Device tag
            mp4_repaired = root / "repaired" / "REPAIRED_SONY.MP4"
            res_rep = bcc.repair_nrt_xml_copy(mp4_trunc, mp4_repaired, body="zve1_202")
            self.assertTrue(res_rep["ok"], res_rep)
            self.assertTrue(res_rep["prefix_identical"], res_rep)
            self.assertTrue(res_rep["device_tag_added"], res_rep)
            prefix_len = res_rep["meta_offset"]
            self.assertEqual(mp4_repaired.read_bytes()[:prefix_len], mp4_trunc.read_bytes()[:prefix_len])

            rep_ok, _ = bcc.inspect_clip(mp4_repaired, expect="open-gate", body="zve1_202")
            self.assertTrue(rep_ok["ok"], rep_ok)
            self.assertTrue(rep_ok["xml_3x2"], rep_ok)
            gd_rep = sg.diagnose_clip_gyro(mp4_repaired, body="zve1_202", expect="open-gate")
            self.assertTrue(gd_rep["ready_for_gyroflow"], gd_rep)
            self.assertTrue(gd_rep["ready_for_catalyst"], gd_rep)

            # 3. Native fixed V19 XML (videoCodec="HEVC_3840_2160_M10P@L5HT" + VideoLayout 3840x2560 + Device Sony) passes
            native_xml = (
                '<?xml version="1.0" encoding="UTF-8"?>\n'
                '<NonRealTimeMeta xmlns="urn:schemas-professionalDisc:nonRealTimeMeta:ver.2.20">\n'
                '  <VideoFormat>\n'
                '    <VideoRecPort port="DIRECT"/>\n'
                '    <VideoFrame videoCodec="HEVC_3840_2160_M10P@L5HT" captureFps="23.98p" formatFps="23.98p"/>\n'
                '    <VideoLayout pixel="3840" numOfVerticalLine="2560"/>\n'
                '  </VideoFormat>\n'
                '  <Device manufacturer="Sony" modelName="ZV-E1" serialNo="4294967295"/>\n'
                '  <Lens modelName="FE 24mm F1.4 GM"/>\n'
                '</NonRealTimeMeta>\n'
            )
            native_meta = bcc._fullbox(b"meta", 0, 0, hdlr_xml + bcc._fullbox(b"xml ", 0, 0, native_xml.encode("utf8")))
            mp4_native = root / "NATIVE_V19.MP4"
            mp4_native.write_bytes(bytes(raw) + top_uuid_prof + native_meta)

            rep_nat, _ = bcc.inspect_clip(mp4_native, expect="open-gate", body="zve1_202")
            self.assertTrue(rep_nat["ok"], rep_nat)
            self.assertTrue(rep_nat["vprf_3x2"], rep_nat)
            self.assertTrue(rep_nat["embedded_xml_present"], rep_nat)
            self.assertTrue(rep_nat["xml_3x2"], rep_nat)
            self.assertEqual(rep_nat["issues"], [])

            gd_nat = sg.diagnose_clip_gyro(mp4_native, body="zve1_202", expect="open-gate")
            self.assertTrue(gd_nat["ready_for_gyroflow"], gd_nat)
            self.assertTrue(gd_nat["ready_for_catalyst"], gd_nat)

    def test_fhd60_3x2_and_hfr_fallback_clip_validation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            p_fhd_hevc = root / "FHD60_HEVC.MP4"
            x_fhd_hevc = root / "FHD60_HEVCM01.XML"
            xml_fhd_hevc = bcc.build_synthetic_xml(1920, 1280, "hvc1", "59.940p")
            p_fhd_hevc.write_bytes(
                bcc.build_synthetic_mp4(1920, 1280, "hvc1", 60000, 1001, hvcc_level_idc=153, embedded_xml=xml_fhd_hevc)
            )
            x_fhd_hevc.write_text(xml_fhd_hevc, encoding="utf8")
            rep1, _ = bcc.inspect_clip(p_fhd_hevc, expect="open-gate", body="s3")
            self.assertTrue(rep1["ok"], rep1)
            self.assertEqual(rep1["display_aspect"], "3:2")
            self.assertEqual(rep1["fps"], "59.940p")
            self.assertTrue(rep1["vprf_3x2"])
            self.assertTrue(rep1["xml_3x2"])

            p_fhd_avc = root / "FHD50_AVC.MP4"
            p_fhd_avc.write_bytes(bcc.build_synthetic_mp4(1920, 1280, "avc1", 50000, 1000, avcc_level_idc=51))
            rep2, _ = bcc.inspect_clip(p_fhd_avc, expect="open-gate", body="fx3")
            self.assertTrue(rep2["ok"], rep2)
            self.assertEqual(rep2["fps"], "50.000p")
            self.assertFalse(rep2["avc_l51_mb_warning"])

            p_low_lvl = root / "FHD60_LOW_LVL.MP4"
            p_low_lvl.write_bytes(bcc.build_synthetic_mp4(1920, 1280, "avc1", 60000, 1001, avcc_level_idc=41))
            rep_low, _ = bcc.inspect_clip(p_low_lvl, expect="open-gate", body="zve1")
            self.assertFalse(rep_low["ok"])
            self.assertTrue(any("L5.0" in msg for msg in rep_low["issues"]), rep_low["issues"])

            p_4k60 = root / "UHD60_OG.MP4"
            p_4k60.write_bytes(bcc.build_synthetic_mp4(3840, 2560, "hvc1", 60000, 1001))
            rep_4k60, _ = bcc.inspect_clip(p_4k60, expect="open-gate", body="s3")
            self.assertFalse(rep_4k60["ok"])
            p_2k24 = root / "FHD24_OG.MP4"
            p_2k24.write_bytes(bcc.build_synthetic_mp4(1920, 1280, "hvc1", 24000, 1001))
            rep_2k24, _ = bcc.inspect_clip(p_2k24, expect="open-gate", body="s3")
            self.assertFalse(rep_2k24["ok"])

            bdir = root / "hfr_batch"
            bdir.mkdir()
            (bdir / "A_4K60_FB.MP4").write_bytes(bcc.build_synthetic_mp4(3840, 2160, "hvc1", 60000, 1001))
            (bdir / "B_1080_120_FB.MP4").write_bytes(bcc.build_synthetic_mp4(1920, 1080, "hvc1", 120000, 1001))
            (bdir / "C_2K60_OG.MP4").write_bytes(bcc.build_synthetic_mp4(1920, 1280, "hvc1", 60000, 1001, hvcc_level_idc=153))
            batch = bcc.inspect_directory(bdir, expect="auto", body="fx3")
            self.assertTrue(batch["ok"], batch)
            self.assertEqual(batch["clips_scanned"], 3)
            self.assertEqual(batch["clips_passed"], 3)
            self.assertEqual([c["expected_mode"] for c in batch["clips"]], ["stock", "stock", "open-gate"])


class StudioCliTests(unittest.TestCase):
    def test_list_bodies_and_verify_pins(self) -> None:
        rc, bodies = run_cli("list-bodies", "--json")
        self.assertEqual(rc, 0)
        ids = {b["body_id"] for b in bodies["bodies"]}
        expected_ids = {p.name for p in (REPO_ROOT / "kits").iterdir() if p.is_dir()}
        self.assertEqual(ids, expected_ids)
        self.assertIn("zve1_202", ids)
        for b in bodies["bodies"]:
            self.assertTrue(b["pins_ok"], f"Pins failed for {b['body_id']}")

        rc2, pins = run_cli("verify-pins", "--json")
        self.assertEqual(rc2, 0)
        self.assertTrue(pins["ok"])
        self.assertGreaterEqual(pins["checked_files"], 40)

    def test_preflight_gate_apply_fallback_and_putback(self) -> None:
        for body_id in ("zve1_202", "a7s3_501", "fx3_702"):
            with tempfile.TemporaryDirectory() as tmp:
                # 1. Applying without preflight must fail
                rc_no, _ = run_cli("apply", "--body", body_id, "--packs", "mp4_3x2", "--mock-camera", "--session-dir", tmp, "--json")
                self.assertNotEqual(rc_no, 0)

                # 2. mixed_powerswitch preflight returns ready=False and blocks apply
                rc_mix, pre_mix = run_cli(
                    "preflight", "--body", body_id, "--mock-camera", "--mock-state", "mixed_powerswitch",
                    "--session-dir", tmp, "--json",
                )
                self.assertEqual(rc_mix, 0)
                self.assertFalse(pre_mix["ready"])
                self.assertEqual(pre_mix["state"], "not_ready")
                rc_blk, _ = run_cli("apply", "--body", body_id, "--packs", "mp4_3x2", "--mock-camera", "--session-dir", tmp, "--json")
                self.assertNotEqual(rc_blk, 0)

                # 3. Stock preflight unlocks apply
                rc_stk, pre_stk = run_cli(
                    "preflight", "--body", body_id, "--mock-camera", "--mock-state", "stock",
                    "--session-dir", tmp, "--json",
                )
                self.assertEqual(rc_stk, 0)
                self.assertTrue(pre_stk["ready"])
                self.assertEqual(pre_stk["state"], "stock")

                # 4. Apply all packs
                rc_app, app = run_cli(
                    "apply", "--body", body_id, "--packs", "mp4_3x2,screen_3x2,hdmi32,high_bitrate,xavc_si",
                    "--mock-camera", "--session-dir", tmp, "--json",
                )
                self.assertEqual(rc_app, 0)
                self.assertTrue(app["ok"])
                self.assertIn("V19", app["steps_run"])
                self.assertIn("H16", app["steps_run"])
                self.assertIn("B19", app["steps_run"])
                self.assertIn("I19", app["steps_run"])
                self.assertEqual(app["closing_dump_verdict"], "VERDICT READY (open gate applied)")

                # 5. Apply without mp4_3x2 substitutes fallback L19
                rc_fb, fb = run_cli(
                    "apply", "--body", body_id, "--packs", "hdmi32",
                    "--mock-camera", "--session-dir", tmp, "--json",
                )
                self.assertEqual(rc_fb, 0)
                self.assertIn("L19", fb["steps_run"])
                self.assertNotIn("V19", fb["steps_run"])

                # 6. Putback resets mock state to stock
                rc_put, put = run_cli(
                    "putback", "--body", body_id, "--packs", "mp4_3x2,screen_3x2,hdmi32,high_bitrate,xavc_si",
                    "--mock-camera", "--session-dir", tmp, "--json",
                )
                self.assertEqual(rc_put, 0)
                self.assertTrue(put["ok"])
                self.assertEqual(put["state"], "stock")
                self.assertIn("V20", put["steps_run"])

    def test_fx3_playback_pack_apply_putback_and_default_disabled(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            rc_pre, pre = run_cli(
                "preflight", "--body", "fx3_702", "--mock-camera", "--mock-state", "stock",
                "--session-dir", tmp, "--json",
            )
            self.assertEqual(rc_pre, 0)
            self.assertTrue(pre["ready"])

            # Default apply (no --packs) excludes fx3_playback because default_enabled=false
            rc_def, app_def = run_cli("apply", "--body", "fx3_702", "--mock-camera", "--session-dir", tmp, "--json")
            self.assertEqual(rc_def, 0)
            self.assertNotIn("fx3_playback", app_def["active_packs"])
            self.assertNotIn("P29", app_def["steps_run"])

            # Explicit fx3_playback applies P29 and puts back P30 before V20/core_open_gate
            rc_app, app = run_cli(
                "apply", "--body", "fx3_702", "--packs", "mp4_3x2,screen_3x2,fx3_playback",
                "--mock-camera", "--session-dir", tmp, "--json",
            )
            self.assertEqual(rc_app, 0)
            self.assertTrue(app["ok"])
            self.assertIn("fx3_playback", app["active_packs"])
            self.assertIn("P29", app["steps_run"])

            rc_put, put = run_cli("putback", "--body", "fx3_702", "--mock-camera", "--session-dir", tmp, "--json")
            self.assertEqual(rc_put, 0)
            self.assertTrue(put["ok"])
            self.assertEqual(put["state"], "stock")
            self.assertIn("P30", put["steps_run"])
            self.assertLess(put["steps_run"].index("P30"), put["steps_run"].index("V20"))
            self.assertLess(put["steps_run"].index("P30"), put["steps_run"].index("L17"))

        # Other bodies omit fx3_playback and still resolve default putback cleanly
        for other_body in ("zve1_202", "a7s3_501"):
            with tempfile.TemporaryDirectory() as tmp:
                rc_put_other, put_other = run_cli("putback", "--body", other_body, "--mock-camera", "--session-dir", tmp, "--json")
                self.assertEqual(rc_put_other, 0)
                self.assertNotIn("P30", put_other["steps_run"])

    def test_check_clip_via_cli(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            mp4 = root / "CLIP01.MP4"
            xml = root / "CLIP01M01.XML"
            xml_txt = bcc.build_synthetic_xml(3840, 2560, "hvc1", "23.976p")
            mp4.write_bytes(bcc.build_synthetic_mp4(3840, 2560, "hvc1", 24000, 1001, embedded_xml=xml_txt))
            xml.write_text(xml_txt, encoding="utf8")
            rc, res = run_cli("check-clip", str(mp4), "--xml", str(xml), "--json")
            self.assertEqual(rc, 0)
            self.assertTrue(res["ok"])
            self.assertEqual(res["width"], 3840)
            self.assertEqual(res["height"], 2560)

    def test_live_usb_refused_without_approval(self) -> None:
        rc, res = run_cli("preflight", "--body", "zve1_202", "--live-usb", "--json")
        self.assertNotEqual(rc, 0)
        self.assertFalse(res["ok"])

    def test_latest_session_and_prepare_live_command(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            # 1. Empty session dir returns ok=True, found=False, exit 0
            rc_empty, empty = run_cli("latest-session", "--body", "zve1_202", "--session-dir", tmp, "--json")
            self.assertEqual(rc_empty, 0)
            self.assertTrue(empty["ok"])
            self.assertFalse(empty["found"])
            self.assertIsNone(empty["session_id"])
            self.assertIsNone(empty["kind"])
            self.assertFalse(empty["ready"])
            self.assertEqual(empty["state"], "unknown")
            self.assertEqual(empty["active_packs"], [])
            self.assertEqual(empty["steps_run"], [])

            # 2. After preflight -> latest-session reflects stock ready
            rc_pre, pre = run_cli(
                "preflight", "--body", "zve1_202", "--mock-camera", "--mock-state", "stock",
                "--session-dir", tmp, "--json",
            )
            self.assertEqual(rc_pre, 0)
            rc_ls1, ls1 = run_cli("latest-session", "--body", "zve1_202", "--session-dir", tmp, "--json")
            self.assertEqual(rc_ls1, 0)
            self.assertTrue(ls1["found"])
            self.assertEqual(ls1["session_id"], pre["session_id"])
            self.assertEqual(ls1["kind"], "preflight")
            self.assertTrue(ls1["ready"])
            self.assertEqual(ls1["state"], "stock")

            # 3. After apply -> latest-session reflects closing_dump applied + active_packs + steps_run
            rc_app, app = run_cli(
                "apply", "--body", "zve1_202", "--packs", "mp4_3x2,hdmi32",
                "--mock-camera", "--session-dir", tmp, "--json",
            )
            self.assertEqual(rc_app, 0)
            rc_ls2, ls2 = run_cli("latest-session", "--body", "zve1_202", "--session-dir", tmp, "--json")
            self.assertEqual(rc_ls2, 0)
            self.assertTrue(ls2["found"])
            self.assertEqual(ls2["kind"], "closing_dump")
            self.assertTrue(ls2["ready"])
            self.assertEqual(ls2["state"], "applied")
            self.assertEqual(ls2["active_packs"], app["active_packs"])
            self.assertEqual(ls2["steps_run"], app["steps_run"])

            # 4. After putback -> latest-session reflects putback stock
            rc_put, put = run_cli("putback", "--body", "zve1_202", "--mock-camera", "--session-dir", tmp, "--json")
            self.assertEqual(rc_put, 0)
            rc_ls3, ls3 = run_cli("latest-session", "--body", "zve1_202", "--session-dir", tmp, "--json")
            self.assertEqual(rc_ls3, 0)
            self.assertEqual(ls3["kind"], "putback")
            self.assertEqual(ls3["state"], "stock")
            self.assertEqual(ls3["steps_run"], put["steps_run"])

            # 5. prepare-live-command generates executable .command scripts without touching USB
            for action in ("preflight", "dump", "apply", "putback"):
                args = ["prepare-live-command", "--action", action, "--body", "a7s3_501", "--session-dir", tmp, "--json"]
                if action == "apply":
                    args.extend(["--packs", "mp4_3x2,screen_3x2,hdmi32"])
                rc_prep, prep = run_cli(*args)
                self.assertEqual(rc_prep, 0)
                self.assertTrue(prep["ok"])
                self.assertEqual(prep["action"], action)
                self.assertEqual(prep["body_id"], "a7s3_501")
                cmd_file = Path(prep["command_file"])
                self.assertTrue(cmd_file.is_file())
                self.assertTrue(bool(cmd_file.stat().st_mode & stat.S_IXUSR))
                self.assertIn("run_live_terminal.sh", prep["preview"])
                chk_sh = subprocess.run(["bash", "-n", str(cmd_file)], capture_output=True, text=True)
                self.assertEqual(chk_sh.returncode, 0, chk_sh.stderr)

    def test_tracks_1_to_3_apply_putback_and_exclusivity(self) -> None:
        import studio_cli

        loaded = studio_cli._load_manifests()

        for body_id in ("zve1_202", "a7s3_501", "fx3_702"):
            _, man = loaded[body_id]

            def_steps, def_active = studio_cli.resolve_pack_plan(man, "apply", None)
            self.assertNotIn("hfr_fallback", def_active)
            self.assertNotIn("high_bitrate_30p", def_active)
            self.assertNotIn("fhd60_3x2", def_active)
            self.assertNotIn("R16", def_steps)
            self.assertNotIn("T19", def_steps)
            self.assertNotIn("K5", def_steps)

            def_put, _ = studio_cli.resolve_pack_plan(man, "putback", None, saved_active_packs=[])
            for forbidden in ("R17", "R20", "K6", "K17", "K20", "K30"):
                self.assertNotIn(forbidden, def_put)

            for bad_combo in (
                "fhd60_3x2,mp4_3x2",
                "fhd60_3x2,hfr_fallback",
                "fhd60_3x2,high_bitrate_30p",
                "fhd60_3x2,core_open_gate",
                "hfr_fallback,mp4_3x2",
                "hfr_fallback,screen_3x2",
                "hfr_fallback,hdmi32",
            ):
                with self.assertRaises(ValueError, msg=f"{body_id} {bad_combo}"):
                    studio_cli.resolve_pack_plan(man, "apply", bad_combo)

            with tempfile.TemporaryDirectory() as tmp:
                rc_pre, pre = run_cli(
                    "preflight", "--body", body_id, "--mock-camera", "--mock-state", "stock",
                    "--session-dir", tmp, "--json",
                )
                self.assertEqual(rc_pre, 0)
                self.assertTrue(pre["ready"])

                rc_bad, bad_res = run_cli(
                    "apply", "--body", body_id, "--packs", "hfr_fallback,screen_3x2",
                    "--mock-camera", "--session-dir", tmp, "--json",
                )
                self.assertNotEqual(rc_bad, 0)
                self.assertFalse(bad_res["ok"])
                rc_prep_bad, _ = run_cli(
                    "prepare-live-command", "--action", "apply", "--body", body_id,
                    "--packs", "fhd60_3x2,mp4_3x2", "--session-dir", tmp, "--json",
                )
                self.assertNotEqual(rc_prep_bad, 0)

                rc_hfr, app_hfr = run_cli(
                    "apply", "--body", body_id, "--packs", "hfr_fallback,high_bitrate_30p,xavc_si",
                    "--mock-camera", "--session-dir", tmp, "--json",
                )
                self.assertEqual(rc_hfr, 0, app_hfr)
                self.assertEqual(app_hfr["active_packs"], ["core_open_gate", "hfr_fallback", "high_bitrate_30p", "xavc_si"])
                self.assertIn("R16", app_hfr["steps_run"])
                self.assertIn("R19", app_hfr["steps_run"])
                self.assertIn("T19", app_hfr["steps_run"])
                self.assertIn("I19", app_hfr["steps_run"])
                self.assertNotIn("V19", app_hfr["steps_run"])
                self.assertNotIn("L19", app_hfr["steps_run"])

                rc_hfr_put, put_hfr = run_cli(
                    "putback", "--body", body_id, "--mock-camera", "--session-dir", tmp, "--json",
                )
                self.assertEqual(rc_hfr_put, 0, put_hfr)
                self.assertIn("I20", put_hfr["steps_run"])
                self.assertIn("T20", put_hfr["steps_run"])
                self.assertIn("R20", put_hfr["steps_run"])
                self.assertIn("R17", put_hfr["steps_run"])

                rc_pre2, _ = run_cli(
                    "preflight", "--body", body_id, "--mock-camera", "--mock-state", "stock",
                    "--session-dir", tmp, "--json",
                )
                self.assertEqual(rc_pre2, 0)
                rc_fhd, app_fhd = run_cli(
                    "apply", "--body", body_id, "--packs", "fhd60_3x2",
                    "--mock-camera", "--session-dir", tmp, "--json",
                )
                self.assertEqual(rc_fhd, 0, app_fhd)
                self.assertEqual(app_fhd["active_packs"], ["fhd60_3x2"])
                self.assertEqual(app_fhd["steps_run"], ["K5", "K16", "K29", "K19"])

                rc_fhd_put, put_fhd = run_cli(
                    "putback", "--body", body_id, "--mock-camera", "--session-dir", tmp, "--json",
                )
                self.assertEqual(rc_fhd_put, 0, put_fhd)
                self.assertEqual(put_fhd["steps_run"], ["K20", "K30", "K17", "K6"])

                rc_fhd_put_exp, put_fhd_exp = run_cli(
                    "putback", "--body", body_id, "--packs", "fhd60_3x2",
                    "--mock-camera", "--session-dir", tmp, "--json",
                )
                self.assertEqual(rc_fhd_put_exp, 0, put_fhd_exp)
                self.assertEqual(put_fhd_exp["steps_run"], ["K20", "K30", "K17", "K6"])


class UsbTransportAndLiveOrchestratorTests(unittest.TestCase):
    @staticmethod
    def _build_synthetic_readonly_report(body_id: str, which: str, mode: str = "stock") -> bytes:
        import studio_step_run as ssr

        cfg = ssr.BODY_CONFIG[body_id]
        spec = ssr.load_body_expected(body_id)
        fw = cfg["firmware"]
        lines = [
            f"{cfg['reader']} {spec['label']} {which} for {cfg['header_model']} {fw}; read-only",
            "== file /proc/version",
            "Linux version 4.14.0",
            "== end 20 bytes",
            "== file /proc/cmdline",
            f"mem={spec['avcam_reserve']}",
            "== end 15 bytes",
            "== identity: files of this process",
        ]
        for fname, sha in spec["id_files"].items():
            lines.append(f"file {fname} path /usr/lib{fname} mapped 0x7f00000000")
            lines.append(f"  bytes 1024 sha256 {sha}  SAME as the {fw} update")
        lines.append("== identity: coprocessor code pages")
        for addr, sha in spec["id_pages"].items():
            lines.append(f"page {addr} sha256 {sha}  SAME as the {fw} update")
        lines.append("== coprocessor sites")
        for site in spec["cp_sites"]:
            name = site["name"]
            addr = site["address"]
            length = site["length"]
            if mode == "stock":
                state = "STOCK"
            elif site["soft"] and name in ("outsize_guard0", "outsize_guard1"):
                state = "STOCK"
            elif site["soft"] and name == "stored_record":
                state = "TARGET"
            elif body_id == "zve1_202" and name == "screen0":
                state = "STOCK"
            else:
                state = "TARGET"
            if length <= 16:
                lines.append(f"site {name} {addr} len {length} bytes {'00' * length}  {state}")
            else:
                lines.append(f"site {name} {addr} len {length} bytes differing from stock 0  {state}")
        lines.append("== main-processor sites: libmpr.so in this process")
        mp_state = "STOCK" if mode == "stock" else "TARGET"
        for i in range(spec["lm_sites"]):
            lines.append(f"lm {0x100000 + i * 4:#x} at {0x7f10000000 + i * 4:#x} bytes 00000000  {mp_state}")
        lines.append("== main-processor sites: av-cam.bin in kernel memory")
        for i, g in enumerate(spec["av_guards"]):
            lines.append(f"guard {g} {0x380000 + i * 0x100:#x} len 48  SAME")
        for i in range(spec["av_sites"]):
            lines.append(f"av {0x200000 + i * 4:#x} bytes 00000000  {mp_state}")
        lines.append("== summary")
        lines.append(
            "VERDICT READY (stock preflight)"
            if mode == "stock"
            else "VERDICT READY (open gate applied)"
        )
        lines.append("== done")
        lines.append("")
        return "\n".join(lines).encode("utf8")

    def test_ct1_common_resolves_pmca_from_any_cwd(self) -> None:
        env = dict(os.environ)
        env.pop("OPENGATE_CAMERA_PRIVATE", None)
        proc = subprocess.run(
            [
                TRANSPORT_PYTHON,
                "-B",
                "-c",
                (
                    f"import sys; sys.path.insert(0, {str(CT1_DIR)!r}); "
                    "import ct1_common as c; "
                    "assert c.check_pmca() == c.PMCA_COMMIT; "
                    "assert c.PMCA_ROOT.is_dir(); "
                    "assert c.PRIVATE_ROOT.name == 'camera_private' and c.PRIVATE_ROOT.parent.name == 'sessions'; "
                    "print('PMCA_OK')"
                ),
            ],
            cwd="/tmp",
            env=env,
            capture_output=True,
            text=True,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
        self.assertIn("PMCA_OK", proc.stdout)

    def test_step_run_selftests_all_bodies_and_steps(self) -> None:
        import studio_step_run as ssr

        self.assertEqual(ssr.step_level("check"), 101)
        self.assertEqual(ssr.step_level("dump"), 102)
        self.assertEqual(ssr.step_level("V19"), 619)
        self.assertEqual(ssr.step_level("H16"), 716)
        self.assertEqual(ssr.step_level("B19"), 819)
        self.assertEqual(ssr.step_level("I19"), 919)
        self.assertEqual(ssr.step_level("P29"), 1029)
        self.assertEqual(ssr.step_level("P30"), 1030)
        new_steps = (
            "R16", "R17", "R19", "R20", "T19", "T20",
            "K5", "K6", "K16", "K17", "K29", "K30", "K19", "K20",
            "M19", "M20", "Y19", "Y20", "N16", "N17", "D16", "D17", "X16", "X17", "P16", "P17",
            "A19", "A20", "E19", "E20",
        )
        new_levels = [ssr.step_level(s) for s in new_steps]
        self.assertEqual(len(new_levels), len(set(new_levels)))
        self.assertEqual(ssr.step_level("R16"), 1316)
        self.assertEqual(ssr.step_level("T19"), 1419)
        self.assertEqual(ssr.step_level("K29"), 1529)
        self.assertEqual(ssr.step_level("Y19"), 1619)
        self.assertEqual(ssr.step_level("Zprobe"), 104)
        self.assertEqual(ssr.step_level("A18"), 105)
        self.assertEqual(ssr.step_level("E18"), 106)
        self.assertEqual(ssr.step_level("A19"), 2219)
        self.assertEqual(ssr.step_level("E19"), 2319)

        for body_id in ("zve1_202", "a7s3_501", "fx3_702"):
            steps = [
                "check", "dump", "V19", "H16", "B19", "I19",
                "R16", "R19", "T19", "K5", "K16", "K29", "K19",
                "M19", "Y19", "N16", "D16", "X16", "P16",
            ]
            if body_id == "fx3_702":
                steps.extend(["P29", "P30"])
            if body_id == "zve1_202":
                steps.extend(["G16", "Zprobe", "Z19", "Z20", "A18", "A19", "A20", "E18", "E19", "E20"])
            for which in steps:
                proc = subprocess.run(
                    [TRANSPORT_PYTHON, "-B", str(STEP_RUN), "--body", body_id, which, "--selftest"],
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(proc.returncode, 0, f"{body_id} {which} failed:\n{proc.stderr}\n{proc.stdout}")
                self.assertIn("guard refuses all 15 forbidden packet classes", proc.stdout)

        for which in ("P29", "P30", "K29", "K30", "Zprobe", "Z19", "Z20", "A18", "A19", "E18", "E19"):
            dry_body = "fx3_702" if which.startswith("P") else ("zve1_202" if which[0] in ("Z", "A", "E") else "a7s3_501")
            dry = subprocess.run(
                [TRANSPORT_PYTHON, "-B", str(STEP_RUN), "--body", dry_body, which, "--dry-run"],
                capture_output=True,
                text=True,
            )
            self.assertEqual(dry.returncode, 0, f"{dry_body} {which} --dry-run failed:\n{dry.stderr}\n{dry.stdout}")
            self.assertIn("SET_FILE_PATH", dry.stdout)

        # Verify P29/P30 write-result parsing including level 29/30 UNDO INCOMPLETE format (no leading !!)
        done_res = ssr.parse_write_result(
            "P29",
            "avdec8k_fx3_v1",
            b"readcheck 1 level 29\neuid 0\n== level 29\nDONE: every site holds the target bytes (apply)\n== done, bytes written before this line: 0\n",
        )
        self.assertTrue(done_res["header_ok"])
        self.assertTrue(done_res["s3"]["ok"])
        self.assertEqual(done_res["s3"]["outcome"], "DONE")

        ntd_res = ssr.parse_write_result(
            "P30",
            "avdec8k_fx3_v1",
            b"readcheck 1 level 30\neuid 0\n== level 30\nNOTHING TO DO: every site already holds the target bytes (put back)\n== done, bytes written before this line: 0\n",
        )
        self.assertTrue(ntd_res["header_ok"])
        self.assertTrue(ntd_res["s3"]["ok"])
        self.assertEqual(ntd_res["s3"]["outcome"], "NOTHING TO DO")

        undo_res = ssr.parse_write_result(
            "P29",
            "avdec8k_fx3_v1",
            b"readcheck 1 level 29\neuid 0\n== level 29\nUNDO INCOMPLETE: main-processor memory may be partly changed; cold boot the camera before anything else\n== done, bytes written before this line: 0\n",
        )
        self.assertFalse(undo_res["s3"]["ok"])
        self.assertEqual(undo_res["s3"]["outcome"], "UNDO INCOMPLETE")

        # Benign diagnostic preamble notices (/proc/driver/pcie/* -EISDIR) must not fail valid writes,
        # while any '!!' inside action sections or non-EISDIR errors must fail closed.
        pcie_benign = ssr.parse_write_result(
            "L13",
            "dmmwb_zv_v1",
            (
                b"readcheck 1 level 13: dmmwb\n"
                b"euid 0\n"
                b"== dir /proc/driver/pcie\nentries 1\n"
                b"== file /proc/driver/pcie/0\n\n!! read failed -21\n\n== end 0 bytes\n"
                b"== level 13: apply the memory-manager word\n"
                b"DONE: the site holds the target bytes (apply)\n"
                b"== done, bytes written before this line: 100\n"
            ),
        )
        self.assertTrue(pcie_benign["s3"]["ok"])
        self.assertEqual(pcie_benign["problems"], 0)
        self.assertEqual(pcie_benign["s3"]["problem_lines"], [])
        self.assertEqual(pcie_benign["s3"]["diagnostic_problem_lines"], ["!! read failed -21"])

        in_level_err = ssr.parse_write_result(
            "L13",
            "dmmwb_zv_v1",
            (
                b"readcheck 1 level 13: dmmwb\n"
                b"euid 0\n"
                b"== level 13: apply the memory-manager word\n"
                b"!! read failed -21\n"
                b"DONE: the site holds the target bytes (apply)\n"
                b"== done, bytes written before this line: 100\n"
            ),
        )
        self.assertFalse(in_level_err["s3"]["ok"])
        self.assertEqual(in_level_err["problems"], 1)

        non_eisdir_pcie = ssr.parse_write_result(
            "L13",
            "dmmwb_zv_v1",
            (
                b"readcheck 1 level 13: dmmwb\n"
                b"euid 0\n"
                b"== file /proc/driver/pcie/0\n\n!! read failed -5\n\n== end 0 bytes\n"
                b"== level 13: apply the memory-manager word\n"
                b"DONE: the site holds the target bytes (apply)\n"
                b"== done, bytes written before this line: 100\n"
            ),
        )
        self.assertFalse(non_eisdir_pcie["s3"]["ok"])
        self.assertEqual(non_eisdir_pcie["problems"], 1)

    def test_readonly_report_parser_validates_and_rejects_tampering(self) -> None:
        import studio_step_run as ssr

        for body_id in ("zve1_202", "a7s3_501", "fx3_702"):
            stock_rep = self._build_synthetic_readonly_report(body_id, "check", mode="stock")
            parsed_stk = ssr.parse_readonly_result(body_id, "check", stock_rep)
            self.assertTrue(parsed_stk["header_ok"])
            self.assertTrue(parsed_stk["complete"])
            self.assertTrue(parsed_stk["s3"]["ready"])
            self.assertEqual(parsed_stk["s3"]["state"], "stock")
            self.assertEqual(parsed_stk["s3"]["verdict"], "VERDICT READY (stock preflight)")

            app_rep = self._build_synthetic_readonly_report(body_id, "dump", mode="applied")
            parsed_app = ssr.parse_readonly_result(body_id, "dump", app_rep)
            self.assertTrue(parsed_app["s3"]["ready"])
            self.assertEqual(parsed_app["s3"]["state"], "applied")
            self.assertEqual(parsed_app["s3"]["verdict"], "VERDICT READY (open gate applied)")

            # Benign diagnostic notices in /log before '== identity:' must not fail closing dump,
            # while '!!' inside verification sections must fail closed.
            if body_id == "zve1_202":
                diag_dump = app_rep.replace(
                    b"== identity:",
                    b"== dir /log\n!! read failed -21\n== file /log/boot\n!! truncated at 2048 bytes\n== identity:",
                    1,
                )
                res_diag = ssr.parse_readonly_result("zve1_202", "dump", diag_dump)
                self.assertTrue(res_diag["s3"]["ready"])
                self.assertEqual(res_diag["s3"]["state"], "applied")
                self.assertEqual(res_diag["problems"], 0)
                self.assertEqual(len(res_diag["s3"]["diagnostic_problem_lines"]), 2)

                cp_err = app_rep.replace(
                    b"== coprocessor sites",
                    b"== coprocessor memory, read-only\n!! read failed -21\n== coprocessor sites",
                    1,
                )
                res_cp = ssr.parse_readonly_result("zve1_202", "dump", cp_err)
                self.assertFalse(res_cp["s3"]["ready"])
                self.assertEqual(res_cp["problems"], 1)

            # Reject if identity differs or !! appears or guard differs
            bad_diff = stock_rep.replace(b"  SAME as the", b"  DIFFERS from the", 1)
            res_diff = ssr.parse_readonly_result(body_id, "check", bad_diff)
            self.assertFalse(res_diff["s3"]["ready"])
            self.assertEqual(res_diff["s3"]["verdict"], "VERDICT NOT READY")

            bad_guard = stock_rep.replace(b"len 48  SAME", b"len 48  DIFFERS", 1)
            res_guard = ssr.parse_readonly_result(body_id, "check", bad_guard)
            self.assertFalse(res_guard["s3"]["ready"])
            self.assertEqual(res_guard["s3"]["verdict"], "VERDICT NOT READY")

            bad_bang = stock_rep.replace(b"== summary", b"!! error injected\n== summary")
            res_bang = ssr.parse_readonly_result(body_id, "check", bad_bang)
            self.assertFalse(res_bang["s3"]["ready"])
            self.assertEqual(res_bang["s3"]["verdict"], "VERDICT NOT READY")

    def test_live_apply_dry_run_and_shell_scripts(self) -> None:
        for script in (RUN_LIVE_SH, SETUP_CMD):
            self.assertTrue(script.is_file())
            self.assertTrue(bool(script.stat().st_mode & stat.S_IXUSR), f"{script.name} not executable")
            chk = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True)
            self.assertEqual(chk.returncode, 0, chk.stderr)

        with tempfile.TemporaryDirectory() as tmp:
            for body_id in ("zve1_202", "a7s3_501", "fx3_702"):
                for action in ("preflight", "dump", "apply", "putback"):
                    args = [TRANSPORT_PYTHON, "-B", str(LIVE_APPLY), action, "--body", body_id, "--session-dir", tmp, "--dry-run"]
                    if action in ("apply", "putback"):
                        args.extend(["--packs", "mp4_3x2,screen_3x2,hdmi32,high_bitrate,xavc_si"])
                    proc = subprocess.run(args, capture_output=True, text=True)
                    self.assertEqual(proc.returncode, 0, f"{body_id} {action} dry-run failed:\n{proc.stderr}\n{proc.stdout}")
                    self.assertIn("Dry run only: nothing was sent to any device.", proc.stdout)
                for extra_packs in ("hfr_fallback,high_bitrate_30p,v60_cardspeed,pal25_hevc,nr_off", "fhd60_3x2"):
                    for action in ("apply", "putback"):
                        proc_ex = subprocess.run(
                            [TRANSPORT_PYTHON, "-B", str(LIVE_APPLY), action, "--body", body_id, "--packs", extra_packs, "--session-dir", tmp, "--dry-run"],
                            capture_output=True,
                            text=True,
                        )
                        self.assertEqual(proc_ex.returncode, 0, f"{body_id} {action} {extra_packs} dry-run failed:\n{proc_ex.stderr}\n{proc_ex.stdout}")
                        self.assertIn("Dry run only: nothing was sent to any device.", proc_ex.stdout)

            # run_live_terminal.sh --dry-run bypasses sudo cleanly
            if TRANSPORT_PYTHON == str(REPO_ROOT / ".venv" / "bin" / "python") or (REPO_ROOT.parent / ".venv" / "bin" / "python").is_file():
                proc_sh = subprocess.run(
                    ["/bin/bash", str(RUN_LIVE_SH), "apply", "--body", "zve1_202", "--packs", "mp4_3x2", "--session-dir", tmp, "--dry-run"],
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(proc_sh.returncode, 0, proc_sh.stderr + proc_sh.stdout)
                self.assertIn("Dry run only: nothing was sent to any device.", proc_sh.stdout)


class SyncAndRecoveryTests(unittest.TestCase):
    def test_known_libs_includes_manifests_earlier_and_extra(self) -> None:
        import studio_step_run as ssr

        known = ssr.known_libs()
        self.assertGreaterEqual(len(ssr.EARLIER_LIBS), 36)
        for sha in ssr.EARLIER_LIBS:
            self.assertIn(sha, known)
        for body_id in ("zve1_202", "a7s3_501", "fx3_702"):
            _, man = ssr.load_body_manifest(body_id)
            for entry in man["steps"].values():
                self.assertIn(entry["sha256"], known)

        test_sha = "a" * 64
        ssr.EXTRA_LIBS[test_sha] = "test extra"
        try:
            self.assertIn(test_sha, ssr.known_libs())
        finally:
            ssr.EXTRA_LIBS.pop(test_sha, None)

    def test_remove_library_cli_validation(self) -> None:
        bad = subprocess.run(
            [TRANSPORT_PYTHON, "-B", str(STEP_RUN), "--body", "fx3_702", "check", "--selftest", "--remove-library", "not-hex"],
            capture_output=True,
            text=True,
        )
        self.assertNotEqual(bad.returncode, 0)
        self.assertIn("Invalid --remove-library", bad.stderr + bad.stdout)

        good_sha = "0123456789abcdef" * 4
        good = subprocess.run(
            [TRANSPORT_PYTHON, "-B", str(STEP_RUN), "--body", "fx3_702", "check", "--selftest", "--remove-library", good_sha],
            capture_output=True,
            text=True,
        )
        self.assertEqual(good.returncode, 0, good.stderr + good.stdout)
        self.assertIn("leftover known libJit.so: auto-deleted first, then normal run completes", good.stdout)

    def test_live_apply_left_behind_and_frame_rate_hints(self) -> None:
        import studio_live_apply as sla

        for body_id in ("zve1_202", "a7s3_501", "fx3_702"):
            hint = sla.BODY_MOVIE_HINT[body_id]
            self.assertIn("24p/23.98p", hint)
            self.assertIn("25p PAL", hint)
            self.assertIn("30p/29.97p", hint)

        with tempfile.TemporaryDirectory() as tmp:
            old_env = os.environ.get("OPENGATE_CAMERA_PRIVATE")
            os.environ["OPENGATE_CAMERA_PRIVATE"] = tmp
            try:
                self.assertFalse(sla.left_behind())
                d = Path(tmp) / "CT6_20261126_000001"
                d.mkdir(parents=True)

                (d / "manifest.json").write_text(json.dumps({"results": {"ct6": {"library_on_camera_after": True}}}), encoding="utf8")
                self.assertTrue(sla.left_behind())

                (d / "manifest.json").write_text(json.dumps({"results": {"ct6": {"library_on_camera_after": None, "library_sent": True}}}), encoding="utf8")
                self.assertTrue(sla.left_behind())

                (d / "manifest.json").write_text(json.dumps({"results": {"ct6": {"library_on_camera_after": False, "library_sent": True}}}), encoding="utf8")
                self.assertFalse(sla.left_behind())
            finally:
                if old_env is None:
                    os.environ.pop("OPENGATE_CAMERA_PRIVATE", None)
                else:
                    os.environ["OPENGATE_CAMERA_PRIVATE"] = old_env

    def test_manifests_advertise_multirec_and_25p_30p_across_all_bodies(self) -> None:
        import studio_step_run as ssr

        for body_id in ("zve1_202", "a7s3_501", "fx3_702"):
            _, man = ssr.load_body_manifest(body_id)
            steps = man["steps"]
            self.assertIn("MULTI_REC", steps["L5"]["summary"])
            for k in ("L19", "L20", "V19", "V20", "I19", "I20"):
                self.assertIn("23.98p/25p/29.97p", steps[k]["summary"], f"{body_id} {k}")


class LiveInAppOrchestratorTests(unittest.TestCase):
    @staticmethod
    def _read_jsonl(path: Path) -> list[dict]:
        return [
            json.loads(line)
            for line in path.read_text(encoding="utf8").splitlines()
            if line.strip()
        ]

    @staticmethod
    def _extract_stdout_events(stdout: str) -> list[dict]:
        events = []
        for line in stdout.splitlines():
            if line.startswith("@OG_EVENT "):
                events.append(json.loads(line[len("@OG_EVENT "):]))
        return events

    def test_firmware_confirmed_mismatch_and_volatile_ram_guard(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # 1. Mismatched --firmware-confirmed refuses with error event
            ev_fw = root / "fw_err.jsonl"
            log_fw = root / "fw_err.log"
            proc_fw = subprocess.run(
                [
                    TRANSPORT_PYTHON, "-B", str(LIVE_APPLY),
                    "preflight", "--body", "zve1_202",
                    "--session-dir", str(root / "sess"),
                    "--firmware-confirmed", "1.00",
                    "--json-events",
                    "--events-file", str(ev_fw),
                    "--log-file", str(log_fw),
                    "--dry-run",
                ],
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(proc_fw.returncode, 0)
            self.assertIn("Not 2.02. Nothing was sent.", proc_fw.stderr)
            evs = self._read_jsonl(ev_fw)
            self.assertEqual(len(evs), 1)
            self.assertEqual(evs[0]["type"], "error")
            self.assertIn("Not 2.02. Nothing was sent.", evs[0]["message"])
            self.assertFalse(evs[0]["left_behind"])
            self.assertEqual(self._extract_stdout_events(proc_fw.stdout), evs)
            self.assertIn("Not 2.02. Nothing was sent.", log_fw.read_text(encoding="utf8"))

            # 2. apply & putback with --firmware-confirmed but without --confirm-volatile-ram refuse immediately
            for action in ("apply", "putback"):
                ev_ram = root / f"ram_err_{action}.jsonl"
                proc_ram = subprocess.run(
                    [
                        TRANSPORT_PYTHON, "-B", str(LIVE_APPLY),
                        action, "--body", "zve1_202",
                        "--session-dir", str(root / "sess"),
                        "--firmware-confirmed", "2.02",
                        "--events-file", str(ev_ram),
                        "--dry-run",
                    ],
                    capture_output=True,
                    text=True,
                )
                self.assertNotEqual(proc_ram.returncode, 0, f"{action} should refuse without --confirm-volatile-ram")
                evs_ram = self._read_jsonl(ev_ram)
                self.assertEqual(len(evs_ram), 1)
                self.assertEqual(evs_ram[0]["type"], "error")
                self.assertIn("--confirm-volatile-ram", evs_ram[0]["message"])
                self.assertFalse(evs_ram[0]["left_behind"])

            # 3. --simulate-events without --dry-run refuses immediately
            ev_sim = root / "sim_err.jsonl"
            proc_sim = subprocess.run(
                [
                    TRANSPORT_PYTHON, "-B", str(LIVE_APPLY),
                    "preflight", "--body", "zve1_202",
                    "--session-dir", str(root / "sess"),
                    "--firmware-confirmed", "2.02",
                    "--events-file", str(ev_sim),
                    "--simulate-events",
                ],
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(proc_sim.returncode, 0)
            evs_sim = self._read_jsonl(ev_sim)
            self.assertEqual(len(evs_sim), 1)
            self.assertEqual(evs_sim[0]["type"], "error")
            self.assertIn("--dry-run", evs_sim[0]["message"])

    def test_simulate_events_preflight_apply_putback_schemas_and_logs(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # 1. Preflight simulation
            ev_pre = root / "pre.jsonl"
            log_pre = root / "pre.log"
            proc_pre = subprocess.run(
                [
                    TRANSPORT_PYTHON, "-B", str(LIVE_APPLY),
                    "preflight", "--body", "zve1_202",
                    "--session-dir", str(root / "sess"),
                    "--firmware-confirmed", "2.02",
                    "--json-events",
                    "--events-file", str(ev_pre),
                    "--log-file", str(log_pre),
                    "--dry-run", "--simulate-events",
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc_pre.returncode, 0, proc_pre.stderr + proc_pre.stdout)
            evs_pre = self._read_jsonl(ev_pre)
            self.assertEqual(self._extract_stdout_events(proc_pre.stdout), evs_pre)
            self.assertEqual([e["type"] for e in evs_pre], ["plan", "wait_drive", "step_start", "step_done", "complete"])
            for e in evs_pre:
                self.assertTrue(str(e["ts"]).endswith("Z"))
            self.assertEqual(evs_pre[0]["action"], "preflight")
            self.assertEqual(evs_pre[0]["body_id"], "zve1_202")
            self.assertEqual(evs_pre[0]["firmware"], "2.02")
            self.assertFalse(evs_pre[0]["closing_dump"])
            self.assertEqual(evs_pre[0]["steps"][0]["id"], "check")
            self.assertTrue(evs_pre[1]["first"])
            self.assertEqual(evs_pre[3]["outcome"], "DONE")
            self.assertTrue(evs_pre[3]["ok"])
            self.assertTrue(evs_pre[4]["ok"])
            self.assertTrue(evs_pre[4]["ready"])
            self.assertEqual(evs_pre[4]["state"], "stock")
            self.assertEqual(evs_pre[4]["steps_run"], ["check"])
            log_pre_txt = log_pre.read_text(encoding="utf8")
            self.assertIn("Dry run only: nothing was sent to any device.", log_pre_txt)
            self.assertNotIn("@OG_EVENT ", log_pre_txt)

            # 2. Apply simulation with Movie-mode closing dump
            ev_app = root / "app.jsonl"
            log_app = root / "app.log"
            proc_app = subprocess.run(
                [
                    TRANSPORT_PYTHON, "-B", str(LIVE_APPLY),
                    "apply", "--body", "zve1_202",
                    "--packs", "mp4_3x2,hdmi32",
                    "--session-dir", str(root / "sess"),
                    "--firmware-confirmed", "2.02",
                    "--confirm-volatile-ram",
                    "--json-events",
                    "--events-file", str(ev_app),
                    "--log-file", str(log_app),
                    "--dry-run", "--simulate-events",
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc_app.returncode, 0, proc_app.stderr + proc_app.stdout)
            evs_app = self._read_jsonl(ev_app)
            types_app = [e["type"] for e in evs_app]
            self.assertEqual(types_app[0], "plan")
            self.assertTrue(evs_app[0]["closing_dump"])
            self.assertEqual(types_app[-4:], ["wait_movie_replug", "closing_dump_start", "closing_dump_done", "complete"])
            wait_drives = [e for e in evs_app if e["type"] == "wait_drive"]
            self.assertGreaterEqual(len(wait_drives), 4)
            self.assertTrue(wait_drives[0]["first"])
            self.assertTrue(all(not wd["first"] for wd in wait_drives[1:]))
            self.assertEqual(evs_app[-4]["title"], "Switch camera to Movie mode")
            self.assertTrue(evs_app[-2]["ready"])
            self.assertEqual(evs_app[-1]["state"], "applied")
            self.assertIn("mp4_3x2", evs_app[-1]["active_packs"])
            self.assertIn("hdmi32", evs_app[-1]["active_packs"])
            self.assertIn("V19", evs_app[-1]["steps_run"])
            self.assertIn("H16", evs_app[-1]["steps_run"])
            self.assertIn("Dry run only: nothing was sent to any device.", log_app.read_text(encoding="utf8"))

            # 3. Apply simulation with --no-movie-session omits movie replug / closing dump and fails closed
            ev_nomov = root / "app_nomov.jsonl"
            proc_nomov = subprocess.run(
                [
                    TRANSPORT_PYTHON, "-B", str(LIVE_APPLY),
                    "apply", "--body", "zve1_202",
                    "--packs", "mp4_3x2",
                    "--session-dir", str(root / "sess"),
                    "--firmware-confirmed", "2.02",
                    "--confirm-volatile-ram",
                    "--no-movie-session",
                    "--events-file", str(ev_nomov),
                    "--dry-run", "--simulate-events",
                ],
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(proc_nomov.returncode, 0, proc_nomov.stderr + proc_nomov.stdout)
            evs_nomov = self._read_jsonl(ev_nomov)
            self.assertFalse(evs_nomov[0]["closing_dump"])
            self.assertNotIn("wait_movie_replug", [e["type"] for e in evs_nomov])
            self.assertEqual(evs_nomov[-1]["type"], "error")

            # 4. Putback simulation runs closing stock_check and requires closing verification
            ev_put = root / "put.jsonl"
            log_put = root / "put.log"
            proc_put = subprocess.run(
                [
                    TRANSPORT_PYTHON, "-B", str(LIVE_APPLY),
                    "putback", "--body", "fx3_702",
                    "--packs", "mp4_3x2,fx3_playback",
                    "--session-dir", str(root / "sess"),
                    "--firmware-confirmed", "7.02",
                    "--confirm-volatile-ram",
                    "--events-file", str(ev_put),
                    "--log-file", str(log_put),
                    "--dry-run", "--simulate-events",
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc_put.returncode, 0, proc_put.stderr + proc_put.stdout)
            evs_put = self._read_jsonl(ev_put)
            self.assertEqual(evs_put[0]["type"], "plan")
            self.assertEqual(evs_put[0]["action"], "putback")
            self.assertTrue(evs_put[0]["closing_dump"])
            self.assertEqual(evs_put[0]["closing_kind"], "stock_check")
            self.assertIn("closing_dump_start", [e["type"] for e in evs_put])
            self.assertIn("closing_dump_done", [e["type"] for e in evs_put])
            self.assertEqual(evs_put[-1]["type"], "complete")
            self.assertTrue(evs_put[-1]["ok"])
            self.assertTrue(evs_put[-1]["ready"])
            self.assertTrue(evs_put[-1]["verified"])
            self.assertEqual(evs_put[-1]["state"], "stock")
            self.assertEqual(evs_put[-1]["active_packs"], [])
            self.assertIn("P30", evs_put[-1]["steps_run"])
            self.assertIn("Dry run only: nothing was sent to any device.", log_put.read_text(encoding="utf8"))

            ev_nocheck = root / "put_nocheck.jsonl"
            proc_nocheck = subprocess.run(
                [
                    TRANSPORT_PYTHON, "-B", str(LIVE_APPLY),
                    "putback", "--body", "fx3_702",
                    "--packs", "mp4_3x2,fx3_playback",
                    "--session-dir", str(root / "sess"),
                    "--firmware-confirmed", "7.02",
                    "--confirm-volatile-ram",
                    "--no-closing-check",
                    "--events-file", str(ev_nocheck),
                    "--dry-run", "--simulate-events",
                ],
                capture_output=True,
                text=True,
            )
            self.assertNotEqual(proc_nocheck.returncode, 0, proc_nocheck.stderr + proc_nocheck.stdout)
            evs_nocheck = self._read_jsonl(ev_nocheck)
            self.assertEqual(evs_nocheck[-1]["type"], "error")

    def test_cancel_file_triggers_clean_cancelled_event_exit_130(self) -> None:
        import studio_live_apply as sla

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cancel_flag = root / "cancel.flag"
            cancel_flag.write_text("cancel\n", encoding="utf8")
            ev_path = root / "cancelled.jsonl"
            log_path = root / "cancelled.log"

            proc = subprocess.run(
                [
                    TRANSPORT_PYTHON, "-B", str(LIVE_APPLY),
                    "apply", "--body", "zve1_202",
                    "--packs", "mp4_3x2",
                    "--session-dir", str(root / "sess"),
                    "--firmware-confirmed", "2.02",
                    "--confirm-volatile-ram",
                    "--json-events",
                    "--events-file", str(ev_path),
                    "--log-file", str(log_path),
                    "--cancel-file", str(cancel_flag),
                    "--dry-run", "--simulate-events",
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 130, proc.stderr + proc.stdout)
            evs = self._read_jsonl(ev_path)
            self.assertEqual([e["type"] for e in evs], ["plan", "cancelled"])
            self.assertEqual(evs[-1]["step_index"], 1)
            self.assertEqual(evs[-1]["step_id"], "L13")
            self.assertTrue(bool(evs[-1]["message"]))
            self.assertEqual(self._extract_stdout_events(proc.stdout), evs)

            # Also verify wait_for_drive and wait_for_replug check cancel_file cleanly without touching USB
            orig_usb_state = sla.usb_state
            sla.usb_state = lambda: "other"
            try:
                with sla.RunContext(cancel_file=cancel_flag) as ctx:
                    with self.assertRaises(sla.CancelledRun):
                        sla.wait_for_drive("zve1_202", first=True, timeout=5, ctx=ctx, step_index=1, total_steps=4, step_id="L13")
                    with self.assertRaises(sla.CancelledRun):
                        sla.wait_for_replug(timeout=5, ctx=ctx)
            finally:
                sla.usb_state = orig_usb_state

    def test_run_live_inapp_shell_wrapper(self) -> None:
        self.assertTrue(RUN_LIVE_INAPP_SH.is_file())
        self.assertTrue(bool(RUN_LIVE_INAPP_SH.stat().st_mode & stat.S_IXUSR), "run_live_inapp.sh not executable")
        chk = subprocess.run(["bash", "-n", str(RUN_LIVE_INAPP_SH)], capture_output=True, text=True)
        self.assertEqual(chk.returncode, 0, chk.stderr)

        # Wrapper must never invoke sudo itself, and should adopt the GUI user's bootstrap context for TCC
        wrapper_src = RUN_LIVE_INAPP_SH.read_text(encoding="utf8")
        self.assertIn('/bin/launchctl asuser "$OWNER_UID"', wrapper_src)
        self.assertIn('/bin/launchctl print "gui/$OWNER_UID"', wrapper_src)
        for line in wrapper_src.splitlines():
            stripped = line.strip()
            if stripped.startswith("#"):
                continue
            self.assertNotRegex(stripped, r"(^|\s)sudo(\s|$)", f"run_live_inapp.sh must not invoke sudo: {line}")

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            ev_path = root / "inapp" / "events.jsonl"
            log_path = root / "inapp" / "output.log"
            proc = subprocess.run(
                [
                    "/bin/bash",
                    str(RUN_LIVE_INAPP_SH),
                    "--owner-uid", str(os.getuid()),
                    "--owner-gid", str(os.getgid()),
                    "apply",
                    "--body", "a7s3_501",
                    "--packs", "mp4_3x2",
                    "--session-dir", str(root / "sess"),
                    "--firmware-confirmed", "5.01",
                    "--confirm-volatile-ram",
                    "--events-file", str(ev_path),
                    "--log-file", str(log_path),
                    "--dry-run",
                    "--simulate-events",
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)
            self.assertTrue(ev_path.is_file())
            self.assertTrue(log_path.is_file())
            evs = self._read_jsonl(ev_path)
            self.assertEqual(evs[0]["type"], "plan")
            self.assertEqual(evs[-1]["type"], "complete")
            self.assertEqual(evs[-1]["body_id"], "a7s3_501")
            self.assertEqual(self._extract_stdout_events(proc.stdout), evs)
            self.assertIn("Dry run only: nothing was sent to any device.", log_path.read_text(encoding="utf8"))

            # Verify exit code 130 propagates cleanly through run_live_inapp.sh on cancellation
            cancel_flag = root / "cancel.flag"
            cancel_flag.write_text("1", encoding="utf8")
            ev_can = root / "inapp_cancel.jsonl"
            proc_can = subprocess.run(
                [
                    "/bin/bash",
                    str(RUN_LIVE_INAPP_SH),
                    "--owner-uid", str(os.getuid()),
                    "--owner-gid", str(os.getgid()),
                    "preflight",
                    "--body", "zve1_202",
                    "--session-dir", str(root / "sess"),
                    "--firmware-confirmed", "2.02",
                    "--events-file", str(ev_can),
                    "--cancel-file", str(cancel_flag),
                    "--dry-run",
                    "--simulate-events",
                ],
                capture_output=True,
                text=True,
            )
            self.assertEqual(proc_can.returncode, 130, proc_can.stderr + proc_can.stdout)
            evs_can = self._read_jsonl(ev_can)
            self.assertEqual(evs_can[-1]["type"], "cancelled")


class FieldReportTests(unittest.TestCase):
    def test_build_report_creates_bundle_and_excludes_camera_private(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sess_dir = root / "sessions"
            sess_dir.mkdir()
            priv_dir = sess_dir / "camera_private"
            priv_dir.mkdir()
            (priv_dir / "secret_dump.txt").write_text("PRIVATE_DUMP_TOKEN_DO_NOT_COPY", encoding="utf8")

            rc_pre, _ = run_cli(
                "preflight", "--body", "fx3_702", "--mock-camera", "--mock-state", "stock",
                "--session-dir", str(sess_dir), "--json",
            )
            self.assertEqual(rc_pre, 0)

            clips_dir = root / "clips"
            clips_dir.mkdir()
            (clips_dir / "A1_stock_framing.MP4").write_bytes(
                bcc.build_synthetic_mp4(3840, 2160, "hvc1", 24000, 1001)
            )
            (clips_dir / "B1_og_framing.MP4").write_bytes(
                bcc.build_synthetic_mp4(3840, 2560, "avc1", 24000, 1001, avcc_level_idc=51)
            )
            (clips_dir / "lcd_3x2.jpg").write_bytes(b"fakejpg")

            out_dir = root / "out_report"
            rc_rep, rep = run_cli(
                "build-report",
                "--body", "fx3_702",
                "--session-dir", str(sess_dir),
                "--clips-dir", str(clips_dir),
                "--out-dir", str(out_dir),
                "--media-card", "Sony CEA-G 160GB",
                "--lens", "24mm GM",
                "--ambient-c", "23C",
                "--soak-minutes", "45",
                "--thermal-result", "No warning",
                "--reactivation-seconds", "58",
                "--af-desqueeze-notes", "hdmi32 + De-Squeeze OFF kept AF active",
                "--json",
            )
            self.assertEqual(rc_rep, 0, rep)
            self.assertTrue(rep["ok"])
            self.assertEqual(rep["clips_scanned"], 2)
            self.assertEqual(rep["clips_passed"], 2)
            self.assertEqual(rep["clips_failed"], 0)
            self.assertTrue(Path(rep["markdown_path"]).is_file())
            self.assertTrue(Path(rep["json_path"]).is_file())
            self.assertTrue(Path(rep["manifest_path"]).is_file())

            md_text = Path(rep["markdown_path"]).read_text(encoding="utf8")
            self.assertIn("Sony CEA-G 160GB", md_text)
            self.assertIn("VERDICT READY", md_text)
            self.assertIn("3840x2560", md_text)
            self.assertNotIn("PRIVATE_DUMP_TOKEN_DO_NOT_COPY", md_text)
            self.assertNotIn("secret_dump", Path(rep["manifest_path"]).read_text(encoding="utf8"))


class CleanRoomTests(unittest.TestCase):
    def test_clean_room_passes(self) -> None:
        res = vcr.verify_clean_room(REPO_ROOT)
        self.assertTrue(res["ok"], f"Clean-room errors: {res['errors']}")
        self.assertGreaterEqual(res["checked_manifests"], 5)
        self.assertGreaterEqual(res["checked_so"], 78)
        self.assertGreaterEqual(res["checked_pmca_files"], 15)


class HardeningRegressionTests(unittest.TestCase):
    @staticmethod
    def _read_jsonl(path: Path) -> list[dict]:
        return [
            json.loads(line)
            for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]

    def _make_live_preflight_record(
        self,
        sdir: Path,
        *,
        body_id: str = "zve1_202",
        kind: str = "preflight",
        mode: str = "live_usb",
        state: str = "stock",
        ready: bool = True,
        verified: bool = True,
        ts: float | None = None,
        manifest_sha256: str | None = None,
        boot_nonce: str | None = "boot-nonce-1234",
        preflight_result_sha256: str | None = "a" * 64,
        device_info_sha256: str | None = None,
        serial_sha256: str = "b" * 64,
        msc_usb_id: str | None = "054c:0da8",
        session_name: str = "0001_preflight",
    ) -> Path:
        import time
        import studio_cli

        kit_dir, man = studio_cli._load_manifests()[body_id]
        if manifest_sha256 is None:
            manifest_sha256 = studio_cli.compute_kit_manifest_sha256(kit_dir)
        now_ts = time.time() if ts is None else float(ts)
        dev_sha = (
            man["device_info"]["sha256"]
            if device_info_sha256 is None
            else device_info_sha256
        )
        sid = f"session_{session_name}"
        cam_id: dict[str, str] = {"device_info_sha256": dev_sha, "serial_sha256": serial_sha256}
        if msc_usb_id:
            cam_id["msc_usb_id"] = msc_usb_id
        rec = {
            "session_id": sid,
            "timestamp": now_ts,
            "expires_at": now_ts + studio_cli.LIVE_PREFLIGHT_TTL_SECONDS,
            "kind": kind,
            "mode": mode,
            "body_id": body_id,
            "camera": man.get("camera"),
            "firmware": man.get("firmware"),
            "state": state,
            "which": "check",
            "verdict": "VERDICT READY (stock preflight)" if ready else "VERDICT NOT READY",
            "ready": ready,
            "verified": verified,
            "pins_ok": True,
            "manifest_sha256": manifest_sha256,
            "boot_nonce": boot_nonce,
            "preflight_result_sha256": preflight_result_sha256,
            "camera_identity": cam_id,
        }
        out = sdir / f"{sid}.json"
        out.write_text(json.dumps(rec, indent=2) + "\n", encoding="utf-8")
        return out

    def test_live_preflight_gate_rejects_mock_stale_wrong_body_and_invalidated(self) -> None:
        import time
        import studio_cli

        kit_dir, man = studio_cli._load_manifests()["zve1_202"]
        with tempfile.TemporaryDirectory() as td:
            sdir = Path(td)
            # 1. Mock READY session must not unlock live apply
            self._make_live_preflight_record(sdir, mode="mock", session_name="0001_mock")
            ok, rec, reason = studio_cli.validate_live_preflight_for_apply(sdir, "zve1_202", kit_dir, man)
            self.assertFalse(ok)
            self.assertIn("mock", reason.lower())

        with tempfile.TemporaryDirectory() as td:
            sdir = Path(td)
            # 2. Wrong body READY session must not unlock zve1_202
            self._make_live_preflight_record(sdir, body_id="fx3_702", session_name="0001_fx3")
            ok, _, reason = studio_cli.validate_live_preflight_for_apply(sdir, "zve1_202", kit_dir, man)
            self.assertFalse(ok)

        with tempfile.TemporaryDirectory() as td:
            sdir = Path(td)
            # 3. Applied state cannot pass fresh-apply preflight
            self._make_live_preflight_record(sdir, state="applied", session_name="0001_applied")
            ok, _, reason = studio_cli.validate_live_preflight_for_apply(sdir, "zve1_202", kit_dir, man)
            self.assertFalse(ok)

        with tempfile.TemporaryDirectory() as td:
            sdir = Path(td)
            # 4. Expired TTL rejected
            self._make_live_preflight_record(sdir, ts=time.time() - 3600, session_name="0001_old")
            ok, _, reason = studio_cli.validate_live_preflight_for_apply(sdir, "zve1_202", kit_dir, man)
            self.assertFalse(ok)
            self.assertIn("expired", reason.lower())

        with tempfile.TemporaryDirectory() as td:
            sdir = Path(td)
            # 5. Manifest SHA-256 mismatch rejected
            self._make_live_preflight_record(sdir, manifest_sha256="0" * 64, session_name="0001_man")
            ok, _, reason = studio_cli.validate_live_preflight_for_apply(sdir, "zve1_202", kit_dir, man)
            self.assertFalse(ok)

        with tempfile.TemporaryDirectory() as td:
            sdir = Path(td)
            # 6. Missing boot_nonce / invalid preflight_result_sha256 / DeviceInfo mismatch rejected
            self._make_live_preflight_record(sdir, boot_nonce="", session_name="0001_nononce")
            ok, _, _ = studio_cli.validate_live_preflight_for_apply(sdir, "zve1_202", kit_dir, man)
            self.assertFalse(ok)

        with tempfile.TemporaryDirectory() as td:
            sdir = Path(td)
            self._make_live_preflight_record(sdir, preflight_result_sha256="bad", session_name="0001_badsha")
            ok, _, _ = studio_cli.validate_live_preflight_for_apply(sdir, "zve1_202", kit_dir, man)
            self.assertFalse(ok)

        with tempfile.TemporaryDirectory() as td:
            sdir = Path(td)
            self._make_live_preflight_record(sdir, device_info_sha256="f" * 64, session_name="0001_baddev")
            ok, _, _ = studio_cli.validate_live_preflight_for_apply(sdir, "zve1_202", kit_dir, man)
            self.assertFalse(ok)

        with tempfile.TemporaryDirectory() as td:
            sdir = Path(td)
            # 7. Newer putback or mock run invalidates earlier live READY
            now = time.time()
            self._make_live_preflight_record(sdir, ts=now - 10, session_name="0001_live")
            (sdir / "session_0002_putback.json").write_text(
                json.dumps({
                    "session_id": "session_0002_putback",
                    "body_id": "zve1_202",
                    "kind": "putback",
                    "mode": "live_usb",
                    "state": "stock_unverified",
                    "ready": False,
                    "timestamp": now - 5,
                }),
                encoding="utf-8",
            )
            ok, _, _ = studio_cli.validate_live_preflight_for_apply(sdir, "zve1_202", kit_dir, man, now=now)
            self.assertFalse(ok)

        with tempfile.TemporaryDirectory() as td:
            sdir = Path(td)
            now = time.time()
            self._make_live_preflight_record(sdir, ts=now - 10, session_name="0001_live")
            (sdir / "session_0002_mock.json").write_text(
                json.dumps({
                    "session_id": "session_0002_mock",
                    "body_id": "zve1_202",
                    "kind": "preflight",
                    "mode": "mock",
                    "state": "stock",
                    "ready": True,
                    "timestamp": now - 5,
                }),
                encoding="utf-8",
            )
            ok, _, _ = studio_cli.validate_live_preflight_for_apply(sdir, "zve1_202", kit_dir, man, now=now)
            self.assertFalse(ok)

            # 8. latest-session --mode live_usb skips mock runs
            code, payload = studio_cli.cmd_latest_session("zve1_202", sdir, mode_filter="live_usb")
            self.assertEqual(code, 0)
            self.assertTrue(payload["found"])
            self.assertEqual(payload["mode"], "live_usb")

        with tempfile.TemporaryDirectory() as td:
            sdir = Path(td)
            now = time.time()
            self._make_live_preflight_record(sdir, ts=now, session_name="0001_valid")
            ok, rec, reason = studio_cli.validate_live_preflight_for_apply(sdir, "zve1_202", kit_dir, man, now=now)
            self.assertTrue(ok, reason)
            self.assertIsNotNone(rec)

    def test_step_runner_identity_guard_and_result_hash_gate(self) -> None:
        import ct1_common
        import studio_step_run

        with self.assertRaises(ct1_common.StopTest):
            studio_step_run.verify_connected_camera_identity(
                {"camera_usb_identity": {"serial_sha256": "a" * 64, "msc_usb_id": "054c:0da8"}},
                expect_serial_sha256="c" * 64,
            )
        with self.assertRaises(ct1_common.StopTest):
            studio_step_run.verify_connected_camera_identity(
                {"camera_usb_identity": {"serial_sha256": "a" * 64, "msc_usb_id": "054c:0da8"}},
                expect_msc_usb_id="054c:9999",
            )
        studio_step_run.verify_connected_camera_identity(
            {"camera_usb_identity": {"serial_sha256": "a" * 64, "msc_usb_id": "054c:0da8"}},
            expect_serial_sha256="a" * 64,
            expect_msc_usb_id="054c:0da8",
        )

    def test_live_apply_and_putback_fail_closed_under_fault_injection(self) -> None:
        from unittest import mock
        import studio_cli
        import studio_live_apply

        _, man = studio_cli._load_manifests()["zve1_202"]
        with tempfile.TemporaryDirectory() as td:
            base = Path(td)

            def write_ct6_manifest(
                folder: Path,
                *,
                which: str,
                state: str,
                verdict: str,
                ready: bool = True,
                sha256: str = "e" * 64,
                outcome: str = "DONE",
                step_ok: bool = True,
                malformed: bool = False,
            ) -> None:
                folder.mkdir(parents=True, exist_ok=True)
                if malformed:
                    (folder / "manifest.json").write_text("{not json", encoding="utf-8")
                    return
                if which in ("dump", "check"):
                    s3 = {
                        "ready": ready,
                        "state": state,
                        "verdict": verdict,
                        "identity_differs": 0,
                        "problem_lines": [],
                    }
                else:
                    s3 = {"ok": step_ok, "outcome": outcome}
                payload = {
                    "status": "completed",
                    "results": {
                        "body_id": "zve1_202",
                        "which": which,
                        "ct6": {
                            "library_on_camera_after": False,
                            "result": {
                                "header_ok": True,
                                "complete": True,
                                "problems": 0,
                                "sha256": sha256,
                                "s3": s3,
                            },
                        },
                    },
                }
                (folder / "manifest.json").write_text(json.dumps(payload), encoding="utf-8")

            def run_apply_case(scenario: str) -> tuple[int, list[dict], list[tuple]]:
                sdir = base / f"s_{scenario}"
                ct6_root = base / f"ct6_{scenario}"
                sdir.mkdir(parents=True, exist_ok=True)
                ct6_root.mkdir(parents=True, exist_ok=True)
                ev_path = base / f"ev_{scenario}.jsonl"
                self._make_live_preflight_record(sdir, session_name="0001_valid")
                # Pre-existing stale READY CT6 folder must NEVER count as closing verification
                write_ct6_manifest(
                    ct6_root / "CT6_20261126_115900_stale",
                    which="dump",
                    state="applied",
                    verdict="VERDICT READY (open gate applied)",
                    sha256="f" * 64,
                )

                calls: list[tuple] = []
                step_counter = {"n": 0}

                def fake_wait_replug(timeout=900, *, ctx=None):
                    return scenario != "movie_replug_timeout"

                def fake_run_step_live(
                    body_id,
                    which,
                    firmware,
                    writes_memory,
                    *,
                    ctx=None,
                    require_result_sha=None,
                    expect_serial_sha256=None,
                    expect_msc_usb_id=None,
                ):
                    step_counter["n"] += 1
                    calls.append((which, require_result_sha, expect_serial_sha256, expect_msc_usb_id))
                    folder = ct6_root / f"CT6_20261126_1205{step_counter['n']:02d}_{which}"
                    if which == "dump":
                        if scenario == "dump_fails":
                            return 2
                        if scenario == "stale_only_no_new_folder":
                            return 0
                        if scenario == "malformed_dump":
                            write_ct6_manifest(folder, which="dump", state="applied", verdict="VERDICT READY (open gate applied)", malformed=True)
                            return 0
                        if scenario == "contradictory_stock":
                            write_ct6_manifest(folder, which="dump", state="stock", verdict="VERDICT READY (stock preflight)")
                            return 0
                        write_ct6_manifest(
                            folder,
                            which="dump",
                            state="applied",
                            verdict="VERDICT READY (open gate applied)",
                            sha256=f"{step_counter['n']:064x}",
                        )
                        return 0

                    if scenario == "partial_patch_step2" and step_counter["n"] == 2:
                        write_ct6_manifest(folder, which=which, state="stock", verdict="", outcome="ABORT", step_ok=False)
                        return 2
                    write_ct6_manifest(
                        folder,
                        which=which,
                        state="stock",
                        verdict="",
                        sha256=f"{step_counter['n']:064x}",
                        outcome="DONE",
                        step_ok=True,
                    )
                    return 0

                with (
                    mock.patch.object(studio_live_apply, "private_root", return_value=ct6_root),
                    mock.patch.object(studio_live_apply, "wait_for_drive", return_value=True),
                    mock.patch.object(studio_live_apply, "wait_for_replug", side_effect=fake_wait_replug),
                    mock.patch.object(studio_live_apply, "run_step_live", side_effect=fake_run_step_live),
                    studio_live_apply.RunContext(
                        events_file=ev_path,
                        firmware_confirmed=str(man["firmware"]),
                        confirm_volatile_ram=True,
                    ) as ctx,
                ):
                    rc = studio_live_apply.run_write_flow(
                        "apply",
                        "zve1_202",
                        man,
                        "mp4_3x2",
                        sdir,
                        dry_run=False,
                        no_movie_session=False,
                        no_closing_check=False,
                        ctx=ctx,
                    )
                return rc, self._read_jsonl(ev_path), calls

            for bad in (
                "movie_replug_timeout",
                "dump_fails",
                "stale_only_no_new_folder",
                "malformed_dump",
                "contradictory_stock",
                "partial_patch_step2",
            ):
                rc, evs, _ = run_apply_case(bad)
                self.assertNotEqual(rc, 0, f"{bad} unexpectedly exited 0: {evs[-1]}")
                self.assertEqual(evs[-1]["type"], "error", bad)

            rc_ok, evs_ok, calls_ok = run_apply_case("valid_dump")
            self.assertEqual(rc_ok, 0, evs_ok)
            self.assertEqual(evs_ok[-1]["type"], "complete")
            self.assertTrue(evs_ok[-1]["ok"])
            self.assertTrue(evs_ok[-1]["ready"])
            self.assertTrue(evs_ok[-1]["verified"])
            self.assertEqual(evs_ok[-1]["state"], "applied")
            # Assert same-boot result SHA chaining and camera identity pinning
            self.assertEqual(calls_ok[0][1], "a" * 64)
            self.assertEqual(calls_ok[0][2], "b" * 64)
            self.assertEqual(calls_ok[0][3], "054c:0da8")
            self.assertEqual(calls_ok[1][1], f"{1:064x}")
            self.assertEqual(calls_ok[-1][0], "dump")
            self.assertEqual(calls_ok[-1][1], f"{len(calls_ok) - 1:064x}")

            # Verify live putback closing stock_check pass vs contradictory / timeout / skipped fail closed
            for put_case in ("put_valid", "put_contradictory", "put_check_timeout", "put_nocheck"):
                sdir = base / f"s_{put_case}"
                ct6_root = base / f"ct6_{put_case}"
                sdir.mkdir(parents=True, exist_ok=True)
                ct6_root.mkdir(parents=True, exist_ok=True)
                ev_path = base / f"ev_{put_case}.jsonl"
                n_step = {"n": 0}

                def fake_put_wait_drive(body_id, first, timeout=600, *, ctx=None, step_index=None, total_steps=None, step_id=None):
                    if put_case == "put_check_timeout" and step_id == "check":
                        return False
                    return True

                def fake_put_step(
                    body_id,
                    which,
                    firmware,
                    writes_memory,
                    *,
                    ctx=None,
                    require_result_sha=None,
                    expect_serial_sha256=None,
                    expect_msc_usb_id=None,
                ):
                    n_step["n"] += 1
                    folder = ct6_root / f"CT6_20261126_1208{n_step['n']:02d}_{which}"
                    if which == "check":
                        verdict = "VERDICT READY (open gate applied)" if put_case == "put_contradictory" else "VERDICT READY (stock preflight)"
                        state = "applied" if put_case == "put_contradictory" else "stock"
                        write_ct6_manifest(folder, which="check", state=state, verdict=verdict, sha256=f"{n_step['n']:064x}")
                    else:
                        write_ct6_manifest(folder, which=which, state="stock", verdict="", sha256=f"{n_step['n']:064x}", outcome="DONE", step_ok=True)
                    return 0

                with (
                    mock.patch.object(studio_live_apply, "private_root", return_value=ct6_root),
                    mock.patch.object(studio_live_apply, "wait_for_drive", side_effect=fake_put_wait_drive),
                    mock.patch.object(studio_live_apply, "run_step_live", side_effect=fake_put_step),
                    studio_live_apply.RunContext(
                        events_file=ev_path,
                        firmware_confirmed=str(man["firmware"]),
                        confirm_volatile_ram=True,
                    ) as ctx,
                ):
                    rc = studio_live_apply.run_write_flow(
                        "putback",
                        "zve1_202",
                        man,
                        "mp4_3x2",
                        sdir,
                        dry_run=False,
                        no_movie_session=False,
                        no_closing_check=(put_case == "put_nocheck"),
                        ctx=ctx,
                    )
                evs = self._read_jsonl(ev_path)
                if put_case == "put_valid":
                    self.assertEqual(rc, 0, evs)
                    self.assertEqual(evs[-1]["type"], "complete")
                    self.assertTrue(evs[-1]["verified"])
                    self.assertEqual(evs[-1]["state"], "stock")
                else:
                    self.assertNotEqual(rc, 0, f"{put_case} should fail closed: {evs}")
                    self.assertEqual(evs[-1]["type"], "error")

    def test_support_matrix_is_in_sync_with_docs(self) -> None:
        proc = subprocess.run(
            [sys.executable, str(REPO_ROOT / "scripts" / "generate_support_matrix.py"), "--check"],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr + proc.stdout)

    def test_tracked_tests_guard_optional_imports(self) -> None:
        import ast

        test_files: list[Path] = []
        if (REPO_ROOT / ".git").exists():
            ls = subprocess.run(
                ["git", "-C", str(REPO_ROOT), "ls-files", "tests/*.py"],
                capture_output=True,
                text=True,
                check=False,
            )
            if ls.returncode == 0 and ls.stdout.strip():
                test_files = [REPO_ROOT / rel for rel in ls.stdout.splitlines() if rel.strip()]
        if not test_files:
            test_files = sorted((REPO_ROOT / "tests").glob("*.py"))

        allowed_top_modules = (
            set(sys.stdlib_module_names)
            | {"usb", "Cryptodome", "Crypto", "libusb_package", "importlib_resources", "zipp"}
            | {"cli", "scripts", "src", "tests", "transport", "pmca", "opengate_android"}
            | {p.stem for p in REPO_ROOT.rglob("*.py") if ".venv" not in p.parts}
        )

        def find_unguarded(path: Path) -> list[str]:
            tree = ast.parse(path.read_text(encoding="utf8"), filename=str(path))
            hits: list[str] = []

            def walk(node: ast.AST, in_try_import: bool = False) -> None:
                if isinstance(node, ast.Try):
                    catches_import = any(
                        h.type is None
                        or (isinstance(h.type, ast.Name) and h.type.id in ("ImportError", "ModuleNotFoundError", "Exception"))
                        or (
                            isinstance(h.type, ast.Tuple)
                            and any(
                                isinstance(e, ast.Name) and e.id in ("ImportError", "ModuleNotFoundError", "Exception")
                                for e in h.type.elts
                            )
                        )
                        for h in node.handlers
                    )
                    for child in node.body:
                        walk(child, in_try_import or catches_import)
                    for h in node.handlers:
                        for child in h.body:
                            walk(child, in_try_import)
                    for child in node.orelse + node.finalbody:
                        walk(child, in_try_import)
                    return

                if isinstance(node, (ast.Import, ast.ImportFrom)):
                    if isinstance(node, ast.Import):
                        mods = [a.name.split(".")[0] for a in node.names]
                    elif node.level and node.level > 0:
                        mods = []
                    else:
                        mods = [node.module.split(".")[0]] if node.module else []
                    for mod in mods:
                        if mod and mod not in allowed_top_modules and not in_try_import:
                            rel = path.relative_to(REPO_ROOT)
                            hits.append(
                                f"{rel}:{node.lineno}: unguarded import of optional module '{mod}' "
                                "(wrap in try/except ImportError or add hash-pinned wheel to requirements.txt)"
                            )
                for child in ast.iter_child_nodes(node):
                    walk(child, in_try_import)

            walk(tree)
            return hits

        violations: list[str] = []
        for test_path in test_files:
            violations.extend(find_unguarded(test_path))
        self.assertEqual(violations, [], "\n".join(violations))

    def test_macos_takeover_waits_retries_and_serial_unwrap(self) -> None:
        import hashlib
        import types
        from unittest import mock

        import ct1_stage2_service as s2

        class FakeUSBError(Exception):
            pass

        class FakeSession:
            def __init__(self) -> None:
                self.results: dict = {}
                self.notes: list[str] = []
                self.says: list[str] = []

            def log(self, kind: str, **kw) -> None:
                self.notes.append(f"{kind}:{kw.get('text', '')}")

            def say(self, text: str) -> None:
                self.says.append(text)

        class FakeDev:
            def __init__(self, tag: str, serial: str = "SN-TEST-001") -> None:
                self.tag = tag
                self.iSerialNumber = 3
                self.serial = serial

        class FakeDriver:
            def __init__(self, dev: FakeDev) -> None:
                self.backend = types.SimpleNamespace(dev=dev)
                self.reset_calls = 0

            def reset(self) -> None:
                self.reset_calls += 1

        fake_usb_core = types.ModuleType("usb.core")
        fake_usb_core.USBError = FakeUSBError
        fake_usb_util = types.ModuleType("usb.util")
        fake_usb_util.get_string = lambda raw, idx: getattr(raw, "serial", None)
        fake_usb_pkg = types.ModuleType("usb")
        fake_usb_pkg.core = fake_usb_core
        fake_usb_pkg.util = fake_usb_util

        with mock.patch.dict(
            sys.modules,
            {"usb": fake_usb_pkg, "usb.core": fake_usb_core, "usb.util": fake_usb_util},
        ):
            # 1) _safe_usb_serial_sha256 unwraps .handle -> SHA-256
            dev_obj = FakeDev("h", serial="  ZV-E1-999  ")
            wrapped = types.SimpleNamespace(handle=dev_obj, idVendor=0x054C, idProduct=0x0E72)
            self.assertEqual(
                s2._safe_usb_serial_sha256(wrapped),
                hashlib.sha256(b"ZV-E1-999").hexdigest(),
            )

            # 2) Polls past IOUSBMassStorageInterfaceNub and retries transient claim_interface error
            ioreg_seq = iter([
                [{"service": "IOUSBMassStorageInterfaceNub"}],
                [{"service": "IOUSBMassStorageInterfaceNub"}],
                [{"service": "none"}],
            ])
            claim_attempts = {"n": 0}

            def claim_transient(dev, iface):
                claim_attempts["n"] += 1
                if claim_attempts["n"] < 3:
                    raise FakeUSBError("Other error")

            fake_usb_util.claim_interface = claim_transient
            fake_usb_util.dispose_resources = lambda dev: None

            sess1 = FakeSession()
            drv1 = FakeDriver(FakeDev("d1"))
            with (
                mock.patch("os.geteuid", return_value=0),
                mock.patch.object(s2.c, "unmount_sony_disks"),
                mock.patch.object(s2.c, "ioreg_sony_devices", side_effect=lambda: next(ioreg_seq)),
                mock.patch("time.sleep"),
            ):
                ret1 = s2.take_over_from_macos(sess1, drv1)
            self.assertIs(ret1, drv1)
            self.assertEqual(claim_attempts["n"], 3)
            self.assertEqual(drv1.reset_calls, 1)

            # 3) Disposes stale dev and re-opens via libusb_devices + MscContext().openDevice when stuck
            stale_dev = FakeDev("stale")
            fresh_dev = FakeDev("fresh", serial="REENUM-123")
            drv_stale = FakeDriver(stale_dev)
            drv_fresh = FakeDriver(fresh_dev)
            disposed: list[str] = []

            def claim_reopen(dev, iface):
                if dev is stale_dev:
                    raise FakeUSBError("Other error")

            fake_usb_util.claim_interface = claim_reopen
            fake_usb_util.dispose_resources = lambda dev: disposed.append(dev.tag)

            fake_msc_ctx = mock.MagicMock()
            fake_msc_ctx.openDevice.return_value = drv_fresh
            fake_pmca_libusb = types.ModuleType("pmca.usb.driver.generic.libusb")
            fake_pmca_libusb.MscContext = lambda: fake_msc_ctx
            fake_pmca_libusb.VendorSpecificContext = mock.MagicMock()
            fake_pmca_generic = types.ModuleType("pmca.usb.driver.generic")
            fake_pmca_generic.libusb = fake_pmca_libusb

            with (
                mock.patch.dict(
                    sys.modules,
                    {
                        "pmca.usb.driver.generic": fake_pmca_generic,
                        "pmca.usb.driver.generic.libusb": fake_pmca_libusb,
                    },
                ),
                mock.patch("os.geteuid", return_value=0),
                mock.patch.object(s2.c, "unmount_sony_disks"),
                mock.patch.object(s2.c, "ioreg_sony_devices", return_value=[{"service": "none"}]),
                mock.patch.object(s2, "libusb_devices", return_value=([wrapped], [])),
                mock.patch("time.sleep"),
            ):
                ret2 = s2.take_over_from_macos(FakeSession(), drv_stale)
            self.assertIs(ret2, drv_fresh)
            self.assertEqual(disposed, ["stale"])

            # 4) connect() reads serial only AFTER take_over_from_macos (not before)
            call_order: list[str] = []

            def record_takeover(session, inner):
                call_order.append("takeover")
                return drv_fresh

            def record_get_string(raw, idx):
                call_order.append("serial")
                return getattr(raw, "serial", None)

            fake_usb_util.get_string = record_get_string
            fake_pmca_usb = types.ModuleType("pmca.usb")
            fake_msc_dev = mock.MagicMock()
            fake_msc_dev.getDeviceInfo.return_value = types.SimpleNamespace(manufacturer="Sony", model="DSC")
            fake_pmca_usb.MscDevice = lambda inner: fake_msc_dev
            fake_pmca_sony = types.ModuleType("pmca.usb.sony")
            fake_pmca_sony.isSonyMscCamera = lambda info: True
            fake_msc_handle = types.SimpleNamespace(
                handle=FakeDev("msc0", serial="PRE-TAKEOVER"),
                idVendor=0x054C,
                idProduct=0x0E72,
            )
            fake_senser_handle = types.SimpleNamespace(
                handle=FakeDev("svc0", serial="REENUM-123"),
                idVendor=0x054C,
                idProduct=0x0E72,
            )
            sess_conn = FakeSession()
            with (
                mock.patch.dict(
                    sys.modules,
                    {
                        "pmca.usb": fake_pmca_usb,
                        "pmca.usb.sony": fake_pmca_sony,
                        "pmca.usb.driver.generic": fake_pmca_generic,
                        "pmca.usb.driver.generic.libusb": fake_pmca_libusb,
                    },
                ),
                mock.patch.object(sys, "platform", "darwin"),
                mock.patch.object(s2.c, "use_pmca"),
                mock.patch.object(s2.c, "print_pnp", return_value=[]),
                mock.patch.object(s2, "libusb_devices", return_value=([fake_msc_handle], [])),
                mock.patch.object(s2, "take_over_from_macos", side_effect=record_takeover),
                mock.patch.object(s2, "phase_a"),
                mock.patch.object(s2, "wait_for_service_device", return_value=fake_senser_handle),
            ):
                s2.connect(sess_conn)
            self.assertGreaterEqual(len(call_order), 2)
            self.assertEqual(call_order[:2], ["takeover", "serial"])
            self.assertEqual(
                sess_conn.results["camera_usb_identity"]["serial_sha256"],
                hashlib.sha256(b"REENUM-123").hexdigest(),
            )

            # 5) Persistent Other error on claim_interface includes Removable Volumes & Terminal fallback guidance
            def claim_always_other(dev, iface):
                raise FakeUSBError("[Errno None] Other error")

            fake_usb_util.claim_interface = claim_always_other
            fake_usb_util.dispose_resources = lambda dev: None
            drv_fail = FakeDriver(FakeDev("fail"))
            with (
                mock.patch("os.geteuid", return_value=0),
                mock.patch.object(s2.c, "unmount_sony_disks"),
                mock.patch.object(s2.c, "ioreg_sony_devices", return_value=[{"service": "none"}]),
                mock.patch.object(s2, "libusb_devices", return_value=([], [])),
                mock.patch("time.sleep"),
                self.assertRaises(s2.c.StopTest) as cm_fail,
            ):
                s2.take_over_from_macos(FakeSession(), drv_fail)
            self.assertIn("Removable Volumes", str(cm_fail.exception))
            self.assertIn("Use Terminal Instead", str(cm_fail.exception))


class Cxd90045CliTests(unittest.TestCase):
    def test_a7c_and_zve10_mock_preflight_apply_putback(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            for body_id in ("a7c_203", "zve10_203"):
                sdir = Path(td) / body_id
                rc_pre, pre = run_cli(
                    "preflight", "--body", body_id, "--mock-camera", "--mock-state", "stock",
                    "--session-dir", str(sdir), "--json",
                )
                self.assertEqual(rc_pre, 0, pre)
                self.assertTrue(pre["ready"], pre)

                rc_app, app = run_cli(
                    "apply", "--body", body_id, "--mock-camera",
                    "--session-dir", str(sdir), "--json",
                )
                self.assertEqual(rc_app, 0, app)
                want_def_apply = ["L5", "V19", "S16"] if body_id == "a7c_203" else ["L5", "S16"]
                self.assertEqual(app["steps_run"], want_def_apply)

                def_packs = "core_open_gate,anamorphic_3x2,screen_3x2" if body_id == "a7c_203" else "core_open_gate,screen_3x2"
                want_def_put = ["S17", "V20", "L6"] if body_id == "a7c_203" else ["S17", "L6"]
                rc_put, put = run_cli(
                    "putback", "--body", body_id, "--packs", def_packs, "--mock-camera",
                    "--session-dir", str(sdir), "--json",
                )
                self.assertEqual(rc_put, 0, put)
                self.assertEqual(put["steps_run"], want_def_put)

                rc_pre2, _ = run_cli(
                    "preflight", "--body", body_id, "--mock-camera", "--mock-state", "stock",
                    "--session-dir", str(sdir), "--json",
                )
                self.assertEqual(rc_pre2, 0)
                rc_app2, app2 = run_cli(
                    "apply", "--body", body_id, "--packs", "raster_2560", "--mock-camera",
                    "--session-dir", str(sdir), "--json",
                )
                self.assertEqual(rc_app2, 0, app2)
                self.assertEqual(app2["steps_run"], ["L5", "L16", "L19"])

                rc_put2, put2 = run_cli(
                    "putback", "--body", body_id, "--packs", "raster_2560", "--mock-camera",
                    "--session-dir", str(sdir), "--json",
                )
                self.assertEqual(rc_put2, 0, put2)
                self.assertEqual(put2["steps_run"], ["L20", "L17", "L6"])


class Cxd90045UnicornEmuTests(unittest.TestCase):
    @staticmethod
    def _fw_targets(sub: str) -> Path:
        return REPO_ROOT.parent / "firmwares" / sub / "ghidra_targets"

    def _run_arm32_roundtrip(self, body_id: str, fw_sub: str, prefix: str) -> None:
        try:
            from unicorn import UC_ARCH_ARM, UC_HOOK_INTR, UC_MODE_ARM, Uc
            from unicorn.arm_const import (
                UC_ARM_REG_C1_C0_2,
                UC_ARM_REG_FPEXC,
                UC_ARM_REG_LR,
                UC_ARM_REG_R0,
                UC_ARM_REG_R1,
                UC_ARM_REG_R2,
                UC_ARM_REG_R4,
                UC_ARM_REG_R5,
                UC_ARM_REG_R7,
                UC_ARM_REG_SP,
                UC_CPU_ARM_CORTEX_A9,
            )
        except ImportError:
            self.skipTest("unicorn not installed in this Python interpreter")

        fw_dir = self._fw_targets(fw_sub)
        if not (fw_dir / "libmpr.so").is_file():
            self.skipTest(f"Offline firmware directory missing: {fw_dir}")

        kit_dir = REPO_ROOT / "kits" / body_id
        av_path = next(p for p in fw_dir.iterdir() if p.name.endswith(".bin") and p.name.startswith("av"))
        avcam = bytearray(av_path.read_bytes())
        if body_id == "a7c_203":
            # Populate runtime-initialized NTSC T14 and camera-core .bss tables before snapshotting stock.
            struct.pack_into("<I", avcam, 0xCCA514 + 28 * 0x78 + 8, 525)
            struct.pack_into("<I", avcam, 0xCCA514 + 27 * 0x78 + 8, 1)
            struct.pack_into("<I", avcam, 0xCCB284, 3376)
            struct.pack_into("<II", avcam, 0xCCB29C, 836, 1718)
            avcam[0xCCC080] = 0x26
            struct.pack_into("<H", avcam, 0xEFCCD0, 6302)
            struct.pack_into("<H", avcam, 0xEFCCDA, 6302)
        stock_avcam = bytes(avcam)
        stock_libmpr = (fw_dir / "libmpr.so").read_bytes()
        stock_sen = (fw_dir / "libsencore.so").read_bytes()
        stock_jit = (fw_dir / "libJiritsu.so").read_bytes()
        stock_lo = (fw_dir / "libObj.so").read_bytes() if body_id == "a7c_203" else b""
        stock_vu = (fw_dir / "viewUnified2.so").read_bytes() if body_id in ("a7c_203", "zve10_203") else b""

        libmpr = bytearray(stock_libmpr)

        MPR_BASE = 0x40000000
        SEN_BASE = 0x41000000
        JIT_BASE = 0x42000000
        LO_BASE = 0x43000000
        VU_BASE = 0x45000000
        LOW_DDR_MAP = 0x5F000000
        DDR_PHYS = 0x035C6000
        DDR_MAP = 0x60000000
        AV_LOW_PHYS = 0x03500000

        def run_so(so_name: str) -> str:
            blob = (kit_dir / so_name).read_bytes()
            e_phoff, = struct.unpack_from("<I", blob, 28)
            e_phentsize, e_phnum = struct.unpack_from("<HH", blob, 42)
            uc = Uc(UC_ARCH_ARM, UC_MODE_ARM)
            if body_id != "a7c_203":
                uc.ctl_set_cpu_model(UC_CPU_ARM_CORTEX_A9)
                uc.reg_write(UC_ARM_REG_C1_C0_2, uc.reg_read(UC_ARM_REG_C1_C0_2) | (0xF << 20))
                uc.reg_write(UC_ARM_REG_FPEXC, 0x40000000)
            base = 0x10000000
            max_end = 0
            dyn: dict[int, int] = {}
            segs: list[tuple[int, int, int, int]] = []
            for i in range(e_phnum):
                off = e_phoff + i * e_phentsize
                pt, p_off, p_va, _, p_fs, p_ms, _, _ = struct.unpack_from("<IIIIIIII", blob, off)
                if pt == 1:
                    max_end = max(max_end, p_va + p_ms)
                    segs.append((p_off, p_va, p_fs, p_ms))
                elif pt == 2:
                    for j in range(0, p_fs, 8):
                        tag, val = struct.unpack_from("<ii", blob, p_off + j)
                        if tag == 0:
                            break
                        dyn[tag] = val

            uc.mem_map(base, ((max_end + 0xFFF) & ~0xFFF) + 0x10000)
            for p_off, p_va, p_fs, _p_ms in segs:
                uc.mem_write(base + p_va, blob[p_off : p_off + p_fs])

            mpr_sz = (len(libmpr) + 0xFFF) & ~0xFFF
            uc.mem_map(MPR_BASE, mpr_sz)
            uc.mem_write(MPR_BASE, bytes(libmpr))
            uc.mem_map(LOW_DDR_MAP, 0x100000)
            ddr_sz = (len(avcam) + 0x10000 + 0xFFF) & ~0xFFF
            uc.mem_map(DDR_MAP, ddr_sz)
            uc.mem_write(DDR_MAP, bytes(avcam))

            if 17 in dyn:
                rel_off = base + dyn[17]
                for j in range(0, dyn[18], 8):
                    r_off, r_info = struct.unpack("<II", uc.mem_read(rel_off + j, 8))
                    cur, = struct.unpack("<I", uc.mem_read(base + r_off, 4))
                    if (r_info & 0xFF) == 23:
                        uc.mem_write(base + r_off, struct.pack("<I", base + cur))

            init_fn, = struct.unpack("<I", uc.mem_read(base + dyn[25], 4))
            uc.mem_map(0x20000000, 0x20000)
            uc.reg_write(UC_ARM_REG_SP, 0x2001F000)
            uc.reg_write(UC_ARM_REG_LR, 0xDEAD0000)

            out = bytearray()
            cmdline = b"console=ttyAMA0 mem=976M@0x02E68000\n"
            maps_txt = (
                f"{MPR_BASE:08x}-{MPR_BASE + len(stock_libmpr):08x} r-xp 00000000 00:00 0 /usr/lib/libmpr.so\n"
                f"{SEN_BASE:08x}-{SEN_BASE + len(stock_sen):08x} r-xp 00000000 00:00 0 /usr/lib/libsencore.so\n"
                f"{JIT_BASE:08x}-{JIT_BASE + len(stock_jit):08x} r-xp 00000000 00:00 0 /usr/lib/libJiritsu.so\n"
            )
            if body_id in ("a7c_203", "zve10_203"):
                extra_libs = [(VU_BASE, stock_vu, "/usr/lib/viewUnified2.so")]
                if body_id == "a7c_203":
                    extra_libs.insert(0, (LO_BASE, stock_lo, "/usr/lib/libObj.so"))
                for lib_base, lib_blob, lib_path in extra_libs:
                    lp_off, = struct.unpack_from("<I", lib_blob, 28)
                    lp_esz, lp_num = struct.unpack_from("<HH", lib_blob, 42)
                    l_loads = []
                    for li in range(lp_num):
                        l_t, l_po, l_va, _pa, l_fs, l_ms, l_fl, _al = struct.unpack_from("<8I", lib_blob, lp_off + li * lp_esz)
                        if l_t == 1:
                            l_loads.append((l_po, l_va, l_fs, l_ms, l_fl))
                    l_max = max(va + ms for _po, va, _fs, ms, _fl in l_loads)
                    uc.mem_map(lib_base, ((l_max + 0xFFF) & ~0xFFF) + 0x1000)
                    for l_po, l_va, l_fs, l_ms, l_fl in l_loads:
                        uc.mem_write(lib_base + l_va, lib_blob[l_po : l_po + l_fs])
                        perm = ("r" if l_fl & 4 else "-") + ("w" if l_fl & 2 else "-") + ("x" if l_fl & 1 else "-") + "p"
                        maps_txt += (
                            f"{lib_base + (l_va & ~0xFFF):08x}-"
                            f"{lib_base + ((l_va + l_ms + 0xFFF) & ~0xFFF):08x} {perm} "
                            f"{l_po & ~0xFFF:08x} 00:00 0 {lib_path}\n"
                        )
            file_blobs = {
                "/proc/cmdline": cmdline,
                "/proc/self/maps": maps_txt.encode(),
                "/usr/lib/libmpr.so": stock_libmpr,
                "/usr/lib/libsencore.so": stock_sen,
                "/usr/lib/libJiritsu.so": stock_jit,
                "/proc/version": b"",
                "/proc/iomem": b"",
                "/proc/mounts": b"",
                "/proc/modules": b"",
                "/proc/meminfo": b"",
                "/proc/self/status": b"",
            }
            if body_id == "a7c_203":
                file_blobs["/usr/lib/libObj.so"] = stock_lo
            if body_id in ("a7c_203", "zve10_203"):
                file_blobs["/usr/lib/viewUnified2.so"] = stock_vu
            fds: dict[int, list] = {}
            next_fd = [10]

            def read_cstr(addr: int) -> str:
                b = bytearray()
                while True:
                    c = uc.mem_read(addr + len(b), 1)[0]
                    if c == 0:
                        break
                    b.append(c)
                return b.decode("latin1", "replace")

            def on_intr(emu: Uc, _intno: int, _ud: object) -> None:
                nr = emu.reg_read(UC_ARM_REG_R7)
                if nr == 322:  # openat(AT_FDCWD, path, flags, mode)
                    path = read_cstr(emu.reg_read(UC_ARM_REG_R1))
                    fd = next_fd[0]
                    next_fd[0] += 1
                    if path in file_blobs:
                        fds[fd] = ["MEM", file_blobs[path], 0]
                    elif path == "/dev/mem":
                        fds[fd] = ["DEVMEM"]
                    elif path == "/proc/self/mem":
                        fds[fd] = ["PROCMEM"]
                    elif path in ("/tmp_wbshd/readcheck_result.txt", "/tmp_network/readcheck_result.txt"):
                        fds[fd] = ["RESULT"]
                    elif path.startswith(("/sys/", "/log")):
                        fds[fd] = ["MEM", b"", 0]
                    else:
                        emu.reg_write(UC_ARM_REG_R0, 0xFFFFFFFE)
                        return
                    emu.reg_write(UC_ARM_REG_R0, fd)
                elif nr == 3:  # read
                    fd = emu.reg_read(UC_ARM_REG_R0)
                    buf = emu.reg_read(UC_ARM_REG_R1)
                    cnt = emu.reg_read(UC_ARM_REG_R2)
                    ent = fds.get(fd)
                    if ent and ent[0] == "MEM":
                        data, pos = ent[1], ent[2]
                        chunk = data[pos : pos + cnt]
                        emu.mem_write(buf, chunk)
                        ent[2] = pos + len(chunk)
                        emu.reg_write(UC_ARM_REG_R0, len(chunk))
                    else:
                        emu.reg_write(UC_ARM_REG_R0, 0)
                elif nr == 4:  # write
                    fd = emu.reg_read(UC_ARM_REG_R0)
                    buf = emu.reg_read(UC_ARM_REG_R1)
                    cnt = emu.reg_read(UC_ARM_REG_R2)
                    ent = fds.get(fd)
                    if ent and ent[0] == "RESULT":
                        out.extend(bytes(emu.mem_read(buf, cnt)))
                    emu.reg_write(UC_ARM_REG_R0, cnt)
                elif nr == 6:  # close
                    emu.reg_write(UC_ARM_REG_R0, 0)
                elif nr == 180:  # pread64(fd, buf, count, pad, off_lo, off_hi)
                    buf = emu.reg_read(UC_ARM_REG_R1)
                    cnt = emu.reg_read(UC_ARM_REG_R2)
                    phys = emu.reg_read(UC_ARM_REG_R4)
                    off_av = phys - DDR_PHYS
                    if 0 <= off_av <= len(avcam) - cnt:
                        emu.mem_write(buf, bytes(emu.mem_read(DDR_MAP + off_av, cnt)))
                        emu.reg_write(UC_ARM_REG_R0, cnt)
                    else:
                        emu.reg_write(UC_ARM_REG_R0, 0xFFFFFFFF)
                elif nr == 181:  # pwrite64(fd, buf, count, pad, off_lo, off_hi)
                    buf = emu.reg_read(UC_ARM_REG_R1)
                    cnt = emu.reg_read(UC_ARM_REG_R2)
                    va = emu.reg_read(UC_ARM_REG_R4)
                    if MPR_BASE <= va < MPR_BASE + len(libmpr):
                        emu.mem_write(va, bytes(emu.mem_read(buf, cnt)))
                        emu.reg_write(UC_ARM_REG_R0, cnt)
                    else:
                        emu.reg_write(UC_ARM_REG_R0, 0xFFFFFFFF)
                elif nr == 192:  # mmap2
                    pgoff = emu.reg_read(UC_ARM_REG_R5)
                    phys = pgoff << 12
                    if DDR_PHYS <= phys < DDR_PHYS + len(avcam):
                        emu.reg_write(UC_ARM_REG_R0, DDR_MAP + (phys - DDR_PHYS))
                    elif AV_LOW_PHYS <= phys < DDR_PHYS:
                        emu.reg_write(UC_ARM_REG_R0, LOW_DDR_MAP + (phys - AV_LOW_PHYS))
                    else:
                        emu.reg_write(UC_ARM_REG_R0, 0xFFFFFFFF)
                elif nr in (91, 201, 217):  # munmap, geteuid32, getdents64
                    emu.reg_write(UC_ARM_REG_R0, 0)
                else:
                    emu.reg_write(UC_ARM_REG_R0, 0)

            uc.hook_add(UC_HOOK_INTR, on_intr)
            uc.emu_start(init_fn, 0xDEAD0000)
            libmpr[:] = bytes(uc.mem_read(MPR_BASE, len(libmpr)))
            avcam[:] = bytes(uc.mem_read(DDR_MAP, len(avcam)))
            return out.decode("latin1", "replace")

        out_check = run_so(f"libJit_{prefix}_check.so")
        self.assertIn("VERDICT READY (stock preflight)", out_check, out_check[-600:])

        out_dump = run_so(f"libJit_{prefix}_dump.so")
        self.assertIn("VERDICT READY (stock preflight)", out_dump, out_dump[-600:])
        self.assertIn("ddrpage sensor_geom ", out_dump)

        out_l5 = run_so(f"libJit_{prefix}_L5.so")
        self.assertIn("DONE: every site holds the target bytes (apply)", out_l5, out_l5)
        self.assertIn("VERDICT READY (open gate applied)", run_so(f"libJit_{prefix}_check.so"))
        out_l6 = run_so(f"libJit_{prefix}_L6.so")
        self.assertIn("DONE: every site holds the target bytes (put back)", out_l6, out_l6)
        self.assertEqual(bytes(avcam), stock_avcam)
        self.assertEqual(bytes(libmpr), stock_libmpr)

        self.assertIn("DONE: every site holds the target bytes (apply)", run_so(f"libJit_{prefix}_L5.so"))
        self.assertIn("DONE: every site holds the target bytes (apply)", run_so(f"libJit_{prefix}_L16.so"))
        self.assertIn("DONE: every site holds the target bytes (apply)", run_so(f"libJit_{prefix}_L19.so"))
        self.assertIn("VERDICT READY (open gate applied)", run_so(f"libJit_{prefix}_check.so"))
        self.assertIn("DONE: every site holds the target bytes (put back)", run_so(f"libJit_{prefix}_L20.so"))
        self.assertIn("DONE: every site holds the target bytes (put back)", run_so(f"libJit_{prefix}_L17.so"))
        self.assertIn("DONE: every site holds the target bytes (put back)", run_so(f"libJit_{prefix}_L6.so"))
        self.assertEqual(bytes(avcam), stock_avcam)
        self.assertEqual(bytes(libmpr), stock_libmpr)

    def test_a7c_and_zve10_arm32_helpers_roundtrip(self) -> None:
        try:
            import unicorn  # noqa: F401
        except ImportError:
            self.skipTest("unicorn not installed in this Python interpreter")
        self._run_arm32_roundtrip("a7c_203", "a7c", "a7c")
        self._run_arm32_roundtrip("zve10_203", "zve10", "zve10")


class Phase2HardeningAndPacksTests(unittest.TestCase):
    def test_log_truncation_and_pcie_eisdir_do_not_break_applied_dump_verdict(self) -> None:
        import studio_step_run as ssr

        base = UsbTransportAndLiveOrchestratorTests._build_synthetic_readonly_report(
            "zve1_202", "dump", mode="applied"
        ).decode("utf8")
        # Inject realistic diagnostic preamble (/proc/driver/pcie directory skip + AccessLog truncation
        # containing a raw '== summary' line inside the dumped file payload before '== end ').
        preamble = (
            "== dir /proc/driver/pcie\n"
            "== file /proc/driver/pcie/dev0\n"
            "(directory skipped)\n"
            "== end 0 bytes\n"
            "== file /log/AccessLog.txt\n"
            "fake == summary line in raw log\n"
            "== summary\n"
            "!! truncated at 2048 bytes\n"
            "== end 2048 bytes\n"
        )
        poisoned = base.replace("== file /proc/version\n", preamble + "== file /proc/version\n", 1)
        res = ssr.parse_readonly_result("zve1_202", "dump", poisoned.encode("utf8"))
        self.assertTrue(res["s3"]["ready"], res["s3"])
        self.assertEqual(res["s3"]["verdict"], "VERDICT READY (open gate applied)")
        self.assertEqual(res["s3"]["problem_lines"], [])
        self.assertIn("!! truncated at 2048 bytes", res["s3"]["diagnostic_problem_lines"])

        # A '!! truncated at ...' inside == summary (outside /log/*) MUST fail closed
        fail_closed = base.replace("== summary\n", "== summary\n!! truncated at 2048 bytes\n", 1)
        res_bad = ssr.parse_readonly_result("zve1_202", "dump", fail_closed.encode("utf8"))
        self.assertFalse(res_bad["s3"]["ready"])
        self.assertEqual(res_bad["s3"]["verdict"], "VERDICT NOT READY")

    def test_strict_nothing_written_and_mount_retry_and_wildcard_steps(self) -> None:
        import studio_step_run as ssr
        import ct1_common as c

        nw_ok = ssr.parse_write_result(
            "L5",
            "ogsq",
            b"readcheck 1 level 5\n== level 5\n!! guard mismatch; nothing is written.\n== done, bytes written before this line: 0\n",
        )
        self.assertEqual(nw_ok["s3"]["outcome"], "NOTHING WRITTEN")
        self.assertFalse(nw_ok["s3"]["ok"])

        # Missing '!!' or missing '== done' must remain UNKNOWN, never NOTHING WRITTEN
        nw_trunc = ssr.parse_write_result(
            "L5",
            "ogsq",
            b"readcheck 1 level 5\n== level 5\n!! nothing is written\n",
        )
        self.assertEqual(nw_trunc["s3"]["outcome"], "UNKNOWN")
        nw_nobang = ssr.parse_write_result(
            "L5",
            "ogsq",
            b"readcheck 1 level 5\n== level 5\nnothing is written\n== done, bytes written before this line: 0\n",
        )
        self.assertEqual(nw_nobang["s3"]["outcome"], "UNKNOWN")

        # known_answer_for one-shot 0x10000004 auto-mount retry
        kit_dir, man = ssr.load_body_manifest("a7c_203")
        cfg = ssr.BODY_CONFIG["a7c_203"]
        dev_info = (kit_dir / "DeviceInfo.xml").read_bytes()
        lib_bytes = (kit_dir / man["readonly"]["check"]["file"]).read_bytes()
        rules = ssr.R.rules_for(lib_bytes, ssr.R.c.sha256(lib_bytes), allow_mount=True, result_paths=ssr._body_result_paths("a7c_203"))
        sim = ssr._BaseSimCamera(rules=rules, dev_info=dev_info, allow_mount=True)
        c.use_pmca()
        sess = c.Session("test_mount_retry", write=False, test="CT6")

        def _mount_check(cam: object, guard: object) -> None:
            del guard
            ssr.known_answer_for(sess, cam, kit_dir, man, cfg)

        ssr.R.service_session_multi(sess, sim, _mount_check, allow_mount=True, result_paths=ssr._body_result_paths("a7c_203"))
        self.assertEqual(sim.mount_calls, [ssr.R.MOUNT_WORK_AREA, ssr.R.UNMOUNT_WORK_AREA])

        # Zprobe / Z19 / Z20 parsing + single-session batch roundtrip
        zp_ok = ssr.parse_readonly_result("zve1_202", "Zprobe", b"ZV_WILDCARD_PROBE_RO_V1\nAPPFW_BASE=0x1000\nRESULT=PROBE_OK\n")
        self.assertTrue(zp_ok["s3"]["ready"])
        zp_bad = ssr.parse_readonly_result("zve1_202", "Zprobe", b"ZV_WILDCARD_PROBE_RO_V1\nRESULT=ABORT_MAPS_MISSING\n")
        self.assertFalse(zp_bad["s3"]["ready"])

        z19_ok = ssr.parse_write_result("Z19", "zv_ftp_ram", b"ZV_FTP_RAM_V1\nRESULT=APPLY_OK feature=zv_ftp_pid_ram\n")
        self.assertTrue(z19_ok["s3"]["ok"])
        z20_ok = ssr.parse_write_result("Z20", "wildcard_menu", b"ZV_WILDCARD_STAGE2_V1 self=/tmp_wbshd/libWcStage2.so\nRESULT=APPLY_OK\n")
        self.assertTrue(z20_ok["s3"]["ok"])
        z20_ab = ssr.parse_write_result("Z20", "wildcard_menu", b"ZV_WILDCARD_STAGE2_V1 self=x\nRESULT=ABORT_VIS_PREIMAGE\n")
        self.assertFalse(z20_ab["s3"]["ok"])
        self.assertEqual(z20_ab["s3"]["outcome"], "NOTHING WRITTEN")

        _, zv_man = ssr.load_body_manifest("zve1_202")
        zp_pins, _ = ssr.step_pins(zv_man)
        zv_kit = REPO_ROOT / "kits" / "zve1_202"
        batch_libs = {sid: (zv_kit / zp_pins[sid][0]).read_bytes() for sid in ("Zprobe", "Z19", "Z20")}
        sim_zv = ssr.make_sim_multi(batch_libs, body_id="zve1_202")
        res_zv = ssr.run_batch_single_session(
            "zve1_202",
            ["Zprobe", "Z19", "Z20"],
            "2.02",
            writes_memory=True,
            sim_driver=sim_zv,
            settle_seconds=0.0,
        )
        self.assertTrue(res_zv["ok"], res_zv)
        self.assertEqual(res_zv["steps_run"], ["Zprobe", "Z19", "Z20"])

    def test_phase1_packs_resolution_and_reloc_guard(self) -> None:
        import studio_cli

        sys.path.insert(0, str(REPO_ROOT / "src" / "common"))
        import reloc_guard

        # All manifested helpers in kits/ must pass reloc_guard with zero absolute relocations and <= 65520 B
        for kit_dir in sorted((REPO_ROOT / "kits").iterdir()):
            man_path = kit_dir / "manifest.json"
            if not man_path.is_file():
                continue
            man = json.loads(man_path.read_text(encoding="utf8"))
            for sec in ("readonly", "steps"):
                for sid, entry in man.get(sec, {}).items():
                    so_path = kit_dir / entry["file"]
                    res = reloc_guard.assert_no_abs_relocs(so_path)
                    self.assertTrue(res["ok"], f"{kit_dir.name} {sid}: {res}")

        loaded = studio_cli._load_manifests()
        for body_id in ("zve1_202", "a7s3_501", "fx3_702"):
            _, man = loaded[body_id]
            for pid in ("v60_cardspeed", "pal25_hevc", "nr_off", "desqueeze_osd", "anamorphic_17_18x", "hdmi32_pro"):
                self.assertIn(pid, man["packs"], f"{body_id} missing {pid}")
                with self.assertRaises(ValueError):
                    studio_cli.resolve_pack_plan(man, "apply", f"fhd60_3x2,{pid}")

            with tempfile.TemporaryDirectory() as tmp:
                rc_pre, _ = run_cli("preflight", "--body", body_id, "--mock-camera", "--mock-state", "stock", "--session-dir", tmp, "--json")
                self.assertEqual(rc_pre, 0)
                rc_app, app = run_cli(
                    "apply", "--body", body_id,
                    "--packs", "mp4_3x2,v60_cardspeed,pal25_hevc,nr_off,desqueeze_osd,anamorphic_17_18x,hdmi32_pro",
                    "--mock-camera", "--session-dir", tmp, "--json",
                )
                self.assertEqual(rc_app, 0, app)
                for step in ("M19", "Y19", "N16", "D16", "X16", "P16"):
                    self.assertIn(step, app["steps_run"], f"{body_id} {step}")

        # zve1_202 also carries burst_zv, shutter_angle, cine_ei, zv_ftp_ram, wildcard_menu
        _, zv_man = loaded["zve1_202"]
        for zv_pack, want_step in (
            ("burst_zv", "G16"),
            ("shutter_angle", "A19"),
            ("cine_ei", "E19"),
            ("zv_ftp_ram", "Z19"),
            ("wildcard_menu", "Z20"),
        ):
            steps, _ = studio_cli.resolve_pack_plan(zv_man, "apply", zv_pack)
            self.assertIn(want_step, steps)
            with self.assertRaises(ValueError):
                studio_cli.resolve_pack_plan(zv_man, "apply", f"fhd60_3x2,{zv_pack}")

        import studio_step_run as ssr
        self.assertTrue(ssr.parse_readonly_result("zve1_202", "A18", b"shutter_angle_zv_202 level=A18\nOK: A18 readcheck PASSED (stock)\n")["s3"]["ready"])
        self.assertFalse(ssr.parse_readonly_result("zve1_202", "A18", b"shutter_angle_zv_202 level=A18\nERR: A18 unexpected bytes\n")["s3"]["ready"])
        self.assertTrue(ssr.parse_readonly_result("zve1_202", "E18", b"cineei_zv_202 level=E18\nREADCHECK_OK nids_nz=3 undo_applied=0\n")["s3"]["ready"])
        self.assertFalse(ssr.parse_readonly_result("zve1_202", "E18", b"cineei_zv_202 level=E18\nERR: cave read failed\n")["s3"]["ready"])
        self.assertTrue(ssr.parse_write_result("A19", "shutter_angle", b"shutter_angle_zv_202 level=A19\nOK: A19 Shutter Angle applied (180 deg active)\n")["s3"]["ok"])
        self.assertEqual(ssr.parse_write_result("A20", "shutter_angle", b"shutter_angle_zv_202 level=A20\nOK: A20 already stock\n")["s3"]["outcome"], "NOTHING TO DO")
        self.assertEqual(ssr.parse_write_result("E19", "cine_ei", b"cineei_zv_202 level=E19\nERR: pre-apply guard mismatch\n")["s3"]["outcome"], "NOTHING WRITTEN")
        self.assertEqual(ssr.parse_write_result("E20", "cine_ei", b"cineei_zv_202 level=E20\nPUTBACK_OK\n")["s3"]["outcome"], "DONE")

        # Phase 3.2: pal25_hevc_422 (J19/J20), FX3/a7S III wildcard_menu (Zprobe/Z20), fx3a_200 & a6700_200
        self.assertEqual(ssr.step_level("J19"), 2419)
        self.assertEqual(ssr.step_level("J20"), 2420)
        for bid in ("zve1_202", "a7s3_501", "fx3_702"):
            _, man_b = loaded[bid]
            self.assertIn("pal25_hevc_422", man_b["packs"], bid)
            with self.assertRaises(ValueError):
                studio_cli.resolve_pack_plan(man_b, "apply", "pal25_hevc,pal25_hevc_422")
            with self.assertRaises(ValueError):
                studio_cli.resolve_pack_plan(man_b, "apply", "fhd60_3x2,pal25_hevc_422")
            steps_j, active_j = studio_cli.resolve_pack_plan(man_b, "apply", "mp4_3x2,pal25_hevc_422")
            self.assertIn("J19", steps_j)
            self.assertIn("pal25_hevc_422", active_j)

        for bid, prefix, ppath in (
            ("fx3_702", "FX3", b"/tmp/jiritsu/fx3_wc_probe.txt"),
            ("a7s3_501", "A7S3", b"/tmp/jiritsu/s3_wc_probe.txt"),
        ):
            self.assertEqual(ssr._step_result_paths(bid, "Zprobe"), (ppath,))
            zp = ssr.parse_readonly_result(bid, "Zprobe", f"{prefix}_WILDCARD_PROBE_RO_V1\nRESULT=PROBE_OK\n".encode("utf8"))
            self.assertTrue(zp["s3"]["ready"])
            z20 = ssr.parse_write_result("Z20", "wildcard_menu", f"{prefix}_WILDCARD_STAGE2_V1 self=/tmp_wbshd/libWcStage2.so\nRESULT=APPLY_OK\n".encode("utf8"))
            self.assertTrue(z20["s3"]["ok"])
            _, man_w = loaded[bid]
            w_pins, _ = ssr.step_pins(man_w)
            kit_w = REPO_ROOT / "kits" / bid
            w_libs = {sid: (kit_w / w_pins[sid][0]).read_bytes() for sid in ("Zprobe", "Z20")}
            sim_w = ssr.make_sim_multi(w_libs, body_id=bid)
            res_w = ssr.run_batch_single_session(
                bid,
                ["Zprobe", "Z20"],
                man_w["firmware"],
                writes_memory=True,
                sim_driver=sim_w,
                settle_seconds=0.0,
            )
            self.assertTrue(res_w["ok"], res_w)

        self.assertEqual(studio_cli._map_sony_usb_product("ILME-FX30"), ("fx30_601", False, None))
        self.assertEqual(studio_cli._map_sony_usb_product("ILME-FX3A"), ("fx3a_200", False, None))
        self.assertEqual(studio_cli._map_sony_usb_product("ILME-FX3"), ("fx3_702", False, None))
        self.assertEqual(studio_cli._map_sony_usb_product("ILCE-6700"), ("a6700_200", False, None))
        self.assertEqual(studio_cli._map_sony_usb_product("ILCE-7M4"), ("a7iv_602", False, None))

        for new_bid in ("fx3a_200", "fx3a_202", "fx30_601", "a6700_200", "a7iv_602"):
            self.assertIn(new_bid, loaded)
            with tempfile.TemporaryDirectory() as tmp:
                rc_pre, pre_res = run_cli("preflight", "--body", new_bid, "--mock-camera", "--mock-state", "stock", "--session-dir", tmp, "--json")
                self.assertEqual(rc_pre, 0, pre_res)
                rc_app, app_res = run_cli("apply", "--body", new_bid, "--packs", "mp4_3x2,screen_3x2", "--mock-camera", "--session-dir", tmp, "--json")
                self.assertEqual(rc_app, 0, app_res)
                rc_put, put_res = run_cli("putback", "--body", new_bid, "--packs", "mp4_3x2,screen_3x2", "--mock-camera", "--session-dir", tmp, "--json")
                self.assertEqual(rc_put, 0, put_res)

        # Standalone og_57k on a7iv_602 (mutually exclusive with 4K packs)
        _, man_a7iv = loaded["a7iv_602"]
        with self.assertRaises(ValueError):
            studio_cli.resolve_pack_plan(man_a7iv, "apply", "og_57k,mp4_3x2")
        steps_57k, active_57k = studio_cli.resolve_pack_plan(man_a7iv, "apply", "og_57k")
        self.assertEqual(steps_57k, ["L13", "K5", "K16", "K19"])
        self.assertEqual(active_57k, ["og_57k"])
        put_57k, _ = studio_cli.resolve_pack_plan(man_a7iv, "putback", None, saved_active_packs=["og_57k"])
        self.assertEqual(put_57k, ["K20", "K17", "K6", "L14"])


if __name__ == "__main__":
    unittest.main()
