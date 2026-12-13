from io import BytesIO
import json
from types import SimpleNamespace
import time
import unittest
from unittest.mock import Mock, patch
from tools import live


class LiveTests(unittest.TestCase):
    def test_only_complete_frames(self):
        frame = b"\xff\xd8" + bytes(25000) + b"\xff\xd9"
        seen = []
        live.decode(BytesIO(frame * 2 + frame[:20]), seen.append)
        self.assertEqual(seen, [frame, frame])

    def test_no_stale_video(self):
        camera = live.Camera()
        camera.owner = ("ip", "device")
        camera.worker = Mock()
        camera.until = time.monotonic() + 5
        camera.frame = (time.monotonic() - 5, "old")
        self.assertNotIn("jpeg", camera.poll(camera.owner))
        with self.assertRaises(ValueError):
            camera.poll(("ip", "other"))
        camera.poll(camera.owner, True)
        self.assertEqual(camera.until, 0)

    @patch.object(live, "PROFILE")
    def test_wrong_profile(self, profile):
        profile.read_text.return_value = '{"printers":[{"model":"M5C"}]}'
        with self.assertRaisesRegex(ValueError, "No unique"):
            live.profile("fingerprint", Mock())

    def test_control_requires_matching_current_state(self):
        feed = live.Feed()
        feed.target = ("ip", "fixture")
        feed.source = "local"
        feed.client = Mock()
        feed.client.publish.return_value.rc = 0
        feed.packet = Mock()
        feed.key = bytes(16)
        feed.topic = "/phone/maker/TEST/notice"
        feed.thread = Mock()
        feed.until = time.monotonic() + 5
        feed.values["print_state"] = (time.monotonic() - 61, "printing")
        with self.assertRaises(ValueError):
            feed.request(feed.target, "pause")
        for state, action, value in [("printing", "pause", 2), ("paused", "resume", 3),
                                     ("printing", "stop", 4)]:
            feed.values["print_state"] = (time.monotonic(), state)
            with self.assertRaises(ValueError):
                feed.request(("ip", "other"), action)
            feed.request(feed.target, action)
            self.assertEqual(json.loads(feed.packet.call_args.args[1]),
                             {"commandType": 1008, "data": {"value": value}})
            self.assertEqual(feed.client.publish.call_args.args[0], "/device/maker/TEST/command")
            with self.assertRaises(ValueError):
                feed.request(feed.target, action)
        self.assertEqual(feed.client.publish.call_count, 3)
