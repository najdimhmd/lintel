from __future__ import annotations

import difflib
import uuid
from typing import Any

from .. import prompts
from ..diagnostics import check_python, format_findings
from ..permissions import is_sensitive_file
from ..workspace import ToolError, sha256
from .base import Tool, ToolContext, ToolOutput, error


def _split_lines(text: str) -> list[str]:
    lines = text.split("\n")
    if lines and lines[-1] == "":
        lines.pop()
    return lines


def unified_diff(old: str, new: str, rel: str) -> str:
    diff = difflib.unified_diff(old.splitlines(keepends=True), new.splitlines(keepends=True),
                                fromfile=f"a/{rel}", tofile=f"b/{rel}", n=3)
    out = "".join(d if d.endswith("\n") else d + "\n\\ No newline at end of file\n" for d in diff)
    return out or "(no textual change)\n"


def _diagnose(ctx: ToolContext, rel: str, content: str) -> str:
    if not ctx.config.diagnostics or not rel.endswith(".py"):
        return ""
    checker, findings = check_python(content, rel)
    return "\n" + format_findings(checker, findings) + "\n"



def _recheck(ctx: ToolContext, path: str, expected: bytes | None) -> None:
    """After approval: the path must still resolve inside and hold what the change was built on."""
    abs_path, rel = ctx.workspace.resolve(path)
    st = ctx.env.stat(abs_path)
    if expected is None:
        if st is not None:
            raise ToolError(f"{rel} appeared while waiting for approval; read it first")
        return
    if st is None or not st.is_file or sha256(ctx.env.read_bytes(abs_path)) != sha256(expected):
        raise ToolError(f"{rel} changed while waiting for approval; read it again")


def read_file(args: dict[str, Any], ctx: ToolContext) -> ToolOutput:
    abs_path, rel = ctx.workspace.resolve(args["path"])
    offset = args.get("offset", 1)
    limit = args.get("limit", 2000)
    st = ctx.env.stat(abs_path)
    if st is None or (st.is_symlink and not st.is_file and not st.is_dir):
        return error(f"Error: file not found: {rel}")
    if st.is_dir:
        return error(f"Error: {rel} is a directory; use list_files to see its contents")
    if not st.is_file:
        return error(f"Error: {rel} is not a regular file")
    most = ctx.config.max_read_bytes
    over = f"over the max_read_bytes cap ({most}); use bash with head/sed to read part of it"
    if st.size > most:
        return error(f"Error: {rel} is {st.size} bytes, {over}")
    if is_sensitive_file(ctx.workspace, abs_path, rel):
        ctx.permissions.authorize("read_file (sensitive path)", rel)
    data = ctx.env.read_capped(abs_path, most)  # the size was a look; the read is the bound
    if len(data) > most:
        return error(f"Error: {rel} grew past {most} bytes while it was being read, {over}")
    if b"\x00" in data[:8192]:
        return error(f"Error: {rel} looks like a binary file (NUL byte in the first 8KB)")
    lines = _split_lines(data.decode("utf-8", errors="replace"))
    total = len(lines)
    token = uuid.uuid4().hex  # names this read, so trimming it revokes only this read
    if total == 0:
        if offset != 1:
            return error(f"Error: offset {offset} is past the end of {rel} (empty file)")
        ctx.workspace.record_read(rel, data, True, None, 0, ctx.turn, token)
        shown = rel if len(rel) < ctx.config.tool_result_max_chars - 200 else rel[:200] + "…"
        return ToolOutput(f"File: {shown} (empty file, 0 lines; full read)",
                          metadata={"full_read": True, "read_rel": rel, "read_token": token})
    if offset > total:
        return error(f"Error: offset {offset} is past the end of {rel} ({total} lines)")
    # stay inside the observation budget so a read never counts lines the model was not shown
    cap = ctx.config.tool_result_max_chars - 100  # room for the "every line read" note
    last = min(total, offset - 1 + limit)
    worst = len(f"File: {rel} — lines {offset}-{last} of {total} (partial read, full_read=False)")
    budget = cap - worst - 300
    if budget < 100:
        return error(f"Error: the path is too long to show any of {rel[:80]}… within "
                     "tool_result_max_chars")
    body: list[str] = []
    used, end, cut_line = 0, offset - 1, None
    for n in range(offset, last + 1):
        row = f"{n:>6}\t{lines[n - 1]}"
        if used + len(row) + 1 > budget:
            if not body:
                body.append(row[:max(50, budget - 40)] + " …[line truncated]")
                cut_line = n
            break
        body.append(row)
        used += len(row) + 1
        end = n

    def render() -> tuple[str, bool]:
        # the paper's rule: a read is full when it asks for every line; what was actually shown
        # is tracked separately, and edits may only replace lines that were shown
        full = offset == 1 and last == total
        kind = "full read" if full else "partial read, full_read=False"
        notes = []
        if cut_line:
            notes.append(f"[line {cut_line} is {len(lines[cut_line - 1])} characters; only the "
                         "start is shown, so it does not count as seen. Use bash (e.g. cut -c) "
                         "for the rest]")
        elif end < last:
            notes.append(f"[output budget reached: lines {end + 1}-{last} were not shown. You can "
                         "already edit any lines you have seen; to change a line you have not "
                         "seen, read just that part first (offset/limit), not the whole rest]")
        header = f"File: {rel} — lines {offset}-{cut_line or end} of {total} ({kind})"
        return "\n".join([header, *body, *notes]), full

    text, this_full = render()
    while len(text) > cap and len(body) > 1 and cut_line is None:
        body.pop()  # never count a line the observation cap would cut off
        end -= 1
        text, this_full = render()
    if len(text) > cap:
        return error(f"Error: cannot show any of {rel} within tool_result_max_chars")
    seen = (offset, end) if end >= offset else None
    complete = ctx.workspace.record_read(rel, data, this_full, seen, total, ctx.turn, token)
    return ToolOutput(text, metadata={"full_read": this_full, "file_complete": complete,
                                      "read_rel": rel, "read_token": token})


