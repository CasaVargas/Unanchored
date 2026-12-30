from http.client import HTTPConnection
import contextlib
import io
import json
import os
from pathlib import Path
import struct
import tempfile
from threading import Thread
import unittest
from unittest import mock

from docker import setup_server as setup
from tools import slicer
from tools.slicer import cura_paths, slice_stl, validate


def cube(size=20):
    data=bytearray(80)+struct.pack('<I',12)
    for axis in range(3):
        for side in [0,1]:
            def point(i,j):
                p=[side*size,i*size,j*size]
                return p[axis:]+p[:axis]
            a,b,c,d=point(0,0),point(1,0),point(1,1),point(0,1)
            for tri in [(a,b,c),(c,d,a)]:
                data+=struct.pack('<12fH',0,0,0,*sum(tri if side else tri[::-1],[]),0)
    return data


class SlicerTests(unittest.TestCase):
    def test_inputs(self):
        with self.assertRaises(ValueError):
            slice_stl(b"not STL", "0.20", "15", False)
        with self.assertRaises(ValueError):
            slice_stl(cube(), "0.20", "99", False)

    def test_incomplete(self):
        with self.assertRaises(ValueError):
            validate(b";LAYER:0")

    @unittest.skipUnless(cura_paths(), "Requires UltiMaker Cura")
    def test_m5_cube(self):
        job = slice_stl(cube(), "0.20", "15", False)
        self.assertIn(b";LAYER_COUNT:100\n", job)
        self.assertIn(b"M109 S210", job)
        self.assertIn(b"M190 S60", job)
        self.assertIn(b";TYPE:FILL", job)
        with self.assertRaises(ValueError):
            validate(job.replace(b";MAXX:", b";MAXX:999"))


class CuraAppImage(unittest.TestCase):
    """The AppImage path of slice_stl, with a stand-in for every program it runs."""

    def slice(self, engine="", definition=True):
        self.ran = []

        def run(args, cwd, **options):
            args = [str(a) for a in args]
            self.ran.append((args, options["env"]))
            if args[1] == "--appimage-extract":
                files = {"CuraEngine": "CuraEngine", "share/cura/resources/definitions/*": slicer.paths.CURA_DEFINITION}
                if args[2] in files and (definition or args[2] == "CuraEngine"):
                    file = Path(cwd, "squashfs-root", files[args[2]])
                    file.parent.mkdir(parents=True, exist_ok=True)
                    file.write_text("")
            elif engine:
                raise slicer.subprocess.CalledProcessError(1, args, stderr=engine.encode())
            else:
                Path(args[args.index("-o") + 1]).write_bytes(b"G28")

        with mock.patch.object(slicer, "cura_paths", lambda: (Path("/opt/Cura.AppImage"), None)), \
                mock.patch.object(slicer.subprocess, "run", run), mock.patch.object(slicer, "validate"):
            return slice_stl(cube(), "0.20", "15", False)

    def test_engine_runs_through_the_system_loader(self):
        self.assertEqual(self.slice(), b"G28")
        *unpacking, (engine, env) = self.ran
        self.assertEqual({args[0] for args, _ in unpacking}, {str(Path("/opt/Cura.AppImage"))})
        self.assertTrue(all(env["APPIMAGELAUNCHER_DISABLE"] == "1" for _, env in unpacking))
        self.assertEqual(engine[:2], [slicer.LOADER, "--library-path"])
        self.assertEqual((Path(engine[3]).name, engine[4]), ("CuraEngine", "slice"))
        self.assertIn("squashfs-root", env["CURA_ENGINE_SEARCH_PATH"])
        self.assertFalse(Path(engine[2]).exists())      # nothing is left behind

    def test_says_why_a_cura_does_not_fit(self):
        with self.assertRaisesRegex(slicer.NoCura, "no AnkerMake M5"):
            self.slice(definition=False)
        with self.assertRaisesRegex(slicer.NoCura, "newer Linux"):
            self.slice(engine="CuraEngine: /lib/libc.so.6: version `GLIBC_2.38' not found (required by CuraEngine)")
        with self.assertRaises(slicer.subprocess.CalledProcessError):
            self.slice(engine="bad mesh")


