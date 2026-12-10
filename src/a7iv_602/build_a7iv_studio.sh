#!/usr/bin/env bash
# Build all ILCE-7M4 (A7 IV) 6.02 (a7iv_602) volatile RAM helpers and emit kits/a7iv_602/manifest.json.
set -euo pipefail

SRC_DIR="$(cd "$(dirname "$0")" && pwd)"
STUDIO_ROOT="$(cd "$SRC_DIR/../.." && pwd)"
WORKSPACE_ROOT="$(cd "$STUDIO_ROOT/.." && pwd)"
KIT_DIR="${KIT_OUT_DIR:-$STUDIO_ROOT/kits/a7iv_602}"
FW_DIR="${SONY_FW_DIR:-$WORKSPACE_ROOT/firmwares/a7iv/ghidra_targets}"
SEN="${SEN_SO_PATH:-$FW_DIR/libsencore.so}"
READCHECK_C="$STUDIO_ROOT/src/common/readcheck.c"
FUSED_C="$STUDIO_ROOT/src/common/fused_preset.c"
ZIG_PY="${ZIG_PY:-$STUDIO_ROOT/.venv/bin/python3}"

mkdir -p "$KIT_DIR"
if [ "${SKIP_GEN:-0}" != "1" ]; then
  "$ZIG_PY" -B "$SRC_DIR/gen_a7iv_studio.py"
fi

CC=(
  "$ZIG_PY" -m ziglang cc
  -target aarch64-linux-gnu -std=gnu11 -O1 -Wall -Wextra -Werror
  -fPIC -shared -nostdlib -ffreestanding
  -fno-stack-protector -fno-builtin -fno-asynchronous-unwind-tables
  -Wl,-soname,libJit.so -Wl,--no-undefined -Wl,-z,now -g0 -s -Wl,-z,max-page-size=4096
)

# L13/L14: DMM movie RAW write buffer growth (dmmwb_a7iv_602)
for L in 13 14; do
  "${CC[@]}" -I "$SRC_DIR" -DLEVEL=$L '-DDMM_SITES_H="expected_dmm_dmmwb_a7iv_602.h"' \
    -DDMM_GLOBALS=0x01472000UL -DG_WORKSPACE=0xabcU -DG_UNITS=0x610U \
    "$READCHECK_C" "$SEN" -o "$KIT_DIR/libJit_a7iv_L${L}.so"
done

# L5/L6: Dual-mode (0x8c0 + 0x880) NTSC/PAL 4K 3:2 sensor readout (ogsq_a7iv_602)
for L in 5 6; do
  "${CC[@]}" -I "$SRC_DIR" -DLEVEL=$L '-DSITES_H="expected_sites_ogsq_a7iv_602.h"' '-DDESIGN_LABEL="ogsq_a7iv_602"' \
    -DIMAGER=0x12b9ce0UL -DCTRL_DRVPARAM=0x684U -DREC=0x15cU \
    "$READCHECK_C" "$SEN" -o "$KIT_DIR/libJit_a7iv_L${L}.so"
done

# L16/L17, S16/S17, N16/N17: aligned CP RAM words
for L in 16 17; do
  "${CC[@]}" -I "$SRC_DIR" -DLEVEL=$L '-DWORDS_H="expected_words_outsz2560_a7iv_602.h"' \
    "$READCHECK_C" "$SEN" -o "$KIT_DIR/libJit_a7iv_L${L}.so"
  "${CC[@]}" -I "$SRC_DIR" -DLEVEL=$L '-DWORDS_H="expected_words_lcdfill_a7iv_602.h"' \
    "$READCHECK_C" "$SEN" -o "$KIT_DIR/libJit_a7iv_S${L}.so"
  "${CC[@]}" -I "$SRC_DIR" -DLEVEL=$L -DWORDS_ORDERED=1 '-DWORDS_H="expected_words_nr_off_a7iv_602.h"' \
    "$READCHECK_C" "$SEN" -o "$KIT_DIR/libJit_a7iv_N${L}.so"
done

# U16/U17 & W16/W17: ddxbase open-gate BASE defect-table redirect (2-step atomic: U16 cave -> W16 commit; W17 revert -> U17 zero)
DDX_INC="$STUDIO_ROOT/src/ddxbase"
for L in 16 17; do
  "${CC[@]}" -I "$DDX_INC" -DLEVEL=$L -DWORDS_ORDERED=1 '-DWORDS_H="expected_words_ddxbase_a7iv_602_cave.h"' \
    "$READCHECK_C" "$SEN" -o "$KIT_DIR/libJit_a7iv_U${L}.so"
  "${CC[@]}" -I "$DDX_INC" -DLEVEL=$L -DWORDS_ORDERED=1 '-DWORDS_H="expected_words_ddxbase_a7iv_602_commit.h"' \
    "$READCHECK_C" "$SEN" -o "$KIT_DIR/libJit_a7iv_W${L}.so"
