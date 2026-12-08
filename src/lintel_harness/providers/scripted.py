"""Deterministic provider for tests and offline dry runs."""

from __future__ import annotations

import itertools
from collections.abc import Callable
from typing import Any

from ..messages import AssistantMessage, History, ToolCall
from ..tools.base import Tool
from .base import ModelResponse, Provider, ProviderError, Usage
from .pricing import Price

Step = AssistantMessage | ModelResponse | Callable[[History, list[Tool]], Any] | Exception
_ids = itertools.count(1)


def call(name: str, **arguments: Any) -> ToolCall:
    return ToolCall(f"call_{next(_ids)}", name, arguments)


def say(text: str = "", *calls: ToolCall) -> AssistantMessage:
    return AssistantMessage(text=text, tool_calls=list(calls))


class ScriptedProvider(Provider):
    def __init__(self, script: list[Step], summary: str = "## Goal\nscripted summary",
                 price: Price | None = Price(1.0, 2.0), model: str = "scripted"):
        self.script = list(script)
        self.summary_text = summary
        self.model = model
        self.price = price
        self.requests: list[dict[str, Any]] = []
        self.summary_prompts: list[str] = []
        self.counter = None

    def complete(self, history: History, tools: list[Tool], max_tokens: int) -> ModelResponse:
        self.requests.append({"turns": len(history.turns), "tools": [t.name for t in tools],
                              "max_tokens": max_tokens, "reminder": history.latest_reminder(),
                              "summary": history.summary.text if history.summary else None})
        if not self.script:
            return ModelResponse(say("Done."), Usage(100, 10), "end_turn")
        step = self.script.pop(0)
        if isinstance(step, Exception):
            raise step
        if callable(step) and not isinstance(step, (AssistantMessage, ModelResponse)):
            step = step(history, tools)
        if isinstance(step, ModelResponse):
            return step
        if not isinstance(step, AssistantMessage):
            raise ProviderError("fatal", f"bad scripted step: {step!r}")
        # prompt tokens reported as 0 so the token counter stays uncalibrated and deterministic
        return ModelResponse(step, Usage(0, 50), "tool_use" if step.tool_calls else "end_turn")

    def summarize(self, prompt: str, max_tokens: int) -> tuple[str, Usage]:
        self.summary_prompts.append(prompt)
        return self.summary_text, Usage(len(prompt) // 4, 100)
