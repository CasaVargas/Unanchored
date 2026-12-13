from http.client import HTTPConnection
import json
from pathlib import Path
import tempfile
from threading import Thread
import time
import unittest
from unittest.mock import patch

from experiments.console_lab import SERIAL, SimFeed
from experiments.printer_sim import Sim
from tools import broker, console, live, printer_link as link, slicer, transport


def make(sim, source="local"):
    wire = transport.Link(sim, sim.model, "f" * 64)
    return console.Console(wire, source, (SERIAL, "192.168.1.10"))


def feed_for(sim, target):
    """A real Feed whose MQTT client is the simulator."""
    feed = SimFeed(sim).start(target)
    feed.settle = 0.05
    return feed


class ReadOnly(unittest.TestCase):
    def test_only_the_five_reads_are_sent(self):
        sim = Sim()
        desk = make(sim)
        for line in console.READS:
            result = desk.ask(line.lower() + " ; comment", printing=False)
            self.assertTrue(result["sent"] and result["complete"], line)
        self.assertEqual(sim.received, list(console.READS))
        for line in ("M104 S200", "G28", "M500", "M502", "M851 Z-0.1", "M105 S1", "M503", "M420 V", "M997",
                     "M106 S255", "M220 S50", "^2004", "M114 #M2004", "M105\nM104 S200", "", "hello", "M2030"):
            result = desk.ask(line, printing=False)
            self.assertFalse(result["sent"], line)
            self.assertTrue(result["refused"], line)
        self.assertEqual(len(sim.received), 5)
        self.assertEqual((sim.temps["nozzle"][1], sim.saves, sim.hidden), (0.0, 0, []))

    def test_reads_work_in_any_print_state(self):
        sim = Sim()
        desk = make(sim)
        for printing in (None, True, False):
            self.assertTrue(desk.ask("M105", printing)["sent"])

    def test_lost_and_cut_replies_are_reported_not_resent(self):
        sim = Sim(reply_limit=40)
        desk = make(sim)
        cut = desk.ask("M115", False)
        self.assertFalse(cut["complete"])
        self.assertIn("probably cut", cut["note"])
        sim.drop = 1
        lost = desk.ask("M114", False)
        self.assertEqual((lost["sent"], lost["reply"]), (True, ""))
        self.assertIn("Not sent again", lost["note"])
        self.assertEqual(sim.received, ["M115", "M114"])

    def test_replies_shaped_like_the_real_m5(self):
        sim = Sim(shipped=True)
        desk = make(sim)
        where = desk.ask("M114", False)
        self.assertEqual((where["complete"], where["reply"]),
                         (True, "X:0.00 Y:0.00 Z:0.00 E:0.00 Count X:0 Y:0 Z:0\nok"))
        self.assertIn("+ringbuf", where["raw"])
        self.assertEqual(len(where["raw"]), 64)
        temps = desk.ask("M105", False)
        self.assertEqual((temps["complete"], temps["reply"]), (False, "ok T:21.00 "))
        offset = desk.ask("M851", False)
        self.assertEqual((offset["complete"], offset["reply"]), (False, "Probe Offse"))
        self.assertIn("Unknown com", desk.ask("M115", False)["reply"])
        wire = desk.link
        wire.believe(printing=False)
        wire.gcode("G28", confirmed=True)
        # The real M5 only acknowledges a home. The position is unknown until M114 reports it.
        self.assertEqual((wire.homed, wire.state.position), (True, {}))
        with self.assertRaises(transport.Blocked):
            wire.gcode("G1 X10", confirmed=True)
        wire.gcode("M114")
        self.assertEqual(wire.state.position, {"X": 117.0, "Y": 117.0, "Z": 2.0})

    def test_real_captured_replies(self):
        position = "X:-1.00 Y:248.00 Z:-0.02 E:0.00 Count X:-128 Y:31744 Z:0\nok\n\n+ri"
        self.assertTrue(transport.finished(position))
        self.assertEqual(transport.clean(position).splitlines()[-1], "ok")
        for cut in ("ok\n\n+ringbuf:1,328,0\nok T:21.99 ", "ok\n\n+ringbuf:1,328,0\necho:M851-O",
                    "ok\n\n+ringbuf:0,328,1\nUnknown com"):
            self.assertFalse(transport.finished(cut))
            self.assertNotIn("ringbuf", transport.clean(cut))

    def test_identifiers_are_removed(self):
        text = console.scrub(f"FIRMWARE_NAME:Marlin UUID:cede2a2f-41a2 SN={SERIAL} at 192.168.1.10 {SERIAL}",
                             (SERIAL, "192.168.1.10"))
        self.assertNotIn(SERIAL, text)
        self.assertNotIn("cede2a2f", text)
        self.assertNotIn("192.168.1.10", text)
        self.assertIn("FIRMWARE_NAME:Marlin", text)

    def test_probe_writes_a_report_without_identifiers(self):
        sim = Sim()
        with tempfile.TemporaryDirectory() as tmp:
            report = make(sim, "vendor").probe(False, tmp)
            files = list(Path(tmp).iterdir())
            self.assertEqual(len(files), 1)
            saved = files[0].read_text()
        self.assertEqual((report["asked"], report["answered"], report["complete"]), (5, 5, 5))
        self.assertEqual(sim.received, list(console.READS))
        self.assertIn("vendor", files[0].name)
        for secret in (SERIAL, "192.168.1.10", "f" * 64):
            self.assertNotIn(secret, saved)
        self.assertIn("V8111_V3.0.75", saved)


