"""G-code console and probe report.

Console.send() takes any G-code line. Each line goes through tools/safety.py
and tools/transport.py:

  allow    sent
  confirm  sent only after the user confirms that exact line
  unlock   refused until the console is unlocked for this session. Unlocking
           needs the typed word UNLOCK and lasts 15 minutes. An unlocked
           line still needs its own confirmation
  refuse   not sent: out of range, or not safe in the current state
  never    not sent under any setting

Console.ask() is the read-only path: M105, M114, M115, M119 and M851 with no
parameters. The probe uses it, sends each once and writes what came back to
data/reports/. Reports carry no serial number, address, key or account
detail.

Nothing is sent twice. A real M5 returns a short slice of each reply, so
replies are marked when they look cut.

Reads ran on one real M5. The guarded send path is tested against
experiments/printer_sim.py only.
"""
from datetime import datetime, timezone
from pathlib import Path
import json
import re
import time

from tools import safety, transport
from tools import paths

ROOT = Path(__file__).resolve().parents[1]
REPORTS = paths.data_dir() / "reports"
READS = ("M115", "M114", "M105", "M851", "M119")
ABOUT = {"M115": "Firmware version and capabilities", "M114": "Position",
         "M105": "Temperatures", "M851": "Probe Z offset", "M119": "Endstop states"}
IDENTIFIER = re.compile(r"\b(UUID|SN|MAC|SERIAL)\s*[:=]\s*\S+", re.I)


class Backend:
    """Adapts a live.Feed bound to one target to the transport interface."""
    def __init__(self, feed, target):
        self.feed, self.target = feed, target

    def gcode(self, line, timeout):
        return transport.Reply(self.feed.gcode(self.target, line, timeout), True)

    def command(self, kind, data):
        raise PermissionError("Read-only console.")


def scrub(text, secrets=()):
    """Remove anything that could identify the printer from reply text."""
    for secret in secrets:
        if secret:
            text = text.replace(secret, "[removed]")
    return IDENTIFIER.sub(lambda m: m[1] + ":[removed]", text)


UNLOCK_WORD = "UNLOCK"
UNLOCKED_FOR = 900
EFFECTS = {"moves": "moves the printer", "heats": "heats", "saves": "saves to the printer's memory",
           "long": "takes a while"}


class Console:
    def __init__(self, link, source="unknown", secrets=(), clock=time.monotonic):
        self.link, self.source, self.secrets, self.clock = link, source, tuple(secrets), clock
        self.unlocked_until = 0

    def unlocked(self):
        left = max(0, int(self.unlocked_until - self.clock()))
        self.link.unlocked = left > 0
        return left

    def unlock(self, word):
        if word != UNLOCK_WORD:
            raise ValueError(f"Type {UNLOCK_WORD} to unlock the console.")
        self.unlocked_until = self.clock() + UNLOCKED_FOR
        return {"unlocked": self.unlocked()}

    def lock(self):
        self.unlocked_until = 0
        return {"unlocked": self.unlocked()}

    def send(self, raw, printing=None, confirm=None):
        """Send one line if the safety table lets it through. Never raises for a refusal."""
        left = self.unlocked()
        self.link.believe(printing=printing)
        verdict = self.link.check(raw)
        result = {"line": verdict.line or str(raw)[:safety.MAX_LINE], "sent": False, "unlocked": left}
        if verdict.action == safety.UNLOCK:
            return dict(result, locked=True, refused=f"Locked: {verdict.reason}. Unlock the console to send it.")
        if verdict.action in (safety.REFUSE, safety.NEVER):
            return dict(result, refused=verdict.reason or "Refused.")
        if verdict.action == safety.CONFIRM and confirm != verdict.line:
            does = [EFFECTS[e] for e in verdict.effects if e in EFFECTS]
            why = verdict.reason or (", ".join(does) if does else "changes the printer")
            return dict(result, confirm=verdict.line, summary=f"Send {verdict.line}. It {why}")
        began = time.monotonic()
        result["sent"] = True
        try:
            reply = self.link.gcode(verdict.line, confirmed=True, timeout=10)
        except (transport.Busy, transport.Blocked) as exc:
            return dict(result, sent=False, refused=str(exc))
        except transport.Unknown:
            return dict(result, seconds=round(time.monotonic() - began, 2), reply="", complete=False,
                        note="No reply. The printer may still have run it. Not sent again.")
        text = scrub(reply.text, self.secrets)
        result.update(seconds=round(time.monotonic() - began, 2), complete=reply.complete,
                      reply=transport.clean(text), raw=text)
        if not reply.complete:
            result["note"] = "The M5 returns a short slice of its serial output. This reply is probably cut."
        return result

    def ask(self, raw, printing=None):
        """Send one read. Returns a dict for the page. Never raises for a refusal."""
        self.link.unlocked = False
        self.link.believe(printing=printing)
        verdict = self.link.check(raw)
        result = {"line": verdict.line or str(raw)[:safety.MAX_LINE], "sent": False}
        if verdict.action != safety.ALLOW or verdict.line not in READS:
            why = verdict.reason if verdict.action in (safety.REFUSE, safety.NEVER) else ""
            result["refused"] = why or "This console is read-only. It sends " + ", ".join(READS) + "."
            return result
        began = time.monotonic()
        result["sent"] = True
        try:
            reply = self.link.gcode(verdict.line, timeout=10)
        except transport.Busy as exc:
            return dict(result, sent=False, refused=str(exc))
        except transport.Unknown:
            return dict(result, seconds=round(time.monotonic() - began, 2), reply="", complete=False,
                        note="No reply. The printer may still have run it. Not sent again.")
        raw = scrub(reply.text, self.secrets)
        result.update(seconds=round(time.monotonic() - began, 2), complete=reply.complete,
                      reply=transport.clean(raw), raw=raw)
        if not reply.complete:
            result["note"] = "The M5 returns a short slice of its serial output. This reply is probably cut."
        return result

    def probe(self, printing=None, folder=None):
        """Send each read once and save a report with no identifiers."""
        rows = [dict(self.ask(line, printing), about=ABOUT[line]) for line in READS]
        stamp = datetime.now(timezone.utc)
        report = {
            "what": "Unanchored read-only console probe",
            "when": stamp.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "broker": self.source, "model": self.link.model,
            "print_state": {True: "printing", False: "idle", None: "unknown"}[printing],
            "answered": sum(bool(row.get("reply")) for row in rows), "asked": len(rows),
            "complete": sum(bool(row.get("complete")) for row in rows),
            "commands": rows,
            "note": "Reply text is from the printer with serial-like fields removed. "
                    "Read it before sharing.",
        }
        folder = Path(folder or REPORTS)
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / f"console-probe-{stamp.strftime('%Y%m%d-%H%M%S')}-{self.source}.json"
        path.write_text(json.dumps(report, indent=2) + "\n")
        report["file"] = str(path.relative_to(ROOT)) if path.is_relative_to(ROOT) else path.name
        return report
