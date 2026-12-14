"""Build and verify a checksummed copy of the pinned ankerctl protocol.

Builds from a sealed snapshot only. Never contacts a printer or the network.
"""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

if __package__:
    from . import paths, preserve
    from .local import REPO, LocalError
else:
    import paths
    import preserve
    from local import REPO, LocalError

FILES = ("cli", "libflagship", "ssl/ankermake-mqtt.crt")
MANIFEST = "MANIFEST.sha256"


def location():
    env = os.environ.get("UNANCHORED_PROTOCOL")
    return Path(env) if env else paths.ROOT / "bundle/ankerctl"


def _listing(folder):
    found = {}
    for path in sorted(folder.rglob("*")):
        rel = path.relative_to(folder)
        if path.is_symlink() or not (path.is_dir() or path.is_file()):
            raise LocalError(f"Protocol folder has a link or special entry: {rel.as_posix()}")
        if "__pycache__" in rel.parts or path.suffix in (".pyc", ".pyo"):
            raise LocalError(f"Protocol folder has bytecode: {rel.as_posix()}")
        if path.is_file() and rel.as_posix() != MANIFEST:
            found[rel.as_posix()] = path
    return found


def build(snapshot, out, lock):
    snapshot, out = Path(snapshot), Path(out)
    if out.exists():
        raise LocalError("Output folder already exists. Choose a new one.")
    preserve.verify(snapshot, lock)
    bundle = snapshot / "repos" / (REPO + ".bundle")
    sha = lock["sources"][REPO]
    git = ["git", "-c", "protocol.allow=never", "-c", "protocol.file.allow=always"]
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run([*git, "clone", "-q", "--no-checkout", str(bundle), tmp], check=True)
        subprocess.run([*git, "-C", tmp, "checkout", "-q", sha, "--", *FILES], check=True)
        out.parent.mkdir(parents=True, exist_ok=True)
        staging = Path(tempfile.mkdtemp(dir=out.parent, prefix=".vendor-"))
        try:
            for name in FILES:
                src = Path(tmp) / name
                dst = staging / name
                dst.parent.mkdir(parents=True, exist_ok=True)
                if src.is_dir():
                    shutil.copytree(src, dst, ignore=shutil.ignore_patterns("__pycache__"))
                else:
                    shutil.copy2(src, dst)
            lines = [f"# commit {sha}"]
            lines += [f"{preserve.digest(p)}  {name}" for name, p in _listing(staging).items()]
            (staging / MANIFEST).write_text("\n".join(lines) + "\n")
            staging.rename(out)
        except BaseException:
            shutil.rmtree(staging, ignore_errors=True)
            raise


def verify(folder, sha):
    folder = Path(folder)
    manifest = folder / MANIFEST
    if not manifest.is_file():
        raise LocalError("Protocol folder has no manifest.")
    lines = manifest.read_text().splitlines()
    if not lines or lines[0] != f"# commit {sha}":
        raise LocalError("Protocol folder is not the pinned commit.")
    listed = {}
    for line in lines[1:]:
        digest, _, name = line.partition("  ")
        if len(digest) != 64 or not name:
            raise LocalError("Protocol manifest is malformed.")
        listed[name] = digest
    actual = _listing(folder)
    if set(actual) != set(listed):
        raise LocalError("Protocol folder files do not match the manifest.")
    for name, digest in listed.items():
        if preserve.digest(actual[name]) != digest:
            raise LocalError(f"Protocol file changed: {name}")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    cmd = sub.add_parser("build")
    cmd.add_argument("--snapshot", type=Path, default=paths.ROOT / "data/snapshot")
    cmd.add_argument("--out", type=Path, default=paths.ROOT / "bundle/ankerctl")
    args = parser.parse_args(argv)
    lock = json.loads((paths.ROOT / "sources.lock.json").read_text())
    try:
        build(args.snapshot, args.out, lock)
    except (LocalError, ValueError, subprocess.CalledProcessError, OSError) as error:
        sys.exit(f"Cannot build: {error}")
    print(f"Wrote {args.out}")


if __name__ == "__main__":
    main()
