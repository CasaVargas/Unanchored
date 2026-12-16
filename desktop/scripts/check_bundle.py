"""Check a built Unanchored.app before it is packaged.

Reads the bundle and runs lipo and otool on it. Writes nothing. Never contacts
a printer or the network. Exits 1 and prints each problem when one is found.
"""
import os
from pathlib import Path
import plistlib
import re
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from universal import BOTH, archs, is_macho  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
# Names under Contents/Resources/licenses/. The wheel licences are a folder.
REQUIRED_LICENCES = (
    "ankerctl-LICENSE.txt", "ankerctl-SOURCE.txt",
    "python-LICENSE.txt", "python-components.txt",
    "mosquitto-LICENSE.txt", "mosquitto-epl-v20", "mosquitto-edl-v10", "mosquitto-SOURCE.txt",
    "openssl-LICENSE.txt",
    "ffmpeg-COPYING.LGPLv2.1", "ffmpeg-SOURCE.txt",
    "THIRD-PARTY-RUST.txt",
)
WHEEL_LICENCES = "wheels"
ALLOWED_LOADS = ("/usr/lib/", "/System/", "@rpath/", "@loader_path/", "@executable_path/")


def version(text):
    """The full dotted version as a tuple without trailing zeros, so 12.0.1 > 12.0."""
    parts = [int(p) for p in re.findall(r"\d+", text)]
    while parts and parts[-1] == 0:
        parts.pop()
    return tuple(parts)


def otool(flag, path):
    try:
        result = subprocess.run(["otool", flag, str(path)], capture_output=True, text=True)
    except OSError as error:
        raise ValueError(f"otool failed: {error}")
    if result.returncode:
        raise ValueError("otool failed: " + (result.stderr.strip() or f"exit {result.returncode}"))
    return result.stdout


def minimums(path):
    """Every minimum macOS version in the file's load commands, one per slice."""
    found, cmd, mac = [], "", False
    for line in otool("-l", path).splitlines():
        words = line.split()
        if len(words) == 2 and words[0] == "cmd":
            cmd, mac = words[1], False
        elif len(words) == 2 and words[0] == "platform":
            mac = words[1] in ("1", "MACOS")
        elif len(words) == 2 and words[0] == "minos" and cmd == "LC_BUILD_VERSION" and mac:
            found.append(words[1])
        elif len(words) == 2 and words[0] == "version" and cmd == "LC_VERSION_MIN_MACOSX":
            found.append(words[1])
    return found


def loads(path):
    out = otool("-L", path)
    return [line.split(" (")[0].strip() for line in out.splitlines() if line.startswith(("\t", " "))]


def allowed_load(target):
    return target.startswith(ALLOWED_LOADS) and ".." not in target.split("/")


def check_macho(rel, path, problems):
    found = archs(path)
    if not BOTH <= found:
        problems.append(f"{rel}: needs arm64 and x86_64, has {' '.join(sorted(found)) or 'none'}")
    try:
        versions, targets = minimums(path), loads(path)
    except ValueError as error:
        problems.append(f"{rel}: {error}")
        return
    if len(versions) < max(len(found), 1):
        problems.append(f"{rel}: no minimum macOS version in every slice")
    for text in versions:
        if version(text) > version("12.0"):
            problems.append(f"{rel}: minimum macOS {text} is above 12.0")
    for target in dict.fromkeys(targets):
        if not allowed_load(target):
            problems.append(f"{rel}: loads {target}, outside the bundle and the system")


def check_licences(app, problems):
    folder = app / "Contents/Resources/licenses"
    for name in REQUIRED_LICENCES:
        path = folder / name
        rel = f"Contents/Resources/licenses/{name}"
        if not path.is_file():
            problems.append(f"{rel}: missing")
        elif path.stat().st_size == 0:
            problems.append(f"{rel}: empty")
    wheels = folder / WHEEL_LICENCES
    if not wheels.is_dir() or not any(p.is_file() and p.stat().st_size for p in wheels.rglob("*")):
        problems.append(f"Contents/Resources/licenses/{WHEEL_LICENCES}: missing or has no licences")


def check_plist(app, problems):
    path = app / "Contents/Info.plist"
    try:
        plist = plistlib.loads(path.read_bytes())
    except FileNotFoundError:
        problems.append("Contents/Info.plist: missing")
        return
    except Exception:
        problems.append("Contents/Info.plist: cannot be read")
        return
    if plist.get("LSMinimumSystemVersion") != "12.0":
        problems.append("Contents/Info.plist: LSMinimumSystemVersion must be 12.0")
    note = plist.get("NSLocalNetworkUsageDescription")
    if not isinstance(note, str) or not note.strip():
        problems.append("Contents/Info.plist: NSLocalNetworkUsageDescription must not be empty")


def builder_paths():
    """Paths of this build that must not end up in the app.

    On GitHub Actions the home folder is /Users/runner, which is also where
    every upstream wheel built on GitHub's runners was compiled, so prebuilt
    wheels name it. There only this build's own places under home count."""
    homes = {str(Path.home()), os.environ.get("HOME", "")} - {""}
    paths = {str(REPO)}
    if os.environ.get("GITHUB_ACTIONS") == "true":
        for home in homes:
            paths.update(f"{home}/{place}" for place in (".cargo", ".rustup", "Library/Caches"))
    else:
        paths |= homes
    return [p.encode() for p in paths if len(p) > 1]


def check(app, builder=None):
    """Problems found in the app, as plain strings. An empty list means it passes."""
    app = Path(app)
    contents = app / "Contents"
    needles = builder_paths() if builder is None else list(builder)
    problems = []
    if not contents.is_dir():
        return [f"{app.name}: no Contents folder"]
    for top, dirs, files in os.walk(contents):
        for name in dirs + files:
            path = Path(top, name)
            rel = path.relative_to(app).as_posix()
            if name == "__pycache__" or name.endswith((".pyc", ".pyo")):
                problems.append(f"{rel}: Python bytecode")
            if path.is_symlink() or path.is_dir():
                continue
            if is_macho(path):
                check_macho(rel, path, problems)
            data = path.read_bytes()
            for needle in needles:
                if needle in data:
                    problems.append(f"{rel}: contains the builder's path {needle.decode()}")
    check_licences(app, problems)
    check_plist(app, problems)
    return problems


def main(argv):
    if len(argv) != 2:
        print("usage: check_bundle.py Unanchored.app", file=sys.stderr)
        return 2
    problems = check(argv[1])
    for problem in problems:
        print(problem)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
