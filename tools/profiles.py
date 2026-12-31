"""Profile studio, part one: resolve slicer presets and compare two of them.

Reads OrcaSlicer JSON presets and PrusaSlicer INI presets from this computer:
an installed slicer, a sealed snapshot export, or files dropped into
data/profiles. Follows each preset's parents to flat values and records
which preset every value came from.

Read-only. It never writes a preset, never contacts a printer or the network,
and never copies profile text into the repository.

Inheritance rules come from reading OrcaSlicer and PrusaSlicer source. No
slicer was run to confirm them.
"""
import argparse
import json
import os
from pathlib import Path
import re
import sys
import tarfile

if __package__:
    from . import paths
else:
    import paths

ROOT = Path(__file__).resolve().parents[1]
KINDS = ("machine", "process", "filament")
PRUSA_KIND = {"printer": "machine", "print": "process", "filament": "filament"}
META = {"type", "name", "inherits", "from", "setting_id", "filament_id", "instantiation", "version",
        "is_custom_defined", "base_id", "renamed_from",
        "filament_settings_id", "print_settings_id", "printer_settings_id"}
FILE_LIMIT = 4 * 1024 * 1024
MAX_DEPTH = 32
DEFAULT = "slicer default"
CATEGORIES = (("G-code", ("gcode",)), ("Temperature", ("temp",)), ("Cooling", ("fan", "cool", "slowdown")),
              ("Acceleration", ("accel", "jerk")), ("Speed", ("speed", "feedrate", "volumetric")),
              ("Retraction", ("retract", "wipe", "z_hop", "lift", "deretract")),
              ("Support and adhesion", ("support", "raft", "brim", "skirt")),
              ("Infill", ("infill", "fill_")), ("Layers and widths", ("layer", "width", "height", "wall", "perimeter")))


class Library:
    """Presets by (kind, name), with notes about anything that could not be read."""
    def __init__(self):
        self.presets = {}           # (kind, name) -> {"values", "parents", "origin", "family"}
        self.notes = []

    def add(self, kind, name, values, parents, origin, family):
        if (kind, name) in self.presets:
            self.notes.append(f"{name} is defined twice. The later one is used ({origin}).")
        self.presets[(kind, name)] = {"values": values, "parents": parents, "origin": origin, "family": family}

    def names(self):
        return {kind: sorted(name for k, name in self.presets if k == kind) for kind in KINDS}


def add_orca(lib, text, origin):
    try:
        data = json.loads(text)
    except ValueError:
        lib.notes.append(f"{origin} is not valid JSON.")
        return
    if not isinstance(data, dict) or data.get("type") not in KINDS or not isinstance(data.get("name"), str):
        return                                          # an index, a machine model, or something else
    parent = data.get("inherits")
    values = {k: v for k, v in data.items() if k not in META and isinstance(k, str)}
    lib.add(data["type"], data["name"], values, [parent] if isinstance(parent, str) and parent else [], origin, "orca")


def ini_pairs(lines):
    values = {}
    for line in lines:
        key, mark, value = line.partition("=")
        if mark and key.strip() and not line.lstrip().startswith(("#", ";")):
            values[key.strip()] = value.strip()
    return values


def add_prusa(lib, text, origin, kind=None, name=None):
    """A config bundle with [print:Name] sections, or one preset file when kind and name are given."""
    def keep(kind, name, lines):
        values = ini_pairs(lines)
        parents = [p.strip() for p in values.pop("inherits", "").split(";") if p.strip()]
        lib.add(kind, name, values, parents, origin, "prusa")

    if kind:
        return keep(kind, name, text.splitlines())
    current, lines = None, []
    for line in text.splitlines():
        head = re.match(r"\[([a-z_]+):(.+)\]\s*$", line)
        if head or re.match(r"\[.+\]\s*$", line):
            if current:
                keep(*current, lines)
            current = (PRUSA_KIND[head[1]], head[2].strip()) if head and head[1] in PRUSA_KIND else None
            lines = []
        elif current:
            lines.append(line)
    if current:
        keep(*current, lines)


