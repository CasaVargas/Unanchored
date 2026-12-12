#!/bin/bash
set -eu
cd "$(dirname "$0")"
export PATH="$PATH:$HOME/.docker/bin:/usr/local/bin:/opt/homebrew/bin:/Applications/Docker.app/Contents/Resources/bin"
export LIBERATOR_MAC_LAN=1
exec bash Start-Liberator.command
