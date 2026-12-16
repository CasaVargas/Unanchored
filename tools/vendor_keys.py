"""The printer's camera and MQTT keys: an ankerctl default.json profile.

Two ways to get it: a one-time vendor sign-in through the pinned ankerctl
code, or importing a file you already have. A profile that is replaced is
kept as a backup next to it. The password, auth token and keys are never
logged, printed or returned. Only the profile file holds them.
No printer contact.
"""
from contextlib import contextmanager
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import shutil
import tempfile
import threading
import types

NOT_PROFILE = "This is not an ankerctl profile."
EXISTS = "A profile already exists. Replace it?"
FAILED = "Sign-in failed. Check your email, password and region."
NO_KEYS = "Signed in, but the vendor sent no usable printer keys. Your saved keys were not changed."
REGIONS = ("us", "eu")
LOCK = threading.Lock()


class Exists(ValueError):
    """A profile is already saved and the caller did not ask to replace it."""


def _text(value):
    return isinstance(value, str) and value != ""


def validate(data):
    """The number of printers in an ankerctl profile, or ValueError.

    The camera key (p2p_key) may be missing or empty: a profile made from the
    printer's own file may not have one. The camera then refuses on its own.
    """
    try:
        account, printers = data["account"], data["printers"]
        ok = (isinstance(account, dict) and _text(account.get("user_id"))
              and account.get("region") in REGIONS
              and isinstance(printers, list) and printers
              and all(isinstance(p, dict)
                      and all(_text(p.get(key)) for key in ("sn", "model", "mqtt_key"))
                      and (p.get("p2p_key") in (None, "") or _text(p.get("p2p_key")))
                      and (_text(p.get("p2p_duid")) or _text(p.get("p2p_did")))
                      for p in printers))
    except (KeyError, TypeError):
        ok = False
    if not ok:
        raise ValueError(NOT_PROFILE)
    return len(printers)


def _refuse_existing(path, replace):
    if path.exists() and not replace:
        raise Exists(EXISTS)


def _private_folder(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)


def _backup(path):
    """Copy an existing profile to default.<UTC time>.bak at 0600. None if there is none."""
    if not path.exists():
        return None
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    for n in range(100):
        target = path.with_name(f"default.{stamp}.bak" if n == 0 else f"default.{stamp}-{n}.bak")
        try:
            fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            continue
        with os.fdopen(fd, "wb") as out, path.open("rb") as source:
            shutil.copyfileobj(source, out)
        os.chmod(target, 0o600)
        return target
    raise OSError("Too many backups in one second.")


def save(data, path, replace):
    """Write a checked profile atomically at 0600. Returns the backup path or None."""
    validate(data)
    path = Path(path)
    _refuse_existing(path, replace)
    _private_folder(path)
    backup = _backup(path)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".default.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            json.dump(data, out, indent=2)
            out.write("\n")
            out.flush()
            os.fsync(out.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return backup


def _ankerctl_format(path):
    """True if the saved profile was written by ankerctl itself. Upstream cannot merge a plain one."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False
    return isinstance(data, dict) and "__type__" in data


@contextmanager
def _quiet():
    """The vendor code logs freely. Drop every log record while it runs."""
    previous = logging.root.manager.disable
    logging.disable(logging.CRITICAL)
    try:
        yield
    finally:
        logging.disable(previous)


def login(email, password, region, captcha_id="", captcha_answer="", path=None, replace=False):
    """One vendor sign-in that saves the profile. Returns a captcha to solve, or the saved count.

    The vendor code writes into a private scratch folder next to the profile. Only a
    profile that passes validate() replaces the saved one, through save().

    Needs the pinned ankerctl folder on sys.path (slicer.run's protocol context).
    """
    if path is None:
        from tools import paths
        path = paths.ankerctl_profile()
    path = Path(path)
    if region not in REGIONS:
        raise ValueError(FAILED)
    with LOCK:
        _refuse_existing(path, replace)
        import cli.config                       # ImportError: the workflow dependencies are missing
        from libflagship.httpapi import APIError
        try:
            with _quiet():
                session = cli.config.fetch_config_by_login(
                    email, password, region, False, captcha_id or None, captcha_answer or None)
        except APIError as err:
            data = err.json.get("data") if isinstance(err.json, dict) else None
            if isinstance(data, dict) and data.get("captcha_id"):
                return {"captcha": {"id": str(data["captcha_id"]), "image": str(data.get("item", ""))}}
            raise ValueError(FAILED) from None
        except Exception:
            raise ValueError(FAILED) from None
        _private_folder(path)
        scratch = Path(tempfile.mkdtemp(dir=path.parent, prefix=".signin."))   # 0700; OSError reaches the caller
        try:
            if _ankerctl_format(path):           # upstream keeps printer IPs and preferences from it
                shutil.copyfile(path, scratch / "default.json")
                os.chmod(scratch / "default.json", 0o600)
            try:
                manager = cli.config.AnkerConfigManager(
                    types.SimpleNamespace(user_config_path=scratch),
                    classes=(cli.config.Config, cli.config.Account, cli.config.Printer))
                with _quiet():
                    cli.config.import_config_from_server(manager, session, False)
            except Exception:
                raise ValueError(FAILED) from None
            finally:
                session = None
            try:
                data = json.loads((scratch / "default.json").read_text(encoding="utf-8"))
                count = validate(data)
            except (OSError, ValueError):
                raise ValueError(NO_KEYS) from None
            backup = save(data, path, replace)
        finally:
            shutil.rmtree(scratch, ignore_errors=True)
        return {"saved": True, "printers": count, "backup": backup.name if backup else None}
