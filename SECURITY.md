# Security & Hardware Safety Policy

## Volatile RAM Boundary (Default Studio Kits)

All default **OpenGate Studio** kits (`kits/*`, the macOS SwiftUI app, and the Android companion APK) are strictly **volatile RAM modification only** (`persistent_writes: false`):

- No patch writes to eMMC flash (`nflasha*`), bootloaders (`boot0`/`boot1`), or persistent settings (`BK4` / `BACKUP.BIN`).
- Every write helper verifies 16-byte aligned stock guard windows before patching and checks for cross-pack byte collisions.
- Every live run enforces a mandatory read-only preflight (`CT6`) checking `DeviceInfo.xml` and memory identity pages before unlocking `apply`.
- Pulling the camera battery for `>= 10` seconds clears all volatile RAM patches and restores 100% stock firmware.

## Scoped Opt-In Persistent Exception (`persistent/`)

Standalone opt-in V8 persistent tools (`persistent/` and `cli/studio_cli.py persistent`) are isolated from `kits/*` and enforce 6 hard safety gates:

1. **Zero Sony ELF modification & minimal reversible footprint:** Writes only SHA-256-verified `/setting/opengated` (`/setting` vfat) and overwrites `/usr/bin/startBTCore.sh` strictly in-place (`O_WRONLY` + `pwrite` + `fsync` at exact stock byte length: `1,475 B` on ZV-E1 `2.02`, `503 B` on FX3 `7.02`), immediately remounting `/usr` read-only.
2. **Mandatory live RAM-first validation:** `compat`, `probe`, and volatile `ramtest` (`/tmp_wbshd` tmpfs, 0 flash writes) must pass on the physical body before `install`.
3. **Live pre-flash gate:** Installer pins stock `startBTCore.sh` SHA-256 and runs `/setting/opengated --self-check` live before remounting `/usr` RW.
4. **Anti-brick spine (`og_safety.c` Rules A–E):** Single-instance boot claim + 2 consecutive no-card cold boots or 2 crashes within 60 s automatically unlink `/setting/opengated` without touching `/usr`.
5. **Self-contained stock uninstaller:** `uninstall` embeds unmodified factory `startBTCore.sh` bytes and SHA-256 to restore 100% stock in-place even after a Settings Reset wipes `/setting`.
6. **Size cap & typed confirmation:** All USB helpers fit strictly `<= 65,520 B` and `install --go` requires explicit `FLASH ZVE1` / `FLASH FX3` confirmation.

## Reporting a Safety or Security Issue

Please report any of the following immediately:

- Any preflight bypass, mismatched-firmware acceptance, or guard-collision bug.
- Any unexpected write behavior, warm-reset hazard, or UI state mismatch that could allow `apply` on a non-`READY` camera.
- Any clean-room or SHA-256 pin verification bypass.

You can report issues privately via GitHub Security Advisories (if enabled on the repository) or open an issue labeled `bug` without attaching any proprietary Sony files. See [docs/SAFETY_AND_CLEANROOM.md](docs/SAFETY_AND_CLEANROOM.md) for the full 5-gate specification.
