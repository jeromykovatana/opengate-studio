# OpenGate Studio — Public Evidence & Support Matrix

> Generated automatically from [`docs/support_matrix.json`](support_matrix.json) by [`scripts/generate_support_matrix.py`](../scripts/generate_support_matrix.py). Current maturity: **`v0.3.1-alpha (1-Click Express Release)`**.

## Evidence Legend

| Token | Meaning |
|---|---|
| ✅ Yes | Verified with published artifact or offline check |
| 🟡 Partial | Partial/upstream hardware report or architectural evidence; full Studio conformance bundle pending |
| ⬜ Pending | Not yet verified with untouched camera originals |
| ⛔ Blocked | Blocked by hardware readout timing or policy |
| — | Not applicable in OpenGate Studio |

## Recommended vs. Experimental Profiles

| Profile | Tier | Packs | Frame Rates | Guidance |
|---|---|---|---|---|
| **Safe Daily 3:2 (Recommended)** | `recommended` | `core_open_gate`, `mp4_3x2`, `screen_3x2` | `23.98p / 25p (PAL) / 29.97p` | Smallest volatile RAM footprint; 23.98p open-gate core is hardware-reported across ZV-E1 (PR #8), a7S III (#3/#7), and FX3 (#5/#10). |
| **HFR Auto-Fallback Dual-Aspect (Track 1)** | `experimental` | `core_open_gate`, `hfr_fallback` | `3:2 <=30p + automatic 16:9 at 50p/60p/120p` | Replaces mp4_3x2/screen_3x2/hdmi32 so 50p/60p/120p switches fall back cleanly to 16:9 instead of crashing; Unicorn AArch64 verified, awaiting hardware capture proof. |
| **Experimental Extension & Codec Packs** | `experimental` | `hdmi32`, `hdmi32_pro`, `desqueeze_osd`, `anamorphic_17_18x`, `nr_off`, `high_bitrate`, `high_bitrate_30p`, `xavc_si`, `v60_cardspeed`, `pal25_hevc`, `burst_zv`, `shutter_angle`, `cine_ei`, `fhd60_3x2`, `fx3_playback`, `zv_ftp_ram`, `wildcard_menu` | `23.98p / 25p / 29.97p (plus experimental 50p/60p 1920x1280 for fhd60_3x2)` | Offline byte-verified, ELF reloc-guarded, and Unicorn AArch64 emulator-verified; treat as experimental until untouched original clips and sustained soak reports are published. NEVER hot-swap SD/CFexpress cards while RAM patches are active (a7cii #9). |

## Granular Body × Firmware × FPS × Codec × Pack Matrix

| Body | FW | FPS | Codec | Pack | Tier | Bytes | Emu | HW Rec | MP4/XML | Gyroflow | Catalyst | NLE | Playback | Soak | Field Ready | Notes |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| `zve1_202` | `2.02` | `23.98p` | XAVC HS / S 4K | `core_open_gate + screen_3x2` | `recommended` | ✅ | ✅ | ✅ | ✅ | ✅ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | 23.98p (C6433-C6436) + fresh v0.2.0-alpha untouched C6438 (V19 511e8afe) + SteadyShot Active/Dynamic Active hardware-confirmed; live USB preflight/apply/dump/putback/check verified, 0xe40e readout 12.336 ms, Gyroflow v1.7.1 verified (docs/conformance/zve1_202). |
| `zve1_202` | `2.02` | `23.98p` | XAVC HS / S 4K | `mp4_3x2` | `recommended` | ✅ | ✅ | ✅ | ✅ | ✅ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | Untouched 3840x2560 camera original C6438.MP4 + C6438M01.XML recorded under V19 (511e8afe, NrtMetaWrapper::Init 0x238108): native VPRF 3:2, complete non-truncated embedded (2172 B) & sidecar (2173 B) NRT XML without repair-nrt-xml, 528 KLV rtmd samples (0.0 ms drift, 0xe40e readout 12.336 ms), Gyroflow v1.7.1 verified (docs/conformance/zve1_202). |
| `zve1_202` | `2.02` | `25p / 29.97p` | XAVC HS / S 4K | `core_open_gate + mp4_3x2` | `experimental` | ✅ | ✅ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | Dual NTSC/PAL MULTI_REC and rate-code-2 tables Unicorn-verified; awaiting hardware test. |
| `zve1_202` | `2.02` | `23.98p / 25p / 29.97p` | XAVC HS / S 4K | `hdmi32` | `experimental` | ✅ | ✅ | ⬜ | ⬜ | — | — | — | — | ⬜ | ⬜ | 16 cpapp-b.bin words verified offline; awaiting external monitor hardware check. |
| `zve1_202` | `2.02` | `23.98p / 25p` | XAVC HS / S 4K | `high_bitrate` | `experimental` | ✅ | ✅ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | 200M/300M Long-GOP profile overlay Unicorn-verified; awaiting sustained card/thermal soak. |
| `zve1_202` | `2.02` | `23.98p / 25p / 29.97p` | XAVC S-I 4K | `xavc_si` | `experimental` | ✅ | ✅ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | Orthogonal XAVC S-I delta + dual-core row split Unicorn-verified; awaiting hardware test. |
| `a7s3_501` | `5.01` | `23.98p` | XAVC HS / S 4K | `core_open_gate + screen_3x2` | `recommended` | ✅ | ✅ | ✅ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | 23.98p + 4:3 LCD ratio/C3 cycle hardware-confirmed; untouched conformance bundle pending. |
| `a7s3_501` | `5.01` | `23.98p` | XAVC HS / S 4K | `mp4_3x2` | `recommended` | ✅ | ✅ | 🟡 | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | rtmd track independence verified in Ghidra; synthetic clip checks pass; end-to-end Gyroflow/Catalyst/NLE proof on untouched originals pending. |
| `a7s3_501` | `5.01` | `25p / 29.97p` | XAVC HS / S 4K | `core_open_gate + mp4_3x2` | `experimental` | ✅ | ✅ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | Dual NTSC/PAL MULTI_REC and rate-code-2 tables Unicorn-verified; awaiting hardware test. |
| `a7s3_501` | `5.01` | `23.98p / 25p / 29.97p` | XAVC HS / S 4K | `hdmi32` | `experimental` | ✅ | ✅ | ⬜ | ⬜ | — | — | — | — | ⬜ | ⬜ | 28 cpapp-b.bin words verified offline; awaiting external monitor hardware check. |
| `a7s3_501` | `5.01` | `23.98p / 25p` | XAVC HS / S 4K | `high_bitrate` | `experimental` | ✅ | ✅ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | 200M/300M Long-GOP profile overlay Unicorn-verified; awaiting sustained card/thermal soak. |
| `a7s3_501` | `5.01` | `23.98p / 25p / 29.97p` | XAVC S-I 4K | `xavc_si` | `experimental` | ✅ | ✅ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | Orthogonal XAVC S-I delta + dual-core row split Unicorn-verified; awaiting hardware test. |
| `fx3_702` | `7.02` | `23.98p / 25p (PAL)` | XAVC HS / S 4K | `core_open_gate + screen_3x2` | `recommended` | ✅ | ✅ | ✅ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | 23.98p, PAL 25p (0x820), and 4:3 LCD/De-Squeeze hardware-confirmed; in-camera playback freezes without fx3_playback. |
| `fx3_702` | `7.02` | `23.98p / 25p (PAL)` | XAVC HS / S 4K | `mp4_3x2` | `recommended` | ✅ | ✅ | 🟡 | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | rtmd track independence verified in Ghidra; synthetic clip checks pass; end-to-end Gyroflow/Catalyst/NLE proof on untouched originals pending. |
| `fx3_702` | `7.02` | `29.97p` | XAVC HS / S 4K | `core_open_gate + mp4_3x2` | `experimental` | ✅ | ✅ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | Rate-code-2 29.97p tables Unicorn-verified; awaiting hardware test. |
| `fx3_702` | `7.02` | `23.98p / 25p / 29.97p` | XAVC HS / S 4K | `hdmi32` | `experimental` | ✅ | ✅ | ⬜ | ⬜ | — | — | — | — | ⬜ | ⬜ | 18 cpapp-b.bin words verified offline; recommended way to run anamorphic de-squeeze while keeping Sony AF active. |
| `fx3_702` | `7.02` | `23.98p / 25p` | XAVC HS / S 4K | `high_bitrate` | `experimental` | ✅ | ✅ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | 200M/300M Long-GOP profile overlay Unicorn-verified; awaiting sustained card/thermal soak. |
| `fx3_702` | `7.02` | `23.98p / 25p / 29.97p` | XAVC S-I 4K | `xavc_si` | `experimental` | ✅ | ✅ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | Orthogonal XAVC S-I delta + dual-core row split Unicorn-verified; awaiting hardware test. |
| `fx3_702` | `7.02` | `23.98p / 25p / 29.97p` | Playback | `fx3_playback` | `experimental` | ✅ | ✅ | ⬜ | — | — | — | — | ⬜ | ⬜ | ⬜ | Disabled by default (P29/P30 avdec8k_fx3_v1). Untested on hardware. |
| `zve1_202` | `2.02` | `23.98p / 25p / 29.97p (50p/60p/120p -> 16:9)` | XAVC HS / S / S-I 4K | `hfr_fallback` | `experimental` | ✅ | ✅ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | Track 1 (R16/R19): seamless 3:2 <=30p with automatic 16:9 fallback at 50p/60p/120p; mutually exclusive with mp4_3x2/screen_3x2/hdmi32/fhd60_3x2. |
| `zve1_202` | `2.02` | `29.97p` | XAVC HS / S 4K Long-GOP | `high_bitrate_30p` | `experimental` | ✅ | ✅ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | Track 2 (T19/T20): upgrades 13 rc=2 29.97p Long-GOP profiles to 200M/300M while preserving 102910 15.50M stock. |
| `zve1_202` | `2.02` | `50p / 59.94p` | XAVC HS / S HD (1920x1280 3:2) | `fhd60_3x2` | `experimental` | ✅ | ✅ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | Track 3 standalone (K5/K16/K29/K19): experimental 1920x1280 3:2 via 0x0ae0 -> sensor col 2; untried on physical hardware. |
| `zve1_202` | `2.02` | `23.98p / 25p / 29.97p` | XAVC S-I / S / HS / Live View | `v60_cardspeed / pal25_hevc / nr_off / desqueeze_osd / anamorphic_17_18x / hdmi32_pro / burst_zv` | `experimental` | ✅ | ✅ | ⬜ | ⬜ | — | — | — | — | ⬜ | ⬜ | Unicorn AArch64 + reloc_guard verified optional extension packs (M19, Y19, N16, D16, X16, P16, G16); awaiting hardware capture proof. |
| `zve1_202` | `2.02` | `Service / Menu` | FTP / Operation Customize | `zv_ftp_ram / wildcard_menu` | `experimental` | ✅ | ✅ | ⬜ | — | — | — | — | — | ⬜ | ⬜ | Zprobe read-only gate + Z19 (11 FTP PID slots via COW mprotect) + Z20 (Stage-1/Stage-2 cloned MENU_TABLE slot 17); RAM-only, battery pull restores stock. |
| `zve1_202` | `2.02` | `Movie / S&Q (23.98p..119.88p)` | Synthetic Shutter Angle (C1) | `shutter_angle` | `experimental` | ✅ | ✅ | ⬜ | — | — | — | — | — | ⬜ | ⬜ | A18 read-only + A19/A20 volatile-RAM synthetic Shutter Angle engine (19 angles 360..5.6 deg, C1 toggle, live OSD; 0x017d2000..0x017d4000, .bss 0x09691f00); Unicorn-verified. |
| `zve1_202` | `2.02` | `23.98p / 25p / 29.97p / 50p / 60p` | Cine EI / Quick (800/12800) | `cine_ei` | `experimental` | ✅ | ✅ | ⬜ | — | — | — | — | — | ⬜ | ⬜ | E18 read-only + E19/E20 Cine EI / Quick + Base ISO 800/12800 volatile-RAM unlock + BK4 <= 1 persistence clamp (0x017d4000..0x017d5000, .bss 0x09691e00); Unicorn-verified. |
| `a7s3_501` | `5.01` | `23.98p / 25p / 29.97p (50p/60p/120p -> 16:9)` | XAVC HS / S / S-I 4K | `hfr_fallback` | `experimental` | ✅ | ✅ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | Track 1 (R16/R19): seamless 3:2 <=30p with automatic 16:9 fallback at 50p/60p/120p; mutually exclusive with mp4_3x2/screen_3x2/hdmi32/fhd60_3x2. |
| `a7s3_501` | `5.01` | `29.97p` | XAVC HS / S 4K Long-GOP | `high_bitrate_30p` | `experimental` | ✅ | ✅ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | Track 2 (T19/T20): upgrades 13 rc=2 29.97p Long-GOP profiles to 200M/300M while preserving 102910 15.50M stock. |
| `a7s3_501` | `5.01` | `50p / 59.94p` | XAVC HS / S HD (1920x1280 3:2) | `fhd60_3x2` | `experimental` | ✅ | ✅ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | Track 3 standalone (K5/K16/K29/K19): experimental 1920x1280 3:2 via 0x0ae0 -> sensor col 2; untried on physical hardware. |
| `a7s3_501` | `5.01` | `23.98p / 25p / 29.97p` | XAVC HS / S / S-I | `v60_cardspeed / pal25_hevc / nr_off / desqueeze_osd / anamorphic_17_18x / hdmi32_pro` | `experimental` | ✅ | ✅ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | a7S III #3/#7 hardware-confirmed core 3:2 (note power-switch resets CP RAM); Phase-1 extension packs (M19/Y19/N16/D16/X16/P16) Unicorn & reloc_guard verified, awaiting HW capture. |
| `fx3_702` | `7.02` | `23.98p / 25p / 29.97p (50p/60p/120p -> 16:9)` | XAVC HS / S / S-I 4K | `hfr_fallback` | `experimental` | ✅ | ✅ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | Track 1 (R16/R19): seamless 3:2 <=30p with automatic 16:9 fallback at 50p/60p/120p; mutually exclusive with mp4_3x2/screen_3x2/hdmi32/fhd60_3x2. |
| `fx3_702` | `7.02` | `29.97p` | XAVC HS / S 4K Long-GOP | `high_bitrate_30p` | `experimental` | ✅ | ✅ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | Track 2 (T19/T20): upgrades 13 rc=2 29.97p Long-GOP profiles to 200M/300M while preserving 102910 15.50M stock. |
| `fx3_702` | `7.02` | `50p / 59.94p` | XAVC HS / S HD (1920x1280 3:2) | `fhd60_3x2` | `experimental` | ✅ | ✅ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | Track 3 standalone (K5/K16/K29/K19): experimental 1920x1280 3:2 via 0x0ae0 -> sensor col 2; untried on physical hardware. |
| `fx3_702` | `7.02` | `23.98p / 25p / 29.97p` | XAVC HS / S / S-I | `v60_cardspeed / pal25_hevc / nr_off / desqueeze_osd / anamorphic_17_18x / hdmi32_pro` | `experimental` | ✅ | ✅ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | FX3 #5/#10 community hardware-confirmed core 3:2; Phase-1 extension packs (M19/Y19/N16/D16/X16/P16) Unicorn & reloc_guard verified, awaiting HW capture. |
| `zve1_202 / fx3_702 / a7s3_501` | `2.02 / 7.02 / 5.01` | `23.98p (4224x2816 11:10 crop)` | Any | `dmm7slot + ogh2816 (4224x2816)` | `blocked` | ⛔ | ⛔ | ⛔ | ⛔ | ⛔ | ⛔ | ⛔ | ⛔ | ⛔ | ⛔ | Blocked from release: freezes Movie-mode entry on ZV-E1 (#13/#14) and FX3 (#11) while H5+L16+L19 works without dmm7slot/ogh2816. |
| `zve1_202 / a7s3_501 / fx3_702` | `2.02 / 5.01 / 7.02` | `50p / 60p / 120p (4K 3840x2560)` | Any | `mp4_3x2 / core_open_gate without hfr_fallback` | `blocked` | ⛔ | ⛔ | ⛔ | ⛔ | ⛔ | ⛔ | ⛔ | ⛔ | ⛔ | ⛔ | Blocked by IMX510 sensor pixel-clock/readout ceiling; switches crash or distort. |
| `a7c_203` | `2.03` | `23.98p` | XAVC S 4K 100M | `core_open_gate` | `recommended` | ✅ | ✅ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | BIONZ X CXD90045 ARM32 Kit v2 DFE-matched Stage 2 Test 17 (L5/L6: +92 lines, NTSC/PAL T14 auto-detect) squeezed into 3840x2160, plus optional dfe_diag_guard (S1/S2), movie_nr_off (M1/M2), and scinetone_gamma (C1/C2) packs. |
| `a7c_203` | `2.03` | `23.98p` | XAVC S 4K 100M | `raster_2560` | `experimental` | ✅ | ✅ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | Experimental L16+L19/L20+L17 square-pixel 3840x2560 raster + av-cam DDR tables; awaiting hardware test. |
| `zve10_203` | `2.03` | `23.98p` | XAVC S 4K 100M | `core_open_gate` | `recommended` | ✅ | ✅ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | BIONZ X CXD90045 ARM32 L5/L6: 6000x4000 full-height sensor readout squeezed into 3840x2160 container (1.185x post vertical de-squeeze). |
| `zve10_203` | `2.03` | `23.98p` | XAVC S 4K 100M | `raster_2560` | `experimental` | ✅ | ✅ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | ⬜ | Experimental L16+L19/L20+L17 square-pixel 3840x2560 raster + av-cam DDR tables; awaiting hardware test. |
| `a7iv_602` | `6.02` | `23.98p / 25p / 29.97p` | Clip Inspector Only | `Upstream a7iv-open-gate-test` | `external` | — | — | — | 🟡 | — | — | — | — | — | — | Studio inspects a7 IV 3840x2560 and 5760x3840 clips; patching remains in upstream a7iv-open-gate-test. |
| `fx3a_200` | `2.00` | `23.98p / 25p / 29.97p` | XAVC HS / S 4K | `Upstream fx3a-open-gate-test (ready for read-only test)` | `external` | ✅ | ✅ | ⬜ | — | — | — | — | — | ⬜ | ⬜ | ILME-FX3A 2.00 (42914_08.2025122502): fx3a-open-gate-test Stage-1 read-only check/dump + L5/L16/L19/V19 ready for first hardware read-only test. |
| `zve10m2_102` | `1.02` | `Research` | IMX571 | `Upstream zve10m2-open-gate-test` | `external` | ⬜ | ⬜ | ⬜ | — | — | — | — | — | ⬜ | ⬜ | ZV-E10 II 1.02 sensor-mode/recorder research readiness tracked separately outside Studio. |

## Public Conformance Corpus (Call for Untouched Camera Originals)

Automated media checks currently validate synthetic MP4/XML/`rtmd` fixtures. To promote cells from `⬜ Pending` / `🟡 Partial` to `✅ Yes`, please submit untouched camera original bundles via [Field Test Report](https://github.com/jeromykovatana/opengate-studio/issues/new?template=field-test-report.yml) generated with `cli/studio_cli.py build-report`:
- Locked tripod 16:9 stock vs. 3:2 open-gate `Cxxxx.MP4` + `CxxxxM01.XML`
- Handheld `rtmd` gyro pan/roll clip + Gyroflow / Catalyst Browse stabilization screenshots
- Sustained thermal/card soak clip (`>= 30 min`) + in-camera playback check
