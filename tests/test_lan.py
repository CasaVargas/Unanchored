"""LAN mode end to end: serve.py --lan as a child process on a temporary data folder.

The access token is read from <data>/access-token and never printed. Assertions
that involve it use fixed messages so a failure cannot show it.
"""
import http.client
import contextlib
import io
import json
import os
from pathlib import Path
import re
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]

from tools import access, slicer
HOSTS = "tower.local,192.0.2.10"


def start(*args, data, hosts=HOSTS, env=None):
    child = {**os.environ, "UNANCHORED_BUNDLED": "1", "UNANCHORED_DATA": str(data)}
    for name in ("UNANCHORED_HOSTS", "UNANCHORED_TOKEN", "UNANCHORED_PORT"):
        child.pop(name, None)
    if hosts is not None:
        child["UNANCHORED_HOSTS"] = hosts
    child.update(env or {})
    return subprocess.Popen([sys.executable, "tools/serve.py", *args], cwd=ROOT,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, env=child)


def finish(proc):
    """Stop the child and return its (stdout, stderr)."""
    if proc.poll() is None:
        proc.terminate()
    try:
        return proc.communicate(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()
        return proc.communicate()


def exited(proc):
    """Wait for a child that should exit on its own and return its (stdout, stderr)."""
    try:
        return proc.communicate(timeout=30)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate()
        raise AssertionError("serve.py kept running")


def call(port, method, path, host=None, headers=None, body=None):
    """(status, headers, body bytes) for one request to 127.0.0.1:port with a chosen Host."""
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        conn.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
        conn.putheader("Host", host or f"tower.local:{port}")
        data = body.encode() if isinstance(body, str) else body
        for name, value in (headers or {}).items():
            conn.putheader(name, value)
        if data is not None or method == "POST":
            conn.putheader("Content-Length", str(len(data or b"")))
        conn.endheaders(data)
        answer = conn.getresponse()
        return answer.status, answer.headers, answer.read()
    finally:
        conn.close()


class Lan:
    """One running LAN server and the requests the tests need."""

    def __init__(self, hosts=HOSTS):
        self.tmp = tempfile.TemporaryDirectory()
        self.data = Path(self.tmp.name)
        (self.data / "upload-key").write_text(secrets.token_urlsafe(32) + "\n")
        self.proc = start("--lan", "--port", "0", data=self.data, hosts=hosts)
        line = self.proc.stdout.readline()
        if not line:
            _, err = finish(self.proc)
            self.tmp.cleanup()
            raise AssertionError("serve.py --lan did not start: " + err[-400:])
        self.port = json.loads(line)["port"]
        self.token = (self.data / "access-token").read_text().strip()

    def close(self):
        out, err = finish(self.proc)
        self.tmp.cleanup()
        return out, err

    def host(self):
        return f"tower.local:{self.port}"

    def signin(self, token, host=None, origin=None):
        host = host or self.host()
        return call(self.port, "POST", "/signin", host=host,
                    headers={"Origin": origin or "http://" + host, "X-Liberator": "signin",
                             "Content-Type": "application/json"},
                    body=json.dumps({"token": token}))

    def session(self, host=None, origin=None):
        status, headers, _ = self.signin(self.token, host, origin)
        if status != 200:
            raise AssertionError(f"sign-in failed with {status}")
        return headers["Set-Cookie"].split(";", 1)[0]

    def printer_list(self, cookie=None, host=None, origin=None):
        host = host or self.host()
        headers = {"Origin": origin or "http://" + host, "X-Liberator": "slice",
                   "Content-Type": "application/json"}
        if cookie:
            headers["Cookie"] = cookie
        return call(self.port, "POST", "/printer/list", host=host, headers=headers, body="{}")


@unittest.skipIf(os.name == "nt", "LAN mode is for the Linux container")
class LanTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lan = Lan()

    @classmethod
    def tearDownClass(cls):
        cls.out, cls.err = cls.lan.close()

    def test_health_open(self):
        status, _, body = call(self.lan.port, "GET", "/health")
        self.assertEqual(status, 200)
        self.assertIs(json.loads(body)["ok"], True)

    def test_root_redirects_to_signin(self):
        status, headers, _ = call(self.lan.port, "GET", "/")
        self.assertEqual(status, 303)
        self.assertEqual(headers["Location"], "/signin")
        for page in ("/setup", "/preview"):
            self.assertEqual(call(self.lan.port, "GET", page)[0], 303, page)

    def test_signin_page_open(self):
        status, _, body = call(self.lan.port, "GET", "/signin")
        self.assertEqual(status, 200)
        self.assertIn(b'"/signin"', body)

    def test_api_without_session_is_401_json(self):
        status, _, body = self.lan.printer_list()
        self.assertEqual(status, 401)
        self.assertEqual(json.loads(body), {"error": "Sign in first."})
        status, _, body = call(self.lan.port, "GET", "/api/printers", headers={"X-Liberator": "setup"})
        self.assertEqual(status, 401)
        self.assertIn("error", json.loads(body))

    def test_signin_wrong_then_right(self):
        status, _, body = self.lan.signin("w" * 40)
        self.assertEqual(status, 401)
        self.assertEqual(json.loads(body), {"error": "Wrong token."})
        status, headers, body = self.lan.signin(self.lan.token)
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {"ok": True})
        cookie = headers["Set-Cookie"]
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Strict", cookie)
        self.assertFalse(self.lan.token in cookie, "token in cookie")
        session = cookie.split(";", 1)[0]
        status, _, page = call(self.lan.port, "GET", "/", headers={"Cookie": session})
        self.assertEqual(status, 200)
        self.assertIn(b"data-slicer", page)

    def test_neighbour_cookie_does_not_hide_ours(self):
        session = self.lan.session()
        both = "unanchored_session=neighbour; " + session
        self.assertEqual(call(self.lan.port, "GET", "/", headers={"Cookie": both})[0], 200)
        self.assertEqual(call(self.lan.port, "GET", "/",
                              headers={"Cookie": "unanchored_session=neighbour"})[0], 303)

    def test_signin_checks_headers_and_body(self):
        host = self.lan.host()
        good = {"Origin": "http://" + host, "X-Liberator": "signin", "Content-Type": "application/json"}
        for name, value in (("Origin", "http://evil.example"), ("X-Liberator", "slice"),
                            ("Content-Type", "text/plain")):
            status, _, _ = call(self.lan.port, "POST", "/signin", headers={**good, name: value},
                                body=json.dumps({"token": "x"}))
            self.assertEqual(status, 403, name)
        for body in ("[]", '{"token": 5}', "not json", "x" * 600):
            status, _, answer = call(self.lan.port, "POST", "/signin", headers=good, body=body)
            self.assertEqual(status, 400, body[:20])
            self.assertEqual(json.loads(answer), {"error": "Check your input."})
        self.lan.session()          # a success clears the failures above

    def test_signout(self):
        session = self.lan.session()
        host = self.lan.host()
        status, headers, _ = call(self.lan.port, "POST", "/signout", headers={
            "Origin": "http://" + host, "X-Liberator": "signin", "Content-Type": "application/json",
            "Cookie": session}, body="{}")
        self.assertEqual(status, 200)
        self.assertIn("Max-Age=0", headers["Set-Cookie"])
        self.assertEqual(call(self.lan.port, "GET", "/", headers={"Cookie": session})[0], 303)

    def test_proxy_origin_https(self):
        session = self.lan.session(host="tower.local", origin="https://tower.local")
        status, _, body = self.lan.printer_list(session, host="tower.local", origin="https://tower.local")
        self.assertEqual(status, 200)
        self.assertIn("printers", json.loads(body))

    def test_unlisted_host_message(self):
        status, _, body = call(self.lan.port, "GET", "/health", host=f"198.51.100.7:{self.lan.port}")
        self.assertEqual(status, 403)
        self.assertEqual(body, b"Add this address to UNANCHORED_HOSTS.")
        status, _, body = call(self.lan.port, "GET", "/", host=f"192.0.2.10:{self.lan.port}")
        self.assertEqual(status, 303)

    def test_vendor_login_off(self):
        session = self.lan.session()
        host = self.lan.host()
        status, _, body = call(self.lan.port, "POST", "/api/vendor/login", headers={
            "Origin": "http://" + host, "X-Liberator": "setup", "Content-Type": "application/json",
            "Cookie": session}, body="{}")
        self.assertEqual(status, 403)
        self.assertIn("Import", json.loads(body)["error"])

    def test_upload_host_uses_api_key(self):
        key = (self.lan.data / "upload-key").read_text().strip()
        status, _, body = call(self.lan.port, "GET", "/api/version", headers={"X-Api-Key": key})
        self.assertEqual(status, 200)
        self.assertIn("api", json.loads(body))
        status, _, _ = call(self.lan.port, "GET", "/api/version", headers={"X-Api-Key": "w" * 40})
        self.assertEqual(status, 403)

    def test_token_file_private(self):
        if os.name != "nt":          # Windows has no POSIX modes
            self.assertEqual((self.lan.data / "access-token").stat().st_mode & 0o777, 0o600)

    def test_every_route_needs_a_session(self):
        """Every route literal in slicer.py, with forged headers and no cookie, is refused."""
        source = (ROOT / "tools/slicer.py").read_text()
        routes = set(re.findall(r'"(/[A-Za-z][A-Za-z0-9/_.\-]*)"', source)) | slicer.SETUP_ACTIONS | {
            "/", "/timelapse/20260101T000000Z.mp4", "/slice/0.20/15/off", "/printer/start",
            "/printer/list", "/signout"}
        self.assertGreater(len(routes), 40)
        host = self.lan.host()
        odd = []
        for path in sorted(routes):
            for method in ("GET", "POST"):
                if (method, path) in slicer.OPEN:
                    continue
                for kind in ("slice", "setup", "signin"):
                    headers = {"Origin": "http://" + host, "X-Liberator": kind,
                               "Content-Type": "application/json"}
                    status, _, _ = call(self.lan.port, method, path, headers=headers,
                                        body="{}" if method == "POST" else None)
                    if status not in (401, 303):
                        odd.append((method, path, kind, status))
        self.assertEqual(odd, [])


