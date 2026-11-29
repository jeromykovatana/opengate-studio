# Sony BIONZ XR Phase 3.1 Spec: `pal25_hevc_422` (`J19/J20`) & `og_4k60_3x2` Feasibility Audit

**Targets:** `fx3_702` (`ILME-FX3` 7.02, `39180_21.2025122503`), `a7s3_501` (`ILCE-7SM3` 5.01, `39183_16.2026041504`), `zve1_202` (`ZV-E1` 2.02, `39184_07.2025122502`)  
**Policy:** 100% offline reverse engineering, 100% volatile RAM (`persistent_writes: false`), zero `nflasha*`/`boot0`/`BK4` writes, `<= 16 B` guards, zero `SHF_ALLOC` absolute relocations.

---

## Part 1: `pal25_hevc_422` (`J19` Apply / `J20` Putback)

### 1.1 Objective & Exact Mechanism

On Sony BIONZ XR 12.1MP bodies, selecting **XAVC S 4K 4:2:2 10-bit** (140M at 25p, `vq=14`) makes `appFw.so` assign `video_param_codec (VPC) = 2` (AVC High 4:2:2 10-bit) in two functions inside `PT_LOAD[0]` (`flags = 0x5`, `p_offset = 0`, `p_vaddr = 0`):

1. `infra_wrapper_mpr::detail::convert2MovieMainParams` — tail switch branch `mov w0, #2` (`0x52800040`) stored via `str w0, [x21]` before function epilogue.
2. `infra_wrapper_mpr::detail::mpr_SetMovieRecParam` — XAVC S 4K `chroma == 1` (4:2:2 10-bit) branch `mov w0, #2` (`0x52800040`) stored into the `movieRecParam` stack frame (`+0x170` FX3 / `+0x178` a7S III & ZV-E1).

`J19` changes **only those two instructions** from `mov w0, #2` (`40 00 80 52`) to `mov w0, #7` (`e0 00 80 52`, HEVC 4:2:2 10-bit), leaving all sibling codecs intact:
- XAVC S 4K 4:2:0 8-bit (`chroma == 0`) remains `VPC = 0` (`str wzr`).
- XAVC S HD remains `VPC = 1` / `3`.
- XAVC HS 4K 4:2:0 / 4:2:2 remains `VPC = 5` / `7`.

### 1.2 Verified `appFw.so` Offsets & Guard Windows

Every site and 16-byte aligned pre/post guard sits inside `PT_LOAD[0]` (`VA == file_off`), plus a 16-byte ELF header guard at `0x0..0x10`:

| Body | `appFw.so` `PT_LOAD[0]` | `convert2MovieMainParams` (`conv_va`) | `mpr_SetMovieRecParam` (`mpr_va`) | Frame Store |
|---|---|---|---|---|
| `fx3_702` | `0x0..0x3d0f79d` | `0x2e68048..0x2e69ed8`, site **`0x2e69eb0`** | `0x2e6e5b8..0x2e6f830`, site **`0x2e6edb0`** | `str w0, [x29, #0x480]` @ `0x2e6ec5c` |
| `a7s3_501` | `0x0..0x502835f` | `0x357e848..0x357ffc8`, site **`0x357ffa0`** | `0x3584228..0x3584d58`, site **`0x35846c0`** | `str w0, [x29, #0x470]` @ `0x3584634` |
| `zve1_202` | `0x0..0x4afa87d` | `0x3441364..0x34439ac`, site **`0x3443984`** | `0x3447950..0x344896c`, site **`0x344814c`** | `str w0, [x29, #0x478]` @ `0x3448020` |

Cross-pack VA overlap audit (`test_pal25_hevc_422_clean_room_reloc_overlap_and_repro`) verifies zero overlap against `C19` (`lcdcycle` / `lcdratio32` / `lcd32dsq` / `lcdfill`), `Z*` (`wildcard_offsets.h`), `A*` (`shutter_angle`), `E*` (`cine_ei`), and all `libmpr.so`/`av-cam.bin` packs (`Y*`, `M*`, `V*`, `B*`, `I*`).

### 1.3 In-Process COW `mprotect` Loader (`src/packs_codec_media/pal25_hevc_422.c`)

- Freestanding AArch64 ELF64 `.so` compiled with `ziglang 0.13.0` (`clang 18.1.6`), `-shared -nostdlib -ffreestanding -Wl,--no-undefined`, `< 65,520 B`, zero `pwrite64`, zero `R_AARCH64_ABS*` / non-`RELATIVE` relocations.
- Walks `/proc/self/maps` across split segments (`r--p` ELF header + `r-xp` text) matching `/appFw.so`.
- Verifies all `<= 16 B` guards (`0x0..0x10` ELF header + aligned pre/post code guards) and checks whether both sites match `MP_FROM` or `MP_TO` before modifying anything.
- Writes via `SYS_mprotect` (`226`) `PROT_READ|PROT_WRITE|PROT_EXEC` (`7`) -> aligned `u32` store -> `dc cvau` / `dsb ish` / `ic ivau` / `dsb ish` / `isb` -> `SYS_mprotect` `PROT_READ|PROT_EXEC` (`5`) -> readback verification, with automatic rollback on partial write failure.
- Emits `readcheck 1 level 19/20` logs to `/tmp_wbshd/readcheck_result.txt` matching `studio_step_run.py`.

