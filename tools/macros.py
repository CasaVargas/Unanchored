"""Saved G-code macros. Host-side records in data/macros.json.

A macro is a short list of G-code lines with an optional message and
numeric inputs. Every line passes tools/safety.py when the macro runs, with
the console unlock ignored: a macro can never send a locked command. All
lines are checked before the first is sent. Each line is sent once. A lost
reply stops the macro.

Tested against experiments/printer_sim.py only.
"""
from pathlib import Path
import json
import re

from tools import safety, transport
from tools import paths

ROOT = Path(__file__).resolve().parents[1]
STORE = paths.data_dir() / "macros.json"
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 +._-]{0,31}")
INPUT = re.compile(r"[a-z][a-z0-9_]{0,15}")
SLOT = re.compile(r"\{([^{}]*)\}")
MAX_LINES, MAX_MACROS, MAX_INPUTS = 20, 40, 4
DEFAULTS = {
    "Report position and temperatures": {"lines": ["M114", "M105"], "confirm": False, "message": "", "inputs": []},
    "Preheat nozzle": {"lines": ["M104 S{temp}"], "confirm": True, "message": "Heats the nozzle and leaves it on.",
                       "inputs": [{"name": "temp", "label": "Nozzle °C", "min": 150, "max": 230, "default": 200}]},
}


def number(value, what):
    if type(value) not in (int, float) or value != value or abs(value) > 100000:
        raise ValueError(f"{what} must be a number.")
    return round(value, 3)


def clean(record, model="m5"):
    """Validate one macro record. Returns a normalised copy or raises ValueError."""
    if not isinstance(record, dict):
        raise ValueError("A macro is a record with lines.")
    lines, inputs = record.get("lines"), record.get("inputs") or []
    if not isinstance(lines, list) or not 1 <= len(lines) <= MAX_LINES or not all(isinstance(l, str) for l in lines):
        raise ValueError(f"A macro has 1 to {MAX_LINES} lines.")
    if not isinstance(inputs, list) or len(inputs) > MAX_INPUTS:
        raise ValueError(f"A macro has at most {MAX_INPUTS} inputs.")
    fields = []
    for field in inputs:
        if not isinstance(field, dict) or not INPUT.fullmatch(str(field.get("name", ""))):
            raise ValueError("Input names use lower-case letters, digits and _.")
        low, high = number(field.get("min"), "Input minimum"), number(field.get("max"), "Input maximum")
        default = number(field.get("default", low), "Input default")
        if not low <= default <= high:
            raise ValueError(f"Input {field['name']}: the default must lie between minimum and maximum.")
        fields.append({"name": field["name"], "label": str(field.get("label") or field["name"])[:32],
                       "min": low, "max": high, "default": default})
    if len({f["name"] for f in fields}) != len(fields):
        raise ValueError("Input names must differ.")
    message = record.get("message") or ""
    if not isinstance(message, str) or len(message) > 200:
        raise ValueError("The message is at most 200 characters.")
    entry = {"lines": [l.strip() for l in lines], "confirm": bool(record.get("confirm")),
             "message": message, "inputs": fields}
    idle = safety.State(printing=False)
    for index, line in enumerate(fill(entry, {}), 1):
        verdict = safety.classify(line, model, idle, False)
        if not verdict.line:
            raise ValueError(f"Line {index}: {verdict.reason or 'not a G-code line'}.")
        if verdict.action in (safety.NEVER, safety.UNLOCK):
            raise ValueError(f"Line {index} ({verdict.line}) cannot be in a macro. It {verdict.reason}.")
        if verdict.code == "G28" and index != len(entry["lines"]):
            raise ValueError("A home (G28) must be the last line. Unanchored cannot tell when homing ends.")
    return entry


def fill(entry, values):
    """Put input values into the lines. Values outside an input's range are refused."""
    chosen = {}
    for field in entry["inputs"]:
        value = values.get(field["name"], field["default"]) if isinstance(values, dict) else field["default"]
        value = number(value, field["label"])
        if not field["min"] <= value <= field["max"]:
            raise ValueError(f"{field['label']} must be from {field['min']:g} to {field['max']:g}.")
        chosen[field["name"]] = f"{value:g}"

    def slot(match):
        if match[1] not in chosen:
            raise ValueError(f"Unknown input {{{match[1]}}} in a macro line.")
        return chosen[match[1]]
    return [SLOT.sub(slot, line) for line in entry["lines"]]


def listing(path=None):
    path = Path(path or STORE)
    try:
        saved = json.loads(path.read_text())
        return {name: clean(record) for name, record in saved.items() if NAME.fullmatch(name)}
    except FileNotFoundError:
        return {name: clean(record) for name, record in DEFAULTS.items()}
    except (ValueError, TypeError, AttributeError):
        raise ValueError("data/macros.json is damaged. Fix or remove it.") from None


def save(name, record, model="m5", path=None):
    if not isinstance(name, str) or not NAME.fullmatch(name):
        raise ValueError("Macro names use letters, digits, spaces and + . _ - up to 32 characters.")
    entry = clean(record, model)
    saved = listing(path)
    if name not in saved and len(saved) >= MAX_MACROS:
        raise ValueError(f"At most {MAX_MACROS} macros.")
    saved[name] = entry
    return _write(saved, path)


def delete(name, path=None):
    saved = listing(path)
    if saved.pop(name, None) is None:
        raise ValueError("No such macro.")
    return _write(saved, path)


def _write(saved, path):
    path = Path(path or STORE)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(saved, indent=2, sort_keys=True) + "\n")
    return saved


def run(link, name, values=None, printing=None, confirm=None, path=None):
    """Check every line, ask once if needed, then send each line once."""
    entry = listing(path).get(name)
    if not entry:
        raise ValueError("No such macro.")
    lines = fill(entry, values or {})
    link.believe(printing=printing)
    needs = entry["confirm"]
    for index, line in enumerate(lines, 1):
        verdict = safety.classify(line, link.model, link.state, False)      # unlock never applies
        if verdict.action not in (safety.ALLOW, safety.CONFIRM):
            raise ValueError(f"Not sent. Line {index} ({verdict.line or line}): {verdict.reason or verdict.action}.")
        needs = needs or verdict.action == safety.CONFIRM
    token = "; ".join(lines)
    if needs and confirm != token:
        return {"confirm": token, "summary": f"Run macro {name}: {token}" + (f". {entry['message'].rstrip('.')}" if entry["message"] else "")}
    rows = []
    for index, line in enumerate(lines, 1):
        try:
            reply = link.gcode(line, confirmed=True, macro=True, timeout=10)
        except transport.Unknown:
            rows.append({"line": line, "sent": True, "reply": "", "complete": False})
            return {"rows": rows, "note": f"No reply to line {index} of {len(lines)}. Stopped. "
                                          "The printer may still have run it. Nothing was sent again."}
        except (transport.Blocked, transport.Busy) as exc:
            rows.append({"line": line, "sent": False, "refused": str(exc)})
            return {"rows": rows, "note": f"Stopped at line {index} of {len(lines)}. It was not sent."}
        rows.append({"line": line, "sent": True, "reply": transport.clean(reply.text), "complete": reply.complete})
    return {"rows": rows}
