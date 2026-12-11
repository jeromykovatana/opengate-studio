# Persistent Open Gate V8 (FX3 7.02 & ZV-E1 2.02)

Guarded persistent open-gate userspace daemon + in-place boot-hook packages for Sony BIONZ XR (`CXD90057`) cameras:

- **`fx3_702/`**: Sony **ILME-FX3** firmware **7.02** (`3840x2560` open-gate 3:2 in 24p/25p/30p + XAVC S-I + in-camera 3:2 playback metadata/aspect fix)
- **`zve1_202/`**: Sony **ZV-E1** firmware **2.02** (`3840x2560` open-gate 3:2 in 24p/25p + XAVC S-I + dynamic DMM raw write buffer resizing)

Modeled on [ImweBa/fx3a-open-gate](https://github.com/ImweBa/fx3a-open-gate) (V8, GPLv3) with camera offsets and patch sets from `ArcaneLantern/fx3-open-gate-test` and `ArcaneLantern/zve1-open-gate-test`.

---

## Architecture & Safety Gates

All 6 hard safety gates are enforced in code (opt-in only; Studio's default `kits/*` remain 100% volatile RAM only):

1. **Minimal reversible flash footprint:**
   - Zero Sony ELF binaries (`appFw.so`, `im.elf`, `av-cam.bin`, `libmpr.so`, `cpapp-b.bin`, `libIMDB.so`) are ever modified on flash.
   - Zero new files or directories are created on `/usr` (`nflasha15` ext2).
   - Writes ONLY the SHA-256-verified standalone daemon binary `/setting/opengated` (`/setting` vfat) and overwrites `/usr/bin/startBTCore.sh` **strictly in-place** (`O_WRONLY` + `pwrite` + `fsync`, exact factory byte length: `503 B` on FX3, `1,475 B` on ZV-E1, same ext2 inode/blocks), immediately remounting `/usr` read-only.
2. **Live RAM-first proof required (`--ram-test`):**
   - Run `compat_check`, `probe`, and `ram_test` (runs daemon purely from `/tmp_wbshd` tmpfs with zero flash writes) on your physical body before ever running `install`.
3. **Live pre-flash gate & SHA-256 pinning:**
   - The installer verifies the exact stock `startBTCore.sh` SHA-256 (or known legacy hook SHA on FX3) AND executes `/setting/opengated --self-check` live **before** remounting `/usr` RW.
4. **Anti-brick spine (`og_safety.c` Rules A–E):**
   - Rule D: Single-instance `flock()` boot claim on `/tmp/og_boot_claimed`.
   - Rule A: Two consecutive cold boots with no SD card in Slot 1 (`media_check`) automatically unlink `/setting/opengated` without touching `/usr`.
   - Rule B: Two crashes within 60 s trigger auto-removal.
   - Rule C/E: Emergency `og_remove_self()` unlinks `/setting/opengated` and counters cleanly.
5. **Self-contained stock uninstaller:**
   - `libJit_*_uninstall.so` embeds the exact factory `startBTCore.sh` bytes and SHA-256 (`og_bt_stock.h`), restoring 100% stock `/usr/bin/startBTCore.sh` in-place even after a camera Settings Reset wipes `/setting`.
6. **Offline verification, `< 65,520 B` helper cap, & typed flash confirmation:**
   - Every `libJit_*.so` helper is built freestanding AArch64 and verified strictly `<= 65,520 B`.
   - `install` requires `--go` plus typed confirmation (`FLASH FX3` or `FLASH ZVE1`).

---

## Camera-Specific Notes

### FX3 (`7.02`)
- Stock `startBTCore.sh`: `503 B` (`btproperty.elf` daemon loop).
- `OG_HAS_DMMWB = 0`: Stock raw write buffer already fits `2848`-row open-gate frames.
- `OG_HAS_PLAYBACK = 1`: Includes `avdec32_fx3_v2` `get_aspect_ratio` fix for in-camera 3:2 playback.
- Default toggle button: `C1` (`OG_KEY_TOGGLE = 0x66`). Hold `C1` (with `InfraInput` active) to toggle Open Gate <-> Off; rear tally LEDs blink on toggle (`OG_TALLY_LEDS = {0x6a, 0x83, 0x67, 0xd2}`).

### ZV-E1 (`2.02`)
- Stock `startBTCore.sh`: `1,475 B` (`bsa_server` launcher).
- `OG_HAS_DMMWB = 1`: Stock ZV-E1 raw write buffer (`10,325,504 B`) causes a `CAM_VD_SEQUENCE` abort in open gate unless enlarged to `26,214,400 B` (`0x02580150`) before entering movie mode. `opengated` checks DMM unit objects (`DMM_BUSY_KEY = 0x57f`, checking the parent `+2` `divided` bit) before resizing and only shrinks back on toggle-off when free.
- `OG_HAS_PLAYBACK = 0`: ZV-E1 playback fix is not included; recordings are native `3840x2560` MP4s (`ogfile2560_hs_s_zv_v2`).
- Toggle button check required: `OG_KEY_TOGGLE` defaults to `0x66`. Run `probe` live first while holding your button (`C1` / Trash / etc.) to inspect captured `InfraInput` offsets/bits in `/tmp_wbshd/opengated_probe.txt`.

---

## Live Hardware Validation Status

| Target | Firmware | Status | Verified Coverage |
|---|---|---|---|
| **ZV-E1** | **`2.02` (NTSC 60 Hz)** | ✅ **Live Hardware-Verified (2026-12-10)** | `compat` (`COMPAT=YES`, `60/60` guards, `552` stock sites `READY`, `l5_records` `NTSC (60 Hz)` `rc=0`, `dmmwb` `state=stock(10MB) busy=0`) -> `probe` (`OUTCOME: PROBE_DONE`, `7_grm_osd` resolved, `8_toggle_key: key=0x66 count=1`) -> `ramtest` (`OUTCOME: RAMTEST_LAUNCHED`, `C1` `0x66` 1.5s hold toggle ON/OFF with tally blink + OSD pill, `3840x2560` `SAR 1:1 / DAR 3:2` XAVC S-I 10-bit 4:2:2 `23.98p` @ `228.9 Mbps` with Sony `rtmd` gyro track intact, clean 10s battery-pull revert via post-pull `status_check`) -> `install` (`LIVE_SELFCHECK_GATE: PASS` `SELF_CHECK_PASS=1`, `/setting/opengated` `40,472 B` SHA-256 `a08170499e800c16a463e1c55e0ee0a1c99b8c73c6331cfee2e10c2ad4f7defc`, exact `1,475 B` in-place `/usr/bin/startBTCore.sh` backed up to `/setting/startBTCore.sh.stock` with final SHA-256 `8e123c140e9502e5d3c77be81ccd9feef03dddf617bfd7169ee47b68aeff3895`, `/usr` remounted RO `rc=0`, `OUTCOME: PERMANENT_INSTALL_DONE`) -> confirmed persistent `C1` Open Gate toggle across full 10s battery-pull cold boot (Bluetooth ON + SD card inserted). |
| **ILME-FX3** | **`7.02`** | 🧪 **Offline-Verified / Awaiting Live HW Test** | `6/6` simulated USB modes + `15/15` USB safety refusals + host Rules A–E tests passed; physical body validation pending. |

---

## Offline Build & Verification

From the `opengate-studio` repository root:

```bash
# 1. List persistent targets and pinned SHA-256 verification status
python3 cli/studio_cli.py persistent --list --json

# 2. Run simulated USB + 15/15 USB safety refusal selftests for every mode
for m in compat probe ramtest status install uninstall; do
  python3 cli/studio_cli.py persistent --body fx3_702 --mode "$m" --selftest --json
  python3 cli/studio_cli.py persistent --body zve1_202 --mode "$m" --selftest --json
done

# Or invoke the standalone wrappers directly:
# python3 persistent/fx3_702/run_deploy_fx3.py "$m" --selftest
# python3 persistent/zve1_202/run_deploy_zve1.py "$m" --selftest

# 3. Optional (requires offline unpacked firmwares + ziglang): regenerate & rebuild
# python3 persistent/tools/build_target.py --all
```

---

## Safe Live Hardware Validation Order

**Prerequisite:** Camera in Stills mode, battery >= 50%, USB Mass Storage / Service Mode connection, official `USB` cable. Never unplug during a flash operation. On macOS, the `.command` launchers prompt for `sudo` to detach Apple's Mass Storage driver (and restore `sessions/persistent/` ownership afterward); on ZV-E1, test Open Gate in **23.98p** (NTSC) or **25p** (PAL) only since `ogfile2560_hs_s_zv_v2` does not patch 29.97p.

1. **`compat_check`** (read-only, 0 writes): Confirms live memory/firmware guards, L5 records, and (on ZV-E1) DMM records match offline expectations (`VERDICT` / `OUTCOME: COMPAT_DONE`).
2. **`probe`** (read-only, 0 writes): Dumps live pointer chains and runs a 4-second `InfraInput` capture to confirm the toggle keycode/mask (`OUTCOME: PROBE_DONE`).
3. **`ram_test`** (volatile `/tmp_wbshd` tmpfs only, 0 flash writes): Launches `/tmp_wbshd/opengated --ram-test` live. Test toggling Open Gate <-> Off, switching to Movie mode, recording a test clip, and pulling the battery to verify full volatile revert (`OUTCOME: RAMTEST_LAUNCHED`).
4. **`install`** (persistent, requires **Bluetooth ON** + `--go` + typed confirmation `FLASH FX3` / `FLASH ZVE1`):
   - Make sure **Network -> Bluetooth -> Bluetooth Function -> On** is enabled so `startBTCore.sh` executes on cold boot.
   - Run `./persistent/zve1_202/install.command` (or `python3 cli/studio_cli.py persistent --body zve1_202 --mode install --go`).
   - Once `OUTCOME: PERMANENT_INSTALL_DONE` appears, pull the battery for 10 seconds to test cold-boot startup.
5. **`status_check`** / **`uninstall`**:
   - Use `status_check` any time to read `/tmp_wbshd/opengated_status.txt`, `/tmp/og_boot_trace`, and flash state without writing.
   - Use `uninstall` to restore 100% factory-stock `/usr/bin/startBTCore.sh` in-place and remove `/setting/opengated`.

### Field Notes
- **macOS 15 (`Sequoia`) USB takeover:** Run the `.command` launchers directly from `Terminal.app` (not non-interactive `osascript`) so macOS prompts for *Removable Volumes* TCC permission (`System Settings > Privacy & Security > Files & Folders`). Prefer a direct USB-C port over USB hubs if the camera displays *"Check the connected device"*.
- **Warm power-switch resume:** `--ram-test` skips `read_boot_time()` warm-resume detection, so flipping the camera power switch OFF -> ON during a volatile RAM test leaves `opengated` thinking it is still in 3:2 (requiring two `C1` holds to toggle back to 3:2). Persistent mode (`!g_ram_test`) automatically detects warm resume and resets its tracked state to `16:9`, so the first `C1` hold immediately activates `OPEN GATE 3:2`.

### Emergency Stock Auto-Recovery (Rules A–B)
If you ever need to disable the persistent daemon without a USB cable:
- **Remove all SD cards** and perform **2 consecutive cold boots** (battery out 10s, boot until idle, power off, repeat). Rule A in `og_safety.c` detects 2 no-card boots and automatically removes `/setting/opengated`.

---

## Attribution & License

Licensed under the **GNU General Public License v3.0** (`LICENSE`). See `NOTICE` for upstream credits to `ImweBa/fx3a-open-gate`, `ArcaneLantern/fx3-open-gate-test`, `ArcaneLantern/zve1-open-gate-test`, and `Sony-PMCA-RE`.
