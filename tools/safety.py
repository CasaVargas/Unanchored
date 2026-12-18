"""Decide whether one command may be sent to an M5 or M5C. Sends nothing.

Every button, macro and console line goes through classify() or
classify_mqtt(), so there is one table and no second path around it. Limits
and command behaviour come from the published firmware source and are listed
in docs/research-printer-management.md. Shipped firmware may differ, and
nothing here has been checked on a printer.

Actions, from least to most restricted:
  allow    send it
  confirm  send only after an explicit user confirmation for this command
  unlock   denied unless the user unlocked the console for this session
  refuse   not now: over a limit, wrong state, or malformed
  never    not sent under any setting
"""
from dataclasses import dataclass, field
import re

ALLOW, CONFIRM, UNLOCK, REFUSE, NEVER = "allow", "confirm", "unlock", "refuse", "never"

# Interactive limits. The M5C firmware accepts 310 °C but the vendor app stops at 300.
MODELS = {
    "m5": {"name": "M5", "x": (-1.0, 235.0), "y": (-5.0, 248.0), "z": (0.0, 250.0),
           "hotend": 260, "bed": 100, "min_extrude": 165},
    "m5c": {"name": "M5C", "x": (-15.0, 225.0), "y": (-23.0, 232.5), "z": (0.0, 250.0),
            "hotend": 300, "bed": 115, "min_extrude": 160},
}
MAX_LINE = 63                     # MAX_CMD_SIZE is 64
MAX_FEED = {"X": 250 * 60, "Y": 250 * 60, "Z": 50 * 60, "E": 50 * 60}   # mm/min, legacy mode
MAX_EXTRUDE = 100.0               # mm per command
MAX_BABYSTEP = 0.05               # mm per command. Firmware allows 2
SPEED_PERCENT = (10, 300)         # M220. Firmware has no clamp
FLOW_PERCENT = (50, 150)          # M221. Firmware has no clamp
MAX_DWELL = 60.0                  # seconds
LIMIT_SPEED = (10, 250)           # M203 X and Y, mm/s. The legacy ceiling
LIMIT_ACCEL = (100, 2500)         # M201 X and Y, mm/s^2. The legacy ceiling

WORD = re.compile(r"([A-Z])\s*([-+]?(?:\d+\.?\d*|\.\d+))?")
HEAD = re.compile(r"^([GM])(\d+)(?:\s|$|(?=[A-Z]))")

# Reads that change nothing.
READS = {"M31", "M89", "M105", "M113", "M114", "M115", "M116", "M119", "M122", "M503", "M504"}
# With no parameters these only report a value.
BARE_READS = {"M851", "M900", "M4900", "M420", "M4899", "M201", "M203", "M204", "M205", "M220", "M221"}
# Modes and housekeeping with no motion, heat or stored state.
PLAIN = {"G90", "G91", "M82", "M83", "M400", "M107", "M155"}
# The firmware runs these at once during a print. Everything else queues behind moves.
WHILE_PRINTING = READS | {"M104", "M140", "M106", "M107", "M155", "M220", "M221", "M290", "M900"}
# Not sent under any setting: firmware bugs, factory state, reboot, serial link.
NEVER_CODES = {
    "M2030": "has an out-of-bounds write bug in the M5 source",
    "M3013": "can overwrite the nozzle board serial number",
    "M3031": "enters factory test mode",
    "M2004": "disables the must-home check",
    "M997": "reboots the motion controller",
    "M575": "changes the serial link the printer depends on",
    "M4204": "sets acceleration with no limit",
    "M110": "line numbers are not supported on this link",
}
# Denied unless unlocked: calibration, drivers, safety switches, raw probing.
UNLOCK_CODES = {
    "M502": "resets settings in memory. A later save wipes the mesh, Z offset and probe calibration",
    "M303": "runs heater autotune unattended", "M301": "changes heater tuning",
    "M304": "changes heater tuning", "M92": "changes steps per mm",
    "M906": "changes motor current", "M913": "changes driver thresholds",
    "M914": "changes stall detection, which homing depends on",
    "M915": "changes driver thresholds", "M569": "changes driver mode",
    "M211": "switches travel limits", "M302": "allows cold extrusion",
    "M120": "switches endstop checking", "M121": "switches endstop checking",
    "M111": "sets debug flags such as dry run", "M85": "sets an inactivity shutdown",
    "M421": "edits the bed mesh", "M4201": "raises acceleration limits",
    "M4203": "raises speed limits", "M4205": "raises jerk limits",
    "M4897": "changes vibration control", "M4898": "changes motion tracking",
    "G29": "heats, probes 49 points and always saves to the printer. Use the levelling button",
    "G30": "probes the bed at the current position", "G34": "moves one Z motor",
    "G36": "moves one Z motor and saves to the printer", "G2001": "probes the bed",
    "M48": "probes the bed repeatedly", "G42": "moves to a mesh point",
    "G2": "arc moves are not range-checked", "G3": "arc moves are not range-checked",
    "G92": "redefines the current position",
    "M112": "does nothing on an M5 and halts an M5C until a power cycle",
    "M108": "has no effect on an M5 per the source", "M410": "has no effect on an M5 per the source",
    "M999": "clears a stopped state and flushes the queue", "M81": "switches heaters and motors off",
    "M17": "energises motors", "M666": "changes endstop adjustment",
    "M200": "changes filament volume settings", "M145": "changes preheat presets",
    "M710": "changes the controller fan", "M401": "deploys the probe", "M402": "stows the probe",
    "M118": "writes text to the serial link", "M117": "has no display to write to",
    "M75": "starts the print timer", "M76": "pauses the print timer", "M77": "stops the print timer",
}
# MQTT command types. Anything not listed is never sent.
MQTT_NEVER = {
    1011: "starts a firmware update", 1029: "factory reset", 1034: "can crash the printer",
    1037: "motor lock is undocumented", 1042: "advanced parameters are undocumented",
    2018: "factory test path",
}
MQTT_READS = {1009, 1027}


