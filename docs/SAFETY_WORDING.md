# Safety wording: the "zero flash writes" correction

This is a correction note, not an edit. It quotes every location that currently claims zero flash writes, says why the sentence is wrong, and gives a drop-in replacement. Apply the replacements separately; this page does not modify the files it quotes.

The accurate fact comes from the project's own transport code, `transport/camera_tests/CT6_memory_read_check/ct6_level1_run.py` lines 1-7: a run "writes one file, `/tmp/jiritsu/libJit.so`, on the service partition `nflasha6` (flash), and removes it again". The helper is then loaded once during the session. So a flash write does happen, it is transient, and it is verified deleted.

## What is actually true

No persistent writes: no camera setting, no `boot0`/`boot1`, no `BK4`/`BACKUP.BIN`, no firmware image, and no boot area is ever written. Every run writes exactly one transient helper file to the service partition (`/tmp/jiritsu/libJit.so` on `nflasha6`, which is flash), deletes it, and reads the path back to confirm it is gone. A cut-off run can leave the file behind; it is not executed at cold boot, and the next run removes its own known leftover. A failed delete is detected and reported (`library_on_camera_after` / `left_behind`). A battery pull restores stock firmware behaviour. Flash wear is non-zero.

**Why a file write is persistent even though a patch is not.** `/tmp/jiritsu` is a mount of the service partition `nflasha6`, so files written there land on camera flash and survive a power loss. `/etc` is a separate persistent partition, also mounted from camera flash; that is where upstream's `sdboot-loader` puts its `/etc/ld.so.preload` hook (this project does not write `/etc`). The patch targets are the other kind of storage: the running copy of `av-cam.bin`, the loaded `libmpr.so`, and coprocessor RAM are volatile and are not re-read from flash at boot.

## Locations that overclaim

Line numbers are from the current worktree. README line numbers may shift because the file is being edited; the quoted sentence is the reliable identifier.

**1. `README.md:37` (warning block)**
> **Zero bytes** are written to eMMC flash (`nflasha*`), `boot0`/`boot1`, or `BK4` settings.

Why it is wrong: the helper is written to `/tmp/jiritsu/libJit.so` on `nflasha6`, a flash partition, before it is deleted.
Replace with: **No persistent writes (`persistent_writes: false`):** patches run in volatile camera RAM. The only flash write is one transient helper file (`/tmp/jiritsu/libJit.so` on the service partition `nflasha6`) that is deleted and read back to confirm it is gone. **Pulling the battery for >= 10 seconds restores stock firmware behaviour.**

**2. `README.md:231` (5-gate diagram, node G3)**
> `(/tmp/jiritsu/ · 0 flash writes · 0 replugs)`

Why it is wrong: "0 flash writes" is literally false, and the diagram is the most-quoted safety summary in the README.
Replace with: `(/tmp/jiritsu/ · no persistent writes · 0 replugs)`

**3. `README.md:252` (FAQ: "Can this brick my camera or void my warranty?")**
> Nothing is written to `nflasha*` eMMC flash partitions, bootloaders, or persistent `BK4` settings, and no firmware files are modified or flashed.

Why it is wrong: a transient file is written to `nflasha6` during the run. This sentence is otherwise careful, so it only needs the qualifier.
Replace with: Nothing persistent is written: no settings, no `boot0`/`boot1`, no `BK4`/`BACKUP.BIN`, and no firmware file. The only flash write in a run is one transient helper file (`/tmp/jiritsu/libJit.so` on `nflasha6`) that is deleted and verified gone before the session ends.

**4. `docs/SAFETY_AND_CLEANROOM.md:6-7` (Hard Safety Guardrails)**
> Every helper library in `kits/` runs strictly inside `/tmp/jiritsu/` during an active USB service session ...

> - **Zero flash writes:** Nothing in this repository writes to `nflasha*` eMMC partitions, `boot0`/`boot1`, or `BK4` / `BACKUP.BIN` persistent settings containers.

Why it is wrong: `/tmp/jiritsu` is a mount of the flash partition `nflasha6`, so "runs strictly inside `/tmp/jiritsu/`" and "zero flash writes" cannot both be true as written.
Replace with: Every helper library in `kits/` is uploaded to `/tmp/jiritsu/` and executes from camera RAM during an active USB service session; it modifies volatile RAM only (`/proc/self/mem` in `libmpr.so` / `appFw.so` `PT_LOAD[0]`, `/dev/mem` for `av-cam.bin`, or coprocessor RAM for `cpapp-b.bin` / `DmmCfg.bin`). **No persistent writes:** no settings, boot area, or firmware image is written. The one flash write is the transient helper at `/tmp/jiritsu/libJit.so` on `nflasha6`, which is deleted and read-back verified; a failed delete is reported (`left_behind`) and cleared by the next run or by `--remove-only`.

**5. `docs/OFFICE_CAMERA_TEST_GUIDE.md:5` (safety box)**
> Nothing is written to `nflasha*` flash, `boot0`/`boot1`, or `BK4` settings.

