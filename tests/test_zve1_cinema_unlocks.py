#!/usr/bin/env python3
"""Integration, pin, disjointness, and CLI --dry-run tests for ZV-E1 2.02 Cine EI & Shutter Angle."""
from __future__ import annotations

import hashlib
import json
import re
import struct
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parent
STUDIO_ROOT = TESTS_DIR.parent
CLI_DIR = STUDIO_ROOT / "cli"
SCRIPTS_DIR = STUDIO_ROOT / "scripts"
SRC_COMMON = STUDIO_ROOT / "src" / "common"
KIT_DIR = STUDIO_ROOT / "kits" / "zve1_202"
MANIFEST_PATH = KIT_DIR / "manifest.json"
STUDIO_CLI = CLI_DIR / "studio_cli.py"
LIVE_APPLY = CLI_DIR / "studio_live_apply.py"

for _p in (CLI_DIR, SCRIPTS_DIR, SRC_COMMON):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import reloc_guard  # noqa: E402
import studio_cli  # noqa: E402
import studio_step_run  # noqa: E402
import verify_clean_room as vcr  # noqa: E402


def _run_cli(*args: str) -> tuple[int, dict]:
    proc = subprocess.run(
        [sys.executable, "-B", str(STUDIO_CLI), *args],
        capture_output=True,
        text=True,
        encoding="utf8",
    )
    payload = json.loads(proc.stdout) if proc.stdout.strip() else {}
    return proc.returncode, payload


def _run_live_apply(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-B", str(LIVE_APPLY), *args],
        capture_output=True,
        text=True,
        encoding="utf8",
    )


def _extract_events(stdout: str) -> list[dict]:
    events = []
    for line in stdout.splitlines():
        if line.startswith("@OG_EVENT "):
            events.append(json.loads(line[len("@OG_EVENT ") :]))
    return events


def _has_pwrite64_syscall(elf_bytes: bytes) -> bool:
    """Scan AArch64 PT_LOAD PF_X instructions for svc #0 preceded by x8/w8 = 68 (0x44)."""
    e_phoff = struct.unpack_from("<Q", elf_bytes, 32)[0]
    e_phentsize, e_phnum = struct.unpack_from("<HH", elf_bytes, 54)
    try:
        from capstone import Cs, CS_ARCH_ARM64, CS_MODE_ARM
    except ImportError:
        for i in range(e_phnum):
            p_type, p_flags, p_off, _p_va, _, p_filesz, _, _ = struct.unpack_from(
                "<IIQQQQQQ", elf_bytes, e_phoff + i * e_phentsize
            )
            if p_type != 1 or not (p_flags & 1):
                continue
            seg = elf_bytes[p_off : p_off + p_filesz]
            words = [
                struct.unpack_from("<I", seg, off)[0]
                for off in range(0, len(seg) - 3, 4)
            ]
            for idx, w in enumerate(words):
                if w == 0xD4000001:  # svc #0
                    for back in range(1, min(6, idx + 1)):
                        if words[idx - back] in (0x52800888, 0xD2800888):  # movz w8/x8, #0x44
                            return True
        return False

    md = Cs(CS_ARCH_ARM64, CS_MODE_ARM)
    insns = []
    for i in range(e_phnum):
        p_type, p_flags, p_off, p_va, _, p_filesz, _, _ = struct.unpack_from(
            "<IIQQQQQQ", elf_bytes, e_phoff + i * e_phentsize
        )
        if p_type == 1 and (p_flags & 1):
            insns.extend(md.disasm(elf_bytes[p_off : p_off + p_filesz], p_va))
    for idx, ins in enumerate(insns):
        if ins.mnemonic == "svc":
            for back in range(1, min(6, idx + 1)):
                bi = insns[idx - back]
                if bi.mnemonic == "mov" and bi.op_str.lower() in ("x8, #0x44", "w8, #0x44"):
                    return True
    return False


