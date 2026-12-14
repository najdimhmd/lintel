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
    """Track repeated calls and short cycles of identical errors."""

    def __init__(self, config: HarnessConfig):
        self.cfg = config
        self.key: tuple[str, str] | None = None
        self.streak = 0
        self.fail_streak = 0
        self.reminded = False
        self.reminders = 0
        self.errors: list[int] = []

    def _cycle(self, key: tuple[str, str], obs: Observation) -> StuckSignal | None:
        if not obs.is_error or obs.permission_denied:
            self.errors.clear()
            return None
        self.errors.append(hash((key, obs.content)))
        limit = max(12, self.cfg.stuck_terminate_after)
        del self.errors[:-limit]
        for size in range(2, 5):
            cycle = self.errors[-size:]
            if len(set(cycle)) < 2 or self.errors[-2 * size:-size] != cycle:
                continue
            if size == 4 and cycle[:2] == cycle[2:]:
                continue
            count = 2 * size
            while (count < len(self.errors)
                   and self.errors[-count - 1] == self.errors[-count - 1 + size]):
                count += 1
            if count >= max(3 * size, self.cfg.stuck_terminate_after):
                return StuckSignal("terminate", f"the same {size} failing calls repeated "
                                   f"across {count} calls without progress")
            if count == max(2 * size, self.cfg.stuck_fail_reminder_after):
                self.reminders += 1
                return StuckSignal("remind_fail", f"The same {size} errors keep recurring. "
                                   "Stop repeating that sequence. Inspect the root cause, try "
                                   "a different approach, or explain the blocker.")
        return None

    def observe(self, call: ToolCall, obs: Observation) -> StuckSignal | None:
        key = (call.name, call.canonical_args())
        cycle = self._cycle(key, obs)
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
        if cycle:
            return cycle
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
