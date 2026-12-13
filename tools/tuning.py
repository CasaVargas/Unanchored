"""Live tuning. Sends only M220, M221, M290 and M500.

Speed and flow are clamped here because the firmware does not clamp them.
Z babystep needs babystepping enabled for this printer first, then each
button press is one step of at most 0.05 mm. Saving needs a confirmation
every time and says what else it saves. Nothing is sent twice.

A real M5 does not answer these commands with the value it set, and M851
cannot be read. The running Z total is only what this session sent. The
printer's status reply carries a Z value that followed M290 on one real M5,
in 1/100 mm. The dashboard shows it as the printer's Z offset.

Tested against experiments/printer_sim.py. See docs/tuning.md for what ran
on one real M5.
"""
import threading
import time

from tools import safety, transport

STEPS = (0.005, 0.01, 0.02, 0.05)
ARMED_FOR = 300
SAVE_WARNING = ("Save to the printer. This stores every setting now in the printer's memory, "
                "including the bed mesh and probe calibration, not only the Z change")


class Tuning:
    def __init__(self, link, clock=time.monotonic):
        self.link, self.clock = link, clock
        self.total = 0.0            # mm of babystep sent and acknowledged this session
        self.unsaved = False
        self.uncertain = False      # a step was sent with no reply
        self.armed_until = 0
        self.lock = threading.Lock()

    def status(self, **extra):
        return {"z_total": round(self.total, 3), "unsaved": self.unsaved, "uncertain": self.uncertain,
                "armed": max(0, int(self.armed_until - self.clock())), **extra}

    def check(self, line):
        verdict = self.link.check(line)
        if verdict.action not in (safety.ALLOW, safety.CONFIRM):
            raise ValueError(f"Not sent. {verdict.reason or verdict.action}.")
        return verdict

    def send(self, line):
        """Send once. Returns True when the printer answered."""
        try:
            self.link.gcode(line, confirmed=True)
            return True
        except transport.Unknown:
            return False

    def run(self, action, body, printing=None, confirm=None):
        if action == "status":
            return self.status()
        if not self.lock.acquire(blocking=False):
            raise ValueError("Another tuning command is still running.")
        try:
            self.link.believe(printing=printing)
            if action in ("speed", "flow"):
                percent = body.get("percent")
                low, high = safety.SPEED_PERCENT if action == "speed" else safety.FLOW_PERCENT
                if type(percent) is not int or not low <= percent <= high:
                    raise ValueError(f"{action.title()} must be a whole number from {low} to {high} %.")
                line = f"{'M220' if action == 'speed' else 'M221'} S{percent}"
                self.check(line)
                if not self.send(line):
                    return self.status(sent=[line], note="No reply. Check the printer. Nothing was sent again.")
                return self.status(sent=[line])
            if action == "arm":
                self.check("M290 Z0.005")
                if confirm != "arm":
                    return self.status(confirm="arm", summary=f"Allow Z babysteps for {ARMED_FOR // 60} minutes. "
                                       "Each step moves the nozzle now")
                self.armed_until = self.clock() + ARMED_FOR
                return self.status()
            if action == "babystep":
                step = body.get("step")
                if type(step) not in (int, float) or abs(step) not in STEPS:
                    raise ValueError("Babystep takes a step of 0.005, 0.01, 0.02 or 0.05 mm, up or down.")
                line = f"M290 Z{step:g}"
                self.check(line)
                if self.armed_until <= self.clock():
                    raise ValueError("Enable babystepping for this printer first.")
                if not self.send(line):
                    self.uncertain = True
                    return self.status(sent=[line], note="No reply. The step may or may not have happened. "
                                                         "Nothing was sent again. The total may be off by one step.")
                self.total += step
                self.unsaved = True
                return self.status(sent=[line])
            if action == "save":
                self.check("M500")
                if confirm != "M500":
                    return self.status(confirm="M500", summary=SAVE_WARNING)
                if not self.send("M500"):
                    return self.status(sent=["M500"], note="No reply. The save may or may not have happened. "
                                                           "Nothing was sent again.")
                self.unsaved = False
                return self.status(sent=["M500"])
            if action == "reset-total":
                self.total, self.uncertain = 0.0, False
                return self.status()
            raise ValueError("Unknown tuning action.")
        finally:
            self.lock.release()
