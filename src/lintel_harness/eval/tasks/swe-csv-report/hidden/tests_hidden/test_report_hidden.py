import os
import tempfile
import unittest

from salesreport.reader import read_rows
from salesreport.report import totals_by_region


class TestReport(unittest.TestCase):
    def test_sample(self):
        t = totals_by_region("data/sales.csv")
        self.assertEqual({k: round(v, 2) for k, v in t.items()},
                         {"north": 150.75, "south": 325.75, "east": 75.0})

    def test_quotes(self):
        self.assertEqual(read_rows("data/sales.csv")[2]["customer"], 'Initech "Labs"')

    def test_multiline_and_column_order(self):
        p = os.path.join(tempfile.mkdtemp(), "x.csv")
        with open(p, "w", encoding="utf-8", newline="") as f:
            f.write('amount,region,customer,id\r\n10,west,"Line\nBreak",1\r\n'
                    '5,west,Plain,2\r\n')
        self.assertEqual(totals_by_region(p), {"west": 15.0})
        self.assertEqual(read_rows(p)[0]["customer"], "Line\nBreak")
