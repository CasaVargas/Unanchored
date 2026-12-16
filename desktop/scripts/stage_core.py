"""Stage the Unanchored core into a desktop build tree.

Writes O/core/: the same files the server image ships, the vendored ankerctl
protocol (built from a sealed snapshot and verified) and its notices.
Copies local files only. Never contacts a printer or the network.
"""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tools import vendor_protocol  # noqa: E402
from tools.local import REPO, LocalError  # noqa: E402

# Must match the repo files docker/Dockerfile.server COPYs (tests check it).
CORE_FILES = tuple(sorted(p.relative_to(ROOT).as_posix() for p in (ROOT / "tools").glob("*.py"))) + (
    "docker/setup_server.py",
    "docker/setup.html",
    "docker/signin.html",
    "Liberator.html",
    "sources.lock.json",
    "LICENSE",
)


def stage(snapshot, out, lock=None):
    """Build out/core from the repo and a sealed snapshot. Refuses an existing out."""
    out = Path(out)
    if out.exists():
        raise LocalError("Output folder already exists. Choose a new one.")
    if lock is None:
        lock = json.loads((ROOT / "sources.lock.json").read_text())
    out.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(dir=out.parent, prefix=".stage-"))
    try:
        core = staging / "core"
        for name in CORE_FILES:
            dst = core / name
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(ROOT / name, dst)
        vendor_protocol.build(snapshot, core / "bundle/ankerctl", lock)
        vendor_protocol.verify(core / "bundle/ankerctl", lock["sources"][REPO])
        vendor_protocol.notices(snapshot, core / "licenses", lock)
        os.chmod(staging, 0o755)            # mkdtemp is 0700
        staging.rename(out)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return out / "core"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path, default=ROOT / "data/snapshot")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        core = stage(args.snapshot, args.out)
    except (LocalError, ValueError, subprocess.CalledProcessError, OSError) as error:
        sys.exit(f"Cannot stage: {error}")
    print(f"Wrote {core}")


if __name__ == "__main__":
    main()
