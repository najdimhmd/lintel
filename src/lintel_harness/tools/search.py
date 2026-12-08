from __future__ import annotations

import fnmatch
import json
import posixpath
import re
import subprocess
import sys
import threading
from typing import Any

from .. import prompts
from ..environments.base import Entry
from ..permissions import is_sensitive_target
from ..workspace import ToolError
from .base import Tool, ToolContext, ToolOutput, error

MAX_LINE = 500


def glob_to_regex(pattern: str) -> re.Pattern[str]:
    i, out = 0, []
    while i < len(pattern):
        c = pattern[i]
        if pattern.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
        elif pattern.startswith("**", i):
            out.append(".*")
            i += 2
        elif c == "*":
            out.append("[^/]*")
            i += 1
        elif c == "?":
            out.append("[^/]")
            i += 1
        elif c == "[":
            j = pattern.find("]", i + 2)
            if j == -1:
                out.append(re.escape(c))
                i += 1
                continue
            body = pattern[i + 1:j]
            if body.startswith("!"):
                body = "^" + body[1:]
            out.append(f"[{body}]")
            i = j + 1
        else:
            out.append(re.escape(c))
            i += 1
    return re.compile("".join(out) + r"\Z", re.S)  # a name may hold a line break


def _dir_or_error(ctx: ToolContext, path: str) -> tuple[str, str] | ToolOutput:
    abs_path, rel = ctx.workspace.resolve(path)
    st = ctx.env.stat(abs_path)
    if st is None:
        return error(f"Error: path does not exist: {rel}")
    if not st.is_dir:
        return error(f"Error: {rel} is not a directory")
    return abs_path, rel


def _ws_rel(base_rel: str, sub: str) -> str:
    return sub if base_rel == "." else f"{base_rel}/{sub}"


def _tree_order(entries: list[Entry]) -> list[Entry]:
    return sorted(entries, key=lambda e: [p.lower() for p in e.path.split("/")])


def list_files(args: dict[str, Any], ctx: ToolContext) -> ToolOutput:
    res = _dir_or_error(ctx, args.get("path", "."))
    if isinstance(res, ToolOutput):
        return res
    abs_path, rel = res
    recursive = args.get("recursive", False)
    max_entries = min(max(args.get("max_entries", 200), 1), 2000)
    entries = _tree_order(ctx.env.list_tree(abs_path, recursive))
    shown = entries[:max_entries]
    lines = [f"{rel}/" if rel != "." else "./"]
    for e in shown:
        depth = e.path.count("/") + 1
        path = _ws_rel(rel, e.path)
        lines.append("  " * depth + (f"{path}/" if e.is_dir else f"{path} ({e.size} bytes)"))
    if not shown:
        lines.append("  (empty directory)")
    if len(entries) > len(shown):
        lines.append(f"[{len(entries) - len(shown)} more entries not shown; raise max_entries "
                     "or list a subdirectory]")
    return ToolOutput("\n".join(lines))


def glob_files(args: dict[str, Any], ctx: ToolContext) -> ToolOutput:
    res = _dir_or_error(ctx, args.get("path", "."))
    if isinstance(res, ToolOutput):
        return res
    abs_path, rel = res
    pattern = args["pattern"][2:] if args["pattern"].startswith("./") else args["pattern"]
    max_matches = min(max(args.get("max_matches", 200), 1), 1000)
    rx = glob_to_regex(pattern)
    files = sorted(e.path for e in ctx.env.list_tree(abs_path, True) if not e.is_dir)
    matches = [_ws_rel(rel, p) for p in files if rx.match(p)]
    if not matches:
        return ToolOutput(f"No files match {args['pattern']!r} under {rel}.")
    shown = matches[:max_matches]
    more = (f"\n[{len(matches) - len(shown)} more matches not shown]"
            if len(matches) > len(shown) else "")
    return ToolOutput("\n".join(shown) + more)


def _to_ws_rel(ctx: ToolContext, path: str) -> str:
    root = ctx.workspace.root.rstrip("/")
    for base in (root, ctx.workspace.root_real.rstrip("/")):
        if path.startswith(base + "/"):
            return path[len(base) + 1:]
    return path[2:] if path.startswith("./") else path