Why it is wrong: same reason; the field guide is the first safety text a new tester reads.
Replace with: No persistent writes: nothing is written to `boot0`/`boot1`, `BK4`/`BACKUP.BIN`, or a firmware image. The only flash write is one transient helper file on the service partition (`/tmp/jiritsu/libJit.so` on `nflasha6`), deleted and read-back verified at the end of each run.

**6. `docs/PRESSURE_TEST_AND_REPORT_GUIDE.md:7` (safety box)**
> Zero bytes touch `nflasha*` eMMC flash, `boot0`/`boot1`, or `BK4` settings.

Why it is wrong: same reason.
Replace with: No persistent writes to `nflasha*`, `boot0`/`boot1`, or `BK4` settings; the only flash write is the transient helper file at `/tmp/jiritsu/libJit.so` on `nflasha6`, deleted and read-back verified.

**7. `macos/OpenGateStudio/Sources/OpenGateStudio/LegalNoticeSheetView.swift:36` (in-app legal sheet)**
> Patches execute strictly in volatile camera RAM (/tmp/jiritsu/) with zero writes to eMMC flash (nflasha*), bootloaders, or persistent settings.

Why it is wrong: same reason, and it is the text a user accepts in the app. This is a Swift source string; fixing it needs a rebuild. The bundle under `macos/OpenGateStudio/dist/Open Gate Studio.app` is built from this source, so the fixed string ships with the next build.
Replace with: Patches execute from volatile camera RAM (/tmp/jiritsu/). No settings, bootloader, or firmware file is written; the only flash write is one transient helper file that is deleted and verified gone. Pulling the camera battery for >= 10 seconds restores factory RAM state.

Outside this repository, `opengate-cores3/README.md:3` ("zero flash writes on camera") and `opengate-cores3/README.md:40` ("Zero writes to `nflasha*`, bootloaders, or `BK4`/`BACKUP.BIN`") carry the same claim and need the same qualifier if the CoreS3 project is kept in step.

## Locations that are accurate and should be kept

- `THIRD_PARTY_NOTICES.md:11` — "All runtime helpers execute strictly in volatile camera RAM (`/tmp/jiritsu/`)". This describes execution and does not claim zero writes. Keep.
- `THIRD_PARTY_NOTICES.md:27` — the non-authorized-service-mode and sole-risk paragraph. Keep.
- `docs/CONFORMANCE_CHECKLIST.md:12` — "Zero persistent writes to `nflasha*`, `boot0`/`boot1`, or `BK4`." The word "persistent" makes it true. Keep, and keep the qualifier in every reuse.
- `docs/SAFETY_AND_CLEANROOM.md:10-16` — the 5-gate protocol text. Keep; only the line 6-7 claim needs the fix above.
- `README.md:9` — "in volatile camera RAM" in the hero line. Keep.
- Maintainer workspace `docs/CXD90045_A7C_ZVE10_FEASIBILITY.md:111` — "writes zero bytes to camera memory" about a read-only helper. Keep; it is a helper-level property, not a claim about the tool's file upload.
- Maintainer workspace `docs/features/*.md` safety headers already use `persistent_writes: false` and say "no persistent writes", which is accurate. Keep.
- `src/wildcard_ram/wildcard_reloc_check.py:12` — "Zero pwrite64 syscalls ... and zero flash paths" is a check on a specific helper. Keep.
- `docs/PERSISTENCE_FINDINGS_2026_11_29.md:109` (maintainer workspace) — already says not to claim zero flash writes. Keep; it is the source for this note.
- `research/ecosystem-review-20261129/REPO_AUDIT.md` section 3.3 item 1 and section 7 item 2 (maintainer workspace) — the diagnosis and the fix instruction. Keep.

## Notes for whoever applies this

- Grep sweep used: `grep -rn "zero flash\|0 flash\|zero bytes\|never writes\|volatile camera RAM" --include="*.md" --include="*.py" --include="*.swift" --include="*.kt" .` (excluding `.venv`). Every meaningful hit in this repository is listed above. The remaining hits are false positives: "zero bytes" / "all zero" / "non-zero bytes" in `transport/camera_tests/CT6_memory_read_check/ct6_level1_run.py` and `src/wildcard_ram/` describe data contents (zero-filled record areas, guard bytes), not flash writes, and need no change.
- Do not weaken `persistent_writes: false` in the manifests and do not drop "battery pull restores stock". Both are true; they are claims about persistence, not about flash wear.
- The warranty and non-affiliation text around these sentences is accurate and should not change.
- If in doubt, reuse the five lines below rather than inventing a new phrasing.

## Approved wording (paste-ready)

```
No persistent writes: no setting, firmware image, boot area, or settings container is written, and a battery pull restores stock firmware behaviour.
The only flash write is one transient helper file, /tmp/jiritsu/libJit.so on the service partition nflasha6, deleted and read back to confirm it is gone.
A failed delete is reported (left_behind) and the next run removes its own known leftover; --remove-only removes it on demand.
A cut-off session can leave that file on the partition; it is not executed at cold boot and does not change camera behaviour.
Entering USB service mode is not authorized by Sony, is at your own risk, and may affect warranty coverage.
```
