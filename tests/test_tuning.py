from http.client import HTTPConnection
import json
from pathlib import Path
import tempfile
from threading import Thread
import unittest

from experiments.console_lab import SimFeed
from experiments.printer_sim import Sim
from tools import printer_link as link, slicer, transport, tuning


def make(model="m5"):
    sim = Sim(model, shipped=True)
    clock = [1000.0]
    return sim, tuning.Tuning(transport.Link(sim, model, "f" * 64), clock=lambda: clock[0]), clock


class Overrides(unittest.TestCase):
    def test_speed_and_flow_are_clamped_before_sending(self):
        sim, tuner, _ = make()
        self.assertEqual(tuner.run("speed", {"percent": 120}, True)["sent"], ["M220 S120"])
        self.assertEqual(tuner.run("flow", {"percent": 95}, True)["sent"], ["M221 S95"])
        self.assertEqual((sim.speed, sim.flow), (120, 95))
        for action, bad in (("speed", 9), ("speed", 301), ("speed", 100.5), ("speed", "100"), ("speed", None),
                            ("flow", 49), ("flow", 151), ("flow", True), ("flow", 0)):
            with self.subTest(action=action, bad=bad), self.assertRaises(ValueError):
                tuner.run(action, {"percent": bad}, True)
        self.assertEqual(sim.received, ["M220 S120", "M221 S95"])
        for edge, action in ((10, "speed"), (300, "speed"), (50, "flow"), (150, "flow")):
            self.assertEqual(len(tuner.run(action, {"percent": edge}, None)["sent"]), 1)

    def test_lost_reply_is_reported_once(self):
        sim, tuner, _ = make()
        sim.drop = 1
        done = tuner.run("speed", {"percent": 90}, True)
        self.assertIn("Nothing was sent again", done["note"])
        self.assertEqual(sim.received, ["M220 S90"])


class Babystep(unittest.TestCase):
    def test_needs_arming_and_keeps_a_running_total(self):
        sim, tuner, clock = make()
        with self.assertRaises(ValueError):
            tuner.run("babystep", {"step": 0.02}, True)
        self.assertEqual(tuner.run("arm", {}, True)["confirm"], "arm")
        self.assertEqual(tuner.run("arm", {}, True, "arm")["armed"], 300)
        self.assertEqual(sim.received, [])
        for step in (0.02, 0.02, -0.005, 0.05):
            done = tuner.run("babystep", {"step": step}, True)
        self.assertEqual((done["z_total"], done["unsaved"], done["uncertain"]), (0.085, True, False))
        self.assertEqual(sim.received, ["M290 Z0.02", "M290 Z0.02", "M290 Z-0.005", "M290 Z0.05"])
        self.assertAlmostEqual(sim.babysteps, 0.085)
        self.assertAlmostEqual(sim.ram["probe_z"], 0.245)          # 0.16 plus the steps, in memory only
        self.assertEqual(sim.eeprom["probe_z"], 0.16)
        clock[0] += 301
        with self.assertRaises(ValueError):
            tuner.run("babystep", {"step": 0.02}, True)
        self.assertEqual(len(sim.received), 4)

    def test_only_the_listed_steps(self):
        sim, tuner, _ = make()
        tuner.run("arm", {}, False, "arm")
        for bad in (0.1, 2, 0.03, 0, "0.02", None, True, -0.06):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                tuner.run("babystep", {"step": bad}, False)
        self.assertEqual(sim.received, [])

    def test_a_lost_step_is_not_counted_and_not_resent(self):
        sim, tuner, _ = make()
        tuner.run("arm", {}, True, "arm")
        tuner.run("babystep", {"step": 0.02}, True)
        sim.drop = 1
        done = tuner.run("babystep", {"step": 0.02}, True)
        self.assertEqual((done["z_total"], done["uncertain"]), (0.02, True))
        self.assertIn("off by one step", done["note"])
        self.assertEqual(sim.received.count("M290 Z0.02"), 2)
        self.assertEqual(tuner.run("reset-total", {}, True)["z_total"], 0)

    def test_save_needs_its_own_confirmation_and_says_what_it_saves(self):
        sim, tuner, _ = make()
        tuner.run("arm", {}, False, "arm")
        tuner.run("babystep", {"step": 0.05}, False)
        first = tuner.run("save", {}, False)
        self.assertEqual(first["confirm"], "M500")
        self.assertIn("bed mesh", first["summary"])
        self.assertEqual(tuner.run("save", {}, False, "arm")["confirm"], "M500")
        self.assertEqual(sim.saves, 0)
        done = tuner.run("save", {}, False, "M500")
        self.assertEqual((done["unsaved"], sim.saves, sim.eeprom["probe_z"]), (False, 1, 0.21))

    def test_save_is_refused_during_a_print_or_unknown_state(self):
        for printing in (True, None):
            sim, tuner, _ = make()
            with self.assertRaises(ValueError):
                tuner.run("save", {}, printing, "M500")
            self.assertEqual(sim.received, [])
        with self.assertRaises(ValueError):
            make()[1].run("wiggle", {}, False)


class Route(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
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
        conn.request("POST", "/printer/tuning", json.dumps(dict(id=self.pid, **payload)),
                     {"Origin": "http://" + host, "X-Liberator": "slice"})
        res = conn.getresponse()
        body = res.read()
        return res.status, json.loads(body) if res.status == 200 else body.decode()

    def test_tuning_route(self):
        self.assertEqual(self.post(action="status")[1]["z_total"], 0)
        self.assertEqual(self.post(action="speed", percent=80)[1]["sent"], ["M220 S80"])
        self.assertEqual(self.post(action="speed", percent=400)[0], 400)
        self.assertEqual(self.post(action="babystep", step=0.02)[0], 400)
        self.assertEqual(self.post(action="arm", confirm="arm")[0], 200)
        self.assertEqual(self.post(action="babystep", step=-0.02)[1]["z_total"], -0.02)
        self.assertEqual(self.post(action="save")[1]["confirm"], "M500")
        self.assertEqual(self.sim.received, ["M220 S80", "M290 Z-0.02"])
        values = self.server.feed.request(self.server.feed.target, "read")["values"]
        self.assertEqual((values["speed_reported"], values["z_reported"]), (80, -2))


if __name__ == "__main__":
    unittest.main()
