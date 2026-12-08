"""The shell-only environment (Docker/Harbor code path), driven by a local /bin/sh."""

from __future__ import annotations

import os
from pathlib import Path

from conftest import LocalShellEnvironment

from lintel_harness.tools import run_tool
from lintel_harness.tools.files import EDIT_FILE, READ_FILE, WRITE_FILE
from lintel_harness.tools.search import GLOB_FILES, GREP_TEXT, LIST_FILES
from lintel_harness.tools.shell import BASH_FULL


def test_bytes_roundtrip_and_stat(ws: Path):
    env = LocalShellEnvironment(str(ws.resolve()))
    data = bytes(range(256)) * 1000  # > one write chunk, every byte value
    target = str(ws.resolve() / "deep" / "dir" / "blob.bin")
    env.write_bytes(target, data)
    assert env.read_bytes(target) == data
    st = env.stat(target)
    assert st.is_file and st.size == len(data) and not st.is_dir
    assert env.stat(str(ws.resolve() / "deep")).is_dir
    assert env.stat(str(ws.resolve() / "missing")) is None


def test_realpath_and_symlinks(ws: Path, tmp_path: Path):
    root = ws.resolve()
    env = LocalShellEnvironment(str(root))
    (root / "real").mkdir()
    os.symlink(root / "real", root / "alias")
    assert env.realpath(str(root / "alias" / "new" / "file.txt")) == str(root / "real/new/file.txt")
    os.symlink(tmp_path, root / "out")
    assert env.realpath(str(root / "out")) == str(tmp_path.resolve())
    (tmp_path / "sub").mkdir()
    (tmp_path / "data").write_text("x")
    os.symlink(tmp_path / "sub", root / "link")  # the system leaves a link before it reads ..
    assert env.realpath(str(root / "link" / ".." / "data")) == str(tmp_path.resolve() / "data")
    assert env.realpath(str(root / "link" / ".." / "none" / "f")) == str(tmp_path.resolve() / "none/f")


def test_list_tree_ignores(ws: Path):
    root = ws.resolve()
    for rel in ["a.txt", "dir/b.txt", ".git/HEAD", "node_modules/m.js", "dir/with space.txt"]:
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text("12345")
    env = LocalShellEnvironment(str(root))
    entries = {(e.path, e.is_dir, e.size) for e in env.list_tree(str(root), True)}
    assert entries == {("a.txt", False, 5), ("dir", True, 0), ("dir/b.txt", False, 5),
                       ("dir/with space.txt", False, 5)}
    assert {e.path for e in env.list_tree(str(root), False)} == {"a.txt", "dir"}


def test_tools_through_shell_env(shell_ctx, ws: Path):
    root = ws.resolve()
    (root / "src").mkdir()
    (root / "src/m.py").write_text("def f():\n    return 1\n")
    ctx = shell_ctx

    def call(tool, **a):
        return run_tool(tool, tool.name, a, None, None, ctx, [])

    assert "full read" in call(READ_FILE, path="src/m.py").content
    out = call(EDIT_FILE, path="src/m.py", old_text="return 1", new_text="return 2")
    assert not out.is_error, out.content
    assert (root / "src/m.py").read_text() == "def f():\n    return 2\n"
    assert not call(WRITE_FILE, path="src/n.py", content="x = 1\n").is_error
    assert call(GLOB_FILES, pattern="**/*.py").content.splitlines() == ["src/m.py", "src/n.py"]
    assert "src/m.py (22 bytes)" in call(LIST_FILES, recursive=True).content
    assert call(GREP_TEXT, query="return").content == "src/m.py:2:    return 2"
    assert "exit_code: 0" in call(BASH_FULL, command="ls src").content
    assert "escapes the workspace" in call(READ_FILE, path="../x").content
