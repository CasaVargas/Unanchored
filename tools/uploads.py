"""Receive sliced G-code from a slicer. Stores files on this computer only.

OrcaSlicer, PrusaSlicer and others can "upload to an OctoPrint host". This
module answers that upload in OctoPrint's shape, keeps the file under
data/uploads/ and runs tools/gcode_check.py on it.

Nothing here contacts a printer. A slicer's "upload and print" is stored
and marked as requested. It never starts a print: the answer says
effectivePrint false.

Each request needs the API key from data/upload-key, made on first use.
"""
from datetime import datetime, timezone
from pathlib import Path
import hmac
import json
import re
import secrets

from tools import gcode_check

ROOT = Path(__file__).resolve().parents[1]
FOLDER = ROOT / "data/uploads"
KEY = ROOT / "data/upload-key"
LIMIT = 128 * 1024 * 1024
MAX_FILES = 100
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9 ._+()\[\]-]{0,119}\.gcode", re.I)
VERSION = {"api": "0.1", "server": "1.9.0", "text": "OctoPrint 1.9.0 (Liberator upload host)"}


class Rejected(ValueError):
    """An upload that was refused. Carries the HTTP status to answer with."""
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


def key(path=None):
    """The API key. Created on first use, readable only by this user."""
    path = Path(path or KEY)
    try:
        value = path.read_text().strip()
        if len(value) >= 32:
            return value
    except FileNotFoundError:
        pass
    value = secrets.token_urlsafe(32)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value + "\n")
    path.chmod(0o600)
    return value


def allowed(given, path=None):
    return isinstance(given, str) and hmac.compare_digest(given.encode(), key(path).encode())


def parts(content_type, body):
    """Split one multipart/form-data body into {field: (filename, bytes)}."""
    match = re.fullmatch(r'multipart/form-data;\s*boundary="?([^";]{1,70})"?', content_type or "", re.I)
    if not match:
        raise Rejected(400, "Send the file as multipart/form-data.")
    found = {}
    for chunk in body.split(b"--" + match[1].encode())[1:]:
        if chunk[:2] == b"--":
            break
        head, gap, data = chunk.partition(b"\r\n\r\n")
        if not gap:
            raise Rejected(400, "Damaged upload.")
        about = re.search(rb'(?im)^content-disposition:\s*form-data;(.*)$', head)
        field = about and re.search(rb'\bname="([^"]*)"', about[1])
        if not field:
            raise Rejected(400, "Damaged upload.")
        filename = re.search(rb'\bfilename="([^"]*)"', about[1])
        found[field[1].decode("utf-8", "replace")] = (
            filename[1].decode("utf-8", "replace") if filename else None, data[:-2] if data.endswith(b"\r\n") else data)
    return found


def receive(content_type, body, model="m5", folder=None):
    """Store one uploaded file. Returns the OctoPrint-shaped answer."""
    folder = Path(folder or FOLDER)
    fields = parts(content_type, body)
    if "file" not in fields or not fields["file"][0]:
        raise Rejected(400, "No file in the upload.")
    name = fields["file"][0].replace("\\", "/").rsplit("/", 1)[-1].strip()
    data = fields["file"][1]
    if name.lower().endswith(".bgcode") or data[:4] == b"GCDE":
        raise Rejected(415, "Binary G-code is not supported. Turn off binary G-code in the slicer.")
    if not NAME.fullmatch(name):
        raise Rejected(400, "Use a .gcode file name with letters, digits, spaces and . _ + ( ) [ ] -.")
    if not data.strip() or b"\0" in data[:4096]:
        raise Rejected(400, "The file is empty or not plain G-code.")
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / name
    if not target.exists() and len(list(folder.glob("*.gcode"))) >= MAX_FILES:
        raise Rejected(507, f"{MAX_FILES} files are stored already. Remove some from data/uploads first.")
    report = gcode_check.check(data.decode("utf-8", "replace").splitlines(), model)
    wanted = (fields.get("print", (None, b""))[1].strip().lower() == b"true")
    target.write_bytes(data)
    note = {"received": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"), "bytes": len(data),
            "print_requested": wanted, "check": report}
    (folder / (name + ".json")).write_text(json.dumps(note, indent=2) + "\n")
    return {"files": {"local": {"name": name, "origin": "local", "path": name}}, "done": True,
            "effectivePrint": False, "effectiveSelect": False,
            "liberator": {"print_requested": wanted, "check_ok": report["ok"],
                          "note": "Stored on this computer. Liberator never starts a print from an upload."}}


def listing(folder=None):
    """Stored files, newest first, with their check result."""
    folder = Path(folder or FOLDER)
    rows = []
    for path in folder.glob("*.gcode") if folder.is_dir() else ():
        try:
            note = json.loads((folder / (path.name + ".json")).read_text())
            check = note["check"]
            rows.append({"name": path.name, "bytes": int(note["bytes"]), "received": str(note["received"]),
                         "print_requested": bool(note["print_requested"]), "ok": bool(check["ok"]),
                         "summary": check["summary"],
                         "findings": [{"level": f["level"], "message": f["message"], "line": f["line"],
                                       "count": f["count"]} for f in check["findings"]][:20]})
        except (OSError, ValueError, KeyError, TypeError):
            rows.append({"name": path.name, "bytes": path.stat().st_size, "received": "", "print_requested": False,
                         "ok": None, "summary": None, "findings": []})
    return sorted(rows, key=lambda row: row["received"], reverse=True)


def read(name, folder=None):
    folder = Path(folder or FOLDER)
    if not isinstance(name, str) or not NAME.fullmatch(name) or not (folder / name).is_file():
        raise ValueError("No such received file.")
    return (folder / name).read_bytes()
