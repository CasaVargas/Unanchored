from http.client import HTTPConnection
import contextlib
import io
import json
import logging
import os
from pathlib import Path
import sys
import tempfile
import textwrap
from threading import Thread
import unittest
from unittest import mock

from docker import setup_server as setup
from tools import slicer, vendor_keys


SECRET = "pw-must-never-appear-7Q"


def profile(count=1):
    return {
        "account": {"user_id": "u1", "region": "us", "auth_token": "tok"},
        "printers": [{"sn": f"SN{i}", "model": "V8111", "mqtt_key": "aa", "p2p_key": "bb",
                      "p2p_duid": f"DUID-{i}"} for i in range(count)],
    }


FAKE_HTTPAPI = """
class APIError(Exception):
    def __init__(self, *args, json=None):
        super().__init__(*args)
        self.json = json
"""

FAKE_CONFIG = """
import json
import logging
from libflagship.httpapi import APIError

CALLS = []
PROFILE = %r

class Config: pass
class Account: pass
class Printer: pass

class AnkerConfigManager:
    def __init__(self, dirs, classes=None):
        self.root = dirs.user_config_path
        self.root.mkdir(parents=True, exist_ok=True)
    def config_path(self, name):
        return self.root / (name + ".json")

def fetch_config_by_login(email, password, region, insecure, captcha_id=None, captcha_answer=None):
    CALLS.append("login")
    logging.critical("Logging in with %%s", password)
    if password == %r:
        raise RuntimeError("bad password " + password)
    if not captcha_answer:
        raise APIError("captcha", json={"data": {"captcha_id": "c1", "item": "data:image/png;base64,AA=="}})
    return {"auth_token": "tok", "ab_code": "US"}

def import_config_from_server(config, login_data, insecure):
    CALLS.append("import")
    config.config_path("default").write_text(json.dumps(PROFILE))
"""


