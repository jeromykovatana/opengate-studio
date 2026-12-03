#!/usr/bin/env python3
"""Emit kits/fx3a_200/manifest.json pinning all 41 FX3A 2.00 .so artifacts and DeviceInfo.xml."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
STUDIO_ROOT = HERE.parents[1]
KIT_DIR = STUDIO_ROOT / "kits" / "fx3a_200"


def meta(fn: str) -> tuple[str, int]:
    p = KIT_DIR / fn
    data = p.read_bytes()
    assert len(data) <= 65520, f"{fn} exceeds 65520 B limit ({len(data)})"
    return hashlib.sha256(data).hexdigest(), len(data)


def main() -> None:
    dev_sha, dev_sz = meta("DeviceInfo.xml")

    readonly_specs = [
        ("check", "libJit_fx3a_check.so", 101, "Coherent read-only preflight check (fx3aread_v1: 73 cp + 12 lm + 101 av sites)"),
        ("dump", "libJit_fx3a_dump.so", 102, "Coherent read-only diagnostic dump + coprocessor pages (fx3aread_v1)"),
        ("cineprobe", "libJit_fx3a_cineprobe.so", 103, "Read-only Cinema Line unlock probe (appFw .dynsym/xrefs/.bss + cpapp state)"),
    ]
    readonly = {}
    for key, fn, lvl, summary in readonly_specs:
        sha, sz = meta(fn)
        readonly[key] = {"file": fn, "sha256": sha, "size": sz, "level": lvl, "summary": summary}

    step_specs = [
        ("L5", 5, "Apply dual-mode (0x8c0 + 0x820) 3840x2560 sensor readout NTSC/PAL (ogsq_fx3a_200)"),
        ("L6", 6, "Put back dual-mode (0x8c0 + 0x820) 3840x2560 sensor readout NTSC/PAL (ogsq_fx3a_200)"),
        ("L16", 16, "Apply coprocessor output size class 3 3840x2560 (outsz2560_fx3a_200)"),
        ("L17", 17, "Put back coprocessor output size class 3 3840x2160 (outsz2560_fx3a_200)"),
        ("S16", 16, "Apply 3:2 rear LCD (1024x768 XGA) ratio & de-squeeze display (lcd32dsq_fx3a_200)"),
        ("S17", 17, "Put back 16:9 rear LCD ratio & de-squeeze display (lcd32dsq_fx3a_200)"),
        ("H16", 16, "Apply clean 3:2 pillarboxed HDMI & uncropped anamorphic de-squeeze (hdmi32_fx3a_200)"),
        ("H17", 17, "Put back stock HDMI & de-squeeze geometry (hdmi32_fx3a_200)"),
        ("L19", 19, "Apply 23.98p/25p/29.97p Long-GOP encoder tables fallback (ogfile2560_hs_s_fx3a_nometa)"),
        ("L20", 20, "Put back 23.98p/25p/29.97p Long-GOP encoder tables fallback (ogfile2560_hs_s_fx3a_nometa)"),
        ("V19", 19, "Apply 23.98p/25p/29.97p Long-GOP + native 3:2 MP4/NRT/playback (ogfile2560_hs_s_fx3a_v3)"),
        ("V20", 20, "Put back 23.98p/25p/29.97p Long-GOP + native 3:2 MP4/NRT/playback (ogfile2560_hs_s_fx3a_v3)"),
        ("B19", 19, "Apply 200M/300M Long-GOP 23.98p/25p high-bitrate overlay (og_highbitrate_fx3a_200)"),
        ("B20", 20, "Put back 200M/300M Long-GOP 23.98p/25p high-bitrate overlay (og_highbitrate_fx3a_200)"),
        ("I19", 19, "Apply orthogonal XAVC S-I All-Intra 3840x2560 delta (og_xavcsi_addon_fx3a_200)"),
        ("I20", 20, "Put back orthogonal XAVC S-I All-Intra 3840x2560 delta (og_xavcsi_addon_fx3a_200)"),
        ("T19", 19, "Apply 29.97p 200M/300M high-bitrate Long-GOP overlay (og_highbitrate_30p_fx3a_200)"),
        ("T20", 20, "Put back 29.97p 200M/300M high-bitrate Long-GOP overlay (og_highbitrate_30p_fx3a_200)"),
        ("R16", 16, "Apply HFR 16:9 auto-fallback coprocessor trampolines (WORDS_ORDERED, hfr_fallback_fx3a_200)"),
        ("R17", 17, "Put back HFR 16:9 auto-fallback coprocessor trampolines (WORDS_ORDERED reverse)"),
        ("R19", 19, "Apply HFR 16:9 auto-fallback encoder tables + ordered libmpr trampolines (MP_LM_ORDERED)"),
        ("R20", 20, "Put back HFR 16:9 auto-fallback encoder tables + ordered libmpr trampolines (MP_LM_ORDERED reverse)"),
        ("K5", 5, "Apply 1920x1280 50p/59.94p sensor col 2 + 0x0ae0 MULTI_REC NTSC/PAL (og_fhd60_3x2_fx3a_200)"),
        ("K6", 6, "Put back 1920x1280 50p/59.94p sensor col 2 + 0x0ae0 MULTI_REC NTSC/PAL (og_fhd60_3x2_fx3a_200)"),
        ("K16", 16, "Apply 1920x1280 50p/59.94p coprocessor trampolines (WORDS_ORDERED)"),
        ("K17", 17, "Put back 1920x1280 50p/59.94p coprocessor trampolines (WORDS_ORDERED reverse)"),
        ("K29", 29, "Apply 1920x1280 50p/59.94p av-cam A0-unit code + A3-clip row 6 data"),
        ("K30", 30, "Put back 1920x1280 50p/59.94p av-cam A0-unit code + A3-clip row 6 data"),
        ("K19", 19, "Apply 1920x1280 50p/59.94p A1-desc/A2-profile + ordered libmpr trampolines (MP_LM_ORDERED)"),
        ("K20", 20, "Put back 1920x1280 50p/59.94p A1-desc/A2-profile + ordered libmpr trampolines (MP_LM_ORDERED reverse)"),
        ("M19", 19, "Apply V60 card-speed unlock v60_cardspeed_fx3a_200 (600/1350 -> 400 Mbps)"),
        ("M20", 20, "Put back V60 card-speed unlock v60_cardspeed_fx3a_200"),
        ("N16", 16, "Apply Spatial + Temporal NR Off (nr_off_fx3a_200)"),
        ("N17", 17, "Put back Spatial + Temporal NR Off (nr_off_fx3a_200)"),
        ("Q19", 19, "Fused Safe Daily single-pass apply (L5/L6 + L16/S16 + V19)"),
        ("Q20", 20, "Fused Safe Daily single-pass put back (V20 + S17/L17 + L6)"),
        ("F19", 19, "Fused Cinema Full single-pass apply (L5/L6 + L16/S16/H16 + V19/B19/I19)"),
        ("F20", 20, "Fused Cinema Full single-pass put back (I20/B20/V20 + H17/S17/L17 + L6)"),
    ]
    steps = {}
    for code, level, summary in step_specs:
        fn = f"libJit_fx3a_{code}.so"
        sha, sz = meta(fn)
        steps[code] = {"file": fn, "sha256": sha, "size": sz, "level": level, "summary": summary}

    packs = {
        "core_open_gate": {
            "label": "Core 3:2 Open Gate (Sensor + Output Size)",
            "required": True,
            "apply_steps": ["L5", "L16"],
            "putback_steps": ["L17", "L6"],
            "summary": "Enables 3840x2560 sensor readout across 23.98p/24p/25p/29.97p (NTSC & PAL) and coprocessor output size class",
        },
        "mp4_3x2": {
            "label": "Native 3:2 MP4 Container & Playback",
            "required": False,
            "apply_steps": ["V19"],
            "putback_steps": ["V20"],
            "fallback_apply_steps": ["L19"],
            "fallback_putback_steps": ["L20"],
            "summary": "Patches 23.98p/25p/29.97p encoder tables + 20 libmpr.so sites for native 3:2 MP4/NRT/playback",
        },
        "screen_3x2": {
            "label": "3:2 Rear LCD Ratio & De-Squeeze Display (1024x768 XGA)",
            "required": False,
            "apply_steps": ["S16"],
            "putback_steps": ["S17"],
            "summary": "3:2 rear LCD (1024x768 XGA) picture ratio, focus frames, and De-Squeeze Display ratios",
        },
        "hdmi32": {
            "label": "Clean 3:2 Pillarboxed HDMI & De-Squeeze",
            "required": False,
            "apply_steps": ["H16"],
            "putback_steps": ["H17"],
            "summary": "Clean 3:2 pillarboxed HDMI output and uncropped 3:2 anamorphic de-squeeze",
        },
        "high_bitrate": {
            "label": "High-Bitrate Long-GOP (200M/300M)",
            "required": False,
            "apply_steps": ["B19"],
            "putback_steps": ["B20"],
            "summary": "Upgrades 27 XAVC HS/S Long-GOP 23.98p/25p profiles to 200M/300M",
        },
        "xavc_si": {
            "label": "XAVC S-I All-Intra 3840x2560",
            "required": False,
            "apply_steps": ["I19"],
            "putback_steps": ["I20"],
            "summary": "Orthogonal delta unlocking XAVC S-I All-Intra 3840x2560 at 23.98p/25p/29.97p",
        },
        "hfr_fallback": {
            "label": "Seamless 50p/60p/120p 16:9 Auto-Fallback",
            "required": False,
            "default_enabled": False,
            "apply_steps": ["R16", "R19"],
            "putback_steps": ["R20", "R17"],
            "conflicts_with": ["mp4_3x2", "screen_3x2", "hdmi32", "fhd60_3x2"],
            "summary": "Gates 3:2 on <=30p drive modes and falls back to stock 16:9 for 50p/60p/120p",
        },
        "high_bitrate_30p": {
            "label": "High-Bitrate 29.97p Long-GOP (200M/300M)",
            "required": False,
            "default_enabled": False,
            "apply_steps": ["T19"],
            "putback_steps": ["T20"],
            "conflicts_with": ["fhd60_3x2"],
            "summary": "Upgrades 13 XAVC HS/S Long-GOP 29.97p profiles to 200M/300M",
        },
        "fhd60_3x2": {
            "label": "2K 50p/59.94p 3:2 Binned Open Gate (1920x1280)",
            "required": False,
            "default_enabled": False,
            "standalone": True,
            "apply_steps": ["K5", "K16", "K29", "K19"],
            "putback_steps": ["K20", "K30", "K17", "K6"],
            "summary": "Standalone full-frame 1920x1280 50p/59.94p 3:2 binned Open Gate via sensor col 2",
        },
        "v60_cardspeed": {
            "label": "V60 SD Card Unlock (All-Intra)",
            "required": False,
            "default_enabled": False,
            "apply_steps": ["M19"],
            "putback_steps": ["M20"],
            "conflicts_with": ["fhd60_3x2"],
            "summary": "Lowers V90 card-speed threshold (600/1350 -> 400 Mbps) for XAVC S-I on V60 UHS-II cards",
        },
        "nr_off": {
            "label": "Spatial + Temporal NR Off",
            "required": False,
            "default_enabled": False,
            "apply_steps": ["N16"],
            "putback_steps": ["N17"],
            "conflicts_with": ["fhd60_3x2"],
            "summary": "Disables internal spatial and temporal noise reduction for cleaner grain",
        },
    }

    fused_presets = {
        "safe_daily": {
            "packs": ["core_open_gate", "mp4_3x2", "screen_3x2"],
            "apply_step": "Q19",
            "putback_step": "Q20",
        },
        "cinema_full": {
            "packs": ["core_open_gate", "mp4_3x2", "screen_3x2", "hdmi32", "high_bitrate", "xavc_si"],
            "apply_step": "F19",
            "putback_step": "F20",
        },
    }

    man = {
        "schema_version": 1,
        "body_id": "fx3a_200",
        "camera": "ILME-FX3A (FX3A)",
        "firmware": "2.00",
        "version_txt": "39181_03.2025080201",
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
    print(f"wrote {out_path}: {len(readonly)} readonly + {len(steps)} steps, {len(packs)} packs, 2 fused_presets")


if __name__ == "__main__":
    main()
