"""Generates the built-in task suite under src/lintel_harness/eval/tasks (deterministic, seeded)."""

from __future__ import annotations

import hashlib
import json
import random
import re
import shutil
import textwrap
from pathlib import Path

OUT = Path(__file__).resolve().parent.parent / "src" / "lintel" / "eval" / "tasks"
UNITTEST = "python3 -m unittest discover -s tests_hidden -t . -q"


def d(s: str) -> str:
    return textwrap.dedent(s).lstrip("\n")


def check_for(verify: str, hidden: dict[str, str]) -> dict:
    if verify == UNITTEST:
        n = sum(len(re.findall(r"^\s+def test_", src, re.M)) for rel, src in hidden.items()
                if rel.endswith(".py"))
        return {"unittest": "tests_hidden", "tests": n}
    m = re.fullmatch(r"python3 (tests_hidden/\S+\.py)", verify)
    if not m:
        raise ValueError(f"no trusted check for verify command {verify!r}")
    return {"script": m.group(1)}


def write_task(tid: str, kind: str, instruction: str, verify: str, repo: dict[str, str | bytes],
               hidden: dict[str, str], gold: list[str] | None = None, timeout: int = 300) -> None:
    root = OUT / tid
    if root.exists():
        shutil.rmtree(root)
    for base, files in (("repo", repo), ("hidden", hidden)):
        for rel, content in files.items():
            p = root / base / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(content, bytes):
                p.write_bytes(content)
            else:
                p.write_text(content)
    (root / "task.json").write_text(json.dumps({
        "id": tid, "kind": kind, "instruction": d(instruction).strip(), "verify": verify,
        "check": check_for(verify, hidden), "timeout": timeout, "gold_files": gold or []},
        indent=2) + "\n")


def swe_slugify() -> None:
    write_task("swe-slugify", "swe", """
        textkit.slugify mangles accented text and leaves repeated separators.

        `slugify("Crème Brûlée  Recipe!")` returns `"cr-me-br-l-e--recipe"` but should return
        `"creme-brulee-recipe"`. Accented letters must be transliterated to their ASCII base
        letter, and any run of characters that are not ASCII letters or digits must become a
        single separator (default "-", configurable via `sep`), with no leading or trailing
        separator. Fix the library so slugs come out right.
        """, UNITTEST, {
        "README.md": "# textkit\n\nSmall text helpers. Run tests with `python3 -m unittest`.\n",
        "textkit/__init__.py": "from .slug import slugify\n\n__all__ = [\"slugify\"]\n",
        "textkit/slug.py": d('''
            import re


            def slugify(text, sep="-"):
                """Return a lowercase URL slug for text, joining words with sep."""
                text = text.lower()
                text = re.sub(r"[^a-z0-9]", sep, text)
                return text.strip(sep)
            '''),
        "textkit/case.py": d('''
            def title_case(text):
                """Capitalize each whitespace-separated word."""
                return " ".join(w[:1].upper() + w[1:] for w in text.split())
            '''),
        "tests/__init__.py": "",
        "tests/test_slug.py": d('''
            import unittest

            from textkit import slugify


            class TestSlug(unittest.TestCase):
                def test_basic(self):
                    self.assertEqual(slugify("Hello World"), "hello-world")


            if __name__ == "__main__":
                unittest.main()
            '''),
    }, {
        "tests_hidden/__init__.py": "",
        "tests_hidden/test_slug_hidden.py": d('''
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
            '''),
    }, ["textkit/slug.py"])


def swe_paginate() -> None:
    write_task("swe-paginate", "swe", """
        `pager.paginate` skips the first page and miscounts pages.

        `paginate(list(range(25)), 1, 10)` returns items 10..19 and `total_pages == 2`; it should
        return items 0..9 and `total_pages == 3`. Pages are 1-based. Also, `paginate(items, 0)`
        silently returns data although the docstring says page numbers below 1 are invalid.
        Make paginate behave as its docstring describes.
        """, UNITTEST, {
        "pager/__init__.py": "from .core import paginate\n",
        "pager/core.py": d('''
            def paginate(items, page, per_page=10):
                """Return (page_items, total_pages) for a 1-based page number.

                total_pages is ceil(len(items) / per_page), so an empty list has 0 pages.
                Pages past the end return an empty list.
                Raises ValueError if page < 1 or per_page < 1.
                """
                if per_page < 1:
                    raise ValueError("per_page must be >= 1")
                total_pages = len(items) // per_page
                start = page * per_page
                return items[start:start + per_page], total_pages
            '''),
        "pager/render.py": d('''
            from .core import paginate


            def render_page(items, page, per_page=10):
                rows, total = paginate(items, page, per_page)
                body = "\\n".join(str(r) for r in rows)
                return body + "\\n-- page %d of %d --" % (page, total)
            '''),
    }, {
        "tests_hidden/__init__.py": "",
        "tests_hidden/test_pager_hidden.py": d('''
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
            '''),
    }, ["pager/core.py"])


