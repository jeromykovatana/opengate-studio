#!/usr/bin/env bash
# Build all ILME-FX3A 2.02 (fx3a_202) volatile RAM helpers and emit kits/fx3a_202/manifest.json.
set -euo pipefail

SRC_DIR="$(cd "$(dirname "$0")" && pwd)"
STUDIO_ROOT="$(cd "$SRC_DIR/../.." && pwd)"
WORKSPACE_ROOT="$(cd "$STUDIO_ROOT/.." && pwd)"
KIT_DIR="${KIT_OUT_DIR:-$STUDIO_ROOT/kits/fx3a_202}"
FW_DIR="${SONY_FW_DIR:-$WORKSPACE_ROOT/firmwares/fx3a_202/ghidra_targets}"
SEN="${SEN_SO_PATH:-$FW_DIR/libsencore.so}"
READCHECK_C="$STUDIO_ROOT/src/common/readcheck.c"
FUSED_C="$STUDIO_ROOT/src/common/fused_preset.c"
ZIG_PY="${ZIG_PY:-$STUDIO_ROOT/.venv/bin/python3}"
if [ -n "${GEN_PY:-}" ]; then
  :
elif [ -x "$WORKSPACE_ROOT/.venv/bin/python3" ]; then
  GEN_PY="$WORKSPACE_ROOT/.venv/bin/python3"
else
  GEN_PY="$ZIG_PY"
fi

mkdir -p "$KIT_DIR"
if [ "${SKIP_GEN:-0}" != "1" ]; then
  "$GEN_PY" -B "$SRC_DIR/gen_fx3a_202_studio.py"
fi

CC=(
  "$ZIG_PY" -m ziglang cc
  -target aarch64-linux-gnu -std=gnu11 -O1 -Wall -Wextra -Werror
  -fPIC -shared -nostdlib -ffreestanding
  -fno-stack-protector -fno-builtin -fno-asynchronous-unwind-tables
  -Wl,-soname,libJit.so -Wl,--no-undefined -Wl,-z,now -g0 -s -Wl,-z,max-page-size=4096
)

# L5/L6: Dual-mode (0x8c0 + 0x820) NTSC/PAL sensor readout (MULTI_REC)
for L in 5 6; do
  N="L$L"
  "${CC[@]}" -I "$SRC_DIR" -DLEVEL=$L '-DSITES_H="expected_sites_ogsq_fx3a_202.h"' '-DDESIGN_LABEL="ogsq_fx3a_202"' \
    -DIMAGER=0x127ab68UL -DCTRL_DRVPARAM=0x698U \
    "$READCHECK_C" "$SEN" -o "$KIT_DIR/libJit_fx3a_${N}.so"
done

# L16/L17, S16/S17, H16/H17, N16/N17: aligned CP RAM words
for L in 16 17; do
  "${CC[@]}" -I "$SRC_DIR" -DLEVEL=$L '-DWORDS_H="expected_words_outsz2560_fx3a_202.h"' \
    "$READCHECK_C" "$SEN" -o "$KIT_DIR/libJit_fx3a_L${L}.so"
  "${CC[@]}" -I "$SRC_DIR" -DLEVEL=$L '-DWORDS_H="expected_words_lcd32dsq_fx3a_202.h"' \
    "$READCHECK_C" "$SEN" -o "$KIT_DIR/libJit_fx3a_S${L}.so"
  "${CC[@]}" -I "$SRC_DIR" -DLEVEL=$L '-DWORDS_H="expected_words_hdmi32_fx3a_202.h"' \
    "$READCHECK_C" "$SEN" -o "$KIT_DIR/libJit_fx3a_H${L}.so"
  "${CC[@]}" -I "$SRC_DIR" -DLEVEL=$L -DWORDS_ORDERED=1 '-DWORDS_H="expected_words_nr_off_fx3a_202.h"' \
    "$READCHECK_C" "$SEN" -o "$KIT_DIR/libJit_fx3a_N${L}.so"
done

# L19/L20, V19/V20, B19/B20, I19/I20, T19/T20, M19/M20: main-processor packs
for L in 19 20; do
  "${CC[@]}" -I "$SRC_DIR" -DLEVEL=$L '-DMP_H="expected_mp_ogfile2560_hs_s_fx3a_nometa.h"' -DAVCAM_PHYS=0x401000000UL \
    "$READCHECK_C" -o "$KIT_DIR/libJit_fx3a_L${L}.so"
  "${CC[@]}" -I "$SRC_DIR" -DLEVEL=$L '-DMP_H="expected_mp_ogfile2560_hs_s_fx3a_v3.h"' -DAVCAM_PHYS=0x401000000UL \
    "$READCHECK_C" -o "$KIT_DIR/libJit_fx3a_V${L}.so"
  "${CC[@]}" -I "$SRC_DIR" -DLEVEL=$L '-DMP_H="expected_mp_og_highbitrate_fx3a_202.h"' -DAVCAM_PHYS=0x401000000UL \
    "$READCHECK_C" -o "$KIT_DIR/libJit_fx3a_B${L}.so"
  "${CC[@]}" -I "$SRC_DIR" -DLEVEL=$L '-DMP_H="expected_mp_og_xavcsi_addon_fx3a_202.h"' -DAVCAM_PHYS=0x401000000UL \
    "$READCHECK_C" -o "$KIT_DIR/libJit_fx3a_I${L}.so"
  "${CC[@]}" -I "$SRC_DIR" -DLEVEL=$L '-DMP_H="expected_mp_og_highbitrate_30p_fx3a_202.h"' -DAVCAM_PHYS=0x401000000UL \
    "$READCHECK_C" -o "$KIT_DIR/libJit_fx3a_T${L}.so"
  "${CC[@]}" -I "$SRC_DIR" -DLEVEL=$L '-DMP_H="expected_mp_v60_cardspeed_fx3a_202.h"' -DAVCAM_PHYS=0x401000000UL \
    "$READCHECK_C" -o "$KIT_DIR/libJit_fx3a_M${L}.so"
