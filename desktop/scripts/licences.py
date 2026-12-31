"""Licence notices for the desktop app's licenses folder (macOS, Windows and Linux).

    licences.py assemble OUT --python PYTHON --from DIR [--from DIR ...]

Canonical licence texts live in desktop/licences/<SPDX id>.txt. The texts that
start with a copyright line upstream (MIT, BSD, Zlib, 0BSD) are kept without
it, and the copyright holders are put in front when a notice is written.

`assemble` copies each --from folder's files into OUT and fails on a name that
is already there. It writes OUT/python-LICENSE.txt, OUT/python-components.txt
(the C libraries built into the Python runtime) and OUT/wheels/<dist>/ (each
wheel's licence files, or, for a wheel without one, the canonical text of the
licence its METADATA names). Reads local files only. Writes only OUT.
"""
import argparse
from email.parser import HeaderParser
from pathlib import Path
import re
import shutil
import sys

ROOT = Path(__file__).resolve().parents[2]
TEXTS = ROOT / "desktop/licences"
# Upstream starts these with "Copyright (c) <holders>"; the file holds the rest.
TEMPLATED = ("MIT", "BSD-2-Clause", "BSD-3-Clause", "Zlib", "0BSD")
# METADATA License: values and classifiers that name one licence.
ALIASES = {
    "mit": "MIT", "mit license": "MIT",
    "apache 2.0": "Apache-2.0", "apache-2.0": "Apache-2.0", "apache license 2.0": "Apache-2.0",
    "apache software license": "Apache-2.0",
    "bsd-3-clause": "BSD-3-Clause", "bsd-2-clause": "BSD-2-Clause",
    "mpl-2.0": "MPL-2.0", "mozilla public license 2.0 (mpl 2.0)": "MPL-2.0",
}
CLASSIFIERS = {
    "License :: OSI Approved :: MIT License": "MIT",
    "License :: OSI Approved :: Apache Software License": "Apache-2.0",
    "License :: OSI Approved :: Mozilla Public License 2.0 (MPL 2.0)": "MPL-2.0",
}
LICENCE_PREFIXES = ("license", "licence", "copying", "notice", "authors", "copyright")

# C libraries built into python-build-standalone's runtime. Its install_only
# archive carries no per-component licence files, so the notices come from the
# canonical texts and each project's copyright line. A component is listed only
# when the file that holds it is in the runtime (relative to python/).
PYTHON_COMPONENTS = (
    ("OpenSSL", "lib/libpython3.12.dylib", "Apache-2.0", "The OpenSSL Project Authors",
     "TLS and hashing (_ssl, _hashlib), built into libpython."),
    ("libffi", "lib/python3.12/lib-dynload/_ctypes.cpython-312-darwin.so", "MIT",
     "1996-2024 Anthony Green, Red Hat, Inc and others", "Foreign function calls (_ctypes)."),
    ("mpdecimal", "lib/python3.12/lib-dynload/_decimal.cpython-312-darwin.so", "BSD-2-Clause",
     "2008-2024 Stefan Krah. All rights reserved.", "Decimal arithmetic (_decimal)."),
    ("Expat", "lib/python3.12/lib-dynload/pyexpat.cpython-312-darwin.so", "MIT",
     "1998-2000 Thai Open Source Software Center Ltd and Clark Cooper\n"
     "Copyright (c) 2001-2025 Expat maintainers", "XML parsing (pyexpat)."),
    ("bzip2", "lib/python3.12/lib-dynload/_bz2.cpython-312-darwin.so", "bzip2-1.0.6", None,
     "bzip2 compression (_bz2)."),
    ("XZ Utils liblzma", "lib/python3.12/lib-dynload/_lzma.cpython-312-darwin.so", "0BSD",
     "The XZ Utils authors and contributors", "LZMA compression (_lzma)."),
    ("SQLite", "lib/python3.12/lib-dynload/_sqlite3.cpython-312-darwin.so", "blessing", None,
     "SQL database (_sqlite3). Public domain."),
    ("HACL*", "lib/python3.12/lib-dynload/_sha2.cpython-312-darwin.so", "MIT",
     "2016-2022 INRIA, CMU and Microsoft Corporation\n"
     "Copyright (c) 2022-2023 HACL* Contributors", "Hash functions (_md5, _sha1, _sha2, _sha3)."),
)
SYSTEM_LIBRARIES = "Linked from macOS, not shipped: zlib, libedit, ncurses, libSystem and the macOS frameworks."
# The same for the Windows runtime. Most of them are DLLs of their own there.
WINDOWS_PYTHON_COMPONENTS = (
    ("OpenSSL", "DLLs/libcrypto-3-x64.dll", "Apache-2.0", "The OpenSSL Project Authors",
     "TLS and hashing (_ssl, _hashlib)."),
    ("libffi", "DLLs/libffi-8.dll", *PYTHON_COMPONENTS[1][2:]),
    *((name, f"DLLs/{module}.pyd", *PYTHON_COMPONENTS[i][2:]) for i, (name, module) in
      enumerate((("mpdecimal", "_decimal"), ("Expat", "pyexpat"), ("bzip2", "_bz2"),
                 ("XZ Utils liblzma", "_lzma")), start=2)),
    ("SQLite", "DLLs/sqlite3.dll", *PYTHON_COMPONENTS[6][2:]),
    ("zlib", "python312.dll", "Zlib", "1995-2024 Jean-loup Gailly and Mark Adler",
     "Deflate compression (zlib), built into python312.dll."),
    ("HACL*", "python312.dll", *PYTHON_COMPONENTS[7][2:]),
)
WINDOWS_SYSTEM_LIBRARIES = (
    "vcruntime140.dll and vcruntime140_1.dll are Microsoft's Visual C++ runtime, shipped under\n"
    "Microsoft's redistribution terms. Everything else is linked from Windows and not shipped.")

