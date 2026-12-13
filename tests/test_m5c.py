"""M5C support. Simulation only: no M5C has been tried."""
import hashlib
from http.client import HTTPConnection
import json
from pathlib import Path
import tempfile
from threading import Thread
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from experiments.console_lab import SimFeed
from experiments.printer_sim import Sim
from tools import control, live, packet, printer_link as link, safety, slicer, telemetry, timelapse, transport

KEY = bytes([0x5A]) * 16


def lock(data, key):            # a stand-in cipher: pad to whole blocks, then mix in the key
    fill = 16 - len(data) % 16
    return bytes(b ^ key[0] for b in data + bytes([fill]) * fill)


def unlock(cipher, key):
    plain = bytes(b ^ key[0] for b in cipher)
    return plain[:-plain[-1]]


def message(kind, content, topic="t"):
    payload = packet.frame(kind, lock(json.dumps(content).encode(), KEY), guid="g" * 36 if kind == 2 else "")
    return SimpleNamespace(topic=topic, retain=False, dup=False, payload=payload)


class Framing(unittest.TestCase):
    def test_the_short_header_is_24_bytes(self):
        cipher = bytes(range(16))
        got = packet.frame(1, cipher)
        self.assertEqual(got[:12], b"MA" + (41).to_bytes(2, "little") + bytes([5, 1, 1, 5, ord("F"), 0xC0, 0, 0]))
        self.assertEqual((got[12:24], got[24:40], len(got)), (bytes(12), cipher, 41))
        self.assertEqual(packet.checksum(got), 0)

    def test_the_long_header_is_64_bytes(self):
        cipher = bytes(32)
        got = packet.frame(2, cipher, guid="abc")
        self.assertEqual(got[:12], b"MA" + (97).to_bytes(2, "little") + bytes([5, 1, 2, 5, ord("F"), 0xC0, 0, 0]))
        self.assertEqual((got[12:16], got[16:53], got[53:64]), (bytes(4), b"abc".ljust(37, b"\0"), bytes(11)))
        self.assertEqual((got[64:96], packet.checksum(got)), (cipher, 0))

    def test_round_trip_and_refusals(self):
        for kind in (1, 2):
            got = packet.unframe(packet.frame(kind, bytes(48), packet_num=7))
            self.assertEqual((got["kind"], got["packet_type"], got["packet_num"], got["cipher"]), (kind, 0xC0, 7, bytes(48)))
        good = packet.frame(1, bytes(16))
        flipped = bytearray(good)
        flipped[30] ^= 1
        unknown = bytearray(good)
        unknown[6], unknown[-1] = 3, unknown[-1] ^ 1 ^ 3
        long_lie = bytearray(packet.frame(2, bytes(16)))
        long_lie[2], long_lie[-1] = long_lie[2] ^ 1, long_lie[-1] ^ 1
        for bad in (b"", good[:-1], bytes(flipped), b"XX" + good[2:], bytes(unknown), bytes(long_lie)):
            with self.subTest(bad=bad[:8]), self.assertRaises(ValueError):
                packet.unframe(bad)
        for args in ((3, bytes(16)), (1, b""), (1, bytes(15)), (2, bytes(16), "g" * 37), (1, bytes(65536))):
            with self.subTest(args=args[0]), self.assertRaises(ValueError):
                packet.frame(*args)
        short_lie = bytearray(good)                 # what an M5C writes in the length field is not known
        short_lie[2], short_lie[-1] = short_lie[2] ^ 1, short_lie[-1] ^ 1
        self.assertEqual(packet.unframe(bytes(short_lie))["kind"], 1)

    def test_what_is_sent_to_an_m5c(self):
        def reference(guid, data):
            return SimpleNamespace(m5=2, guid=guid, data=data)
        self.assertIs(packet.sender("m5", reference), reference)
        self.assertIs(packet.sender("m5c", reference), reference)             # the same bytes an M5 gets
        self.assertEqual(packet.SEND, {"m5": 2, "m5c": 2})
        with patch.dict(packet.SEND, {"m5c": 1}):                             # only if a tester finds it is needed
            built = packet.sender("m5c", reference)("id", b"{}")
        self.assertEqual((built.m5, built.guid, built.data), (1, "id", b"{}"))