class AppServer(unittest.TestCase):
    """build() as the app uses it, without run(): no broker, no protocol, no browser."""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name)
        registry = setup.Registry(folder / "printer-setup", lambda host: "fixture")
        for patch in (mock.patch.object(slicer.link, "registry", lambda: registry),
                      mock.patch.object(slicer.homeassistant, "STORE", folder / "homeassistant.json")):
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

    def setup_headers(self):
        host = f"127.0.0.1:{self.port}"
        return {"Origin": "http://" + host, "X-Liberator": "setup", "Content-Type": "application/json"}

    def test_build_defaults(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")
        self.assertTrue(self.server.allow_vendor_login)

    def test_health(self):
        status, body = self.ask("GET", "/health")
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {"ok": True})

    def test_health_wrong_host_refused(self):
        status, _ = self.ask("GET", "/health", headers={"Host": "evil.example"})
        self.assertEqual(status, 403)

    def test_setup_page_served(self):
        status, body = self.ask("GET", "/setup")
        self.assertEqual(status, 200)
        self.assertIn(b"<html", body)
        status, body = self.ask("GET", "/preview")
        self.assertEqual(status, 200)
        self.assertIn(b"<html", body)

    def vendor_status(self):
        status, body = self.ask("GET", "/api/vendor/status", headers={"X-Liberator": "setup"})
        self.assertEqual(status, 200)
        return json.loads(body)

    def test_setup_state_desktop(self):
        with mock.patch.dict(os.environ, {"UNANCHORED_DESKTOP": "1"}), mock.patch.object(slicer.sys, "platform", "darwin"):
            self.assertEqual(self.vendor_status()["desktop"], "macos")
        with mock.patch.dict(os.environ, {"UNANCHORED_DESKTOP": "1"}), mock.patch.object(slicer.sys, "platform", "linux"):
            self.assertNotIn("desktop", self.vendor_status())
        with mock.patch.dict(os.environ), mock.patch.object(slicer.sys, "platform", "darwin"):
            os.environ.pop("UNANCHORED_DESKTOP", None)
            self.assertNotIn("desktop", self.vendor_status())

    def test_setup_page_has_local_network_copy(self):
        page = (Path(slicer.__file__).parent.parent / "docker/setup.html").read_text(encoding="utf-8")
        self.assertIn("macOS asks to let Unanchored find devices on your local network. "
                      "Choose Allow, or the connection check can't reach your printer.", page)
        self.assertIn("No reply. If you chose Don't Allow, turn on Unanchored in System Settings, "
                      "Privacy & Security, Local Network.", page)

    def test_dashboard_links_to_printer_setup(self):
        # The app window opens on the dashboard. Without this button the setup
        # page, and with it vendor sign-in and key import, cannot be reached.
        root = Path(slicer.__file__).parent.parent
        page = (root / "Liberator.html").read_text(encoding="utf-8")
        bar = page[page.index('<div id="printerBar" data-page="settings">'):page.index('<div id="liveTools"')]
        self.assertIn('<button id="printerSetup">Printer setup</button>', bar)
        self.assertIn('$("printerSetup").onclick = () => { location.href = "/setup"; };', page)

    def test_setup_page_links_back_only_at_setup(self):
        # The Docker Desktop wizard serves this page at /, where a link to / goes nowhere.
        page = (Path(slicer.__file__).parent.parent / "docker/setup.html").read_text(encoding="utf-8")
        header = page[page.index("<header>"):page.index("</header>")]
        self.assertIn('<a id="dashboard" href="/" hidden>Dashboard</a>', header)
        self.assertIn('$("dashboard").hidden = location.pathname !== "/setup";', page)

    def test_setup_page_gates_hint_on_no_reply_flag(self):
        page = (Path(slicer.__file__).parent.parent / "docker/setup.html").read_text(encoding="utf-8")
        self.assertIn("noReply", page)
        self.assertIn('desktop === "macos" && err.noReply', page)

    def test_setup_check_bad_address_not_flagged(self):
        status, body = self.ask("POST", "/api/check", json.dumps({"ip": "8.8.8.8"}), self.setup_headers())
        self.assertEqual(status, 400)
        self.assertNotIn("noReply", json.loads(body))

    def test_setup_listing_needs_header(self):
        self.assertEqual(self.ask("GET", "/api/printers")[0], 403)
        status, body = self.ask("GET", "/api/printers", headers={"X-Liberator": "setup"})
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body), {"printers": []})

    def test_setup_post_needs_headers(self):
        good = self.setup_headers()
        body = json.dumps({"ip": "192.168.1.10"})
        for drop in ("X-Liberator", "Origin", "Content-Type"):
            headers = {k: v for k, v in good.items() if k != drop}
            self.assertEqual(self.ask("POST", "/api/save", body, headers)[0], 403, drop)
        self.assertEqual(self.ask("POST", "/api/save", body, {**good, "X-Liberator": "slice"})[0], 403)
        self.assertEqual(self.ask("POST", "/api/save", body, {**good, "Origin": "http://evil.example"})[0], 403)
        self.assertEqual(self.ask("POST", "/api/save", body, {**good, "Host": "evil.example"})[0], 403)
        self.assertEqual(self.ask("POST", "/api/check", b"x" * 2049, good)[0], 400)

    def test_setup_check_and_save(self):
        status, body = self.ask("POST", "/api/check", json.dumps({"ip": "192.168.1.10"}), self.setup_headers())
        self.assertEqual(status, 200)
        ticket = json.loads(body)["ticket"]
        status, body = self.ask("POST", "/api/save", json.dumps({"ticket": ticket, "name": "Test"}), self.setup_headers())
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)["printers"][0]["ip"], "192.168.1.10")

    def test_setup_forget_unknown_ok_shape(self):
        status, body = self.ask("POST", "/api/forget", json.dumps({"id": 999}), self.setup_headers())
        self.assertIn(status, (200, 400))
        self.assertIsInstance(json.loads(body), dict)

    def test_slice_without_cura_is_503(self):
        host = f"127.0.0.1:{self.port}"
        with mock.patch.object(slicer, "cura_paths", lambda: None):
            status, body = self.ask("POST", "/slice/0.20/15/off", bytes(cube()),
                                    {"Origin": "http://" + host, "X-Liberator": "slice"})
        self.assertEqual(status, 503)
        self.assertIn(b"Install UltiMaker Cura", body)


    def saved_printer(self):
        status, body = self.ask("POST", "/api/check", json.dumps({"ip": "192.168.1.10"}), self.setup_headers())
        status, body = self.ask("POST", "/api/save", json.dumps({"ticket": json.loads(body)["ticket"], "name": "T"}),
                                self.setup_headers())
        return json.loads(body)["printers"][0]["id"]

    def test_bundled_health_reports_protocol(self):
        with mock.patch.dict(os.environ, {"UNANCHORED_BUNDLED": "1"}):
            status, body = self.ask("GET", "/health")
            self.assertEqual((status, json.loads(body)), (200, {"ok": True, "protocol": False}))
            self.server.modules = object()
            self.assertEqual(json.loads(self.ask("GET", "/health")[1]), {"ok": True, "protocol": True})

    def test_bundled_missing_protocol_message(self):
        pid = self.saved_printer()
        host = f"127.0.0.1:{self.port}"
        slice_headers = {"Origin": "http://" + host, "X-Liberator": "slice", "Content-Type": "application/json"}
        login = json.dumps({"email": "a@b.c", "password": "pw", "region": "us"})
        with mock.patch.dict(os.environ, {"UNANCHORED_BUNDLED": "1"}):
            status, body = self.ask("POST", "/api/vendor/login", login, self.setup_headers())
            self.assertEqual((status, json.loads(body)), (503, {"error": slicer.NO_PROTOCOL}))
            for path in ("/printer/camera", "/printer/monitor"):
                status, body = self.ask("POST", path, json.dumps({"id": pid}), slice_headers)
                self.assertEqual((status, body.decode()), (400, slicer.NO_PROTOCOL), path)
        self.assertEqual(slicer.NO_PROTOCOL, "This build is missing its printer protocol. Reinstall Unanchored.")
        status, body = self.ask("POST", "/api/vendor/login", login, self.setup_headers())
        self.assertEqual(json.loads(body), {"error": "Install the workflow dependencies first."})


