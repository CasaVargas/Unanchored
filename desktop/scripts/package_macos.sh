#!/bin/bash
# Package the Unanchored macOS app: Unanchored.app and a universal .dmg.
#
#   desktop/scripts/package_macos.sh [LOCK-DIR]
#   desktop/scripts/package_macos.sh --sign-only APP     step 6 alone (tests)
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
#   APPLE_ID, APPLE_PASSWORD, APPLE_TEAM_ID  an Apple ID with an app-specific
#                              password (CI, the CasaVargas org secrets), or
#   APPLE_API_KEY_PATH, APPLE_API_KEY_ID, APPLE_API_ISSUER  an App Store Connect key.
#
# The runtime (desktop/build/runtime) and tools (desktop/build/tools) are reused
# only when their .inputs stamp matches the sealed lock, build scripts and
# requirements. A signed build, or UNANCHORED_REBUILD=1, always builds them
# again. The core is staged fresh each run.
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
identity="${UNANCHORED_SIGN_IDENTITY:-}"

step() { printf '\n== %s\n' "$*"; }
fail() { printf 'package_macos: %s\n' "$*" >&2; exit 1; }

# Step 6. Sign inside out: every Mach-O under Contents/Resources (deepest
# first), then the main binary with the entitlements, then the app. No --deep.
# With an identity the hardened runtime is on and a secure timestamp is added,
# and every signature is checked for both and for one Team ID. Ad hoc the
# hardened runtime is off: it turns on library validation, and ad hoc code has
# no Team ID, so Python could not load its own extension modules.
sign_app() {
    local app="$1" list
    local sign
    if [ -n "$identity" ]; then
        sign=(--options runtime --timestamp --sign "$UNANCHORED_SIGN_IDENTITY")
        echo "Signing with the identity in UNANCHORED_SIGN_IDENTITY"
    else
        sign=(--sign -)
        echo "Signing ad hoc (UNANCHORED_SIGN_IDENTITY is not set)"
    fi
    list="$(mktemp)"
    "$PYTHON" "$SCRIPTS/package_steps.py" machos "$app/Contents/Resources" > "$list"
    while IFS= read -r file; do
        codesign --force "${sign[@]}" "$file"
    done < "$list"
    echo "Signed $(wc -l < "$list" | tr -d ' ') Mach-O files in Contents/Resources"
    codesign --force "${sign[@]}" \
        --entitlements "$TAURI/entitlements.plist" "$app/Contents/MacOS/unanchored"
    codesign --force "${sign[@]}" --entitlements "$TAURI/entitlements.plist" "$app"
    codesign --verify --deep --strict --verbose=2 "$app"
    if [ -n "$identity" ]; then
        local files=()
        while IFS= read -r file; do files+=("$file"); done < "$list"
        "$PYTHON" "$SCRIPTS/package_steps.py" check-signatures ${files[@]+"${files[@]}"} \
            "$app/Contents/MacOS/unanchored" "$app" || fail "a signature is not ready for notarization"
    fi
    rm -f "$list"
}

if [ "${1:-}" = "--sign-only" ]; then
    [ -d "${2:-}" ] || fail "usage: package_macos.sh --sign-only APP"
    sign_app "$2"
    exit 0
fi

LOCK_DIR="${1:-${UNANCHORED_LOCK_DIR:-$ROOT/data/desktop}}"
SNAPSHOT="${UNANCHORED_SNAPSHOT:-$ROOT/data/snapshot}"
force=()
if [ "${UNANCHORED_REBUILD:-0}" = 1 ] || [ -n "${UNANCHORED_SIGN_IDENTITY:-}" ]; then force=(--force); fi
[ -f "$LOCK_DIR/desktop.lock.json" ] || fail "no sealed desktop.lock.json in $LOCK_DIR"
export PATH="$HOME/.cargo/bin:/opt/homebrew/opt/rustup/bin:$PATH"

VERSION="$("$PYTHON" -c 'import json, sys; print(json.load(open(sys.argv[1]))["version"])' "$TAURI/tauri.conf.json")"
[ -n "$VERSION" ] || fail "no version in tauri.conf.json"