done

# L19/L20 (base COMB+av-cam fallback) & V19/V20 (native 3:2 MP4/NRT/playback)
for L in 19 20; do
  "${CC[@]}" -I "$SRC_DIR" -DLEVEL=$L '-DMP_H="expected_mp_ogfile2560_nometa_a7iv_602.h"' -DAVCAM_PHYS=0x401000000UL \
    "$READCHECK_C" -o "$KIT_DIR/libJit_a7iv_L${L}.so"
  "${CC[@]}" -I "$SRC_DIR" -DLEVEL=$L '-DMP_H="expected_mp_ogfile2560_a7iv_602.h"' -DAVCAM_PHYS=0x401000000UL \
    "$READCHECK_C" -o "$KIT_DIR/libJit_a7iv_V${L}.so"
done

# K5/K6, K16/K17, K19/K20: Standalone 5.7K (5760x3840 1:1) open gate
for L in 5 6; do
  "${CC[@]}" -I "$SRC_DIR" -DLEVEL=$L '-DSITES_H="expected_sites_og57n_a7iv_602.h"' '-DDESIGN_LABEL="og57n_a7iv_602"' \
    -DIMAGER=0x12b9ce0UL -DCTRL_DRVPARAM=0x684U -DREC=0x15cU \
    "$READCHECK_C" "$SEN" -o "$KIT_DIR/libJit_a7iv_K${L}.so"
done
for L in 16 17; do
  "${CC[@]}" -I "$SRC_DIR" -DLEVEL=$L -DWORDS_ORDERED=1 '-DWORDS_H="expected_words_og57cp_a7iv_602.h"' \
    "$READCHECK_C" "$SEN" -o "$KIT_DIR/libJit_a7iv_K${L}.so"
done
for L in 19 20; do
  "${CC[@]}" -I "$SRC_DIR" -DLEVEL=$L '-DMP_H="expected_mp_ogfile57r300m1_a7iv_602.h"' -DAVCAM_PHYS=0x401000000UL \
    "$READCHECK_C" -o "$KIT_DIR/libJit_a7iv_K${L}.so"
done

# Q19/Q20: Fused single-pass Safe Daily 4K 3:2 preset
for L in 19 20; do
  "${CC[@]}" -Os -I "$SRC_DIR" -DLEVEL=$L '-DFUSED_H="expected_fused_safe_daily_a7iv_602.h"' \
    "$FUSED_C" "$SEN" -o "$KIT_DIR/libJit_a7iv_Q${L}.so"
done

# Coherent read-only helpers (check / dump / cineprobe)
"${CC[@]}" -Os -I "$SRC_DIR" -DDUMP=0 "$SRC_DIR/a7ivread.c" "$SEN" -o "$KIT_DIR/libJit_a7iv_check.so"
"${CC[@]}" -Os -I "$SRC_DIR" -DDUMP=1 "$SRC_DIR/a7ivread.c" "$SEN" -o "$KIT_DIR/libJit_a7iv_dump.so"
"${CC[@]}" -O2 "$SRC_DIR/cineprobe_a7iv.c" "$SEN" -o "$KIT_DIR/libJit_a7iv_cineprobe.so"

chmod 0644 "$KIT_DIR"/*.so

for f in "$KIT_DIR"/*.so; do
  sz=$(wc -c < "$f" | tr -d ' ')
  [ "$sz" -le 65520 ] || { echo "SIZE LIMIT EXCEEDED ($sz > 65520) for $f"; exit 1; }
  strings "$f" | grep -q "clang version 18.1.6" || { echo "MISSING clang 18.1.6 in $f"; exit 1; }
done

if [ "${SKIP_EMIT_MANIFEST:-0}" != "1" ] && [ "$KIT_DIR" = "$STUDIO_ROOT/kits/a7iv_602" ]; then
  "$ZIG_PY" -B "$SRC_DIR/emit_manifest.py"
fi

echo "Built A7 IV 6.02 artifacts in $KIT_DIR ($(ls -1 "$KIT_DIR"/*.so | wc -l | tr -d ' ') .so files)."
