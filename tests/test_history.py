import os
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import stat
import tempfile
from threading import Thread
import unittest
from unittest.mock import patch

from tools import history, notify, slicer

# Telemetry as tools/telemetry.Readings hands it on: (seconds, values). Shaped like one
# real M5's notices (state only on change, progress and bed about once a minute), but
# written by hand. No capture of a whole print exists yet.
PRINT = ([(0, {"bed_c": 24.0}), (40, {"bed_c": 24.0}), (60, {"print_state": "printing"}), (61, {"reported_progress_pct": 0.0, "bed_c": 31.0})]
         + [(60 + 60 * n, {"reported_progress_pct": float(n), "bed_c": 60.0, "layer": n * 2}) for n in range(1, 100)]
         + [(6060, {"reported_progress_pct": 100.0}), (6061, {"print_state": "ended"}),
            (6400, {"bed_c": 44.0}), (7000, {"bed_c": 36.0}), (7300, {"bed_c": 34.5}), (7400, {"bed_c": 30.0})])


class Clock:
    now = 1_800_000_000.0

    def __call__(self):
        return self.now


class Tracking(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.clock, self.events = Clock(), []
        self.log = history.History(Path(tmp.name) / "data/history.jsonl")
        self.facts = {}
        self.tracker = history.Tracker(self.log, lambda event, info: self.events.append((event, info)), self.clock,
                                       lambda name: self.facts.get(name, {}))
        self.start = self.clock.now

    def play(self, steps):
        for at, values in steps:
            self.clock.now = self.start + at
            self.tracker.observe(values)

    def names(self):
        return [event if event != "progress" else f"progress {info['progress_pct']}" for event, info in self.events]

    def test_a_whole_print(self):
        self.facts["Benchy.gcode"] = {"seconds": 5400, "filament_mm": 4200.0, "filament_g": 12.5}
        self.clock.now = self.start + 30
        self.tracker.named("/usr/data/local/model/Benchy.gcode")
        self.play(PRINT)
        self.assertEqual(self.names(), ["started", "progress 25", "progress 50", "progress 75", "finished", "bed_cooled"])
        self.assertEqual(self.log.rows(), [{
            "started": "2027-01-15T08:01:00Z", "ended": "2027-01-15T09:41:01Z", "duration_s": 6001, "result": "finished",
            "progress_pct": 100.0, "layers": 198, "name": "Benchy.gcode", "start_seen": True, "seen_from_pct": None,
            "seconds": 5400, "filament_mm": 4200.0, "filament_g": 12.5}])
        self.assertEqual(self.events[4][1], {"name": "Benchy.gcode", "progress_pct": 100.0, "duration_s": 6001,
                                             "filament_mm": 4200.0})
        self.assertEqual(self.log.totals(), {"prints": 1, "finished": 1, "hours": 1.7, "filament_m": 4.2, "filament_g": 12.5})
        self.assertIsNone(self.tracker.current())

    def test_pause_resume_and_the_two_early_ends(self):
        steps = [(0, {"bed_c": 20.0}), (60, {"print_state": "printing"}), (120, {"reported_progress_pct": 30.0}),
                 (130, {"print_state": "paused"}), (2000, {"bed_c": 60.0}), (4000, {"print_state": "printing"}),
                 (4060, {"reported_progress_pct": 40.0})]
        self.play(steps)
        self.assertEqual(self.tracker.current()["progress_pct"], 40.0)
        self.clock.now = self.start + 4070
        self.tracker.stop_sent()
        self.play([(4080, {"print_state": "ended"})])
        self.assertEqual(self.names(), ["started", "progress 25", "paused", "resumed", "stopped"])
        self.assertEqual((self.log.rows()[0]["result"], self.log.rows()[0]["progress_pct"]), ("stopped", 40.0))
        self.events.clear()
        self.play([(4100, {"bed_c": 50.0}), (4200, {"bed_c": 50.0})] + [(4200 + 100 * n, {"bed_c": 40.0}) for n in range(1, 8)] +
                  [(5000, {"print_state": "printing"}), (5060, {"reported_progress_pct": 10.0}),
                   (5100, {"print_state": "ended"})])                    # no stop from Unanchored this time
        self.assertEqual(self.names(), ["started", "ended_early"])
        self.assertEqual([r["result"] for r in self.log.rows()], ["ended_early", "stopped"])
        self.assertEqual(self.log.totals()["finished"], 0)

    def test_joining_a_print_already_running(self):
        self.play([(0, {"print_state": "printing"}),                     # the answer to the monitor's status query
                   (5, {"reported_progress_pct": 60.0}), (65, {"reported_progress_pct": 76.0}),
                   (125, {"reported_progress_pct": 100.0}), (126, {"print_state": "ended"})])
        self.assertEqual(self.names(), ["progress 75", "finished"])      # no "started": the start was not seen
        row = self.log.rows()[0]
        self.assertEqual((row["start_seen"], row["result"], row["name"]), (False, "finished", None))
        self.events.clear()
        self.play([(10000, {"reported_progress_pct": 42.0}), (10060, {"reported_progress_pct": 43.0})])
        self.assertEqual((self.names(), self.tracker.current()["start_seen"]), ([], False))
        self.assertEqual(self.tracker.job["from"], 42.0)

    def test_a_print_whose_end_was_not_seen(self):
        self.play([(0, {"bed_c": 20.0}), (60, {"print_state": "printing"}), (120, {"reported_progress_pct": 50.0})]
                  + [(120 + 30 * n, {"bed_c": 25.0}) for n in range(1, 40)])     # watching, but no progress for 15 min
        self.assertEqual([(r["result"], r["duration_s"]) for r in self.log.rows()], [("unknown", 60)])
        self.assertEqual(self.names(), ["started", "progress 25", "progress 50"])
        self.play([(9000, {"print_state": "printing"}), (9100, {"reported_progress_pct": 80.0}),
                   (20000, {"reported_progress_pct": 90.0}),             # the monitor was off for three hours: same print
                   (20060, {"print_state": "printing"}), (20120, {"reported_progress_pct": 3.0})])    # a new print began
        self.assertEqual([r["result"] for r in self.log.rows()], ["unknown", "unknown"])
        self.assertEqual(self.tracker.current()["progress_pct"], 3.0)

    def test_paused_for_an_hour_is_not_lost_and_odd_input_is_ignored(self):
        self.play([(0, {"bed_c": 20.0}), (60, {"print_state": "printing"}), (90, {"print_state": "paused"})]
                  + [(90 + 30 * n, {"bed_c": 60.0}) for n in range(1, 130)])
        self.assertTrue(self.tracker.current()["paused"])
        for odd in (None, [], {"reported_progress_pct": "50"}, {"reported_progress_pct": 500}, {"print_state": 7},
                    {"bed_c": "hot"}, {"layer": -1}, {"print_state": "unknown"}):
            self.tracker.observe(odd)
        self.assertEqual(self.log.rows(), [])
        self.tracker.emit = lambda *a: 1 / 0                             # a broken notifier does not stop tracking
        self.play([(5000, {"print_state": "printing"}), (5001, {"print_state": "ended"})])
        self.assertEqual(self.log.rows()[0]["result"], "ended_early")

    def test_log_skips_damaged_lines(self):
        self.log.file().parent.mkdir(parents=True)
        self.log.file().write_text('not json\n{"result": "bogus", "ended": "x"}\n[1]\n')
        self.log.add({"result": "finished", "ended": "2027-01-01T00:00:00Z", "duration_s": 3600, "filament_g": "x"})
        self.assertEqual(len(self.log.rows()), 1)
        self.assertEqual(self.log.totals(), {"prints": 1, "finished": 1, "hours": 1.0, "filament_m": 0.0, "filament_g": 0})
        self.assertEqual(history.library_facts("../../etc/passwd"), {})


class Catcher(BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers["Content-Length"]))
        self.server.got.append((self.path, dict(self.headers), body))
        self.send_response(self.server.answer)
        if self.server.answer == 302:
            self.send_header("Location", "http://127.0.0.1:9/elsewhere")
        self.end_headers()

    def log_message(self, *args):
        pass


