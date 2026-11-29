# OpenGate Studio — Ecosystem & Safety Audit (2026-11-28)

> [!IMPORTANT]
> **Volatile-RAM & Clean-Room Policy (`persistent_writes: false`):** All findings below preserve strict 100% offline reverse-engineering and volatile-RAM execution (`/tmp/jiritsu/`). Never flash `nflasha*`, `boot0`/`boot1`, or `BK4` settings, and never invoke live USB or `sudo` without explicit user approval.

This audit consolidates upstream field reports, hardware conformance evidence, security/reliability review findings (`@rgxdev` 27-point audit), and new-body readiness across the Sony BIONZ XR / BIONZ X ecosystem as of **2026-11-28**.

---

## 1. Blocked Release Decision: `4224×2816` (`dmm7slot` + `ogh2816`) Movie-Entry Freeze

**Disposition:** **`4224×2816` (`D16`/`H5`/`K16`/`K19`/`R19`) remains BLOCKED from OpenGate Studio release.**

### Observed Hardware Failures
1. **ZV-E1 `2.02` (`ArcaneLantern/zve1-open-gate-test#13`, commit `834bce3`):**
   - Three independent testers (`JDCK380`, `krisisurf`, `lostfoundead`) verified stock preflight `VERDICT READY` and completed all 7 `open_gate_apply_4224x2816` / `300mbps` / `--no-screen` steps (`DONE`) in Stills mode.
   - A Stills-mode `dump` confirmed `4224x2816 id 0x2d9` in the movie size table (`register shadow col 10`).
   - **Failure:** Switching from **Still → Movie** immediately freezes live view (black/frozen frame before pressing Record; pressing Record shows the red indicator without advancing the timer or saving a clip). Switching back to Still does not unfreeze, and USB Mass Storage (`054C:0E72`) stops enumerating (only HID `054C:096F` appears). Pulling the battery `>= 10s` restores stock behavior.