class OverMqtt(unittest.TestCase):
    def test_one_publish_per_line_and_split_replies_are_joined(self):
        sim = Sim()
        target = ("192.168.1.10", "fixture")
        feed = feed_for(sim, target)
        text = feed.gcode(target, "M115", timeout=2)
        self.assertTrue(text.endswith("ok"))
        self.assertIn("FIRMWARE_NAME", text)
        self.assertEqual(json.loads(feed.packet.call_args.args[1]),
                         {"commandType": 1043, "cmdData": "M115", "cmdLen": 4})
        self.assertEqual(feed.client.publish.call_args.args[0], f"/device/maker/{SERIAL}/command")
        self.assertEqual(feed.client.publish.call_count, 1)

    def test_no_reply_times_out_once(self):
        sim = Sim()
        target = ("192.168.1.10", "fixture")
        feed = feed_for(sim, target)
        sim.drop = 1
        with self.assertRaises(TimeoutError):
            feed.gcode(target, "M105", timeout=0.1)
        self.assertEqual(feed.client.publish.call_count, 1)
        with self.assertRaises(ValueError):
            feed.gcode(("192.168.1.10", "other"), "M105")
        feed.until = 0
        with self.assertRaises(ValueError):
            feed.gcode(target, "M105")
        self.assertEqual(feed.client.publish.call_count, 1)

    def test_other_messages_are_not_replies(self):
        feed = live.Feed()
        feed.hear([{"commandType": 1003, "currentTemp": 2100}, {"commandType": 1043, "resData": 5}, "x"])
        self.assertEqual(feed.replies, [])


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
        self.server, self.sim = server, Sim()
        self.reports = Path(tmp.name) / "reports"
        patcher = patch.object(console, "REPORTS", self.reports)
        patcher.start()
        self.addCleanup(patcher.stop)
        Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

    def post(self, op, **payload):
        host = f"127.0.0.1:{self.server.server_port}"
        conn = HTTPConnection(host, timeout=5)
        self.addCleanup(conn.close)
        conn.request("POST", "/printer/" + op, json.dumps(dict(id=self.pid, **payload)),
                     {"Origin": "http://" + host, "X-Liberator": "slice"})
        res = conn.getresponse()
        body = res.read()
        return res.status, json.loads(body) if res.status == 200 else body.decode()

    def test_console_needs_the_monitor_then_sends_reads_only(self):
        self.assertEqual(self.post("console", line="M105")[0], 400)
        self.server.feed = feed_for(self.sim, link.target(self.server.registry, self.pid))
        status, result = self.post("console", line="m105")
        self.assertEqual((status, result["sent"], result["complete"]), (200, True, True))
        self.assertIn("T:21.00", result["reply"])
        status, result = self.post("console", line="M104 S200")
        self.assertEqual((status, result["sent"]), (200, False))
        self.assertEqual(self.post("console", line=5)[0], 400)
        self.assertEqual(self.post("console", line="M105 " + "x" * 90)[0], 400)
        self.assertEqual(self.sim.received, ["M105"])

    def test_probe_needs_confirmation_and_saves_a_report(self):
        self.server.feed = feed_for(self.sim, link.target(self.server.registry, self.pid))
        self.assertEqual(self.post("probe")[0], 400)
        self.assertEqual(self.sim.received, [])
        status, report = self.post("probe", confirm="probe")
        self.assertEqual((status, report["answered"], report["broker"]), (200, 5, "local"))
        saved = next(self.reports.iterdir()).read_text()
        self.assertNotIn(SERIAL, saved)
        self.assertNotIn("192.168.1.10", saved)
        self.assertNotIn("fixture", saved)


class BrokerRules(unittest.TestCase):
    def test_reply_topics_are_open_for_one_serial_only(self):
        app, printer = broker.acls(SERIAL)
        self.assertIn(f"topic read /phone/maker/{SERIAL}/notice", app.splitlines())
        self.assertIn(f"topic read /phone/maker/{SERIAL}/command/reply", app.splitlines())
        self.assertIn(f"topic write /device/maker/{SERIAL}/command", app.splitlines())
        self.assertIn(f"pattern write /phone/maker/{SERIAL}/command/reply", printer.splitlines())
        self.assertIn(f"pattern write /phone/maker/{SERIAL}/notice", printer.splitlines())
        self.assertNotIn("topic ", printer)          # plain topic rules skip a named printer login
        self.assertNotIn("%", printer)
        self.assertNotIn("#", app + printer)
        self.assertNotIn("+", app + printer)
        self.assertTrue(app.startswith("user liberator\n"))


if __name__ == "__main__":
    unittest.main()
