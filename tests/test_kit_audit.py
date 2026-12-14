from __future__ import annotations

import functools
import http.server
import importlib.util
import shutil
import subprocess
import sys
import threading
from pathlib import Path

import pytest

KIT = Path(__file__).resolve().parent.parent / "kit"
_spec = importlib.util.spec_from_file_location("kit_audit_rule", KIT / "audit.py")
audit = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(audit)
WIDE = 'style="width:900px;height:20px"'
NARROW = 'style="width:200px;height:20px"'  # wider than its box, and well inside a phone
LONG = "a line of words that is far too long for a phone to show in one piece " * 3
PAGES = {
    "english-amount": ('<input lang="en" inputmode="decimal" style="height:54px;text-align:right">', True),
    "english-rtl": ('<textarea lang="en" dir="rtl" style="height:54px"></textarea>', True),
    "english-ok": ('<input lang="en" type="number" style="height:54px;text-align:start">', False),
    "arabic-ok": ('<input lang="ar" dir="rtl" style="height:54px">', False),
    "arabic-ltr": ('<input lang="ar" style="height:54px">', True),
    "readonly": ('<input readonly style="height:54px;text-align:right">', False),
    # a box that only hides what sticks out excuses nothing, whatever else it declares
    "hidden": (f'<div style="overflow:hidden"><div {WIDE}>x</div></div>', True),
    "ellipsis-on-a-block": ('<div style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">'
                            f"<div {WIDE}>x</div></div>", True),
    "aria-hidden": (f'<div style="overflow:hidden"><div aria-hidden="true" {WIDE}></div></div>',
                    True),
    # a box set in a line is a box still: an ellipsis shortens words, not it
    **{f"{kind}-under-an-ellipsis": (
        '<div style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">'
        f'<div style="display:{kind};width:900px;height:20px">x</div></div>', True)
       for kind in ("inline-block", "inline-flex", "inline-grid")},
    # what a hiding box cuts off is not brought back by a box that scrolls further out
    "cut-inside-a-scroller": ('<div style="overflow-x:auto"><div style="overflow:hidden;width:300px">'
                              f"<div {WIDE}>x</div></div></div>", True),
    # nor by the window: what is cut off inside it is cut off all the same
    "cut-inside-the-window": (f'<div style="overflow:hidden;width:100px"><div {NARROW}>x</div></div>',
                              True),
    "cut-in-a-scroller-inside-the-window": (
        '<div style="overflow-x:auto;width:300px"><div style="overflow:hidden;width:100px">'
        f"<div {NARROW}>x</div></div></div>", True),
    "cut-through-the-box-that-holds-it": (
        '<div style="overflow:hidden;width:100px;height:40px"><div style="position:relative;'
        'width:50px;height:20px"><div style="position:absolute;left:150px;top:0;width:40px;'
        'height:20px">x</div></div></div>', True),
    # a hiding box cuts only what it holds: not a box the window holds, nor one held further out
    "held-by-the-window": ('<div style="overflow:hidden;width:100px;height:40px"><div style="'
                           'position:fixed;left:150px;top:60px;width:100px;height:20px">x</div></div>',
                           False),
    "held-further-out": ('<div style="position:relative"><div style="overflow:hidden;width:100px;'
                         'height:40px"><div style="position:absolute;left:150px;top:0;width:100px;'
                         'height:20px">x</div></div></div>', False),
    # these are fine: a box that scrolls, a run of text shortened on purpose, a part marked to skip
    "scrolls": (f'<div style="overflow-x:auto"><div {WIDE}>x</div></div>', False),
    "shortened": ('<p style="overflow:hidden;text-overflow:ellipsis;white-space:nowrap">'
                  f"<span>{LONG}</span></p>", False),
    "skipped": (f'<div style="overflow:hidden"><div data-audit-skip {WIDE}></div></div>', False),
    # a hiding box that cuts nothing off, in a box that scrolls: all of it can be reached
    "whole-inside-a-scroller": ('<div style="overflow-x:auto"><div style="overflow:hidden;'
                                f'width:1000px"><div {WIDE}>x</div></div></div>', False),
}


@pytest.mark.skipif(audit.chrome() is None, reason="no Chrome or Chromium to open the page")
def test_only_a_box_that_scrolls_or_shortens_its_own_text_excuses_what_sticks_out(tmp_path):
    shutil.copy(KIT / "audit.html", tmp_path / "_audit.html")
    for name, (body, _) in PAGES.items():
        (tmp_path / f"{name}.html").write_text(
            '<!doctype html><meta name="viewport" content="width=device-width,initial-scale=1">'
            f"<title>{name}</title><body style=\"margin:0\"><main><h1>{name}</h1>{body}</main>")
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(tmp_path))
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        run = subprocess.run(
            [sys.executable, str(KIT / "audit.py"), f"http://127.0.0.1:{srv.server_address[1]}",
             *[f"/{name}.html" for name in PAGES], "--widths", "390"],
            capture_output=True, text=True, timeout=300)
    finally:
        srv.shutdown()
        srv.server_close()
    assert run.returncode == 1, run.stdout + run.stderr
    flagged = {name for name in PAGES if f"/{name}.html at 390px" in run.stdout}
    assert flagged == {name for name, (_, bad) in PAGES.items() if bad}, run.stdout


@pytest.mark.skipif(audit.chrome() is None, reason="no Chrome or Chromium to open the page")
def test_the_audit_frames_only_its_own_sites_paths_and_still_runs_under_a_strict_policy(tmp_path):
    from lintel_harness.watch import server
    srv = server.serve(tmp_path, port=0, dev=True)  # serves audit.html with scripts by hash only
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        run = subprocess.run(
            [sys.executable, str(KIT / "audit.py"), f"http://127.0.0.1:{srv.server_address[1]}",
             "/", "javascript:document.title='TAKEN'", "//evil.example/x", "https://evil.example/",
             "--widths", "390"], capture_output=True, text=True, timeout=300)
    finally:
        srv.shutdown()
        srv.server_close()
    assert run.returncode == 1, run.stdout + run.stderr
    refused = [line for line in run.stdout.splitlines() if "not a path of this site" in line]
    assert len(refused) == 3 and "TAKEN" not in run.stdout.replace("title='TAKEN'", ""), run.stdout
    assert "4 page views checked" in run.stdout, "its own page was framed and read"


@pytest.mark.skipif(shutil.which("node") is None, reason="no node to run the kit's script")
def test_a_link_block_takes_a_web_address_or_a_path_and_never_a_script(tmp_path):
    import json
    import re
    source = (KIT / "assistant.js").read_text()
    body = re.search(r"  function safeHref\(href\) \{.*?\n  \}", source, re.S).group(0)
    assert "if (safeHref(block.href)) a.href = block.href" in source
    cases = {"/stock": True, "https://example.com/a": True, "http://example.com": True, "page?x=1": True,
             "javascript:alert(1)": False, " JavaScript:alert(1)": False, "data:text/html,x": False,
             "vbscript:x": False, "file:///etc/passwd": False, "java\tscript:alert(1)": False}
    script = tmp_path / "t.js"
    script.write_text("const location = {origin: 'https://app.example'};\n" + body + "\n"
                      f"const cases = {json.dumps(list(cases))};\n"
                      "console.log(JSON.stringify([...cases.map(safeHref), safeHref(null), safeHref({})]));")
    out = json.loads(subprocess.run(["node", str(script)], capture_output=True, text=True,
                                    timeout=30).stdout)
    assert out == [*cases.values(), False, False]
