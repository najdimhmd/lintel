from __future__ import annotations

import json
from pathlib import Path

import pytest

from lintel_harness.cli import parse_setting, setting_name
from lintel_harness.config import HarnessConfig, ModelConfig
from lintel_harness.eval.report import build_report, load_rows
from lintel_harness.eval.runner import claim, env_identity, experiment_key, run_suite, task_digest
from lintel_harness.eval.tasks import load_tasks
from lintel_harness.providers.scripted import ScriptedProvider, say

TASK = ["swe-paginate"]


def idle(calls: list[str] | None = None, served: str | None = None):
    def factory(mc: ModelConfig, task):
        if calls is not None:
            calls.append(mc.model)
        return ScriptedProvider([say("done")], model=served or mc.model)
    return factory


def rows(out: Path) -> list[dict]:
    return [json.loads(x) for x in (out / "results.jsonl").read_text().splitlines() if x.strip()]


def test_two_models_in_one_out_keep_separate_artifacts(tmp_path: Path):
    for m in ("model-a", "model-b"):
        run_suite(None, TASK, [HarnessConfig()], ModelConfig(provider="scripted", model=m),
                  tmp_path, parallel=1, provider_factory=idle())
    a, b = rows(tmp_path)
    assert a["run_dir"] != b["run_dir"] and a["workspace"] != b["workspace"]
    for r in (a, b):
        assert json.loads((Path(r["run_dir"]) / "result.json").read_text())["model"] == r["model"]
        assert Path(r["workspace"]).is_dir()
    assert {r["model"] for r in load_rows(tmp_path)} == {"model-a", "model-b"}
    assert len((tmp_path / "invocations.jsonl").read_text().splitlines()) == 2


def test_report_groups_by_requested_model_when_served_names_match(tmp_path: Path):
    for m in ("model-a", "model-b"):
        run_suite(None, TASK, [HarnessConfig()], ModelConfig(provider="scripted", model=m),
                  tmp_path, parallel=1, provider_factory=idle(served="same"))
    text = build_report(tmp_path)
    assert "## model-a | swe" in text and "## model-b | swe" in text and "T4/128k#" not in text


def test_alias_resume_does_not_call_the_provider_again(tmp_path: Path):
    mc = ModelConfig(provider="claude-code", model="haiku")
    calls: list[str] = []
    for _ in range(2):
        run_suite(None, TASK, [HarnessConfig()], mc, tmp_path, parallel=1,
                  provider_factory=idle(calls, served="claude-haiku-5-5"))
    assert calls == ["haiku"]
    (r,) = rows(tmp_path)
    assert r["model"] == "claude-haiku-5-5" and r["requested_model"] == "haiku"


def test_rows_from_before_experiment_identities_are_rerun(tmp_path: Path):
    legacy = {"task": "swe-paginate", "kind": "swe", "setting": "T4/128k", "success": True,
              "stop_reason": "completed", "model": "claude-sonnet-5-5"}
    (tmp_path / "results.jsonl").write_text(json.dumps(legacy) + "\n")
    calls: list[str] = []
    run_suite(None, TASK, [HarnessConfig()], ModelConfig(provider="claude-code", model="sonnet"),
              tmp_path, parallel=1, provider_factory=idle(calls))
    assert calls == ["sonnet"]


def test_error_rows_are_retried_and_latest_row_wins(tmp_path: Path):
    def broken(mc, task):
        raise RuntimeError("usage limit")

    mc = ModelConfig(provider="scripted", model="m")
    run_suite(None, TASK, [HarnessConfig()], mc, tmp_path, parallel=1, provider_factory=broken)
    assert rows(tmp_path)[0]["stop_reason"] == "harness_error"
    run_suite(None, TASK, [HarnessConfig()], mc, tmp_path, parallel=1, provider_factory=idle())
    assert [r["stop_reason"] for r in rows(tmp_path)] == ["harness_error", "completed"]
    (latest,) = load_rows(tmp_path)
    assert latest["stop_reason"] == "completed"


