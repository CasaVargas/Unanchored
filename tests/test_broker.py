import importlib.util
import json
import os
import shutil
import socket
import ssl
import threading
import time
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
import unittest.mock
from unittest.mock import patch

from tools import broker


class BrokerTests(unittest.TestCase):
    def test_relay_only_accepts_the_saved_address(self):
        with broker.Relay({"host": "127.0.0.1", "printer": "192.168.1.55"}) as relay:
            self.assertFalse(relay.verify_request(None, ("192.168.1.54", 10000)))
            self.assertTrue(relay.verify_request(None, ("192.168.1.55", 10001)))

    def test_manual_config_preserved(self):
        with TemporaryDirectory() as directory:
            config = Path(directory) / "broker.json"
            config.write_text('{"port": 9876}')
            with patch.object(broker.live, "BROKER", config), self.assertRaises(ValueError):
                broker.provision("TEST", "test.invalid", "192.168.1.50", "192.168.1.60")
            self.assertEqual(json.loads(config.read_text()), {"port": 9876})

    @patch.dict("os.environ", {"DOCKER_HOST": "tcp://remote.invalid"})
    @unittest.skipIf(os.name == "nt", "the developer broker needs POSIX user ids")
    def test_refuse_remote_engine(self):
        with self.assertRaises(ValueError):
            broker.compose("up", "-d")


FAKE = """#!{python}
import json, sys, time
open({record!r}, "w").write(json.dumps(sys.argv[1:]))
time.sleep(60)
"""


# Windows cannot run a script as a program. test_real_mosquitto_handshake runs there.
needs_script = unittest.skipIf(os.name == "nt", "the fake broker is a script")


