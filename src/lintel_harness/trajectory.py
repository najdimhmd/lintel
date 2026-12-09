"""Run artifacts: events.jsonl (timeline), turns.jsonl (verbatim turns), result.json."""

from __future__ import annotations

import json
import os
import stat
import threading
import time
import uuid
from dataclasses import asdict, is_dataclass
from pathlib import Path
from typing import Any

from .messages import Turn


def _default(o: Any) -> Any:
    if is_dataclass(o):
        return asdict(o)
    if hasattr(o, "value"):
        return o.value
    return str(o)


def turn_record(turn: Turn) -> dict[str, Any]:
    a = turn.assistant
    return {
        "turn": turn.index,
        "event_id": turn.event_id,
        "text": a.text,
        "reasoning": a.reasoning,
        "tool_calls": [{"id": c.id, "name": c.name, "arguments": c.arguments,
                        "parse_error": c.parse_error, "raw_arguments": c.raw_arguments}
                       for c in a.tool_calls],
        "observations": [{"call_id": o.call_id, "name": o.name, "content": o.content,
                          "is_error": o.is_error, "event_id": o.event_id,
                          "permission_denied": o.permission_denied}
                         for o in turn.observations],
        "notes": list(turn.notes),
    }


def write_new(path: Path, data: bytes) -> None:
    """Write a file of our own making: a pipe or a link put at its name is removed, not used."""
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
    try:
        fd = os.open(path, flags, 0o644)
    except FileExistsError:
        path.unlink()  # the name itself, never what a link points at
        fd = os.open(path, flags, 0o644)
    try:
        left = memoryview(data)
        while left:  # a write may take only a part: the rest follows, or the file is refused
            took = os.write(fd, left)
            if took <= 0:
                raise OSError(f"could not write all of {path.name}")
            left = left[took:]
    finally:
        os.close(fd)


class RunLogger:
    def __init__(self, run_dir: Path | None, echo: bool = False):
        self.dir = run_dir
        self.echo = echo
        self.write_error: str | None = None  # first failed write; logging never stops the run
        self._lock = threading.RLock()
        self._stream = uuid.uuid4().hex
        self._seq = 0
        self.t0 = time.time()
        if self.dir is not None:
            self.dir.mkdir(parents=True, exist_ok=True)

    def _append(self, name: str, record: dict[str, Any]) -> None:
        if self.dir is None:
            return
        line = json.dumps(record, default=_default, ensure_ascii=False) + "\n"
        with self._lock:
            try:
                # never a link, and never a wait: a pipe put at the name has no reader to open for
                flags = (os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC
                         | os.O_NONBLOCK)
                with os.fdopen(os.open(self.dir / name, flags, 0o644), "a") as f:
                    if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                        raise OSError("not a regular file")
                    f.write(line)
            except OSError as e:
                self.write_error = self.write_error or f"{name}: {e}"

    def event(self, kind: str, /, **data: Any) -> None:
        with self._lock:
            self._seq += 1
            rec = {"t": round(time.time() - self.t0, 3), "type": kind, **data,
                   "id": f"{self._stream}:{self._seq}", "seq": self._seq, "time": time.time()}
            self._append("events.jsonl", rec)
        if self.echo:
            print(_format_echo(rec), flush=True)

    def turn(self, turn: Turn) -> None:
        self._append("turns.jsonl", turn_record(turn))

    def write_json(self, name: str, obj: Any) -> None:
        if self.dir is None:
            return
        tmp = self.dir / f".{name}.tmp"
        try:
            text = json.dumps(obj, default=_default, indent=2, ensure_ascii=False)
            write_new(tmp, text.encode())  # never through a link left at the temporary name
            os.replace(tmp, self.dir / name)
        except OSError as e:
            self.write_error = self.write_error or f"{name}: {e}"


def _format_echo(rec: dict[str, Any]) -> str:
    kind = rec["type"]
    if kind == "model_call":
        calls = ", ".join(rec.get("tool_calls", [])) or "final answer"
        return (f"[turn {rec.get('turn')}] {rec.get('prompt_tokens')} prompt tok -> {calls}"
                f" (${rec.get('cost_usd') or 0:.4f})")
    if kind == "context":
        rest = {k: v for k, v in rec.items() if k not in ("t", "type", "action")}
        return f"  [context] {rec.get('action')} {json.dumps(rest, default=str)}"
    if kind == "stuck":
        return f"  [stuck] {rec.get('kind')}"
    if kind == "run_end":
        cost = rec.get("cost_usd") or 0
        return f"[done] {rec.get('stop_reason')} after {rec.get('turns')} turns, ${cost:.4f}"
    return f"[{kind}]"


def load_turns(run_dir: Path) -> list[dict[str, Any]]:
    p = Path(run_dir) / "turns.jsonl"
    if not p.exists():
        return []
    out = []
    for line in p.read_text().splitlines():
        try:
            out.append(json.loads(line))
        except ValueError:
            continue  # a crash can leave the last line half-written
    return out
