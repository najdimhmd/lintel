from __future__ import annotations

import json
import threading
import time
from pathlib import Path

from lintel_harness import prompts
from lintel_harness.agent import Agent
from lintel_harness.config import HarnessConfig
from lintel_harness.environments import LocalEnvironment
from lintel_harness.messages import AssistantMessage
from lintel_harness.providers.base import ModelResponse, ProviderError, Usage
from lintel_harness.providers.pricing import Price
from lintel_harness.providers.scripted import ScriptedProvider, call, say
from lintel_harness.tools.base import Tool, ToolOutput

PLAN = [{"content": "do it", "status": "in_progress", "activeForm": "doing it"}]


def agent(ws: Path, script, run_dir=None, **cfg) -> tuple[Agent, ScriptedProvider]:
    p = ScriptedProvider(script)
    return Agent(p, LocalEnvironment(str(ws)), HarnessConfig(**cfg), run_dir=run_dir), p


def test_completes_and_writes_artifacts(ws: Path, tmp_path: Path):
    (ws / "a.txt").write_text("hi\n")
    run = tmp_path / "run"
    a, _ = agent(ws, [say("plan", call("update_plan", plan=PLAN)),
                      say("read", call("read_file", path="a.txt")),
                      say("All done.")], run_dir=run)
    r = a.run("say hi")
    assert r.completed and r.final_text == "All done." and r.turns == 3
    assert r.tool_counts == {"update_plan": 1, "read_file": 1} and r.plan_updates == 1
    assert r.cost_usd is not None and r.cost_usd > 0
    res = json.loads((run / "result.json").read_text())
    assert res["stop_reason"] == "completed"
    events = [json.loads(x)["type"] for x in (run / "events.jsonl").read_text().splitlines()]
    assert events[0] == "run_start" and events[-1] == "run_end" and events.count("model_call") == 3
    turns = [json.loads(x) for x in (run / "turns.jsonl").read_text().splitlines()]
    assert len(turns) == 3 and turns[1]["observations"][0]["content"].startswith("File: a.txt")
    assert "system" in json.loads((run / "system_prompt.json").read_text())


def test_planning_reminders(ws: Path):
    a, p = agent(ws, [say("", call("list_files")), say("", call("update_plan", plan=PLAN)),
                      say("done")])
    a.run("task")
    assert [r["reminder"] for r in p.requests][:2] == [prompts.PLAN_INIT_REMINDER] * 2
    assert "1. [in_progress] do it — doing it" in p.requests[2]["reminder"]
    assert prompts.PLANNING_SYSTEM in a.history.system


def test_planning_off(ws: Path):
    a, p = agent(ws, [say("done")], planning=False)
    a.run("task")
    assert "update_plan" not in p.requests[0]["tools"] and p.requests[0]["reminder"] is None
    assert "# Planning" not in a.history.system
    assert "update_plan" not in a.history.system


def test_action_space_and_prompts(ws: Path):
    a, p = agent(ws, [say("done")], action_space="bash")
    a.run("task")
    assert p.requests[0]["tools"] == ["bash", "update_plan", "recall_event"]
    s = a.history.system
    assert s.startswith(prompts.BASE_SYSTEM_BASH) and prompts.BASH_ONLY_BLOCK in s
    assert prompts.tool_rules(["bash", "update_plan", "recall_event"]) in s
    assert "Read-only tools" not in s and prompts.DESC_BASH_ONLY in str(a.tools[0].description)
    a, p = agent(ws, [say("done")], tier="T1")
    a.run("task")
    assert p.requests[0]["tools"] == ["read_file", "write_file", "edit_file", "list_files",
                                      "glob_files", "grep_text", "web_fetch", "bash", "update_plan"]
    assert a.history.system.startswith(prompts.BASE_SYSTEM_FULL)
    assert ("- The tools that only read (list_files, glob_files, grep_text, read_file, web_fetch) "
            "may run side by side") in a.history.system


