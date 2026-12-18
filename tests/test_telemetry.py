from contextlib import redirect_stdout
from io import StringIO
import json
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tools import telemetry as t


class Telemetry(unittest.TestCase):
    def setUp(self):
        self.device = {"sn": "TESTSERIAL", "model": "V8111", "mqtt_key": "ab" * 32}
        self.config = {"printers": [self.device]}

    def test_profile_check_private_and_offline(self):
        with tempfile.TemporaryDirectory() as tmp:
            profile = Path(tmp) / "default.json"
            profile.write_text(json.dumps(self.config))
            output = StringIO()
            args = ["telemetry", "--check-profile", "--printer", "0", "--config", str(profile)]
            with patch("sys.argv", args), redirect_stdout(output), \
                    patch("socket.socket", side_effect=AssertionError), patch.object(t, "observe") as observe:
                self.assertEqual(t.main(), 0)
                observe.assert_not_called()
            self.assertNotIn(self.device["sn"], output.getvalue())
            self.assertNotIn(self.device["mqtt_key"], output.getvalue())
            self.assertEqual(json.loads(output.getvalue())["printer"], "untested")

    def test_bad_profile(self):
        for field, value in (("sn", "A/#"), ("sn", "+"), ("mqtt_key", "ab"), ("model", "V8110")):
            with self.subTest(field=field), self.assertRaises(ValueError):
                t.profile({"printers": [{**self.device, field: value}]}, 0)
        with self.assertRaises(ValueError):
            t.profile({"printers": [self.device, self.device]}, 1)
        with self.assertRaises(ValueError):
            t.profile(self.config, -1)

    def test_addresses(self):
        self.assertEqual(t.endpoint("192.168.1.10"), "192.168.1.10")
        for value in ["broker.example", "8.8.8.8", "::1", "224.0.0.1", "169.254.1.2"]:
            with self.assertRaises(ValueError):
                t.endpoint(value)

    def test_topic_retain_duplicates_and_size(self):
        readings = t.Readings("correct", b"", None)
        for changes in ({"topic": "other"}, {"retain": True}, {"dup": True},
                        {"payload": bytes(65536)}, {"payload": b""}):
            message = dict(topic="correct", retain=False, dup=False, payload=bytes(81))
            readings.accept(SimpleNamespace(**{**message, **changes}))
        self.assertEqual(readings.rejected, 5)
        self.assertEqual(readings.values, {})

    def test_print_state_words(self):
        class Packet:
            m5 = 2
            packet_type = 192
            data = b""

        codec = SimpleNamespace(MqttPktType=SimpleNamespace(Single=192),
                                MqttMsg=SimpleNamespace(parse=lambda payload, key: (Packet, b"")))
        readings = t.Readings("t", b"", codec, scale=100)
        for value, word in ((8, "heating"), (1, "printing"), (2, "paused"), (3, "ended"), (4, "ended"),
                            (0, "ended"), (5, "unknown"), (9, "unknown")):
            Packet.data = json.dumps([{"commandType": 1000, "value": value}]).encode()
            readings.accept(SimpleNamespace(topic="t", retain=False, dup=False, payload=bytes(81)))
            self.assertEqual(readings.values["print_state"], word, value)

    def test_no_idle_inference(self):
        class Packet:
            m5 = 2
            packet_type = 192
            data = b'[{"commandType":1001,"progress":100},{"commandType":1003,"value":true}]'

        codec = SimpleNamespace(MqttPktType=SimpleNamespace(Single=192),
                                MqttMsg=SimpleNamespace(parse=lambda payload, key: (Packet, b"")))
        readings = t.Readings("t", b"", codec, scale=100)
        readings.accept(SimpleNamespace(topic="t", retain=False, dup=False, payload=bytes(81)))
        self.assertEqual(readings.values, {"reported_progress_pct": 100})
        self.assertEqual(readings.report()["machine_state"], "unknown")
        self.assertEqual(readings.report()["print_start"], "disabled")
