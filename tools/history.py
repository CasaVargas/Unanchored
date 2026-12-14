"""Print history: watch what the printer reports and keep a log of each print.

Read-only towards the printer. Nothing here sends a command.

A Tracker is fed the values Unanchored's monitor already decodes: print state,
progress, layer and bed temperature. It works out events (started, paused,
resumed, progress at 25, 50 and 75 percent, finished, stopped, ended early,
bed cooled) and writes one line per print to data/history.jsonl.

It only sees a print while the monitor is running. A print that starts or
ends while the monitor is off is recorded with what was seen, and says so.
A print already running when the monitor comes on gets no "started" event.

The printer does not say why a print ended. The result is:
- finished: it ended at 99 percent or more.
- stopped: it ended within 15 minutes of a stop sent from Unanchored.
- ended early: anything else. Failed and cancelled cannot be told apart.
- unknown: the end was not seen.

Filament and time estimates are the slicer's, taken from the file library
when a file there has the same name. They are not measured.

No device ID, address or key is stored. Tested against replayed telemetry
only. What a real M5 reports at the end of a print is unverified.
"""
from datetime import datetime, timezone
from pathlib import Path
import json
import threading
import time

from tools import uploads
from tools import paths

ROOT = Path(__file__).resolve().parents[1]
STORE = paths.data_dir() / "history.jsonl"
MILESTONES = (25, 50, 75)
EVENTS = ("started", "paused", "resumed", "progress", "finished", "stopped", "ended_early", "bed_cooled")
RESULTS = ("finished", "stopped", "ended_early", "unknown")
COOL = 35.0                 # °C. Below this the bed counts as cooled
HOT = 45.0                  # the bed must have been at least this warm for a cooled notice
QUIET = 900                 # seconds of watching with no progress before a print counts as lost
STOP_WINDOW = 900           # an end this soon after Unanchored's stop counts as stopped
COOL_WATCH = 3 * 3600
KEEP = 2000                 # most records read back


def iso(stamp):
    return datetime.fromtimestamp(stamp, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def library_facts(name):
    """The slicer's estimates for a file of this name in the file library, or {}."""
    try:
        if not uploads.NAME.fullmatch(name):
            return {}
        facts = json.loads((uploads.FOLDER / (name + ".json")).read_text())["facts"]
        return {k: facts[k] for k in ("seconds", "filament_mm", "filament_g")
                if type(facts.get(k)) in (int, float) and 0 <= facts[k] < 1e9}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


class History:
    """The log file. One JSON object per line, appended once per print."""
    def __init__(self, path=None):
        self.path = path
        self.lock = threading.Lock()

    def file(self):
        return Path(self.path or STORE)

    def add(self, record):
        with self.lock:
            path = self.file()
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as out:
                out.write(json.dumps(record, allow_nan=False) + "\n")

    def rows(self, limit=200):
        """Newest first. Lines that are not a record are skipped."""
        try:
            lines = self.file().read_text(encoding="utf-8").splitlines()[-KEEP:]
        except OSError:
            return []
        found = []
        for line in reversed(lines):
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict) and row.get("result") in RESULTS and isinstance(row.get("ended"), str):
                found.append(row)
            if len(found) >= limit:
                break
        return found

    def totals(self):
        rows = self.rows(KEEP)
        done = [r for r in rows if r["result"] == "finished"]

        def total(key, source):
            return round(sum(r[key] for r in source if type(r.get(key)) in (int, float)), 1)
        return {"prints": len(rows), "finished": len(done),
                "hours": round(total("duration_s", rows) / 3600, 1),
                "filament_m": round(total("filament_mm", done) / 1000, 1), "filament_g": total("filament_g", done)}


