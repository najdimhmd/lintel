from __future__ import annotations

import http.server
import json
import os
import threading
import time
from pathlib import Path

import pytest
from conftest import make_ctx

from lintel_harness.config import Approval
from lintel_harness.context.store import EventStore
from lintel_harness.environments import LocalEnvironment
from lintel_harness.tools import build_tools, run_tool, truncate
from lintel_harness.tools.base import Tool, ToolOutput
from lintel_harness.tools.files import EDIT_FILE, READ_FILE, WRITE_FILE
from lintel_harness.tools.search import GLOB_FILES, GREP_TEXT, LIST_FILES, glob_to_regex
from lintel_harness.tools.shell import BASH_FULL
from lintel_harness.tools.web import WEB_FETCH


def call(tool: Tool, ctx, **args) -> ToolOutput:
    return run_tool(tool, tool.name, args, None, None, ctx, [tool.name])


# ---------- read_file

def test_read_file_full_and_partial(ctx, ws: Path):
    (ws / "a.txt").write_text("one\ntwo\nthree\n")
    out = call(READ_FILE, ctx, path="a.txt")
    assert not out.is_error
    assert out.content.splitlines()[0] == "File: a.txt — lines 1-3 of 3 (full read)"
    assert "     2\ttwo" in out.content
    assert ctx.workspace.files["a.txt"].full_read
    out = call(READ_FILE, ctx, path="a.txt", offset=2, limit=1)
    assert "lines 2-2 of 3 (partial read, full_read=False)" in out.content
    assert ctx.workspace.files["a.txt"].full_read  # partial re-read keeps earlier full read


def test_read_file_errors(ctx, ws: Path):
    (ws / "d").mkdir()
    (ws / "bin").write_bytes(b"\x00\x01binary")
    (ws / "big.txt").write_text("x" * 50)
    (ws / "s.txt").write_text("a\n")
    assert "directory" in call(READ_FILE, ctx, path="d").content
    assert "not found" in call(READ_FILE, ctx, path="nope.txt").content
    assert "binary" in call(READ_FILE, ctx, path="bin").content
    assert "past the end" in call(READ_FILE, ctx, path="s.txt", offset=5).content
    assert "escapes the workspace" in call(READ_FILE, ctx, path="../outside.txt").content
    assert "escapes the workspace" in call(READ_FILE, ctx, path="/etc/hosts").content
    ctx.config.max_read_bytes = 10
    assert "max_read_bytes" in call(READ_FILE, ctx, path="big.txt").content
    (ws / "empty").write_text("")
    ctx.config.max_read_bytes = 1000
    assert "empty file" in call(READ_FILE, ctx, path="empty").content


def test_symlink_escape_rejected(ctx, ws: Path, tmp_path: Path):
    secret = tmp_path / "secret.txt"
    secret.write_text("top secret")
    os.symlink(secret, ws / "link.txt")
    os.symlink(tmp_path, ws / "linkdir")
    assert "escapes the workspace" in call(READ_FILE, ctx, path="link.txt").content
    assert "escapes the workspace" in call(WRITE_FILE, ctx, path="linkdir/x.txt",
                                           content="x").content


def test_sensitive_read_needs_approval(ws: Path):
    (ws / ".env").write_text("KEY=1\n")
    ctx = make_ctx(LocalEnvironment(str(ws)), approval=Approval.DENY)
    out = call(READ_FILE, ctx, path=".env")
    assert out.is_error and out.metadata.get("permission_denied")


# ---------- write_file / edit_file

