import importlib.util
import json
import os
import socket
import ssl
import threading
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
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
    def test_refuse_remote_engine(self):
        with self.assertRaises(ValueError):
            broker.compose("up", "-d")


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
