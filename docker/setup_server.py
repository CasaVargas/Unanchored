"""Local registry for previously networked M5 printers. No broker or account needed."""
import argparse
from contextlib import contextmanager
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from ipaddress import IPv4Address, IPv4Network
import json
from pathlib import Path
import re
import secrets
import socket
import sqlite3
import threading
import time

ROOT = Path(__file__).resolve().parent
LAN = tuple(map(IPv4Network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))
# Discovery request and identity reply only. See the pinned libflagship/pppp.py
# PktLanSearch and PktPunchPkt wire definitions. No session or control commands.
DISCOVER = bytes.fromhex("f1300000")
PORT = 32108


class SetupError(Exception):
    pass


def address(raw):
    try:
        ip = IPv4Address(raw) if isinstance(raw, str) else None
    except ValueError:
        ip = None
    if not ip or not any(ip in network for network in LAN):
        raise SetupError("Enter the printer’s private IPv4 address, for example 192.168.1.50.")
    return str(ip)


def identity(packet):
    if len(packet) != 24 or packet[:4] != bytes.fromhex("f1410014"):
        return None
    # The reference String.pack pads shorter fields with NUL bytes.
    if not (re.fullmatch(rb"[A-Za-z0-9]+\x00+", packet[4:12])
            and re.fullmatch(rb"[A-Za-z0-9]+\x00+", packet[16:22])
            and packet[22:] == bytes(2)):
        return None
    return hashlib.sha256(packet[4:]).hexdigest()


class NoReply(SetupError):
    pass


def probe(host):
    return identity(discover(host))


def discover(host):
    host = address(host)
    replies = 0
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
        for _ in range(2):
            sock.sendto(DISCOVER, (host, PORT))
            deadline = time.monotonic() + 1.5
            while (left := deadline - time.monotonic()) > 0:
                sock.settimeout(left)
                try:
                    packet, peer = sock.recvfrom(65535)
                except socket.timeout:
                    break
                except ConnectionResetError:
                    continue        # Windows: nothing listens there. The same as no reply.
                if peer[0] == host:
                    replies += 1
                    last_size = len(packet)
                    result = identity(packet)
                    if result:
                        return packet
    if replies:
        raise SetupError(f"Received {replies} UDP reply packet(s) from {host}. "
                         f"The last was {last_size} bytes. No recognized printer identity. "
                         "Confirm the address belongs to your M5.")
    raise NoReply(f"No UDP reply from {host} after two requests to port {PORT}.")


BRIDGE = ("127.0.0.1", 4472)


def check_via_mac(host, endpoint=BRIDGE):
    """Use the running Mac helper when available. Never mix probe paths mid-request."""
    host = address(host)
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as client:
        client.settimeout(6)
        try:
            client.connect(endpoint)
        except ConnectionRefusedError:
            return probe(host)
        try:
            client.sendall((host + "\n").encode())
            with client.makefile("rb") as stream:
                reply = stream.readline(512)
        except OSError as error:
            raise SetupError("Mac helper disconnected. Restart Start-Mac-LAN.command.") from error
    if not reply.endswith(b"\n"):
        raise SetupError("Mac helper stopped. Restart Start-Mac-LAN.command.")
    result = json.loads(reply)
    if "error" in result:
        raise SetupError(result["error"])
    if not re.fullmatch("[0-9a-f]{64}", result.get("fingerprint", "")):
        raise SetupError("Invalid identity from Mac helper.")
    return result["fingerprint"]


def relay(endpoint=BRIDGE):
    """Container side. The registry already serializes checks."""
    import errno
    import select
    import sys
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            listener.bind(endpoint)
        except OSError as exc:
            if exc.errno == errno.EADDRINUSE:
                raise SystemExit("A Mac helper is already running.") from exc
            raise
        listener.listen(1)
        print("READY", listener.getsockname()[1], flush=True)
        while True:
            ready, _, _ = select.select([listener, sys.stdin], [], [])
            if sys.stdin in ready:
                return
            client, _ = listener.accept()
            with client:
                client.settimeout(2)
                try:
                    with client.makefile("rb") as request:
                        host = address(request.readline(32).decode("ascii").strip())
                except (SetupError, UnicodeError, OSError):
                    continue
                print(host, flush=True)
                if not select.select([sys.stdin], [], [], 5)[0]:
                    return
                answer = sys.stdin.buffer.readline(512)
                if not answer:
                    return
                try:
                    client.sendall(answer)
                except OSError:
                    continue