class Notifying(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Path(tmp.name) / "data/notify.json"
        self.notifier = notify.Notifier(self.store, timeout=3)
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Catcher)
        self.server.got, self.server.answer = [], 200
        Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.base = f"http://127.0.0.1:{self.server.server_port}"

    def test_off_by_default(self):
        with patch.object(notify.subprocess, "run") as run, patch.object(notify.request, "build_opener") as opener:
            self.assertEqual(self.notifier.send("finished", {"name": "a.gcode"}, wait=True), [])
            run.assert_not_called()
            opener.assert_not_called()
        shown = self.notifier.public()
        self.assertEqual((shown["on"], shown["macos"], shown["ntfy"], shown["gotify"], shown["webhook"]),
                         ([], False, None, None, None))
        self.assertFalse(self.store.exists())

    def test_three_http_targets_once_each(self):
        shown = self.notifier.save({"ntfy": {"url": self.base + "/", "topic": "printer"},
                                    "gotify": {"url": self.base + "/gotify", "token": "AppToken123"},
                                    "webhook": {"url": self.base + "/hook?x=1"}})
        if os.name != "nt":          # Windows has no POSIX modes
            self.assertEqual(stat.S_IMODE(self.store.stat().st_mode), 0o600)
        self.assertEqual((shown["on"], shown["outside"], shown["gotify"]),
                         (["ntfy", "gotify", "webhook"], [], {"url": self.base + "/gotify", "token_set": True}))
        self.assertNotIn("AppToken123", json.dumps(shown))
        sent = self.notifier.send("ended_early", {"name": "Benchy.gcode", "progress_pct": 40.0, "duration_s": 3700}, wait=True)
        self.assertEqual(sent, ["ntfy", "gotify", "webhook"])
        got = {path: (headers, body) for path, headers, body in self.server.got}
        self.assertEqual(sorted(got), ["/gotify/message", "/hook?x=1", "/printer"])
        self.assertEqual((got["/printer"][0]["Title"], got["/printer"][1].decode()),
                         ("Print ended early", "Benchy.gcode at 40% after 1 h 1 min. "
                                               "The printer does not say whether it failed or was cancelled."))
        self.assertEqual(got["/gotify/message"][0]["X-Gotify-Key"], "AppToken123")
        self.assertEqual(json.loads(got["/gotify/message"][1])["title"], "Print ended early")
        hook = json.loads(got["/hook?x=1"][1])
        self.assertEqual((hook["event"], hook["name"], hook["progress_pct"]), ("ended_early", "Benchy.gcode", 40.0))
        self.assertEqual(sorted(hook), ["event", "message", "name", "progress_pct", "time", "title"])
        self.assertTrue(all(v["ok"] for v in self.notifier.public()["last"].values()))
        # The token is kept when the form sends it empty, and events can be switched off.
        self.notifier.save({"events": ["finished"], "gotify": {"url": self.base + "/gotify", "token": ""}})
        self.server.got.clear()
        self.assertEqual(self.notifier.send("started", {}, wait=True), [])
        self.assertEqual(self.notifier.send("finished", {}, wait=True), ["gotify"])
        self.assertEqual(self.server.got[0][1]["X-Gotify-Key"], "AppToken123")

    def test_failure_is_recorded_and_never_retried(self):
        self.notifier.save({"webhook": {"url": self.base + "/hook"}})
        for answer in (500, 302):
            self.server.answer = answer
            self.server.got.clear()
            self.notifier.send("finished", {}, wait=True)
            self.assertEqual(len(self.server.got), 1)                   # one request, no retry, redirect not followed
            self.assertEqual(self.notifier.public()["last"]["webhook"]["ok"], False)
        self.assertNotIn(self.base, json.dumps(self.notifier.public()["last"]))

    def test_macos_text_is_passed_as_arguments(self):
        self.notifier.save({"macos": True})
        with patch.object(notify.sys, "platform", "darwin"), patch.object(notify.subprocess, "run") as run:
            self.notifier.send("finished", {"name": 'x"; do shell script "id'}, wait=True)
        args = run.call_args.args[0]
        self.assertEqual((args[0], args[-2], args[-1]), ("/usr/bin/osascript", 'x"; do shell script "id', "Unanchored: Print finished"))
        self.assertNotIn("shell", " ".join(args[:-2]))
        with patch.object(notify.sys, "platform", "linux"), patch.object(notify.subprocess, "run") as run:
            self.notifier.send("finished", {}, wait=True)
            run.assert_not_called()

    def test_bad_settings_are_refused_and_outside_is_marked(self):
        for bad in ({"ntfy": {"url": "ftp://host/x", "topic": "a"}}, {"ntfy": {"url": self.base, "topic": "a b"}},
                    {"ntfy": {"url": self.base, "topic": ""}}, {"webhook": {"url": "http://user:pw@host/x"}},
                    {"webhook": {"url": "http://host:port/x"}}, {"webhook": {"url": "http:///x"}},
                    {"gotify": {"url": self.base}}, {"events": ["exploded"]}, {"webhook": {"url": "http://h/ x"}}, []):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.notifier.save(bad)
        self.assertFalse(self.store.exists())
        self.assertEqual([notify.inside(u) for u in ("http://192.168.1.9:8080", "http://nas.local/x", "http://nas",
                                                      "http://[::1]:80/", "https://ntfy.sh", "http://8.8.8.8")],
                         [True, True, True, True, False, False])
        self.assertEqual(self.notifier.save({"ntfy": {"url": "https://ntfy.sh", "topic": "mine"}})["outside"], ["ntfy"])
        self.store.write_text("{damaged")
        self.assertEqual(self.notifier.public()["on"], [])