@dataclass
class State:
    """What Unanchored currently believes. None means unknown, which fails closed."""
    printing: bool | None = None
    relative: bool = False
    position: dict = field(default_factory=dict)      # axis -> mm, only for known axes
    nozzle: float | None = None                        # current nozzle temperature


@dataclass
class Verdict:
    action: str
    reason: str = ""
    line: str = ""
    code: str = ""
    effects: tuple = ()        # any of: moves, heats, saves, may-save, long

    @property
    def sendable(self):
        return self.action in (ALLOW, CONFIRM, UNLOCK)


def normalise(raw):
    """Return (line, problem). Strip comments and whitespace, upper-case, check the shape."""
    if not isinstance(raw, str) or "\n" in raw.strip() or "\r" in raw.strip():
        return "", "send one line at a time"
    line = raw.split(";", 1)[0].strip().upper()
    if not line:
        return "", "empty line"
    if not line.isascii() or not line.isprintable():
        return "", "only plain printable characters are sent"
    for char, why in (("^", "a ^ line runs out of band as a hidden command"),
                      ("#", "a # suffix runs as a hidden command"),
                      ("@", "@ starts the printer's internal packet format"),
                      ("*", "checksums are not supported on this link"),
                      (",", "a comma can split one line into several commands")):
        if char in line:
            return "", why
    if line[0] not in "GM":
        return "", "the printer drops lines that do not start with G or M"
    if len(line) > MAX_LINE:
        return "", f"longer than {MAX_LINE} characters. The printer would cut it"
    return re.sub(r"\s+", " ", line), ""


def parse(line):
    """Return (code, params) for a normalised line, or (None, {})."""
    head = HEAD.match(line)
    if not head:
        return None, {}
    code = head[1] + str(int(head[2]))
    params = {}
    for letter, number in WORD.findall(line[head.end(2):]):
        params[letter] = float(number) if number else None
    return code, params


