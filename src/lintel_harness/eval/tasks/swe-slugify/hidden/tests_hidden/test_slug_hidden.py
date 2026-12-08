import unittest

from textkit import slugify


class TestSlugHidden(unittest.TestCase):
    def test_accents(self):
        self.assertEqual(slugify("Crème Brûlée  Recipe!"), "creme-brulee-recipe")

    def test_collapse(self):
        self.assertEqual(slugify("a -- b"), "a-b")

    def test_custom_sep(self):
        self.assertEqual(slugify("Ünïcode Text", sep="_"), "unicode_text")

    def test_edges(self):
        self.assertEqual(slugify("  --Hello--  "), "hello")
        self.assertEqual(slugify(""), "")

    def test_digits(self):
        self.assertEqual(slugify("Top 10 Tips"), "top-10-tips")
