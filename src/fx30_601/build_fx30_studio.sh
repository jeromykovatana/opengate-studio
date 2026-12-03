#!/usr/bin/env bash
set -euo pipefail

SRC_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
STUDIO_ROOT="$(cd "$SRC_DIR/../.." && pwd)"
KIT_DIR="${KIT_OUT_DIR:-$STUDIO_ROOT/kits/fx30_601}"
mkdir -p "$KIT_DIR"

PY="${ZIG_PY:-${ZIG_PYTHON:-${PYTHON_BIN:-}}}"
if [ -n "$PY" ]; then
  ZIG_CMD=("$PY" "-m" "ziglang")
elif [ -n "${ZIG_BIN:-}" ]; then
  ZIG_CMD=("$ZIG_BIN")
elif command -v zig >/dev/null 2>&1; then
  ZIG_CMD=("zig")
elif [ -x "$STUDIO_ROOT/.venv/bin/python" ] && "$STUDIO_ROOT/.venv/bin/python" -c "import ziglang" >/dev/null 2>&1; then
  ZIG_CMD=("$STUDIO_ROOT/.venv/bin/python" "-m" "ziglang")
elif python3 -c "import ziglang" >/dev/null 2>&1; then
  ZIG_CMD=("python3" "-m" "ziglang")
elif [ -x "/Users/jeromykovatana/Camera Upgrades/sony-opengate-studio/.venv/bin/python" ]; then
  ZIG_CMD=("/Users/jeromykovatana/Camera Upgrades/sony-opengate-studio/.venv/bin/python" "-m" "ziglang")
else
  echo "Need zig or python -m ziglang" >&2
  exit 1
fi

if [ -z "$PY" ]; then
  PY="${PYTHON_BIN:-python3}"
fi
if ! "$PY" -c "import sys" >/dev/null 2>&1; then
  PY="python3"
fi

if [ "${SKIP_GEN:-0}" != "1" ]; then
  "$PY" -B "$SRC_DIR/gen_fx30_studio.py"
fi

if [ ! -f "$KIT_DIR/DeviceInfo.xml" ]; then
  REF_XML="$STUDIO_ROOT/../fx30-open-gate-test/windows/tools/camera_tests/CT6_memory_read_check/helper_fx30/DeviceInfo.xml"
  if [ -f "$REF_XML" ]; then
    cp "$REF_XML" "$KIT_DIR/DeviceInfo.xml"
  fi
fi

CC=(
  "${ZIG_CMD[@]}" cc
  -target aarch64-linux-gnu -std=gnu11 -O1 -Wall -Wextra -Werror
  -fPIC -shared -nostdlib -ffreestanding
  -fno-stack-protector -fno-builtin -fno-asynchronous-unwind-tables
  -Wl,-soname,libJit.so -Wl,--no-undefined -Wl,-z,now -g0 -s -Wl,-z,max-page-size=4096
)

READCHECK_C="$STUDIO_ROOT/src/common/readcheck.c"
FUSED_C="$STUDIO_ROOT/src/common/fused_preset.c"
SEN="${SEN_SO_PATH:-$STUDIO_ROOT/../firmwares/fx30/ghidra_targets/libsencore.so}"

# L5/L6: FX30 3:2 sensor readout + 5 stored records (ogsq_fx30_601)
for L in 5 6; do
  N="L$L"
  "${CC[@]}" -I "$SRC_DIR" -DLEVEL=$L '-DSITES_H="expected_sites_ogsq_fx30_601.h"' '-DDESIGN_LABEL="ogsq_fx30_601"' \
    -DIMAGER=0x13bd0d8UL -DCTRL_DRVPARAM=0x690U -DREC=0x160U \
    "$READCHECK_C" "$SEN" -o "$KIT_DIR/libJit_fx30_${N}.so"
done

# L16/L17, S16/S17, H16/H17, N16/N17, G16/G17
for pair in \
  "L expected_words_outsz2560_fx30_601.h 0" \
  "S expected_words_lcdfill_fx30_601.h 0" \
  "H expected_words_hdmi32_fx30_601.h 0" \
  "N expected_words_nr_off_fx30_601.h 0" \
  "G expected_words_fhd60_oversample_fx30_601.h 0"; do
  set -- $pair
  PREFIX="$1"; HDR="$2"; ORDERED="$3"
  EXTRA=()
  [ "$ORDERED" = "1" ] && EXTRA=(-DWORDS_ORDERED=1)
  for L in 16 17; do
    "${CC[@]}" -I "$SRC_DIR" -DLEVEL=$L ${EXTRA[@]+"${EXTRA[@]}"} "-DWORDS_H=\"$HDR\"" \
      "$READCHECK_C" "$SEN" -o "$KIT_DIR/libJit_fx30_${PREFIX}${L}.so"
  done