def classify(raw, model="m5", state=None, unlocked=False):
    """Classify one G-code line for one model and the believed state."""
    state = state or State()
    limits = MODELS[model]
    line, problem = normalise(raw)
    if problem:
        return Verdict(REFUSE, problem)
    code, p = parse(line)
    if code is None:
        return Verdict(REFUSE, "not a G or M command with a whole number", line)

    def verdict(action, reason="", *effects):
        return Verdict(action, reason, line, code, effects)

    number = int(code[1:])
    if code in NEVER_CODES:
        return verdict(NEVER, NEVER_CODES[code])
    if code == "M112" and model == "m5c":
        return verdict(NEVER, "halts an M5C until it is switched off and on")     # unlock does not apply
    if code[0] == "M" and (2000 <= number <= 3999 or number in (2201, 2202, 2203, 2204)):
        return verdict(NEVER, "Anker factory and calibration commands are not sent")

    if not p and code in BARE_READS:
        return verdict(ALLOW)

    # State gate. Unknown print state counts as printing for anything that is not a read.
    busy = state.printing is not False
    if busy and code not in WHILE_PRINTING:
        why = "a print is running" if state.printing else "the print state is unknown"
        return verdict(REFUSE, f"{why}. Only reads and live tuning are sent")

    if code in READS or code in PLAIN:
        if code == "M155" and (p.get("S") or 0) > 60:
            return verdict(REFUSE, "auto-report interval above 60 s")
        return verdict(ALLOW)

    if code in UNLOCK_CODES:
        if code == "M211" and p.get("S") != 0 and "S" in p:
            return verdict(ALLOW)                      # switching limits back on
        if not unlocked:
            return verdict(UNLOCK, UNLOCK_CODES[code])
        saves = ("saves",) if code in ("G29", "G36") else ()
        return verdict(CONFIRM, UNLOCK_CODES[code], *saves)

    if code in ("M104", "M109", "M140", "M190"):
        target = p.get("S", p.get("R"))
        if target is None:
            return verdict(REFUSE, "give a target with S")
        hotend = code in ("M104", "M109")
        limit = limits["hotend" if hotend else "bed"]
        if target < 0 or target > limit:
            return verdict(REFUSE, f"{limits['name']} {'nozzle' if hotend else 'bed'} limit is {limit} °C")
        if target == 0:
            return verdict(ALLOW)                      # cooling needs no confirmation
        return verdict(CONFIRM, "", "heats", *(("long",) if code in ("M109", "M190") else ()))

    if code == "M106":
        speed = p.get("S", 255)
        if speed is None or not 0 <= speed <= 255 or p.get("P", 0) != 0:
            return verdict(REFUSE, "fan speed is S0 to S255 on fan 0")
        return verdict(ALLOW)

    if code in ("M220", "M221"):
        if "S" not in p:
            return verdict(ALLOW)
        low, high = SPEED_PERCENT if code == "M220" else FLOW_PERCENT
        if p["S"] is None or not low <= p["S"] <= high:
            return verdict(REFUSE, f"Unanchored keeps {code} between {low} and {high} %")
        return verdict(ALLOW)

    if code == "M290":
        step = p.get("Z", p.get("S"))
        if step is None or set(p) - {"Z", "S"}:
            return verdict(REFUSE, "babystep takes only Z")
        if abs(step) > MAX_BABYSTEP:
            return verdict(REFUSE, f"babystep at most {MAX_BABYSTEP} mm at a time")
        return verdict(CONFIRM, "", "moves")

    if code in ("M900", "M4900"):
        if "K" not in p:
            return verdict(ALLOW)
        if p["K"] is None or not 0 <= p["K"] <= 2 or set(p) - {"K", "T"}:
            return verdict(REFUSE, "pressure advance K from 0 to 2 only")
        return verdict(CONFIRM)

    if code == "M851":
        if not p:
            return verdict(ALLOW)
        if set(p) != {"Z"} or p["Z"] is None or abs(p["Z"]) > 2:
            return verdict(REFUSE, "only the Z offset, within 2 mm")
        return verdict(CONFIRM)

    if code == "M420":
        if not p:
            return verdict(ALLOW)
        if set(p) - {"S", "V"}:
            return verdict(REFUSE, "only M420 S and M420 V are sent")
        return verdict(CONFIRM, "with an invalid mesh the printer resets it and saves", "may-save")

    if code == "M500":
        return verdict(CONFIRM, "saves every setting in memory, including the mesh", "saves")
    if code == "M501":
        return verdict(CONFIRM, "reloads saved settings over the current ones")

    if code == "M4899":
        if "T" not in p:
            return verdict(ALLOW)
        if p["T"] == 1:
            return verdict(CONFIRM if unlocked else UNLOCK, "reloads saved settings over the current ones")
        if p["T"] not in (0, 2, 3):
            return verdict(REFUSE, "M4899 takes T0 to T3")
        return verdict(CONFIRM, "stays in force until the printer restarts")

    if code in ("M201", "M203", "M204", "M205"):
        if not p:
            return verdict(ALLOW)
        if code in ("M201", "M203") and not set(p) - {"X", "Y"}:
            low, high = LIMIT_ACCEL if code == "M201" else LIMIT_SPEED
            if all(v is not None and low <= v <= high for v in p.values()):
                return verdict(CONFIRM, "changes a motion limit until restart or save")
        return verdict(CONFIRM if unlocked else UNLOCK, "changes motion limits")

    if code in ("M18", "M84"):
        return verdict(CONFIRM, "motors off. The printer must be homed again")

    if code == "G4":
        seconds = p.get("S") or (p.get("P") or 0) / 1000
        if seconds > MAX_DWELL:
            return verdict(REFUSE, f"dwell at most {MAX_DWELL:g} s")
        return verdict(ALLOW)

    if code == "G28":
        if set(p) - {"X", "Y", "Z"}:
            return verdict(REFUSE, "home takes only X, Y and Z")
        hot = state.nozzle is None or state.nozzle >= limits["min_extrude"]
        note = "with a hot nozzle the printer purges 15 mm at the bed edge" if hot else ""
        return verdict(CONFIRM, note, "moves", "long")

    if code in ("G0", "G1"):
        return _move(verdict, p, limits, state)

    return verdict(CONFIRM if unlocked else UNLOCK, "not in Unanchored's command table")


