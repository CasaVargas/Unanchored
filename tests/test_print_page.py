"""What the Print page is told about the running print."""
from http.client import HTTPConnection
import json
from pathlib import Path
import tempfile
from threading import Thread
from types import SimpleNamespace
import unittest

from experiments.console_lab import SimFeed
from experiments.printer_sim import Sim
from tools import printer_link as link, slicer


class Read(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        db = link.setup.Registry(Path(tmp.name), lambda host: "fixture")
        ticket = db.action("check", {"ip": "192.168.1.10"})
        self.pid = db.action("save", dict(ticket=ticket["ticket"], name="Test"))["printers"][0]["id"]
        server = slicer.ThreadingHTTPServer(("127.0.0.1", 0), slicer.Handler)
        server.registry, server.verified, server.job = db, None, None
        server.feed = SimFeed(Sim(shipped=True)).start(link.target(db, self.pid))
        server.feed.sim.job, server.feed.pct = 1, 40.0
        self.server = server
        Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

    def read(self):
        host = f"127.0.0.1:{self.server.server_port}"
        conn = HTTPConnection(host, timeout=5)
        self.addCleanup(conn.close)
        conn.request("POST", "/printer/read", json.dumps({"id": self.pid}), {"Origin": "http://" + host, "X-Liberator": "slice"})
        res = conn.getresponse()
        self.assertEqual(res.status, 200)
        return json.loads(res.read())

    def test_no_tracker_or_no_print_adds_nothing(self):
        self.assertNotIn("print", self.read())
        self.server.tracker = SimpleNamespace(current=lambda: None)
        self.assertNotIn("print", self.read())

    def test_a_running_print_gives_name_and_time_left(self):
        job = {"started": "2026-12-13T14:02:00Z", "name": "Cable_clip_x4.gcode", "progress_pct": 40.0, "paused": False,
               "start_seen": True, "elapsed_s": 600, "seconds": 6000}
        self.server.tracker = SimpleNamespace(current=lambda: job)
        got = self.read()
        pct = got["values"]["reported_progress_pct"]
        self.assertEqual(got["print"], {"name": "Cable_clip_x4.gcode", "started": "2026-12-13T14:02:00Z",
                                        "time_left_s": round(6000 * (100 - pct) / 100)})
        job.update(seconds=None, start_seen=False)          # joined mid-print, no slicer time: no guess
        self.assertIsNone(self.read()["print"]["time_left_s"])
        self.assertEqual(set(self.read()["print"]), {"name", "started", "time_left_s"})


if __name__ == "__main__":
    unittest.main()
