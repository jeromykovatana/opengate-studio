#!/bin/bash
# SPDX-License-Identifier: GPL-3.0-or-later
# Build ZV-E1 2.02 new studio write helpers (V19/V20, H16/H17, B19/B20, I19/I20),
# upgraded zvread_v4 read-only helpers (check/dump), and emit kits/zve1_202/manifest.json.
set -euo pipefail

SRC="$(cd "$(dirname "$0")" && pwd)"
STUDIO="$(cd "$SRC/../.." && pwd)"
WS="$(cd "$STUDIO/.." && pwd)"
KIT="${KIT_OUT_DIR:-$STUDIO/kits/zve1_202}"

ZIG_PYTHON="${ZIG_PYTHON:-python3}"
SONY_FW_DIR="${SONY_FW_DIR:-$WS/firmwares/zve1/ghidra_targets}"
SEN="${SEN_SO_PATH:-$SONY_FW_DIR/libsencore.so}"
READCHECK_C="$STUDIO/src/common/readcheck.c"

if [ "${SKIP_GEN:-0}" != "1" ]; then
  export SONY_FW_DIR
  PYTHONDONTWRITEBYTECODE=1 "$ZIG_PYTHON" -B "$SRC/gen_zv_studio.py" --fw-dir "$SONY_FW_DIR"
  PYTHONDONTWRITEBYTECODE=1 "$ZIG_PYTHON" -B "$SRC/gen_zv_v4.py" --fw-dir "$SONY_FW_DIR"
  PYTHONDONTWRITEBYTECODE=1 "$ZIG_PYTHON" -B "$SRC/gen_zv_cineei.py"
  PYTHONDONTWRITEBYTECODE=1 "$ZIG_PYTHON" -B "$SRC/gen_zv_shutter_angle.py"
fi

CC=("$ZIG_PYTHON" -m ziglang cc -target aarch64-linux-gnu -std=gnu11 -O1 -Wall -Wextra -Werror
    -fPIC -shared -nostdlib -ffreestanding -fno-stack-protector -fno-builtin
    -fno-asynchronous-unwind-tables -Wl,-soname,libJit.so -Wl,--no-undefined -Wl,-z,now -g0 -s
    -Wl,-z,max-page-size=4096 -I"$SRC")

mkdir -p "$KIT"

# L13/L14: DMM raw write buffer resize (dmmwb_zv_v1)
for L in 13 14; do
  "${CC[@]}" -DLEVEL=$L '-DDMM_SITES_H="expected_dmm_dmmwb_zv_v1.h"' \
    -DDMM_GLOBALS=0x019cf000UL -DG_WORKSPACE=0x8f0U -DG_UNITS=0x444U \
    '-DDMM_WORDS_TEXT="the memory-manager word (the movie raw write buffer size)"' \
    '-DDMM_DONE_TEXT="the site holds"' \
    '-DDMM_RECS_TEXT="the record and its parent'"'"'s are as in the file; a unit of the new size fits"' \
    '-DDMM_NOFIT_TEXT="a unit of the new size does not fit the parent"' \
    "$READCHECK_C" "$SEN" -o "$KIT/libJit_zv_L$L.so"
done

# L5/L6: Dual-mode (0x8c0 + 0x820) NTSC/PAL sensor readout (MULTI_REC, 0x170-byte records)
for L in 5 6; do
  "${CC[@]}" -DLEVEL=$L '-DSITES_H="expected_sites_ogsq_zv_v3.h"' '-DDESIGN_LABEL="ogsq_zv_v3"' \
    -DIMAGER=0x17f1f64UL -DCTRL_DRVPARAM=0x684U -DREC=0x170U \
    "$READCHECK_C" "$SEN" -o "$KIT/libJit_zv_L$L.so"
done

# L16/L17 & S16/S17: outsz2560_zv_v1 & lcdfill_zv_v2
for L in 16 17; do
  "${CC[@]}" -DLEVEL=$L '-DWORDS_H="expected_words_outsz2560_zv_v1.h"' \
    "$READCHECK_C" "$SEN" -o "$KIT/libJit_zv_L$L.so"
  "${CC[@]}" -DLEVEL=$L '-DWORDS_H="expected_words_lcdfill_zv_v2.h"' \
    "$READCHECK_C" "$SEN" -o "$KIT/libJit_zv_S$L.so"
