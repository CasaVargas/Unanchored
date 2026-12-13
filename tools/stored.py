"""Files stored on the printer: list them, and print one.

Listing sends MQTT 1009 once. It is a read.

Printing a stored file sends MQTT 1010 with the file's path, once. It then
waits for the printer's own 1044 notice naming the same path. Only when that
arrives does it send MQTT 1008 value 1 with the path, once. If the notice
does not arrive, start is not sent. Nothing is sent twice.

Start needs the typed word PRINT, a fresh idle state from the printer, and a
path the printer itself listed in the last ten minutes. There is no delete.

The message shapes come from community notes that did not state the printer
model. Tested against experiments/printer_sim.py only. None of this has run
on a real M5.
"""
import threading
import time

from tools import motion, transport

SOURCES = {"onboard": 1, "usb": 0}
WORD = "PRINT"
LIST_AGE = 600          # seconds a listing stays good for starting a print
MAX_FILES = 200


def clean(entries, source):
    """Keep well-formed entries from the printer's list. Everything else is dropped."""
    found, seen = [], set()
    for entry in entries if isinstance(entries, list) else ():
        path = entry.get("path") if isinstance(entry, dict) else None
        if (not isinstance(path, str) or not 1 <= len(path) <= 255 or not path.isprintable()
                or not path.startswith("/") or path in seen):
            continue
        name = entry.get("name")
        if not isinstance(name, str) or not 1 <= len(name) <= 255 or not name.isprintable():
            name = path.rsplit("/", 1)[-1]
        stamp = entry.get("timestamp")
        seen.add(path)
        found.append({"name": name, "path": path, "source": source,
                      "timestamp": stamp if type(stamp) is int and 0 < stamp < 2 ** 33 else None})
        if len(found) >= MAX_FILES:
            break
    return found


class Stored:
    def __init__(self, link, clock=time.monotonic):
        self.link, self.clock = link, clock
        self.lists = {}             # source -> (time read, files)
        self.lock = threading.Lock()

    def status(self, **extra):
        now = self.clock()
        return {"lists": {source: {"files": files, "age": int(now - at)} for source, (at, files) in self.lists.items()},
                "word": WORD, **extra}

    def run(self, action, body, printing=None, levelling=False):
        if action == "status":
            return self.status()
        if not self.lock.acquire(blocking=False):
            raise motion.Refused("Another printer file request is still running.")
        try:
            if action == "list":
                return self.listing(body.get("source"))
            if action == "print":
                return self.start(body.get("path"), body.get("confirm"), printing, levelling)
            raise ValueError("Unknown printer files action.")
        finally:
            self.lock.release()

    def listing(self, source):
        if source not in SOURCES:
            raise ValueError("Choose onboard or usb.")
        try:
            entries = self.link.command(1009, {"value": SOURCES[source]})
        except transport.Busy as exc:
            raise motion.Refused(str(exc)) from None
        except TimeoutError:
            self.lists.pop(source, None)
            return self.status(note="The printer did not answer the list request. It was sent once. "
                                    "The storage may be empty or missing, or this printer may not support it.")
        files = clean(entries, source)
        self.lists[source] = (self.clock(), files)
        return self.status(note=f"{len(files)} file{'' if len(files) == 1 else 's'} listed.")

    def start(self, path, confirm, printing, levelling):
        now = self.clock()
        known = [f for at, files in self.lists.values() if now - at <= LIST_AGE for f in files if f["path"] == path]
        if not isinstance(path, str) or not known:
            raise ValueError("List the printer's files again, then choose one.")
        if confirm != WORD:
            raise ValueError(f"Type {WORD} to start this file.")
        if levelling:
            raise motion.Refused("Levelling is running. Nothing was sent.")
        if printing is not False:
            raise motion.Refused("Not sent. The printer did not report that it is idle.")
        self.link.believe(printing=False)
        try:
            chosen = self.link.command(1010, {"filePath": path, "type": 0}, confirmed=True)
        except transport.Blocked as exc:
            raise motion.Refused(f"Not sent. {exc}.") from None
        except transport.Busy as exc:
            raise motion.Refused(str(exc)) from None
        if chosen != path:
            return self.status(sent=["select"], started=False,
                               note="The printer did not confirm the file. Start was not sent. "
                                    "The file request was sent once. Check the printer.")
        try:
            self.link.command(1008, {"value": 1, "filePath": path}, confirmed=True)
        except (transport.Blocked, transport.Busy) as exc:
            return self.status(sent=["select"], started=False, note=f"Start was not sent. {exc}. Check the printer.")
        finally:
            self.link.believe(printing=None)
        return self.status(sent=["select", "start"], started=True,
                           note=f"Start sent once for {known[0]['name']}. The printer does not answer this command. "
                                "Check the printer. Use Stop, or the power switch if it must stop now.")
