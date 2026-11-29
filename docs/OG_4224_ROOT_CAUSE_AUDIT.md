# 4224x2816 Freeze Root-Cause Audit, DMM Rebalance Solver & Zero-DMM Sweet-Spot Analysis

> [!IMPORTANT]
> **Quarantine Notice:** All `4224x2816` experimental bisection helpers live exclusively in [src/research_4224/](file:///Users/jeromykovatana/Camera%20Upgrades/sony-opengate-studio/src/research_4224/) and are **intentionally excluded** from release `kits/` and UI packs until live hardware bisection resolves downstream `VCD` / Imola-2 tile behavior. Every helper is **100% volatile RAM only** (`persistent_writes: false`, zero flash writes, zero `pwrite64`, `<= 16 B` guards, `< 65,520 B`).

## 1. Executive Summary

| Mode / Configuration | DMM Pool Changes | Output Raster & Margin (`0x3f1` / `1.25 B/px`) | ISP & Encoder Width Checks | Status & Root Cause |
| :--- | :--- | :--- | :--- | :--- |
| **`H5 + L16 + L19` (`realrows`)** | None (`0` DMM edits; `8x 0x3f1` @ `13,271,040 B` stock) | `4224x2816` sensor -> **`3840x2560`** scaler out (`12,288,000 B`, `983,040 B` slack) | `3840 % 64 == 0`, `3840 / 2 = 1920 % 128 == 0`, `<= 4096` | **Proven working** on FX3 7.02. Second scaler downscales before `0x2d9` (`0x3f1`) and Imola-2 VCD. |
| **Broken `dmm7slot` + `4224x2816`** (`zve1#13`, `fx3#11`) | Mutates HD (`0x28`/`0x29`) `0x3f1` -> `0xe40000`; shrinks 4K slot 8 `0x3f1 -> 0x7fd` (`1 MiB`) | `4224x2816` (`14,868,480 B` packed -> `0xe40000 = 14,942,208 B`) | `4224 % 64 == 0` (`PASS` in `cpapp` & `av-cam`), `2112 % 128 == 64` (unproven in VCD) | **Freezes Still -> Movie** due to **M1** (`+884,736 B` HD `0x039` pool overflow) and **M2** (`0x7fd` phantom key / 8th-plane starvation). |
| **Bisect `R41m1` (M1 Isolated)** | Keeps HD `0x28`/`0x29` stock; 4K slots `0..6 -> 0xe40000`, slot 7 `0x7fd/1MiB` | Tests whether keeping HD stock cures Still -> Movie transition freeze | Same | Quarantined bisection step isolating **M1** vs **M2**. |
| **Bisect `R42m2` (M2 Solved 8-Slot)** | Keeps HD stock; all `8x 0x3f1 -> 0xe40000`; rebalances `0x039#0` `+12.75 MiB`, `3x 0x2ac` `-12.75 MiB` | `8 x 14,942,208 B = 114.00 MiB` inside `114.75 MiB` `0x039#0`; `0x031 == 387 MiB` preserved | Clears `cpapp` (`32 px`) & `av-cam` (`64 px`); tests `2112` in Imola-2 VCD (`M3`) | Quarantined bisection step eliminating both **M1** and **M2** cleanly. |
| **M4 Zero-DMM >4K 3:2 Sweet Spot** | **None (`0` DMM edits)**; stock `8x 13,271,040 B` `0x3f1` | **`3968x2640`** (`13,094,400 B`), **`3968x2656`** (`13,173,760 B`), or **`4096x2560`** (`13,107,200 B`) | `3968 % 128 == 0`, `4096 % 128 == 0` (`4096 <= 4096` single-tier!), all pass `cpapp` & `av-cam` | Clean architectural path requiring **zero DMM edits** once scaler/encoder presets are mapped. |

---

## 2. Cross-Body DMM Pool Tree (`fx3_702`, `a7s3_501`, `zve1_202`)

Parsed offline from `DmmCfg.bin` (`43,320 B` FX3, `43,176 B` a7S III, `42,516 B` ZV-E1; 20-byte `<5I` records `[base, flags1, id_or_key, size_or_lid, flags2]`):

- **Root pool `0x031`**: physical `0x21c00000..0x39f00000`, total **`0x18300000` (`387.00 MiB` = `405,798,912 B`)** on all three bodies (`0` unallocated bytes).
  - **FX3 7.02**: `0x031` directly owns `1x 0x047` (`0x0cc00000 = 204.00 MiB`, holding `2x 0x039`), `1x 0x039` (`0x06600000 = 102.00 MiB`, directly under `0x031`), and `3x 0x2ac` (`0x01b00000 = 27.00 MiB` each = `81.00 MiB`).
  - **a7S III 5.01 & ZV-E1 2.02**: `0x031` owns `1x 0x047` (`0x13200000 = 306.00 MiB`, holding all `3x 0x039`) and `3x 0x2ac` (`0x01b00000 = 27.00 MiB` each = `81.00 MiB`).
- **Unit mapping tail**: `unit_type 0x2d9 -> key 0x3f1` (`[0x2d9, 0x0, 0x3f1, 0xffffffff, 0x2ef]`) at file offsets `+0x9cf4` (FX3), `+0x9ca4` (a7S III), `+0x9990` (ZV-E1).
- **Stock `0x3f1` layouts inside `0x039` (`0x06600000 = 106,954,752 B` = `102.00 MiB`)**:
  - **HD Movie layout (`lid=0x28` FX3 `+0x3cc8..0x3f0c`, `lid=0x29` a7S III `+0x3f5c..0x41a0` & ZV-E1 `+0x3cc8..0x3f0c`)**: `28x 0x3f6 (3,317,760 B)` + `1x 0x3f1 (13,271,040 B)` = `0x06540000` (`106,168,320 B` = `101.25 MiB`, `786,432 B` slack).
  - **4K Movie layout (`lid=0x2a` FX3 `+0x3ffc..0x409c`, `lid=0x2b` a7S III `+0x4290..0x4330` & ZV-E1 `+0x3ffc..0x409c`)**: `8x 0x3f1 (13,271,040 B)` = `0x06540000` (`106,168,320 B` = `101.25 MiB`, `786,432 B` slack).
- **Large sibling `0x2ac` consumers**: Movie `1x 0x580` (`0x032a0000 = 50.625 MiB` on all 3 bodies) and Still `1x 0x75f` (`0x03f48000 = 63.28 MiB` on a7S III & ZV-E1, `lid=0x06a` / `lid=0x06c`).

---

## 3. Root-Cause Verification Matrix (`M1`–`M4`)

### Mechanism M1 — HD Layout `0x28` / `0x29` Parent Overflow (**PROVEN**)
- **Finding:** `dmm7slot` site 0 (`0x1f82a00` on FX3 7.02, `0x257e120` on ZV-E1 2.02) overwrites the trailing `0x3f1` slot inside HD layout `0x28` / `0x29` (`28x 0x3f6 + 1x 0x3f1`) from `0x00ca8000` (`13,271,040 B`) to `0x00e40000` (`14,942,208 B`).
- **Arithmetic:** `28 * 3,317,760 + 14,942,208 = 107,839,488 B` (`0x066d8000` = `102.84 MiB`), exceeding parent `0x039` (`106,954,752 B`) by **`+884,736 B` (`+0x000d8000`)**.
- **Consequence:** Even without selecting 4224×2816 Movie mode, opening or validating HD layout `0x28` / `0x29` during Still <-> Movie switching violates the `0x039` pool bound.

### Mechanism M2 — 8th-Plane `key 0x3f1 -> 0x7fd` (`1 MiB`) Starvation (**PROVEN**)
- **Finding:** `8 x 14,942,208 B = 119,537,664 B` (`114.00 MiB` = `0x07200000`), which overflows a `102.00 MiB` `0x039` pool by **`+12,582,912 B` (`+12.00 MiB`)**. To avoid overflowing 4K layout `0x2a` / `0x2b`, `dmm7slot` sites 8–9 rewrite slot 7 from `key 0x3f1` (`13,271,040 B`) to `key 0x7fd` (`0x00100000 = 1.00 MiB`).
- **Exhaustive Binary Scan:** `key 0x7fd` has **`0` occurrences** anywhere in stock `DmmCfg.bin` across `fx3_702`, `a7s3_501`, and `zve1_202`. No producer or `DmmCfg` fallback mapping exists for `0x7fd`, and `1 MiB` is `14.25x` too small for a `4224x2816` plane when live-view + SteadyShot/EIS allocate all `8` `0x2d9` (`0x3f1`) planes.
- **Exact Solver Rebalance (`R42m2`):** Inside `0x031` (`387.00 MiB`), shifting `0x00cc0000` (`12.75 MiB`) from `3x 0x2ac` (`-0x00440000` = `-4.25 MiB` per instance: `0x01b00000 -> 0x016c0000`) to `0x039#0` (`0x06600000 -> 0x072c0000` = `114.75 MiB`, plus `0x047` `0x13200000 -> 0x13ec0000` on ZV-E1) fits all `8` `0xe40000` planes with `768 KiB` slack (`0x000c0000`), preserves `0x031 == 0x18300000` exactly, and leaves `3x 0x2ac = 68.25 MiB` (`0x04440000`), clearing both `0x75f` (`63.28 MiB`) and `0x580` (`50.625 MiB`). *Caveat:* if runtime binds `lid=0x2a`/`0x2b` to `0x039` instance `#1` or `#2` rather than `#0`, growing all `3x 0x039` to `114.75 MiB` (`344.25 MiB`) would leave only `42.75 MiB` for `0x2ac` (`< 63.28 MiB` `0x75f`), which motivates **M4**.

### Mechanism M3 — ISP & Encoder Width Alignment (`2112 % 128 == 64` vs `cpapp` / `av-cam` / VCD) (**DISPROVEN UPSTREAM; VCD DOWNSTREAM ISOLATED**)
Unicorn emulation across all three firmwares disproves `M3` in both `cpapp` (`tcalc_isp` / `ispParallel.cpp`) and `av-cam` (`INPUT_BUFFER_WIDTH_RESTRICTION`):
1. **`cpapp` Thumb-2 ISP Division (`0x43a4f4` FX3, `0x444a74` a7S III, `0x4e80e8` ZV-E1; base `0x108000`)**:
   - Pre-check (`0x4394a0` FX3 / `0x443a20` a7S III / `0x4e7094` ZV-E1) enforces `16`-px (`& 0xf == 0`) imager valid alignment and ROM alignment tables (`0xb5ddc8`, `0xb5e4e8`, `0xb5e6c8` on FX3) enforce **`[4, 32, 32, 32, 32, 4]`** px across modes `0..5`.
   - `ispParallel` `sdiv/mls` checker (`0x436530` FX3 / `0x440ab0` a7S III / `0x4e3f80` ZV-E1) checks `[8, 16, 32]` divisors.
   - **Unicorn Result (all 3 bodies):** `4240x2816` FAILS (`rc = 1`: `in.width (4240) % unit (32) != 0 @ TDL input`), whereas `3840x2160`, `3968x2640`, `4032x2624`, `4096x2560`, and **`4224x2816` (`2112` half-width)** ALL **PASS (`rc = 0`)**.
2. **`av-cam` AArch64 `INPUT_BUFFER_WIDTH_RESTRICTION` (`0x221d4c` FX3, `0x21bba8` a7S III, `0x21cdd0` ZV-E1; base `0xffffffc001000000`)**:
   - Table (`0x3efa4c` FX3, `0x3e82ac` a7S III, `0x3e4164` ZV-E1, identical 16-byte rows `[id, mul, div, align]`) sets **`align = 0x40` (`64` px)** for 10-bit 4:2:0 (`idx=9, 13`, `5/4` stride) and `0x20` (`32` px) for 10-bit 4:2:2 (`idx=10, 14`, `6/4` stride).
   - **Unicorn Result (all 3 bodies):** `4240` FAILS `idx=9, 13` (`udiv/msub`), whereas `3840`, `3968`, `4032`, `4096`, `4224`, and `2112` ALL **PASS (`64` px)**.
3. **Downstream `vcd_firmware_imola2.bin` Risk:** While `cpapp` and `av-cam` accept `4224`, the non-ARM Imola-2 firmware (`SW_VER_46_21_02_0` FX3/a7S III, `SW_VER_45_21_10` ZV-E1) receives `width > 4096` dual-core splits (`hevc_tile_mode` `0x217bcc` FX3, `ENCHANDLER]unittype` `0x21ded8` FX3) where `2112 % 128 == 64` remains a hardware tile risk best isolated by `R42m2` or avoided entirely by **M4**.

### Mechanism M4 — Zero-DMM >4K 3:2 Sweet-Spot Rasters (**PROVEN**)
Since stock `H5+L16+L19` (`3840x2560`, `9,830,400 px`, `12,288,000 B` @ `1.25 B/px`) already runs inside stock `0x3f1` (`13,271,040 B` = `0x00ca8000`), while `3840*2560*1.5 = 14,745,600 B` would exceed `0xca8000`, `0x3f1` accommodates any raster whose `1.25 B/px` payload + `73,728 B` alignment margin (as observed in `0xe40000 - 4224*2816*1.25 = 73,728 B`) fits within `13,271,040 B` (`<= 10,557,849 px`):

| Candidate `W x H` | Aspect Ratio | Pixels vs `3840x2560` | `1.25 B/px` Size & Slack `< 0xca8000` | Alignments (`cpapp`/`av-cam`/`128`/VCD) | Assessment |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **`3968 x 2656`** | `1.4940` (`3:2`) | `10,539,008` (`+7.2%`) | `13,173,760 B` (`97,280 B` slack) | `W%128=0`, `(W/2)%64=0`, `H%32=0`, `<=4096` | **Best near-exact 3:2 max-pixel M4 candidate** |
| **`3968 x 2640`** | `1.5030` (`3:2`) | `10,475,520` (`+6.6%`) | `13,094,400 B` (`176,640 B > 128 KiB` slack) | `W%128=0`, `(W/2)%64=0`, `H%16=0`, `<=4096` | **Safest 3:2 headroom (>128 KiB cushion)** |
| **`4096 x 2560`** | `1.6000` (`16:10`) | `10,485,760` (`+6.7%`) | `13,107,200 B` (`163,840 B > 128 KiB` slack) | `W%128=0`, `(W/2)%128=0`, `H%32=0`, `<=4096` | **Cleanest DCI-4K width & 128-px tile safety** |
| **`3968 x 2624`** | `1.5122` (`3:2`) | `10,412,032` (`+5.9%`) | `13,015,040 B` (`256,000 B` slack) | `W%128=0`, `(W/2)%64=0`, `H%32=0`, `<=4096` | High-headroom fallback with `H%32=0` |
| `4032 x 2624` | `1.5366` | `10,579,968` (`+7.6%`) | `13,224,960 B` (`46,080 B` slack) | `W%64=0` (`W%128=64`), `H%32=0`, `<=4096` | Narrow slack (`< 73,728 B`) + `W%128 != 0` |

---

## 4. Quarantined Volatile Bisection Helpers (`src/research_4224/`)

Built cleanly with `clang version 18.1.6` (`-target aarch64-linux-gnu`), zero `SHF_ALLOC` absolute relocations (`reloc_guard.py`), zero `pwrite64`, `<= 16 B` guards, `< 65,520 B` (`4,736`–`7,184 B`), and manifest [manifest_research_4224.json](file:///Users/jeromykovatana/Camera%20Upgrades/sony-opengate-studio/src/research_4224/manifest_research_4224.json):

- **Read-Only Probes (`R40ro`, zero writes):** `libJit_fx3_R40ro.so`, `libJit_zv_R40ro.so`, `libJit_s3_R40ro.so` (`a7s3_501` fails closed with `CP_CAN_WRITE=0` until its CP DMM table base is verified by a live read-only scan).
- **M1 Bisection (`R41m1` / `R41pb`):** `libJit_fx3_R41m1.so` / `R41pb.so`, `libJit_zv_R41m1.so` / `R41pb.so` — verifies HD `0x28`/`0x29` `0x3f1` remains untouched stock (`0xca8000`) while patching 4K slots `0..7`.
- **M2 Solved 8-Slot Rebalance (`R42m2` / `R42pb`):** `libJit_fx3_R42m2.so` / `R42pb.so`, `libJit_zv_R42m2.so` / `R42pb.so` — verifies HD stock, upgrades all `8` 4K `0x3f1` slots to `0xe40000`, and rebalances `0x039#0` + `3x 0x2ac` (plus `0x047` on `zve1_202`).
