"""One guarded command path to one verified printer. Opens no connection itself.

A backend is anything with gcode(line, timeout) and command(kind, data): the
simulator in experiments/printer_sim.py today, the MQTT session later. Link
wraps one backend, runs every command through tools/safety.py, sends one
command at a time and never retries. A reply that looks cut is marked
incomplete rather than trusted.

Nothing here has run against a printer.
"""
from dataclasses import dataclass
import re
import threading

from tools import safety

POSITION = re.compile(r"\b([XYZ]):\s*(-?\d+(?:\.\d+)?)")
TEMPERATURE = re.compile(r"\bT:\s*(-?\d+(?:\.\d+)?)")


@dataclass
class Reply:
    text: str = ""
    complete: bool = False     # False when no reply came or the text looks cut

    @property
    def lines(self):
        return [line for line in self.text.splitlines() if line.strip()]


class Blocked(Exception):
    """The safety table did not let the command through. Nothing was sent."""
    def __init__(self, verdict):
        super().__init__(verdict.reason or verdict.action)
        self.verdict = verdict


class NeedsConfirmation(Blocked):
    """Nothing was sent. Ask the user, then send again with confirmed=True."""


class Busy(Exception):
    """Another command is in flight. Nothing was sent."""


class Unknown(Exception):
    """The command was sent and no complete reply came. The printer may have acted."""


ACK = re.compile(r"^ok\s*\n\s*\+ringbuf:\d+,\d+,\d+[ \t]*\n")
TAIL = re.compile(r"\n\s*\+r[ingbuf:\d,]*\s*$")


def clean(text):
    """Drop the queue status the M5 wraps around a reply.

    Seen on one M5: a reply is a 32 or 64 byte window. It either starts with
    "ok", a blank line and "+ringbuf:n,328,n", or ends with the start of that
    same text. Neither is part of the answer.
    """
    return TAIL.sub("", ACK.sub("", text.replace("\r", ""))).strip("\n")


def acknowledged(text):
    """The printer took the line into its queue. Says nothing about the result."""
    return bool(ACK.match(text.replace("\r", ""))) or finished(text)


def finished(text):
    """A reply is whole when the answer is followed by Marlin's ok line."""
    lines = [line.strip() for line in clean(text).splitlines() if line.strip()]
    if not lines:       # a command with no answer: the queue status alone is the acknowledgement
        return text.lstrip().lower().startswith("ok")
    return lines[-1].lower() == "ok"


class Link:
    def __init__(self, backend, model, fingerprint):
        if model not in safety.MODELS:
            raise ValueError("Unknown printer model.")
        self.backend, self.model, self.fingerprint = backend, model, fingerprint
        self.state = safety.State()
        self.unlocked = False
        self.homed = False
        self.lock = threading.Lock()

    def check(self, line):
        """Classify without sending."""
        return safety.classify(line, self.model, self.state, self.unlocked)

    def gate(self, verdict, confirmed):
        if verdict.action in (safety.REFUSE, safety.NEVER, safety.UNLOCK):
            raise Blocked(verdict)
        if verdict.action == safety.CONFIRM and not confirmed:
            raise NeedsConfirmation(verdict)

    def gcode(self, line, *, confirmed=False, fingerprint=None, macro=False, timeout=None):
        """Send one G-code line. Raises Blocked, NeedsConfirmation, Busy or Unknown."""
        if fingerprint is not None and fingerprint != self.fingerprint:
            raise ValueError("Printer selection changed.")
        verdict = safety.classify(line, self.model, self.state, self.unlocked and not macro)
        self.gate(verdict, confirmed)
        if timeout is None:
            timeout = 180 if "long" in verdict.effects else 10
        if not self.lock.acquire(blocking=False):
            raise Busy("Another command is still running.")
        try:
            before = dict(self.state.position)
            moving = "moves" in verdict.effects or verdict.code in ("M18", "M84")
            if moving and verdict.code != "M290":
                self.state.position = {}          # unknown until the reply says otherwise
            try:
                reply = self.backend.gcode(verdict.line, timeout)
            except TimeoutError:
                reply = Reply()
            if not isinstance(reply, Reply):
                reply = Reply(str(reply or ""))
            reply.complete = reply.complete and finished(reply.text)
            self.learn(verdict, reply, before)
            if not reply.text:
                raise Unknown("No reply. Check the printer before sending anything else.")
            return reply
        finally:
            self.lock.release()

    def learn(self, verdict, reply, before):
        """Update the believed state from what was sent and what came back."""
        code = verdict.code
        if code == "G90":
            self.state.relative = False
        elif code == "G91":
            self.state.relative = True
        elif code in ("M18", "M84"):
            self.homed = False
        if code == "G28" and reply.text.strip():
            # The printer answered a home. On a real M5 the answer comes seconds
            # later, while it is still moving, so the position stays unknown
            # until M114 reports it.
            self.homed = True
        if not reply.complete:
            return
        found = {axis: float(value) for axis, value in POSITION.findall(reply.text.split("Count")[0])}
        if code == "G28":
            self.state.position = found if len(found) == 3 else {}
        elif code == "M114" and self.homed and len(found) == 3:
            self.state.position = found     # only trusted for bounds after a home in this session
        elif code in ("G0", "G1"):
            _, params = safety.parse(verdict.line)
            for axis in "XYZ":
                if axis in params:
                    before[axis] = params[axis] + (before[axis] if self.state.relative else 0)
            self.state.position = before
        elif code == "M105":
            match = TEMPERATURE.search(reply.text)
            if match:
                self.state.nozzle = float(match[1])

    def command(self, kind, data=None, *, confirmed=False, fingerprint=None):
        """Send one MQTT command type. G-code goes through gcode() instead."""
        if kind == 1043:
            raise ValueError("Send G-code with gcode().")
        if fingerprint is not None and fingerprint != self.fingerprint:
            raise ValueError("Printer selection changed.")
        verdict = safety.classify_mqtt(kind, data, self.model, self.state, self.unlocked)
        self.gate(verdict, confirmed)
        if not self.lock.acquire(blocking=False):
            raise Busy("Another command is still running.")
        try:
            if "moves" in verdict.effects:
                self.state.position = {}
                self.homed = False
            return self.backend.command(kind, data or {})
        finally:
            self.lock.release()

    def believe(self, *, printing):
        """Record a fresh print state from telemetry. None means unknown."""
        self.state.printing = printing
