import argparse
import base64
import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
import io
import json
import os
from pathlib import Path
import tempfile
import threading
import unittest
import time
import urllib.parse
import urllib.request
from unittest.mock import Mock

from docker import setup_server as setup
from tools import live, slicer, watch as w


class Prediction(unittest.TestCase):
    def test_quiet_start_is_never_failing(self):
        pred = w.Prediction()
        for _ in range(w.PARAMS["INIT_SAFE_FRAME_NUM"] - 1):
            pred.update([["failure", 0.99, [0, 0, 1, 1]]])
        self.assertEqual(pred.level(), "ok")

    def test_sustained_detections_escalate_and_recover(self):
        pred = w.Prediction()
        for _ in range(60):
            pred.update([])
        self.assertEqual(pred.level(), "ok")
        levels = []
        for _ in range(20):
            pred.update([["failure", 0.6, [0, 0, 1, 1]], ["failure", 0.5, [1, 1, 1, 1]]])
            levels.append(pred.level())
        self.assertIn("warning", levels)
        self.assertEqual(levels[-1], "failing")
        self.assertLess(levels.index("warning"), levels.index("failing"))
        for _ in range(40):
            pred.update([])
        self.assertEqual(pred.level(), "ok")

    def test_matches_obico_rolling_divisor(self):
        pred = w.Prediction()
        pred.update([["failure", 1.0, []]])
        self.assertAlmostEqual(pred.short, 0.5)  # first frame divides by count + 1
        self.assertAlmostEqual(pred.ewm, 2 / 13)


FAIL = [["failure", 0.9, [0, 0, 1, 1]], ["failure", 0.8, [2, 2, 1, 1]]]
JPEG = b"\xff\xd8" + bytes(64) + b"\xff\xd9"


class Scorer(unittest.TestCase):
    """A stand-in ML API that downloads local frame URLs the way the real one does."""
    def setUp(self):
        seen = self.seen = []
        scores = self.scores = []
        images = self.images = []

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                query = urllib.parse.urlparse(self.path)
                fields = urllib.parse.parse_qs(query.query)
                status = 200
                if query.path == "/p/":
                    seen.append((query.path, fields, self.headers.get("Authorization")))
                    if fields["img"][0].startswith("http://127.0.0.1"):
                        try:
                            images.append(urllib.request.urlopen(fields["img"][0], timeout=5).read())
                        except OSError:
                            status = 400
                body = json.dumps({"detections": scores.pop(0) if scores and status == 200 else []}).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.out = io.StringIO()

    def args(self, **extra):
        base = dict(image_url="http://cam.local/api/snapshot", token="t",
                    ml_api=f"http://127.0.0.1:{self.server.server_port}", ml_wait=0,
                    interval=0, sensitivity=1.0, frames=80, max_errors=3,
                    on_alert=None, on_failing="none", save_frames=False,
                    log_dir=Path(self.tmp.name) / "log", verbose=False)
        base.update(extra)
        return argparse.Namespace(**base)

    def hook(self):
        self.events = Path(self.tmp.name) / "events"
        if os.name == "nt":             # the alert command runs in the system's own shell
            return f'echo %LIBERATOR_WATCH_EVENT%:%LIBERATOR_WATCH_LEVEL%>> "{self.events}"'
        return f'echo "$LIBERATOR_WATCH_EVENT:$LIBERATOR_WATCH_LEVEL" >> "{self.events}"'


class WatchLoop(Scorer):
    def test_alert_command_log_and_request_shape(self):
        self.scores.extend([[]] * 50 + [FAIL] * 30)
        fixed = datetime.datetime(2026, 12, 12, 22, 0, tzinfo=datetime.timezone.utc)
        args = self.args(on_alert=self.hook())
        self.assertEqual(w.run(args, sleep=lambda s: None, now=lambda: fixed, out=self.out), 0)
        self.assertEqual(self.events.read_text().split(), ["level:warning", "level:failing"])
        log = (args.log_dir / "2026-12-12.jsonl").read_text().splitlines()
        self.assertEqual(len(log), 80)
        self.assertEqual(json.loads(log[-1])["level"], "failing")
        path, query, auth = self.seen[0]
        self.assertEqual(path, "/p/")
        self.assertEqual(query["img"], ["http://cam.local/api/snapshot"])
        self.assertEqual(auth, "Bearer t")
        self.assertIn("failing", self.out.getvalue())

    def test_missing_ml_api_stops_with_instructions(self):
        args = self.args(ml_api="http://127.0.0.1:9")
        self.assertEqual(w.run(args, sleep=lambda s: None, out=self.out), 2)
        self.assertIn("compose.watch.yaml", self.out.getvalue())

    def test_blind_warning_then_recovery(self):
        calls = []
        real = w.detect

        def flaky(*a, **k):
            calls.append(1)
            if len(calls) <= 5:
                raise OSError("connection refused")
            return real(*a, **k)

        self.addCleanup(setattr, w, "detect", real)
        w.detect = flaky
        args = self.args(frames=8, on_alert=self.hook())
        self.assertEqual(w.run(args, sleep=lambda s: None, out=self.out), 0)
        text = self.out.getvalue()
        self.assertEqual(text.count("not watching: connection refused"), 1)
        self.assertEqual(text.count("BLIND for 3 frames"), 1)
        self.assertIn("watching\n", text)
        self.assertEqual(self.events.read_text().split(), ["blind:ok"])


