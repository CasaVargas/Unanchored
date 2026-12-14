"""Profile studio, part two: make and edit your own slicer presets, and export them.

Your presets live in data/profiles/mine on this computer. Nothing here writes
anywhere else: never into a slicer's own folders, never to a printer.

A preset you save keeps every key it already had. Only the settings you
change are touched. The old file is copied to data/profile-backups first, and
the new one is written to a staging file, checked, then moved into place.

A preset is refused when tools/preset_lint.py finds a problem, for example a
nozzle or bed temperature above the firmware limit for the chosen model.

Exports go to data/exports:
- NAME.orca_filament and NAME.orca_printer, zip bundles in the layout
  OrcaSlicer's own export writes.
- A PrusaSlicer config bundle (.ini) with your presets flattened, because
  PrusaSlicer cannot inherit from an imported bundle.

The formats come from reading each slicer's source. No slicer has imported
these files yet.
"""
from datetime import datetime, timezone
from pathlib import Path
import json
import os
import re
import shutil
import zipfile

from tools import preset_lint, profiles
from tools import paths
from tools.filament_preset import ORCA_VERSION

ROOT = Path(__file__).resolve().parents[1]
MINE = paths.data_dir() / "profiles/mine"
BACKUPS = paths.data_dir() / "profile-backups"
EXPORTS = paths.data_dir() / "exports"
FAMILIES = ("orca", "prusa")
PRUSA_FOLDER = {"machine": "printer", "process": "print", "filament": "filament"}
ORCA_ID = {"machine": "printer_settings_id", "process": "print_settings_id", "filament": "filament_settings_id"}
NAME = re.compile(r"[^\s./\\:*?\"<>|\[\]=;#][^/\\:*?\"<>|\[\]=;#]{0,79}")
KEY = re.compile(r"[a-z][a-z0-9_]{0,79}")
VALUE_LIMIT = 20000
MAX_CHANGES = 200


def stamp():
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def check_name(name):
    if not isinstance(name, str) or not NAME.fullmatch(name) or name != name.strip() or not name.isprintable():
        raise ValueError("Use a preset name of up to 80 plain characters, without / \\ : * ? \" < > | [ ] = ; #.")
    return name


def own_path(family, kind, name, mine=None):
    if family not in FAMILIES or kind not in profiles.KINDS:
        raise ValueError("Unknown preset family or type.")
    folder = Path(mine or MINE) / family / (kind if family == "orca" else PRUSA_FOLDER[kind])
    return folder / (check_name(name) + (".json" if family == "orca" else ".ini"))


def library(paths, mine=None):
    """The chosen source plus your own presets."""
    mine = Path(mine or MINE)
    paths = list(paths)
    inside = any(mine == Path(p) or Path(p) in mine.parents for p in paths)
    return profiles.load(paths + ([mine] if mine.is_dir() and not inside else []))


def owned(kind, mine=None):
    """Names of your presets of one type, by family."""
    found = {}
    for family in FAMILIES:
        folder = own_path(family, kind, "x", mine).parent
        found[family] = sorted(p.stem for p in folder.glob("*.json" if family == "orca" else "*.ini")) \
            if folder.is_dir() else []
    return found


def read_own(path, family):
    if not path.is_file():
        return None
    text = path.read_text(encoding="utf-8")
    if family == "orca":
        data = json.loads(text)
        if not isinstance(data, dict):
            raise ValueError("Your preset file is damaged. Restore it from data/profile-backups.")
        return data
    return profiles.ini_pairs(text.splitlines())


def render(raw, family):
    if family == "orca":
        return json.dumps(raw, indent=4, ensure_ascii=False) + "\n"
    return "# Made with Unanchored's profile studio.\n" + "".join(f"{key} = {value}\n" for key, value in raw.items())