def _seen_after_edit(seen: list[tuple[int, int]], spans: list[tuple[int, int]], old: str,
                     new: str, region: bool = True, total: int = 0) -> list[tuple[int, int]]:
    """Seen lines after replacing spans: untouched lines shift; with region, the new text too."""
    # a replaced span a..b becomes lines a..b+delta; a line it joins with arrives by the shift
    delta = new.count("\n") - old.count("\n")
    out: list[tuple[int, int]] = []
    shift, prev_end = 0, 0
    for a, b in sorted(spans):
        for s, e in seen:  # seen lines strictly between the previous span and this one
            lo, hi = max(s, prev_end + 1), min(e, a - 1)
            if lo <= hi:
                out.append((lo + shift, hi + shift))
        end = b + delta
        if old.endswith("\n") and not new.endswith("\n") and b >= total:
            end += 1  # at end of file nothing joins the last line, so it is all seen or authored
        if region and end >= a:
            out.append((a + shift, end + shift))
        shift += delta
        prev_end = b
    for s, e in seen:
        lo = max(s, prev_end + 1)
        if lo <= e:
            out.append((lo + shift, e + shift))
    return out


def _line_spans(text: str, old: str, replace_all: bool) -> list[tuple[int, int]]:
    """1-based line ranges covered by the occurrences of old that will be replaced."""
    spans, start = [], 0
    while (i := text.find(old, start)) != -1:
        first = text.count("\n", 0, i) + 1
        last = text.count("\n", 0, i + len(old) - 1) + 1  # the line of its last character
        spans.append((first, last))
        if not replace_all:
            break
        start = i + len(old)
    return spans


def write_file(args: dict[str, Any], ctx: ToolContext) -> ToolOutput:
    abs_path, rel = ctx.workspace.resolve(args["path"])
    content: str = args["content"]
    overwrite = args.get("overwrite", False)
    st = ctx.env.stat(abs_path)
    if st is not None and st.is_dir:
        return error(f"Error: {rel} is a directory")
    exists = st is not None and st.is_file
    old = ""
    if exists:
        if not overwrite:
            return error(f"Error: {rel} already exists. Use edit_file for targeted changes, or "
                         "pass overwrite=true after reading the whole file.")
        current = ctx.env.read_bytes(abs_path)
        old = current.decode("utf-8", errors="replace")
        # replacing the whole file needs every line to have been shown
        ctx.workspace.check_writable(rel, current, None, len(_split_lines(old)), ctx.turn)
    diff = unified_diff(old, content, rel)
    ctx.permissions.authorize("write_file", f"{rel}\n{diff}")
    _recheck(ctx, args["path"], current if exists else None)
    data = content.encode("utf-8")
    ctx.env.write_bytes(abs_path, data)
    ctx.workspace.record_write(rel, data)
    verb = "Overwrote" if exists else "Created"
    return ToolOutput(f"{verb} {rel} ({len(_split_lines(content))} lines)."
                      + _diagnose(ctx, rel, content) + f"\n{diff}", metadata={"changed_file": rel})


