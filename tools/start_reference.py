"""Start only the pinned Apple Silicon reference build on an isolated LAN."""
import argparse
import json
import os
import platform
import subprocess
import tempfile

if __package__:
    from .preserve import LOCK, ROOT, digest
else:
    from preserve import LOCK, ROOT, digest

ASSET = "Django1982/ankermake-m5-protocol/v1.13.0/ankerctl-v1.13.0-macos-arm64.tar.gz"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--printer", type=int, required=True)
    parser.add_argument("--wan-blocked", action="store_true", required=True,
                        help="Confirm WAN isolation of Mac and printer before launch")
    args = parser.parse_args()
    if args.printer < 0:
        parser.error("Printer index must be nonnegative")
    if (platform.system(), platform.machine()) != ("Darwin", "arm64"):
        parser.error("Requires a native Apple Silicon Mac")
    archive = ROOT / "data/snapshot/releases" / ASSET
    if not archive.is_file() or digest(archive) != json.loads(LOCK.read_text())["assets"][ASSET]:
        parser.error("Missing or damaged build. Restore data/snapshot from the recovery ZIP.")
    print("Reference engine may attempt vendor connections. Keep WAN blocked.", flush=True)
    with tempfile.TemporaryDirectory() as temp:
        subprocess.run(["tar", "-xzf", archive, "-C", temp], check=True)
        env = dict(os.environ, PRINTER_INDEX=str(args.printer))
        return subprocess.call(["./ankerctl/ankerctl", "webserver", "run",
                                "--host", "127.0.0.1", "--port", "4470"], cwd=temp, env=env)


if __name__ == "__main__":
    raise SystemExit(main())
