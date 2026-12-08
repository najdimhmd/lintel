from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

import jsonschema

from ..workspace import PermissionDenied, ToolError

if TYPE_CHECKING:
    from ..config import HarnessConfig
    from ..context.store import EventStore
    from ..environments.base import Environment
    from ..permissions import PermissionManager
    from ..planning import PlanState
    from ..workspace import Workspace


@dataclass
class ToolOutput:
    content: str
    is_error: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass
class ToolContext:
    workspace: Workspace
    config: HarnessConfig
    permissions: PermissionManager
    plan: PlanState | None = None
    store: EventStore | None = None
    stats: dict[str, int] = field(default_factory=dict)
    deadline: float | None = None  # time.monotonic() value at which the run must stop
    turn: int | None = None  # the agent step whose tool calls are running; None outside a loop
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def remaining(self, wanted: float) -> float:
        """wanted seconds, cut to what is left before the deadline (0 once it has passed)."""
        if self.deadline is None:
            return wanted
        return max(0.0, min(wanted, self.deadline - time.monotonic()))

    def count(self, key: str) -> None:
        with self._lock:
            self.stats[key] = self.stats.get(key, 0) + 1

    @property
    def env(self) -> Environment:
        return self.workspace.env


Handler = Callable[[dict[str, Any], ToolContext], ToolOutput]


@dataclass
class Tool:
    name: str
    description: str
    input_schema: dict[str, Any]
    read_only: bool
    handler: Handler

    def spec(self) -> dict[str, Any]:
        return {"name": self.name, "description": self.description,
                "input_schema": self.input_schema}


def error(message: str, **metadata: Any) -> ToolOutput:
    return ToolOutput(message, True, metadata)


def validate(tool: Tool, args: Any) -> str | None:
    if not isinstance(args, dict):
        return f"arguments must be a JSON object, got {type(args).__name__}"
    try:
        jsonschema.validate(args, tool.input_schema)
    except jsonschema.ValidationError as e:
        where = "/".join(str(p) for p in e.absolute_path)
        return f"{where + ': ' if where else ''}{e.message}"
    return None


def run_tool(tool: Tool | None, name: str, args: Any, parse_error: str | None,
             raw: str | None, ctx: ToolContext, available: list[str]) -> ToolOutput:
    if parse_error is not None:
        return error(json.dumps({"INVALID_JSON": raw if raw is not None else parse_error}))
    if tool is None:
        return error(f"Unknown tool '{name}'. Available tools: {', '.join(available)}.")
    problem = validate(tool, args)
    if problem:
        return error(f"Invalid arguments for {name}: {problem}")
    try:
        return tool.handler(args, ctx)
    except PermissionDenied as e:
        return error(f"Error: {e}", permission_denied=True)
    except ToolError as e:
        return error(f"Error: {e}")
    except Exception as e:  # tool failures never crash the loop
        return error(f"Internal error in {name}: {type(e).__name__}: {e}")


def truncate(content: str, limit: int) -> tuple[str, bool]:
    if len(content) <= limit:
        return content, False
    note = (f"\n\n[output truncated: showing the first {{n}} of {len(content)} characters; "
            "narrow the request (offset/limit, head/tail, a more specific pattern) to see more]")
    keep = limit - len(note.format(n=limit))  # the notice fits inside the limit too
    if keep <= 0:
        return content[:limit], True  # too small a limit for any notice
    return content[:keep] + note.format(n=keep), True
