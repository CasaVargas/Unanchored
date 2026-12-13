"""Home, jog and motors off. Sends only G28, G90, G1, M84 and M114.

Every line goes through tools/safety.py and tools/transport.py. Home and
motors off need a confirmation each time. Jog needs motion to be enabled for
this printer first, then each button press is one move. Nothing is sent
twice. All motion is refused while a print runs or the print state is unknown.

A real M5 cuts G-code replies, so a home reply cannot prove the home
finished. The position is therefore always read from the printer with M114,
which does come back whole, and is trusted only after a home was acknowledged
in this session and two reads in a row agree.

Tested against experiments/printer_sim.py only. No motion command has been
sent to a printer.
"""
import threading
import time

from tools import safety, transport

STEPS = (0.1, 1, 10, 50)
FEED = {"X": 3000, "Y": 3000, "Z": 600}      # mm/min
ARMED_FOR = 300                               # seconds that jog stays enabled


class Refused(ValueError):
    """Wrong printer state for motion. Nothing was sent."""


class Motion:
    def __init__(self, link, pause=2.0, clock=time.monotonic):
        self.link, self.pause, self.clock = link, pause, clock
        self.armed_until = 0
        self.lock = threading.Lock()

    def status(self, **extra):
        return {"homed": self.link.homed, "position": self.link.state.position or None,
                "armed": max(0, int(self.armed_until - self.clock())), **extra}

    def check(self, line):
        verdict = self.link.check(line)
        if verdict.action in (safety.REFUSE, safety.NEVER, safety.UNLOCK):
            kind = Refused if self.link.state.printing is not False else ValueError
            raise kind(f"Not sent. {verdict.reason or verdict.action}.")
        return verdict

    def locate(self, polls):
        """Ask for the position until two reads in a row agree. Reads only."""
        last = None
        for attempt in range(polls):
            if attempt:
                time.sleep(self.pause)
            try:
                reply = self.link.gcode("M114")
            except (transport.Unknown, transport.Busy):
                last = None
                continue
            found = {a: float(v) for a, v in transport.POSITION.findall(reply.text.split("Count")[0])}
            if not reply.complete or len(found) != 3:
                last = None
            elif found == last:
                self.link.state.position = found
                return found
            else:
                last = found
        self.link.state.position = {}
        return None

    def send(self, line, polls):
        try:
            self.link.gcode(line, confirmed=True, timeout=10)
        except transport.Unknown:
            self.link.state.position = {}
            return self.status(sent=[line], note="No reply. Check the printer. Nothing was sent again.")
        if line == "M84":
            return self.status(sent=[line])
        if self.locate(polls) is None:
            return self.status(sent=[line], note="Sent, but the printer did not report a steady position. "
                                                 "Check the printer, then home again.")
        return self.status(sent=[line])

    def run(self, action, body, printing=None, nozzle=None, confirm=None):
        if action == "status":
            return self.status()
        if not self.lock.acquire(blocking=False):
            raise Refused("Another move is still running.")
        try:
            self.link.believe(printing=printing)
            self.link.state.nozzle = nozzle
            if action == "arm":
                self.check("G28")                       # same state rules as any motion
                if confirm != "arm":
                    return self.status(confirm="arm", summary=f"Allow jog moves for {ARMED_FOR // 60} minutes")
                self.armed_until = self.clock() + ARMED_FOR
                return self.status()
            if action == "home":
                verdict = self.check("G28")
                if confirm != "G28":
                    summary = "Home all axes" + (f". Warning: {verdict.reason}" if verdict.reason else "")
                    return self.status(confirm="G28", summary=summary)
                return self.send("G28", polls=45)
            if action == "motors-off":
                self.check("M84")
                if confirm != "M84":
                    return self.status(confirm="M84", summary="Turn the motors off. The printer must be homed again")
                return self.send("M84", polls=0)
            if action == "jog":
                axis, distance = body.get("axis"), body.get("distance")
                if axis not in FEED or type(distance) not in (int, float) or abs(distance) not in STEPS:
                    raise ValueError("Jog takes X, Y or Z and a step of 0.1, 1, 10 or 50 mm.")
                self.check("G28")
                if self.armed_until <= self.clock():
                    raise ValueError("Enable jog for this printer first.")
                position = self.link.state.position
                if not self.link.homed or axis not in position:
                    raise Refused("Position unknown. Home first.")
                target = round(position[axis] + distance, 2)
                line = f"G1 {axis}{target:g} F{FEED[axis]}"
                self.link.state.relative = False        # judged as the absolute move it will be
                self.check(line)
                try:
                    self.link.gcode("G90")              # absolute mode, so the target means what was checked
                except transport.Unknown:
                    self.link.state.position = {}
                    return self.status(sent=["G90"], note="No reply. The move was not sent. Check the printer.")
                return self.send(line, polls=8)
            raise ValueError("Unknown motion action.")
        finally:
            self.lock.release()