class Hosts(AppServer):
    """The Host and Origin checks live in one place."""

    def test_hosts_set_after_bind(self):
        self.assertEqual(self.server.hosts, {f"127.0.0.1:{self.port}"})

    def test_extra_host_accepted(self):
        self.server.hosts.add("tower.local:%d" % self.port)
        status, _ = self.ask("GET", "/health", headers={"Host": "tower.local:%d" % self.port})
        self.assertEqual(status, 200)
        status, _ = self.ask("GET", "/health", headers={"Host": "other:%d" % self.port})
        self.assertEqual(status, 403)

    def test_https_origin_refused_without_lan(self):
        headers = self.setup_headers()
        headers["Origin"] = f"https://127.0.0.1:{self.port}"
        status, _ = self.ask("POST", "/api/check", "{}", headers)
        self.assertEqual(status, 403)

    def test_bare_server_still_loopback(self):
        server = slicer.ThreadingHTTPServer(("127.0.0.1", 0), slicer.Handler)
        server.modules = True
        port = server.server_port
        Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        conn = HTTPConnection("127.0.0.1", port, timeout=5)
        self.addCleanup(conn.close)
        conn.request("GET", "/health", headers={"Host": f"127.0.0.1:{port}"})
        self.assertEqual(conn.getresponse().status, 200)


