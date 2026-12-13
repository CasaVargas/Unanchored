from http.client import HTTPConnection
import json
from pathlib import Path
import tempfile
from threading import Thread
import unittest

from experiments.console_lab import SimFeed
from experiments.printer_sim import Sim
from tools import live, motion, printer_link as link, slicer, transport

HOME = {"X": -1.0, "Y": 248.0, "Z": 0.0}


def make(model="m5", homing_reads=0):
    sim = Sim(model, shipped=True)
    sim.homing_reads = homing_reads
    wire = transport.Link(sim, model, "f" * 64)
    clock = [1000.0]
    return sim, motion.Motion(wire, pause=0, clock=lambda: clock[0]), clock


def home(mover):
    return mover.run("home", {}, False, 25.0, "G28")


def arm(mover):
    return mover.run("arm", {}, False, 25.0, "arm")


class Interlock(unittest.TestCase):
    def test_home_needs_confirmation_then_reads_the_position(self):
        sim, mover, _ = make()
        first = mover.run("home", {}, False, 25.0)
        self.assertEqual((first["confirm"], first["summary"], sim.received), ("G28", "Home all axes", []))
        self.assertEqual(mover.run("home", {}, False, 25.0, "yes")["confirm"], "G28")
        done = home(mover)
        self.assertEqual((done["homed"], done["position"], done["sent"]), (True, HOME, ["G28"]))
        self.assertEqual(sim.received, ["G28", "M114", "M114"])

    def test_home_warns_when_the_nozzle_is_hot_or_unknown(self):
        for nozzle in (200.0, None):
            sim, mover, _ = make()
            self.assertIn("purges 15 mm", mover.run("home", {}, False, nozzle)["summary"])

    def test_position_is_trusted_only_when_two_reads_agree(self):
        sim, mover, _ = make(homing_reads=3)
        done = home(mover)
        self.assertEqual(done["position"], HOME)
        self.assertEqual(sim.received.count("M114"), 5)        # three moving, then two that agree
        self.assertEqual(sim.received.count("G28"), 1)

    def test_no_steady_position_means_unknown(self):
        sim, mover, _ = make(homing_reads=99)
        done = home(mover)
        self.assertIsNone(done["position"])
        self.assertIn("home again", done["note"])
        self.assertEqual(sim.received.count("G28"), 1)
        arm(mover)
        with self.assertRaises(motion.Refused):
            mover.run("jog", {"axis": "X", "distance": 10}, False, 25.0)

    def test_jog_needs_arming_and_a_home(self):
        sim, mover, clock = make()
        with self.assertRaises(ValueError):
            mover.run("jog", {"axis": "X", "distance": 10}, False, 25.0)      # not armed
        self.assertEqual(mover.run("arm", {}, False, 25.0)["confirm"], "arm")
        self.assertEqual(arm(mover)["armed"], 300)
        with self.assertRaises(motion.Refused):
            mover.run("jog", {"axis": "X", "distance": 10}, False, 25.0)      # not homed
        self.assertEqual(sim.received, [])
        home(mover)
        done = mover.run("jog", {"axis": "X", "distance": 10}, False, 25.0)
        self.assertEqual((done["position"]["X"], sim.position["X"]), (9.0, 9.0))
        self.assertEqual(sim.received[-4:], ["G90", "G1 X9 F3000", "M114", "M114"])
        done = mover.run("jog", {"axis": "Z", "distance": 0.1}, False, 25.0)
        self.assertEqual((done["position"]["Z"], sim.received[-3]), (0.1, "G1 Z0.1 F600"))
        clock[0] += 301
        with self.assertRaises(ValueError):
            mover.run("jog", {"axis": "X", "distance": 1}, False, 25.0)       # arming ran out
        self.assertEqual(sim.position["X"], 9.0)

    def test_travel_limits_per_model(self):
        for model, axis, distance, edge in (("m5", "X", -1, -1.0), ("m5", "Y", 1, 248.0), ("m5", "Z", -0.1, 0.0),
                                            ("m5c", "X", -1, -15.0), ("m5c", "Y", 1, 232.5)):
            sim, mover, _ = make(model)
            home(mover)
            arm(mover)
            before = len(sim.received)
            with self.subTest(model=model, axis=axis), self.assertRaises(ValueError) as caught:
                mover.run("jog", {"axis": axis, "distance": distance}, False, 25.0)
            self.assertNotIsInstance(caught.exception, motion.Refused)
            self.assertIn("outside", str(caught.exception))
            self.assertEqual((len(sim.received), sim.position[axis]), (before, edge))
        sim, mover, _ = make()
        home(mover)
        arm(mover)
        for step in (50, 50, 50, 50):
            mover.run("jog", {"axis": "Z", "distance": step}, False, 25.0)
        mover.run("jog", {"axis": "Z", "distance": 50}, False, 25.0)
        with self.assertRaises(ValueError):
            mover.run("jog", {"axis": "Z", "distance": 0.1}, False, 25.0)
        self.assertEqual(sim.position["Z"], 250.0)

    def test_bad_jog_requests(self):
        sim, mover, _ = make()
        home(mover)
        arm(mover)
        before = len(sim.received)
        for body in ({"axis": "E", "distance": 1}, {"axis": "X", "distance": 5}, {"axis": "X", "distance": "10"},
                     {"axis": "X"}, {"axis": "X", "distance": True}, {"axis": "x", "distance": 1}):
            with self.subTest(body=body), self.assertRaises(ValueError):
                mover.run("jog", body, False, 25.0)
        with self.assertRaises(ValueError):
            mover.run("dance", {}, False, 25.0)
        self.assertEqual(len(sim.received), before)

    def test_all_motion_is_refused_while_printing_or_unknown(self):
        for printing in (True, None):
            sim, mover, _ = make()
            home(mover)
            arm(mover)
            before = list(sim.received)
            for action, body, confirm in (("home", {}, "G28"), ("arm", {}, "arm"), ("motors-off", {}, "M84"),
                                          ("jog", {"axis": "X", "distance": 1}, None)):
                with self.subTest(printing=printing, action=action), self.assertRaises(motion.Refused):
                    mover.run(action, body, printing, 25.0, confirm)
            self.assertEqual(sim.received, before)

    def test_motors_off_clears_the_home(self):
        sim, mover, _ = make()
        home(mover)
        arm(mover)
        self.assertEqual(mover.run("motors-off", {}, False, 25.0)["confirm"], "M84")
        done = mover.run("motors-off", {}, False, 25.0, "M84")
        self.assertEqual((done["homed"], done["position"]), (False, None))
        with self.assertRaises(motion.Refused):
            mover.run("jog", {"axis": "X", "distance": 1}, False, 25.0)

    def test_lost_reply_is_never_resent(self):
        sim, mover, _ = make()
        sim.drop = 1
        done = home(mover)
        self.assertIn("Nothing was sent again", done["note"])
        self.assertEqual(sim.received, ["G28"])
        self.assertIsNone(done["position"])
        home(mover)
        arm(mover)
        sim.drop = 1
        done = mover.run("jog", {"axis": "X", "distance": 10}, False, 25.0)      # G90 lost
        self.assertIn("The move was not sent", done["note"])
        self.assertEqual(sim.received.count("G90"), 1)
        self.assertFalse(any(line.startswith("G1") for line in sim.received))
        self.assertIsNone(done["position"])

    def test_one_move_at_a_time(self):
        sim, mover, _ = make()
        mover.lock.acquire()
        with self.assertRaises(motion.Refused):
            home(mover)
        self.assertEqual(mover.run("status", {})["homed"], False)
        self.assertEqual(sim.received, [])


