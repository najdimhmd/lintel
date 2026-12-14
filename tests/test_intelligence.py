from __future__ import annotations

import base64
import json

import pytest

from lintel_harness.agent import Agent
from lintel_harness.brief import Brief
from lintel_harness.project import DONE, FAILED, OVER_BUDGET, STOPPED, ProjectError, parse_review
from lintel_harness.watch.studio import Studio
from test_project import SOLO, Scripts, plan, project, repo, say, subjects, verdict, write  # noqa: F401
from test_workspace import request, wait_for

PREVIEW = r"""preview = '''printf '\211PNG\r\n\032\n' > "$LINTEL_PREVIEW_DIR/mobile.png"'''
"""


def test_brief_survives_retry_and_resume_for_both_roles(tmp_path, repo, monkeypatch):  # noqa: F811
    source = plan(tmp_path, SOLO)
    photo = tmp_path / "mock.png"
    photo.write_bytes(b"\x89PNG\r\n\x1a\nimage")
    seen = []
    original = Agent.run

    def capture(self, task):
        seen.append([image["name"] for image in self.attachments])
        return original(self, task)

    monkeypatch.setattr(Agent, "run", capture)
    before = project(tmp_path, source, repo, Scripts(), brief="Keep it bilingual", attachments=[str(photo)])
    assert before.run() == FAILED
    assert "Keep it bilingual" not in before.state_path.read_text()
    photo.unlink()
    scripts = Scripts(write("a.txt", "hello"), [say(verdict(["fix it"]))],
                      [say("fixed")], [say(verdict())])
    after = project(tmp_path, source, repo, scripts, reviewer=True, review_rounds=2,
                    brief="Prefer short labels")
    assert after.run() == DONE
    assert len(scripts.tasks) == 4
    for prompt in scripts.tasks:
        assert prompt.index("Keep it bilingual") < prompt.index("Prefer short labels")
    assert seen == [["mock.png"]] * 5
    record = after.state["milestones"]["m"]
    assert record["attempts"][-1]["brief_id"] == record["reviews"][-1]["brief_id"]
    assert project(tmp_path, source, repo, scripts, brief="new request").run() == STOPPED
    assert len(scripts.tasks) == 4


def test_no_silent_loss_or_corrupt_brief(tmp_path, repo):  # noqa: F811
    source = plan(tmp_path, SOLO)
    initial = project(tmp_path, source, repo, Scripts(), brief="discarded color scheme")
    assert initial.run() == FAILED
    saved = next(initial.out.glob("brief-*.json"))
    saved.write_text("{}")
    with pytest.raises(ProjectError, match="saved project brief changed"):
        initial.run()
    scripts = Scripts(write("a.txt", "ok"))
    assert project(tmp_path, source, repo, scripts, brief="newer", clear_brief=True).run() == DONE
    assert "newer" in scripts.tasks[0] and "discarded color scheme" not in scripts.tasks[0]
    brief = Brief()
    brief.update("hi", [])
    brief.update("hi", [])
    assert brief.updates == ["hi"]
    with pytest.raises(ValueError, match="24,000"):
        brief.update("b" * 24000, [])


def test_session_budget_controls_new_spend_and_preserves_lifetime_cap(tmp_path, repo):  # noqa: F811
    source = plan(tmp_path, SOLO.replace("retries = 0", "retries = 2"))
    first = project(tmp_path, source, repo, Scripts(), session_max_cost=1e-9)
    assert first.run() == OVER_BUDGET
    spent = first.state["spent_usd"]
    second = project(tmp_path, source, repo, Scripts(), session_max_cost=1e-9)
    assert second.run() == OVER_BUDGET
    assert second.max_cost == pytest.approx(spent + 1e-9)
    assert len(second.state["milestones"]["m"]["attempts"]) == 2
    third = project(tmp_path, source, repo, Scripts(), session_max_cost=10, max_cost=spent)
    assert third.run() == OVER_BUDGET
    assert len(third.state["milestones"]["m"]["attempts"]) == 2