def mac_helper():
    """Mac side. Only the fixed discovery request to a private IPv4 address is supported."""
    import subprocess
    import webbrowser
    cmd = ["docker", "compose", "exec", "-T", "liberator",
           "python", "/app/setup_server.py", "--relay"]
    with subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as proc:
        try:
            if proc.stdout.readline() != f"READY {BRIDGE[1]}\n":
                raise SystemExit("Could not start the Mac helper. Check the Docker messages above.")
            print("Mac LAN active. Leave this window open. Press Ctrl-C to stop.", flush=True)
            webbrowser.open("http://127.0.0.1:4471/")
            for line in proc.stdout:
                try:
                    result = {"fingerprint": probe(address(line.strip()))}
                    print("Mac received a compatible identity.", flush=True)
                except (SetupError, OSError) as error:
                    result = {"error": f"Mac check failed. {error}"}
                print(json.dumps(result), file=proc.stdin, flush=True)
            raise SystemExit("Mac connection closed. Restart Start-Mac-LAN.command to reconnect.")
        except KeyboardInterrupt:
            print("Mac helper stopped.")
        finally:
            proc.stdin.close()


@contextmanager
def database(file):
    """A connection that commits like sqlite3's own context manager, then closes.
    Windows cannot move or delete a file that is still open."""
    db = sqlite3.connect(file)
    try:
        with db:
            yield db
    finally:
        db.close()