class EmptySessions(access.Sessions):
    """A session table that is falsy when empty. The gate must not read that as LAN off."""

    def __len__(self):
        return 0


class LanStateTests(unittest.TestCase):
    def test_gate_does_not_use_truthiness(self):
        server = slicer.ThreadingHTTPServer(("127.0.0.1", 0), slicer.Handler)
        server.hosts = {f"127.0.0.1:{server.server_port}"}
        slicer.enable_lan(server, "t" * 40, ["tower.local"])
        server.lan = EmptySessions()
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        port = server.server_port
        status, headers, _ = call(port, "GET", "/", host=f"127.0.0.1:{port}")
        self.assertEqual((status, headers["Location"]), (303, "/signin"))
        status, _, _ = call(port, "POST", "/printer/list", host=f"127.0.0.1:{port}", headers={
            "Origin": f"http://127.0.0.1:{port}", "X-Liberator": "slice"}, body="{}")
        self.assertEqual(status, 401)
        status, _, body = call(port, "GET", "/signin", host=f"127.0.0.1:{port}")
        self.assertEqual(status, 200)
        self.assertIn(b'"/signin"', body)

    def build(self, bind):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name)
        for patch in (mock.patch.object(slicer.homeassistant, "STORE", folder / "homeassistant.json"),
                      mock.patch.object(slicer.live, "BROKER", folder / "broker.json"),
                      mock.patch.object(slicer.link, "registry", mock.MagicMock())):
            patch.start()
            self.addCleanup(patch.stop)
        server = slicer.build(bind=bind, port=0)
        served = []
        server.serve_forever = lambda: served.append(True)
        return server, served

    def test_open_bind_does_no_name_lookup(self):
        # http.server looks up the bind address's host name, which takes minutes
        # on CI's macOS runners for 0.0.0.0. The app server must not.
        with mock.patch("socket.getfqdn", side_effect=AssertionError("getfqdn called")):
            server, _ = self.build("0.0.0.0")
        self.addCleanup(server.server_close)
        self.assertEqual(server.server_name, "0.0.0.0")
        self.assertGreater(server.server_port, 0)

    def test_run_refuses_open_bind_without_lan(self):
        server, served = self.build("0.0.0.0")
        ready = []
        with self.assertRaises(RuntimeError) as caught, contextlib.redirect_stderr(io.StringIO()):
            slicer.run(server, ready=ready.append)
        self.assertIn("LAN mode", str(caught.exception))
        self.assertEqual((served, ready), ([], []))
        self.assertEqual(server.socket.fileno(), -1)      # closed

    def test_run_serves_open_bind_with_lan(self):
        server, served = self.build("0.0.0.0")
        slicer.enable_lan(server, "t" * 40, ["tower.local"])
        with contextlib.redirect_stderr(io.StringIO()), \
                mock.patch.object(slicer.link.local, "protocol", mock.MagicMock(side_effect=ImportError(name="x"))):
            slicer.run(server)
        self.assertEqual(served, [True])