def add_path(lib, path):
    """Read one folder, .tar export, .json preset or .ini bundle into the library."""
    path = Path(path)
    if path.is_dir():
        for item in sorted(path.rglob("*")):
            if item.is_file() and item.suffix.lower() in (".json", ".ini") and item.stat().st_size <= FILE_LIMIT:
                text = item.read_text(encoding="utf-8", errors="replace")
                if item.suffix.lower() == ".json":
                    add_orca(lib, text, item.name)
                elif item.parent.name in PRUSA_KIND and "[" not in text.split("\n", 1)[0]:
                    add_prusa(lib, text, item.name, PRUSA_KIND[item.parent.name], item.stem)
                else:
                    add_prusa(lib, text, item.name)
    elif path.suffix.lower() == ".tar":
        with tarfile.open(path) as archive:
            for member in archive:
                suffix = member.name.rsplit(".", 1)[-1].lower()
                if member.isfile() and suffix in ("json", "ini") and member.size <= FILE_LIMIT:
                    text = archive.extractfile(member).read().decode("utf-8", "replace")
                    origin = member.name.rsplit("/", 1)[-1]
                    add_orca(lib, text, origin) if suffix == "json" else add_prusa(lib, text, origin)
    elif path.is_file() and path.stat().st_size <= FILE_LIMIT:
        text = path.read_text(encoding="utf-8", errors="replace")
        add_orca(lib, text, path.name) if path.suffix.lower() == ".json" else add_prusa(lib, text, path.name)
    else:
        lib.notes.append(f"{path.name} could not be read.")
    return lib


def load(paths):
    lib = Library()
    for path in paths:
        add_path(lib, path)
    return lib


def resolve(lib, kind, name):
    """Flatten one preset. Returns values with their source, the chain, and any problems."""
    if (kind, name) not in lib.presets:
        raise ValueError("No such preset in this source.")
    values, chain, problems = {}, [], []

    def walk(current, trail):
        preset = lib.presets.get((kind, current))
        if preset is None:
            problems.append(f"{trail[-1]} inherits from {current}, which is not in this source. "
                            "Its values are missing below.")
            return
        if current in trail:
            problems.append("Inheritance loop: " + " → ".join(trail[trail.index(current):] + [current]) + ".")
            return
        if len(trail) >= MAX_DEPTH:
            problems.append(f"More than {MAX_DEPTH} levels of parents. Stopped at {current}.")
            return
        for parent in preset["parents"]:                # earlier parents first. Later ones override
            walk(parent, trail + [current])
        for key, value in preset["values"].items():
            values[key] = {"value": value, "source": current}
        if current not in chain:
            chain.append(current)

    walk(name, [])
    return {"kind": kind, "name": name, "family": lib.presets[(kind, name)]["family"],
            "chain": chain[::-1], "problems": problems,
            "values": {key: values[key] for key in sorted(values)}}


def number(text):
    text = text.strip()
    percent = text.endswith("%")
    try:
        value = float(text[:-1] if percent else text)
    except ValueError:
        return text
    return ("%", value) if percent else value


def normal(value):
    """A comparable form: '0.20' equals '0.2', and a one-item list equals its item."""
    if isinstance(value, list):
        items = tuple(number(str(item)) for item in value)
    elif isinstance(value, str):
        parts = value.split(",")
        numbers = [number(part) for part in parts]
        items = tuple(numbers) if len(parts) > 1 and all(not isinstance(n, str) for n in numbers) else (number(value),)
    else:
        items = (value,)
    return items[0] if len(items) == 1 else items


def category(key):
    for label, words in CATEGORIES:
        if any(word in key for word in words):
            return label
    return "Other"


def show(value):
    if isinstance(value, list):
        return ", ".join(str(item) for item in value)
    return str(value)


def diff(a, b):
    """Settings that differ between two resolved presets, grouped by category."""
    rows = []
    for key in sorted(set(a["values"]) | set(b["values"])):
        left, right = a["values"].get(key), b["values"].get(key)
        if left and right and normal(left["value"]) == normal(right["value"]):
            continue
        rows.append({"key": key, "category": category(key),
                     "a": show(left["value"]) if left else DEFAULT, "a_source": left["source"] if left else None,
                     "b": show(right["value"]) if right else DEFAULT, "b_source": right["source"] if right else None})
    order = [label for label, _ in CATEGORIES] + ["Other"]
    rows.sort(key=lambda row: (order.index(row["category"]), row["key"]))
    notes = []
    if a["family"] != b["family"]:
        notes.append("These presets are from different slicers. Their setting names differ, so most rows are not comparable.")
    return {"rows": rows, "same": len(set(a["values"]) & set(b["values"])) - sum(
                1 for row in rows if row["a_source"] and row["b_source"]),
            "notes": notes, "problems": a["problems"] + b["problems"]}


