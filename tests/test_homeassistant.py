import os
from http.client import HTTPConnection
import json
from pathlib import Path
import socket
import stat
import tempfile
from threading import Thread
import time
import unittest

from tools import homeassistant as ha, slicer

SERIAL = "AK7ZRM2C12345678"


class Broker:
    """A stand-in broker on loopback. Records every packet. Answers CONNECT only."""
    def __init__(self, answer=0):
        self.sock = socket.create_server(("127.0.0.1", 0))
        self.port = self.sock.getsockname()[1]
        self.answer, self.packets, self.raw = answer, [], b""
        Thread(target=self.serve, daemon=True).start()

    def serve(self):
        while True:
            try:
                conn, _ = self.sock.accept()
            except OSError:
                return
            Thread(target=self.read, args=(conn,), daemon=True).start()

    def read(self, conn):
        buffer = b""
        with conn:
            while True:
                try:
                    chunk = conn.recv(65536)
                except OSError:
                    return
                if not chunk:
                    return
                self.raw += chunk
                buffer += chunk
                while True:
                    size, shift, used = 0, 0, 1
                    while used < len(buffer):
                        size |= (buffer[used] & 127) << shift
                        shift += 7
                        used += 1
                        if not buffer[used - 1] & 128:
                            break
                    else:
                        break
                    if len(buffer) < used + size:
                        break
                    head, body, buffer = buffer[0], buffer[used:used + size], buffer[used + size:]
                    self.packets.append(self.parse(head, body))
                    if head == 0x10:
                        conn.sendall(bytes([0x20, 2, 0, self.answer]))

    @staticmethod
    def parse(head, body):
        kind = head >> 4
        if kind == 3:
            size = int.from_bytes(body[:2], "big")
            return {"kind": "publish", "retain": bool(head & 1), "qos": (head >> 1) & 3,
                    "topic": body[2:2 + size].decode(), "payload": body[2 + size:].decode()}
        if kind == 1:
            return {"kind": "connect", "flags": body[7], "body": body}
        return {"kind": {8: "subscribe", 12: "ping", 14: "disconnect"}.get(kind, kind)}

    def published(self):
        return [p for p in self.packets if p["kind"] == "publish"]

    def close(self):
        self.sock.close()


def wait(check, seconds=5):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if check():
            return True
        time.sleep(0.02)
    return False


class Payloads(unittest.TestCase):
    def test_discovery_is_eight_read_only_sensors_with_no_identity(self):
        found = ha.discovery()
        self.assertEqual([topic for topic, _ in found],
                         [f"homeassistant/sensor/liberator_m5/{key}/config" for key in
                          ("print_state", "progress", "nozzle", "nozzle_target", "bed", "bed_target", "layer", "time_left")])
        for topic, payload in found:
            entry = json.loads(payload)
            self.assertEqual((entry["state_topic"], entry["availability_topic"], entry["device"]["identifiers"]),
                             ("liberator/m5/state", "liberator/m5/availability", ["liberator_m5"]))
            self.assertTrue(entry["unique_id"].startswith("liberator_m5_"))
            for banned in ("command_topic", "payload_press", "json_attributes_topic", "connections", "serial_number"):
                self.assertNotIn(banned, payload)
        self.assertFalse(any("/button/" in t or "/switch/" in t or "/number/" in t for t, _ in found))
        nozzle = json.loads(dict(found)["homeassistant/sensor/liberator_m5/nozzle/config"])
        self.assertEqual((nozzle["device_class"], nozzle["unit_of_measurement"], nozzle["value_template"]),
                         ("temperature", "°C", "{{ value_json.nozzle }}"))
        left = json.loads(dict(found)["homeassistant/sensor/liberator_m5/time_left/config"])
        self.assertEqual((left["device_class"], left["unit_of_measurement"]), ("duration", "s"))

    def test_state_message(self):
        values = {"print_state": "printing", "reported_progress_pct": 25.0, "nozzle_c": 214.96, "nozzle_target_c": 215.0,
                  "bed_c": 60.02, "bed_target_c": 60.0, "layer": 12, "z_reported": 5, "level_point": 3}
        self.assertEqual(ha.state(values, {"seconds": 4000, "elapsed_s": 900, "start_seen": True}),
                         {"print_state": "printing", "progress": 25.0, "nozzle": 215.0, "nozzle_target": 215.0,
                          "bed": 60.0, "bed_target": 60.0, "layer": 12, "time_left": 3000})    # the slicer's time, scaled
        self.assertEqual(ha.state(values, {"seconds": None, "elapsed_s": 900, "start_seen": True})["time_left"], 2700)
        self.assertIsNone(ha.state(values, {"seconds": None, "elapsed_s": 900, "start_seen": False})["time_left"])
        self.assertIsNone(ha.state(values, None)["time_left"])
        self.assertIsNone(ha.state(dict(values, reported_progress_pct=2.0), {"elapsed_s": 60, "start_seen": True})["time_left"])
        empty = ha.state({})
        self.assertEqual((empty["print_state"], set(v for k, v in empty.items() if k != "print_state")), ("unknown", {None}))
        self.assertEqual(ha.state({"print_state": SERIAL, "layer": "x", "nozzle_c": "hot"})["print_state"], "unknown")
        self.assertEqual(ha.state(None)["print_state"], "unknown")