class Route(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        server = slicer.ThreadingHTTPServer(("127.0.0.1", 0), slicer.Handler)
        server.registry, server.verified, server.job = None, None, None
        server.notifier = notify.Notifier(Path(tmp.name) / "notify.json")
        server.tracker = history.Tracker(history.History(Path(tmp.name) / "history.jsonl"), server.notifier.send)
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

    def test_history_and_notify_routes(self):
        self.assertEqual(self.post("history", action="list"),
                         (200, {"rows": [], "now": None, "totals": {"prints": 0, "finished": 0, "hours": 0.0,
                                                                     "filament_m": 0.0, "filament_g": 0}}))
        self.server.tracker.observe({"print_state": "printing"})
        self.server.tracker.observe({"print_state": "ended"})
        status, got = self.post("history", action="list")
        self.assertEqual([r["result"] for r in got["rows"]], ["ended_early"])
        self.assertEqual(self.post("notify", action="status")[1]["on"], [])
        self.assertEqual(self.post("notify", action="test")[0], 400)             # nothing is set up
        self.assertEqual(self.post("notify", action="save", settings={"webhook": {"url": "nope"}})[0], 400)
        status, got = self.post("notify", action="save", settings={"gotify": {"url": "http://127.0.0.1:9", "token": "secret-token"}})
        self.assertEqual((status, got["on"], got["gotify"]), (200, ["gotify"], {"url": "http://127.0.0.1:9", "token_set": True}))
        status, got = self.post("notify", action="test")                         # port 9 refuses: recorded, not raised
        self.assertEqual((status, got["last"]["gotify"]["ok"]), (200, False))
        self.assertEqual(self.post("history", action="erase")[0], 400)


if __name__ == "__main__":
    unittest.main()
