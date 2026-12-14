"""Spool ledger: how much filament is left on each spool. Kept on this computer.

Field names follow Spoolman's spool and filament objects (filament.name,
filament.material, filament.vendor.name, filament.density, filament.diameter,
filament.weight, used_weight, remaining_weight, used_length,
remaining_length, registered, first_used, last_used, archived, comment), and
`use` takes use_length or use_weight like Spoolman's use endpoint. The names
are from memory of that API. No Spoolman server has been compared or synced.

When the print history sees a print end, the slicer's filament length for
that file is taken off the active spool: all of it for a finished print, and
the share given by the last progress for a print that ended early. Both are
estimates. Weigh the spool and use Measure to correct the ledger.

Nothing here contacts a printer or the network.
"""
from datetime import datetime, timezone
from pathlib import Path
import json
import math
import os
import threading

from tools import paths

ROOT = Path(__file__).resolve().parents[1]
STORE = paths.data_dir() / "spools.json"
LOG = paths.data_dir() / "spool-log.jsonl"
DENSITY = {"PLA": 1.24, "PETG": 1.27, "ABS": 1.04, "ASA": 1.07, "TPU": 1.21, "PA": 1.14, "PC": 1.20}
MAX_SPOOLS = 200


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def grams_per_mm(filament):
    return math.pi * (filament["diameter"] / 2) ** 2 * filament["density"] / 1000


def text(value, label, most, needed=False):
    if value in (None, "") and not needed:
        return ""
    if not isinstance(value, str) or not (1 if needed else 0) <= len(value.strip()) <= most or not value.isprintable():
        raise ValueError(f"{label}: use up to {most} plain characters.")
    return value.strip()


def number(value, label, low, high):
    if type(value) not in (int, float) or value != value or not low <= value <= high:
        raise ValueError(f"{label} must be a number from {low:g} to {high:g}.")
    return float(value)