def test_truncated_results_line_is_skipped_not_fatal(tmp_path: Path):
    (tmp_path / "results.jsonl").write_text('{"task": "swe-pag')
    run_suite(None, TASK, [HarnessConfig()], ModelConfig(provider="scripted", model="m"),
              tmp_path, parallel=1, provider_factory=idle())
    lines = (tmp_path / "results.jsonl").read_text().splitlines()
    assert lines[0] == '{"task": "swe-pag' and len(lines) == 2
    assert json.loads(lines[1])["stop_reason"] == "completed"
    assert "T4/128k" in build_report(tmp_path)


def test_duplicate_settings_collapse_to_one_job(tmp_path: Path):
    calls: list[str] = []
    run_suite(None, TASK, [HarnessConfig(), HarnessConfig()],
              ModelConfig(provider="scripted", model="m"), tmp_path, parallel=2,
              provider_factory=idle(calls))
    assert len(calls) == 1


def test_configs_differing_outside_the_label_are_distinct(tmp_path: Path):
    calls: list[str] = []
    configs = [HarnessConfig(max_steps=300), HarnessConfig(max_steps=50)]
    run_suite(None, TASK, configs, ModelConfig(provider="scripted", model="m"), tmp_path,
              parallel=1, provider_factory=idle(calls))
    assert len(calls) == 2
    a, b = rows(tmp_path)
    assert a["setting"] == b["setting"] == "T4/128k" and a["run_dir"] != b["run_dir"]
    assert len({r["setting"] for r in load_rows(tmp_path)}) == 2


def test_run_held_by_another_process_is_skipped(tmp_path: Path):
    mc, cfg = ModelConfig(provider="scripted", model="m"), HarnessConfig()
    (task,) = load_tasks(None, TASK)
    calls: list[str] = []
    with claim(tmp_path, experiment_key(task, cfg, mc, task_digest(task))) as mine:
        assert mine
        run_suite(None, TASK, [cfg], mc, tmp_path, parallel=1, provider_factory=idle(calls))
    assert calls == [] and not (tmp_path / "results.jsonl").exists()


def test_setting_name_keeps_exact_window():
    cfg = HarnessConfig(context_window=130_500)
    assert setting_name(cfg) == "T4/130500"
    assert parse_setting(setting_name(cfg)).context_window == 130_500
    assert setting_name(HarnessConfig()) == "T4/128k"


def test_f12_a_code_change_is_a_new_experiment(tmp_path: Path, monkeypatch):
    from lintel_harness.eval import runner

    calls: list[str] = []
    mc = ModelConfig(provider="scripted", model="m")
    run_suite(None, TASK, [HarnessConfig()], mc, tmp_path, parallel=1, provider_factory=idle(calls))
    monkeypatch.setattr(runner, "code_digest", lambda: "changed-code")
    run_suite(None, TASK, [HarnessConfig()], mc, tmp_path, parallel=1, provider_factory=idle(calls))
    assert len(calls) == 2
    a, b = rows(tmp_path)
    assert a["code"] != b["code"] and a["key"] != b["key"]
    assert len({r["setting"] for r in load_rows(tmp_path)}) == 2


def test_environment_is_part_of_the_experiment(tmp_path: Path):
    (task,) = load_tasks(None, TASK)
    mc, cfg = ModelConfig(provider="scripted", model="m"), HarnessConfig()
    d = task_digest(task)
    local = experiment_key(task, cfg, mc, d, env_identity("local"))
    assert local == experiment_key(task, cfg, mc, d)
    a = experiment_key(task, cfg, mc, d, env_identity("docker", "python:3.12-slim"))
    b = experiment_key(task, cfg, mc, d, env_identity("docker", "python:3.11-slim"))
    assert len({local, a, b}) == 3


