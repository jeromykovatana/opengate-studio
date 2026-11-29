# Persistence: what survives a battery pull

This page is about the camera, not the app. It answers one question: after I stop feeding the camera patches, what is still there?

## The short answer

The open-gate patches live in volatile camera RAM. A host writes a small helper file during a live USB service session, the camera loads it and runs it once, and the helper patches memory. Turn the camera off and pull the battery for 10 seconds, and the camera is back to stock firmware behaviour. No menu setting, no file on the card, and no firmware install keeps open gate on across a power cycle. This project does not offer such a thing.

One part of the mechanism does touch flash, and it is worth knowing about. Every run writes a single helper file, `/tmp/jiritsu/libJit.so`, to the service partition (`nflasha6`, which is a flash partition). The camera's own file-write command then copies and loads it for that session. At the end of the step the tool deletes the file and reads the path back to confirm it is gone. A cut-off run can leave the file behind; it is inert at cold boot, and the next run removes its own known leftover. This is the only flash write in the project. The exact wording and the reason for it are in [SAFETY_WORDING.md](SAFETY_WORDING.md).

"What is volatile" here means the patch targets: the running copy of `av-cam.bin`, the loaded `libmpr.so`, coprocessor RAM for `cpapp-b.bin` / `DmmCfg.bin`, and the loaded helper code itself. None of that is read from flash at the next boot. Boot reads flash, sees Sony's unmodified components, and starts stock.

## What survives what

| Thing | Where it lives | Survives power off / battery pull? | Notes |
|---|---|---|---|
| Open-gate RAM patches | Volatile RAM: `av-cam.bin`, `libmpr.so`, `cpapp-b.bin` / `DmmCfg.bin`, helper code in `/tmp/jiritsu/` | No | Gone at power off. A warm power-switch flip or a sleep wake can reset part of it while the rest stays, which is the mixed state described below. |
| The transient helper file | `/tmp/jiritsu/libJit.so` on `nflasha6` (flash) | The file yes, execution no | Deleted at the end of every step and read back to confirm it is gone. A leftover is not executed at boot. The next run deletes its own known leftover; a failed delete is reported. |
| Camera settings | The camera's own settings storage | Yes | Not written by this tool. USB mode, Power Save, frame rate, file numbering, and picture profiles stay as you set them. |
| Firmware | `appFw.so` and other `nflasha*` images, `boot0`/`boot1`, `BK4` / `BACKUP.BIN` | Yes | Never written, patched, or flashed by this project. |
| SD / CFexpress card | Your card, Slot 1 | Unchanged | Nothing is copied to or erased from the card. It only makes the camera enumerate as USB Mass Storage during a live session. |
| Session records and reports | Your computer, `sessions/` and report folders | Yes | These are host files; a camera battery pull does not affect them. |

If a row says "No", that is the whole persistence answer. Re-applying is the workflow, not recovery from a bug.

## Keeping it alive for a shoot

You do not need persistence for a shooting block. You need the camera to stay on and the RAM to stay intact:

- **Power the camera so it does not switch off mid-block.** Use a dummy battery or USB-C power. A camera that sleeps, powers off, or loses its battery needs a re-apply.
- **Turn sleep off.** Set `Setup > Power Setting Option > Power Save Start Time = Off`, and `Power Save by Monitor = Off` where the body has it (ZV-E1, a7S III). A sleep wake can reset coprocessor RAM back to 16:9 while the encoder patches stay in place.
- **Do not flip the power switch.** A warm power-switch cycle on ZV-E1 2.02 and a7S III 5.01 can leave the camera half-patched (`mixed_powerswitch`). If you need to power cycle, pull the battery for at least 10 seconds and cold boot.
- **Do not hot-swap SD or CFexpress cards.** Opening the card door while patches are loaded can reset coprocessor RAM the same way. If you must swap, power off, pull the battery for at least 10 seconds, swap, cold boot, then re-apply.
- **Do not unplug the USB cable while a run is in progress.** Wait for `SAFE TO UNPLUG USB-C`.

**How to spot a mixed state.** The LCD can still show a 3:2 preview while recordings come out as a 16:9 image letterboxed inside a 3:2 frame. That combination is the classic `mixed_powerswitch` state after a sleep wake, a warm power switch, or an SD hot-swap. Treat it as a failed apply: stop recording, cold boot, and re-apply. A read-only preflight returns `VERDICT NOT READY` in this state, which is the safe way to catch it before you roll.

