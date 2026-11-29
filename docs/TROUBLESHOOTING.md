# Troubleshooting: symptom, cause, safe action

If you are unsure what state the camera is in, stop and pull the battery for at least 10 seconds. That returns the camera to stock behaviour and is always safe. Then cold boot and start again.

"My camera forgot open gate after a battery swap" is expected, not a bug: see [PERSISTENCE.md](PERSISTENCE.md).

## 1. Camera not detected, or not enumerated in service mode

**Symptoms:** `libusb sees 0 Sony mass-storage and 0 Sony service devices; exactly one camera is needed.` · `the camera did not come back as a service device within 5 seconds` · `phase_a ended early and service mode (054C:0336) never enumerated within 5 seconds. A 10-second battery pull cold boot is required (a cable replug is not enough)` · the app never gets past the connect step.

**Likely cause:** the camera is not in Mass Storage, is asleep, is on a charge-only cable or a hub, another Sony USB device is attached, or it was not cold-booted after the last run.

**Safe action**

- Power off, pull the battery for at least 10 seconds, re-insert, power on in Stills mode.
- Set `Setup > USB > USB Connection = Mass Storage`. Not PC Remote, not MTP, not Auto.
- Plug directly into the computer. No hub, no dock, no monitor port. Unplug other Sony cameras and card readers.
- On macOS you can check the system view without touching the camera: `python3 cli/studio_cli.py detect-usb-camera --json` (passive `ioreg` read; on Windows and Linux it returns no detection).

**Do not:** replug the cable repeatedly instead of cold-booting; use a hub or a charge-only cable; run two tools against the camera at once.

## 2. macOS `IOUSBMassStorage` error, or the authorization prompt fails

**Symptoms:** `macOS holds the camera with its own mass-storage driver, and taking it over needs admin rights. Run the launchers in the macos folder: they ask for your password` · `macOS did not let go of the camera's mass-storage driver` · the password / Touch ID prompt was dismissed and the run stopped.

**Likely cause:** macOS binds its own `IOUSBMassStorage` driver to a Sony camera in Mass Storage mode, and only root can detach it. Live runs are supposed to go through the app or the `macos/` launchers, which ask for the one admin approval and release the driver.

**Safe action**

- Close Finder windows, Photos, Image Capture, and any app that mounts the camera.
- Start from `OpenGate Studio.app`, or from Terminal with `./macos/run_live_terminal.sh express-apply --body zve1_202 --packs mp4_3x2,screen_3x2`.
- Approve the single administrator prompt. If it was dismissed, unplug the camera, reconnect, and start again.
- If macOS still will not let go, cold boot the camera (battery out at least 10 seconds) and retry.

**Do not:** wrap `cli/studio_cli.py` in `sudo` by hand (the launchers set the session ownership and environment the run needs); disable SIP or Gatekeeper to "fix" USB; run the in-app flow and a terminal flow at the same time.

## 3. Windows: libusb / WinUSB / Zadig problems

**Symptoms:** `EXPECTED on a first run: the camera is in service mode (054C:0336) but that device has no libusb driver yet.` · pyusb cannot open the service device with a driver error.

**Likely cause:** the Windows driver on the service device is missing or wrong. `WinUSB` on service mode `054C:0336` is the supported setup. `libusb-win32` does not work there: pyusb's `libusb1` backend cannot use the `libusb0` driver on that interface. For Mass Storage `054C:0D95`, the README FAQ lists either `libusb-win32` or `WinUSB` as acceptable.

**Safe action**

1. Leave the camera connected and on in Mass Storage mode.
2. In Zadig enable **Options > List All Devices**, select `Sony USB Device (054C:0336)`, choose **WinUSB**, click **Replace Driver**.
3. Cold boot the camera, then run the command again.

**Do not:** install `libusb-win32` on `054C:0336` (that is the usual failure); run Zadig during a live run; bind a driver to an unrelated device; expect the macOS or Android app on Windows — the Windows path is CLI-only.

## 4. Apply aborted mid-run, or the camera shows a black or frozen frame

**Symptoms:** the run stops partway with an error, or the progress display never finishes; the camera LCD goes black or stops updating; a later session file reports `left_behind: true`.

**Likely cause:** a USB dropout, a sleep wake, a power-switch change, a camera crash during the write, or the helper failing to load. The express run walks the 5-gate preflight and stops rather than keep writing when anything looks wrong, so an abort is a safe outcome, not a partial patch you can resume.

**Safe action**

- If the tool is still running, use its cancel control and let it exit. Do not yank the cable mid-write.
- If the camera is black or frozen and the tool is not responding, power off and pull the battery for at least 10 seconds.
- Cold boot. Confirm stock behaviour: 16:9 preview and a normal 16:9 recording.
- Check the last run with `python3 cli/studio_cli.py latest-session --body zve1_202 --json`, then start a fresh apply from a clean cold boot.

