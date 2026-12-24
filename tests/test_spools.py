from http.client import HTTPConnection
import json
import math
from pathlib import Path
import tempfile
from threading import Thread
import unittest

from tools import history, plan, slicer, spools, uploads

GOOD = ("M4899 T3\nM140 S60\nM104 S210\nG28\nG90\nM83\n;LAYER_CHANGE\nG1 Z0.2 F600\nG1 X100 Y100 F3000\n"
        "G1 X120 Y100 E1 F1200\n; filament used [mm] = 10000.0\n; filament used [g] = 29.8\n")
PER_MM = math.pi * (1.75 / 2) ** 2 * 1.24 / 1000            # grams of PLA per mm


class Clock:
    now = 500.0

    def __call__(self):
        return self.now


class LedgerMaths(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.ledger = spools.Ledger(self.root / "data/spools.json", self.root / "data/spool-log.jsonl")

    def spool(self, index=0):
        return self.ledger.listing()["spools"][index]

    def test_add_uses_spoolman_names_and_defaults(self):
        got = self.ledger.add({"name": "Black PLA", "material": "pla", "vendor": "Acme"})
        spool = got["spools"][0]
        self.assertEqual(got["active"], 1)
        self.assertEqual(spool["filament"], {"name": "Black PLA", "material": "PLA", "vendor": {"name": "Acme"},
                                             "density": 1.24, "diameter": 1.75, "weight": 1000.0})
        self.assertEqual((spool["id"], spool["used_weight"], spool["remaining_weight"], spool["archived"],
                          spool["first_used"]), (1, 0.0, 1000.0, False, None))
        self.assertEqual(spool["remaining_length"], round(1000 / PER_MM))               # about 335 m
        self.assertTrue(330_000 < spool["remaining_length"] < 340_000)
        self.assertEqual(self.ledger.add({"name": "PETG", "material": "PETG", "weight": 750})["spools"][1]["filament"]["density"], 1.27)
        self.assertEqual(self.ledger.listing()["active"], 1)                            # the first stays active

    def test_use_by_length_and_weight(self):
        self.ledger.add({"name": "Black PLA"})
        entry = self.ledger.use(1, use_length=10000)
        self.assertAlmostEqual(entry["grams"], 10000 * PER_MM, places=2)                 # 29.83 g
        self.assertAlmostEqual(self.spool()["remaining_weight"], 1000 - 29.8, places=1)
        self.ledger.use(1, use_weight=100)
        spool = self.spool()
        self.assertAlmostEqual(spool["used_weight"], 129.83, places=1)
        self.assertEqual(spool["used_length"], round(spool["used_weight"] / PER_MM))
        self.assertIsNotNone(spool["first_used"])
        for bad in ({}, {"use_length": 1, "use_weight": 1}, {"use_length": -5}, {"use_weight": "10"}):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.ledger.use(1, **bad)
        with self.assertRaises(ValueError):
            self.ledger.use(9, use_weight=1)
        self.ledger.use(1, use_weight=2000)                                              # more than it held
        self.assertEqual((self.spool()["remaining_weight"], self.spool()["remaining_length"], self.spool()["over"]),
                         (0.0, 0, True))
        self.assertEqual(self.ledger.measure(1, 400)["spools"][0]["remaining_weight"], 400.0)
        with self.assertRaises(ValueError):
            self.ledger.measure(1, 1500)
        self.assertEqual(len((self.root / "data/spool-log.jsonl").read_text().splitlines()), 3)

    def test_a_print_end_takes_the_files_filament_off_the_active_spool(self):
        self.assertIsNone(self.ledger.print_ended("finished", {"filament_mm": 10000}))  # no spool yet
        self.ledger.add({"name": "A"})
        self.ledger.add({"name": "B"})
        self.ledger.select(2)
        entry = self.ledger.print_ended("finished", {"name": "x.gcode", "filament_mm": 10000, "progress_pct": 100})
        self.assertEqual((entry["spool"], entry["mm"], entry["name"], entry["result"], entry["estimate"]),
                         (2, 10000, "x.gcode", "finished", True))
        self.assertEqual((self.spool(0)["used_weight"], round(self.spool(1)["used_weight"], 1)), (0.0, 29.8))
        early = self.ledger.print_ended("ended_early", {"filament_mm": 10000, "progress_pct": 25.0})
        self.assertEqual(early["mm"], 2500)
        for result, info in (("unknown", {"filament_mm": 10000, "progress_pct": 50}), ("finished", {}),
                             ("finished", {"filament_mm": None}), ("stopped", {"filament_mm": 10000}),
                             ("finished", {"filament_mm": -1}), ("bed_cooled", {"filament_mm": 10000}), ("finished", None)):
            with self.subTest(result=result, info=info):
                self.assertIsNone(self.ledger.print_ended(result, info))
        self.ledger.select(None)
        self.assertIsNone(self.ledger.print_ended("finished", {"filament_mm": 10000}))
        self.assertAlmostEqual(self.spool(1)["used_length"], 12500, delta=1)

    def test_preflight(self):
        self.assertIsNone(self.ledger.preflight(5000)["enough"])                         # no active spool
        self.ledger.add({"name": "Nearly empty", "weight": 1000, "used_weight": 980})   # 20 g is about 6.7 m
        self.assertEqual(self.ledger.preflight(5000)["enough"], True)
        short = self.ledger.preflight(10000)
        self.assertEqual((short["enough"], short["need_mm"]), (False, 10000))
        self.assertIn("Not enough filament: 10.0 m needed, about 6.7 m left on Nearly empty.", short["message"])
        self.assertIsNone(self.ledger.preflight(None)["enough"])

    def test_archive_and_bad_spools(self):
        self.ledger.add({"name": "A"})
        self.assertEqual(self.ledger.archive(1, True)["active"], None)
        with self.assertRaises(ValueError):
            self.ledger.select(1)
        for bad in ({}, {"name": ""}, {"name": "x" * 81}, {"name": "A", "weight": 5}, {"name": "A", "density": 9},
                    {"name": "A", "used_weight": 5000}, {"name": "A", "diameter": "1.75"}, "spool", None):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.ledger.add(bad)
        (self.root / "data/spools.json").write_text("{damaged")
        self.assertEqual(self.ledger.listing(), {"spools": [], "active": None})


class PlanRules(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.clock = Clock()
        self.plan = plan.Plan(Path(tmp.name) / "data/plan.json", self.clock)

    def test_the_tick_expires_and_is_used_once(self):
        self.plan.add("a.gcode")
        self.plan.add("b.gcode")
        with self.assertRaises(ValueError):
            self.plan.stage(False)                                      # no tick
        for bad in (None, "yes", 1):
            with self.assertRaises(ValueError):
                self.plan.tick(bad)
        self.assertEqual(self.plan.tick(True)["bed_clear_seconds"], 120)
        self.clock.now += 119
        self.assertEqual(self.plan.listing()["bed_clear_seconds"], 1)
        self.clock.now += 1
        with self.assertRaises(ValueError):
            self.plan.stage(False)                                      # expired
        self.plan.tick(True)
        with self.assertRaises(ValueError):
            self.plan.stage(True)                                       # a print is running
        self.assertEqual(self.plan.stage(False), "a.gcode")
        self.assertEqual(self.plan.listing()["bed_clear_seconds"], 0)   # used up
        with self.assertRaises(ValueError):
            self.plan.stage(False)
        self.assertEqual([r["state"] for r in self.plan.listing()["items"]], ["staged", "waiting"])

    def test_print_events_clear_the_tick_and_never_stage(self):
        self.plan.add("a.gcode")
        self.plan.add("b.gcode")
        self.plan.tick(True)
        self.plan.print_event("started")
        self.assertEqual(self.plan.listing()["bed_clear_seconds"], 0)
        self.plan.tick(True)
        self.plan.stage(False)
        self.plan.tick(True)
        self.plan.print_event("finished")
        got = self.plan.listing()
        self.assertEqual(([r["state"] for r in got["items"]], got["next"], got["bed_clear_seconds"]),
                         (["printed", "waiting"], 1, 0))                # b is next but nothing staged it
        self.plan.tick(True)
        self.assertEqual(self.plan.stage(False), "b.gcode")
        self.plan.print_event("ended_early")
        self.assertEqual([r["state"] for r in self.plan.listing()["items"]], ["printed", "waiting"])

    def test_edit_the_list(self):
        for name in ("a", "b", "c"):
            self.plan.add(name)
        self.assertEqual([r["name"] for r in self.plan.move(2, -1)["items"]], ["a", "c", "b"])
        self.assertEqual([r["name"] for r in self.plan.remove(0)["items"]], ["c", "b"])
        self.assertEqual(self.plan.mark(0, "printed")["next"], 1)
        for call in (lambda: self.plan.move(0, -1), lambda: self.plan.move(1, 1), lambda: self.plan.move(0, 5),
                     lambda: self.plan.remove(7), lambda: self.plan.remove("0"), lambda: self.plan.mark(0, "staged"),
                     lambda: self.plan.add("")):
            with self.assertRaises(ValueError):
                call()
        self.plan.mark(1, "printed")
        self.plan.tick(True)
        with self.assertRaises(ValueError):
            self.plan.stage(False)                                      # nothing waiting
        fresh = plan.Plan(self.plan.store, self.clock)                  # a restart keeps the list, not the tick
        self.assertEqual((len(fresh.listing()["items"]), fresh.listing()["bed_clear_seconds"]), (2, 0))


class Route(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        saved = uploads.FOLDER, uploads.KEY
        uploads.FOLDER, uploads.KEY = root / "uploads", root / "upload-key"
        self.addCleanup(lambda: [setattr(uploads, n, v) for n, v in zip(("FOLDER", "KEY"), saved)])
        uploads.FOLDER.mkdir()
        (uploads.FOLDER / "Good.gcode").write_bytes(GOOD.encode())
        (uploads.FOLDER / "Hot.gcode").write_bytes(GOOD.replace("M104 S210", "M104 S400").encode())
        server = slicer.ThreadingHTTPServer(("127.0.0.1", 0), slicer.Handler)
        server.registry, server.verified, server.job = None, None, None
        server.ledger = spools.Ledger(root / "spools.json", root / "spool-log.jsonl")
        server.plan = plan.Plan(root / "plan.json")
        server.tracker = history.Tracker(history.History(root / "history.jsonl"))
        self.server = server
        Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

    def post(self, path, **payload):
        host = f"127.0.0.1:{self.server.server_port}"
        conn = HTTPConnection(host, timeout=10)
        self.addCleanup(conn.close)
        conn.request("POST", "/printer/" + path, json.dumps(payload), {"Origin": "http://" + host, "X-Liberator": "slice"})
        res = conn.getresponse()
        body = res.read()
        return res.status, json.loads(body) if res.status == 200 else body.decode()

    def test_staging_needs_a_tick_a_good_file_and_enough_filament(self):
        self.assertEqual(self.post("plan", action="add", name="Missing.gcode")[0], 400)
        self.assertEqual(self.post("plan", action="add", name="Good.gcode")[1]["next"], 0)
        status, text = self.post("plan", action="stage")
        self.assertEqual((status, self.server.job), (400, None))
        self.assertIn("Tick that the bed is clear", text)
        self.assertEqual(self.post("plan", action="tick")[0], 400)
        self.assertEqual(self.post("plan", action="tick", confirm=True)[1]["bed_clear_seconds"], 120)
        # A spool with too little: refused, and the tick is still there for the user's second answer.
        self.post("spools", action="add", spool={"name": "Scrap", "weight": 1000, "used_weight": 990})
        self.assertEqual(self.post("spools", action="check", name="Good.gcode")[1]["enough"], False)
        status, text = self.post("plan", action="stage")
        self.assertEqual((status, self.server.job), (400, None))
        self.assertIn("Not enough filament", text)
        self.assertEqual(self.post("plan", action="list")[1]["bed_clear_seconds"] > 0, True)
        # A print the history can see blocks staging.
        self.server.tracker.observe({"print_state": "printing"})
        self.assertIn("A print is running", self.post("plan", action="stage", short_ok=True)[1])
        self.server.tracker.observe({"print_state": "ended"})
        status, got = self.post("plan", action="stage", short_ok=True)
        self.assertEqual((status, got["name"], got["items"][0]["state"], got["bed_clear_seconds"]),
                         (200, "Good.gcode", "staged", 0))
        self.assertEqual(self.server.job, (got["token"], GOOD.encode()))     # the current job, as after slicing. Not sent
        self.assertEqual(self.post("plan", action="stage", short_ok=True)[0], 400)          # the tick was used

    def test_a_file_that_failed_the_check_is_not_staged(self):
        self.post("plan", action="add", name="Hot.gcode")
        self.post("plan", action="tick", confirm=True)
        status, text = self.post("plan", action="stage")
        self.assertEqual((status, self.server.job), (400, None))
        self.assertIn("did not pass the G-code check", text)
        (uploads.FOLDER / "Hot.gcode").unlink()
        self.assertIn("no longer in the file library", self.post("plan", action="stage")[1])

    def test_spool_routes(self):
        status, got = self.post("spools", action="add", spool={"name": "Black PLA"})
        self.assertEqual((status, got["active"], got["spools"][0]["remaining_weight"]), (200, 1, 1000.0))
        self.assertEqual(self.post("spools", action="use", spool_id=1, use_weight=250)[1]["spools"][0]["remaining_weight"], 750.0)
        self.assertEqual(self.post("spools", action="measure", spool_id=1, remaining_weight=700)[1]["spools"][0]["used_weight"], 300.0)
        self.assertEqual(self.post("spools", action="select", spool_id=None)[1]["active"], None)
        self.assertEqual(self.post("spools", action="archive", spool_id=1, archived=True)[1]["spools"][0]["archived"], True)
        for bad in (dict(action="use", spool_id=1), dict(action="select", spool_id=1), dict(action="add", spool={}),
                    dict(action="melt"), dict(action="check", name="../upload-key")):
            self.assertEqual(self.post("spools", **bad)[0], 400)


if __name__ == "__main__":
    unittest.main()