def test_verifier_errors_are_retried(tmp_path: Path):
    calls: list[str] = []
    mc = ModelConfig(provider="scripted", model="m")
    run_suite(None, TASK, [HarnessConfig()], mc, tmp_path, parallel=1, provider_factory=idle(calls))
    rows_ = rows(tmp_path)
    rows_[0]["verify_status"] = "verifier_error"
    (tmp_path / "results.jsonl").write_text(json.dumps(rows_[0]) + "\n")
    run_suite(None, TASK, [HarnessConfig()], mc, tmp_path, parallel=1, provider_factory=idle(calls))
    assert len(calls) == 2


def test_prices_join_the_identity_only_under_a_cost_cap():
    (task,) = load_tasks(None, TASK)
    d = task_digest(task)
    a, b = ModelConfig(provider="scripted", model="m"), ModelConfig(
        provider="scripted", model="m", price_input=9.0, price_output=9.0)
    assert experiment_key(task, HarnessConfig(), a, d) == experiment_key(task, HarnessConfig(), b, d)
    capped = HarnessConfig(max_cost_usd=1.0)
    assert experiment_key(task, capped, a, d) != experiment_key(task, capped, b, d)


def test_suite_budget_needs_prices_and_survives_resume(tmp_path: Path):
    with pytest.raises(ValueError, match="needs known prices"):
        run_suite(None, TASK, [HarnessConfig()], ModelConfig(provider="local", model="mystery"),
                  tmp_path, parallel=1, provider_factory=idle(), max_cost=1.0)
    mc = ModelConfig(provider="scripted", model="m", price_input=1.0, price_output=1.0)
    first = run_suite(None, TASK, [HarnessConfig()], mc, tmp_path / "e", parallel=1,
                      provider_factory=idle())
    row = json.loads(first.read_text().splitlines()[0])
    row["cost_usd"], row["stop_reason"] = 5.0, "error"  # spent, then needs a retry
    first.write_text(json.dumps(row) + "\n")
    calls: list[str] = []
    run_suite(None, TASK, [HarnessConfig()], mc, tmp_path / "e", parallel=1,
              provider_factory=idle(calls), max_cost=1.0)
    assert calls == []  # the earlier $5 already exceeds the $1 suite budget


def test_report_keeps_only_the_latest_task_version(tmp_path: Path):
    base = {"model": "m", "kind": "swe", "task": "t1", "setting": "T4/128k", "config": "c1",
            "stop_reason": "completed", "cost_usd": 0.1, "turns": 3}
    old = {**base, "key": "k-old", "success": False}
    new = {**base, "key": "k-new", "success": True}
    (tmp_path / "results.jsonl").write_text(json.dumps(old) + "\n" + json.dumps(new) + "\n")
    (row,) = load_rows(tmp_path)
    assert row["key"] == "k-new" and "| T4/128k | 1 | 100.0 |" in build_report(tmp_path)


def test_postprocessing_failure_keeps_the_agent_usage(tmp_path: Path, monkeypatch):
    from lintel_harness.eval import runner

    def broken(*a, **k):
        raise OSError("disk full")

    monkeypatch.setattr(runner, "check_submission", broken)
    run_suite(None, TASK, [HarnessConfig()], ModelConfig(provider="scripted", model="m"),
              tmp_path, parallel=1, provider_factory=idle())
    (row,) = rows(tmp_path)
    assert row["verify_status"] == "verifier_error" and "disk full" in row["verify_detail"]
    assert row["turns"] == 1 and row["cost_usd"] is not None and row["run_dir"]


