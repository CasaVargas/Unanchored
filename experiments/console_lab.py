"""Try the console and temperature panel in a browser against a simulated M5. No printer, no network.

Serves the dashboard on 127.0.0.1:4473 with one fake saved printer. Monitor
connects to experiments/printer_sim.py instead of MQTT. Probe reports go to a
temporary folder that is removed on exit. Slicing and transfer do not work here.

    python3 experiments/console_lab.py
"""
from pathlib import Path
from unittest.mock import Mock
import json
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from experiments.printer_sim import Sim
from tools import console, control, history, homeassistant, live, macros, notify, plan, printer_link as link, settings, slicer, spools, timelapse, uploads

SERIAL = "SIMULATED0000001"


class SimFeed(live.Feed):
    """A Feed whose MQTT client is the simulator. Replies arrive in two parts."""
    def __init__(self, sim):
        super().__init__()
        self.sim = sim

    def start(self, target, modules=None, source="local"):
        self.target, self.source, self.status = target, source or "local", "Subscribed"
        self.model = self.sim.model
        self.topic, self.key = f"/phone/maker/{SERIAL}/notice", bytes(16)
        self.packet = Mock()
        self.thread = Mock()
        self.until = time.monotonic() + 30
        self.client = Mock()
        self.client.publish.side_effect = self.publish
        return self

    def current(self):
        now = time.monotonic()
        self.sim.advance((now - getattr(self, "ticked", now)) * 5)      # five times real speed
        self.ticked = now
        nozzle, bed = self.sim.temps["nozzle"], self.sim.temps["bed"]
        if self.sim.job == 1:                   # the lab's own progress: a print takes about 40 seconds
            self.pct = min(100.0, getattr(self, "pct", 0.0) + (now - getattr(self, "paced", now)) * 2.5)
            if self.pct >= 100:
                self.sim.set_job(0)
        elif self.sim.job == 0:
            self.pct = 0.0
        self.paced = now
        state = {0: "ended", 2: "paused"}.get(self.sim.job, "printing")
        if self.watcher:
            self.watcher.observe({"bed_c": round(bed[0], 1), "reported_progress_pct": round(getattr(self, "pct", 0.0), 1),
                                  **({"print_state": state} if state != getattr(self, "told", None) else {})})
            self.told = state
        return {"nozzle_c": round(nozzle[0], 1), "nozzle_target_c": nozzle[1],
                "bed_c": round(bed[0], 1), "bed_target_c": bed[1],
                **({"reported_progress_pct": round(getattr(self, "pct", 0.0), 1)} if self.sim.job else {}),
                **self.extra, **self.levelling(now)}

    extra = {}
    level_rate = None           # points per second. None reports all 50 at once
    level_from = None

    def level(self, target):
        if self.sim.job == 0:                   # the simulator ignores it during a job
            self.sim.command(1007, {"value": 0})
            self.level_from = time.monotonic()

    def levelling(self, now):
        if self.level_from is None:
            return {"levelled": bool(self.sim.eeprom.get("mesh"))}
        point = 50 if not self.level_rate else min(50, int((now - self.level_from) * self.level_rate))
        return {"level_point": point, "levelled": point >= 50}

    def query(self, target):
        # What these three numbers mean on a real M5 is unverified. The lab picks one reading.
        self.extra = {"print_state": {0: "ended", 2: "paused"}.get(self.sim.job, "printing"),
                      "z_reported": round(self.sim.babysteps * 100), "speed_reported": int(self.sim.speed),
                      "fan_reported": round(self.sim.fan * 100 / 255)}

    def publish(self, topic, packet, qos=0, retain=False):
        sent = json.loads(self.packet.call_args.args[1])
        if sent["commandType"] == 1009:
            try:
                self.hear([{"commandType": 1009, "fileLists": self.sim.command(1009, sent)}])
            except TimeoutError:
                pass
            return Mock(rc=0)
        if sent["commandType"] == 1010:
            chosen = self.sim.command(1010, sent)
            if chosen:
                self.hear([{"commandType": 1044, "filePath": chosen}])
            return Mock(rc=0)
        if sent["commandType"] == 1008:
            self.sim.command(1008, {k: v for k, v in sent.items() if k != "commandType"})
            self.extra = dict(self.extra, print_state={0: "ended", 2: "paused"}.get(self.sim.job, "printing"))
            return Mock(rc=0)
        try:
            text = self.sim.gcode(sent["cmdData"]).text
        except TimeoutError:
            text = ""
        if text:
            half = len(text) // 2
            for part in (text[:half], text[half:]):
                self.hear([{"commandType": 1043, "resData": part, "resLen": len(part)}])
        return Mock(rc=0)