def test_write_new_and_overwrite_rules(ctx, ws: Path):
    out = call(WRITE_FILE, ctx, path="pkg/new.txt", content="hello\n")
    assert not out.is_error and "Created pkg/new.txt" in out.content and "+hello" in out.content
    assert (ws / "pkg/new.txt").read_text() == "hello\n"
    (ws / "old.txt").write_text("old\n")
    assert "already exists" in call(WRITE_FILE, ctx, path="old.txt", content="x").content
    assert "has not been read" in call(WRITE_FILE, ctx, path="old.txt", content="x",
                                       overwrite=True).content
    call(READ_FILE, ctx, path="old.txt", limit=1)
    (ws / "old2.txt").write_text("1\n2\n3\n")
    call(READ_FILE, ctx, path="old2.txt", limit=1)
    assert "partially read" in call(WRITE_FILE, ctx, path="old2.txt", content="x",
                                    overwrite=True).content
    out = call(WRITE_FILE, ctx, path="old.txt", content="new\n", overwrite=True)
    assert not out.is_error and "Overwrote" in out.content and "-old" in out.content
    assert ctx.workspace.changed_files == ["pkg/new.txt", "old.txt"]
    (ws / "dir").mkdir()
    assert "is a directory" in call(WRITE_FILE, ctx, path="dir", content="x").content


def test_edit_file_rules(ctx, ws: Path):
    p = ws / "m.py"
    p.write_text("x = 1\ny = 1\n")
    assert "has not been read" in call(EDIT_FILE, ctx, path="m.py", old_text="x", new_text="z").content
    call(READ_FILE, ctx, path="m.py")
    assert "not found" in call(EDIT_FILE, ctx, path="m.py", old_text="q = 9",
                               new_text="z").content
    assert "appears 2 times" in call(EDIT_FILE, ctx, path="m.py", old_text="= 1",
                                     new_text="= 2").content
    assert "identical" in call(EDIT_FILE, ctx, path="m.py", old_text="x", new_text="x").content
    out = call(EDIT_FILE, ctx, path="m.py", old_text="= 1", new_text="= 2", replace_all=True)
    assert not out.is_error and "2 replacements" in out.content
    out = call(EDIT_FILE, ctx, path="m.py", old_text="x = 2", new_text="x = 3")
    assert not out.is_error  # file state was refreshed by the previous edit
    assert p.read_text() == "x = 3\ny = 2\n"
    p.write_text("changed outside\n")  # e.g. via bash
    assert "modified externally" in call(EDIT_FILE, ctx, path="m.py", old_text="changed",
                                         new_text="c").content
    assert "does not exist" in call(EDIT_FILE, ctx, path="no.py", old_text="a",
                                    new_text="b").content
    (ws / "latin.txt").write_bytes(b"caf\xe9\n")
    call(READ_FILE, ctx, path="latin.txt")
    assert "not valid UTF-8" in call(EDIT_FILE, ctx, path="latin.txt", old_text="caf",
                                     new_text="x").content


def test_post_edit_diagnostics(ctx, ws: Path):
    out = call(WRITE_FILE, ctx, path="bad.py", content="import os\n\ndef f():\n    return undefined_name\n")
    assert "Post-edit check (ruff) found issues" in out.content
    assert "F401" in out.content and "F821" in out.content
    out = call(WRITE_FILE, ctx, path="syntax.py", content="def f(:\n")
    assert "found issues" in out.content
    out = call(WRITE_FILE, ctx, path="ok.py", content="def f():\n    return 1\n")
    assert "no issues found" in out.content
    out = call(WRITE_FILE, ctx, path="notes.txt", content="import os\n")
    assert "Post-edit" not in out.content


# ---------- search tools

def _tree(ws: Path):
    for rel in ["src/b.py", "src/a.py", "src/pkg/c.py", "README.md", ".git/config",
                "node_modules/x/index.js", "src/__pycache__/a.pyc", "docs/guide.txt"]:
        p = ws / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(f"content of {rel}\nTODO: fix {rel}\n")


def test_list_files(ctx, ws: Path):
    _tree(ws)
    out = call(LIST_FILES, ctx).content
    assert "README.md" in out and "src/" in out and ".git" not in out and "node_modules" not in out
    assert "src/a.py" not in out  # not recursive
    out = call(LIST_FILES, ctx, recursive=True).content
    lines = out.splitlines()
    assert lines.index("    src/a.py (39 bytes)") < lines.index("    src/b.py (39 bytes)")
    assert "      src/pkg/c.py" in "\n".join(lines) and "__pycache__" not in out
    out = call(LIST_FILES, ctx, recursive=True, max_entries=2).content
    assert "more entries not shown" in out
    assert "not a directory" in call(LIST_FILES, ctx, path="README.md").content
    assert call(LIST_FILES, ctx, path="src").content.splitlines()[1] == "  src/a.py (39 bytes)"