def test_restoring_a_task_version_reports_that_versions_result(tmp_path: Path, monkeypatch):
    from lintel_harness.eval import runner

    mc = ModelConfig(provider="scripted", model="m")
    calls: list[str] = []
    run_suite(None, TASK, [HarnessConfig()], mc, tmp_path, parallel=1, provider_factory=idle(calls))
    first = rows(tmp_path)[0]
    real = runner.task_digest
    monkeypatch.setattr(runner, "task_digest", lambda t: "version-b")
    run_suite(None, TASK, [HarnessConfig()], mc, tmp_path, parallel=1, provider_factory=idle(calls))
    monkeypatch.setattr(runner, "task_digest", real)  # version A restored
    run_suite(None, TASK, [HarnessConfig()], mc, tmp_path, parallel=1, provider_factory=idle(calls))
    assert len(calls) == 2  # A was already done, so the restore re-ran nothing
    (shown,) = load_rows(tmp_path)
    assert shown["key"] == first["key"]  # the report shows A, not the later B row


def test_pairs_only_match_identical_task_versions():
    from lintel_harness.eval.report import _section

    base = {"kind": "swe", "stop_reason": "completed", "cost_usd": 0.1, "turns": 2}
    rows_ = [{**base, "task": "t", "task_digest": "v1", "setting": "T0/32k", "success": False},
             {**base, "task": "t", "task_digest": "v2", "setting": "T4/32k", "success": True}]
    text, _ = _section(rows_, "T4/128k")
    assert "| management vs T0 | T4/32k | T0/32k | 0 |" in text


def test_environment_close_failure_keeps_the_paid_run(tmp_path: Path, monkeypatch):
    from lintel_harness.environments import local

    def broken(self):
        raise OSError("container would not stop")

    monkeypatch.setattr(local.LocalEnvironment, "close", broken)
    run_suite(None, TASK, [HarnessConfig()], ModelConfig(provider="scripted", model="m"),
              tmp_path, parallel=1, provider_factory=idle())
    (row,) = rows(tmp_path)
    assert row["stop_reason"] == "completed" and row["turns"] == 1
    assert row["cost_usd"] is not None and "would not stop" in row["env_close_error"]


def test_suite_budget_resolves_prices_like_the_provider(tmp_path: Path):
    from lintel_harness.eval.runner import priced_model

    assert priced_model(ModelConfig(provider="claude-code", model="haiku")) is not None
    assert priced_model(ModelConfig(provider="local", model="haiku",
                                    base_url="http://h:1/v1")) is None
    with pytest.raises(ValueError, match="needs known prices"):
        run_suite(None, TASK, [HarnessConfig()],
                  ModelConfig(provider="local", model="haiku", base_url="http://h:1/v1"),
                  tmp_path, parallel=1, provider_factory=idle(), max_cost=1.0)


def test_an_unpriced_run_stops_budgeted_scheduling(tmp_path: Path):
    def unpriced(mc, task):
        return ScriptedProvider([say("Done.")], price=None)

    mc = ModelConfig(provider="scripted", model="m", price_input=1.0, price_output=1.0)
    out = run_suite(None, ["swe-lru", "swe-paginate"], [HarnessConfig()], mc, tmp_path,
                    parallel=1, provider_factory=unpriced, max_cost=100.0)
    assert len(out.read_text().splitlines()) == 1  # the second run was not started


def test_fallback_rows_keep_their_task_version_and_unknown_cost_survives_resume(tmp_path: Path):
    def broken(mc, task):
        raise RuntimeError("crashed before the agent ran")

    run_suite(None, TASK, [HarnessConfig()], ModelConfig(provider="scripted", model="m"),
              tmp_path / "a", parallel=1, provider_factory=broken)
    (row,) = rows(tmp_path / "a")
    assert row["stop_reason"] == "harness_error" and row["task_digest"]
    mc = ModelConfig(provider="scripted", model="m", price_input=1.0, price_output=1.0)
    first = run_suite(None, ["swe-lru", "swe-paginate"], [HarnessConfig()], mc, tmp_path / "b",
                      parallel=1, provider_factory=idle())
    lines = first.read_text().splitlines()
    unknown = json.loads(lines[0])
    unknown.update(cost_usd=None, stop_reason="interrupted")  # a real run, cost unknown
    first.write_text(json.dumps(unknown) + "\n")
    calls: list[str] = []
    run_suite(None, ["swe-lru", "swe-paginate"], [HarnessConfig()], mc, tmp_path / "b",
              parallel=1, provider_factory=idle(calls), max_cost=100.0)
    assert calls == []  # the earlier unknown cost keeps the budgeted suite from starting more


