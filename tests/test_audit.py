import json
from http.server import BaseHTTPRequestHandler, HTTPServer
import threading
import unittest

from tools.audit import audit, LocalAPI


class AuditTests(unittest.TestCase):
    def setUp(self):
        self.routes = {
            "/api/version": {"api": "0.1"},
            "/api/printers": {"active_index": 0, "locked": True, "printers": [
                {"index": 0, "supported": True, "sn": "private-serial"},
                {"index": 1, "supported": True, "sn": "other"}]},
            "/api/printers/lan-search": {"active_printer": {"updated": True, "duid": "private-id"},
                                         "discovered": [{"duid": "private-id"}]},
            "/api/printer?printer_index=0": {
                "state": {"flags": {"operational": True}},
                "temperature": {"tool0": {"actual": 23}, "bed": {"actual": 22}}},
            "/api/settings/camera?printer_index=0": {"camera": {"effective_source": "printer"}},
            "/api/snapshot?printer_index=0": b"\xff\xd8\xff" + b"x"*200 + b"\xff\xd9"
        }
        self.calls = []
        calls, routes = self.calls, self.routes

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                calls.append((self.command, self.path))
                value = routes.get(self.path, 404)
                if callable(value):
                    value = value()
                if isinstance(value, int):
                    self.send_response(value)
                    self.send_header("Location", "/should-never-follow")
                    self.end_headers()
                    return
                self.send_response(200)
                image = isinstance(value, bytes)
                self.send_header("Content-Type", "image/jpeg" if image else "application/json")
                self.end_headers()
                self.wfile.write(value if image else json.dumps(value).encode())

            do_POST = do_GET

        server = HTTPServer(("127.0.0.1", 0), Handler)
        self.addCleanup(server.server_close)
        thread = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        self.api = LocalAPI(server.server_port)

    def test_isolation_never_inferred(self):
        report = audit(self.api, 0, True, True, True)
        self.assertEqual(report["cloud_independence"], "unproven")
        self.assertNotIn("private", json.dumps(report))
        for key in ("discovery", "telemetry", "camera"):
            self.assertEqual(report["checks"][key], "observed")
        self.assertEqual(report["checks"]["print_start"], "untested")
        self.assertEqual([p for m, p in self.calls if m == "POST"], ["/api/printers/lan-search"])

    def test_version_does_not_prove_telemetry(self):
        self.routes["/api/printer?printer_index=0"] = 409
        checks = audit(self.api, 0)["checks"]
        self.assertEqual(checks["server"], "observed")
        self.assertEqual(checks["telemetry"], "http_409")
        self.assertTrue(all(m == "GET" for m, p in self.calls))

    def test_no_redirect(self):
        self.routes["/api/version"] = 302
        self.assertEqual(audit(self.api, 0)["checks"]["server"], "http_302")
        self.assertEqual(len(self.calls), 1)

    def test_wrong_target(self):
        self.assertEqual(audit(self.api, 1)["checks"]["telemetry"], "untested")
        self.routes["/api/printers"]["locked"] = False
        self.assertEqual(audit(self.api, 0)["checks"]["telemetry"], "untested")

    def test_changed_target(self):
        first = self.routes["/api/printers"]
        second = dict(first, active_index=1)
        self.routes["/api/printers"] = iter([first, second]).__next__
        checks = audit(self.api, 0)["checks"]
        self.assertEqual(checks["telemetry"], "discarded_target_changed")

    def test_external_camera_and_stale_discovery(self):
        self.routes["/api/settings/camera?printer_index=0"]["camera"]["effective_source"] = "external"
        self.routes["/api/printers/lan-search"]["active_printer"]["updated"] = False
        checks = audit(self.api, 0, discover=True, camera=True)["checks"]
        self.assertEqual(checks["discovery"], "not_observed")
        self.assertEqual(checks["camera"], "internal_camera_unavailable")
        self.assertFalse(any("snapshot" in p for m, p in self.calls))

    def test_broken_responses(self):
        self.routes["/api/printer?printer_index=0"] = {}
        self.routes["/api/snapshot?printer_index=0"] = b"bad"
        checks = audit(self.api, 0, camera=True)["checks"]
        self.assertEqual(checks["telemetry"], "invalid_response")
        self.assertEqual(checks["camera"], "not_observed")

    def test_auth_failure(self):
        self.routes["/api/printers"] = 401
        checks = audit(self.api, 0, discover=True)["checks"]
        self.assertEqual(checks["target"], "http_401")
        self.assertEqual(checks["discovery"], "untested")