# matches in a separate process: a pathological regex cannot be interrupted inside this one
_WORKER = r"""
import json, re, sys
inp, out = sys.stdin.buffer, sys.stdout
spec = json.loads(inp.readline())
rx, left = re.compile(spec["q"], spec["flags"]), spec["max"]
while left > 0:
    head = inp.readline()
    if not head:
        break
    i, n = map(int, head.split())
    data = inp.read(n)
    if b"\x00" in data[:8192]:
        continue
    rows = data.decode("utf-8", "replace").split("\n")
    if rows and rows[-1] == "":
        rows.pop()  # what follows the last line break is no line
    for k, line in enumerate(rows, 1):
        if rx.search(line):
            out.write(json.dumps([i, k, line[:2000]]) + "\n")
            out.flush()
            left -= 1
            if left <= 0:
                break
"""


def _python_grep(ctx: ToolContext, abs_path: str, rel: str, is_dir: bool, query: str,
                 flags: int, include: str | None,
                 max_matches: int) -> tuple[list[tuple[bool, str, str]], str]:
    if is_dir:
        files = [(e.path, e.size) for e in _tree_order(ctx.env.list_tree(abs_path, True))
                 if not e.is_dir]
    else:
        st = ctx.env.stat(abs_path)
        files = [("", st.size if st else 0)]
    picked: list[tuple[str, str, bool]] = []
    for sub, size in files:
        if size > 10 * 1024 * 1024:
            continue
        name = posixpath.basename(sub or rel)
        if include and not (fnmatch.fnmatch(name, include) or fnmatch.fnmatch(sub, include)):
            continue
        full = posixpath.join(abs_path, sub) if sub else abs_path
        try:
            ctx.workspace.resolve(full)  # symlinks must not lead outside the workspace
        except ToolError:
            continue
        shown = _ws_rel(rel, sub) if sub else rel
        canon = ctx.workspace.canonical_rel(full)
        sens = is_sensitive_target(shown) or (canon is not None and is_sensitive_target(canon))
        picked.append((full, shown, sens))
    budget = ctx.remaining(60.0)
    if budget <= 0:
        return [], "\n[the run's deadline has been reached; nothing was searched]"
    proc = subprocess.Popen([sys.executable, "-I", "-c", _WORKER], stdin=subprocess.PIPE,
                            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            start_new_session=True)
    expired = threading.Event()

    def stop() -> None:
        expired.set()
        proc.kill()

    def feed() -> None:
        try:
            proc.stdin.write((json.dumps({"q": query, "flags": flags, "max": max_matches})
                              + "\n").encode())
            for i, (full, _, _) in enumerate(picked):
                try:
                    data = ctx.env.read_bytes(full)  # the harness reads; the worker only matches
                except OSError:
                    continue
                proc.stdin.write(f"{i} {len(data)}\n".encode() + data)
            proc.stdin.close()
        except (BrokenPipeError, OSError, ValueError):
            pass

    timer = threading.Timer(budget, stop)
    timer.start()
    threading.Thread(target=feed, daemon=True).start()
    hits: list[tuple[bool, str, str]] = []
    try:
        for raw in proc.stdout:
            i, n, line = json.loads(raw)
            full, shown, sens = picked[i]
            hits.append((sens, shown, f"{shown}:{n}:{line}"))
            if len(hits) >= max_matches:
                break
    finally:
        timer.cancel()
        proc.kill()
        proc.wait()
    note = (f"\n[search stopped after {budget:.0f}s; the pattern may backtrack heavily]"
            if expired.is_set() else "")
    return hits, note