def _move(verdict, p, limits, state):
    axes = [a for a in "XYZE" if a in p]
    if set(p) - set("XYZEF") or any(p[a] is None for a in p):
        return verdict(REFUSE, "moves take X, Y, Z, E and F with numbers")
    if not axes:
        return verdict(ALLOW) if "F" in p else verdict(REFUSE, "no axis given")
    feed = p.get("F")
    if feed is not None and (feed <= 0 or feed > max(MAX_FEED[a] for a in axes)):
        return verdict(REFUSE, "feedrate outside the legacy firmware limits")
    for axis in "XYZ":
        if axis not in p:
            continue
        if axis not in state.position:
            return verdict(REFUSE, f"{axis} position unknown. Home first")
        target = state.position[axis] + p[axis] if state.relative else p[axis]
        low, high = limits[axis.lower()]
        if not low <= target <= high:
            return verdict(REFUSE, f"{axis}{target:g} is outside {low:g} to {high:g} mm")
    if "E" in p:
        if not state.relative:
            return verdict(REFUSE, "extrude in relative mode only")
        if abs(p["E"]) > MAX_EXTRUDE:
            return verdict(REFUSE, f"extrude at most {MAX_EXTRUDE:g} mm at a time")
        if state.nozzle is None or state.nozzle < limits["min_extrude"]:
            return verdict(REFUSE, f"nozzle below {limits['min_extrude']} °C or unknown")
    return verdict(CONFIRM, "", "moves")


def classify_mqtt(kind, data=None, model="m5", state=None, unlocked=False):
    """Classify one MQTT command type with its data."""
    state = state or State()
    data = data or {}
    code = f"mqtt:{kind}"
    if kind in MQTT_NEVER:
        return Verdict(NEVER, MQTT_NEVER[kind], code=code)
    if kind in MQTT_READS:
        return Verdict(ALLOW, code=code)
    if kind == 1043:
        return classify(data.get("cmdData"), model, state, unlocked)
    value = data.get("value")
    if kind == 1008:
        if value in (0, 5):
            # One report saw 0 restart a print. One firmware analysis says 5 restarts and 0 does nothing.
            return Verdict(NEVER, f"value {value} may restart the last job. It is never part of stop", code=code)
        if value not in (1, 2, 3, 4):
            return Verdict(REFUSE, "unknown print control value", code=code)
        if value == 1 and state.printing is not False:
            return Verdict(REFUSE, "start needs a confirmed idle printer", code=code)
        if value == 1 and not (isinstance(data.get("filePath"), str) and data["filePath"]):
            return Verdict(REFUSE, "start needs the stored file it starts", code=code)
        return Verdict(CONFIRM, code=code, effects=("moves", "heats", "long") if value == 1 else ())
    if kind in (1007, 1026, 1010):
        if state.printing is not False:
            return Verdict(REFUSE, "needs a confirmed idle printer", code=code)
        if kind == 1010 and not (isinstance(data.get("filePath"), str) and data["filePath"]):
            return Verdict(REFUSE, "needs a stored file path", code=code)
        if kind == 1026 and value not in (0, 2):
            return Verdict(REFUSE, "home takes 0 (X and Y) or 2 (all)", code=code)
        if kind == 1007:
            return Verdict(CONFIRM, "probes 49 points and saves to the printer", code=code,
                           effects=("moves", "heats", "saves", "long"))
        return Verdict(CONFIRM, code=code, effects=("moves", "long") if kind == 1026 else ())
    return Verdict(NEVER, "not in Unanchored's command table", code=code)
