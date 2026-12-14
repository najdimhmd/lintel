from __future__ import annotations

import json

import pytest
from test_project import BUG, DONE, SOLO, STOPPED, Scripts, fix, plan, project, repo, subjects, verdict, write  # noqa: F401

from lintel_harness.agent import Agent
from lintel_harness.config import HarnessConfig
from lintel_harness.environments import LocalEnvironment
from lintel_harness.project import ProjectError
from lintel_harness.providers.base import Usage
from lintel_harness.providers.pricing import Price, lookup
from lintel_harness.providers.scripted import ScriptedProvider, say


def test_sonnet_cached_input_uses_the_current_first_party_rate():
    assert lookup("claude-sonnet-5-5").cost(0, 0, cache_read=1_000_000) == 0.1


def test_serialized_usage_preserves_each_request_and_cache_duration():
    usage = Usage(10, 20, cache_write=100, cache_write_1h=70, model="one")
    usage.add(Usage(30, 40, cache_read=50, model="two"))
    saved = json.loads(json.dumps(usage.to_dict()))
    assert saved["cache_write_1h"] == 70
    assert [p["model"] for p in saved["requests"]] == ["one", "two"]
    assert saved["requests"][0]["cache_write_1h"] == 70
    assert sum(p["output_tokens"] for p in saved["requests"]) == 60


def test_cost_receipts_reconstruct_the_saved_total(tmp_path):
    provider = ScriptedProvider([say("done")])
    result = Agent(provider, LocalEnvironment(str(tmp_path)), HarnessConfig(),
                   run_dir=tmp_path / "run").run("finish")
    receipts = result.usage["requests"]
    total = sum(Price(**p["rates"]).cost(p["input_tokens"], p["output_tokens"], p["cache_read"],
                                       p["cache_write"], p["cache_write_1h"]) for p in receipts)
    assert total == pytest.approx(result.cost_usd)
    saved = json.loads((tmp_path / "run" / "result.json").read_text())
    assert saved["pricing"]["version"] and saved["pricing"]["basis"]


def test_quality_gate_pauses_without_commit_and_resumes_with_review_only(tmp_path, repo):  # noqa: F811
    source = plan(tmp_path, SOLO)
    scripts = Scripts(write("a.txt", "\n"), [say(verdict([BUG]))], fix("hello\n"))
    first = project(tmp_path, source, repo, scripts, reviewer=True, review_rounds=1,
                    require_clean_review=True)
    assert first.run() == STOPPED
    assert subjects(repo) == ["start"]
    assert first.state["milestones"]["m"]["pending_review"]
    stopped = Scripts()
    assert project(tmp_path, source, repo, stopped, reviewer=True, review_rounds=1,
                   require_clean_review=True).run() == STOPPED
    assert stopped.tasks == []
    review = Scripts([say(verdict())])
    resumed = project(tmp_path, source, repo, review, reviewer=True, review_rounds=2,
                      require_clean_review=True)
    assert resumed.run() == DONE
    assert len(review.tasks) == 1 and "You are reviewing work" in review.tasks[0]
    assert "fix_unreviewed" not in resumed.state["milestones"]["m"]
    assert "pending_review" not in resumed.state["milestones"]["m"]


def test_changed_pending_fix_goes_through_builder_and_checks(tmp_path, repo):  # noqa: F811
    source = plan(tmp_path, SOLO)
    scripts = Scripts(write("a.txt", "\n"), [say(verdict([BUG]))], fix("hello\n"))
    assert project(tmp_path, source, repo, scripts, reviewer=True, review_rounds=1,
                   require_clean_review=True).run() == STOPPED
    (repo / "a.txt").write_text("changed by owner\n")
    with pytest.raises(ProjectError, match="--keep-tree"):
        project(tmp_path, source, repo, Scripts(), reviewer=True, review_rounds=2,
                require_clean_review=True).run()
    again = Scripts(fix("hello\n"), [say(verdict())])
    assert project(tmp_path, source, repo, again, reviewer=True, review_rounds=2,
                   require_clean_review=True, keep_tree=True).run() == DONE
    assert len(again.tasks) == 2 and "You are building" in again.tasks[0]


def test_explicitly_disabled_reviewer_can_finish_a_pending_fix(tmp_path, repo):  # noqa: F811
    source = plan(tmp_path, SOLO)
    scripts = Scripts(write("a.txt", "\n"), [say(verdict([BUG]))], fix("hello\n"))
    assert project(tmp_path, source, repo, scripts, reviewer=True, review_rounds=1,
                   require_clean_review=True).run() == STOPPED
    again = Scripts(fix("hello\n"))
    resumed = project(tmp_path, source, repo, again, reviewer=False, review_rounds=1,
                      require_clean_review=True)
    assert resumed.run() == DONE
    assert "pending_review" not in resumed.state["milestones"]["m"]
    assert resumed.state["milestones"]["m"]["fix_unreviewed"]
