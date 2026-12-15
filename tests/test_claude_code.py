from __future__ import annotations

import json
import os
import stat
import sys
from pathlib import Path

import pytest

from lintel_harness.config import HarnessConfig, ModelConfig
from lintel_harness.messages import AssistantMessage, History, Observation, ToolCall, Turn
from lintel_harness.providers.base import ProviderError
from lintel_harness.providers.claude_code import (ClaudeCodeProvider, classify_error,
                                           render_transcript)
from lintel_harness.providers.scripted import say
from lintel_harness.tools import build_tools

FAKE = """#!{python}
import json, os, sys
log = os.environ["FAKE_CLAUDE_LOG"]
replies = json.load(open(os.environ["FAKE_CLAUDE_REPLIES"]))
calls = [json.loads(x) for x in open(log)] if os.path.exists(log) else []
open(log, "a").write(json.dumps({{"argv": sys.argv[1:], "stdin": sys.stdin.read(),
                                  "cwd": os.getcwd(),
                                  "has_key": "ANTHROPIC_API_KEY" in os.environ,
                                  "max_out": os.environ.get("CLAUDE_CODE_MAX_OUTPUT_TOKENS")}}) + "\\n")
reply = replies[min(len(calls), len(replies) - 1)]
print(json.dumps(reply) if isinstance(reply, dict) else reply)
"""


def fake_claude(tmp_path: Path, replies: list, monkeypatch) -> tuple[Path, Path]:
    binary = tmp_path / "claude"
    binary.write_text(FAKE.format(python=sys.executable))
    binary.chmod(binary.stat().st_mode | stat.S_IEXEC)
    log, rep = tmp_path / "log.jsonl", tmp_path / "replies.json"
    rep.write_text(json.dumps(replies))
    monkeypatch.setenv("FAKE_CLAUDE_LOG", str(log))
    monkeypatch.setenv("FAKE_CLAUDE_REPLIES", str(rep))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "should-not-leak")
    return binary, log


def reply(structured, cost=0.01, model="claude-haiku-5-5"):
    return {"type": "result", "subtype": "success", "is_error": False, "result": "",
            "structured_output": structured, "session_id": "s1", "terminal_reason": "completed",
            "usage": {"input_tokens": 5, "cache_creation_input_tokens": 100,
                      "cache_read_input_tokens": 400, "output_tokens": 50, "iterations": [
                          {"input_tokens": 2, "cache_read_input_tokens": 200,
                           "cache_creation_input_tokens": 50},
                          {"input_tokens": 3, "cache_read_input_tokens": 200,
                           "cache_creation_input_tokens": 50}]},
            "total_cost_usd": cost, "modelUsage": {model: {"canonicalModel": model}}}


def test_workspace_reads_quota_from_stream_without_attachments(tmp_path, monkeypatch):
    monkeypatch.setenv("LINTEL_WORKSPACE_WORKER", "1")
    quota = {"type": "rate_limit_event", "rate_limit_info": {"resetsAt": 1900000000}}
    result = reply({"thought": "done", "tool_calls": [], "final_answer": "ready"})
    stream = json.dumps(quota)+"\n"+json.dumps(result)
    binary, log = fake_claude(tmp_path, [stream], monkeypatch)
    provider = ClaudeCodeProvider(ModelConfig(provider="claude-code", model="haiku"),
                                  binary=str(binary))
    provider.complete(History(system="SYS", task="Review"), build_tools(HarnessConfig()), 1000)
    assert provider.quota_reset == 1900000000
    assert "stream-json" in json.loads(log.read_text())["argv"]


def test_complete_parses_structured_tool_calls(tmp_path, monkeypatch):
    out = {"thought": "look first", "tool_calls": [
        {"name": "read_file", "arguments": {"path": "a.py"}},
        {"name": "grep_text", "arguments": "oops"}]}
    binary, log = fake_claude(tmp_path, [reply(out)], monkeypatch)
    p = ClaudeCodeProvider(ModelConfig(provider="claude-code", model="haiku", effort="low"),
                           binary=str(binary))
    h = History(system="SYS", task="Fix it")
    h.preamble_reminder = "<system-reminder>plan</system-reminder>"
    r = p.complete(h, build_tools(HarnessConfig()), 1000)
    call = json.loads(log.read_text().splitlines()[0])
    argv = call["argv"]
    assert argv[:2] == ["-p", "--output-format"] and "--json-schema" in argv
    assert argv[argv.index("--model") + 1] == "claude-haiku-5-5"
    assert argv[argv.index("--tools") + 1] == "" and "--no-session-persistence" in argv
    assert argv[argv.index("--effort") + 1] == "low"
    system = argv[argv.index("--system-prompt") + 1]
    assert system.startswith("SYS") and "## read_file" in system and "Input schema" in system
    assert call["stdin"].startswith("<task>\nFix it\n</task>") and "plan" in call["stdin"]
    assert not call["has_key"]  # the subscription is used, not an API key
    assert Path(call["cwd"]).name.startswith("lintel-claude-code-")
    a, b = r.message.tool_calls
    assert (a.name, a.arguments, a.parse_error) == ("read_file", {"path": "a.py"}, None)
    assert b.parse_error and r.stop_reason == "tool_use" and r.message.text == "look first"
    assert (r.usage.input_tokens, r.usage.cache_write, r.usage.cache_read) == (5, 100, 400)
    assert r.model == "claude-haiku-5-5" and p.cost(r.usage, r.model) > 0
    assert r.context_tokens == 253  # the largest single request, not the sum


