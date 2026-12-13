"""Bed levelling. Sends only MQTT command 1007, once, after a confirmation.

Levelling heats, homes, probes 49 points and always saves the new mesh over
the old one. Unanchored cannot stop it once started. Raw G29 is never sent.

The printer sends no reply to the command. Progress comes from the printer's
own 1007 notices, a point count out of 50. The mesh itself cannot be read on
a real M5, so there is no mesh view.

Tested against experiments/printer_sim.py only. Levelling has not been
started on a printer from this code.
"""
import threading
import time

from tools import console, motion, safety

TOTAL = 50                  # one centre probe plus 7 x 7
ASSUME_OVER = 1800          # seconds after which a silent run stops blocking other controls
QUIET = 90
SUMMARY = ("Level the bed. The printer heats, homes and probes 49 points. This takes several minutes. "
           "The new mesh is saved over the old one and the old one cannot be brought back. "
           "Unanchored cannot stop it. Use the printer's screen or power switch")


class Backend(console.Backend):
    """The G-code path plus the MQTT commands Unanchored sends: levelling, print control and stored files."""
    def command(self, kind, data):
        if kind == 1007:
            self.feed.level(self.target)
        elif kind == 1008 and data.get("value") == 1:
            self.feed.begin(self.target, data.get("filePath"))
        elif kind == 1008:
            self.feed.control(self.target, data.get("value"), data.get("form", "nested"))
        elif kind == 1009:
            return self.feed.files(self.target, data.get("value"))
        elif kind == 1010:
            return self.feed.select(self.target, data.get("filePath"))
        else:
            raise PermissionError("Only levelling, print control and stored files are sent this way.")


class Levelling:
    def __init__(self, link, clock=time.monotonic):
        self.link, self.clock = link, clock
        self.started = None
        self.baseline = None        # the point count seen before the start
        self.moved = False          # a point count from this run has arrived
        self.lock = threading.Lock()

    def running(self, values):
        return self.status(values)["running"]

    def status(self, values, **extra):
        point = values.get("level_point")
        result = {"running": False, "done": False, "point": None, "total": TOTAL,
                  "levelled": values.get("levelled"), "seconds": None, **extra}
        if self.started is None:
            return result
        if point is not None and point != self.baseline:
            self.moved = True
        seconds = int(self.clock() - self.started)
        done = self.moved and point is not None and point >= TOTAL
        result.update(seconds=seconds, done=bool(done), point=point if self.moved else None,
                      running=not done and seconds < ASSUME_OVER)
        if result["running"] and not self.moved and seconds > QUIET:
            result["note"] = "No progress reported yet. Check the printer. Nothing was sent again."
        return result

    def run(self, action, values, printing=None, confirm=None):
        if action == "status":
            return self.status(values)
        if not self.lock.acquire(blocking=False):
            raise motion.Refused("Another levelling request is still running.")
        try:
            if action == "dismiss":             # the user checked the printer. Host state only
                self.started = None
                return self.status(values)
            if action != "start":
                raise ValueError("Unknown levelling action.")
            if self.running(values):
                raise motion.Refused("Levelling is already running. Nothing was sent.")
            self.link.believe(printing=printing)
            verdict = safety.classify_mqtt(1007, {"value": 0}, self.link.model, self.link.state)
            if verdict.action != safety.CONFIRM:
                raise motion.Refused(f"Not sent. Levelling {verdict.reason or verdict.action}.")
            if confirm != "level":
                return self.status(values, confirm="level", summary=SUMMARY)
            self.baseline, self.moved = values.get("level_point"), False
            self.link.command(1007, {"value": 0}, confirmed=True)
            self.started = self.clock()
            return self.status(values, sent=["levelling start"])
        finally:
            self.lock.release()
