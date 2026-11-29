#!/usr/bin/env python3
"""Unit tests for anamorphic 3:2 (3840x2160 @ SAR 27:32) clip validation in bionz_clip_check."""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
CLI_DIR = REPO_ROOT / "cli"
if str(CLI_DIR) not in sys.path:
    sys.path.insert(0, str(CLI_DIR))

import bionz_clip_check as bcc  # noqa: E402


class Anamorphic3x2ClipCheckTests(unittest.TestCase):
    def _write_anamorphic_clip(
        self,
        root: Path,
        stem: str = "C6346_3X2",
        *,
        codec: str = "avc1",
        tkhd_width: int = 3240,
        tkhd_height: int = 2160,
        vprf_sar: tuple[int, int] = (27, 32),
        pasp_ratio: tuple[int, int] | None = None,
        aspect_ratio: str | None = "3:2",
        include_rtmd: bool = True,
    ) -> tuple[Path, Path]:
        mp4 = root / f"{stem}.MP4"
        xml = root / f"{stem}M01.XML"
        xml_txt = bcc.build_synthetic_xml(
            3840,
            2160,
            codec=codec,
            fps="23.976p",
            aspect_ratio=aspect_ratio,
            model_name="ILCE-7C",
        )
        mp4.write_bytes(
            bcc.build_synthetic_mp4(
                3840,
                2160,
                codec=codec,
                timescale=24000,
                sample_delta=1001,
                frame_count=24,
                rtmd_samples=24,
                include_rtmd=include_rtmd,
                embedded_xml=xml_txt,
                tkhd_width=tkhd_width,
                tkhd_height=tkhd_height,
                vprf_sar=vprf_sar,
                pasp_ratio=pasp_ratio,
            )
        )
        xml.write_text(xml_txt, encoding="utf8")
        return mp4, xml

    def test_valid_a7c_anamorphic_3840x2160_3x2_passes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mp4, xml = self._write_anamorphic_clip(Path(tmp))
            rep, _ = bcc.inspect_clip(mp4, xml_path=xml, expect="open-gate", body="a7c")
            self.assertTrue(rep["ok"], rep)
            self.assertEqual(rep["width"], 3840)
            self.assertEqual(rep["height"], 2160)
            self.assertEqual(rep["tkhd_width"], 3240.0)
            self.assertEqual(rep["tkhd_height"], 2160.0)
            self.assertEqual(rep["display_aspect"], "3:2")
            self.assertTrue(rep["anamorphic_3x2"])
            self.assertTrue(rep["vprf_3x2"])
            self.assertTrue(rep["xml_3x2"])
            self.assertEqual(rep["vprf"]["sar"], [27, 32])
            self.assertTrue(rep["rtmd_gyro_present"])
            self.assertEqual(rep["rtmd_samples"], 24)
            self.assertEqual(rep["issues"], [])

    def test_valid_anamorphic_with_matching_pasp_27_32_passes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mp4, xml = self._write_anamorphic_clip(Path(tmp), pasp_ratio=(27, 32))
            rep, _ = bcc.inspect_clip(mp4, xml_path=xml, expect="open-gate", body="a7c")
            self.assertTrue(rep["ok"], rep)
            self.assertEqual(rep["display_aspect"], "3:2")
            self.assertTrue(rep["anamorphic_3x2"])
            self.assertEqual(rep["pasp"], [27, 32])

    def test_stock_16x9_3840x2160_fails_open_gate_and_passes_stock(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mp4, xml = self._write_anamorphic_clip(
                Path(tmp),
                stem="C6346_STOCK",
                tkhd_width=3840,
                vprf_sar=(1, 1),
                pasp_ratio=None,
                aspect_ratio="16:9",
            )
            rep_og, _ = bcc.inspect_clip(mp4, xml_path=xml, expect="open-gate", body="a7c")
            self.assertFalse(rep_og["ok"])
            self.assertEqual(rep_og["display_aspect"], "16:9")
            self.assertFalse(rep_og["anamorphic_3x2"])
            self.assertFalse(rep_og["vprf_3x2"])
            self.assertFalse(rep_og["xml_3x2"])

            rep_st, _ = bcc.inspect_clip(mp4, xml_path=xml, expect="stock", body="a7c")
            self.assertTrue(rep_st["ok"], rep_st)
            self.assertEqual(rep_st["display_aspect"], "16:9")
            self.assertFalse(rep_st["anamorphic_3x2"])

    def test_rejects_mismatched_tkhd_vprf_xml_or_missing_rtmd(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            aspect_cases = [
                ("bad_tkhd", dict(tkhd_width=3840)),
                ("bad_sar", dict(vprf_sar=(1, 1))),
                ("bad_pasp", dict(pasp_ratio=(1, 1))),
                ("xml_16_9", dict(aspect_ratio="16:9")),
                ("xml_none", dict(aspect_ratio=None)),
            ]
            for stem, kwargs in aspect_cases:
                mp4, xml = self._write_anamorphic_clip(root, stem=stem, **kwargs)
                rep, _ = bcc.inspect_clip(mp4, xml_path=xml, expect="open-gate", body="a7c")
                self.assertFalse(rep["ok"], f"{stem} unexpectedly passed: {rep}")
                self.assertFalse(rep["anamorphic_3x2"], stem)

            mp4_no_rtmd, xml_no_rtmd = self._write_anamorphic_clip(root, stem="no_rtmd", include_rtmd=False)
            rep_rtmd, _ = bcc.inspect_clip(mp4_no_rtmd, xml_path=xml_no_rtmd, expect="open-gate", body="a7c")
            self.assertFalse(rep_rtmd["ok"])
            self.assertFalse(rep_rtmd["rtmd_gyro_present"])

    def test_rejects_3840x2160_on_a7iv_and_rejects_anamorphic_in_stock_mode(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            mp4, xml = self._write_anamorphic_clip(Path(tmp), stem="A7C_ANAM")
            rep_a7iv, _ = bcc.inspect_clip(mp4, xml_path=xml, expect="open-gate", body="a7iv")
            self.assertFalse(rep_a7iv["ok"])
            self.assertFalse(rep_a7iv["anamorphic_3x2"])

            rep_stock, _ = bcc.inspect_clip(mp4, xml_path=xml, expect="stock", body="a7c")
            self.assertFalse(rep_stock["ok"])

    def test_batch_auto_mode_distinguishes_anamorphic_3x2_stock_and_square_og(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            self._write_anamorphic_clip(root, stem="A_ANAM_3X2")
            self._write_anamorphic_clip(
                root,
                stem="B_FALLBACK_4K",
                tkhd_width=3840,
                vprf_sar=(1, 1),
                pasp_ratio=None,
                aspect_ratio="16:9",
            )
            sq_xml = bcc.build_synthetic_xml(3840, 2560, "hvc1", "23.976p", aspect_ratio="3:2", model_name="ILCE-7C")
            (root / "C_SQUARE_OG.MP4").write_bytes(
                bcc.build_synthetic_mp4(3840, 2560, "hvc1", 24000, 1001, embedded_xml=sq_xml)
            )
            (root / "C_SQUARE_OGM01.XML").write_text(sq_xml, encoding="utf8")

            batch = bcc.inspect_directory(root, expect="auto", body="a7c")
            self.assertTrue(batch["ok"], batch)
            by_name = {Path(c["file"]).stem: c for c in batch["clips"]}
            self.assertEqual(by_name["A_ANAM_3X2"]["expected_mode"], "open-gate")
            self.assertEqual(by_name["A_ANAM_3X2"]["display_aspect"], "3:2")
            self.assertTrue(by_name["A_ANAM_3X2"]["anamorphic_3x2"])

            self.assertEqual(by_name["B_FALLBACK_4K"]["expected_mode"], "stock")
            self.assertEqual(by_name["B_FALLBACK_4K"]["display_aspect"], "16:9")

            self.assertEqual(by_name["C_SQUARE_OG"]["expected_mode"], "open-gate")
            self.assertEqual(by_name["C_SQUARE_OG"]["display_aspect"], "3:2")
            self.assertFalse(by_name["C_SQUARE_OG"]["anamorphic_3x2"])

    def test_selftest_passes(self) -> None:
        self.assertTrue(bcc.run_selftest(verbose=False))


if __name__ == "__main__":
    unittest.main()