def test_final_answer_and_retry_without_structured_output(tmp_path, monkeypatch):
    binary, log = fake_claude(tmp_path, [reply(None), reply(
        {"thought": "done", "tool_calls": [], "final_answer": "Fixed the bug."})], monkeypatch)
    p = ClaudeCodeProvider(ModelConfig(provider="claude-code", model="sonnet"), binary=str(binary))
    r = p.complete(History("S", "T"), build_tools(HarnessConfig()), 100)
    assert r.message.text == "Fixed the bug." and r.stop_reason == "end_turn"
    assert len(log.read_text().splitlines()) == 2 and r.usage.input_tokens == 10


def test_errors(tmp_path, monkeypatch):
    err = {"type": "result", "subtype": "error_during_execution", "is_error": True,
           "result": "Claude AI usage limit reached"}
    binary, _ = fake_claude(tmp_path, [err], monkeypatch)
    p = ClaudeCodeProvider(ModelConfig(provider="claude-code", model="haiku"), binary=str(binary))
    with pytest.raises(ProviderError, match="usage limit"):
        p.complete(History("S", "T"), [], 100)
    binary, _ = fake_claude(tmp_path, ["not json"], monkeypatch)
    with pytest.raises(ProviderError):
        ClaudeCodeProvider(ModelConfig(provider="claude-code"), binary=str(binary)).complete(
            History("S", "T"), [], 100)


def test_summarize_is_plain_text(tmp_path, monkeypatch):
    binary, log = fake_claude(tmp_path, [{**reply(None), "result": "## Goal\nx"}], monkeypatch)
    p = ClaudeCodeProvider(ModelConfig(provider="claude-code"), binary=str(binary))
    text, _ = p.summarize("PROMPT", 4096)
    argv = json.loads(log.read_text())["argv"]
    assert text == "## Goal\nx" and "--json-schema" not in argv


def test_transcript_is_append_only():
    h = History("S", "T")
    t = Turn(1, 1, say("thinking", ))
    t.assistant.tool_calls = []
    h.turns.append(t)
    first = render_transcript(h)
    h.turns.append(Turn(2, 2, say("next")))
    h.turns[1].observations.append(Observation("c", "bash", "out", False, 3))
    second = render_transcript(h)
    cut = first.rindex("Return your next step")
    assert second.startswith(first[:cut])
    assert os.path.sep  # keep os imported for platforms without it


def test_native_tool_attempt_is_retried_with_a_note(tmp_path, monkeypatch):
    gave_up = {**reply({"thought": "No such tool available, stopping", "tool_calls": [],
                        "final_answer": "I cannot access tools."}), "num_turns": 5}
    ok = reply({"thought": "list", "tool_calls": [{"name": "list_files", "arguments": {}}]})
    binary, log = fake_claude(tmp_path, [gave_up, ok], monkeypatch)
    p = ClaudeCodeProvider(ModelConfig(provider="claude-code"), binary=str(binary))
    from lintel_harness import prompts

    h = History(system=prompts.tool_rules(["read_file", "bash"]), task="T")
    r = p.complete(h, build_tools(HarnessConfig()), 100)
    calls = [json.loads(x) for x in log.read_text().splitlines()]
    assert [c.name for c in r.message.tool_calls] == ["list_files"] and p.native_retries == 1
    assert "after trying to call tools directly" in calls[1]["stdin"]
    system = calls[0]["argv"][calls[0]["argv"].index("--system-prompt") + 1]
    assert "through the API's `tools` field" not in system and 'listed under "# Tools"' in system


def _calls(log: Path) -> list[dict]:
    return [json.loads(x) for x in log.read_text().splitlines()]


def test_f7_output_limit_reaches_the_cli_and_truncation_is_reported(tmp_path, monkeypatch):
    cut = reply(None)
    cut["usage"]["output_tokens"] = 16
    binary, log = fake_claude(tmp_path, [cut], monkeypatch)
    p = ClaudeCodeProvider(ModelConfig(provider="claude-code", model="haiku"), binary=str(binary))
    r = p.complete(History("S", "T"), build_tools(HarnessConfig()), 16)
    assert r.stop_reason == "max_tokens" and r.message.tool_calls == []
    assert [c["max_out"] for c in _calls(log)] == ["16"]
    p.summarize("long text", 300)
    assert _calls(log)[-1]["max_out"] == "300"


