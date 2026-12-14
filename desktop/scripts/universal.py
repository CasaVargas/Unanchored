"""Join an arm64 tree and an x86_64 tree into one universal tree.

Mach-O files are joined with lipo. Every other file must be byte-identical.
Reads and writes local files only. Never contacts a printer or the network.
"""
from fnmatch import fnmatch
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile

# Mach-O magics as read big-endian from the first four bytes. Thin files are
# little-endian on both arm64 and x86_64, so their magic reads byte-swapped
# (0xcffaedfe); both orders are listed. Fat headers are always big-endian:
# FAT_MAGIC 0xcafebabe and FAT_MAGIC_64 0xcafebabf. 0xcafebabe is also a Java
# class file; is_macho tells them apart.
THIN = {0xfeedface, 0xfeedfacf, 0xcefaedfe, 0xcffaedfe}
FAT = {0xcafebabe, 0xcafebabf}
BOTH = {"arm64", "x86_64"}

# fnmatch patterns of files allowed to differ; the arm64 copy is kept.
# Meant only for *.py files under site-packages/*/_build_info*. None so far.
ALLOWED_DIFFERENCES = ()


def is_macho(path):
    with open(path, "rb") as stream:
        head = stream.read(8)
    if len(head) < 8:
        return False
    magic, count = struct.unpack(">II", head)
    if magic in THIN:
        return True
    # A fat header lists a few architectures; a Java class has its version here (45 or more).
    return magic in FAT and count < 45


def archs(path):
    result = subprocess.run(["lipo", "-archs", str(path)], capture_output=True, text=True)
    return set(result.stdout.split()) if result.returncode == 0 else set()


def entries(root):
    """Relative POSIX path -> 'dir', 'file' or 'link', without following links."""
    found = {}
    for top, dirs, files in os.walk(root):
        for name in dirs + files:
            path = Path(top, name)
            rel = path.relative_to(root).as_posix()
            found[rel] = "link" if path.is_symlink() else "dir" if path.is_dir() else "file"
    return found


def check_link(root, rel):
    target = os.readlink(root / rel)
    resolved = os.path.normpath(os.path.join(os.path.dirname(rel), target))
    if os.path.isabs(target) or resolved == ".." or resolved.startswith("../"):
        raise ValueError(f"Symlink leaves the tree: {rel}")
    return target


def allowed(rel):
    return any(fnmatch(rel, pattern) for pattern in ALLOWED_DIFFERENCES)


def join(arm, intel, out, rel):
    a, b, dst = arm / rel, intel / rel, out / rel
    if a.read_bytes() == b.read_bytes():
        if is_macho(a) and not BOTH <= archs(a):
            raise ValueError(f"Not universal: {rel}")
        shutil.copy2(a, dst)
    elif is_macho(a) and is_macho(b):
        result = subprocess.run(["lipo", "-create", str(a), str(b), "-output", str(dst)],
                                capture_output=True, text=True)
        if result.returncode:
            raise ValueError(f"Cannot join {rel}: {result.stderr.strip()}")
        shutil.copystat(a, dst)
    elif allowed(rel):
        shutil.copy2(a, dst)
    else:
        raise ValueError(f"Differs between architectures: {rel}")


def merge(arm, intel, out):
    """Write out as the universal union of arm and intel. Refuses an existing out."""
    arm, intel, out = Path(arm), Path(intel), Path(out)
    if out.exists() or out.is_symlink():
        raise ValueError(f"Output already exists: {out}")
    left, right = entries(arm), entries(intel)
    one_sided = sorted(set(left) ^ set(right))
    if one_sided:
        raise ValueError(f"Only in one architecture: {one_sided[0]}")
    for rel in sorted(left):
        if left[rel] != right[rel]:
            raise ValueError(f"Differs between architectures: {rel}")
        if left[rel] == "link" and check_link(arm, rel) != check_link(intel, rel):
            raise ValueError(f"Differs between architectures: {rel}")
    out.parent.mkdir(parents=True, exist_ok=True)
    staging = Path(tempfile.mkdtemp(dir=out.parent, prefix=".merge-"))
    try:
        for rel in sorted(left):        # parents sort before their children
            kind = left[rel]
            if kind == "dir":
                (staging / rel).mkdir()
            elif kind == "link":
                os.symlink(os.readlink(arm / rel), staging / rel)
            else:
                join(arm, intel, staging, rel)
        for rel in sorted(left, reverse=True):
            if left[rel] == "dir":
                shutil.copystat(arm / rel, staging / rel)
        shutil.copystat(arm, staging)
        staging.rename(out)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