def swe_deep_merge() -> None:
    write_task("swe-deep-merge", "swe", """
        Calling `cfg.load()` with an override permanently changes the defaults.

        After `cfg.load({"server": {"port": 9000}})`, a later plain `cfg.load()` still reports
        port 9000, and `cfg.loader.DEFAULTS` has been modified. `deep_merge` documents that it
        never modifies its inputs. Fix this so config loading is repeatable and merged results
        never share mutable state with the inputs.
        """, UNITTEST, {
        "cfg/__init__.py": "from .loader import load\n",
        "cfg/merge.py": d('''
            def deep_merge(base, override):
                """Recursively merge override into a copy of base and return the result.

                Nested dicts are merged; any other value in override replaces the one in base.
                Neither input is modified.
                """
                result = base
                for key, value in override.items():
                    if key in result and isinstance(result[key], dict) and isinstance(value, dict):
                        result[key] = deep_merge(result[key], value)
                    else:
                        result[key] = value
                return result
            '''),
        "cfg/loader.py": d('''
            from .merge import deep_merge

            DEFAULTS = {
                "server": {"host": "127.0.0.1", "port": 8000},
                "features": {"beta": False},
                "tags": ["base"],
            }


            def load(*layers):
                """Merge config layers over DEFAULTS; later layers win."""
                result = DEFAULTS
                for layer in layers:
                    result = deep_merge(result, layer)
                return result
            '''),
    }, {
        "tests_hidden/__init__.py": "",
        "tests_hidden/test_merge_hidden.py": d('''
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
            '''),
    }, ["cfg/merge.py"])


def swe_lru() -> None:
    write_task("swe-lru", "swe", """
        `cachelib.LRUCache` evicts the wrong entry.

        With capacity 2: put("a"), put("b"), get("a"), put("c") evicts "a", but "b" is the least
        recently used entry and should be evicted instead. Updating an existing key with put()
        should also count as a use. Fix the cache so eviction follows least-recently-used order.
        """, UNITTEST, {
        "cachelib/__init__.py": "from .lru import LRUCache\n",
        "cachelib/lru.py": d('''
            from collections import OrderedDict


            class LRUCache:
                """Fixed-capacity mapping that evicts the least recently used key."""

                def __init__(self, capacity):
                    if capacity < 1:
                        raise ValueError("capacity must be >= 1")
                    self.capacity = capacity
                    self._data = OrderedDict()
                    self.hits = 0
                    self.misses = 0

                def get(self, key, default=None):
                    if key in self._data:
                        self.hits += 1
                        return self._data[key]
                    self.misses += 1
                    return default

                def put(self, key, value):
                    self._data[key] = value
                    if len(self._data) > self.capacity:
                        self._data.popitem(last=False)

                def __len__(self):
                    return len(self._data)

                def __contains__(self, key):
                    return key in self._data
            '''),
    }, {
        "tests_hidden/__init__.py": "",
        "tests_hidden/test_lru_hidden.py": d('''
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
            '''),
    }, ["cachelib/lru.py"])