def test_incomplete_cost_blocks_budgeted_work_even_without_turns_and_is_marked(tmp_path: Path):
    from lintel_harness.eval.report import build_report

    mc = ModelConfig(provider="scripted", model="m", price_input=1.0, price_output=1.0)
    first = run_suite(None, ["swe-lru", "swe-paginate"], [HarnessConfig()], mc, tmp_path,
                      parallel=1, provider_factory=idle())
    row = json.loads(first.read_text().splitlines()[0])
    row.update(turns=0, cost_usd=0.0, cost_complete=False, stop_reason="interrupted")
    first.write_text(json.dumps(row) + "\n")
    calls: list[str] = []
    run_suite(None, ["swe-lru", "swe-paginate"], [HarnessConfig()], mc, tmp_path, parallel=1,
              provider_factory=idle(calls), max_cost=100.0)
    assert calls == []
    assert "≥$0.000" in build_report(tmp_path)


def priced() -> ModelConfig:
    return ModelConfig(provider="scripted", model="m", price_input=1.0, price_output=1.0)


def test_a_crashed_runs_spend_counts_toward_the_suite_budget(tmp_path: Path, capsys):
    run_suite(None, TASK, [HarnessConfig()], priced(), tmp_path, parallel=1,
              provider_factory=idle())
    run_dir = Path(rows(tmp_path)[0]["run_dir"])
    (tmp_path / "results.jsonl").write_text("")  # the process died before its row landed
    (run_dir / "result.json").unlink()
    calls: list[str] = []
    run_suite(None, TASK, [HarnessConfig()], priced(), tmp_path, parallel=1,
              provider_factory=idle(calls), max_cost=100.0)
    assert calls == [] and "not fully known" in capsys.readouterr().out


def test_fallback_row_keeps_the_paid_runs_cost(tmp_path: Path, monkeypatch):
    import lintel_harness.eval.runner as runner

    real = runner.code_digest

    def broken() -> str:
        if any(tmp_path.glob("runs/**/result.json")):  # only once the paid run is saved
            raise OSError("disk went away")
        return real()

    monkeypatch.setattr(runner, "code_digest", broken)
    run_suite(None, TASK, [HarnessConfig()], priced(), tmp_path, parallel=1,
              provider_factory=idle())
    row = rows(tmp_path)[0]
    saved = json.loads((Path(row["run_dir"]) / "result.json").read_text())
    assert row["stop_reason"] == "harness_error" and row["cost_usd"] == saved["cost_usd"]
    assert row["cost_complete"] is True
    assert row["turns"] == saved["turns"]


def test_suite_budget_cut_runs_are_redone_and_not_reported(tmp_path: Path):
    from lintel_harness.eval.report import load_rows
    from lintel_harness.eval.runner import done_keys

    run_suite(None, TASK, [HarnessConfig()], priced(), tmp_path, parallel=1,
              provider_factory=idle())
    row = rows(tmp_path)[0]
    row["stop_reason"] = "suite_budget"
    (tmp_path / "results.jsonl").write_text(json.dumps(row) + "\n")
    assert done_keys(tmp_path / "results.jsonl", priced()) == set()
    assert load_rows(tmp_path) == []


def test_lower_bound_mean_divides_by_every_run():
    from lintel_harness.eval.report import _fmt_cost

    assert _fmt_cost([10.0, None], lower_bound=True) == "≥$5.000"
    assert _fmt_cost([10.0, 2.0]) == "$6.000"


