"""Every file location Unanchored uses. No network, no printer."""

import os
from pathlib import Path
import re
import shutil
import sys

ROOT = Path(__file__).resolve().parents[1]
CURA_DEFAULT = Path("/Applications/UltiMaker Cura.app/Contents/Resources")
CURA_ENGINE = "CuraEngine.exe" if sys.platform == "win32" else "CuraEngine"
CURA_DEFINITION = "share/cura/resources/definitions/ankermake_m5.def.json"


def _platformdirs():
    try:
        import platformdirs
    except ImportError:
        return None
    return platformdirs


def data_dir():
    """UNANCHORED_DATA if set (made absolute), else ROOT/data. Read on every call."""
    value = os.environ.get("UNANCHORED_DATA")
    return Path(value).absolute() if value else ROOT / "data"


def bundled():
    return os.environ.get("UNANCHORED_BUNDLED") == "1"


def ankerctl_profile():
    if os.environ.get("UNANCHORED_DATA"):
        return data_dir() / "ankerctl/default.json"
    if sys.platform != "darwin":
        dirs = _platformdirs()
        if dirs:
            return dirs.PlatformDirs("ankerctl").user_config_path / "default.json"
    return Path.home() / "Library/Application Support/ankerctl/default.json"


def broker_home():
    if os.environ.get("UNANCHORED_DATA"):
        return data_dir() / "mqtt"
    dirs = _platformdirs()
    if sys.platform == "darwin" or not dirs:
        return Path.home() / "Library/Application Support/Liberator/mqtt"
    return dirs.PlatformDirs("Liberator").user_data_path / "mqtt"


def tool(name):
    """A bundled tool from UNANCHORED_BIN first, then the PATH. None if neither has it."""
    folder = os.environ.get("UNANCHORED_BIN")
    if folder:
        candidate = Path(folder) / (name + ".exe" if sys.platform == "win32" else name)
        if candidate.is_file():
            return candidate
    found = shutil.which(name)
    return Path(found) if found else None


def cura():
    """The Cura resources folder, only if it holds CuraEngine and the M5 definition."""
    folders = [Path(os.environ.get("UNANCHORED_CURA") or CURA_DEFAULT)]
    if sys.platform == "win32" and not os.environ.get("UNANCHORED_CURA"):
        # One folder per version, such as "UltiMaker Cura 5.11.0". Newest first.
        programs = Path(os.environ.get("ProgramFiles") or "C:/Program Files")
        folders = sorted(programs.glob("UltiMaker Cura*"), reverse=True,
                         key=lambda p: [int(n) for n in re.findall(r"\d+", p.name)])
    for folder in folders:
        if (folder / CURA_ENGINE).is_file() and (folder / CURA_DEFINITION).is_file():
            return folder
    return None