**Do not:** run apply again in the same power session (the preflight will refuse a mixed state); unplug the cable while the helper is being written and loaded; press buttons to "wake" a frozen camera.

## 5. "16:9 picture letterboxed inside a 3:2 frame"

**Symptoms:** a clip recorded while open gate was supposedly applied looks like a 16:9 image sitting inside a 3:2 frame; the LCD may still show a 3:2 preview; a fresh preflight returns `VERDICT NOT READY` / `mixed_powerswitch`.

**Likely cause:** the camera is in `mixed_powerswitch`: coprocessor RAM was reset to 16:9 (by a sleep wake, a warm power switch, or an SD hot-swap) while the main-processor encoder patches are still applied at 3840x2560.

**Safe action**

- Stop recording. Do not shoot a client take in this state.
- Get to a known state the reliable way: `express-putback` (or **Restore Stock RAM** in the app), or pull the battery for at least 10 seconds.
- Cold boot, confirm stock 16:9 preview and a short 16:9 recording.
- Re-apply from the cold boot and wait for `VERDICT READY (stock preflight)` before recording.

**Do not:** change the aspect-ratio menu, LCD setting, or frame rate to "fix" it; apply the patches again on top of the mixed state; keep recording because the preview looks right.

## 6. FX3 in-camera playback freeze

**Symptoms:** playing an open-gate clip on an FX3 on firmware 7.02 shows `"Unable to display"`; pressing play again, or trying another clip, freezes the camera until the battery is pulled.

**Likely cause:** a known FX3 7.02 playback limitation with the open-gate path. The optional `fx3_playback` pack exists for it and is untested on hardware.

**Safe action:** never retry. The README rule is: do not play back clips on FX3 unless explicitly testing optional `fx3_playback` (`P29`/`P30`, untested on hardware — test 1 normal 16:9 clip first, then 1 open-gate clip, and never retry if it errors). Power off, pull the battery for at least 10 seconds, and copy the clip on a computer instead.

**Do not:** press play a second time to "see if it happens again"; remove the card while the camera is frozen (battery first); enable `fx3_playback` on a production camera without the one-clip-then-open-gate test.

## 7. Leftover helper after a cut-off session

**Symptoms:** the app or terminal warns that a library from an earlier session is still on the service partition; the session JSON has `library_on_camera_after: true` or `left_behind: true`.

**Likely cause:** a run was cut off between writing `/tmp/jiritsu/libJit.so` and deleting it, or the delete itself failed. The file is on a flash partition, so a power loss does not remove it. It is not executed at cold boot.

**Safe action**

- Cold boot (battery out at least 10 seconds), Stills mode, Mass Storage.
- Just run `express-apply` again: a known toolkit leftover is found by SHA-256 and deleted before the run continues; a foreign file still stops the run and is left alone.
- To remove it without applying, use the step runner. `--remove-only` is a flag of `cli/studio_step_run.py`, not a `studio_cli.py` subcommand:

  ```
  python3 cli/studio_step_run.py --body a7s3_501 --remove-only check --go --firmware-shown 5.01
  ```

  Use your body and the firmware shown in the camera menu. The positional step id (`check`) is still required by the parser, and `--remove-only` sends no library — it deletes the known file and confirms it is gone. For an earlier build with a hash the tool does not know, add `--remove-library <SHA256>`.
- A battery pull alone does not delete the file; it only guarantees the camera is behaving as stock.

**Do not:** put your own `.so` at that path or overwrite the file from a file browser; use a third-party service-mode tool on files you do not recognise; assume the next boot clears it.

## 8. macOS Gatekeeper or quarantine blocks the downloaded app

**Symptoms:** `"OpenGate Studio.app" cannot be opened because the developer cannot be verified.` · `"OpenGate Studio.app" is damaged and can't be opened.`

**Likely cause:** the app is ad-hoc signed, and a downloaded zip carries the macOS quarantine attribute. This is not corruption.

**Safe action:** right-click the app and choose **Open**, then confirm; or clear the attribute once with `xattr -dr com.apple.quarantine "OpenGate Studio.app"`. `./setup_and_open_mac.command` clears it when it opens the app.

**Do not:** run `sudo spctl --master-disable`, disable SIP, or turn Gatekeeper off system-wide; apply these workarounds to a zip you did not get from the project release page.

## 9. First run fails because `python3` or `.venv` is missing

**Symptoms:** `ERROR: Python 3.9+ not found. Install Python 3 or run: xcode-select --install` · `ERROR: Python 3 environment missing. Run setup_and_open_mac.command first.` · a later failure such as `ModuleNotFoundError: No module named 'usb'`.

