"""Watch camera frames for print failures with a local Obico ML API.

Every interval, asks the ML API to score a camera frame, smooths the scores
and reports when a failure looks likely. It logs, can run a command you choose
and, when you ask for it, pauses or stops the print through the running
Unanchored slicer. Nothing leaves your network unless the URLs you pass point
elsewhere.

The smoothing follows the published Obico failure-detection approach
(TheSpaghettiDetective/obico-server, AGPL-3.0, backend/lib/prediction.py and
the FD_1ST_GEN_PARAMS tuned for one frame every 10 seconds). This is an
independent implementation.
"""
import argparse
import base64
from dataclasses import dataclass, asdict
import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import math
import os
from pathlib import Path
import secrets
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
PARAMS = {
    "EWM_SPAN": 12,
    "ROLLING_WIN_SHORT": 310,
    "ROLLING_WIN_LONG": 7200,
    "THRESHOLD_LOW": 0.38,
    "THRESHOLD_HIGH": 0.78,
    "INIT_SAFE_FRAME_NUM": 30,
    "ROLLING_MEAN_SHORT_MULTIPLE": 3.8,
    "ESCALATING_FACTOR": 1.75,
}
LEVELS = ("ok", "warning", "failing")
KEEPALIVE = 3.0     # Unanchored drops the camera 8 s after the last poll
RESTART = 15.0      # seconds between attempts to reopen the camera or monitor
IDLE_RESET = 120.0  # seconds without a job before the next one counts as new
CONFIRM = 60.0      # seconds to wait for the printer to report the new state
ATTEMPTS = 3        # pause or stop requests sent per print
RUNNING = ("printing", "progress")
# Local services only. Never route a camera frame or a command through a proxy.
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class WatchError(Exception):
    pass


@dataclass
class Prediction:
    frames: int = 0
    current: float = 0.0
    ewm: float = 0.0
    short: float = 0.0
    long: float = 0.0

    def update(self, detections, params=PARAMS):
        p = sum(float(d[1]) for d in detections)
        alpha = 2 / (params["EWM_SPAN"] + 1)
        self.current = p
        self.ewm = p * alpha + self.ewm * (1 - alpha)
        self.frames += 1
        # Streaming approximation of a rolling mean, with Obico's divisor.
        for name, win in (("short", params["ROLLING_WIN_SHORT"]),
                          ("long", params["ROLLING_WIN_LONG"])):
            mean = getattr(self, name)
            setattr(self, name, mean + (p - mean) / (win if win <= self.frames else self.frames + 1))

    def failing(self, sensitivity=1.0, factor=1.0, params=PARAMS):
        if self.frames < params["INIT_SAFE_FRAME_NUM"]:
            return False
        level = (self.ewm - self.long) * sensitivity / factor
        if level < params["THRESHOLD_LOW"]:
            return False
        if level > params["THRESHOLD_HIGH"]:
            return True
        return level > (self.short - self.long) * params["ROLLING_MEAN_SHORT_MULTIPLE"]

    def level(self, sensitivity=1.0):
        if self.failing(sensitivity, PARAMS["ESCALATING_FACTOR"]):
            return "failing"
        if self.failing(sensitivity):
            return "warning"
        return "ok"


def detect(ml_api, image_url, token=None, timeout=20):
    url = ml_api.rstrip("/") + "/p/?" + urllib.parse.urlencode({"img": image_url})
    request = urllib.request.Request(url)
    if token:
        request.add_header("Authorization", "Bearer " + token)
    try:
        with OPENER.open(request, timeout=timeout) as response:
            body = json.loads(response.read().decode())
    except urllib.error.HTTPError as exc:
        # The ML API answers 400 when it cannot download the frame itself.
        raise ValueError(f"ML API answered {exc.code}. It may not be able to reach the frame URL") from None
    detections = body.get("detections")
    if not isinstance(detections, list):
        raise ValueError("ML API reply has no detections list")
    return detections


def ready(ml_api, wait, sleep=time.sleep):
    """True once the model has loaded. The container needs about two minutes."""
    deadline = time.monotonic() + wait
    while True:
        try:
            with OPENER.open(ml_api.rstrip("/") + "/hc/", timeout=5) as response:
                if response.read(16).strip() != b"error":
                    return True
        except (OSError, ValueError):
            pass
        if time.monotonic() >= deadline:
            return False
        sleep(3)


