#!/bin/sh
DIR="$(cd "$(dirname "$0")" && pwd)"
PY="$DIR/../../.venv/bin/python"
if [ ! -x "$PY" ]; then PY="python3"; fi
cd "$DIR" || exit 1
OUT_DIR="$DIR/../../sessions/persistent/fx3_702"
mkdir -p "$OUT_DIR"
echo "=== FX3 7.02 Persistent Install ==="
echo "REQUIRED BEFORE CONTINUING:"
echo "  1. compat_check and ram_test have ALREADY passed live on this FX3."
echo "  2. Camera Bluetooth is ON (Network -> Bluetooth -> Bluetooth Function: On)."
echo "  3. Camera is in stills mode, battery >= 50%."
echo ""
echo "macOS asks for your password: taking the camera over from its USB driver needs admin rights."
sudo /bin/bash -c 'trap : INT; out=$1; shift; "$@"; status=$?
  [ -d "$out" ] && chown -R "$SUDO_UID:$SUDO_GID" "$out"; exit $status' run "$OUT_DIR" "$PY" -I -B "$DIR/run_deploy_fx3.py" install --go
rc=$?
echo ""
echo "If OUTCOME: PERMANENT_INSTALL_DONE succeeded, pull the battery for 10s to verify cold boot."
echo "Finished (exit=$rc). Press Enter to close..."
read -r _
exit "$rc"