class Reading(unittest.TestCase):
    def readings(self, model):
        return telemetry.Readings("t", KEY, packet.Codec(packet.ACCEPT[model], unlock), formats=packet.ACCEPT[model])

    def test_an_m5c_is_read_in_either_format(self):
        readings = self.readings("m5c")
        self.assertEqual(readings.accept(message(1, {"commandType": 1003, "currentTemp": 21550})), {"nozzle_c": 215.5})
        self.assertEqual(readings.accept(message(2, [{"commandType": 1004, "currentTemp": 6000}])), {"bed_c": 60.0})
        self.assertEqual(readings.rejected, 0)
        small = message(1, {"a": 1})
        self.assertEqual(len(small.payload), 41)    # the smallest packet is accepted, not thrown out by length
        readings.accept(small)
        self.assertEqual(readings.rejected, 0)

    def test_an_m5_still_refuses_the_short_format(self):
        readings = self.readings("m5")
        self.assertIsNone(readings.accept(message(1, {"commandType": 1003, "currentTemp": 21550})))
        self.assertEqual((readings.rejected, readings.values), (1, {}))
        self.assertEqual(readings.accept(message(2, {"commandType": 1003, "currentTemp": 21550})), {"nozzle_c": 215.5})

    def test_a_wrong_key_or_topic_is_rejected(self):
        readings = self.readings("m5c")
        other = SimpleNamespace(topic="t", retain=False, dup=False,
                                payload=packet.frame(1, lock(b'{"commandType":1003,"currentTemp":100}', bytes([1]) * 16)))
        readings.accept(other)
        readings.accept(message(1, {"commandType": 1003, "currentTemp": 100}, topic="else"))
        self.assertEqual((readings.rejected, readings.values), (2, {}))


