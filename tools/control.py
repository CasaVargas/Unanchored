"""Temperature and fan control. Sends only M104, M140 and M106.

Every line goes through tools/safety.py and tools/transport.py. Heating needs
a confirmation bound to the exact lines. Cooling and the fan do not. Nothing
is sent twice. Presets are plain JSON on this computer.

On a real M5 a G-code reply is too short to prove a setting took effect, so
the dashboard reads the target back from the printer's MQTT notices instead.

Tested against experiments/printer_sim.py. The same code heated one real M5
from a script. See docs/control.md for what was and was not seen.
"""
from pathlib import Path
import json
import re

from tools import safety, transport
from tools import paths

ROOT = Path(__file__).resolve().parents[1]
PRESETS = paths.data_dir() / "heat-presets.json"
DEFAULTS = {"PLA": {"nozzle": 200, "bed": 60}, "PETG": {"nozzle": 240, "bed": 80}}
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 +._-]{0,23}")
COOLDOWN = ("M104 S0", "M140 S0", "M106 S0")


def whole(value, low, high, what):
    if type(value) is not int or not low <= value <= high:
        raise ValueError(f"{what} must be a whole number from {low} to {high}.")
    return value


def presets(path=None):
    path = Path(path or PRESETS)
    try:
        saved = json.loads(path.read_text())
        return {name: {"nozzle": int(v["nozzle"]), "bed": int(v["bed"])}
                for name, v in saved.items() if NAME.fullmatch(name)}
    except FileNotFoundError:
        return {name: dict(v) for name, v in DEFAULTS.items()}
    except (ValueError, TypeError, KeyError, AttributeError):
        raise ValueError("data/heat-presets.json is damaged. Fix or remove it.") from None


def save_preset(name, nozzle, bed, model="m5", path=None):
    limits = safety.MODELS[model]
    if not isinstance(name, str) or not NAME.fullmatch(name):
        raise ValueError("Preset names use letters, digits, spaces and + . _ - up to 24 characters.")
    entry = {"nozzle": whole(nozzle, 0, limits["hotend"], "Nozzle"), "bed": whole(bed, 0, limits["bed"], "Bed")}
    if not entry["nozzle"] and not entry["bed"]:
        raise ValueError("A preset needs a nozzle or bed temperature.")
    saved = presets(path)
    if name not in saved and len(saved) >= 24:
        raise ValueError("At most 24 presets.")
    saved[name] = entry
    return _write(saved, path)


def delete_preset(name, path=None):
    saved = presets(path)
    if saved.pop(name, None) is None:
        raise ValueError("No such preset.")
    return _write(saved, path)


def _write(saved, path):
    path = Path(path or PRESETS)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(saved, indent=2, sort_keys=True) + "\n")
    return saved


def plan(action, body, model="m5", path=None):
    """Turn one dashboard action into G-code lines and a sentence for the user."""
    limits = safety.MODELS[model]
    if action == "nozzle":
        target = whole(body.get("target"), 0, limits["hotend"], f"{limits['name']} nozzle target")
        return [f"M104 S{target}"], f"Heat the nozzle to {target} °C" if target else "Turn the nozzle heater off"
    if action == "bed":
        target = whole(body.get("target"), 0, limits["bed"], f"{limits['name']} bed target")
        return [f"M140 S{target}"], f"Heat the bed to {target} °C" if target else "Turn the bed heater off"
    if action == "fan":
        percent = whole(body.get("percent"), 0, 100, "Fan")
        return [f"M106 S{round(percent * 255 / 100)}"], f"Set the part fan to {percent} %"
    if action == "cooldown":
        return list(COOLDOWN), "Turn both heaters and the fan off"
    if action == "preset":
        entry = presets(path).get(body.get("name"))
        if not entry:
            raise ValueError("No such preset.")
        nozzle = whole(entry["nozzle"], 0, limits["hotend"], f"{limits['name']} nozzle target")
        bed = whole(entry["bed"], 0, limits["bed"], f"{limits['name']} bed target")
        return [f"M140 S{bed}", f"M104 S{nozzle}"], f"Heat the bed to {bed} °C and the nozzle to {nozzle} °C"
    raise ValueError("Unknown control action.")


class Control:
    def __init__(self, link, path=None):
        self.link, self.path = link, path

    def run(self, action, body, printing=None, confirm=None):
        """Check every line first. Send only when all pass and heating is confirmed."""
        lines, summary = plan(action, body, self.link.model, self.path)
        self.link.believe(printing=printing)
        verdicts = [self.link.check(line) for line in lines]
        for verdict in verdicts:
            if verdict.action not in (safety.ALLOW, safety.CONFIRM):
                raise ValueError(f"Not sent. {verdict.reason or verdict.action}.")
        token = "; ".join(lines)
        if any(v.action == safety.CONFIRM for v in verdicts) and confirm != token:
            return {"summary": summary, "confirm": token, "sent": []}
        sent, stopped = [], ""
        for line in lines:
            try:
                reply = self.link.gcode(line, confirmed=True)
                sent.append({"line": line, "acknowledged": transport.acknowledged(reply.text)})
            except transport.Unknown:
                sent.append({"line": line, "acknowledged": False})
                stopped = "No reply. The printer may still have acted. Nothing was sent again."
                break
            except (transport.Busy, transport.Blocked) as exc:
                stopped = f"Stopped before {line}. {exc}"
                break
        result = {"summary": summary, "sent": sent, "lines": len(lines)}
        if stopped:
            result["stopped"] = stopped
        return result
