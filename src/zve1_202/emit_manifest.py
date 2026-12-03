#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Emit kits/zve1_202/manifest.json with exact SHA-256 hashes, levels, and packs."""
import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
KIT = HERE.parents[1] / "kits/zve1_202"


def file_meta(filename: str) -> tuple[str, int]:
    data = (KIT / filename).read_bytes()
    return hashlib.sha256(data).hexdigest(), len(data)


def main() -> None:
    step_specs = [
        ("L13", 13, "Apply DMM raw write buffer size dmmwb_zv_v1 (10.3MB -> 26.2MB, 1 word)"),
        ("L14", 14, "Put back DMM raw write buffer size dmmwb_zv_v1"),
        ("L5", 5, "Apply sensor-side open-gate ogsq_zv_v3 (0x8c0 + 0x820, NTSC/PAL MULTI_REC, 40 cells + 2 stored records)"),
        ("L6", 6, "Put back sensor-side open-gate ogsq_zv_v3"),
        ("L16", 16, "Apply coprocessor output size outsz2560_zv_v1 (3840x2160 -> 3840x2560)"),
        ("L17", 17, "Put back coprocessor output size outsz2560_zv_v1"),
        ("L19", 19, "Apply 23.98p/25p/29.97p data-only encoder tables ogfile2560_hs_s_zv_nometa (149 av-cam + 4 libmpr)"),
        ("L20", 20, "Put back 23.98p/25p/29.97p data-only encoder tables ogfile2560_hs_s_zv_nometa"),
        ("V19", 19, "Apply 23.98p/25p/29.97p encoder + native 3:2 MP4 container/NRT/playback ogfile2560_hs_s_zv_v3 (149 av-cam + 12 libmpr)"),
        ("V20", 20, "Put back 23.98p/25p/29.97p encoder + native 3:2 MP4 container/NRT/playback ogfile2560_hs_s_zv_v3"),
        ("S16", 16, "Apply rear LCD 3:2 fill & AF/tracking frame tables lcdfill_zv_v2 (5 words)"),
        ("S17", 17, "Put back rear LCD 3:2 fill & AF/tracking frame tables lcdfill_zv_v2"),
        ("C19", 19, "Apply C2 preview aspect cycling routine lcdcycle_zv_v1 (appFw.so)"),
        ("C20", 20, "Put back C2 preview aspect cycling routine lcdcycle_zv_v1"),
        ("H16", 16, "Apply 3:2 pillarboxed HDMI & anamorphic de-squeeze hdmi32_zv_202 (16 cpapp words)"),
        ("H17", 17, "Put back 3:2 pillarboxed HDMI & anamorphic de-squeeze hdmi32_zv_202"),
        ("B19", 19, "Apply 200M/300M high-bitrate Long-GOP overlay og_highbitrate_zv_202 (108 av-cam sites)"),
        ("B20", 20, "Put back 200M/300M high-bitrate Long-GOP overlay og_highbitrate_zv_202"),
        ("I19", 19, "Apply orthogonal XAVC S-I 3840x2560 (23.98p/25p/29.97p) delta og_xavcsi_addon_zv_202 (36 av-cam + 2 libmpr, incl. +0x56 & +0xa7 Level 51->60)"),
        ("I20", 20, "Put back orthogonal XAVC S-I 3840x2560 (23.98p/25p/29.97p) delta og_xavcsi_addon_zv_202"),
        ("Q19", 19, "Fused Safe Daily single-pass apply (L13 + L5/L6 + L16/S16 + V19 + C19)"),
        ("Q20", 20, "Fused Safe Daily single-pass put back (C20 + V20 + S17/L17 + L6 + L14)"),
        ("F19", 19, "Fused Cinema Full single-pass apply (L13 + L5/L6 + L16/S16/H16 + V19/B19/I19 + C19)"),
        ("F20", 20, "Fused Cinema Full single-pass put back (C20 + I20/B20/V20 + H17/S17/L17 + L6 + L14)"),
        ("R16", 16, "Apply HFR 50p/60p/120p 16:9 auto-fallback coprocessor hooks hfr_fallback_zv_202 (WORDS_ORDERED)"),
        ("R17", 17, "Put back HFR 50p/60p/120p 16:9 auto-fallback coprocessor hooks hfr_fallback_zv_202"),
        ("R19", 19, "Apply HFR 50p/60p/120p 16:9 auto-fallback encoder + libmpr hooks hfr_fallback_zv_202 (MP_LM_ORDERED)"),
        ("R20", 20, "Put back HFR 50p/60p/120p 16:9 auto-fallback encoder + libmpr hooks hfr_fallback_zv_202"),
        ("T19", 19, "Apply 200M/300M high-bitrate 29.97p Long-GOP overlay og_highbitrate_30p_zv_202 (52 av-cam sites)"),
        ("T20", 20, "Put back 200M/300M high-bitrate 29.97p Long-GOP overlay og_highbitrate_30p_zv_202"),
        ("K5", 5, "Apply 1920x1280 50p/59.94p 3:2 sensor tables + 0x0ae0 record og_fhd60_3x2_zv_202 (MULTI_REC)"),
        ("K6", 6, "Put back 1920x1280 50p/59.94p 3:2 sensor tables + 0x0ae0 record og_fhd60_3x2_zv_202"),
        ("K16", 16, "Apply 1920x1280 50p/59.94p 3:2 coprocessor size/aspect/LCD hooks og_fhd60_3x2_zv_202 (WORDS_ORDERED)"),
        ("K17", 17, "Put back 1920x1280 50p/59.94p 3:2 coprocessor size/aspect/LCD hooks og_fhd60_3x2_zv_202"),
        ("K29", 29, "Apply 1920x1280 50p/59.94p 3:2 av-cam A0-unit & A3-clip og_fhd60_3x2_zv_202"),
        ("K30", 30, "Put back 1920x1280 50p/59.94p 3:2 av-cam A0-unit & A3-clip og_fhd60_3x2_zv_202"),
        ("K19", 19, "Apply 1920x1280 50p/59.94p 3:2 encoder tables + libmpr hooks og_fhd60_3x2_zv_202 (MP_LM_ORDERED)"),
        ("K20", 20, "Put back 1920x1280 50p/59.94p 3:2 encoder tables + libmpr hooks og_fhd60_3x2_zv_202"),
        ("M19", 19, "Apply V60 card-speed unlock v60_cardspeed_zv_202 (600/1350 -> 400 Mbps)"),
        ("M20", 20, "Put back V60 card-speed unlock v60_cardspeed_zv_202 (600/1350 -> 400 Mbps)"),
        ("Y19", 19, "Apply PAL 25p HEVC 10-bit pal25_hevc_zv_202 (XAVC S 4K 25p -> HEVC 10-bit)"),
        ("Y20", 20, "Put back PAL 25p HEVC 10-bit pal25_hevc_zv_202"),
        ("J19", 19, "Apply PAL 25p HEVC 4:2:2 10-bit pal25_hevc_422_zv_202 (VPC 2 -> 7 via COW mprotect)"),
        ("J20", 20, "Put back PAL 25p HEVC 4:2:2 10-bit pal25_hevc_422_zv_202 (VPC 2 -> 7 via COW mprotect)"),
        ("N16", 16, "Apply Spatial + Temporal NR Off (nr_off_zv_202)"),
        ("N17", 17, "Put back Spatial + Temporal NR Off (nr_off_zv_202)"),
        ("D16", 16, "Apply De-Squeeze AF + HDMI AF/Tracking overlays (desqueeze_af_zv_202)"),
        ("D17", 17, "Put back De-Squeeze AF + HDMI AF/Tracking overlays (desqueeze_af_zv_202)"),
        ("X16", 16, "Apply 1.7x/1.8x anamorphic de-squeeze (anamorphic_17_18x_zv_202)"),
        ("X17", 17, "Put back 1.7x/1.8x anamorphic de-squeeze (anamorphic_17_18x_zv_202)"),
        ("P16", 16, "Apply HDMI Cinema OSD 3:2 + VDF HDMI Info Display (hdmi32_pro_zv_202)"),
        ("P17", 17, "Put back HDMI Cinema OSD 3:2 + VDF HDMI Info Display (hdmi32_pro_zv_202)"),
        ("G16", 16, "Apply ZV-E1 Continuous Hi+ 80 ms (~12.5 fps) raw burst boost (burst_zv_202)"),
        ("G17", 17, "Put back ZV-E1 Continuous Hi+ 80 ms (~12.5 fps) raw burst boost (burst_zv_202)"),
        ("Z19", 19, "Experimental volatile RAM ZV-E1 FTP PID enabler (cold boot >= 10s restores)"),
        ("Z20", 20, "Experimental volatile RAM Operation Customize Wildcard slot 17 Stage-1/Stage-2 loader (cold boot >= 10s restores)"),
        ("A19", 19, "Apply ZV-E1 synthetic Shutter Angle volatile-RAM engine (shutter_angle_zv_202, 180 deg active)"),
        ("A20", 20, "Put back ZV-E1 synthetic Shutter Angle volatile-RAM engine (shutter_angle_zv_202, 100% stock)"),
        ("E19", 19, "Apply ZV-E1 Cine EI / Quick / Base ISO 800/12800 + BK4 clamp (cineei_zv_202)"),
        ("E20", 20, "Put back ZV-E1 Cine EI / Quick / Base ISO 800/12800 + BK4 clamp (cineei_zv_202, 100% stock)"),
        ("U16", 16, "Apply ddxbase step 1: 44-word Thumb-2 BASE redirect cave at 0xc44500 (ddxbase_zv_202_cave)"),
        ("U17", 17, "Put back ddxbase step 2: zero 44-word cave at 0xc44500 (ddxbase_zv_202_cave)"),
        ("W16", 16, "Apply ddxbase step 2: single atomic commit word at 0x8c1bb8 (ddxbase_zv_202_commit)"),
        ("W17", 17, "Put back ddxbase step 1: revert single atomic commit word at 0x8c1bb8 (ddxbase_zv_202_commit)"),
    ]

    steps = {}
    for code, level, summary in step_specs:
        fn = f"libJit_zv_{code}.so"
        sha, size = file_meta(fn)
        assert size <= 65520, f"{fn} exceeds 65520B limit ({size})"
        steps[code] = {
            "file": fn,
            "sha256": sha,
            "size": size,
            "level": level,
            "summary": summary,
        }

    ro_specs = [
        ("check", 101, "Coherent read-only preflight check (zvread_v4: 31 cp + 12 lm + 101 av sites)"),
        ("dump", 102, "Coherent read-only diagnostic dump + coprocessor pages (zvread_v4)"),
        ("cineprobe", 103, "Read-only Cinema Line unlock probe (appFw .dynsym/xrefs/.bss + cpapp state)"),
        ("Zprobe", 104, "Read-only ZV-E1 Wildcard & FTP gate live probe (outputs /tmp/jiritsu/zv_wc_probe.txt)"),
        ("A18", 105, "Read-only ZV-E1 Shutter Angle preflight check (appFw.so stock/applied verification)"),
        ("E18", 106, "Read-only ZV-E1 Cine EI / Dual Base ISO preflight check (appFw.so stock/applied verification)"),
    ]
    readonly = {}
    for code, level, summary in ro_specs:
        fn = f"libJit_zv_{code}.so"
        sha, size = file_meta(fn)
        readonly[code] = {
            "file": fn,
            "sha256": sha,
            "size": size,
            "level": level,
            "summary": summary,
        }

    di_sha, di_size = file_meta("DeviceInfo.xml")
    manifest = {
        "schema_version": 1,
        "body_id": "zve1_202",
        "camera": "ZV-E1",
        "firmware": "2.02",
        "version_txt": "32000_08.2025101101",
        "toolchain": "ziglang 0.13.0 (clang 18.1.6)",
        "persistent_writes": False,
        "device_info": {
            "file": "DeviceInfo.xml",
            "sha256": di_sha,
            "size": di_size,
        },
        "readonly": readonly,
        "packs": {
            "core_open_gate": {
                "label": "Core 3:2 Open Gate (Sensor + DMM + Output Size)",
                "required": True,
                "apply_steps": ["L13", "L5", "L16"],
                "putback_steps": ["L17", "L6", "L14"],
                "summary": "Enables 3840x2560 sensor readout across 23.98p/24p/25p/29.97p (NTSC & PAL), raw write buffer resize, and output size class",
            },
            "mp4_3x2": {
                "label": "Native 3:2 MP4 Container & Playback",
                "required": False,
                "apply_steps": ["V19"],
                "putback_steps": ["V20"],
                "fallback_apply_steps": ["L19"],
                "fallback_putback_steps": ["L20"],
                "summary": "Patches 23.98p/25p/29.97p encoder tables + 20 libmpr.so sites for native 3:2 MP4/NRT/playback (falls back to L19/L20)",
            },
            "screen_3x2": {
                "label": "3:2 Rear LCD Fill & C2 Aspect Cycling",
                "required": False,
                "apply_steps": ["S16", "C19"],
                "putback_steps": ["C20", "S17"],
                "summary": "Full-height 3:2 rear LCD live view with focus frames and C2 aspect cycling",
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
                "label": "HFR 50p/60p/120p 16:9 Auto-Fallback",
                "required": False,
                "default_enabled": False,
                "apply_steps": ["R16", "R19"],
                "putback_steps": ["R20", "R17"],
                "conflicts_with": ["mp4_3x2", "screen_3x2", "hdmi32", "fhd60_3x2"],
                "summary": "Seamless 3:2 <=30p open gate with automatic 16:9 fallback at 50p/60p/120p",
            },
            "high_bitrate_30p": {
                "label": "High-Bitrate Long-GOP 29.97p (200M/300M)",
                "required": False,
                "default_enabled": False,
                "apply_steps": ["T19"],
                "putback_steps": ["T20"],
                "conflicts_with": ["fhd60_3x2"],
                "summary": "Upgrades 13 XAVC HS/S Long-GOP 29.97p profiles to 200M/300M",
            },
            "fhd60_3x2": {
                "label": "Experimental 1920x1280 50p/60p 3:2 Open Gate",
                "required": False,
                "default_enabled": False,
                "standalone": True,
                "apply_steps": ["K5", "K16", "K29", "K19"],
                "putback_steps": ["K20", "K30", "K17", "K6"],
                "summary": "Experimental standalone 1920x1280 50p/59.94p 3:2 binned open gate via 0x0ae0",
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
            "pal25_hevc": {
                "label": "PAL 25p HEVC 10-bit",
                "required": False,
                "default_enabled": False,
                "apply_steps": ["Y19"],
                "putback_steps": ["Y20"],
                "conflicts_with": ["fhd60_3x2"],
                "summary": "Patches XAVC S 4K 25p 100M slot in-RAM to HEVC 4:2:0 10-bit",
            },
            "pal25_hevc_422": {
                "label": "PAL 25p HEVC 4:2:2 10-bit",
                "required": False,
                "default_enabled": False,
                "apply_steps": ["J19"],
                "putback_steps": ["J20"],
                "conflicts_with": ["pal25_hevc", "fhd60_3x2"],
                "summary": "Patches XAVC S 4K 25p 4:2:2 10-bit VPC lookup in /usr/lib/appFw.so (VPC 2 -> 7) via volatile COW mprotect",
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
            "desqueeze_osd": {
                "label": "De-Squeeze AF & HDMI Tracking Overlays",
                "required": False,
                "default_enabled": False,
                "apply_steps": ["D16"],
                "putback_steps": ["D17"],
                "conflicts_with": ["fhd60_3x2"],
                "summary": "Corrects AF/tracking box geometry on de-squeezed LCD and HDMI outputs",
            },
            "anamorphic_17_18x": {
                "label": "1.7x / 1.8x Anamorphic De-Squeeze",
                "required": False,
                "default_enabled": False,
                "apply_steps": ["X16"],
                "putback_steps": ["X17"],
                "conflicts_with": ["fhd60_3x2"],
                "summary": "Maps anamorphic 1.3x/2.0x presets to adaptive 1.7x/1.8x de-squeeze across LCD and HDMI",
            },
            "hdmi32_pro": {
                "label": "HDMI Cinema OSD 3:2 + VDF Info",
                "required": False,
                "default_enabled": False,
                "apply_steps": ["P16"],
                "putback_steps": ["P17"],
                "conflicts_with": ["fhd60_3x2"],
                "summary": "Enables Cinema OSD 3:2 layout preservation when HDMI Info. Display is On",
            },
            "burst_zv": {
                "label": "ZV-E1 Continuous Hi+ 80 ms Burst (~12.5 fps)",
                "required": False,
                "default_enabled": False,
                "apply_steps": ["G16"],
                "putback_steps": ["G17"],
                "conflicts_with": ["fhd60_3x2"],
                "summary": "Reduces ZV-E1 Continuous Hi+ RAW burst interval from 100 ms to 80 ms (~12.5 fps, 14-bit ARW)",
            },
            "zv_ftp_ram": {
                "label": "Experimental ZV-E1 FTP PID RAM Unlock",
                "required": False,
                "default_enabled": False,
                "cold_boot_restore_only": True,
                "apply_steps": ["Z19"],
                "putback_steps": [],
                "conflicts_with": ["fhd60_3x2"],
                "summary": "Experimental COW .rodata/PT_LOAD[1] FTP PID RAM unlock (run Zprobe first; cold boot restores)",
            },
            "wildcard_menu": {
                "label": "Experimental Wildcard Op-Customize Menu Slot",
                "required": False,
                "default_enabled": False,
                "cold_boot_restore_only": True,
                "apply_steps": ["Z20"],
                "putback_steps": [],
                "conflicts_with": ["fhd60_3x2"],
                "summary": "Experimental Stage-1->Stage-2 unlinked RAM loader adding Operation Customize slot 17 (cold boot restores)",
            },
            "shutter_angle": {
                "label": "Synthetic Shutter Angle + HUD (C1 Toggle)",
                "required": False,
                "default_enabled": False,
                "apply_steps": ["A19"],
                "putback_steps": ["A20"],
                "conflicts_with": ["fhd60_3x2"],
                "summary": "19 cinema shutter angles (360..5.6 deg, C1 toggle) + live OSD angle readout in volatile RAM",
            },
            "cine_ei": {
                "label": "Cine EI / Cine EI Quick (Base ISO 800/12800)",
                "required": False,
                "default_enabled": False,
                "apply_steps": ["E19"],
                "putback_steps": ["E20"],
                "conflicts_with": ["fhd60_3x2"],
                "summary": "Enables Cine EI / Cine EI Quick + Base ISO 800/12800 in RAM with BK4 <= 1 persistence clamp",
            },
            "ddxbase": {
                "label": "Open-Gate Dead/Hot-Pixel Fix (ddxbase)",
                "required": False,
                "default_enabled": False,
                "credit": "Maximapple (GPL-3.0-or-later)",
                "hw_verified": True,
                "apply_steps": ["U16", "W16"],
                "putback_steps": ["W17", "U17"],
                "conflicts_with": ["fhd60_3x2"],
                "summary": "Atomic 2-step BASE (0x8000) defect-map redirect for open-gate modes (HW A/B proven on ZV-E1 2.02: 92->0 very bright hot pixels; credit Maximapple)",
            },
        },
        "fused_presets": {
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
        },
        "steps": steps,
    }
    (KIT / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf8", newline="\n")
    print(f"PASS kits/zve1_202/manifest.json: {len(steps)} steps, {len(readonly)} readonly, {len(manifest['packs'])} packs")


if __name__ == "__main__":
    main()
