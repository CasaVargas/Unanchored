"""One short M5 session per operation. Never load an account or save a raw ID."""
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from docker import setup_server as setup
from tools import local, paths


def registry():
    db = setup.Registry(paths.data_dir() / "printer-setup")
    if db.listing() or paths.bundled():
        return db
    # Seed an empty native registry from this project's local Docker volume.
    query = """import sqlite3,json
with sqlite3.connect('file:/state/printers.sqlite3?mode=ro',uri=True) as db:
    print(json.dumps(db.execute('SELECT id,fingerprint,name,ip,checked FROM printers').fetchall()))
"""
    try:
        host = os.environ.get("DOCKER_HOST") or subprocess.check_output(
            ["docker", "context", "inspect", "--format", "{{.Endpoints.docker.Host}}"],
            text=True, timeout=3, stderr=subprocess.DEVNULL).strip()
        if host.startswith("unix://"):
            rows = subprocess.check_output(
                ["docker", "compose", "exec", "-T", "liberator", "python", "-c", query],
                cwd=ROOT, timeout=5, stderr=subprocess.DEVNULL)
            with setup.database(db.file) as conn:
                conn.executemany("INSERT OR IGNORE INTO printers VALUES (?,?,?,?,?)", json.loads(rows))
    except (OSError, subprocess.SubprocessError, ValueError):
        pass  # Docker is optional.
    return db


def target(db, pid):
    with setup.database(db.file) as conn:
        row = conn.execute("SELECT ip,fingerprint FROM printers WHERE id=?", (pid,)).fetchone()
    if not row:
        raise ValueError("Choose a saved M5 first.")
    return row


def run_session(db, pid, code=None, *, start=False):
    python = ROOT / "data/lan/bin/python"
    if not python.exists() and paths.bundled():
        python = Path(sys.executable)
    if not python.exists():
        raise ValueError("Prepare the LAN environment in docs/local.md first.")
    ip, fingerprint = target(db, pid)
    with tempfile.TemporaryDirectory() as tmp:
        # Bundled: no bytecode, no environment, no user site, so nothing is written into the app.
        # UTF-8 mode so the child's messages match what this process decodes on Windows.
        flags = ["-B", "-E", "-s", "-X", "utf8"] if python == Path(sys.executable) and paths.bundled() else []
        cmd = [python, *flags, Path(__file__).resolve(), ip, fingerprint]
        if code is not None:
            path = Path(tmp) / "Liberator.gcode"
            path.write_bytes(code)
            cmd.extend(["--confirmed-start" if start else "--idle-and-replace-upload", path])
        try:
            # No inherited stdin: on Windows a child hangs at start-up while this process
            # is waiting to read the same pipe (serve.py --exit-with-stdin).
            result = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                                    timeout=180 if code else 20)
        except subprocess.TimeoutExpired:
            raise ValueError("LAN timeout. Check the printer before retrying.")
        if result.returncode:
            raise ValueError(result.stdout.strip() or "Session failed. Check the LAN environment.")
    if start:
        return {"message": "Start request acknowledged. Verify motion and first layer at the M5."}
    return {"message": "Data acknowledged. Verify storage at the M5. No start command sent."
            if code else "LAN session verified and closed. Print state unknown."}


def exchange(ip, fingerprint, path=None, *, start=False):
    packet = setup.discover(ip)
    if setup.identity(packet) != fingerprint:
        raise ValueError("Identity changed. Check the printer address.")
    with local.protocol() as modules:
        duid, _ = modules[0].Duid.parse(packet[4:])
        with local.session(modules, ip, str(duid), {}, True) as api:
            if path:
                local.upload(api, modules, Path(path), {})
                if start:
                    # Only after all data acknowledgments, in this same verified session.
                    api.aabb_request(b"", frametype=modules[0].FileTransfer.END, timeout=15)


if __name__ == "__main__":
    try:
        if len(sys.argv) == 3:
            exchange(*sys.argv[1:])
        elif len(sys.argv) == 5 and sys.argv[3] == "--confirmed-start":
            exchange(sys.argv[1], sys.argv[2], sys.argv[4], start=True)
        elif len(sys.argv) == 5 and sys.argv[3] == "--idle-and-replace-upload":
            exchange(sys.argv[1], sys.argv[2], sys.argv[4])
        else:
            sys.exit(2)
    except (local.LocalError, setup.SetupError, ValueError) as exc:
        print(exc)
        sys.exit(1)
    except (OSError, TimeoutError):
        print("M5 unreachable. Check power, IP and " + (
            "macOS Local Network access for Terminal." if sys.platform == "darwin" else "the network connection."))
        sys.exit(1)
