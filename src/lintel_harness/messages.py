"""Provider-neutral conversation history: preamble, running summary, and turns."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict[str, Any]
    # set when the model's arguments could not be parsed or validated
    parse_error: str | None = None
    raw_arguments: str | None = None

    def canonical_args(self) -> str:
        if self.parse_error is not None:
            return self.raw_arguments or ""
        return json.dumps(self.arguments, sort_keys=True, ensure_ascii=False)


@dataclass
class AssistantMessage:
    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    reasoning: str = ""
    # verbatim provider content blocks (Anthropic) replayed on later requests
    provider_blocks: list[dict] | None = None
    # tokens the replayed thinking blocks add to later prompts (estimated from output usage)
    thinking_tokens: int = 0

    def has_thinking(self) -> bool:
        return any(b.get("type") in ("thinking", "redacted_thinking")
                   for b in self.provider_blocks or [])

    def strip_thinking(self) -> bool:
        self.thinking_tokens = 0
        if not self.provider_blocks:
            return False
        kept = [b for b in self.provider_blocks
                if b.get("type") not in ("thinking", "redacted_thinking")]
        changed = len(kept) != len(self.provider_blocks)
        if not any(b.get("type") in ("text", "tool_use") for b in kept):
            kept.insert(0, {"type": "text", "text": self.text or "(continuing)"})
        self.provider_blocks = kept
        return changed


@dataclass
class Observation:
    call_id: str
    name: str
    content: str
    is_error: bool
    event_id: int
    elided: bool = False
    original_chars: int = 0
    original_lines: int = 0
    permission_denied: bool = False


@dataclass
class Turn:
    index: int
    event_id: int
    assistant: AssistantMessage
    observations: list[Observation] = field(default_factory=list)
    # persistent one-time notes appended after the observations (stuck-detection, truncation)
    notes: list[str] = field(default_factory=list)
    # copy of the per-call reminder sent right after this turn (planning)
    reminder: str | None = None


@dataclass
class Summary:
    text: str
    upto_event_id: int
    wrapped: str


@dataclass
class History:
    system: str
    task: str
    turns: list[Turn] = field(default_factory=list)
    summary: Summary | None = None
    # copy of the per-call reminder sent before the first turn
    preamble_reminder: str | None = None
    # turn whose tool results carry an extra cache breakpoint (end of the compactable region)
    cache_turn: int | None = None
    next_event_id: int = 1
    attachments: list[dict] = field(default_factory=list)

    def new_event_id(self) -> int:
        eid = self.next_event_id
        self.next_event_id += 1
        return eid

    def latest_reminder(self) -> str | None:
        if self.turns:
            return self.turns[-1].reminder
        return self.preamble_reminder

    def set_latest_reminder(self, text: str | None) -> None:
        if self.turns:
            self.turns[-1].reminder = text
        else:
            self.preamble_reminder = text

    def strip_thinking(self, start: int = 0) -> bool:
        """Drop thinking from turns[start:], whose blocks are bound to a prefix that changed."""
        changed = False
        for t in self.turns[start:]:
            changed |= t.assistant.strip_thinking()
        return changed


def render_assistant_text(msg: AssistantMessage) -> str:
    parts = []
    if msg.text:
        parts.append(msg.text)
    for c in msg.tool_calls:
        args = c.raw_arguments if c.parse_error else json.dumps(c.arguments, ensure_ascii=False)
        parts.append(f"[tool call] {c.name}({args})")
    return "\n".join(parts)


def render_turn_text(turn: Turn) -> str:
    """Plain-text rendering used for summarization input and judge transcripts."""
    lines = [f"[event {turn.event_id}] assistant:", render_assistant_text(turn.assistant)]
    for o in turn.observations:
        status = "ERROR" if o.is_error else "ok"
        lines.append(f"[event {o.event_id}] tool result ({o.name}, {status}):")
        lines.append(o.content)
    for n in turn.notes:
        lines.append(f"[harness note] {n}")
    return "\n".join(lines)
