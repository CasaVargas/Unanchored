"""Sign Windows files with Azure Artifact Signing, through Microsoft's SignTool.

    sign_windows.py FILE...

Settings come only from the environment. Nothing secret is stored here.
    AZURE_TENANT_ID, AZURE_CLIENT_ID, AZURE_CLIENT_SECRET
                                 an app registration allowed to sign. Microsoft's
                                 signing library reads these itself.
    AZURE_SIGNING_ENDPOINT       the signing account's address
    AZURE_SIGNING_ACCOUNT        the signing account's name
    AZURE_SIGNING_PROFILE        the certificate profile's name

SignTool comes from the Windows SDK. The signing library is downloaded from
nuget.org once, into desktop/build, and used only if its checksum is the one
pinned here. Files that already carry a valid signature are left alone. Contacts
nuget.org, the signing account and its time server. Never contacts a printer.
"""
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parents[2]
CLIENT = "microsoft.artifactsigning.client"
CLIENT_VERSION = "1.0.151"
CLIENT_SHA256 = "35375a4bc4e1102da729fc3d8d9925f774c3baae6b8b7ff6398d948ca9ab0d8a"
CLIENT_URL = (f"https://api.nuget.org/v3-flatcontainer/{CLIENT}/{CLIENT_VERSION}/"
              f"{CLIENT}.{CLIENT_VERSION}.nupkg")
TIMESTAMP = "http://timestamp.acs.microsoft.com"
SETTINGS = {"Endpoint": "AZURE_SIGNING_ENDPOINT", "CodeSigningAccountName": "AZURE_SIGNING_ACCOUNT",
            "CertificateProfileName": "AZURE_SIGNING_PROFILE"}
LOGIN = ("AZURE_TENANT_ID", "AZURE_CLIENT_ID", "AZURE_CLIENT_SECRET")
NAMES = (*LOGIN, *SETTINGS.values())


def missing(env=None):
    """The names of the settings that are not there."""
    env = os.environ if env is None else env
    return [name for name in NAMES if not env.get(name)]


def signtool():
    """The newest 64-bit SignTool in the Windows SDK, else the one on the PATH."""
    kits = Path(os.environ.get("ProgramFiles(x86)") or "C:/Program Files (x86)") / "Windows Kits/10/bin"
    found = [p for p in kits.glob("10.*/x64/signtool.exe") if p.is_file()]
    if found:
        return str(max(found, key=lambda p: [int(n) for n in re.findall(r"\d+", p.parts[-3])]))
    tool = shutil.which("signtool")
    if not tool:
        raise ValueError("SignTool not found. Install the Windows SDK.")
    return tool


def library(folder=None):
    """Microsoft's signing library for SignTool, downloaded once and checked."""
    folder = Path(folder or ROOT / "desktop/build/signing") / CLIENT_VERSION
    dll = folder / "bin/x64/Azure.CodeSigning.Dlib.dll"
    if dll.is_file():
        return dll
    with urllib.request.urlopen(CLIENT_URL, timeout=120) as response:
        data = response.read()
    if hashlib.sha256(data).hexdigest() != CLIENT_SHA256:
        raise ValueError(f"Unexpected bytes for {CLIENT} {CLIENT_VERSION}")
    folder.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder.parent) as tmp:
        with zipfile.ZipFile(io.BytesIO(data)) as package:
            package.extractall(tmp, [n for n in package.namelist() if n.startswith("bin/x64/")])
        shutil.copytree(tmp, folder, dirs_exist_ok=True)
    return dll


def signed(tool, path):
    """Does the file already carry a valid signature?"""
    return subprocess.run([tool, "verify", "/pa", "/q", str(path)], capture_output=True).returncode == 0


def sign(paths):
    absent = missing()
    if absent:
        raise ValueError("Signing needs " + ", ".join(absent))
    tool = signtool()
    todo = [str(p) for p in paths if not signed(tool, p)]
    if not todo:
        return
    with tempfile.TemporaryDirectory() as tmp:
        settings = Path(tmp) / "metadata.json"
        settings.write_text(json.dumps({key: os.environ[name] for key, name in SETTINGS.items()}),
                            encoding="utf-8")
        command = [tool, "sign", "/fd", "SHA256", "/tr", TIMESTAMP, "/td", "SHA256",
                   "/d", "Unanchored", "/dlib", str(library()), "/dmdf", str(settings)]
        for start in range(0, len(todo), 50):       # Windows limits the length of a command line
            subprocess.run([*command, *todo[start:start + 50]], check=True)
    # /tw: a signature without a timestamp ends with its certificate, after a few days.
    for path in todo:
        subprocess.run([tool, "verify", "/pa", "/tw", "/q", path], check=True)


def main(argv):
    if len(argv) < 2:
        print("usage: sign_windows.py FILE...", file=sys.stderr)
        return 2
    try:
        sign(argv[1:])
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        sys.exit(f"Cannot sign: {error}")
    print(f"Signed {len(argv) - 1} file(s)")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