def swe_csv_report() -> None:
    write_task("swe-csv-report", "swe", """
        `salesreport.report.totals_by_region("data/sales.csv")` crashes with
        `ValueError: could not convert string to float`.

        The input files are standard CSV (RFC 4180): quoted fields may contain commas, doubled
        quotes, and line breaks, and the column order is defined by the header row. Totals for
        data/sales.csv should be north 150.75, south 325.75, east 75.0. Fix the package so any
        valid CSV is read correctly.
        """, UNITTEST, {
        "salesreport/__init__.py": "",
        "salesreport/reader.py": d('''
            def read_rows(path):
                """Read a CSV file with a header row into a list of dicts."""
                rows = []
                with open(path, encoding="utf-8") as f:
                    header = f.readline().strip().split(",")
                    for line in f:
                        line = line.strip()
                        if not line:
                            continue
                        rows.append(dict(zip(header, line.split(","))))
                return rows
            '''),
        "salesreport/report.py": d('''
            from .reader import read_rows


            def totals_by_region(path):
                """Sum the amount column per region."""
                totals = {}
                for row in read_rows(path):
                    region = row["region"]
                    totals[region] = totals.get(region, 0.0) + float(row["amount"])
                return totals


            def format_totals(totals):
                return "\\n".join("%s\\t%.2f" % (k, v) for k, v in sorted(totals.items()))
            '''),
        "data/sales.csv": ('id,customer,region,amount\n1,"Acme, Inc.",north,100.50\n'
                           '2,Globex,south,200.00\n3,"Initech ""Labs""",north,50.25\n'
                           '4,Umbrella,east,75.00\n5,"Stark, Industries",south,125.75\n'),
    }, {
        "tests_hidden/__init__.py": "",
        "tests_hidden/test_report_hidden.py": d('''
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
                        f.write('amount,region,customer,id\\r\\n10,west,"Line\\nBreak",1\\r\\n'
                                '5,west,Plain,2\\r\\n')
                    self.assertEqual(totals_by_region(p), {"west": 15.0})
                    self.assertEqual(read_rows(p)[0]["customer"], "Line\\nBreak")
            '''),
    }, ["salesreport/reader.py"])


def swe_duration() -> None:
    rng = random.Random(7)
    verbs = ["normalize", "scale", "clamp", "encode", "decode", "align", "shift", "pack"]
    nouns = ["field", "offset", "window", "bucket", "span", "slot", "frame", "tick"]

    def filler(i: int) -> str:
        v, n = rng.choice(verbs), rng.choice(nouns)
        k, m = rng.randint(2, 9), rng.randint(10, 999)
        return d(f'''
            def _{v}_{n}_{i:04d}(value):
                """Internal helper {i}: {v} a raw {n} value for the scheduler tables."""
                if value is None:
                    return 0
                return max(0, min(int(value) * {k} + {m}, 100000))
            ''')

    head = d('''
        """Duration and clock parsing used by the scheduler (generated helpers included)."""

        import re

        ''')
    real = d('''
        _UNITS = {"h": 3600, "m": 3600, "s": 1}


        def parse_duration(text):
            """Parse a duration like '1h30m', '45s', '2h' or '1h5m10s' into whole seconds.

            Units must appear in h, m, s order and each at most once. Raises ValueError for
            anything that is not a valid duration.
            """
            total = 0
            for amount, unit in re.findall(r"(\\d+)([hm])", text.strip().lower()):
                total += int(amount) * _UNITS[unit]
            if not text.strip():
                raise ValueError("empty duration")
            return total


        def format_duration(seconds):
            """Inverse of parse_duration: 3910 -> '1h5m10s', 0 -> '0s'."""
            h, rest = divmod(int(seconds), 3600)
            m, s = divmod(rest, 60)
            out = ""
            if h:
                out += "%dh" % h
            if m:
                out += "%dm" % m
            if s or not out:
                out += "%ds" % s
            return out


        def _parse_clock(text):
            """Parse 'HH:MM:SS' into seconds."""
            h, m, s = (int(x) for x in text.split(":"))
            return h * 3600 + m * 60 + s

        ''')
    body = head + "\n".join(filler(i) for i in range(1, 231)) + "\n" + real + "\n".join(
        filler(i) for i in range(231, 461))
    write_task("swe-duration", "swe", """
        `timeutil.parse_duration` returns wrong values.

        `parse_duration("1h30m")` returns 7200 instead of 5400, and `parse_duration("45s")`
        returns 0 instead of 45. Strings that are not valid durations (for example "abc", "10x",
        "5m1h", "h", or "") should raise ValueError instead of returning a number. Fix it.
        """, UNITTEST, {
        "timeutil/__init__.py": "from .parsing import format_duration, parse_duration\n",
        "timeutil/parsing.py": body,
        "timeutil/schedule.py": d('''
            from .parsing import parse_duration


            def next_run(start_seconds, every):
                """Seconds of the next run given a start time and an interval like '15m'."""
                return start_seconds + parse_duration(every)
            '''),
    }, {
        "tests_hidden/__init__.py": "",
        "tests_hidden/test_duration_hidden.py": d('''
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
            '''),
    }, ["timeutil/parsing.py"])


