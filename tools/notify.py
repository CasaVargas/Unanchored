"""Notifications for print events. Off by default.

Targets: a macOS notification on this computer, an ntfy topic, a Gotify
server, or a webhook. Nothing is sent anywhere until the user sets a target
on the dashboard. A target outside the home network is allowed, because the
user typed it, and is marked as outside.

Each event is sent once to each target. A failed send is not retried.
Settings live in data/notify.json, readable only by this user. The Gotify
token is never sent back to the page. Addresses and tokens are never logged.

A message carries the event, the file name when known, and the progress. It
never carries a device ID, an address or a key.

Tested against a loopback server only. No real ntfy or Gotify server has
received one.
"""
from datetime import datetime, timezone
from ipaddress import ip_address
from pathlib import Path
from urllib import request
from urllib.parse import urlsplit
import json
import os
import subprocess
import sys
import threading

from tools import paths

ROOT = Path(__file__).resolve().parents[1]
STORE = paths.data_dir() / "notify.json"
EVENTS = ("started", "paused", "resumed", "progress", "finished", "stopped", "ended_early", "bed_cooled")
TARGETS = ("macos", "ntfy", "gotify", "webhook")
TITLES = {"started": "Print started", "paused": "Print paused", "resumed": "Print resumed",
          "progress": "Print at {progress_pct:g}%", "finished": "Print finished", "stopped": "Print stopped",
          "ended_early": "Print ended early", "bed_cooled": "Bed has cooled", "test": "Unanchored test"}
NOTES = {"ended_early": "The printer does not say whether it failed or was cancelled.",
         "stopped": "It ended after a stop sent from Unanchored.",
         "bed_cooled": "The bed is below 35 °C.", "test": "Notifications are set up."}
HOME_NAMES = (".local", ".lan", ".home.arpa", ".internal", ".localdomain")


