from http.client import HTTPConnection
import json
from pathlib import Path
import tempfile
from threading import Thread
import unittest

from experiments.console_lab import SimFeed
from experiments.printer_sim import Sim
from tools import motion, printer_link as link, settings, slicer, transport


class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.log = Path(tmp.name) / "settings-log.jsonl"
        self.sim = Sim(shipped=True)
        self.edit = settings.Settings(transport.Link(self.sim, "m5", "f" * 64), ("SERIAL123",), self.log)

    def set(self, name, value, confirm=None, printing=False, **more):
        return self.edit.run("set", {"name": name, "value": value}, printing, confirm, **more)

    def entries(self):
        return [json.loads(row) for row in self.log.read_text().splitlines()] if self.log.exists() else []

    def test_each_setting_is_one_confirmed_line(self):
        for name, value, line, where in (("probe_z", -0.15, "M851 Z-0.15", ("probe_z",)),
                                         ("advance_k", 0.045, "M900 K0.045", ("k",)),
                                         ("max_speed_x", 200, "M203 X200", ("max_speed", "X")),
                                         ("max_speed_y", 180.4, "M203 Y180", ("max_speed", "Y")),
                                         ("max_accel_x", 1500, "M201 X1500", ("max_accel", "X")),
                                         ("max_accel_y", 2500, "M201 Y2500", ("max_accel", "Y"))):
            with self.subTest(name=name):
                before = list(self.sim.received)
                ask = self.set(name, value)
                self.assertEqual((ask["confirm"], self.sim.received), (line, before))
                self.assertIn(line, ask["summary"])
                self.assertEqual(self.set(name, value, confirm="yes")["confirm"], line)        # wrong token asks again
                done = self.set(name, value, confirm=line)
                self.assertEqual((done["sent"], self.sim.received[len(before):]), ([line], [line]))
                got = self.sim.ram[where[0]]
                self.assertAlmostEqual(got[where[1]] if len(where) > 1 else got, float(line.split()[1][1:]))
        self.assertTrue(done["unsaved"])
        self.assertEqual([e["line"] for e in self.entries()],
                         ["M851 Z-0.15", "M900 K0.045", "M203 X200", "M203 Y180", "M201 X1500", "M201 Y2500"])
        self.assertTrue(all(e["answered"] and e["model"] == "m5" for e in self.entries()))

    def test_out_of_range_and_unknown_settings_send_nothing(self):
        for name, value in (("probe_z", 2.01), ("probe_z", -3), ("advance_k", -0.1), ("advance_k", 2.5),
                            ("max_speed_x", 251), ("max_speed_x", 5), ("max_accel_y", 2501), ("max_accel_y", 50),
                            ("probe_z", "0.1"), ("probe_z", None), ("probe_z", True), ("probe_z", float("nan")),
                            ("steps_e", 400), ("max_speed_z", 20), (None, 1), ("M502", 1)):
            with self.subTest(name=name, value=value), self.assertRaises(ValueError):
                self.set(name, value, confirm="M851 Z0.1")
        with self.assertRaises(ValueError):
            self.edit.run("reset", {}, False, "M502")
        self.assertEqual((self.sim.received, self.entries()), ([], []))

    def test_only_when_idle_and_not_levelling(self):
        for printing in (True, None):
            with self.subTest(printing=printing), self.assertRaises(motion.Refused):
                self.set("advance_k", 0.05, confirm="M900 K0.05", printing=printing)
            with self.assertRaises(motion.Refused):
                self.edit.run("save", {}, printing, "M500")
        with self.assertRaises(motion.Refused):
            self.set("advance_k", 0.05, confirm="M900 K0.05", levelling=True)
        self.assertEqual(self.sim.received, [])

    def test_save_is_confirmed_and_separate(self):
        self.set("probe_z", 0.1, confirm="M851 Z0.1")
        self.assertEqual(self.sim.saves, 0)
        ask = self.edit.run("save", {}, False)
        self.assertEqual((ask["confirm"], self.sim.saves), ("M500", 0))
        self.assertIn("bed mesh", ask["summary"])
        done = self.edit.run("save", {}, False, "M500")
        self.assertEqual((done["unsaved"], self.sim.saves, self.sim.eeprom["probe_z"]), (False, 1, 0.1))
        self.assertEqual(self.entries()[-1]["line"], "M500")

    def test_a_lost_reply_is_logged_and_not_sent_again(self):
        self.sim.drop = 1
        got = self.set("advance_k", 0.07, confirm="M900 K0.07")
        self.assertIn("may or may not", got["note"])
        self.assertEqual((self.sim.received.count("M900 K0.07"), got["unsaved"]), (1, False))
        self.assertIsNone(next(s for s in got["settings"] if s["name"] == "advance_k")["sent"])
        self.assertEqual((self.entries()[-1]["answered"], self.entries()[-1]["reply"]), (False, ""))

    def test_the_log_holds_no_identifier(self):
        self.sim.gcode = lambda line, timeout=None: transport.Reply("ok SN:SERIAL123 SERIAL123\n", True)
        self.set("advance_k", 0.05, confirm="M900 K0.05")
        text = self.log.read_text()
        self.assertNotIn("SERIAL123", text)
        self.assertNotIn("f" * 64, text)

    def test_values_never_come_from_a_reply(self):
        self.assertEqual(sorted(settings.SETTINGS), ["advance_k", "max_accel_x", "max_accel_y", "max_speed_x",
                                                     "max_speed_y", "probe_z"])
        status = self.edit.run("status", {})
        self.assertTrue(all(s["sent"] is None for s in status["settings"]))
        self.assertEqual(self.sim.received, [])                                 # status reads nothing


