from pathlib import Path
import os
import stat
import tempfile
import unittest

from tools import access


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class AccessTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)

    def test_generates_and_reuses(self):
        token, where = access.load_token(self.tmp, None)
        path = self.tmp / "access-token"
        self.assertEqual(where, str(path))
        self.assertGreaterEqual(len(token), 32)
        if os.name != "nt":          # Windows has no POSIX modes
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        self.assertEqual(access.load_token(self.tmp, None)[0], token)

    def test_token_file_trailing_newline(self):
        (self.tmp / "access-token").write_text("x" * 40 + "\n", encoding="utf-8")
        self.assertEqual(access.load_token(self.tmp, None)[0], "x" * 40)

    def test_token_file_too_short(self):
        path = self.tmp / "access-token"
        path.write_text("short\n", encoding="utf-8")
        with self.assertRaises(ValueError) as ctx:
            access.load_token(self.tmp, None)
        self.assertIn("32 characters", str(ctx.exception))
        path.write_text("", encoding="utf-8")
        with self.assertRaises(ValueError):
            access.load_token(self.tmp, None)

    def test_token_file_not_text(self):
        path = self.tmp / "access-token"
        path.write_bytes(b"\xff\xfe" + b"a" * 40)
        with self.assertRaises(ValueError) as ctx:
            access.load_token(self.tmp, None)
        self.assertEqual(str(ctx.exception), access.NOT_TEXT)
        self.assertNotIsInstance(ctx.exception, UnicodeDecodeError)
        self.assertEqual(path.read_bytes(), b"\xff\xfe" + b"a" * 40)     # left alone

    def test_given_token_wins(self):
        self.assertEqual(access.load_token(self.tmp, "y" * 32), ("y" * 32, "the template"))
        self.assertFalse((self.tmp / "access-token").exists())
        with self.assertRaises(ValueError):
            access.load_token(self.tmp, "short")

    def test_check_constant_time_types(self):
        t = "t" * 40
        for bad in (None, 5, ""):
            self.assertFalse(access.check(bad, t))
        self.assertFalse(access.check("é", t))
        self.assertTrue(access.check(t, t))

    def test_check_lone_surrogate(self):
        import json
        self.assertFalse(access.check(json.loads('"\\ud800"'), "t" * 40))

    def test_session_from_hostile_neighbours(self):
        for junk in ('x={"a":1}', "x=a b", 'x="unterminated', "x=a\\b"):
            self.assertEqual(access.session_from(junk + "; unanchored_session=abc"), "abc", junk)
            self.assertEqual(access.session_from("unanchored_session=abc; " + junk), "abc", junk)
        self.assertIsNone(access.session_from("x=unanchored_session; y=1"))
        self.assertEqual(access.session_from("unanchored_session=a; unanchored_session=b"), "a")
        self.assertEqual(access.session_from('unanchored_session="abc"'), "abc")
        self.assertIsNone(access.session_from("unanchored_session="))
        self.assertIsNone(access.session_from("unanchored_session"))

    def test_sessions_from_every_value(self):
        both = "unanchored_session=neighbour; x=1; unanchored_session=\"ours\""
        self.assertEqual(access.sessions_from(both), ["neighbour", "ours"])
        self.assertEqual(access.session_from(both), "neighbour")
        for junk in ('x={"a":1}', "x=a b", 'x="unterminated', "x=a\\b", "garbage;;=", "unanchored_session="):
            self.assertEqual(access.sessions_from(junk + "; unanchored_session=abc"), ["abc"], junk)
        self.assertEqual(access.sessions_from("unanchored_session=; unanchored_session"), [])
        self.assertEqual(access.sessions_from("x=unanchored_session"), [])
        self.assertEqual(access.sessions_from(None), [])
        self.assertEqual(access.sessions_from(b"unanchored_session=a"), [])

    def test_sessions_expire_and_cap(self):
        clock = Clock()
        s = access.Sessions(lifetime=100, limit=2, clock=clock)
        a = s.create()
        self.assertTrue(s.valid(a))
        self.assertFalse(s.valid(None))
        self.assertFalse(s.valid("nope"))
        clock.t += 101
        self.assertFalse(s.valid(a))
        a, b, c = s.create(), s.create(), s.create()
        self.assertFalse(s.valid(a))
        self.assertTrue(s.valid(b) and s.valid(c))
        s.drop(b)
        self.assertFalse(s.valid(b))
        s.drop("missing")

    def test_limiter_blocks_then_recovers(self):
        clock = Clock()
        lim = access.Limiter(attempts=5, window=60, clock=clock)
        for _ in range(4):
            lim.failed("1.1.1.1")
        self.assertFalse(lim.blocked("1.1.1.1"))
        lim.failed("1.1.1.1")
        self.assertTrue(lim.blocked("1.1.1.1"))
        self.assertFalse(lim.blocked("2.2.2.2"))
        clock.t += 61
        self.assertFalse(lim.blocked("1.1.1.1"))
        for _ in range(5):
            lim.failed("1.1.1.1")
        lim.succeeded("1.1.1.1")
        self.assertFalse(lim.blocked("1.1.1.1"))

    def test_limiter_caps_addresses(self):
        lim = access.Limiter()
        for n in range(1100):
            lim.failed(f"10.0.{n // 250}.{n % 250}")
        self.assertLessEqual(len(lim._failures), 1024)

    def test_cookie_flags(self):
        c = access.cookie("abc")
        for part in ("unanchored_session=abc", "HttpOnly", "SameSite=Strict", "Path=/",
                     f"Max-Age={access.LIFETIME}"):
            self.assertIn(part, c)
        self.assertIn("Max-Age=0", access.cookie(""))
        self.assertEqual(access.session_from("a=b; unanchored_session=abc"), "abc")
        self.assertIsNone(access.session_from("garbage;;="))
        self.assertIsNone(access.session_from(None))
        self.assertIsNone(access.session_from("a=b"))


if __name__ == "__main__":
    unittest.main()
