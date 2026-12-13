"""Turn your calibration results into OrcaSlicer and PrusaSlicer filament presets.

Run the calibration steps in docs/print-quality.md, then pass the values you
measured. The Orca preset inherits an Orca system filament for the M5 family
and changes only the values you give. The PrusaSlicer preset inherits an
Ankermgmt community filament. Nothing is sent anywhere.

PrusaSlicer only lets a preset inherit from an installed vendor bundle. If you
imported AMCE_config_bundle.ini instead, pass it with --prusa-bundle and the
tool writes a complete preset from the matching filament in your own file.
Check the result with tools/preset_lint.py. Slicer import is untested.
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

ROOT = Path(__file__).resolve().parents[1]
PRINTERS = {
    "m5": ("M5", ["Anker M5 0.4 nozzle", "Liberator M5 0.4 nozzle"]),
    "m5c": ("M5C", ["Anker M5C 0.4 nozzle", "Liberator M5C 0.4 nozzle"]),
    "m5-allmetal": ("M5", ["Anker M5 All-Metal 0.4 nozzle"]),
}
ORCA_BASES = {
    "pla": "Generic PLA @Anker", "pla+": "Generic PLA+ @Anker", "silk": "Generic PLA Silk @Anker",
    "petg": "Generic PETG @Anker", "abs": "Generic ABS @Anker", "asa": "Generic ASA @Anker",
    "tpu": "Generic TPU @Anker", "pa": "Generic PA @Anker", "pc": "Generic PC @Anker",
}
PRUSA_BASES = {
    "pla": "Generic PLA/PLA+ @ANKER-CE", "pla+": "Generic PLA/PLA+ @ANKER-CE",
    "silk": "Generic PLA/PLA+ @ANKER-CE", "petg": "Generic PETG @ANKER-CE",
    "abs": "Generic ABS @ANKER-CE", "asa": "Generic ABS @ANKER-CE", "tpu": "Generic TPU 95A @ANKER-CE",
}
# The importable AMCE config bundle uses different names from the vendor bundle.
PRUSA_BUNDLE_NAMES = {
    "Generic PLA/PLA+ @ANKER-CE": "Generic PLA-PLA+ @AMCE", "Generic PETG @ANKER-CE": "Generic PETG @AMCE",
    "Generic ABS @ANKER-CE": "Generic ABS @AMCE", "Generic TPU 95A @ANKER-CE": "Generic TPU 95A @AMCE",
}
# OrcaSlicer refuses a preset without a parseable version. Matches the pinned 2.5.3.
ORCA_VERSION = "2.5.3.0"
RANGES = {
    "flow_ratio": (0.8, 1.2), "pressure_advance": (0.0, 1.0),
    "retraction_length": (0.0, 6.0), "retraction_speed": (10.0, 80.0),
    "max_volumetric_speed": (1.0, 40.0), "nozzle_temp": (150, None), "bed_temp": (0, None),
}


def validate(values, printer):
    model = MODELS["m5c" if PRINTERS[printer][0] == "M5C" else "m5"]
    problems = []
    limits = dict(RANGES)
    limits["nozzle_temp"] = (150, model["hotend"])
    limits["first_layer_temp"] = (150, model["hotend"])
    limits["bed_temp"] = (0, model["bed"])
    limits["first_layer_bed_temp"] = (0, model["bed"])
    for key, value in values.items():
        if value is None or key not in limits:
            continue
        low, high = limits[key]
        if (low is not None and value < low) or (high is not None and value > high):
            problems.append(f"{key.replace('_', ' ')} {value:g} is outside {low:g}..{high:g}")
    return problems


def orca(name, material, printer, v):
    preset = {"type": "filament", "name": name, "version": ORCA_VERSION,
              "inherits": ORCA_BASES[material],
              "from": "User", "instantiation": "true",
              "filament_settings_id": [name],
              "compatible_printers": PRINTERS[printer][1]}

    def put(key, value, fmt="{:g}"):
        if value is not None:
            preset[key] = [fmt.format(value)]

    put("nozzle_temperature", v["nozzle_temp"])
    put("nozzle_temperature_initial_layer", v["first_layer_temp"] or v["nozzle_temp"])
    for key in ("hot_plate_temp", "textured_plate_temp"):
        put(key, v["bed_temp"])
        put(key + "_initial_layer", v["first_layer_bed_temp"] or v["bed_temp"])
    put("filament_flow_ratio", v["flow_ratio"])
    if v["pressure_advance"] is not None:
        preset["enable_pressure_advance"] = ["1"]
        put("pressure_advance", v["pressure_advance"])
    put("filament_retraction_length", v["retraction_length"])
    put("filament_retraction_speed", v["retraction_speed"])
    put("filament_max_volumetric_speed", v["max_volumetric_speed"])
    return json.dumps(preset, indent=4) + "\n"


def bundle_section(path, name):
    """Return the key order and values of one filament in the user's own bundle."""
    keys, values, inside = [], {}, False
    for line in Path(path).read_text(encoding="utf-8", errors="replace").splitlines():
        if line.startswith("["):
            inside = line.strip() == f"[filament:{name}]"
        elif inside and " = " in line or inside and line.rstrip().endswith(" ="):
            key, _, value = line.partition(" =")
            keys.append(key.strip())
            values[key.strip()] = value.strip()
    return keys, values


