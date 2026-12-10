#!/usr/bin/env python3
"""Emit kits/fx30_601/manifest.json for the compiled ILME-FX30 (FW 6.01) pack."""
from __future__ import annotations

import hashlib
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
STUDIO_ROOT = HERE.parents[1]
KIT_DIR = STUDIO_ROOT / "kits/fx30_601"


def entry(name: str, level: int, summary: str) -> dict:
    p = KIT_DIR / name
    data = p.read_bytes()
    return {
        "file": name,
        "sha256": hashlib.sha256(data).hexdigest(),
        "size": len(data),
        "level": level,
        "summary": summary,
    }


def main(toolchain: str) -> None:
    di_path = KIT_DIR / "DeviceInfo.xml"
    di_bytes = di_path.read_bytes()
    facts = json.loads((HERE / "fx30_expected.json").read_text(encoding="utf8"))

    step_defs = [
        ("L5", 5, "Apply 5952x3968 -> 3840x2560 3:2 sensor readout across 0x820/0x880/0x890/0x8c0/0x8d0 NTSC/PAL (ogsq_fx30_601)"),
        ("L6", 6, "Put back stock 16:9 sensor readout across 0x820/0x880/0x890/0x8c0/0x8d0 NTSC/PAL (ogsq_fx30_601)"),
        ("L16", 16, "Apply coprocessor output size class 3 3840x2560 (outsz2560_fx30_601)"),
        ("L17", 17, "Put back coprocessor output size class 3 3840x2160 (outsz2560_fx30_601)"),
        ("L19", 19, "Apply 3840x2560 Long-GOP encoder tables (23.98p/25p/29.97p/50p UseCore=2) without MP4/NRT hooks (ogfile2560_nometa_fx30_601)"),
        ("L20", 20, "Put back stock 3840x2160 Long-GOP encoder tables (ogfile2560_nometa_fx30_601)"),
        ("V19", 19, "Apply 3840x2560 Long-GOP encoder tables + branchless guarded NRT XML & MP4/level/playback hooks (mp4_3x2_fx30_601)"),
        ("V20", 20, "Put back stock 3840x2160 Long-GOP encoder tables + NRT XML & MP4/level/playback hooks (mp4_3x2_fx30_601)"),
        ("S16", 16, "Apply 3:2 rear LCD ratio, focus frames & FX30 De-Squeeze Display (lcdfill_fx30_601)"),
        ("S17", 17, "Put back 16:9 rear LCD ratio, focus frames & FX30 De-Squeeze Display (lcdfill_fx30_601)"),
        ("H16", 16, "Apply clean 3:2 pillarboxed HDMI framing & De-Squeeze (hdmi32_fx30_601)"),
        ("H17", 17, "Put back stock 16:9 HDMI framing & De-Squeeze (hdmi32_fx30_601)"),
        ("P29", 29, "Apply FX30 6.01 in-camera 3:2 playback decoder patch (avdec32_fx30_601: 14 code words / 7 pages + 0xbf6570)"),
        ("P30", 30, "Put back FX30 6.01 stock 16:9 playback decoder patch (avdec32_fx30_601)"),
        ("I19", 19, "Apply XAVC S-I All-Intra 3840x2560 23.98p/25p/29.97p delta (og_xavcsi_fx30_601: 38 sites / 23 guards)"),
        ("I20", 20, "Put back XAVC S-I All-Intra 3840x2560 delta (og_xavcsi_fx30_601)"),
        ("M19", 19, "Apply V60 card-speed unlock v60_cardspeed_fx30_601 (600/1350 -> 400 Mbps)"),
        ("M20", 20, "Put back V60 card-speed unlock v60_cardspeed_fx30_601"),
        ("N16", 16, "Apply Spatial + Temporal NR Off nr_off_fx30_601 (CamNrv +0xad, CAMNRS +0x179)"),
        ("N17", 17, "Put back Spatial + Temporal NR Off nr_off_fx30_601"),
        ("G16", 16, "Apply standalone 1080p 59.94p/50p 6K-oversampling patch (fhd60_oversample_fx30_601: 0x0B20 -> 0x0820)"),
        ("G17", 17, "Put back stock 1080p 59.94p/50p drive mode (fhd60_oversample_fx30_601)"),
        ("U16", 16, "Apply ddxbase step 1: 133-word Thumb-2 dual cave (BASE redirect + sub-quad X shifter) at 0xb79dc0 (ddxbase_fx30_601_cave)"),
        ("U17", 17, "Put back ddxbase step 2: zero 133-word cave at 0xb79dc0 (ddxbase_fx30_601_cave)"),
        ("W16", 16, "Apply ddxbase step 2: 2 atomic commit words at 0x723c8c + 0x825bb4 (ddxbase_fx30_601_commit)"),
        ("W17", 17, "Put back ddxbase step 1: revert 2 atomic commit words at 0x723c8c + 0x825bb4 (ddxbase_fx30_601_commit)"),
        ("Q19", 19, "Fused Safe Daily 4K 3:2 single-pass apply (L5 + L16 + S16 + V19)"),
        ("Q20", 20, "Fused Safe Daily 4K 3:2 single-pass put back (V20 + S17 + L17 + L6)"),
    ]
    steps = {code: entry(f"libJit_fx30_{code}.so", lvl, desc) for code, lvl, desc in step_defs}

    manifest = {
        "schema_version": 1,
        "body_id": "fx30_601",
        "camera": "ILME-FX30 (FX30)",
        "firmware": "6.01",
        "version_txt": "31182_15.2025122501",
        "toolchain": toolchain,
        "persistent_writes": False,
        "notes": [
            "Stock DmmCfg group 0x89 key 0x57f (24,676,096 B) already fits 6016x3976 RAW write buffers; no DMM growth step needed.",
            "50p Long-GOP (UseCore=2) is unlocked cleanly for XAVC HS 4:2:0 / XAVC S 4:2:2; XAVC HS 4:2:2 50p may exhibit stop/restart caveat on hardware.",
            "5.7K pack is intentionally omitted on fx30_601 until a 100% volatile coprocessor path exists (avoiding CamShadow NVRAM backup BKID 0x00030072).",
        ],
        "device_info": {
            "file": "DeviceInfo.xml",
            "sha256": hashlib.sha256(di_bytes).hexdigest(),
            "size": len(di_bytes),
        },
        "readonly": {
            "check": entry(
                "libJit_fx30_check.so",
                101,
                f"Coherent read-only preflight check (fx30read_v2: {len(facts['cp_sites'])} cp + {facts['lm_sites']} lm + {facts['av_sites']} av sites)",
            ),
            "dump": entry("libJit_fx30_dump.so", 102, "Coherent read-only diagnostic dump + coprocessor pages (fx30read_v2)"),
            "cineprobe": entry("libJit_fx30_cineprobe.so", 103, "Read-only appFw/cpapp inspection probe (fx30read cineprobe_v1)"),
        },
        "steps": steps,
        "packs": {
            "core_open_gate": {
                "label": "Core 3:2 Open Gate (Sensor + Output Size)",
                "required": True,
                "apply_steps": ["L5", "L16"],
                "putback_steps": ["L17", "L6"],
                "summary": "Enables 5952x3968 -> 3840x2560 sensor readout across 0x820/0x880/0x890/0x8c0/0x8d0 and sets CP size class 3 to 3840x2560 (stock DMM 0x57f fits cleanly)",
            },
            "mp4_3x2": {
                "label": "Native 3:2 MP4/NRT (Branched-Guarded) + Encoder Tables (incl. 50p)",
                "required": False,
                "apply_steps": ["V19"],
                "putback_steps": ["V20"],
                "fallback_apply_steps": ["L19"],
                "fallback_putback_steps": ["L20"],
                "summary": "Patches 61 Long-GOP descriptors (23.98p/25p/29.97p + 50p UseCore=2; HS 4:2:2 50p stop/restart caveat) + branchless guarded NRT XML & MP4 hooks",
            },
            "screen_3x2": {
                "label": "3:2 Rear LCD Framing & De-Squeeze Display",
                "required": False,
                "apply_steps": ["S16"],
                "putback_steps": ["S17"],
                "summary": "3:2 rear LCD fill framing, AF/tracking boxes, and De-Squeeze Display ratios",
            },
            "hdmi32": {
                "label": "Clean 3:2 Pillarboxed HDMI & De-Squeeze",
                "required": False,
                "default_enabled": False,
                "apply_steps": ["H16"],
                "putback_steps": ["H17"],
                "summary": "Fixes stretched 16:9 HDMI monitor framing with uncropped 3:2 pillarboxing and anamorphic de-squeeze",
            },
            "fx30_playback": {
                "label": "In-Camera 3:2 Playback Decoder Fix",
                "required": False,
                "default_enabled": False,
                "apply_steps": ["P29"],
                "putback_steps": ["P30"],
                "summary": "Patches av-cam.bin decode channel (14 code words across 7 pages + 0xbf6570) for native in-camera 3:2 playback",
            },
            "xavc_si": {
                "label": "XAVC S-I All-Intra 3840x2560 (23.98p/25p/29.97p)",
                "required": False,
                "default_enabled": False,
                "apply_steps": ["I19"],
                "putback_steps": ["I20"],
                "summary": "Orthogonal delta unlocking XAVC S-I All-Intra 3840x2560 at 23.98p/25p/29.97p (stock DMM 0x57f fits 5952x3968)",
            },
            "v60_cardspeed": {
                "label": "V60 SD Card Unlock (All-Intra)",
                "required": False,
                "default_enabled": False,
                "apply_steps": ["M19"],
                "putback_steps": ["M20"],
                "summary": "Lowers V90 card-speed threshold (600/1350 -> 400 Mbps) in libmpr.so for XAVC S-I on V60 UHS-II cards",
            },
            "nr_off": {
                "label": "Spatial + Temporal NR Off",
                "required": False,
                "default_enabled": False,
                "apply_steps": ["N16"],
                "putback_steps": ["N17"],
                "summary": "Disables CAMNRS spatial NR and CamNrv temporal NR in coprocessor RAM",
            },
            "ddxbase": {
                "label": "Open-Gate Dead/Hot-Pixel Fix (ddxbase)",
                "required": False,
                "default_enabled": False,
                "credit": "Maximapple (GPL-3.0-or-later)",
                "hw_verified": True,
                "conflicts_with": ["fhd60_oversample"],
                "apply_steps": ["U16", "W16"],
                "putback_steps": ["W17", "U17"],
                "summary": "Atomic 2-step BASE (0x8000) redirect + sub-quad X shifter (HW A/B + 61-min endurance verified on NTSC FX30 6.01 in fx30#46; credit Maximapple)",
            },
            "fhd60_oversample": {
                "label": "1080p 59.94p/50p 6K-Oversampling (Standalone)",
                "required": False,
                "default_enabled": False,
                "standalone": True,
                "credit": "gudelgado1 (GPL-3.0-or-later)",
                "conflicts_with": [
                    "core_open_gate",
                    "mp4_3x2",
                    "screen_3x2",
                    "hdmi32",
                    "fx30_playback",
                    "xavc_si",
                    "v60_cardspeed",
                    "nr_off",
                    "ddxbase",
                ],
                "apply_steps": ["G16"],
                "putback_steps": ["G17"],
                "summary": "Standalone 4-instruction 0x0B20 -> 0x0820 mode switch in RecGetMode/LiveGetMode (stock sensor guards refuse Open Gate; credit gudelgado1)",
            },
        },
        "fused_presets": {
            "safe_daily": {
                "packs": ["core_open_gate", "mp4_3x2", "screen_3x2"],
                "apply_step": "Q19",
                "putback_step": "Q20",
            },
        },
    }
    (KIT_DIR / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf8")
    print(f"Wrote {KIT_DIR / 'manifest.json'} ({len(steps)} steps, {len(manifest['packs'])} packs)")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "ziglang 0.13.0 (clang 18.1.6)")
