from __future__ import annotations

import math

from dataclasses import asdict, dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any


def shipped(name: str) -> Path:
    """A folder shipped with the harness: in the package in a wheel, beside `src` in a checkout."""
    here = Path(__file__).resolve()
    inside = here.parent / name
    return inside if inside.is_dir() else here.parents[2] / name


class Tier(str, Enum):
    T0 = "T0"
    T1 = "T1"
    T2 = "T2"
    T3 = "T3"
    T4 = "T4"

    @property
    def elision(self) -> bool:
        return self in (Tier.T1, Tier.T2, Tier.T4)

    @property
    def recall(self) -> bool:
        return self in (Tier.T2, Tier.T4)

    @property
    def summarization(self) -> bool:
        return self in (Tier.T3, Tier.T4)


class ActionSpace(str, Enum):
    FULL = "full"
    BASH = "bash"


class Approval(str, Enum):
    AUTO = "auto"
    INTERACTIVE = "interactive"
    DENY = "deny"


class LimitReached(Exception):
    """A run limit (budget or deadline) was hit; it must reach the agent loop, never be caught."""

    def __init__(self, reason: str, message: str):
        super().__init__(message)
        self.reason = reason  # budget | deadline | suite_budget
        self.usage: Any = None  # usage already billed before the stop, if a backend knows it
        self.in_flight = True  # False when no request was cut off


@dataclass
class HarnessConfig:
    skills: tuple[str, ...] = ()
    tier: Tier = Tier.T4
    context_window: int = 128_000
    planning: bool = True
    action_space: ActionSpace = ActionSpace.FULL
    max_steps: int = 300
    max_output_tokens: int = 16_384
    # tokens kept free for the reply; None means min(max_output_tokens, context_window // 4)
    output_reserve: int | None = None
    soft_threshold: float = 0.6
    hard_threshold: float = 0.85
    recent_window: float = 0.3
    recent_min_turns: int = 2
    # an observation is "bulky" (eligible for elision) above this many estimated tokens
    elide_min_tokens: int = 200
    summary_max_tokens: int = 4096
    tool_result_max_chars: int = 24_000
    max_parallel_reads: int = 8
    stuck_reminder_after: int = 5
    stuck_fail_reminder_after: int = 5
    stuck_terminate_after: int = 8
    max_read_bytes: int = 1_000_000
    bash_default_timeout: int = 120
    bash_max_timeout: int = 600
    diagnostics: bool = True
    approval: Approval = Approval.AUTO
    web_fetch: bool = True
    # operational limits beyond the paper: None means no limit
    max_cost_usd: float | None = None
    deadline_s: float | None = None
    max_calls_per_turn: int = 64

    def __post_init__(self) -> None:
        self.tier = Tier(self.tier)
        self.action_space = ActionSpace(self.action_space)
        self.approval = Approval(self.approval)
        if not 0 < self.soft_threshold < self.hard_threshold <= 1:
            raise ValueError("thresholds must satisfy 0 < soft < hard <= 1")
        if self.context_window < 4096:
            raise ValueError("context_window must be at least 4096 tokens")
        positive = ("max_steps", "max_output_tokens", "summary_max_tokens", "max_parallel_reads",
                    "stuck_reminder_after", "stuck_fail_reminder_after", "stuck_terminate_after",
                    "max_read_bytes", "bash_default_timeout", "bash_max_timeout",
                    "max_calls_per_turn")
        for name in positive:
            v = getattr(self, name)
            if not isinstance(v, int) or isinstance(v, bool) or v < 1:
                raise ValueError(f"{name} must be a whole number >= 1, got {v!r}")
        for name in ("context_window", "recent_min_turns", "elide_min_tokens",
                     "tool_result_max_chars"):
            v = getattr(self, name)
            if not isinstance(v, int) or isinstance(v, bool) or v < 0:
                raise ValueError(f"{name} must be a whole number >= 0, got {v!r}")
        if self.output_reserve is not None and (not isinstance(self.output_reserve, int)
                                                or isinstance(self.output_reserve, bool)):
            raise ValueError("output_reserve must be a whole number")
        for name in ("soft_threshold", "hard_threshold", "recent_window", "max_cost_usd",
                     "deadline_s"):
            v = getattr(self, name)
            if v is not None and (isinstance(v, bool) or not isinstance(v, (int, float))
                                  or not math.isfinite(v)):
                raise ValueError(f"{name} must be a finite number, got {v!r}")
        if self.tool_result_max_chars < 1000:
            raise ValueError("tool_result_max_chars must be at least 1000")
        if not 0 < self.recent_window <= 1:
            raise ValueError("recent_window must be in (0, 1]")
        if self.bash_default_timeout > self.bash_max_timeout:
            raise ValueError("bash_default_timeout must not exceed bash_max_timeout")
        if self.output_reserve is not None and not 0 <= self.output_reserve <= (
                self.context_window - 1024):
            raise ValueError("output_reserve must be >= 0 and leave at least 1024 tokens "
                             "of the window for input")
        for name in ("max_cost_usd", "deadline_s"):
            v = getattr(self, name)
            if v is not None and not v > 0:
                raise ValueError(f"{name} must be > 0 when set")

    @property
    def reserve(self) -> int:
        if self.output_reserve is not None:
            return self.output_reserve
        return min(self.max_output_tokens, self.context_window // 4)

    @property
    def usable_window(self) -> int:
        return self.context_window - self.reserve

    @property
    def soft_limit(self) -> int:
        return int(self.usable_window * self.soft_threshold)

    @property
    def hard_limit(self) -> int:
        return int(self.usable_window * self.hard_threshold)

    @property
    def recent_budget(self) -> int:
        return int(self.usable_window * self.recent_window)

    def to_dict(self) -> dict:
        d = asdict(self)
        for k, v in d.items():
            if isinstance(v, Enum):
                d[k] = v.value
        return d


@dataclass
class ModelConfig:
    provider: str = "anthropic"
    model: str = "claude-opus-5-5"
    base_url: str | None = None
    api_key_env: str | None = None
    effort: str | None = "high"
    thinking: str = "adaptive"
    thinking_display: str = "summarized"
    fallbacks: bool = True
    temperature: float | None = 0.0
    top_p: float | None = 0.95
    price_input: float | None = None
    price_output: float | None = None
    extra: dict = field(default_factory=dict)

    def __post_init__(self) -> None:
        for name in ("temperature", "top_p", "price_input", "price_output"):
            v = getattr(self, name)
            if v is not None and (isinstance(v, bool) or not isinstance(v, (int, float))
                                  or not math.isfinite(v) or v < 0):
                raise ValueError(f"{name} must be a finite number >= 0, got {v!r}")
        if (self.price_input is None) != (self.price_output is None):
            raise ValueError("give both price_input and price_output (--price-input and "
                             "--price-output), or neither")

    def to_dict(self) -> dict:
        return asdict(self)