class UrlSource:
    """A snapshot URL the ML API downloads itself. No print state or control."""
    gated = False
    keepalive = False
    job = None

    def __init__(self, url):
        self.url = url
        self.jpeg = None

    def tick(self):
        pass

    def camera(self, on):
        pass

    def frame_url(self):
        return self.url

    def status(self):
        return None

    def control(self, action):
        raise WatchError("Print control needs --liberator.")

    def close(self):
        pass


class FrameServer:
    """Hands the latest camera frame to the ML API from memory, at a random path."""
    def __init__(self, bind, host):
        outer = self
        self.jpeg = None
        self.path = "/" + secrets.token_urlsafe(16) + "/frame.jpg"

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                jpeg = outer.jpeg
                if self.path != outer.path or not jpeg:
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "image/jpeg")
                self.send_header("Content-Length", str(len(jpeg)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(jpeg)

        self.server = ThreadingHTTPServer((bind, 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://{host}:{self.server.server_port}{self.path}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class Unanchored:
    """Camera, print state and print control through the running Unanchored slicer.

    Shares the slicer's single camera session and MQTT monitor with its browser
    tab. With a monitor source the camera opens only while a job is running,
    so the watcher can stay on between prints without blocking a transfer.
    """
    keepalive = True

    def __init__(self, base, frames, source=None, printer=None, clock=time.monotonic):
        parts = urllib.parse.urlsplit(base)
        if parts.scheme != "http" or parts.hostname != "127.0.0.1" or not parts.port:
            raise WatchError("Unanchored runs on this computer. Use http://127.0.0.1:4472.")
        self.base = f"http://127.0.0.1:{parts.port}"
        self.frames = frames
        self.source = source
        self.gated = bool(source)
        self.clock = clock
        self.job = None
        self.jpeg = None
        self.wanted = False
        self.retry = {"camera": 0.0, "monitor": 0.0}
        self.notes = {}
        self.pid = None
        printers = self.post("/printer/list")["printers"]
        matches = [p for p in printers if printer in (None, p["id"], p["name"])]
        if len(matches) != 1:
            names = ", ".join(repr(p["name"]) for p in printers) or "none"
            raise WatchError(f"Choose one saved M5 with --printer. Saved printers: {names}.")
        self.pid, self.name = matches[0]["id"], matches[0]["name"]

    def post(self, path, **body):
        body["id"] = self.pid
        request = urllib.request.Request(
            self.base + path, data=json.dumps(body).encode(), method="POST",
            headers={"Origin": self.base, "X-Liberator": "slice", "Content-Type": "application/json"})
        try:
            with OPENER.open(request, timeout=10) as response:
                reply = json.loads(response.read())
        except urllib.error.HTTPError as exc:
            raise WatchError(exc.read(300).decode(errors="replace").strip() or f"HTTP {exc.code}") from None
        except (OSError, ValueError):
            raise WatchError("Unanchored is not answering. Run Start-Slicer.command.") from None
        if not isinstance(reply, dict):
            raise WatchError("Unexpected reply from Unanchored.")
        return reply

    def session(self, name, read, start, **fields):
        """Poll one slicer session and reopen it when it has lapsed."""
        try:
            reply = self.post(read)
        except WatchError as exc:
            reply = {"status": str(exc)}
        if not reply.get("active") and self.clock() >= self.retry[name]:
            self.retry[name] = self.clock() + RESTART
            try:
                reply = self.post(start, **fields)
            except WatchError as exc:
                reply = {"status": str(exc)}
        self.notes[name] = reply.get("status")
        return reply

    def tick(self):
        pass

    def camera(self, on):
        pass

    def frame_url(self):
        return self.url

    def status(self):
        return None

    def control(self, action):
        raise WatchError("Print control needs --liberator.")

    def close(self):
        pass


class FrameServer:
    """Hands the latest camera frame to the ML API from memory, at a random path."""
    def __init__(self, bind, host):
        outer = self
        self.jpeg = None
        self.path = "/" + secrets.token_urlsafe(16) + "/frame.jpg"

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                jpeg = outer.jpeg
                if self.path != outer.path or not jpeg:
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "image/jpeg")
                self.send_header("Content-Length", str(len(jpeg)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                self.wfile.write(jpeg)

        self.server = ThreadingHTTPServer((bind, 0), Handler)
        self.server.daemon_threads = True
        self.url = f"http://{host}:{self.server.server_port}{self.path}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class Unanchored:
    """Camera, print state and print control through the running Unanchored slicer.

    Shares the slicer's single camera session and MQTT monitor with its browser
    tab. With a monitor source the camera opens only while a job is running,
    so the watcher can stay on between prints without blocking a transfer.
    """
    keepalive = True

    def __init__(self, base, frames, source=None, printer=None, clock=time.monotonic):
        parts = urllib.parse.urlsplit(base)
        if parts.scheme != "http" or parts.hostname != "127.0.0.1" or not parts.port:
            raise WatchError("Unanchored runs on this computer. Use http://127.0.0.1:4472.")
        self.base = f"http://127.0.0.1:{parts.port}"
        self.frames = frames
        self.source = source
        self.gated = bool(source)
        self.clock = clock
        self.job = None
        self.jpeg = None
        self.wanted = False
        self.retry = {"camera": 0.0, "monitor": 0.0}
        self.notes = {}
        self.pid = None
        printers = self.post("/printer/list")["printers"]
        matches = [p for p in printers if printer in (None, p["id"], p["name"])]
        if len(matches) != 1:
            names = ", ".join(repr(p["name"]) for p in printers) or "none"
            raise WatchError(f"Choose one saved M5 with --printer. Saved printers: {names}.")
        self.pid, self.name = matches[0]["id"], matches[0]["name"]

    def post(self, path, **body):
        body["id"] = self.pid
        request = urllib.request.Request(
            self.base + path, data=json.dumps(body).encode(), method="POST",
            headers={"Origin": self.base, "X-Liberator": "slice", "Content-Type": "application/json"})
        try:
            with OPENER.open(request, timeout=10) as response:
                reply = json.loads(response.read())
        except urllib.error.HTTPError as exc:
            raise WatchError(exc.read(300).decode(errors="replace").strip() or f"HTTP {exc.code}") from None
        except (OSError, ValueError):
            raise WatchError("Unanchored is not answering. Run Start-Slicer.command.") from None
        if not isinstance(reply, dict):
            raise WatchError("Unexpected reply from Unanchored.")
        return reply

    def session(self, name, read, start, **fields):
        """Poll one slicer session and reopen it when it has lapsed."""
        try:
            reply = self.post(read)
            if not reply.get("active") and self.clock() >= self.retry[name]:
                self.retry[name] = self.clock() + RESTART
                reply = self.post(start, **fields)
        except WatchError as exc:
            if self.clock() >= self.retry[name]:
                self.retry[name] = self.clock() + RESTART
                try:
                    reply = self.post(start, **fields)
                except WatchError as again:
                    reply = {"status": str(again)}
            else:
                reply = {"status": str(exc)}
        self.notes[name] = reply.get("status")
        return reply

    def tick(self):
        if self.source:
            reply = self.session("monitor", "/printer/read", "/printer/monitor", source=self.source)
            self.job = reply.get("job") if reply.get("active") else None
        self.jpeg = None
        if self.wanted:
            reply = self.session("camera", "/printer/frame", "/printer/camera")
            if reply.get("active") and reply.get("jpeg"):
                self.jpeg = base64.b64decode(reply["jpeg"])

    def camera(self, on):
        if self.wanted and not on:
            try:
                self.post("/printer/close")
            except WatchError:
                pass
            self.jpeg = None
            self.notes.pop("camera", None)
            self.retry["camera"] = 0.0
        self.wanted = on

    def frame_url(self):
        self.frames.jpeg = self.jpeg
        return self.frames.url if self.jpeg else None

    def status(self):
        return ", ".join(f"{k}: {v}" for k, v in sorted(self.notes.items()) if v) or None

    def control(self, action):
        return self.post("/printer/auto-" + action, confirm="auto-" + action)

    def close(self):
        self.camera(False)


class Watch:
    def __init__(self, args, source, now, out):
        self.args, self.source, self.now, self.out = args, source, now, out
        self.prediction = Prediction()
        self.level = "ok"
        self.misses = 0
        self.said = None
        self.in_job = False
        self.idle = 0.0
        self.sent = 0          # requests the slicer accepted during this print
        self.pending = 0.0     # seconds left to see the printer confirm
        self.done = False      # the printer confirmed, or the attempts ran out
        self.refused = None
        if not source.gated:
            source.camera(True)

    def say(self, text):
        stamp = self.now().isoformat(timespec="seconds")
        print(f"{stamp} {text}", file=self.out, flush=True)

    def hook(self, event):
        if not self.args.on_alert:
            return
        env = dict(os.environ, LIBERATOR_WATCH_EVENT=event, LIBERATOR_WATCH_LEVEL=self.level,
                   LIBERATOR_WATCH_SCORE=f"{self.prediction.ewm:.3f}",
                   LIBERATOR_WATCH_IMAGE=getattr(self.args, "image_url", None) or "")
        try:
            subprocess.run(self.args.on_alert, shell=True, env=env, check=False, timeout=20)
        except subprocess.TimeoutExpired:
            self.say("alert command took over 20 s and was stopped")

    def miss(self, reason):
        """A frame that could not be scored. Say so once, and warn when it lasts."""
        self.misses += 1
        if reason != self.said:
            self.said = reason
            self.say(f"not watching: {reason}")
        if self.misses == self.args.max_errors:
            self.say(f"BLIND for {self.misses} frames in a row. Nobody is watching this print.")
            self.hook("blind")

    def begin(self):
        self.in_job = True
        self.prediction = Prediction()
        self.level = "ok"
        self.sent, self.pending, self.done, self.refused = 0, 0.0, False, None
        self.source.camera(True)
        self.say("print running, opening the camera")

    def end(self, why):
        self.in_job = False
        self.pending = 0.0
        self.misses, self.said = 0, None
        self.source.camera(False)
        self.say(f"{why}, camera released, waiting for the next print")

    def confirm(self, job):
        action = self.args.on_failing
        if not self.pending:
            return
        if job == {"pause": "paused", "stop": "ended"}[action]:
            self.pending, self.done = 0.0, True
            self.say(f"{action} confirmed by the printer")
            self.hook({"pause": "paused", "stop": "stopped"}[action])
            return
        self.pending = max(0.0, self.pending - self.args.interval)
        if not self.pending:
            self.done = self.sent >= ATTEMPTS
            self.say(f"{action} NOT confirmed by the printer after {CONFIRM:.0f} s. Check the printer now."
                     + ("" if self.done else " Sending it again if the print still looks like it is failing."))
            self.hook(action + "-unconfirmed")

    def act(self):
        action = self.args.on_failing
        if action == "none" or self.pending or self.done:
            return
        try:
            self.source.control(action)
        except WatchError as exc:
            # Nothing was sent. Keep trying while the print looks like it is failing.
            if str(exc) != self.refused:
                self.refused = str(exc)
                self.say(f"{action} NOT sent: {exc} Check the printer now.")
                self.hook(action + "-refused")
            return
        self.refused = None
        self.sent += 1
        self.pending = max(CONFIRM, self.args.interval)
        self.say(f"{action} sent (request {self.sent} of {ATTEMPTS}), waiting for the printer to confirm")
        self.hook(action + "-sent")

    def record(self, detections):
        stamp = self.now()
        record = {"time": stamp.isoformat(timespec="seconds"), "level": self.level,
                  "detections": len(detections),
                  **{k: round(v, 4) if isinstance(v, float) else v
                     for k, v in asdict(self.prediction).items()}}
        self.args.log_dir.mkdir(parents=True, exist_ok=True)
        with (self.args.log_dir / (stamp.strftime("%Y-%m-%d") + ".jsonl")).open("a") as log:
            log.write(json.dumps(record) + "\n")

    def step(self):
        source = self.source
        source.tick()
        job = source.job
        if source.gated:
            self.confirm(job)
            self.idle = 0.0 if job in (*RUNNING, "paused") else self.idle + self.args.interval
            if self.in_job and job == "ended":
                self.end("print ended")
            elif self.in_job and self.idle >= IDLE_RESET:
                self.end("no print activity reported")
            elif not self.in_job and job in RUNNING:
                self.begin()
                source.tick()
            note = None
            if not self.in_job:
                note = source.status() or "no print reported"
            elif job == "paused":
                note = "print paused"
            if note:
                if note != self.said:
                    self.said = note
                    self.say(f"waiting ({note})")
                return
        url = source.frame_url()
        if not url:
            return self.miss(source.status() or "no camera frame")
        try:
            detections = detect(self.args.ml_api, url, self.args.token)
        except (OSError, ValueError) as exc:
            return self.miss(str(exc))
        if self.said:
            self.say("watching")
        self.misses, self.said = 0, None
        self.prediction.update(detections)
        level, before = self.prediction.level(self.args.sensitivity), self.level
        self.level = level
        self.record(detections)
        if level != before or self.args.verbose:
            self.say(f"{level} score={self.prediction.current:.2f} "
                     f"smoothed={self.prediction.ewm:.2f} frame={self.prediction.frames}")
        if LEVELS.index(level) > LEVELS.index(before):
            if self.args.save_frames and source.jpeg:
                name = self.now().strftime("%Y-%m-%d_%H%M%S") + f"-{level}.jpg"
                (self.args.log_dir / name).write_bytes(source.jpeg)
            self.hook("level")
        if level == "failing":
            self.act()

    def wait(self, sleep):
        parts = max(1, math.ceil(self.args.interval / KEEPALIVE)) if self.source.keepalive else 1
        for part in range(parts):
            sleep(self.args.interval / parts)
            if part < parts - 1:
                self.source.tick()


def run(args, sleep=time.sleep, now=None, out=sys.stdout, source=None):
    now = now or (lambda: datetime.datetime.now().astimezone())
    frames = None
    try:
        if not ready(args.ml_api, args.ml_wait, sleep):
            print("The ML API is not answering at " + args.ml_api + ". Start it with\n"
                  "    docker compose -f compose.watch.yaml up -d --build\n"
                  "and allow two minutes for the model to load.", file=out, flush=True)
            return 2
        if source is None and args.image_url:
            source = UrlSource(args.image_url)
        elif source is None:
            frames = FrameServer(args.frame_bind, args.frame_host)
            source = Unanchored(args.liberator_url, frames, args.source, args.printer)
            print(f"Watching {source.name!r} through Unanchored. "
                  + {"none": "Alerts only.", "pause": "Will PAUSE a print that looks like it is failing.",
                     "stop": "Will STOP a print that looks like it is failing."}[args.on_failing],
                  file=out, flush=True)
        watch = Watch(args, source, now, out)
        frame = 0
        while args.frames is None or frame < args.frames:
            if frame:
                watch.wait(sleep)
            frame += 1
            watch.step()
        return 0
    except WatchError as exc:
        print(exc, file=out, flush=True)
        return 2
    finally:
        if source:
            source.close()
        if frames:
            frames.close()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    where = parser.add_mutually_exclusive_group(required=True)
    where.add_argument("--liberator", action="store_true",
                       help="use the camera of the running Unanchored slicer (Start-Slicer.command)")
    where.add_argument("--image-url",
                       help="or any snapshot URL the ML API can fetch, e.g. "
                            "http://host.docker.internal:4470/api/snapshot?camera_token=...")
    parser.add_argument("--printer", help="saved M5 name or id, when Unanchored has more than one")
    parser.add_argument("--source", choices=("local", "vendor", "none"), default="local",
                        help="where Unanchored reads the print state: your local broker (default), "
                             "vendor MQTT over the internet, or none for the camera alone")
    parser.add_argument("--on-failing", choices=("none", "pause", "stop"), default="none",
                        help="what to do to the print at the failing level (default: only alert)")
    parser.add_argument("--liberator-url", default="http://127.0.0.1:4472")
    parser.add_argument("--frame-bind", default="127.0.0.1",
                        help="address the frame handoff listens on. Docker Desktop reaches 127.0.0.1. "
                             "Docker on Linux needs the bridge address, usually 172.17.0.1")
    parser.add_argument("--frame-host", default="host.docker.internal",
                        help="name the ML API container uses for this computer")
    parser.add_argument("--save-frames", action="store_true",
                        help="keep the camera frame of each alert next to the log")
    parser.add_argument("--ml-api", default="http://127.0.0.1:3333")
    parser.add_argument("--ml-wait", type=float, default=180.0,
                        help="seconds to wait for the model to load at startup")
    parser.add_argument("--token", default=os.environ.get("ML_API_TOKEN"),
                        help="ML API bearer token, if it requires one (or ML_API_TOKEN)")
    parser.add_argument("--interval", type=float, default=10.0,
                        help="seconds between frames; the thresholds assume 10")
    parser.add_argument("--sensitivity", type=float, default=1.0,
                        help="above 1 alerts sooner, below 1 later")
    parser.add_argument("--frames", type=int, help="stop after this many frames")
    parser.add_argument("--max-errors", type=int, default=30,
                        help="unscored frames in a row before the blind warning")
    parser.add_argument("--on-alert", help="shell command run when the level rises, when the watcher "
                        "goes blind and for each pause or stop step; LIBERATOR_WATCH_EVENT, _LEVEL, "
                        "_SCORE and _IMAGE are set")
    parser.add_argument("--log-dir", type=Path, default=ROOT / "data/watch")
    parser.add_argument("--verbose", action="store_true", help="print every frame")
    args = parser.parse_args(argv)
    if args.source == "none":
        args.source = None
    if args.on_failing != "none" and not (args.liberator and args.source):
        parser.error("--on-failing pause or stop needs --liberator and a print-state source")
    try:
        return run(args)
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
