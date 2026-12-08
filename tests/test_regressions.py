"""One test per issue found in the independent review."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from conftest import LocalShellEnvironment, make_ctx

from lintel_harness.agent import Agent
from lintel_harness.config import HarnessConfig
from lintel_harness.environments import LocalEnvironment
from lintel_harness.eval import judge
from lintel_harness.eval.report import build_report
from lintel_harness.messages import History, Observation, ToolCall, Turn
from lintel_harness.planning import PlanState
from lintel_harness.providers.pricing import lookup
from lintel_harness.providers.scripted import ScriptedProvider, call, say
from lintel_harness.stuck import StuckDetector
from lintel_harness.tools import run_tool
from lintel_harness.tools.files import WRITE_FILE
from lintel_harness.tools.search import GREP_TEXT


def test_stuck_terminates_when_failure_output_varies():
    s = StuckDetector(HarnessConfig())
    c = ToolCall("1", "bash", {"command": "pytest"})
    signals = [s.observe(c, Observation("1", "bash", f"FAILED in {i}.0{i}s", True, i))
               for i in range(8)]
    assert signals[4].kind == "remind_fail"
    assert signals[7].kind == "terminate"


def test_diagnostics_survive_result_truncation(ws: Path):
    ctx = make_ctx(LocalEnvironment(str(ws)))
    body = "x = undefined_name\n" + "\n".join(f"v{i} = {i}" for i in range(3000))
    out = run_tool(WRITE_FILE, "write_file", {"path": "big.py", "content": body}, None, None,
                   ctx, [])
    assert len(out.content) > 24_000
    assert "F821" in out.content[:2000]


def test_python_grep_does_not_follow_symlinks_out(ws: Path, tmp_path: Path):
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "creds.txt").write_text("SECRET=hunter2\n")
    os.symlink(outside / "creds.txt", ws / "notes.txt")
    (ws / "ok.txt").write_text("SECRET=fine\n")
    ctx = make_ctx(LocalEnvironment(str(ws)))
    out = run_tool(GREP_TEXT, "grep_text", {"query": "SECRET"}, None, None, ctx, []).content
    assert "hunter2" not in out and "ok.txt:1:SECRET=fine" in out


def test_container_grep_reports_regex_errors(ws: Path):
    ctx = make_ctx(LocalShellEnvironment(str(ws.resolve())))
    (ws / "a.txt").write_text("foo(bar)\n")
    out = run_tool(GREP_TEXT, "grep_text", {"query": "foo(?=\\()"}, None, None, ctx, [])
    assert out.is_error and "No matches" not in out.content
    out = run_tool(GREP_TEXT, "grep_text", {"query": "\\w+\\(\\w+\\)"}, None, None, ctx, [])
    assert out.content == "a.txt:1:foo(bar)"


def test_openai_replays_malformed_arguments_as_empty_object():
    from lintel_harness.config import ModelConfig
    from lintel_harness.providers.openai_provider import OpenAICompatProvider

    p = OpenAICompatProvider(ModelConfig(provider="local", model="m", base_url="http://x/v1"))
    h = History("S", "T")
    bad = ToolCall("c1", "bash", {}, parse_error="Expecting value", raw_arguments="{oops")
    t = Turn(1, 1, say("", bad))
    t.observations.append(Observation("c1", "bash", "error", True, 2))
    h.turns.append(t)
    assert p.render(h)[2]["tool_calls"][0]["function"]["arguments"] == "{}"


def test_pricing_fixes():
    nemo = lookup("nvidia/nemotron-3-super-120b-a12b")
    assert nemo.cost(0, 0, cache_read=1_000_000) == pytest.approx(0.08)  # flat, as in the paper
    haiku = lookup("claude-haiku-5-5")
    assert haiku.cost(50_000, 0) == pytest.approx(0.005)
    assert haiku.cost(150_000, 1_000) == pytest.approx(0.075 + 0.0025)  # long-context tier
    p = ScriptedProvider([], model="claude-opus-5-5")
    p.price = lookup("claude-opus-5-5")
    from lintel_harness.providers.base import Usage

    assert p.cost(Usage(1_000_000, 0), served_by="claude-opus-4-8") == pytest.approx(5.0)


def test_report_separates_models_and_benchmarks(tmp_path: Path):
    rows = [{"model": m, "kind": k, "task": f"{k}-{i}", "setting": "T4/128k",
             "success": m == "a", "stop_reason": "completed", "cost_usd": 0.1, "turns": 3}
            for m in ("a", "b") for k in ("swe", "terminal") for i in range(2)]
    (tmp_path / "results.jsonl").write_text("\n".join(json.dumps(r) for r in rows))
    text = build_report(tmp_path)
    assert text.count("## ") == 4
    assert "## a | swe" in text and "## b | terminal" in text
    summary = json.loads((tmp_path / "summary.json").read_text())
    assert summary["a|swe"]["T4/128k"]["success_rate"] == 100.0
    assert summary["b|swe"]["T4/128k"]["success_rate"] == 0.0


def test_judge_source_only_patch_and_unparseable_stage():
    patch = ("diff --git a/pkg/core.py b/pkg/core.py\n+fix\n"
             "diff --git a/tests/test_core.py b/tests/test_core.py\n+test\n"
             "diff --git a/repro.py b/repro.py\n+repro\n")
    assert judge.source_only_patch(patch) == "diff --git a/pkg/core.py b/pkg/core.py\n+fix\n"

    class J:
        def summarize(self, prompt, max_tokens):
            return '{"label": "who knows", "reason": "?"}', None

    assert judge.diagnose_failure({"instruction": "x"}, patch, [], J())["label"] is None


def test_plan_with_two_in_progress_is_accepted_with_a_note():
    msg = PlanState().update([{"content": "a", "status": "in_progress", "activeForm": "a"},
                              {"content": "b", "status": "in_progress", "activeForm": "b"}])
    assert "keep exactly ONE in_progress" in msg


def test_next_reminder_is_counted_before_compaction(ws: Path):
    (ws / "a.txt").write_text("hello\n")
    p = ScriptedProvider([say("", call("update_plan", plan=[
        {"content": "x" * 400, "status": "in_progress", "activeForm": "x"}])), say("done")])
    a = Agent(p, LocalEnvironment(str(ws)), HarnessConfig())
    a.run("t")
    assert a.history.turns[0].reminder and "x" * 400 in a.history.turns[0].reminder


def test_agreement(tmp_path: Path):
    run = tmp_path / "r1"
    run.mkdir()
    (run / "judge.json").write_text(json.dumps({"kind": "swe", "labels": ["L", "F", "V", "O"],
                                                "failure_stage": {"label": "verification"}}))
    human = tmp_path / "human.json"
    human.write_text(json.dumps({str(run): {"labels": ["L", "F", "V", "V"],
                                            "failure_stage": "verification"}}))
    out = judge.agreement(human)
    assert out["swe_actions"]["raw_agreement"] == 0.75
    assert out["failure_stage"]["kappa"] == 1.0
    assert out["overall"]["n"] == 5


def test_a_search_refuses_a_perl_group_itself_whatever_grep_would_do():
    from lintel_harness.environments.shell import ere
    for pattern in (r"foo(?=\()", "(?i)name", r"a(?:b|c)", r"x(?<!y)z"):
        with pytest.raises(ValueError, match=r"\(\?"):
            ere(pattern)
    for pattern in ("[(?]", r"\(\?", "(a)?", "a(b|c)"):  # none of these is a Perl group
        ere(pattern)


# ---------------------------------------------------------------- prompts say what the code does

def test_text_put_into_a_prompt_is_never_filled_a_second_time():
    from lintel_harness.prompts import SUMMARY_WRAPPER_RECALL, fill
    out = fill(SUMMARY_WRAPPER_RECALL, SUMMARY="the agent wrote {EVENT_ID} in a file", EVENT_ID=7)
    assert "wrote {EVENT_ID} in a file" in out and "up to event 7." in out
    assert fill('{"1": "L"} {n}', n=3) == '{"1": "L"} 3'  # a JSON example is no placeholder


def test_a_judge_prompt_keeps_a_placeholder_spelt_in_the_issue(tmp_path):
    from lintel_harness.eval.judge_prompts import FAILURE_STAGE_PROMPT
    from lintel_harness.prompts import fill
    out = fill(FAILURE_STAGE_PROMPT, labels="a", issue="format with {patch} and {transcript}",
               gold_files="x.py", patch="THE-PATCH", transcript="THE-RUN")
    assert "format with {patch} and {transcript}" in out
    assert out.count("THE-PATCH") == 1 and out.count("THE-RUN") == 1


def test_a_glob_matches_a_name_with_a_line_break_in_it():
    from lintel_harness.tools.search import glob_to_regex
    assert glob_to_regex("**/*.env").match("a\nb/x.env") and glob_to_regex("**").match("a\nb")
