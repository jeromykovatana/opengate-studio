#!/usr/bin/env bash
# Build the new a7S III 5.01 write packs (V19/V20, H16/H17, B19/B20, I19/I20)
# and coherent read-only helpers (libJit_s3_check.so, libJit_s3_dump.so).
set -euo pipefail

SRC_DIR="$(cd "$(dirname "$0")" && pwd)"
STUDIO_ROOT="$(cd "$SRC_DIR/../.." && pwd)"
WORKSPACE_ROOT="$(cd "$STUDIO_ROOT/.." && pwd)"
KIT_DIR="${KIT_OUT_DIR:-$STUDIO_ROOT/kits/a7s3_501}"
FW_DIR="${SONY_FW_DIR:-$WORKSPACE_ROOT/firmwares/a7siii/ghidra_targets}"
SEN="${SEN_SO_PATH:-$FW_DIR/libsencore.so}"
READCHECK_C="$STUDIO_ROOT/src/common/readcheck.c"
ZIG_PY="${ZIG_PY:-python3}"

mkdir -p "$KIT_DIR"
if [ "${SKIP_GEN:-0}" != "1" ]; then
  "$ZIG_PY" -B "$SRC_DIR/gen_s3_packs.py"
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
  "${CC[@]}" -I "$SRC_DIR" -DLEVEL=$L '-DSITES_H="expected_sites_ogsq_s3_v6.h"' '-DDESIGN_LABEL="ogsq_s3_v6"' \
    -DIMAGER=0x12a41f0UL -DCTRL_DRVPARAM=0x698U \
    "$READCHECK_C" "$SEN" -o "$KIT_DIR/libJit_s3_${N}.so"
done

# L16/L17 & S16/S17: outsz2560_s3_v1 & lcdratio32_s3_v1
for L in 16 17; do
  "${CC[@]}" -I "$SRC_DIR" -DLEVEL=$L '-DWORDS_H="expected_words_outsz2560_s3_v1.h"' \
    "$READCHECK_C" "$SEN" -o "$KIT_DIR/libJit_s3_L${L}.so"
  "${CC[@]}" -I "$SRC_DIR" -DLEVEL=$L '-DWORDS_H="expected_words_lcdratio32_s3_v1.h"' \
    "$READCHECK_C" "$SEN" -o "$KIT_DIR/libJit_s3_S${L}.so"
done

# L19/L20: Data-only 23.98p/25p/29.97p Long-GOP fallback (4 libmpr + 149 av-cam = 153 sites)
for L in 19 20; do
  N="L$L"
  "${CC[@]}" -I "$SRC_DIR" -DLEVEL=$L '-DMP_H="expected_mp_ogfile2560_hs_s_s3_nometa.h"' -DAVCAM_PHYS=0x401000000UL \
    "$READCHECK_C" -o "$KIT_DIR/libJit_s3_${N}.so"
done

# V19/V20: MP4 3:2 + encoder union (12 libmpr + 149 av-cam = 161 sites)
for L in 19 20; do
  N="V$L"
  "${CC[@]}" -I "$SRC_DIR" -DLEVEL=$L '-DMP_H="expected_mp_ogfile2560_hs_s_s3_v3.h"' -DAVCAM_PHYS=0x401000000UL \
    "$READCHECK_C" -o "$KIT_DIR/libJit_s3_${N}.so"
done

# C19/C20: lcdcycle_s3_v3 (appFw.so C3 preview cycle)
for L in 19 20; do
  "${CC[@]}" -I "$SRC_DIR" -DLEVEL=$L '-DMP_H="expected_mp_lcdcycle_s3_v3.h"' -DAVCAM_PHYS=0x401000000UL \
    "$READCHECK_C" -o "$KIT_DIR/libJit_s3_C${L}.so"
done

# H16/H17: Clean 3:2 HDMI + anamorphic de-squeeze (28 words in cpapp-b.bin)
for L in 16 17; do
  N="H$L"
  "${CC[@]}" -I "$SRC_DIR" -DLEVEL=$L '-DWORDS_H="expected_words_hdmi32_s3_501.h"' \
    "$READCHECK_C" "$SEN" -o "$KIT_DIR/libJit_s3_${N}.so"
done

# B19/B20: High-bitrate 200M/300M Long-GOP (108 av-cam sites)
for L in 19 20; do
  N="B$L"
  "${CC[@]}" -I "$SRC_DIR" -DLEVEL=$L '-DMP_H="expected_mp_og_highbitrate_s3_501.h"' -DAVCAM_PHYS=0x401000000UL \
    "$READCHECK_C" -o "$KIT_DIR/libJit_s3_${N}.so"
done

# I19/I20: Orthogonal XAVC S-I All-Intra delta (42 sites)
for L in 19 20; do
  N="I$L"
  "${CC[@]}" -I "$SRC_DIR" -DLEVEL=$L '-DMP_H="expected_mp_og_xavcsi_addon_s3_501.h"' -DAVCAM_PHYS=0x401000000UL \
    "$READCHECK_C" -o "$KIT_DIR/libJit_s3_${N}.so"
done

