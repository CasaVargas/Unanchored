"""Local Mac STL slicer. Only the bundled dashboard can submit jobs.

Also serves the printer routes for that dashboard, including a read-only
G-code console (tools/console.py), temperature and fan control
(tools/control.py), home and jog (tools/motion.py), live tuning
(tools/tuning.py) and bed levelling (tools/levelling.py).
"""
from contextlib import ExitStack
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import json
import time
import secrets
import socket
import socketserver
if __package__:
    from . import printer_link as link
else:
    import printer_link as link
from docker import setup_server
from tools import access, broker, calibration, console, history, homeassistant, notify, control, job, levelling, live, macros, motion, paths, plan, profile_edit, profiles, rooted, settings, spools, stored, timelapse, transport, tuning, uploads, vendor_keys
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import webbrowser

ROOT = Path(__file__).resolve().parents[1]
NO_CURA = "Install UltiMaker Cura to slice here. Slicing is tested on macOS and Linux only."
if sys.platform == "linux":
    NO_CURA += " Keep Cura's AppImage in Downloads or ~/Applications, and make it executable."
OLD_CURA = "This UltiMaker Cura has no AnkerMake M5. Install a newer one."
OLD_LINUX = "This UltiMaker Cura needs a newer Linux system than this one."
LOADER = "/lib64/ld-linux-x86-64.so.2"
LAN_ERROR = {"error": "LAN unavailable. Check this computer's network and the printer's address."}
NO_REPLY_HINT = "Check the IP and that this computer is on the printer's network."
SETUP_ACTIONS = {"/api/" + op for op in ("check", "save", "recheck", "forget")}
SETUP_PAGES = ("/setup", "/api/printers", "/api/vendor/status")
VENDOR_ACTIONS = {"/api/vendor/login": 2048, "/api/vendor/import": 65536}
OPEN = {("GET", "/health"), ("GET", "/signin"), ("POST", "/signin"),
        ("GET", "/api/version"), ("POST", "/api/files/local")}   # upload-host routes keep their API key
PAGES = ("/", "/setup", "/preview")
UNLISTED = b"Add this address to UNANCHORED_HOSTS."
NO_WORKFLOW = broker.NO_WORKFLOW
NO_PROTOCOL = broker.NO_PROTOCOL
LIMIT = 32 * 1024 * 1024
BUSY = threading.Lock()


class NoCura(Exception):
    pass


def cura_paths():
    """(CuraEngine, definitions folder) from paths.cura(), or None when Cura is not installed.
    (AppImage, None) when Cura is an AppImage: unpack() gives the two."""
    folder = paths.cura()
    if folder is None:
        return None
    if folder.is_file():
        return folder, None
    return folder / paths.CURA_ENGINE, folder / "share/cura/resources/definitions"


def unpack(appimage, folder):
    """CuraEngine's command and the definitions folder, copied out of Cura's AppImage into `folder`.

    The engine names its loader by a relative path, so it only starts through the
    system's loader, which also gets the folder with the AppImage's libraries.
    """
    # AppImageLauncher would offer to move the file instead of running it.
    env = dict(os.environ, APPIMAGELAUNCHER_DISABLE="1")
    for part in (paths.CURA_ENGINE, "lib*.so*", "share/cura/resources/definitions/*", "share/cura/resources/extruders/*"):
        subprocess.run([appimage, "--appimage-extract", part], cwd=folder, env=env, stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=60)
    root = Path(folder) / "squashfs-root"
    if not (root / paths.CURA_ENGINE).is_file() or not (root / paths.CURA_DEFINITION).is_file():
        raise NoCura(OLD_CURA)
    return [LOADER, "--library-path", root, root / paths.CURA_ENGINE], (root / paths.CURA_DEFINITION).parent


def validate(code):
    if (b";TARGET_MACHINE.NAME:AnkerMake M5" not in code or
            b";LAYER:0" not in code or b";TYPE:WALL-OUTER" not in code or
            b"{" in code or not code.rstrip().endswith(b";End of Gcode")):
        raise ValueError("No complete M5 job. Check the STL mesh and scale.")
    for axis, limit in zip("XYZ", (235, 235, 250)):
        values = []
        for key in (b"MIN", b"MAX"):
            match = re.search(rb"(?m)^;" + key + axis.encode() + rb":([^\n]+)", code)
            if not match:
                raise ValueError("Missing toolpath bounds.")
            values.append(float(match[1]))
        low, high = values
        if not 0 <= low <= high <= limit:
            raise ValueError("Toolpaths exceed the M5 build volume. Scale down the STL.")


def slice_stl(data, height, density, supports):
    if height not in ("0.16", "0.20", "0.24") or density not in ("10", "15", "20", "25"):
        raise ValueError("Invalid slice settings.")
    if not (data.lstrip().lower().startswith(b"solid") or
            len(data) == 84 + 50 * int.from_bytes(data[80:84], "little")):
        raise ValueError("Choose a binary or ASCII STL file.")
    # CLI does not evaluate all Cura GUI formulas. Supply derived settings directly.
    settings = dict(center_object="true", material_diameter=1.75, machine_nozzle_size=0.4,
                    layer_height=height, layer_height_0=0.2, roofing_layer_count=0,
                    flooring_layer_count=0, material_print_temperature=210,
                    material_print_temperature_layer_0=210, material_bed_temperature=60,
                    material_bed_temperature_layer_0=60, infill_pattern="lines",
                    infill_sparse_density=density, infill_line_distance=40 / int(density),
                    infill_line_width=0.4, support_enable=str(supports).lower(),
                    support_angle=50, support_type="everywhere", adhesion_type="skirt")
    found = cura_paths()
    if found is None:
        raise NoCura(NO_CURA)
    with tempfile.TemporaryDirectory() as folder:
        engine, defs = found
        command = [engine]
        if defs is None:
            command, defs = unpack(engine, folder)
        args = [*command, "slice", "-j", defs / "fdmprinter.def.json",
                "-j", defs / "ankermake_m5.def.json"]
        for key, value in settings.items():
            args.extend(["-s", f"{key}={value}"])
        model = Path(folder) / "model.stl"
        output = Path(folder) / "job.gcode"
        model.write_bytes(data)
        env = dict(os.environ, CURA_ENGINE_SEARCH_PATH=os.pathsep.join(map(str, (defs, defs.parent / "extruders"))))
        try:
            subprocess.run([*args, "-o", output, "-l", model], cwd=folder, env=env,
                           stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                           check=True, timeout=120)
        except subprocess.CalledProcessError as exc:
            if re.search(rb"GLIBC(XX)?_[\d.]+' not found", exc.stderr or b""):
                raise NoCura(OLD_LINUX) from None
            raise
        if output.stat().st_size > LIMIT:
            raise ValueError("G-code exceeds the 32 MiB preview limit.")
        code = output.read_bytes()
        validate(code)
        return code