def test_parallel_read_batches_keep_order(ws: Path):
    a, _ = agent(ws, [])
    calls_seen = []

    def slow(args, ctx):
        time.sleep(0.3)
        calls_seen.append(args["n"])
        return ToolOutput(f"r{args['n']}")

    a.tool_map["slow"] = Tool("slow", "", {"type": "object"}, True, slow)
    a.tool_map["mut"] = Tool("mut", "", {"type": "object"}, False,
                             lambda args, ctx: ToolOutput(f"m{args['n']}"))
    calls = [call("slow", n=i) for i in range(4)] + [call("mut", n=9)] + [call("slow", n=5)]
    t0 = time.time()
    results = a._execute(calls, 1)
    dt = time.time() - t0
    assert [r[0] for r in results] == ["r0", "r1", "r2", "r3", "m9", "r5"]
    assert dt < 1.0  # 4 concurrent + 1 single, not 5 x 0.3s


def test_stuck_detection_reminds_once_then_terminates(ws: Path):
    script = [say("", call("read_file", path="missing.txt")) for _ in range(9)]
    a, _ = agent(ws, script)
    r = a.run("task")
    assert r.stop_reason == "stuck" and r.turns == 8
    notes = [n for t in a.history.turns for n in t.notes]
    assert len(notes) == 1 and "every one of them failed" in notes[0]
    assert "That is 5 calls to `read_file` with identical arguments" in notes[0]


def test_stuck_repeat_reminder_for_successful_calls(ws: Path):
    (ws / "a.txt").write_text("x")
    script = [say("", call("read_file", path="a.txt")) for _ in range(6)] + [say("ok")]
    a, _ = agent(ws, script)
    assert a.run("task").completed
    notes = [n for t in a.history.turns for n in t.notes]
    assert len(notes) == 1 and "you have its answer already" in notes[0]


def test_permission_denials_do_not_count_as_failures(ws: Path):
    script = [say("", call("bash", command="rm -rf x")) for _ in range(9)] + [say("ok")]
    a, _ = agent(ws, script)
    r = a.run("task")
    assert r.completed and r.permission_denials == 9
    notes = [n for t in a.history.turns for n in t.notes]
    assert len(notes) == 1 and "you have its answer already" in notes[0]


def test_tool_output_truncated(ws: Path):
    (ws / "big.txt").write_text("y" * 50_000)
    a, _ = agent(ws, [say("", call("bash", command="cat big.txt")), say("ok")])
    a.run("t")
    content = a.history.turns[0].observations[0].content
    assert len(content) <= 24_000 and "output truncated: showing the first 23" in content


def test_max_tokens_handling(ws: Path):
    cut = ModelResponse(say("partial", call("write_file", path="x", content="...")), Usage(1, 1),
                        "max_tokens")
    cut_text = ModelResponse(say("thinking out loud..."), Usage(1, 1), "max_tokens")
    a, _ = agent(ws, [cut, cut_text, say("fine")])
    r = a.run("t")
    assert r.completed and not (ws / "x").exists()
    assert "hit the output token limit" in a.history.turns[0].observations[0].content
    assert a.history.turns[1].notes == [prompts.MAX_TOKENS_NOTE]


def test_stop_reasons(ws: Path):
    refuse = ModelResponse(say("no"), Usage(1, 1), "refusal")
    assert agent(ws, [refuse])[0].run("t").stop_reason == "refusal"
    over = ProviderError("context_overflow", "prompt is too long")
    assert agent(ws, [over])[0].run("t").stop_reason == "context_overflow"
    assert agent(ws, [ProviderError("fatal", "boom")])[0].run("t").stop_reason == "error"
    loop = [say("", call("list_files")) for _ in range(5)]
    assert agent(ws, loop, max_steps=3)[0].run("t").stop_reason == "max_steps"


def test_t0_overflow_and_managed_tier_survives(ws: Path):
    (ws / "big.txt").write_text("z\n" * 12_000)
    script = [say("", call("bash", command=f"cat big.txt # {i}")) for i in range(8)] + [say("ok")]
    r0 = agent(ws, list(script), tier="T0", context_window=16_000, output_reserve=0)[0].run("t")
    assert r0.stop_reason == "context_overflow"
    a4, p4 = agent(ws, list(script), tier="T4", context_window=16_000, output_reserve=0)
    r4 = a4.run("t")
    assert r4.completed and r4.context["elisions"] > 0
    assert r4.context["summaries"] >= 1 and p4.summary_prompts
    assert r4.summary_cost_usd is not None and r4.summary_cost_usd > 0


