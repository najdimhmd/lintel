#!/usr/bin/env python3
"""Run the kit's layout audit in headless Chrome and fail when a page breaks on a phone.

    audit.py http://127.0.0.1:8000 / /stock "/customers?lang=ar" --font Plex

The app must serve audit.html at --at (default /_audit.html) in development, and allow itself
to be framed there.
Exit status: 0 when every page passes, 1 when one has a problem, 2 when the audit could not run.
"""

from __future__ import annotations

import argparse
import html
import json
import re
import shutil
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote

CHROMES = ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "chrome",
           "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
           "/Applications/Chromium.app/Contents/MacOS/Chromium")


def chrome() -> str | None:
    for name in CHROMES:
        found = shutil.which(name) or (name if Path(name).is_file() else None)
        if found:
            return found
    return None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("base", help="where the app runs, for example http://127.0.0.1:8000")
    ap.add_argument("pages", nargs="*", default=["/"], help="page paths to check")
    ap.add_argument("--widths", default="344,390,430,690", help="comma-separated widths in px")
    ap.add_argument("--font", default="", help="a font family that must have loaded")
    ap.add_argument("--min", type=int, default=40, help="smallest tap target in px")
    ap.add_argument("--at", default="/_audit.html", help="where the app serves audit.html")
    ap.add_argument("--chrome", default=None, help="path to a Chrome or Chromium binary")
    a = ap.parse_args()
    binary = a.chrome or chrome()
    if not binary:
        print("audit: no Chrome or Chromium found; pass --chrome", file=sys.stderr)
        return 2
    url = (f"{a.base.rstrip('/')}{a.at}?p={quote(','.join(a.pages), safe='')}&w={a.widths}"
           f"&min={a.min}" + (f"&font={quote(a.font)}" if a.font else ""))
    budget = 4000 + 4000 * len(a.pages) * len(a.widths.split(","))
    try:
        run = subprocess.run(
            [binary, "--headless=new", "--disable-gpu", "--no-first-run", "--hide-scrollbars",
             f"--virtual-time-budget={budget}", "--window-size=1280,1000", "--dump-dom", url],
            capture_output=True, text=True, timeout=300)
    except (OSError, subprocess.TimeoutExpired) as e:
        print(f"audit: Chrome did not finish ({type(e).__name__})", file=sys.stderr)
        return 2
    found = re.search(r'<pre id="result"[^>]*>(.*?)</pre>', run.stdout, re.S)
    try:
        result = json.loads(html.unescape(found.group(1))) if found else None
    except ValueError:
        result = None
    if not isinstance(result, dict):
        print(f"audit: no result; is audit.html served at {a.at} and may the app be framed there?",
              file=sys.stderr)
        return 2
    grouped: dict[tuple[str, str], list[int]] = {}
    for p in result["problems"]:
        for issue in p["issues"]:
            grouped.setdefault((p["page"], issue), []).append(p["width"])
    for (page, issue), widths in grouped.items():
        print(f"{page} at {', '.join(str(w) for w in widths)}px: {issue}")
    print(f"audit: {result['checked']} page views checked, {len(result['problems'])} with problems")
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