def test_visual_review_requires_evidence_and_resumes_without_rebuilding(tmp_path, repo, monkeypatch):  # noqa: F811
    source = plan(tmp_path, SOLO + 'preview = "true"\n')
    scripts = Scripts(write("a.txt", "ok"))
    first = project(tmp_path, source, repo, scripts, reviewer=True, visual_review=True)
    assert first.run() == STOPPED
    assert len(scripts.tasks) == 1 and subjects(repo) == ["start"]
    assert "screenshots" in first.state["milestones"]["m"]["stopped_because"]
    seen = []
    original = Agent.run

    def capture(self, task):
        seen.append([i["name"] for i in self.attachments])
        return original(self, task)

    monkeypatch.setattr(Agent, "run", capture)
    visual = {"mobile.png": "The CTA fits on one line below the title."}
    scripts = Scripts([say(verdict())], [say(json.dumps({"blocking": [], "visual": visual}))])
    resumed = project(tmp_path, plan(tmp_path, SOLO + PREVIEW), repo, scripts,
                      reviewer=True, visual_review=True, yes=True)
    assert resumed.run() == DONE
    assert seen == [["mobile.png"], ["mobile.png"]]
    assert all("Review the rendered UI" in prompt for prompt in scripts.tasks)
    reviews = resumed.state["milestones"]["m"]["reviews"]
    assert reviews[0]["unusable"] and reviews[1]["visual"] == visual
    assert len(resumed.state["milestones"]["m"]["attempts"]) == 1
    assert not parse_review(json.dumps({"blocking": [], "visual": visual}),
                            screenshots=("mobile.png", "desktop.png"))[2]


def test_workspace_project_delivery_and_completed_plan(tmp_path, repo):  # noqa: F811
    source = plan(repo, "review = false\n" + SOLO.replace("test -f a.txt", "true"))
    from test_project import git

    git(repo, "add", source.name)
    git(repo, "commit", "-qm", "plan")
    studio = Studio(tmp_path / "projects")
    sid = studio.create({"workspace": str(repo)})["id"]
    try:
        body = request("Build the mobile view", mode="project", plan=source.name, budget=0.5)
        body["attachments"] = [{"name": "notes.txt", "data": base64.b64encode(b"RTL first").decode()}]
        studio.submit(sid, body)
        state = wait_for(studio, sid)
        assert state["status"] == "completed", studio.console(sid, body["request_id"])
        message = state["messages"][0]
        args, _ = studio.command(state, message)
        assert "--session-max-cost" in args and "--max-cost" not in args
        assert "Build the mobile view" not in str(args)
        folder = studio.base / message["project_id"]
        record = json.loads((folder / "state.json").read_text())
        prompt = Brief.read(folder, record["brief_id"]).prompt()
        assert "Build the mobile view" in prompt and "RTL first" in prompt and "notes.txt" in prompt
        studio.submit(sid, request("Something else", mode="project", plan=source.name))
        result = wait_for(studio, sid)
        assert result["status"] == "paused"
        assert "No unfinished milestones" in result["messages"][-1]["text"]
    finally:
        studio.close()


def test_adaptive_skills_only_on_relevant_builds(tmp_path, repo):  # noqa: F811
    from lintel_harness.skills import project_skills

    assert project_skills((), "site", "Add a footer") == ()
    assert project_skills(("postgres",), "api", "Add PostgreSQL") == ("postgres", "api-contracts")
    source = plan(tmp_path, 'kind = "api"\n' + SOLO.replace("retries = 0", "retries = 1"))
    p = project(tmp_path, source, repo, Scripts([say("failed")], write("a.txt", "ok")))
    assert p.run() == DONE
    first, second = p.state["milestones"]["m"]["attempts"]
    assert first["skills"] == ["api-contracts"]
    assert second["skills"] == ["api-contracts", "debugging"]


@pytest.mark.parametrize("size", [2, 3, 4])
def test_stuck_cycles_require_repeated_errors_without_progress(size):
    from lintel_harness.config import HarnessConfig
    from lintel_harness.messages import Observation
    from lintel_harness.providers.scripted import call
    from lintel_harness.stuck import StuckDetector

    def signals(success=False, denied=False, different=False):
        detector = StuckDetector(HarnessConfig())
        seen = []
        for i in range(max(8, 3 * size)):
            key = i % size
            tool = call("bash", command=str(key))
            obs = Observation(tool.id, tool.name, str(i if different else key),
                              not success or key != 0, i, permission_denied=denied and key == 0)
            signal = detector.observe(tool, obs)
            if signal:
                seen.append(signal.kind)
        return seen

    assert signals() == ["remind_fail", "terminate"]
    assert not signals(success=True)
    assert not signals(denied=True)
    assert not signals(different=True)