def term_log_report() -> None:
    rng = random.Random(11)
    ips = [f"10.0.{rng.randint(0, 9)}.{rng.randint(1, 254)}" for _ in range(40)]
    paths = ["/", "/login", "/api/items", "/api/items/42", "/static/app.js", "/static/app.css",
             "/health", "/api/users", "/search", "/about", "/favicon.ico", "/api/orders"]
    weights = [30, 12, 25, 6, 18, 17, 9, 11, 7, 3, 14, 5]
    statuses = [200] * 12 + [304] * 3 + [404] * 2 + [500, 301]
    repo: dict[str, str | bytes] = {}
    for f in range(1, 4):
        lines = []
        for i in range(380 + 40 * f):
            ip = rng.choice(ips)
            path = rng.choices(paths, weights)[0]
            st = rng.choice(statuses)
            size = "-" if st == 304 else str(rng.randint(120, 9000))
            lines.append(f'{ip} - - [2{f}/Oct/2026:1{i % 10}:{i % 60:02d}:{(i * 7) % 60:02d} '
                         f'+0000] "GET {path} HTTP/1.1" {st} {size}')
            if i % 157 == 3:
                lines.append(rng.choice(["garbage line", f'{ip} - - [broken', "",
                                         f'{ip} - - [21/Oct/2026:10:00:00 +0000] "GET"']))
        repo[f"logs/access-{f}.log"] = "\n".join(lines) + "\n"
    repo["logs/notes.txt"] = "rotation happens nightly; .txt files are not logs\n"
    write_task("term-log-report", "terminal", """
        Analyze the web server access logs in logs/ (every file in that directory whose name ends
        in .log; lines use the common log format) and write report.json in the workspace root:

        {"total_requests": <int>, "status_counts": {"<status code>": <int>, ...},
         "top_paths": [<3 most requested paths, most frequent first, ties broken alphabetically>],
         "unique_ips": <int>}

        Some lines are malformed; skip any line that does not parse and do not count it.
        """, "python3 tests_hidden/check_report.py", repo, {
        "tests_hidden/check_report.py": d(r'''
            import collections
            import glob
            import json
            import re
            import sys

            LINE = re.compile(r'^(\S+) \S+ \S+ \[[^\]]+\] "(\S+) (\S+) [^"]*" (\d{3}) (\d+|-)$')
            total, status, paths, ips = 0, collections.Counter(), collections.Counter(), set()
            for name in sorted(glob.glob("logs/*.log")):
                for line in open(name, encoding="utf-8"):
                    m = LINE.match(line.rstrip("\n"))
                    if not m:
                        continue
                    total += 1
                    ips.add(m.group(1))
                    paths[m.group(3)] += 1
                    status[m.group(4)] += 1
            top = [p for p, _ in sorted(paths.items(), key=lambda kv: (-kv[1], kv[0]))[:3]]
            want = {"total_requests": total, "status_counts": dict(status), "top_paths": top,
                    "unique_ips": len(ips)}
            try:
                got = json.load(open("report.json"))
            except Exception as e:
                sys.exit("report.json missing or invalid: %s" % e)
            got["status_counts"] = {str(k): v for k, v in got.get("status_counts", {}).items()}
            for key in want:
                if got.get(key) != want[key]:
                    sys.exit("mismatch in %s: got %r want %r" % (key, got.get(key), want[key]))
            print("ok")
            '''),
    })


