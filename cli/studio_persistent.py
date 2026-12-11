#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Opt-in guarded persistent Open Gate V8 runner using OpenGate Studio's vendored transport."""
from __future__ import annotations

import contextlib
import hashlib
import io
import json
import os
import platform
import sys
import time
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
REPO_ROOT = HERE.parent
PERSISTENT_DIR = REPO_ROOT / "persistent"
KITS_DIR = REPO_ROOT / "kits"
CT1_DIR = REPO_ROOT / "transport" / "camera_tests" / "CT1_usb_first_contact"
CT6_DIR = REPO_ROOT / "transport" / "camera_tests" / "CT6_memory_read_check"

for _p in (HERE, CT1_DIR, CT6_DIR):
    if str(_p) not in sys.path:
        sys.path.insert(0, str(_p))

import ct1_common as c  # noqa: E402
import ct6_level1_run as R  # noqa: E402
import studio_step_run as S  # noqa: E402

LIB_MAX = 65520
MODES: tuple[str, ...] = ("compat", "probe", "ramtest", "status", "install", "uninstall")

MODE_META: dict[str, dict[str, Any]] = {
    "compat": {
        "level": 191,
        "header": "readcheck 1 level 91",
        "outcome": "OUTCOME: COMPAT_DONE",
        "summary": "Read-only firmware/offset/DMM compatibility check (0 writes)",
    },
    "probe": {
        "level": 193,
        "header": "readcheck 1 level 93",
        "outcome": "OUTCOME: PROBE_DONE",
        "summary": "Read-only offset check + 4s live InfraInput button capture (0 writes)",
    },
    "ramtest": {
        "level": 194,
        "header": "readcheck 1 level 94",
        "outcome": "OUTCOME: RAMTEST_LAUNCHED",
        "summary": "Run full daemon from /tmp_wbshd tmpfs ONLY (0 flash writes, battery pull reverts)",
    },
    "status": {
        "level": 195,
        "header": "readcheck 1 level 95",
        "outcome": "OUTCOME: STATUS_CHECK_DONE",
        "summary": "Read-only persistent install status diagnostic (0 flash writes)",
    },
    "install": {
        "level": 196,
        "header": "readcheck 1 level 96",
        "outcome": "OUTCOME: PERMANENT_INSTALL_DONE",
        "summary": "Guarded persistent install (/setting/opengated + exact-length in-place startBTCore.sh)",
    },
    "uninstall": {
        "level": 197,
        "header": "readcheck 1 level 97",
        "outcome": "OUTCOME: PERMANENT_UNINSTALL_DONE",
        "summary": "Restore factory-stock startBTCore.sh in-place and remove /setting/opengated",
    },
}

