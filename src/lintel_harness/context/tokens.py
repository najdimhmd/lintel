from __future__ import annotations

import json
import math

from ..messages import History, Turn


class TokenCounter:
    """Character-based estimate, recalibrated against provider-reported prompt tokens."""

    def __init__(self, chars_per_token: float = 3.6):
        self.cpt = chars_per_token
        self.factor = 1.0
        self.samples = 0

    def raw(self, text: str) -> float:
        return len(text) / self.cpt

    def scale(self, raw: float) -> int:
        return math.ceil(raw * self.factor)

    def count(self, text: str) -> int:
        return self.scale(self.raw(text))

    def calibrate(self, estimated_raw: float, actual: int) -> None:
        if estimated_raw <= 0 or actual <= 0:
            return
        ratio = min(3.0, max(0.5, actual / estimated_raw))
        self.factor = ratio if self.samples == 0 else 0.5 * self.factor + 0.5 * ratio
        self.samples += 1

    def turn_raw(self, turn: Turn) -> float:
        a = turn.assistant
        n = self.raw(a.text) + 4
        if a.thinking_tokens and a.has_thinking():
            n += a.thinking_tokens
        for c in a.tool_calls:
            n += self.raw(c.name) + self.raw(c.raw_arguments or json.dumps(c.arguments)) + 8
        for o in turn.observations:
            n += self.raw(o.content) + 8
        for note in turn.notes:
            n += self.raw(note)
        return n

    def turn_tokens(self, turn: Turn) -> int:
        return self.scale(self.turn_raw(turn))

    def history_raw(self, history: History, tools_json: str) -> float:
        n = self.raw(history.system) + self.raw(tools_json) + self.raw(history.task)
        n += 4096 * len(history.attachments)
        if history.summary:
            n += self.raw(history.summary.wrapped)
        n += sum(self.turn_raw(t) for t in history.turns)
        latest = history.latest_reminder()
        if latest:
            n += self.raw(latest)
        return n

    def history_tokens(self, history: History, tools_json: str) -> int:
        return self.scale(self.history_raw(history, tools_json))
