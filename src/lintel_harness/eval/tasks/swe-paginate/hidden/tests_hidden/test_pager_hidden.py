import unittest

from pager import paginate


class TestPaginate(unittest.TestCase):
    def test_first(self):
        self.assertEqual(paginate(list(range(25)), 1, 10), (list(range(10)), 3))

    def test_last(self):
        self.assertEqual(paginate(list(range(25)), 3, 10), ([20, 21, 22, 23, 24], 3))

    def test_exact(self):
        self.assertEqual(paginate(list(range(20)), 2, 10)[1], 2)

    def test_empty(self):
        self.assertEqual(paginate([], 1, 10), ([], 0))

    def test_beyond(self):
        self.assertEqual(paginate([1, 2, 3], 5, 2), ([], 2))

    def test_invalid(self):
        with self.assertRaises(ValueError):
            paginate([1], 0)
        with self.assertRaises(ValueError):
            paginate([1], 1, 0)