def test_unpriced_history_does_not_block_a_new_session_or_charge_recovery_twice(tmp_path, repo):  # noqa: F811
    from lintel_harness.watch.studio import project_result

    source = plan(tmp_path, SOLO)
    key = "e" * 32
    p = project(tmp_path, source, repo, Scripts(write("a.txt", "a")), session_max_cost=2,
                request_id=key)
    crashed = p.out / "01-m" / "attempt-1"
    crashed.mkdir(parents=True)
    (crashed / "result.json").write_text(json.dumps({"cost_usd": 25, "cost_complete": False}))
    p.state["milestones"]["m"] = {"status": "running", "attempts": [],
                                  "running": {"attempt": 1, "run_dir": str(crashed)}}
    p._save()
    assert p.run() == DONE
    result = project_result({"id": key}, p.state, DONE, "")
    assert 0 < result["cost_usd"] < 1 and result["cost_complete"]
    assert p.state["cost_unknown"] and p.max_cost == 27
    assert project_result({"id": "f" * 32}, p.state, DONE, "")["cost_usd"] is None


def test_budget_cutoff_during_build_cannot_skip_to_review(tmp_path, repo):  # noqa: F811
    source = plan(tmp_path, SOLO)
    p = project(tmp_path, source, repo, Scripts(write("a.txt", "a")), session_max_cost=1e-9,
                reviewer=True, require_clean_review=True)
    assert p.run() == OVER_BUDGET
    rec = p.state["milestones"]["m"]
    assert not rec.get("pending_review") and not rec["attempts"][0]["passed"]
    assert subjects(repo) == ["start"]
    scripts = Scripts([say("Checked")], [say(verdict())])
    resumed = project(tmp_path, source, repo, scripts, session_max_cost=1,
                      reviewer=True, require_clean_review=True)
    assert resumed.run() == DONE
    assert "You are building" in scripts.tasks[0] and "reviewing work" in scripts.tasks[1]


def test_review_budget_stop_preserves_tree_and_skips_duplicate_builder(tmp_path, repo):  # noqa: F811
    source = plan(tmp_path, SOLO)
    p = project(tmp_path, source, repo, Scripts(write("a.txt", "a")), session_max_cost=0.0002,
                reviewer=True, require_clean_review=True)
    assert p.run() == OVER_BUDGET
    assert p.state["milestones"]["m"]["pending_review"]
    scripts = Scripts([say(verdict())])
    resumed = project(tmp_path, source, repo, scripts, session_max_cost=1,
                      reviewer=True, require_clean_review=True)
    assert resumed.run() == DONE
    assert len(scripts.tasks) == 1 and "reviewing work" in scripts.tasks[0]


def test_offline_quality_report_deduplicates_state_and_separates_costs(tmp_path):
    from lintel_harness.insights import project_insights

    folder = tmp_path / "one"
    folder.mkdir()
    state = {"spent_usd": 9, "cost_unknown": True,
             "milestones": {"home": {"status": "passed", "fix_unreviewed": 1,
                                     "attempts": [{"cost_usd": 3, "passed": True},
                                                  {"cost_usd": 2},
                                                  {"cost_usd": 1, "stop_reason": "crashed",
                                                   "run_dir": "review-r2"}],
                                     "reviews": [{"cost_usd": 2, "blocking": ["defect"]},
                                                 {"skipped": "budget"}]}}}
    (folder / "state.json").write_text(json.dumps(state))
    result = project_insights([folder, tmp_path])
    assert result["projects"] == result["sent_back_by_review"] == result["first_check_passed"] == 1
    assert result["passed_with_unreviewed_fixes"] == 1
    assert result["api_equivalent_usd"] == {"total": 9, "complete": False, "reviews": 3,
                                           "first_builds": 3, "followup_builds": 2, "unassigned": 1}



def test_strict_review_recovers_outage_without_rebuilding_or_renewing_budget(tmp_path, repo):  # noqa: F811
    from lintel_harness.providers.base import ProviderError

    scripts = Scripts(write("a.txt", "ok"), [ProviderError("transient", "unreachable")],
                      [say(verdict())])
    p = project(tmp_path, plan(tmp_path, SOLO), repo, scripts, reviewer=True,
                require_clean_review=True, session_max_cost=2.0, brief="mobile first")
    waits = []
    assert p.run_waiting(10, 1, sleep=waits.append) == DONE
    assert waits == [10] and p.max_cost == 2
    assert len(scripts.tasks) == 3 and all("reviewing work" in task for task in scripts.tasks[1:])
    assert all(task.count("mobile first") == 1 for task in scripts.tasks)
    assert "pending_review" not in p.state["milestones"]["m"]
