from http.client import HTTPConnection
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from threading import Thread
import unittest
from unittest.mock import Mock, patch

from tools import live, slicer, timelapse


def jpeg(tag):
    """Bytes framed like a JPEG. Enough for capture, which never decodes a picture."""
    return b"\xff\xd8" + bytes([tag]) * 200 + b"\xff\xd9"


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


class Capture(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "data/timelapse"
        self.clock, self.layer_now = Clock(), None
        self.lapse = timelapse.Timelapse(self.root, lambda: self.layer_now, self.clock, lambda path: 5 * 1024 ** 3)

    def frames(self):
        name = next(p.name for p in self.root.iterdir())
        return [p.name for p in sorted((self.root / name).iterdir())]

    def test_nothing_is_saved_until_started(self):
        self.assertFalse(self.lapse.frame(jpeg(1)))
        self.assertFalse(self.root.exists())
        self.assertEqual(self.lapse.status()["active"], None)

    def test_interval_keeps_one_frame_per_interval_from_a_recorded_stream(self):
        self.lapse.start("interval", 10)
        # The camera path: FFmpeg's MJPEG output is split into frames by live.decode, six a second.
        recorded = io.BytesIO(b"".join(jpeg(n % 250) for n in range(180)) + b"\xff\xd8 cut off")

        seen = []

        def receive(frame):
            self.clock.now = 1000 + len(seen) / 6
            seen.append(frame)
            self.lapse.frame(frame)
        live.decode(recorded, receive)
        self.assertEqual(self.frames(), ["frame-00001.jpg", "frame-00002.jpg", "frame-00003.jpg"])
        self.assertEqual(self.lapse.status()["active"]["count"], 3)
        name = self.lapse.status()["active"]["name"]
        self.assertEqual((self.root / name / "frame-00002.jpg").read_bytes(), jpeg(60))
        self.assertEqual(self.lapse.stop()["active"], None)
        self.assertFalse(self.lapse.frame(jpeg(1)))

    def test_layer_mode_follows_the_reported_layer(self):
        self.lapse.start("layer")
        for layer in (None, None, 1, 1, 1, 2, 2, "3", 3, 3, 5):
            self.layer_now = layer
            self.lapse.frame(jpeg(7))
            self.clock.now += 1
        self.assertEqual(len(self.frames()), 4)                          # layers 1, 2, 3 and 5

    def test_bad_frames_and_limits(self):
        self.lapse.start("interval", 2)
        for bad in (b"", b"not a jpeg" * 50, jpeg(1)[:50], "text", None, b"\xff\xd8" + b"x" * timelapse.MAX_FRAME_BYTES):
            self.assertFalse(self.lapse.frame(bad))
        with patch.object(timelapse, "MAX_FRAMES", 3):
            for _ in range(5):
                self.clock.now += 5
                self.lapse.frame(jpeg(2))
        self.assertEqual(len(self.frames()), 3)
        status = self.lapse.status()
        self.assertEqual((status["active"], status["note"]), (None, "Stopped at 3 frames."))

    def test_start_refusals(self):
        for mode, seconds in (("video", 10), ("interval", 1), ("interval", 601), ("interval", "10"), (None, 10)):
            with self.subTest(mode=mode, seconds=seconds), self.assertRaises(ValueError):
                self.lapse.start(mode, seconds)
        self.lapse.free = lambda path: 10 * 1024 ** 2
        with self.assertRaises(ValueError):
            self.lapse.start("interval", 10)
        self.lapse.free = lambda path: 5 * 1024 ** 3
        self.lapse.start("interval", 10)
        with self.assertRaises(ValueError):
            self.lapse.start("layer")                                   # one at a time
        self.assertEqual(len(list(self.root.iterdir())), 1)

    def test_render_command_and_refusals(self):
        self.lapse.start("interval", 2)
        name = self.lapse.status()["active"]["name"]
        self.lapse.frame(jpeg(1))
        with patch.object(timelapse.shutil, "which", return_value="/usr/bin/ffmpeg"):
            with self.assertRaises(ValueError):
                self.lapse.render(name)                                 # still capturing
            self.lapse.stop()
            with self.assertRaises(ValueError):
                self.lapse.render(name)                                 # one frame
            (self.root / name / "frame-00002.jpg").write_bytes(jpeg(2))
            for bad in ("../x", "20270101T000000Z", "", None):
                with self.assertRaises(ValueError):
                    self.lapse.render(bad)
            with self.assertRaises(ValueError):
                self.lapse.render(name, fps=500)

            def fake(args, **kwargs):
                if "-encoders" in args:
                    return subprocess.CompletedProcess(args, 0, " V....D libx264  H.264\n", "")
                self.assertEqual((kwargs["check"], kwargs["stdin"]), (True, subprocess.DEVNULL))
                Path(args[-1]).write_bytes(b"video")
            with patch.object(timelapse.subprocess, "run", side_effect=fake) as run:
                self.lapse.render(name, 24, wait=True)
            args = run.call_args.args[0]
            self.assertEqual(args[:2], [str(Path("/usr/bin/ffmpeg")), "-nostdin"])
            self.assertEqual(args[args.index("-framerate") + 1], "24")
            self.assertEqual(args[args.index("-i") + 1], str(self.root / name / "frame-%05d.jpg"))
            self.assertEqual(args[args.index("-c:v") + 1], "libx264")
            self.assertEqual((self.root / name / "timelapse.mp4").read_bytes(), b"video")
            self.assertFalse((self.root / name / "render.part.mp4").exists())
            with patch.object(timelapse.subprocess, "run", side_effect=subprocess.CalledProcessError(1, "ffmpeg")):
                self.lapse.render(name, wait=True)
            self.assertEqual(self.lapse.listing()[0]["render"], "FFmpeg could not make the video.")
            self.assertEqual((self.root / name / "timelapse.mp4").read_bytes(), b"video")     # the old video is kept
        with patch.object(timelapse.shutil, "which", return_value=None), self.assertRaises(ValueError):
            self.lapse.render(name)

    def test_delete_needs_the_name_and_leaves_other_files(self):
        self.lapse.start("interval", 2)
        name = self.lapse.status()["active"]["name"]
        self.lapse.frame(jpeg(1))
        with self.assertRaises(ValueError):
            self.lapse.delete(name, name)                               # still capturing
        self.lapse.stop()
        for confirm in (None, True, "yes"):
            with self.assertRaises(ValueError):
                self.lapse.delete(name, confirm)
        (self.root / name / "notes.txt").write_text("mine")
        with self.assertRaises(ValueError):
            self.lapse.delete(name, name)
        self.assertEqual([p.name for p in (self.root / name).iterdir()], ["notes.txt"])
        (self.root / name / "notes.txt").unlink()
        self.assertEqual(self.lapse.delete(name, name)["captures"], [])
        self.assertEqual(list(self.root.iterdir()), [])

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg is not installed")
    def test_real_ffmpeg_makes_a_video(self):
        self.lapse.start("interval", 2)
        name = self.lapse.status()["active"]["name"]
        self.lapse.stop()
        made = subprocess.run([shutil.which("ffmpeg"), "-nostdin", "-loglevel", "error", "-f", "lavfi", "-i",
                               "testsrc=size=161x91:rate=5", "-frames:v", "6", "-start_number", "1",
                               str(self.root / name / "frame-%05d.jpg")], capture_output=True, timeout=60)
        if made.returncode:
            self.skipTest("This FFmpeg cannot make test pictures")
        self.lapse.render(name, 5, wait=True)
        row = self.lapse.listing()[0]
        self.assertEqual((row["frames"], row["render"]), (6, "done"))
        self.assertGreater(row["video"], 500)
        self.assertEqual(self.lapse.video(name).read_bytes()[4:8], b"ftyp")


ENCODERS = """Encoders:
 V..... = Video
 ------
 V....D mjpeg                MJPEG (Motion JPEG)
{lines}
 A....D aac                  AAC (Advanced Audio Coding)
"""
FAKE_FFMPEG = """#!/bin/sh
if [ "$2" = "-encoders" ]; then
  echo probe >> "$(dirname "$0")/calls"
  [ -f "$(dirname "$0")/broken" ] && exit 1
  cat "$(dirname "$0")/encoders"
  exit 0
fi
for last; do :; done
echo "$@" >> "$(dirname "$0")/calls"
case " $* " in
  *" h264_videotoolbox "*|*" h264_mf "*) [ -f "$(dirname "$0")/vtfail" ] && exit 1 ;;
esac
echo video > "$last"
"""


@unittest.skipIf(os.name == "nt", "the fake FFmpeg is a script")
class Encoder(unittest.TestCase):
    """The render picks an H.264 encoder the FFmpeg in use actually has."""
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.bin = Path(tmp.name) / "bin"
        self.bin.mkdir()
        (self.bin / "ffmpeg").write_text(FAKE_FFMPEG)
        (self.bin / "ffmpeg").chmod(0o755)
        self.lapse = timelapse.Timelapse(Path(tmp.name) / "timelapse", lambda: None, Clock(),
                                         lambda path: 5 * 1024 ** 3)
        self.lapse.start("interval", 2)
        self.name = self.lapse.status()["active"]["name"]
        self.lapse.frame(jpeg(1))
        self.lapse.frame(jpeg(2))
        self.lapse.stop()
        (Path(tmp.name) / "timelapse" / self.name / "frame-00002.jpg").write_bytes(jpeg(2))

    def chosen(self, encoders):
        lines = "\n".join(f" V....D {name:<20} some encoder" for name in encoders)
        (self.bin / "encoders").write_text(ENCODERS.format(lines=lines))
        (self.bin / "calls").unlink(missing_ok=True)
        with patch.dict("os.environ", {"UNANCHORED_BIN": str(self.bin)}):
            self.lapse.render(self.name, 10, wait=True)
        self.assertEqual(self.lapse.listing()[0]["render"], "done")
        calls = (self.bin / "calls").read_text().splitlines()
        self.assertEqual(calls[0], "probe")                     # once per render, first
        self.assertEqual(len(calls), 2)
        args = calls[1].split()
        return args[args.index("-c:v") + 1]

    def test_each_combination(self):
        cases = [(("libx264", "h264_videotoolbox", "mpeg4"), "libx264"),
                 (("libx264",), "libx264"),
                 (("h264_videotoolbox", "mpeg4"), "h264_videotoolbox"),
                 (("h264_videotoolbox",), "h264_videotoolbox"),
                 (("mpeg4",), "mpeg4"),
                 ((), "mpeg4"),
                 (("libx264rgb", "h264_videotoolboxx"), "mpeg4")]      # whole names only
        for encoders, expected in cases:
            with self.subTest(encoders=encoders):
                self.assertEqual(self.chosen(encoders), expected)

    def test_vp9_is_for_the_linux_app_only(self):
        listed = ("libvpx-vp9", "mpeg4")
        for system, desktop, expected in (("linux", "1", "libvpx-vp9"), ("linux", "", "mpeg4"),
                                          ("darwin", "1", "mpeg4"), ("win32", "1", "mpeg4")):
            with self.subTest(system=system, desktop=desktop), \
                    patch.object(timelapse, "sys", Mock(platform=system)), \
                    patch.dict("os.environ", {"UNANCHORED_DESKTOP": desktop}):
                self.assertEqual(self.chosen(listed), expected)
        with patch.object(timelapse, "sys", Mock(platform="linux")), \
                patch.dict("os.environ", {"UNANCHORED_DESKTOP": "1"}):
            self.assertEqual(self.chosen(("libx264", *listed)), "libx264")

    def test_videotoolbox_allows_software_encoding(self):
        # Without a hardware H.264 encoder (older Macs, VMs) VideoToolbox
        # refuses unless software encoding is allowed.
        args = self.lapse.command(Path("/x"), 10, "ffmpeg", "h264_videotoolbox")
        self.assertEqual(args[args.index("-allow_sw") + 1], "1")
        self.assertNotIn("-allow_sw", self.lapse.command(Path("/x"), 10, "ffmpeg", "libx264"))

    def test_failed_system_encoder_retries_once_with_mpeg4(self):
        for codec in ("h264_videotoolbox", "h264_mf"):
            with self.subTest(codec=codec):
                self.system_encoder_retries_once(codec)

    def system_encoder_retries_once(self, codec):
        (self.bin / "vtfail").write_text("")
        (self.bin / "calls").unlink(missing_ok=True)
        lines = f" V....D {codec:<20} system\n V....D mpeg4                MPEG-4"
        (self.bin / "encoders").write_text(ENCODERS.format(lines=lines))
        with patch.dict("os.environ", {"UNANCHORED_BIN": str(self.bin)}):
            self.lapse.render(self.name, 10, wait=True)
        self.assertEqual(self.lapse.listing()[0]["render"], "done")
        calls = (self.bin / "calls").read_text().splitlines()
        self.assertEqual(calls[0], "probe")
        codecs = [c.split()[c.split().index("-c:v") + 1] for c in calls[1:]]
        self.assertEqual(codecs, [codec, "mpeg4"])

    def test_failed_mpeg4_render_is_not_retried(self):
        (self.bin / "encoders").write_text(ENCODERS.format(lines=""))
        (self.bin / "ffmpeg").write_text(FAKE_FFMPEG.replace("echo video >", "exit 1; echo video >"))
        with patch.dict("os.environ", {"UNANCHORED_BIN": str(self.bin)}):
            self.lapse.render(self.name, 10, wait=True)
        self.assertEqual(self.lapse.listing()[0]["render"], "FFmpeg could not make the video.")
        self.assertEqual(len((self.bin / "calls").read_text().splitlines()), 2)    # probe, one render

    def test_failed_probe_falls_back_to_mpeg4(self):
        (self.bin / "broken").write_text("")
        self.assertEqual(self.chosen(("libx264",)), "mpeg4")


class CameraHook(unittest.TestCase):
    def test_camera_offers_each_frame_to_the_sink(self):
        camera, got = live.Camera(), []
        camera.sink = got.append
        self.assertIsNone(live.Camera().sink)
        import inspect
        self.assertIn("self.sink(frame)", inspect.getsource(live.Camera.capture))


class Route(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        server = slicer.ThreadingHTTPServer(("127.0.0.1", 0), slicer.Handler)
        server.registry, server.verified, server.job = None, None, None
        server.timelapse = timelapse.Timelapse(Path(tmp.name) / "timelapse", free=lambda path: 5 * 1024 ** 3)
        self.server = server
        Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.host = f"127.0.0.1:{server.server_port}"

    def post(self, **payload):
        conn = HTTPConnection(self.host, timeout=10)
        self.addCleanup(conn.close)
        conn.request("POST", "/printer/timelapse", json.dumps(payload), {"Origin": "http://" + self.host, "X-Liberator": "slice"})
        res = conn.getresponse()
        body = res.read()
        return res.status, json.loads(body) if res.status == 200 else body.decode()

    def get(self, path, host=None):
        conn = HTTPConnection(self.host, timeout=10)
        self.addCleanup(conn.close)
        conn.request("GET", path, headers={"Host": host or self.host})
        res = conn.getresponse()
        return res.status, res.getheader("Content-Type"), res.read()

    def test_start_needs_consent_and_the_video_is_served_only_by_name(self):
        self.assertEqual(self.post(action="status")[1]["active"], None)
        self.assertEqual(self.post(action="start", mode="interval", seconds=5)[0], 400)          # no consent
        self.assertEqual(self.post(action="start", mode="interval", seconds=5, confirm="yes")[0], 400)
        status, got = self.post(action="start", mode="interval", seconds=5, confirm=True)
        name = got["active"]["name"]
        self.assertEqual((status, got["active"]["mode"], got["captures"][0]["frames"]), (200, "interval", 0))
        self.server.timelapse.frame(jpeg(3))
        self.assertEqual(self.post(action="stop")[1]["captures"][0]["frames"], 1)
        self.assertEqual(self.post(action="render", name=name)[0], 400)                          # one frame
        self.assertEqual(self.get(f"/timelapse/{name}.mp4")[0], 404)                             # no video yet
        (self.server.timelapse.root() / name / "timelapse.mp4").write_bytes(b"\0\0\0\x18ftypmp42")
        self.assertEqual(self.get(f"/timelapse/{name}.mp4"), (200, "video/mp4", b"\0\0\0\x18ftypmp42"))
        self.assertEqual(self.get(f"/timelapse/{name}.mp4", host="evil.example")[0], 404)
        for path in ("/timelapse/../upload-key", f"/timelapse/{name}/frame-00001.jpg", "/timelapse/20270101T000000Z.mp4"):
            self.assertEqual(self.get(path)[0], 404)
        self.assertEqual(self.post(action="delete", name=name)[0], 400)
        self.assertEqual(self.post(action="delete", name=name, confirm=name)[1]["captures"], [])
        self.assertEqual(self.post(action="explode")[0], 400)


if __name__ == "__main__":
    unittest.main()
