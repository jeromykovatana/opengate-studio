# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline gates for the ZV-E1 RAM-only Pilot canvas prototype."""
from __future__ import annotations

import importlib.util
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORKSPACE = ROOT.parent
PILOT_SRC = ROOT / "src/pilot"
A6700_APPFW = WORKSPACE / "firmwares/a6700/extracted/nflasha15_usr/lib/appFw.so"
ZVE1_APPFW = WORKSPACE / "firmwares/zve1/extracted/nflasha15_usr/lib/appFw.so"
ZVE1_LIBOBJ = WORKSPACE / "firmwares/zve1/extracted/nflasha15_usr/lib/libObj.so"


def load_mapper():
    spec = importlib.util.spec_from_file_location("map_pilot_offsets", ROOT / "scripts/map_pilot_offsets.py")
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


class PilotPrototypeTests(unittest.TestCase):
    def test_zve1_frame_touch_and_text_hooks_from_relocations(self):
        if not A6700_APPFW.is_file() or not ZVE1_APPFW.is_file():
            self.skipTest("offline firmware references are not installed")
        try:
            mapper = load_mapper()
        except ImportError as exc:
            self.skipTest(f"optional dependency unavailable: {exc}")
        source = mapper.ElfImage(A6700_APPFW, mapper.EXPECTED_A6700)
        target = mapper.ElfImage(ZVE1_APPFW, mapper.EXPECTED_ZVE1)
        expected = {
            "_ZN2ux6wgtsys12WidgetSystem11updateFrameEv": 0x567E0F8,
            "_ZN2ux6gfxeng14GraphicsEngine15drawFramebufferEv": 0x567E2A8,
            "_ZN2ux6wgtsys12WidgetSystem13postMouseMoveEhssNS_4core8MsecTimeE": 0x567E140,
            "_ZN2ux6wgtsys12WidgetSystem14postMousePressEhhNS_4core8MsecTimeE": 0x567E9C8,
            "_ZN2ux6wgtsys12WidgetSystem16postMouseReleaseEhhNS_4core8MsecTimeE": 0x567E008,
            "_ZN2ux6gfxeng10TextSprite9setStringEPKc": 0x567D010,
            "_ZN2ux6gfxeng10TextSprite9setStringEj": 0x567DF48,
        }
        source_relocs = source.relocation_symbols()
        target_relocs = target.relocation_symbols()
        for symbol, address in expected.items():
            self.assertIn(symbol, source_relocs.values(), symbol)
            self.assertEqual(target_relocs.get(address), symbol)
            self.assertEqual(sum(value == symbol for value in target_relocs.values()), 1)

    def test_all_native_canvas_symbols_exist_on_zve1(self):
        if not ZVE1_LIBOBJ.is_file() or not shutil.which("nm"):
            self.skipTest("ZV-E1 libObj or nm is unavailable")
        symbols = set()
        for path in PILOT_SRC.rglob("*.c"):
            text = path.read_text(encoding="utf-8")
            symbols.update(re.findall(r'resolve_native\("([^"]+)"\)', text))
            symbols.update(re.findall(r'dlsym\(RTLD_DEFAULT,\s*"([^"]+)"', text))
        native = {name for name in symbols if name.startswith("_Z")}
        self.assertGreater(len(native), 25)
        exports = subprocess.run(
            ["nm", "-D", "--defined-only", str(ZVE1_LIBOBJ)],
            check=True, capture_output=True, text=True,
        ).stdout
        missing = sorted(name for name in native if name not in exports)
        self.assertEqual(missing, [])

    def test_no_persistent_flash_or_bootstrap_paths(self):
        forbidden = ("/dev/nflash", "boot0", "boot1", "BK4", "/usr/lib/pilot", "cp-install", "flash install")
        for path in PILOT_SRC.rglob("*"):
            if path.suffix not in {".c", ".h", ".sh", ".py"}:
                continue
            text = path.read_text(encoding="utf-8")
            for token in forbidden:
                self.assertNotIn(token, text, f"{path}: {token}")

    def test_unproven_disp_paths_are_disabled(self):
        text = (PILOT_SRC / "modules/pilot_canvas/canvas_panel.c").read_text(encoding="utf-8")
        for name in ("APPFW_GOT_LV_LCD_DISP_KEY", "APPFW_FN_LV_LCD_DISP_KEY",
                     "APPFW_GOT_LV_EVF_DISP_KEY", "APPFW_FN_LV_EVF_DISP_KEY",
                     "APPFW_BSS_DISP_MODE_MONITOR", "APPFW_BSS_DISP_MODE_FINDER"):
            self.assertRegex(text, rf"#define\s+{name}\s+0ull")
        self.assertIn("if (!off)\n        return -1;", text)

    def test_native_opd_discovery_suite(self):
        if not shutil.which("cc"):
            self.skipTest("host C compiler unavailable")
        build = ROOT / "build/tests"
        build.mkdir(parents=True, exist_ok=True)
        output = build / "test_opd_discovery"
        subprocess.run([
            "cc", "-std=c11", "-O1", "-Wall", "-Wextra", "-Werror",
            "tests/test_opd_discovery.c", "src/pilot/modules/pilot_canvas/opd_discovery.c",
            "-o", str(output),
        ], cwd=ROOT, check=True, capture_output=True, text=True)
        result = subprocess.run([str(output)], check=True, capture_output=True, text=True)
        self.assertIn("PASS OPD discovery", result.stdout)

    def test_cp_writes_are_refused_by_runtime_api(self):
        text = (PILOT_SRC / "patch/pilot_api.c").read_text(encoding="utf-8")
        self.assertIn(".read = pilot_cp_mem_read_impl", text)
        for name in ("api_cp_write_refused", "api_cp_patch_refused",
                     "api_cp_write_async_refused", "api_cp_patch_async_refused"):
            self.assertGreaterEqual(text.count(name), 2)
        self.assertNotIn(".write = pilot_cp_mem_write_impl", text)
        self.assertNotIn(".patch = pilot_cp_mem_patch_impl", text)

    def test_runtime_paths_and_deployment_are_fail_closed(self):
        entry = (PILOT_SRC / "patch/pilot_entry.c").read_text(encoding="utf-8")
        modules = (PILOT_SRC / "patch/pilot_modules.c").read_text(encoding="utf-8")
        self.assertIn("/tmp/jiritsu/pilot", entry)
        self.assertIn("/tmp/jiritsu/pilot/modules", modules)
        self.assertNotIn("/tmp_wbshd/pilot", entry + modules)
        metadata = (PILOT_SRC / "modules/pilot_canvas/module.json").read_text(encoding="utf-8")
        self.assertIn('"deployment_allowed": false', metadata)
        self.assertIn('"hardware_write_approved": false', metadata)
        self.assertIn('"persistent_writes": false', metadata)
        self.assertIn('"requires": ["pilot_menu_ui.so"]', metadata)


if __name__ == "__main__":
    unittest.main()