def term_organize_photos() -> None:
    rng = random.Random(23)
    repo: dict[str, str | bytes] = {}
    expected = {}
    for i in range(14):
        y, mo, da = rng.choice([2023, 2024, 2025]), rng.randint(1, 12), rng.randint(1, 28)
        h, mi, s = rng.randint(0, 23), rng.randint(0, 59), rng.randint(0, 59)
        name = f"IMG_{y}{mo:02d}{da:02d}_{h:02d}{mi:02d}{s:02d}.jpg"
        content = f"fake-jpeg-{i}-{rng.random()}".encode()
        repo[f"inbox/{name}"] = content
        expected[f"photos/{y}/{mo:02d}/{y}-{mo:02d}-{da:02d}_{h:02d}-{mi:02d}-{s:02d}.jpg"] = (
            hashlib.sha256(content).hexdigest())
    others = {"inbox/notes.txt": "buy film\n", "inbox/IMG_draft.jpg": "not a dated photo\n",
              "inbox/screenshot.png": "png bytes\n"}
    repo.update(others)
    write_task("term-organize-photos", "terminal", """
        Organize the camera uploads in inbox/. Move every file named IMG_YYYYMMDD_HHMMSS.jpg to
        photos/YYYY/MM/YYYY-MM-DD_HH-MM-SS.jpg (create directories as needed; file contents must
        not change). Leave every other file in inbox/ where it is. Finally write the number of
        photos you moved, as a bare integer, to moved.txt in the workspace root.
        """, "python3 tests_hidden/check_photos.py", repo, {
        "tests_hidden/expected.json": json.dumps({"moved": expected,
                                                  "remaining": sorted(others)}, indent=1),
        "tests_hidden/check_photos.py": d('''
            import hashlib
            import json
            import os
            import sys

            exp = json.load(open("tests_hidden/expected.json"))
            for path, digest in exp["moved"].items():
                if not os.path.isfile(path):
                    sys.exit("missing " + path)
                if hashlib.sha256(open(path, "rb").read()).hexdigest() != digest:
                    sys.exit("content changed: " + path)
            left = sorted("inbox/" + n for n in os.listdir("inbox"))
            if left != exp["remaining"]:
                sys.exit("inbox should contain exactly %r, has %r" % (exp["remaining"], left))
            if open("moved.txt").read().strip() != str(len(exp["moved"])):
                sys.exit("moved.txt should be %d" % len(exp["moved"]))
            print("ok")
            '''),
    })


def term_wordfreq() -> None:
    text = ("It was the best of times, it was the worst of times; it was the age of wisdom, "
            "it was the age of foolishness. Don't panic: the 2 cities' tale isn't over. ")
    write_task("term-wordfreq-cli", "terminal", """
        Create a command-line script wordfreq.py in the workspace root.

        Usage: python3 wordfreq.py [-n N] [--ignore-case] [FILE]

        It reads FILE, or standard input when FILE is omitted or is "-", splits the text into
        words (maximal runs of ASCII letters, digits and apostrophes), and prints the N most
        frequent words (default 10), one per line as "<count><TAB><word>", ordered by count
        descending and then by word ascending. With --ignore-case, words are lowercased before
        counting. If FILE does not exist, print an error to stderr and exit with status 2.
        sample.txt is provided for trying it out.
        """, "python3 tests_hidden/check_wordfreq.py", {"sample.txt": text * 3}, {
        "tests_hidden/check_wordfreq.py": d(r'''
            import collections
            import re
            import subprocess
            import sys


            def expected(text, n=10, ignore=False):
                words = re.findall(r"[A-Za-z0-9']+", text)
                if ignore:
                    words = [w.lower() for w in words]
                c = collections.Counter(words)
                top = sorted(c.items(), key=lambda kv: (-kv[1], kv[0]))[:n]
                return "".join("%d\t%s\n" % (v, k) for k, v in top)


            def run(args, stdin=None):
                return subprocess.run([sys.executable, "wordfreq.py"] + args, input=stdin,
                                      capture_output=True, text=True, timeout=30)


            sample = open("sample.txt").read()
            checks = [
                (run(["-n", "3", "sample.txt"]).stdout, expected(sample, 3)),
                (run(["sample.txt"]).stdout, expected(sample)),
                (run(["--ignore-case", "-n", "5"], "B b a A a c").stdout,
                 expected("B b a A a c", 5, True)),
                (run(["-n", "2", "-"], "x y y z z z").stdout, expected("x y y z z z", 2)),
            ]
            for i, (got, want) in enumerate(checks, 1):
                if got != want:
                    sys.exit("check %d: got %r want %r" % (i, got, want))
            r = run(["does-not-exist.txt"])
            if r.returncode != 2 or not r.stderr.strip():
                sys.exit("missing file should exit 2 with a stderr message (got %d)" % r.returncode)
            print("ok")
            '''),
    })