def save(lib, family, kind, name, parent=None, changes=None, model="m5", mine=None, backups=None):
    """Create or update one of your presets. Returns the path written."""
    path = own_path(family, kind, name, mine)
    changes = changes or {}
    if not isinstance(changes, dict) or len(changes) > MAX_CHANGES:
        raise ValueError("Send the changed settings as a list of at most 200.")
    if model not in preset_lint.MODELS:
        raise ValueError("Choose M5 or M5C.")
    raw = read_own(path, family)
    if raw is None:
        if (kind, name) in lib.presets:
            raise ValueError("A preset with this name already exists in the source. Choose another name.")
        base = lib.presets.get((kind, parent))
        if not isinstance(parent, str) or base is None:
            raise ValueError("Choose the preset this one is based on.")
        if base["family"] != family:
            raise ValueError("The new preset must be for the same slicer as the one it is based on.")
        if family == "orca":
            raw = {"type": kind, "name": name, "version": ORCA_VERSION, "inherits": parent, "from": "User",
                   "instantiation": "true", ORCA_ID[kind]: [name]}
        else:
            raw = {"inherits": parent}
    else:
        parent = raw.get("inherits") or None
    inherited = profiles.resolve(lib, kind, parent)["values"] if (kind, parent) in lib.presets else {}
    for key, value in changes.items():
        if not isinstance(key, str) or not KEY.fullmatch(key) or key in profiles.META or key in ORCA_ID.values():
            raise ValueError(f"{key!r} is not a setting that can be edited here.")
        if value is None:
            raw.pop(key, None)                          # back to the parent's value
            continue
        if not isinstance(value, str) or len(value) > VALUE_LIMIT or "\r" in value or "\0" in value:
            raise ValueError(f"The value for {key} must be text.")
        if family == "prusa":
            if "\n" in value:
                raise ValueError(f"{key}: write a line break as \\n. PrusaSlicer presets are one line per setting.")
            raw[key] = value
            continue
        shape = raw.get(key, inherited.get(key, {}).get("value"))
        if isinstance(shape, list) and len(shape) > 1:
            raise ValueError(f"{key} has {len(shape)} values, one per extruder or step. It cannot be edited here.")
        raw[key] = [value] if isinstance(shape, list) else value
    staging = path.parent / ".staging"
    staging.mkdir(parents=True, exist_ok=True)
    draft = staging / path.name
    try:
        draft.write_text(render(raw, family), encoding="utf-8")
        problems, _ = (preset_lint.lint_orca if family == "orca" else preset_lint.lint_prusa)(draft, model)
        if problems:
            raise ValueError("Not saved. " + ". ".join(p[0].upper() + p[1:] for p in problems) + ".")
        if path.is_file():
            backups = Path(backups or BACKUPS)
            backups.mkdir(parents=True, exist_ok=True)
            shutil.copy2(path, backups / f"{stamp()}-{family}-{kind}-{path.name}")
        os.replace(draft, path)
    finally:
        draft.unlink(missing_ok=True)
        try:
            staging.rmdir()
        except OSError:
            pass
    return path


def export_file(folder, name):
    folder = Path(folder or EXPORTS)
    folder.mkdir(parents=True, exist_ok=True)
    return folder / name


def write_zip(path, entries):
    draft = path.with_name(path.name + ".part")
    with zipfile.ZipFile(draft, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, text in entries:
            archive.writestr(name, text)
    os.replace(draft, path)
    return path


def export_orca_filament(name, mine=None, exports=None):
    """One of your OrcaSlicer filament presets as NAME.orca_filament."""
    path = own_path("orca", "filament", name, mine)
    if not path.is_file():
        raise ValueError("Only your own OrcaSlicer filament presets can be exported.")
    entry = f"Anker/{name}.json"
    structure = {"bundle_id": f"offline_{name}_{stamp()}", "bundle_type": "filament config bundle",
                 "filament_name": name, "printer_vendor": [{"vendor": "Anker", "filament_path": [entry]}], "version": ""}
    return write_zip(export_file(exports, name + ".orca_filament"),
                     [(entry, path.read_text(encoding="utf-8")), ("bundle_structure.json", json.dumps(structure))])


def export_orca_printer(name, mine=None, exports=None):
    """One of your OrcaSlicer printer presets, with all your filament and process presets, as NAME.orca_printer."""
    path = own_path("orca", "machine", name, mine)
    if not path.is_file():
        raise ValueError("Only your own OrcaSlicer printer presets can be exported.")
    entries, listed = [(f"printer/{name}.json", path.read_text(encoding="utf-8"))], {"filament": [], "process": []}
    for kind in ("filament", "process"):
        for other in owned(kind, mine)["orca"]:
            entry = f"{kind}/{other}.json"
            entries.append((entry, own_path("orca", kind, other, mine).read_text(encoding="utf-8")))
            listed[kind].append(entry)
    structure = {"bundle_id": f"offline_{name}_{stamp()}", "bundle_type": "printer config bundle",
                 "printer_preset_name": name, "printer_config": [entries[0][0]],
                 "filament_config": listed["filament"], "process_config": listed["process"], "version": ""}
    return write_zip(export_file(exports, name + ".orca_printer"),
                     entries + [("bundle_structure.json", json.dumps(structure))])


def export_prusa_bundle(lib, mine=None, exports=None, name="Unanchored presets"):
    """All your PrusaSlicer presets, flattened, as one config bundle."""
    lines, count = ["# PrusaSlicer config bundle made with Unanchored's profile studio.",
                    "# Import with File, Import, Import Config Bundle."], 0
    for kind, section in (("process", "print"), ("filament", "filament"), ("machine", "printer")):
        for preset in owned(kind, mine)["prusa"]:
            flat = profiles.resolve(lib, kind, preset)
            if flat["problems"]:
                raise ValueError(f"{preset} cannot be exported. " + " ".join(flat["problems"]))
            lines += ["", f"[{section}:{preset}]"] + [f"{key} = {item['value']}" for key, item in flat["values"].items()]
            count += 1
    if not count:
        raise ValueError("You have no PrusaSlicer presets to export yet.")
    path = export_file(exports, check_name(name) + ".ini")
    draft = path.with_name(path.name + ".part")
    draft.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.replace(draft, path)
    return path
