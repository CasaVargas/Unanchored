"""Print plan: a list of library files to print next, in order. Never starts a print.

The plan only lines files up. Getting one onto the printer takes three
separate steps by the user:
1. Tick "the bed is clear". The tick lasts two minutes and is used up once.
2. Stage the next file. That makes it the current job, as slicing does.
3. Connect, send and start with the normal confirmation.

Nothing is retried and nothing starts on a timer or when a print ends. The
tick is kept in memory only, so a restart clears it. It is also cleared when
the history sees a print start or end.

A file is staged only if it is still in the file library and passed the
G-code check there.
"""
from pathlib import Path
import json
import os
import threading
import time

from tools import paths

ROOT = Path(__file__).resolve().parents[1]
STORE = paths.data_dir() / "plan.json"
TICK = 120                  # seconds a bed-clear tick lasts
MAX_ITEMS = 50
STATES = ("waiting", "staged", "printed")


class Plan:
    def __init__(self, store=None, clock=time.monotonic):
        self.store, self.clock = store, clock
        self.lock = threading.RLock()
        self.clear_until = 0.0

    def load(self):
        try:
            rows = json.loads(Path(self.store or STORE).read_text(encoding="utf-8"))
            return [{"name": r["name"], "state": r["state"]} for r in rows
                    if isinstance(r.get("name"), str) and r.get("state") in STATES][:MAX_ITEMS]
        except (OSError, ValueError, AttributeError, TypeError, KeyError):
            return []

    def write(self, rows):
        path = Path(self.store or STORE)
        path.parent.mkdir(parents=True, exist_ok=True)
        draft = path.with_name(path.name + ".part")
        draft.write_text(json.dumps(rows, indent=1), encoding="utf-8")
        os.replace(draft, path)

    def listing(self):
        with self.lock:
            rows = self.load()
            left = max(0, round(self.clear_until - self.clock()))
            return {"items": rows, "bed_clear_seconds": left,
                    "next": next((i for i, r in enumerate(rows) if r["state"] != "printed"), None)}

    def add(self, name):
        with self.lock:
            rows = self.load()
            if not isinstance(name, str) or not name:
                raise ValueError("Choose a file from the library.")
            if len(rows) >= MAX_ITEMS:
                raise ValueError(f"The plan holds at most {MAX_ITEMS} files.")
            rows.append({"name": name, "state": "waiting"})
            self.write(rows)
        return self.listing()

    def row(self, rows, index):
        if type(index) is not int or not 0 <= index < len(rows):
            raise ValueError("No such line in the plan.")
        return rows[index]

    def remove(self, index):
        with self.lock:
            rows = self.load()
            self.row(rows, index)
            del rows[index]
            self.write(rows)
        return self.listing()

    def move(self, index, step):
        with self.lock:
            rows = self.load()
            self.row(rows, index)
            if step not in (-1, 1) or not 0 <= index + step < len(rows):
                raise ValueError("It cannot move that way.")
            rows[index], rows[index + step] = rows[index + step], rows[index]
            self.write(rows)
        return self.listing()

    def mark(self, index, state):
        with self.lock:
            rows = self.load()
            if state not in ("waiting", "printed"):
                raise ValueError("Mark it waiting or printed.")
            self.row(rows, index)["state"] = state
            self.write(rows)
        return self.listing()

    def tick(self, confirm):
        """The user says the bed is clear. Good for one staging within two minutes."""
        if confirm is not True:
            raise ValueError("Tick that the bed is clear.")
        with self.lock:
            self.clear_until = self.clock() + TICK
        return self.listing()

    def untick(self):
        with self.lock:
            self.clear_until = 0.0

    def stage(self, printing):
        """Mark the next file staged and use up the tick. Returns its name. Starts nothing."""
        with self.lock:
            rows = self.load()
            index = next((i for i, r in enumerate(rows) if r["state"] != "printed"), None)
            if index is None:
                raise ValueError("Nothing is waiting in the plan.")
            if printing:
                raise ValueError("A print is running. Wait for it to end and clear the bed.")
            if self.clock() >= self.clear_until:
                raise ValueError("Tick that the bed is clear first. The tick lasts two minutes.")
            self.clear_until = 0.0
            rows[index]["state"] = "staged"
            self.write(rows)
            return rows[index]["name"]

    def unstage(self, name):
        """Staging failed after the tick was used. Put the line back to waiting."""
        with self.lock:
            rows = self.load()
            for row in rows:
                if row["name"] == name and row["state"] == "staged":
                    row["state"] = "waiting"
                    break
            self.write(rows)

    def print_event(self, event):
        """Told by the history. A start or an end always clears the tick. An end marks a staged file printed."""
        with self.lock:
            self.clear_until = 0.0
            if event in ("finished", "stopped", "ended_early"):
                rows = self.load()
                for row in rows:
                    if row["state"] == "staged":
                        row["state"] = "printed" if event == "finished" else "waiting"
                        self.write(rows)
                        break