def test_glob(ctx, ws: Path):
    _tree(ws)
    assert call(GLOB_FILES, ctx, pattern="**/*.py").content.splitlines() == [
        "src/a.py", "src/b.py", "src/pkg/c.py"]
    assert call(GLOB_FILES, ctx, pattern="src/*.py").content.splitlines() == ["src/a.py", "src/b.py"]
    assert call(GLOB_FILES, ctx, pattern="src/[a]?py").content == "src/a.py"
    assert "No files match" in call(GLOB_FILES, ctx, pattern="src/[!ab].py").content
    assert call(GLOB_FILES, ctx, pattern="src/[a].py").content == "src/a.py"
    assert call(GLOB_FILES, ctx, pattern="*.py", path="src/pkg").content == "src/pkg/c.py"
    assert "No files match" in call(GLOB_FILES, ctx, pattern="*.rs").content
    assert glob_to_regex("a/**/b.py").match("a/b.py")


def test_grep(ctx, ws: Path):
    _tree(ws)
    (ws / "src/blob.bin").write_bytes(b"\x00TODO binary")
    out = call(GREP_TEXT, ctx, query="TODO", include="*.py").content.splitlines()
    assert out == ["src/a.py:2:TODO: fix src/a.py", "src/b.py:2:TODO: fix src/b.py",
                   "src/pkg/c.py:2:TODO: fix src/pkg/c.py"]
    assert "blob.bin" not in call(GREP_TEXT, ctx, query="TODO").content
    assert "node_modules" not in call(GREP_TEXT, ctx, query="TODO").content
    assert call(GREP_TEXT, ctx, query="todo", case_sensitive=False, path="README.md").content == \
        "README.md:2:TODO: fix README.md"
    assert "No matches" in call(GREP_TEXT, ctx, query="todo").content
    assert "invalid regex" in call(GREP_TEXT, ctx, query="(unclosed").content
    assert "max_matches=2" in call(GREP_TEXT, ctx, query="TODO", max_matches=2).content


# ---------- bash

def test_bash(ctx, ws: Path):
    out = call(BASH_FULL, ctx, command="echo hi; echo err >&2")
    assert not out.is_error and "exit_code: 0" in out.content and "hi" in out.content
    assert "err" in out.content
    out = call(BASH_FULL, ctx, command="exit 3")
    assert out.is_error and "exit_code: 3" in out.content
    t0 = time.time()
    out = call(BASH_FULL, ctx, command="echo partial; sleep 5", timeout_seconds=1)
    assert out.is_error and "timed_out: true" in out.content and "partial" in out.content
    assert time.time() - t0 < 4
    (ws / "sub").mkdir()
    assert "sub" in call(BASH_FULL, ctx, command="pwd", cwd="sub").content
    assert "escapes" in call(BASH_FULL, ctx, command="pwd", cwd="..").content
    assert "not an existing directory" in call(BASH_FULL, ctx, command="pwd", cwd="nope").content
    out = call(BASH_FULL, ctx, command="rm -rf sub")
    assert out.is_error and out.metadata["permission_denied"] and (ws / "sub").exists()
    assert "Invalid arguments" in call(BASH_FULL, ctx, command="ls", timeout_seconds=601).content


# ---------- web_fetch

