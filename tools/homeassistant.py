"""Show the printer in Home Assistant as read-only sensors. Off by default.

When the user turns it on, Unanchored connects to the user's own MQTT broker
(the one Home Assistant uses, not the printer's) and publishes:
- MQTT discovery for eight sensors: state, progress, nozzle and bed
  temperature and target, layer, and time left.
- One state message, and an availability message.

It only publishes. It never subscribes, so nothing in Home Assistant can
reach the printer through it. There are no start, pause or stop entities:
an MQTT button cannot enforce Unanchored's confirmation.

No serial number, device ID, address or key is in any topic or payload. The
device is always called "liberator_m5".

The broker must be on this computer or the home network. The password is
kept in data/homeassistant.json, readable only by this user, and is never
sent back to the page. Without TLS it crosses the home network in clear.

The MQTT client is a small publish-only one written here, so tests need no
package. Tested against a stand-in broker only. No Home Assistant has read
these messages.
"""
from pathlib import Path
import json
import os
import socket
import ssl
import threading
import time

from tools import notify
from tools import paths

ROOT = Path(__file__).resolve().parents[1]
STORE = paths.data_dir() / "homeassistant.json"
DEVICE = "liberator_m5"
BASE = "liberator/m5"
STATE, AVAILABILITY = BASE + "/state", BASE + "/availability"
SENSORS = (            # key, name, unit, device_class, state_class, icon
    ("print_state", "Print state", None, None, None, "mdi:printer-3d"),
    ("progress", "Progress", "%", None, "measurement", "mdi:progress-clock"),
    ("nozzle", "Nozzle temperature", "°C", "temperature", "measurement", None),
    ("nozzle_target", "Nozzle target", "°C", "temperature", "measurement", None),
    ("bed", "Bed temperature", "°C", "temperature", "measurement", None),
    ("bed_target", "Bed target", "°C", "temperature", "measurement", None),
    ("layer", "Layer", None, None, "measurement", "mdi:layers"),
    ("time_left", "Time left", "s", "duration", None, None),
)


def config_topic(key):
    return f"homeassistant/sensor/{DEVICE}/{key}/config"


def discovery():
    """(topic, payload) for each sensor. Retained by the caller."""
    device = {"identifiers": [DEVICE], "name": "AnkerMake M5", "manufacturer": "AnkerMake",
              "model": "M5", "sw_version": "Unanchored"}
    found = []
    for key, name, unit, kind, state_class, icon in SENSORS:
        entry = {"name": name, "unique_id": f"{DEVICE}_{key}", "object_id": f"{DEVICE}_{key}",
                 "state_topic": STATE, "value_template": "{{ value_json.%s }}" % key,
                 "availability_topic": AVAILABILITY, "device": device}
        for field, value in (("unit_of_measurement", unit), ("device_class", kind),
                             ("state_class", state_class), ("icon", icon)):
            if value:
                entry[field] = value
        found.append((config_topic(key), json.dumps(entry)))
    return found


def state(values, job=None, now=None):
    """The one state message, from the monitor's values and the history's current print."""
    values = values if isinstance(values, dict) else {}

    def num(key, digits=1):
        value = values.get(key)
        return round(value, digits) if type(value) in (int, float) else None
    progress, left = num("reported_progress_pct"), None
    word = values.get("print_state")
    if isinstance(job, dict) and progress is not None and 0 < progress < 100:
        estimate, elapsed = job.get("seconds"), job.get("elapsed_s")
        if type(estimate) in (int, float) and estimate > 0:
            left = round(estimate * (100 - progress) / 100)             # the slicer's time, scaled
        elif job.get("start_seen") and type(elapsed) in (int, float) and progress >= 5:
            left = round(elapsed * (100 - progress) / progress)         # from the pace so far
    return {"print_state": word if word in ("printing", "paused", "heating", "ended") else "unknown", "progress": progress,
            "nozzle": num("nozzle_c"), "nozzle_target": num("nozzle_target_c"), "bed": num("bed_c"),
            "bed_target": num("bed_target_c"), "layer": values.get("layer") if type(values.get("layer")) is int else None,
            "time_left": left}


def text(value):
    data = value.encode() if isinstance(value, str) else value
    return len(data).to_bytes(2, "big") + data


def packet(kind, body):
    size, length = len(body), bytearray()
    while True:
        digit, size = size % 128, size // 128
        length.append(digit | (128 if size else 0))
        if not size:
            return bytes([kind]) + bytes(length) + body


class Publisher:
    """A publish-only MQTT 3.1.1 client. It has no subscribe call at all."""
    def __init__(self, host, port, user=None, password=None, tls=False, timeout=8):
        raw = socket.create_connection((host, port), timeout=timeout)
        try:
            self.sock = ssl.create_default_context().wrap_socket(raw, server_hostname=host) if tls else raw
            flags = 0x02 | 0x04 | 0x20 | (0x80 if user else 0) | (0x40 if user and password else 0)
            body = text("MQTT") + bytes([4, flags]) + (60).to_bytes(2, "big") + text("liberator-ha") \
                + text(AVAILABILITY) + text("offline")
            if user:
                body += text(user) + (text(password) if password else b"")
            self.sock.sendall(packet(0x10, body))
            answer = self.sock.recv(4)
            if len(answer) != 4 or answer[0] != 0x20 or answer[3] != 0:
                raise ConnectionError("The broker refused the connection. Check the user name and password.")
        except BaseException:
            raw.close()
            raise

    def publish(self, topic, payload, retain=False):
        self.sock.sendall(packet(0x30 | (1 if retain else 0), text(topic) + payload.encode()))

    def ping(self):
        self.sock.sendall(packet(0xC0, b""))

    def close(self, clean=True):
        try:
            if clean:
                self.sock.sendall(packet(0xE0, b""))
        except OSError:
            pass
        self.sock.close()