done

# L19/L20: Data-only 23.98p/25p/29.97p Long-GOP fallback (4 libmpr + 149 av-cam = 153 sites)
for L in 19 20; do
  "${CC[@]}" -DLEVEL=$L '-DMP_H="expected_mp_ogfile2560_hs_s_zv_nometa.h"' -DAVCAM_PHYS=0x401000000UL \
    "$READCHECK_C" -o "$KIT/libJit_zv_L$L.so"
done

# V19/V20: ogfile2560_hs_s_zv_v3 (12 libmpr + 149 av-cam = 161 sites)
for L in 19 20; do
  "${CC[@]}" -DLEVEL=$L '-DMP_H="expected_mp_ogfile2560_hs_s_zv_v3.h"' -DAVCAM_PHYS=0x401000000UL \
    "$READCHECK_C" -o "$KIT/libJit_zv_V$L.so"
done

# C19/C20: lcdcycle_zv_v1 (appFw.so C2 preview cycle)
for L in 19 20; do
  "${CC[@]}" -DLEVEL=$L '-DMP_H="expected_mp_lcdcycle_zv_v1.h"' -DAVCAM_PHYS=0x401000000UL \
    "$READCHECK_C" -o "$KIT/libJit_zv_C$L.so"
done

# H16/H17: hdmi32_zv_202 (linked against libsencore.so)
for L in 16 17; do
  "${CC[@]}" -DLEVEL=$L '-DWORDS_H="expected_words_hdmi32_zv_202.h"' \
    "$READCHECK_C" "$SEN" -o "$KIT/libJit_zv_H$L.so"
done

# B19/B20: og_highbitrate_zv_202
for L in 19 20; do
  "${CC[@]}" -DLEVEL=$L '-DMP_H="expected_mp_og_highbitrate_zv_202.h"' -DAVCAM_PHYS=0x401000000UL \
    "$READCHECK_C" -o "$KIT/libJit_zv_B$L.so"
done

# I19/I20: og_xavcsi_addon_zv_202
for L in 19 20; do
  "${CC[@]}" -DLEVEL=$L '-DMP_H="expected_mp_og_xavcsi_addon_zv_202.h"' -DAVCAM_PHYS=0x401000000UL \
    "$READCHECK_C" -o "$KIT/libJit_zv_I$L.so"
done

# Fused single-pass presets (Q19/Q20 Safe Daily, F19/F20 Cinema Full)
FUSED_C="$STUDIO/src/common/fused_preset.c"
for L in 19 20; do
  "${CC[@]}" -Os -DLEVEL=$L '-DFUSED_H="expected_fused_safe_daily_zv.h"' \
    "$FUSED_C" "$SEN" -o "$KIT/libJit_zv_Q$L.so"
  "${CC[@]}" -Os -DLEVEL=$L '-DFUSED_H="expected_fused_cinema_full_zv.h"' \
    "$FUSED_C" "$SEN" -o "$KIT/libJit_zv_F$L.so"
done

# R16/R17 & R19/R20: hfr_fallback_zv_202 (WORDS_ORDERED + MP_LM_ORDERED)
for L in 16 17; do
  "${CC[@]}" -DLEVEL=$L -DWORDS_ORDERED=1 '-DWORDS_H="expected_words_hfr_fallback_zv_202.h"' \
    "$READCHECK_C" "$SEN" -o "$KIT/libJit_zv_R$L.so"
done
for L in 19 20; do
  "${CC[@]}" -DLEVEL=$L '-DMP_H="expected_mp_hfr_fallback_zv_202.h"' -DAVCAM_PHYS=0x401000000UL \
    "$READCHECK_C" -o "$KIT/libJit_zv_R$L.so"
done

# T19/T20: og_highbitrate_30p_zv_202
for L in 19 20; do
  "${CC[@]}" -DLEVEL=$L '-DMP_H="expected_mp_og_highbitrate_30p_zv_202.h"' -DAVCAM_PHYS=0x401000000UL \
    "$READCHECK_C" -o "$KIT/libJit_zv_T$L.so"
