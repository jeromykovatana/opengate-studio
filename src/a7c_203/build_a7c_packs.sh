#!/usr/bin/env bash
# Build Sony a7C Mark I (ILCE-7C v2.03) Kit v10 volatile-RAM helpers and emit kits/a7c_203/manifest.json.
set -euo pipefail

SRC_DIR="$(cd "$(dirname "$0")" && pwd)"
STUDIO_ROOT="$(cd "$SRC_DIR/../.." && pwd)"
KIT_DIR="${KIT_OUT_DIR:-$STUDIO_ROOT/kits/a7c_203}"
READ_C="$SRC_DIR/a7c_read.c"
WRITE_C="$SRC_DIR/a7c_write.c"

if [[ -n "${ZIG_PY:-}" ]]; then
  PY="$ZIG_PY"
elif [[ -n "${ZIG_PYTHON:-}" ]]; then
  PY="$ZIG_PYTHON"
elif [[ -x "$STUDIO_ROOT/.venv/bin/python" ]]; then
  PY="$STUDIO_ROOT/.venv/bin/python"
else
  PY="$(command -v python3)"
fi

mkdir -p "$KIT_DIR"
if [[ "${SKIP_GEN:-0}" != "1" ]]; then
  PYTHONDONTWRITEBYTECODE=1 "$PY" -B "$SRC_DIR/gen_a7c_packs.py"
fi

# Note: keep .comment (no -fno-ident) so clean-room / reproducible build checks retain the clang 18.1.6 marker.
CC_BASE=(
  "$PY" -B -m ziglang cc
  -target arm-linux-gnueabi -mcpu=cortex_a5-neon-vfp2-vfp3-vfp4 -marm -mno-unaligned-access
  -std=gnu11 -Wall -Wextra -Werror
  -fPIC -fvisibility=hidden -shared -nostdlib -ffreestanding
  -fno-stack-protector -fno-builtin -fno-unwind-tables -fno-asynchronous-unwind-tables
  -Wl,-soname,libJit.so -Wl,--no-undefined -Wl,-z,now -Wl,--build-id=none
  -g0 -s -Wl,-z,max-page-size=4096
)

"${CC_BASE[@]}" -O1 -I "$SRC_DIR" -DDUMP=0 -DREADER_NAME='"a7cread"' -DMODEL_NAME='"ILCE-7C"' -DFW_VER='"2.03"' -DEXPECTED_H='"a7c_expected.h"' \
  "$READ_C" -o "$KIT_DIR/libJit_a7c_check.so"
"${CC_BASE[@]}" -Os -I "$SRC_DIR" -DDUMP=1 -DREADER_NAME='"a7cread"' -DMODEL_NAME='"ILCE-7C"' -DFW_VER='"2.03"' -DEXPECTED_H='"a7c_expected.h"' \
  "$READ_C" -o "$KIT_DIR/libJit_a7c_dump.so"

