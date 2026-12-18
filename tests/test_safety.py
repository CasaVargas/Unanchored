import unittest

from experiments.printer_sim import Sim, SimChecks  # noqa: F401  (runs the simulator's own checks)
from tools import safety, transport
from tools.safety import ALLOW, CONFIRM, NEVER, REFUSE, UNLOCK, State

IDLE = State(printing=False)
HOMED = State(printing=False, position={"X": 100.0, "Y": 100.0, "Z": 10.0})


def action(line, model="m5", state=IDLE, unlocked=False):
    return safety.classify(line, model, state, unlocked).action


class Table(unittest.TestCase):
    def test_malformed_lines_are_refused(self):
        for line in ("", "   ", "; only a comment", "T0", "N10 G28*22", "^2004", "G1 X1 #M2004 S1",
                     "@M2022*1A2B", "G1 X1,M112", "G28\nM112", "M117 " + "x" * 80, "G29.1",
                     "M104 S200 é", "X10", None, 28):
            with self.subTest(line=line):
                self.assertEqual(action(line), REFUSE)

    def test_comments_and_case_are_normalised(self):
        verdict = safety.classify("  m105 ; temps", "m5", IDLE)
        self.assertEqual((verdict.action, verdict.line, verdict.code), (ALLOW, "M105", "M105"))
        self.assertEqual(safety.classify("M104S200", "m5", IDLE).code, "M104")

    def test_never_class_ignores_unlock(self):
        for line in ("M2030 A1", "M3013 W1234567890123456", "M3031 U1", "M2004 S1", "M997", "M575 B115200",
                     "M4204 P99999", "M2201 S230", "M3003 V5", "M3020 V5", "M2025", "M3999"):
            with self.subTest(line=line):
                self.assertEqual(action(line, unlocked=True), NEVER)
                self.assertEqual(action(line, "m5c", unlocked=True), NEVER)

    def test_motion_limits_inside_the_legacy_range_need_only_a_confirmation(self):
        for line in ("M203 X200", "M203 Y10", "M203 X250 Y250", "M201 X100", "M201 Y2500"):
            with self.subTest(line=line):
                self.assertEqual(action(line), CONFIRM)
        for line in ("M203 X251", "M203 X9", "M203 Z20", "M203 E50", "M203 X200 Z20", "M203 X", "M201 X99",
                     "M201 X2501", "M201 E5000", "M204 P1000", "M205 X10"):
            with self.subTest(line=line):
                self.assertEqual(action(line), UNLOCK)

    def test_unlock_class(self):
        for line in ("M502", "M303 E0 S200 C8", "M301 P1", "M92 E400", "M906 X900", "M914 X50", "M211 S0",
                     "M302 S0", "M421 I1 J1 Z0.1", "G29", "G36", "G34", "M48", "M112", "M410", "M4201 X9000",
                     "M4899 T1", "M201 X9000", "G2 X1 Y1 I1", "G92 Z0", "M593 F40", "G5", "M81"):
            with self.subTest(line=line):
                self.assertEqual(action(line), UNLOCK)
                self.assertEqual(action(line, unlocked=True), CONFIRM)
        self.assertEqual(action("M211 S1"), ALLOW)

    def test_saving_commands_always_confirm_and_say_so(self):
        for line, effect in (("M500", "saves"), ("M420 V", "may-save"), ("M420 S1", "may-save")):
            verdict = safety.classify(line, "m5", IDLE)
            self.assertEqual(verdict.action, CONFIRM)
            self.assertIn(effect, verdict.effects)
        self.assertIn("saves", safety.classify("G29", "m5", IDLE, True).effects)
        self.assertEqual(action("M501"), CONFIRM)
        self.assertEqual(action("M420"), ALLOW)
        self.assertEqual(action("M420 Z5"), REFUSE)

    def test_reads_are_allowed_in_any_state(self):
        for state in (IDLE, State(printing=True), State()):
            for line in ("M105", "M114", "M115", "M119", "M503", "M116", "M851", "M900", "M420", "M4899"):
                self.assertEqual(action(line, state=state), ALLOW)

    def test_temperature_limits_per_model(self):
        cases = (("M104 S260", "m5", CONFIRM), ("M104 S261", "m5", REFUSE), ("M109 S300", "m5c", CONFIRM),
                 ("M104 S301", "m5c", REFUSE), ("M140 S100", "m5", CONFIRM), ("M140 S101", "m5", REFUSE),
                 ("M190 S115", "m5c", CONFIRM), ("M140 S116", "m5c", REFUSE), ("M104 S-5", "m5", REFUSE),
                 ("M104", "m5", REFUSE), ("M104 S", "m5", REFUSE), ("M104 S0", "m5", ALLOW),
                 ("M140 S0", "m5", ALLOW))
        for line, model, expected in cases:
            with self.subTest(line=line, model=model):
                self.assertEqual(action(line, model), expected)
        self.assertIn("heats", safety.classify("M109 S200", "m5", IDLE).effects)
        self.assertIn("long", safety.classify("M109 S200", "m5", IDLE).effects)

    def test_overrides_fan_and_babystep_are_clamped(self):
        cases = (("M220 S100", ALLOW), ("M220 S9", REFUSE), ("M220 S301", REFUSE), ("M220", ALLOW),
                 ("M221 S150", ALLOW), ("M221 S151", REFUSE), ("M221 S49", REFUSE), ("M221 S", REFUSE),
                 ("M106 S128", ALLOW), ("M106", ALLOW), ("M106 S256", REFUSE), ("M106 P1 S10", REFUSE),
                 ("M106 S", REFUSE), ("M107", ALLOW), ("M290 Z0.05", CONFIRM), ("M290 Z-0.05", CONFIRM),
                 ("M290 Z0.06", REFUSE), ("M290 Z2", REFUSE), ("M290", REFUSE), ("M290 X1", REFUSE),
                 ("M900 K0.04", CONFIRM), ("M900 K3", REFUSE), ("M900", ALLOW), ("M851", ALLOW),
                 ("M851 Z-0.2", CONFIRM), ("M851 Z5", REFUSE), ("M851 X3", REFUSE), ("M155 S5", ALLOW),
                 ("M155 S600", REFUSE), ("G4 S5", ALLOW), ("G4 P90000", REFUSE), ("M4899 T3", CONFIRM),
                 ("M4899", ALLOW), ("M4899 T7", REFUSE))
        for line, expected in cases:
            with self.subTest(line=line):
                self.assertEqual(action(line), expected)

    def test_motion_needs_a_known_position_and_stays_in_travel(self):
        self.assertEqual(action("G1 X10"), REFUSE)                           # not homed
        self.assertEqual(action("G1 X10", state=HOMED), CONFIRM)
        self.assertEqual(action("G1 X235", state=HOMED), CONFIRM)
        self.assertEqual(action("G1 X235.1", state=HOMED), REFUSE)
        self.assertEqual(action("G1 X225.1", "m5c", HOMED), REFUSE)
        self.assertEqual(action("G1 Y-23", "m5c", HOMED), CONFIRM)
        self.assertEqual(action("G1 Z250.5", state=HOMED), REFUSE)
        relative = State(printing=False, relative=True, position=dict(HOMED.position))
        self.assertEqual(action("G0 X100", state=relative), CONFIRM)
        self.assertEqual(action("G0 X136", state=relative), REFUSE)
        self.assertEqual(action("G0 Z-10.1", state=relative), REFUSE)
        self.assertEqual(action("G1 X10 F15001", state=HOMED), REFUSE)
        self.assertEqual(action("G1 Z5 F3001", state=HOMED), REFUSE)
        self.assertEqual(action("G1 X10 Q1", state=HOMED), REFUSE)
        self.assertEqual(action("G1 X", state=HOMED), REFUSE)
        self.assertEqual(action("G1"), REFUSE)
        self.assertEqual(action("G1 F1200"), ALLOW)

    def test_extrusion_needs_heat_and_relative_mode(self):
        cold = State(printing=False, relative=True, nozzle=100)
        hot = State(printing=False, relative=True, nozzle=200)
        self.assertEqual(action("G1 E5", state=cold), REFUSE)
        self.assertEqual(action("G1 E5", state=State(printing=False, relative=True)), REFUSE)
        self.assertEqual(action("G1 E5", state=hot), CONFIRM)
        self.assertEqual(action("G1 E-5", state=hot), CONFIRM)
        self.assertEqual(action("G1 E101", state=hot), REFUSE)
        self.assertEqual(action("G1 E5", state=State(printing=False, nozzle=200)), REFUSE)
        self.assertEqual(action("G1 E5", "m5c", State(printing=False, relative=True, nozzle=162)), CONFIRM)
        self.assertEqual(action("G1 E5", "m5", State(printing=False, relative=True, nozzle=162)), REFUSE)

    def test_home_warns_about_the_hot_purge(self):
        self.assertIn("purges", safety.classify("G28", "m5", State(printing=False, nozzle=200)).reason)
        self.assertIn("purges", safety.classify("G28", "m5", IDLE).reason)     # unknown counts as hot
        cold = safety.classify("G28", "m5", State(printing=False, nozzle=25))
        self.assertEqual((cold.action, cold.reason), (CONFIRM, ""))
        self.assertEqual(action("G28 W"), REFUSE)

    def test_printing_or_unknown_state_blocks_everything_but_tuning(self):
        for state in (State(printing=True), State()):
            for line in ("G28", "G1 X10", "M84", "M500", "M502", "M420 V", "M109 S200", "M4899 T3", "G4 S1",
                         "G90", "M851 Z0.1", "M201 X100"):
                with self.subTest(line=line, printing=state.printing):
                    self.assertEqual(action(line, state=state, unlocked=True), REFUSE)
            for line, expected in (("M220 S90", ALLOW), ("M221 S95", ALLOW), ("M290 Z0.02", CONFIRM),
                                   ("M104 S210", CONFIRM), ("M140 S0", ALLOW), ("M106 S200", ALLOW),
                                   ("M900 K0.05", CONFIRM), ("M2030", NEVER)):
                with self.subTest(line=line, printing=state.printing):
                    self.assertEqual(action(line, state=state), expected)

    def test_mqtt_commands(self):
        classify = safety.classify_mqtt
        for kind in (1011, 1029, 1034, 1037, 1042, 2018, 1032, 1022, 9999):
            self.assertEqual(classify(kind, {"value": 1}, "m5", IDLE, True).action, NEVER)
        self.assertEqual(classify(1008, {"value": 0}, "m5", State(printing=True)).action, NEVER)
        self.assertEqual(classify(1008, {"value": 5}, "m5", State(printing=False)).action, NEVER)
        for value in (2, 3, 4):
            self.assertEqual(classify(1008, {"value": value}, "m5", State(printing=True)).action, CONFIRM)
        self.assertEqual(classify(1008, {"value": 1}, "m5", State(printing=True)).action, REFUSE)
        self.assertEqual(classify(1008, {"value": 1}, "m5", IDLE).action, REFUSE)
        self.assertEqual(classify(1008, {"value": 1, "filePath": "/a.gcode"}, "m5", IDLE).action, CONFIRM)
        self.assertEqual(classify(1008, {"value": 1, "filePath": "/a.gcode"}, "m5", State(printing=None)).action, REFUSE)
        self.assertEqual(classify(1010, {"type": 0}, "m5", IDLE).action, REFUSE)
        self.assertEqual(classify(1010, {"filePath": "/a.gcode"}, "m5", IDLE).action, CONFIRM)
        self.assertEqual(classify(1010, {"filePath": "/a.gcode"}, "m5", State(printing=True)).action, REFUSE)
        self.assertEqual(classify(1008, {"value": 9}, "m5", IDLE).action, REFUSE)
        self.assertEqual(classify(1007, {"value": 0}, "m5", IDLE).action, CONFIRM)
        self.assertIn("saves", classify(1007, {"value": 0}, "m5", IDLE).effects)
        self.assertEqual(classify(1007, {"value": 0}, "m5", State()).action, REFUSE)
        self.assertEqual(classify(1026, {"value": 2}, "m5", IDLE).action, CONFIRM)
        self.assertEqual(classify(1026, {"value": 1}, "m5", IDLE).action, REFUSE)
        self.assertEqual(classify(1027).action, ALLOW)
        self.assertEqual(classify(1009, {"value": 1}).action, ALLOW)
        self.assertEqual(classify(1043, {"cmdData": "M997"}, "m5", IDLE).action, NEVER)
        self.assertEqual(classify(1043, {"cmdData": "M105"}).action, ALLOW)
        self.assertEqual(classify(1043, {}).action, REFUSE)