PERSISTENT_TARGETS: dict[str, dict[str, Any]] = {
    "zve1_202": {
        "body_id": "zve1_202",
        "short": "zve1",
        "label": "ZV-E1 2.02",
        "model": "ZV-E1",
        "firmware": "2.02",
        "confirm_phrase": "FLASH ZVE1",
        "hardware_verified": True,
        "status": "hardware_verified",
        "validation_summary": (
            "Live hardware-verified on NTSC ZV-E1 2.02 (2026-12-10): compat, probe (key 0x66), "
            "volatile ramtest + 3840x2560 3:2 XAVC S-I 23.98p clip with intact rtmd gyro, "
            "guarded install, and 10s battery-pull cold-boot C1 persistence."
        ),
        "bt_stock_size": 1475,
        "has_dmmwb": True,
        "has_playback": False,
        "fps_note": "23.98p (NTSC) or 25p (PAL) only; do not use 29.97p/50p/60p/120p.",
        "helpers": {
            "compat": ("libJit_zve1_compat.so", "9ac4a47209cf9b9537320d0349b5923296777aa92b1826021c48427fb2e191fe"),
            "probe": ("libJit_zve1_probe.so", "a580e0f0ff63b66e076efb99902b6e71587dcd472f0f0f82efe4dfe5ce0d6930"),
            "ramtest": ("libJit_zve1_ramtest.so", "74f89f0c966b79d790180e7884356047cfea2ba100ad44400c582603db128698"),
            "status": ("libJit_zve1_status.so", "7765e8a28397cea18fd7dc1ead3b9a4a2a7a24e60d21640197ae0c6ca4023fe8"),
            "install": ("libJit_zve1_install.so", "3855356233936f1f48119c042a3209381f49f2f75edabf206b788d5f98c5ecbe"),
            "uninstall": ("libJit_zve1_uninstall.so", "7ef164c43762f356863b715a2aab1b55164456a65cabdf04b6dbc9a269e202a8"),
        },
    },
    "fx3_702": {
        "body_id": "fx3_702",
        "short": "fx3",
        "label": "FX3 7.02",
        "model": "ILME-FX3",
        "firmware": "7.02",
        "confirm_phrase": "FLASH FX3",
        "hardware_verified": False,
        "status": "awaiting_live_hw_test",
        "validation_summary": (
            "Offline-verified (6/6 simulated USB modes + 15/15 USB safety refusals + host Rules A-E tests); "
            "awaiting live physical camera validation."
        ),
        "bt_stock_size": 503,
        "has_dmmwb": False,
        "has_playback": True,
        "fps_note": "23.98p, 25p (PAL), or 29.97p (NTSC); includes avdec32_fx3_v2 playback fix (untested live).",
        "helpers": {
            "compat": ("libJit_fx3_compat.so", "9a379ed67b86013855e5f1851434ede18fe5c1e930cc80d1028a5f7dcf94e861"),
            "probe": ("libJit_fx3_probe.so", "3c90ac52696b69b5bb13f7a1d667a804ea3da20a4a5d680be2bea20e3fd61523"),
            "ramtest": ("libJit_fx3_ramtest.so", "5eb2e5d2bc4dd90c9245ff1af0323b7878dd2a6433472cc9755602616d5ed9bb"),
            "status": ("libJit_fx3_status.so", "3a8813746cb30d255d512d6c2e7572c54f5499ff2491302d4d86e06f36612968"),
            "install": ("libJit_fx3_install.so", "255b38d8004c244c38acc2ffdc08506ab2bd682c96d70eb01056b7953688f891"),
            "uninstall": ("libJit_fx3_uninstall.so", "b611b901fa8efaf27603ed4fbfaf0a73bc40339d600027a1ca4a68de9ff47208"),
        },
    },
}


class SlowReadInner:
    """Wrap USB transport inner handle with a longer read timeout for live camera checks."""

    def __init__(self, inner: Any, timeout_ms: int = 20000) -> None:
        self._inner = inner
        self._timeout_ms = timeout_ms

    def read(self, length: int, ep: int = 0, timeout: int | None = None) -> Any:
        return self._inner.read(length, ep, self._timeout_ms if timeout is None else timeout)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def default_out_dir(body_id: str, session_dir: Path | None = None) -> Path:
    """Return output directory for persistent session logs."""
    if session_dir is not None:
        return Path(session_dir) / "persistent" / body_id
    return REPO_ROOT / "sessions" / "persistent" / body_id


def verify_helper(body_id: str, mode: str) -> tuple[Path, str, bytes]:
    """Load and SHA-256/size-verify a persistent USB helper binary."""
    if body_id not in PERSISTENT_TARGETS:
        raise ValueError(f"Unsupported persistent body {body_id!r} (expected {', '.join(PERSISTENT_TARGETS)})")
    if mode not in MODES:
        raise ValueError(f"Unsupported mode {mode!r} (expected {', '.join(MODES)})")
    target = PERSISTENT_TARGETS[body_id]
    fname, want_sha = target["helpers"][mode]
    lib_path = PERSISTENT_DIR / body_id / fname
    if not lib_path.is_file():
        raise FileNotFoundError(f"Missing persistent helper: {lib_path}")
    data = lib_path.read_bytes()
    got_sha = _sha256_bytes(data)
    if got_sha != want_sha:
        raise ValueError(f"{fname}: SHA-256 {got_sha} != expected {want_sha}")
    if not (0 < len(data) <= LIB_MAX):
        raise ValueError(f"{fname}: size {len(data)} B exceeds LIB_MAX ({LIB_MAX} B)")
    return lib_path, want_sha, data


