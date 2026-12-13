"""Watch camera snapshots for print failures with a local Obico ML API.

Every interval, asks the ML API to score a camera snapshot URL, smooths the
scores and reports when a failure looks likely. It never pauses or changes a
print: it only reports, logs and can run a command you choose. Nothing leaves
your network unless the URLs you pass point elsewhere.

The smoothing follows the published Obico failure-detection approach
(TheSpaghettiDetective/obico-server, AGPL-3.0, backend/lib/prediction.py and
the FD_1ST_GEN_PARAMS tuned for one frame every 10 seconds). This is an
independent implementation.
"""
import argparse
from dataclasses import dataclass, asdict
import datetime
import json
import os
from pathlib import Path
import subprocess
import sys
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


def detect(ml_api, image_url, token=None, timeout=60):
    url = ml_api.rstrip("/") + "/p/?" + urllib.parse.urlencode({"img": image_url})
    request = urllib.request.Request(url)
    if token:
        request.add_header("Authorization", "Bearer " + token)
    with urllib.request.urlopen(request, timeout=timeout) as response:
        body = json.loads(response.read().decode())
    detections = body.get("detections")
    if not isinstance(detections, list):
        raise ValueError("ML API reply has no detections list")
    return detections


def run(args, sleep=time.sleep, now=None, out=sys.stdout):
    now = now or (lambda: datetime.datetime.now().astimezone())
    log_dir = args.log_dir
    log_dir.mkdir(parents=True, exist_ok=True)
    log_path = log_dir / (now().strftime("%Y-%m-%d") + ".jsonl")
    prediction = Prediction()
    state = "ok"
    errors = 0
    frame = 0
    while args.frames is None or frame < args.frames:
        if frame:
            sleep(args.interval)
        frame += 1
        stamp = now().isoformat(timespec="seconds")
        try:
            detections = detect(args.ml_api, args.image_url, args.token)
            errors = 0
        except (OSError, ValueError, urllib.error.URLError) as exc:
            errors += 1
            print(f"{stamp} no score: {exc}", file=out, flush=True)
            if errors >= args.max_errors:
                print(f"{stamp} stopping after {errors} failed requests", file=out, flush=True)
                return 2
            continue
        prediction.update(detections)
        level = prediction.level(args.sensitivity)
        record = {"time": stamp, "level": level, "detections": len(detections),
                  **{k: round(v, 4) if isinstance(v, float) else v
                     for k, v in asdict(prediction).items()}}
        with log_path.open("a") as log:
            log.write(json.dumps(record) + "\n")
        if level != state or args.verbose:
            print(f"{stamp} {level} score={prediction.current:.2f} "
                  f"smoothed={prediction.ewm:.2f} frame={prediction.frames}", file=out, flush=True)
        if level != state and LEVELS.index(level) > LEVELS.index(state) and args.on_alert:
            env = dict(os.environ, LIBERATOR_WATCH_LEVEL=level,
                       LIBERATOR_WATCH_SCORE=f"{prediction.ewm:.3f}",
                       LIBERATOR_WATCH_IMAGE=args.image_url)
            subprocess.run(args.on_alert, shell=True, env=env, check=False)
        state = level
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--image-url", required=True,
                        help="snapshot URL the ML API can fetch, e.g. "
                             "http://host.docker.internal:4470/api/snapshot?camera_token=...")
    parser.add_argument("--ml-api", default="http://127.0.0.1:3333")
    parser.add_argument("--token", default=os.environ.get("ML_API_TOKEN"),
                        help="ML API bearer token, if it requires one (or ML_API_TOKEN)")
    parser.add_argument("--interval", type=float, default=10.0,
                        help="seconds between frames; the thresholds assume 10")
    parser.add_argument("--sensitivity", type=float, default=1.0,
                        help="above 1 alerts sooner, below 1 later")
    parser.add_argument("--frames", type=int, help="stop after this many frames")
    parser.add_argument("--max-errors", type=int, default=30)
    parser.add_argument("--on-alert", help="shell command run when the level rises; "
                        "LIBERATOR_WATCH_LEVEL, _SCORE and _IMAGE are set")
    parser.add_argument("--log-dir", type=Path, default=ROOT / "data/watch")
    parser.add_argument("--verbose", action="store_true", help="print every frame")
    args = parser.parse_args(argv)
    try:
        return run(args)
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