class Route(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        db = link.setup.Registry(Path(tmp.name), lambda host: "fixture")
        ticket = db.action("check", {"ip": "192.168.1.10"})
        self.pid = db.action("save", dict(ticket=ticket["ticket"], name="Test"))["printers"][0]["id"]
        server = slicer.ThreadingHTTPServer(("127.0.0.1", 0), slicer.Handler)
        server.registry, server.verified, server.job, server.motion_pause = db, None, None, 0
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
        conn.request("POST", "/printer/motion", json.dumps(dict(id=self.pid, **payload)),
                     {"Origin": "http://" + host, "X-Liberator": "slice"})
        res = conn.getresponse()
        body = res.read()
        return res.status, json.loads(body) if res.status == 200 else body.decode()

    def test_idle_printer_homes_and_jogs(self):
        self.assertEqual(self.post(action="status")[1], {"homed": False, "position": None, "armed": 0})
        status, first = self.post(action="home")                # asks the printer for its state first
        self.assertEqual((status, first["confirm"]), (200, "G28"))
        status, done = self.post(action="home", confirm="G28")
        self.assertEqual((status, done["position"]), (200, HOME))
        self.assertEqual(self.post(action="jog", axis="X", distance=10)[0], 400)      # not armed
        self.assertIn(self.post(action="arm", confirm="arm")[1]["armed"], (299, 300))
        status, done = self.post(action="jog", axis="X", distance=10)
        self.assertEqual((status, done["position"]["X"]), (200, 9.0))
        status, message = self.post(action="jog", axis="X", distance=-50)
        self.assertEqual(status, 400)
        self.assertIn("outside", message)

    def test_printing_gives_409_and_sends_nothing(self):
        self.sim.start_job()
        for payload in (dict(action="home", confirm="G28"), dict(action="arm", confirm="arm"),
                        dict(action="jog", axis="X", distance=1)):
            self.assertEqual(self.post(**payload)[0], 409)
        self.assertEqual(self.sim.received, [])


if __name__ == "__main__":
    unittest.main()
