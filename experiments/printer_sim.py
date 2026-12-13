"""A simulated M5 or M5C for tests. In memory only, no sockets, no printer.

It follows the published firmware source for the behaviour Unanchored depends
on: limits, homing rules, the 7 x 7 mesh, babystepping, settings in memory
versus saved settings, commands that save as a side effect, and replies that
arrive cut. It proves Unanchored's logic. It cannot prove what a real printer
does, and shipped firmware may differ from the source.

    python3 experiments/printer_sim.py        # runs its own checks
"""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools import safety
from tools.transport import Reply

FIRMWARE = {"m5": "V8111_V3.0.75", "m5c": "V8110_V3.0.21"}
PROBE_OFFSET = {"m5": 0.16, "m5c": 0.07}
ADVANCE_K = {"m5": 0.06, "m5c": 0.05}
IMMEDIATE = {"M114", "M115", "M116", "M155", "M290", "M420"}      # run at once during a print
IDLE, PRINTING, PAUSED, HEATING = 0, 1, 2, 8                       # notice 1000, vendor numbering


class Sim:
    """One printer. Call gcode() and command() as a transport backend would."""

    def __init__(self, model="m5", reply_limit=None, mesh_format=None, control_form="both", shipped=False):
        self.shipped = shipped                    # answer the way one real M5 did over MQTT
        self.model = model
        self.limits = dict(safety.MODELS[model], hotend=260 if model == "m5" else 310)
        self.reply_limit = reply_limit            # bytes. None means replies arrive whole
        self.mesh_format = mesh_format or ("bilinear" if model == "m5" else "bl-grid")
        self.control_form = control_form          # which 1008 payload works: flat, nested, both
        self.ram = {"probe_z": PROBE_OFFSET[model], "k": ADVANCE_K[model], "mesh": self.fresh_mesh(),
                    "leveling": True, "max_speed": {"X": 250.0, "Y": 250.0}, "max_accel": {"X": 2500.0, "Y": 2500.0}}
        self.eeprom = dict(self.ram)
        self.saves = 0
        self.position = {"X": 0.0, "Y": 0.0, "Z": 0.0, "E": 0.0}
        self.homed = False
        self.relative = False
        self.temps = {"nozzle": [21.0, 0.0], "bed": [21.0, 0.0]}   # current, target
        self.fan = 0
        self.speed, self.flow, self.mode = 100, 100, 0
        self.babysteps = 0.0
        self.job = IDLE
        self.homing_reads = 0                      # M114 reads that still show motion after G28
        self.moving = 0
        self.killed = False
        self.drop = 0                              # swallow this many replies
        self.received = []                         # every line that reached the controller
        self.hidden = []                           # lines run out of band
        self.commands = []                         # MQTT commands other than G-code
        self.stored = {"onboard": [{"name": "Benchy_PLA.gcode", "path": "/usr/data/local/model/Benchy_PLA.gcode",
                                    "timestamp": 1796000000},
                                   {"name": "Clip.gcode", "path": "/usr/data/local/model/Clip.gcode",
                                    "timestamp": 1795000000}],
                       "usb": [{"name": "Bracket.gcode", "path": "/tmp/udisk/Bracket.gcode", "timestamp": 1794000000}]}
        self.selected = self.printing_file = None
        self.files_silent = self.select_silent = False
        self.select_answers = None                 # a different path to name in the 1044 notice
        self.notices = []                          # (type, data) the printer published
        self.queued = []                           # lines waiting behind print moves
        self.files = [{"name": "cube.gcode", "path": "/usr/data/local/model/cube.gcode"}]

    @staticmethod
    def fresh_mesh():
        return [[round(0.02 * (x - 3) - 0.015 * (y - 3), 3) for x in range(7)] for y in range(7)]

    # -- helpers -----------------------------------------------------------------

    def notify(self, kind, **data):
        self.notices.append((kind, data))

    def set_job(self, value):
        if value != self.job:
            self.job = value
            self.notify(1000, value=value)

    def advance(self, seconds):
        """Move simulated time on: temperatures approach their targets."""
        for pair, rate in ((self.temps["nozzle"], 3.0), (self.temps["bed"], 1.0)):
            goal = pair[1] or 21.0
            step = min(abs(goal - pair[0]), rate * seconds)
            pair[0] += step if goal > pair[0] else -step

    def save(self):
        self.eeprom = {k: ([row[:] for row in v] if k == "mesh" and v else v) for k, v in self.ram.items()}
        self.saves += 1

    def mesh_text(self):
        mesh = self.ram["mesh"]
        if self.mesh_format == "bl-grid":
            return "\n".join(f" BL-Grid-{y} " + " ".join(f"{v:.3f}" for v in row)
                             for y, row in enumerate(mesh))
        rows = ["Bilinear Leveling Grid:", "      " + "      ".join(str(x) for x in range(7))]
        rows += [f" {y} " + " ".join(f"{v:+.3f}" for v in row) for y, row in enumerate(mesh)]
        flat = [v for row in mesh for v in row]
        return "\n".join(rows + [f"MATRIX: MIN={min(flat):.3f},MAX={max(flat):.3f},DIFF={max(flat) - min(flat):.3f}"])

    def settings_text(self):
        return "\n".join([
            "echo:  G21    ; Units in mm (mm)", "echo:; Steps per unit:",
            "echo: M92 X128.00 Y128.00 Z400.00 E1312.00", "echo:; Maximum feedrates (units/s):",
            "echo:  M203 X250.00 Y250.00 Z50.00 E300.00", "echo:; Maximum Acceleration (units/s2):",
            "echo:  M201 X2500.00 Y2500.00 Z100.00 E2500.00", "echo:; Acceleration (units/s2):",
            "echo:  M204 P2500.00 R2500.00 T2500.00", "echo:; Advanced:",
            "echo:  M205 B20000.00 S0.00 T0.00 X15.00 Y15.00 Z0.30 E3.00",
            "echo:; Auto Bed Leveling:", f"echo:  M420 S{int(self.ram['leveling'])} Z1.00",
            "echo:; PID settings:", "echo:  M301 P22.89 I1.85 D70.73", "echo:  M304 P88.27 I17.51 D296.60",
            "echo:; Z-Probe Offset (mm):", f"echo:  M851 X0.00 Y0.00 Z{self.ram['probe_z']:.2f}",
            "echo:; Linear Advance:", f"echo:  M900 K{self.ram['k']:.2f}"])

    def position_text(self):
        p = self.position
        return (f"X:{p['X']:.2f} Y:{p['Y']:.2f} Z:{p['Z']:.2f} E:{p['E']:.2f} "
                f"Count X:{int(p['X'] * 128)} Y:{int(p['Y'] * 128)} Z:{int(p['Z'] * 400)}")

    # -- transport backend -------------------------------------------------------

    def gcode(self, line, timeout=None):
        """One line in, one Reply out, the way MQTT 1043 would carry it."""
        if self.killed:
            raise TimeoutError
        line = line.strip()[:safety.MAX_LINE]
        if line.startswith("^") and line[1:].isdigit():
            self.hidden.append("M" + line[1:])
            line = "M" + line[1:]
        if not line or line[0] not in "GMgm":
            return Reply()                          # the reader drops it without a word
        if "#M" in line.upper() and line[0] in "Gg":
            self.hidden.extend("M" + part.split()[0] for part in line.upper().split("#M")[1:])
        self.received.append(line)
        code, p = safety.parse(safety.normalise(line.split("#")[0])[0] or "")
        if self.job in (PRINTING, PAUSED, HEATING) and code not in IMMEDIATE:
            self.queued.append(line)                # waits behind the print's own moves
            return Reply()
        text = self.run(code, p, line)
        if self.killed:
            raise TimeoutError
        if self.shipped:
            # Seen on one M5: a 32 byte window that starts with the queue status,
            # except M114, which comes first in a 64 byte window. No M115 or M119.
            ack = "ok\n\n+ringbuf:1,328,0\n"
            if code == "M104":
                text = "Deal M104\n\n"
            if code in ("M115", "M119"):
                text = f'Unknown command: "{code}"'
            if code == "G28":                                      # long, late, and without the queue status
                text = f"X:{self.limits['x'][0]:.2f} Y:{self.limits['y'][1]:.2f} Z:10.00 E:0.00 Count X:0 Y:0 Z:0\n" \
                       "echo: start-sensorless=500 0 0 0\nX-STOPDDD!\n\necho: end-sensorless=0 0 0 0"
            elif code == "M114":
                text = (text + "\n" + ack)[:64]
            else:
                text = (ack + ("ok " if code == "M105" else "") + text)[:32]
            if self.drop:
                self.drop -= 1
                return Reply()
            return Reply(text, True)
        text = (text + "\n" if text else "") + "ok"
        if self.drop:
            self.drop -= 1
            return Reply()
        if self.reply_limit is not None and len(text) > self.reply_limit:
            start = max(0, (len(text) - self.reply_limit) // 2) if len(text) > 2 * self.reply_limit else 0
            return Reply(text[start:start + self.reply_limit], False)
        return Reply(text, True)

    def run(self, code, p, line):
        lim, pos = self.limits, self.position
        if code is None:
            return f'echo:Unknown command: "{line}"'
        if code in ("G0", "G1"):
            if any(a in p for a in "XYZ") and not self.homed:
                return "" if self.shipped else "echo:Home XYZ first"      # refused either way
            for axis in "XYZ":
                if axis in p:
                    low, high = lim[axis.lower()]
                    target = pos[axis] + p[axis] if self.relative else p[axis]
                    pos[axis] = min(high, max(low, target))        # soft endstops
            if "E" in p and self.temps["nozzle"][0] >= lim["min_extrude"]:
                pos["E"] = pos["E"] + p["E"] if self.relative else p["E"]
            elif "E" in p:
                return "echo: cold extrusion prevented"
            return ""
        if code == "G28":
            if self.temps["nozzle"][0] >= lim["min_extrude"]:
                pos["E"] += 15.0                                   # purge at the bed edge
            pos.update(X=lim["x"][0], Y=lim["y"][1], Z=0.0)
            if self.shipped:                                       # one real M5 parked at the bed centre, Z 2
                pos.update(X=float(int(lim["x"][1] / 2)), Y=float(int(lim["x"][1] / 2)), Z=2.0)
            self.homed = True
            self.moving = self.homing_reads
            return self.position_text()
        if code == "G29":
            if self.model == "m5":
                self.temps["nozzle"][1] = max(self.temps["nozzle"][1], 180)
                self.temps["bed"][1] = max(self.temps["bed"][1], 60)
            return self.level()
        if code in ("G90", "G91"):
            self.relative = code == "G91"
            return ""
        if code in ("M104", "M109", "M140", "M190"):
            which = "nozzle" if code in ("M104", "M109") else "bed"
            cap = lim["hotend" if which == "nozzle" else "bed"]
            self.temps[which][1] = min(cap, max(0.0, p.get("S") or 0.0))   # firmware clamps silently
            return ""
        if code == "M105":
            n, b = self.temps["nozzle"], self.temps["bed"]
            return f"T:{n[0]:.2f} /{n[1]:.2f} B:{b[0]:.2f} /{b[1]:.2f} @:0 B@:0"
        if code in ("M106", "M107"):
            self.fan = 0 if code == "M107" else int(p.get("S", 255))
            return ""
        if code == "M114":
            if self.moving:                                        # still travelling to the home position
                self.moving -= 1
                p = self.position
                return (f"X:{p['X'] + 40 * (self.moving + 1):.2f} Y:{p['Y']:.2f} Z:{p['Z'] + 5:.2f} "
                        f"E:{p['E']:.2f} Count X:0 Y:0 Z:0")
            return self.position_text()
        if code == "M115":
            parser = int(self.model == "m5")
            return (f"FIRMWARE_NAME:Marlin {FIRMWARE[self.model]} SOURCE_CODE_URL:github.com/eufymake "
                    f"PROTOCOL_VERSION:1.0 MACHINE_TYPE:{self.limits['name']} EXTRUDER_COUNT:1\n"
                    f"Cap:EEPROM:1\nCap:AUTOLEVEL:1\nCap:Z_PROBE:1\nCap:LEVELING_DATA:1\n"
                    f"Cap:EMERGENCY_PARSER:{parser}\nCap:BABYSTEPPING:1\nCap:THERMAL_PROTECTION:1")
        if code == "M119":
            return "Reporting endstop status\nx_min: open\ny_max: open\nz_min: open"
        if code in ("M18", "M84"):
            self.homed = False
            return ""
        if code == "M220" and "S" in p:
            self.speed = p["S"]                                    # no clamp in the firmware
            return ""
        if code == "M221" and "S" in p:
            self.flow = p["S"]
            return ""
        if code == "M290":
            step = max(-2.0, min(2.0, p.get("Z", p.get("S")) or 0.0))
            self.babysteps += step
            self.ram["probe_z"] = round(self.ram["probe_z"] + step, 4)
            return f"echo:Probe Offset Z{self.ram['probe_z']:.2f}"
        if code == "M420":
            if ("S" in p and p["S"]) or "V" in p:
                if not self.ram["mesh"]:
                    self.ram["leveling"] = False
                    self.save()                                    # reset and save, per the source
                    return "echo:Invalid mesh."
            if "S" in p:
                self.ram["leveling"] = bool(p["S"])
            state = f"echo:Bed Leveling {'ON' if self.ram['leveling'] else 'OFF'}"
            return self.mesh_text() + "\n" + state if "V" in p else state
        if code == "M500":
            self.save()
            return "echo:Settings Stored (713 bytes; crc 12345)"
        if code == "M501":
            self.ram = {k: ([r[:] for r in v] if k == "mesh" and v else v) for k, v in self.eeprom.items()}
            return "echo:Stored settings retrieved"
        if code == "M502":
            self.ram.update(probe_z=PROBE_OFFSET[self.model], k=ADVANCE_K[self.model], mesh=None, leveling=False)
            return "echo:Hardcoded Default Settings Loaded"
        if code == "M503":
            return self.settings_text()
        if code in ("M201", "M203") and p:
            key = "max_accel" if code == "M201" else "max_speed"
            self.ram[key] = dict(self.ram[key], **{a: v for a, v in p.items() if a in "XY" and v is not None})
            return ""
        if code == "M851":
            if p.get("Z") is not None:
                self.ram["probe_z"] = p["Z"]
            return f"Probe Offset X0.00 Y0.00 Z{self.ram['probe_z']:.2f}"
        if code in ("M900", "M4900"):
            if p.get("K") is not None:
                self.ram["k"] = p["K"]
                return ""
            return f"Advance K={self.ram['k']:.2f}"
        if code == "M4899":
            if p.get("T") is not None:
                self.mode = int(p["T"])
                return ""
            return f"echo:M4899 T{self.mode}"
        if code in ("M108", "M112", "M410"):
            if self.model == "m5c" and code == "M112":
                self.killed = True                                 # halted until a power cycle
            return ""                                              # compiled to nothing on the M5
        if code in ("G4", "M82", "M83", "M155", "M400", "M211"):
            return ""
        return f'echo:Unknown command: "{line}"'

    def level(self):
        self.ram["mesh"] = self.fresh_mesh()
        self.ram["leveling"] = True
        self.babysteps = 0.0
        self.homed = True
        for point in range(1, 50):
            self.notify(1007, value=point)
        self.notify(1007, value=50)
        self.save()                                                # levelling always saves
        return "echo:auto_level_index:49\nBilinear Leveling Grid:"

    def command(self, kind, data=None):
        """MQTT command types other than G-code."""
        data = data or {}
        self.commands.append((kind, data))
        if self.killed:
            return None
        nested = isinstance(data.get("data"), dict)
        value = (data["data"] if nested else data).get("value")
        if kind == 1008:
            if self.control_form != "both" and nested != (self.control_form == "nested"):
                return None                                        # wrong payload form: ignored
            if value == 2 and self.job == PRINTING:
                self.set_job(PAUSED)
            elif value == 3 and self.job == PAUSED:
                self.set_job(PRINTING)
            elif value == 4 and self.job != IDLE:
                self.temps["nozzle"][1] = self.temps["bed"][1] = 0.0
                self.queued.clear()
                self.set_job(IDLE)
            elif value == 1 and data.get("filePath"):
                if self.job == IDLE and data["filePath"] == self.selected:
                    self.printing_file = self.selected             # starts only the file just selected
                    self.set_job(PRINTING)
            elif value in (0, 1):
                self.set_job(PRINTING)                             # 0 prints the last job again
        elif kind == 1007 and self.job == IDLE:
            self.level()
        elif kind == 1009:
            # The reply shape follows community notes. Not seen on a real printer.
            if self.files_silent:
                raise TimeoutError("No file list arrived.")
            return [dict(entry) for entry in self.stored["onboard" if value == 1 else "usb"]]
        elif kind == 1010:
            path = data.get("filePath")
            if self.job != IDLE or self.select_silent or not any(
                    entry["path"] == path for entries in self.stored.values() for entry in entries):
                return None
            self.selected = self.select_answers or path
            return self.selected
        elif kind == 1026 and self.job == IDLE:
            self.run("G28", {}, "G28")
        elif kind == 1009:
            self.notify(1009, fileLists=self.files if value == 1 else [])
        elif kind == 1027:
            self.notify(1000, value=self.job)
            self.notify(1021, value=round(self.ram["probe_z"] * 100))
            for which, kind_ in (("nozzle", 1003), ("bed", 1004)):
                current, target = self.temps[which]
                self.notify(kind_, currentTemp=round(current * 100), targetTemp=round(target * 100))
        return {"reply": 0}

    def start_job(self):
        self.set_job(PRINTING)


class SimChecks(unittest.TestCase):
    """The simulator's own behaviour, so tests built on it can trust it."""

    def test_limits_follow_the_model(self):
        for model, hot, bed in (("m5", 260, 100), ("m5c", 310, 115)):
            sim = Sim(model)
            sim.gcode("M104 S999")
            sim.gcode("M140 S999")
            self.assertEqual((sim.temps["nozzle"][1], sim.temps["bed"][1]), (hot, bed))

    def test_motion_needs_homing_and_stays_in_travel(self):
        sim = Sim()
        self.assertIn("Home XYZ first", sim.gcode("G1 X10").text)
        sim.gcode("G28")
        sim.gcode("G1 X999 Y-999 Z999")
        self.assertEqual((sim.position["X"], sim.position["Y"], sim.position["Z"]), (235.0, -5.0, 250.0))

    def test_hidden_saves(self):
        sim = Sim()
        sim.gcode("G29")
        self.assertEqual(sim.saves, 1)
        self.assertEqual(sim.temps["nozzle"][1], 180)
        sim.gcode("M502")
        sim.gcode("M420 V")
        self.assertEqual(sim.saves, 2)
        self.assertIsNone(sim.eeprom["mesh"])

    def test_babystep_moves_probe_offset_in_memory_only(self):
        sim = Sim()
        sim.gcode("M290 Z0.05")
        self.assertIn("Z0.21", sim.gcode("M851").text)
        sim.gcode("M501")
        self.assertIn("Z0.16", sim.gcode("M851").text)

    def test_replies_can_arrive_cut(self):
        whole = Sim().gcode("M503")
        cut = Sim(reply_limit=120).gcode("M503")
        self.assertTrue(whole.complete)
        self.assertFalse(cut.complete)
        self.assertEqual(len(cut.text), 120)
        self.assertNotIn(cut.text[:20], whole.text[:20])         # a middle slice

    def test_both_mesh_formats(self):
        self.assertIn("Bilinear Leveling Grid:", Sim("m5").gcode("M420 V").text)
        self.assertIn(" BL-Grid-6 ", Sim("m5c").gcode("M420 V").text)

    def test_emergency_codes(self):
        m5 = Sim("m5")
        m5.gcode("M112")
        self.assertTrue(m5.gcode("M114").complete)                # nothing happened
        m5c = Sim("m5c")
        with self.assertRaises(TimeoutError):
            m5c.gcode("M112")

    def test_printing_queues_everything_but_immediates(self):
        sim = Sim()
        sim.start_job()
        self.assertEqual(sim.gcode("M104 S200").text, "")
        self.assertTrue(sim.gcode("M114").complete)
        sim.command(1008, {"value": 0})
        self.assertEqual(sim.job, PRINTING)                        # 0 restarts, it does not stop

    def test_hidden_execution_paths(self):
        sim = Sim()
        sim.gcode("^2004")
        sim.gcode("G1 F100 #M2004 S1")
        self.assertEqual(sim.hidden, ["M2004", "M2004"])
        self.assertEqual(sim.gcode("T0").text, "")
        self.assertEqual(len(sim.gcode("M117 " + "x" * 100).text), len('echo:Unknown command: ""\nok') + 63)


if __name__ == "__main__":
    unittest.main()