# Fused single-pass presets (Q19/Q20 Safe Daily, F19/F20 Cinema Full)
FUSED_C="$STUDIO_ROOT/src/common/fused_preset.c"
for L in 19 20; do
  "${CC[@]}" -Os -I "$SRC_DIR" -DLEVEL=$L '-DFUSED_H="expected_fused_safe_daily_s3.h"' \
    "$FUSED_C" "$SEN" -o "$KIT_DIR/libJit_s3_Q${L}.so"
  "${CC[@]}" -Os -I "$SRC_DIR" -DLEVEL=$L '-DFUSED_H="expected_fused_cinema_full_s3.h"' \
    "$FUSED_C" "$SEN" -o "$KIT_DIR/libJit_s3_F${L}.so"
done

# R16/R17 & R19/R20: Seamless 50p/60p/120p 16:9 Auto-Fallback (hfr_fallback_s3_501)
for L in 16 17; do
  "${CC[@]}" -I "$SRC_DIR" -DLEVEL=$L -DWORDS_ORDERED=1 '-DWORDS_H="expected_words_hfr_fallback_s3_501.h"' \
    "$READCHECK_C" "$SEN" -o "$KIT_DIR/libJit_s3_R${L}.so"
done
for L in 19 20; do
  "${CC[@]}" -I "$SRC_DIR" -DLEVEL=$L '-DMP_H="expected_mp_hfr_fallback_s3_501.h"' -DAVCAM_PHYS=0x401000000UL \
    "$READCHECK_C" -o "$KIT_DIR/libJit_s3_R${L}.so"
done

# T19/T20: High-Bitrate Long-GOP 29.97p (og_highbitrate_30p_s3_501)
for L in 19 20; do
  "${CC[@]}" -I "$SRC_DIR" -DLEVEL=$L '-DMP_H="expected_mp_og_highbitrate_30p_s3_501.h"' -DAVCAM_PHYS=0x401000000UL \
    "$READCHECK_C" -o "$KIT_DIR/libJit_s3_T${L}.so"
done

# K5/K6, K16/K17, K29/K30, K19/K20: Experimental 1920x1280 2K 50p/59.94p 3:2 (og_fhd60_3x2_s3_501)
for L in 5 6; do
  "${CC[@]}" -I "$SRC_DIR" -DLEVEL=$L '-DSITES_H="expected_sites_og_fhd60_3x2_s3_501.h"' '-DDESIGN_LABEL="og_fhd60_3x2_s3_501"' \
    -DIMAGER=0x12a41f0UL -DCTRL_DRVPARAM=0x698U \
    "$READCHECK_C" "$SEN" -o "$KIT_DIR/libJit_s3_K${L}.so"
done
for L in 16 17; do
  "${CC[@]}" -I "$SRC_DIR" -DLEVEL=$L -DWORDS_ORDERED=1 '-DWORDS_H="expected_words_og_fhd60_3x2_s3_501.h"' \
    "$READCHECK_C" "$SEN" -o "$KIT_DIR/libJit_s3_K${L}.so"
done
for L in 29 30; do
  "${CC[@]}" -I "$SRC_DIR" -DLEVEL=$L '-DAD_H="expected_ad_og_fhd60_3x2_s3_501.h"' -DAVCAM_PHYS=0x401000000UL \
    "$READCHECK_C" -o "$KIT_DIR/libJit_s3_K${L}.so"
done
for L in 19 20; do
  "${CC[@]}" -I "$SRC_DIR" -DLEVEL=$L '-DMP_H="expected_mp_og_fhd60_3x2_s3_501.h"' -DAVCAM_PHYS=0x401000000UL \
    "$READCHECK_C" -o "$KIT_DIR/libJit_s3_K${L}.so"
done

# M19/M20, Y19/Y20 & J19/J20: v60_cardspeed, pal25_hevc, pal25_hevc_422
CODEC_INC="$STUDIO_ROOT/src/packs_codec_media"
PAL25_422_C="$CODEC_INC/pal25_hevc_422.c"
for L in 19 20; do
  N="M$L"
  "${CC[@]}" -I "$CODEC_INC" -DLEVEL=$L '-DMP_H="expected_mp_v60_cardspeed_s3_501.h"' -DAVCAM_PHYS=0x401000000UL \
    "$READCHECK_C" -o "$KIT_DIR/libJit_s3_${N}.so"
  N="Y$L"
  "${CC[@]}" -I "$CODEC_INC" -DLEVEL=$L '-DMP_H="expected_mp_pal25_hevc_s3_501.h"' -DAVCAM_PHYS=0x401000000UL \
    "$READCHECK_C" -o "$KIT_DIR/libJit_s3_${N}.so"
  N="J$L"
  "${CC[@]}" -I "$CODEC_INC" -DLEVEL=$L '-DMP_H="expected_fw_pal25_hevc_422_s3_501.h"' \
    "$PAL25_422_C" -o "$KIT_DIR/libJit_s3_${N}.so"
done

# Wildcard RAM verified helpers (Zprobe / Z20)
PYTHONDONTWRITEBYTECODE=1 "$ZIG_PY" -B "$STUDIO_ROOT/src/wildcard_ram/build_wildcard_ram.py" \
  --body a7s3_501 --out-dir "$KIT_DIR" --no-manifest >/dev/null

