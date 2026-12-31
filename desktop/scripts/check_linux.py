"""Check an unpacked Linux package before it is kept.

    check_linux.py FOLDER              the folder that holds usr/

Reads the files only. Writes nothing. Never contacts a printer or the network.
Exits 1 and prints each problem when one is found. Needs readelf (binutils).
"""
import os
from pathlib import Path
import re
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_bundle  # noqa: E402
from ubuntu_packages import is_elf  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
PROGRAM = "usr/bin/unanchored"
APP = "usr/lib/Unanchored/"
REQUIRED = (PROGRAM, "usr/share/applications/Unanchored.desktop",
            *(APP + name for name in ("core/tools/serve.py", "core/bundle/ankerctl/ssl/ankermake-mqtt.crt",
                                      "python/bin/python3", "bin/mosquitto", "bin/ffmpeg")))
REQUIRED_LICENCES = (*check_bundle.REQUIRED_LICENCES, "libvpx-LICENSE", "libvpx-PATENTS",
                     "libvpx-SOURCE.txt", "gcc-NOTICE.txt")
# Only an AppImage holds these: what its system libraries and its own start code need.
APPIMAGE_LICENCES = ("appimage-packages.txt", "appimage-runtime-LICENSE.txt", "common-licenses/LGPL-2.1")
NOTES = ("doc/unanchored/copyright", "licenses/unanchored/LICENSE")
# Ready-made wheels. Their own build machine's paths are not this build's.
WHEELS = APP + "python/lib/python3.12/site-packages/"
# Ubuntu 22.04's C library, the oldest the app supports.
GLIBC = (2, 35)
SYSTEM = frozenset("""
    libc.so.6 libm.so.6 libpthread.so.0 libdl.so.2 libutil.so.1 librt.so.1 libresolv.so.2
    libgcc_s.so.1 ld-linux-x86-64.so.2
""".split())
# What the window program loads directly. The .deb's dependencies bring these.
WEBKIT = re.compile(r"lib(webkit2gtk-4\.1|javascriptcoregtk-4\.1|gtk-3|gdk-3|gdk_pixbuf-2\.0|soup-3\.0|"
                    r"cairo|cairo-gobject|dbus-1|pango-1\.0|pangocairo-1\.0|harfbuzz|atk-1\.0|"
                    r"g(lib|object|io|module|thread)-2\.0)\.so\.\d+")
# What an AppImage leaves to the system: graphics drivers must match it, and every desktop
# has the rest. From the AppImage project's list of libraries not to ship.
DESKTOP = frozenset("""
    libstdc++.so.6 libz.so.1 libexpat.so.1 libuuid.so.1 libcom_err.so.2 libgpg-error.so.0
    libX11.so.6 libX11-xcb.so.1 libxcb.so.1 libICE.so.6 libSM.so.6
    libGL.so.1 libEGL.so.1 libGLX.so.0 libGLdispatch.so.0 libOpenGL.so.0 libgbm.so.1 libdrm.so.2
    libfontconfig.so.1 libfreetype.so.6 libharfbuzz.so.0 libfribidi.so.0 libgmp.so.10
    libp11-kit.so.0 libwayland-client.so.0 libasound.so.2
""".split())


def readelf(option, path):
    return subprocess.run(["readelf", option, "-W", str(path)], capture_output=True, text=True,
                          check=True, env={**os.environ, "LC_ALL": "C"}).stdout


def loads(path):
    """The libraries a program or library asks for when it starts."""
    return set(re.findall(r"\(NEEDED\).*\[(.+)\]", readelf("-d", path)))


def newest_glibc(path):
    found = re.findall(r"GLIBC_(\d+)\.(\d+)", readelf("-V", path))
    return max(((int(a), int(b)) for a, b in found), default=(0, 0))


def builder_paths():
    """Paths of this build that must not end up in the app."""
    paths = {str(Path.home()), str(REPO / "desktop/build"), str(REPO / "desktop/src-tauri")}
    if os.environ.get("CARGO_HOME"):
        paths.add(os.environ["CARGO_HOME"])
    return [p.encode() for p in paths if len(p) > 5]


def allowed(rel, name, appimage, shipped):
    """May this file ask for this library?"""
    if name in SYSTEM:
        return True
    if rel.startswith(APP):
        return False
    if appimage:
        return name in shipped or name in DESKTOP
    return rel == PROGRAM and bool(WEBKIT.fullmatch(name))


def check_program(rel, path, appimage, shipped, problems):
    machine = re.search(r"Machine:\s+(.+)", readelf("-h", path))
    if not machine or "X86-64" not in machine.group(1):
        problems.append(f"{rel}: is not a 64-bit x86 program")
        return
    glibc = newest_glibc(path)
    if glibc > GLIBC:
        problems.append(f"{rel}: needs glibc {glibc[0]}.{glibc[1]}")
    for name in sorted(loads(path)):
        if not allowed(rel, name, appimage, shipped):
            problems.append(f"{rel}: loads {name}, which is not in the package or part of the system")


def check(root, builder=None):
    """Problems found in the unpacked package, as plain strings. An empty list means it passes."""
    root = Path(root)
    appimage = (root / "AppRun").exists()
    needles = builder_paths() if builder is None else builder
    problems = [f"{name}: missing" for name in REQUIRED if not (root / name).is_file()]
    links = sorted(p for p in root.rglob("*") if p.is_symlink())
    files = sorted(p for p in root.rglob("*") if p.is_file() and not p.is_symlink())
    problems += [f"{p.relative_to(root)}: broken link" for p in links if not p.exists()]
    shipped = {p.name for p in (*files, *links) if ".so" in p.name}
    for path in files:
        rel = path.relative_to(root).as_posix()
        if path.suffix in (".pyc", ".pyo"):
            problems.append(f"{rel}: Python bytecode")
        mode = path.stat().st_mode
        if not mode & 0o004 or mode & 0o002:
            problems.append(f"{rel}: other users of the computer cannot read it, or can change it")
        if is_elf(path):
            check_program(rel, path, appimage, shipped, problems)
        data = path.read_bytes()
        for needle in needles:
            if needle in data:
                problems.append(f"{rel}: contains the builder's path {needle.decode()}")
    licences = root / APP / "licenses"
    for name in (*REQUIRED_LICENCES, *(APPIMAGE_LICENCES if appimage else ())):
        if not (licences / name).is_file() or not (licences / name).stat().st_size:
            problems.append(f"licenses/{name}: missing or empty")
    wheels = licences / check_bundle.WHEEL_LICENCES
    if not any(p.is_file() and p.stat().st_size for p in wheels.rglob("*")):
        problems.append(f"licenses/{check_bundle.WHEEL_LICENCES}: missing or has no licences")
    # Debian and Ubuntu keep it in the first place, Fedora, openSUSE and Arch in the second.
    if not appimage and not any((root / "usr/share" / name).is_file() for name in NOTES):
        problems.append(f"usr/share/{NOTES[0]}: missing")
    return problems


def main(argv):
    if len(argv) != 2:
        print("usage: check_linux.py FOLDER", file=sys.stderr)
        return 2
    problems = check(argv[1])
    for problem in problems:
        print(problem)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
