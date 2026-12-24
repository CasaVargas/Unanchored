"""Rooted M5: read whole replies straight from the motion board. See docs/rooted-host.md.

Only for a printer the owner rooted with M5-Open and gave Unanchored's SSH key.
Sends a fixed list of reads over /dev/ttyS5 and nothing else. The stock app,
maker_app_sample, holds that port, so it is paused for about four seconds and
always resumed, also when the connection drops.

Refused unless Monitor shows the printer idle with both heaters off.
"""
from datetime import datetime, timezone
from pathlib import Path
import re
import subprocess

from tools import paths

READS = ("M503", "M114", "M105", "M420 V")
WINDOW = 4                      # seconds the app is paused while replies are read
BEGIN, END, ERR = "UNANCHORED-BEGIN", "UNANCHORED-END", "UNANCHORED-ERR:"

# Runs on the printer under BusyBox sh. $1 is the paused PID.
SCRIPT = r"""
set -- $(pidof maker_app_sample)
[ "$#" -eq 1 ] || { echo "UNANCHORED-ERR: expected one maker_app_sample, found $#"; exit 3; }
grep -q '^State:.*T' /proc/$1/status && { echo "UNANCHORED-ERR: the printer app is already paused"; exit 3; }
( trap '' HUP INT TERM; sleep %(failsafe)d; kill -CONT $1 ) >/dev/null 2>&1 &
trap 'kill -CONT $1' EXIT HUP INT TERM
OUT=/tmp/unanchored-read.$$
kill -STOP $1
( end=$(( $(date +%%s) + %(window)d )); while [ $(date +%%s) -lt $end ]; do dd if=/dev/ttyS5 bs=512 count=1 2>/dev/null; done ) > $OUT &
R=$!
sleep 0.3
printf '%(lines)s' > /dev/ttyS5
wait $R
kill -CONT $1
grep -q '^State:.*T' /proc/$1/status && echo "UNANCHORED-ERR: the printer app did not resume"
echo UNANCHORED-BEGIN
tr -d '\r' < $OUT
echo UNANCHORED-END
rm -f $OUT
""" % {"failsafe": WINDOW + 2, "window": WINDOW, "lines": "".join(line + r"\n" for line in READS)}


class Refused(ValueError):
    pass


def folder():
    return paths.data_dir() / "rooted"


def key():
    return folder() / "id_ed25519"


def known_hosts():
    return folder() / "known_hosts"


def ready(ip):
    """True when this computer has the key and has already trusted this printer's host key."""
    hosts = known_hosts()
    if not key().is_file() or not hosts.is_file():
        return False
    return any(line.split(" ", 1)[0].split(",")[0].strip("[]").split("]:")[0] == ip
               for line in hosts.read_text().splitlines() if line and not line.startswith("#"))


def check(values):
    """Why a read is not allowed now, or None. values are Monitor's current values."""
    state = values.get("print_state")
    if state not in ("ended", None):
        return "The printer is " + state + ". Reads are only allowed while it is idle."
    if state is None:
        return "Monitor has not reported the print state yet."
    for name, label in (("nozzle_target_c", "Nozzle"), ("bed_target_c", "Bed")):
        target = values.get(name)
        if target is None:
            return label + " target not reported yet."
        if target > 0:
            return label + " heater is on. Reads are only allowed with both heaters off."
    return None


