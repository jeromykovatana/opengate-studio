#!/usr/bin/env python3
"""Emit kits/a7iv_602/manifest.json pinning all ILCE-7M4 (A7 IV) 6.02 artifacts and DeviceInfo.xml."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
STUDIO_ROOT = HERE.parents[1]
KIT_DIR = STUDIO_ROOT / "kits" / "a7iv_602"


def meta(fn: str) -> tuple[str, int]:
    p = KIT_DIR / fn
    data = p.read_bytes()
    assert len(data) < 65520, f"{fn} exceeds <65520 B limit ({len(data)})"
    return hashlib.sha256(data).hexdigest(), len(data)


def main() -> None:
    dev_sha, dev_sz = meta("DeviceInfo.xml")

    readonly_specs = [
        ("check", "libJit_a7iv_check.so", 101, "Coherent read-only preflight check (a7ivread_v1: 26 ogsq + 4 dmm + 1 outsz + 7 screen + 114 mp sites)"),
        ("dump", "libJit_a7iv_dump.so", 102, "Coherent read-only diagnostic dump + coprocessor pages (a7ivread_v1)"),
        ("cineprobe", "libJit_a7iv_cineprobe.so", 103, "Read-only appFw/cpapp inspection probe (a7ivread cineprobe_v1)"),
    ]
    readonly = {}
    for key, fn, lvl, summary in readonly_specs:
        sha, sz = meta(fn)
        readonly[key] = {"file": fn, "sha256": sha, "size": sz, "level": lvl, "summary": summary}

    step_specs = [
        ("L13", 13, "Apply DMM RAW write buffer growth 27,864,320 -> 33,003,520 B (grp 0x8a) + key 0x57f->0x8fe (grp 0x89) (dmmwb_a7iv_602)"),
        ("L14", 14, "Put back DMM RAW write buffer growth & key 0x57f (dmmwb_a7iv_602)"),
        ("L5", 5, "Apply 7040x4672 -> 3840x2560 3:2 sensor readout across 0x8c0/0x880 NTSC/PAL (ogsq_a7iv_602)"),
        ("L6", 6, "Put back stock 16:9 sensor readout across 0x8c0/0x880 NTSC/PAL (ogsq_a7iv_602)"),
        ("L16", 16, "Apply coprocessor output size class 3 3840x2560 (outsz2560_a7iv_602)"),
        ("L17", 17, "Put back coprocessor output size class 3 3840x2160 (outsz2560_a7iv_602)"),
        ("L19", 19, "Apply 3840x2560 base encoder COMB & av-cam.bin tables without MP4/NRT hooks (ogfile2560_nometa_a7iv_602)"),
        ("L20", 20, "Put back stock 3840x2160 base encoder COMB & av-cam.bin tables (ogfile2560_nometa_a7iv_602)"),
        ("V19", 19, "Apply 3840x2560 encoder tables + native 3:2 MP4/NrtMetaWrapper/playback (mp4_3x2_a7iv_602)"),
        ("V20", 20, "Put back stock 3840x2160 encoder tables + MP4/NrtMetaWrapper/playback (mp4_3x2_a7iv_602)"),
        ("S16", 16, "Apply 3:2 rear LCD fill & AF/tracking frame tables (lcdfill_a7iv_602)"),
        ("S17", 17, "Put back 16:9 rear LCD letterbox & AF/tracking frame tables (lcdfill_a7iv_602)"),
        ("N16", 16, "Apply Spatial + Temporal NR Off (nr_off_a7iv_602)"),
        ("N17", 17, "Put back Spatial + Temporal NR Off (nr_off_a7iv_602)"),
        ("U16", 16, "Apply ddxbase step 1: 39-word Thumb-2 BASE redirect cave at 0xb10f40 (ddxbase_a7iv_602_cave)"),
        ("U17", 17, "Put back ddxbase step 2: zero 39-word cave at 0xb10f40 (ddxbase_a7iv_602_cave)"),
        ("W16", 16, "Apply ddxbase step 2: single atomic commit word at 0x7d9ea4 (ddxbase_a7iv_602_commit)"),
        ("W17", 17, "Put back ddxbase step 1: revert single atomic commit word at 0x7d9ea4 (ddxbase_a7iv_602_commit)"),
        ("K5", 5, "Apply 5.7K (5760x3840 1:1) sensor readout across 0x8c0/0x880 NTSC/PAL (og57n_a7iv_602)"),
        ("K6", 6, "Put back stock 16:9 sensor readout from 5.7K (og57n_a7iv_602)"),
        ("K16", 16, "Apply 5.7K coprocessor split-rule + output buffer 0x43f + size class 3 (og57cp_a7iv_602)"),
        ("K17", 17, "Put back 5.7K coprocessor split-rule + size class 3 (og57cp_a7iv_602)"),
        ("K19", 19, "Apply 5.7K XAVC S/HS 300M M=1 encoder tables & stsd/PROF/elst (ogfile57r300m1_a7iv_602)"),
        ("K20", 20, "Put back stock 4K encoder tables & stsd/PROF/elst (ogfile57r300m1_a7iv_602)"),
        ("Q19", 19, "Fused Safe Daily 4K 3:2 single-pass apply (L13 + L5 + L16 + S16 + V19)"),
        ("Q20", 20, "Fused Safe Daily 4K 3:2 single-pass put back (V20 + S17 + L17 + L6 + L14)"),
    ]
    steps = {}
    for code, level, summary in step_specs:
        fn = f"libJit_a7iv_{code}.so"
        sha, sz = meta(fn)
        steps[code] = {"file": fn, "sha256": sha, "size": sz, "level": level, "summary": summary}

    packs = {
        "core_open_gate": {
            "label": "Core 3:2 Open Gate (DMM + Sensor + Output Size)",
            "required": True,
            "apply_steps": ["L13", "L5", "L16"],
            "putback_steps": ["L17", "L6", "L14"],
            "summary": "Grows DMM WB (0x57f 27.86M->33.00M + grp 0x89 key rebind), enables 7040x4672->3840x2560 readout across 0x8c0/0x880 (NTSC/PAL), and sets CP size class 3 to 3840x2560",
        },
        "mp4_3x2": {
            "label": "Native 3:2 MP4/NRT/Playback + 3840x2560 Encoder Tables",
            "required": False,
            "apply_steps": ["V19"],
            "putback_steps": ["V20"],
            "fallback_apply_steps": ["L19"],
            "fallback_putback_steps": ["L20"],
            "summary": "Patches av-cam.bin (23.98p/25p/29.97p, 29 descriptors) and libmpr.so (COMB + 21 MP4/guarded-NrtMetaWrapper/playback/level/CompareResolution sites); falls back to L19/L20 (16:9 container tags) when disabled",
        },
        "screen_3x2": {
            "label": "3:2 Rear LCD Fill & Focus Frames",
            "required": False,
            "apply_steps": ["S16"],
            "putback_steps": ["S17"],
            "summary": "Sets VDF rear LCD fit mode to fill (0) and stretches AF, remote-AF, and tracking live-view rectangles to 640x480",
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
            "hw_verified": False,
            "conflicts_with": ["og_57k"],
            "apply_steps": ["U16", "W16"],
            "putback_steps": ["W17", "U17"],
            "summary": "Atomic 2-step BASE (0x8000) defect-map redirect for 4K open-gate modes (offline byte + AArch64 Unicorn verified, matches a7iv#20; credit Maximapple)",
        },
        "og_57k": {
            "label": "5.7K (5760x3840) 3:2 Native Open Gate (Experimental)",
            "required": False,
            "default_enabled": False,
            "standalone": True,
            "conflicts_with": ["core_open_gate", "mp4_3x2"],
            "apply_steps": ["L13", "K5", "K16", "K19"],
            "putback_steps": ["K20", "K17", "K6", "L14"],
            "summary": "Standalone 5760x3840 1:1 sensor readout + split-rule/0x43f buffer + XAVC S/HS 300M M=1 (mutually exclusive with 4K core_open_gate & mp4_3x2)",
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
        "body_id": "a7iv_602",
        "camera": "ILCE-7M4 (A7 IV)",
        "firmware": "6.02",
        "version_txt": "30181_18.2026041801",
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