def _native_hits(ctx: ToolContext, native: list[str], abs_path: str,
                 rel: str) -> list[tuple[bool, str, str]]:
    """Tag hits by name and target; native recursion never follows links, only the root can."""
    canon_root = ctx.workspace.canonical_rel(abs_path) or rel
    out = []
    for h in native:
        # the search ends a file name with NUL, so no name can pass for another file's
        f, _, text = _to_ws_rel(ctx, h).partition("\0")
        line = f"{f}:{text}"
        suffix = "" if f == rel else (f[len(rel) + 1:] if rel != "." else f)
        target = posixpath.normpath(posixpath.join(canon_root, suffix)) if suffix else canon_root
        out.append((is_sensitive_target(f) or is_sensitive_target(target), f, line))
    return out


def _withhold_sensitive(ctx: ToolContext,
                        hits: list[tuple[bool, str, str]]) -> tuple[list[str], str]:
    files = sorted({f for sens, f, _ in hits if sens})
    if not files or ctx.permissions.ask("grep_text (sensitive files)", "\n".join(files)):
        return [line for _, _, line in hits], ""
    kept = [line for sens, _, line in hits if not sens]
    note = (f"\n[withheld {len(hits) - len(kept)} matches from sensitive files "
            f"({', '.join(files)}); read_file asks for approval to open them]")
    return kept, note


def grep_text(args: dict[str, Any], ctx: ToolContext) -> ToolOutput:
    abs_path, rel = ctx.workspace.resolve(args.get("path", "."))
    st = ctx.env.stat(abs_path)
    if st is None:
        return error(f"Error: path does not exist: {rel}")
    query = args["query"]
    case_sensitive = args.get("case_sensitive", True)
    include = args.get("include")
    max_matches = min(max(args.get("max_matches", 100), 1), 1000)
    try:
        re.compile(query, 0 if case_sensitive else re.IGNORECASE)  # reject bad patterns early
    except re.error as e:
        return error(f"Error: invalid regex {query!r}: {e}")
    native = ctx.env.grep(query, abs_path, include, case_sensitive, max_matches)
    if native is not None and not all("\0" in h for h in native):
        native = None  # a line break inside a name or a line: only the harness's own read is sure
    if native is None:
        pairs, slow = _python_grep(ctx, abs_path, rel, st.is_dir, query,
                                   0 if case_sensitive else re.IGNORECASE, include, max_matches)
    else:
        pairs, slow = _native_hits(ctx, native, abs_path, rel), ""
    capped = len(pairs) >= max_matches
    hits, note = _withhold_sensitive(ctx, pairs)
    note += slow
    if not hits:
        return ToolOutput(f"No matches for {query!r} under {rel}." + note)
    lines = [h if len(h) <= MAX_LINE else h[:MAX_LINE] + " …[line truncated]" for h in hits]
    more = f"\n[stopped at max_matches={max_matches}]" if capped else ""
    return ToolOutput("\n".join(lines) + more + note)


LIST_FILES = Tool(
    "list_files", prompts.DESC_LIST_FILES,
    {"type": "object", "additionalProperties": False, "properties": {
        "path": {"type": "string", "description": "Directory to list (default: workspace root)."},
        "recursive": {"type": "boolean", "description": "Descend into subdirectories."},
        "max_entries": {"type": "integer", "minimum": 1, "maximum": 2000},
    }},
    True, list_files)

GLOB_FILES = Tool(
    "glob_files", prompts.DESC_GLOB_FILES,
    {"type": "object", "additionalProperties": False, "required": ["pattern"], "properties": {
        "pattern": {"type": "string", "description": "Glob pattern, e.g. **/*.py"},
        "path": {"type": "string", "description": "Directory to search (default: root)."},
        "max_matches": {"type": "integer", "minimum": 1, "maximum": 1000},
    }},
    True, glob_files)

GREP_TEXT = Tool(
    "grep_text", prompts.DESC_GREP_TEXT,
    {"type": "object", "additionalProperties": False, "required": ["query"], "properties": {
        "query": {"type": "string", "description": "Regular expression."},
        "path": {"type": "string", "description": "File or directory (default: root)."},
        "include": {"type": "string", "description": "Filename glob filter, e.g. *.py"},
        "case_sensitive": {"type": "boolean"},
        "max_matches": {"type": "integer", "minimum": 1, "maximum": 1000},
    }},
    True, grep_text)