class Native(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "Jörg Application Support"     # non-ASCII, as a Windows user name can be
        (self.root / "bin").mkdir(parents=True)
        self.record = self.root / "argv.json"
        self.fake = self.root / ("bin/mosquitto.exe" if os.name == "nt" else "bin/mosquitto")
        import sys
        self.fake.write_text(FAKE.format(python=sys.executable, record=str(self.record)))
        self.fake.chmod(0o755)
        self.home = self.root / "mqtt"
        (self.home / "server").mkdir(parents=True)

    def started(self):
        runner = broker.NativeRunner(self.fake, self.home)
        self.addCleanup(runner.stop)
        runner.start()
        for _ in range(100):
            if self.record.exists() and self.record.read_text():
                break
            time.sleep(.05)
        return runner

    def test_conf_native_listeners_loopback(self):
        text = broker.mosquitto_conf("/x y", "8883 127.0.0.1", "18789 127.0.0.1")
        self.assertIn("listener 8883 127.0.0.1", text)
        self.assertIn("listener 18789 127.0.0.1", text)
        self.assertIn("certfile /x y/broker.pem", text)
        self.assertNotIn("/config", text)

    def test_conf_logs_no_warnings(self):
        # Mosquitto 2.1 warns about every ACL pattern line, and those name the serial.
        text = broker.mosquitto_conf("/x", "8883", "8789")
        self.assertIn("log_type error", text)
        self.assertNotIn("log_type warning", text)

    @unittest.skipIf(os.name == "nt", "POSIX modes")
    def test_native_log_private(self):
        self.started()
        self.assertEqual((self.home / "broker.log").stat().st_mode & 0o777, 0o600)

    def test_runner_prefers_native(self):
        with patch.dict("os.environ", {"UNANCHORED_BIN": str(self.fake.parent)}):
            self.assertIsInstance(broker.runner(), broker.NativeRunner)

    def test_bundled_without_mosquitto_message(self):
        with patch.dict("os.environ", {"UNANCHORED_BUNDLED": "1"}), \
                patch.object(broker.paths, "tool", return_value=None):
            with self.assertRaises(ValueError) as caught:
                broker.runner()
        self.assertIn("Reinstall Unanchored", str(caught.exception))

    def test_developer_mode_falls_back_to_docker(self):
        with patch.dict("os.environ", {"UNANCHORED_BUNDLED": "0"}), \
                patch.object(broker.paths, "tool", return_value=None):
            self.assertIsInstance(broker.runner(), broker.DockerRunner)

    @needs_script
    def test_native_start_stop_no_orphan(self):
        runner = self.started()
        self.assertEqual(json.loads(self.record.read_text()),
                         ["-c", str(self.home / "server/native.conf")])
        process = runner.process
        runner.start()
        self.assertIs(runner.process, process)
        manager = broker.Manager()
        manager.runner = runner
        manager.close()
        self.assertIsNotNone(process.poll())

    def test_close_ignores_docker(self):
        manager = broker.Manager()
        manager.runner = broker.DockerRunner()
        with patch.object(broker, "compose", side_effect=ValueError("no")) as compose:
            manager.close()
        compose.assert_not_called()

    def managed(self):
        """A Manager whose action("start") reaches the fake broker, with no printer."""
        serial = "TESTSERIAL"
        server = self.home / "server"
        for name, text in zip(("app.acl", "printer.acl"), broker.acls(serial)):
            (server / name).write_text(text)
        config = self.root / "broker.json"
        config.write_text(json.dumps(dict(managed=True, printer="127.0.0.1",
                                          host="127.0.0.1", domain=broker.HOSTS["us"])))
        profile = ({"printers": [{"sn": serial}], "account": {"region": "us"}}, 0)
        patches = [patch.object(broker, "HOME", self.home),
                   patch.object(broker.live, "BROKER", config),
                   patch.object(broker.live, "profile", return_value=profile),
                   patch.object(broker.telemetry, "profile"),
                   patch.object(broker.telemetry, "endpoint", return_value="127.0.0.1"),
                   patch.object(broker, "check_tls", return_value=True),
                   patch.object(broker, "Relay", unittest.mock.MagicMock()),
                   patch.object(broker, "runner",
                                lambda: broker.NativeRunner(self.fake, self.home))]
        for item in patches:
            item.start()
            self.addCleanup(item.stop)
        manager = broker.Manager()
        self.addCleanup(manager.close)
        return manager

    def start(self, manager):
        manager.action("start", ("127.0.0.1", "x"), [object()])

    @needs_script
    def test_concurrent_starts_spawn_one(self):
        manager = self.managed()
        spawned = []
        real = broker.subprocess.Popen

        def counting(*args, **kwargs):
            spawned.append(args)
            return real(*args, **kwargs)
        with patch.object(broker.subprocess, "Popen", counting):
            threads = [threading.Thread(target=self.start, args=(manager,)) for _ in range(2)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(10)
        self.assertEqual(len(spawned), 1)
        process = manager.runner.process
        manager.close()
        self.assertIsNotNone(process.poll())

    def test_start_after_close_spawns_nothing(self):
        manager = self.managed()
        manager.close()
        with patch.object(broker.subprocess, "Popen") as popen:
            with self.assertRaises(ValueError):
                self.start(manager)
        popen.assert_not_called()
        self.assertFalse(self.record.exists())

    @needs_script
    def test_stop_action_allows_later_start(self):
        manager = self.managed()
        self.start(manager)
        manager.action("stop", ("127.0.0.1", "x"), [object()])
        self.assertIsNone(manager.runner.process)
        self.start(manager)
        self.assertIsNotNone(manager.runner.process)

    def test_bundled_missing_protocol_message(self):
        manager = broker.Manager()
        with patch.dict("os.environ", {"UNANCHORED_BUNDLED": "1"}):
            with self.assertRaisesRegex(ValueError, "This build is missing its printer protocol. Reinstall Unanchored."):
                manager.action("start", ("127.0.0.1", "x"), None)
        with patch.dict("os.environ", {"UNANCHORED_BUNDLED": "0"}):
            with self.assertRaisesRegex(ValueError, "Install the workflow dependencies first."):
                manager.action("start", ("127.0.0.1", "x"), None)

    @needs_script
    def test_text_files_are_utf8(self):
        """Every text read and write names UTF-8, so a non-ASCII folder works on Windows too."""
        seen = []
        real_write, real_read, real_open = Path.write_text, Path.read_text, Path.open

        def write(path, data, *args, **kwargs):
            seen.append(("write", path.name, kwargs.get("encoding")))
            return real_write(path, data, *args, **kwargs)

        def read(path, *args, **kwargs):
            seen.append(("read", path.name, kwargs.get("encoding")))
            return real_read(path, *args, **kwargs)

        def opened(path, mode="r", *args, **kwargs):
            if "b" not in mode:
                seen.append(("open", path.name, kwargs.get("encoding")))
            return real_open(path, mode, *args, **kwargs)
        config = self.root / "provisioned.json"
        with patch.object(Path, "write_text", write), patch.object(Path, "read_text", read), \
                patch.object(Path, "open", opened), patch.object(broker, "make_certs"), \
                patch.object(broker, "HOME", self.root / "fresh"), patch.object(broker.live, "BROKER", config):
            broker.provision("TESTSERIAL", broker.HOSTS["us"], "192.168.1.50", "127.0.0.1")
        manager = self.managed()
        (self.home / "server/printer.acl").write_text("stale\n", encoding="utf-8")
        with patch.object(Path, "write_text", write), patch.object(Path, "read_text", read), \
                patch.object(Path, "open", opened):
            self.start(manager)
        names = {name for _, name, _ in seen}
        self.assertTrue({"app.acl", "printer.acl", "mosquitto.conf", "native.conf",
                         "provisioned.json", "broker.json"} <= names, names)
        self.assertEqual([item for item in seen if item[2] != "utf-8"], [])

    @needs_script
    def test_start_fails_when_new_broker_exits(self):
        # A leftover broker answers the handshake while the new one exits: port in use.
        manager = self.managed()
        import sys
        self.fake.write_text(f"#!{sys.executable}\nimport sys\nsys.exit(1)\n")
        with self.assertRaises(ValueError) as caught:
            self.start(manager)
        self.assertIn("Another broker is already using port 8883", str(caught.exception))
        self.assertIn(broker.NativeRunner.hint, str(caught.exception))
        broker.Relay.assert_not_called()

    @needs_script
    def test_start_after_crash_spawns_again(self):
        manager = self.managed()
        self.start(manager)
        first = manager.runner.process
        first.kill()
        first.wait(5)
        self.start(manager)
        second = manager.runner.process
        self.assertIsNot(second, first)
        self.assertNotEqual(second.pid, first.pid)
        self.assertIsNone(second.poll())

    @unittest.skipUnless(shutil.which("mosquitto") and importlib.util.find_spec("cryptography"),
                         "needs mosquitto and cryptography")
    def test_real_mosquitto_handshake(self):
        domain = "make-mqtt.ankermake.com"
        config = self.root / "broker.json"
        with patch.object(broker, "HOME", self.home.parent / "real"), \
                patch.object(broker.live, "BROKER", config):
            options = broker.provision("TESTSERIAL", domain, "192.168.1.50", "127.0.0.1")
        runner = broker.NativeRunner(Path(shutil.which("mosquitto")), self.home.parent / "real")
        self.addCleanup(runner.stop)
        runner.start()
        deadline = time.time() + 5
        ok = False
        while time.time() < deadline and not ok:
            try:
                ok = broker.check_tls(options)
            except OSError:
                time.sleep(.1)
        self.assertTrue(ok)
        runner.stop()
        log = (self.home.parent / "real/broker.log").read_text(encoding="utf-8", errors="replace")
        self.assertNotIn("TESTSERIAL", log)


@unittest.skipUnless(importlib.util.find_spec("cryptography"), "needs cryptography")
class Certs(unittest.TestCase):
    DOMAIN = "make-mqtt.ankermake.com"

    def make(self, directory):
        base = Path(directory)
        (base / "server").mkdir()
        broker.make_certs(base, self.DOMAIN)
        return base

    def test_chain_and_extensions(self):
        from cryptography import x509
        from cryptography.x509.oid import ExtendedKeyUsageOID
        import ipaddress
        with TemporaryDirectory() as directory:
            base = self.make(directory)
            load = lambda p: x509.load_pem_x509_certificate(p.read_bytes())
            ca, srv, app = load(base / "server/ca.pem"), load(base / "server/broker.pem"), load(base / "app.pem")
            self.assertEqual(srv.issuer, ca.subject)
            self.assertEqual(app.issuer, ca.subject)
            san = srv.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
            self.assertEqual(san.get_values_for_type(x509.DNSName), [self.DOMAIN])
            self.assertEqual(san.get_values_for_type(x509.IPAddress), [ipaddress.ip_address("127.0.0.1")])
            eku = lambda c: list(c.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value)
            self.assertEqual(eku(srv), [ExtendedKeyUsageOID.SERVER_AUTH])
            self.assertEqual(eku(app), [ExtendedKeyUsageOID.CLIENT_AUTH])
            self.assertTrue(ca.extensions.get_extension_for_class(x509.BasicConstraints).value.ca)

    def test_tls_handshake_with_client_cert(self):
        with TemporaryDirectory() as directory:
            base = self.make(directory)
            server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            server.load_cert_chain(base / "server/broker.pem", base / "server/broker.key")
            server.load_verify_locations(base / "server/ca.pem")
            server.verify_mode = ssl.CERT_REQUIRED
            client = broker.telemetry.tls(base / "server/ca.pem", base / "app.pem", base / "app.key")
            seen = []

            def serve(listener):
                connection, _ = listener.accept()
                with server.wrap_socket(connection, server_side=True) as tls:
                    seen.append(tls.getpeercert()["subject"])

            with socket.socket() as listener:
                listener.bind(("127.0.0.1", 0))
                listener.listen(1)
                listener.settimeout(5)
                thread = threading.Thread(target=serve, args=(listener,))
                thread.start()
                with socket.create_connection(listener.getsockname(), timeout=5) as raw:
                    with client.wrap_socket(raw, server_hostname="127.0.0.1") as tls:
                        self.assertTrue(tls.version())
                thread.join(5)
            self.assertEqual(seen, [((("commonName", "liberator"),),)])

    @unittest.skipIf(os.name == "nt", "POSIX modes")
    def test_key_permissions(self):
        with TemporaryDirectory() as directory:
            base = self.make(directory)
            keys = list(base.rglob("*.key"))
            self.assertEqual(len(keys), 3)
            for key in keys:
                self.assertEqual(key.stat().st_mode & 0o777, 0o600)
