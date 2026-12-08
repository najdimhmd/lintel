from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from . import prompts
from .workspace import ToolError

STATUSES = ("pending", "in_progress", "completed")


@dataclass
class PlanItem:
    content: str
    status: str
    activeForm: str


@dataclass
class PlanState:
    items: list[PlanItem] = field(default_factory=list)
    created: bool = False
    updates: int = 0

    def update(self, raw: list[dict[str, Any]]) -> str:
        items = []
        for i, it in enumerate(raw, 1):
            content = str(it.get("content", "")).strip()
            status = it.get("status")
            if not content:
                raise ToolError(f"plan item {i} has empty content")
            if status not in STATUSES:
                raise ToolError(f"plan item {i} has invalid status {status!r}; use one of "
                                f"{', '.join(STATUSES)}")
            items.append(PlanItem(content, status, str(it.get("activeForm") or content)))
        active = sum(1 for it in items if it.status == "in_progress")
        self.items = items
        self.created = True
        self.updates += 1
        done = sum(1 for it in items if it.status == "completed")
        pending = len(items) - done - active
        note = (f" Note: {active} tasks are in_progress; keep exactly ONE in_progress."
                if active > 1 else "")
        return (f"Plan updated: {len(items)} tasks ({done} completed, {active} in progress, "
                f"{pending} pending).{note}")

    def render(self) -> str:
        if not self.items:
            return "(empty plan)"
        lines = []
        for i, it in enumerate(self.items, 1):
            extra = f" — {it.activeForm}" if it.status == "in_progress" else ""
            lines.append(f"{i}. [{it.status}] {it.content}{extra}")
        return "\n".join(lines)

    def reminder(self) -> str:
        if not self.created:
            return prompts.PLAN_INIT_REMINDER
        return prompts.fill(prompts.PLAN_CURRENT_REMINDER, PLAN=self.render())

    def to_list(self) -> list[dict[str, str]]:
        return [asdict(it) for it in self.items]
