from http.client import HTTPConnection
import json
from pathlib import Path
import tempfile
from threading import Thread
import unittest

from experiments.console_lab import SimFeed
from experiments.printer_sim import Sim
from tools import levelling, motion, printer_link as link, slicer, telemetry, transport


def make():
    sim = Sim(shipped=True)
    clock = [1000.0]
    return sim, levelling.Levelling(transport.Link(sim, "m5", "f" * 64), clock=lambda: clock[0]), clock


class Start(unittest.TestCase):
    def test_needs_confirmation_and_says_what_it_overwrites(self):
        sim, lev, _ = make()
        first = lev.run("start", {}, False)
        self.assertEqual(first["confirm"], "level")
        for phrase in ("saved over the old one", "cannot stop it", "heats"):
            self.assertIn(phrase, first["summary"])
        self.assertEqual(lev.run("start", {}, False, "yes")["confirm"], "level")
        self.assertEqual((sim.commands, sim.saves), ([], 0))
        done = lev.run("start", {}, False, "level")
        self.assertEqual((sim.commands, sim.saves, done["running"]), ([(1007, {"value": 0})], 1, True))
        self.assertEqual(sim.received, [])                      # never raw G29

    def test_refused_while_printing_or_unknown(self):
        for printing in (True, None):
            sim, lev, _ = make()
            with self.subTest(printing=printing), self.assertRaises(motion.Refused):
                lev.run("start", {}, printing, "level")
            self.assertEqual(sim.commands, [])

    def test_never_sent_twice(self):
        sim, lev, clock = make()
        lev.run("start", {}, False, "level")
        with self.assertRaises(motion.Refused):
            lev.run("start", {}, False, "level")
        clock[0] += 200                                         # silent printer
        status = lev.run("status", {})
        self.assertIn("Nothing was sent again", status["note"])
        self.assertEqual((status["running"], len(sim.commands)), (True, 1))
        with self.assertRaises(motion.Refused):
            lev.run("start", {"level_point": 12}, False, "level")
        self.assertEqual(len(sim.commands), 1)

    def test_progress_and_finish(self):
        sim, lev, clock = make()
        lev.run("start", {"level_point": 50}, False, "level")   # 50 left over from an earlier run
        self.assertEqual(lev.run("status", {"level_point": 50})["running"], True)
        clock[0] += 60
        mid = lev.run("status", {"level_point": 7})
        self.assertEqual((mid["point"], mid["running"], mid["done"], mid["seconds"]), (7, True, False, 60))
        end = lev.run("status", {"level_point": 50, "levelled": True})
        self.assertEqual((end["point"], end["running"], end["done"], end["levelled"]), (50, False, True, True))
        self.assertEqual(lev.run("start", {"level_point": 50}, False)["confirm"], "level")   # may run again

    def test_silent_run_stops_blocking_after_the_limit_or_a_dismiss(self):
        sim, lev, clock = make()
        lev.run("start", {}, False, "level")
        self.assertTrue(lev.running({}))
        self.assertFalse(lev.run("dismiss", {})["running"])
        lev.run("start", {}, False, "level")
        clock[0] += levelling.ASSUME_OVER + 1
        self.assertFalse(lev.running({}))
        with self.assertRaises(ValueError):
            lev.run("mesh", {}, False)

    def test_backend_sends_only_levelling_and_print_control(self):
        for kind in (1026, 1009, 1043, 1000):
            with self.subTest(kind=kind), self.assertRaises(PermissionError):
                levelling.Backend(None, None).command(kind, {"value": 0})


class Notices(unittest.TestCase):
    def test_progress_and_levelled_flag_are_read(self):
        codec = type("Codec", (), {})()
        packet = type("Packet", (), {"m5": 2, "packet_type": "single", "data": json.dumps(
            [{"commandType": 1007, "value": 12}, {"commandType": 1072, "isLeveled": 1},
             {"commandType": 1007, "value": 99}, {"commandType": 1072, "isLeveled": "yes"}])})
        codec.MqttMsg = type("Msg", (), {"parse": staticmethod(lambda payload, key: (packet, b""))})
        codec.MqttPktType = type("Kind", (), {"Single": "single"})
        readings = telemetry.Readings("t", b"k", codec)
        message = type("Message", (), {"topic": "t", "retain": False, "dup": False, "payload": bytes(100)})
        self.assertEqual(readings.accept(message), {"level_point": 12, "levelled": True})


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

    def post(self, path="levelling", **payload):
        host = f"127.0.0.1:{self.server.server_port}"
        conn = HTTPConnection(host, timeout=10)
        self.addCleanup(conn.close)
        conn.request("POST", "/printer/" + path, json.dumps(dict(id=self.pid, **payload)),
                     {"Origin": "http://" + host, "X-Liberator": "slice"})
        res = conn.getresponse()
        body = res.read()
        return res.status, json.loads(body) if res.status == 200 else body.decode()

    def test_start_blocks_other_controls_until_it_finishes(self):
        self.server.feed.level_rate = 0.001                    # stays at point 0
        self.assertEqual(self.post(action="status")[1]["running"], False)
        self.assertEqual(self.post(action="start")[1]["confirm"], "level")
        status, started = self.post(action="start", confirm="level")
        self.assertEqual((status, started["running"], self.sim.commands), (200, True, [(1007, {"value": 0})]))
        self.assertEqual(self.post(action="start", confirm="level")[0], 409)
        for path, payload in (("motion", dict(action="home", confirm="G28")),
                              ("control", dict(action="nozzle", target=200)),
                              ("tuning", dict(action="speed", percent=90))):
            status, message = self.post(path, **payload)
            self.assertEqual((status, message), (409, "Levelling is running. Nothing was sent."))
        self.assertEqual((self.sim.received, len(self.sim.commands)), ([], 1))
        self.assertEqual(self.post("control", action="presets")[0], 200)
        self.server.feed.level_rate = None                     # all 50 points reported
        done = self.post(action="status")[1]
        self.assertEqual((done["done"], done["point"], done["running"]), (True, 50, False))
        self.assertEqual(self.post("tuning", action="speed", percent=90)[0], 200)

    def test_printing_gives_409(self):
        self.sim.start_job()
        self.assertEqual(self.post(action="start", confirm="level")[0], 409)
        self.assertEqual(self.sim.commands, [])


if __name__ == "__main__":
    unittest.main()