def test_f7_max_turns_stop_is_retried_and_failure_keeps_all_usage(tmp_path, monkeypatch):
    stop = reply(None)
    stop.update(subtype="error_max_turns", is_error=True)
    binary, log = fake_claude(tmp_path, [stop, stop, stop], monkeypatch)
    p = ClaudeCodeProvider(ModelConfig(provider="claude-code", model="haiku"), binary=str(binary))
    with pytest.raises(ProviderError) as e:
        p.complete(History("S", "T"), build_tools(HarnessConfig()), 1000)
    assert len(_calls(log)) == 3
    assert e.value.usage.input_tokens == 15 and e.value.usage.output_tokens == 150


def test_f7_valid_output_under_a_max_turns_stop_is_used(tmp_path, monkeypatch):
    ok = reply({"thought": "t", "tool_calls": [], "final_answer": "Done."})
    ok.update(subtype="error_max_turns", is_error=True)
    binary, _ = fake_claude(tmp_path, [ok], monkeypatch)
    p = ClaudeCodeProvider(ModelConfig(provider="claude-code", model="haiku"), binary=str(binary))
    r = p.complete(History("S", "T"), build_tools(HarnessConfig()), 1000)
    assert r.message.text == "Done." and r.raw_stop_reason == "completed"


def test_f7_cli_error_carries_the_usage_of_earlier_attempts(tmp_path, monkeypatch):
    err = {"type": "result", "subtype": "error_during_execution", "is_error": True,
           "result": "Claude AI usage limit reached",
           "usage": {"input_tokens": 7, "output_tokens": 3}}
    binary, _ = fake_claude(tmp_path, [reply(None), err], monkeypatch)
    p = ClaudeCodeProvider(ModelConfig(provider="claude-code", model="haiku"), binary=str(binary))
    with pytest.raises(ProviderError, match="usage limit") as e:
        p.complete(History("S", "T"), build_tools(HarnessConfig()), 1000)
    assert e.value.usage.input_tokens == 12 and e.value.usage.output_tokens == 53


def test_f7_backend_is_labelled_and_honours_the_deadline(tmp_path, monkeypatch):
    import subprocess
    import time

    binary, _ = fake_claude(tmp_path, [reply({"thought": "", "tool_calls": [],
                                              "final_answer": "x"})], monkeypatch)
    p = ClaudeCodeProvider(ModelConfig(provider="claude-code", model="haiku"), binary=str(binary))
    assert p.paper_equivalent is False and "not paper-equivalent" in p.describe()
    seen = {}
    real = subprocess.run

    def spy(*a, **k):
        seen["timeout"] = k.get("timeout")
        return real(*a, **k)

    monkeypatch.setattr(subprocess, "run", spy)
    p.deadline = time.monotonic() + 30
    p.complete(History("S", "T"), build_tools(HarnessConfig()), 1000)
    assert seen["timeout"] <= 30


def test_empty_structured_output_after_a_max_turns_stop_is_not_completion(tmp_path, monkeypatch):
    empty = reply({})
    empty.update(subtype="error_max_turns", is_error=True)
    binary, log = fake_claude(tmp_path, [empty, empty, empty], monkeypatch)
    p = ClaudeCodeProvider(ModelConfig(provider="claude-code", model="haiku"), binary=str(binary))
    with pytest.raises(ProviderError, match="no structured output"):
        p.complete(History("S", "T"), build_tools(HarnessConfig()), 1000)
    assert len(_calls(log)) == 3


def test_wrongly_typed_structured_output_is_not_an_answer(tmp_path, monkeypatch):
    bad = reply({"final_answer": {"invalid": "value"}})
    bad.update(subtype="error_max_turns", is_error=True)
    binary, _ = fake_claude(tmp_path, [bad, bad, bad], monkeypatch)
    p = ClaudeCodeProvider(ModelConfig(provider="claude-code", model="haiku"), binary=str(binary))
    with pytest.raises(ProviderError, match="no structured output"):
        p.complete(History("S", "T"), build_tools(HarnessConfig()), 1000)


def test_failed_stop_must_carry_the_required_fields(tmp_path, monkeypatch):
    partial = reply({"final_answer": "done"})  # no thought, no tool_calls
    partial.update(subtype="error_max_turns", is_error=True)
    binary, _ = fake_claude(tmp_path, [partial, partial, partial], monkeypatch)
    p = ClaudeCodeProvider(ModelConfig(provider="claude-code", model="haiku"), binary=str(binary))
    with pytest.raises(ProviderError, match="no structured output"):
        p.complete(History("S", "T"), build_tools(HarnessConfig()), 1000)


