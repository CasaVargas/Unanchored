from http.client import HTTPConnection
import json
from pathlib import Path
import tempfile
from threading import Thread
import unittest
from unittest.mock import patch

from tools import printer_link as link, slicer


class TransferTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        db = link.setup.Registry(Path(tmp.name), lambda host: "fixture")
        ticket = db.action("check", {"ip": "192.168.1.10"})
        self.pid = db.action("save", dict(ticket=ticket["ticket"], name="Test"))["printers"][0]["id"]
        server = slicer.ThreadingHTTPServer(("127.0.0.1", 0), slicer.Handler)
        server.registry = db
        server.verified = None
        server.job = ("current", b"fixture")
        self.server = server
        Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

    def post(self, op, **payload):
        host = f"127.0.0.1:{self.server.server_port}"
        conn = HTTPConnection(host, timeout=3)
        self.addCleanup(conn.close)
        conn.request("POST", "/printer/" + op, json.dumps(dict(id=self.pid, **payload)),
                     {"Origin": "http://" + host, "X-Liberator": "slice"})
        return conn.getresponse().status

    @patch.object(link, "run_session", return_value={})
    def test_only_current_confirmed_slice_once(self, run):
        self.assertEqual(self.post("transfer", replace=True, token="current"), 400)
        self.assertEqual(self.post("connect"), 200)
        self.assertEqual(self.post("transfer", replace=False, token="current"), 400)
        self.assertEqual(self.post("transfer", replace=True, token="old"), 400)
        self.assertEqual(run.call_count, 1)
        self.assertEqual(self.post("transfer", replace=True, token="current"), 200)
        run.assert_called_with(self.server.registry, self.pid, b"fixture")
        self.assertEqual(self.post("transfer", replace=True, token="current"), 400)
        self.assertEqual(run.call_count, 2)

    @patch.object(link, "run_session", return_value={})
    def test_explicit_start_only(self, run):
        self.assertEqual(self.post("connect"), 200)
        self.assertEqual(self.post("start", replace=True, token="current"), 400)
        self.assertEqual(self.post("start", confirm="PRINT", token="current"), 400)
        self.assertEqual(self.post("start", replace=True, token="current", confirm="PRINT"), 200)
        run.assert_called_with(self.server.registry, self.pid, b"fixture", start=True)
        self.assertIsNone(self.server.job)

    @patch.object(link.setup, "discover", return_value=b"wrong")
    @patch.object(link.local, "protocol")
    def test_identity_change_before_upload(self, protocol, discover):
        with self.assertRaises(ValueError):
            link.exchange("192.168.1.10", "fixture", "ignored.gcode")
        protocol.assert_not_called()
