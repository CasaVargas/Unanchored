#!/bin/bash
# Install a Linux package for real, use it, and remove it. For a throwaway container
# only: it installs programs and makes a test account.
#
#   docker run --rm -v "$PWD:/src:ro" -v "$OUT:/out" debian:12 /src/desktop/scripts/try_linux.sh PACKAGE
#
# PACKAGE is the .deb or the AppImage, as the container sees it. Knows Debian, Ubuntu
# and Fedora. Writes /out/window.png when there is an /out folder.
#
# Checks, as a user with a non-ASCII home folder: the self-test, the window and the core
# behind it, that the core listens on this computer only, that closing the window leaves
# nothing running, and that removing the app keeps the data folder. Never contacts a printer.
set -euo pipefail
package=${1:?usage: try_linux.sh PACKAGE}
[ -e /.dockerenv ] && [ "$(id -u)" = 0 ] || { echo "Runs as root in a throwaway container only" >&2; exit 1; }
export DEBIAN_FRONTEND=noninteractive LC_ALL=C.UTF-8
user=tester
home=/home/jörg
data=$home/.local/share/Unanchored

say() { printf '\n== %s\n' "$1"; }
fail() { echo "FAILED: $1" >&2; cat "$home/app.log" >&2 2>/dev/null || true; exit 1; }
as_user() { runuser -u "$user" -- env -i HOME="$home" PATH=/usr/bin:/bin:/usr/sbin LC_ALL=C.UTF-8 \
    XDG_RUNTIME_DIR="$home/run" DISPLAY=:9 APPIMAGE_EXTRACT_AND_RUN=1 TMPDIR="$home/tmp" "$@"; }
wait_until() { # what, seconds, command...
    local what=$1 seconds=$2; shift 2
    for _ in $(seq "$seconds"); do "$@" && return; sleep 1; done
    fail "timed out: $what"
}
# The app's processes. An AppImage runs from a folder it unpacks under TMPDIR.
running() { pgrep -u "$user" -f 'unanchored|serve\.py|mosquitto|AppRun|\.AppImage|WebKit' >/dev/null; }
stopped() { ! running; }
core() { pgrep -u "$user" -f 'python3 .*serve\.py' | head -1; }
# As the user: root in a container may not look into other users' processes.
listening() { as_user ss -Hltnp | grep "pid=$(core)," | awk '{print $4}'; }
listens() { [ -n "$(core)" ] && [ -n "$(listening)" ]; }
window() { as_user xdotool search --onlyvisible --name '^Unanchored$' >/dev/null 2>&1; }

say "Install"
useradd --home-dir "$home" --create-home "$user"
install -d -o "$user" -m 700 "$home/run" "$home/tmp"
case $package in
*.deb)
    app=/usr/bin/unanchored
    apt-get update -qq
    apt-get install -y -qq --no-install-recommends "$package" >/dev/null
    if ldd "$app" | grep "not found"; then fail "the package does not ask for every library it needs"; fi ;;
*.AppImage)
    app=$home/Unanchored.AppImage
    install -m 755 "$package" "$app" ;;
*) fail "$package is neither a .deb nor an AppImage" ;;
esac
# What this test needs. After the package, so its own dependencies are what gets checked.
# WebKitGTK expects fonts and graphics libraries that every desktop has.
if command -v apt-get >/dev/null; then
    apt-get update -qq
    apt-get install -y -qq --no-install-recommends xvfb xdotool openbox wmctrl imagemagick curl \
        iproute2 procps fonts-dejavu-core libegl1 libgl1 libgles2 libgbm1 libfontconfig1 libharfbuzz0b >/dev/null
else
    dnf install -y -q --setopt=install_weak_deps=False xorg-x11-server-Xvfb xdotool openbox wmctrl \
        ImageMagick curl iproute procps-ng dejavu-sans-fonts mesa-libEGL mesa-libGL libglvnd-gles mesa-libgbm \
        fontconfig harfbuzz >/dev/null 2>&1
fi

as_user Xvfb :9 -screen 0 1280x860x24 >/dev/null 2>&1 &
wait_until "a pretend screen" 20 test -S /tmp/.X11-unix/X9
as_user openbox >/dev/null 2>&1 &

say "Self-test"
as_user "$app" --self-test 2>&1 | tee "$home/app.log"
grep -q "self-test ok" "$home/app.log" || fail "the self-test"
[ -d "$data" ] || fail "no data folder at $data"
[ "$(stat -c %a "$data")" = 700 ] || fail "other users can open the data folder"

say "Open the window"
as_user "$app" > "$home/app.log" 2>&1 &
wait_until "the window" 60 window
wait_until "the core listening" 60 listens
echo "The core listens on $(listening)"
[ -z "$(listening | grep -v '^127\.0\.0\.1:')" ] || fail "the core listens beyond this computer"
curl -fsS "http://$(listening | head -1)/health" | tee "$home/health"; echo
grep -q '"protocol": *true' "$home/health" || fail "the core has no printer protocol"
# The dashboard's page asks the core for things once it runs. A blank window does not.
sleep 8
[ -d /out ] && as_user import -window root png:- > /out/window.png
colours=$(as_user import -window root -format '%k' info:-)
echo "The screen shows $colours colours"
[ "$colours" -gt 50 ] || fail "the window is blank"

say "Close the window"
as_user wmctrl -c Unanchored
wait_until "everything stopped" 30 stopped

say "Remove"
case $package in
*.deb) apt-get remove -y -qq unanchored >/dev/null; [ ! -e "$app" ] || fail "the app is still there" ;;
*) rm "$app" ;;
esac
[ -d "$data" ] || fail "removing the app removed the data folder"
echo "All checks passed"