# decide OUT INPUT...: print build or reuse.
decide() { "$PYTHON" "$SCRIPTS/package_steps.py" decide "$@" ${force[@]+"${force[@]}"}; }

# 1. Core: the repo files and the vendored ankerctl protocol.
step "1/10 stage the core"
rm -rf "$BUILD/core-stage"
"$PYTHON" "$SCRIPTS/stage_core.py" --snapshot "$SNAPSHOT" --out "$BUILD/core-stage"

# 2. Python runtime.
step "2/10 Python runtime"
runtime_inputs=("$LOCK_DIR/desktop.lock.json" "$SCRIPTS/build_runtime.py" "$SCRIPTS/universal.py"
                "$ROOT/tools/preserve.py"
                "$DESKTOP/requirements-macos.txt" "$DESKTOP/requirements-macos-build.txt")
# Captured first: inside [ ] a failing decide would not stop the script.
runtime_plan="$(decide "$BUILD/runtime" "${runtime_inputs[@]}")"
if [ "$runtime_plan" = reuse ]; then
    echo "Reusing $BUILD/runtime (inputs unchanged)"
else
    rm -rf "$BUILD/runtime"
    "$PYTHON" "$SCRIPTS/build_runtime.py" --lock-dir "$LOCK_DIR" --out "$BUILD/runtime"
    "$PYTHON" "$SCRIPTS/package_steps.py" stamp "$BUILD/runtime" "${runtime_inputs[@]}"
fi

# 3. Mosquitto and FFmpeg.
step "3/10 tools"
tools_inputs=("$LOCK_DIR/desktop.lock.json" "$SCRIPTS/build_tools.py" "$SCRIPTS/build_runtime.py"
              "$SCRIPTS/universal.py" "$ROOT/tools/preserve.py")
tools_plan="$(decide "$BUILD/tools" "${tools_inputs[@]}")"
if [ "$tools_plan" = reuse ]; then
    echo "Reusing $BUILD/tools (inputs unchanged)"
else
    rm -rf "$BUILD/tools"
    "$PYTHON" "$SCRIPTS/build_tools.py" "$LOCK_DIR" "$BUILD/tools"
    "$PYTHON" "$SCRIPTS/package_steps.py" stamp "$BUILD/tools" "${tools_inputs[@]}"
fi

# 4. Assemble desktop/build/stage/{core,python,bin,licenses}. A licence file
# name that two sources share stops the script.
step "4/10 assemble the stage"
rm -rf "$STAGE"
mkdir -p "$STAGE"
cp -R "$BUILD/core-stage/core" "$STAGE/core"
cp -R "$BUILD/runtime/python" "$STAGE/python"
cp -R "$BUILD/tools/bin" "$STAGE/bin"
"$PYTHON" "$SCRIPTS/licences.py" assemble "$STAGE/licenses" --python "$STAGE/python" \
    --from "$BUILD/core-stage/core/licenses" --from "$BUILD/tools/licenses"
"$PYTHON" "$SCRIPTS/rust_notices.py" "$TAURI" "$STAGE/licenses/THIRD-PARTY-RUST.txt"

# 5. Build the universal app. The Tauri bundler signs and notarizes when it sees
# Apple variables. This script does both itself, so they are hidden from it.
step "5/10 tauri build"
CARGO_DIR="${CARGO_HOME:-$HOME/.cargo}"
for path in "$HOME" "$CARGO_DIR" "$ROOT"; do
    case "$path" in *[[:space:]]*) fail "build path contains whitespace: $path" ;; esac
