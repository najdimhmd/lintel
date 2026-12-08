"""Reference solutions for the built-in tasks (used to prove each task is solvable)."""

from __future__ import annotations

import csv
import json
import os
import re
import shutil
from collections import Counter
from pathlib import Path


def swe_slugify(ws: Path) -> None:
    (ws / "textkit/slug.py").write_text(
        "import re\nimport unicodedata\n\n\n"
        "def slugify(text, sep=\"-\"):\n"
        "    text = unicodedata.normalize(\"NFKD\", text).encode(\"ascii\", \"ignore\").decode()\n"
        "    text = re.sub(r\"[^a-z0-9]+\", sep, text.lower())\n"
        "    return text.strip(sep)\n")


def swe_paginate(ws: Path) -> None:
    p = ws / "pager/core.py"
    t = p.read_text()
    t = t.replace("    if per_page < 1:", "    if page < 1:\n        raise ValueError(\"page must be >= 1\")\n    if per_page < 1:")
    t = t.replace("total_pages = len(items) // per_page", "total_pages = -(-len(items) // per_page)")
    t = t.replace("start = page * per_page", "start = (page - 1) * per_page")
    p.write_text(t)


def swe_deep_merge(ws: Path) -> None:
    p = ws / "cfg/merge.py"
    t = p.read_text().replace("    result = base\n", "    import copy\n\n    result = copy.deepcopy(base)\n")
    t = t.replace("            result[key] = value\n", "            result[key] = copy.deepcopy(value)\n")
    p.write_text(t)


def swe_lru(ws: Path) -> None:
    p = ws / "cachelib/lru.py"
    t = p.read_text().replace("            self.hits += 1\n",
                              "            self.hits += 1\n            self._data.move_to_end(key)\n")
    t = t.replace("        self._data[key] = value\n",
                  "        self._data[key] = value\n        self._data.move_to_end(key)\n")
    p.write_text(t)


def swe_csv_report(ws: Path) -> None:
    (ws / "salesreport/reader.py").write_text(
        "import csv\n\n\ndef read_rows(path):\n"
        "    with open(path, encoding=\"utf-8\", newline=\"\") as f:\n"
        "        return list(csv.DictReader(f))\n")


def swe_duration(ws: Path) -> None:
    p = ws / "timeutil/parsing.py"
    t = p.read_text().replace('_UNITS = {"h": 3600, "m": 3600, "s": 1}', '_UNITS = {"h": 3600, "m": 60, "s": 1}')
    old = t[t.index("    total = 0\n    for amount"):t.index("    return total\n") + len("    return total\n")]
    new = ("    m = re.fullmatch(r\"(?:(\\d+)h)?(?:(\\d+)m)?(?:(\\d+)s)?\", text.strip().lower())\n"
           "    if not text.strip() or not m or not any(m.groups()):\n"
           "        raise ValueError(\"invalid duration: %r\" % text)\n"
           "    h, mi, s = (int(g) if g else 0 for g in m.groups())\n"
           "    return h * 3600 + mi * 60 + s\n")
    p.write_text(t.replace(old, new))


def term_log_report(ws: Path) -> None:
    line = re.compile(r'^(\S+) \S+ \S+ \[[^\]]+\] "(\S+) (\S+) [^"]*" (\d{3}) (\d+|-)$')
    total, status, paths, ips = 0, Counter(), Counter(), set()
    for f in sorted((ws / "logs").glob("*.log")):
        for ln in f.read_text().splitlines():
            m = line.match(ln)
            if m:
                total += 1
                ips.add(m.group(1))
                paths[m.group(3)] += 1
                status[m.group(4)] += 1
    top = [p for p, _ in sorted(paths.items(), key=lambda kv: (-kv[1], kv[0]))[:3]]
    (ws / "report.json").write_text(json.dumps({"total_requests": total, "status_counts": status,
                                                "top_paths": top, "unique_ips": len(ips)}))


def term_organize_photos(ws: Path) -> None:
    n = 0
    for f in sorted((ws / "inbox").iterdir()):
        m = re.fullmatch(r"IMG_(\d{4})(\d{2})(\d{2})_(\d{2})(\d{2})(\d{2})\.jpg", f.name)
        if not m:
            continue
        y, mo, d, h, mi, s = m.groups()
        dest = ws / "photos" / y / mo / f"{y}-{mo}-{d}_{h}-{mi}-{s}.jpg"
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(f), dest)
        n += 1
    (ws / "moved.txt").write_text(f"{n}\n")


def term_wordfreq_cli(ws: Path) -> None:
    (ws / "wordfreq.py").write_text('''import argparse
import collections
import re
import sys

ap = argparse.ArgumentParser()
ap.add_argument("-n", type=int, default=10)
ap.add_argument("--ignore-case", action="store_true")
ap.add_argument("file", nargs="?", default="-")
a = ap.parse_args()
if a.file == "-":
    text = sys.stdin.read()
else:
    try:
        text = open(a.file, encoding="utf-8").read()
    except FileNotFoundError:
        print("wordfreq: no such file: %s" % a.file, file=sys.stderr)
        sys.exit(2)
words = re.findall(r"[A-Za-z0-9']+", text)
if a.ignore_case:
    words = [w.lower() for w in words]
for w, c in sorted(collections.Counter(words).items(), key=lambda kv: (-kv[1], kv[0]))[:a.n]:
    print("%d\\t%s" % (c, w))
''')


def term_fix_backup(ws: Path) -> None:
    (ws / "backup.sh").write_text('''#!/bin/sh
set -e
SRC=$1
DEST=$2
NAME="backup-$(basename "$SRC").tar.gz"
mkdir -p "$DEST"
tar -czf "$DEST/$NAME" --exclude='*.tmp' --exclude='cache' -C "$(dirname "$SRC")" "$(basename "$SRC")"
echo "wrote $DEST/$NAME"
''')


def term_csv_to_json(ws: Path) -> None:
    seen, out = set(), []
    with open(ws / "data/users.csv", newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            email = row["email"].strip().lower()
            if email in seen:
                continue
            seen.add(email)
            d = row["signup_date"].strip()
            if "/" in d:
                dd, mm, yy = d.split("/")
                d = f"{yy}-{mm}-{dd}"
            out.append({"id": int(row["id"]), "name": row["name"].strip(), "email": email,
                        "signup": d,
                        "tags": sorted({t.strip() for t in row["tags"].split(";") if t.strip()})})
    (ws / "data/users.json").write_text(json.dumps(sorted(out, key=lambda r: r["id"])))


def term_find_config(ws: Path) -> None:
    values, target = Counter(), None
    for cfg in sorted((ws / "services").glob("*/config.yaml")):
        m = re.search(r"^rate_limit: (\d+)$", cfg.read_text(), re.M)
        if m.group(1) == "0":
            target = cfg
        else:
            values[m.group(1)] += 1
    majority = values.most_common(1)[0][0]
    target.write_text(target.read_text().replace("rate_limit: 0\n", f"rate_limit: {majority}\n"))
    (ws / "answer.txt").write_text(target.parent.name + "\n")


ORACLES = {name.replace("_", "-"): fn for name, fn in globals().items()
           if name.startswith(("swe_", "term_")) and callable(fn)}
assert os.sep  # keep os imported for oracle authors