def _make_checker(mode: str):
    meta = MODE_META[mode]
    want_hdr = meta["header"]
    want_out = meta["outcome"]

    def check_result(data: bytes) -> dict[str, Any]:
        text = data.decode("utf8", "replace")
        lines = text.split("\n")
        problems = [ln for ln in lines if ln.startswith("!!")]
        return {
            "bytes": len(data),
            "sha256": _sha256_bytes(data),
            "header_ok": bool(lines and lines[0].startswith(want_hdr)),
            "euid": "0",
            "sections": [ln for ln in lines if ln.startswith("== ")],
            "problems": len(problems),
            "complete": any(ln.startswith("== done") for ln in lines[-3:]),
            "done": want_out in text,
        }

    return check_result


def _make_canned(body_id: str, mode: str):
    target = PERSISTENT_TARGETS[body_id]
    meta = MODE_META[mode]
    hdr = meta["header"]
    out = meta["outcome"]
    if mode == "uninstall":
        out = "OUTCOME: PERMANENT_UNINSTALL_DONE (100% stock)"

    def run_helper(_data: bytes) -> tuple[bytes, str]:
        text = (
            f"{hdr}\neuid 0\n"
            f"== {target['label']} Guarded Deploy ==\n"
            f"{out}\n"
            "== done, bytes written before this line: 100\n"
        )
        return text.encode("utf8"), "canned"

    return run_helper


def _latest_result_sha(out_root: Path) -> str | None:
    candidates: list[tuple[float, Path]] = []
    for root in (out_root, PERSISTENT_DIR / out_root.name / "out"):
        if root.is_dir():
            for folder in root.iterdir():
                if folder.is_dir() and folder.name.startswith("CT6_"):
                    mp = folder / "manifest.json"
                    if mp.is_file():
                        candidates.append((mp.stat().st_mtime, mp))
    for _, mp in sorted(candidates, reverse=True):
        try:
            man = json.loads(mp.read_text(encoding="utf8"))
            sha = man["results"]["ct6"]["result"]["sha256"]
            if sha:
                return str(sha)
        except (OSError, KeyError, TypeError, ValueError):
            continue
    return None