class Profile(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.file = Path(tmp.name) / "default.json"
        patcher = patch.object(live, "PROFILE", self.file)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.wire = SimpleNamespace(Duid=SimpleNamespace(from_string=lambda text: SimpleNamespace(pack=text.encode)))

    def save(self, *models):
        printers = [{"model": model, "p2p_duid": f"ID{n}", "sn": f"SN{n}", "mqtt_key": "ab" * 16}
                    for n, model in enumerate(models)]
        self.file.write_text(json.dumps({"printers": printers, "account": {}}))
        return [hashlib.sha256(p["p2p_duid"].encode()).hexdigest() for p in printers]

    def test_an_m5c_in_the_profile_is_found_and_other_models_are_not(self):
        m5, m5c, other = self.save("V8111", "V8110", "V8260")
        self.assertEqual((live.profile(m5, self.wire)[1], live.profile(m5c, self.wire)[1]), (0, 1))
        with self.assertRaises(ValueError):
            live.profile(other, self.wire)
        config, index = live.profile(m5c, self.wire)
        self.assertEqual(telemetry.profile(config, index, tuple(packet.MODELS))[0], "/phone/maker/SN1/notice")
        with self.assertRaises(ValueError):
            telemetry.profile(config, index)        # the M5-only command line tools still refuse it

    def test_the_camera_never_opens_for_an_m5c(self):
        _, m5c = self.save("V8111", "V8110")
        camera = live.Camera()
        with patch.object(live.threading, "Thread", side_effect=AssertionError("no camera thread")):
            with self.assertRaisesRegex(ValueError, "no camera"):
                camera.start(("192.168.1.9", m5c), (self.wire, None))
        self.assertFalse(camera.running())


class Limits(unittest.TestCase):
    def test_temperature_limits_follow_the_model(self):
        for model, nozzle, bed in (("m5", 260, 100), ("m5c", 300, 115)):
            with self.subTest(model=model):
                idle = safety.State()
                idle.printing = False
                self.assertEqual(safety.classify(f"M104 S{nozzle}", model, idle).action, safety.CONFIRM)
                self.assertEqual(safety.classify(f"M104 S{nozzle + 1}", model, idle).action, safety.REFUSE)
                self.assertIn(model.upper(), safety.classify(f"M104 S{nozzle + 1}", model, idle).reason + model.upper())
                self.assertEqual(safety.classify(f"M140 S{bed}", model, idle).action, safety.CONFIRM)
                self.assertEqual(safety.classify(f"M140 S{bed + 1}", model, idle).action, safety.REFUSE)

    def test_m112_is_never_sent_to_an_m5c(self):
        self.assertEqual(safety.classify("M112", "m5c").action, safety.NEVER)
        self.assertEqual(safety.classify("M112", "m5c", unlocked=True).action, safety.NEVER)
        idle = safety.State()
        idle.printing = False
        self.assertEqual(safety.classify("M112", "m5c", idle, unlocked=True).action, safety.NEVER)
        self.assertEqual(safety.classify("M112", "m5", idle).action, safety.UNLOCK)       # unchanged for the M5
        self.assertEqual(safety.classify_mqtt(1043, {"cmdData": "M112"}, "m5c", unlocked=True).action, safety.NEVER)
        sim = Sim("m5c")
        wire = transport.Link(sim, "m5c", "f" * 64)
        wire.unlocked = True
        with self.assertRaises(transport.Blocked):
            wire.gcode("M112", confirmed=True)
        self.assertEqual(sim.received, [])


class Route(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        db = link.setup.Registry(Path(tmp.name), lambda host: "fixture")
        ticket = db.action("check", {"ip": "192.168.1.10"})
        self.pid = db.action("save", dict(ticket=ticket["ticket"], name="Test"))["printers"][0]["id"]
        server = slicer.ThreadingHTTPServer(("127.0.0.1", 0), slicer.Handler)
        server.registry, server.verified, server.job = db, None, None
        server.timelapse = timelapse.Timelapse(Path(tmp.name) / "timelapse")
        self.server, self.sim = server, Sim("m5c", shipped=True)
        server.feed = SimFeed(self.sim).start(link.target(db, self.pid))
        server.feed.settle = 0.05
        patcher = patch.object(control, "PRESETS", Path(tmp.name) / "presets.json")
        patcher.start()
        self.addCleanup(patcher.stop)
        Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

    def post(self, path, **payload):
        host = f"127.0.0.1:{self.server.server_port}"
        conn = HTTPConnection(host, timeout=5)
        self.addCleanup(conn.close)
        conn.request("POST", "/printer/" + path, json.dumps(dict(id=self.pid, **payload)),
                     {"Origin": "http://" + host, "X-Liberator": "slice"})
        res = conn.getresponse()
        body = res.read()
        return res.status, json.loads(body) if res.status == 200 else body.decode()

    def test_the_dashboard_uses_m5c_limits(self):
        self.assertEqual(self.post("read")[1]["model"], "m5c")
        status, done = self.post("control", action="bed", target=115, confirm="M140 S115")
        self.assertEqual((status, done["sent"]), (200, [{"line": "M140 S115", "acknowledged": True}]))
        status, text = self.post("control", action="bed", target=116, confirm="M140 S116")
        self.assertEqual(status, 400)
        self.assertIn("M5C bed target", text)
        self.assertEqual(self.post("control", action="nozzle", target=300)[1]["confirm"], "M104 S300")
        self.assertEqual(self.post("control", action="nozzle", target=301)[0], 400)
        self.assertEqual(self.post("control", action="save-preset", name="Hot", nozzle=290, bed=110)[1]["presets"]["Hot"],
                         {"nozzle": 290, "bed": 110})
        self.assertEqual(self.sim.received, ["M140 S115"])

    def test_no_emergency_stop_and_no_timelapse(self):
        self.post("console", action="unlock", word="UNLOCK")
        status, got = self.post("console", action="send", line="M112", confirm="M112")
        self.assertNotIn("M112", self.sim.received)
        self.assertTrue(status in (400, 409) or not got.get("sent"), (status, got))
        status, text = self.post("timelapse", action="start", confirm=True, mode="interval", seconds=10)
        self.assertEqual(status, 400)
        self.assertIn("no camera", text)


if __name__ == "__main__":
    unittest.main()
