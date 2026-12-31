"""Timelapse from the M5's built-in camera. Nothing is sent to the printer.

Capture is opt-in. It starts only when the user presses Start, and it only
receives frames while the camera view is open in the dashboard. It never
opens the camera itself, so the one-session rule holds: the camera, and with
it the capture, cannot overlap a file transfer.

Two modes:
- interval: keep one frame every N seconds.
- layer: keep one frame each time the printer reports a new layer number.

Frames are JPEG files under data/timelapse/<start time>/. The video is made
with FFmpeg on this computer: libx264 if that FFmpeg has it, else macOS
VideoToolbox or Windows Media Foundation H.264 (the app's LGPL build), else mpeg4. The head is not parked for a frame: the link
cannot time a picture to the head position.

The M5C has no camera. Tested with made-up frames only. No real print has
been captured.
"""
from datetime import datetime, timezone
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import threading
import time

from tools import paths

ROOT = Path(__file__).resolve().parents[1]
FOLDER = paths.data_dir() / "timelapse"
# Video encoders in order of preference, each with its quality options.
# libx264 is GPL, so the app's LGPL FFmpeg lacks it and uses the system's
# VideoToolbox encoder; -allow_sw lets it run on Macs and VMs without a
# hardware H.264 encoder. h264_mf is the same for Windows (Media Foundation),
# which some editions of Windows lack. libvpx-vp9 is for the Linux app only (see
# encoder): Linux has no H.264 encoder of its own. realtime and cpu-used 7 keep it
# fast enough for long timelapses. mpeg4 is built into every FFmpeg.
ENCODER_OPTIONS = {"libx264": (), "h264_videotoolbox": ("-b:v", "8M", "-allow_sw", "1"),
                   "h264_mf": ("-b:v", "8M"),
                   "libvpx-vp9": ("-b:v", "8M", "-deadline", "realtime", "-cpu-used", "7",
                                  "-row-mt", "1", "-threads", "8"),
                   "mpeg4": ("-q:v", "3")}
NAME = re.compile(r"\d{8}T\d{6}Z")
MODES = ("interval", "layer")
MAX_FRAMES = 3000
MAX_FRAME_BYTES = 2 * 1024 * 1024
MIN_FREE = 1024 ** 3            # do not start with less than 1 GiB free
MAX_CAPTURES = 50
VIDEO = "timelapse.mp4"


def linux_app():
    """True in the Linux desktop app. A checkout or the container keeps its encoder order."""
    return sys.platform == "linux" and os.environ.get("UNANCHORED_DESKTOP") == "1"


def encoder(ffmpeg):
    """The first encoder in ENCODER_OPTIONS that this FFmpeg lists. mpeg4 when it cannot say."""
    try:
        listing = subprocess.run([ffmpeg, "-hide_banner", "-encoders"], capture_output=True, text=True,
                                 timeout=30, stdin=subprocess.DEVNULL)
    except (subprocess.SubprocessError, OSError):
        return "mpeg4"
    names = set() if listing.returncode else {
        line.split()[1] for line in listing.stdout.splitlines() if len(line.split()) > 1}
    if not linux_app():
        names.discard("libvpx-vp9")
    return next((name for name in ENCODER_OPTIONS if name in names), "mpeg4")