# The same for the Linux runtime.
LINUX_MODULES = "lib/python3.12/lib-dynload/{}.cpython-312-x86_64-linux-gnu.so"
LINUX_PYTHON_COMPONENTS = (
    ("OpenSSL", "bin/python3", "Apache-2.0", "The OpenSSL Project Authors",
     "TLS and hashing (_ssl, _hashlib), built into bin/python3."),
    *((name, LINUX_MODULES.format(module), *PYTHON_COMPONENTS[i][2:]) for i, (name, module) in
      enumerate((("libffi", "_ctypes"), ("mpdecimal", "_decimal"), ("Expat", "pyexpat"),
                 ("bzip2", "_bz2"), ("XZ Utils liblzma", "_lzma"), ("SQLite", "_sqlite3"),
                 ("HACL*", "_sha2")), start=1)),
    ("zlib", LINUX_MODULES.format("zlib"), *WINDOWS_PYTHON_COMPONENTS[7][2:4], "Deflate compression (zlib)."),
    ("libuuid", LINUX_MODULES.format("_uuid"), "BSD-3-Clause", "1996-2008 Theodore Ts'o",
     "Unique identifiers (_uuid)."),
)
LINUX_SYSTEM_LIBRARIES = "Linked from Linux, not shipped: the GNU C library."


def spdx_ids(expression):
    """The licence ids in an SPDX expression (or a legacy "A/B"), in order, once each."""
    words = re.split(r"[\s()/]+", expression or "")
    ids = [w for w in words if w and w not in ("OR", "AND", "WITH")]
    return list(dict.fromkeys(ids))


def text(spdx):
    path = TEXTS / f"{spdx}.txt"
    if not path.is_file():
        raise ValueError(f"No canonical licence text for {spdx} in desktop/licences")
    return path.read_text(encoding="utf-8")


def holders_line(holders):
    return f"Copyright (c) {holders}"


def render(spdx, holders):
    """The licence text with the copyright holders in front when the licence has a line for them."""
    body = text(spdx).rstrip()
    if spdx in TEMPLATED:
        return f"{holders_line(holders)}\n\n{body}\n"
    return body + "\n"


def copy_flat(sources, out):
    """Copy every file in each source folder into out. A name already in out is an error."""
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    for source in sources:
        for path in sorted(Path(source).iterdir()):
            if not path.is_file():
                continue
            target = out / path.name
            if target.exists():
                raise ValueError(f"Two licence files named {path.name} (one from {Path(source).name})")
            shutil.copy2(path, target)


def wheel_spdx(meta):
    expression = meta.get("License-Expression")
    if expression:
        return spdx_ids(expression)
    named = ALIASES.get((meta.get("License") or "").strip().lower())
    if named:
        return [named]
    found = [CLASSIFIERS[c] for c in meta.get_all("Classifier") or [] if c in CLASSIFIERS]
    return list(dict.fromkeys(found))


