from __future__ import annotations

import hashlib
import posixpath
import threading
from dataclasses import dataclass, field

from .environments.base import Environment


class ToolError(Exception):
    """Raised by a tool for a 'RAISES (caught by harness)' failure."""


class PermissionDenied(ToolError):
    pass


@dataclass
class FileRecord:
    sha256: str
    full_read: bool  # a read asked for every line (the paper's gate), or the agent wrote it
    # 1-based inclusive line ranges the model has actually received for this content
    seen: list[tuple[int, int]] = field(default_factory=list)
    # reads made in the current step: (first, last, step, token); they reach the model only
    # with the next call, and a read trimmed before then is dropped by its token
    pending: list[tuple[int, int, int, str]] = field(default_factory=list)
    full_pending: list[tuple[int, str]] = field(default_factory=list)  # (step, token)

    def settle(self, turn: int | None) -> None:
        """Count reads from earlier steps as delivered."""
        if turn is None:
            return
        done = [(a, b) for a, b, t, _ in self.pending if t < turn]
        if done:
            self.seen = merge_ranges(self.seen + done)
            self.pending = [p for p in self.pending if p[2] >= turn]
        if any(t < turn for t, _ in self.full_pending):
            self.full_read = True
            self.full_pending = [f for f in self.full_pending if f[0] >= turn]


def _first_unseen(seen: list[tuple[int, int]], a: int, b: int) -> tuple[int, int] | None:
    """The first stretch of lines a..b not covered by the seen ranges, or None."""
    cur = a
    for s, e in seen:
        if e < cur:
            continue
        if s > cur:
            return cur, min(b, s - 1)
        cur = e + 1
        if cur > b:
            return None
    return (cur, b) if cur <= b else None


def merge_ranges(ranges: list[tuple[int, int]]) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    for a, b in sorted(r for r in ranges if r[0] <= r[1]):
        if out and a <= out[-1][1] + 1:
            out[-1] = (out[-1][0], max(out[-1][1], b))
        else:
            out.append((a, b))
    return out


@dataclass
class Workspace:
    env: Environment
    files: dict[str, FileRecord] = field(default_factory=dict)
    changed_files: list[str] = field(default_factory=list)
    _root_real: str | None = field(default=None, repr=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    @property
    def root(self) -> str:
        return self.env.root

    @property
    def root_real(self) -> str:
        if self._root_real is None:
            self._root_real = self.env.realpath(self.root)
        return self._root_real

    def resolve(self, path: str) -> tuple[str, str]:
        """Return (absolute, workspace-relative) for a path, rejecting escapes incl. symlinks."""
        if not isinstance(path, str) or not path.strip():
            raise ToolError("path must be a non-empty string")
        p = path.strip()
        joined = posixpath.normpath(p if p.startswith("/") else posixpath.join(self.root, p))
        root_real = self.root_real
        real = self.env.realpath(joined)
        for candidate in (joined, real):
            base = self.root if candidate == joined else root_real
            if not (candidate == base or candidate.startswith(base.rstrip("/") + "/")):
                raise ToolError(f"path escapes the workspace: {path}")
        rel = posixpath.relpath(joined, self.root)
        return joined, "." if rel == "." else rel

    def resolve_exact(self, path: str) -> tuple[str, str]:
        """resolve() for a name a program will open as written: no trimming, links before `..`."""
        if not isinstance(path, str) or not path:
            raise ToolError("path must be a non-empty string")
        joined = path if path.startswith("/") else posixpath.join(self.root, path)
        plain = posixpath.normpath(joined)
        for candidate, base in ((plain, self.root), (self.env.realpath(joined), self.root_real)):
            if not (candidate == base or candidate.startswith(base.rstrip("/") + "/")):
                raise ToolError(f"path escapes the workspace: {path}")
        rel = posixpath.relpath(plain, self.root)
        return joined, "." if rel == "." else rel

    def canonical_rel(self, abs_path: str) -> str | None:
        """Workspace-relative path of what abs_path resolves to; None if it resolves outside."""
        real = self.env.realpath(abs_path)
        base = self.root_real.rstrip("/")
        if real == base:
            return "."
        return real[len(base) + 1:] if real.startswith(base + "/") else None

    def record_read(self, rel: str, data: bytes, full: bool,
                    seen: tuple[int, int] | None = None, total: int = 0,
                    turn: int | None = None, token: str = "") -> bool:
        """Record a read made in `turn`; True when every line of this content has been read."""
        digest = sha256(data)
        with self._lock:
            prev = self.files.get(rel)
            rec = prev if prev is not None and prev.sha256 == digest else FileRecord(digest, False)
            rec.settle(turn)
            if turn is None:  # outside an agent loop the caller sees the result at once
                if seen:
                    rec.seen = merge_ranges([*rec.seen, seen])
                rec.full_read = rec.full_read or full
            else:
                if seen:
                    rec.pending.append((*seen, turn, token))
                if full and not rec.full_read:  # a later partial read never undoes a full one
                    rec.full_pending.append((turn, token))
            self.files[rel] = rec
            all_ranges = merge_ranges(rec.seen + [(a, b) for a, b, _, _ in rec.pending])
            return total > 0 and all_ranges == [(1, total)]

    def drop_pending(self, rel: str, token: str) -> None:
        """A read whose output never reached the model (trimmed first) authorizes nothing."""
        with self._lock:
            rec = self.files.get(rel)
            if rec is None:
                return
            rec.pending = [p for p in rec.pending if p[3] != token]
            rec.full_pending = [f for f in rec.full_pending if f[1] != token]

    def check_writable(self, rel: str, current: bytes,
                       lines: list[tuple[int, int]] | None = None, total: int = 0,
                       turn: int | None = None) -> None:
        """The paper's gate (a full, unchanged read) plus: the lines being replaced were shown."""
        rec = self.files.get(rel)
        if rec is None:
            raise ToolError(f"{rel} has not been read in this session; call read_file on it first")
        rec.settle(turn)
        if not rec.full_read and rec.full_pending:
            raise ToolError(f"the read of {rel} in this same step has not reached you yet; "
                            "change it in your next step, after you have seen it")
        if not rec.full_read:
            raise ToolError(
                f"{rel} was only partially read; read the whole file (offset=1 with a limit "
                "covering every line) before modifying it")
        if rec.sha256 != sha256(current):
            raise ToolError(
                f"{rel} was modified externally since it was read; call read_file again")
        need = [(1, total)] if lines is None and total else lines or []
        for a, b in need:
            gap = _first_unseen(rec.seen, a, b)
            if gap is not None:
                raise ToolError(
                    f"lines {gap[0]}-{gap[1]} of {rel} were never shown to you (the output was "
                    f"cut); read them with read_file(offset={gap[0]}) before changing them")

    def record_write(self, rel: str, data: bytes, seen: list[tuple[int, int]] | None = None,
                     pending: list[tuple[int, int, int, str]] | None = None) -> None:
        """seen=None: the agent wrote all of it (write_file), so every line counts as seen."""
        with self._lock:
            if seen is None:
                text = data.decode("utf-8", errors="replace")
                n = text.count("\n") + (1 if text and not text.endswith("\n") else 0)
                seen = [(1, n)] if n else []
            # the agent knows what it wrote, so this needs no later step to be "seen"
            self.files[rel] = FileRecord(sha256(data), True, merge_ranges(seen),
                                         list(pending or []))
            if rel not in self.changed_files:
                self.changed_files.append(rel)


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()
