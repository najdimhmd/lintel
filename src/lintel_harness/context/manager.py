"""Per-turn context management (Algorithm 1): elision (M1), recall (M2), summarization (M3)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass, field

from .. import prompts
from ..config import HarnessConfig, LimitReached, Tier
from ..messages import History, Summary, render_turn_text
from .tokens import TokenCounter

SummarizeFn = Callable[[str], str]
LogFn = Callable[..., None]


@dataclass
class ContextStats:
    elisions: int = 0
    elision_passes: int = 0
    summaries: int = 0
    summarized_turns: int = 0
    summary_failures: int = 0
    emergency_compactions: int = 0
    thinking_strips: int = 0

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class Outcome:
    tokens: int
    overflow: bool
    edited: bool = False
    actions: list[str] = field(default_factory=list)


class ContextManager:
    def __init__(self, config: HarnessConfig, counter: TokenCounter, tools_json: str,
                 summarize: SummarizeFn, log: LogFn | None = None):
        self.cfg = config
        self.counter = counter
        self.tools_json = tools_json
        self.summarize_fn = summarize
        self.log = log or (lambda *a, **k: None)
        self.stats = ContextStats()
        self._first_edit = 0

    @property
    def tier(self) -> Tier:
        return self.cfg.tier

    def tokens(self, history: History) -> int:
        return self.counter.history_tokens(history, self.tools_json)

    def raw_tokens(self, history: History) -> float:
        return self.counter.history_raw(history, self.tools_json)

    def recent_start(self, history: History) -> int:
        """Index of the first turn in the verbatim recent window."""
        turns = history.turns
        used, n = 0, 0
        for t in reversed(turns):
            tk = self.counter.turn_tokens(t)
            if n >= self.cfg.recent_min_turns and used + tk > self.cfg.recent_budget:
                break
            used += tk
            n += 1
        return len(turns) - n

    def _elide(self, history: History, end: int, min_tokens: int) -> int:
        stub_t = prompts.STUB_WITH_RECALL if self.tier.recall else prompts.STUB_NO_RECALL
        count = 0
        for t in history.turns[:end]:
            for o in t.observations:
                if o.elided or self.counter.count(o.content) < min_tokens:
                    continue
                stub = prompts.fill(stub_t, N_LINES=o.content.count("\n") + 1,
                                    N_CHARS=len(o.content), EVENT_ID=o.event_id)
                if len(stub) >= len(o.content):
                    continue
                o.original_chars = len(o.content)
                o.original_lines = o.content.count("\n") + 1
                o.content = stub
                o.elided = True
                count += 1
        if count:
            first = next(i for i, t in enumerate(history.turns[:end])
                         if any(o.elided for o in t.observations))
            self._first_edit = min(self._first_edit, first + 1)
            self.stats.elisions += count
            self.stats.elision_passes += 1
            self.log("context", action="elide", observations=count, upto_turn=end)
        return count

    def _summarize(self, history: History, end: int, target: int) -> bool:
        turns = history.turns[:end]
        if not turns:
            return False
        total = self.tokens(history)
        old_summary = self.counter.count(history.summary.wrapped) if history.summary else 0
        expected = min(self.cfg.summary_max_tokens, 1500)
        removed, n = 0, 0
        for t in turns:
            n += 1
            removed += self.counter.turn_tokens(t)
            if total - removed - old_summary + expected <= target:
                break
        selected = turns[:n]
        parts = [prompts.SUMMARIZATION_PROMPT, f"<task>\n{history.task}\n</task>"]
        if history.summary:
            parts.append(f"<previous-summary>\n{history.summary.text}\n</previous-summary>")
        transcript = "\n\n".join(render_turn_text(t) for t in selected)
        parts.append(f"<transcript>\n{transcript}\n</transcript>")
        try:
            text = self.summarize_fn("\n\n".join(parts)).strip()
        except LimitReached:
            raise  # budget and deadline stops end the run; they are not summary failures
        except Exception as e:
            self.stats.summary_failures += 1
            self.log("context", action="summarize_failed", error=str(e)[:500])
            return False
        if not text:
            self.stats.summary_failures += 1
            self.log("context", action="summarize_failed", error="empty summary")
            return False
        last = selected[-1]
        upto = max([last.event_id] + [o.event_id for o in last.observations])
        wrapper = (prompts.SUMMARY_WRAPPER_RECALL if self.tier.recall
                   else prompts.SUMMARY_WRAPPER_NO_RECALL)
        wrapped = prompts.fill(wrapper, SUMMARY=text, EVENT_ID=upto)
        history.summary = Summary(text=text, upto_event_id=upto, wrapped=wrapped)
        self._first_edit = 0
        history.turns = history.turns[n:]
        # the first-call reminder belonged to a turn that is now summarized
        history.preamble_reminder = None
        self.stats.summaries += 1
        self.stats.summarized_turns += n
        self.log("context", action="summarize", turns=n, upto_event=upto,
                 summary_chars=len(text))
        return True

    def after_turn(self, history: History) -> Outcome:
        total = self.tokens(history)
        usable = self.cfg.usable_window
        if self.tier == Tier.T0:
            return Outcome(total, total > usable)
        self._first_edit = len(history.turns)
        actions: list[str] = []
        cut = self.recent_start(history)
        if self.tier.elision:
            trigger = self.cfg.soft_limit if self.tier == Tier.T4 else self.cfg.hard_limit
            if total >= trigger and self._elide(history, cut, self.cfg.elide_min_tokens):
                actions.append("elide")
                total = self.tokens(history)
        if (self.tier.summarization and total >= self.cfg.hard_limit
                and self._summarize(history, self.recent_start(history), self.cfg.soft_limit)):
            actions.append("summarize")
            total = self.tokens(history)
        if total > usable:
            total = self._emergency(history, actions)
        edited = bool(actions)
        # thinking blocks before the first edit keep a valid prefix; later ones do not
        if edited and history.strip_thinking(self._first_edit):
            self.stats.thinking_strips += 1
            total = self.tokens(history)
        boundary = self.recent_start(history) - 1
        history.cache_turn = boundary if boundary >= 0 else None
        return Outcome(total, total > usable, edited, actions)

    def _emergency(self, history: History, actions: list[str]) -> int:
        """Widen the compactable region (down to the floor, then all but the newest turn)."""
        usable = self.cfg.usable_window
        total = self.tokens(history)
        self.stats.emergency_compactions += 1
        self.log("context", action="emergency", tokens=total, usable=usable)
        for end_of in (lambda: len(history.turns) - self.cfg.recent_min_turns,
                       lambda: len(history.turns) - 1):
            end = max(0, end_of())
            if self.tier.elision and total > usable and self._elide(history, end, 0):
                actions.append("elide_emergency")
                total = self.tokens(history)
            if (self.tier.summarization and total > usable
                    and self._summarize(history, end, self.cfg.soft_limit)):
                actions.append("summarize_emergency")
                total = self.tokens(history)
            if total <= usable:
                break
        return total
