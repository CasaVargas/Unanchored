#!/bin/bash
# Watch the M5 camera for failing prints with the local model. Needs
# Start-Slicer.command running and Docker Desktop. See docs/failure-detection.md.
set -eu
cd "$(dirname "$0")"
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
echo "Starting the local failure-detection model. The first run downloads it."
docker compose -f compose.watch.yaml up -d --build
action=none
read -r -p "Pause the print automatically when it looks like it is failing? [y/N] " answer
case "$answer" in [yY]*) action=pause ;; esac
notify='osascript -e "display notification \"$LIBERATOR_WATCH_EVENT ($LIBERATOR_WATCH_LEVEL)\" with title \"Unanchored print watch\" sound name \"Basso\""'
exec python3 tools/watch.py --liberator --on-failing "$action" --on-alert "$notify" "$@"
