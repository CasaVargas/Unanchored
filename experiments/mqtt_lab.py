"""Run a disposable, loopback-only TLS Mosquitto lab with synthetic M5 data."""
from contextlib import contextmanager
from pathlib import Path
from http.client import HTTPConnection
import threading
import json
import secrets
import shutil
import socket
import ssl
import subprocess
import sys
import tempfile
import time
import unittest
from uuid import uuid4

import paho.mqtt.client as mqtt

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from tools import dashboard, local, telemetry

HOST = "127.0.0.1"
TOPIC = "/phone/maker/LABM5/notice"
KEY = secrets.token_bytes(32)


def certificates(directory):
    def openssl(*args):
        subprocess.run(["openssl", *args], cwd=directory, check=True,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    openssl("req", "-new", "-newkey", "rsa:2048", "-nodes", "-x509", "-days", "1",
            "-subj", "/CN=LiberatorLab", "-keyout", "ca.key", "-out", "ca.pem",
            "-addext", "basicConstraints=critical,CA:TRUE")
    for name in ("broker", "fixture", "reader"):
        purpose = "serverAuth\nsubjectAltName=IP:127.0.0.1" if name == "broker" else "clientAuth"
        (directory / "ext").write_text("basicConstraints=CA:FALSE\nextendedKeyUsage=" + purpose + "\n")
        openssl("req", "-new", "-newkey", "rsa:2048", "-nodes", "-subj", "/CN=" + name,
                "-keyout", name + ".key", "-out", name + ".csr")
        openssl("x509", "-req", "-in", name + ".csr", "-CA", "ca.pem", "-CAkey", "ca.key",
                "-CAcreateserial", "-days", "1", "-extfile", "ext", "-out", name + ".pem")


@contextmanager
def broker(directory):
    certificates(directory)
    with socket.socket() as sock:
        sock.bind((HOST, 0))
        port = sock.getsockname()[1]
    (directory / "acl").write_text(f"user reader\ntopic read {TOPIC}\n"
                                   f"user fixture\ntopic write {TOPIC}\n")
    (directory / "mosquitto.conf").write_text(f"""listener {port} {HOST}
allow_anonymous false
cafile ca.pem
certfile broker.pem
keyfile broker.key
require_certificate true
use_identity_as_username true
acl_file acl
persistence false
max_packet_size 66000
""")
    with subprocess.Popen(["mosquitto", "-c", "mosquitto.conf"], cwd=directory,
                          stdout=subprocess.DEVNULL, stderr=subprocess.PIPE) as proc:
        try:
            deadline = time.monotonic() + 5
            while True:
                if proc.poll() is not None:
                    raise RuntimeError(proc.stderr.read().decode())
                try:
                    with socket.create_connection((HOST, port), timeout=0.2):
                        break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise
                    time.sleep(0.05)
            yield port
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()


def context(name):
    return telemetry.tls(root / "ca.pem", root / (name + ".pem"), root / (name + ".key"))


def packet(events, key=KEY):
    return codec.MqttMsg(size=0, m3=5, m4=1, m5=2, m6=5, m7=ord("F"),
                         packet_type=codec.MqttPktType.Single, packet_num=0, time=0,
                         device_guid=str(uuid4()), padding=bytes(11),
                         data=json.dumps(events).encode()).pack(key)


def send(payload, who="fixture", retain=False):
    client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, protocol=mqtt.MQTTv311)
    client.tls_set_context(context(who))
    client.connect(HOST, port)
    client.loop_start()
    try:
        receipt = client.publish(TOPIC, payload, qos=1, retain=retain)
        receipt.wait_for_publish(timeout=3)
        if not receipt.is_published():
            raise RuntimeError("Missing broker acknowledgement")
    finally:
        client.disconnect()
        client.loop_stop()


