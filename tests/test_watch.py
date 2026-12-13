import argparse
import datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
import io
import json
from pathlib import Path
import tempfile
import threading
import unittest
import urllib.parse

from tools import watch as w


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


class WatchLoop(unittest.TestCase):
    def setUp(self):
        self.seen = []
        scores = self.scores = []
        seen = self.seen

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                query = urllib.parse.urlparse(self.path)
                seen.append((query.path, urllib.parse.parse_qs(query.query),
                             self.headers.get("Authorization")))
                body = json.dumps({"detections": scores.pop(0) if scores else []}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(body)

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def args(self, tmp, **extra):
        base = dict(image_url="http://cam.local/api/snapshot", token="t",
                    ml_api=f"http://127.0.0.1:{self.server.server_port}",
                    interval=0, sensitivity=1.0, frames=80, max_errors=3,
                    on_alert=None, log_dir=Path(tmp), verbose=False)
        base.update(extra)
        return argparse.Namespace(**base)

    def test_alert_command_log_and_request_shape(self):
        self.scores.extend([[]] * 50 + [[["failure", 0.9, [0, 0, 1, 1]], ["failure", 0.8, [2, 2, 1, 1]]]] * 30)
        with tempfile.TemporaryDirectory() as tmp:
            flag = Path(tmp) / "alerts"
            args = self.args(tmp, on_alert=f'echo "$LIBERATOR_WATCH_LEVEL" >> "{flag}"')
            out = io.StringIO()
            fixed = datetime.datetime(2026, 12, 12, 22, 0, tzinfo=datetime.timezone.utc)
            self.assertEqual(w.run(args, sleep=lambda s: None, now=lambda: fixed, out=out), 0)
            self.assertEqual(flag.read_text().split(), ["warning", "failing"])
            log = (Path(tmp) / "2026-12-12.jsonl").read_text().splitlines()
            self.assertEqual(len(log), 80)
            self.assertEqual(json.loads(log[-1])["level"], "failing")
        path, query, auth = self.seen[0]
        self.assertEqual(path, "/p/")
        self.assertEqual(query["img"], ["http://cam.local/api/snapshot"])
        self.assertEqual(auth, "Bearer t")
        self.assertIn("failing", out.getvalue())

    def test_stops_after_repeated_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            args = self.args(tmp, ml_api="http://127.0.0.1:9", frames=None)
            out = io.StringIO()
            self.assertEqual(w.run(args, sleep=lambda s: None, out=out), 2)
            self.assertIn("stopping after 3", out.getvalue())


if __name__ == "__main__":
    unittest.main()
