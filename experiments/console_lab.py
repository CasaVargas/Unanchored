"""Try the read-only console in a browser against a simulated M5. No printer, no network.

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
from tools import console, live, printer_link as link, slicer

SERIAL = "SIMULATED0000001"


class SimFeed(live.Feed):
    """A Feed whose MQTT client is the simulator. Replies arrive in two parts."""
    def __init__(self, sim):
        super().__init__()
        self.sim = sim

    def start(self, target, modules=None, source="local"):
        self.target, self.source, self.status = target, source or "local", "Subscribed"
        self.topic, self.key = f"/phone/maker/{SERIAL}/notice", bytes(16)
        self.packet = Mock()
        self.thread = Mock()
        self.until = time.monotonic() + 30
        self.client = Mock()
        self.client.publish.side_effect = self.publish
        self.values = {"nozzle_c": (time.monotonic(), 21.0), "bed_c": (time.monotonic(), 21.0)}
        return self

    def publish(self, topic, packet, qos=0, retain=False):
        sent = json.loads(self.packet.call_args.args[1])
        try:
            text = self.sim.gcode(sent["cmdData"]).text
        except TimeoutError:
            text = ""
        if text:
            half = len(text) // 2
            for part in (text[:half], text[half:]):
                self.hear([{"commandType": 1043, "resData": part, "resLen": len(part)}])
        return Mock(rc=0)


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        db = link.setup.Registry(Path(tmp), lambda host: "simulated")
        ticket = db.action("check", {"ip": "192.168.1.10"})
        db.action("save", dict(ticket=ticket["ticket"], name="Simulated M5"))
        console.REPORTS = Path(tmp) / "reports"
        with slicer.ThreadingHTTPServer(("127.0.0.1", 4473), slicer.Handler) as server:
            server.registry, server.job, server.verified = db, None, None
            server.modules, server.camera = True, live.Camera()
            server.feed = SimFeed(Sim())
            print("Console lab with a simulated M5 at http://127.0.0.1:4473/", flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