def test_cli_timeout_marks_the_cost_incomplete(tmp_path, monkeypatch):
    import subprocess

    binary, _ = fake_claude(tmp_path, [reply(None)], monkeypatch)
    p = ClaudeCodeProvider(ModelConfig(provider="claude-code", model="haiku"), binary=str(binary))

    def timeout(*a, **k):
        raise subprocess.TimeoutExpired(cmd="claude", timeout=1)

    monkeypatch.setattr(subprocess, "run", timeout)
    with pytest.raises(ProviderError) as e:
        p.complete(History("S", "T"), build_tools(HarnessConfig()), 100)
    assert e.value.incomplete


def test_unreadable_cli_output_marks_the_cost_incomplete(tmp_path, monkeypatch):
    import subprocess

    binary, _ = fake_claude(tmp_path, [reply(None)], monkeypatch)
    p = ClaudeCodeProvider(ModelConfig(provider="claude-code", model="haiku"), binary=str(binary))
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(
        a[0], 1, stdout="not json", stderr="boom"))
    with pytest.raises(ProviderError) as e:
        p.complete(History("S", "T"), build_tools(HarnessConfig()), 100)
    assert e.value.incomplete


def test_non_object_cli_output_marks_the_cost_incomplete(tmp_path, monkeypatch):
    import subprocess

    binary, _ = fake_claude(tmp_path, [reply(None)], monkeypatch)
    p = ClaudeCodeProvider(ModelConfig(provider="claude-code", model="haiku"), binary=str(binary))
    monkeypatch.setattr(subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(
        a[0], 0, stdout="[]", stderr=""))
    with pytest.raises(ProviderError) as e:
        p.complete(History("S", "T"), build_tools(HarnessConfig()), 100)
    assert e.value.incomplete


def test_retries_ask_the_outside_budget_first_and_keep_billed_usage(tmp_path, monkeypatch):
    from lintel_harness.config import LimitReached

    binary, _ = fake_claude(tmp_path, [reply(None), reply({"thought": "t", "tool_calls": [],
                                                           "final_answer": "done"})], monkeypatch)
    p = ClaudeCodeProvider(ModelConfig(provider="claude-code", model="haiku"), binary=str(binary))
    seen = []

    def stop(usage):
        seen.append(usage)
        return LimitReached("suite_budget", "suite over budget")

    p.stop_check = stop
    with pytest.raises(LimitReached) as e:
        p.complete(History("S", "T"), build_tools(HarnessConfig()), 100000)
    assert e.value.reason == "suite_budget" and not e.value.in_flight
    assert e.value.usage is not None and e.value.usage.input_tokens > 0
    assert p.calls == 1 and seen[0].input_tokens > 0  # the guard counts the try so far


def test_a_reply_without_usage_is_not_free(tmp_path, monkeypatch):
    out = reply({"thought": "t", "tool_calls": [], "final_answer": "done"})
    del out["usage"]
    binary, _ = fake_claude(tmp_path, [out], monkeypatch)
    p = ClaudeCodeProvider(ModelConfig(provider="claude-code", model="haiku"), binary=str(binary))
    p.complete(History("S", "T"), build_tools(HarnessConfig()), 100000)
    assert p.lost_charges


@pytest.mark.parametrize("usage", [{}, {"input_tokens": None, "output_tokens": 3},
                                   {"input_tokens": 5, "output_tokens": True}])
def test_unusable_usage_counters_leave_the_cost_open(tmp_path, monkeypatch, usage):
    out = reply({"thought": "t", "tool_calls": [], "final_answer": "done"})
    out["usage"] = usage
    binary, _ = fake_claude(tmp_path, [out], monkeypatch)
    p = ClaudeCodeProvider(ModelConfig(provider="claude-code", model="haiku"), binary=str(binary))
    p.complete(History("S", "T"), build_tools(HarnessConfig()), 100000)
    assert p.lost_charges


def test_a_two_model_reply_is_priced_per_model():
    from lintel_harness.providers.claude_code import ClaudeCodeProvider as C

    data = {"usage": {"input_tokens": 2000, "output_tokens": 0},
            "modelUsage": {"claude-fable-5-1": {"inputTokens": 1000, "outputTokens": 0},
                           "claude-sonnet-5-5": {"inputTokens": 1000, "outputTokens": 0}}}
    u = C._usage(data)
    assert sorted(p.model for p in u.parts) == ["claude-fable-5-1", "claude-sonnet-5-5"]


def test_per_model_attribution_must_reconcile_and_keep_tiers():
    from lintel_harness.providers.claude_code import ClaudeCodeProvider as C
    from lintel_harness.providers.pricing import CLAUDE

    empty = {"usage": {"input_tokens": 2000, "output_tokens": 0},
             "modelUsage": {"claude-fable-5-1": {}, "claude-sonnet-5-5": {}}}
    u, ok = C._account(empty)
    sonnet_rate = CLAUDE["claude-sonnet-5-5"].input
    assert not ok and abs(u.parts[0].price.cost(2000, 0) - 2000 * sonnet_rate / 1e6) < 1e-12
    big = {"usage": {"input_tokens": 121000, "output_tokens": 0},
           "modelUsage": {"claude-haiku-5-5": {"inputTokens": 120000, "outputTokens": 0},
                          "claude-sonnet-5-5": {"inputTokens": 1000, "outputTokens": 0}}}
    u, ok = C._account(big)
    assert not ok  # summed haiku requests cross its long-prompt tier
    haiku = [p for p in u.parts if p.model == "claude-haiku-5-5"]
    assert all(p.prompt_tokens <= CLAUDE["claude-haiku-5-5"].long_threshold for p in haiku)
    negative = {"usage": {"input_tokens": 1000, "output_tokens": 0,
                          "cache_read_input_tokens": -20000}}
    u, ok = C._account(negative)
    assert not ok and u.cache_read == 0