**A two-minute pre-roll check:** preview is 3:2, `Power Save Start Time = Off`, battery or USB-C power connected, card in Slot 1 and not touched since the apply, and the last run ended with `SAFE TO UNPLUG USB-C`. If any of those is wrong, re-apply before the first take.

## How to re-apply

Prerequisites for every path: cold boot (battery out for at least 10 seconds), power on in Stills mode, `USB Connection = Mass Storage`, Power Save off, and shoot at 24p / 25p / 30p only while applied.

| Path | How |
|---|---|
| macOS app | Open `OpenGate Studio.app`, go to the **Camera** workspace, click **Apply Open-Gate (3:2)**, approve the single admin / Touch ID prompt, wait for `SAFE TO UNPLUG USB-C`. **Restore Stock RAM** in the same workspace runs `express-putback`. |
| Android | Open `OpenGate Field Companion`, connect the camera over USB-C OTG, tap **Safe Daily 3:2**. |
| CoreS3 | On the CoreS3, tap **PRESET**, choose **SAFE 3:2** (or **UNIFIED 3:2**), tap the **APPLY ...** button and confirm. `RESTORE` puts stock back. |
| Terminal, macOS | `./macos/run_live_terminal.sh express-apply --body zve1_202 --packs mp4_3x2,screen_3x2` (use your body and packs). `./macos/run_live_terminal.sh express-putback --body zve1_202` restores stock. |
| CLI, any OS | The live orchestrator is `python3 cli/studio_live_apply.py express-apply --body zve1_202 --packs mp4_3x2,screen_3x2`. `cli/studio_cli.py express-apply` is the offline/mock path by design and refuses `--live-usb`; use it for pin checks and mock runs. |

The `express-*` path performs the preflight, the write, and the read-back in one USB session, so there is no cable replug. If the preflight is not `VERDICT READY (stock preflight)`, nothing is written.

## Checking that it is actually applied

Three cheap checks, in order of how much they prove:

- **Before the take, the read-only gate:** `./macos/run_live_terminal.sh preflight --body zve1_202` (or `Check Camera (Read-Only)` in the app). You want `VERDICT READY (stock preflight)` before recording; a mixed state returns `VERDICT NOT READY`.
- **After an express run, the closing check:** the run's own end-of-session check should report `VERDICT READY (open gate applied)`. If it reports anything else, treat the apply as failed.
- **Look at one clip:** `python3 cli/studio_cli.py check-clip /path/C0001.MP4 --xml /path/C0001M01.XML --expect open-gate --json`. This reads the MP4 container, the XML, and the `rtmd` track; it does not modify anything.

If none of these is available and you are on a shoot, the preview is the weakest signal on its own. A 3:2 preview with 16:9 letterboxed recordings is the mixed state, not a successful apply.

## What we tested, and what we did not

- **Tested by this project:** the helper is written and deleted, the delete is read back, and a failed delete is reported. The preflight rejects a mixed or non-stock state before any write.
- **Tested by a third party:** FireHydrant, an independent Sony reverse-engineering project (`Himpq/FireHydrant`), ran a full power-off test on an a6700 on 2026-10-24. The boot id changed, uptime reset, and a valid probe left behind did not run. FireHydrant publicly retracted its earlier "loads during init" claim.
- **Not yet tested by us:** repeating that cold-boot test on ZV-E1, a7S III, and FX3. It is a read-only experiment, listed as open work, and until it is done the "no autoload" statement rests on FireHydrant's a6700 result plus the mechanism.
- **Runbook for that check:** [PERSISTENCE_TEST_RUNBOOK_2026_11_29.md](../../docs/PERSISTENCE_TEST_RUNBOOK_2026_11_29.md) and the read-only probe `tools/persist_probe.py` in the maintainer workspace. The tool sends no upload and no delete; its guard contains no `SET_FILE2` or `FILE_DELETE2` rule.
- **Never claimed:** that a leftover helper is harmless forever, or that a battery pull deletes it. A battery pull only guarantees the camera is behaving as stock.

## Why we do not offer true persistence

The camera only runs the helper when a host writes it to the fixed path during a live service session. The trigger is a host file write, not a boot-time hook. Writing the file to flash and walking away does not make the camera run it later.