def test_invalid_calls_are_observations(ws: Path):
    bad = AssistantMessage(text="", tool_calls=[call("read_file", path="x")])
    bad.tool_calls[0].parse_error = "Expecting value"
    bad.tool_calls[0].raw_arguments = '{"path": '
    a, _ = agent(ws, [bad, say("", call("nope")), say("ok")])
    assert a.run("t").completed
    o1, o2 = a.history.turns[0].observations[0], a.history.turns[1].observations[0]
    assert o1.is_error and "INVALID_JSON" in o1.content
    assert o2.is_error and "Unknown tool 'nope'" in o2.content


def test_cost_accounting(ws: Path):
    p = ScriptedProvider([ModelResponse(say("ok"), Usage(1_000_000, 100_000, 2_000_000, 0),
                                        "end_turn")], price=Price(1.0, 10.0, 0.1))
    r = Agent(p, LocalEnvironment(str(ws)), HarnessConfig()).run("t")
    assert r.cost_usd == round(1.0 + 1.0 + 0.2, 6)
    assert r.usage["cache_read"] == 2_000_000 and r.peak_prompt_tokens == 3_000_000


def test_a_turn_is_on_disk_before_its_tools_run(ws: Path, tmp_path: Path):
    run, seen = tmp_path / "run", []
    a, _ = agent(ws, [say("looking", call("peek", cmd="make build")), say("done")], run_dir=run)

    def peek(args, ctx):
        seen.extend(json.loads(p.read_text()) for p in sorted((run / "events").glob("*.json")))
        return ToolOutput("ok")

    a.tool_map["peek"] = Tool("peek", "", {"type": "object"}, False, peek)
    puts, put = [], a.store.put
    a.store.put = lambda eid, rec: (puts.append(rec["kind"]), put(eid, rec))[1]
    assert a.run("go").stop_reason == "completed"
    assert [(r["kind"], r["turn"], r["text"], r["tool_calls"]) for r in seen] == [
        ("assistant", 1, "looking", [{"name": "peek", "arguments": {"cmd": "make build"}}])]
    kinds = [json.loads(p.read_text())["kind"] for p in sorted((run / "events").glob("*.json"))]
    assert kinds.count("assistant") == 1 and kinds.count("observation") == 1
    assert puts.count("assistant") == 1, "a turn's message is written once, not once per look"


def test_a_folder_used_before_does_not_pass_its_old_message_off_as_this_turns(ws: Path, tmp_path: Path):
    run = tmp_path / "run"
    first, _ = agent(ws, [say("the old one", call("bash", command="true")), say("done")], run_dir=run)
    assert first.run("go").stop_reason == "completed"
    again, _ = agent(ws, [say("the new one", call("bash", command="true")), say("done")], run_dir=run)
    assert again.run("go").stop_reason == "completed"
    said = [r for p in sorted((run / "events").glob("*.json"))
            if (r := json.loads(p.read_text()))["kind"] == "assistant"]
    assert [r["text"] for r in said] == ["the new one"]


def test_reads_refill_free_slots_without_crossing_a_write(ws):
    a, _ = agent(ws, [], max_parallel_reads=2)
    third = threading.Event()
    order = []

    def read(args, ctx):
        n = args["n"]
        if n == 0:
            assert third.wait(2)
        elif n == 2:
            third.set()
        order.append(n)
        return ToolOutput(str(n))

    a.tool_map["read"] = Tool("read", "", {"type": "object"}, True, read)
    a.tool_map["write"] = Tool("write", "", {"type": "object"}, False, read)
    calls = [call("read", n=i) for i in range(3)] + [call("write", n=3), call("read", n=4)]
    assert [r[0] for r in a._execute(calls, 1)] == list("01234")
    assert order == [1, 2, 0, 3, 4]