def test_retry_guard_counts_a_known_subtotal_and_unknown_prices(tmp_path):
    from lintel_harness.agent import Agent
    from lintel_harness.config import LimitReached
    from lintel_harness.environments import LocalEnvironment
    from lintel_harness.providers.pricing import CLAUDE
    from lintel_harness.providers.scripted import ScriptedProvider
    from lintel_harness.providers.base import Usage

    p = ScriptedProvider([], price=CLAUDE["claude-sonnet-5-5"], model="claude-sonnet-5-5")
    a = Agent(p, LocalEnvironment(str(tmp_path)), HarnessConfig(max_cost_usd=10.0))
    u = Usage()
    u.add(Usage(1000, 0, model="claude-sonnet-5-5"))
    u.add(Usage(1000, 0, model="mystery-model"))
    stop = a._provider_stop(u)
    assert isinstance(stop, LimitReached) and stop.reason == "budget"  # unknown price: stop


def test_usage_breakdowns_are_trusted_only_when_consistent():
    from lintel_harness.providers.claude_code import ClaudeCodeProvider as C
    from lintel_harness.providers.pricing import CLAUDE

    haiku = CLAUDE["claude-haiku-5-5"]
    over = {"usage": {"input_tokens": 150000, "output_tokens": 0, "iterations": [
        {"input_tokens": 90000, "output_tokens": 0}, {"input_tokens": 90000, "output_tokens": 0}]}}
    assert not C._account(over, "claude-haiku-5-5")[1]  # claims more than the aggregate
    small = {"usage": {"input_tokens": 100, "output_tokens": 0, "iterations": [
        {"input_tokens": 80, "output_tokens": 0}, {"input_tokens": 80, "output_tokens": 0}]}}
    assert C._account(small, "claude-haiku-5-5")[1]  # under the tier the aggregate is the bill
    two_models = {"usage": {"input_tokens": 100, "output_tokens": 0},
                  "modelUsage": {"claude-haiku-5-5": {"inputTokens": 200, "outputTokens": 0},
                                 "claude-sonnet-5-5": {"inputTokens": 0, "outputTokens": 0}}}
    assert not C._account(two_models, "claude-haiku-5-5")[1]
    grown = {"usage": {"input_tokens": 150000, "output_tokens": 10, "iterations": [
        {"input_tokens": 60000}]}, "num_turns": 3}
    u, ok = C._account(grown, "claude-haiku-5-5")
    assert ok and abs(sum(haiku.cost(p.input_tokens, p.output_tokens) for p in u.parts)
                      - haiku.cost(150000, 10) / 5) < 1e-12  # all requests were lower tier
    bad = {"usage": {"input_tokens": 240000, "output_tokens": 0, "iterations": [
        {"input_tokens": -1}]}, "num_turns": 2}
    assert not C._account(bad, "claude-haiku-5-5")[1]  # an unusable size proves nothing
    one = {"usage": {"input_tokens": 120000, "output_tokens": 0}, "num_turns": 1}
    u, ok = C._account(one, "claude-haiku-5-5")
    assert ok and not u.parts  # a single request really was long-tier
    unknown = {"usage": {"input_tokens": 120000, "output_tokens": 0}, "num_turns": 2}
    u, ok = C._account(unknown, "claude-haiku-5-5")
    floor = sum(haiku.cost(p.input_tokens, p.output_tokens) for p in u.parts)
    assert not ok and abs(floor - haiku.cost(120000, 0) / 5) < 1e-12  # a lower bound


def test_floor_never_makes_a_piece_above_the_tier():
    from lintel_harness.providers.base import Usage
    from lintel_harness.providers.claude_code import ClaudeCodeProvider as C

    pieces = C._floor(Usage(66667, 5, 66667, 66665), 100000)
    assert all(p.prompt_tokens <= 100000 for p in pieces)
    assert sum(p.prompt_tokens for p in pieces) == 199999 and sum(
        p.output_tokens for p in pieces) == 5


def test_explicit_flat_prices_have_no_tier_to_doubt(tmp_path, monkeypatch):
    from lintel_harness.providers.claude_code import ClaudeCodeProvider as C
    from lintel_harness.providers.pricing import Price

    flat = Price(0.10, 0.50, 0.10, 0.10)
    data = {"usage": {"input_tokens": 120000, "output_tokens": 0}, "num_turns": 2}
    assert C._account(data, "claude-haiku-5-5", lambda m: flat)[1]


