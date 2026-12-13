"""Read-only G-code console. Sends only M105, M114, M115, M119 and M851.

Each line goes through tools/safety.py and tools/transport.py, then must also
be one of the five reads above with no parameters. Nothing here moves, heats,
saves or changes a setting. No control or publishing beyond those reads.

The probe sends the five reads once each and writes what came back to
data/reports/. It exists to learn how a real M5 answers: on which broker,
how fast, and whether long replies arrive whole. Reports carry no serial
number, address, key or account detail.

Unverified on hardware. Tested against experiments/printer_sim.py only.
"""
from datetime import datetime, timezone
from pathlib import Path
import json
import re
import time

from tools import safety, transport

ROOT = Path(__file__).resolve().parents[1]
REPORTS = ROOT / "data/reports"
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


class Console:
    def __init__(self, link, source="unknown", secrets=()):
        self.link, self.source, self.secrets = link, source, tuple(secrets)

    def ask(self, raw, printing=None):
        """Send one read. Returns a dict for the page. Never raises for a refusal."""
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
            "what": "Liberator read-only console probe",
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