def sources(root=None, home=None, apps=None, data=None):
    """Places on this computer that hold presets. Only the ones that exist."""
    given = home or apps
    root, home, apps = Path(root or ROOT), Path(home or Path.home()), Path(apps or "/Applications")
    # An explicit root keeps its own data folder, so a test root never reads the real one.
    data = Path(data) if data else (root / "data" if root != ROOT else paths.data_dir())
    support = home / "Library/Application Support"
    anker = apps / "OrcaSlicer.app/Contents/Resources/profiles/Anker"
    if sys.platform == "win32" and not given:
        support = Path(os.environ.get("APPDATA") or home / "AppData/Roaming")
        anker = Path(os.environ.get("ProgramFiles") or "C:/Program Files") / "OrcaSlicer/resources/profiles/Anker"
    if sys.platform == "linux" and not given:
        support = Path(os.environ.get("XDG_CONFIG_HOME") or home / ".config")
        anker = support / "OrcaSlicer/system/Anker"     # Orca's own copy: the app itself is one AppImage file
    found = []

    def offer(key, label, paths):
        paths = [p for p in paths if p.exists()]
        if paths:
            found.append({"id": key, "label": label, "paths": paths})

    offer("orca", "Installed OrcaSlicer (Anker profiles and your presets)",
          [anker, support / "OrcaSlicer/user"])
    for app, folder in (("PrusaSlicer", "PrusaSlicer"), ("SuperSlicer", "SuperSlicer")):
        offer(app.lower(), f"Installed {app} (Anker bundle and your presets)",
              [support / folder / "vendor/Anker.ini", support / folder / "vendor/AnkerMake.ini",
               *(support / folder / kind for kind in PRUSA_KIND)])
    if sys.platform == "linux" and not given:           # a Flatpak keeps its settings in its own folder
        orca = home / ".var/app/com.orcaslicer.OrcaSlicer/config/OrcaSlicer"
        prusa = home / ".var/app/com.prusa3d.PrusaSlicer/config/PrusaSlicer"
        offer("orca-flatpak", "OrcaSlicer from Flatpak (Anker profiles and your presets)",
              [orca / "system/Anker", orca / "user"])
        offer("prusaslicer-flatpak", "PrusaSlicer from Flatpak (Anker bundle and your presets)",
              [prusa / "vendor/Anker.ini", prusa / "vendor/AnkerMake.ini", *(prusa / kind for kind in PRUSA_KIND)])
    for tar in sorted(data.glob("*/exports/*.tar")):
        offer(f"snapshot:{tar.parent.parent.name}:{tar.name}", f"Sealed snapshot {tar.parent.parent.name}", [tar])
    offer("dropped", "Files in data/profiles", [data / "profiles"])
    return found


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("source", type=Path, nargs="+", help="folder, .tar export, .json preset or .ini bundle")
    parser.add_argument("--kind", choices=KINDS, default="filament")
    parser.add_argument("--show", metavar="NAME", help="resolve one preset")
    parser.add_argument("--diff", nargs=2, metavar=("A", "B"), help="compare two presets")
    args = parser.parse_args(argv)
    lib = load(args.source)
    for note in lib.notes:
        print("note:", note)
    try:
        if args.diff:
            result = diff(resolve(lib, args.kind, args.diff[0]), resolve(lib, args.kind, args.diff[1]))
            for row in result["rows"]:
                print(f"[{row['category']}] {row['key']}: {row['a']}  |  {row['b']}")
            problems = result["problems"]
        elif args.show:
            result = resolve(lib, args.kind, args.show)
            print(" <- ".join(result["chain"]))
            for key, item in result["values"].items():
                print(f"{key} = {show(item['value'])}    ({item['source']})")
            problems = result["problems"]
        else:
            for name in lib.names()[args.kind]:
                print(name)
            problems = []
    except ValueError as exc:
        parser.exit(2, f"{exc}\n")
    for problem in problems:
        print("problem:", problem)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
