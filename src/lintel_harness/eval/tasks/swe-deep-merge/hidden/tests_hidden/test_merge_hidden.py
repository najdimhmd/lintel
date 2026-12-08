import copy
import unittest

from cfg import loader
from cfg.merge import deep_merge


class TestMerge(unittest.TestCase):
    def test_no_mutation(self):
        base = {"a": {"x": 1, "y": 2}, "b": 1}
        over = {"a": {"y": 3}, "c": 4}
        b0, o0 = copy.deepcopy(base), copy.deepcopy(over)
        self.assertEqual(deep_merge(base, over), {"a": {"x": 1, "y": 3}, "b": 1, "c": 4})
        self.assertEqual(base, b0)
        self.assertEqual(over, o0)

    def test_result_independent(self):
        base = {"a": {"x": 1}}
        over = {"b": {"z": [1]}}
        r = deep_merge(base, over)
        r["a"]["x"] = 9
        r["b"]["z"].append(2)
        self.assertEqual(base, {"a": {"x": 1}})
        self.assertEqual(over, {"b": {"z": [1]}})

    def test_loader_repeatable(self):
        first = loader.load({"server": {"port": 9000}})
        second = loader.load()
        self.assertEqual(first["server"]["port"], 9000)
        self.assertEqual(second["server"]["port"], 8000)
        self.assertEqual(loader.DEFAULTS["server"]["port"], 8000)

    def test_non_dict_replaces(self):
        self.assertEqual(deep_merge({"a": {"x": 1}}, {"a": 5}), {"a": 5})
