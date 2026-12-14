# ruff: noqa: F811
from __future__ import annotations

import json
from collections import Counter

import pytest
from test_project import (SOLO, TWO, Scripts, fix, plan, project, repo, subjects, verdict,  # noqa: F401
                          write)

from lintel_harness.director import LESSONS, direct, learned_checks, read_lessons
from lintel_harness.project import DONE, FAILED, STOPPED, ProjectError, load_plan
from lintel_harness.providers.base import ProviderError
from lintel_harness.providers.scripted import call, say
from lintel_harness.watch import data
from lintel_harness.watch.studio import Studio

CRITERIA = SOLO + 'criteria = ["a.txt has contents", "the first line says hello"]\n'
CHECK = "grep -qx hello a.txt"


def approval(command=CHECK):
    return say(json.dumps({"blocking": [], "criteria": {
        "1": {"command": command, "observed": "Matched a nonempty line."},
        "2": {"command": command, "observed": "The line was hello."}}}))


def prior():
    return {"milestones": {"first": {"status": "passed", "reviews": [
        {"blocking": [{"problem": "Mobile text clipped at Client-Confidential 9876"},
                      {"problem": "Mobile image has a placeholder"}]},
        {"blocking": [], "stop_reason": "completed"}]}}}


def test_approval_needs_successful_review_commands_and_all_criteria(tmp_path, repo):
    source = plan(tmp_path, CRITERIA)
    scripts = Scripts(write("a.txt", "hello\n"), [approval()],
                      [say("", call("bash", command="false")), approval("false")])
    p = project(tmp_path, source, repo, scripts, reviewer=True, require_clean_review=True)
    assert p.run() == STOPPED
    assert subjects(repo) == ["start"]
    rec = p.state["milestones"]["m"]
    assert len(rec["reviews"]) == 2 and all("criteria" in r["unusable"] for r in rec["reviews"])
    assert rec["pending_review"]
    valid = say("", call("bash", command=CHECK))
    partial = say(json.dumps({"blocking": [], "criteria": {
        "1": {"command": CHECK, "observed": "nonempty"}}}))
    scripts = Scripts([valid, partial], [valid, approval()])
    p = project(tmp_path, source, repo, scripts, reviewer=True, require_clean_review=True)
    assert p.run() == DONE
    assert len(scripts.tasks) == 2 and all("reviewing work" in task for task in scripts.tasks)
    rec = p.state["milestones"]["m"]
    assert len(rec["attempts"]) == 1 and len(rec["reviews"][-1]["criteria"]) == 2
    shown = data.project(tmp_path, "state")["stones"][0]["runs"]
    review = [r for r in shown if r["kind"] == "review"][-1]
    assert review["strategy"] == "review" and review["criteria"][1]["command"] == CHECK


def test_real_blocker_reaches_builder_before_complete_proof(tmp_path, repo):
    source = plan(tmp_path, CRITERIA)
    scripts = Scripts(write("a.txt", "wrong"), [say(verdict(["incorrect content"]))],
                      fix("hello\n"), [say("", call("bash", command=CHECK)), approval()])
    p = project(tmp_path, source, repo, scripts, reviewer=True, require_clean_review=True,
                review_rounds=2)
    assert p.run() == DONE
    assert "incorrect content" in scripts.tasks[2]
    assert [a["strategy"] for a in p.state["milestones"]["m"]["attempts"]] == ["build", "repair"]


def test_preexisting_green_check_never_accepts_an_interrupted_build(tmp_path, repo):
    source = plan(tmp_path, SOLO.replace("test -f a.txt", "true"))
    scripts = Scripts([ProviderError("fatal", "offline")])
    p = project(tmp_path, source, repo, scripts)
    assert p.run() == STOPPED
    assert "stopped early" in p.state["milestones"]["m"]["stopped_because"]
    assert subjects(repo) == ["start"]


def test_same_tree_and_failure_get_diagnosis_replan_and_bounded_stop(tmp_path, repo):
    source = plan(tmp_path, SOLO.replace("retries = 0", "retries = 7"))
    scripts = Scripts()
    p = project(tmp_path, source, repo, scripts)
    assert p.run() == STOPPED
    rec = p.state["milestones"]["m"]
    assert [a["strategy"] for a in rec["attempts"]] == ["build", "diagnose", "replan"]
    assert "identical code" in rec["stopped_because"]
    assert len(scripts.tasks) == 3 and "prior hypothesis" in scripts.tasks[2]
    resumed = project(tmp_path, source, repo, Scripts(write("a.txt", "fixed")))
    assert resumed.run() == DONE


