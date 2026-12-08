from __future__ import annotations

import json
from pathlib import Path

import pytest

from lintel_harness.cli import PAPER_MATRIX, main, parse_setting, setting_name
from lintel_harness.eval import judge
from lintel_harness.eval.stats import benjamini_hochberg, cohen_kappa, mcnemar_exact, paired_counts
from lintel_harness.providers.base import Provider, Usage


# ---------- stats

def test_mcnemar_exact():
    assert mcnemar_exact(0, 0) == 1.0
    assert mcnemar_exact(0, 5) == pytest.approx(0.0625)
    assert mcnemar_exact(3, 3) == 1.0
    assert mcnemar_exact(1, 9) == pytest.approx(2 * 11 / 1024)
    assert paired_counts({"a": True, "b": False, "c": True}, {"a": False, "b": True, "d": True}) == (2, 1, 1)


def test_benjamini_hochberg():
    q = benjamini_hochberg([0.01, 0.04, 0.03, 0.2])
    assert q == pytest.approx([0.04, 0.04 * 4 / 3, 0.04 * 4 / 3, 0.2])
    assert benjamini_hochberg([]) == []


def test_kappa():
    assert cohen_kappa(list("LLFV"), list("LLFV")) == 1.0
    assert cohen_kappa(list("AABB"), list("ABAB")) == pytest.approx(0.0)
    with pytest.raises(ValueError):
        cohen_kappa(["A"], [])


# ---------- CLI settings

def test_settings_parse_and_name():
    c = parse_setting("T2/64k")
    assert (c.tier.value, c.context_window, c.planning) == ("T2", 64000, True)
    assert setting_name(parse_setting("T4/128k/-plan")) == "T4/128k/-plan"
    assert setting_name(parse_setting("T4/128k/bash")) == "T4/128k/bash"
    assert len(PAPER_MATRIX) == 22 and len(set(PAPER_MATRIX)) == 22
    with pytest.raises(ValueError):
        parse_setting("T9/1k")


def test_cli_run_with_scripted_provider(tmp_path: Path, capsys):
    ws = tmp_path / "ws"
    ws.mkdir()
    rc = main(["run", "-w", str(ws), "-t", "noop", "--provider", "scripted", "--run-dir",
               str(tmp_path / "run"), "--json", "-q", "--approval", "deny"])
    out = json.loads(capsys.readouterr().out)
    assert rc == 0 and out["stop_reason"] == "completed" and out["final_text"] == "Done."
    assert (tmp_path / "run" / "result.json").exists()
    assert main(["show", str(tmp_path / "run")]) == 0
    assert main(["tasks"]) == 0


# ---------- judge

class FakeJudge(Provider):
    model = "judge"

    def __init__(self, replies):
        self.replies = list(replies)
        self.prompts: list[str] = []

    def complete(self, history, tools, max_tokens):
        raise NotImplementedError

    def summarize(self, prompt: str, max_tokens: int):
        self.prompts.append(prompt)
        return self.replies.pop(0), Usage()


def _turn(i, calls):
    return {"turn": i, "text": f"t{i}", "tool_calls": [
        {"id": f"c{i}{k}", "name": n, "arguments": a} for k, (n, a) in enumerate(calls)],
        "observations": [{"call_id": f"c{i}{k}", "content": "out", "is_error": k == 1}
                         for k in range(len(calls))]}


def test_swe_labels_and_failure_stage(tmp_path: Path):
    turns = [_turn(1, [("grep_text", {"query": "x"})]), _turn(2, [("edit_file", {"path": "a"})]),
             _turn(3, [("bash", {"command": "pytest"})])]
    j = FakeJudge(['```json\n{"1": "L", "2": "F", "3": "V"}\n```',
                   '{"label": "verification", "reason": "never ran tests"}'])
    labels = judge.label_swe(turns, j)
    assert labels == ["L", "F", "V"]
    assert '"Turn 1"' in j.prompts[0] and "The record above has 3 turns" in j.prompts[0]
    assert judge.termination("swe", labels, False) == {
        "without_edit": False, "stalled_at_localization": False, "edited_unresolved": True}
    stage = judge.diagnose_failure({"instruction": "bug", "gold_files": ["a.py"]}, "diff", turns, j)
    assert stage == {"label": "verification", "reason": "never ran tests"}
    assert "<gold_changed_files>\na.py\n</gold_changed_files>" in j.prompts[1]