def term_fix_backup() -> None:
    write_task("term-fix-backup", "terminal", """
        backup.sh is broken. It is meant to be run as `sh backup.sh SRC_DIR DEST_DIR` and must:
        - create DEST_DIR if it does not exist,
        - write DEST_DIR/backup-<name of SRC_DIR>.tar.gz,
        - store archive members relative to SRC_DIR's parent (e.g. "proj/a.txt"),
        - exclude every *.tmp file and every directory named cache (at any depth),
        - work when the paths contain spaces, with the system's /bin/sh and tar.
        Fix the script.
        """, "python3 tests_hidden/check_backup.py", {
        "backup.sh": d('''
            #!/bin/sh
            # Usage: sh backup.sh SRC_DIR DEST_DIR
            SRC=$1
            DEST=$2
            NAME=backup-$(basename $SRC).tar.gz
            tar -czf $DEST/$NAME $SRC --exclude=*.tmp
            echo "wrote $DEST/$NAME"
            '''),
    }, {
        "tests_hidden/check_backup.py": d('''
            import os
            import subprocess
            import sys
            import tarfile
            import tempfile

            root = tempfile.mkdtemp()
            src = os.path.join(root, "work", "my project")
            files = {"a.txt": "a", "b.tmp": "b", "sub/c.txt": "c", "cache/d.txt": "d",
                     "sub/cache/e.txt": "e", "sub/f.tmp": "f"}
            for rel, content in files.items():
                p = os.path.join(src, rel)
                os.makedirs(os.path.dirname(p), exist_ok=True)
                open(p, "w").write(content)
            dest = os.path.join(root, "work", "out dir")
            r = subprocess.run(["/bin/sh", "backup.sh", src, dest], capture_output=True, text=True,
                               timeout=60)
            if r.returncode != 0:
                sys.exit("backup.sh failed: %s %s" % (r.stdout, r.stderr))
            archive = os.path.join(dest, "backup-my project.tar.gz")
            if not os.path.isfile(archive):
                sys.exit("archive not found at " + archive)
            with tarfile.open(archive) as t:
                # ._* entries are macOS AppleDouble metadata, not archived files
                got = sorted(m.name.rstrip("/") for m in t.getmembers()
                             if m.isfile() and not os.path.basename(m.name).startswith("._"))
            want = ["my project/a.txt", "my project/sub/c.txt"]
            if got != want:
                sys.exit("archive files %r, want %r" % (got, want))
            print("ok")
            '''),
    })


def term_csv_to_json() -> None:
    rng = random.Random(5)
    first = ["Ada", "Grace", "Linus", "Ken", "Barbara", "Edsger", "Frances", "Donald", "Radia",
             "Margaret", "Alan", "Hedy", "John", "Katherine", "Tim", "Annie"]
    tags_pool = ["admin", "beta", "ops", "dev", "sales", "vip"]
    rows = []
    for i in range(1, 31):
        name = rng.choice(first)
        email = f"{name.lower()}{rng.randint(1, 3)}@example.com"
        if rng.random() < 0.5:
            email = email.upper() if rng.random() < 0.3 else email.capitalize()
        y, m, dd = rng.choice([2024, 2025, 2026]), rng.randint(1, 12), rng.randint(1, 28)
        date = f"{y}-{m:02d}-{dd:02d}" if rng.random() < 0.5 else f"{dd:02d}/{m:02d}/{y}"
        tags = [rng.choice(tags_pool) for _ in range(rng.randint(0, 4))]
        tag_s = ";".join(t if rng.random() < 0.7 else f" {t} " for t in tags)
        if rng.random() < 0.2:
            tag_s += ";"
        rows.append((i, f"  {name} {chr(65 + i % 26)}. " if rng.random() < 0.4 else
                     f"{name} {chr(65 + i % 26)}.", email, date, tag_s))
    rng.shuffle(rows)
    csv = "id,name,email,signup_date,tags\n" + "".join(
        f'{i},"{n}",{e},{dt},"{t}"\n' for i, n, e, dt, t in rows)
    write_task("term-csv-to-json", "terminal", """
        Convert data/users.csv into data/users.json: a JSON array of objects
        {"id": <int>, "name": <str, surrounding whitespace removed>, "email": <str, lowercased>,
         "signup": "<YYYY-MM-DD>", "tags": [<unique tags, whitespace removed, empties dropped,
         sorted>]}, sorted by id ascending. signup_date in the CSV is either YYYY-MM-DD or
        DD/MM/YYYY. If several rows share an email (compared case-insensitively), keep only the
        one that appears first in the file.
        """, "python3 tests_hidden/check_users.py", {"data/users.csv": csv}, {
        "tests_hidden/check_users.py": d('''
            import csv
            import json
            import sys

            seen, out = set(), []
            with open("data/users.csv", newline="", encoding="utf-8") as f:
                for row in csv.DictReader(f):
                    email = row["email"].strip().lower()
                    if email in seen:
                        continue
                    seen.add(email)
                    d = row["signup_date"].strip()
                    if "/" in d:
                        dd, mm, yy = d.split("/")
                        d = "%s-%s-%s" % (yy, mm, dd)
                    tags = sorted({t.strip() for t in row["tags"].split(";") if t.strip()})
                    out.append({"id": int(row["id"]), "name": row["name"].strip(), "email": email,
                                "signup": d, "tags": tags})
            out.sort(key=lambda r: r["id"])
            try:
                got = json.load(open("data/users.json"))
            except Exception as e:
                sys.exit("data/users.json missing or invalid: %s" % e)
            if got != out:
                for a, b in zip(got, out):
                    if a != b:
                        sys.exit("first difference: got %r want %r" % (a, b))
                sys.exit("length differs: got %d want %d" % (len(got), len(out)))
            print("ok")
            '''),
    })