**Likely cause:** macOS does not ship a usable Python 3 without the Command Line Tools, and the release zip does not include the `.venv`. The live launchers fall back to the system `python3` when `.venv` is missing, so a run can start and then fail on the `pyusb` import.

**Safe action:** install Python 3.9+ (`xcode-select --install` is enough on most Macs), then run `./setup_and_open_mac.command` from the repository root. It creates `.venv`, installs the pinned dependencies with hashes, verifies the kit pins, builds the app if Swift is present, clears quarantine, and opens it. Confirm with `.venv/bin/python cli/studio_cli.py verify-pins --json`.

**Do not:** `pip install` into the system Python or use `--break-system-packages`; look for a one-click installer (there is none — `setup_and_open_mac.command` is the supported setup path); install unpinned `pyusb` or `pycryptodomex`.

## 10. Clip imports as 16:9, or Gyroflow says there is no gyro

**Symptoms:** an NLE reads the clip as 3840x2160; `check-clip` reports `crop_geometry`, or the M01 XML says `aspectRatio="16:9"`; Gyroflow or Catalyst Browse finds no `rtmd` gyro track.

**Likely cause:** the `mp4_3x2` pack was never applied or was lost to a mixed state, or the file was re-muxed with `ffmpeg`, which drops Sony's `rtmd` timed metadata. A proxy that replaced the original has the same effect.

**Safe action**

1. Inspect read-only: `python3 cli/studio_cli.py check-clip /path/C0001.MP4 --xml /path/C0001M01.XML --json`.
2. Ask the gyro question: `python3 cli/studio_cli.py gyro-diagnose /path/C0001.MP4 --xml /path/C0001M01.XML --json`.
3. If only the container or trailing NRT XML is wrong, write a repaired copy (the original is not modified): `python3 cli/studio_cli.py repair-nrt-xml /path/C0001.MP4 --out /path/C0001_fixed.MP4 --out-xml /path/C0001_fixedM01.XML --json`.
4. If `rtmd` is missing, no repair tool can rebuild it — use the untouched card original.
5. If the camera writes 16:9 on a fresh clip, re-apply `mp4_3x2` from a cold boot before shooting again.

**Do not:** run `ffmpeg -c copy` or a transcode on originals before Gyroflow or Catalyst; delete the `M01.XML` sidecar or rename the clip; import proxies over originals and then expect the metadata to survive.

## 11. The camera does not remember open gate after a battery swap

**Expected.** This is the design: the patch lives in volatile RAM, a battery pull restores stock, and you re-apply.

**Safe action:** cold boot (Stills, Mass Storage), re-apply with the app, the Android companion, the CoreS3, or `express-apply`, and read [PERSISTENCE.md](PERSISTENCE.md) before assuming something is broken.

**Do not:** look for a persistence setting in the camera or the app (there is none); leave a helper on the camera on purpose to make it "stick" — it is not executed at boot and it is the exact state this project avoids.

## 12. Before you open an issue

Collect these first:

- Body and the firmware version **shown in the camera menu** (for example `a7S III 5.01`).
- App version: release tag, or the APK filename on Android.
- Kit integrity: `python3 cli/studio_cli.py verify-pins --body a7s3_501 --json`.
- Last session: `python3 cli/studio_cli.py latest-session --body a7s3_501 --json`, plus the session folder if asked.
- A field report if you can: `python3 cli/studio_cli.py build-report --body a7s3_501 --clips-dir /path/to/test_clips --json`.
- For a clip problem: the untouched `.MP4` + `M01.XML`, and the output of `check-clip` and `gyro-diagnose`.
- Exactly what you did, the exact error text or screenshot, the computer OS version, and whether a hub or adapter was involved.
- Whether the camera was cold-booted, slept, power-switched, or had a card swapped since the apply.

Do not upload decrypted firmware, `BODYDATA.DAT`, Sony shared objects, or other proprietary binaries. The field-test template is `.github/ISSUE_TEMPLATE/field-test-report.yml`.

## See also

- [PERSISTENCE.md](PERSISTENCE.md) — what survives a battery pull and why.
- [SAFETY_AND_CLEANROOM.md](SAFETY_AND_CLEANROOM.md) — the 5-gate protocol and the exact safety claims.
- [OFFICE_CAMERA_TEST_GUIDE.md](OFFICE_CAMERA_TEST_GUIDE.md) — full first-run and field-test procedure.
- [GYRO_WORKFLOW.md](GYRO_WORKFLOW.md) — Gyroflow and Catalyst setup in detail.
- [SUPPORT_MATRIX.md](SUPPORT_MATRIX.md) — which body, firmware, frame rate, and pack are proven.