def test_terminal_labels_profile_and_judge_runs(tmp_path: Path):
    run = tmp_path / "runs" / "T4_128k" / "term-x"
    run.mkdir(parents=True)
    turns = [_turn(1, [("bash", {"command": "ls"}), ("read_file", {"path": "a"})]),
             _turn(2, [("write_file", {"path": "s.py"})])]
    (run / "turns.jsonl").write_text("\n".join(json.dumps(t) for t in turns))
    (run / "task.json").write_text(json.dumps({"kind": "terminal", "setting": "T4/128k",
                                               "resolved": True}))
    reply = json.dumps({"Turn1": {"Reason": "ls", "Label": "S"},
                        "Turn2": {"Reason": "cat", "Label": "I"},
                        "Turn3": {"Reason": "new file", "Label": "C"}})
    j = FakeJudge([reply])
    report = judge.judge_runs([tmp_path], j)
    assert "[1] bash" in j.prompts[0] and "-- Turn 2 --" in j.prompts[0]
    assert "=> ERR out" in j.prompts[0]
    rec = json.loads((run / "judge.json").read_text())
    assert rec["labels"] == [["S", "I"], ["C"]]
    assert rec["termination"]["without_edit"] is False
    assert "| model? | T4/128k | terminal | 1 / 1 |" in report
    data = json.loads((tmp_path / "judge_report.json").read_text())
    prof = data["model?|T4/128k|terminal"]["profile"]
    assert prof["active_fraction"][0] == {"Understand": 1.0, "Write code": 0.0, "Verify": 0.0,
                                          "Other": 0.0}
    assert prof["median_length"] == 3


def test_extract_json_rejects_garbage():
    with pytest.raises(ValueError):
        judge.extract_json("no json here")


def _terminal_run(root: Path, model: str) -> Path:
    run = root / "runs" / model / "T4_128k" / "term-x"
    run.mkdir(parents=True)
    (run / "turns.jsonl").write_text(json.dumps(_turn(1, [("bash", {"command": "ls"})])))
    (run / "task.json").write_text(json.dumps({"kind": "terminal", "setting": "T4/128k",
                                               "resolved": True}))
    (run / "result.json").write_text(json.dumps({"model": model}))
    return run


def test_f17_judge_keeps_models_apart(tmp_path: Path):
    for m in ("model-a", "model-b"):
        _terminal_run(tmp_path, m)
    ok = json.dumps({"Turn1": {"Label": "S"}})
    report = judge.judge_runs([tmp_path], FakeJudge([ok, ok]))
    assert "| model-a | T4/128k | terminal | 1 / 1 |" in report
    assert "| model-b | T4/128k | terminal | 1 / 1 |" in report


def test_f17_missing_or_invalid_labels_are_a_failure_not_a_default(tmp_path: Path):
    run = _terminal_run(tmp_path, "model-a")
    report = judge.judge_runs([tmp_path], FakeJudge(["{}", json.dumps({"Turn1": {"Label": "Z"}})]))
    rec = json.loads((run / "judge.json").read_text())
    assert "labels" not in rec and "no valid label" in rec["error"]
    assert "| model-a | T4/128k | terminal | 0 / 1 |" in report


def test_f16_judge_on_an_eval_dir_uses_the_reports_selection(tmp_path: Path):
    old = _terminal_run(tmp_path / "a", "model-a")
    new = _terminal_run(tmp_path / "b", "model-a")
    base = {"model": "model-a", "kind": "terminal", "task": "term-x", "setting": "T4/128k",
            "config": "c1", "stop_reason": "completed", "success": True}
    rows = [{**base, "key": "k", "run_dir": str(old)}, {**base, "key": "k", "run_dir": str(new)}]
    (tmp_path / "results.jsonl").write_text("\n".join(json.dumps(r) for r in rows))
    j = FakeJudge([json.dumps({"Turn1": {"Label": "S"}})])
    report = judge.judge_runs([tmp_path], j)
    assert len(j.prompts) == 1 and (new / "judge.json").exists() and not (old / "judge.json").exists()
    assert "| model-a | T4/128k | terminal | 1 / 1 |" in report