"${CC_BASE[@]}" -O1 -I "$SRC_DIR" -DSTEP_NUM=1  -DIS_APPLY=1 '-DMP_H="expected_mp_dfediag_a7c_v1.h"'         "$WRITE_C" -o "$KIT_DIR/libJit_a7c_S1.so"
"${CC_BASE[@]}" -O1 -I "$SRC_DIR" -DSTEP_NUM=2  -DIS_APPLY=0 '-DMP_H="expected_mp_dfediag_a7c_v1.h"'         "$WRITE_C" -o "$KIT_DIR/libJit_a7c_S2.so"
"${CC_BASE[@]}" -O1 -I "$SRC_DIR" -DSTEP_NUM=5  -DIS_APPLY=1 '-DMP_H="expected_mp_ogdfe_a7c_v5.h"'           "$WRITE_C" -o "$KIT_DIR/libJit_a7c_L5.so"
"${CC_BASE[@]}" -O1 -I "$SRC_DIR" -DSTEP_NUM=6  -DIS_APPLY=0 '-DMP_H="expected_mp_ogdfe_a7c_v5.h"'           "$WRITE_C" -o "$KIT_DIR/libJit_a7c_L6.so"
"${CC_BASE[@]}" -O1 -I "$SRC_DIR" -DSTEP_NUM=1  -DIS_APPLY=1 '-DMP_H="expected_mp_nrmovoff_a7c_v1.h"'        "$WRITE_C" -o "$KIT_DIR/libJit_a7c_M1.so"
"${CC_BASE[@]}" -O1 -I "$SRC_DIR" -DSTEP_NUM=2  -DIS_APPLY=0 '-DMP_H="expected_mp_nrmovoff_a7c_v1.h"'        "$WRITE_C" -o "$KIT_DIR/libJit_a7c_M2.so"
"${CC_BASE[@]}" -O1 -I "$SRC_DIR" -DSTEP_NUM=1  -DIS_APPLY=1 '-DMP_H="expected_mp_scinetone_gamma_a7c_v1.h"' "$WRITE_C" -o "$KIT_DIR/libJit_a7c_C1.so"
"${CC_BASE[@]}" -O1 -I "$SRC_DIR" -DSTEP_NUM=2  -DIS_APPLY=0 '-DMP_H="expected_mp_scinetone_gamma_a7c_v1.h"' "$WRITE_C" -o "$KIT_DIR/libJit_a7c_C2.so"
"${CC_BASE[@]}" -O1 -I "$SRC_DIR" -DSTEP_NUM=16 -DIS_APPLY=1 '-DMP_H="expected_mp_outsz2560_a7c_v1.h"'       "$WRITE_C" -o "$KIT_DIR/libJit_a7c_L16.so"
"${CC_BASE[@]}" -O1 -I "$SRC_DIR" -DSTEP_NUM=17 -DIS_APPLY=0 '-DMP_H="expected_mp_outsz2560_a7c_v1.h"'       "$WRITE_C" -o "$KIT_DIR/libJit_a7c_L17.so"
"${CC_BASE[@]}" -O1 -I "$SRC_DIR" -DSTEP_NUM=19 -DIS_APPLY=1 '-DMP_H="expected_mp_ogfile2560_a7c_v1.h"'      "$WRITE_C" -o "$KIT_DIR/libJit_a7c_L19.so"
"${CC_BASE[@]}" -O1 -I "$SRC_DIR" -DSTEP_NUM=20 -DIS_APPLY=0 '-DMP_H="expected_mp_ogfile2560_a7c_v1.h"'      "$WRITE_C" -o "$KIT_DIR/libJit_a7c_L20.so"
"${CC_BASE[@]}" -O1 -I "$SRC_DIR" -DSTEP_NUM=19 -DIS_APPLY=1 '-DMP_H="expected_mp_mp4_3x2_a7c_v1.h"'         "$WRITE_C" -o "$KIT_DIR/libJit_a7c_V19.so"
"${CC_BASE[@]}" -O1 -I "$SRC_DIR" -DSTEP_NUM=20 -DIS_APPLY=0 '-DMP_H="expected_mp_mp4_3x2_a7c_v1.h"'         "$WRITE_C" -o "$KIT_DIR/libJit_a7c_V20.so"
"${CC_BASE[@]}" -O1 -I "$SRC_DIR" -DSTEP_NUM=16 -DIS_APPLY=1 -DMP_ENABLE_UI_LIBS=1 -DMP_CACHE_SYNC=1 '-DMP_H="expected_mp_lcd32_a7c_v7.h"' "$WRITE_C" -o "$KIT_DIR/libJit_a7c_S16.so"
"${CC_BASE[@]}" -O1 -I "$SRC_DIR" -DSTEP_NUM=17 -DIS_APPLY=0 -DMP_ENABLE_UI_LIBS=1 -DMP_CACHE_SYNC=1 '-DMP_H="expected_mp_lcd32_a7c_v7.h"' "$WRITE_C" -o "$KIT_DIR/libJit_a7c_S17.so"

# Assert every .so fits within one Jiritsu upload packet (<= 65,520 bytes)
for so in "$KIT_DIR"/libJit_a7c_*.so; do
  sz=$(wc -c < "$so" | tr -d ' ')
  if [[ "$sz" -gt 65520 ]]; then
    echo "ERROR: $so size $sz exceeds 65520-byte packet cap" >&2
    exit 1
  fi
