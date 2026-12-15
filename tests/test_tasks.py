from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from oracles import ORACLES

from lintel_harness.cli import main
from lintel_harness.config import HarnessConfig, ModelConfig
from lintel_harness.eval.report import build_report
from lintel_harness.eval.runner import prepare_workspace, run_suite
from lintel_harness.eval.verifier import verify
from lintel_harness.eval.tasks import BUILTIN, load_tasks
from lintel_harness.providers.scripted import ScriptedProvider, call, say

TASKS = load_tasks()


def test_task_generator_writes_the_packaged_suite(tmp_path):
    scripts = tmp_path / "scripts"
    scripts.mkdir()
    script = shutil.copy(Path(__file__).resolve().parents[1] / "scripts/build_tasks.py", scripts)
    subprocess.run([sys.executable, script], cwd=tmp_path, check=True)
    suite = tmp_path / "src" / BUILTIN.parent.parent.name / "eval" / "tasks"
    assert {t.id for t in load_tasks(suite)} == set(ORACLES)
    for file in suite.rglob("*"):
        if file.is_file():
            assert file.read_bytes() == (BUILTIN / file.relative_to(suite)).read_bytes()


def test_report_cli_uses_eval_results_and_baseline(tmp_path, capsys):
    rows = [dict(task="one", model="demo", kind="swe", setting=setting, success=True,
                 stop_reason="done") for setting in ("T2/32k", "T2/32k/no-plan")]
    (tmp_path / "results.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
    assert main(["report", str(tmp_path), "--baseline", "T2/32k"]) == 0
    assert (tmp_path / "report.md").read_text() == capsys.readouterr().out
    summary = json.loads((tmp_path / "summary.json").read_text())
    assert summary["demo|swe"]["T2/32k/no-plan"]["tests"][0]["vs"] == "T2/32k"


def test_suite_has_both_kinds():
    kinds = {t.kind for t in TASKS}
    assert kinds == {"swe", "terminal"}
    assert len(TASKS) == 12
    assert set(ORACLES) == {t.id for t in TASKS}


@pytest.mark.parametrize("task", TASKS, ids=[t.id for t in TASKS])
def test_task_fails_as_shipped_and_passes_with_oracle(task, tmp_path: Path):
    ws = tmp_path / "unsolved"
    prepare_workspace(task, ws)
    v = verify(task, ws, tmp_path / "v1")
    assert v.status == "failed", f"{task.id} without any change:\n{v.report()}"
    ws2 = tmp_path / "solved"
    prepare_workspace(task, ws2)
    ORACLES[task.id](ws2)
    v = verify(task, ws2, tmp_path / "v2")
    assert v.passed, f"{task.id} oracle failed:\n{v.report()}"
    if "unittest" in task.check:
        assert v.counts["tests_run"] == task.check["tests"]


def test_run_suite_end_to_end_with_scripted_agent(tmp_path: Path):
    """The runner + report pipeline, with a scripted agent that fixes one task in one setting."""
    fixed = "def paginate(items, page, per_page=10):\n    if page < 1 or per_page < 1:\n        raise ValueError('bad')\n    return items[(page - 1) * per_page:page * per_page], -(-len(items) // per_page)\n"

    def factory(mc: ModelConfig, task):
        if mc.model == "solver":
            return ScriptedProvider([
                say("", call("read_file", path="pager/core.py")),
                say("", call("write_file", path="pager/core.py", content=fixed, overwrite=True)),
                say("Fixed paginate."),
            ], model="solver")
        return ScriptedProvider([say("I give up.")], model="idle")

    out = tmp_path / "eval"
    configs = [HarnessConfig(), HarnessConfig(planning=False)]
    res = run_suite(None, ["swe-paginate", "swe-lru"], configs, ModelConfig(model="solver"),
                    out, parallel=2, provider_factory=factory)
    rows = [json.loads(x) for x in res.read_text().splitlines()]
    assert len(rows) == 4
    by = {(r["task"], r["setting"]): r for r in rows}
    assert by[("swe-paginate", "T4/128k")]["success"] is True
    assert by[("swe-lru", "T4/128k")]["success"] is False
    run_dir = Path(by[("swe-paginate", "T4/128k")]["run_dir"])
    assert (run_dir / "patch.diff").read_text().startswith("diff --git")
    assert json.loads((run_dir / "task.json").read_text())["resolved"] is True
    # resuming skips finished runs
    res = run_suite(None, ["swe-paginate", "swe-lru"], configs, ModelConfig(model="solver"),
                    out, parallel=2, provider_factory=factory)
    assert len(res.read_text().splitlines()) == 4
    report = build_report(out)
    assert "| T4/128k | 2 | 50.0 |" in report
    assert "planning on vs off" in report
