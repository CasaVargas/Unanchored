"""Firmware settings: change one value at a time from a short list, and save.

Sends only M851 Z, M900 K, M203 X/Y, M201 X/Y and M500. Each change is one
line, checked by the safety table, confirmed by the user with the exact line,
and sent once. M502 (factory defaults) is never sent from here.

There is no reading. A real M5 cuts M503 and M851 replies before the values,
so the current settings cannot be shown. No value sent here comes from a
printer reply: every value is one the user typed.

Every confirmed write and the reply to it are appended to
data/settings-log.jsonl on this computer. The log holds no printer identity.

A change lives in the printer's memory until it restarts. Save (M500) stores
every setting now in memory, including the bed mesh.

Tested against experiments/printer_sim.py only.
"""
from datetime import datetime, timezone
from pathlib import Path
import json
import threading

from tools import console, motion, safety, transport
from tools import paths

LOG = paths.data_dir() / "settings-log.jsonl"
SAVE_WARNING = ("Save to the printer. This stores every setting now in the printer's memory, "
                "including the bed mesh and probe calibration, not only the values changed here")
# name: (label, unit, line format, low, high, decimals, warning)
SETTINGS = {
    "probe_z": ("Probe Z offset", "mm", "M851 Z{}", -2.0, 2.0, 2,
                "This replaces the current offset, which cannot be read. A wrong value can press the nozzle "
                "into the bed on the next print. Babysteps made earlier are overwritten"),
    "advance_k": ("Linear advance K", "", "M900 K{}", 0.0, 2.0, 3,
                  "The fast print mode uses a different advance path, so K may not carry over to it"),
    "max_speed_x": ("Max speed X", "mm/s", "M203 X{}", *safety.LIMIT_SPEED, 0, "A limit, not a speed. Slicer speeds above it are capped"),
    "max_speed_y": ("Max speed Y", "mm/s", "M203 Y{}", *safety.LIMIT_SPEED, 0, "A limit, not a speed. Slicer speeds above it are capped"),
    "max_accel_x": ("Max acceleration X", "mm/s²", "M201 X{}", *safety.LIMIT_ACCEL, 0, "A limit. Slicer accelerations above it are capped"),
    "max_accel_y": ("Max acceleration Y", "mm/s²", "M201 Y{}", *safety.LIMIT_ACCEL, 0, "A limit. Slicer accelerations above it are capped"),
}


def line_for(name, value):
    """The one G-code line for a setting and value. Raises ValueError outside the list or range."""
    if name not in SETTINGS:
        raise ValueError("Not a setting Unanchored changes.")
    label, unit, form, low, high, decimals, _ = SETTINGS[name]
    if type(value) not in (int, float) or value != value or not low <= value <= high:
        raise ValueError(f"{label} must be a number from {low:g} to {high:g}{' ' + unit if unit else ''}.")
    value = round(float(value), decimals)
    return form.format(f"{value:.{decimals}f}".rstrip("0").rstrip(".") if decimals else f"{value:.0f}"), value


def record(entry, path=None):
    path = Path(path or LOG)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a") as stream:
        stream.write(json.dumps(entry) + "\n")


class Settings:
    def __init__(self, link, secrets=(), log=None):
        self.link, self.secrets, self.log = link, secrets, log
        self.sent = {}              # name -> last value sent and answered this session
        self.unsaved = False
        self.lock = threading.Lock()

    def status(self, **extra):
        return {"settings": [{"name": name, "label": label, "unit": unit, "low": low, "high": high,
                              "step": 10 ** -decimals, "sent": self.sent.get(name)}
                             for name, (label, unit, _, low, high, decimals, _) in SETTINGS.items()],
                "unsaved": self.unsaved, **extra}

    def write(self, line):
        """Send once and keep a record. Returns True when the printer answered."""
        try:
            reply = self.link.gcode(line, confirmed=True)
            answered, text = True, console.scrub(reply.text, self.secrets)[:200]
        except transport.Unknown:
            answered, text = False, ""
        except transport.Blocked as exc:
            raise motion.Refused(f"Not sent. {exc}.") from None
        except transport.Busy as exc:
            raise motion.Refused(str(exc)) from None
        record({"at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "model": self.link.model,
                "line": line, "answered": answered, "reply": text}, self.log)
        return answered

    def run(self, action, body, printing=None, confirm=None, levelling=False):
        if action == "status":
            return self.status()
        if action not in ("set", "save"):
            raise ValueError("Unknown settings action.")
        if not self.lock.acquire(blocking=False):
            raise motion.Refused("Another settings command is still running.")
        try:
            if action == "set":
                line, value = line_for(body.get("name"), body.get("value"))
                label, unit, *_, warning = SETTINGS[body["name"]]
                summary = f"Set {label} to {value:g}{' ' + unit if unit else ''} with {line}. {warning}"
            else:
                line, summary = "M500", SAVE_WARNING
            if levelling:
                raise motion.Refused("Levelling is running. Nothing was sent.")
            if printing is not False:
                raise motion.Refused("Not sent. Settings are changed only when the printer reports that it is idle.")
            self.link.believe(printing=False)
            verdict = self.link.check(line)
            if verdict.action != safety.CONFIRM:
                raise motion.Refused(f"Not sent. {verdict.reason or verdict.action}.")
            if confirm != line:
                return self.status(confirm=line, summary=summary)
            if not self.write(line):
                return self.status(sent=[line], note="No reply. The change may or may not have happened. "
                                                     "Nothing was sent again. Check the printer.")
            if action == "save":
                self.unsaved = False
                return self.status(sent=[line], note="Save sent. The printer answered.")
            self.sent[body["name"]] = value
            self.unsaved = True
            return self.status(sent=[line], note=f"Sent {line}. The printer answered but does not report the value back. "
                                                 "It lasts until the printer restarts unless you save.")
        finally:
            self.lock.release()