def wheel_holders(meta, name):
    author = meta.get("Author") or meta.get("Maintainer")
    if not author:
        email = meta.get("Author-email") or meta.get("Maintainer-email") or ""
        author = re.sub(r"\s*<[^>]*>", "", email).strip()
    return author or f"the {name} authors"


def wheel_licences(site, out):
    """Write out/<dist>/ for each dist-info. Returns notes for wheels without a licence file."""
    out = Path(out)
    notes = []
    for info in sorted(Path(site).glob("*.dist-info")):
        name = info.name[: -len(".dist-info")]
        dest = out / name
        dest.mkdir(parents=True)
        if (info / "licenses").is_dir():
            shutil.copytree(info / "licenses", dest, dirs_exist_ok=True)
        for path in sorted(info.iterdir()):
            if path.is_file() and path.name.lower().startswith(LICENCE_PREFIXES):
                if (dest / path.name).exists():
                    raise ValueError(f"{name}: two licence files named {path.name}")
                shutil.copy2(path, dest / path.name)
        if any(dest.iterdir()):
            continue
        meta = HeaderParser().parsestr((info / "METADATA").read_text(encoding="utf-8", errors="replace"))
        ids = wheel_spdx(meta)
        if not ids:
            raise ValueError(f"{name}: no licence file and no known licence in METADATA")
        holders = wheel_holders(meta, meta.get("Name") or name)
        parts = [f"{name}: no licence file in the wheel. METADATA names {' OR '.join(ids)}.", ""]
        parts += [render(spdx, holders) for spdx in ids]
        (dest / "LICENSE.txt").write_text("\n".join(parts), encoding="utf-8")
        notes.append(f"{name} has no licence file; wrote the {' OR '.join(ids)} text")
    return notes


def is_windows(python):
    """Is this folder a Windows runtime? Its files are laid out differently."""
    return (Path(python) / "python.exe").is_file()


def is_linux(python):
    return (Path(python) / LINUX_MODULES.format("_ctypes")).is_file()


def python_components(python):
    """Notices for the C libraries built into the runtime that is actually shipped."""
    python = Path(python)
    components, system = PYTHON_COMPONENTS, SYSTEM_LIBRARIES
    if is_windows(python):
        components, system = WINDOWS_PYTHON_COMPONENTS, WINDOWS_SYSTEM_LIBRARIES
    elif is_linux(python):
        components, system = LINUX_PYTHON_COMPONENTS, LINUX_SYSTEM_LIBRARIES
    present = [c for c in components if (python / c[1]).is_file()]
    parts = ["Components built into the Python runtime",
             "",
             "The Python runtime is python-build-standalone. Its interpreter and",
             "extension modules include these libraries. Python itself is under",
             "python-LICENSE.txt.",
             system,
             ""]
    for name, _, spdx, holders, use in present:
        parts += ["=" * 72, f"{name} ({spdx})", use, ""]
        parts.append(render(spdx, holders) if holders else text(spdx).rstrip() + "\n")
    return "\n".join(parts) + "\n"


def assemble(out, python, sources):
    out = Path(out)
    copy_flat(sources, out)
    python = Path(python)
    if is_windows(python):
        licence, site = python / "LICENSE.txt", python / "Lib/site-packages"
    else:
        licence, site = python / "lib/python3.12/LICENSE.txt", python / "lib/python3.12/site-packages"
    for name, content in (("python-LICENSE.txt", licence.read_bytes()),
                          ("python-components.txt", python_components(python).encode())):
        if (out / name).exists():
            raise ValueError(f"Two licence files named {name}")
        (out / name).write_bytes(content)
    return wheel_licences(site, out / "wheels")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("assemble")
    run.add_argument("out", type=Path)
    run.add_argument("--python", type=Path, required=True)
    run.add_argument("--from", dest="sources", type=Path, action="append", default=[])
    args = parser.parse_args(argv)
    try:
        notes = assemble(args.out, args.python, args.sources)
    except (ValueError, OSError) as error:
        sys.exit(f"Cannot assemble the licences: {error}")
    for note in notes:
        print(f"note: {note}")


if __name__ == "__main__":
    main()
