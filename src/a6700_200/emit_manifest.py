#!/usr/bin/env python3
"""Emit kits/a6700_200/manifest.json pinning all ILCE-6700 (a6700_200) 2.00 artifacts and DeviceInfo.xml."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
STUDIO_ROOT = HERE.parents[1]
KIT_DIR = STUDIO_ROOT / "kits" / "a6700_200"


def meta(fn: str) -> tuple[str, int]:
    p = KIT_DIR / fn
    data = p.read_bytes()
    assert len(data) < 65520, f"{fn} exceeds <65520 B limit ({len(data)})"
    return hashlib.sha256(data).hexdigest(), len(data)


def main() -> None:
    dev_sha, dev_sz = meta("DeviceInfo.xml")

    readonly_specs = [
        ("check", "libJit_a6700_check.so", 101, "Coherent read-only preflight check (a6700read_v1: 54 ogsq + 4 dmm + 1 outsz + 5 screen + 390 mp sites)"),
        ("dump", "libJit_a6700_dump.so", 102, "Coherent read-only diagnostic dump + coprocessor pages (a6700read_v1)"),
        ("cineprobe", "libJit_a6700_cineprobe.so", 103, "Read-only appFw/cpapp inspection probe (a6700read cineprobe_v1)"),
    ]
    readonly = {}
    for key, fn, lvl, summary in readonly_specs:
        sha, sz = meta(fn)
        readonly[key] = {"file": fn, "sha256": sha, "size": sz, "level": lvl, "summary": summary}

    step_specs = [
        ("L13", 13, "Apply DMM RAW write buffer growth 6016x3356 -> 6016x3980 (dmmwb_a6700_200)"),
        ("L14", 14, "Put back DMM RAW write buffer 6016x3980 -> 6016x3356 (dmmwb_a6700_200)"),
        ("L5", 5, "Apply 5952x3968 3:2 sensor readout across 0x820/0x880/0x890/0x8c0/0x8d0 NTSC/PAL (ogsq_a6700_200)"),
        ("L6", 6, "Put back stock 16:9 sensor readout across 0x820/0x880/0x890/0x8c0/0x8d0 NTSC/PAL (ogsq_a6700_200)"),
        ("L16", 16, "Apply coprocessor output size class 3 3840x2560 (outsz2560_a6700_200)"),
        ("L17", 17, "Put back coprocessor output size class 3 3840x2160 (outsz2560_a6700_200)"),
        ("S16", 16, "Apply 3:2 rear LCD fill & AF/tracking frame tables (lcdfill_a6700_200)"),
        ("S17", 17, "Put back 16:9 rear LCD letterbox & AF/tracking frame tables (lcdfill_a6700_200)"),
        ("V19", 19, "Apply 3840x2560 encoder tables (incl PAL 50p UseCore=2 + S-I) & MP4/NRT/playback (ogfile2560_a6700_200)"),
        ("V20", 20, "Put back stock 3840x2160 encoder tables & MP4/NRT/playback (ogfile2560_a6700_200)"),
        ("M19", 19, "Apply V60 card-speed unlock v60_cardspeed_a6700_200 (600/1350 -> 400 Mbps)"),
        ("M20", 20, "Put back V60 card-speed unlock v60_cardspeed_a6700_200"),
        ("N16", 16, "Apply Spatial + Temporal NR Off (nr_off_a6700_200)"),
        ("N17", 17, "Put back Spatial + Temporal NR Off (nr_off_a6700_200)"),
        ("Q19", 19, "Fused Safe Daily single-pass apply (L13 + L5/L6 + L16 + S16 + V19)"),
        ("Q20", 20, "Fused Safe Daily single-pass put back (V20 + S17 + L17 + L6 + L14)"),
        ("L41", 41, "Standalone: apply 1080p 50p/60p 6K oversampling 0x0B20->0x0820 (credit: gudelgado1, GPL-3.0; refuses Open Gate)"),
        ("L42", 42, "Standalone: put back stock 1080p 50p/60p 0x0820->0x0B20 (fhd60_oversample_a6700_200)"),
    ]
    steps = {}
    for code, level, summary in step_specs:
        fn = f"libJit_a6700_{code}.so"
        sha, sz = meta(fn)
        steps[code] = {"file": fn, "sha256": sha, "size": sz, "level": level, "summary": summary}

    packs = {
        "core_open_gate": {
            "label": "Core 3:2 Open Gate (DMM + Sensor + Output Size)",
            "required": True,
            "apply_steps": ["L13", "L5", "L16"],
            "putback_steps": ["L17", "L6", "L14"],
            "summary": "Grows DMM WB (0x43e/0x57f), enables 5952x3968 readout across all 5 modes (NTSC/PAL), and sets CP size class 3 to 3840x2560",
        },
        "mp4_3x2": {
            "label": "3:2 Encoder Tables, PAL 50p UseCore=2 & Native MP4/NRT/Playback",
            "required": False,
            "apply_steps": ["V19"],
            "putback_steps": ["V20"],
            "summary": "Patches av-cam.bin (23.98p/25p/29.97p/50p UseCore=2 + S-I) and libmpr.so (COMB + 21 MP4/guarded-NRT/playback/level/CompareResolution sites)",
        },
        "screen_3x2": {
            "label": "3:2 Rear LCD Fill & Focus Frames",
            "required": False,
            "apply_steps": ["S16"],
            "putback_steps": ["S17"],
            "summary": "Sets VDF rear LCD fit mode to fill (0) and stretches AF/tracking frame live-view rectangles to 640x480",
        },
        "v60_cardspeed": {
            "label": "V60 SD Card Unlock",
            "required": False,
            "default_enabled": False,
            "apply_steps": ["M19"],
            "putback_steps": ["M20"],
            "summary": "Lowers V90 media transfer rate threshold (600/1350 -> 400 Mbps) in RateCheck::GetMediaTransferRateInh",
        },
        "nr_off": {
            "label": "Spatial + Temporal NR Off",
            "required": False,
            "default_enabled": False,
            "apply_steps": ["N16"],
            "putback_steps": ["N17"],
            "summary": "Disables CAMNRS spatial NR and CamNrv temporal NR in coprocessor RAM",
        },
        "fhd60_oversample": {
            "label": "1080p 50p/60p 6K Oversampling (Standalone, gudelgado1)",
            "required": False,
            "default_enabled": False,
            "standalone": True,
            "conflicts_with": ["core_open_gate", "mp4_3x2", "screen_3x2", "v60_cardspeed", "nr_off"],
            "credit": "gudelgado1 (GPL-3.0, fx30-open-gate-test PR #34)",
            "apply_steps": ["L41"],
            "putback_steps": ["L42"],
            "summary": "Standalone: redirects 1080p 59.94p/50p drive mode 0x0B20 (1984x1116 3x3 skip) -> 0x0820 (5952x3348 6K 1:1 readout) on stock sensor window; mutually exclusive with core_open_gate",
        },
    }

    fused_presets = {
        "safe_daily": {
            "packs": ["core_open_gate", "mp4_3x2", "screen_3x2"],
            "apply_step": "Q19",
            "putback_step": "Q20",
        },
    }

    man = {
        "schema_version": 1,
        "body_id": "a6700_200",
        "camera": "ILCE-6700 (A6700)",
        "firmware": "2.00",
        "version_txt": "32001_06.2025052401",
        "toolchain": "ziglang 0.13.0 (clang 18.1.6)",
        "persistent_writes": False,
        "device_info": {"file": "DeviceInfo.xml", "sha256": dev_sha, "size": dev_sz},
        "readonly": readonly,
        "steps": steps,
        "packs": packs,
        "fused_presets": fused_presets,
    }
    out_path = KIT_DIR / "manifest.json"
    with open(out_path, "w", encoding="utf8", newline="\n") as f:
        f.write(json.dumps(man, indent=2) + "\n")
    print(f"wrote {out_path}: {len(readonly)} readonly + {len(steps)} steps, {len(packs)} packs, {len(fused_presets)} fused_presets")


if __name__ == "__main__":
    main()