class Tracker:
    def __init__(self, history=None, emit=None, clock=time.time, facts=library_facts):
        self.history = history or History()
        self.emit = emit or (lambda event, info: None)
        self.clock, self.facts = clock, facts
        self.lock = threading.RLock()
        self.job = None
        self.cooling = None         # (watch until, name) after a print with a warm bed
        self.stop_at = None
        self.pending = None         # (name, when) for a file Unanchored just started
        self.last_seen = None
        self.watching = None        # when the monitor was last seen to come on

    # What Unanchored itself did. Neither sends anything.
    def named(self, name):
        with self.lock:
            if isinstance(name, str) and name:
                self.pending = (name.rsplit("/", 1)[-1][:120], self.clock())

    def stop_sent(self):
        with self.lock:
            self.stop_at = self.clock()

    def current(self):
        with self.lock:
            if not self.job:
                return None
            job = self.job
            facts = self.facts(job["name"]) if job["name"] else {}
            return {"started": iso(job["started"]), "name": job["name"], "progress_pct": job["pct"],
                    "paused": job["paused"], "start_seen": job["seen"],
                    "elapsed_s": round(self.clock() - job["started"]), "seconds": facts.get("seconds")}

    def open(self, now, pct=None, seen=False):
        """seen: the start itself was watched, not a print already under way."""
        name = None
        if self.pending and now - self.pending[1] < 600:
            name = self.pending[0]
        self.pending = None
        mid = pct if pct and pct >= 1 else None
        self.job = {"started": now, "from": mid, "seen": seen and mid is None, "name": name, "pct": pct or 0.0,
                    "layer": None, "paused": False, "hot": False, "beat": now, "idle": None,
                    "marks": {m for m in MILESTONES if mid and m <= mid}}
        self.cooling = None
        return self.job

    def tell(self, event, **extra):
        job = self.job or {}
        info = {"name": job.get("name"), "progress_pct": job.get("pct"), **extra}
        try:
            self.emit(event, info)
        except Exception:
            pass                    # a notification problem must never stop tracking

    def close(self, result, ended):
        job, self.job = self.job, None
        record = {"started": iso(job["started"]), "ended": iso(ended), "duration_s": round(ended - job["started"]),
                  "result": result, "progress_pct": round(job["pct"], 1), "layers": job["layer"],
                  "name": job["name"], "start_seen": job["seen"], "seen_from_pct": job["from"]}
        record.update(self.facts(job["name"]) if job["name"] else {})
        self.history.add(record)
        if job["hot"] and result != "unknown":
            self.cooling = (ended + COOL_WATCH, job["name"])
        if result != "unknown":
            try:
                self.emit(result, {"name": job["name"], "progress_pct": record["progress_pct"],
                                   "duration_s": record["duration_s"], "filament_mm": record.get("filament_mm")})
            except Exception:
                pass
        return record

    def observe(self, changes):
        """Take one set of decoded values. Returns nothing. Never raises on odd input."""
        if not isinstance(changes, dict):
            return
        now = self.clock()
        state, pct = changes.get("print_state"), changes.get("reported_progress_pct")
        bed, layer = changes.get("bed_c"), changes.get("layer")
        if type(pct) not in (int, float) or not 0 <= pct <= 100:
            pct = None
        with self.lock:
            gap = self.last_seen is None or now - self.last_seen > 120      # the monitor was off
            self.last_seen = now
            if gap:
                self.watching = now
            fresh = now - self.watching < 30        # a state heard now is the answer to a status query
            job = self.job
            beat = state in ("printing", "paused") or (pct is not None and 0 < pct < 100)
            if job and pct is not None and pct < job["pct"] - 5 and state != "ended" \
                    and (pct > 0 or state == "printing"):
                self.close("unknown", job["beat"])                           # a different print is running
                job = None
            if job and not beat and state != "ended" and not job["paused"]:
                if gap or job["idle"] is None:
                    job["idle"] = now
                elif now - job["idle"] > QUIET:
                    self.close("unknown", job["beat"])
                    job = None
            if state == "printing":
                if not job:
                    job = self.open(now, pct, seen=not fresh)
                    if job["seen"]:
                        self.tell("started")
                elif job["paused"]:
                    job["paused"] = False
                    self.tell("resumed")
            elif state == "paused":
                if not job:
                    job = self.open(now, pct)
                    job["paused"] = True
                elif not job["paused"]:
                    job["paused"] = True
                    self.tell("paused")
            elif pct is not None and 0 < pct < 100 and not job:
                job = self.open(now, pct)                                    # picked up part way through
            if job:
                if beat:
                    job["beat"], job["idle"] = now, None
                if pct is not None and pct > job["pct"]:
                    if not job["seen"] and job["from"] is None and pct >= 1:
                        job["from"] = pct                                    # first progress of a print joined part way
                        job["marks"] = {m for m in MILESTONES if m <= pct}
                    before, job["pct"] = job["pct"], pct
                    for mark in MILESTONES:
                        if before < mark <= pct and mark not in job["marks"]:
                            job["marks"].add(mark)
                            self.tell("progress", progress_pct=mark)
                if type(layer) is int and layer >= 0:
                    job["layer"] = layer
                if type(bed) in (int, float) and bed >= HOT:
                    job["hot"] = True
                if state == "ended":
                    stopped = self.stop_at is not None and 0 <= now - self.stop_at < STOP_WINDOW
                    self.close("finished" if job["pct"] >= 99 else "stopped" if stopped else "ended_early", now)
                    self.stop_at = None
            elif self.cooling and type(bed) in (int, float):
                until, name = self.cooling
                if now > until:
                    self.cooling = None
                elif bed < COOL:
                    self.cooling = None
                    self.emit("bed_cooled", {"name": name, "progress_pct": None})