class Handler(BaseHTTPRequestHandler):
    timeout = 20        # seconds to send a request; an idle LAN client cannot hold a thread
    server_version, sys_version = "Unanchored", ""      # no Python version in the Server header

    def version_string(self):
        return self.server_version

    def send(self, status, data, mime="text/plain", token=None, cookie=None):
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Security-Policy", "default-src 'none'; script-src 'unsafe-inline'; "
                         "style-src 'unsafe-inline'; connect-src 'self'; img-src data:; frame-ancestors 'none'")
        if token:
            self.send_header("X-Job", token)
        if cookie is not None:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
        self.wfile.write(data)

    def lan(self):
        """LAN mode is on. Checked by identity: a session table may be empty and still on."""
        return getattr(self.server, "lan", None) is not None

    def valid(self):
        """The Host header is one the server answers to. Bare servers allow loopback only."""
        hosts = getattr(self.server, "hosts", None)
        if hosts is None:
            hosts = {f"127.0.0.1:{self.server.server_port}"}
        return (self.headers.get("Host") or "").lower() in hosts

    def same_origin(self):
        """The Origin header names the same site as Host. https counts only in LAN mode."""
        host, origin = self.headers.get("Host"), self.headers.get("Origin")
        if host is None or origin is None:
            return False
        host, origin = host.lower(), origin.lower()
        if origin == "http://" + host:
            return True
        return self.lan() and origin == "https://" + host

    def slicer_request(self):
        """An upload-host request from a slicer: right Host, no browser Origin, the API key."""
        if not self.valid() or self.headers.get("Origin") is not None:
            self.send(403, b"Forbidden")
            return False
        if not uploads.allowed(self.headers.get("X-Api-Key")):
            self.send(403, b"Wrong or missing API key. Copy it from the Unanchored dashboard.")
            return False
        return True

    def upload(self):
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if not 1 <= size <= uploads.LIMIT + 65536:
                raise uploads.Rejected(413, "Send one G-code file up to 128 MiB.")
            self.connection.settimeout(60)
            answer = uploads.receive(self.headers.get("Content-Type"), self.rfile.read(size))
            self.send(201, json.dumps(answer).encode(), "application/json")
        except uploads.Rejected as exc:
            self.send(exc.status, str(exc).encode())
        except (OSError, ValueError):
            self.send(400, b"Upload failed.")

    def setup_get(self):
        """Health, the setup page, the preview and the saved-printer list. True if handled."""
        if self.path not in ("/health", "/preview") + SETUP_PAGES:
            return False
        if self.path in SETUP_PAGES and not self.setup_routes():
            self.send(404, b"Not found")
        elif not self.valid():
            self.send(403, b"Forbidden")
        elif self.path == "/health":
            health = {"ok": True}
            if paths.bundled():                 # a packaged build must ship its protocol
                health["protocol"] = getattr(self.server, "modules", None) is not None
            self.send(200, json.dumps(health).encode(), "application/json")
        elif self.path == "/setup":
            self.send(200, (ROOT / "docker/setup.html").read_bytes(), "text/html")
        elif self.path == "/preview":
            self.send(200, (ROOT / "Liberator.html").read_bytes(), "text/html")
        elif self.headers.get("X-Liberator") != "setup":
            self.send(403, b"Forbidden")
        elif self.path == "/api/vendor/status":
            status = {"available": True, "login": bool(getattr(self.server, "allow_vendor_login", False)),
                      "exists": paths.ankerctl_profile().is_file()}
            if os.environ.get("UNANCHORED_DESKTOP") == "1" and sys.platform == "darwin":
                status["desktop"] = "macos"       # the Mac app asks for Local Network access
            self.send(200, json.dumps(status).encode(), "application/json")
        else:
            listing = {"printers": self.server.registry.listing()}
            self.send(200, json.dumps(listing).encode(), "application/json")
        return True

    def setup_routes(self):
        """Only servers made by build() opt in to the setup and camera-key routes."""
        return getattr(self.server, "setup_routes", False) is True

    def setup_allowed(self):
        """The setup page's POST checks, as in docker/setup_server.py. Sends 403 and False if not."""
        if (not self.valid() or not self.same_origin()
                or self.headers.get("X-Liberator") != "setup"
                or self.headers.get_content_type() != "application/json"):
            self.send(403, b"Forbidden")
            return False
        return True

    def setup_body(self, limit=2048):
        """The JSON body, or None if it is the wrong size or not JSON. OSError if unreadable."""
        self.connection.settimeout(8)
        return setup_server.read_body(self.headers, self.rfile, limit)

    def setup_post(self):
        """The setup page's actions, with the same checks as docker/setup_server.py."""
        if not self.setup_allowed():
            return
        try:
            body = self.setup_body()
        except OSError:
            code, answer = 503, dict(LAN_ERROR)
        else:
            code, answer = setup_server.run_action(self.server.registry, self.path[5:], body, NO_REPLY_HINT, LAN_ERROR)
        self.send(code, json.dumps(answer).encode(), "application/json")

    def vendor_post(self):
        """Camera keys by a one-time vendor sign-in or an imported profile. Keys never go back."""
        if not self.setup_allowed():
            return
        signin = self.path == "/api/vendor/login"
        if signin and not getattr(self.server, "allow_vendor_login", False):
            return self.answer(403, {"error": "Sign-in is off here. Import default.json instead."})
        if signin and getattr(self.server, "modules", None) is None:
            return self.answer(503, {"error": broker.no_protocol()})
        try:
            body = self.setup_body(VENDOR_ACTIONS[self.path])
        except OSError:
            return self.answer(400, {"error": "Check your input."})
        if not isinstance(body, dict) or not isinstance(body.get("replace", False), bool):
            return self.answer(400, {"error": "Check your input."})
        target = paths.ankerctl_profile()
        try:
            if signin:
                fields = [body.get(k, "") for k in ("email", "password", "region", "captcha_id", "captcha_answer")]
                if (not all(isinstance(f, str) and len(f) <= 512 for f in fields)
                        or not fields[0] or not fields[1] or fields[2] not in vendor_keys.REGIONS):
                    return self.answer(400, {"error": "Check your input."})
                result = vendor_keys.login(*fields, path=target, replace=body.get("replace", False))
            else:
                if not isinstance(body.get("profile"), dict):
                    raise ValueError(vendor_keys.NOT_PROFILE)
                count = vendor_keys.validate(body["profile"])
                backup = vendor_keys.save(body["profile"], target, body.get("replace", False))
                result = {"saved": True, "printers": count, "backup": backup.name if backup else None}
        except ImportError:
            return self.answer(503, {"error": broker.no_protocol()})
        except vendor_keys.Exists as exc:
            return self.answer(409, {"error": str(exc)})
        except ValueError as exc:
            return self.answer(400, {"error": str(exc)})
        except OSError:
            return self.answer(500, {"error": "Could not save the profile. Check the data folder."})
        self.answer(200, result)

    def answer(self, code, data):
        self.send(code, json.dumps(data).encode(), "application/json")

    def gate(self):
        """LAN mode only: a listed Host, then a session or an open route. Sends the refusal and False."""
        if not self.lan():
            return True
        if not self.valid():
            self.send(403, UNLISTED)
            return False
        if (self.command, self.path) in OPEN:
            return True
        cookies = self.headers.get_all("Cookie") or []
        if any(self.server.lan.valid(v) for header in cookies for v in access.sessions_from(header)):
            return True
        if self.command == "GET" and self.path in PAGES:
            self.send_response(303)
            self.send_header("Location", "/signin")
            self.send_header("Content-Length", "0")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
        else:
            self.answer(401, {"error": "Sign in first."})
        return False

    def signin_allowed(self):
        """The sign-in page's POST checks. Sends 403 and False if not."""
        if (not self.valid() or not self.same_origin()
                or self.headers.get("X-Liberator") != "signin"
                or self.headers.get_content_type() != "application/json"):
            self.send(403, b"Forbidden")
            return False
        return True

    def signin(self):
        """Trade the access token for a session cookie. Failures count per client address."""
        if not self.signin_allowed():
            return
        address, limiter = self.client_address[0], self.server.limiter
        if limiter.blocked(address):
            return self.answer(429, {"error": "Too many tries. Wait a minute."})
        try:
            body = self.setup_body(512)
        except OSError:
            body = None
        given = body.get("token") if isinstance(body, dict) else None
        if not isinstance(given, str):
            limiter.failed(address)
            return self.answer(400, {"error": "Check your input."})
        if not access.check(given, self.server.token):
            limiter.failed(address)
            return self.answer(401, {"error": "Wrong token."})
        limiter.succeeded(address)
        self.send(200, b'{"ok": true}', "application/json", cookie=access.cookie(self.server.lan.create()))

    def signout(self):
        """Drop this browser's session and clear its cookie."""
        if not self.signin_allowed():
            return
        for header in self.headers.get_all("Cookie") or []:
            for value in access.sessions_from(header):
                self.server.lan.drop(value)
        self.send(200, b'{"ok": true}', "application/json", cookie=access.cookie(""))

    def do_GET(self):
        if not self.gate():
            return
        if self.path == "/signin" and self.lan():
            return self.send(200, (ROOT / "docker/signin.html").read_bytes(), "text/html")
        if self.setup_get():
            return
        if self.path == "/api/version":
            if self.slicer_request():
                self.send(200, json.dumps(uploads.VERSION).encode(), "application/json")
            return
        lapse = re.fullmatch(r"/timelapse/(\d{8}T\d{6}Z)\.mp4", self.path)
        if lapse and self.valid() and getattr(self.server, "timelapse", None):
            try:
                video = self.server.timelapse.video(lapse[1])
                size = video.stat().st_size
            except (ValueError, OSError):
                return self.send(404, b"Not found")
            self.send_response(200)
            self.send_header("Content-Type", "video/mp4")
            self.send_header("Content-Length", str(size))
            self.send_header("Content-Disposition", f'attachment; filename="timelapse-{lapse[1]}.mp4"')
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            with video.open("rb") as source:
                shutil.copyfileobj(source, self.wfile)
            return
        if self.path != "/" or not self.valid():
            return self.send(404, b"Not found")
        html = (ROOT / "Liberator.html").read_bytes()
        html = html.replace(b"default-src 'none';", b"default-src 'none'; connect-src 'self';")
        self.send(200, html.replace(b"<body>", b'<body data-slicer="true">'), "text/html")

    def held(self, feed, target, state):
        """The one guarded link for this printer and broker, shared by every panel."""
        held = getattr(self.server, "console", None)
        if not held or held[0] != (target, state["source"]):
            serial = feed.topic.split("/")[3]
            wire = transport.Link(levelling.Backend(feed, target), getattr(feed, "model", "m5"), target[1])
            held = ((target, state["source"]), console.Console(wire, state["source"], (serial, target[0])))
            self.server.console = held
        return held

    @staticmethod
    def fresh(feed, target, state):
        """The M5 reports its print state only on change. Ask once, then wait briefly."""
        if "print_state" in state["values"]:
            return state
        feed.query(target)
        for _ in range(15):
            time.sleep(0.1)
            state = feed.request(target, "read")
            if "print_state" in state["values"]:
                break
        return state

    def printer(self, size):
        if not 1 <= size <= (262144 if self.path == "/printer/profiles" else
                             8192 if self.path == "/printer/calibration" else 2048):
            raise ValueError("Invalid printer request.")
        body = json.loads(self.rfile.read(size))
        if not isinstance(body, dict):
            raise ValueError("Invalid printer request.")
        db = self.server.registry
        pid = body.get("id")
        camera = getattr(self.server, "camera", None)
        modules = getattr(self.server, "modules", None)
        if self.path == "/printer/broker":
            action = body.get("action")
            if action not in ("start", "stop", "status"):
                raise ValueError("Unknown broker action.")
            try:
                result = self.server.broker.action(action, link.target(db, pid), modules)
            except (subprocess.SubprocessError, OSError, KeyError, TypeError):
                runner = getattr(self.server.broker, "runner", None)
                hint = getattr(runner, "hint", None) or "Check the broker logs, the saved M5 and port 8789."
                raise ValueError(hint)
        elif self.path in ("/printer/camera", "/printer/frame", "/printer/close"):
            target = link.target(db, pid)
            if self.path == "/printer/camera":
                if not modules:
                    raise ValueError(NO_PROTOCOL if paths.bundled() else "Prepare the local transport first.")
                camera.start(target, modules)
            result = camera.poll(target, self.path == "/printer/close")
        elif self.path in ("/printer/monitor", "/printer/read", "/printer/disconnect",
                           "/printer/pause", "/printer/resume", "/printer/stop",
                           "/printer/auto-pause", "/printer/auto-stop"):
            target = link.target(db, pid)
            feed = self.server.feed
            action = self.path.split("/")[-1]
            if action == "monitor":
                if not modules:
                    raise ValueError(NO_PROTOCOL if paths.bundled() else "Prepare the local transport first.")
                # A reload or a second page joins the monitor that is already running
                # for the same printer and broker. Nothing new is opened.
                running = (feed.thread and feed.thread.is_alive() and feed.until > time.monotonic()
                           and feed.target == target and feed.source == body.get("source"))
                if not running:
                    try:
                        feed.start(target, modules, body.get("source"))
                    except (KeyError, TypeError, OSError, ImportError):
                        raise ValueError("Check your broker settings, profile and Python dependencies.")
                action = "read"
            if (action in ("pause", "resume", "stop", "auto-pause", "auto-stop")
                    and body.get("confirm") != action):
                raise ValueError("Confirm this printer action.")
            if action in ("pause", "resume", "stop"):
                state = feed.request(target, "read")
                if not state["active"] or state["status"] != "Subscribed":
                    raise ValueError("No recent matching print state. Check the M5.")
                state = self.fresh(feed, target, state)
                wire = self.held(feed, target, state)[1].link
                result = job.Job(wire).run(action, state["values"].get("print_state"), body.get("confirm"),
                                           body.get("form", "nested"), body.get("cooldown") is True)
            else:
                result = feed.request(target, action)
                tracker = getattr(self.server, "tracker", None)
                running = tracker.current() if action == "read" and tracker and result.get("active") else None
                if running:                 # the Print page's title and time left. Nothing here names the printer.
                    result["print"] = {"name": running["name"], "started": running["started"],
                                       "time_left_s": homeassistant.state(result["values"], running)["time_left"]}
                if (action == "read" and result["active"] and result["status"] == "Subscribed"
                        and "print_state" not in result["values"]
                        and time.monotonic() - getattr(self.server, "asked", 0) > 20):
                    # The M5 reports its state only when it changes. Ask again when it has gone stale.
                    self.server.asked = time.monotonic()
                    try:
                        feed.query(target)
                    except ValueError:
                        pass
        elif self.path in ("/printer/console", "/printer/probe", "/printer/control", "/printer/motion",
                           "/printer/tuning", "/printer/levelling", "/printer/files", "/printer/settings",
                           "/printer/rooted"):
            target = link.target(db, pid)
            feed = self.server.feed
            state = feed.request(target, "read") if feed.thread and feed.target == target else {"active": False}
            if not state["active"] or state["status"] != "Subscribed":
                raise ValueError("Start Monitor for this M5 first.")
            held = self.held(feed, target, state)
            if (self.path != "/printer/probe" and body.get("action") not in ("macros", "save-macro", "delete-macro")
                    and (body.get("action") != "status" or body.get("refresh"))):
                state = self.fresh(feed, target, state)
            printing = {"printing": True, "paused": True, "ended": False}.get(state["values"].get("print_state"))
            leveller = getattr(self.server, "levelling", None)
            if not leveller or leveller[0] is not held[1].link:
                leveller = (held[1].link, levelling.Levelling(held[1].link))
                self.server.levelling = leveller
            if (self.path in ("/printer/motion", "/printer/tuning", "/printer/control")
                    and body.get("action") not in ("status", "presets", "save-preset", "delete-preset")
                    and leveller[1].running(state["values"])):
                raise motion.Refused("Levelling is running. Nothing was sent.")
            if self.path == "/printer/rooted":
                if body.get("action") == "status":
                    result = {"ready": rooted.ready(target[0])}
                elif body.get("action") == "read":
                    if leveller[1].running(state["values"]):
                        raise rooted.Refused("Levelling is running. Nothing was sent.")
                    result = rooted.read(target[0], state["values"])
                else:
                    raise ValueError("Unknown rooted action.")
            elif self.path == "/printer/levelling":
                result = leveller[1].run(body.get("action"), state["values"], printing, body.get("confirm"))
            elif self.path == "/printer/settings":
                editor = getattr(self.server, "settings", None)
                if not editor or editor[0] is not held[1].link:
                    editor = (held[1].link, settings.Settings(held[1].link, held[1].secrets))
                    self.server.settings = editor
                result = editor[1].run(body.get("action"), body, printing, body.get("confirm"),
                                       leveller[1].running(state["values"]))
            elif self.path == "/printer/files":
                keeper = getattr(self.server, "stored", None)
                if not keeper or keeper[0] is not held[1].link:
                    keeper = (held[1].link, stored.Stored(held[1].link))
                    self.server.stored = keeper
                result = keeper[1].run(body.get("action"), body, printing, leveller[1].running(state["values"]))
            elif self.path == "/printer/motion":
                mover = getattr(self.server, "motion", None)
                if not mover or mover[0] is not held[1].link:
                    mover = (held[1].link, motion.Motion(held[1].link, getattr(self.server, "motion_pause", 2.0)))
                    self.server.motion = mover
                result = mover[1].run(body.get("action"), body, printing,
                                      state["values"].get("nozzle_c"), body.get("confirm"))
            elif self.path == "/printer/tuning":
                tuner = getattr(self.server, "tuning", None)
                if not tuner or tuner[0] is not held[1].link:
                    tuner = (held[1].link, tuning.Tuning(held[1].link))
                    self.server.tuning = tuner
                result = tuner[1].run(body.get("action"), body, printing, body.get("confirm"))
                if result.get("sent"):
                    feed.query(target)                  # refresh what the printer reports. A read
            elif self.path == "/printer/control":
                action = body.get("action")
                if action == "presets":
                    result = {"presets": control.presets()}
                elif action == "save-preset":
                    result = {"presets": control.save_preset(body.get("name"), body.get("nozzle"), body.get("bed"),
                                                                 held[1].link.model)}
                elif action == "delete-preset":
                    result = {"presets": control.delete_preset(body.get("name"))}
                else:
                    result = control.Control(held[1].link).run(action, body, printing, body.get("confirm"))
            elif self.path == "/printer/probe":
                if body.get("confirm") != "probe":
                    raise ValueError("Confirm the probe.")
                result = held[1].probe(printing)
            else:
                action = body.get("action") or "send"
                busy = leveller[1].running(state["values"])
                if action == "status":
                    result = {"unlocked": held[1].unlocked(), "macros": macros.listing()}
                elif action == "unlock":
                    result = held[1].unlock(body.get("word"))
                elif action == "lock":
                    result = held[1].lock()
                elif action == "save-macro":
                    result = {"macros": macros.save(body.get("name"), body.get("macro"), held[1].link.model)}
                elif action == "delete-macro":
                    result = {"macros": macros.delete(body.get("name"))}
                elif action == "run-macro":
                    if busy:
                        raise motion.Refused("Levelling is running. Nothing was sent.")
                    held[1].unlocked()
                    result = macros.run(held[1].link, body.get("name"), body.get("inputs"), printing,
                                        body.get("confirm"))
                elif action == "send":
                    line = body.get("line")
                    if not isinstance(line, str) or len(line) > 80:
                        raise ValueError("Enter one short command.")
                    # While levelling runs only the five reads go out.
                    result = (held[1].ask(line, printing) if busy
                              else held[1].send(line, printing, body.get("confirm")))
                else:
                    raise ValueError("Unknown console action.")
        elif self.path == "/printer/homeassistant":
            bridge, action = getattr(self.server, "bridge", None), body.get("action")
            if not bridge:
                raise ValueError("Home Assistant publishing is not running on this server.")
            if action == "status":
                result = bridge.public()
            elif action == "save":
                result = bridge.save(body.get("settings"))
            elif action == "remove":
                if body.get("confirm") is not True:
                    raise ValueError("Confirm removing the sensors.")
                result = bridge.remove()
            else:
                raise ValueError("Unknown Home Assistant action.")
        elif self.path in ("/printer/spools", "/printer/plan"):
            ledger, queue = getattr(self.server, "ledger", None), getattr(self.server, "plan", None)
            if not ledger or not queue:
                raise ValueError("The ledger is not running on this server.")
            action = body.get("action")

            def library(name):
                row = next((f for f in uploads.listing() if f["name"] == name), None)
                if not row:
                    raise ValueError("That file is no longer in the file library.")
                return row
            if self.path == "/printer/spools":
                if action == "list":
                    result = ledger.listing()
                elif action == "add":
                    result = ledger.add(body.get("spool"))
                elif action == "select":
                    result = ledger.select(body.get("spool_id"))
                elif action == "archive":
                    result = ledger.archive(body.get("spool_id"), body.get("archived"))
                elif action == "use":
                    ledger.use(body.get("spool_id"), body.get("use_length"), body.get("use_weight"), {"manual": True})
                    result = ledger.listing()
                elif action == "measure":
                    result = ledger.measure(body.get("spool_id"), body.get("remaining_weight"))
                elif action == "check":
                    result = ledger.preflight(library(body.get("name"))["facts"].get("filament_mm"))
                else:
                    raise ValueError("Unknown spool action.")
            elif action == "list":
                result = queue.listing()
            elif action == "add":
                result = queue.add(library(body.get("name"))["name"])
            elif action == "remove":
                result = queue.remove(body.get("index"))
            elif action == "move":
                result = queue.move(body.get("index"), body.get("step"))
            elif action == "mark":
                result = queue.mark(body.get("index"), body.get("state"))
            elif action == "tick":
                result = queue.tick(body.get("confirm"))
            elif action == "stage":
                # Makes the next file the current job, as slicing does. Sending and starting stay
                # separate, confirmed steps on /printer/transfer and /printer/start.
                rows = queue.listing()
                if rows["next"] is None:
                    raise ValueError("Nothing is waiting in the plan.")
                row = library(rows["items"][rows["next"]]["name"])
                if row["ok"] is not True:
                    raise ValueError("This file did not pass the G-code check. Open it in the file library.")
                check = ledger.preflight(row["facts"].get("filament_mm"))
                if check["enough"] is False and body.get("short_ok") is not True:
                    raise ValueError(check["message"] + " Change the spool, or confirm to stage it anyway.")
                tracker, feed = getattr(self.server, "tracker", None), getattr(self.server, "feed", None)
                busy = bool(tracker and tracker.current()) or bool(
                    feed and feed.thread and feed.current().get("print_state") in ("printing", "paused", "heating"))
                name = queue.stage(busy)
                try:
                    code = uploads.read(name)
                except (ValueError, OSError):
                    queue.unstage(name)
                    raise ValueError("That file could not be read from the file library.") from None
                token = secrets.token_urlsafe(24)
                self.server.job = (token, code)
                result = dict(queue.listing(), token=token, name=name, filament=check["message"])
            else:
                raise ValueError("Unknown plan action.")
        elif self.path == "/printer/timelapse":
            lapse, action = getattr(self.server, "timelapse", None), body.get("action")
            if not lapse:
                raise ValueError("Timelapse is not running on this server.")
            if action == "status":
                result = lapse.status()
            elif action == "start":
                if body.get("confirm") is not True:
                    raise ValueError("Confirm that camera frames may be saved on this computer.")
                watched = getattr(self.server, "feed", None)
                if (watched and watched.thread and watched.thread.is_alive()
                        and not live.packet.CAMERA[getattr(watched, "model", "m5")]):
                    raise ValueError("The M5C has no camera, so there are no frames to save.")
                result = lapse.start(body.get("mode"), body.get("seconds", 10))
            elif action == "stop":
                result = lapse.stop()
            elif action == "render":
                result = lapse.render(body.get("name"), body.get("fps", 30))
            elif action == "delete":
                result = lapse.delete(body.get("name"), body.get("confirm"))
            else:
                raise ValueError("Unknown timelapse action.")
        elif self.path in ("/printer/history", "/printer/notify"):
            tracker, notifier = getattr(self.server, "tracker", None), getattr(self.server, "notifier", None)
            if not tracker or not notifier:
                raise ValueError("History is not running on this server.")
            action = body.get("action")
            if self.path == "/printer/history" and action == "list":
                result = {"rows": tracker.history.rows(100), "totals": tracker.history.totals(),
                          "now": tracker.current()}
            elif self.path == "/printer/notify" and action == "status":
                result = notifier.public()
            elif self.path == "/printer/notify" and action == "save":
                result = notifier.save(body.get("settings"))
            elif self.path == "/printer/notify" and action == "test":
                if not notifier.send("test", wait=True):
                    raise ValueError("Turn on a target and save first.")
                result = notifier.public()
            else:
                raise ValueError("Unknown history action.")
        elif self.path == "/printer/calibration":
            action, model = body.get("action"), body.get("model") or "m5"
            if action == "make":
                result = calibration.make(body.get("test"), body.get("params"), model, tower=body.get("tower"))
            elif action == "apply":
                info = body.get("info")
                if (not isinstance(info, dict) or info.get("test") not in calibration.TESTS
                        or not isinstance(info.get("values"), list) or not 2 <= len(info["values"]) <= 30
                        or not all(type(v) in (int, float) for v in info["values"])
                        or type(info.get("band", 1)) not in (int, float)):
                    raise ValueError("Generate the test first.")
                value = calibration.value_for(info, body.get("measure"))
                chosen = next((s for s in profiles.sources() if s["id"] == body.get("source")), None)
                family = body.get("family")
                if not chosen or body.get("name") not in profile_edit.owned("filament").get(family, []):
                    raise ValueError("Choose one of your own filament presets. Make one in the profile studio first.")
                lib = profile_edit.library(chosen["paths"])
                profile_edit.save(lib, family, "filament", body["name"], None,
                                  calibration.changes(family, info, value), model)
                result = {"value": value, "saved": body["name"]}
            else:
                raise ValueError("Unknown calibration action.")
        elif self.path == "/printer/profiles":
            action = body.get("action") or "sources"
            found = profiles.sources()
            if action == "sources":
                result = {"sources": [{"id": s["id"], "label": s["label"]} for s in found]}
            else:
                chosen = next((s for s in found if s["id"] == body.get("source")), None)
                if not chosen or body.get("kind") not in profiles.KINDS:
                    raise ValueError("Choose a profile source and a preset type.")
                lib = profile_edit.library(chosen["paths"])
                mine = profile_edit.owned(body["kind"])
                if action == "save":
                    path = profile_edit.save(lib, body.get("family"), body["kind"], body.get("name"),
                                             body.get("parent"), body.get("changes"), body.get("model") or "m5")
                    result = {"saved": path.name, "folder": "your Unanchored data folder (profiles/mine)"}
                elif action == "export":
                    kind, form = body["kind"], body.get("format")
                    if form == "prusa":
                        path = profile_edit.export_prusa_bundle(lib)
                    elif form == "orca" and kind == "filament":
                        path = profile_edit.export_orca_filament(body.get("name"))
                    elif form == "orca" and kind == "machine":
                        path = profile_edit.export_orca_printer(body.get("name"))
                    else:
                        raise ValueError("OrcaSlicer exports are for filament and printer presets.")
                    result = {"exported": path.name, "folder": "your Unanchored data folder (exports)"}
                elif action == "list":
                    result = {"names": lib.names()[body["kind"]], "notes": lib.notes[:20], "mine": mine}
                elif action == "resolve":
                    result = profiles.resolve(lib, body["kind"], body.get("name"))
                    result["mine"] = body.get("name") in mine.get(result["family"], [])
                    result["values"] = [{"key": k, "value": profiles.show(v["value"])[:400], "source": v["source"],
                                         "category": profiles.category(k),
                                         "fixed": len(profiles.show(v["value"])) > 400
                                         or (isinstance(v["value"], list) and len(v["value"]) > 1)}
                                        for k, v in result["values"].items()]
                elif action == "diff":
                    result = profiles.diff(profiles.resolve(lib, body["kind"], body.get("a")),
                                           profiles.resolve(lib, body["kind"], body.get("b")))
                    for row in result["rows"]:
                        row["a"], row["b"] = row["a"][:400], row["b"][:400]
                else:
                    raise ValueError("Unknown profiles action.")
        elif self.path == "/printer/uploads":
            action = body.get("action") or "list"
            if action == "key":
                result = {"key": uploads.key(), "host": self.headers.get("Host")}
            elif action == "open":
                return self.send(200, uploads.read(body.get("name")))
            elif action == "delete":
                result = {"files": uploads.delete(body.get("name"), body.get("confirm"))}
            elif action == "list":
                result = {"files": uploads.listing()}
            elif action == "job":
                # Makes one library file the current job, as slicing does, for the Print page's
                # one-step print. Sending and starting still go through /printer/start with PRINT.
                row = next((f for f in uploads.listing() if f["name"] == body.get("name")), None)
                if not row:
                    raise ValueError("That file is no longer in the file library.")
                if row["ok"] is not True:
                    raise ValueError("This file did not pass the G-code check. Open it in the Library.")
                tracker, feed = getattr(self.server, "tracker", None), getattr(self.server, "feed", None)
                if bool(tracker and tracker.current()) or bool(
                        feed and getattr(feed, "thread", None) and feed.current().get("print_state") in ("printing", "paused", "heating")):
                    raise ValueError("A print is already running.")
                token = secrets.token_urlsafe(24)
                self.server.job = (token, uploads.read(row["name"]))
                result = {"token": token, "name": row["name"]}
            else:
                raise ValueError("Unknown uploads action.")
        elif self.path == "/printer/list":
            result = {"printers": db.listing()}
        elif self.path in ("/printer/check", "/printer/save", "/printer/forget"):
            result = db.action(self.path.split("/")[-1], body)
        elif camera and camera.running():
            raise ValueError("Close the camera before opening a transfer session.")
        elif self.path == "/printer/connect":
            self.server.verified = None
            result = link.run_session(db, pid)
            self.server.verified = (pid, link.target(db, pid), time.monotonic())
        elif self.path in ("/printer/transfer", "/printer/start"):
            start = self.path == "/printer/start"
            if start and body.get("confirm") != "PRINT":
                raise ValueError("Explicit print confirmation required.")
            feed = getattr(self.server, "feed", None)
            if feed and feed.target == link.target(db, pid):
                with feed.lock:
                    if feed.current().get("print_state") in ("printing", "paused", "heating"):
                        raise ValueError("M5 reports an active job. Check the printer.")
            verified = self.server.verified
            if (not verified or verified[:2] != (pid, link.target(db, pid))
                    or time.monotonic() - verified[2] > 300):
                raise ValueError("Connect to this M5 again before transferring.")
            if (body.get("replace") is not True or not self.server.job
                    or self.server.job[0] != body.get("token")):
                raise ValueError("Confirm replacement for the latest slice.")
            self.server.verified = None
            _, code = self.server.job
            self.server.job = None
            result = link.run_session(db, pid, code, start=True) if start else link.run_session(db, pid, code)
        else:
            raise ValueError("Unknown printer action.")
        self.send(200, json.dumps(result).encode(), "application/json")

    def do_POST(self):
        if not self.gate():
            return
        if self.path in ("/signin", "/signout") and self.lan():
            return self.signin() if self.path == "/signin" else self.signout()
        if self.path == "/api/files/local":
            return self.upload() if self.slicer_request() else None
        if self.path in SETUP_ACTIONS or self.path in VENDOR_ACTIONS:
            if not self.setup_routes():
                return self.send(404, b"Not found")
            return self.setup_post() if self.path in SETUP_ACTIONS else self.vendor_post()
        if (not self.valid() or not self.same_origin()
                or self.headers.get("X-Liberator") != "slice"):
            return self.send(403, b"Forbidden")
        if self.path == "/library/add":         # a G-code file dropped on the dashboard
            return self.upload()
        match = re.fullmatch(r"/slice/(0\.16|0\.20|0\.24)/(10|15|20|25)/(on|off)", self.path)
        if not match and not self.path.startswith("/printer/"):
            return self.send(400, b"Invalid settings")
        independent = ("/printer/frame", "/printer/close", "/printer/read", "/printer/disconnect",
                       "/printer/pause", "/printer/resume", "/printer/stop",
                       "/printer/auto-pause", "/printer/auto-stop",
                       "/printer/console", "/printer/probe", "/printer/control", "/printer/motion",
                       "/printer/tuning", "/printer/levelling", "/printer/uploads", "/printer/files", "/printer/settings", "/printer/rooted", "/printer/profiles", "/printer/calibration",
                           "/printer/history", "/printer/notify", "/printer/timelapse",
                           "/printer/spools", "/printer/plan", "/printer/homeassistant")
        lock = threading.Lock() if self.path in independent else BUSY
        # The reply goes out before release, so a client's next call can arrive first.
        # Wait briefly for that. A long slice still gets 409. Nothing is sent twice.
        if not lock.acquire(timeout=0.5):
            return self.send(409, b"Another slice is running.")
        try:
            self.connection.settimeout(30)
            size = int(self.headers.get("Content-Length", "0"))
            if not match:
                return self.printer(size)
            if not 1 <= size <= LIMIT:
                return self.send(413, b"Choose an STL up to 32 MiB.")
            code = slice_stl(self.rfile.read(size), match[1], match[2], match[3] == "on")
            token = secrets.token_urlsafe(24)
            self.server.job = (token, code)
            self.send(200, code, token=token)
        except NoCura as exc:
            self.send(503, str(exc).encode())
        except motion.Refused as exc:
            self.send(409, str(exc).encode())
        except link.setup.SetupError as exc:
            self.send(400, str(exc).encode())
        except OSError:
            self.send(503, b"Check local network permissions and the M5 address.")
        except ValueError as exc:
            self.send(400, str(exc).encode())
        except subprocess.SubprocessError:
            self.send(500, b"Slice failed. Check the mesh and UltiMaker Cura installation.")
        finally:
            lock.release()


