import unittest

from cachelib import LRUCache


class TestLRU(unittest.TestCase):
    def test_get_refreshes(self):
        c = LRUCache(2)
        c.put("a", 1)
        c.put("b", 2)
        c.get("a")
        c.put("c", 3)
        self.assertIn("a", c)
        self.assertNotIn("b", c)

    def test_put_existing_refreshes(self):
        c = LRUCache(2)
        c.put("a", 1)
        c.put("b", 2)
        c.put("a", 10)
        c.put("c", 3)
        self.assertEqual(c.get("a"), 10)
        self.assertNotIn("b", c)

    def test_stats(self):
        c = LRUCache(1)
        c.get("x")
        c.put("x", 1)
        c.get("x")
        self.assertEqual((c.hits, c.misses), (1, 1))

    def test_capacity(self):
        with self.assertRaises(ValueError):
            LRUCache(0)
        c = LRUCache(3)
        for i in range(10):
            c.put(i, i)
        self.assertEqual(len(c), 3)
        self.assertEqual([k for k in range(10) if k in c], [7, 8, 9])
