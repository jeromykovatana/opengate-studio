#!/bin/sh
DIR="$(cd "$(dirname "$0")" && pwd)"
PY="$DIR/../../.venv/bin/python"
if [ ! -x "$PY" ]; then PY="python3"; fi
cd "$DIR" || exit 1
OUT_DIR="$DIR/../../sessions/persistent/zve1_202"
mkdir -p "$OUT_DIR"
echo "=== ZV-E1 2.02 Button & Offset Probe (Read-Only, 4s Key Capture) ==="
echo "Hold your desired toggle button (e.g. C1 or Trash) during the 4s capture window."
echo "macOS asks for your password: taking the camera over from its USB driver needs admin rights."
sudo /bin/bash -c 'trap : INT; out=$1; shift; "$@"; status=$?
  [ -d "$out" ] && chown -R "$SUDO_UID:$SUDO_GID" "$out"; exit $status' run "$OUT_DIR" "$PY" -I -B "$DIR/run_deploy_zve1.py" probe --go
rc=$?
echo ""
echo "Finished (exit=$rc). Press Enter to close..."
read -r _
exit "$rc"