class Bridge:
    def __init__(self, source, store=None, clock=time.monotonic, pause=5.0):
        self.source = source            # () -> (monitor values or None when the monitor is off, current job or None)
        self.store, self.clock, self.pause = store, clock, pause
        self.lock = threading.Lock()
        self.thread, self.halt = None, threading.Event()
        self.status = "Off"

    def file(self):
        return Path(self.store or STORE)

    def load(self):
        try:
            return self.clean(json.loads(self.file().read_text(encoding="utf-8")), "")
        except (OSError, ValueError, AttributeError, TypeError):
            return {"enabled": False, "host": "", "port": 1883, "tls": False, "user": "", "password": ""}

    @staticmethod
    def clean(body, old_password):
        if not isinstance(body, dict):
            raise ValueError("Send the settings as one object.")
        host, port, user = body.get("host", ""), body.get("port", 1883), body.get("user", "")
        password = body.get("password") or old_password
        if not isinstance(host, str) or len(host) > 120 or not host.isprintable() or any(c in host for c in " /@:?#"):
            raise ValueError("Give the broker's name or address only, without mqtt:// or a port.")
        if host and not notify.inside("http://" + host):
            raise ValueError("The broker must be on this computer or your home network.")
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError("The port is a number from 1 to 65535.")
        for value, label in ((user, "User name"), (password, "Password")):
            if not isinstance(value, str) or len(value) > 128 or not value.isprintable():
                raise ValueError(f"{label}: use up to 128 plain characters.")
        if body.get("enabled") is True and not host:
            raise ValueError("Give the broker address first.")
        return {"enabled": body.get("enabled") is True, "host": host, "port": port, "tls": body.get("tls") is True,
                "user": user, "password": password if user else ""}

    def save(self, body):
        with self.lock:
            config = self.clean(body, self.load()["password"])
            path = self.file()
            path.parent.mkdir(parents=True, exist_ok=True)
            draft = path.with_name(path.name + ".part")
            handle = os.open(draft, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(handle, "w", encoding="utf-8") as out:
                json.dump(config, out, indent=1)
            os.replace(draft, path)
        self.stop()
        if config["enabled"]:
            self.start()
        return self.public()

    def public(self):
        config = self.load()
        return {"enabled": config["enabled"], "host": config["host"], "port": config["port"], "tls": config["tls"],
                "user": config["user"], "password_set": bool(config["password"]), "status": self.status,
                "running": bool(self.thread and self.thread.is_alive())}

    def start(self):
        """Begin publishing if the saved settings say so. Safe to call at server start."""
        config = self.load()
        with self.lock:
            if not config["enabled"] or (self.thread and self.thread.is_alive()):
                return
            self.halt = threading.Event()
            self.status = "Connecting…"
            self.thread = threading.Thread(target=self.run, args=(config, self.halt), daemon=True)
            self.thread.start()

    def stop(self):
        with self.lock:
            thread, self.thread = self.thread, None
            self.halt.set()
        if thread:
            thread.join(10)
        self.status = "Off"

    def connect(self, config):
        return Publisher(config["host"], config["port"], config["user"] or None, config["password"] or None, config["tls"])

    def run(self, config, halt):
        while not halt.is_set():
            client = None
            try:
                client = self.connect(config)
                for topic, payload in discovery():
                    client.publish(topic, payload, retain=True)
                sent, sent_at, online, pinged = None, 0.0, None, self.clock()
                self.status = "Publishing"
                while not halt.is_set():
                    values, job = self.source()
                    if (values is not None) != online:
                        online = values is not None
                        client.publish(AVAILABILITY, "online" if online else "offline", retain=True)
                        pinged = self.clock()
                    message = json.dumps(state(values, job))
                    if online and (message != sent or self.clock() - sent_at >= 60):
                        client.publish(STATE, message)
                        sent, sent_at, pinged = message, self.clock(), self.clock()
                    elif self.clock() - pinged >= 30:
                        client.ping()
                        pinged = self.clock()
                    halt.wait(self.pause)
                client.publish(AVAILABILITY, "offline", retain=True)
                client.close()
                return
            except ssl.SSLError:
                self.status = "The broker's certificate was not accepted. Trying again in 30 seconds."
            except ConnectionError as exc:
                self.status = (str(exc) if "refused the connection" in str(exc) else "The connection dropped.") \
                    + " Trying again in 30 seconds."
            except OSError:
                self.status = "The broker could not be reached. Trying again in 30 seconds."
            if client:
                client.close(clean=False)
            halt.wait(30 if self.pause >= 1 else self.pause)

    def remove(self):
        """Turn off and ask Home Assistant to forget the sensors, by clearing the retained discovery."""
        config = self.load()
        self.stop()
        if not config["host"]:
            raise ValueError("No broker is set.")
        try:
            client = self.connect(config)
            for key, *_ in SENSORS:
                client.publish(config_topic(key), "", retain=True)
            client.publish(AVAILABILITY, "", retain=True)
            client.close()
        except (OSError, ssl.SSLError):
            raise ValueError("The broker could not be reached, so the sensors were not removed.") from None
        self.save(dict(config, enabled=False, password=""))
        return self.public()
