"""Check OrcaSlicer and PrusaSlicer presets before you import them.

Reads local files only and never contacts a printer or the network. It exits
with 1 when a slicer would refuse or misread a preset: a missing version, a
value that is not text, a name that differs from the file name, or a
temperature above the firmware limit. It warns on things it cannot confirm,
such as a parent preset it has no profile folder to look up.

Rules come from reading OrcaSlicer and PrusaSlicer source, listed in
docs/research-printer-management.md. No slicer was run to confirm them.
"""
import argparse
import json
from pathlib import Path
import re
import sys

try:
    from tools.gcode_check import MODELS
except ImportError:  # run as a script
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from tools.gcode_check import MODELS

ORCA_TYPES = ("machine", "machine_model", "process", "filament")
ORCA_HOTEND = ("nozzle_temperature", "nozzle_temperature_initial_layer")
ORCA_BED = tuple(f"{plate}_plate_temp{suffix}" for plate in ("hot", "textured", "cool", "eng")
                 for suffix in ("", "_initial_layer"))
PRUSA_HOTEND = ("temperature", "first_layer_temperature")
PRUSA_BED = ("bed_temperature", "first_layer_bed_temperature")
VERSION = re.compile(r"\d+(\.\d+){1,3}$")


def orca_names(folder):
    """Preset names from an OrcaSlicer profile folder: vendor indexes and user files."""
    names = set()
    for path in Path(folder).rglob("*.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        if isinstance(data.get("name"), str) and data.get("type") in ORCA_TYPES:
            names.add(data["name"])
        for key in ("machine_list", "process_list", "filament_list", "machine_model_list"):
            for entry in data.get(key) or []:
                if isinstance(entry, dict) and isinstance(entry.get("name"), str):
                    names.add(entry["name"])
    return names


def prusa_names(bundle):
    names = set()
    for line in Path(bundle).read_text(encoding="utf-8", errors="replace").splitlines():
        match = re.match(r"\[(print|filament|printer):(.+)\]\s*$", line)
        if match:
            names.add(match[2])
    return names


def numbers(value):
    for item in value if isinstance(value, list) else [value]:
        try:
            yield float(item)
        except (TypeError, ValueError):
            pass


def limits(problems, values, keys, limit, what, model):
    for key in keys:
        if any(n > limit for n in numbers(values.get(key))):
            problems.append(f"{key} is above the {model.upper()} {what} limit of {limit} °C")


def lint_orca(path, model=None, known=None):
    problems, warnings = [], []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        return [f"not valid JSON: {exc}"], warnings
    if not isinstance(data, dict):
        return ["top level is not an object"], warnings
    if not isinstance(data.get("version"), str) or not VERSION.match(data["version"]):
        problems.append("no parseable version. OrcaSlicer refuses the preset")
    if data.get("type") not in ORCA_TYPES:
        problems.append(f"type must be one of {', '.join(ORCA_TYPES)}")
    if data.get("name") != path.stem:
        problems.append(f"name {data.get('name')!r} differs from the file name {path.stem!r}")
    for key, value in data.items():
        flat = value if isinstance(value, list) else [value]
        if not all(isinstance(item, str) for item in flat):
            problems.append(f"{key} must be text or a list of text, not a number or true/false")
    printers = data.get("compatible_printers") or []
    printers = printers if isinstance(printers, list) else [printers]
    if model is None:
        text = " ".join(map(str, printers + [data.get("name", ""), data.get("inherits", "")]))
        model = "m5c" if "M5C" in text else "m5"
    limits(problems, data, ORCA_HOTEND, MODELS[model]["hotend"], "nozzle", model)
    limits(problems, data, ORCA_BED, MODELS[model]["bed"], "bed", model)
    start = data.get("machine_start_gcode")
    if isinstance(start, str) and "M4899 T3" not in start:
        warnings.append("machine_start_gcode has no M4899 T3, so the printer stays in the slow mode")
    parent = data.get("inherits")
    if not parent:
        warnings.append("no inherits. Missing settings take OrcaSlicer's built-in defaults")
    elif known is None:
        warnings.append(f"cannot confirm the parent {parent!r} exists. Pass --orca-profiles")
    else:
        for name in [parent] + [p for p in printers if isinstance(p, str)]:
            if name not in known:
                (problems if name == parent else warnings).append(
                    f"{name!r} is not in the profile folder")
    return problems, warnings


def lint_prusa(path, model=None, known=None):
    problems, warnings, values = [], [], {}
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, ValueError) as exc:
        return [f"cannot read: {exc}"], warnings
    for number, line in enumerate(text.splitlines(), 1):
        if not line.strip() or line.lstrip().startswith(("#", ";")):
            continue
        if line.startswith("["):
            return ["this is a bundle with sections, not a single preset"], warnings
        key, sep, value = line.partition("=")
        if not sep:
            problems.append(f"line {number} is not key = value")
            continue
        values[key.strip()] = value.strip()
    model = model or ("m5c" if "M5C" in path.stem else "m5")
    limits(problems, {k: v.split(",") for k, v in values.items()}, PRUSA_HOTEND,
           MODELS[model]["hotend"], "nozzle", model)
    limits(problems, {k: v.split(",") for k, v in values.items()}, PRUSA_BED,
           MODELS[model]["bed"], "bed", model)
    parent = values.get("inherits", "").strip('"')
    if "start_gcode" in values and "M4899 T3" not in values["start_gcode"]:
        warnings.append("start_gcode has no M4899 T3, so the printer stays in the slow mode")
    if not parent:
        if "print_host" not in values and len(values) < 20:
            warnings.append("no inherits and few settings. The rest take PrusaSlicer's defaults")
    elif known is not None and parent not in known:
        problems.append(f"the parent {parent!r} is not in the bundle")
    elif known is not None and parent.endswith("@AMCE"):
        problems.append(f"{parent!r} comes from an imported config bundle. PrusaSlicer cannot "
                        "inherit from it. Rerun filament_preset.py with --prusa-bundle")
    elif known is None:
        warnings.append(f"inherits {parent!r}. This loads only with that vendor bundle installed")
    return problems, warnings