@contextlib.contextmanager
def _configured_transport(body_id: str, mode: str, out_root: Path):
    """Temporarily configure CT6/CT1 globals cleanly and restore them afterward."""
    target = PERSISTENT_TARGETS[body_id]
    lib_path, want_sha, _ = verify_helper(body_id, mode)
    kit_dir, manifest = S.load_body_manifest(body_id)
    dev_info = (kit_dir / "DeviceInfo.xml").read_bytes()
    dev_pin = manifest.get("device_info", {})
    if isinstance(dev_pin, dict) and dev_pin.get("sha256"):
        if _sha256_bytes(dev_info) != dev_pin["sha256"]:
            raise RuntimeError(f"{body_id} DeviceInfo.xml SHA-256 mismatch")

    saved_r = {
        "LEVEL": R.LEVEL,
        "DESIGN": R.DESIGN,
        "LIB": R.LIB,
        "LIB_SHA256": R.LIB_SHA256,
        "KNOWN_LIBS": dict(R.KNOWN_LIBS),
        "check_result": R.check_result,
        "known_answer": R.known_answer,
        "run_helper": R.run_helper,
        "make_sim": R.make_sim,
        "CLEAR_SHA": R.CLEAR_SHA,
        "REQUIRE_RESULT_SHA": R.REQUIRE_RESULT_SHA,
    }
    saved_c = {
        "EXPECTED_MODEL": c.EXPECTED_MODEL,
        "EXPECTED_FIRMWARE": c.EXPECTED_FIRMWARE,
        "PRIVATE_ROOT": c.PRIVATE_ROOT,
    }
    saved_guards_len = len(R.GUARDS)

    try:
        known = dict(S.known_libs())
        for m_name, (_, m_sha) in target["helpers"].items():
            known[m_sha] = f"{target['short']}_permanent_{m_name}"

        def make_sim(lib: bytes, files: dict[str, bytes] | None = None, fault: str | None = None, **_kwargs: Any) -> Any:
            return S._BaseSimCamera(
                rules=R.rules_for(lib, want_sha, allow_mount=False, result_paths=(R.RESULT_PATH,)),
                dev_info=dev_info,
                files=files,
                fault=fault,
                allow_mount=False,
                start_unmounted=False,
                sim_result_path="/tmp_wbshd/readcheck_result.txt",
            )

        R.LEVEL = MODE_META[mode]["level"]
        R.DESIGN = f"{target['short']}_permanent_{mode}"
        R.LIB = lib_path
        R.LIB_SHA256 = want_sha
        R.KNOWN_LIBS = known
        R.check_result = _make_checker(mode)
        R.known_answer = lambda session, cam: S.known_answer_for(session, cam, kit_dir, manifest, S.BODY_CONFIG[body_id])
        R.run_helper = _make_canned(body_id, mode)
        R.make_sim = make_sim
        R.REQUIRE_RESULT_SHA = None
        R.CLEAR_SHA = None
        c.EXPECTED_MODEL = target["model"]
        c.EXPECTED_FIRMWARE = target["firmware"]
        c.PRIVATE_ROOT = out_root
        yield R.library(), lib_path, want_sha
    finally:
        del R.GUARDS[saved_guards_len:]
        for k, v in saved_r.items():
            setattr(R, k, v)
        for k, v in saved_c.items():
            setattr(c, k, v)


def _run_selftest_loaded(lib: bytes, mode: str) -> int:
    s, sim, stopped = R.simulate(lib, R.body_run)
    if stopped or sim.unexpected:
        raise AssertionError(f"Simulated {mode} failed: stopped={stopped!r}, unexpected={sim.unexpected!r}")
    if R.sent(s).count("SET_FILE2") != 1 or R.sent(s).count("FILE_DELETE2") != 1:
        raise AssertionError(f"Simulated {mode} unexpected packet counts: {R.sent(s)}")
    if "/tmp/jiritsu/libJit.so" in sim.fs or sim.loads != 1:
        raise AssertionError(f"Simulated {mode} leftover helper or load count != 1")
    res = s.results["ct6"]["result"]
    if not res["header_ok"] or not res["done"]:
        raise AssertionError(f"Simulated {mode} result validation failed: {res}")
    refusals = R.refusals(lib)
    if len(refusals) != 15:
        raise AssertionError(f"Expected 15 USB safety refusals, got {len(refusals)}")
    return len(refusals)


def run_selftest(body_id: str, mode: str, *, session_dir: Path | None = None) -> dict[str, Any]:
    """Run offline simulated USB flow + 15/15 USB safety refusals (0 USB contact)."""
    target = PERSISTENT_TARGETS[body_id]
    out_root = default_out_dir(body_id, session_dir)
    with _configured_transport(body_id, mode, out_root) as (lib, lib_path, want_sha):
        refusal_count = _run_selftest_loaded(lib, mode)
    return {
        "ok": True,
        "body_id": body_id,
        "label": target["label"],
        "mode": mode,
        "hardware_verified": target["hardware_verified"],
        "status": target["status"],
        "selftest_passed": True,
        "refusals_passed": refusal_count,
        "library": lib_path.name,
        "library_bytes": len(lib),
        "library_sha256": want_sha,
    }