done

# U16/U17 & W16/W17: ddxbase open-gate BASE defect-table redirect (2-step atomic: U16 cave -> W16 commit; W17 revert -> U17 zero)
DDX_INC="$STUDIO_ROOT/src/ddxbase"
for L in 16 17; do
  "${CC[@]}" -I "$DDX_INC" -DLEVEL=$L -DWORDS_ORDERED=1 '-DWORDS_H="expected_words_ddxbase_fx30_601_cave.h"' \
    "$READCHECK_C" "$SEN" -o "$KIT_DIR/libJit_fx30_U${L}.so"
  "${CC[@]}" -I "$DDX_INC" -DLEVEL=$L -DWORDS_ORDERED=1 '-DWORDS_H="expected_words_ddxbase_fx30_601_commit.h"' \
    "$READCHECK_C" "$SEN" -o "$KIT_DIR/libJit_fx30_W${L}.so"
done

# L19/L20, V19/V20, I19/I20, M19/M20
for pair in \
  "L expected_mp_ogfile2560_nometa_fx30_601.h" \
  "V expected_mp_mp4_3x2_fx30_601.h" \
  "I expected_mp_og_xavcsi_addon_fx30_601.h" \
  "M expected_mp_v60_cardspeed_fx30_601.h"; do
  set -- $pair
  PREFIX="$1"; HDR="$2"
  for L in 19 20; do
    "${CC[@]}" -I "$SRC_DIR" -DLEVEL=$L "-DMP_H=\"$HDR\"" -DAVCAM_PHYS=0x401000000UL \
      "$READCHECK_C" -o "$KIT_DIR/libJit_fx30_${PREFIX}${L}.so"
  done
done

# P29/P30: FX30 in-camera 3:2 playback decoder (14 av-cam code words / 7 pages + 0xbf6570)
for L in 29 30; do
  "${CC[@]}" -Os -I "$SRC_DIR" -DLEVEL=$L '-DAD_H="expected_ad_avdec32_fx30_601.h"' -DAVCAM_PHYS=0x401000000UL \
    "$READCHECK_C" -o "$KIT_DIR/libJit_fx30_P${L}.so"
done

# Q19/Q20: Fused Safe Daily 3:2 single-pass (L5 + L16 + S16 + V19)
for L in 19 20; do
  "${CC[@]}" -Os -I "$SRC_DIR" -DLEVEL=$L '-DFUSED_H="expected_fused_safe_daily_fx30.h"' \
    "$FUSED_C" "$SEN" -o "$KIT_DIR/libJit_fx30_Q${L}.so"
done

# Coherent read-only helpers (fx30read_v2 + cineprobe)
"${CC[@]}" -I "$SRC_DIR" -DDUMP=0 "$SRC_DIR/fx30read.c" "$SEN" -o "$KIT_DIR/libJit_fx30_check.so"
"${CC[@]}" -I "$SRC_DIR" -DDUMP=1 "$SRC_DIR/fx30read.c" "$SEN" -o "$KIT_DIR/libJit_fx30_dump.so"
"${CC[@]}" -I "$SRC_DIR" "$SRC_DIR/cineprobe_fx30.c" "$SEN" -o "$KIT_DIR/libJit_fx30_cineprobe.so"

for f in "$KIT_DIR"/libJit_fx30_*.so; do
  sz=$(wc -c < "$f" | tr -d ' ')
  [ "$sz" -le 65520 ] || { echo "SIZE LIMIT EXCEEDED ($sz > 65520) for $f" >&2; exit 1; }
done

TC="$("${ZIG_CMD[@]}" version | tr -d '\r\n') ($("${ZIG_CMD[@]}" cc --version | head -n1 | sed -n 's/.*(\(clang version [^)]*\)).*/\1/p' | sed 's/version //'))"
if [ "${SKIP_EMIT_MANIFEST:-0}" != "1" ]; then
  "$PY" -B "$SRC_DIR/emit_manifest.py" "ziglang $TC"
fi
echo "Built all fx30_601 helpers under $KIT_DIR"
