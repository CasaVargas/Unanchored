#!/usr/bin/env bash
# Legacy online path. For isolated testing see README.md.
# Run ankerctl's web UI natively on this Mac.
#
# Fork choice: the stock Ankermgmt/ankermake-m5-protocol requires a login.json that
# the rebranded eufyMake Studio 3D no longer generates (upstream issues #161/#167/#173).
# We use the actively-maintained Django1982 fork, which logs in directly with your
# eufyMake email + password (web UI or `config login <COUNTRY>`), no login.json needed.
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

REPO_URL="https://github.com/Django1982/ankermake-m5-protocol.git"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SRC="$HERE/vendor/ankerctl"
PY="${PYTHON:-python3.11}"
HOST="${FLASK_HOST:-127.0.0.1}"
PORT="${FLASK_PORT:-4470}"

echo "Legacy reference launcher may use vendor services. See README.md for isolation." >&2
# 1. Source (gitignored working tree)
if [ ! -d "$SRC/.git" ]; then
  echo "[*] Cloning ankerctl into vendor/ ..."
  git clone --branch v1.13.0 --depth 1 "$REPO_URL" "$SRC"
fi

if [ "$(git -C "$SRC" rev-parse HEAD)" != "cc800e28e151cde71f13fd66c5be525b52310fa0" ]; then
  echo "Existing ankerctl differs from the audit baseline. Leaving your checkout untouched." >&2
fi

# 2. venv + upstream deps
if [ ! -x "$SRC/.venv/bin/python" ]; then
  echo "[*] Creating venv ($PY) and installing requirements ..."
  "$PY" -m venv "$SRC/.venv"
  "$SRC/.venv/bin/python" -m pip install --quiet --upgrade pip
  "$SRC/.venv/bin/python" -m pip install --quiet -r "$SRC/requirements.txt"
fi

# 3. Run
cd "$SRC"
echo "[*] ankerctl web UI -> http://$HOST:$PORT   (Ctrl+C to stop)"
echo "[*] First time? Log in with your eufyMake account (no login.json needed):"
echo "    - easiest: open the web UI above and use the login form (email + password + country), or"
echo "    - CLI: ./vendor/ankerctl/.venv/bin/python vendor/ankerctl/ankerctl.py config login US"
echo "[*] Prereq: the printer must be registered to that eufyMake account (phone app)."
exec ./.venv/bin/python ankerctl.py webserver run --host "$HOST" --port "$PORT"