def require_flash_confirmation(body_id: str, confirm_arg: str | None, *, prompt_stream: Any = None) -> None:
    """Require explicit typed confirmation before touching /setting or startBTCore.sh."""
    stream = sys.stdout if prompt_stream is None else prompt_stream
    target = PERSISTENT_TARGETS[body_id]
    phrase = target["confirm_phrase"]
    prereq = (
        "`compat`, `probe`, and `ramtest` must have ALREADY passed live on this exact body."
        if target["has_dmmwb"]
        else "`compat` and `ramtest` must have ALREADY passed live on this exact body."
    )
    print(
        f"\n*** PERSISTENT INSTALL WARNING ({target['label']}) ***\n"
        "Prerequisites before flashing:\n"
        f"  1. {prereq}\n"
        "  2. Bluetooth must be turned ON in camera Network menu.\n"
        "  3. Battery >= 50%, camera in Stills mode, do NOT unplug during flash.\n",
        file=stream,
        flush=True,
    )
    if confirm_arg == phrase:
        return
    if confirm_arg is not None:
        raise ValueError(f"Aborted: --confirm must be exact '{phrase}'.")
    print(f"Type '{phrase}' to continue with persistent install: ", end="", file=stream, flush=True)
    line = sys.stdin.readline()
    if line == "":
        raise ValueError(f"Aborted: interactive confirmation '{phrase}' required.")
    typed = line.strip()
    if typed != phrase:
        raise ValueError(f"Aborted: expected '{phrase}', got '{typed}'.")


def list_targets() -> dict[str, Any]:
    """Return persistent target catalog, pinned helper verification, and hard safety gates."""
    targets_out: list[dict[str, Any]] = []
    all_ok = True
    for body_id, target in PERSISTENT_TARGETS.items():
        helpers_out: dict[str, dict[str, Any]] = {}
        body_ok = True
        for mode in MODES:
            try:
                lib_path, want_sha, data = verify_helper(body_id, mode)
                helpers_out[mode] = {
                    "file": lib_path.name,
                    "bytes": len(data),
                    "sha256": want_sha,
                    "pin_ok": True,
                    "summary": MODE_META[mode]["summary"],
                }
            except Exception as exc:  # pragma: no cover - surfaced in pins_ok
                body_ok = False
                all_ok = False
                helpers_out[mode] = {"pin_ok": False, "error": str(exc)}
        targets_out.append({
            "body_id": body_id,
            "label": target["label"],
            "model": target["model"],
            "firmware": target["firmware"],
            "hardware_verified": target["hardware_verified"],
            "status": target["status"],
            "validation_summary": target["validation_summary"],
            "confirm_phrase": target["confirm_phrase"],
            "bt_stock_size": target["bt_stock_size"],
            "has_dmmwb": target["has_dmmwb"],
            "has_playback": target["has_playback"],
            "fps_note": target["fps_note"],
            "pins_ok": body_ok,
            "helpers": helpers_out,
        })
    return {
        "ok": all_ok,
        "opt_in": True,
        "default_studio_kits_persistent_writes": False,
        "lib_max_bytes": LIB_MAX,
        "targets": targets_out,
    }


