#!/bin/bash
set -eu
umask 077
cd "$(dirname "$0")"
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
profile="$HOME/Library/Application Support/ankerctl/default.json"
if [[ -e "$profile" ]]; then
    echo "A local profile already exists. Use Camera in Unanchored."
    exit 0
fi
echo "One-time vendor login for your M5 camera and MQTT profile."
echo "Enter your details only here. The profile is saved in Application Support/ankerctl."
repo="Django1982/ankermake-m5-protocol"
revision=$(data/lan/bin/python -c 'import json; print(json.load(open("sources.lock.json"))["sources"]["Django1982/ankermake-m5-protocol"])')
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
git clone -q --no-checkout "data/snapshot/repos/$repo.bundle" "$work/app"
git -C "$work/app" checkout -q --detach "$revision"
data/lan/bin/python "$work/app/ankerctl.py" config login US
if [[ ! -s "$profile" ]]; then
    echo "No profile created. Check the sign-in result."
    exit 1
fi
echo "Profile saved. Select Camera in Unanchored."
