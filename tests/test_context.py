from __future__ import annotations

import pytest

from lintel_harness import prompts
from lintel_harness.config import HarnessConfig
from lintel_harness.context import ContextManager, TokenCounter
from lintel_harness.messages import AssistantMessage, History, Observation, ToolCall, Turn


def make_history(n_turns: int, obs_chars: int = 4000, thinking: bool = False) -> History:
    h = History(system="sys", task="fix the bug")
    h.preamble_reminder = "first reminder"
    for i in range(1, n_turns + 1):
        eid = h.new_event_id()
        blocks = None
        if thinking:
            blocks = [{"type": "thinking", "thinking": "", "signature": "s"},
                      {"type": "tool_use", "id": f"c{i}", "name": "bash", "input": {"command": "x"}}]
        a = AssistantMessage(text=f"step {i}", tool_calls=[ToolCall(f"c{i}", "bash", {"command": "x"})],
                             provider_blocks=blocks)
        t = Turn(i, eid, a)
        t.observations.append(Observation(f"c{i}", "bash", f"line\n{'x' * obs_chars}", False,
                                          h.new_event_id()))
        t.reminder = f"reminder after {i}"
        h.turns.append(t)
    return h


def manager(tier: str, window: int = 20_000, summary: str = "S", fail: bool = False,
            prompts_seen: list | None = None) -> ContextManager:
    cfg = HarnessConfig(tier=tier, context_window=window, output_reserve=0)

    def summarize(prompt: str) -> str:
        if prompts_seen is not None:
            prompts_seen.append(prompt)
        if fail:
            raise RuntimeError("model down")
        return summary

    return ContextManager(cfg, TokenCounter(chars_per_token=4.0), "[]", summarize)


def test_counter_calibration():
    c = TokenCounter(4.0)
    assert c.count("x" * 400) == 100
    c.calibrate(100.0, 150)
    assert c.count("x" * 400) == 150
    c.calibrate(100.0, 1000)  # clamped at 3x and averaged
    assert c.factor == pytest.approx(0.5 * 1.5 + 0.5 * 3.0)
    c.calibrate(0, 10)  # ignored
    assert c.samples == 2


def test_recent_window_floor_and_budget():
    m = manager("T4", window=20_000)  # recent budget = 6000 tokens; each turn ~1000 tokens
    h = make_history(10)
    start = m.recent_start(h)
    assert len(h.turns) - start == 5
    m.cfg.recent_window = 0.0001
    assert len(h.turns) - m.recent_start(h) == 2  # floored at two turns


def test_t0_overflows_without_compaction():
    m = manager("T0")
    h = make_history(25)
    out = m.after_turn(h)
    assert out.overflow and not out.edited
    assert all(not o.elided for t in h.turns for o in t.observations)


def test_t1_elides_at_hard_threshold_without_recall():
    m = manager("T1")
    h = make_history(14)  # ~14k tokens: above soft (12k), below hard (17k)
    assert not m.after_turn(h).actions
    h = make_history(19)  # above hard
    cut = m.recent_start(h)
    out = m.after_turn(h)
    assert out.actions == ["elide"] and not out.overflow
    elided = [o for t in h.turns for o in t.observations if o.elided]
    assert elided and elided[0].content.startswith(
        "[this tool output was put away to save space: 2 lines / 4005 chars.")
    assert "recall_event" not in elided[0].content
    assert "Read the file or run the command again" in elided[0].content
    assert all(not o.elided for t in h.turns[cut:] for o in t.observations)
    assert all(o.elided for t in h.turns[:cut] for o in t.observations)


def test_t2_stub_names_event_id():
    m = manager("T2")
    h = make_history(19)
    m.after_turn(h)
    o = h.turns[0].observations[0]
    assert o.elided and f"recall_event({o.event_id}) returns it as it was kept" in o.content


def test_t3_summarizes_without_elision():
    seen: list[str] = []
    m = manager("T3", summary="## Goal\nfix", prompts_seen=seen)
    h = make_history(19)
    first_obs_id = h.turns[0].observations[0].event_id
    out = m.after_turn(h)
    assert out.actions == ["summarize"]
    assert h.summary and h.summary.text == "## Goal\nfix"
    assert "recall_event" not in h.summary.wrapped
    assert h.summary.wrapped.startswith("<context-summary>\n## Goal\nfix")
    assert all(not o.elided for t in h.turns for o in t.observations)
    assert h.preamble_reminder is None
    assert m.tokens(h) <= m.cfg.soft_limit + 1500
    assert seen[0].startswith(prompts.SUMMARIZATION_PROMPT[:60])
    assert f"[event {first_obs_id}] tool result (bash, ok):" in seen[0]


def test_t4_elides_at_soft_then_summarizes_at_hard():
    m = manager("T4")
    h = make_history(14)  # between soft and hard: elision only
    out = m.after_turn(h)
    assert out.actions == ["elide"] and h.summary is None
    seen: list[str] = []
    m = manager("T4", prompts_seen=seen)
    h = make_history(110, obs_chars=600)  # outputs below the bulky size: elision can't help
    out = m.after_turn(h)
    assert "summarize" in out.actions
    assert "recall_event returns any of them as it was kept, up to event" in h.summary.wrapped
    assert f"<task>\n{h.task}\n</task>" in seen[0]  # the summarizer is told what was asked
    upto = h.summary.upto_event_id
    assert h.turns[0].event_id == upto + 1
    m2 = manager("T4", prompts_seen=seen)
    h.turns += make_history(110, obs_chars=600).turns
    m2.after_turn(h)
    assert "<previous-summary>" in seen[-1]


def test_edits_strip_thinking_only_after_first_edit():
    m = manager("T4")
    h = make_history(19, thinking=True)
    for turn in h.turns:
        turn.assistant.thinking_tokens = 500
    before = m.tokens(h)
    m.after_turn(h)
    first = next(i for i, t in enumerate(h.turns) if t.observations[0].elided)
    assert first == 0
    kept = [t.assistant.has_thinking() for t in h.turns]
    assert kept == [True] + [False] * 18  # the edited turn's own thinking precedes the edit
    assert h.turns[1].assistant.thinking_tokens == 0 and m.stats.thinking_strips == 1
    assert m.tokens(h) < before
    boundary = m.recent_start(h) - 1
    assert h.cache_turn == (boundary if boundary >= 0 else None)
    h2 = make_history(3, thinking=True)
    m.after_turn(h2)  # under every threshold: nothing edited, thinking kept
    assert all(t.assistant.has_thinking() for t in h2.turns)


def test_thinking_tokens_count_toward_prompt():
    c = TokenCounter(4.0)
    h = make_history(1, thinking=True)
    base = c.history_tokens(h, "[]")
    h.turns[0].assistant.thinking_tokens = 1000
    assert c.history_tokens(h, "[]") == base + 1000
    h.strip_thinking()
    assert c.history_tokens(h, "[]") == base


def test_emergency_prevents_overflow():
    m = manager("T1", window=8000)
    h = make_history(3, obs_chars=20_000)  # the two-turn recent window alone exceeds the window
    out = m.after_turn(h)
    assert not out.overflow
    assert "elide_emergency" in out.actions
    assert not h.turns[-1].observations[0].elided  # newest turn stays verbatim


def test_summary_failure_is_recorded_not_raised():
    m = manager("T3", fail=True)
    h = make_history(19)
    m.after_turn(h)
    assert m.stats.summary_failures >= 1 and h.summary is None
