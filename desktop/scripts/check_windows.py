"""Check an unpacked Windows app before its installer is kept.

    check_windows.py APP-FOLDER        the folder that holds unanchored.exe

Reads the files only. Writes nothing. Never contacts a printer or the network.
Exits 1 and prints each problem when one is found.
"""
import os
from pathlib import Path
import struct
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_bundle  # noqa: E402

REPO = Path(__file__).resolve().parents[2]
REQUIRED = ("unanchored.exe", "core/tools/serve.py", "core/bundle/ankerctl/ssl/ankermake-mqtt.crt",
            "python/python.exe", "bin/mosquitto.exe", "bin/ffmpeg.exe")
REQUIRED_LICENCES = (*check_bundle.REQUIRED_LICENCES, "mingw-w64-NOTICE.txt",
                     "webview2-loader-LICENSE.txt")
# Ready-made wheels, compiled on machines like the ones this build runs on. Only the
# checkout's own path is a leak there.
WHEELS = "python/Lib/site-packages/"
PROGRAMS = (".exe", ".dll", ".pyd")
AMD64 = 0x8664
# DLLs that are part of every supported Windows. api-ms-win-* are its API sets.
SYSTEM = frozenset("""
    advapi32 avicap32 bcrypt bcryptprimitives combase comctl32 crypt32 dwmapi gdi32 imm32
    iphlpapi kernel32 msimg32 msvcrt ntdll ole32 oleaut32 propsys psapi rpcrt4 secur32 shell32 shlwapi ucrtbase user32
    userenv uxtheme version winmm ws2_32
""".split())


def is_program(path):
    with open(path, "rb") as stream:
        return stream.read(2) == b"MZ"


def imports(data):
    """(machine, the DLL names it loads at start) of a 64-bit PE file. ValueError if it is not one."""
    try:
        header = struct.unpack_from("<I", data, 0x3C)[0]
        if data[:2] != b"MZ" or data[header:header + 4] != b"PE\0\0":
            raise ValueError("not a Windows program")
        machine, count = struct.unpack_from("<HH", data, header + 4)
        size = struct.unpack_from("<H", data, header + 20)[0]
        optional = header + 24
        if struct.unpack_from("<H", data, optional)[0] != 0x20B:
            return machine, []
        sections = [struct.unpack_from("<IIII", data, optional + size + 40 * i + 8) for i in range(count)]

        def offset(address):
            for virtual_size, start, raw_size, raw in sections:
                if start <= address < start + max(virtual_size, raw_size):
                    return address - start + raw
            raise ValueError("broken import table")

        table = struct.unpack_from("<I", data, optional + 112 + 8)[0]
        names = []
        while table:
            name = struct.unpack_from("<I", data, offset(table) + 12)[0]
            if not name:
                break
            at = offset(name)
            names.append(data[at:data.index(b"\0", at)].decode("ascii"))
            table += 20
        return machine, names
    except (struct.error, IndexError, UnicodeDecodeError) as error:
        raise ValueError(f"cannot be read ({error})")


def builder_paths():
    """Paths of this build that must not end up in the app, in lower case.

    On GitHub Actions only this build's own places under the home folder count:
    upstream wheels are compiled on the same runners. See check_bundle.py."""
    home = str(Path.home())
    if os.environ.get("GITHUB_ACTIONS") == "true":
        paths = [f"{home}\\{place}" for place in (".cargo", ".rustup")]
    else:
        paths = [home]
    paths.append(str(REPO))
    return [form.lower().encode() for p in paths
            for form in {p, p.replace("\\", "/"), p.replace("\\", "\\\\")} if len(p) > 3]


def check_program(rel, data, shipped, problems):
    try:
        machine, names = imports(data)
    except ValueError as error:
        problems.append(f"{rel}: {error}")
        return
    if machine != AMD64:
        problems.append(f"{rel}: is not a 64-bit x86 program")
    for name in names:
        base = name.lower().removesuffix(".dll")
        if name.lower() not in shipped and base not in SYSTEM and not base.startswith("api-ms-win-"):
            problems.append(f"{rel}: loads {name}, which is not in the app or part of Windows")


def check(app, builder=None):
    """Problems found in the app folder, as plain strings. An empty list means it passes."""
    app = Path(app)
    needles = builder_paths() if builder is None else [n.lower() for n in builder]
    problems = [f"{name}: missing" for name in REQUIRED if not (app / name).is_file()]
    files = sorted(p for p in app.rglob("*") if p.is_file())
    shipped = {p.name.lower() for p in files if p.suffix.lower() == ".dll"}
    for path in files:
        rel = path.relative_to(app).as_posix()
        if path.suffix in (".pyc", ".pyo"):
            problems.append(f"{rel}: Python bytecode")
        data = path.read_bytes()
        if data[:2] == b"MZ" or path.suffix.lower() in PROGRAMS:
            check_program(rel, data, shipped, problems)
        folded = data.lower()
        for needle in needles:
            if needle in folded and not (rel.startswith(WHEELS) and b".cargo" in needle):
                problems.append(f"{rel}: contains the builder's path {needle.decode()}")
    licences = app / "licenses"
    for name in REQUIRED_LICENCES:
        if not (licences / name).is_file() or not (licences / name).stat().st_size:
            problems.append(f"licenses/{name}: missing or empty")
    wheels = licences / check_bundle.WHEEL_LICENCES
    if not any(p.is_file() and p.stat().st_size for p in wheels.rglob("*")):
        problems.append(f"licenses/{check_bundle.WHEEL_LICENCES}: missing or has no licences")
    return problems


def main(argv):
    if len(argv) != 2:
        print("usage: check_windows.py APP-FOLDER", file=sys.stderr)
        return 2
    problems = check(argv[1])
    for problem in problems:
        print(problem)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