class FakeVendor(unittest.TestCase):
    """A fake cli.config and libflagship.httpapi on sys.path, removed again afterwards."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        lib = self.folder / "lib"
        for package, files in (("cli", {"config.py": FAKE_CONFIG % (profile(), SECRET)}),
                               ("libflagship", {"httpapi.py": FAKE_HTTPAPI})):
            (lib / package).mkdir(parents=True)
            (lib / package / "__init__.py").write_text("")
            for name, text in files.items():
                (lib / package / name).write_text(textwrap.dedent(text))
        self.addCleanup(self.unload, str(lib))
        self.unload(str(lib))
        sys.path.insert(0, str(lib))
        import cli.config
        self.vendor = cli.config
        self.path = self.folder / "ankerctl/default.json"

    @staticmethod
    def unload(entry):
        while entry in sys.path:
            sys.path.remove(entry)
        for name in list(sys.modules):
            if name.split(".")[0] in ("cli", "libflagship"):
                del sys.modules[name]


class ValidateAndSave(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "ankerctl/default.json"

    def test_validate_rejects_garbage(self):
        for bad in ({"printers": []}, {}, [], {"account": {"user_id": "u", "region": "us"}, "printers": []},
                    {"account": {"user_id": "u", "region": "cn"}, "printers": profile()["printers"]},
                    {**profile(), "printers": [{"sn": "x"}]}):
            with self.assertRaisesRegex(ValueError, "This is not an ankerctl profile."):
                vendor_keys.validate(bad)
        self.assertEqual(vendor_keys.validate(profile(2)), 2)
        did = profile()
        did["printers"][0]["p2p_did"] = did["printers"][0].pop("p2p_duid")
        self.assertEqual(vendor_keys.validate(did), 1)

    def test_validate_accepts_profile_without_camera_key(self):
        for value in ("", None):
            data = profile()
            if value is None:
                del data["printers"][0]["p2p_key"]
            else:
                data["printers"][0]["p2p_key"] = value
            self.assertEqual(vendor_keys.validate(data), 1)
        for key in ("sn", "model", "mqtt_key"):
            data = profile()
            data["printers"][0][key] = ""
            with self.assertRaisesRegex(ValueError, "This is not an ankerctl profile."):
                vendor_keys.validate(data)
        data = profile()
        data["printers"][0]["p2p_key"] = 5
        with self.assertRaisesRegex(ValueError, "This is not an ankerctl profile."):
            vendor_keys.validate(data)

    def test_save_writes_private_file(self):
        self.assertIsNone(vendor_keys.save(profile(), self.path, False))
        self.assertEqual(json.loads(self.path.read_text()), profile())
        if os.name != "nt":          # Windows has no POSIX modes
            self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
            self.assertEqual(self.path.parent.stat().st_mode & 0o777, 0o700)
        self.assertEqual(sorted(p.name for p in self.path.parent.iterdir()), ["default.json"])

    def test_save_refuses_overwrite_without_replace(self):
        self.path.parent.mkdir(parents=True)
        self.path.write_bytes(b"old bytes")
        with self.assertRaisesRegex(ValueError, "A profile already exists. Replace it?"):
            vendor_keys.save(profile(), self.path, False)
        self.assertEqual(self.path.read_bytes(), b"old bytes")
        self.assertEqual(list(self.path.parent.glob("*.bak")), [])

    def test_save_replace_keeps_backup(self):
        self.path.parent.mkdir(parents=True)
        self.path.write_bytes(b"old bytes")
        backup = vendor_keys.save(profile(), self.path, True)
        self.assertEqual(list(self.path.parent.glob("default.*.bak")), [backup])
        self.assertRegex(backup.name, r"^default\.\d{8}T\d{6}Z\.bak$")
        self.assertEqual(backup.read_bytes(), b"old bytes")
        if os.name != "nt":          # Windows has no POSIX modes
            self.assertEqual(backup.stat().st_mode & 0o777, 0o600)
            self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        self.assertEqual(json.loads(self.path.read_text()), profile())
        second = vendor_keys.save(profile(2), self.path, True)       # same second: a second backup
        self.assertNotEqual(second, backup)
        self.assertEqual(backup.read_bytes(), b"old bytes")


class Login(FakeVendor):
    def test_login_returns_captcha(self):
        answer = vendor_keys.login("a@b.c", "pw", "us", path=self.path)
        self.assertEqual(answer, {"captcha": {"id": "c1", "image": "data:image/png;base64,AA=="}})
        self.assertFalse(self.path.exists())

    def test_login_saves_profile(self):
        answer = vendor_keys.login("a@b.c", "pw", "us", captcha_id="c1", captcha_answer="x", path=self.path)
        self.assertEqual(answer, {"saved": True, "printers": 1, "backup": None})
        self.assertTrue(self.path.is_file())
        self.assertEqual(self.vendor.CALLS, ["login", "import"])

    def test_login_replace_keeps_backup(self):
        vendor_keys.save(profile(), self.path, False)
        answer = vendor_keys.login("a@b.c", "pw", "us", captcha_answer="x", path=self.path, replace=True)
        self.assertRegex(answer["backup"], r"^default\.\d{8}T\d{6}Z\.bak$")
        self.assertTrue((self.path.parent / answer["backup"]).is_file())

    def test_login_unusable_import_keeps_old_profile(self):
        vendor_keys.save(profile(), self.path, False)
        old = self.path.read_bytes()
        self.vendor.PROFILE = {**profile(), "printers": []}       # upstream saves even with zero printers
        with self.assertRaises(ValueError) as caught:
            vendor_keys.login("a@b.c", "pw", "us", captcha_answer="x", path=self.path, replace=True)
        self.assertEqual(str(caught.exception),
                         "Signed in, but the vendor sent no usable printer keys. Your saved keys were not changed.")
        self.assertEqual(self.path.read_bytes(), old)
        self.assertEqual(sorted(p.name for p in self.path.parent.iterdir()), ["default.json"])

    def test_login_new_profile_leaves_no_temp_folder(self):
        vendor_keys.login("a@b.c", "pw", "us", captcha_answer="x", path=self.path)
        self.assertEqual(sorted(p.name for p in self.path.parent.iterdir()), ["default.json"])
        if os.name != "nt":          # Windows has no POSIX modes
            self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)

    def test_login_write_error_reaches_caller(self):
        vendor_keys.save(profile(), self.path, False)
        old = self.path.read_bytes()
        with mock.patch.object(vendor_keys, "save", side_effect=PermissionError("read-only")):
            with self.assertRaises(OSError):
                vendor_keys.login("a@b.c", "pw", "us", captcha_answer="x", path=self.path, replace=True)
        self.assertEqual(self.path.read_bytes(), old)
        self.assertEqual(sorted(p.name for p in self.path.parent.iterdir()), ["default.json"])

    def test_login_import_sees_existing_profile(self):
        saved = {"__type__": "Config", **profile()}
        vendor_keys.save(saved, self.path, False)
        live = self.path
        seen = []

        def importer(config, login_data, insecure):
            target = config.config_path("default")
            seen.append((target.parent != live.parent, json.loads(target.read_text())))
            target.write_text(json.dumps(profile(2)))
        self.vendor.import_config_from_server = importer
        answer = vendor_keys.login("a@b.c", "pw", "us", captcha_answer="x", path=self.path, replace=True)
        self.assertEqual(seen, [(True, saved)])
        self.assertEqual(answer["printers"], 2)
        self.assertEqual(json.loads(self.path.read_text()), profile(2))

    def test_login_plain_profile_not_given_to_upstream(self):
        vendor_keys.save(profile(), self.path, False)             # upstream cannot merge a plain profile
        seen = []

        def importer(config, login_data, insecure):
            target = config.config_path("default")
            seen.append(target.exists())
            target.write_text(json.dumps(profile(2)))
        self.vendor.import_config_from_server = importer
        vendor_keys.login("a@b.c", "pw", "us", captcha_answer="x", path=self.path, replace=True)
        self.assertEqual(seen, [False])

    def test_login_import_error_is_sign_in_failure(self):
        def broken(config, login_data, insecure):
            config.config_path("default").write_text("{}")
            raise ConnectionError("network")             # requests errors are OSError too
        self.vendor.import_config_from_server = broken
        with self.assertRaisesRegex(ValueError, "Sign-in failed"):
            vendor_keys.login("a@b.c", "pw", "us", captcha_answer="x", path=self.path)
        self.assertEqual(list(self.path.parent.iterdir()), [])

    def test_login_existing_needs_replace_before_network(self):
        vendor_keys.save(profile(), self.path, False)
        with self.assertRaisesRegex(ValueError, "A profile already exists. Replace it?"):
            vendor_keys.login("a@b.c", "pw", "us", captcha_answer="x", path=self.path)
        self.assertEqual(self.vendor.CALLS, [])

    def test_password_not_in_output(self):
        seen = io.StringIO()
        handler = logging.StreamHandler(seen)
        root = logging.getLogger()
        root.addHandler(handler)
        self.addCleanup(root.removeHandler, handler)
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            with self.assertRaises(ValueError) as caught:
                vendor_keys.login("a@b.c", SECRET, "us", captcha_answer="x", path=self.path)
        self.assertEqual(str(caught.exception), "Sign-in failed. Check your email, password and region.")
        self.assertIsNone(caught.exception.__cause__)
        self.assertTrue(caught.exception.__suppress_context__)
        for text in (seen.getvalue(), out.getvalue(), err.getvalue(), repr(caught.exception)):
            self.assertNotIn(SECRET, text)
        self.assertEqual(self.vendor.CALLS, ["login"])
        self.assertFalse(self.path.exists())


class Routes(FakeVendor):
    def setUp(self):
        super().setUp()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data = Path(tmp.name)
        registry = setup.Registry(self.data / "printer-setup", lambda host: "fixture")
        for patch in (mock.patch.dict(os.environ, {"UNANCHORED_DATA": str(self.data)}),
                      mock.patch.object(slicer.link, "registry", lambda: registry),
                      mock.patch.object(slicer.homeassistant, "STORE", self.data / "homeassistant.json")):
            patch.start()
            self.addCleanup(patch.stop)
        self.server = slicer.build(port=0)
        self.server.modules = None
        self.port = self.server.server_port
        Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.bridge.stop)
        self.addCleanup(self.server.shutdown)

    def ask(self, method, path, body=None, headers=None):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=5)
        self.addCleanup(conn.close)
        conn.request(method, path, body, {"Host": f"127.0.0.1:{self.port}", **(headers or {})})
        res = conn.getresponse()
        return res.status, res.read()

    def headers(self):
        host = f"127.0.0.1:{self.port}"
        return {"Origin": "http://" + host, "X-Liberator": "setup", "Content-Type": "application/json"}

    def test_route_status(self):
        status, _ = self.ask("GET", "/api/vendor/status")
        self.assertEqual(status, 403)
        status, body = self.ask("GET", "/api/vendor/status", headers={"X-Liberator": "setup"})
        self.assertEqual((status, json.loads(body)), (200, {"available": True, "login": True, "exists": False}))

    def test_route_login_forbidden_when_disabled(self):
        self.server.allow_vendor_login = False
        self.server.modules = object()
        body = json.dumps({"email": "a@b.c", "password": "pw", "region": "us"})
        status, _ = self.ask("POST", "/api/vendor/login", body, self.headers())
        self.assertEqual(status, 403)

    def test_route_login_needs_protocol(self):
        body = json.dumps({"email": "a@b.c", "password": "pw", "region": "us"})
        status, answer = self.ask("POST", "/api/vendor/login", body, self.headers())
        self.assertEqual((status, json.loads(answer)), (503, {"error": "Install the workflow dependencies first."}))

    def test_route_login_needs_headers(self):
        self.server.modules = object()
        body = json.dumps({"email": "a@b.c", "password": "pw", "region": "us"})
        for drop in ("Origin", "X-Liberator", "Content-Type"):
            headers = {k: v for k, v in self.headers().items() if k != drop}
            status, _ = self.ask("POST", "/api/vendor/login", body, headers)
            self.assertEqual(status, 403, drop)

    def test_route_login_captcha_then_saved(self):
        self.server.modules = object()
        ask = {"email": "a@b.c", "password": "pw", "region": "us"}
        status, answer = self.ask("POST", "/api/vendor/login", json.dumps(ask), self.headers())
        self.assertEqual((status, json.loads(answer)),
                         (200, {"captcha": {"id": "c1", "image": "data:image/png;base64,AA=="}}))
        ask.update(captcha_id="c1", captcha_answer="x")
        status, answer = self.ask("POST", "/api/vendor/login", json.dumps(ask), self.headers())
        self.assertEqual((status, json.loads(answer)), (200, {"saved": True, "printers": 1, "backup": None}))
        self.assertTrue((self.data / "ankerctl/default.json").is_file())
        status, answer = self.ask("POST", "/api/vendor/login", json.dumps(ask), self.headers())
        self.assertEqual((status, json.loads(answer)), (409, {"error": "A profile already exists. Replace it?"}))
        status, answer = self.ask("POST", "/api/vendor/login", json.dumps({**ask, "password": SECRET}),
                                  self.headers())
        self.assertEqual(status, 409)
        status, answer = self.ask("POST", "/api/vendor/login", json.dumps({**ask, "password": SECRET, "replace": True}),
                                  self.headers())
        self.assertEqual((status, json.loads(answer)),
                         (400, {"error": "Sign-in failed. Check your email, password and region."}))
        status, body = self.ask("GET", "/api/vendor/status", headers={"X-Liberator": "setup"})
        self.assertEqual(json.loads(body), {"available": True, "login": True, "exists": True})

    def test_route_import_ok(self):
        body = json.dumps({"profile": profile()})
        status, answer = self.ask("POST", "/api/vendor/import", body, self.headers())
        self.assertEqual((status, json.loads(answer)), (200, {"saved": True, "printers": 1, "backup": None}))
        saved = self.data / "ankerctl/default.json"
        self.assertEqual(json.loads(saved.read_text()), profile())
        status, answer = self.ask("POST", "/api/vendor/import", body, self.headers())
        self.assertEqual((status, json.loads(answer)), (409, {"error": "A profile already exists. Replace it?"}))
        status, answer = self.ask("POST", "/api/vendor/import", json.dumps({"profile": profile(), "replace": True}),
                                  self.headers())
        answer = json.loads(answer)
        self.assertEqual((status, answer["printers"]), (200, 1))
        self.assertTrue((self.data / "ankerctl" / answer["backup"]).is_file())
        self.assertNotIn(b"mqtt_key", json.dumps(answer).encode())

    def test_route_import_rejects(self):
        status, answer = self.ask("POST", "/api/vendor/import", json.dumps({"profile": {"printers": []}}),
                                  self.headers())
        self.assertEqual((status, json.loads(answer)), (400, {"error": "This is not an ankerctl profile."}))
        big = json.dumps({"profile": profile(), "pad": "x" * 70000})
        status, _ = self.ask("POST", "/api/vendor/import", big, self.headers())
        self.assertEqual(status, 400)
        self.assertFalse((self.data / "ankerctl/default.json").exists())


if __name__ == "__main__":
    unittest.main()
