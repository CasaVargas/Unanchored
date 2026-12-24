"""Small decisions for package_macos.sh and package_windows.py, kept here so they can be tested.

    package_steps.py decide OUT [--force] FILE...   print build or reuse
    package_steps.py stamp OUT FILE...              write OUT/.inputs
    package_steps.py machos ROOT                    Mach-O files, deepest first
    package_steps.py check-signatures FILE...       hardened runtime, timestamp, one team
    package_steps.py notary-field JSON KEY          one field of notarytool's JSON

A build output is reused only when OUT/.inputs holds the SHA-256 of the same
inputs (the sealed lock, the build scripts and the requirements). Reads local
files and runs `codesign -dv`. Writes only OUT/.inputs. Never contacts a
printer or the network.
"""
import hashlib
import json
from pathlib import Path
import plistlib
import re
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from universal import archs, is_macho  # noqa: E402

STAMP = ".inputs"


def digest(files):
    total = hashlib.sha256()
    for path in files:
        path = Path(path)
        if not path.is_file():
            raise ValueError(f"Build input missing: {path}")
        total.update(path.name.encode() + b"\0")
        total.update(hashlib.sha256(path.read_bytes()).hexdigest().encode() + b"\n")
    return total.hexdigest()


def decide(out, files, force=False):
    """'build' when forced, when out or its stamp is missing, or when an input changed."""
    current = digest(files)
    stamp = Path(out) / STAMP
    if force or not stamp.is_file():
        return "build"
    return "reuse" if stamp.read_text().strip() == current else "build"


def stamp(out, files):
    (Path(out) / STAMP).write_text(digest(files) + "\n")


def machos(root):
    root = Path(root)
    found = [p for p in root.rglob("*") if p.is_file() and not p.is_symlink() and is_macho(p)]
    # deepest first, then by path so the order is stable
    return sorted(found, key=lambda p: (-len(p.parts), str(p)))


CODE_FLAGS = re.compile(r"\bflags=0x[0-9a-fA-F]+\(([^)]*)\)")


def signature_problems(details):
    """details: label -> `codesign -dv --verbose=4` output. Empty list when all pass.

    The code flags sit in the CodeDirectory line, for example
    "CodeDirectory v=20500 size=640 flags=0x10000(runtime) hashes=9+7".
    """
    problems, teams = [], {}
    for label, text in details.items():
        fields = {}
        for line in text.splitlines():
            key, _, value = line.partition("=")
            fields.setdefault(key.strip(), value.strip())
        flags = CODE_FLAGS.search(text)
        if not flags or "runtime" not in flags.group(1).split(","):
            problems.append(f"{label}: no hardened runtime")
        if not fields.get("Timestamp"):
            problems.append(f"{label}: no secure timestamp")
        team = fields.get("TeamIdentifier", "")
        if not team or team == "not set":
            problems.append(f"{label}: no Team ID")
        teams.setdefault(team, []).append(label)
    if len(teams) > 1:
        problems.append("More than one Team ID: " + ", ".join(sorted(teams)))
    return problems


def slices(path):
    """The architectures to check: the file's own, or an app's main executable's."""
    path = Path(path)
    if path.is_dir():
        try:
            info = plistlib.loads((path / "Contents/Info.plist").read_bytes())
            path = path / "Contents/MacOS" / info["CFBundleExecutable"]
        except (OSError, KeyError, plistlib.InvalidFileException) as error:
            raise ValueError(f"{path}: no readable main executable in Info.plist ({error})")
    return sorted(archs(path)) if path.is_file() else []


def check_signatures(paths):
    """`codesign -dv` shows one slice, so each architecture is checked on its own."""
    details = {}
    for path in paths:
        for arch in slices(path) or [None]:
            command = ["codesign", "-dv", "--verbose=4"]
            if arch:
                command += ["--arch", arch]
            result = subprocess.run(command + [str(path)], capture_output=True, text=True)
            label = f"{path} ({arch})" if arch else str(path)
            details[label] = result.stdout + result.stderr
    return signature_problems(details)


def main(argv):
    if len(argv) < 2:
        sys.exit(__doc__)
    command, args = argv[1], argv[2:]
    try:
        if command == "decide":
            force = "--force" in args
            args = [a for a in args if a != "--force"]
            print(decide(args[0], args[1:], force))
        elif command == "stamp":
            stamp(args[0], args[1:])
        elif command == "machos":
            for path in machos(args[0]):
                print(path)
        elif command == "check-signatures":
            problems = check_signatures(args)
            for problem in problems:
                print(problem, file=sys.stderr)
            return 1 if problems else 0
        elif command == "notary-field":
            try:
                print(json.loads(args[0]).get(args[1], ""))
            except ValueError:
                print("")
        else:
            sys.exit(__doc__)
    except ValueError as error:
        sys.exit(f"package_steps: {error}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