def test_one_hour_cache_writes_match_claude_codes_own_total():
    from lintel_harness.providers.claude_code import ClaudeCodeProvider as C
    from lintel_harness.providers.pricing import CLAUDE
    from lintel_harness.providers.scripted import ScriptedProvider

    data = {"usage": {"input_tokens": 4, "output_tokens": 1076, "cache_read_input_tokens": 8763,
                      "cache_creation_input_tokens": 8270,
                      "cache_creation": {"ephemeral_5m_input_tokens": 0,
                                         "ephemeral_1h_input_tokens": 8270}},
            "num_turns": 4, "total_cost_usd": 0.00228003,
            "modelUsage": {"claude-haiku-5-5": {}}}
    p = ScriptedProvider([], price=CLAUDE["claude-haiku-5-5"], model="claude-haiku-5-5")
    u, ok = C._account(data, "claude-haiku-5-5", p._price_for)
    assert ok and abs(p.cost(u) - 0.00228003) < 1e-9  # a real call, logged live


def test_partial_listings_prove_nothing_beyond_what_they_cover():
    from lintel_harness.providers.claude_code import ClaudeCodeProvider as C

    data = {"usage": {"input_tokens": 210000, "output_tokens": 0,
                      "iterations": [{"input_tokens": 10000}]}, "num_turns": 2}
    assert not C._account(data, "claude-haiku-5-5")[1]  # 200k unlisted could be one request


def test_lower_bounds_use_each_categorys_lowest_rate_and_unknowns_give_zero():
    from lintel_harness.providers.claude_code import ClaudeCodeProvider as C

    data = {"usage": {"input_tokens": 0, "output_tokens": 0,
                      "cache_read_input_tokens": 1_000_000},
            "modelUsage": {"claude-sonnet-4-6": {}, "claude-opus-5-5": {}}}
    u, ok = C._account(data, "claude-opus-5-5")
    assert not ok and u.parts[0].price.cost(0, 0, 1_000_000) <= 0.2000001
    data["modelUsage"] = {"claude-sonnet-4-6": {}, "mystery-model": {}}
    u, _ = C._account(data, "claude-opus-5-5")
    assert u.parts[0].price.cost(0, 0, 1_000_000) == 0.0


def test_each_attempt_keeps_its_own_model_through_retries():
    from lintel_harness.providers.base import Usage
    from lintel_harness.providers.claude_code import ClaudeCodeProvider as C
    from lintel_harness.providers.pricing import CLAUDE
    from lintel_harness.providers.scripted import ScriptedProvider

    first = C._usage({"usage": {"input_tokens": 1000, "output_tokens": 0}}, "claude-opus-5-5")
    second = C._usage({"usage": {"input_tokens": 1000, "output_tokens": 0},
                       "modelUsage": {"claude-haiku-4-5": {}}}, "claude-opus-5-5")
    both = Usage()
    both.add(first)
    both.add(second)
    p = ScriptedProvider([], price=CLAUDE["claude-opus-5-5"], model="claude-opus-5-5")
    assert abs(p.cost(both, served_by="claude-haiku-4-5") - 0.005) < 1e-12


def test_a_breakdown_must_also_conserve_one_hour_writes():
    from lintel_harness.providers.claude_code import ClaudeCodeProvider as C
    from lintel_harness.providers.pricing import CLAUDE
    from lintel_harness.providers.scripted import ScriptedProvider

    data = {"usage": {"input_tokens": 0, "output_tokens": 0, "cache_creation_input_tokens": 120000,
                      "cache_creation": {"ephemeral_1h_input_tokens": 120000},
                      "iterations": [{"input_tokens": 0, "output_tokens": 0,
                                      "cache_creation_input_tokens": 60000}] * 2},
            "num_turns": 2}
    p = ScriptedProvider([], price=CLAUDE["claude-haiku-5-5"], model="claude-haiku-5-5")
    u, ok = C._account(data, "claude-haiku-5-5", p._price_for)
    assert abs(p.cost(u) - 0.024) < 1e-12 and ok  # all under the tier, priced at the 1h rate


STEP = {"thought": "look", "tool_calls": [{"name": "read_file", "arguments": {"path": "a.py"}}]}
OPUS_FLAG = ("API Error: Opus 5.5's safeguards flagged this message "
             "(https://www.anthropic.com/legal/aup). This sometimes happens with safe, normal "
             "conversations.\n\nDetails: `[reasoning_extraction]`")


def failed(message, status=None):
    return {**reply(None), "is_error": True, "subtype": "success", "result": message,
            "api_error_status": status}


