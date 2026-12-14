#!/bin/bash
# Package the Unanchored macOS app: Unanchored.app and a universal .dmg.
#
#   desktop/scripts/package_macos.sh [LOCK-DIR]
#
# LOCK-DIR is the sealed desktop snapshot (desktop.lock.json), default
# data/desktop, or UNANCHORED_LOCK_DIR. UNANCHORED_SNAPSHOT is the sealed sources
# snapshot for the core, default data/snapshot. PYTHON picks the interpreter
# that runs the build scripts, default python3.
#
# Signing and notarization come only from the environment. Nothing secret is
# stored here.
#   UNANCHORED_SIGN_IDENTITY   a Developer ID Application identity in the keychain.
#                              Unset: the app is signed ad hoc and not notarized.
#   UNANCHORED_NOTARY_PROFILE  a notarytool keychain profile (local), or
#   APPLE_API_KEY_PATH, APPLE_API_KEY_ID, APPLE_API_ISSUER (CI).
#
# The runtime (desktop/build/runtime) and tools (desktop/build/tools) are built
# from the sealed snapshot once and reused when present. Delete them, or set
# UNANCHORED_REBUILD=1, to build them again. The core is staged fresh each run.
#
# Each step stops the script on failure. Writes under desktop/build, the Tauri
# target folder and dist/. Never contacts a printer.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
DESKTOP="$ROOT/desktop"
SCRIPTS="$DESKTOP/scripts"
BUILD="$DESKTOP/build"
STAGE="$BUILD/stage"
TAURI="$DESKTOP/src-tauri"
PYTHON="${PYTHON:-python3}"
LOCK_DIR="${1:-${UNANCHORED_LOCK_DIR:-$ROOT/data/desktop}}"
SNAPSHOT="${UNANCHORED_SNAPSHOT:-$ROOT/data/snapshot}"
REBUILD="${UNANCHORED_REBUILD:-0}"
identity="${UNANCHORED_SIGN_IDENTITY:-}"
export PATH="$HOME/.cargo/bin:/opt/homebrew/opt/rustup/bin:$PATH"

step() { printf '\n== %s\n' "$*"; }
fail() { printf 'package_macos: %s\n' "$*" >&2; exit 1; }

VERSION="$("$PYTHON" -c 'import json, sys; print(json.load(open(sys.argv[1]))["version"])' "$TAURI/tauri.conf.json")"
[ -n "$VERSION" ] || fail "no version in tauri.conf.json"

# 1. Core: the repo files and the vendored ankerctl protocol.
step "1/10 stage the core"
rm -rf "$BUILD/core-stage"
"$PYTHON" "$SCRIPTS/stage_core.py" --snapshot "$SNAPSHOT" --out "$BUILD/core-stage"

# 2. Python runtime.
step "2/10 Python runtime"
if [ "$REBUILD" = 1 ]; then rm -rf "$BUILD/runtime"; fi
if [ -x "$BUILD/runtime/python/bin/python3" ]; then
    echo "Reusing $BUILD/runtime"
else
    rm -rf "$BUILD/runtime"
    "$PYTHON" "$SCRIPTS/build_runtime.py" --lock-dir "$LOCK_DIR" --out "$BUILD/runtime"
fi

# 3. Mosquitto and FFmpeg.
step "3/10 tools"
if [ "$REBUILD" = 1 ]; then rm -rf "$BUILD/tools"; fi
if [ -x "$BUILD/tools/bin/mosquitto" ] && [ -x "$BUILD/tools/bin/ffmpeg" ] && [ -d "$BUILD/tools/licenses" ]; then
    echo "Reusing $BUILD/tools"
else
    rm -rf "$BUILD/tools"
    "$PYTHON" "$SCRIPTS/build_tools.py" "$LOCK_DIR" "$BUILD/tools"
fi

