# Office Camera Test Guide (`ZV-E1 2.02` · `a7S III 5.01` · `FX3 7.02`)

> [!CAUTION]
> **Hard Safety Rules — Read Before Connecting Any Camera**
> 1. **Volatile RAM Only (`persistent_writes: false`):** Every patch runs strictly in camera RAM. No persistent writes: nothing is written to `boot0`/`boot1`, `BK4`/`BACKUP.BIN`, or a firmware image. The only flash write is one transient helper file on the service partition (`/tmp/jiritsu/libJit.so` on `nflasha6`), deleted and read-back verified at the end of each run. **Pulling the battery for >= 10 seconds restores 100% stock state.**
> 2. **No Files Go on Your SD Card:** Do **not** copy any files onto your SD/CFexpress card. Keep a normal formatted card in **Slot 1** so the camera mounts as USB Mass Storage (`nothing is erased`).
> 3. **Read-Only Gate First:** Never write to camera RAM without an explicit read-only verification gate on the exact firmware version. **1-Click Express Apply (`Q19`/`F19`)** executes the read-only stock RAM, firmware identity, and `mixed_powerswitch` check atomically inside the single pass before writing a single byte (returning `VERDICT NOT READY` with zero writes if any check fails), while standalone **`Check Camera (Read-Only)`** (`preflight`) remains available in **Advanced Tools**.
> 4. **24p (23.98p), 25p (PAL), or 30p (29.97p) Only While Standard 4K Open Gate Is Applied:** Record **only** at `24p` (`23.98p`), `25p` (`PAL`, drive mode `0x820`), or `30p` (`29.97p`) in `XAVC HS 4K`, `XAVC S 4K`, or `XAVC S-I 4K` while standard Open Gate (`mp4_3x2`) is applied. **`50p` / `60p` / `120p` distorts live view and crashes the camera** unless you are running the dedicated **Track 1 (`hfr_fallback` `R16`/`R19`)** or **Track 3 (`fhd60_3x2` `K5`–`K19`)** qualification packs in **Section 6**.
> 5. **Leftover `/tmp/jiritsu/libJit.so` Auto-Recovery:** If an earlier aborted run left one of our own known `libJit.so` libraries in `/tmp/jiritsu/libJit.so`, the tool removes it automatically before running; foreign files still stop immediately without touching anything. You can also pass `--remove-library <SHA256>` to clear a specific known hash manually.
> 6. **Keep Camera Switched ON & Prevent Sleep During `apply` / `putback`:** Do **not** toggle the power switch, let the camera enter Power Save sleep, or pull the battery between steps. Both **`ZV-E1` (`2.02`)** and **`a7S III` (`5.01`)** (Issue #3) reset coprocessor RAM back to `16:9` while retaining encoder patches on a power-switch cycle or sleep wake (`mixed_powerswitch`) — set **`Power Save Start Time = Off`** (and **`Power Save by Monitor = Off`**) and always **pull the battery for >= 10 seconds** to restore clean stock.
> 7. **FX3 `7.02` Playback Freeze Warning:** On stock FX3 `7.02`, playing an open-gate clip shows `"Unable to display"` and **retrying freezes the camera until battery pull**. Do **not** play back clips on FX3 unless testing the optional **`fx3_playback` (`P29`/`P30`)** pack (untested on hardware: test 1 normal 16:9 clip first, then 1 open-gate clip, and **never retry** if it errors).
> 8. **NEVER Hot-Swap the SD / CFexpress Card While RAM Patches Are Active:** Ejecting or swapping a memory card while Open Gate RAM patches are loaded triggers a coprocessor memory re-init / `mixed_powerswitch` state hazard (observed on BIONZ XR bodies — `a7cii #9`) that resets CP RAM back to `16:9` while leaving `appFw` encoder hooks resident. Always putback to stock or **pull the battery >= 10 seconds** before removing or swapping the card.

---

## 1. Laptop Setup (One-Time on Your Mac)

Double-click **`setup_and_open_mac.command`** (or run from Terminal):

```bash
cd "/path/to/opengate-studio"
chmod +x setup_and_open_mac.command macos/run_live_inapp.sh macos/run_live_terminal.sh
./setup_and_open_mac.command
```

This creates `.venv` with `pyusb==1.3.1`, `pycryptodomex==3.24.2`, and `libusb-package==1.0.30.1` (bundled `libusb` — **no Homebrew or Zadig driver needed**), verifies all SHA-256 pins in `kits/`, builds `macos/OpenGateStudio/dist/OpenGate Studio.app` (if Swift is installed), and opens the app.

> [!NOTE]
> When running in **Live USB Mode**, macOS binds `iousbmassstorage` to the camera. Inside `OpenGate Studio.app`, the native in-app Live USB sheet runs `macos/run_live_inapp.sh` with a single macOS administrator prompt to unmount the SD/CFexpress card cleanly and release `iousbmassstorage`, then restores ownership of `sessions/` to your user account automatically (a **Use Terminal Instead** fallback to `macos/run_live_terminal.sh` is also available if you prefer CLI `sudo`).

---

## 2. Exact Camera USB & Shooting Settings (All 3 Bodies)

Set these **once** on each camera before starting:

| Menu Setting | Required Value | Why |
|---|---|---|
| **SD / CFexpress Card (Slot 1)** | **Normal formatted card inserted (NO files copied to it)** | Camera needs a card in Slot 1 to mount as USB Mass Storage; nothing on the card is modified or erased |
| **USB Connection** *(Setup > USB)* | **`Mass Storage`** *(NOT PC Remote, MTP, or Auto)* | Service-mode takeover starts on the MSC interface before switching to `054C:0336` |
| **USB LUN Setting** *(Setup > USB)* | **`Multi`** *(or `Single`)* | `unmount_sony_disks` unmounts all whole disks cleanly before takeover |
| **Smartphone Conn / Cnct. while Power OFF** *(Network)* | **`Off`** | Prevents background wireless/BT takeover conflicts over USB |
| **USB Power Supply** *(Setup > USB Power Supply)* | **`Off`** *(recommended)* | Prevents USB bus power confusion during power-switch / battery-pull checks |
| **Power Save Start Time** *(Setup > Power Setting Option)* | **`Off`** | Prevents idle sleep + shutter wake from resetting sensor/coprocessor RAM back to `16:9` while leaving encoder patches active |
| **Power Save by Monitor** *(Setup > Power Setting Option)* | **`Off`** *(ZV-E1 / a7S III)* | Prevents folding the LCD screen inward from triggering sleep |
| **Auto Power OFF Temp.** *(Setup > Power Setting Option)* | **`High`** | Prevents early thermal shutdown during 4K / 3:2 recording |
| **File Format / Frame Rate** *(Movie)* | **`XAVC HS 4K` / `XAVC S 4K` / `XAVC S-I 4K`, `24p` (`23.98p`), `25p` (`PAL`), or `30p` (`29.97p`), Full Frame** | Matches the open-gate `0x8c0` (NTSC 24p/30p) and `0x820` (PAL 25p) readout modes (`3840x2560`) |
| **S&Q / APS-C / Proxy / Auto Framing / Clear Image Zoom** | **`Off`** | Keep full-frame sensor readout and clean gyro/framing geometry |
| **Camera Firmware** | `ZV-E1`: **`2.02`** · `a7S III`: **`5.01`** · `FX3`: **`7.02`** | Exact SHA-256 `DeviceInfo.xml` & memory-page identity check |

> [!TIP]
> Close **Finder** windows showing the camera card, **Photos**, and **Image Capture** before connecting USB so macOS can unmount the card cleanly.

---

## 3. Primary 1-Click Express Workflow (~6–8 Seconds, Zero Cable Replugs)

### 3A. 6-Second macOS Desk Smoke Test (`OpenGate Studio.app` v0.3.0-alpha)

1. **Cold-boot & Stills mode:** **Pull the battery for >= 10 seconds**, re-insert a charged battery, power the camera **ON**, and confirm it is in **Stills mode** (never enter Movie mode before applying):
   - **ZV-E1 (`zve1_202`):** Press the **Still / Movie / S&Q** button until **Stills** is active.
   - **a7S III (`a7s3_501`):** Turn the physical mode dial to a **Stills** position (`M` / `A` / `S` / `P`).
   - **FX3 (`fx3_702`):** Press **`MODE`**, select a still-image mode (e.g., **Manual Exposure** or **Program Auto**), and press the control wheel centre.
2. **Connect USB-C & auto-detect:** Plug USB-C directly from Mac to camera (card in Slot 1, `Mass Storage`). `OpenGate Studio.app` passively auto-detects **`ZV-E1`**, **`a7S III`**, or **`FX3`** (`ILME-FX3` passes; **`ILME-FX3A` is blocked** with a red warning).
3. **Select preset & click Apply:** Choose **Safe Daily 3:2** (`Q19`: `mp4_3x2,screen_3x2`) or **Cinema Full** (`F19`: `mp4_3x2,screen_3x2,hdmi32,high_bitrate,xavc_si`) and click **Apply Open-Gate (3:2)** (after a battery swap, the button updates to **Swapped Battery? Re-Apply (1-Click)** / **Pulled Battery >=10s — Check & Apply (1-Click)**).
4. **Approve single macOS admin prompt:** Toggle the confirmation switch if shown (volatile-RAM consent is remembered after the first run) and approve the single macOS administrator prompt (Touch ID or password).
5. **Wait ~6–8 seconds in one single USB session:** `Q19` / `F19` verifies firmware identity and stock RAM (aborting with zero writes on `mixed_powerswitch` or mismatch), applies all stages in order, and reads back every site in-place with **zero cable replugs** and **no Movie-mode replug**.
6. **Unplug & record:** When the sheet reports **`VERDICT READY (open gate applied)`**, unplug USB-C, switch to **Movie** (`24p` / `25p` / `30p` **only** — never `50p` / `60p` / `120p`), and record:
   - One **10s tripod framing clip** (e.g., circular target + top/bottom tape markers)
   - One **15s handheld gyro clip** (3s still -> slow pan -> two gentle wrist rolls -> 3s still)

### 3B. Android USB-OTG 1-Tap Field Companion (`OpenGate-Field-Companion-v0.3.0-alpha-debug.apk`)

1. **Sideload APK:**
   ```bash
   adb install -r dist/OpenGate-Field-Companion-v0.3.0-alpha-debug.apk
   ```
2. **Connect USB-C OTG cable:** Put the camera in **Stills** mode (`Mass Storage`, normal card in Slot 1), connect the USB-C OTG cable to your Android phone, and accept the Android USB permission prompt once.
3. **Confirm once per body:** Check the one-time firmware / volatile-RAM confirmation box (remembered per body across battery swaps).
4. **Tap & wait ~6–8s:** Tap **Apply Safe Daily 3:2 (~6s, 1-Tap)** (`Q19`) or **Cinema Full 3:2** (`F19`), wait ~6–8s for the single-session read-back verification (`VERDICT READY`), then unplug USB-C, switch to **Movie** (`24p` / `25p` / `30p` **only**), and shoot.

### 3C. CLI Equivalent & Dry-Run Readiness Commands

Run offline `--dry-run` previews anytime without `sudo` or a camera attached, or run live Express commands from Terminal:

```bash
# Offline dry-run preview (Safe Daily 3:2 -> Q19)
./macos/run_live_terminal.sh express-apply --body zve1_202 --packs mp4_3x2,screen_3x2 --dry-run

# Live 1-pass Express Apply (Safe Daily 3:2 -> Q19)
./macos/run_live_terminal.sh express-apply --body zve1_202 --packs mp4_3x2,screen_3x2

# Live 1-pass Express Apply (Cinema Full -> F19)
./macos/run_live_terminal.sh express-apply --body a7s3_501 --packs mp4_3x2,screen_3x2,hdmi32,high_bitrate,xavc_si

# Live 1-pass Express Restore Stock RAM (Q20 / F20)
./macos/run_live_terminal.sh express-putback --body zve1_202 --packs mp4_3x2,screen_3x2
```

*(Substitute `--body zve1_202`, `a7s3_501`, or `fx3_702`. Add `--simulate-events --json-events` alongside `--dry-run` to preview the exact JSON event stream.)*

### 3D. Advanced / Custom-Pack Multi-Step Workflow

For custom pack subsets that do not map to fused `Q19` / `F19` (such as adding optional **`fx3_playback`** `P29`/`P30` on `fx3_702`, or omitting `screen_3x2`), `express-apply` automatically batches `[check, ...apply_steps, check]` inside **one single USB session** (`run_batch_single_session`), still aborting with zero writes if the opening check is not stock.

Standalone diagnostics and legacy multi-replug commands also remain available in **Advanced Tools** (overflow menu in `OpenGate Studio.app`) or via CLI:
- **Standalone read-only preflight / Movie-mode panel dump:** `./macos/run_live_terminal.sh preflight --body <body_id>` and `./macos/run_live_terminal.sh dump --body <body_id>`
- **Legacy step-by-step replug apply + closing Movie-mode `dump`:** `./macos/run_live_terminal.sh apply --body <body_id> --packs <comma_list>` (requires prior `preflight`, prompts for USB replugs between individual `.so` helpers, and finishes with a Movie-mode `dump` such as capturing FX3 `paneltype` page `0x1490000`).

### 3E. Body-Specific Notes (`ZV-E1`, `a7S III`, `FX3`)

- **ZV-E1 (`zve1_202`):**
  - `23.98p` (`v2`, including SteadyShot Active / Dynamic Active) is hardware-confirmed; `25p` (PAL) and `29.97p` (`30p`, Long-GOP & XAVC S-I) are Unicorn-verified and ready for camera validation.
  - **C2 key** in Movie mode cycles preview aspect **`3:2 -> 2:1 (1.33x) -> 2.25:1 (1.5x) -> 2.4:1 (1.6x) -> 3:2`** (`S16` + `C19`). Cycle back to **`3:2`** before running `express-putback` / `putback` or a closing `dump`.
  - **Do NOT toggle the power switch or let the camera sleep** mid-test without pulling the battery: `av-cam.bin` / `libmpr.so` retain patches across a warm power cycle or Power Save wake while coprocessor RAM resets back to `16:9` (`mixed_powerswitch`). Keep **`Power Save Start Time = Off`** and **`Power Save by Monitor = Off`**.
- **a7S III (`a7s3_501`):**
  - `23.98p` is hardware-confirmed; `25p` (PAL via `0x820`) and `29.97p` (`30p`, Long-GOP & XAVC S-I) are Unicorn-verified and ready for camera validation.
  - **C3 key** in Movie mode cycles preview aspect **`3:2 -> 2:1 -> 2.25:1 -> 2.4:1 -> 3:2`** (`S16` + `C19`). Cycle back to **`3:2`** before running `express-putback` / `putback`.
  - Also test **3:2 HDMI output** (`hdmi32`), **200M/300M Long-GOP** (`high_bitrate`), and **XAVC S-I All-Intra 3840x2560** (`xavc_si`) on a V90 SD / CFexpress Type A card.
  - **Warm Power-Switch / Sleep Partial Reset (Issue #3):** On `5.01`, flipping only the power switch or waking from Power Save sleep resets coprocessor RAM (`ogsq` / `outsz2560`) while retaining main-processor encoder patches (`av-cam.bin` / `libmpr.so`), leaving the camera in `mixed_powerswitch` (`VERDICT NOT READY`). Keep **`Power Save Start Time = Off`** (`Power Save by Monitor = Off`) and always **pull the battery >= 10s** to restore clean stock.
  - Known workaround: if live view turns purple after switching Stills -> Movie, start/stop a 1-second recording to re-initialize the sensor readout cleanly.
- **FX3 (`fx3_702`):**
  - Verify the body is **`ILME-FX3`**, **not** `ILME-FX3A` (the app blocks `ILME-FX3A` automatically during passive USB detection).
  - `L5`/`L6` (`ogsq_fx3_v2`, fused inside `Q19`/`Q20`/`F19`/`F20`) include dual NTSC (`0x8c0`: `23.98p` / `29.97p`) + PAL (`0x820`: `25p`) `MULTI_REC` support (`23.98p`, PAL `25p`, and `4:3` panel capture confirmed in community testing; `29.97p` Long-GOP & XAVC S-I Unicorn-verified).
  - `S16` patches `lcd32dsq_fx3_v1`, keeping **`MENU > Setup > Display Option > De-Squeeze Display`** at `1.3x / 1.5x / 1.6x / 2.0x` calibrated for 3:2.
  - If you need the FX3 rear-panel `paneltype` (`0x1490000`) diagnostic capture (`sessions/camera_private/CT6_*/cp_*.bin`), run **`dump`** in Movie mode via Advanced Tools.
  - **Playback Freeze Warning & Optional `fx3_playback` (`P29`/`P30`):** Without `fx3_playback`, playing an open-gate clip on FX3 shows `"Unable to display"` and **retrying freezes the camera until battery pull**. Do **not** press Playback on FX3 unless explicitly testing optional `fx3_playback` (`P29`/`P30`, **untested on hardware**): if testing `P29`, play **1 normal 16:9 clip first**, then **1 open-gate clip**, and **never retry** if it errors.
  - Test `mp4_3x2`, `hdmi32` (external 16:9 monitor pillarboxed 3:2), `high_bitrate`, and `xavc_si` (`avc1` 3840x2560) recording stability.

---

## 4. Verify Recorded Clips & Gyro Telemetry (`bionz_clip_check.py`)

Copy the recorded `Cxxxx.MP4` and matching `CxxxxM01.XML` sidecar files to a folder on your Mac (keep card originals intact), then inspect via the **Clips** workspace (open a clip or SD card folder and view the right-side **Inspector**) in `OpenGate Studio.app` or CLI:

```bash
# Baseline stock clip (expects 3840x2160)
.venv/bin/python -B cli/bionz_clip_check.py /path/to/stock/C0001.MP4 --expect stock --xml /path/to/stock/C0001M01.XML --json

# Open-gate native 3:2 clip (expects 3840x2560 tkhd/stsd/VPRF + rtmd gyro packets)
.venv/bin/python -B cli/bionz_clip_check.py /path/to/opengate/C0002.MP4 --expect open-gate --xml /path/to/opengate/C0002M01.XML --json
```

**Success criteria:**
1. **`3840x2560` native geometry** (`display_aspect: "3:2"`, `vprf_3x2: true`) opens at 3:2 in DaVinci Resolve / Premiere without re-muxing.
2. **`rtmd_gyro_present: true`** with non-zero `rtmd_samples` — verify stabilization in **Gyroflow** or **Sony Catalyst Browse** using the original camera MP4 directly.
3. **In-camera playback** opens and plays back the `3840x2560` clip without error (where supported).

---

## 5. Returning to Stock (`Restore Stock RAM` `Q20`/`F20` or Battery Pull)

- **Software putback (same power-on, ~6–8s 1-click):** Switch back to **Stills** mode, cycle C2/C3 preview to **3:2** (ZV-E1 / a7S III), and click **Restore Stock RAM** (`Q20` / `F20`) in `OpenGate Studio.app` (or tap Restore Stock RAM in the Android app / run `./macos/run_live_terminal.sh express-putback --body <body_id> --packs <packs>`).
- **Hardware reset (always works):** Turn off the camera and **pull the battery for >= 10 seconds**. All volatile RAM patches vanish immediately.

---

## 6. Gated Hardware Qualification Protocols (Tracks 1–3)

Run these trials **in order of increasing risk** (`Trial A` -> `Trial B` -> `Trial C`) on a clean cold-boot (**battery pulled >= 10s** before each trial). Every trial follows the same 6-gate sequence:

1. **Pin & Dry-Run Gate:** Verify kit SHA-256 pins and preview commands offline (no camera or `sudo` needed):
   ```bash
   PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -B cli/studio_cli.py verify-pins --body <body_id> --json
   PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -B cli/studio_live_apply.py apply --body <body_id> --packs <packs> --dry-run
   ```
2. **Gate 2A (Read-Only Stock Preflight):** Boot straight into **Stills mode** (`Mass Storage`, Slot 1 card inserted, `USB Power Supply = Off`, `Smartphone Conn = Off`), connect USB-C, and verify **`VERDICT READY (stock preflight)`**:
   ```bash
   # macOS wrapper (releases iousbmassstorage cleanly and restores session ownership)
   ./macos/run_live_terminal.sh preflight --body <body_id>
   # Direct orchestrator invocation (same command executed inside the wrapper)
   sudo .venv/bin/python -B cli/studio_live_apply.py preflight --body <body_id> --session-dir /tmp/opengate_studio_sessions
   ```
3. **Apply Volatile RAM Packs:** Run `studio_live_apply.py apply` (keep camera **ON** throughout; on ZV-E1, `L13` runs first in Stills mode; at the end, unplug -> switch to **Movie** -> replug for **Gate 2B** closing `dump`).
4. **Camera Recording & UI Test Matrix:** Execute the trial-specific capture matrix below.
5. **Gate 2B Closing Check + Putback + Closing Stock Check:** Run `dump` in Movie mode (`VERDICT READY (open gate applied)`), switch back to **Stills** mode, run `putback` (which runs the closing read-only `check` -> `VERDICT READY (stock preflight)`), or **pull the battery >= 10s**.
6. **Post-Capture Clip, Gyro & Conformance Verification:** Copy untouched `Cxxxx.MP4` + `CxxxxM01.XML` files to Mac and run `bionz_clip_check.py`, `studio_gyro.py`, and `studio_cli.py conformance-audit`.

*(Replace `<body_id>` with `zve1_202`, `a7s3_501`, or `fx3_702`.)*

---

### 6.1 Trial A (Lowest Risk): Track 2 — `29.97p` NTSC & `25p` PAL `3840x2560` + `high_bitrate_30p` (`T19`/`T20`)

**Goal:** Qualify `3840x2560` 3:2 Open Gate at `29.97p` (`NTSC`, `rc=2`, `0x820`) and `25p` (`PAL`, `rc=3`, `0x820`) with `high_bitrate_30p` (`T19`/`T20`, upgrading 13 `rc=2` Long-GOP profiles to `200M` L6.0 / `300M` L6.1 while keeping `102910` `15.50M` stock).

- **Camera Settings Before Connect:**
  - **SteadyShot:** **`Off`** (and **Lens OSS `Off`**) — prevents `[r0, #0x6a4] == 2` routing into `0x2820`/`0x28c0` and eliminates unmodeled IBIS warp during `rtmd 0xe40e` readout measurement.
  - **S&Q / APS-C (S35) / Proxy / Clear Image Zoom:** **`Off`**.
- **Gate 2A -> Apply Command:**
  ```bash
  # Gate 2A stock preflight (Stills mode)
  ./macos/run_live_terminal.sh preflight --body <body_id>

  # Apply Safe Daily + high_bitrate_30p (adds T19; optionally append ,hdmi32,high_bitrate,xavc_si)
  # Direct CLI equivalent: .venv/bin/python -B cli/studio_live_apply.py apply --body <body_id> --packs mp4_3x2,screen_3x2,high_bitrate_30p
  ./macos/run_live_terminal.sh apply --body <body_id> --packs mp4_3x2,screen_3x2,high_bitrate_30p
  ```
- **Camera Recording / UI Test Matrix:**
  1. **NTSC `29.97p` (`59.94` system, `0x820`):** Record 10s test clips across:
     - `XAVC HS 4K` (`200M` / `300M` 10-bit 4:2:2 & 4:2:0)
     - `XAVC S 4K` (`200M` / `300M` + confirm `15.50M` fallback still rolls cleanly)
     - `XAVC S-I 4K` (if `xavc_si` included)
  2. **PAL `25p` (`50` system, `0x820`):** Switch **NTSC/PAL Selector** to **PAL**, dial `25p`, and repeat 10s captures across `XAVC HS 4K`, `XAVC S 4K` (and `XAVC S-I 4K` if included).
  3. *(ZV-E1 / a7S III)* Cycle C2/C3 back to **`3:2`** before USB checks.
- **Gate 2B Closing `dump` / `check` Behavior (PAL `25p` Note):**
  - On `29.97p` NTSC, `dump` reports `cp_sites: TARGET` and **`VERDICT READY (open gate applied)`**.
  - On **PAL `25p`**, `cpapp-b.bin` populates the `0x8c0` `stored_record` from PAL `T.tim_b` (`313x4780 P239 E193`) at runtime, so `*read` prints `OTHER (not counted: filled at run time)` and sets **`sr_runtime = 1`** (`soft=1`) rather than `sr_target = 1`. Both `stock_preflight.h` (`sr_stock == 0 && (sr_target + sr_runtime == 1)`) and `studio_step_run.py` accept this cleanly and return **`VERDICT READY (open gate applied)`**.
  ```bash
  ./macos/run_live_terminal.sh dump --body <body_id>
  ```
- **Putback + Closing Stock Check:**
  - Switch to **Stills** mode, ensure C2/C3 is on `3:2`, and run:
    ```bash
    # Direct CLI equivalent: .venv/bin/python -B cli/studio_live_apply.py putback --body <body_id> --packs mp4_3x2,screen_3x2,high_bitrate_30p
    ./macos/run_live_terminal.sh putback --body <body_id> --packs mp4_3x2,screen_3x2,high_bitrate_30p
    ```
  - Verify closing stock check reports **`VERDICT READY (stock preflight)`**, then record one `3840x2160` stock baseline clip (or pull battery >= 10s).
- **Post-Capture `bionz_clip_check` + `studio_gyro`:**
  ```bash
  PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -B cli/bionz_clip_check.py /path/to/C_2997p.MP4 --expect open-gate --xml /path/to/C_2997pM01.XML --body <body_id> --json
  PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -B cli/studio_gyro.py diagnose /path/to/C_2997p.MP4 --xml /path/to/C_2997pM01.XML --body <body_id> --expect open-gate
  ```
  - **Pass Criteria & Readout Log:** Confirm `3840x2560` (`display_aspect: "3:2"`), `vprf_3x2: true`, `xml_3x2: true`, `avc_l51_mb_warning: false` on `200M`/`300M` L6.0/L6.1 clips, `rtmd_klv_detected: true`, and log measured **`rtmd_frame_readout_ms`** (`0xe40e`) against predictions:
    - **`29.970p` (`0x820` NTSC):** predicted **`12.344 ms`**
    - **`25.000p` (`0x820` PAL):** predicted **`12.314 ms`**

---

### 6.2 Trial B (Daily Fallback): Track 1 — `hfr_fallback` (`R16`+`R19` / `R20`+`R17`)

**Goal:** Qualify seamless dual-aspect runtime auto-fallback: **`3:2` (`3840x2560`)** at `23.98p`/`24p`/`25p`/`29.97p` Full-Frame, and automatic revert to stock **`16:9` (`3840x2160`)** when switching to **`50p`/`59.94p`/`100p`/`119.88p`**, **S&Q**, or **APS-C (S35)** — with **zero distortion and zero crash**.

> [!IMPORTANT]
> **Mutual Exclusivity (`hfr_fallback`):** `hfr_fallback` (`R16`/`R19`) replaces `mp4_3x2` and **cannot** be combined with **`screen_3x2`**, **`hdmi32`**, **`mp4_3x2`**, or **`fhd60_3x2`** (`resolve_pack_plan` rejects those combinations with an error). It stacks cleanly with `high_bitrate`, `high_bitrate_30p`, `xavc_si`, and `fx3_playback`. Note that `ID_PAGE 0x128000` AF tables remain stock `16:9` while `hfr_fallback` renders `3:2` in `24p/25p/30p` and `16:9` in HFR.

- **Gate 2A -> Apply Command:**
  ```bash
  # Cold boot >= 10s battery pull -> Stills mode -> Gate 2A stock preflight
  ./macos/run_live_terminal.sh preflight --body <body_id>

  # Apply core_open_gate + hfr_fallback (runs L13/L5/L16 + R16/R19, then closing Movie dump)
  # Direct CLI equivalent: .venv/bin/python -B cli/studio_live_apply.py apply --body <body_id> --packs hfr_fallback
  ./macos/run_live_terminal.sh apply --body <body_id> --packs hfr_fallback
  ```
- **Camera Recording / UI Test Matrix (Do NOT Run Putback Between Steps):**
  1. **Start at `23.98p` (or `29.97p`) Full-Frame:** Confirm rear LCD & HDMI show clean `3:2` framing, then roll a 10s `3840x2560` 3:2 clip.
  2. **Switch Live to `59.94p` (`60p`) and `119.88p` (`120p`) (plus `50p`/`100p` PAL if testing PAL):**
     - Observe live view immediately after each dial/menu switch: verify **zero vertical stretch, zero purple screen, and zero freeze/crash** (`16:9` stock framing).
     - Roll a 10s `3840x2160` clip at **`59.94p`** and at **`119.88p`** (and optionally a `S&Q 60->24p` clip and a `Super 35` `16:9` clip).
  3. **Switch Back to `23.98p` Full-Frame:** Verify live view returns cleanly to `3:2` framing without rebooting, and roll a second 10s `3840x2560` 3:2 clip.
- **Gate 2B Closing `dump` -> Putback + Closing Stock Check:**
  ```bash
  # Gate 2B closing read-only dump in Movie mode
  ./macos/run_live_terminal.sh dump --body <body_id>

  # Switch to Stills mode -> putback (R20, R17 -> core putback) + closing stock check
  # Direct CLI equivalent: .venv/bin/python -B cli/studio_live_apply.py putback --body <body_id> --packs hfr_fallback
  ./macos/run_live_terminal.sh putback --body <body_id> --packs hfr_fallback
  ```
- **Post-Capture `bionz_clip_check` + `studio_gyro`:**
  ```bash
  # 1. Verify 23.98p / 29.97p 3:2 clips (expect open-gate 3840x2560)
  PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -B cli/bionz_clip_check.py /path/to/C_og_24p.MP4 --expect open-gate --xml /path/to/C_og_24pM01.XML --body <body_id> --json
  PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -B cli/studio_gyro.py diagnose /path/to/C_og_24p.MP4 --xml /path/to/C_og_24pM01.XML --body <body_id> --expect open-gate

  # 2. Verify 59.94p / 119.88p 16:9 fallback clips (expect stock 3840x2160)
  PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -B cli/bionz_clip_check.py /path/to/C_fb_60p.MP4 --expect stock --xml /path/to/C_fb_60pM01.XML --body <body_id> --json
  PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -B cli/bionz_clip_check.py /path/to/C_fb_120p.MP4 --expect stock --xml /path/to/C_fb_120pM01.XML --body <body_id> --json
  ```

---

### 6.3 Trial C (Experimental R&D): Track 3 — `fhd60_3x2` (`K5`+`K16`+`K29`+`K19` Standalone)

**Goal:** Test experimental **Full-Frame FHD `59.94p` / `50p` `1920x1280` 3:2** binned open gate (`0x0ae0` remapped onto `IMX510` **`col 2`** `2120x1416`).

> [!CAUTION]
> **Experimental Hardware-Untested Safeguards (`fhd60_3x2`):**
> 1. **Standalone Pack Only:** `fhd60_3x2` applies `K5 -> K16 -> K29 -> K19` (`putback`: `K20 -> K30 -> K17 -> K6`) by itself — do **not** combine with `core_open_gate` or any other pack.
> 2. **Keep APS-C / Super 35 (`S35`) `Off`:** Only `(drv_glob & 0x1fff) == 0x0ae0` triggers `1920x1280` `3:2`; `S35` (`0x0ae1`/`0x0bc1`) must stay Off for this trial (and SteadyShot **Off** initially).
> 3. **Watch Carefully for LRC Banding or DMM `0x295` NV12 Failure:** `col 2` + `0x0ae0` LRC stage-1 squeeze (`v_scale = 5370`, `f8c = 8897`) has never run on physical hardware. Packed 10-bit (`3,072,000 B`) fits stock DMM pool `0x295` (`3,317,760 B`), whereas an 8-bit 4:2:0 NV12 path (`3,686,400 B`) exceeds `0x295` by `368,640 B` and could panic/reboot.
> 4. **Instant Recovery:** If you see horizontal/vertical LRC banding, sync jitter, purple preview, or a panic, **pull the battery for >= 10 seconds** — 100% stock state is restored immediately.

- **Gate 2A -> Apply Command:**
  ```bash
  # Cold boot >= 10s battery pull -> Stills mode -> Gate 2A stock preflight
  ./macos/run_live_terminal.sh preflight --body <body_id>

  # Apply standalone fhd60_3x2 (K5 -> K16 -> K29 -> K19, then closing Movie dump)
  # Direct CLI equivalent: .venv/bin/python -B cli/studio_live_apply.py apply --body <body_id> --packs fhd60_3x2
  ./macos/run_live_terminal.sh apply --body <body_id> --packs fhd60_3x2
  ```
- **Camera Recording / UI Test Matrix:**
  1. **FF FHD `59.94p` (`NTSC`, `XAVC HS HD` / `XAVC S HD`):** Inspect live view for clean `3:2` framing and zero LRC banding/flicker; roll a 10s clip.
  2. **FF FHD `50p` (`PAL`, `XAVC HS HD` / `XAVC S HD`):** Switch to PAL `50p` FHD, inspect live view, and roll a 10s clip.
  3. **Stock Isolation Check:** Verify `23.98p` FHD, `119.88p` FHD, and `4K` stay normal `16:9` (`1920x1080` / `3840x2160`) with `S35 = Off`.
- **Gate 2B Closing `dump` -> Putback + Closing Stock Check:**
  ```bash
  ./macos/run_live_terminal.sh dump --body <body_id>

  # Switch to Stills mode -> standalone putback (K20 -> K30 -> K17 -> K6) + closing stock check
  # Direct CLI equivalent: .venv/bin/python -B cli/studio_live_apply.py putback --body <body_id> --packs fhd60_3x2
  ./macos/run_live_terminal.sh putback --body <body_id> --packs fhd60_3x2
  ```
  *(Or pull the battery for >= 10s at any time.)*
- **Post-Capture `bionz_clip_check` + `studio_gyro`:**
  ```bash
  PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -B cli/bionz_clip_check.py /path/to/C_fhd60_3x2.MP4 --expect open-gate --xml /path/to/C_fhd60_3x2M01.XML --body <body_id> --json
  PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -B cli/studio_gyro.py diagnose /path/to/C_fhd60_3x2.MP4 --xml /path/to/C_fhd60_3x2M01.XML --body <body_id> --expect open-gate
  ```
  - **Pass Criteria:** Confirm `1920x1280` (`display_aspect: "3:2"`), `59.940p` / `50.000p`, `vprf_3x2: true`, `xml_3x2: true`, `rtmd_klv_detected: true`, zero LRC banding in decoded frames, and log measured `rtmd 0xe40e` (predicted `~10.768 ms` or `~5.384 ms` dual-line).

---

### 6.4 Post-Capture Conformance Bundle Audit

After any trial, run `conformance-audit` on your untouched clips directory and live session folder (dry-run only; never mutates `support_matrix.json` or raw camera dumps):

```bash
PYTHONDONTWRITEBYTECODE=1 .venv/bin/python -B cli/studio_cli.py conformance-audit \
  --body <body_id> \
  --clips-dir /path/to/trial_clips \
  --session-dir /tmp/opengate_studio_sessions \
  --out-dir /path/to/report_out \
  --json
```