done

# K5/K6, K16/K17, K29/K30, K19/K20: og_fhd60_3x2_zv_202
for L in 5 6; do
  "${CC[@]}" -DLEVEL=$L '-DSITES_H="expected_sites_og_fhd60_3x2_zv_202.h"' '-DDESIGN_LABEL="og_fhd60_3x2_zv_202"' \
    -DIMAGER=0x17f1f64UL -DCTRL_DRVPARAM=0x684U -DREC=0x170U \
    "$READCHECK_C" "$SEN" -o "$KIT/libJit_zv_K$L.so"
done
for L in 16 17; do
  "${CC[@]}" -DLEVEL=$L -DWORDS_ORDERED=1 '-DWORDS_H="expected_words_og_fhd60_3x2_zv_202.h"' \
    "$READCHECK_C" "$SEN" -o "$KIT/libJit_zv_K$L.so"
done
for L in 29 30; do
  "${CC[@]}" -DLEVEL=$L '-DAD_H="expected_ad_og_fhd60_3x2_zv_202.h"' -DAVCAM_PHYS=0x401000000UL \
    "$READCHECK_C" -o "$KIT/libJit_zv_K$L.so"
done
for L in 19 20; do
  "${CC[@]}" -DLEVEL=$L '-DMP_H="expected_mp_og_fhd60_3x2_zv_202.h"' -DAVCAM_PHYS=0x401000000UL \
    "$READCHECK_C" -o "$KIT/libJit_zv_K$L.so"
done

# M19/M20, Y19/Y20 & J19/J20: v60_cardspeed, pal25_hevc, pal25_hevc_422 (main-processor packs)
CODEC_INC="$STUDIO/src/packs_codec_media"
PAL25_422_C="$CODEC_INC/pal25_hevc_422.c"
for L in 19 20; do
  N="M$L"
  "${CC[@]}" -I"$CODEC_INC" -DLEVEL=$L '-DMP_H="expected_mp_v60_cardspeed_zv_202.h"' -DAVCAM_PHYS=0x401000000UL \
    "$READCHECK_C" -o "$KIT/libJit_zv_${N}.so"
  N="Y$L"
  "${CC[@]}" -I"$CODEC_INC" -DLEVEL=$L '-DMP_H="expected_mp_pal25_hevc_zv_202.h"' -DAVCAM_PHYS=0x401000000UL \
    "$READCHECK_C" -o "$KIT/libJit_zv_${N}.so"
  N="J$L"
  "${CC[@]}" -I"$CODEC_INC" -DLEVEL=$L '-DMP_H="expected_fw_pal25_hevc_422_zv_202.h"' \
    "$PAL25_422_C" -o "$KIT/libJit_zv_${N}.so"
done

# N16/N17, D16/D17, X16/X17, P16/P17, G16/G17: ISP/De-Squeeze/HDMI Pro/Burst packs (WORDS_ORDERED)
ISP_INC="$STUDIO/src/packs_isp_hdmi"
for L in 16 17; do
  N="N$L"
  "${CC[@]}" -I"$ISP_INC" -DLEVEL=$L -DWORDS_ORDERED=1 '-DWORDS_H="expected_words_nr_off_zv_202.h"' \
    "$READCHECK_C" "$SEN" -o "$KIT/libJit_zv_${N}.so"
  N="D$L"
  "${CC[@]}" -I"$ISP_INC" -DLEVEL=$L -DWORDS_ORDERED=1 '-DWORDS_H="expected_words_desqueeze_af_zv_202.h"' \
    "$READCHECK_C" "$SEN" -o "$KIT/libJit_zv_${N}.so"
  N="X$L"
  "${CC[@]}" -I"$ISP_INC" -DLEVEL=$L -DWORDS_ORDERED=1 '-DWORDS_H="expected_words_anamorphic_zv_202.h"' \
    "$READCHECK_C" "$SEN" -o "$KIT/libJit_zv_${N}.so"
  N="P$L"
  "${CC[@]}" -I"$ISP_INC" -DLEVEL=$L -DWORDS_ORDERED=1 '-DWORDS_H="expected_words_hdmi32_pro_zv_202.h"' \
    "$READCHECK_C" "$SEN" -o "$KIT/libJit_zv_${N}.so"
  N="G$L"
  "${CC[@]}" -I"$ISP_INC" -DLEVEL=$L -DWORDS_ORDERED=1 '-DWORDS_H="expected_words_burst_zv_202.h"' \
    "$READCHECK_C" "$SEN" -o "$KIT/libJit_zv_${N}.so"
