from http.client import HTTPConnection
import json
import threading
import unittest
from tools.dashboard import Monitor, server


class DashboardTests(unittest.TestCase):
    def setUp(self):
        self.now = 0
        self.feed = Monitor(1, lambda: self.now)
        self.feed.connection("subscribed")

    def test_independent_expiration(self):
        self.feed.record({"nozzle_c": 201, "bed_c": 50, "layer": 4})
        self.now = 40
        self.feed.record({"nozzle_c": 201})
        self.now = 60
        snapshot = self.feed.snapshot()
        self.assertEqual(snapshot["observed"], {"nozzle_c": 201})
        self.assertEqual(snapshot["age"], {"nozzle_c": 20, "bed_c": 60, "layer": 60})
        self.assertEqual(snapshot["machine_state"], "unknown")
        self.assertEqual(snapshot["print_start"], "disabled")
        self.now = 100
        self.assertEqual(self.feed.snapshot()["observed"], {})

    def test_history_and_reconnection(self):
        self.feed.record({"nozzle_c": 123})
        self.feed.record({"nozzle_c": 125, "serial": "do not expose"})
        snapshot = self.feed.snapshot()
        self.assertEqual(snapshot["history"]["nozzle_c"], [[0, 125]])
        self.assertNotIn("serial", json.dumps(snapshot))
        self.now = 3601
        self.assertEqual(self.feed.snapshot()["history"]["nozzle_c"], [])
        self.feed.record({"nozzle_c": 210})
        self.feed.connection("disconnected")
        self.feed.record({"nozzle_c": 221})
        self.assertFalse(self.feed.snapshot()["observed"])
        self.feed.connection("subscribed")
        self.assertFalse(self.feed.snapshot()["history"]["nozzle_c"])

    def test_loopback_http(self):
        self.feed.record({"bed_c": 55})
        with server(self.feed, 0) as http:
            self.assertEqual(http.server_address[0], "127.0.0.1")
            thread = threading.Thread(target=http.serve_forever, daemon=True)
            thread.start()

            def get(path, headers=None, method="GET"):
                conn = HTTPConnection(*http.server_address, timeout=2)
                try:
                    conn.request(method, path, headers=headers or {})
                    result = conn.getresponse()
                    return result.status, result.read()
                finally:
                    conn.close()

            try:
                self.assertIn(b'data-monitor="true"', get("/")[1])
                path = "/api/monitor"
                headers = {"X-Liberator": "1"}
                self.assertEqual(json.loads(get(path, headers)[1])["observed"], {"bed_c": 55})
                self.assertEqual(get(path)[0], 404)
                self.assertEqual(get("/tools/dashboard.py")[0], 404)
                self.assertEqual(get(path, dict(headers, Host="example.org"))[0], 403)
                self.assertEqual(get(path, dict(headers, Origin="https://example.org"))[0], 403)
                self.assertEqual(get(path, headers, "POST")[0], 501)
            finally:
                http.shutdown()
                thread.join()