done

# R16/R17 & R19/R20: HFR 16:9 auto-fallback
for L in 16 17; do
  "${CC[@]}" -I "$SRC_DIR" -DLEVEL=$L -DWORDS_ORDERED=1 '-DWORDS_H="expected_words_hfr_fallback_fx3a_202.h"' \
    "$READCHECK_C" "$SEN" -o "$KIT_DIR/libJit_fx3a_R${L}.so"
done
for L in 19 20; do
  "${CC[@]}" -I "$SRC_DIR" -DLEVEL=$L '-DMP_H="expected_mp_hfr_fallback_fx3a_202.h"' -DAVCAM_PHYS=0x401000000UL \
    "$READCHECK_C" -o "$KIT_DIR/libJit_fx3a_R${L}.so"
done

# K5/K6, K16/K17, K29/K30, K19/K20: 1920x1280 50p/59.94p 3:2
for L in 5 6; do
  "${CC[@]}" -I "$SRC_DIR" -DLEVEL=$L '-DSITES_H="expected_sites_og_fhd60_3x2_fx3a_202.h"' '-DDESIGN_LABEL="og_fhd60_3x2_fx3a_202"' \
    -DIMAGER=0x127ab68UL -DCTRL_DRVPARAM=0x698U \
    "$READCHECK_C" "$SEN" -o "$KIT_DIR/libJit_fx3a_K${L}.so"
done
for L in 16 17; do
  "${CC[@]}" -I "$SRC_DIR" -DLEVEL=$L -DWORDS_ORDERED=1 '-DWORDS_H="expected_words_og_fhd60_3x2_fx3a_202.h"' \
    "$READCHECK_C" "$SEN" -o "$KIT_DIR/libJit_fx3a_K${L}.so"
done
for L in 29 30; do
  "${CC[@]}" -I "$SRC_DIR" -DLEVEL=$L '-DAD_H="expected_ad_og_fhd60_3x2_fx3a_202.h"' -DAVCAM_PHYS=0x401000000UL \
    "$READCHECK_C" -o "$KIT_DIR/libJit_fx3a_K${L}.so"
done
for L in 19 20; do
  "${CC[@]}" -I "$SRC_DIR" -DLEVEL=$L '-DMP_H="expected_mp_og_fhd60_3x2_fx3a_202.h"' -DAVCAM_PHYS=0x401000000UL \
    "$READCHECK_C" -o "$KIT_DIR/libJit_fx3a_K${L}.so"
done

# Fused single-pass presets (Q19/Q20 Safe Daily, F19/F20 Cinema Full)
for L in 19 20; do
  "${CC[@]}" -Os -I "$SRC_DIR" -DLEVEL=$L '-DFUSED_H="expected_fused_safe_daily_fx3a.h"' \
    "$FUSED_C" "$SEN" -o "$KIT_DIR/libJit_fx3a_Q${L}.so"
  "${CC[@]}" -Os -I "$SRC_DIR" -DLEVEL=$L '-DFUSED_H="expected_fused_cinema_full_fx3a.h"' \
    "$FUSED_C" "$SEN" -o "$KIT_DIR/libJit_fx3a_F${L}.so"
done

# Coherent read-only helpers (check / dump / cineprobe)
"${CC[@]}" -I "$SRC_DIR" -DDUMP=0 "$SRC_DIR/fx3aread.c" "$SEN" -o "$KIT_DIR/libJit_fx3a_check.so"
"${CC[@]}" -I "$SRC_DIR" -DDUMP=1 "$SRC_DIR/fx3aread.c" "$SEN" -o "$KIT_DIR/libJit_fx3a_dump.so"
"${CC[@]}" -O2 "$SRC_DIR/cineprobe_fx3a.c" "$SEN" -o "$KIT_DIR/libJit_fx3a_cineprobe.so"

chmod 0644 "$KIT_DIR"/*.so

for f in "$KIT_DIR"/*.so; do
  sz=$(wc -c < "$f" | tr -d ' ')
  [ "$sz" -le 65520 ] || { echo "SIZE LIMIT EXCEEDED ($sz > 65520) for $f"; exit 1; }
  strings "$f" | grep -q "clang version 18.1.6" || { echo "MISSING clang 18.1.6 in $f"; exit 1; }
done

if [ "${SKIP_EMIT_MANIFEST:-0}" != "1" ] && [ "$KIT_DIR" = "$STUDIO_ROOT/kits/fx3a_202" ]; then
  "$ZIG_PY" -B "$SRC_DIR/emit_manifest.py"
fi

echo "Built FX3A 2.02 artifacts in $KIT_DIR ($(ls -1 "$KIT_DIR"/*.so | wc -l | tr -d ' ') .so files)."
