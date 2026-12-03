#!/usr/bin/env python3
"""Offline audit & Unicorn emulation tests for xavc_si (+0xa7 Level 51->60, dead m_vpcSt[9]) and dmmwb 0x57f headroom."""
from __future__ import annotations

import json
import struct
import unittest
from pathlib import Path

STUDIO_ROOT = Path(__file__).resolve().parent.parent
WORKSPACE_ROOT = STUDIO_ROOT.parent
FW_ROOT = WORKSPACE_ROOT / "firmwares"

try:
    from unicorn import UC_ARCH_ARM64, UC_MODE_ARM, Uc, arm64_const as A64
except ImportError:
    Uc = None  # type: ignore[assignment]
    UC_ARCH_ARM64 = UC_MODE_ARM = 0  # type: ignore[assignment]
    A64 = None  # type: ignore[assignment]


class TestXavcSiHardening(unittest.TestCase):
    def test_all_xavcsi_designs_have_a7_level60_and_zero_guard_collisions(self) -> None:
        bodies = (
            ("fx3_702", 12, FW_ROOT / "fx3" / "ghidra_targets" / "av-cam.bin"),
            ("s3_501", 12, FW_ROOT / "a7siii" / "ghidra_targets" / "av-cam.bin"),
            ("zv_202", 6, FW_ROOT / "zve1" / "ghidra_targets" / "av-cam.bin"),
            ("fx3a_200", 12, FW_ROOT / "fx3a" / "ghidra_targets" / "av-cam.bin"),
            ("fx3a_202", 12, None),
        )
        for bid, expected_profs, av_path in bodies:
            dj = json.loads((STUDIO_ROOT / "designs" / f"og_xavcsi_{bid}.json").read_text(encoding="utf-8"))
            mp4j = json.loads((STUDIO_ROOT / "designs" / f"mp4_3x2_{bid}.json").read_text(encoding="utf-8"))
            patches = dj["patches"]
            lvl_patches = [p for p in patches if p.get("kind") == "A2-level"]
            self.assertEqual(len(lvl_patches), expected_profs, f"{bid}: expected {expected_profs} +0xa7 patches")
            prof90_offs = {
                int(p["file_off"], 16)
                for p in patches
                if p.get("binary") == "av-cam.bin" and "+0x90 AVC raster height" in p.get("note", "")
            }
            self.assertEqual(len(prof90_offs), expected_profs)
            for p in lvl_patches:
                off = int(p["file_off"], 16)
                self.assertIn(off - 0x17, prof90_offs, f"{bid}: {hex(off)} not at po+0xa7")
                self.assertEqual(p["old"], "33")
                self.assertEqual(p["new"], "3c")
                self.assertEqual(p["length"], 1)

            # Check zero guard collisions across og_xavcsi + mp4_3x2
            all_guards = dj.get("guards", []) + mp4j.get("guards", [])
            av_guards = [
                (int(g["file_off"], 16), int(g["file_off"], 16) + len(bytes.fromhex(g["bytes"])))
                for g in all_guards
                if g.get("binary") == "av-cam.bin"
            ]
            for p in lvl_patches:
                off = int(p["file_off"], 16)
                for gs, ge in av_guards:
                    self.assertFalse(gs <= off < ge, f"{bid}: +0xa7 {hex(off)} collides with guard {hex(gs)}..{hex(ge)}")

            if av_path is not None and av_path.is_file():
                av = av_path.read_bytes()
                for p in lvl_patches:
                    off = int(p["file_off"], 16)
                    self.assertEqual(av[off], 0x33, f"{bid}: stock av-cam +0xa7 at {hex(off)} != 0x33")

            # Confirm dead m_vpcSt[9] is not needlessly patched in xavc_si
            self.assertFalse(any("vpcSt" in p.get("note", "") for p in patches))

    @unittest.skipIf(Uc is None, "unicorn required for LEVEL_GET AArch64 emulation")
    def test_level_get_emulation_reads_a7_51_to_60_on_disk_firmwares(self) -> None:
        targets = (
            ("fx3_702", FW_ROOT / "fx3" / "ghidra_targets" / "av-cam.bin", 0x22615C, 0xDFF8, "og_xavcsi_fx3_702.json"),
            ("s3_501", FW_ROOT / "a7siii" / "ghidra_targets" / "av-cam.bin", 0x21FF10, 0xDFF8, "og_xavcsi_s3_501.json"),
            ("zv_202", FW_ROOT / "zve1" / "ghidra_targets" / "av-cam.bin", 0x221108, 0xDFF0, "og_xavcsi_zv_202.json"),
            ("fx3a_200", FW_ROOT / "fx3a" / "ghidra_targets" / "av-cam.bin", 0x22615C, 0xDFF8, "og_xavcsi_fx3a_200.json"),
        )
        ran = 0
        for bid, av_path, start_off, ctx_off, dj_name in targets:
            if not av_path.is_file():
                continue
            ran += 1
            av = bytearray(av_path.read_bytes())
            dj = json.loads((STUDIO_ROOT / "designs" / dj_name).read_text(encoding="utf-8"))
            prof90 = next(
                p for p in dj["patches"]
                if p.get("binary") == "av-cam.bin" and "+0x90 AVC raster height" in p.get("note", "")
            )
            prof_base = int(prof90["file_off"], 16) - 0x90

            def run_level_get(av_bytes: bytes) -> int:
                code_base = 0x10000000
                ctx_va = 0x20000000
                prof_va = 0x30000000
                uc = Uc(UC_ARCH_ARM64, UC_MODE_ARM)
                uc.mem_map(code_base, 0x10000)
                page_off = start_off & ~0xFFF
                uc.mem_write(code_base, av_bytes[page_off : page_off + 0x1000])
                uc.mem_map(ctx_va, 0x10000)
                uc.mem_write(ctx_va + ctx_off, struct.pack("<Q", prof_va))
                uc.mem_map(prof_va, 0x1000)
                uc.mem_write(prof_va, av_bytes[prof_base : prof_base + 0x100])
                uc.reg_write(A64.UC_ARM64_REG_X20, ctx_va)
                # Execute exact 4 instructions: mov w8; ldr x8,[x20,x8]; cbz x8; ldrb w8,[x8,#0xa7]
                entry = code_base + (start_off & 0xFFF)
                uc.emu_start(entry, entry + 0x10, count=4)
                return uc.reg_read(A64.UC_ARM64_REG_W8)

            self.assertEqual(run_level_get(bytes(av)), 0x33, f"{bid}: stock +0xa7 != 51")
            for p in dj["patches"]:
                if p.get("binary") == "av-cam.bin":
                    foff = int(p["file_off"], 16)
                    old = bytes.fromhex(p["old"])
                    new = bytes.fromhex(p["new"])
                    self.assertEqual(bytes(av[foff : foff + len(old)]), old)
                    av[foff : foff + len(new)] = new
            self.assertEqual(run_level_get(bytes(av)), 0x3C, f"{bid}: patched +0xa7 != 60")

        if ran == 0:
            self.skipTest("No local av-cam.bin firmwares present")

    def test_dmmwb_0x57f_headroom_zve1_and_a6700(self) -> None:
        # Static design JSON checks (always run in CI without firmwares/)
        zv_dmm = json.loads((STUDIO_ROOT / "designs" / "dmmwb_zv_v1.json").read_text(encoding="utf-8"))
        self.assertEqual(zv_dmm["summary"]["unit_size"], 26214400)
        self.assertEqual(zv_dmm["summary"]["parent_size"], 28311552)
        self.assertEqual(zv_dmm["summary"]["left_free_in_the_parent"], 2097152)

        a6_dmm = json.loads((STUDIO_ROOT / "designs" / "dmmwb_a6700_200.json").read_text(encoding="utf-8"))
        fit_unit = a6_dmm["dmm_ram"]["fit_unit_size"]
        fit_count = a6_dmm["dmm_ram"]["fit_count"]
        self.assertEqual(fit_unit, 23943680)
        self.assertEqual(fit_count, 3)

        # Verify against DmmCfg.bin pools when local firmwares/ are present
        a6_cfg = FW_ROOT / "a6700" / "ghidra_targets" / "DmmCfg.bin"
        if a6_cfg.is_file():
            raw = a6_cfg.read_bytes()
            pools = {}
            for off in range(0, len(raw) - 12, 4):
                key, sz, grp = struct.unpack_from("<3I", raw, off)
                if key in (0x6FA, 0x74D) and grp == 0x10F:
                    pools[key] = sz
            self.assertGreaterEqual(pools[0x6FA], fit_unit * fit_count)
            self.assertGreaterEqual(pools[0x74D], fit_unit * fit_count)


if __name__ == "__main__":
    unittest.main()