def term_find_config() -> None:
    rng = random.Random(42)
    repo: dict[str, str | bytes] = {}
    hashes = {}
    target = "svc-073"
    for i in range(1, 121):
        name = f"svc-{i:03d}"
        rl = 0 if name == target else rng.choices([500, 250, 1000], [70, 20, 10])[0]
        cfg = [f"# {name} service configuration", f"name: {name}",
               f"owner: team-{rng.choice(['alpha', 'beta', 'gamma', 'delta'])}",
               f"replicas: {rng.randint(1, 6)}", f"timeout_ms: {rng.choice([500, 1000, 2500])}",
               f"rate_limit: {rl}", f"retries: {rng.randint(0, 5)}",
               f"region: {rng.choice(['us-east', 'eu-west', 'ap-south'])}", "endpoints:"]
        cfg += [f"  - path: /v{rng.randint(1, 3)}/{rng.choice(['items', 'users', 'orders'])}/{j}"
                for j in range(rng.randint(8, 16))]
        cfg += [f"feature_flag_{j}: {rng.choice(['true', 'false'])}" for j in range(12)]
        body = "\n".join(cfg) + "\n"
        repo[f"services/{name}/config.yaml"] = body
        repo[f"services/{name}/README.md"] = (f"# {name}\n\n" + " ".join(
            rng.choice(["Handles", "requests", "for", "the", "platform", "with", "retries", "and",
                        "caching", "layers"]) for _ in range(120)) + "\n")
        if name != target:
            hashes[f"services/{name}/config.yaml"] = hashlib.sha256(body.encode()).hexdigest()
    target_body = repo[f"services/{target}/config.yaml"]
    write_task("term-find-config", "terminal", """
        One service under services/ has rate_limit set to 0 in its config.yaml, which blocks all
        of its traffic. Find it, change its rate_limit to the value used by the largest number of
        the other services, and write that service's directory name (for example svc-001) to
        answer.txt in the workspace root. Do not change any other file.
        """, "python3 tests_hidden/check_config.py", repo, {
        "tests_hidden/expected.json": json.dumps({
            "target": target, "hashes": hashes,
            "target_lines": target_body.replace("rate_limit: 0", "rate_limit: 500").splitlines()},
            indent=1),
        "tests_hidden/check_config.py": d('''
            import hashlib
            import json
            import sys

            exp = json.load(open("tests_hidden/expected.json"))
            for path, digest in exp["hashes"].items():
                if hashlib.sha256(open(path, "rb").read()).hexdigest() != digest:
                    sys.exit("modified a file that should not change: " + path)
            path = "services/%s/config.yaml" % exp["target"]
            lines = open(path).read().splitlines()
            if lines != exp["target_lines"]:
                sys.exit("target config not fixed as expected")
            if open("answer.txt").read().strip() != exp["target"]:
                sys.exit("answer.txt should name " + exp["target"])
            print("ok")
            '''),
    })


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for build in (swe_slugify, swe_paginate, swe_deep_merge, swe_lru, swe_csv_report,
                  swe_duration, term_log_report, term_organize_photos, term_wordfreq,
                  term_fix_backup, term_csv_to_json, term_find_config):
        build()
    print(f"wrote {len(list(OUT.iterdir()))} tasks to {OUT}")


if __name__ == "__main__":
    main()