class _Handler(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        routes = {
            "/page": (200, "text/html", b"<html><head><script>x=1</script></head><body><h1>Title</h1><p>Hello <b>web</b></p></body></html>"),
            "/data": (200, "application/json", b'{"a": 1}'),
            "/img": (200, "image/png", b"\x89PNG...."),
            "/big": (200, "text/plain", b"y" * 5000),
        }
        if self.path == "/redirect":
            self.send_response(302)
            self.send_header("Location", "/data")
            self.end_headers()
            return
        code, ctype, body = routes.get(self.path, (404, "text/plain", b"nothing here"))
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


@pytest.fixture(scope="module")
def server():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()


def test_web_fetch(ctx, server):
    out = call(WEB_FETCH, ctx, url=f"{server}/page")
    assert not out.is_error and "# Title" in out.content and "**web**" in out.content
    assert "x=1" not in out.content
    assert "Hello web" in call(WEB_FETCH, ctx, url=f"{server}/page", format="text").content
    assert "<h1>" in call(WEB_FETCH, ctx, url=f"{server}/page", format="html").content
    out = call(WEB_FETCH, ctx, url=f"{server}/redirect")
    assert f"final_url: {server}/data" in out.content and '{"a": 1}' in out.content
    out = call(WEB_FETCH, ctx, url=f"{server}/missing")
    assert out.is_error and "HTTP 404" in out.content and "nothing here" in out.content
    assert "binary content" in call(WEB_FETCH, ctx, url=f"{server}/img").content
    out = call(WEB_FETCH, ctx, url=f"{server}/big", max_bytes=100)
    assert "truncated: true" in out.content
    assert "Invalid arguments" in call(WEB_FETCH, ctx, url="ftp://x").content
    assert call(WEB_FETCH, ctx, url="http://127.0.0.1:1/").is_error


# ---------- plan, recall, dispatch

def test_update_plan(ctx):
    plan_tool = next(t for t in build_tools(ctx.config) if t.name == "update_plan")
    two = [{"content": "a", "status": "in_progress", "activeForm": "doing a"},
           {"content": "b", "status": "in_progress", "activeForm": "doing b"}]
    assert "keep exactly ONE" in call(plan_tool, ctx, plan=two).content
    assert "Invalid arguments" in call(plan_tool, ctx, plan=[{"content": "a", "status": "done",
                                                              "activeForm": "x"}]).content
    ok = [{"content": "a", "status": "completed", "activeForm": "doing a"},
          {"content": "b", "status": "in_progress", "activeForm": "doing b"},
          {"content": "c", "status": "pending", "activeForm": "doing c"}]
    out = call(plan_tool, ctx, plan=ok)
    assert "3 tasks (1 completed, 1 in progress, 1 pending)" in out.content
    assert ctx.plan.render().splitlines()[1] == "2. [in_progress] b — doing b"
    assert "Your plan as it stands" in ctx.plan.reminder()


def test_recall_event(ctx, tmp_path: Path):
    recall = next(t for t in build_tools(ctx.config) if t.name == "recall_event")
    assert "not available" in call(recall, ctx, id=1).content
    ctx.store = EventStore(tmp_path / "events")
    ctx.store.put(7, {"kind": "observation", "name": "bash", "content": "full log", "is_error": False})
    assert call(recall, ctx, id=7).content.endswith("full log")
    assert "out of range" in call(recall, ctx, id=99).content
    assert EventStore(tmp_path / "events").get(7)["content"] == "full log"  # persisted
    assert ctx.stats["recall_calls"] == 3


def test_dispatch_errors(ctx):
    out = run_tool(None, "teleport", {}, None, None, ctx, ["bash"])
    assert out.is_error and "Unknown tool 'teleport'" in out.content
    out = run_tool(READ_FILE, "read_file", {}, "bad json", '{"path": ', ctx, [])
    assert json.loads(out.content) == {"INVALID_JSON": '{"path": '}
    assert "Invalid arguments" in call(READ_FILE, ctx, path="a", bogus=1).content

    def boom(args, c):
        raise RuntimeError("kaput")

    out = call(Tool("boom", "", {"type": "object"}, True, boom), ctx)
    assert out.is_error and "RuntimeError: kaput" in out.content


def test_truncate():
    s, cut = truncate("a" * 30, 10)
    assert cut and s == "a" * 10  # no room for a notice
    s, cut = truncate("a" * 3000, 1000)
    assert cut and len(s) <= 1000 and s.startswith("a" * 500) and "of 3000 characters" in s
    assert truncate("abc", 10) == ("abc", False)