def test_progress_resets_repeat_counter(tmp_path, repo):
    source = plan(tmp_path, SOLO.replace("retries = 0", "retries = 3"))
    scripts = Scripts(write("b.txt", "one"), write("c.txt", "two"), write("d.txt", "three"))
    p = project(tmp_path, source, repo, scripts)
    assert p.run() == FAILED
    assert [a["repeat"] for a in p.state["milestones"]["m"]["attempts"]] == [1, 1, 1, 2]


def test_director_routes_design_and_backend_without_raw_material(tmp_path):
    source = plan(tmp_path, 'kind = "site"\n' + TWO)
    parsed = load_plan(source)
    m = parsed.milestones[0]
    m.task = "Build a mobile hero with scroll animation"
    direction = direct(parsed, m, {}, (), learned_checks(prior()))
    assert direction.strategy == "design"
    assert direction.skills == ("interface", "creative-direction", "motion")
    assert set(direction.checks) == {"responsive", "imagery"}
    assert "Confidential" not in direction.prompt()
    m.task = "Create a PostgreSQL migration for the order ledger"
    backend = direct(parsed, m, {}, (), learned_checks(prior()))
    assert backend.skills == ("postgres", "data-integrity")
    assert not backend.checks


def test_learn_only_after_resolved_review(tmp_path):
    state = prior()
    record = state["milestones"]["first"]
    record["fix_unreviewed"] = 1
    assert learned_checks(state) == Counter()
    record.pop("fix_unreviewed")
    record["reviews"][-1]["unusable"] = "interrupted"
    assert not learned_checks(state)
    record["reviews"][-1].pop("unusable")
    (tmp_path / "state.json").write_text(json.dumps(state))
    assert read_lessons([tmp_path, tmp_path]) == Counter({"responsive": 1, "imagery": 1})


def test_local_lessons_reach_later_builder_and_reviewer(tmp_path, repo):
    source = plan(tmp_path, 'kind = "site"\n' + TWO)
    scripts = Scripts(write("a.txt", "bad"), [say(verdict(["mobile layout overflows"]))],
                      fix("ok"), [say(verdict())], write("b.txt", "ok"), [say(verdict())])
    p = project(tmp_path, source, repo, scripts, reviewer=True, review_rounds=2)
    assert p.run() == DONE
    assert all(LESSONS["responsive"].check in s for s in scripts.tasks[-2:])
    assert all("mobile layout overflows" not in s for s in scripts.tasks[-2:])
    assert len(scripts.tasks) == 6


def test_learning_is_explicit_and_confined_to_project_state(tmp_path, repo):
    base = tmp_path / "projects"
    folder = base / "older"
    folder.mkdir(parents=True)
    (folder / "state.json").write_text(json.dumps(prior()))
    studio = Studio(base)
    opts = studio.options({"mode": "project", "learn_from": "older"})
    assert opts["learn_from"] == "older"
    for invalid in ("../older", str(folder), "missing", ["older"]):
        with pytest.raises(ValueError):
            studio.options({"mode": "project", "learn_from": invalid})
    assert not studio.options({"mode": "task", "learn_from": "older"})["learn_from"]
    source = plan(tmp_path, 'kind = "site"\n' + SOLO)
    scripts = Scripts()
    p = project(tmp_path, source, repo, scripts, learn_from=[folder])
    assert p.dry_run() == DONE
    logs = "\n".join(p.logs)
    assert "Strategy: design" in logs and LESSONS["imagery"].check in logs
    assert "Confidential" not in logs and not scripts.tasks and not p.out.exists()


def test_later_failure_invalidates_earlier_command_and_noop_cannot_clear_review(tmp_path, repo):
    source = plan(tmp_path, CRITERIA)
    check = "test ! -e temporary.txt"
    scripts = Scripts(write("a.txt", "hello\n"),
                      [say("", call("bash", command=check)),
                       say("", call("write_file", path="temporary.txt", content="one")),
                       say("", call("bash", command=check)), approval(check)],
                      [say("", call("bash", command="true")), approval("true")])
    p = project(tmp_path, source, repo, scripts, reviewer=True, require_clean_review=True)
    assert p.run() == STOPPED
    assert subjects(repo) == ["start"] and not (repo / "temporary.txt").exists()
    assert all("criteria" in r["unusable"] for r in p.state["milestones"]["m"]["reviews"])


