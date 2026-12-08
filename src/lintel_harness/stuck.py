from __future__ import annotations

from dataclasses import dataclass

from . import prompts
from .config import HarnessConfig
from .messages import Observation, ToolCall


@dataclass
class StuckSignal:
    kind: str  # "remind_repeat" | "remind_fail" | "terminate"
    text: str


class StuckDetector:
    """Tracks streaks of byte-identical tool calls (same name and arguments)."""

    def __init__(self, config: HarnessConfig):
        self.cfg = config
        self.key: tuple[str, str] | None = None
        self.streak = 0
        self.fail_streak = 0
        self.reminded = False
        self.reminders = 0

    def observe(self, call: ToolCall, obs: Observation) -> StuckSignal | None:
        key = (call.name, call.canonical_args())
        if key != self.key:
            self.key, self.streak, self.fail_streak, self.reminded = key, 0, 0, False
        self.streak += 1
        if obs.is_error and not obs.permission_denied:
            self.fail_streak += 1
        else:
            self.fail_streak = 0
        if self.fail_streak >= self.cfg.stuck_terminate_after:
            return StuckSignal("terminate", f"{call.name} failed identically "
                                            f"{self.fail_streak} times in a row")
        if self.reminded:
            return None
        if self.fail_streak >= self.cfg.stuck_fail_reminder_after:
            self.reminded = True
            self.reminders += 1
            return StuckSignal("remind_fail", prompts.fill(
                prompts.STUCK_FAILING_REMINDER, TOOL=call.name, N=self.fail_streak))
        if self.streak >= self.cfg.stuck_reminder_after:
            self.reminded = True
            self.reminders += 1
            return StuckSignal("remind_repeat", prompts.fill(
                prompts.STUCK_REPEAT_REMINDER, TOOL=call.name, N=self.streak))
        return None