class HostNameTests(unittest.TestCase):
    """Host names compare without case, and URL-shaped entries are cut to the name."""

    @classmethod
    def setUpClass(cls):
        cls.lan = Lan(hosts=" Tower , http://Printer.Local:8443/unanchored ,HTTPS://Proxy.Example/")

    @classmethod
    def tearDownClass(cls):
        cls.lan.close()

    def test_case_does_not_matter(self):
        port = self.lan.port
        for host in (f"tower:{port}", f"TOWER:{port}", f"Tower:{port}", "tower",
                     "printer.local:8443", "PRINTER.local:8443", "proxy.example", f"proxy.example:{port}"):
            status, _, _ = call(port, "GET", "/health", host=host)
            self.assertEqual(status, 200, host.replace(str(port), "PORT"))

    def test_signin_with_mixed_case(self):
        port = self.lan.port
        status, _, _ = self.lan.signin(self.lan.token, host=f"Tower:{port}", origin=f"http://TOWER:{port}")
        self.assertEqual(status, 200)

    def test_unlisted_still_refused(self):
        port = self.lan.port
        for host in (f"printer.local:{port}x", f"evil.example:{port}", f"http:{port}", "unanchored"):
            status, _, body = call(port, "GET", "/health", host=host)
            self.assertEqual((status, body), (403, b"Add this address to UNANCHORED_HOSTS."), host)