def edit_file(args: dict[str, Any], ctx: ToolContext) -> ToolOutput:
    abs_path, rel = ctx.workspace.resolve(args["path"])
    old_text: str = args["old_text"]
    new_text: str = args["new_text"]
    replace_all = args.get("replace_all", False)
    st = ctx.env.stat(abs_path)
    if st is None:
        return error(f"Error: {rel} does not exist; use write_file to create it")
    if st.is_dir:
        return error(f"Error: {rel} is a directory")
    current = ctx.env.read_bytes(abs_path)
    try:
        text = current.decode("utf-8")
    except UnicodeDecodeError:
        return error(f"Error: {rel} is not valid UTF-8 text")
    ctx.workspace.check_writable(rel, current, [], turn=ctx.turn)
    if old_text == "":
        return error("Error: old_text must not be empty")
    if old_text == new_text:
        return error("Error: old_text and new_text are identical; nothing to change")
    count = text.count(old_text)
    if count == 0:
        return error(f"Error: old_text was not found in {rel}. The match is byte-exact "
                     "(whitespace and line endings included); re-read the file and copy the text.")
    if count > 1 and not replace_all:
        return error(f"Error: old_text appears {count} times in {rel}. Add surrounding context "
                     "to make it unique, or pass replace_all=true.")
    spans = _line_spans(text, old_text, replace_all)
    ctx.workspace.check_writable(rel, current, spans, turn=ctx.turn)
    updated = text.replace(old_text, new_text, -1 if replace_all else 1)
    rec = ctx.workspace.files[rel]
    total = len(_split_lines(text))
    after = _seen_after_edit(rec.seen, spans, old_text, new_text, total=total)
    # reads still on their way to the model keep their turn, shifted like everything else
    pending = [(a, b, t, k) for t, k in sorted({(p[2], p[3]) for p in rec.pending})
               for a, b in _seen_after_edit([(x, y) for x, y, u, v in rec.pending
                                             if (u, v) == (t, k)],
                                            spans, old_text, new_text, False, total)]
    diff = unified_diff(text, updated, rel)
    ctx.permissions.authorize("edit_file", f"{rel}\n{diff}")
    _recheck(ctx, args["path"], current)
    data = updated.encode("utf-8")
    ctx.env.write_bytes(abs_path, data)
    ctx.workspace.record_write(rel, data, after, pending)
    n = count if replace_all else 1
    plural = "s" if n != 1 else ""
    return ToolOutput(f"Edited {rel} ({n} replacement{plural})." + _diagnose(ctx, rel, updated)
                      + f"\n{diff}", metadata={"changed_file": rel})


READ_FILE = Tool(
    "read_file", prompts.DESC_READ_FILE,
    {"type": "object", "additionalProperties": False, "required": ["path"], "properties": {
        "path": {"type": "string", "description": "Workspace-relative file path."},
        "offset": {"type": "integer", "minimum": 1, "description": "1-based start line."},
        "limit": {"type": "integer", "minimum": 1, "description": "Line count (default 2000)."},
    }},
    True, read_file)

WRITE_FILE = Tool(
    "write_file", prompts.DESC_WRITE_FILE,
    {"type": "object", "additionalProperties": False, "required": ["path", "content"],
     "properties": {
        "path": {"type": "string", "description": "Workspace-relative file path."},
        "content": {"type": "string", "description": "Full file content."},
        "overwrite": {"type": "boolean", "description": "Required to replace an existing file."},
     }},
    False, write_file)

EDIT_FILE = Tool(
    "edit_file", prompts.DESC_EDIT_FILE,
    {"type": "object", "additionalProperties": False,
     "required": ["path", "old_text", "new_text"], "properties": {
        "path": {"type": "string", "description": "Workspace-relative file path."},
        "old_text": {"type": "string", "description": "Exact text to replace."},
        "new_text": {"type": "string", "description": "Replacement text."},
        "replace_all": {"type": "boolean", "description": "Replace every occurrence."},
     }},
    False, edit_file)
