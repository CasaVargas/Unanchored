from http.client import HTTPConnection
import json
from pathlib import Path
import tempfile
from threading import Thread
import unittest

from experiments.console_lab import SimFeed
from experiments.printer_sim import Sim
from tools import motion, printer_link as link, slicer, stored, transport

BENCHY = "/usr/data/local/model/Benchy_PLA.gcode"
USB = "/tmp/udisk/Bracket.gcode"


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


def make(**kwargs):
    sim, clock = Sim(shipped=True, **kwargs), Clock()
    return sim, clock, stored.Stored(transport.Link(sim, "m5", "f" * 64), clock)


def kinds(sim):
    return [(kind, data.get("value"), data.get("filePath")) for kind, data in sim.commands]


class Listing(unittest.TestCase):
    def test_lists_each_storage_once(self):
        sim, clock, files = make()
        got = files.run("list", {"source": "onboard"}, printing=True)          # a read: allowed during a print
        self.assertEqual([f["name"] for f in got["lists"]["onboard"]["files"]], ["Benchy_PLA.gcode", "Clip.gcode"])
        self.assertEqual(got["lists"]["onboard"]["files"][0],
                         {"name": "Benchy_PLA.gcode", "path": BENCHY, "source": "onboard", "timestamp": 1796000000})
        got = files.run("list", {"source": "usb"})
        self.assertEqual([f["path"] for f in got["lists"]["usb"]["files"]], [USB])
        self.assertEqual(kinds(sim), [(1009, 1, None), (1009, 0, None)])
        for source in (None, "sd", 1):
            with self.assertRaises(ValueError):
                files.run("list", {"source": source})
        with self.assertRaises(ValueError):
            files.run("delete", {"path": BENCHY})
        self.assertEqual(len(sim.commands), 2)

    def test_no_answer_is_reported_and_not_asked_again(self):
        sim, clock, files = make()
        files.run("list", {"source": "onboard"})
        sim.files_silent = True
        got = files.run("list", {"source": "onboard"})
        self.assertIn("did not answer", got["note"])
        self.assertNotIn("onboard", got["lists"])                              # the old list is not kept as current
        self.assertEqual(len(sim.commands), 2)

    def test_bad_entries_are_dropped(self):
        good = {"name": "A.gcode", "path": "/usr/data/local/model/A.gcode", "timestamp": 5}
        entries = [good, dict(good), {"name": "x"}, {"path": "relative.gcode"}, {"path": "/a\nb.gcode"}, "text", None,
                   {"path": "/" + "a" * 300}, {"name": 7, "path": "/tmp/udisk/B.gcode", "timestamp": "soon"}]
        self.assertEqual(stored.clean(entries, "usb"),
                         [dict(good, source="usb"),
                          {"name": "B.gcode", "path": "/tmp/udisk/B.gcode", "source": "usb", "timestamp": None}])
        self.assertEqual(stored.clean({"fileLists": []}, "usb"), [])
        many = [{"path": f"/tmp/udisk/{n}.gcode"} for n in range(500)]
        self.assertEqual(len(stored.clean(many, "usb")), stored.MAX_FILES)