def run(ip, timeout=25, ssh=None):
    """Run SCRIPT on the printer and return the raw reply text."""
    ssh = ssh or paths.tool("ssh") or next((p for p in (Path("/usr/bin/ssh"),) if p.is_file()), None)
    if not ssh:
        raise Refused("ssh was not found on this computer.")
    command = [str(ssh), "-i", str(key()), "-o", "IdentitiesOnly=yes", "-o", "BatchMode=yes",
               "-o", "StrictHostKeyChecking=yes", "-o", "UserKnownHostsFile=" + str(known_hosts()),
               "-o", "ConnectTimeout=5", "root@" + ip, "sh -s"]
    try:
        # Bytes, not text: on Windows text mode would send the script with CRLF line ends.
        done = subprocess.run(command, input=SCRIPT.encode(), capture_output=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise Refused("The printer did not answer over SSH in time. Its app resumes by itself.")
    out = done.stdout.decode(errors="replace").replace("\r\n", "\n")
    for line in out.splitlines():
        if line.startswith(ERR):
            raise Refused(line[len(ERR):].strip())
    if BEGIN not in out or END not in out:
        tail = (done.stderr.decode(errors="replace").strip().splitlines() or ["no output"])[-1]
        raise Refused("SSH to the printer failed: " + tail)
    return out.split(BEGIN, 1)[1].split(END, 1)[0].strip("\n")


NUMBER = r"-?\d+(?:\.\d+)?"


def words(line):
    """'M906 X800 Y1600 Z800' -> {'X': 800.0, ...}. Letters without a number are kept as True."""
    found = {}
    for token in line.split()[1:]:
        if token.startswith(";"):
            break
        letter, rest = token[0], token[1:]
        if letter.isalpha() and re.fullmatch(NUMBER, rest):
            found[letter] = float(rest)
        elif letter.isalpha() and not rest:
            found[letter] = True
    return found


def parse(text):
    """Settings, bed mesh, position and temperatures from the raw reply."""
    settings, mesh, position, temps = {}, {}, {}, {}
    anker = {}
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("echo:"):
            line = line[5:].strip()
        match = re.match(r"G29 W I(\d+) J(\d+) Z(" + NUMBER + ")", line)
        if match:
            mesh[(int(match[2]), int(match[1]))] = float(match[3])
            continue
        match = re.match(r"(z[12]):(" + NUMBER + ")$", line)
        if match:
            anker[match[1]] = float(match[2])
            continue
        match = re.match(r"([MG]\d+)\b", line)
        if match and match[1] not in ("M503", "M114", "M105") and not line.startswith(("M settings", "G29 W")):
            settings.setdefault(match[1], []).append(words(line))
            continue
        if line.startswith("X:") and "Count" in line:
            for axis, value in re.findall(r"([XYZE]):(" + NUMBER + ")", line.split("Count")[0]):
                position[axis] = float(value)
            continue
        match = re.search(r"T:(" + NUMBER + r") /(" + NUMBER + r") B:(" + NUMBER + r") /(" + NUMBER + ")", line)
        if match:
            temps = {"nozzle_c": float(match[1]), "nozzle_target_c": float(match[2]),
                     "bed_c": float(match[3]), "bed_target_c": float(match[4])}
    grid = []
    if mesh:
        rows = max(j for j, _ in mesh) + 1
        cols = max(i for _, i in mesh) + 1
        grid = [[mesh.get((j, i)) for i in range(cols)] for j in range(rows)]
    return {"settings": settings, "mesh": grid, "position": position, "temps": temps, "anker": anker}


def summary(parsed):
    """The few values the settings panel shows, or None where the reply had none."""
    first = lambda code, letter: next((entry[letter] for entry in parsed["settings"].get(code, [])
                                       if letter in entry), None)
    return {"probe_z": first("M851", "Z"), "advance_k": first("M900", "K"),
            "max_speed_x": first("M203", "X"), "max_speed_y": first("M203", "Y"),
            "max_accel_x": first("M201", "X"), "max_accel_y": first("M201", "Y"),
            "accel_print": first("M204", "P"), "steps_e": first("M92", "E"),
            "pid_nozzle": [first("M301", c) for c in "PID"], "pid_bed": [first("M304", c) for c in "PID"],
            "current_x": first("M906", "X"), "current_y": first("M906", "Y"), "current_e": first("M906", "E")}


def save(text, when=None):
    """Keep the raw reply as a dated backup on this computer. Returns its file name."""
    when = when or datetime.now(timezone.utc)
    folder().mkdir(parents=True, exist_ok=True)
    path = folder() / ("settings-" + when.strftime("%Y%m%d-%H%M%S") + ".txt")
    path.write_text(text + "\n")
    return path.name


def read(ip, values, runner=run):
    """The whole Phase 1 read: check, run, parse, save."""
    if not ready(ip):
        raise Refused("This printer is not set up for rooted reads on this computer. See docs/rooted-host.md.")
    problem = check(values)
    if problem:
        raise Refused(problem + " Nothing was sent.")
    text = runner(ip)
    parsed = parse(text)
    if not parsed["settings"]:
        raise Refused("The printer answered, but no settings came back. Try again in a minute.")
    return {"summary": summary(parsed), "mesh": parsed["mesh"], "position": parsed["position"],
            "temps": parsed["temps"], "saved": save(text), "raw": text}
