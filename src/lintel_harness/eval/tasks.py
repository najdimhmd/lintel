from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path

BUILTIN = Path(__file__).parent / "tasks"


@dataclass
class Task:
    id: str
    kind: str  # "swe" (repository issue) or "terminal" (end-to-end shell task)
    instruction: str
    verify: str
    path: Path
    timeout: int = 300
    gold_files: list[str] = field(default_factory=list)
    # trusted check: {"unittest": dir, "tests": n} or {"script": path}; None means exit-code only
    check: dict | None = None

    @property
    def repo(self) -> Path:
        return self.path / "repo"

    @property
    def hidden(self) -> Path:
        return self.path / "hidden"


SAFE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}")  # one folder name, never a path


def safe_id(task_id: object) -> str:
    """A task's id as it is used to name folders, or an error."""
    if not isinstance(task_id, str) or not SAFE_ID.fullmatch(task_id):
        raise ValueError(f"task id {task_id!r} is not usable: letters, digits, '.', '_' and '-' "
                         "only, starting with a letter or a digit")
    return task_id


def load_task(path: Path) -> Task:
    meta = json.loads((path / "task.json").read_text())
    safe_id(meta.get("id"))
    return Task(id=meta["id"], kind=meta["kind"], instruction=meta["instruction"],
                verify=meta["verify"], path=path, timeout=meta.get("timeout", 300),
                gold_files=meta.get("gold_files", []), check=meta.get("check"))


def load_tasks(suite: str | Path | None = None, ids: list[str] | None = None) -> list[Task]:
    root = Path(suite) if suite else BUILTIN
    tasks = [load_task(p) for p in sorted(root.iterdir()) if (p / "task.json").exists()]
    if ids:
        wanted = set(ids)
        missing = wanted - {t.id for t in tasks}
        if missing:
            raise ValueError(f"unknown task ids: {', '.join(sorted(missing))}")
        tasks = [t for t in tasks if t.id in wanted]
    return tasks