def _turn(h, n, text="look", result="print(1)"):
    c = ToolCall(f"call_{n}", "read_file", {"path": "a.py"})
    t = Turn(n, h.new_event_id(), AssistantMessage(text=text, tool_calls=[c]))
    t.observations.append(Observation(c.id, "read_file", result, False, h.new_event_id()))
    h.turns.append(t)
    return t


def _session_provider(tmp_path, monkeypatch, replies, **extra):
    binary, log = fake_claude(tmp_path, replies, monkeypatch)
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "cfg"))
    p = ClaudeCodeProvider(ModelConfig(provider="claude-code", model="haiku",
                                       extra={"sessions": True, **extra}), binary=str(binary))
    return p, log


@pytest.mark.parametrize("message,status,kind", [
    (OPUS_FLAG, None, "flagged"),
    ("API Error: Haiku 5.5 can't help with this. Start a new session to continue.\n\n"
     "Learn more: https://www.anthropic.com/legal/aup\n\nDetails: `[bio]`", None, "flagged"),
    ("You've hit your limit · resets 3pm", 429, "usage_limit"),
    ("Claude AI usage limit reached|1764430000", None, "usage_limit"),
    ("API Error: 529 Overloaded", 529, "transient"),
    ("API Error: Connection error.", None, "transient"),
    ("API Error: Can't reach the API server — check your internet or DNS (ENOTFOUND)", None,
     "transient"),
    ("Prompt is too long", 400, "context_overflow"),
    ("Invalid API key · Please run /login", 401, "fatal"),
])
def test_cli_errors_are_told_apart(message, status, kind):
    assert classify_error(message, status) == kind


def test_a_session_sends_only_what_is_new_and_restarts_when_history_is_edited(tmp_path,
                                                                             monkeypatch):
    p, log = _session_provider(tmp_path, monkeypatch, [reply(STEP)])
    h = History(system="SYS", task="Fix it")
    p.complete(h, [], 1000)
    _turn(h, 1, result="A" * 50)
    h.set_latest_reminder("<system-reminder>plan v2</system-reminder>")
    p.complete(h, [], 1000)
    _turn(h, 2, result="B" * 50)
    p.complete(h, [], 1000)
    h.turns[0].observations[0].content = "[elided]"  # the harness edits an old observation
    p.complete(h, [], 1000)
    first, second, third, fourth = _calls(log)
    sid = first["argv"][first["argv"].index("--session-id") + 1]
    assert "--no-session-persistence" not in first["argv"]
    assert first["stdin"].startswith("<task>\nFix it\n</task>")
    assert second["argv"][second["argv"].index("--resume") + 1] == sid
    assert "<task>" not in second["stdin"] and "A" * 50 in second["stdin"]
    assert '<your_call id="call_1" name="read_file">{"path": "a.py"}</your_call>' \
        in second["stdin"]
    assert "<thought>" not in second["stdin"]  # the session already holds the step itself
    assert second["stdin"].endswith("plan v2</system-reminder>\n\n"
                                    "Return your next step as structured output.")
    assert third["argv"][third["argv"].index("--resume") + 1] == sid
    assert "B" * 50 in third["stdin"] and "A" * 50 not in third["stdin"]
    new = fourth["argv"][fourth["argv"].index("--session-id") + 1]
    assert new != sid and fourth["stdin"].startswith("<task>") and "[elided]" in fourth["stdin"]
    assert p.session_starts == 2


def test_long_arguments_are_only_previewed_in_a_session_step(tmp_path, monkeypatch):
    p, log = _session_provider(tmp_path, monkeypatch, [reply(STEP)])
    h = History(system="SYS", task="T")
    p.complete(h, [], 1000)
    c = ToolCall("call_9", "write_file", {"path": "big.py", "content": "x = 1\n" * 400})
    t = Turn(1, h.new_event_id(), AssistantMessage(text="write", tool_calls=[c]))
    t.observations.append(Observation(c.id, "write_file", "wrote big.py", False,
                                      h.new_event_id()))
    h.turns.append(t)
    p.complete(h, [], 1000)
    sent = _calls(log)[1]["stdin"]
    assert len(sent) < 600 and "wrote big.py" in sent and "big.py" in sent


def test_a_flagged_step_is_retried_then_handed_to_the_fallback_model(tmp_path, monkeypatch):
    ok = reply(STEP, model="claude-sonnet-5-5")
    p, log = _session_provider(tmp_path, monkeypatch, [failed(OPUS_FLAG), failed(OPUS_FLAG), ok],
                               fallback_model="auto")
    r = p.complete(History("S", "T"), [], 1000)
    calls = _calls(log)
    models = [c["argv"][c["argv"].index("--model") + 1] for c in calls]
    assert models == ["claude-haiku-5-5", "claude-haiku-5-5", "claude-sonnet-5-5"]
    ids = [c["argv"][c["argv"].index("--session-id") + 1] for c in calls]
    assert len(set(ids)) == 3  # a flagged session is never continued
    assert r.model == "claude-sonnet-5-5" and len(r.retries) == 2
    assert "retried on claude-sonnet-5-5" in r.retries[1]
    assert r.usage.input_tokens == 15 and [u.model for u in r.usage.requests()] == [
        "claude-haiku-5-5", "claude-haiku-5-5", "claude-sonnet-5-5"]
    assert [c.name for c in r.message.tool_calls] == ["read_file"]