class ReadTimeoutTests(unittest.TestCase):
    """A client that never finishes its request is closed, so it cannot hold a thread."""

    def test_default_timeout(self):
        self.assertEqual(slicer.Handler.timeout, 20)

    def test_half_request_closed(self):
        with mock.patch.object(slicer.Handler, "timeout", 0.3):
            server = slicer.ThreadingHTTPServer(("127.0.0.1", 0), slicer.Handler)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)
            port = server.server_port
            with socket.create_connection(("127.0.0.1", port), timeout=3) as idle:
                idle.sendall(b"GET /health HTTP/1.1\r\n")
                began = time.monotonic()
                self.assertEqual(idle.recv(1024), b"")
                self.assertLess(time.monotonic() - began, 1.5)
            status, _, _ = call(port, "GET", "/health", host=f"127.0.0.1:{port}")
            self.assertEqual(status, 200)


class ServerHeaderTests(unittest.TestCase):
    def test_server_header_hides_versions(self):
        server = slicer.ThreadingHTTPServer(("127.0.0.1", 0), slicer.Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        port = server.server_port
        for host in (f"127.0.0.1:{port}", f"evil.example:{port}"):
            _, headers, _ = call(port, "GET", "/health", host=host)
            self.assertEqual(headers["Server"], "Unanchored")


class LanOutputTests(unittest.TestCase):
    def test_token_not_logged(self):
        lan = Lan()
        token = lan.token
        call(lan.port, "GET", "/health")
        lan.signin(token)
        out, err = lan.close()
        self.assertIn("access-token", err)
        self.assertIn("LAN mode.", err)
        self.assertFalse(token in err, "token in stderr")
        self.assertFalse(token in out, "token in stdout")

    def test_signin_rate_limited(self):
        lan = Lan()
        try:
            codes = [lan.signin("w" * 40)[0] for _ in range(6)]
            self.assertEqual(codes, [401] * 5 + [429])
            status, _, body = lan.signin(lan.token)
            self.assertEqual(status, 429)
            self.assertEqual(json.loads(body), {"error": "Too many tries. Wait a minute."})
        finally:
            lan.close()

    def test_lan_needs_hosts(self):
        with tempfile.TemporaryDirectory() as tmp:
            for hosts in (None, " , "):
                proc = start("--lan", "--port", "0", data=tmp, hosts=hosts)
                out, err = exited(proc)
                self.assertEqual(proc.returncode, 2)
                self.assertIn("Set UNANCHORED_HOSTS to the names and addresses you use to open Unanchored.", err)
                self.assertEqual(out, "")
            self.assertFalse((Path(tmp) / "access-token").exists())

    def test_lan_short_token(self):
        with tempfile.TemporaryDirectory() as tmp:
            proc = start("--lan", "--port", "0", data=tmp, env={"UNANCHORED_TOKEN": "short"})
            out, err = exited(proc)
            self.assertEqual(proc.returncode, 2)
            self.assertIn("32 characters", err)
            self.assertNotIn("short", err.replace("32 characters", ""))

    def test_lan_token_from_env(self):
        with tempfile.TemporaryDirectory() as tmp:
            token = secrets.token_urlsafe(32)
            proc = start("--lan", "--port", "0", data=tmp, env={"UNANCHORED_TOKEN": token})
            try:
                port = json.loads(proc.stdout.readline())["port"]
                status, _, _ = call(port, "POST", "/signin", headers={
                    "Origin": f"http://tower.local:{port}", "X-Liberator": "signin",
                    "Content-Type": "application/json"}, body=json.dumps({"token": token}))
                self.assertEqual(status, 200)
            finally:
                out, err = finish(proc)
            self.assertFalse(token in err, "token in stderr")
            self.assertFalse((Path(tmp) / "access-token").exists())

    @unittest.skipIf(os.name == "nt" or os.geteuid() == 0, "POSIX modes, not root")
    def test_lan_unwritable_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp) / "data"
            data.mkdir(mode=0o500)
            try:
                proc = start("--lan", "--port", "0", data=data)
                out, err = exited(proc)
            finally:
                data.chmod(0o700)
            self.assertEqual(proc.returncode, 1)
            self.assertIn("check the data folder", err)
            self.assertEqual(out, "")

    def test_port_from_env(self):
        with tempfile.TemporaryDirectory() as tmp:
            proc = start("--lan", data=tmp, env={"UNANCHORED_PORT": "0"})
            try:
                self.assertGreater(json.loads(proc.stdout.readline())["port"], 0)
            finally:
                finish(proc)

    def test_loopback_unchanged(self):
        with tempfile.TemporaryDirectory() as tmp:
            proc = start("--port", "0", data=tmp)
            try:
                port = json.loads(proc.stdout.readline())["port"]
                status, _, _ = call(port, "GET", "/", host=f"127.0.0.1:{port}")
                self.assertEqual(status, 200)
                status, _, body = call(port, "GET", "/", host=f"tower.local:{port}")
                self.assertEqual(status, 404)
                status, _, body = call(port, "GET", "/health", host=f"tower.local:{port}")
                self.assertEqual((status, body), (403, b"Forbidden"))
                self.assertEqual(call(port, "GET", "/signin", host=f"127.0.0.1:{port}")[0], 404)
            finally:
                out, err = finish(proc)
            self.assertNotIn("LAN mode", err)
            self.assertFalse((Path(tmp) / "access-token").exists())
            proc = start("--bind", "0.0.0.0", "--port", "0", data=tmp)
            out, err = exited(proc)
            self.assertEqual(proc.returncode, 2)


if __name__ == "__main__":
    unittest.main()