class Start(unittest.TestCase):
    def test_select_then_start_once(self):
        sim, clock, files = make()
        files.run("list", {"source": "onboard"})
        got = files.run("print", {"path": BENCHY, "confirm": "PRINT"}, printing=False)
        self.assertEqual((got["started"], got["sent"]), (True, ["select", "start"]))
        self.assertIn("sent once", got["note"])
        self.assertEqual(kinds(sim), [(1009, 1, None), (1010, None, BENCHY), (1008, 1, BENCHY)])
        self.assertEqual((sim.job, sim.printing_file), (1, BENCHY))
        self.assertIsNone(files.link.state.printing)                           # unknown until the printer reports

    def test_refusals_send_nothing(self):
        sim, clock, files = make()
        with self.assertRaises(ValueError):                                    # never listed
            files.run("print", {"path": BENCHY, "confirm": "PRINT"}, printing=False)
        files.run("list", {"source": "onboard"})
        for body in ({"path": BENCHY}, {"path": BENCHY, "confirm": "print"}, {"path": BENCHY, "confirm": "yes"},
                     {"path": USB, "confirm": "PRINT"}, {"path": "/usr/data/local/model/Other.gcode", "confirm": "PRINT"},
                     {"path": None, "confirm": "PRINT"}, {"path": [BENCHY], "confirm": "PRINT"}):
            with self.subTest(body=body), self.assertRaises(ValueError):
                files.run("print", body, printing=False)
        for printing in (True, None):
            with self.subTest(printing=printing), self.assertRaises(motion.Refused):
                files.run("print", {"path": BENCHY, "confirm": "PRINT"}, printing=printing)
        with self.assertRaises(motion.Refused):
            files.run("print", {"path": BENCHY, "confirm": "PRINT"}, printing=False, levelling=True)
        clock.now += stored.LIST_AGE + 1
        with self.assertRaises(ValueError):                                    # the listing is too old
            files.run("print", {"path": BENCHY, "confirm": "PRINT"}, printing=False)
        self.assertEqual((kinds(sim), sim.job), ([(1009, 1, None)], 0))

    def test_no_notice_means_no_start(self):
        for kwargs in ({"select_silent": True}, {"select_answers": "/usr/data/local/model/Clip.gcode"}):
            sim, clock, files = make()
            for name, value in kwargs.items():
                setattr(sim, name, value)
            files.run("list", {"source": "onboard"})
            got = files.run("print", {"path": BENCHY, "confirm": "PRINT"}, printing=False)
            with self.subTest(kwargs=kwargs):
                self.assertEqual((got["started"], got["sent"]), (False, ["select"]))
                self.assertIn("Start was not sent", got["note"])
                self.assertEqual((kinds(sim)[1:], sim.job), ([(1010, None, BENCHY)], 0))

    def test_the_link_refuses_start_without_a_file_or_an_idle_printer(self):
        sim, clock, files = make()
        files.link.believe(printing=False)
        with self.assertRaises(transport.Blocked):
            files.link.command(1008, {"value": 1}, confirmed=True)
        with self.assertRaises(transport.NeedsConfirmation):
            files.link.command(1008, {"value": 1, "filePath": BENCHY})
        with self.assertRaises(transport.NeedsConfirmation):
            files.link.command(1010, {"filePath": BENCHY})
        files.link.believe(printing=None)
        for kind, data in ((1010, {"filePath": BENCHY}), (1008, {"value": 1, "filePath": BENCHY})):
            with self.assertRaises(transport.Blocked):
                files.link.command(kind, data, confirmed=True)
        self.assertEqual(sim.commands, [])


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
        server.feed.settle, server.feed.patience = 0.02, 0.2
        self.server = server
        Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

    def post(self, **payload):
        host = f"127.0.0.1:{self.server.server_port}"
        conn = HTTPConnection(host, timeout=10)
        self.addCleanup(conn.close)
        conn.request("POST", "/printer/files", json.dumps(dict(id=self.pid, **payload)),
                     {"Origin": "http://" + host, "X-Liberator": "slice"})
        res = conn.getresponse()
        body = res.read()
        return res.status, json.loads(body) if res.status == 200 else body.decode()

    def sent(self):
        return [json.loads(call.args[1]) for call in self.server.feed.packet.call_args_list]

    def test_list_then_print_over_http(self):
        status, got = self.post(action="list", source="onboard")
        self.assertEqual((status, len(got["lists"]["onboard"]["files"])), (200, 2))
        self.assertEqual(self.post(action="print", path=BENCHY)[0], 400)
        self.assertEqual(self.sim.job, 0)
        status, got = self.post(action="print", path=BENCHY, confirm="PRINT")
        self.assertEqual((status, got["started"], self.sim.job, self.sim.printing_file), (200, True, 1, BENCHY))
        packets = [p for p in self.sent() if p["commandType"] != 1027]
        self.assertEqual(packets, [{"commandType": 1009, "value": 1},
                                   {"commandType": 1010, "filePath": BENCHY, "type": 0},
                                   {"commandType": 1008, "value": 1, "printMode": 1, "filePath": BENCHY}])
        status, text = self.post(action="print", path=BENCHY, confirm="PRINT")     # now printing
        self.assertEqual((status, len([p for p in self.sent() if p["commandType"] != 1027])), (409, 3))

    def test_silent_printer_over_http(self):
        self.post(action="list", source="usb")
        self.sim.select_silent = True
        status, got = self.post(action="print", path=USB, confirm="PRINT")
        self.assertEqual((status, got["started"], self.sim.job), (200, False, 0))
        self.assertEqual([p["commandType"] for p in self.sent() if p["commandType"] != 1027], [1009, 1010])
        self.sim.files_silent = True
        status, got = self.post(action="list", source="onboard")
        self.assertEqual(status, 200)
        self.assertIn("did not answer", got["note"])

    def test_refused_while_levelling(self):
        self.post(action="list", source="onboard")
        self.server.feed.level_rate = 0.01
        conn_host = f"127.0.0.1:{self.server.server_port}"
        conn = HTTPConnection(conn_host, timeout=10)
        self.addCleanup(conn.close)
        conn.request("POST", "/printer/levelling", json.dumps({"id": self.pid, "action": "start", "confirm": "level"}),
                     {"Origin": "http://" + conn_host, "X-Liberator": "slice"})
        self.assertEqual(conn.getresponse().status, 200)
        status, text = self.post(action="print", path=BENCHY, confirm="PRINT")
        self.assertEqual((status, self.sim.job), (409, 0))
        self.assertNotIn(1010, [p["commandType"] for p in self.sent()])


if __name__ == "__main__":
    unittest.main()