def test_a_running_job_stops_once_another_spends_the_suite_budget(tmp_path: Path):
    import time

    from lintel_harness.providers.scripted import call

    class WaitsForARow(ScriptedProvider):
        def complete(self, history, tools, max_tokens):
            if not self.requests:  # the next request comes only after the other run's row landed
                deadline = time.monotonic() + 20
                out = tmp_path / "results.jsonl"
                while time.monotonic() < deadline and not (out.exists() and out.read_text()):
                    time.sleep(0.05)
            return super().complete(history, tools, max_tokens)

    def factory(mc: ModelConfig, task):
        if task.id == "swe-lru":
            return WaitsForARow([say("", call("list_files", path=".")),
                                 say("", call("list_files", path=".")), say("Done.")])
        return ScriptedProvider([say("Done.")])

    run_suite(None, ["swe-lru", "swe-paginate"], [HarnessConfig()], priced(), tmp_path,
              parallel=2, provider_factory=factory, max_cost=1e-9)
    by_task = {r["task"]: r for r in rows(tmp_path)}
    assert by_task["swe-paginate"]["stop_reason"] == "completed"
    assert by_task["swe-lru"]["stop_reason"] == "suite_budget"
    assert by_task["swe-lru"]["verify_status"] == "not_run"


def test_live_spend_stops_a_single_run_at_the_suite_cap(tmp_path: Path):
    from lintel_harness.providers.scripted import call

    steps = [say("", call("list_files", path=".")) for _ in range(5)] + [say("Done.")]
    run_suite(None, TASK, [HarnessConfig()], priced(), tmp_path, parallel=1,
              provider_factory=lambda mc, t: ScriptedProvider(list(steps)), max_cost=0.00015)
    row = rows(tmp_path)[0]
    assert row["stop_reason"] == "suite_budget" and row["turns"] == 2


def test_summary_json_mean_is_the_same_lower_bound(tmp_path: Path):
    base = {"model": "m", "kind": "swe", "setting": "T4/128k", "success": True,
            "stop_reason": "completed", "turns": 3}
    (tmp_path / "results.jsonl").write_text(
        json.dumps({**base, "task": "a", "cost_usd": 10.0}) + "\n"
        + json.dumps({**base, "task": "b", "cost_usd": None}) + "\n")
    build_report(tmp_path)
    cell = json.loads((tmp_path / "summary.json").read_text())["m|swe"]["T4/128k"]
    assert cell["cost_lower_bound"] is True and cell["mean_cost"] == 5.0


def test_a_runs_own_uncertainty_stops_it_under_a_suite_cap(tmp_path: Path):
    from lintel_harness.providers.scripted import call

    class Lossy(ScriptedProvider):
        def complete(self, history, tools, max_tokens):
            self.lost_charges = True
            return super().complete(history, tools, max_tokens)

    run_suite(None, TASK, [HarnessConfig()], priced(), tmp_path, parallel=1,
              provider_factory=lambda mc, t: Lossy([say("", call("list_files", path=".")),
                                                    say("Done.")]), max_cost=100.0)
    row = rows(tmp_path)[0]
    assert row["stop_reason"] == "suite_budget" and row["turns"] == 1
    assert row["cost_complete"] is False


def test_fallback_with_a_broken_saved_result_still_records_and_reports(tmp_path: Path,
                                                                       monkeypatch, capsys):
    import lintel_harness.eval.runner as runner

    real = runner.code_digest

    def broken() -> str:
        found = list(tmp_path.glob("runs/**/result.json"))
        if found:
            found[0].write_text("[]")
            raise OSError("disk went away")
        return real()

    monkeypatch.setattr(runner, "code_digest", broken)
    run_suite(None, TASK, [HarnessConfig()], priced(), tmp_path, parallel=1,
              provider_factory=idle())
    row = rows(tmp_path)[0]
    assert row["turns"] is None and row["cost_complete"] is False
    assert "turns=?" in capsys.readouterr().out
    assert "≥" in build_report(tmp_path) or "n/a" in build_report(tmp_path)