class Timelapse:
    def __init__(self, folder=None, layer=None, clock=time.monotonic, free=None):
        self.folder = folder
        self.layer = layer or (lambda: None)        # the layer number the printer last reported, or None
        self.clock = clock
        self.free = free or (lambda path: shutil.disk_usage(path).free)
        self.lock = threading.Lock()
        self.active = None          # {"name", "mode", "seconds", "count", "last", "layer", "note"}
        self.rendering = {}         # name -> "running" | "done" | message

    def root(self):
        return Path(self.folder or FOLDER)

    def capture_path(self, name):
        if not isinstance(name, str) or not NAME.fullmatch(name):
            raise ValueError("Unknown timelapse.")
        path = self.root() / name
        if not path.is_dir():
            raise ValueError("Unknown timelapse.")
        return path

    def start(self, mode, seconds=10):
        if mode not in MODES:
            raise ValueError("Choose interval or layer.")
        if mode == "interval" and (type(seconds) not in (int, float) or not 2 <= seconds <= 600):
            raise ValueError("The interval is 2 to 600 seconds.")
        with self.lock:
            if self.active:
                raise ValueError("A timelapse is already being captured. Stop it first.")
            root = self.root()
            root.mkdir(parents=True, exist_ok=True)
            if len([p for p in root.iterdir() if p.is_dir() and NAME.fullmatch(p.name)]) >= MAX_CAPTURES:
                raise ValueError(f"There are already {MAX_CAPTURES} timelapses. Delete some first.")
            if self.free(root) < MIN_FREE:
                raise ValueError("Less than 1 GB of disk space is free. Not started.")
            name = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
            (root / name).mkdir(exist_ok=True)
            self.active = {"name": name, "mode": mode, "seconds": float(seconds) if mode == "interval" else None,
                           "count": len(list((root / name).glob("frame-*.jpg"))), "last": None, "layer": None,
                           "note": ""}
        return self.status()

    def stop(self, note=""):
        with self.lock:
            if self.active:
                self.active = None
                self.stopped = note
        return self.status()

    stopped = ""

    def frame(self, jpeg):
        """Offered every camera frame. Keeps the ones the mode asks for. Never raises."""
        try:
            with self.lock:
                job = self.active
                if not job or not isinstance(jpeg, bytes) or not jpeg.startswith(b"\xff\xd8") \
                        or not 100 <= len(jpeg) <= MAX_FRAME_BYTES:
                    return False
                now = self.clock()
                if job["mode"] == "interval":
                    if job["last"] is not None and now - job["last"] < job["seconds"]:
                        return False
                else:
                    layer = self.layer()
                    if type(layer) is not int or layer == job["layer"]:
                        return False
                    job["layer"] = layer
                job["last"] = now
                job["count"] += 1
                (self.root() / job["name"] / f"frame-{job['count']:05d}.jpg").write_bytes(jpeg)
                if job["count"] >= MAX_FRAMES:
                    self.active, self.stopped = None, f"Stopped at {MAX_FRAMES} frames."
                return True
        except OSError:
            with self.lock:
                self.active, self.stopped = None, "Stopped: a frame could not be written."
            return False

    def listing(self):
        rows = []
        root = self.root()
        for path in sorted(root.iterdir(), reverse=True) if root.is_dir() else []:
            if not path.is_dir() or not NAME.fullmatch(path.name):
                continue
            frames = list(path.glob("frame-*.jpg"))
            video = path / VIDEO
            rows.append({"name": path.name, "frames": len(frames),
                         "bytes": sum(f.stat().st_size for f in frames),
                         "video": video.is_file() and video.stat().st_size or 0,
                         "render": self.rendering.get(path.name, "")})
        return rows

    def status(self):
        with self.lock:
            job = dict(self.active) if self.active else None
        if job:
            job = {k: job[k] for k in ("name", "mode", "seconds", "count")}
        return {"active": job, "note": self.stopped, "ffmpeg": bool(paths.tool("ffmpeg")), "captures": self.listing()}

    def command(self, path, fps, ffmpeg, codec):
        return [ffmpeg, "-nostdin", "-loglevel", "error", "-y", "-framerate", str(fps),
                "-start_number", "1", "-i", str(path / "frame-%05d.jpg"), "-vf", "pad=ceil(iw/2)*2:ceil(ih/2)*2",
                "-c:v", codec, *ENCODER_OPTIONS[codec], "-pix_fmt", "yuv420p", "-movflags", "+faststart",
                str(path / "render.part.mp4")]

    def encode(self, path, fps, ffmpeg, codec):
        subprocess.run(self.command(path, fps, ffmpeg, codec), check=True, timeout=900,
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def render(self, name, fps=30, wait=False):
        """Make timelapse.mp4 from the frames of one capture."""
        path = self.capture_path(name)
        if type(fps) is not int or not 1 <= fps <= 60:
            raise ValueError("The frame rate is 1 to 60.")
        with self.lock:
            if self.active and self.active["name"] == name:
                raise ValueError("Stop the capture before making the video.")
            if self.rendering.get(name) == "running":
                raise ValueError("This video is already being made.")
            if len(list(path.glob("frame-*.jpg"))) < 2:
                raise ValueError("At least two frames are needed.")
            if not paths.tool("ffmpeg"):
                raise ValueError("Install FFmpeg to make the video.")
            self.rendering[name] = "running"

        def work():
            draft = path / "render.part.mp4"
            try:
                ffmpeg = str(paths.tool("ffmpeg") or "ffmpeg")
                codec = encoder(ffmpeg)
                try:
                    self.encode(path, fps, ffmpeg, codec)
                except subprocess.CalledProcessError:
                    if codec not in ("h264_videotoolbox", "h264_mf"):
                        raise
                    # The system's encoder can still refuse on some computers. One more try
                    # with mpeg4. This is a local encode, not a printer
                    # action, so the never-retry rule does not apply.
                    self.encode(path, fps, ffmpeg, "mpeg4")
                draft.replace(path / VIDEO)
                self.rendering[name] = "done"
            except (subprocess.SubprocessError, OSError):
                self.rendering[name] = "FFmpeg could not make the video."
            finally:
                draft.unlink(missing_ok=True)
        if wait:
            work()
        else:
            threading.Thread(target=work, daemon=True).start()
        return self.status()

    def delete(self, name, confirm):
        path = self.capture_path(name)
        if confirm != name:
            raise ValueError("Confirm the timelapse to delete.")
        with self.lock:
            if self.active and self.active["name"] == name:
                raise ValueError("Stop the capture before deleting it.")
            if self.rendering.get(name) == "running":
                raise ValueError("Wait for the video to finish.")
            for item in path.iterdir():
                if item.is_file() and (re.fullmatch(r"frame-\d{5}\.jpg", item.name) or item.name == VIDEO):
                    item.unlink()
            try:
                path.rmdir()                # only removes it when nothing else is inside
            except OSError:
                raise ValueError("Other files are in this folder. They were left alone.") from None
            self.rendering.pop(name, None)
        return self.status()

    def video(self, name):
        path = self.capture_path(name) / VIDEO
        if not path.is_file():
            raise ValueError("No video yet.")
        return path