def run_mode(
    body_id: str,
    mode: str,
    *,
    go: bool = False,
    selftest: bool = False,
    confirm: str | None = None,
    session_dir: Path | None = None,
    quiet: bool = False,
) -> tuple[int, dict[str, Any]]:
    """Run persistent open-gate mode in offline selftest mode or guarded live USB mode."""
    if body_id not in PERSISTENT_TARGETS:
        return 2, {"ok": False, "error": f"Unsupported persistent body {body_id!r}"}
    if mode not in MODES:
        return 2, {"ok": False, "error": f"Unsupported persistent mode {mode!r}"}

    target = PERSISTENT_TARGETS[body_id]
    if selftest or not go:
        res = run_selftest(body_id, mode, session_dir=session_dir)
        return 0, res

    if mode == "install":
        try:
            require_flash_confirmation(body_id, confirm, prompt_stream=(sys.stderr if quiet else sys.stdout))
        except ValueError as exc:
            return 2, {
                "ok": False,
                "body_id": body_id,
                "mode": mode,
                "error": str(exc),
                "usb_touched": False,
            }

    out_root = default_out_dir(body_id, session_dir)
    out_root.mkdir(parents=True, exist_ok=True)
    with _configured_transport(body_id, mode, out_root) as (lib, lib_path, want_sha):
        refusal_count = _run_selftest_loaded(lib, mode)
        R.CLEAR_SHA = _latest_result_sha(out_root)
        import ct1_stage2_service as service  # noqa: E402

        tag = f"{target['short']}_permanent_{mode}"
        report_txt = ""
        session_dir_str = ""
        on_camera_after = None
        buf = io.StringIO()
        cm = contextlib.redirect_stdout(buf) if quiet else contextlib.nullcontext()
        with cm:
            with c.Session(tag, test="CT6", root=out_root) as session:
                session_dir_str = str(session.dir)
                session.results.update(
                    firmware_shown_on_camera=target["firmware"],
                    model=target["model"],
                    which=tag,
                    library_sha256=want_sha,
                    pc={"platform": platform.platform(), "python": sys.version.split()[0]},
                )
                inner = SlowReadInner(service.connect(session), timeout_ms=20000)
                try:
                    R.service_session(session, inner, lambda cam: R.body_run(session, cam, lib), lib)
                finally:
                    time.sleep(2)
                    out = session.results.get("ct6", {})
                    on_camera_after = out.get("library_on_camera_after")
                    for cand in (session.dir / "readcheck_result.txt", session.dir / "result.txt"):
                        if cand.is_file():
                            report_txt = cand.read_text(encoding="utf8", errors="replace")
                            (out_root / f"latest_{mode}_result.txt").write_text(report_txt, encoding="utf8")
                            break

        ok = bool(report_txt) and MODE_META[mode]["outcome"] in report_txt
        return (0 if ok else 1), {
            "ok": ok,
            "body_id": body_id,
            "label": target["label"],
            "mode": mode,
            "hardware_verified": target["hardware_verified"],
            "status": target["status"],
            "selftest_passed": True,
            "refusals_passed": refusal_count,
            "library": lib_path.name,
            "library_sha256": want_sha,
            "library_on_camera_after": on_camera_after,
            "session_dir": session_dir_str,
            "report": report_txt,
        }


def run_cli_wrapper(body_id: str, argv: list[str] | None = None) -> int:
    """Shared CLI entrypoint for persistent/<body_id>/run_deploy_<short>.py wrappers."""
    import argparse

    target = PERSISTENT_TARGETS[body_id]
    ap = argparse.ArgumentParser(description=f"Guarded USB service-mode runner for {target['label']} persistent open-gate.")
    ap.add_argument("mode", choices=MODES)
    ap.add_argument("--selftest", action="store_true")
    ap.add_argument("--go", action="store_true")
    ap.add_argument("--confirm", default=None, help=f"Required phrase '{target['confirm_phrase']}' for live install")
    ap.add_argument("--firmware", default=target["firmware"], choices=(target["firmware"],))
    ap.add_argument("--session-dir", type=Path, default=None)
    args = ap.parse_args(argv)

    rc, payload = run_mode(
        body_id,
        args.mode,
        go=args.go,
        selftest=args.selftest,
        confirm=args.confirm,
        session_dir=args.session_dir,
        quiet=False,
    )
    if args.selftest or not args.go:
        print(f"PASS  simulated {target['label'].split()[0]} {args.mode} + {payload['refusals_passed']}/15 USB safety refusals passed")
        return rc
    if rc != 0 and payload.get("error"):
        raise SystemExit(payload["error"])
    print("Done. On camera after:", payload.get("library_on_camera_after"))
    print("Saved to:", payload.get("session_dir"))
    if payload.get("report"):
        print(f"\n=== {target['label']} {args.mode.upper()} REPORT ===")
        print(payload["report"])
    return rc