# 4. Assemble desktop/build/stage/{core,python,bin,licenses}.
step "4/10 assemble the stage"
rm -rf "$STAGE"
mkdir -p "$STAGE/licenses/wheels"
cp -R "$BUILD/core-stage/core" "$STAGE/core"
cp -R "$BUILD/runtime/python" "$STAGE/python"
cp -R "$BUILD/tools/bin" "$STAGE/bin"
cp "$BUILD/core-stage/core/licenses/"* "$STAGE/licenses/"
cp "$BUILD/tools/licenses/"* "$STAGE/licenses/"
cp "$STAGE/python/lib/python3.12/LICENSE.txt" "$STAGE/licenses/python-LICENSE.txt"
for info in "$STAGE"/python/lib/python3.12/site-packages/*.dist-info; do
    name="$(basename "$info" .dist-info)"
    dest="$STAGE/licenses/wheels/$name"
    mkdir -p "$dest"
    if [ -d "$info/licenses" ]; then cp -R "$info/licenses/." "$dest/"; fi
    for file in "$info"/LICEN[CS]E* "$info"/COPYING* "$info"/NOTICE* "$info"/AUTHORS*; do
        if [ -f "$file" ]; then cp "$file" "$dest/"; fi
    done
    # A few wheels ship no licence file and only name the licence in METADATA.
    if [ -z "$(ls -A "$dest")" ]; then
        [ -f "$info/METADATA" ] || fail "$name has no licence file and no METADATA"
        cp "$info/METADATA" "$dest/METADATA.txt"
        echo "note: $name has no licence file; kept its METADATA, which names the licence"
    fi
done
"$PYTHON" "$SCRIPTS/rust_notices.py" "$TAURI" "$STAGE/licenses/THIRD-PARTY-RUST.txt"

# 5. Build the universal app. The Tauri bundler signs and notarizes when it sees
# Apple variables. This script does both itself, so they are hidden from it.
step "5/10 tauri build"
if [ ! -d "$DESKTOP/node_modules/@tauri-apps/cli" ]; then (cd "$DESKTOP" && npm ci); fi
# Panic locations name source files. Remap the build machine's paths (rustc
# applies the last matching prefix, so the most specific comes last).
CARGO_DIR="${CARGO_HOME:-$HOME/.cargo}"
export RUSTFLAGS="${RUSTFLAGS:-} --remap-path-prefix=$HOME=/home --remap-path-prefix=$CARGO_DIR=/cargo --remap-path-prefix=$ROOT=/unanchored"
(cd "$DESKTOP" && env -u APPLE_SIGNING_IDENTITY -u APPLE_CERTIFICATE -u APPLE_ID \
    -u APPLE_PASSWORD -u APPLE_TEAM_ID -u APPLE_API_KEY -u APPLE_API_KEY_PATH \
    -u APPLE_API_KEY_ID -u APPLE_API_ISSUER \
    npm run tauri build -- --target universal-apple-darwin --bundles app)
APP="$TAURI/target/universal-apple-darwin/release/bundle/macos/Unanchored.app"
[ -d "$APP" ] || fail "no app at $APP"

# 6. Sign inside out: every Mach-O under Contents/Resources (deepest first),
# then the main binary with the entitlements, then the app. With an identity
# the hardened runtime is on. Ad hoc it is off: the hardened runtime turns on
# library validation, and ad hoc code has no Team ID, so Python could not load
# its own extension modules. A signed build is the one that tests it.
step "6/10 sign"
if [ -n "$identity" ]; then
    sign=(--options runtime --timestamp --sign "$UNANCHORED_SIGN_IDENTITY")
    echo "Signing with the identity in UNANCHORED_SIGN_IDENTITY"
else
    sign=(--sign -)
    echo "Signing ad hoc (UNANCHORED_SIGN_IDENTITY is not set)"
fi
machos="$BUILD/macho-list.txt"
"$PYTHON" - "$APP/Contents/Resources" "$SCRIPTS" > "$machos" <<'PY'
import sys
from pathlib import Path
sys.path.insert(0, sys.argv[2])
from universal import is_macho
root = Path(sys.argv[1])
found = [p for p in root.rglob("*") if p.is_file() and not p.is_symlink() and is_macho(p)]
# deepest first, then by path so the order is stable
for path in sorted(found, key=lambda p: (-len(p.parts), str(p))):
    print(path)
PY
while IFS= read -r file; do
    codesign --force "${sign[@]}" "$file"
done < "$machos"
echo "Signed $(wc -l < "$machos" | tr -d ' ') Mach-O files in Contents/Resources"
codesign --force "${sign[@]}" \
    --entitlements "$TAURI/entitlements.plist" "$APP/Contents/MacOS/unanchored"
codesign --force "${sign[@]}" \
    --entitlements "$TAURI/entitlements.plist" "$APP"
codesign --verify --deep --strict --verbose=2 "$APP"

# 7. Check the bundle: architectures, minimum macOS, loads, licences, plist.
step "7/10 check the bundle"
"$PYTHON" "$SCRIPTS/check_bundle.py" "$APP"

# 8. The app starts its own core and stops it.
step "8/10 self-test"
out="$("$APP/Contents/MacOS/unanchored" --self-test)" || fail "self-test failed: $out"
echo "$out"
case "$out" in *"self-test ok"*) ;; *) fail "self-test did not report ok" ;; esac

# 9. The disk image.
step "9/10 dmg"
DMG="$ROOT/dist/Unanchored-$VERSION-macos-universal.dmg"
mkdir -p "$ROOT/dist"
rm -f "$DMG"
hdiutil create -volname Unanchored -srcfolder "$APP" -format UDZO "$DMG"
if [ -n "$identity" ]; then
    codesign --force --timestamp --sign "$UNANCHORED_SIGN_IDENTITY" "$DMG"
fi

# 10. Notarize and staple, only with an identity and notary credentials.
step "10/10 notarize"
notary=()
if [ -n "${UNANCHORED_NOTARY_PROFILE:-}" ]; then
    notary=(--keychain-profile "$UNANCHORED_NOTARY_PROFILE")
elif [ -n "${APPLE_API_KEY_PATH:-}" ] && [ -n "${APPLE_API_KEY_ID:-}" ] && [ -n "${APPLE_API_ISSUER:-}" ]; then
    notary=(--key "$APPLE_API_KEY_PATH" --key-id "$APPLE_API_KEY_ID" --issuer "$APPLE_API_ISSUER")
fi
if [ -n "$identity" ] && [ "${#notary[@]}" -gt 0 ]; then
    xcrun notarytool submit "$DMG" "${notary[@]}" --wait
    xcrun stapler staple "$DMG"
    spctl -a -vvv -t open --context context:primary-signature "$DMG"
    echo "Notarized and stapled"
else
    echo "Not notarized: needs UNANCHORED_SIGN_IDENTITY and a notary profile or API key"
fi

printf '\nApp: %s\nDMG: %s\n' "$APP" "$DMG"
du -sh "$APP" "$DMG"