class Server(ThreadingHTTPServer):
    """ThreadingHTTPServer without the host name lookup in server_bind.

    http.server calls socket.getfqdn on the bind address only to fill
    server_name, which nothing here reads. For 0.0.0.0 that lookup can hang for
    minutes on a Mac whose host name does not resolve, such as a CI runner."""

    # On Windows SO_REUSEADDR lets a second program take a port that is in use.
    allow_reuse_address = os.name != "nt"

    def server_bind(self):
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = self.server_address[:2]

    def shutdown_request(self, request):
        """Closing a socket with unread data (a refused upload) resets the connection,
        which can throw away the answer that was just sent. Read what is left for a
        moment first."""
        try:
            request.shutdown(socket.SHUT_WR)
            deadline = time.monotonic() + 2
            while (left := deadline - time.monotonic()) > 0:
                request.settimeout(left)
                if not request.recv(65536):
                    break
        except OSError:
            pass
        super().shutdown_request(request)


def build(bind="127.0.0.1", port=4472):
    """The app server with its state. Starts no broker and loads no protocol: run() does that."""
    server = Server((bind, port), Handler)
    server.hosts = {f"127.0.0.1:{server.server_port}"}
    server.setup_routes = True
    server.allow_vendor_login = True
    server.registry = link.registry()
    server.job = server.verified = None
    server.camera = live.Camera()
    server.feed = live.Feed()
    server.notifier = notify.Notifier()
    server.timelapse = timelapse.Timelapse(layer=lambda: server.feed.current().get("layer"))
    server.camera.sink = server.timelapse.frame

    server.ledger, server.plan = spools.Ledger(), plan.Plan()

    def told(event, info):
        if event in ("finished", "stopped", "ended_early"):
            server.timelapse.stop("Stopped when the print ended.")
            server.ledger.print_ended(event, info)
        if event in ("started", "finished", "stopped", "ended_early"):
            server.plan.print_event(event)
        return server.notifier.send(event, info)
    server.tracker = server.feed.watcher = history.Tracker(emit=told)

    def seen():
        feed = server.feed
        live_now = feed.thread and feed.thread.is_alive() and feed.until > time.monotonic()
        return (feed.current() if live_now else None), server.tracker.current()
    server.bridge = homeassistant.Bridge(seen)
    server.bridge.start()               # only publishes if the user turned it on earlier
    return server