# N16/N17, D16/D17, X16/X17, P16/P17: ISP/De-Squeeze/HDMI Pro packs (WORDS_ORDERED)
ISP_INC="$STUDIO_ROOT/src/packs_isp_hdmi"
for L in 16 17; do
  N="N$L"
  "${CC[@]}" -I "$ISP_INC" -DLEVEL=$L -DWORDS_ORDERED=1 '-DWORDS_H="expected_words_nr_off_s3_501.h"' \
    "$READCHECK_C" "$SEN" -o "$KIT_DIR/libJit_s3_${N}.so"
  N="D$L"
  "${CC[@]}" -I "$ISP_INC" -DLEVEL=$L -DWORDS_ORDERED=1 '-DWORDS_H="expected_words_desqueeze_af_s3_501.h"' \
    "$READCHECK_C" "$SEN" -o "$KIT_DIR/libJit_s3_${N}.so"
  N="X$L"
  "${CC[@]}" -I "$ISP_INC" -DLEVEL=$L -DWORDS_ORDERED=1 '-DWORDS_H="expected_words_anamorphic_s3_501.h"' \
    "$READCHECK_C" "$SEN" -o "$KIT_DIR/libJit_s3_${N}.so"
  N="P$L"
  "${CC[@]}" -I "$ISP_INC" -DLEVEL=$L -DWORDS_ORDERED=1 '-DWORDS_H="expected_words_hdmi32_pro_s3_501.h"' \
    "$READCHECK_C" "$SEN" -o "$KIT_DIR/libJit_s3_${N}.so"
done

# U16/U17 & W16/W17: ddxbase open-gate BASE defect-table redirect (2-step atomic: U16 cave -> W16 commit; W17 revert -> U17 zero)
DDX_INC="$STUDIO_ROOT/src/ddxbase"
for L in 16 17; do
  "${CC[@]}" -I "$DDX_INC" -DLEVEL=$L -DWORDS_ORDERED=1 '-DWORDS_H="expected_words_ddxbase_s3_501_cave.h"' \
    "$READCHECK_C" "$SEN" -o "$KIT_DIR/libJit_s3_U${L}.so"
  "${CC[@]}" -I "$DDX_INC" -DLEVEL=$L -DWORDS_ORDERED=1 '-DWORDS_H="expected_words_ddxbase_s3_501_commit.h"' \
    "$READCHECK_C" "$SEN" -o "$KIT_DIR/libJit_s3_W${L}.so"
done

# Coherent read-only helpers (s3read_v9)
"${CC[@]}" -I "$SRC_DIR" -DDUMP=0 "$SRC_DIR/s3read.c" "$SEN" -o "$KIT_DIR/libJit_s3_check.so"
"${CC[@]}" -I "$SRC_DIR" -DDUMP=1 "$SRC_DIR/s3read.c" "$SEN" -o "$KIT_DIR/libJit_s3_dump.so"

# Read-only Cinema Line unlock probe
"${CC[@]}" -O2 -DBODY_A7S3 "$STUDIO_ROOT/src/common/cineprobe.c" "$SEN" -o "$KIT_DIR/libJit_s3_cineprobe.so"
sz=$(wc -c < "$KIT_DIR/libJit_s3_cineprobe.so" | tr -d ' ')
[ "$sz" -le 65520 ] || { echo "SIZE LIMIT EXCEEDED ($sz > 65520) for libJit_s3_cineprobe.so"; exit 1; }

if [ "${SKIP_EMIT_MANIFEST:-0}" != "1" ] && [ "$KIT_DIR" = "$STUDIO_ROOT/kits/a7s3_501" ]; then
  "$ZIG_PY" -B "$SRC_DIR/gen_s3_packs.py" --emit-manifest
fi

for f in "$KIT_DIR"/*.so; do
  chmod 0644 "$f"
  sz=$(wc -c < "$f" | tr -d ' ')
  [ "$sz" -le 65520 ] || { echo "SIZE LIMIT EXCEEDED ($sz > 65520) for $f"; exit 1; }
  strings "$f" | grep -q "clang version 18.1.6" || { echo "MISSING clang 18.1.6 in $f"; exit 1; }
done

echo "Built a7S III 5.01 artifacts in $KIT_DIR:"
for f in "$KIT_DIR"/libJit_s3_{L5,L6,L16,L17,S16,S17,L19,L20,V19,V20,C19,C20,H16,H17,B19,B20,I19,I20,Q19,Q20,F19,F20,R16,R17,R19,R20,T19,T20,K5,K6,K16,K17,K29,K30,K19,K20,M19,M20,Y19,Y20,J19,J20,N16,N17,D16,D17,X16,X17,P16,P17,U16,U17,W16,W17,Zprobe,Z20,check,dump,cineprobe}.so; do
  printf "  %s  %s  %d bytes\n" "$(shasum -a 256 "$f" | awk '{print $1}')" "$(basename "$f")" "$(wc -c < "$f")"
done