class FakeCamera:
    def __init__(self):
        self.on = False
        self.starts = self.stops = 0
        self.jpeg = JPEG

    def running(self):
        return self.on

    def start(self, target, modules):
        self.on = True
        self.starts += 1

    def poll(self, target, stop=False):
        if stop:
            self.stops += self.on
            self.on = False
        if not self.on:
            return {"status": "Camera off"}
        if not self.jpeg:
            return {"active": True, "status": "Waiting for video…"}
        return {"active": True, "status": "Live", "jpeg": base64.b64encode(self.jpeg).decode()}


class ThroughLiberator(Scorer):
    """The watcher against the real slicer request handler and monitor feed."""
    def setUp(self):
        super().setUp()
        quiet = type("Quiet", (slicer.Handler,), {"log_message": lambda *args: None})
        self.slicer = slicer.ThreadingHTTPServer(("127.0.0.1", 0), quiet)
        self.slicer.registry = setup.Registry(Path(self.tmp.name) / "registry")
        with setup.database(self.slicer.registry.file) as db:
            db.execute("INSERT INTO printers VALUES ('p1','fingerprint','Desk M5','192.168.1.50',0)")
        self.slicer.modules = ("wire",)
        self.slicer.job = self.slicer.verified = None
        self.camera = self.slicer.camera = FakeCamera()
        feed = self.feed = self.slicer.feed = live.Feed()
        feed.thread = Mock()
        feed.client = Mock()
        feed.client.publish.return_value.rc = 0
        feed.packet = Mock()
        feed.key = bytes(16)
        feed.topic = "/phone/maker/TEST/notice"
        feed.source = "local"
        feed.status = "Subscribed"

        def start(target, modules, source):
            feed.target, feed.until = target, time.monotonic() + 15
            self.assertEqual(source, "local")
        feed.start = start
        threading.Thread(target=self.slicer.serve_forever, daemon=True).start()
        self.addCleanup(self.slicer.server_close)
        self.addCleanup(self.slicer.shutdown)

    def args(self, **extra):
        base = dict(image_url=None, liberator_url=f"http://127.0.0.1:{self.slicer.server_port}",
                    printer=None, source="local", frame_bind="127.0.0.1", frame_host="127.0.0.1",
                    on_alert=self.hook(), frames=60)
        base.update(extra)
        return super().args(**base)

    def report(self, **values):
        with self.feed.lock:
            for name, value in values.items():
                self.feed.values[name] = (time.monotonic(), value)

    def run_watch(self, args, script=None):
        steps = []

        def sleep(seconds):
            steps.append(1)
            if script:
                script(len(steps))
        return w.run(args, sleep=sleep, out=self.out)

    def commands(self):
        sent = [json.loads(call.args[1]) for call in self.feed.packet.call_args_list]
        return [body["data"]["value"] for body in sent if body["commandType"] != 1027]     # 1027 is a state read

    def test_pauses_once_and_sees_the_printer_confirm(self):
        self.scores.extend([[]] * 40 + [FAIL] * 20)
        self.report(print_state="printing")

        def script(step):
            # The M5 answers the pause with a paused state a little later.
            if self.feed.client.publish.called and not self.feed.values.get("print_state"):
                self.report(print_state="paused")

        self.assertEqual(self.run_watch(self.args(on_failing="pause", save_frames=True), script), 0)
        self.assertEqual(self.commands(), [2])
        topic = self.feed.client.publish.call_args.args[0]
        self.assertEqual(topic, "/device/maker/TEST/command")
        text = self.out.getvalue()
        self.assertIn("pause sent (request 1 of 3)", text)
        self.assertIn("pause confirmed by the printer", text)
        self.assertIn("waiting (print paused)", text)
        self.assertEqual(self.events.read_text().split(),
                         ["level:warning", "level:failing", "pause-sent:failing", "paused:failing"])
        self.assertEqual(set(self.images), {JPEG})
        saved = sorted(p.name[18:] for p in self.args().log_dir.glob("*.jpg"))
        self.assertEqual(saved, ["failing.jpg", "warning.jpg"])

    def test_alerts_only_by_default(self):
        self.scores.extend([[]] * 35 + [FAIL] * 25)
        self.report(print_state="printing")
        self.assertEqual(self.run_watch(self.args()), 0)
        self.assertIn("failing", self.out.getvalue())
        self.feed.client.publish.assert_not_called()

    def test_camera_only_during_a_print_and_new_print_starts_clean(self):
        self.scores.extend([[]] * 5)

        def script(step):
            if step == 3:
                self.assertEqual(self.camera.starts, 0)
                self.report(print_state="printing")
            if step == 8:
                self.report(print_state="ended")
            if step == 11:
                self.report(print_state="printing")

        self.assertEqual(self.run_watch(self.args(frames=14, verbose=True), script), 0)
        self.assertEqual((self.camera.starts, self.camera.stops), (2, 2))
        text = self.out.getvalue()
        self.assertIn("waiting (monitor: Subscribed)", text)
        self.assertEqual(text.count("print running, opening the camera"), 2)
        self.assertIn("print ended, camera released", text)
        self.assertEqual(text.count("frame=1\n"), 2)

    def test_unconfirmed_pause_is_resent_three_times_then_left_to_the_owner(self):
        self.scores.extend([[]] * 35 + [FAIL] * 40)
        self.report(print_state="printing")

        def script(step):
            # State events get lost. Progress notices keep showing a running job.
            self.report(reported_progress_pct=40.0)

        self.assertEqual(self.run_watch(self.args(on_failing="pause", interval=10, frames=75), script), 0)
        self.assertEqual(self.commands(), [2, 2, 2])
        text = self.out.getvalue()
        self.assertEqual(text.count("pause NOT confirmed"), 3)
        self.assertEqual(self.events.read_text().split().count("pause-unconfirmed:failing"), 3)

    def test_stop_needs_a_reported_printing_state(self):
        self.scores.extend([[]] * 35 + [FAIL] * 15)
        self.report(reported_progress_pct=40.0)  # watcher started mid-print

        def script(step):
            self.report(reported_progress_pct=40.0)

        self.assertEqual(self.run_watch(self.args(on_failing="stop", frames=50), script), 0)
        self.assertEqual(self.commands(), [])
        self.assertEqual(self.out.getvalue().count("stop NOT sent: No recent matching print state."), 1)
        self.assertEqual(self.events.read_text().split().count("stop-refused:failing"), 1)

    def test_no_frames_means_blind_not_ok(self):
        self.camera.jpeg = None
        self.report(print_state="printing")
        self.assertEqual(self.run_watch(self.args(frames=6)), 0)
        text = self.out.getvalue()
        self.assertIn("not watching: camera: Waiting for video…", text)
        self.assertIn("BLIND for 3 frames", text)
        self.assertEqual(self.seen, [])

    def test_printer_choice_and_local_only(self):
        with setup.database(self.slicer.registry.file) as db:
            db.execute("INSERT INTO printers VALUES ('p2','other','Shelf M5','192.168.1.51',0)")
        self.assertEqual(self.run_watch(self.args()), 2)
        self.assertIn("'Desk M5', 'Shelf M5'", self.out.getvalue())
        self.report(print_state="printing")
        self.assertEqual(self.run_watch(self.args(printer="Desk M5", frames=2)), 0)
        self.assertEqual(self.run_watch(self.args(liberator_url="http://192.168.1.9:4472")), 2)

    def test_frame_handoff_serves_one_secret_path(self):
        frames = w.FrameServer("127.0.0.1", "127.0.0.1")
        self.addCleanup(frames.close)
        frames.jpeg = JPEG
        self.assertEqual(urllib.request.urlopen(frames.url).read(), JPEG)
        with self.assertRaises(urllib.error.HTTPError):
            urllib.request.urlopen(frames.url.rsplit("/", 2)[0] + "/guess/frame.jpg")


if __name__ == "__main__":
    unittest.main()