class Zve1CinemaUnlocksTests(unittest.TestCase):
    def test_manifest_integrity_pins_and_clean_room(self) -> None:
        man = json.loads(MANIFEST_PATH.read_text(encoding="utf8"))
        self.assertEqual(man["body_id"], "zve1_202")
        self.assertEqual(man["firmware"], "2.02")
        self.assertEqual(man["version_txt"], "32000_08.2025101101")
        self.assertEqual(man["toolchain"], "ziglang 0.13.0 (clang 18.1.6)")
        self.assertFalse(man["persistent_writes"])

        for ro_step in ("E18", "A18"):
            self.assertIn(ro_step, man["readonly"])
        for wr_step in ("E19", "E20", "A19", "A20"):
            self.assertIn(wr_step, man["steps"])

        cine = man["packs"]["cine_ei"]
        self.assertFalse(cine["required"])
        self.assertFalse(cine.get("default_enabled", True))
        self.assertEqual(cine["apply_steps"], ["E19"])
        self.assertEqual(cine["putback_steps"], ["E20"])

        sa = man["packs"]["shutter_angle"]
        self.assertFalse(sa["required"])
        self.assertFalse(sa.get("default_enabled", True))
        self.assertEqual(sa["apply_steps"], ["A19"])
        self.assertEqual(sa["putback_steps"], ["A20"])

        for step_id, entry in (
            *((k, man["readonly"][k]) for k in ("E18", "A18")),
            *((k, man["steps"][k]) for k in ("E19", "E20", "A19", "A20")),
        ):
            so_path = KIT_DIR / entry["file"]
            self.assertTrue(so_path.is_file(), f"Missing {so_path}")
            raw = so_path.read_bytes()
            self.assertLessEqual(len(raw), 65520, f"{step_id} exceeds 65520 B")
            self.assertEqual(len(raw), entry["size"])
            self.assertEqual(hashlib.sha256(raw).hexdigest(), entry["sha256"])
            self.assertIn(b"clang version 18.1.6", raw)
            self.assertNotIn(b"/tmp/jiritsu", raw)
            reloc_res = reloc_guard.assert_no_abs_relocs(so_path)
            self.assertTrue(reloc_res["ok"], f"{step_id}: {reloc_res}")
            undef, defined = vcr.parse_elf64_aarch64_dynsym(raw)
            self.assertEqual([s for s in undef if s not in vcr.ALLOWED_UNDEFINED_SYMBOLS], [])
            self.assertEqual([s for s in defined if s not in vcr.ALLOWED_DEFINED_SYMBOLS], [])
            if step_id in ("E18", "A18"):
                self.assertFalse(_has_pwrite64_syscall(raw), f"{step_id} must be read-only (0 pwrite64)")

    def test_caves_and_hooks_disjoint_from_lcdcycle_and_cineprobe(self) -> None:
        cine_design = json.loads((STUDIO_ROOT / "designs" / "cineei_zv_202.json").read_text(encoding="utf8"))
        sa_design = json.loads((STUDIO_ROOT / "designs" / "shutter_angle_zv_202.json").read_text(encoding="utf8"))
        lcd_h = (STUDIO_ROOT / "src" / "zve1_202" / "expected_mp_lcdcycle_zv_v1.h").read_text(encoding="utf8")

        cine_rx = (int(cine_design["cave"]["va"], 16), int(cine_design["cave"]["va"], 16) + int(cine_design["cave"]["size"]))
        sa_rx = (int(sa_design["caves"]["rx"]["start"], 16), int(sa_design["caves"]["rx"]["start"], 16) + int(sa_design["caves"]["rx"]["used"]))
        lcd_rx = (0x17D5FE8, 0x17D65C0)
        cineprobe_rx = (0x17D65C0, 0x17D67C0)

        rx_ranges = [
            ("cine_ei", cine_rx),
            ("shutter_angle", sa_rx),
            ("lcdcycle_zv_v1", lcd_rx),
            ("cineprobe", cineprobe_rx),
        ]
        for i, (n1, (s1, e1)) in enumerate(rx_ranges):
            self.assertLess(s1, e1)
            for n2, (s2, e2) in rx_ranges[i + 1 :]:
                self.assertTrue(e1 <= s2 or e2 <= s1, f"RX cave overlap: {n1} {hex(s1)}..{hex(e1)} vs {n2} {hex(s2)}..{hex(e2)}")

        cine_bss = (int(cine_design["reservations"]["bss_start"], 16), int(cine_design["reservations"]["bss_end"], 16))
        sa_bss = (int(sa_design["caves"]["rw"]["start"], 16), int(sa_design["caves"]["rw"]["end"], 16))
        self.assertEqual(cine_bss, (0x09691E00, 0x09691F00))
        self.assertEqual(sa_bss, (0x09691F00, 0x09692000))
        self.assertTrue(cine_bss[1] <= sa_bss[0] or sa_bss[1] <= cine_bss[0])

        # Verify all hook addresses across Cine EI, Shutter Angle, and lcdcycle_zv_v1 are distinct
        cine_hooks = {int(h["va"], 16) for h in cine_design["hooks"]}
        sa_hooks = {int(p["va"], 16) for p in sa_design["patches"] if p["kind"] == "text"}
        lcd_sites = {
            int(m.group(1), 16)
            for m in re.finditer(r"\{\s*(0x[0-9a-fA-F]+),\s*\d+,\s*1,", lcd_h)
        }
        self.assertIn(0x1F7C61C, lcd_sites)
        self.assertEqual(cine_hooks & sa_hooks, set())
        self.assertEqual(cine_hooks & lcd_sites, set())
        self.assertEqual(sa_hooks & lcd_sites, set())
        self.assertEqual(sa_design["ux"]["toggle_key"], "0x02150000")

    def test_studio_cli_dry_run_preflight_gate_and_pack_resolution(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            for ro_step in ("E18", "A18"):
                rc_dr, dr = _run_cli("preflight", "--body", "zve1_202", "--step", ro_step, "--dry-run", "--json")
                self.assertEqual(rc_dr, 0, dr)
                self.assertTrue(dr["dry_run"])
                self.assertEqual(dr["step"], ro_step)
                self.assertFalse(dr["ready"])
                self.assertTrue(dr["preflight_ok"])

                rc_ro, ro = _run_cli(
                    "preflight", "--body", "zve1_202", "--step", ro_step,
                    "--mock-camera", "--mock-state", "stock", "--session-dir", tmp, "--json",
                )
                self.assertEqual(rc_ro, 0, ro)
                self.assertFalse(ro["ready"])
                self.assertTrue(ro["preflight_ok"])

                rc_prep, prep = _run_cli(
                    "prepare-live-command", "--action", ro_step, "--body", "zve1_202", "--session-dir", tmp, "--json"
                )
                self.assertEqual(rc_prep, 0, prep)
                self.assertIn(ro_step, prep["preview"])

            # Feature preflights E18/A18 alone MUST NOT unlock Open-Gate apply
            rc_blk, blk = _run_cli(
                "apply", "--body", "zve1_202", "--packs", "cine_ei,shutter_angle",
                "--mock-camera", "--session-dir", tmp, "--json",
            )
            self.assertNotEqual(rc_blk, 0)
            self.assertIn("Refusing apply", blk["error"])

            # --dry-run inspects pack plan cleanly without mutating mock state
            rc_app_dr, app_dr = _run_cli(
                "apply", "--body", "zve1_202", "--packs", "cine_ei,shutter_angle",
                "--session-dir", tmp, "--dry-run", "--json",
            )
            self.assertEqual(rc_app_dr, 0, app_dr)
            self.assertTrue(app_dr["dry_run"])
            self.assertIn("E19", app_dr["steps_run"])
            self.assertIn("A19", app_dr["steps_run"])
            self.assertEqual(app_dr["readonly_preflights"], ["E18", "A18"])

            # Full stock preflight unlocks mock apply, followed by putback
            rc_pre, pre = _run_cli(
                "preflight", "--body", "zve1_202", "--mock-camera", "--mock-state", "stock",
                "--session-dir", tmp, "--json",
            )
            self.assertEqual(rc_pre, 0, pre)
            self.assertTrue(pre["ready"])

            rc_app, app = _run_cli(
                "apply", "--body", "zve1_202", "--packs", "mp4_3x2,cine_ei,shutter_angle",
                "--mock-camera", "--session-dir", tmp, "--json",
            )
            self.assertEqual(rc_app, 0, app)
            self.assertIn("A19", app["steps_run"])
            self.assertIn("E19", app["steps_run"])
            self.assertEqual(app["readonly_preflights"], ["E18", "A18"])

            rc_put, put = _run_cli(
                "putback", "--body", "zve1_202", "--mock-camera", "--session-dir", tmp, "--json",
            )
            self.assertEqual(rc_put, 0, put)
            self.assertIn("E20", put["steps_run"])
            self.assertIn("A20", put["steps_run"])

    def test_studio_live_apply_dry_run_and_feature_preflight_gate(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            sdir = Path(tmp)
            # 1. Read-only E18 and A18 dry-run (both packet dry-run and simulated events)
            for ro_step in ("E18", "A18"):
                p_pkt = _run_live_apply(ro_step, "--body", "zve1_202", "--session-dir", tmp, "--dry-run")
                self.assertEqual(p_pkt.returncode, 0, p_pkt.stderr + p_pkt.stdout)
                self.assertIn("SET_FILE_PATH", p_pkt.stdout)
                self.assertIn(f"libJit_zv_{ro_step}.so", p_pkt.stdout)

                p_sim = _run_live_apply(
                    ro_step, "--body", "zve1_202", "--session-dir", tmp,
                    "--dry-run", "--simulate-events", "--json-events",
                )
                self.assertEqual(p_sim.returncode, 0, p_sim.stderr + p_sim.stdout)
                evs = _extract_events(p_sim.stdout)
                self.assertEqual(evs[-1]["type"], "complete")
                self.assertFalse(evs[-1]["ready"])
                self.assertTrue(evs[-1]["preflight_ok"])
                self.assertEqual(evs[-1]["steps_run"], [ro_step])

            # 2. apply / putback / express-apply dry-run for cine_ei & shutter_angle
            for action in ("apply", "putback"):
                p_wr = _run_live_apply(
                    action, "--body", "zve1_202", "--packs", "cine_ei,shutter_angle",
                    "--session-dir", tmp, "--dry-run",
                )
                self.assertEqual(p_wr.returncode, 0, p_wr.stderr + p_wr.stdout)
                self.assertIn("Dry run only: nothing was sent to any device.", p_wr.stdout)

            p_exp = _run_live_apply(
                "express-apply", "--body", "zve1_202", "--packs", "cine_ei,shutter_angle",
                "--session-dir", tmp, "--dry-run", "--simulate-events", "--json-events",
            )
            self.assertEqual(p_exp.returncode, 0, p_exp.stderr + p_exp.stdout)
            exp_evs = _extract_events(p_exp.stdout)
            plan_ids = [s["id"] for s in exp_evs[0]["steps"]]
            self.assertEqual(plan_ids[:3], ["check", "E18", "A18"])
            self.assertIn("E19", plan_ids)
            self.assertIn("A19", plan_ids)
            self.assertEqual(exp_evs[-1]["type"], "complete")
            self.assertEqual(exp_evs[-1]["active_packs"], ["core_open_gate", "shutter_angle", "cine_ei"])

            # 3. validate_feature_preflights_for_apply enforces fresh E18/A18 live sessions
            man = json.loads(MANIFEST_PATH.read_text(encoding="utf8"))
            dev_sha = man["device_info"]["sha256"]
            man_sha = studio_cli.compute_kit_manifest_sha256(KIT_DIR)
            ok_missing, _ = studio_cli.validate_feature_preflights_for_apply(
                sdir, "zve1_202", KIT_DIR, man, ["core_open_gate", "cine_ei", "shutter_angle"]
            )
            self.assertFalse(ok_missing)

            now_ts = time.time()
            for ro_step in ("E18", "A18"):
                studio_cli._write_session(sdir, {
                    "kind": ro_step,
                    "body_id": "zve1_202",
                    "mode": "live_usb",
                    "ready": False,
                    "preflight_ok": True,
                    "verified": True,
                    "state": "stock",
                    "verdict": f"VERDICT READY ({ro_step} stock)",
                    "manifest_sha256": man_sha,
                    "camera_identity": {"device_info_sha256": dev_sha, "msc_usb_id": "054c:0e46"},
                    "expires_at": now_ts + 900,
                    "pins_ok": True,
                })
            ok_ready, msg_ready = studio_cli.validate_feature_preflights_for_apply(
                sdir, "zve1_202", KIT_DIR, man, ["core_open_gate", "cine_ei", "shutter_angle"]
            )
            self.assertTrue(ok_ready, msg_ready)

    def test_step_run_report_handles_a18_e18_zprobe(self) -> None:
        class _FakeSession:
            def __init__(self) -> None:
                self.saved: dict[str, bytes] = {}
                self.lines: list[str] = []

            def save_bytes(self, name: str, data: bytes) -> None:
                self.saved[name] = data

            def say(self, line: str) -> None:
                self.lines.append(line)

        report_name = studio_step_run.BODY_CONFIG["zve1_202"]["report_name"]
        cases = (
            (
                "A18",
                b"shutter_angle_zv_202 level=A18\nOK: A18 readcheck PASSED (stock)\n",
                "VERDICT READY (shutter_angle stock)",
                "OK: A18 readcheck PASSED (stock)",
            ),
            (
                "E18",
                b"cineei_zv_202 level=E18\nREADCHECK_OK undo_applied=0\n",
                "VERDICT READY (cine_ei stock)",
                "READCHECK_OK undo_applied=0",
            ),
            (
                "Zprobe",
                b"ZV_WILDCARD_PROBE_RO_V1\nRESULT=PROBE_OK\n",
                "VERDICT READY (wildcard probe ok)",
                "RESULT=PROBE_OK",
            ),
        )
        for which, payload, expected_verdict, expected_result in cases:
            studio_step_run.use("zve1_202", which)
            facts = studio_step_run.parse_readonly_result("zve1_202", which, payload)
            sess = _FakeSession()
            studio_step_run.report(sess, facts, which)
            self.assertIn(report_name, sess.saved)
            text = sess.saved[report_name].decode("utf8")
            self.assertIn(expected_verdict, text)
            self.assertIn(f"result: {expected_result}", text)
            self.assertIn("no problem lines", text)


if __name__ == "__main__":
    unittest.main()