class Route(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        saved = settings.LOG
        settings.LOG = Path(tmp.name) / "settings-log.jsonl"
        self.addCleanup(setattr, settings, "LOG", saved)
        db = link.setup.Registry(Path(tmp.name), lambda host: "fixture")
        ticket = db.action("check", {"ip": "192.168.1.10"})
        self.pid = db.action("save", dict(ticket=ticket["ticket"], name="Test"))["printers"][0]["id"]
        server = slicer.ThreadingHTTPServer(("127.0.0.1", 0), slicer.Handler)
        server.registry, server.verified, server.job = db, None, None
        self.sim = Sim(shipped=True)
        server.feed = SimFeed(self.sim).start(link.target(db, self.pid))
        server.feed.settle = 0.02
        self.server = server
        Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

    def post(self, **payload):
        host = f"127.0.0.1:{self.server.server_port}"
        conn = HTTPConnection(host, timeout=10)
        self.addCleanup(conn.close)
        conn.request("POST", "/printer/settings", json.dumps(dict(id=self.pid, **payload)),
                     {"Origin": "http://" + host, "X-Liberator": "slice"})
        res = conn.getresponse()
        body = res.read()
        return res.status, json.loads(body) if res.status == 200 else body.decode()

    def test_set_and_save_over_http(self):
        status, ask = self.post(action="set", name="probe_z", value=-0.2)
        self.assertEqual((status, ask["confirm"], self.sim.ram["probe_z"] == -0.2), (200, "M851 Z-0.2", False))
        status, done = self.post(action="set", name="probe_z", value=-0.2, confirm="M851 Z-0.2")
        self.assertEqual((status, done["unsaved"], self.sim.ram["probe_z"]), (200, True, -0.2))
        self.assertEqual(self.post(action="set", name="probe_z", value=9, confirm="M851 Z9")[0], 400)
        self.assertEqual(self.post(action="save", confirm="M500")[0], 200)
        self.assertEqual((self.sim.saves, len(settings.LOG.read_text().splitlines())), (1, 2))
        self.sim.start_job()
        self.server.feed.query(None)
        self.assertEqual(self.post(action="set", name="advance_k", value=0.05, confirm="M900 K0.05")[0], 409)


if __name__ == "__main__":
    unittest.main()