class Publishing(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.store = Path(tmp.name) / "data/homeassistant.json"
        self.broker = Broker()
        self.addCleanup(self.broker.close)
        self.values, self.job = {"print_state": "printing", "reported_progress_pct": 10.0, "nozzle_c": 210.0}, None
        self.bridge = ha.Bridge(lambda: (self.values, self.job), self.store, pause=0.05)
        self.addCleanup(self.bridge.stop)

    def settings(self, **more):
        return dict({"enabled": True, "host": "127.0.0.1", "port": self.broker.port}, **more)

    def test_off_by_default(self):
        self.bridge.start()
        time.sleep(0.2)
        self.assertEqual((self.broker.packets, self.bridge.public()["enabled"], self.bridge.public()["running"]),
                         ([], False, False))
        self.assertFalse(self.store.exists())

    def test_publishes_discovery_state_and_availability_and_never_subscribes(self):
        shown = self.bridge.save(self.settings(user="ha", password="broker-secret"))
        if os.name != "nt":          # Windows has no POSIX modes
            self.assertEqual(stat.S_IMODE(self.store.stat().st_mode), 0o600)
        self.assertEqual((shown["password_set"], "broker-secret" in json.dumps(shown)), (True, False))
        self.assertTrue(wait(lambda: any(p["topic"] == ha.STATE for p in self.broker.published())))
        connect = self.broker.packets[0]
        self.assertEqual(connect["kind"], "connect")
        self.assertEqual(connect["flags"] & 0xE6, 0xE6)                 # user, password, will retain, will, clean
        self.assertIn(b"liberator/m5/availability", connect["body"])    # the last will says offline
        sent = self.broker.published()
        self.assertEqual([p["topic"] for p in sent[:8]], [t for t, _ in ha.discovery()])
        self.assertTrue(all(p["retain"] and p["qos"] == 0 for p in sent[:8]))
        self.assertEqual((sent[8]["topic"], sent[8]["payload"], sent[8]["retain"]), (ha.AVAILABILITY, "online", True))
        self.assertEqual(json.loads(sent[9]["payload"])["progress"], 10.0)
        self.values = dict(self.values, reported_progress_pct=11.0)
        self.assertTrue(wait(lambda: len([p for p in self.broker.published() if p["topic"] == ha.STATE]) == 2))
        time.sleep(0.3)                                                 # unchanged values are not sent again
        self.assertEqual(len([p for p in self.broker.published() if p["topic"] == ha.STATE]), 2)
        self.values = None                                              # the monitor went off
        self.assertTrue(wait(lambda: self.broker.published()[-1]["payload"] == "offline"))
        self.bridge.stop()
        self.assertTrue(wait(lambda: self.broker.packets[-1]["kind"] == "disconnect"))
        self.assertEqual({p["kind"] for p in self.broker.packets}, {"connect", "publish", "disconnect"})
        self.assertTrue(all(p["topic"].startswith(("homeassistant/sensor/liberator_m5/", "liberator/m5/"))
                            for p in self.broker.published()))

    def test_no_identity_reaches_the_broker(self):
        self.values = {"print_state": "printing", "serial": SERIAL, "sn": SERIAL, "ip": "192.168.1.77", "nozzle_c": 200.0}
        self.job = {"name": SERIAL + ".gcode", "seconds": 100, "elapsed_s": 5, "start_seen": True}
        self.bridge.save(self.settings())
        self.assertTrue(wait(lambda: any(p["topic"] == ha.STATE for p in self.broker.published())))
        self.bridge.stop()
        self.assertNotIn(SERIAL.encode(), self.broker.raw)
        self.assertNotIn(b"192.168.1.77", self.broker.raw)
        self.assertNotIn(b".gcode", self.broker.raw)

    def test_refused_login_is_reported_and_remove_clears_the_sensors(self):
        self.broker.answer = 5
        self.bridge.save(self.settings())
        self.assertTrue(wait(lambda: "refused the connection" in self.bridge.public()["status"]))
        self.assertEqual(self.broker.published(), [])
        self.bridge.stop()                                              # so no retry lands while the answer changes
        self.broker.packets.clear()
        self.broker.answer = 0
        self.bridge.remove()
        self.assertTrue(wait(lambda: len(self.broker.published()) >= 9))
        cleared = self.broker.published()
        self.assertEqual([(p["topic"], p["payload"], p["retain"]) for p in cleared],
                         [(t, "", True) for t, _ in ha.discovery()] + [(ha.AVAILABILITY, "", True)])
        self.assertEqual((self.bridge.public()["enabled"], self.bridge.public()["running"]), (False, False))

    def test_settings_refusals(self):
        for bad in ({"enabled": True}, {"host": "broker.example.com"}, {"host": "8.8.8.8"}, {"host": "mqtt://nas.local"},
                    {"host": "nas.local:1883"}, {"host": "user@nas.local"}, {"host": "nas.local", "port": 0},
                    {"host": "nas.local", "port": "1883"}, {"host": "nas.local", "user": "x" * 200}, [], None):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.bridge.save(bad)
        self.assertFalse(self.store.exists())
        saved = self.bridge.save({"host": "nas.local", "user": "ha", "password": "pw"})       # stored, not enabled
        self.assertEqual((saved["enabled"], saved["running"], saved["password_set"]), (False, False, True))
        self.assertEqual(self.bridge.save({"host": "nas.local", "user": "ha", "password": ""})["password_set"], True)
        self.assertEqual(self.bridge.save({"host": "nas.local"})["password_set"], False)      # no user, no password kept
        self.assertEqual(self.broker.packets, [])


class Route(unittest.TestCase):
    def test_route(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        broker = Broker()
        self.addCleanup(broker.close)
        server = slicer.ThreadingHTTPServer(("127.0.0.1", 0), slicer.Handler)
        server.registry, server.verified, server.job = None, None, None
        server.bridge = ha.Bridge(lambda: ({"print_state": "ended"}, None), Path(tmp.name) / "ha.json", pause=0.05)
        Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.addCleanup(server.bridge.stop)
        host = f"127.0.0.1:{server.server_port}"

        def post(**payload):
            conn = HTTPConnection(host, timeout=10)
            self.addCleanup(conn.close)
            conn.request("POST", "/printer/homeassistant", json.dumps(payload), {"Origin": "http://" + host, "X-Liberator": "slice"})
            res = conn.getresponse()
            body = res.read()
            return res.status, json.loads(body) if res.status == 200 else body.decode()
        self.assertEqual(post(action="status")[1]["enabled"], False)
        self.assertEqual(post(action="save", settings={"enabled": True, "host": "example.com"})[0], 400)
        status, got = post(action="save", settings={"enabled": True, "host": "127.0.0.1", "port": broker.port,
                                                     "user": "ha", "password": "pw"})
        self.assertEqual((status, got["enabled"], got["password_set"], "pw" in json.dumps(got)), (200, True, True, False))
        self.assertTrue(wait(lambda: any(p["topic"] == ha.STATE for p in broker.published())))
        self.assertEqual(post(action="remove")[0], 400)                 # needs confirmation
        self.assertEqual(post(action="remove", confirm=True)[1]["enabled"], False)
        self.assertEqual(post(action="press")[0], 400)


if __name__ == "__main__":
    unittest.main()
