#!/usr/bin/env bash
# Run ankerctl's web UI natively on this Mac.
#
# Why native (not Docker): ankerctl needs network_mode: host for PPPP's asymmetric
# UDP LAN discovery. Docker Desktop for macOS runs containers in a VM, so "host" is
# the VM, not the Mac, and printer discovery silently fails. Running the Python app
# directly gives it real host networking.
#
# Idempotent: clones the source and builds the venv only if missing. Safe to re-run.
#
# Env overrides: PYTHON (default python3.11), FLASK_HOST (127.0.0.1), FLASK_PORT (4470).
set -euo pipefail

REPO_URL="https://github.com/Ankermgmt/ankermake-m5-protocol.git"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC="$HERE/vendor/ankermake-m5-protocol"
PY="${PYTHON:-python3.11}"
HOST="${FLASK_HOST:-127.0.0.1}"
PORT="${FLASK_PORT:-4470}"

# 1. Source (gitignored working tree)
if [ ! -d "$SRC/.git" ]; then
  echo "[*] Cloning ankerctl into vendor/ ..."
  git clone --depth 1 "$REPO_URL" "$SRC"
fi

# 2. venv + pinned deps
if [ ! -x "$SRC/.venv/bin/python" ]; then
  echo "[*] Creating venv ($PY) and installing requirements ..."
  "$PY" -m venv "$SRC/.venv"
  "$SRC/.venv/bin/python" -m pip install --quiet --upgrade pip
  "$SRC/.venv/bin/python" -m pip install --quiet -r "$SRC/requirements.txt"
fi

# 3. Run
cd "$SRC"
echo "[*] ankerctl web UI -> http://$HOST:$PORT   (Ctrl+C to stop)"
echo "[*] First time? Import your printer with:"
echo "    ./vendor/ankermake-m5-protocol/.venv/bin/python vendor/ankermake-m5-protocol/ankerctl.py config import"
echo "    (or upload login.json in the web UI)"
exec ./.venv/bin/python ankerctl.py webserver run --host "$HOST" --port "$PORT"