### 1.4 Compatibility with `Y19` (`pal25_hevc`) & `RateCheck::Normal_HEVC_Long_4K`

Inspection of `libmpr.so` (`RateCheck::Normal_HEVC_Long_4K`, `0x10359c` FX3 -> GOT `0x2faa78` -> table `0x307990`) shows 20 `(vq, fps_cls, proxy, rate_class)` rows:
- Rows `[14]` & `[15]` cover **`vq=14` (140M)** ONLY for `fps_cls=3` (`24p`, returning `rate_class=1` / `2`).
- There is **no stock `fps_cls=2` (`25p`) row for `vq=14`** in `Normal_HEVC_Long_4K`.
- Meanwhile, `av-cam.bin` ALREADY defines 25p (`rc=3`) HEVC 4:2:2 10-bit descriptors (`101901`, `101905`, `101907`, `101909`, `101911`, `101913`).
- Pairing **`J19`** (`appFw.so` `VPC 2 -> 7`) with **`Y19`** (`libmpr.so` `pal25_hevc`, which hooks `norm_fps` to map `fps_cls 2 -> 3` in `Normal_HEVC_Long_4K` and widens `hvcC` for `2560`) resolves both `RateCheck` (`vq=14, fps_cls=2 -> 3`) and `2560`-row `hvcC` atom emission with zero VA overlap (`appFw.so` vs `libmpr.so`).

### 1.5 Reproducible Artifacts (`src/packs_codec_media/manifest_pal25_422.json`)

| Body | Step | Helper File | Size | SHA-256 |
|---|---|---|---:|---|
| `fx3_702` | `J19` | `libJit_fx3_J19.so` | 10,456 B | `775fbd7522292eed3fc8880cbde0b547489b64ca974850ada915d23c56e01653` |
| `fx3_702` | `J20` | `libJit_fx3_J20.so` | 10,512 B | `9a8a6d8f2e62f8f329405173bae1efeaa8da2d8dcb9adb15acbe2edb36dad623` |
| `a7s3_501` | `J19` | `libJit_s3_J19.so` | 10,456 B | `94deb5edc421ef08bda71955d414c32b5ac2e8814376ae061f6fb14929dc8d31` |
| `a7s3_501` | `J20` | `libJit_s3_J20.so` | 10,512 B | `17901755d2835f8d303cbe3f8c9bca86b36dd1793fe4f8359ab7cdece5047a99` |
| `zve1_202` | `J19` | `libJit_zv_J19.so` | 10,456 B | `090a13e78eeab5eca0ff56101abd91e072fb02f177fab395f10dfbf3fac9c85c` |
| `zve1_202` | `J20` | `libJit_zv_J20.so` | 10,512 B | `45c6efe47dba3a925c3bba5dc0290920884623b1b2d6325caac93f61c3e99211` |

---

## Part 2: `og_4k60_3x2` (`3840x2560` 50p / 59.94p) Hardware & VCD Ceiling Audit

**Verdict:** **BLOCKED / GATED** (`O5/O6` and `O19/O20` intentionally omitted across `fx3_702`, `a7s3_501`, `zve1_202`).

### 2.1 `cpapp-b.bin` Drive-Mode Dispatch & IMX510 Sensor Ceiling

In FX3 `cpapp-b.bin`, the framerate switch (`tbh` at RAM `0x4071c2` on `[r0, #0x630]`) dispatches:
- `0` -> `0x407c48` (`0x0820` 25p/29.97p, `idx=10`, `4240x2392`)
- `1, 2` -> `0x407b2c` (`0x08c0` 23.98p/24p, `idx=12`, `4240x2392`)
- **`3` (`50p / 59.94p`)** -> `0x40764e` -> `0x407a04`:
  - Full-Frame 4K -> **`0x07e0`** (`idx=14`, stream-0 window `W = 3840x2160` 1.1x crop, matrix column `11` `mode=0x21`, `T.tim = (256, 2340)` @ 59.94p, `T.tim_b = (257, 2796)` @ 50p)
  - Full-Frame FHD -> **`0x0ae0`** (`idx=22`, `W = 2120x1196` 2x2 binned, matrix column `8`, `T.tim = (230, 2604)` @ 59.94p, `T.tim_b = (232, 3100)` @ 50p)

