#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Offline cross-build of the /tmp/jiritsu RAM runtime (CP reads only in this prototype).
set -euo pipefail

SRC="$(cd "$(dirname "$0")" && pwd)"
STUDIO="$(cd "$SRC/../.." && pwd)"
WS="$(cd "$STUDIO/.." && pwd)"
ROOT_FS="${ZVE1_ROOT_FS:-$WS/firmwares/zve1/extracted/nflasha7_root}"
USR_FS="${ZVE1_USR_FS:-$WS/firmwares/zve1/extracted/nflasha15_usr}"
OUT="${PILOT_RUNTIME_OUT:-$STUDIO/build/pilot/pilot.so}"
ZIG_PYTHON="${ZIG_PYTHON:-$WS/.venv/bin/python}"
TMP="$(mktemp -d /tmp/zve1-pilot-runtime.XXXXXX)"
trap 'rm -rf "$TMP"' EXIT

SOURCES=(
  pilot_entry.c pilot_fsys.c pilot_time.c pilot_api.c pilot_memory.c pilot_cp_mem.c
  pilot_module_dir.c pilot_module_files.c pilot_modules.c
)
mkdir -p "$(dirname "$OUT")"
OBJECTS=()
for source in "${SOURCES[@]}"; do
  object="$TMP/${source%.c}.o"
  "$ZIG_PYTHON" -m ziglang cc -target aarch64-linux-gnu \
    -std=gnu11 -O2 -mno-outline-atomics \
    -fPIC -fvisibility=hidden -fno-stack-protector \
    -Wall -Wextra -Werror -I"$SRC/patch" \
    -c "$SRC/patch/$source" -o "$object"
  OBJECTS+=("$object")
done

"$ZIG_PYTHON" -m ziglang cc -target aarch64-linux-gnu \
  -shared -nostdlib -Wl,-soname,pilot.so \
  -Wl,--no-undefined -Wl,--no-as-needed -Wl,--build-id=none \
  -L"$ROOT_FS/lib" -L"$USR_FS/lib" \
  -o "$OUT" "${OBJECTS[@]}" \
  -l:libpthread.so.0 -l:libdl.so.2 -l:libc.so.6 -l:libgcc_s.so.1

"$ZIG_PYTHON" -c 'import hashlib, pathlib, sys; p=pathlib.Path(sys.argv[1]); print(f"{p}: {p.stat().st_size} bytes"); print(hashlib.sha256(p.read_bytes()).hexdigest())' "$OUT"
