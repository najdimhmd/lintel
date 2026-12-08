import unittest

from timeutil import format_duration, parse_duration


class TestDuration(unittest.TestCase):
    def test_values(self):
        cases = [("1h30m", 5400), ("45s", 45), ("2h", 7200), ("1h5m10s", 3910),
                 ("90m", 5400), ("0s", 0)]
        for text, want in cases:
            self.assertEqual(parse_duration(text), want, text)

    def test_invalid(self):
        for text in ["", "abc", "10x", "5m1h", "h"]:
            with self.assertRaises(ValueError, msg=text):
                parse_duration(text)

    def test_roundtrip(self):
        self.assertEqual(parse_duration(format_duration(3910)), 3910)
