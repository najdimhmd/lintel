"""External event store backing recall_event (M2)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any


class EventStore:
    def __init__(self, directory: Path | None = None):
        self.dir = directory
        self._mem: dict[int, dict[str, Any]] = {}
        self.write_error: str | None = None  # records stay in memory if the disk refuses them
        if self.dir is not None:
            self.dir.mkdir(parents=True, exist_ok=True)

    def put(self, event_id: int, record: dict[str, Any]) -> None:
        record = {"id": event_id, **record}
        self._mem[event_id] = record
        if self.dir is not None:
            final, tmp = self.dir / f"{event_id}.json", self.dir / f".{event_id}.json.tmp"
            try:
                tmp.write_text(json.dumps(record, ensure_ascii=False))
                os.replace(tmp, final)
            except OSError as e:
                self.write_error = self.write_error or str(e)

    def get(self, event_id: int) -> dict[str, Any] | None:
        if event_id in self._mem:
            return self._mem[event_id]
        if self.dir is not None:
            p = self.dir / f"{event_id}.json"
            if p.exists():
                return json.loads(p.read_text())
        return None

    def id_range(self) -> str:
        if not self._mem:
            return "none"
        return f"{min(self._mem)}-{max(self._mem)}"

    @staticmethod
    def render(rec: dict[str, Any]) -> str:
        if rec.get("kind") == "observation":
            status = "ERROR" if rec.get("is_error") else "ok"
            return (f"[event {rec['id']}] tool result from {rec['name']} ({status}), verbatim:\n"
                    f"{rec['content']}")
        calls = "\n".join(f"[tool call] {c['name']}({json.dumps(c['arguments'])})"
                          for c in rec.get("tool_calls", []))
        text = rec.get("text") or ""
        return f"[event {rec['id']}] assistant message, verbatim:\n{text}\n{calls}".rstrip()
