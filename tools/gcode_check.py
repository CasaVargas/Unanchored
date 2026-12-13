"""Check a sliced G-code file against stock M5 or M5C limits before sending it.

Reads one local file and never contacts a printer or the network. Limits come
from the published eufyMake Marlin configurations pinned in sources.lock.json
(M5) and extras.lock.json (M5C); see docs/print-quality.md.
"""
import argparse
import json
from pathlib import Path
import re
import sys

# Marlin refuses targets above MAXTEMP minus overshoot (15 C hotend, 10 C bed).
MODELS = {
    "m5": {"name": "M5", "x": 235.0, "y": 235.0, "z": 250.0, "hotend": 260, "bed": 100},
    "m5c": {"name": "M5C", "x": 220.0, "y": 220.0, "z": 250.0, "hotend": 310, "bed": 115},
}
TOLERANCE = 0.5
MIN_EXTRUDE_TEMP = 170
HEAD = re.compile(r"^\s*([GMgm]\d+)")
WORD = re.compile(r"([A-Za-z])\s*([-+]?(?:\d+\.?\d*|\.\d+))")
AREA = re.compile(r"^;\s*(?:printable_area|bed_shape)\s*=\s*(.+)$")
FLAVOR = re.compile(r"^;\s*(?:FLAVOR:\s*|gcode_flavor\s*=\s*)(\S+)")