class Run(unittest.TestCase):
    """run() with the protocol failing to load: it says why on stderr and still serves."""

    def run_with(self, error):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        folder = Path(tmp.name)
        registry = setup.Registry(folder / "printer-setup", lambda host: "fixture")
        broken = mock.MagicMock(side_effect=error)
        with mock.patch.object(slicer.link, "registry", lambda: registry), \
                mock.patch.object(slicer.homeassistant, "STORE", folder / "homeassistant.json"), \
                mock.patch.object(slicer.live, "BROKER", folder / "broker.json"), \
                mock.patch.object(slicer.link.local, "protocol", broken):
            server = slicer.build(port=0)
            server.serve_forever = lambda: None
            ready, err = [], io.StringIO()
            with contextlib.redirect_stderr(err):
                slicer.run(server, ready=ready.append)
        self.assertEqual(ready, [server.server_port])
        self.assertIsNone(server.modules)
        return err.getvalue()

    def test_protocol_failure_is_reported(self):
        err = self.run_with(slicer.link.local.LocalError("Protocol file changed: cli/mqtt.py"))
        self.assertIn("Protocol file changed: cli/mqtt.py", err)

    def test_import_failure_names_only_the_module(self):
        err = self.run_with(ImportError("cannot import name x", name="crcmod", path="/Users/someone/x.py"))
        self.assertIn("missing module crcmod", err)
        self.assertNotIn("/Users/someone", err)

class BareServer(unittest.TestCase):
    """A server made from slicer.Handler without build(), as experiments/console_lab.py does."""

    def setUp(self):
        self.server = slicer.ThreadingHTTPServer(("127.0.0.1", 0), slicer.Handler)
        self.server.modules = True
        self.port = self.server.server_port
        Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def ask(self, method, path, body=None, headers=None):
        conn = HTTPConnection("127.0.0.1", self.port, timeout=5)
        self.addCleanup(conn.close)
        conn.request(method, path, body, {"Host": f"127.0.0.1:{self.port}", **(headers or {})})
        res = conn.getresponse()
        return res.status, res.read()

    def test_setup_and_vendor_routes_absent(self):
        get = {"X-Liberator": "setup"}
        for path in ("/api/vendor/status", "/api/printers", "/setup"):
            self.assertEqual(self.ask("GET", path, headers=get)[0], 404, path)
        host = f"127.0.0.1:{self.port}"
        post = {"Origin": "http://" + host, "X-Liberator": "setup", "Content-Type": "application/json"}
        with mock.patch.object(slicer.vendor_keys, "save") as save, \
                mock.patch.object(slicer.vendor_keys, "login") as login:
            for path in ("/api/vendor/import", "/api/vendor/login", "/api/check"):
                self.assertEqual(self.ask("POST", path, "{}", post)[0], 404, path)
        save.assert_not_called()
        login.assert_not_called()

    def test_health_still_answers(self):
        status, body = self.ask("GET", "/health")
        self.assertEqual((status, json.loads(body)["ok"]), (200, True))

class CoreText(unittest.TestCase):
    def test_no_docker_desktop_in_core_text(self):
        root = Path(__file__).resolve().parents[1]
        for name in ("tools/slicer.py", "Liberator.html"):
            self.assertNotIn("Docker Desktop", (root / name).read_text(encoding="utf-8"), name)

    def test_no_checkout_folder_names_in_core_text(self):
        root = Path(__file__).resolve().parents[1]
        for name in ("tools/slicer.py", "Liberator.html"):
            text = (root / name).read_text(encoding="utf-8")
            self.assertNotIn("data/profiles/mine", text, name)
            self.assertNotIn("data/exports", text, name)

