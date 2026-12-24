import http.client
import importlib.util
import os
import socket
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

spec = importlib.util.spec_from_file_location(
    "setup_server", Path(__file__).resolve().parents[1] / "docker/setup_server.py")
setup = importlib.util.module_from_spec(spec)
spec.loader.exec_module(setup)
REPLY = bytes.fromhex("f141001454455354414243000000007b4142434445000000")


class PrinterSetup(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)
        self.device = "first"
        self.db = setup.Registry(self.path, lambda ip: self.device)

    def check(self, ip="192.168.1.55"):
        return self.db.action("check", {"ip": ip})["ticket"]

    def save(self, ticket):
        return self.db.action("save", {"name": "Office", "ticket": ticket})["printers"][0]

    def test_core_lan_error_wording(self):
        class Broken:
            def action(self, op, body):
                raise OSError
        mine = {"error": "LAN unavailable. Check this computer's network and the printer's address."}
        self.assertEqual(setup.run_action(Broken(), "check", {}, "hint", lan_error=mine), (503, mine))
        code, answer = setup.run_action(Broken(), "check", {}, "hint")
        self.assertEqual((code, answer), (503, setup.LAN_ERROR))

    def test_no_reply_answer_is_flagged(self):
        def failing(error):
            class Broken:
                def action(self, op, body):
                    raise error
            return setup.run_action(Broken(), "check", {}, "hint")
        code, answer = failing(setup.NoReply("No UDP reply."))
        self.assertEqual((code, answer), (400, {"error": "No UDP reply. hint", "noReply": True}))
        for error in (setup.SetupError("Bad address."), ValueError()):
            code, answer = failing(error)
            self.assertEqual(code, 400)
            self.assertNotIn("noReply", answer)

    def test_lan_only(self):
        for host in ("8.8.8.8", "localhost", "::1", "127.0.0.1", "169.254.1.1",
                     "172.32.0.1", None, 1, "192.168.0.0/24"):
            with self.assertRaises(setup.SetupError):
                self.check(host)

    def test_udp_reply(self):
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as udp:
            udp.bind(("127.0.0.1", 0))
            udp.settimeout(3)
            requests = []

            def respond():
                data, peer = udp.recvfrom(64)
                requests.append(data)
                udp.sendto(REPLY[:8], peer)
                udp.sendto(REPLY, peer)

            worker = threading.Thread(target=respond, daemon=True)
            worker.start()
            with patch.object(setup, "address", return_value="127.0.0.1"), \
                    patch.object(setup, "PORT", udp.getsockname()[1]):
                self.assertEqual(setup.probe("test"), setup.identity(REPLY))
            worker.join()
            self.assertEqual(requests, [bytes.fromhex("f1300000")])
        for packet in (REPLY[:-1], REPLY + b"!", b"fake" + REPLY[4:], REPLY[:4]+bytes(20)):
            self.assertIsNone(setup.identity(packet))

    def test_refused_udp_counts_as_no_reply(self):
        # Windows reports "nothing listens there" as ConnectionResetError on the next read.
        with patch.object(setup.socket, "socket") as made:
            sock = made.return_value.__enter__.return_value
            sock.recvfrom.side_effect = [ConnectionResetError, setup.socket.timeout] * 2
            with self.assertRaises(setup.NoReply):
                setup.discover("192.168.1.50")
        self.assertEqual(sock.sendto.call_count, 2)

    def test_registry_file_is_closed_after_each_use(self):
        with setup.database(self.path / "x.sqlite3") as db:
            db.execute("CREATE TABLE t (a)")
        with self.assertRaises(setup.sqlite3.ProgrammingError):
            db.execute("SELECT 1")

    def test_changed_before_save(self):
        ticket = self.check()
        self.device = "second"
        with self.assertRaisesRegex(setup.SetupError, "changed"):
            self.save(ticket)
        self.assertFalse(self.db.listing())

    def test_expired(self):
        ticket = self.check()
        with patch.object(setup.time, "monotonic", return_value=float("inf")):
            with self.assertRaisesRegex(setup.SetupError, "expired"):
                self.save(ticket)

    def test_persistence_and_address_update(self):
        ticket = self.check()
        printer = self.save(ticket)
        with self.assertRaises(setup.SetupError):
            self.save(ticket)
        self.assertEqual(setup.Registry(self.path).listing(), [printer])
        updated = self.save(self.check("10.0.0.2"))
        self.assertEqual(updated["id"], printer["id"])
        self.assertEqual(updated["ip"], "10.0.0.2")
        self.db.action("recheck", updated)
        self.device = "second"
        with self.assertRaisesRegex(setup.SetupError, "changed"):
            self.db.action("recheck", updated)
        with self.assertRaisesRegex(setup.SetupError, "different printer"):
            self.save(self.check("10.0.0.2"))
        self.db.action("forget", updated)
        self.assertFalse(self.db.listing())

    def test_http_guards(self):
        httpd = setup.server(self.db, port=0)
        self.addCleanup(httpd.server_close)
        threading.Thread(target=httpd.serve_forever, daemon=True).start()
        self.addCleanup(httpd.shutdown)
        client = http.client.HTTPConnection(*httpd.server_address, timeout=3)
        self.addCleanup(client.close)
        client.request("GET", "/health")
        self.assertEqual(client.getresponse().status, 200)
        client.request("GET", "/", headers={"Host": "other.invalid"})
        self.assertEqual(client.getresponse().status, 403)
        headers = {"Content-Type": "application/json", "X-Liberator": "setup"}
        for origin, status in [("https://other.invalid", 403),
                               (f"http://127.0.0.1:{httpd.server_port}", 200)]:
            headers["Origin"] = origin
            client.request("POST", "/api/check", '{"ip":"10.0.0.1"}', headers)
            self.assertEqual(client.getresponse().status, status)

    def test_null_padding(self):
        padded = REPLY[:4] + b"TEST" + bytes(4) + REPLY[12:16] + b"AB" + bytes(6)
        self.assertTrue(setup.identity(padded))
        self.assertIsNone(setup.identity(padded[:6] + bytes(1) + padded[7:]))

    def test_silence_vs_unknown_reply(self):
        with patch.object(setup.socket, "socket") as make:
            sock = make.return_value.__enter__.return_value
            sock.recvfrom.side_effect = socket.timeout()
            with self.assertRaises(setup.NoReply):
                setup.probe("10.1.1.1")
            self.assertEqual(sock.sendto.call_count, 2)
            sock.recvfrom.side_effect = [(b"unknown", ("10.1.1.1", 1234)),
                                         socket.timeout(), socket.timeout()]
            with self.assertRaisesRegex(setup.SetupError, "7 bytes"):
                setup.probe("10.1.1.1")

    @unittest.skipIf(os.name == "nt", "the helper is for Docker on a Mac")
    def test_mac_relay(self):
        import json
        import subprocess
        import sys
        from concurrent.futures import ThreadPoolExecutor

        code = "import setup_server as s; s.relay(('127.0.0.1', 0))"
        with subprocess.Popen([sys.executable, "-c", code], cwd=setup.ROOT,
                              stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              text=True) as proc, ThreadPoolExecutor(1) as pool:
            try:
                ready, port = proc.stdout.readline().split()
                self.assertEqual(ready, "READY")
                endpoint = ("127.0.0.1", int(port))
                db = setup.Registry(self.path, lambda ip: setup.check_via_mac(ip, endpoint))

                def run(action, body, result):
                    job = pool.submit(db.action, action, body)
                    self.assertEqual(proc.stdout.readline(), "192.168.1.115\n")
                    print(json.dumps(result), file=proc.stdin, flush=True)
                    return job.result(timeout=7)

                reply = {"fingerprint": "a" * 64}
                ticket = run("check", {"ip": "192.168.1.115"}, reply)["ticket"]
                row = run("save", {"ticket": ticket, "name": "Office"}, reply)["printers"][0]
                run("recheck", row, reply)
                with self.assertRaisesRegex(setup.SetupError, "changed"):
                    run("recheck", row, {"fingerprint": "b" * 64})
                with self.assertRaisesRegex(setup.SetupError, "No UDP"):
                    run("recheck", row, {"error": "No UDP reply"})
            finally:
                proc.stdin.close()
                proc.wait(timeout=4)
        with patch.object(setup, "probe", return_value="direct"):
            self.assertEqual(setup.check_via_mac("10.1.1.1", endpoint), "direct")
