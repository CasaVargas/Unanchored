#!/usr/bin/env python3
"""Run the whole app on loopback from one process. Used by the desktop app and the container."""
import argparse
import errno
import json
import os
from pathlib import Path
import signal
import sys
import threading

ROOT = Path(__file__).resolve().parents[1]
IN_USE = {errno.EADDRINUSE, 10048}      # 10048 is WSAEADDRINUSE on Windows
sys.path.insert(0, str(ROOT))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", help="Directory for app state (sets UNANCHORED_DATA).")
    parser.add_argument("--bind", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=4472, help="0 picks a free port.")
    parser.add_argument("--open", action="store_true", help="Open the browser.")
    args = parser.parse_args(argv)
    if args.bind != "127.0.0.1":
        print("Only 127.0.0.1 is allowed.", file=sys.stderr)
        return 2
    if args.data:
        os.environ["UNANCHORED_DATA"] = str(Path(args.data).expanduser())
    from tools import slicer  # after the env var: modules read paths at import

    try:
        server = slicer.build(bind=args.bind, port=args.port)
    except OSError as exc:
        if exc.errno in IN_USE or getattr(exc, "winerror", None) in IN_USE:
            print(f"Port {args.port} is in use. Is Unanchored already running?", file=sys.stderr)
        else:
            from tools import paths
            print(f"Could not start: check the data folder {paths.data_dir()} is writable.", file=sys.stderr)
        return 1

    def stop(signum, frame):
        # shutdown() blocks until serve_forever returns, so never call it on this thread.
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)

    def ready(port):
        print(json.dumps({"ready": True, "port": port}), flush=True)

    slicer.run(server, open_browser=args.open, ready=ready)
    return 0


if __name__ == "__main__":
    sys.exit(main())