class NoRedirect(request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def address(value, label):
    """A plain http or https address with no login part."""
    if not isinstance(value, str) or not 8 <= len(value) <= 300 or not value.isprintable() or " " in value:
        raise ValueError(f"{label}: give an address that starts with http:// or https://.")
    parts = urlsplit(value)
    try:
        parts.port
    except ValueError:
        raise ValueError(f"{label}: the port is not a number.") from None
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.password \
            or parts.fragment:
        raise ValueError(f"{label}: give an address that starts with http:// or https://, without a login.")
    return value.rstrip("/") if not parts.query else value


def inside(value):
    """True when the address is this computer or a private network name or number."""
    host = urlsplit(value).hostname or ""
    try:
        ip = ip_address(host)
        return ip.is_private or ip.is_loopback or ip.is_link_local
    except ValueError:
        return host == "localhost" or "." not in host or host.endswith(HOME_NAMES)


def message(event, info):
    info = info if isinstance(info, dict) else {}
    pct = info.get("progress_pct")
    title = TITLES[event].format(progress_pct=pct if type(pct) in (int, float) else 0)
    parts = [str(info["name"])[:120]] if info.get("name") else []
    if event in ("paused", "stopped", "ended_early") and type(pct) in (int, float):
        parts.append(f"at {pct:g}%")
    seconds = info.get("duration_s")
    if type(seconds) in (int, float) and seconds >= 60:
        parts.append(f"after {int(seconds // 3600)} h {int(seconds % 3600 // 60)} min")
    body = " ".join(parts)
    if event in NOTES:
        body = (body + ". " if body else "") + NOTES[event]
    return title, body or title


class Notifier:
    def __init__(self, store=None, timeout=5):
        self.store, self.timeout = store, timeout
        self.lock = threading.Lock()
        self.last = {}                  # target -> {"ok", "at", "event"}. Never an address

    def file(self):
        return Path(self.store or STORE)

    def load(self):
        try:
            saved = json.loads(self.file().read_text(encoding="utf-8"))
            return self.clean(saved, "")
        except (OSError, ValueError, AttributeError, TypeError):
            return self.clean({}, "")

    @staticmethod
    def clean(body, old_token):
        if not isinstance(body, dict):
            raise ValueError("Send the notification settings as one object.")
        events = body.get("events", list(EVENTS))
        if not isinstance(events, list) or any(e not in EVENTS for e in events):
            raise ValueError("Unknown event.")
        config = {"events": [e for e in EVENTS if e in events], "macos": body.get("macos") is True,
                  "ntfy": None, "gotify": None, "webhook": None}
        ntfy, gotify, hook = (body.get(k) if isinstance(body.get(k), dict) else {} for k in ("ntfy", "gotify", "webhook"))
        if ntfy.get("url"):
            topic = ntfy.get("topic")
            if not isinstance(topic, str) or not 1 <= len(topic) <= 64 \
                    or not all(c.isalnum() or c in "-_" for c in topic) or not topic.isascii():
                raise ValueError("ntfy: the topic is 1 to 64 letters, digits, - or _.")
            config["ntfy"] = {"url": address(ntfy["url"], "ntfy"), "topic": topic}
        if gotify.get("url"):
            token = gotify.get("token") or old_token
            if not isinstance(token, str) or not 4 <= len(token) <= 128 or not token.isascii() \
                    or not token.isprintable() or " " in token:
                raise ValueError("Gotify: paste the application token.")
            config["gotify"] = {"url": address(gotify["url"], "Gotify"), "token": token}
        if hook.get("url"):
            config["webhook"] = {"url": address(hook["url"], "Webhook")}
        return config

    def save(self, body):
        with self.lock:
            config = self.clean(body, (self.load().get("gotify") or {}).get("token", ""))
            path = self.file()
            path.parent.mkdir(parents=True, exist_ok=True)
            draft = path.with_name(path.name + ".part")
            handle = os.open(draft, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(handle, "w", encoding="utf-8") as out:
                json.dump(config, out, indent=1)
            os.replace(draft, path)
        return self.public()

    def public(self):
        """What the page may see. The Gotify token is left out."""
        config = self.load()
        shown = {"events": config["events"], "macos": config["macos"], "mac": sys.platform == "darwin",
                 "ntfy": config["ntfy"], "webhook": config["webhook"],
                 "gotify": config["gotify"] and {"url": config["gotify"]["url"], "token_set": True}}
        shown["outside"] = [k for k in ("ntfy", "gotify", "webhook") if config[k] and not inside(config[k]["url"])]
        shown["on"] = [k for k in TARGETS if config[k]]
        shown["last"] = dict(self.last)
        return shown

    def post(self, url, data, headers):
        opener = request.build_opener(request.ProxyHandler({}), NoRedirect)
        with opener.open(request.Request(url, data=data, headers=headers, method="POST"), timeout=self.timeout) as res:
            if not 200 <= res.status < 300:
                raise OSError

    def deliver(self, target, config, event, info):
        title, body = message(event, info)
        if target == "macos":
            if sys.platform != "darwin":
                raise OSError
            subprocess.run(["/usr/bin/osascript", "-e", "on run argv", "-e",
                            "display notification (item 1 of argv) with title (item 2 of argv)", "-e", "end run",
                            body, "Unanchored: " + title], check=True, timeout=self.timeout, capture_output=True)
        elif target == "ntfy":
            self.post(f"{config['ntfy']['url']}/{config['ntfy']['topic']}", body.encode(),
                      {"Title": title.encode("ascii", "replace").decode(), "Content-Type": "text/plain; charset=utf-8"})
        elif target == "gotify":
            self.post(config["gotify"]["url"] + "/message", json.dumps({"title": title, "message": body, "priority": 5}).encode(),
                      {"X-Gotify-Key": config["gotify"]["token"], "Content-Type": "application/json"})
        elif target == "webhook":
            sent = {"event": event, "title": title, "message": body, "name": (info or {}).get("name"),
                    "progress_pct": (info or {}).get("progress_pct"),
                    "time": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
            self.post(config["webhook"]["url"], json.dumps(sent).encode(), {"Content-Type": "application/json"})

    def send(self, event, info=None, wait=False):
        """Send one event to every target that is on. Once each. Returns the targets tried."""
        if event not in TITLES:
            return []
        config = self.load()
        if event != "test" and event not in config["events"]:
            return []
        chosen = [k for k in TARGETS if config[k]]

        def work():
            for target in chosen:
                try:
                    self.deliver(target, config, event, info)
                    ok = True
                except Exception:
                    ok = False              # the error text can hold an address or token. Drop it
                self.last[target] = {"ok": ok, "event": event,
                                     "at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")}
        if wait:
            work()
        elif chosen:
            threading.Thread(target=work, daemon=True).start()
        return chosen