def lint(path, model=None, orca=None, prusa=None):
    path = Path(path)
    if path.suffix.lower() == ".json":
        return lint_orca(path, model, orca)
    if path.suffix.lower() == ".ini":
        return lint_prusa(path, model, prusa)
    return ["not a .json or .ini preset"], []


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("presets", nargs="+", type=Path, help=".json (OrcaSlicer) or .ini (PrusaSlicer)")
    parser.add_argument("--model", choices=sorted(MODELS), help="default: guessed from the preset")
    parser.add_argument("--orca-profiles", type=Path, metavar="DIR", action="append",
                        help="OrcaSlicer system or user folder, to check parents exist. Repeatable")
    parser.add_argument("--prusa-bundle", type=Path, metavar="INI",
                        help="vendor or config bundle, to check parents exist")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    orca = prusa = None
    if args.orca_profiles:
        orca = set().union(*(orca_names(folder) for folder in args.orca_profiles))
        orca |= {p.stem for p in args.presets if p.suffix.lower() == ".json"}
    if args.prusa_bundle:
        prusa = prusa_names(args.prusa_bundle)
    report, failed = {}, False
    for path in args.presets:
        problems, warnings = lint(path, args.model, orca, prusa)
        failed = failed or bool(problems)
        report[str(path)] = {"problems": problems, "warnings": warnings}
        if not args.json:
            print(f"{path}: {'FAIL' if problems else 'ok'}")
            for line in problems:
                print("  problem:", line)
            for line in warnings:
                print("  warning:", line)
    if args.json:
        print(json.dumps(report, indent=2))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