class Registry:
    def __init__(self, directory, check=probe):
        directory.mkdir(parents=True, exist_ok=True)
        self.file = directory / "printers.sqlite3"
        self.check = check
        self.lock = threading.Lock()
        self.pending = {}
        with database(self.file) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS printers
                (id TEXT PRIMARY KEY, fingerprint TEXT UNIQUE NOT NULL,
                 name TEXT NOT NULL, ip TEXT UNIQUE NOT NULL, checked INTEGER NOT NULL)""")

    def listing(self):
        with database(self.file) as db:
            db.row_factory = sqlite3.Row
            return [dict(r) for r in db.execute(
                "SELECT id,name,ip,checked FROM printers ORDER BY name COLLATE NOCASE")]

    def action(self, op, body):
        if not self.lock.acquire(blocking=False):
            raise SetupError("Another check is running. Try again in a moment.")
        try:
            with database(self.file) as db:
                if op == "check":
                    host = address(body.get("ip"))
                    fingerprint = self.check(host)
                    # Only the latest confirmation may be used. Never store a raw device ID.
                    token = secrets.token_urlsafe(24)
                    self.pending = {token: (host, fingerprint, time.monotonic() + 120)}
                    exists = db.execute("SELECT name FROM printers WHERE fingerprint=?",
                                        (fingerprint,)).fetchone()
                    return {"ticket": token, "existing": exists[0] if exists else None}
                if op == "save":
                    value = self.pending.get(str(body.get("ticket")))
                    if not value or time.monotonic() > value[2]:
                        raise SetupError("The check expired. Go back and check the address again.")
                    name = body.get("name")
                    if not isinstance(name, str) or not 1 <= len(name.strip()) <= 48 or not name.isprintable():
                        raise SetupError("Choose a printer name with 1 to 48 visible characters.")
                    host, fingerprint, _ = value
                    if self.check(host) != fingerprint:
                        self.pending.clear()
                        raise SetupError("The device at that address changed. Check the printer again.")
                    try:
                        db.execute("""INSERT INTO printers VALUES (?,?,?,?,?)
                            ON CONFLICT(fingerprint) DO UPDATE SET name=excluded.name,
                            ip=excluded.ip,checked=excluded.checked""",
                            (secrets.token_hex(12), fingerprint, name.strip(), host, int(time.time())))
                    except sqlite3.IntegrityError:
                        raise SetupError("A different printer is saved at this IP. Verify its address before removing it.")
                    self.pending.clear()
                elif op in ("recheck", "forget"):
                    pid = str(body.get("id"))
                    row = db.execute("SELECT ip,fingerprint FROM printers WHERE id=?", (pid,)).fetchone()
                    if not row:
                        raise SetupError("Printer no longer saved. Reload this page.")
                    if op == "forget":
                        db.execute("DELETE FROM printers WHERE id=?", (pid,))
                    elif self.check(row[0]) != row[1]:
                        raise SetupError("The device at this IP has changed. Check your router’s device list.")
                    else:
                        db.execute("UPDATE printers SET checked=? WHERE id=?", (int(time.time()), pid))
                else:
                    raise SetupError("Unknown action.")
            return {"printers": self.listing()}
        finally:
            self.lock.release()


DOCKER_HINT = ("Verify the IP and compare Mac and Docker using Check-Printer.command. "
               "If only the Mac succeeds, run Start-Mac-LAN.command.")


LAN_ERROR = {"error": "LAN unavailable. Check Docker Desktop network permissions."}


def read_body(headers, stream, limit=2048):
    """The JSON body of a setup POST, or None if it is the wrong size or not JSON."""
    try:
        size = int(headers.get("Content-Length", "0"))
        if not 1 <= size <= limit:
            return None
        return json.loads(stream.read(size))
    except (ValueError, RecursionError):
        return None


def run_action(registry, op, body, no_reply_hint, lan_error=LAN_ERROR):
    """One setup action as (status, JSON answer). body must be a dict or it is refused."""
    try:
        if not isinstance(body, dict):
            raise ValueError
        return 200, registry.action(op, body)
    except NoReply as exc:
        return 400, {"error": f"{exc} {no_reply_hint}", "noReply": True}
    except SetupError as exc:
        return 400, {"error": str(exc)}
    except (ValueError, RecursionError):
        return 400, {"error": "Check your input."}
    except OSError:
        return 503, dict(lan_error)
    except sqlite3.Error:
        return 503, {"error": "Cannot write the printer registry. Check the volume."}


def server(registry, bind="127.0.0.1", port=4471):
    dashboard = ROOT / "Liberator.html"
    if not dashboard.exists():
        dashboard = ROOT.parent / "Liberator.html"
    pages = {"/": (ROOT / "setup.html").read_bytes(), "/preview": dashboard.read_bytes()}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def valid(self, write=False):
            port = self.server.server_port
            host = self.headers.get("Host")
            if host not in (f"127.0.0.1:{port}", f"localhost:{port}"):
                return False
            return not write or (
                self.headers.get("Origin") == "http://" + host and
                self.headers.get("X-Liberator") == "setup" and
                self.headers.get_content_type() == "application/json")

        def reply(self, result, code=200):
            html = isinstance(result, bytes)
            data = result if html else json.dumps(result).encode()
            self.send_response(code)
            self.send_header("Content-Type", "text/html; charset=utf-8" if html else "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Security-Policy", "default-src 'none'; connect-src 'self'; "
                             "style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
                             "frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if not self.valid():
                return self.reply({}, 403)
            if self.path in pages:
                return self.reply(pages[self.path])
            if self.path == "/health":
                return self.reply({"ok": True})
            if self.path == "/api/printers" and self.headers.get("X-Liberator") == "setup":
                return self.reply({"printers": registry.listing()})
            self.reply({}, 404)

        def do_POST(self):
            if not self.valid(True):
                return self.reply({}, 403)
            if self.path not in {"/api/" + op for op in ("check", "save", "recheck", "forget")}:
                return self.reply({}, 404)
            try:
                self.connection.settimeout(8)
                body = read_body(self.headers, self.rfile)
            except OSError:
                return self.reply(LAN_ERROR, 503)
            code, answer = run_action(registry, self.path[5:], body, DOCKER_HINT)
            self.reply(answer, code)

    return ThreadingHTTPServer((bind, port), Handler)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path, default=ROOT.parent / "data/printer-setup")
    parser.add_argument("--container", action="store_true")
    parser.add_argument("--check", metavar="IP", help="Check one printer without saving it")
    parser.add_argument("--relay", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--mac-helper", action="store_true")
    args = parser.parse_args()
    if args.relay:
        relay()
        raise SystemExit(0)
    if args.mac_helper:
        mac_helper()
        raise SystemExit(0)
    if args.check is not None:
        try:
            probe(args.check)
        except (SetupError, OSError) as error:
            raise SystemExit(str(error))
        print("Compatible printer identity received.")
        raise SystemExit(0)
    check = check_via_mac if args.container else probe
    with server(Registry(args.state, check), "0.0.0.0" if args.container else "127.0.0.1") as http:
        print("Unanchored setup at http://127.0.0.1:4471/", flush=True)
        http.serve_forever()