done

if [[ "${SKIP_EMIT_MANIFEST:-0}" != "1" ]]; then
  PYTHONDONTWRITEBYTECODE=1 "$PY" -B - "$KIT_DIR" <<'PYEOF'
import hashlib, json, sys
from pathlib import Path

kit = Path(sys.argv[1])
def meta(fname, level, summary):
    p = kit / fname
    raw = p.read_bytes()
    assert len(raw) <= 65520, f"{fname} size {len(raw)} > 65520"
    return {
        "file": fname,
        "sha256": hashlib.sha256(raw).hexdigest(),
        "size": len(raw),
        "level": level,
        "summary": summary,
    }

dev = kit / "DeviceInfo.xml"
man = {
    "schema_version": 1,
    "body_id": "a7c_203",
    "camera": "ILCE-7C (a7C)",
    "firmware": "2.03",
    "version_txt": "39119_08.2026013101",
    "toolchain": "ziglang 0.13.0 (clang 18.1.6)",
    "persistent_writes": False,
    "device_info": {
        "file": "DeviceInfo.xml",
        "sha256": hashlib.sha256(dev.read_bytes()).hexdigest(),
        "size": dev.stat().st_size,
    },
    "readonly": {
        "check": meta("libJit_a7c_check.so", 101, "Coherent read-only preflight check (a7cread_v2: DFE/sensor + MP4 3:2 + LCD/EVF 3:2 + NR + S-Cinetone + 2560)"),
        "dump": meta("libJit_a7c_dump.so", 102, "Coherent read-only diagnostic dump + DDR/camlog/VDF pages (a7cread_v2)"),
    },
    "packs": {
        "core_open_gate": {
            "label": "Core Squeezed Open Gate (DFE +624 Full 6000x4000 + LnkSGC Fix)",
            "required": True,
            "apply_steps": ["L5"],
            "putback_steps": ["L6"],
            "summary": "Squeezed 3840x2160 open-gate (+624 lines -> 4,000 active / 4,036 readout, y0=53, ny=2018, LnkSGC 3555->4179, NTSC 726x2030 / PAL 696x2030)",
        },
        "anamorphic_3x2": {
            "label": "Anamorphic 3:2 MP4 Aspect & XML Metadata (V19/V20)",
            "required": False,
            "default_enabled": True,
            "apply_steps": ["V19"],
            "putback_steps": ["V20"],
            "summary": "Writes 3:2 aspect into MP4 container (tkhd 3240x2160), VPRF SAR (27:32), comb_24/comb_25 profiles, and XML <VideoLayout aspectRatio=\"3:2\"/> while preserving Sony rtmd gyro",
        },
        "screen_3x2": {
            "label": "3:2 LCD & EVF Live View (S16/S17)",
            "required": False,
            "default_enabled": True,
            "apply_steps": ["S16"],
            "putback_steps": ["S17"],
            "summary": "Renders 3:2 Movie live view on Rear LCD (640x428) & OLED EVF (1024x682) via av-cam.bin VdfInputCmdSetYuvLayoutOption 0x169134 hook (LCD slot[1] & EVF slot[13] -> MAN Out 0,0,640,480 isCrop=2 with SMP cache sync) plus matching 3x3 grid & AF brackets (viewUnified2.so), leaving libObj.so, HDMI, Stills, Magnifier & Playback untouched",
        },
        "dfe_diag_guard": {
            "label": "DFE Refresh Guard & Logging (S1/S2)",
            "required": False,
            "default_enabled": False,
            "apply_steps": ["S1"],
            "putback_steps": ["S2"],
            "summary": "Standalone S-Ele Refresh norestart (.text branch) + DrvSgc0Start dfelog (0x0f) in volatile RAM",
        },
        "movie_nr_off": {
            "label": "Movie Noise Reduction Off (M1/M2)",
            "required": False,
            "default_enabled": False,
            "apply_steps": ["M1"],
            "putback_steps": ["M2"],
            "summary": "Bypasses CAMNRMOV Y/C noise reduction at all ISOs in volatile RAM",
        },
        "scinetone_gamma": {
            "label": "S-Cinetone Gamma Curve on PP Cine1 (C1/C2)",
            "required": False,
            "default_enabled": False,
            "apply_steps": ["C1"],
            "putback_steps": ["C2"],
            "summary": "Applies clean-room analytic 1025-entry S-Cinetone transfer LUT to GOT[0xa3d0] Slot 1 (Cine1) in volatile RAM",
        },
        "raster_2560": {
            "label": "True 3840x2560 3:2 Raster (Experimental)",
            "required": False,
            "default_enabled": False,
            "apply_steps": ["L16", "L19"],
            "putback_steps": ["L20", "L17"],
            "summary": "Experimental 3840x2560 output (hardware-tested: causes Cb/Cr YC buffer stripes on a7C without DmmConfig 0x36a/0x2db resize — leave OFF and use Core Squeezed Open Gate)",
        },
    },
    "steps": {
        "L5": meta("libJit_a7c_L5.so", 205, "Apply DFE +624 full 6000x4000 open-gate readout, LnkSGC window fix & NTSC/PAL timing (ogdfe_a7c_v5)"),
        "L6": meta("libJit_a7c_L6.so", 206, "Put back DFE +624 open-gate readout, LnkSGC window & timing (ogdfe_a7c_v5)"),
        "V19": meta("libJit_a7c_V19.so", 619, "Apply anamorphic 3:2 MP4 container/VPRF/comb/XML metadata (mp4_3x2_a7c_v1: 50 lm sites)"),
        "V20": meta("libJit_a7c_V20.so", 620, "Put back anamorphic 3:2 MP4 container/VPRF/comb/XML metadata (mp4_3x2_a7c_v1)"),
        "S16": meta("libJit_a7c_S16.so", 316, "Apply 3:2 Movie live view (av-cam.bin 0x169134 LCD slot[1] + EVF slot[13] isCrop=2 hook + SMP cache sync) + CmnViewAfDraw/Grid/Movie AF brackets (lcd32_a7c_v7: 6 av + 32 vu sites)"),
        "S17": meta("libJit_a7c_S17.so", 317, "Put back 16:9 Movie live view (av-cam.bin 0x169134 LCD/EVF hook + SMP cache sync) & grid/AF brackets (lcd32_a7c_v7)"),
        "S1": meta("libJit_a7c_S1.so", 301, "Apply DFE norestart + dfelog switches (dfediag_a7c_v1)"),
        "S2": meta("libJit_a7c_S2.so", 302, "Put back DFE norestart + dfelog switches (dfediag_a7c_v1)"),
        "C1": meta("libJit_a7c_C1.so", 401, "Apply analytic S-Cinetone LUT to Cine1 Bank 0/1 (scinetone_gamma_a7c_v1)"),
        "C2": meta("libJit_a7c_C2.so", 402, "Put back Cine1 Bank 0/1 stock LUTs (scinetone_gamma_a7c_v1)"),
        "M1": meta("libJit_a7c_M1.so", 501, "Apply Movie NR off bypass in CAMNRMOV (nrmovoff_a7c_v1)"),
        "M2": meta("libJit_a7c_M2.so", 502, "Put back Movie NR branches in CAMNRMOV (nrmovoff_a7c_v1)"),
        "L16": meta("libJit_a7c_L16.so", 216, "Apply movie output height 2160 -> 2560 (outsz2560_a7c_v1: 9 sites)"),
        "L17": meta("libJit_a7c_L17.so", 217, "Put back movie output height (outsz2560_a7c_v1)"),
        "L19": meta("libJit_a7c_L19.so", 219, "Apply encoder/muxer 3840x2560 tables (ogfile2560_a7c_v1: 20 av + 40 lm sites)"),
        "L20": meta("libJit_a7c_L20.so", 220, "Put back encoder/muxer 3840x2560 tables (ogfile2560_a7c_v1)"),
    },
}
(kit / "manifest.json").write_text(json.dumps(man, indent=2) + "\n", encoding="utf8", newline="\n")
print("Wrote", kit / "manifest.json")
for k, v in list(man["readonly"].items()) + list(man["steps"].items()):
    print(f"  {k:5s} {v['size']:6d} B  {v['sha256']}  {v['file']}")
PYEOF
fi