done

# U16/U17 & W16/W17: ddxbase open-gate BASE defect-table redirect (2-step atomic: U16 cave -> W16 commit; W17 revert -> U17 zero)
DDX_INC="$STUDIO/src/ddxbase"
for L in 16 17; do
  "${CC[@]}" -I"$DDX_INC" -DLEVEL=$L -DWORDS_ORDERED=1 '-DWORDS_H="expected_words_ddxbase_zv_202_cave.h"' \
    "$READCHECK_C" "$SEN" -o "$KIT/libJit_zv_U${L}.so"
  "${CC[@]}" -I"$DDX_INC" -DLEVEL=$L -DWORDS_ORDERED=1 '-DWORDS_H="expected_words_ddxbase_zv_202_commit.h"' \
    "$READCHECK_C" "$SEN" -o "$KIT/libJit_zv_W${L}.so"
done

# Wildcard RAM verified helpers (Zprobe / Z19 / Z20)
ZIG_PYTHON="$ZIG_PYTHON" PYTHONDONTWRITEBYTECODE=1 "$ZIG_PYTHON" -B "$STUDIO/src/wildcard_ram/build_wildcard_ram.py" \
  --body zve1_202 --out-dir "$KIT" --no-manifest >/dev/null

# ZV-E1 2.02 Shutter Angle (A18..A20) & Cine EI (E18..E20) volatile-RAM helpers
CC_AE=("$ZIG_PYTHON" -m ziglang cc -target aarch64-linux-gnu -std=gnu11 -O1 -Wall -Wextra -Werror
    -fPIC -shared -nostdlib -ffreestanding -Wl,-soname,libJit.so
    -Wl,-z,max-page-size=4096 -s -I"$SRC")
for L in 18 19 20; do
  "${CC_AE[@]}" -DLEVEL=$L "$SRC/zv_shutter_angle.c" -o "$KIT/libJit_zv_A$L.so"
  "${CC_AE[@]}" -DLEVEL=$L "$SRC/zv_cineei.c" -o "$KIT/libJit_zv_E$L.so"
done

for f in "$KIT"/*.so; do
  sz=$(wc -c < "$f" | tr -d ' ')
  [ "$sz" -le 65520 ] || { echo "SIZE LIMIT EXCEEDED ($sz > 65520) for $f"; exit 1; }
done

# zvread_v4 check/dump (linked against libsencore.so)
"${CC[@]}" -DDUMP=0 "$SRC/zvread.c" "$SEN" -o "$KIT/libJit_zv_check.so"
"${CC[@]}" -DDUMP=1 "$SRC/zvread.c" "$SEN" -o "$KIT/libJit_zv_dump.so"

# Read-only Cinema Line unlock probe
"${CC[@]}" -O2 -DBODY_ZVE1 "$STUDIO/src/common/cineprobe.c" "$SEN" -o "$KIT/libJit_zv_cineprobe.so"
sz=$(wc -c < "$KIT/libJit_zv_cineprobe.so" | tr -d ' ')
[ "$sz" -le 65520 ] || { echo "SIZE LIMIT EXCEEDED ($sz > 65520) for libJit_zv_cineprobe.so"; exit 1; }

if [ "${SKIP_EMIT_MANIFEST:-0}" != "1" ] && [ "$KIT" = "$STUDIO/kits/zve1_202" ]; then
  PYTHONDONTWRITEBYTECODE=1 "$ZIG_PYTHON" -B "$SRC/emit_manifest.py"
fi

for f in "$KIT"/*.so; do
  strings "$f" | grep -q "clang version 18.1.6" || { echo "MISSING clang 18.1.6 in $f"; exit 1; }
done
echo "PASS: all $(ls -1 "$KIT"/*.so | wc -l | tr -d ' ') .so files verified with clang version 18.1.6"
