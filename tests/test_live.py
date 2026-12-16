from io import BytesIO
import json
from types import SimpleNamespace
import time
import unittest
from unittest.mock import Mock, patch
from tools import live


class LiveTests(unittest.TestCase):
    def test_missing_camera_key_names_the_cause(self):
        with patch.object(live.paths, "tool", return_value="/bin/ffmpeg"):
            for printer in ({}, {"p2p_key": ""}):
                with self.assertRaisesRegex(ValueError, "^" + live.NO_CAMERA_KEY.replace(".", r"\.") + "$"):
                    live.video(None, None, {"user_id": "u"}, printer, None, None)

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

    def test_watcher_job_evidence(self):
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
        now = time.monotonic()
        old = now - 600
        for values, job in [
                ({}, None),
                ({"print_state": (old, "printing")}, None),
                ({"print_state": (old, "printing"), "reported_progress_pct": (now, 42.0)}, "printing"),
                ({"print_state": (old, "paused"), "reported_progress_pct": (now, 42.0)}, "paused"),
                ({"print_state": (old, "ended"), "reported_progress_pct": (now, 100.0)}, None),
                ({"print_state": (old, "printing"), "reported_progress_pct": (now, 0.0)}, None),
                ({"print_state": (old, "printing"), "reported_progress_pct": (old, 42.0)}, None),
                ({"reported_progress_pct": (now, 42.0)}, "progress"),
                ({"print_state": (now, "ended"), "reported_progress_pct": (now, 42.0)}, "ended")]:
            feed.values = dict(values)
            self.assertEqual(feed.job(), job, values)
            self.assertEqual(feed.request(feed.target, "read")["job"], job)
            # The buttons in the browser keep their stricter rule.
            if not values.get("print_state") or values["print_state"][0] == old:
                with self.assertRaises(ValueError):
                    feed.request(feed.target, "pause")
            for action in ("auto-pause", "auto-stop"):
                feed.values = dict(values)
                allowed = job == "printing" or (job == "progress" and action == "auto-pause")
                if allowed:
                    feed.request(feed.target, action)
                    self.assertNotIn("print_state", feed.values)
                else:
                    with self.assertRaises(ValueError):
                        feed.request(feed.target, action)
        sent = [json.loads(call.args[1])["data"]["value"] for call in feed.packet.call_args_list]
        self.assertEqual(sent, [2, 4, 2])
        with self.assertRaises(ValueError):
            feed.request(feed.target, "auto-resume")