def prusa(name, material, v, bundle=None):
    if material not in PRUSA_BASES:
        return None
    base = PRUSA_BASES[material]
    if bundle:
        for parent in (PRUSA_BUNDLE_NAMES[base], base):
            keys, values = bundle_section(bundle, parent)
            if keys:
                break
        else:
            raise ValueError(f"No filament for {material} in {Path(bundle).name}")
        if "inherits" in values:
            raise ValueError(f"{parent} inherits another preset. Use a flattened config bundle.")
        lines = [f"# PrusaSlicer filament preset: copy into the filament folder of the",
                 f"# configuration directory. Complete copy of {parent} with your values."]
        values["filament_settings_id"] = f'"{name}"'
    else:
        keys, values = [], {}
        lines = [f"# PrusaSlicer filament preset: copy into the filament folder of the",
                 f"# configuration directory. Needs the AnkerMakeCE vendor bundle installed.",
                 f"# With only AMCE_config_bundle.ini imported, rerun with --prusa-bundle.",
                 f"inherits = {base}"]

    def put(key, value):
        if value is not None:
            if key not in values:
                keys.append(key)
            values[key] = f"{value:g}"

    put("temperature", v["nozzle_temp"])
    put("first_layer_temperature", v["first_layer_temp"] or v["nozzle_temp"])
    put("bed_temperature", v["bed_temp"])
    put("first_layer_bed_temperature", v["first_layer_bed_temp"] or v["bed_temp"])
    put("extrusion_multiplier", v["flow_ratio"])
    put("filament_retract_length", v["retraction_length"])
    put("filament_retract_speed", v["retraction_speed"])
    put("filament_max_volumetric_speed", v["max_volumetric_speed"])
    if v["pressure_advance"] is not None:
        key = "start_filament_gcode"
        if key not in values:
            keys.append(key)
        old = values.get(key, "").strip('"')
        old = re.sub(r"M900 K[0-9.]+[^\\]*(\\n)?", "", old)
        line = f"M900 K{v['pressure_advance']:g} ; {name}"
        values[key] = '"' + line + ("\\n" + old if old else "") + '"'
    return "\n".join(lines + [f"{k} = {values[k]}" for k in keys]) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("name", help='preset name, e.g. "Brand PLA Black (M5)"')
    parser.add_argument("--material", choices=sorted(ORCA_BASES), required=True)
    parser.add_argument("--printer", choices=sorted(PRINTERS), default="m5")
    parser.add_argument("--nozzle-temp", type=float)
    parser.add_argument("--first-layer-temp", type=float)
    parser.add_argument("--bed-temp", type=float)
    parser.add_argument("--first-layer-bed-temp", type=float)
    parser.add_argument("--flow-ratio", type=float)
    parser.add_argument("--pressure-advance", type=float, help="K from the Orca PA test")
    parser.add_argument("--retraction-length", type=float)
    parser.add_argument("--retraction-speed", type=float)
    parser.add_argument("--max-volumetric-speed", type=float)
    parser.add_argument("--prusa-bundle", type=Path, metavar="INI",
                        help="your AMCE_config_bundle.ini, for a complete PrusaSlicer preset")
    parser.add_argument("--out", type=Path, default=ROOT / "data/presets")
    args = parser.parse_args(argv)
    keys = ("nozzle_temp", "first_layer_temp", "bed_temp", "first_layer_bed_temp",
            "flow_ratio", "pressure_advance", "retraction_length", "retraction_speed",
            "max_volumetric_speed")
    values = {k: getattr(args, k) for k in keys}
    if all(v is None for v in values.values()):
        parser.error("give at least one calibrated value")
    problems = validate(values, args.printer)
    if problems:
        parser.exit(1, "Not written: " + "; ".join(problems) + "\n")
    # OrcaSlicer takes a user preset's name from its file name, so keep them equal.
    stem = re.sub(r"[^A-Za-z0-9+._ ()-]", "_", args.name).strip() or "filament"
    try:
        text = prusa(stem, args.material, values, args.prusa_bundle)
    except (OSError, ValueError) as exc:
        parser.exit(1, f"Not written: {exc}\n")
    args.out.mkdir(parents=True, exist_ok=True)
    written = []
    path = args.out / f"{stem}.json"
    path.write_text(orca(stem, args.material, args.printer, values))
    written.append(path)
    if text and args.printer != "m5-allmetal":
        path = args.out / f"{stem}.ini"
        path.write_text(text)
        written.append(path)
    for path in written:
        print("Wrote", path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