def test_cross_project_lessons_in_workspace_reach_the_cli_without_source_content(tmp_path, repo):
    from test_project import git
    from test_workspace import request, wait_for

    source = plan(repo, 'kind = "site"\nreview = false\n' + SOLO.replace("test -f a.txt", "true"))
    git(repo, "add", source.name)
    git(repo, "commit", "-qm", "plan")
    base = tmp_path / "projects"
    folder = base / "older"
    folder.mkdir(parents=True)
    (folder / "state.json").write_text(json.dumps(prior()))
    studio = Studio(base)
    sid = studio.create({"workspace": str(repo)})["id"]
    try:
        body = request("Improve scroll motion", mode="project", plan=source.name, learn_from="older")
        studio.submit(sid, body)
        state = wait_for(studio, sid)
        assert state["status"] == "completed", studio.console(sid, body["request_id"])
        target = base / state["messages"][0]["project_id"]
        record = json.loads((target / "state.json").read_text())
        attempt = record["milestones"]["m"]["attempts"][0]
        assert set(attempt["checks"]) == {"responsive", "imagery"}
        assert "motion" in attempt["skills"]
        assert "Confidential" not in json.dumps(record)
    finally:
        studio.close()


def test_retry_preserves_first_diagnostic_and_summary(tmp_path, repo):
    command = ("echo 'ValueError: expected an invoice'; echo 'password=example_hidden'; "
               "printf '%08000d' 0; echo 'one test failed'; exit 1")
    source = plan(tmp_path, SOLO.replace("test -f a.txt", command).replace("retries = 0", "retries = 1"))
    scripts = Scripts()
    p = project(tmp_path, source, repo, scripts)
    assert p.run() == FAILED
    failure = p.state["milestones"]["m"]["last_failure"]
    assert "expected an invoice" in failure and "one test failed" in failure
    assert "example_hidden" not in failure and len(failure) < 4100
    assert failure in scripts.tasks[1]


def test_failure_timing_and_changed_causes():
    from lintel_harness.director import track_failure

    attempts = []
    for failure, count in (("A failed in 1.1s", 1), ("A failed in 3.2s", 2),
                           ("B failed in 3.2s", 1), ("B failed in 3.5s", 2)):
        attempts.append({})
        assert track_failure(attempts, "tree", "scope", failure) == count


@pytest.mark.parametrize("changed", ["brief", "tree", "task"])
def test_outage_changes_force_new_build(tmp_path, repo, changed):
    source = plan(tmp_path, SOLO)
    down = ProviderError("transient", "overloaded")
    first = project(tmp_path, source, repo, Scripts(write("a.txt", "one"), [down]), reviewer=True)
    assert first.run() == STOPPED
    if changed == "tree":
        (repo / "a.txt").write_text("new contents")
        with pytest.raises(ProjectError, match="--keep-tree"):
            project(tmp_path, source, repo, Scripts(), reviewer=True).run()
    if changed == "task":
        source = plan(tmp_path, SOLO.replace("Create", "Now create"))
    scripts = Scripts([say("Checked")], [say(verdict())])
    again = project(tmp_path, source, repo, scripts, reviewer=True,
                    keep_tree=changed == "tree", brief="New requirement" if changed == "brief" else "")
    assert again.run() == DONE
    assert "You are building" in scripts.tasks[0] and "reviewing work" in scripts.tasks[1]


def test_resumed_check_cannot_change_reviewed_tree(tmp_path, repo):
    trigger = tmp_path / "trigger"
    check = f"test -f a.txt && (test ! -f '{trigger}' || echo changed >> a.txt)"
    source = plan(tmp_path, SOLO.replace("test -f a.txt", check))
    scripts = Scripts(write("a.txt", "one"), [ProviderError("transient", "overloaded")])
    first = project(tmp_path, source, repo, scripts, reviewer=True)
    assert first.run() == STOPPED
    trigger.touch()
    again = project(tmp_path, source, repo, scripts, reviewer=True)
    assert again.run() == STOPPED
    assert len(scripts.tasks) == 2 and subjects(repo) == ["start"]
    assert "changed the work" in again.state["milestones"]["m"]["stopped_because"]


def test_transient_errors_must_be_consecutive_to_pause(tmp_path, repo):
    source = plan(tmp_path, SOLO.replace("retries = 0", "retries = 1"))
    down = [ProviderError("transient", "overloaded")]
    scripts = Scripts(down, down, [say("Not fixed yet")], down, write("a.txt", "ok"))
    p = project(tmp_path, source, repo, scripts)
    assert p.run() == DONE and len(scripts.tasks) == 5
