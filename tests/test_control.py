from http.client import HTTPConnection
import json
from pathlib import Path
import tempfile
from threading import Thread
import unittest
from unittest.mock import patch

from experiments.console_lab import SimFeed
from experiments.printer_sim import Sim
from tools import control, live, printer_link as link, slicer, telemetry, transport


def make(test, model="m5", **options):
    sim = Sim(model, **options)
    wire = transport.Link(sim, model, "f" * 64)
    tmp = tempfile.TemporaryDirectory()
    test.addCleanup(tmp.cleanup)
    return sim, control.Control(wire, Path(tmp.name) / "presets.json")


class Heat(unittest.TestCase):
    def test_heating_needs_a_confirmation_bound_to_the_lines(self):
        sim, desk = make(self)
        first = desk.run("nozzle", {"target": 200}, printing=False)
        self.assertEqual((first["confirm"], first["sent"]), ("M104 S200", []))
        self.assertEqual(first["summary"], "Heat the nozzle to 200 °C")
        self.assertEqual(desk.run("nozzle", {"target": 200}, False, "M104 S210")["sent"], [])
        self.assertEqual(desk.run("nozzle", {"target": 200}, False, "yes")["sent"], [])
        self.assertEqual(sim.received, [])
        done = desk.run("nozzle", {"target": 200}, False, "M104 S200")
        self.assertEqual(done["sent"], [{"line": "M104 S200", "acknowledged": True}])
        self.assertEqual((sim.received, sim.temps["nozzle"][1]), (["M104 S200"], 200))

    def test_limits_per_model_are_refused_before_sending(self):
        for model, nozzle, bed in (("m5", 260, 100), ("m5c", 300, 115)):
            sim, desk = make(self, model)
            for action, top in (("nozzle", nozzle), ("bed", bed)):
                for bad in (top + 1, -1, 999, 200.5, "200", None, True):
                    with self.subTest(model=model, action=action, bad=bad), self.assertRaises(ValueError):
                        desk.run(action, {"target": bad}, False, "anything")
                line = ("M104 S" if action == "nozzle" else "M140 S") + str(top)
                self.assertEqual(len(desk.run(action, {"target": top}, False, line)["sent"]), 1)
            self.assertEqual(len(sim.received), 2)
            self.assertEqual((sim.temps["nozzle"][1], sim.temps["bed"][1]), (nozzle, bed))

    def test_cooling_fan_and_cooldown_need_no_confirmation(self):
        sim, desk = make(self)
        sim.temps["nozzle"][1], sim.temps["bed"][1], sim.fan = 200, 60, 255
        self.assertEqual(desk.run("fan", {"percent": 50}, None)["sent"][0]["line"], "M106 S128")
        self.assertEqual(sim.fan, 128)
        self.assertEqual(desk.run("nozzle", {"target": 0}, None)["sent"][0]["line"], "M104 S0")
        done = desk.run("cooldown", {}, None)
        self.assertEqual([row["line"] for row in done["sent"]], ["M104 S0", "M140 S0", "M106 S0"])
        self.assertEqual((sim.temps["nozzle"][1], sim.temps["bed"][1], sim.fan), (0, 0, 0))
        for bad in (101, -1, 50.5, None):
            with self.assertRaises(ValueError):
                desk.run("fan", {"percent": bad}, None)
        with self.assertRaises(ValueError):
            desk.run("explode", {}, None)

    def test_works_while_printing_or_unknown(self):
        for printing in (True, None):
            sim, desk = make(self)
            self.assertEqual(desk.run("bed", {"target": 60}, printing)["confirm"], "M140 S60")
            self.assertEqual(len(desk.run("bed", {"target": 60}, printing, "M140 S60")["sent"]), 1)

    def test_a_lost_reply_stops_the_rest_and_is_not_resent(self):
        sim, desk = make(self)
        control.save_preset("Test", 210, 65, path=desk.path)
        sim.drop = 1
        done = desk.run("preset", {"name": "Test"}, False, "M140 S65; M104 S210")
        self.assertEqual(done["sent"], [{"line": "M140 S65", "acknowledged": False}])
        self.assertIn("Nothing was sent again", done["stopped"])
        self.assertEqual(sim.received, ["M140 S65"])
        self.assertEqual(sim.temps["nozzle"][1], 0)

    def test_replies_shaped_like_the_real_m5_count_as_acknowledged(self):
        sim, desk = make(self, shipped=True)
        done = desk.run("nozzle", {"target": 200}, False, "M104 S200")
        self.assertEqual(done["sent"], [{"line": "M104 S200", "acknowledged": True}])
        self.assertTrue(transport.finished("ok\n\n+ringbuf:1,328,0\n"))
        captured = "ok\n\n+ringbuf:1,328,0\nDeal M104\n\n"          # from one real M5
        self.assertTrue(transport.acknowledged(captured))
        self.assertFalse(transport.finished(captured))
        self.assertFalse(transport.acknowledged("Unknown com"))
        self.assertFalse(transport.finished(""))