2. **ZV-E1 `2.02` (`ArcaneLantern/zve1-open-gate-test#14`, `Jungly78`):**
   - `H5` (`ogh2816_zv_v1`, level 5 Pass 1) additionally failed with `NOTHING WRITTEN` on `0x025db0e4` (the `0x8c0` 368-byte stored record) because runtime-filled byte 0 varied across cold boots (`0x76` vs `0x74`) while `readcheck.c` level 5 strictly compared the unmasked bytes against the static reference dump. (See §3 item #3 & Phase-2 `stored_records` tightening.)
3. **FX3 `7.02` (`ArcaneLantern/fx3-open-gate-test#11`, `MattMillerDP`, commit `e3899b5`):**
   - **`TEST REAL ROWS` (`H5 + L16 + L19`, `ogh2816` `4224×2816` sensor/first-scaler fed into proven `3840×2560` output/encoder) SUCCEEDED:** live view worked, clips recorded and played back cleanly at `3840×2560` in DaVinci Resolve.
   - **Full `4224×2816` (`dmm7slot + ogh2816 + outsz4224 + ogfile4224`, standard / `300mbps` / `no_meta`) FROZE:** display froze on the dimmed transition entering Movie (same phase prior to the purple standby frame), USB refused to reconnect, and pressing Record did not save a clip.

### Root-Cause Isolation
Because `H5 + L16 + L19` (`realrows`) records cleanly on FX3 `7.02`, the `H5` (`ogh2816`) sensor/first-scaler `4240×2816 → 4224×2816` reconfiguration is **not** the Movie-entry freeze trigger. The hang isolates to the downstream **`dmm7slot` (`0x2d9` 7-plane `14.94 MB` pool resize) + `outsz4224` (`K16`) + `ogfile4224` (`K19` dual-core encoder / 4K memory block ordering)** Movie-entry initialization path. Until a post-freeze diagnostic dump or Unicorn/hardware trace resolves this hang, `4224×2816` stays out of OpenGate Studio kits and UI presets.

---

## 2. SD-Card Hot-Swap Coprocessor Reset Hazard (`a7cii` #9)

- **Source:** `ArcaneLantern/a7cii-open-gate-test#9` (`jackadamcomedy`).
- **Symptom:** After recording a valid 3-second open-gate clip, the tester pulled the SD card to review it on a computer and reinserted the card while the camera remained powered on. The next clip recorded as a **`16:9` image letterboxed inside a `3:2` frame** (identical to the warm power-switch / sleep partial-reset hazard where coprocessor RAM reverts to `16:9` while `av-cam.bin` / `libmpr.so` remain patched at `3840×2560`).
- **Studio Disposition:**
  1. Treat **SD-card hot-swap** identically to warm power-switch / Power Save sleep across all BIONZ XR and BIONZ X bodies.
  2. Require **cold boot (battery pull `>= 10s`) + full re-apply** after removing or swapping an SD/CFexpress card while volatile RAM patches are active.
  3. Add explicit SD-card hot-swap warnings in `opengate-cores3` (`ui_cores3.cpp`, `README.md`) and `sony-opengate-studio` Phase-2 UI/docs (`macos/OpenGateStudio/`, `docs/OFFICE_CAMERA_TEST_GUIDE.md`, `README.md`).

---

## 3. `@rgxdev` 27-Point Audit Dispositions (`a6700-open-gate-test#14` / `#15` / `#16`)

Reference: `@rgxdev` review of the shared `readcheck.c` / `ct1` / `ct6` / runner / design stack in `ArcaneLantern/a6700-open-gate-test#14` (25 numbered items in the issue body + items 26–27 in follow-up comments, plus host fixes in `#15` and power-switch docs in `#16`).

| # | Audit Finding | OpenGate Studio Disposition | Target / Commit |
|---|---|---|---|
| **1** | `read.c` `cp_page()` break without `n_other++` + host ignoring `problem_lines` | **Fixed:** Studio read helpers count unread/failed pages and `parse_readonly_result` enforces `not problem_lines`, `cp_ok`, `mp_ok`, `guards_ok`, `identity_ok`. | `cli/studio_step_run.py`, `zvread.c`/`s3read.c`/`fx3read.c` |
| **2** | `apply50 --no-meta` header/message mismatch | **Fixed:** `resolve_pack_plan` + `_validate_pack_selection` enforce pack exclusivity and accurate closing verdicts. | `cli/studio_cli.py` |
| **3** | `readcheck.c` (levels 5/6) no Pass-1 → Pass-2 re-check before writing | **Phase 2:** Add Pass-1 → Pass-2 `site_holds(s, FROM(s))` re-check in `readcheck.c` `level5()` before `site_write()`. | `src/common/readcheck.c` (Phase 2) |
| **4** | `run.py` `NOTHING WRITTEN` matched preamble text without `!!` refusal, `complete`, or `header_ok` | **Phase 2:** Tighten `parse_write_result()` to require `complete and header_ok` and a `!!`-prefixed refusal line for `NOTHING WRITTEN` (otherwise `UNKNOWN`); matched in `opengate-cores3` `result_parser.cpp`. | `cli/studio_step_run.py` (Phase 2), `opengate-cores3` (Phase 1) |
| **5** | `readcheck.c` patching continues if result file open fails or hits `TOTAL_CAP` | **Verified / Phase 2:** `run()` aborts immediately if `fd < 0`; Phase 2 adds explicit `TOTAL_CAP` check before Pass 2 writes in `readcheck.c` / `fused_preset.c`. | `src/common/readcheck.c`, `fused_preset.c` (Phase 2) |
| **6** | Ctrl+C during step skips `remove()` / `auth.stop()` and misreports applied state | **Phase 1:** `@transport-harden` catches `KeyboardInterrupt` in `ct6_level1_run.py` `finally:` (running `remove()` + `auth.stop()`); `studio_step_run.py` tracks `cancelled_step_index`/`cancelled_step_id`. | `ct6_level1_run.py` (Phase 1), `studio_step_run.py` |
| **7** | `ct1_stage2_service.py` prints `"Stop request sent"` even if USB write failed | **Phase 1:** `@transport-harden` checks `auth.stop()` return/exception before logging success. | `ct1_stage2_service.py` (Phase 1) |
| **8** | `ct1_stage2_service.py` `phase_a` swallows `GuardRefusal` | **Phase 1:** `@transport-harden` re-raises `GuardRefusal` in `phase_a` + emits 10s battery-pull cold-boot guidance when `054C:0336` never enumerates. | `ct1_stage2_service.py` (Phase 1) |
| **9** | Undo warnings missed for non-13/14/16/17/19/20 levels; step N unknown wording | **Phase 2:** Ensure all `STEP_LEVEL_BASE` prefixes (`R`, `T`, `K`, `M`, `E`, `N`, `D`, `X`, `G`, `Z`, etc.) get explicit undo/unknown-step error reporting. | `cli/studio_step_run.py` (Phase 2) |
| **10** | READY gate accepts stale checks across power cycles / allows unguarded `--writes-memory` | **Fixed:** Studio enforces `LIVE_PREFLIGHT_TTL_SECONDS = 900`, `boot_nonce`, `preflight_result_sha256`, `camera_usb_identity`, and `stock_preflight.h` / `fused_preset.c` in-camera gate. | `cli/studio_live_apply.py`, `fused_preset.c` |
| **11** | `readcheck.c` 64-byte DMA RMW can clobber adjacent CP bytes modified concurrently | **Documented Constraint:** Inherent `sen_dma_transfer` 64-byte alignment; mitigated by idle Stills-mode precondition before Movie entry. | `docs/SAFETY_AND_CLEANROOM.md` |
| **12** | Dependent instruction pairs stored 32 bits at a time | **Mitigated / Phase 2:** Stills-mode idle patching + `WORDS_ORDERED` cave-before-branch-hook write order (and reverse put-back/undo). | `src/common/readcheck.c` (Phase 2) |
| **13** | `readcheck.c` `av-cam` table writes up to 16 B byte-by-byte | **Documented Constraint:** Idle Stills-mode precondition prevents concurrent Movie encoder reads during patching. | `src/common/readcheck.c` |
| **14** | `ct1_common.py` `print_pnp` stores raw Windows `instance_id` (USB serial) in `transcript.jsonl` | **Phase 1:** `@transport-harden` applies `mask_instance_id` before `session.log("pnp", ...)`. | `ct1_common.py` (Phase 1) |
| **15** | `ct1_stage2_service.py` `--go` BK4 backup path (`backup_live.bin` Wi-Fi keys) | **Blocked by Policy:** Studio prohibits persistent `BK4` operations (`persistent_writes: false`); zero BK4 backup flows exposed. | `AGENTS.md`, `SAFETY_AND_CLEANROOM.md` |
| **16** | `ct1_common.py` `check_pmca` trusts `PINNED.json` without hardcoded hash and ignores stray files | **Phase 1:** `@transport-harden` pins `PINNED_JSON_SHA256` and scans every file under `PMCA_ROOT` (excluding `__pycache__/*.pyc`, `PINNED.json`, `LICENSE.txt`); `verify_clean_room.py` also checks. | `ct1_common.py` (Phase 1) |
| **17** | `ct1_common.py` `GuardedDriver.write` allowlist scope | **Verified:** Studio uses `GuardedDriver` + strict `classify_service_packet` rules across all steps. | `ct1_common.py` |
| **18** | `ct6_level1_run.py` `select()` treats missing payload status as success | **Phase 1 / Phase 2:** Fail-closed check requiring explicit success payload status in `select()`. | `ct6_level1_run.py` |
| **19** | `contrib_libs.json` not hash-pinned | **Fixed (N/A):** Studio pins every helper `.so` and `DeviceInfo.xml` directly in `kits/*/manifest.json` and rejects unpinned `.so` files in `verify_clean_room.py`. | `scripts/verify_clean_room.py` |
| **20** | Upstream `a6700` builders import missing modules | **Fixed (N/A):** Studio generates all kits deterministically from checked-in `src/` + `designs/`, verified by `verify_reproducible_build.py`. | `scripts/verify_reproducible_build.py` |
| **21** | Upstream `build_og_a6700.py` `[:28]` hex truncation / weak assertion | **Upstream-Only:** Does not affect Studio's `src/` generators. | Upstream `a6700-open-gate-test` |
| **22** | Upstream `gen_a6700_write.py` `assert` precedence & A7 IV DMM constants | **Fixed:** Studio uses explicit per-body `expected_*.h` headers and `src/common/reloc_guard.py`. | `src/common/reloc_guard.py` |
| **23** | Upstream `a6700` `PORT_NOTES.md` text mismatch (`compare_a6700_contrib.py`, 6 vs 7 cells) | **Upstream-Only:** Not present in Studio. | Upstream `a6700-open-gate-test` |
| **24** | `Session.__exit__` suppresses `StopTest`/`GuardRefusal` (process exits 0) | **Phase 1:** `@transport-harden` ensures standalone CLI exits non-zero on `"stopped"`/`"failed"` while preserving `studio_step_run.py` `StopTest` handling. | `ct1_common.py` (Phase 1) |
| **25** | Upstream `rebuild_a6700_contrib.sh` uses GNU `stat -c` (breaks macOS) | **Fixed:** Studio uses Python `pathlib` / `verify_reproducible_build.py` and `reloc_guard.py` cross-platform. | `scripts/verify_reproducible_build.py`, `reloc_guard.py` |
| **26** | `M01.XML` sidecar still reports `3840×2160` (`16:9`) | **Fixed on BIONZ XR `V19`:** Studio `mp4_3x2` (`V19`, `NrtMetaWrapper::Init`) sets `<VideoLayout numOfVerticalLine="2560">` and suppresses `"16:9"` (verified on ZV-E1 `C6438.MP4`); documented for `L19` fallback / `a6700`. | `docs/OFFSET_AUDIT.md`, `support_matrix.json` |
| **27** | `/proc/driver/pcie/0..9` `!! read failed -21` (`EISDIR`) noise in write steps | **Phase 1 + Phase 2:** `_partition_problem_lines()` filters preamble `/proc/driver/pcie/` `-21`; Phase 2 fixes `readcheck.c` / `fused_preset.c` `copy_dir` to skip directories and fixes `AccessLog` truncation lines breaking closing `dump` `VERDICT READY`. | `src/common/readcheck.c`, `fused_preset.c`, `studio_step_run.py` (Phase 2) |

---

## 4. New-Body Readiness: `ILME-FX3A` (`2.00`) & `ZV-E10 II` (`1.02`)

### A. `ILME-FX3A` (`2.00`, Build `39181_03.2025080201`) — Ready for Read-Only Preflight
- **Source:** [fx3a-open-gate-test/README.md](file:///Users/jeromykovatana/Camera%20Upgrades/fx3a-open-gate-test/README.md) & [PORT_NOTES.md](file:///Users/jeromykovatana/Camera%20Upgrades/fx3a-open-gate-test/PORT_NOTES.md).
- **Offline Status:** Complete **read-only** package offline-verified (`BODYDATA` SHA-256 `67c4dc9e...`):
  - `av-cam.bin`, `DmmCfg.bin`, `libsencore.so`, `libJiritsu.so`, and all 21 sensor `ogsq` signatures are byte-identical to `FX3 7.02`.
  - Relocations mapped and regenerated across `cpapp-b.bin` record selector (`0x2514b0` vs `0x2514b8`), LCD/HDMI (`-0x8`), 2.0x crop (`-0x20`), and `libmpr.so` (`-0x3cf0` `g_videoParamComb`, `-0x19b8` `L2-lvl/mp4/VPRF`, `-0x14ac` `L3-nrt-vline`, `-0x1cf0` `L3-nrt-noasp`, `-0x1aac` `L4-play`).
  - 8 offline-verified design JSONs, 498 static design checks, 24 Unicorn display emulations (including `1024×768` 4:3 panel), and two reproducible read-only helpers pinned:
    - `libJit_fx3a_check.so`: `9b8b884b707fee6b9e91fe1184bacb0003c2131ef1689f9d1daea1481c6659b0`
    - `libJit_fx3a_dump.so`: `3f587d66ee0968e89b429adac849dd49a2114af80f2b8c7486f0714ccde2e6d4`
- **Readiness & Guardrails:** **Ready for first live read-only test (`check_readonly` + `dump_info`)** upon explicit owner USB approval. Zero write payloads exist yet; `fx3_702` continues strictly rejecting `ILME-FX3A`, and `FX3A 2.02` (`fx3-open-gate-test#6`) remains blocked pending its own unpack and offset pins.

### B. `ZV-E10 II` (`ZV-E10M2`, Firmware `1.02`) — Upstream Experimental (`XAVC HS` Only)
- **Source:** `ArcaneLantern/a6700-open-gate-test#13` (`VariadAgency` / `ANOBIS`, tested on real `ZV-E10M2` `Ver. 1.02` via macOS).
- **Verified Architecture & Hardware Findings:**
  - `DeviceInfo.xml` is byte-identical to `a6700 2.00`; `DmmCfg.bin` `id 0x43e` (`key 0x57f`) matches `a6700` sizes (`20,189,696` stock → `23,943,680` `6016×3980` fitting inside parents `0x6fa` `74,448,896` B and `0x74d` `81,788,928` B; `unit_records = 0x02148F1C`, `gid 0x88`/`0x8c`).
  - **Working on hardware:** `XAVC HS 4K` **24p** (`ogsq32` `5952×3968`, clean frame) and **50p** (`0x820`, valid image to ~row `2332` with PDAF/black bottom band due to `5612` sensor width). `RateCheck` (`cardspeed_off`) verified at `libmpr.so` `0xee114` / `0xee1b4` (unlocked `XAVC S-I HD` on V60 card).
  - **Blocked / Crashing:** `XAVC HS 4K` lacks `25p`/`30p` menu entries in `appFw.so` (`RECORD_SETTING_XAVC_HS_4K_30P_25P` absent); **Long-GOP `XAVC S 4K`** crashes (immediate red screen even at `2448` height); **`XAVC S-I 4K` (24p/25p) crashes immediately** (suspected 4K All-Intra DMA/encode buffer cap vs `a6700 2.00`).
- **Studio Disposition:** Track as **upstream experimental (`XAVC HS 4K` 24p/50p only; `XAVC S` / `XAVC S-I 4K` blocked)**; not yet onboarded into `OpenGate Studio` `kits/` pending full clean-room `src/` port and `1.02` reproducible pins.

---

## 5. Community Hardware Conformance Citations

| Citation | Body / FW | Host / Commit | Verified Hardware Evidence |
|---|---|---|---|
| **`FX3 #5`** (`ArcaneLantern/fx3-open-gate-test#5`, `Seibeltron`) | `ILME-FX3` `7.02` NTSC | macOS arm64 (`a3049e6`) | 5-step apply (`L5`, `L16`, `L19`, `S16`, `I19`) + closing dump; `S16` confirmed `rear 2 (4:3)` & 3:2 LCD; **XAVC HS 4K 24p** (`3840×2560` `yuv422p10le`, `50.0 Mbps`, `32.53s`, intact `rtmd`) + **XAVC S-I 4K 24p (`I19`)** (`3840×2560`, `228.8 Mbps`, `has_b_frames: 0`, `17.52s`, intact `rtmd`); native `L19 v2` `tkhd`/`avc1`/`hvc1` opens at `3:2` in DaVinci Resolve without `ffmpeg` remux. |
| **`FX3 #10`** (`ArcaneLantern/fx3-open-gate-test#10`, `Stepz97`) | `ILME-FX3` `7.02` PAL | macOS arm64 (`489632d`) | 5-step apply + closing dump (`rear 2 (4:3)`); **XAVC S 4K 25p (`0x820`)** (`3840×2560`, `142.5 Mbps`, `28.8s`) + **XAVC S-I 4K 25p** (`3840×2560`, `242.5 Mbps`, `31.9s`) both open natively at `3:2` in Resolve; switching S-I to `50p` crashes (cold boot recovers). |
| **`ZV-E1 PR #8`** (`ArcaneLantern/zve1-open-gate-test#8`, `TaoirTTV`) | `ZV-E1` `2.02` PAL | Merged `13275da` | Hardware-verified **PAL 25p** open gate (`0x820`), **HEVC Main 10 4:2:0 at 25p (`3840×2560`)** via `libmpr.so` redirect of `XAVC S 4K 25p 100M` (`1656` frames decoded), and **RAW burst interval boost** (`0x1A08998` CP interval table `100 ms → 80 ms`, `12.49 fps` over `42` 14-bit ARW frames). |
| **`a7S III #3`** (`ArcaneLantern/a7siii-open-gate-test#3`, `aumenfilmco`) | `ILCE-7SM3` `5.01` NTSC | macOS 27.2.1 (`3d721da`) | 5-step apply (`L5`, `L16`, `L19`, `S16`, `C19`) + closing dump (`col 1`); recorded XAVC HS 4K & XAVC S 4K (`>10 min` takes); documented warm power-switch partial reset (`mixed_powerswitch`), S&Q crash (full reset), and pre-`L19 v2` `tkhd`/`stsd` `2160` header issue. |
| **`a7S III #7`** (`ArcaneLantern/a7siii-open-gate-test#7`, `tonynorthrup`) | `ILCE-7SM3` `5.01` NTSC | macOS Apple Silicon | Verified 24p open gate (`L5..C19`, `rear 2 (4:3)` + `viewfinder 2 (4:3)`); derived exact `36 MHz` IMX510 timing solutions for `29.97p` (`HMAX=312, VMAX=3848, P=37, E=6`, `1,201,200` units, readout `939`) and PAL `25p` (`HMAX=313, VMAX=4600, P=23, E=1`, `1,440,000` units, readout `1127`). |

---

## 6. Clean-Room & ELF Relocation Guard (`src/common/reloc_guard.py`)

To enforce zero absolute relocations and size/guard caps across all Studio C helpers (`readcheck.c`, `fused_preset.c`, `packs_codec_media`, `packs_isp_hdmi`, `wildcard_ram`):
- [`src/common/reloc_guard.py`](../src/common/reloc_guard.py) provides both an importable `assert_no_abs_relocs(elf_or_obj_path)` API and a CLI scanner checking:
  1. **Zero `SHF_ALLOC` absolute relocations:** Rejects `R_AARCH64_ABS64` (257), `R_AARCH64_ABS32` (258), `R_AARCH64_ABS16` (259), `R_AARCH64_MOVW_UABS_G0..G3` (263–269), and `R_ARM_ABS32` (2) targeting `SHF_ALLOC` sections in `.o` and `.so` binaries (ignoring non-`SHF_ALLOC` `.debug_*` sections).
  2. **Service-partition binary cap:** Enforces `< 65,520` bytes per `.so` binary.
  3. **Clean-room guard slice cap:** Enforces `<= 16` bytes on literal guard arrays/JSON entries (`ram_guard` / `cp_guards` / `guards`).
