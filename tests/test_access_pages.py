"""The dashboard and setup pages send a signed-out user to the sign-in page."""
from pathlib import Path
import unittest

ROOT = Path(__file__).resolve().parents[1]


class AccessPageTests(unittest.TestCase):
    def test_pages_send_401_to_signin(self):
        for name in ("Liberator.html", "docker/setup.html"):
            text = (ROOT / name).read_text(encoding="utf-8")
            self.assertEqual(text.count("=== 401"), 1, name)
            self.assertEqual(text.count('location.href = "/signin"'), 1, name)
            self.assertEqual(text.count("window.fetch = "), 1, name)


if __name__ == "__main__":
    unittest.main()