def enable_lan(server, token, names):
    """Turn on LAN mode: sessions, the sign-in limiter, the token and the extra Host names.

    Names compare without case. A pasted URL is cut to its host and port.
    IPv6 literals must be in brackets. Camera keys can only be imported here:
    the vendor sign-in stays off.
    """
    server.lan = access.Sessions()
    server.limiter = access.Limiter()
    server.token = token
    server.allow_vendor_login = False
    for name in filter(None, map(host_name, names)):
        server.hosts.update({name, f"{name}:{server.server_port}"})


def host_name(entry):
    """One UNANCHORED_HOSTS entry as the browser sends it: no scheme, no path, lower case."""
    name = entry.strip()
    for scheme in ("http://", "https://"):
        if name.lower().startswith(scheme):
            name = name[len(scheme):]
    return name.split("/", 1)[0].strip().lower()


def run(server, open_browser=False, ready=None):
    """Load the protocol, start a saved local broker, then serve until stopped."""
    with ExitStack() as stack:
        try:
            address = server.server_address[0]
            if address != "127.0.0.1" and getattr(server, "lan", None) is None:
                raise RuntimeError(f"Refusing to serve on {address} without LAN mode.")
            try:
                server.modules = stack.enter_context(link.local.protocol())
            except ImportError as exc:          # only the module name: the message can hold a full path
                server.modules = None
                print(f"Printer protocol unavailable: missing module {exc.name or 'unknown'}.", file=sys.stderr)
            except link.local.LocalError as exc:  # messages name relative files only
                server.modules = None
                print(f"Printer protocol unavailable: {exc}", file=sys.stderr)
            server.broker = broker.Manager()
            if live.BROKER.is_file() and broker.HOME.is_dir() and not (broker.HOME / "disabled").exists():
                try:
                    options = json.loads(live.BROKER.read_text())
                    for row in server.registry.listing():
                        if options.get("managed") and row["ip"] == options["printer"]:
                            server.broker.action("start", link.target(server.registry, row["id"]), server.modules)
                            break
                except (ValueError, OSError, KeyError, subprocess.SubprocessError):
                    print("Local broker unavailable. Check Broker setup.", file=sys.stderr)
            if ready:
                ready(server.server_port)
            if open_browser:
                webbrowser.open(f"http://127.0.0.1:{server.server_port}/")
            server.serve_forever()
        finally:
            if getattr(server, "broker", None):
                server.broker.close()
            if getattr(server, "bridge", None):
                server.bridge.stop()
            server.server_close()


if __name__ == "__main__":
    run(build(), open_browser=True,
        ready=lambda p: print("Unanchored at", f"http://127.0.0.1:{p}/", flush=True))
