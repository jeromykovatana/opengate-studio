#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Offline cross-build of the ZV-E1 RAM-only canvas prototype (not a release kit).
set -euo pipefail

SRC="$(cd "$(dirname "$0")" && pwd)"
STUDIO="$(cd "$SRC/../.." && pwd)"
WS="$(cd "$STUDIO/.." && pwd)"
ROOT_FS="${ZVE1_ROOT_FS:-$WS/firmwares/zve1/extracted/nflasha7_root}"
USR_FS="${ZVE1_USR_FS:-$WS/firmwares/zve1/extracted/nflasha15_usr}"
OUT="${PILOT_CANVAS_OUT:-$STUDIO/build/pilot/pilot_canvas.so}"
ZIG_PYTHON="${ZIG_PYTHON:-$WS/.venv/bin/python}"
MOD="$SRC/modules/pilot_canvas"
TMP="$(mktemp -d /tmp/zve1-canvas.XXXXXX)"
trap 'rm -rf "$TMP"' EXIT

for required in "$ROOT_FS/lib/libc.so.6" "$ROOT_FS/lib/libdl.so.2" \
                "$ROOT_FS/lib/libpthread.so.0" "$USR_FS/lib/libgcc_s.so.1"; do
  [ -e "$required" ] || { echo "Missing target runtime library: $required" >&2; exit 1; }
done

SOURCES=(
  pilot_canvas.c canvas_core.c canvas_text.c canvas_panel.c
  canvas_cp_sensors.c opd_discovery.c canvas_scope_widget.c
  canvas_focal_widget.c canvas_status_widget.c
)
mkdir -p "$(dirname "$OUT")"
OBJECTS=()
for source in "${SOURCES[@]}"; do
  object="$TMP/${source%.c}.o"
  "$ZIG_PYTHON" -m ziglang cc -target aarch64-linux-gnu \
    -std=gnu11 -O2 -mno-outline-atomics \
    -fPIC -fvisibility=hidden -fno-stack-protector \
    -Wall -Wextra -Werror -I"$SRC/patch" -I"$SRC/sdk" \
    -I"$SRC/modules/menu_ui" -I"$MOD" \
    -c "$MOD/$source" -o "$object"
  OBJECTS+=("$object")
done

"$ZIG_PYTHON" -m ziglang cc -target aarch64-linux-gnu \
  -shared -nostdlib -Wl,-soname,pilot_canvas.so \
  -Wl,--no-undefined -Wl,--no-as-needed -Wl,--build-id=none \
  -L"$ROOT_FS/lib" -L"$USR_FS/lib" \
  -o "$OUT" "${OBJECTS[@]}" \
  -l:libpthread.so.0 -l:libdl.so.2 -l:libc.so.6 -l:libgcc_s.so.1

"$ZIG_PYTHON" -c 'import hashlib, pathlib, sys; p=pathlib.Path(sys.argv[1]); print(f"{p}: {p.stat().st_size} bytes"); print(hashlib.sha256(p.read_bytes()).hexdigest())' "$OUT"
