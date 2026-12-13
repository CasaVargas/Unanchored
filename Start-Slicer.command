#!/bin/bash
set -eu
cd "$(dirname "$0")"
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
if [[ -x data/lan/bin/python ]]; then
    exec data/lan/bin/python tools/slicer.py
fi
exec python3 tools/slicer.py
