#!/usr/bin/env python3
"""Run the whole app from one process. Used by the desktop app and the container.

Loopback only, unless --lan. LAN mode is for the container: it listens on
every interface and needs a session from the access token, except for
/health, the sign-in page and the upload-host routes (which need their API key).
"""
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
RESERVED = {errno.EACCES, 10013}        # Windows can set a port range aside: WSAEACCES
sys.path.insert(0, str(ROOT))


def watch_stdin(stream, stop):
    """Call stop() once the stream reaches EOF. Reads and discards, prints nothing."""
    def wait():
        try:
            while stream.read(4096):
                pass
        except (OSError, ValueError):
            pass            # a closed or broken pipe counts as the parent going away
        stop()
    thread = threading.Thread(target=wait, daemon=True)
    thread.start()
    return thread


def free(bind, port):
    """False when another program has the port, or the system keeps it."""
    from tools import slicer
    try:
        slicer.Server((bind, port), None).server_close()
    except OSError as exc:
        return not {exc.errno, getattr(exc, "winerror", None)} & (IN_USE | RESERVED)
    return True


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    try:
        port = int(os.environ.get("UNANCHORED_PORT", 4472))
    except ValueError:
        parser.error("UNANCHORED_PORT must be a number.")
    parser.add_argument("--data", help="Directory for app state (sets UNANCHORED_DATA).")
    parser.add_argument("--bind", default=None, help="Only 127.0.0.1, unless --lan.")
    parser.add_argument("--port", type=int, default=port,
                        help="0 picks a free port. Default: UNANCHORED_PORT or 4472.")
    parser.add_argument("--or-free-port", action="store_true",
                        help="Use a free port when --port is taken. The desktop app uses this.")
    parser.add_argument("--open", action="store_true", help="Open the browser.")
    parser.add_argument("--lan", action="store_true",
                        help="Listen on the network. Needs UNANCHORED_HOSTS and an access token.")
    parser.add_argument("--exit-with-stdin", action="store_true",
                        help="Stop when standard input closes. The desktop app uses this.")
    args = parser.parse_args(argv)
    if args.lan:
        bind = args.bind or "0.0.0.0"
    elif args.bind not in (None, "127.0.0.1"):
        print("Only 127.0.0.1 is allowed.", file=sys.stderr)
        return 2
    else:
        bind = "127.0.0.1"
    if args.data:
        os.environ["UNANCHORED_DATA"] = str(Path(args.data).expanduser())
    from tools import access, paths, slicer  # after the env var: modules read paths at import

    def unwritable():
        hint = " The container runs as user 99:100." if paths.bundled() else ""
        print(f"Could not start: check the data folder {paths.data_dir()} is writable.{hint}", file=sys.stderr)
        return 1

    if args.lan:
        names = [n for n in map(slicer.host_name, os.environ.get("UNANCHORED_HOSTS", "").split(",")) if n]
        if not names:
            print("Set UNANCHORED_HOSTS to the names and addresses you use to open Unanchored.", file=sys.stderr)
            return 2
        try:
            # Popped, so child processes (session child, FFmpeg, Mosquitto) never inherit it.
            token, where = access.load_token(paths.data_dir(), os.environ.pop("UNANCHORED_TOKEN", None))
        except ValueError as exc:
            print(exc, file=sys.stderr)
            return 2
        except OSError:
            return unwritable()

    if args.or_free_port and not free(bind, args.port):
        args.port = 0
    try:
        server = slicer.build(bind=bind, port=args.port)
    except OSError as exc:
        if exc.errno in IN_USE or getattr(exc, "winerror", None) in IN_USE:
            print(f"Port {args.port} is in use. Is Unanchored already running?", file=sys.stderr)
            return 1
        return unwritable()
    if args.lan:
        slicer.enable_lan(server, token, names)
        print(f"LAN mode. The access token is in {where}.", file=sys.stderr, flush=True)

    def stop_server():
        # shutdown() blocks until serve_forever returns, so never call it on this thread.
        threading.Thread(target=server.shutdown, daemon=True).start()

    signal.signal(signal.SIGTERM, lambda signum, frame: stop_server())
    signal.signal(signal.SIGINT, lambda signum, frame: stop_server())
    if args.exit_with_stdin:
        watch_stdin(sys.stdin.buffer, stop_server)

    def ready(port):
        print(json.dumps({"ready": True, "port": port}), flush=True)

    slicer.run(server, open_browser=args.open, ready=ready)
    return 0


if __name__ == "__main__":
    sys.exit(main())