def test_without_a_fallback_a_step_flagged_twice_fails_as_flagged(tmp_path, monkeypatch):
    binary, log = fake_claude(tmp_path, [failed(OPUS_FLAG)], monkeypatch)
    p = ClaudeCodeProvider(ModelConfig(provider="claude-code", model="haiku"),
                           binary=str(binary))
    with pytest.raises(ProviderError) as e:
        p.complete(History("S", "T"), [], 1000)
    assert e.value.kind == "flagged" and len(_calls(log)) == 2
    assert e.value.usage.input_tokens == 10  # both tries were billed


def test_transient_errors_back_off_and_retry(tmp_path, monkeypatch):
    import time
    from types import SimpleNamespace

    # Subprocess polling also sleeps. Only intercept the provider's clock.
    waits = []
    clock = SimpleNamespace(monotonic=time.monotonic, sleep=waits.append)
    monkeypatch.setattr("lintel_harness.providers.base.time", clock)
    binary, log = fake_claude(tmp_path, [failed("API Error: 529 Overloaded", 529),
                                         failed("API Error: Connection error."), reply(STEP)],
                              monkeypatch)
    p = ClaudeCodeProvider(ModelConfig(provider="claude-code", model="haiku"),
                           binary=str(binary))
    r = p.complete(History("S", "T"), [], 1000)
    assert len(_calls(log)) == 3 and waits == [0.5, 1.0] and len(r.retries) == 2
    assert r.stop_reason == "tool_use"


def test_a_usage_limit_is_not_retried(tmp_path, monkeypatch):
    binary, log = fake_claude(tmp_path, [failed("You've hit your limit · resets 3pm", 429)],
                              monkeypatch)
    p = ClaudeCodeProvider(ModelConfig(provider="claude-code", model="haiku"),
                           binary=str(binary))
    with pytest.raises(ProviderError) as e:
        p.complete(History("S", "T"), [], 1000)
    assert e.value.kind == "usage_limit" and len(_calls(log)) == 1


def test_a_resumed_session_is_billed_per_call_not_per_session(tmp_path, monkeypatch):
    def cumulative(total_read, cost):
        r = reply(STEP, cost=cost)
        r["modelUsage"] = {"claude-haiku-5-5": {
            "canonicalModel": "claude-haiku-5-5", "inputTokens": 5, "outputTokens": 50,
            "cacheReadInputTokens": total_read, "cacheCreationInputTokens": 100}}
        return r

    p, _ = _session_provider(tmp_path, monkeypatch, [cumulative(400, 0.01),
                                                     cumulative(800, 0.025)])
    h = History("S", "T")
    p.complete(h, [], 1000)
    _turn(h, 1)
    seen = {}
    real = p._account

    def spy(data, requested=None, price_for=None):
        seen.update(cost=data.get("total_cost_usd"), mu=data.get("modelUsage"))
        return real(data, requested, price_for)

    monkeypatch.setattr(p, "_account", spy)
    r = p.complete(h, [], 1000)
    assert seen["cost"] == pytest.approx(0.015)
    assert seen["mu"]["claude-haiku-5-5"]["cacheReadInputTokens"] == 400
    assert (r.usage.cache_read, r.usage.cache_write) == (400, 100)  # this call's own usage


def test_a_nudge_inside_a_session_does_not_resend_the_transcript(tmp_path, monkeypatch):
    gave_up = {**reply({"thought": "No such tool available", "tool_calls": [],
                        "final_answer": "I cannot access tools."}), "num_turns": 5}
    p, log = _session_provider(tmp_path, monkeypatch, [gave_up, reply(STEP)])
    r = p.complete(History("S", "A long task " * 50), [], 1000)
    second = _calls(log)[1]
    assert "--resume" in second["argv"] and "A long task" not in second["stdin"]
    assert "after trying to call tools directly" in second["stdin"]
    assert r.retries == ["tried to call tools natively; asked again"]


def test_closing_removes_the_session_file(tmp_path, monkeypatch):
    p, log = _session_provider(tmp_path, monkeypatch, [reply(STEP)])
    p.complete(History("S", "T"), [], 1000)
    sid = _calls(log)[0]["argv"][_calls(log)[0]["argv"].index("--session-id") + 1]
    folder = tmp_path / "cfg" / "projects" / "-tmp-x"
    folder.mkdir(parents=True)
    (folder / f"{sid}.jsonl").write_text("{}")
    (folder / "other.jsonl").write_text("{}")
    p.close()
    assert not (folder / f"{sid}.jsonl").exists() and (folder / "other.jsonl").exists()
    assert p._sid is None