done
(cd "$DESKTOP" && npm ci)
# Panic locations name source files. Remap the build machine's paths (rustc
# applies the last matching prefix, so the most specific comes last).
export RUSTFLAGS="${RUSTFLAGS:-} --remap-path-prefix=$HOME=/home --remap-path-prefix=$CARGO_DIR=/cargo --remap-path-prefix=$ROOT=/unanchored"
(cd "$DESKTOP" && env -u APPLE_SIGNING_IDENTITY -u APPLE_CERTIFICATE -u APPLE_ID \
    -u APPLE_PASSWORD -u APPLE_TEAM_ID -u APPLE_API_KEY -u APPLE_API_KEY_PATH \
    -u APPLE_API_KEY_ID -u APPLE_API_ISSUER \
    npm run tauri build -- --target universal-apple-darwin --bundles app)
APP="$TAURI/target/universal-apple-darwin/release/bundle/macos/Unanchored.app"
[ -d "$APP" ] || fail "no app at $APP"

# 6. Sign (see sign_app above).
step "6/10 sign"
sign_app "$APP"

# 7. Check the bundle: architectures, minimum macOS, loads, licences, plist.
step "7/10 check the bundle"
"$PYTHON" "$SCRIPTS/check_bundle.py" "$APP"

# 8. The app starts its own core and stops it.
step "8/10 self-test"
out="$("$APP/Contents/MacOS/unanchored" --self-test)" || fail "self-test failed: $out"
echo "$out"
case "$out" in *"self-test ok"*) ;; *) fail "self-test did not report ok" ;; esac

# 9. The disk image: the app and a link to /Applications to drag it onto.
step "9/10 dmg"
DMG="$ROOT/dist/Unanchored-$VERSION-macos-universal.dmg"
DMG_ROOT="$BUILD/dmg-root"
rm -rf "$DMG_ROOT"
mkdir -p "$DMG_ROOT" "$ROOT/dist"
ditto "$APP" "$DMG_ROOT/Unanchored.app"
ln -s /Applications "$DMG_ROOT/Applications"
rm -f "$DMG"
hdiutil create -volname Unanchored -srcfolder "$DMG_ROOT" -format UDZO "$DMG"
if [ -n "$identity" ]; then
    codesign --force --timestamp --sign "$UNANCHORED_SIGN_IDENTITY" "$DMG"
fi

# 10. Notarize and staple, only with an identity and notary credentials.
step "10/10 notarize"
notary=()
if [ -n "${UNANCHORED_NOTARY_PROFILE:-}" ]; then
    notary=(--keychain-profile "$UNANCHORED_NOTARY_PROFILE")
elif [ -n "${APPLE_ID:-}" ] && [ -n "${APPLE_PASSWORD:-}" ] && [ -n "${APPLE_TEAM_ID:-}" ]; then
    notary=(--apple-id "$APPLE_ID" --password "$APPLE_PASSWORD" --team-id "$APPLE_TEAM_ID")
elif [ -n "${APPLE_API_KEY_PATH:-}" ] && [ -n "${APPLE_API_KEY_ID:-}" ] && [ -n "${APPLE_API_ISSUER:-}" ]; then
    notary=(--key "$APPLE_API_KEY_PATH" --key-id "$APPLE_API_KEY_ID" --issuer "$APPLE_API_ISSUER")
fi
if [ -n "$identity" ] && [ "${#notary[@]}" -gt 0 ]; then
    result="$(xcrun notarytool submit "$DMG" "${notary[@]}" --wait --output-format json)" || true
    status="$("$PYTHON" "$SCRIPTS/package_steps.py" notary-field "$result" status)"
    submission="$("$PYTHON" "$SCRIPTS/package_steps.py" notary-field "$result" id)"
    if [ "$status" != "Accepted" ]; then
        if [ -n "$submission" ]; then xcrun notarytool log "$submission" "${notary[@]}" || true; fi
        fail "notarization was not accepted (status: ${status:-none})"
    fi
    xcrun stapler staple "$DMG"
    xcrun stapler validate "$DMG"
    spctl -a -vvv -t open --context context:primary-signature "$DMG"
    echo "Notarized and stapled"
else
    echo "Not notarized: needs UNANCHORED_SIGN_IDENTITY and a notary profile, Apple ID or API key"
fi

printf '\nApp: %s\nDMG: %s\n' "$APP" "$DMG"
du -sh "$APP" "$DMG"