Even if a leftover file did load on some body, it would be the wrong trade. It would mean an unaudited shared object sitting on a flash partition, loaded by the camera's service process at every boot, invisible in the camera UI, and indistinguishable to a reviewer from malware. It would also break the one promise every page here makes: a battery pull returns you to stock. A file on flash is not cleared by a battery pull.

True persistence on this platform means a persistent write that the camera reads at boot — either modifying `appFw.so` (or a similar flash-resident component), or the flash-file hook upstream is experimenting with. Both are different projects with different risks, and both are out of scope here.

## What upstream is trying (not part of this project)

ArcaneLantern's FX2 branch `sdboot-loader` (build `fx2boot_v2`, FX2 1.01, experimental) is upstream's attempt to get a re-apply at power-on without replacing firmware. It is not part of OpenGate Studio and is not supported here. As upstream describes it:

- The hook is `/etc/ld.so.preload`, a persistent file on camera flash. Every program the camera starts at power-on reads it, including the Bluetooth start script.
- It cannot inject into the camera app: `im.elf` is never started, because the firmware restores a frozen memory image of an already-running system. Instead the loader starts a helper process beside the app, reads the app's mappings through `/proc`, and applies the kit's RAM steps through its own library.
- Their test plan's steps 1-2 are RAM-only / read-only. Step 3, `loader_install_open_gate`, writes flash and is what makes re-apply at power-on work; `loader_uninstall` removes it. A battery change does not remove an installed loader.
- Upstream states the risks itself: a damaged `/etc/ld.so.preload` kills every program the camera starts (install writes, verifies, then renames, but recovery is not proven on a camera); a camera with Wi-Fi and Bluetooth off at power-on may start no program, so the hook may never run; and the SD card cannot be the on/off switch because the card is not visible outside the camera application. Only step 1 has ever run on a camera.

So a re-apply at power-on is technically conceivable without modifying firmware, but it is a persistent flash write with an experimental recovery path. Treat it as "watch upstream, do not ship".

## If you need true persistence

Persistent firmware projects exist and some of them are good at what they do. The ones most often named in this ecosystem are:

- **Pilot** (`Himpq/Pilot`) — a modular framework that keeps modules on the SD card and loads them at runtime.
- **Erlla** (`Erlla/sony-a7m4-custom-firmware`) — a modified A7 IV firmware built on the official 6.02 base.
- **leogenot** (`leogenot/sony-a7m4-custom-firmware-open-gate`) — the Open Gate menu item built on top of Erlla's firmware.

They modify flash. Flash writes can brick a camera, void the warranty, and leave no recovery path on bodies where nobody has tested one. They are not covered by this project, not supported here, and not merged into this app. If you want true persistence, read their documentation and accept their risk. Do not ask this project to become one of them.

The honest comparison is this: re-applying from a phone or a CoreS3 takes a few seconds. That is close enough to persistent for a shoot, and it keeps the camera recoverable.

## What to tell people

Short lines you can paste into a comment or a video description:

```
Open gate is not saved in the camera. It is loaded into RAM by the app, and a
battery pull returns the camera to stock. Nothing to undo.
Re-apply from the macOS app, the Android companion, or a CoreS3 in about 10
seconds. Keep the camera awake and do not hot-swap the card mid-shoot.
Do not record if the LCD says 3:2 but the clip looks 16:9 letterboxed inside a
3:2 frame. Cold boot, then re-apply.
The project does not write firmware and does not offer persistence. The one
flash write is a temporary helper file that is deleted and verified gone.
```

## See also

- [TROUBLESHOOTING.md](TROUBLESHOOTING.md) — what to do when something goes wrong on set.
- [SAFETY_AND_CLEANROOM.md](SAFETY_AND_CLEANROOM.md) — the 5-gate safety protocol.
- [SAFETY_WORDING.md](SAFETY_WORDING.md) — the precise flash-write wording and why the old "zero flash writes" line was wrong.
- [OFFICE_CAMERA_TEST_GUIDE.md](OFFICE_CAMERA_TEST_GUIDE.md) — full first-run checklist.
- [CONFORMANCE_CHECKLIST.md](CONFORMANCE_CHECKLIST.md) — how to prove a result.
- [PERSISTENCE_TEST_RUNBOOK_2026_11_29.md](../../docs/PERSISTENCE_TEST_RUNBOOK_2026_11_29.md) — the read-only cold-boot test on ZV-E1 / a7C.