class Presets(unittest.TestCase):
    def test_defaults_then_saved_file(self):
        sim, desk = make(self)
        self.assertEqual(sorted(control.presets(desk.path)), ["PETG", "PLA"])
        first = desk.run("preset", {"name": "PLA"}, False)
        self.assertEqual(first["confirm"], "M140 S60; M104 S200")
        desk.run("preset", {"name": "PLA"}, False, first["confirm"])
        self.assertEqual(sim.received, ["M140 S60", "M104 S200"])
        control.save_preset("ABS box", 250, 100, path=desk.path)
        self.assertEqual(json.loads(desk.path.read_text())["ABS box"], {"nozzle": 250, "bed": 100})
        self.assertIn("PLA", control.presets(desk.path))
        control.delete_preset("PLA", path=desk.path)
        with self.assertRaises(ValueError):
            desk.run("preset", {"name": "PLA"}, False)
        with self.assertRaises(ValueError):
            control.delete_preset("PLA", path=desk.path)

    def test_bad_presets_are_refused(self):
        sim, desk = make(self)
        for name, nozzle, bed in (("", 200, 60), ("../x", 200, 60), ("x" * 25, 200, 60), ("Hot", 261, 60),
                                  ("Hot", 200, 101), ("Hot", "200", 60), ("Hot", 0, 0), (5, 200, 60)):
            with self.subTest(name=name, nozzle=nozzle, bed=bed), self.assertRaises(ValueError):
                control.save_preset(name, nozzle, bed, path=desk.path)
        self.assertFalse(desk.path.exists())
        control.save_preset("M5C hot", 300, 115, "m5c", desk.path)
        with self.assertRaises(ValueError):                    # too hot for an M5, checked again at send
            desk.run("preset", {"name": "M5C hot"}, False, "M140 S115; M104 S300")
        self.assertEqual(sim.received, [])
        desk.path.write_text("{broken")
        with self.assertRaises(ValueError):
            control.presets(desk.path)


class Targets(unittest.TestCase):
    def test_target_temperatures_are_read_from_notices(self):
        readings = telemetry.Readings.__new__(telemetry.Readings)
        codec = unittest.mock.Mock()
        codec.MqttPktType.Single = 1
        events = [{"commandType": 1003, "currentTemp": 2147, "targetTemp": 20000},
                  {"commandType": 1004, "currentTemp": 2266, "targetTemp": 0},
                  {"commandType": 1003, "currentTemp": 2150, "targetTemp": 99999}]
        codec.MqttMsg.parse.return_value = (unittest.mock.Mock(m5=2, packet_type=1, data=json.dumps(events)), b"")
        readings.__init__("topic", bytes(16), codec)
        message = unittest.mock.Mock(topic="topic", retain=False, dup=False, payload=bytes(100))
        self.assertEqual(readings.accept(message),
                         {"nozzle_c": 21.5, "nozzle_target_c": 200.0, "bed_c": 22.66, "bed_target_c": 0.0})


class Route(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        db = link.setup.Registry(Path(tmp.name), lambda host: "fixture")
        ticket = db.action("check", {"ip": "192.168.1.10"})
        self.pid = db.action("save", dict(ticket=ticket["ticket"], name="Test"))["printers"][0]["id"]
        server = slicer.ThreadingHTTPServer(("127.0.0.1", 0), slicer.Handler)
        server.registry, server.verified, server.job = db, None, None
        server.feed = live.Feed()
        self.server, self.sim = server, Sim(shipped=True)
        patcher = patch.object(control, "PRESETS", Path(tmp.name) / "presets.json")
        patcher.start()
        self.addCleanup(patcher.stop)
        Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

    def post(self, **payload):
        host = f"127.0.0.1:{self.server.server_port}"
        conn = HTTPConnection(host, timeout=5)
        self.addCleanup(conn.close)
        conn.request("POST", "/printer/control", json.dumps(dict(id=self.pid, **payload)),
                     {"Origin": "http://" + host, "X-Liberator": "slice"})
        res = conn.getresponse()
        body = res.read()
        return res.status, json.loads(body) if res.status == 200 else body.decode()

    def test_control_route(self):
        self.assertEqual(self.post(action="cooldown")[0], 400)            # no monitor yet
        feed = SimFeed(self.sim).start(link.target(self.server.registry, self.pid))
        feed.settle = 0.05
        self.server.feed = feed
        status, first = self.post(action="bed", target=60)
        self.assertEqual((status, first["confirm"], self.sim.received), (200, "M140 S60", []))
        status, done = self.post(action="bed", target=60, confirm="M140 S60")
        self.assertEqual((status, done["sent"]), (200, [{"line": "M140 S60", "acknowledged": True}]))
        status, message = self.post(action="bed", target=101, confirm="M140 S101")
        self.assertEqual(status, 400)
        self.assertIn("0 to 100", message)
        self.assertEqual(self.post(action="save-preset", name="Mine", nozzle=215, bed=55)[1]["presets"]["Mine"],
                         {"nozzle": 215, "bed": 55})
        self.assertEqual(sorted(self.post(action="presets")[1]["presets"]), ["Mine", "PETG", "PLA"])
        self.assertEqual(self.post(action="cooldown")[1]["lines"], 3)
        self.assertEqual(self.sim.received, ["M140 S60", "M104 S0", "M140 S0", "M106 S0"])


if __name__ == "__main__":
    unittest.main()