class Guarded(unittest.TestCase):
    def link(self, model="m5", **options):
        sim = Sim(model, **options)
        link = transport.Link(sim, model, "f" * 64)
        link.believe(printing=False)
        return sim, link

    def test_blocked_commands_never_reach_the_printer(self):
        sim, link = self.link()
        for line in ("M997", "M502", "G29", "M104 S400", "^2004", "G1 X5"):
            with self.subTest(line=line), self.assertRaises(transport.Blocked):
                link.gcode(line, confirmed=True)
        with self.assertRaises(transport.NeedsConfirmation):
            link.gcode("M104 S200")
        with self.assertRaises(transport.Blocked):
            link.command(1029, confirmed=True)
        with self.assertRaises(ValueError):
            link.command(1043, {"cmdData": "M105"})
        self.assertEqual((sim.received, sim.commands, sim.hidden), ([], [], []))

    def test_home_then_jog_inside_travel(self):
        sim, link = self.link()
        link.gcode("M105")
        self.assertEqual(link.state.nozzle, 21.0)
        with self.assertRaises(transport.NeedsConfirmation):
            link.gcode("G28")
        link.gcode("G28", confirmed=True)
        self.assertEqual(link.state.position, {"X": -1.0, "Y": 248.0, "Z": 0.0})
        link.gcode("G91")
        link.gcode("G0 X10 Z5", confirmed=True)
        self.assertEqual((sim.position["X"], sim.position["Z"]), (9.0, 5.0))
        self.assertEqual(link.state.position, {"X": 9.0, "Y": 248.0, "Z": 5.0})
        with self.assertRaises(transport.Blocked):
            link.gcode("G0 Y1", confirmed=True)                 # past Y max
        with self.assertRaises(transport.Blocked):
            link.gcode("G0 Z-6", confirmed=True)
        link.gcode("M84", confirmed=True)
        with self.assertRaises(transport.Blocked):
            link.gcode("G0 X1", confirmed=True)                 # motors off: home again
        link.gcode("M114")
        self.assertEqual(link.state.position, {})               # a report alone is not a home

    def test_lost_reply_is_unknown_and_never_resent(self):
        sim, link = self.link()
        link.gcode("G28", confirmed=True)
        sim.drop = 1
        with self.assertRaises(transport.Unknown):
            link.gcode("G1 X50", confirmed=True)
        self.assertEqual(sim.received.count("G1 X50"), 1)
        self.assertEqual(sim.position["X"], 50.0)               # the printer did act
        self.assertEqual(link.state.position, {})               # Unanchored no longer knows where
        with self.assertRaises(transport.Blocked):
            link.gcode("G1 X60", confirmed=True)

    def test_cut_reply_is_marked_incomplete(self):
        sim, link = self.link(reply_limit=120)
        reply = link.gcode("M503")
        self.assertFalse(reply.complete)
        self.assertTrue(link.gcode("M105").complete)
        self.assertFalse(transport.finished("X:1 Y:2"))
        self.assertTrue(transport.finished("T:21\nok"))

    def test_print_state_gates_and_stale_state_fails_closed(self):
        sim, link = self.link()
        link.believe(printing=None)
        with self.assertRaises(transport.Blocked):
            link.gcode("G28", confirmed=True)
        link.believe(printing=True)
        sim.start_job()
        with self.assertRaises(transport.Unknown):
            link.gcode("M220 S90")                              # queued behind the print: no reply yet
        self.assertEqual(sim.queued, ["M220 S90"])
        self.assertTrue(link.gcode("M290 Z0.02", confirmed=True).complete)   # runs at once
        with self.assertRaises(transport.Blocked):
            link.command(1008, {"value": 0}, confirmed=True)
        with self.assertRaises(transport.NeedsConfirmation):
            link.command(1008, {"value": 4})
        link.command(1008, {"value": 4}, confirmed=True)
        self.assertEqual(sim.job, 0)
        self.assertEqual(sim.commands, [(1008, {"value": 4})])

    def test_unlock_is_per_link_and_never_for_macros(self):
        sim, link = self.link()
        link.unlocked = True
        with self.assertRaises(transport.Blocked):
            link.gcode("M502", confirmed=True, macro=True)
        link.gcode("M502", confirmed=True)
        self.assertEqual(sim.received, ["M502"])
        with self.assertRaises(transport.Blocked):
            link.gcode("M2030", confirmed=True)

    def test_wrong_device_and_busy(self):
        sim, link = self.link()
        with self.assertRaises(ValueError):
            link.gcode("M105", fingerprint="0" * 64)
        link.lock.acquire()
        with self.assertRaises(transport.Busy):
            link.gcode("M105")
        link.lock.release()
        self.assertEqual(sim.received, [])
        with self.assertRaises(ValueError):
            transport.Link(sim, "ender3", "f" * 64)

    def test_m5c_never_gets_m112_and_a_halted_one_reports_unknown(self):
        sim, link = self.link("m5c")
        link.unlocked = True
        with self.assertRaises(transport.Blocked):       # even unlocked: it would need a power cycle
            link.gcode("M112", confirmed=True)
        self.assertEqual(sim.received, [])
        link.gcode("M105")                               # the link still works
        with self.assertRaises(Exception):
            sim.gcode("M112")                            # sent some other way, the printer halts
        with self.assertRaises(transport.Unknown):
            link.gcode("M105")


if __name__ == "__main__":
    unittest.main()