class Ledger:
    def __init__(self, store=None, log=None):
        self.store, self.log = store, log
        self.lock = threading.RLock()

    def load(self):
        try:
            data = json.loads(Path(self.store or STORE).read_text(encoding="utf-8"))
            if isinstance(data.get("spools"), list) and type(data.get("next_id")) is int:
                return data
        except (OSError, ValueError, AttributeError):
            pass
        return {"spools": [], "active": None, "next_id": 1}

    def write(self, data):
        path = Path(self.store or STORE)
        path.parent.mkdir(parents=True, exist_ok=True)
        draft = path.with_name(path.name + ".part")
        draft.write_text(json.dumps(data, indent=1), encoding="utf-8")
        os.replace(draft, path)

    @staticmethod
    def view(spool):
        per_mm = grams_per_mm(spool["filament"])
        left = spool["filament"]["weight"] - spool["used_weight"]
        return dict(spool, remaining_weight=round(max(0.0, left), 1), used_length=round(spool["used_weight"] / per_mm),
                    remaining_length=round(max(0.0, left) / per_mm), over=left < 0)

    def listing(self):
        data = self.load()
        return {"spools": [self.view(s) for s in data["spools"]], "active": data["active"]}

    def find(self, data, spool_id):
        for spool in data["spools"]:
            if spool["id"] == spool_id and type(spool_id) is int:
                return spool
        raise ValueError("Unknown spool.")

    def add(self, body):
        if not isinstance(body, dict):
            raise ValueError("Send the spool as one object.")
        material = text(body.get("material"), "Material", 20).upper() or "PLA"
        weight = number(body.get("weight", 1000), "Filament weight in grams", 50, 10000)
        with self.lock:
            data = self.load()
            if len(data["spools"]) >= MAX_SPOOLS:
                raise ValueError("The ledger is full. Archive is not enough: edit data/spools.json.")
            spool = {"id": data["next_id"], "registered": now(), "first_used": None, "last_used": None,
                     "filament": {"name": text(body.get("name"), "Name", 80, needed=True), "material": material,
                                  "vendor": {"name": text(body.get("vendor"), "Vendor", 40)},
                                  "density": number(body.get("density", DENSITY.get(material, 1.24)), "Density", 0.5, 3),
                                  "diameter": number(body.get("diameter", 1.75), "Diameter", 1, 3.5), "weight": weight},
                     "used_weight": number(body.get("used_weight", 0), "Used weight", 0, weight),
                     "archived": False, "comment": text(body.get("comment"), "Comment", 200)}
            data["spools"].append(spool)
            data["next_id"] += 1
            if data["active"] is None:
                data["active"] = spool["id"]
            self.write(data)
        return self.listing()

    def select(self, spool_id):
        with self.lock:
            data = self.load()
            if spool_id is not None and self.find(data, spool_id)["archived"]:
                raise ValueError("That spool is archived.")
            data["active"] = spool_id
            self.write(data)
        return self.listing()

    def archive(self, spool_id, archived):
        with self.lock:
            data = self.load()
            self.find(data, spool_id)["archived"] = archived is True
            if archived is True and data["active"] == spool_id:
                data["active"] = None
            self.write(data)
        return self.listing()

    def use(self, spool_id, use_length=None, use_weight=None, note=None):
        """Take filament off a spool: a length in mm or a weight in g, not both."""
        if (use_length is None) == (use_weight is None):
            raise ValueError("Give a length or a weight, not both.")
        with self.lock:
            data = self.load()
            spool = self.find(data, spool_id)
            grams = number(use_weight, "Weight", 0, 10000) if use_length is None else \
                number(use_length, "Length", 0, 5_000_000) * grams_per_mm(spool["filament"])
            spool["used_weight"] = round(spool["used_weight"] + grams, 4)
            spool["last_used"] = now()
            spool["first_used"] = spool["first_used"] or spool["last_used"]
            self.write(data)
            entry = {"time": spool["last_used"], "spool": spool_id, "grams": round(grams, 2),
                     "mm": round(grams / grams_per_mm(spool["filament"])), **(note or {})}
            path = Path(self.log or LOG)
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as out:
                out.write(json.dumps(entry) + "\n")
        return entry

    def measure(self, spool_id, remaining_weight):
        """Set what is left from a weighing. The weight is filament only, without the empty reel."""
        with self.lock:
            data = self.load()
            spool = self.find(data, spool_id)
            left = number(remaining_weight, "Remaining weight", 0, spool["filament"]["weight"])
            spool["used_weight"] = round(spool["filament"]["weight"] - left, 2)
            self.write(data)
        return self.listing()

    def print_ended(self, result, info):
        """Called when the history sees a print end. Returns what was taken off, or None."""
        info = info if isinstance(info, dict) else {}
        length, pct = info.get("filament_mm"), info.get("progress_pct")
        if result not in ("finished", "stopped", "ended_early") or type(length) not in (int, float) or length <= 0:
            return None
        share = 1.0 if result == "finished" else (pct / 100 if type(pct) in (int, float) and 0 <= pct <= 100 else None)
        with self.lock:
            active = self.load()["active"]
            if active is None or share is None:
                return None
            return self.use(active, use_length=length * share,
                            note={"name": info.get("name"), "result": result, "estimate": True})

    def preflight(self, need_mm):
        """Is there enough on the active spool for a file needing this length?"""
        data = self.load()
        if type(need_mm) not in (int, float) or need_mm <= 0:
            return {"enough": None, "message": "The slicer gave no filament length for this file."}
        if data["active"] is None:
            return {"enough": None, "message": "No active spool, so filament was not checked."}
        spool = self.view(self.find(data, data["active"]))
        enough = spool["remaining_length"] >= need_mm
        words = f"{need_mm / 1000:.1f} m needed, about {spool['remaining_length'] / 1000:.1f} m left on {spool['filament']['name']}."
        return {"enough": enough, "need_mm": round(need_mm), "remaining_mm": spool["remaining_length"],
                "message": ("Enough filament: " if enough else "Not enough filament: ") + words}
