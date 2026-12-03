#!/usr/bin/env bash
# Build all ILCE-6700 2.00 (a6700_200) volatile RAM helpers and emit kits/a6700_200/manifest.json.
set -euo pipefail

SRC_DIR="$(cd "$(dirname "$0")" && pwd)"
STUDIO_ROOT="$(cd "$SRC_DIR/../.." && pwd)"
WORKSPACE_ROOT="$(cd "$STUDIO_ROOT/.." && pwd)"
KIT_DIR="${KIT_OUT_DIR:-$STUDIO_ROOT/kits/a6700_200}"
FW_DIR="${SONY_FW_DIR:-$WORKSPACE_ROOT/firmwares/a6700/ghidra_targets}"
SEN="${SEN_SO_PATH:-$FW_DIR/libsencore.so}"
READCHECK_C="$STUDIO_ROOT/src/common/readcheck.c"
FUSED_C="$STUDIO_ROOT/src/common/fused_preset.c"
ZIG_PY="${ZIG_PY:-${ZIG_PYTHON:-$STUDIO_ROOT/.venv/bin/python3}}"

mkdir -p "$KIT_DIR"
if [ "${SKIP_GEN:-0}" != "1" ]; then
  "$ZIG_PY" -B "$SRC_DIR/gen_a6700_studio.py"
fi

CC=(
  "$ZIG_PY" -m ziglang cc
  -target aarch64-linux-gnu -std=gnu11 -O1 -Wall -Wextra -Werror
  -fPIC -shared -nostdlib -ffreestanding
  -fno-stack-protector -fno-builtin -fno-asynchronous-unwind-tables
  -Wl,-soname,libJit.so -Wl,--no-undefined -Wl,-z,now -g0 -s -Wl,-z,max-page-size=4096
)

# L13/L14: DMM movie RAW write buffer growth (6016x3356 -> 6016x3980)
for L in 13 14; do
  "${CC[@]}" -I "$SRC_DIR" -DLEVEL=$L '-DDMM_SITES_H="expected_dmm_dmmwb_a6700_200.h"' \
    -DDMM_GLOBALS=0x019d7000UL -DG_WORKSPACE=0x1058U -DG_UNITS=0xbacU \
    '-DDMM_WORDS_TEXT="the four memory-manager words"' \
    '-DDMM_DONE_TEXT="all four sites hold"' \
    '-DDMM_RECS_TEXT="the four records and the parents are as in the file; three units of the new size fit"' \
    '-DDMM_NOFIT_TEXT="three units of the new size do not fit a parent"' \
    "$READCHECK_C" "$SEN" -o "$KIT_DIR/libJit_a6700_L${L}.so"
done

# L5/L6: 5-mode (0x820/0x880/0x890/0x8c0/0x8d0) NTSC/PAL sensor readout (MULTI_REC)
for L in 5 6; do
  "${CC[@]}" -I "$SRC_DIR" -DLEVEL=$L '-DSITES_H="expected_sites_ogsq_a6700_200.h"' '-DDESIGN_LABEL="ogsq_a6700_200"' \
    -DIMAGER=0x17fab08UL -DCTRL_DRVPARAM=0x684U -DREC=0x170U \
    "$READCHECK_C" "$SEN" -o "$KIT_DIR/libJit_a6700_L${L}.so"
done

# L16/L17, S16/S17, N16/N17: aligned CP RAM words
for L in 16 17; do
  "${CC[@]}" -I "$SRC_DIR" -DLEVEL=$L '-DWORDS_H="expected_words_outsz2560_a6700_200.h"' \
    "$READCHECK_C" "$SEN" -o "$KIT_DIR/libJit_a6700_L${L}.so"
  "${CC[@]}" -I "$SRC_DIR" -DLEVEL=$L '-DWORDS_H="expected_words_lcdfill_a6700_200.h"' \
    "$READCHECK_C" "$SEN" -o "$KIT_DIR/libJit_a6700_S${L}.so"
  "${CC[@]}" -I "$SRC_DIR" -DLEVEL=$L -DWORDS_ORDERED=1 '-DWORDS_H="expected_words_nr_off_a6700_200.h"' \
    "$READCHECK_C" "$SEN" -o "$KIT_DIR/libJit_a6700_N${L}.so"
done

# V19/V20, M19/M20: main-processor packs
for L in 19 20; do
  "${CC[@]}" -I "$SRC_DIR" -DLEVEL=$L '-DMP_H="expected_mp_ogfile2560_a6700_200.h"' -DAVCAM_PHYS=0x401000000UL \
    "$READCHECK_C" -o "$KIT_DIR/libJit_a6700_V${L}.so"
  "${CC[@]}" -I "$SRC_DIR" -DLEVEL=$L '-DMP_H="expected_mp_v60_cardspeed_a6700_200.h"' -DAVCAM_PHYS=0x401000000UL \
    "$READCHECK_C" -o "$KIT_DIR/libJit_a6700_M${L}.so"
done

# Q19/Q20: Fused Safe Daily single-pass preset (L13 + L5/L6 + L16 + S16 + V19)
for L in 19 20; do
  "${CC[@]}" -Os -I "$SRC_DIR" -DLEVEL=$L '-DFUSED_H="expected_fused_safe_daily_a6700_200.h"' \
    "$FUSED_C" "$SEN" -o "$KIT_DIR/libJit_a6700_Q${L}.so"
done

# L41/L42: Standalone 1080p 50p/60p 6K oversampling (credit: gudelgado1, GPL-3.0)
for L in 41 42; do
  "${CC[@]}" -O2 -I "$SRC_DIR" -DLEVEL=$L "$SRC_DIR/a6700_1080pos.c" "$SEN" -o "$KIT_DIR/libJit_a6700_L${L}.so"
done

# Coherent read-only helpers (check / dump / cineprobe)
"${CC[@]}" -Os -I "$SRC_DIR" -DDUMP=0 "$SRC_DIR/a6700read.c" "$SEN" -o "$KIT_DIR/libJit_a6700_check.so"
"${CC[@]}" -Os -I "$SRC_DIR" -DDUMP=1 "$SRC_DIR/a6700read.c" "$SEN" -o "$KIT_DIR/libJit_a6700_dump.so"
"${CC[@]}" -O2 "$SRC_DIR/cineprobe_a6700.c" "$SEN" -o "$KIT_DIR/libJit_a6700_cineprobe.so"

chmod 0644 "$KIT_DIR"/*.so

for f in "$KIT_DIR"/*.so; do
  sz=$(wc -c < "$f" | tr -d ' ')
  [ "$sz" -lt 65520 ] || { echo "SIZE LIMIT EXCEEDED ($sz >= 65520) for $f"; exit 1; }
  strings "$f" | grep -q "clang version 18.1.6" || { echo "MISSING clang 18.1.6 in $f"; exit 1; }
done

if [ "${SKIP_EMIT_MANIFEST:-0}" != "1" ] && [ "$KIT_DIR" = "$STUDIO_ROOT/kits/a6700_200" ]; then
  "$ZIG_PY" -B "$SRC_DIR/emit_manifest.py"
fi

echo "Built A6700 2.00 artifacts in $KIT_DIR ($(ls -1 "$KIT_DIR"/*.so | wc -l | tr -d ' ') .so files)."