class BrokerLab(unittest.TestCase):
    def listen(self, callback=None, tls=None):
        return telemetry.observe(telemetry.Readings(TOPIC, KEY, codec), HOST, port,
                                 tls or context("reader"), 1, callback)

    def test_temperatures_progress_layer(self):
        data = [{"commandType": 1003, "currentTemp": 21250},
                {"commandType": 1004, "currentTemp": 6010},
                {"commandType": 1001, "progress": 4321},
                {"commandType": 1052, "value": 7}]
        result = self.listen(lambda: send(packet(data)))
        self.assertEqual(result["observed"], {"nozzle_c": 212.5, "bed_c": 60.1,
                                              "reported_progress_pct": 43.21, "layer": 7})
        self.assertEqual(result["machine_state"], "unknown")
        self.assertEqual(result["print_start"], "disabled")
        self.assertNotIn("LABM5", json.dumps(result))
        print("Simulated M5 readings:", json.dumps(result["observed"], sort_keys=True))

    def test_dashboard_from_broker_to_http(self):
        feed = dashboard.Monitor(0)
        stop = threading.Event()
        reader = threading.Thread(target=dashboard.listen, daemon=True, args=(
            feed, stop, telemetry.Readings(TOPIC, KEY, codec), HOST, port, context("reader")))
        with dashboard.server(feed, 0) as http:
            web = threading.Thread(target=http.serve_forever, daemon=True)
            web.start()
            reader.start()
            try:
                deadline = time.monotonic() + 5
                while feed.snapshot()["broker"] != "subscribed":
                    if time.monotonic() >= deadline:
                        self.fail("No subscription")
                    time.sleep(0.05)
                send(packet([{"commandType": 1003, "currentTemp": 21250},
                             {"commandType": 1052, "value": 7}]))
                while not feed.snapshot()["observed"]:
                    if time.monotonic() >= deadline:
                        self.fail("No data")
                    time.sleep(0.05)
                conn = HTTPConnection(*http.server_address, timeout=2)
                try:
                    conn.request("GET", "/api/monitor", headers={"X-Liberator": "1"})
                    result = json.loads(conn.getresponse().read())
                finally:
                    conn.close()
                self.assertEqual(result["observed"], {"nozzle_c": 212.5, "layer": 7})
                self.assertEqual(result["history"]["nozzle_c"][-1][1], 212.5)
                self.assertNotIn("LABM5", json.dumps(result))
                self.assertEqual(result["print_start"], "disabled")
            finally:
                stop.set()
                http.shutdown()
                web.join(2)
                reader.join(2)
                self.assertFalse(reader.is_alive())

    def test_reader_cannot_inject(self):
        result = self.listen(lambda: send(packet({"commandType": 1052, "value": 42}), "reader"))
        self.assertEqual(result["observed"], {})

    def test_client_certificate_required(self):
        with self.assertRaises(OSError):
            self.listen(tls=ssl.create_default_context(cafile=str(root / "ca.pem")))

    def test_wrong_ca_rejected(self):
        wrong = ssl.create_default_context()
        wrong.load_cert_chain(root / "reader.pem", root / "reader.key")
        with self.assertRaises(ssl.SSLCertVerificationError):
            self.listen(tls=wrong)

    def test_retained_only_is_not_live(self):
        send(packet({"commandType": 1052, "value": 31}), retain=True)
        try:
            result = self.listen()
            self.assertEqual(result["observed"], {})
            self.assertEqual(result["ignored_messages"], 1)
        finally:
            send(b"", retain=True)

    def test_unreadable_message(self):
        result = self.listen(lambda: send(packet({"commandType": 1052, "value": 9}, bytes(32))))
        self.assertEqual(result["observed"], {})
        self.assertEqual(result["ignored_messages"], 1)


if __name__ == "__main__":
    if not all(shutil.which(cmd) for cmd in ("openssl", "mosquitto")):
        sys.exit("Install Mosquitto and OpenSSL for the isolated lab.")
    with local.protocol(), tempfile.TemporaryDirectory() as tmp:
        from libflagship import mqtt as codec
        root = Path(tmp)
        with broker(root) as port:
            unittest.main(verbosity=2)