def test_unknown_turn_counts_stay_unknown_in_the_report(tmp_path: Path):
    base = {"model": "m", "kind": "swe", "setting": "T4/128k", "success": False,
            "stop_reason": "harness_error", "turns": None, "cost_usd": None,
            "cost_complete": False}
    (tmp_path / "results.jsonl").write_text(json.dumps({**base, "task": "a"}) + "\n")
    text = build_report(tmp_path)
    cell = json.loads((tmp_path / "summary.json").read_text())["m|swe"]["T4/128k"]
    assert cell["median_turns"] is None and "| ? |" in text


@pytest.mark.parametrize("bad", ["nan", "inf", "0", "-1"])
def test_caps_must_be_finite_and_positive(bad: str):
    import argparse

    from lintel_harness.cli import usd

    with pytest.raises(argparse.ArgumentTypeError):
        usd(bad)
    with pytest.raises(ValueError):
        run_suite(None, TASK, [HarnessConfig()], priced(), Path("/nonexistent-never-made"),
                  max_cost=float(bad))


def test_recorded_rows_without_a_true_flag_count_as_unknown():
    from lintel_harness.eval.runner import _unknown_cost

    assert _unknown_cost({"cost_usd": 0.0, "turns": 1})
    assert _unknown_cost({"cost_usd": float("nan"), "turns": 1, "cost_complete": True})
    assert not _unknown_cost({"cost_usd": 0.2, "turns": 1, "cost_complete": True})
    assert _unknown_cost({"cost_usd": None, "turns": 0, "cost_complete": True})  # needs an amount
    assert not _unknown_cost({"cost_usd": 0.0, "turns": 0, "cost_complete": True})


def test_report_validates_costs_like_the_budget(tmp_path: Path):
    base = {"model": "m", "kind": "swe", "setting": "T4/128k", "success": True,
            "stop_reason": "completed", "turns": 2}
    (tmp_path / "results.jsonl").write_text(
        json.dumps({**base, "task": "a", "cost_usd": 1.0}) + "\n"
        + json.dumps({**base, "task": "b", "cost_usd": "0.5", "cost_complete": True}) + "\n")
    text = build_report(tmp_path)
    assert "≥$0.500" in text and "nan" not in text


def test_two_budgeted_evals_cannot_share_an_out_dir(tmp_path: Path):
    import fcntl

    with open(tmp_path / "budget.lock", "w") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(ValueError, match="another eval is running"):
            run_suite(None, TASK, [HarnessConfig()], priced(), tmp_path, parallel=1,
                      provider_factory=idle(), max_cost=1.0)
    run_suite(None, TASK, [HarnessConfig()], priced(), tmp_path, parallel=1,
              provider_factory=idle(), max_cost=1.0)
    assert rows(tmp_path)[0]["stop_reason"] == "completed"


def test_uncapped_evals_share_an_out_dir_but_not_with_a_capped_one(tmp_path: Path):
    import fcntl

    with open(tmp_path / "budget.lock", "a") as fh:
        fcntl.flock(fh, fcntl.LOCK_SH | fcntl.LOCK_NB)  # an uncapped eval is running
        run_suite(None, TASK, [HarnessConfig()], priced(), tmp_path, parallel=1,
                  provider_factory=idle())
        with pytest.raises(ValueError, match="another eval is running"):
            run_suite(None, ["swe-lru"], [HarnessConfig()], priced(), tmp_path, parallel=1,
                      provider_factory=idle(), max_cost=1.0)


def test_report_has_no_zero_turn_exemption(tmp_path: Path):
    base = {"model": "m", "kind": "swe", "setting": "T4/128k", "success": True,
            "stop_reason": "completed", "cost_complete": True}
    (tmp_path / "results.jsonl").write_text(
        json.dumps({**base, "task": "a", "cost_usd": 1.0, "turns": 2}) + "\n"
        + json.dumps({**base, "task": "b", "cost_usd": None, "turns": 0}) + "\n")
    assert "≥$0.500" in build_report(tmp_path)
