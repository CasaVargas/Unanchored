from http.client import HTTPConnection
import json
from pathlib import Path
import tempfile
import threading
from threading import Thread
import time
import unittest
from unittest.mock import patch

from tools import printer_link as link, slicer


class SlowRelease:
    """A lock whose release lags, as on a loaded machine."""

    def __init__(self):
        self.inner = threading.Lock()

    def acquire(self, *args, **kwargs):
        return self.inner.acquire(*args, **kwargs)

    def release(self):
        time.sleep(0.05)
        self.inner.release()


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

    @patch.object(link, "run_session", return_value={})
    def test_back_to_back_not_busy(self, run):
        """The reply goes out before the lock is released. The next call must wait, not get 409."""
        with patch.object(slicer, "BUSY", SlowRelease()):
            for _ in range(3):
                self.assertEqual(self.post("connect"), 200)
                self.assertEqual(self.post("start", replace=True, token="current"), 400)

    @patch.object(link, "run_session", return_value={})
    def test_still_busy_while_held(self, run):
        """A long slice still holds the lock: the next call gets 409 after a short wait."""
        with patch.object(slicer, "BUSY", threading.Lock()) as busy:
            busy.acquire()
            try:
                began = time.monotonic()
                self.assertEqual(self.post("connect"), 409)
                self.assertGreaterEqual(time.monotonic() - began, 0.4)
            finally:
                busy.release()
            self.assertEqual(self.post("connect"), 200)
        run.assert_called_once()

    @patch.object(link.setup, "discover", return_value=b"wrong")
    @patch.object(link.local, "protocol")
    def test_identity_change_before_upload(self, protocol, discover):
        with self.assertRaises(ValueError):
            link.exchange("192.168.1.10", "fixture", "ignored.gcode")
        protocol.assert_not_called()


class BundledChildTests(unittest.TestCase):
    def test_bundled_child_flags(self):
        import os, sys
        from unittest.mock import MagicMock
        with tempfile.TemporaryDirectory() as tmp, \
                patch.dict(os.environ, {"UNANCHORED_BUNDLED": "1"}), \
                patch.object(link, "ROOT", Path(tmp)), \
                patch.object(link, "target", return_value=("192.0.2.1", "fp")), \
                patch.object(link.subprocess, "run", return_value=MagicMock(returncode=0)) as run:
            link.run_session(None, "p1")
        cmd = run.call_args[0][0]
        self.assertEqual(cmd[:4], [Path(sys.executable), "-B", "-E", "-s"])

    def test_unbundled_child_has_no_flags(self):
        import os, sys
        from unittest.mock import MagicMock
        with tempfile.TemporaryDirectory() as tmp:
            python = Path(tmp) / "data/lan/bin/python"
            python.parent.mkdir(parents=True)
            python.touch()
            for bundled in ("0", "1"):
                with patch.dict(os.environ, {"UNANCHORED_BUNDLED": bundled}), \
                        patch.object(link, "ROOT", Path(tmp)), \
                        patch.object(link, "target", return_value=("192.0.2.1", "fp")), \
                        patch.object(link.subprocess, "run", return_value=MagicMock(returncode=0)) as run:
                    link.run_session(None, "p1")
                cmd = run.call_args[0][0]
                self.assertEqual(cmd[0], python)
                self.assertEqual(cmd[1], Path(link.__file__).resolve())
                self.assertNotIn("-B", cmd)