class SimCamera(live.Camera):
    """A camera that hands out one made-up picture twice a second. No printer, no FFmpeg."""
    # The smallest picture most decoders accept: 1 x 1 pixel, grey.
    JPEG = bytes.fromhex(
        "ffd8ffe000104a46494600010100000100010000ffdb004300080606070605080707070909080a0c140d0c0b0b0c1912130f141d1a"
        "1f1e1d1a1c1c20242e2720222c231c1c2837292c30313434341f27393d38323c2e333432ffc0000b080001000101011100ffc4001f"
        "0000010501010101010100000000000000000102030405060708090a0bffc400b5100002010303020403050504040000017d010203"
        "00041105122131410613516107227114328191a1082342b1c11552d1f02433627282090a161718191a25262728292a343536373839"
        "3a434445464748494a535455565758595a636465666768696a737475767778797a838485868788898a92939495969798999aa2a3a4"
        "a5a6a7a8a9aab2b3b4b5b6b7b8b9bac2c3c4c5c6c7c8c9cad2d3d4d5d6d7d8d9dae1e2e3e4e5e6e7e8e9eaf1f2f3f4f5f6f7f8f9fa"
        "ffda0008010100003f00fbfcffd9")

    def start(self, target, modules=None):
        import base64
        import threading
        if self.running():
            raise ValueError("Close the current camera first.")
        if "--m5c" in sys.argv:
            raise ValueError("The M5C has no camera.")
        self.owner, self.until, self.status = target, time.monotonic() + 8, "Live"

        def run():
            while time.monotonic() < self.until:
                self.frame = (time.monotonic(), base64.b64encode(self.JPEG).decode("ascii"))
                if self.sink:
                    self.sink(self.JPEG)
                time.sleep(0.5)
            self.frame, self.status = None, "Camera closed."
        self.worker = threading.Thread(target=run, daemon=True)
        self.worker.start()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        db = link.setup.Registry(Path(tmp), lambda host: "simulated")
        ticket = db.action("check", {"ip": "192.168.1.10"})
        db.action("save", dict(ticket=ticket["ticket"], name="Simulated M5"))
        console.REPORTS = Path(tmp) / "reports"
        control.PRESETS = Path(tmp) / "heat-presets.json"
        macros.STORE = Path(tmp) / "macros.json"
        settings.LOG = Path(tmp) / "settings-log.jsonl"
        uploads.FOLDER, uploads.KEY = Path(tmp) / "uploads", Path(tmp) / "upload-key"
        history.STORE, notify.STORE = Path(tmp) / "history.jsonl", Path(tmp) / "notify.json"
        timelapse.FOLDER = Path(tmp) / "timelapse"
        homeassistant.STORE = Path(tmp) / "homeassistant.json"
        spools.STORE, spools.LOG, plan.STORE = Path(tmp) / "spools.json", Path(tmp) / "spool-log.jsonl", Path(tmp) / "plan.json"
        print("Upload API key for this run:", uploads.key(), flush=True)
        with slicer.ThreadingHTTPServer(("127.0.0.1", 4473), slicer.Handler) as server:
            server.registry, server.job, server.verified = db, None, None
            server.modules, server.camera = True, SimCamera()
            server.timelapse = timelapse.Timelapse()
            server.camera.sink = server.timelapse.frame
            server.feed = SimFeed(Sim("m5c" if "--m5c" in sys.argv else "m5", shipped=True))
            server.notifier = notify.Notifier()
            server.ledger, server.plan = spools.Ledger(), plan.Plan()

            def told(event, info):
                server.ledger.print_ended(event, info)
                if event in ("started", "finished", "stopped", "ended_early"):
                    server.plan.print_event(event)
                return server.notifier.send(event, info)
            server.tracker = server.feed.watcher = history.Tracker(emit=told)
            server.bridge = homeassistant.Bridge(lambda: (
                server.feed.current() if server.feed.thread and server.feed.until > time.monotonic() else None,
                server.tracker.current()))
            server.feed.sim.homing_reads = 3
            server.motion_pause = 0.5
            server.feed.level_rate = 4
            if "--printing" in sys.argv:
                server.feed.sim.start_job()         # so pause, resume and stop can be tried
                for part, heat in (("nozzle", 210), ("bed", 60)):       # a printing printer is hot
                    server.feed.sim.temps[part][:] = [float(heat), heat]
            print("Dashboard lab with a simulated M5 at http://127.0.0.1:4473/", flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
