"""Auxiliary component tools: update_plan (planning) and recall_event (context management)."""

from __future__ import annotations

from typing import Any

from .. import prompts
from .base import Tool, ToolContext, ToolOutput, error


def update_plan(args: dict[str, Any], ctx: ToolContext) -> ToolOutput:
    if ctx.plan is None:
        return error("Error: planning is disabled")
    msg = ctx.plan.update(args["plan"])
    return ToolOutput(f"{msg}\n{ctx.plan.render()}")


def recall_event(args: dict[str, Any], ctx: ToolContext) -> ToolOutput:
    ctx.count("recall_calls")
    if ctx.store is None:
        return error("Error: recall is not available in this configuration")
    eid = args["id"]
    rec = ctx.store.get(eid)
    if rec is None:
        return error(f"Error: event id {eid} is out of range (stored events: "
                     f"{ctx.store.id_range()})")
    return ToolOutput(ctx.store.render(rec))


UPDATE_PLAN = Tool(
    "update_plan", prompts.DESC_UPDATE_PLAN,
    {"type": "object", "additionalProperties": False, "required": ["plan"], "properties": {
        "plan": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["content", "status", "activeForm"], "properties": {
                "content": {"type": "string"},
                "status": {"type": "string", "enum": ["pending", "in_progress", "completed"]},
                "activeForm": {"type": "string"},
            }}},
    }},
    False, update_plan)

RECALL_EVENT = Tool(
    "recall_event", prompts.DESC_RECALL_EVENT,
    {"type": "object", "additionalProperties": False, "required": ["id"], "properties": {
        "id": {"type": "integer", "minimum": 0, "description": "Event id from a stub or summary."},
    }},
    True, recall_event)