Note that `L5/L16` (`ogsq` + `outsz2560`) patch ONLY `0x08c0` and `0x0820` (`23.98p/24p/25p/29.97p`), never `0x07e0` or `0x0ae0`. Evaluating `IMX510` timing (`fps = 36,000,000 * P / ((Hmax * P + E) * Vmax)`, `4 | Vmax`) directly from unpacked `cpapp-b.bin` across all three bodies proves:

1. **Full-height 3:2 (`4240x2832` active; stage `4288x2848`) exists ONLY in matrix column 1 (`mode 0x01`):**
   - `0xe011` runs column 1 at `Hmax = 312, Vmax = 3140` (`0xb4c508` FX3, `0xb6939c` a7S III, `0xcc5244` ZV-E1) -> **`36.747 Hz` max** (`36,000,000 / (312 * 3140)`).
   - Even with bare margins (`2998` lines total for `2832` active rows), `312 * 2998 = 935,376` ticks -> **`38.487 Hz` theoretical ceiling**.
   - **Zero** `50.000p` (`720,000` ticks) or `59.940p` (`600,600` ticks) timing solutions exist for full-height `IMX510` readout.
2. **Stock `0x07e0` (`col 11`, `Hmax = 256`) cannot rescue `59.94p` or uncropped 3:2 `50p`:**
   - At `59.94p` (`600,600` ticks), even at `Hmax = 256`, the entire frame period is `600,600 / 256 = 2346` lines maximum — strictly less than `2560` active rows even with zero vertical blanking (`256 * (2560 + 180) = 701,440` ticks -> `51.27 Hz` max).
   - `0x07e0` also crops horizontally (`3840` vs `4240`) and relies on `col 11` SLVS/crop registers (`rows 72..81, 159, 163, 164, 194` differing from `col 1`), so it is neither full-width 3:2 Open Gate nor viable at 59.94p.

### 2.2 `av-cam.bin` VCD `unittype` & `DmmCfg.bin` Memory Ceilings

Disassembling the `ENCHANDLER]unittype` selector (`0x21ddf0..0x21e250` FX3, `0x217c60` a7S III, `0x218ec0` ZV-E1) establishes the exact VCD encoder resource thresholds across all three bodies:

| Tier | Max Frame Pixels (`w * h`) | Max Pixel Rate (`w * h * fps`) | Unit-Type Row | DMM Memory IDs |
|---|---:|---:|---:|---|
| **FHD** | `<= 0x21c000` (`2,211,840`) | `<= 0x7e90000` (`132,710,400 px/s`) | Row `0/1` | `0x600/0x602/0x604/0x606` |
| **4K** | `< 0x870001` (`8,847,361`) | `<= 0x1fa40000` (`530,841,600 px/s`) | Row `2` | **`0x486, 0x474, 0x477, 0x47a`** |
| **8K / HFR** | `<= 0x1fa4000` (`33,177,600`) | `<= 0x3b538000` (`995,328,000 px/s`) | Row `3` (stock `0, 0x473, 0x476, 0x479`) | Remapped to Row `2` by `A0-unit-row3` (`V19`/`I19`) |

- Thus, on the **encoder VCD side**, `3840x2560 @ 50p/59.94p` (`9,830,400 px`, `589.2 Mpx/s`, `UseCore=2`, Level `6.0`) **does** fit inside the `33,177,600 px` / `995,328,000 px/s` ceiling when Row 3 maps to Row 2 (`0x486, 0x474, 0x477, 0x47a` — note `og_xavcsi` `I19` already unlocks XAVC S-I `105206` 50p/60p with `+0x56 = 0x500`).
- However, because the **upstream `IMX510` sensor cannot feed `2560`-row 3:2 full-width frames at `50p` or `59.94p`**, enabling Long-GOP `50p/59.94p` `3840x2560` encoder descriptors without a matching sensor timing path would recreate the exact `CAM_VD_SEQUENCE` hang / distorted live-view mismatch documented in `FAILSAFE_AND_OVERLAY_RESEARCH.md` §1.2.

### 2.3 Safe Engineering Path for 50p / 59.94p Users

- **16:9 50p/59.94p fallback alongside 3:2 <=30p:** Use `hfr_fallback` (Track 1 Option C) so `cpapp` `Size Class 3` and `libmpr` revert dynamically to `3840x2160` 16:9 whenever `drv_mode` leaves `{0x8c0, 0x820}`.
- **3:2 50p/59.94p at 1080p:** Use `fhd60_3x2` (`K5/K16`, `0x0ae0` -> `col 2` 2x2 binned `2120x1416` -> `1920x1280` 3:2), which cleanly fits inside `IMX510`'s 50p/59.94p timing budget (`Hmax=230, Vmax=2604` @ 59.94p).