def check(lines, model="m5"):
    lim = MODELS[model]
    found = []

    def add(level, line_no, message):
        found.append({"level": level, "line": line_no, "message": message})

    pos = {"X": None, "Y": None, "Z": None}
    e_pos = 0.0
    absolute_xyz = True
    absolute_e = True
    nozzle_target = 0.0
    m4899_t3 = False
    extruded = False
    xs, ys, zmax = [], [], 0.0
    first_out = None
    max_hotend = max_bed = 0.0

    for no, raw in enumerate(lines, 1):
        text = raw.strip()
        if text.startswith(";"):
            m = AREA.match(text)
            if m:
                pts = [p.split("x") for p in re.split(r"[,\s]+", m.group(1).strip()) if "x" in p]
                try:
                    w = max(float(a) for a, _ in pts)
                    d = max(float(b) for _, b in pts)
                except ValueError:
                    continue
                if abs(w - lim["x"]) > TOLERANCE or abs(d - lim["y"]) > TOLERANCE:
                    add("error", no, f"Sliced for a {w:g} x {d:g} mm bed, but the "
                        f"{lim['name']} bed is {lim['x']:g} x {lim['y']:g} mm. Pick the "
                        f"{lim['name']} printer profile and slice again.")
            m = FLAVOR.match(text)
            if m and not m.group(1).lower().startswith("marlin"):
                add("warn", no, f"G-code flavor is {m.group(1)}; the M5 family runs Marlin.")
            continue
        code = text.split(";", 1)[0].strip()
        if not code:
            continue
        m = HEAD.match(code)
        if not m:
            continue
        head = m.group(1).upper()
        head = head[0] + str(int(head[1:]))
        words = {k.upper(): float(v) for k, v in WORD.findall(code[m.end():])}

        if head == "G90":
            absolute_xyz = absolute_e = True
        elif head == "G91":
            absolute_xyz = absolute_e = False
        elif head == "M82":
            absolute_e = True
        elif head == "M83":
            absolute_e = False
        elif head == "G92":
            if "E" in words:
                e_pos = words["E"]
            for axis in "XYZ":
                if axis in words:
                    pos[axis] = words[axis]
        elif head == "G28":
            for axis in "XYZ":
                pos[axis] = 0.0
        elif head in ("M104", "M109") and "S" in words:
            nozzle_target = words["S"]
            max_hotend = max(max_hotend, words["S"])
            if words["S"] > lim["hotend"]:
                add("error", no, f"Nozzle target {words['S']:g} C is above the {lim['name']} "
                    f"firmware limit of {lim['hotend']} C, which refuses it.")
        elif head in ("M140", "M190") and "S" in words:
            max_bed = max(max_bed, words["S"])
            if words["S"] > lim["bed"]:
                add("error", no, f"Bed target {words['S']:g} C is above the {lim['name']} "
                    f"firmware limit of {lim['bed']} C, which refuses it.")
        elif head == "M4899":
            m4899_t3 = words.get("T") == 3
        elif head == "M593":
            add("warn", no, "M593 (input shaping) has no effect: the published M5 "
                "firmware is built without INPUT_SHAPING.")
        elif head in ("G0", "G1", "G2", "G3"):
            new = dict(pos)
            for axis in "XYZ":
                if axis in words:
                    if absolute_xyz or pos[axis] is None:
                        new[axis] = words[axis]
                    else:
                        new[axis] = pos[axis] + words[axis]
            extruding = False
            if "E" in words:
                delta = words["E"] - e_pos if absolute_e else words["E"]
                e_pos = words["E"] if absolute_e else e_pos + words["E"]
                moves_xy = any(a in words for a in "XY")
                extruding = delta > 0 and moves_xy
                if delta > 0 and nozzle_target < MIN_EXTRUDE_TEMP and first_out is None:
                    add("warn", no, "Extrusion before any nozzle target of "
                        f"{MIN_EXTRUDE_TEMP} C or more; Marlin blocks cold extrusion.")
            if new["Z"] is not None:
                zmax = max(zmax, new["Z"])
                if new["Z"] > lim["z"] + TOLERANCE:
                    add("error", no, f"Z {new['Z']:g} mm exceeds the {lim['z']:g} mm build height.")
            if extruding and new["X"] is not None and new["Y"] is not None:
                if first_out is None:
                    first_out = no
                    extruded = True
                    if not m4899_t3:
                        add("warn", no, "Printing starts without M4899 T3. The published "
                            "firmware then keeps legacy limits (250 mm/s, 2500 mm/s^2) "
                            "and the older pressure advance. Add it to the start G-code.")
                ends = [new]
                if pos["X"] is not None and pos["Y"] is not None:
                    ends.insert(0, pos)
                for pt in ends:
                    xs.append(pt["X"])
                    ys.append(pt["Y"])
                    if not (-TOLERANCE <= pt["X"] <= lim["x"] + TOLERANCE and
                            -TOLERANCE <= pt["Y"] <= lim["y"] + TOLERANCE):
                        add("error", no, f"Extrusion at X{pt['X']:g} Y{pt['Y']:g} is outside "
                            f"the {lim['x']:g} x {lim['y']:g} mm bed.")
            pos = new

    if not extruded:
        add("warn", 0, "No extruding XY moves found. Is this a sliced print?")
    summary = {
        "model": lim["name"],
        "extents": None if not xs else {
            "x": [round(min(xs), 2), round(max(xs), 2)],
            "y": [round(min(ys), 2), round(max(ys), 2)],
            "z_max": round(zmax, 2)},
        "max_nozzle_target": max_hotend,
        "max_bed_target": max_bed,
        "m4899_t3": m4899_t3,
    }
    # Report each distinct message once, keeping the first line it appeared on.
    seen, unique = {}, []
    for item in found:
        if item["message"] in seen:
            seen[item["message"]]["count"] += 1
            continue
        item["count"] = 1
        seen[item["message"]] = item
        unique.append(item)
    return {"ok": not any(f["level"] == "error" for f in unique),
            "summary": summary, "findings": unique}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("file", type=Path)
    parser.add_argument("--model", choices=sorted(MODELS), default="m5")
    parser.add_argument("--json", action="store_true", help="print the full report as JSON")
    args = parser.parse_args(argv)
    try:
        with args.file.open(encoding="utf-8", errors="replace") as stream:
            report = check(stream, args.model)
    except OSError as exc:
        parser.exit(2, f"Cannot read {args.file}: {exc}\n")
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        s = report["summary"]
        print(f"{args.file.name}: checked for {s['model']}")
        if s["extents"]:
            e = s["extents"]
            print(f"  extrusion X {e['x'][0]}..{e['x'][1]}  Y {e['y'][0]}..{e['y'][1]}  "
                  f"top Z {e['z_max']} mm")
        print(f"  highest targets: nozzle {s['max_nozzle_target']:g} C, bed {s['max_bed_target']:g} C")
        for f in report["findings"]:
            where = f" (line {f['line']}" + (f", {f['count']} times" if f["count"] > 1 else "") + ")" \
                if f["line"] else ""
            print(f"  {f['level'].upper()}: {f['message']}{where}")
        print("  OK to send" if report["ok"] else "  Do not send: fix the errors above")
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
