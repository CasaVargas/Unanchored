"""Access token, sessions and the sign-in limiter for LAN mode.

Keeps everything in memory except the token file. The token is a secret:
it is never logged and never returned. Sessions are random values held only
in this process, so a restart signs everyone out.

Nothing here contacts a printer or the network. It decides who may open
the dashboard. It never starts, pauses or stops a print.
"""
from collections import OrderedDict
from pathlib import Path
import hmac
import os
import secrets
import tempfile
import threading
import time

MIN_LENGTH = 32
COOKIE = "unanchored_session"
LIFETIME = 30 * 86400
TOO_SHORT = "The access token must be at least 32 characters."
NOT_TEXT = "The access-token file is not text. Delete it to make a new one, or set UNANCHORED_TOKEN."
MAX_ADDRESSES = 1024


def load_token(data, given):
    """Return (token, where). Use the given token, the saved file, or make one."""
    if given and given.strip():
        token, where = given.strip(), "the template"
    else:
        path = Path(data) / "access-token"
        where = str(path)
        try:
            token = path.read_text(encoding="utf-8").strip()
        except FileNotFoundError:
            token = secrets.token_urlsafe(32)
            _write_private(path, token + "\n")
        except UnicodeDecodeError:
            raise ValueError(NOT_TEXT) from None
    if len(token) < MIN_LENGTH:
        raise ValueError(TOO_SHORT)
    return token, where


def _write_private(path, text):
    """Write atomically at mode 0600. Raises OSError on failure."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".access-token.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            out.write(text)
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


def check(given, token):
    """True when given is the token. Compares bytes in constant time."""
    if not isinstance(given, str):
        return False
    try:
        return hmac.compare_digest(given.encode("utf-8"), token.encode("utf-8"))
    except UnicodeEncodeError:      # a lone surrogate from JSON is simply wrong
        return False


class Sessions:
    """Random session values with a lifetime and a cap."""

    def __init__(self, lifetime=LIFETIME, limit=64, clock=time.monotonic):
        self._lifetime = lifetime
        self._limit = limit
        self._clock = clock
        self._lock = threading.Lock()
        self._items = OrderedDict()

    def create(self):
        value = secrets.token_urlsafe(32)
        with self._lock:
            self._items[value] = self._clock() + self._lifetime
            while len(self._items) > self._limit:
                self._items.popitem(last=False)
        return value

    def valid(self, value):
        if not isinstance(value, str):
            return False
        with self._lock:
            expires = self._items.get(value)
            if expires is None:
                return False
            if self._clock() > expires:
                del self._items[value]
                return False
            return True

    def drop(self, value):
        with self._lock:
            self._items.pop(value, None)


class Limiter:
    """Counts failed sign-ins per address inside a window. No permanent lock."""

    def __init__(self, attempts=5, window=60, clock=time.monotonic):
        self._attempts = attempts
        self._window = window
        self._clock = clock
        self._lock = threading.Lock()
        self._failures = OrderedDict()

    def _recent(self, address):
        cutoff = self._clock() - self._window
        return [t for t in self._failures.get(address, []) if t > cutoff]

    def blocked(self, address):
        with self._lock:
            return len(self._recent(address)) >= self._attempts

    def failed(self, address):
        with self._lock:
            times = self._recent(address)
            times.append(self._clock())
            self._failures[address] = times
            self._failures.move_to_end(address)
            while len(self._failures) > MAX_ADDRESSES:
                self._failures.popitem(last=False)

    def succeeded(self, address):
        with self._lock:
            self._failures.pop(address, None)


def cookie(value):
    """Set-Cookie value for a session. An empty value clears it."""
    age = LIFETIME if value else 0
    return f"{COOKIE}={value}; HttpOnly; SameSite=Strict; Path=/; Max-Age={age}"


def session_from(header):
    """The first session value in a Cookie header, or None. Never raises."""
    values = sessions_from(header)
    return values[0] if values else None


def sessions_from(header):
    """Every session value in a Cookie header, in order. Never raises.

    Other apps on the same host set cookies this server also receives, so
    each piece is read alone. One odd neighbour cannot hide ours. Cookies
    are not port-scoped, so a neighbour can even use our cookie name: the
    caller accepts the request if any of these values is a valid session.
    """
    if not isinstance(header, str):
        return []
    values = []
    for piece in header.split(";"):
        name, sep, value = piece.partition("=")
        if sep and name.strip() == COOKIE:
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] == '"':
                value = value[1:-1]
            if value:
                values.append(value)
    return values
