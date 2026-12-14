from __future__ import annotations

import json
import subprocess
import tomllib
from pathlib import Path

import pytest

from lintel_harness.cli import main
from lintel_harness.config import HarnessConfig, ModelConfig
from lintel_harness.project import (AWAITING_REVIEW, DONE, FAILED, OVER_BUDGET, STOPPED, Project,
                             ProjectError, load_plan, load_rules, parse_review, review_notes,
                             rules_cut, rules_text, seed_kit)
from lintel_harness.providers.base import ProviderError
from lintel_harness.providers.scripted import ScriptedProvider, call, say


def git(ws: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=ws, check=True, capture_output=True,
                          text=True).stdout


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    ws = tmp_path / "app"
    ws.mkdir()
    git(ws, "init", "-q", "-b", "work")
    git(ws, "config", "user.email", "dev@example.com")
    git(ws, "config", "user.name", "Dev")
    (ws / "README.md").write_text("app\n")
    (ws / "specs").mkdir()
    (ws / "specs" / "product.md").write_text("spec\n")
    git(ws, "add", "-A")
    git(ws, "commit", "-qm", "start")
    return ws


def plan(tmp_path: Path, body: str) -> Path:
    p = tmp_path / "plan.toml"
    p.write_text('name = "demo"\ngoal = "A tiny app."\nspecs = ["specs/product.md"]\n' + body)
    return p


TWO = '''
[[milestone]]
id = "first"
title = "First file"
task = "Create a.txt."
done = "test -f a.txt"

[[milestone]]
id = "second"
title = "Second file"
task = "Create b.txt."
done = "test -f b.txt"
'''


class Scripts:
    """Provider factory handing out one script per agent run and recording each run's task."""

    def __init__(self, *scripts):
        self.scripts = list(scripts)
        self.tasks: list[str] = []

    def __call__(self, mc):
        script = self.scripts.pop(0) if self.scripts else [say("Nothing to do.")]

        def first(history, tools, step=script[0]):
            self.tasks.append(history.task)
            if isinstance(step, Exception):
                raise step
            return step

        return ScriptedProvider([first, *script[1:]])


def write(path: str, content: str):
    return [say("", call("write_file", path=path, content=content)), say(f"Wrote {path}.")]


def project(tmp_path: Path, plan_path: Path, ws: Path, scripts: Scripts, **kw) -> Project:
    logs: list[str] = []
    kw.setdefault("review", lambda text: None)
    p = Project(load_plan(plan_path), ws, tmp_path / "state", ModelConfig(provider="scripted"),
                HarnessConfig(approval="auto"), provider_factory=scripts, log=logs.append, **kw)
    p.logs = logs
    return p


def subjects(ws: Path) -> list[str]:
    return git(ws, "log", "--format=%s").splitlines()


def test_milestones_run_in_order_and_commit_with_the_repo_identity(tmp_path, repo):
    s = Scripts(write("a.txt", "a\n"), write("b.txt", "b\n"))
    assert project(tmp_path, plan(tmp_path, TWO), repo, s).run() == DONE
    assert subjects(repo) == ["second: Second file", "first: First file", "start"]
    log = git(repo, "log", "-2", "--format=%an <%ae>%n%B")
    assert "Dev <dev@example.com>" in log and "Done when: test -f b.txt" in log
    assert "Co-Authored" not in log and "Claude" not in log
    assert "## first: First file (commit" in s.tasks[1] and "Wrote a.txt." in s.tasks[1]
    assert "Read these specs before changing anything:\n- specs/product.md" in s.tasks[0]
    state = json.loads((tmp_path / "state" / "state.json").read_text())
    assert [state["milestones"][m]["status"] for m in ("first", "second")] == ["passed"] * 2


def test_a_failed_check_is_retried_with_its_output(tmp_path, repo):
    body = '''
[[milestone]]
id = "fix"
task = "Make a.txt say right."
done = "grep -q right a.txt || { echo 'a.txt does not say right'; exit 1; }"
'''
    retry = [say("", call("read_file", path="a.txt")),
             say("", call("write_file", path="a.txt", content="right\n", overwrite=True)),
             say("Fixed.")]
    s = Scripts(write("a.txt", "wrong\n"), retry)
    assert project(tmp_path, plan(tmp_path, body), repo, s).run() == DONE
    assert "a.txt does not say right" in s.tasks[1]
    assert "Its changes are still in the working tree" in s.tasks[1]
    assert (repo / "a.txt").read_text() == "right\n" and subjects(repo)[0] == "fix: fix"


def test_failure_keeps_the_work_uncommitted_and_resumes(tmp_path, repo):
    body = '[[milestone]]\nid = "m"\ntask = "Create done.txt."\ndone = "test -f done.txt"\n' \
           'retries = 0\n'
    p = plan(tmp_path, body)
    first = project(tmp_path, p, repo, Scripts(write("half.txt", "x\n")))
    assert first.run() == FAILED
    assert subjects(repo) == ["start"] and (repo / "half.txt").exists()
    assert "  the builder's last words: Wrote half.txt." in first.logs, "why it failed, in its own words"
    state = json.loads((tmp_path / "state" / "state.json").read_text())
    assert "[m] failed; the builder's last words:\nWrote half.txt." in review_notes(state)
    second = project(tmp_path, p, repo, Scripts(write("done.txt", "y\n")))
    assert second.run() == DONE
    state = json.loads((tmp_path / "state" / "state.json").read_text())
    assert "last_words" not in state["milestones"]["m"] and "last words" not in review_notes(state)
    assert set(git(repo, "show", "--name-only", "--format=", "HEAD").split()) == {
        "done.txt", "half.txt"}


FIXED = ('protect = ["specs/**"]\n[[milestone]]\nid = "m"\ntask = "Create a.txt."\n'
         'done = "test -f a.txt && grep -q fixed specs/product.md"\nretries = 0\n')


def owner_fix(repo):
    (repo / "specs" / "product.md").write_text("fixed\n")
    git(repo, "commit", "-qm", "test: the owner's fix", "--", "specs/product.md")


def test_a_protected_file_the_owner_fixed_between_runs_is_kept_on_their_word(tmp_path, repo):
    p = plan(tmp_path, FIXED)
    assert project(tmp_path, p, repo, Scripts(write("a.txt", "a\n"))).run() == FAILED
    owner_fix(repo)
    with pytest.raises(ProjectError, match=r"1 new commit\(s\) since milestone m stopped: \w+ test: the "
                                           r"owner's fix.*--keep-commits"):
        project(tmp_path, p, repo, Scripts()).run()
    assert (repo / "specs" / "product.md").read_text() == "fixed\n", "a refusal changes nothing"
    again = project(tmp_path, p, repo, Scripts(), keep_commits=True)
    assert again.run() == DONE and any("continuing from" in line for line in again.logs)
    assert subjects(repo)[:2] == ["m: m", "test: the owner's fix"]
    assert git(repo, "show", "--name-only", "--format=", "HEAD").split() == ["a.txt"]
    assert (repo / "specs" / "product.md").read_text() == "fixed\n"


def test_an_agents_commit_is_never_taken_for_the_owners(tmp_path, repo):
    p = plan(tmp_path, FIXED)
    limit = ProviderError("usage_limit", "claude -p error: You've hit your limit")
    tamper = [say("", call("bash", command="echo fixed > specs/product.md && touch a.txt && git add -A "
                                            "&& git commit -qm 'agent commit'")), limit]
    first = project(tmp_path, p, repo, Scripts(tamper))
    assert first.run() == STOPPED and subjects(repo) == ["start"], "a stop folds the agent's commits"
    assert (repo / "a.txt").exists() and (repo / "specs" / "product.md").read_text() == "fixed\n"
    state = json.loads((tmp_path / "state" / "state.json").read_text())["milestones"]["m"]
    assert state["left_at"] == state["base"]
    again = project(tmp_path, p, repo, Scripts(), keep_commits=True)
    assert again.run() == FAILED, "nothing moved since the stop, so there is nothing to keep"
    assert (repo / "specs" / "product.md").read_text() == "spec\n", "and the protected file is put back"
    saved = tmp_path / "state" / "state.json"
    old = json.loads(saved.read_text())
    del old["milestones"]["m"]["left_at"]  # as after a crash: nobody saw where the branch stood
    saved.write_text(json.dumps(old))
    owner_fix(repo)
    assert project(tmp_path, p, repo, Scripts(), keep_commits=True).run() == FAILED
    assert (repo / "specs" / "product.md").read_text() == "spec\n", "after a crash a commit on top is not kept"


def test_commits_on_top_of_the_agents_own_cannot_be_kept(tmp_path, repo):
    p = plan(tmp_path, FIXED)
    assert project(tmp_path, p, repo, Scripts(write("a.txt", "a\n"))).run() == FAILED
    git(repo, "commit", "-qm", "left behind", "--allow-empty")
    saved = tmp_path / "state" / "state.json"
    old = json.loads(saved.read_text())
    old["milestones"]["m"]["left_at"] = git(repo, "rev-parse", "HEAD").strip()  # a stop that could not fold
    saved.write_text(json.dumps(old))
    owner_fix(repo)
    with pytest.raises(ProjectError, match="cannot be kept apart"):
        project(tmp_path, p, repo, Scripts(), keep_commits=True).run()


def test_redo_does_not_build_on_commits_nobody_checked(tmp_path, repo):
    p = plan(tmp_path, FIXED)
    assert project(tmp_path, p, repo, Scripts(write("a.txt", "a\n"))).run() == FAILED
    owner_fix(repo)
    with pytest.raises(ProjectError, match="--redo would build on them unchecked"):
        project(tmp_path, p, repo, Scripts()).run(redo="m")
    git(repo, "stash", "-q", "--include-untracked")
    assert project(tmp_path, p, repo, Scripts(write("a.txt", "a\n")), keep_commits=True).run(redo="m") == DONE


def test_a_failed_builders_last_words_hide_what_looks_like_a_credential(tmp_path, repo):
    from lintel_harness.project import redact
    body = '[[milestone]]\nid = "m"\ntask = "Create done.txt."\ndone = "test -f done.txt"\nretries = 0\n'
    said = "Could not connect: postgres://app:hunter2@db:5432/x with API_KEY=abc123def456ghi; 3 tokens: 12 used."
    first = project(tmp_path, plan(tmp_path, body), repo, Scripts([say(said)]))
    assert first.run() == FAILED
    line = next(x for x in first.logs if "last words" in x)
    assert "hunter2" not in line and "abc123def456ghi" not in line
    assert "postgres://app:***@db:5432/x with API_KEY=***; 3 tokens: 12 used." in line
    state = (tmp_path / "state" / "state.json").read_text()
    assert "hunter2" not in state and "abc123def456ghi" not in state
    assert redact("Authorization: Bearer abcdefghijkl and sk-live-0123456789abcdefXYZ") == \
        "Authorization: Bearer *** and ***"
    assert redact("The token count is 5 and the test cannot pass.") == "The token count is 5 and the test cannot pass."


def test_checkpoint_waits_for_review_then_continues(tmp_path, repo):
    p = plan(tmp_path, TWO.replace('done = "test -f a.txt"', 'done = "test -f a.txt"\n'
                                   'checkpoint = true'))
    s = Scripts(write("a.txt", "a\n"))
    assert project(tmp_path, p, repo, s).run() == AWAITING_REVIEW
    assert len(s.tasks) == 1 and subjects(repo)[0] == "first: First file"
    s2 = Scripts(write("b.txt", "b\n"))
    assert project(tmp_path, p, repo, s2, yes=True).run() == DONE
    assert len(s2.tasks) == 1 and subjects(repo)[0] == "second: Second file"


def test_protected_paths_are_restored_and_the_attempt_retried(tmp_path, repo):
    body = 'protect = ["specs/**"]\n' + TWO.split("[[milestone]]")[0] + \
        "[[milestone]]" + TWO.split("[[milestone]]")[1]
    tamper = [say("", call("read_file", path="specs/product.md")),
              say("", call("write_file", path="specs/product.md", content="easier\n",
                           overwrite=True)),
              say("", call("write_file", path="specs/new.md", content="x\n")),
              say("Changed the spec.")]
    s = Scripts(tamper, write("a.txt", "a\n"))
    proj = project(tmp_path, plan(tmp_path, body), repo, s)
    assert proj.run() == DONE
    assert (repo / "specs" / "product.md").read_text() == "spec\n"
    assert not (repo / "specs" / "new.md").exists()
    assert "protected paths changed" in s.tasks[1]
    assert git(repo, "show", "--name-only", "--format=", "HEAD").split() == ["a.txt"]


def test_agent_commits_fold_into_one_milestone_commit(tmp_path, repo):
    agent = [say("", call("write_file", path="a.txt", content="a\n")),
             say("", call("bash", command="git add -A && git commit -qm 'agent commit'")),
             say("Done.")]
    body = TWO.split("[[milestone]]")[0] + "[[milestone]]" + TWO.split("[[milestone]]")[1]
    assert project(tmp_path, plan(tmp_path, body), repo, Scripts(agent)).run() == DONE
    assert subjects(repo) == ["first: First file", "start"]


@pytest.mark.parametrize("command, why", [
    ("git config core.pager cat", "changed git config"),
    ("git commit -q --amend -m rewritten", "history was rewritten"),
    ("git switch -q -c elsewhere", "switched away"),
])
def test_git_tampering_stops_without_committing(tmp_path, repo, command, why):
    agent = [say("", call("write_file", path="a.txt", content="a\n")),
             say("", call("bash", command=command)), say("Done.")]
    body = TWO.split("[[milestone]]")[0] + "[[milestone]]" + TWO.split("[[milestone]]")[1]
    proj = project(tmp_path, plan(tmp_path, body), repo, Scripts(agent))
    assert proj.run() == STOPPED
    assert any(why in line for line in proj.logs)
    assert "first: First file" not in git(repo, "log", "--all", "--format=%s")


def test_budget_stops_before_the_next_attempt(tmp_path, repo):
    body = '[[milestone]]\nid = "m"\ntask = "t"\ndone = "false"\nretries = 3\n'
    proj = project(tmp_path, plan(tmp_path, body), repo, Scripts(), max_cost=1e-9)
    assert proj.run() == OVER_BUDGET
    assert len(proj.state["milestones"]["m"]["attempts"]) == 1


def test_a_check_that_already_passes_is_flagged(tmp_path, repo):
    body = '[[milestone]]\nid = "m"\ntask = "t"\ndone = "true"\n'
    proj = project(tmp_path, plan(tmp_path, body), repo, Scripts())
    assert proj.run() == DONE
    assert "already passed before any work" in proj.state["milestones"]["m"]["warning"]


def test_preflight_refuses_unsafe_starts(tmp_path, repo):
    p = plan(tmp_path, TWO)
    git(repo, "switch", "-q", "-c", "main")
    with pytest.raises(ProjectError, match="main"):
        project(tmp_path, p, repo, Scripts()).run()
    git(repo, "switch", "-q", "work")
    (repo / "stray.txt").write_text("x")
    with pytest.raises(ProjectError, match="uncommitted"):
        project(tmp_path, p, repo, Scripts()).run()
    plain = tmp_path / "plain"
    plain.mkdir()
    with pytest.raises(ProjectError, match="not a git repository"):
        project(tmp_path / "p2", p, plain, Scripts()).run()


@pytest.mark.parametrize("body, match", [
    ('[[milestone]]\nid = "a"\ntask = "t"\n', "done"),
    ('[[milestone]]\nid = "a"\ntask = "t"\ndone = "x"\n[[milestone]]\nid = "a"\ntask = "t"\n'
     'done = "x"\n', "duplicate"),
    ('[[milestone]]\nid = "a"\ntask = "t"\ntask_file = "f"\ndone = "x"\n', "exactly one"),
    ('[[milestone]]\nid = "a"\ntask = "t"\ndone = "x"\nchekpoint = true\n', "unknown keys"),
    ('[[milestone]]\nid = "bad id"\ntask = "t"\ndone = "x"\n', "id must be"),
])
def test_plan_validation(tmp_path, body, match):
    with pytest.raises(ProjectError, match=match):
        load_plan(plan(tmp_path, body))


def test_task_file_is_read_relative_to_the_plan(tmp_path):
    (tmp_path / "tasks").mkdir()
    (tmp_path / "tasks" / "a.md").write_text("Do the thing.\n")
    p = load_plan(plan(tmp_path, '[[milestone]]\nid = "a"\ntask_file = "tasks/a.md"\n'
                       'done = "true"\n'))
    assert p.milestones[0].task == "Do the thing."


def test_dry_run_calls_nothing(tmp_path, repo, capsys):
    p = plan(tmp_path, TWO)
    s = Scripts()
    proj = project(tmp_path, p, repo, s)
    assert proj.dry_run() == DONE
    assert s.tasks == [] and any("prompt for the next milestone" in line for line in proj.logs)
    assert main(["project", str(p), "-w", str(repo), "--provider", "scripted", "--dry-run",
                 "--out", str(tmp_path / "cli")]) == DONE
    assert "Current milestone (1 of 2): first: First file" in capsys.readouterr().out


def test_resume_refuses_a_different_branch_or_rewritten_history(tmp_path, repo):
    p = plan(tmp_path, TWO)
    assert project(tmp_path, p, repo, Scripts(write("a.txt", "a\n"),
                                             write("b.txt", "b\n"))).run() == DONE
    git(repo, "switch", "-q", "-c", "other")
    with pytest.raises(ProjectError, match="saved state is for branch work"):
        project(tmp_path, p, repo, Scripts()).run()
    git(repo, "switch", "-q", "work")
    git(repo, "reset", "-q", "--hard", "HEAD~2")
    with pytest.raises(ProjectError, match="no longer in work's history"):
        project(tmp_path, p, repo, Scripts()).run()
    proj = project(tmp_path, p, repo, Scripts(write("a.txt", "a\n"), write("b.txt", "b\n")))
    proj.redo("first")
    assert proj.run() == DONE and subjects(repo)[:2] == ["second: Second file",
                                                         "first: First file"]


def test_a_done_check_that_edits_git_config_stops_before_commit(tmp_path, repo):
    body = ('[[milestone]]\nid = "m"\ntask = "t"\n'
            'done = "test -f a.txt && git config core.pager cat"\n')
    proj = project(tmp_path, plan(tmp_path, body), repo, Scripts(write("a.txt", "a\n")))
    assert proj.run() == STOPPED
    assert any("done-check changed git config" in line for line in proj.logs)
    assert subjects(repo) == ["start"]


ONE = '[[milestone]]\nid = "m"\ntitle = "M"\ntask = "Create a.txt."\ndone = "test -f a.txt"\n'


def test_state_inside_the_repository_is_refused(tmp_path, repo):
    with pytest.raises(ProjectError, match="inside the repository"):
        Project(load_plan(plan(tmp_path, ONE)), repo, repo / "runs" / "state",
                ModelConfig(provider="scripted"), HarnessConfig(approval="auto"),
                provider_factory=Scripts())


@pytest.mark.parametrize("check, why", [
    ("test -f a.txt && echo hacked > specs/product.md", "protected paths changed"),
    ("test -f a.txt && git switch -q -c sneaky", "switched away"),
])
def test_a_done_check_cannot_slip_changes_past_the_guards(tmp_path, repo, check, why):
    body = f'protect = ["specs/**"]\n[[milestone]]\nid = "m"\ntask = "t"\ndone = "{check}"\n' \
           'retries = 0\n'
    proj = project(tmp_path, plan(tmp_path, body), repo, Scripts(write("a.txt", "a\n")))
    assert proj.run() in (FAILED, STOPPED)
    assert any(why in line for line in proj.logs)
    assert (repo / "specs" / "product.md").read_text() == "spec\n"
    assert "m: m" not in git(repo, "log", "--all", "--format=%s")


def test_linked_worktree_config_is_guarded(tmp_path, repo):
    wt = tmp_path / "wt"
    git(repo, "worktree", "add", "-q", "-b", "wt-branch", str(wt))
    agent = [say("", call("write_file", path="a.txt", content="a\n")),
             say("", call("bash", command="git config core.pager cat")), say("Done.")]
    proj = project(tmp_path, plan(tmp_path, ONE), wt, Scripts(agent))
    assert proj.run() == STOPPED and any("changed git config" in x for x in proj.logs)


def test_only_one_project_run_per_repository(tmp_path, repo):
    p = plan(tmp_path, ONE)
    first = project(tmp_path, p, repo, Scripts())
    with first._exclusive(), pytest.raises(ProjectError, match="another lintel project run"):
        project(tmp_path / "other", p, repo, Scripts()).run()


def test_a_crashed_attempt_is_recovered_on_resume(tmp_path, repo):
    p = plan(tmp_path, ONE)
    proj = project(tmp_path, p, repo, Scripts())
    crashed = tmp_path / "state" / "01-m" / "attempt-1"
    crashed.mkdir(parents=True)
    (crashed / "result.json").write_text(json.dumps({"cost_usd": 0.25, "cost_complete": True}))
    proj.state["milestones"]["m"] = {"status": "running", "attempts": [],
                                     "running": {"attempt": 1, "run_dir": str(crashed)}}
    proj._save()
    (repo / "half.txt").write_text("left by the crashed attempt\n")
    resumed = project(tmp_path, p, repo, Scripts(write("a.txt", "a\n")))
    with pytest.raises(ProjectError, match="no snapshot"):
        resumed.run()
    assert (repo / "half.txt").exists() and subjects(repo) == ["start"]
    git(repo, "stash", "push", "-u")
    assert resumed.run() == DONE
    attempts = resumed.state["milestones"]["m"]["attempts"]
    assert attempts[0]["stop_reason"] == "crashed" and resumed.state["spent_usd"] >= 0.25


def test_completed_project_refuses_a_detached_head(tmp_path, repo):
    p = plan(tmp_path, ONE)
    assert project(tmp_path, p, repo, Scripts(write("a.txt", "a\n"))).run() == DONE
    git(repo, "checkout", "-q", "--detach")
    with pytest.raises(ProjectError, match="detached"):
        project(tmp_path, p, repo, Scripts()).run()


def test_a_no_change_milestone_still_records_a_checkable_commit(tmp_path, repo):
    body = '[[milestone]]\nid = "m"\ntask = "t"\ndone = "true"\n'
    proj = project(tmp_path, plan(tmp_path, body), repo, Scripts())
    assert proj.run() == DONE
    rec = proj.state["milestones"]["m"]
    assert rec["no_changes"] and rec["commit"] == git(repo, "rev-parse", "HEAD").strip()


def test_an_interrupted_agent_stops_the_project_and_is_charged(tmp_path, repo):
    def boom(history, tools):
        raise KeyboardInterrupt

    proj = project(tmp_path, plan(tmp_path, ONE), repo,
                   Scripts([say("", call("write_file", path="a.txt", content="a\n")), boom]))
    assert proj.run() == STOPPED and subjects(repo) == ["start"]
    (attempt,) = proj.state["milestones"]["m"]["attempts"]
    assert attempt["stop_reason"] == "interrupted" and attempt["cost_usd"] > 0


def test_a_run_cap_stays_in_force_under_a_project_budget(tmp_path, repo):
    agent = [say("", call("write_file", path="a.txt", content="a\n")),
             say("", call("list_files")), say("Done.")]
    logs: list[str] = []
    proj = Project(load_plan(plan(tmp_path, ONE.replace('done = "test -f a.txt"',
                                                       'done = "false"\nretries = 0'))),
                   repo, tmp_path / "state", ModelConfig(provider="scripted"),
                   HarnessConfig(approval="auto", max_cost_usd=0.00005), max_cost=100.0,
                   provider_factory=Scripts(agent), log=logs.append, review=lambda t: None)
    proj.run()
    assert proj.state["milestones"]["m"]["attempts"][0]["stop_reason"] == "budget"


def test_redo_and_state_changes_wait_for_the_lock(tmp_path, repo):
    p = plan(tmp_path, ONE)
    assert project(tmp_path, p, repo, Scripts(write("a.txt", "a\n"))).run() == DONE
    holder = project(tmp_path, p, repo, Scripts())
    with holder._exclusive():
        with pytest.raises(ProjectError, match="another lintel project run"):
            project(tmp_path, p, repo, Scripts()).redo("m")
        with pytest.raises(ProjectError, match="another lintel project run"):
            project(tmp_path, p, repo, Scripts()).run(redo="m")
    state = json.loads((tmp_path / "state" / "state.json").read_text())
    assert state["milestones"]["m"]["status"] == "passed"  # nothing was erased


def test_crash_before_result_json_recovers_cost_from_events(tmp_path, repo):
    p = plan(tmp_path, ONE)
    proj = project(tmp_path, p, repo, Scripts())
    crashed = tmp_path / "state" / "01-m" / "attempt-1"
    crashed.mkdir(parents=True)
    (crashed / "events.jsonl").write_text(
        json.dumps({"type": "model_call", "cost_usd": 0.1}) + "\n"
        + json.dumps({"type": "summary_call", "cost_usd": 0.05}) + "\n{torn")
    proj.state["milestones"]["m"] = {"status": "running", "attempts": [],
                                     "running": {"attempt": 1, "run_dir": str(crashed)}}
    proj._save()
    resumed = project(tmp_path, p, repo, Scripts(write("a.txt", "a\n")))
    assert resumed.run() == DONE
    assert resumed.state["milestones"]["m"]["attempts"][0]["cost_usd"] == pytest.approx(0.15)
    assert resumed.state["cost_unknown"]  # an in-flight request may have been billed too


def test_budgeted_project_stops_when_spend_is_uncertain(tmp_path, repo):
    proj = project(tmp_path, plan(tmp_path, ONE), repo, Scripts(write("a.txt", "a\n")),
                   max_cost=100.0)
    proj.state["cost_unknown"] = True
    proj._save()
    assert proj.run() == OVER_BUDGET
    assert any("not fully known" in line for line in proj.logs)


def test_recovery_keeps_a_saved_results_cost_uncertainty(tmp_path, repo):
    p = plan(tmp_path, ONE)
    proj = project(tmp_path, p, repo, Scripts())
    crashed = tmp_path / "state" / "01-m" / "attempt-1"
    crashed.mkdir(parents=True)
    (crashed / "result.json").write_text(json.dumps({"cost_usd": 1.25, "cost_complete": False}))
    proj.state["milestones"]["m"] = {"status": "running", "attempts": [],
                                     "running": {"attempt": 1, "run_dir": str(crashed)}}
    proj._save()
    resumed = project(tmp_path, p, repo, Scripts(write("a.txt", "a\n")))
    resumed.run()
    assert resumed.state["cost_unknown"] and resumed.state["spent_usd"] >= 1.25


def test_redo_still_recovers_a_crashed_attempts_cost(tmp_path, repo):
    p = plan(tmp_path, ONE)
    proj = project(tmp_path, p, repo, Scripts())
    crashed = tmp_path / "state" / "01-m" / "attempt-1"
    crashed.mkdir(parents=True)
    (crashed / "events.jsonl").write_text(json.dumps({"type": "model_call", "cost_usd": 0.5})
                                          + "\n")
    proj.state["milestones"]["m"] = {"status": "running", "attempts": [],
                                     "running": {"attempt": 1, "run_dir": str(crashed)}}
    proj._save()
    resumed = project(tmp_path, p, repo, Scripts(write("a.txt", "a\n")))
    resumed.run(redo="m")
    assert resumed.state["cost_unknown"] and resumed.state["spent_usd"] >= 0.5


def test_a_redo_never_reuses_an_old_attempt_dir(tmp_path, repo):
    from lintel_harness.project import _fresh_dir

    parent = tmp_path / "01-m"
    (parent / "attempt-1").mkdir(parents=True)
    (parent / "attempt-1" / "result.json").write_text('{"cost_usd": 1, "cost_complete": true}')
    fresh = _fresh_dir(parent, "attempt-1")
    assert fresh.name == "attempt-1-r2" and not fresh.exists()


def test_a_removed_milestones_crashed_spend_still_counts(tmp_path, repo):
    p = plan(tmp_path, ONE)
    proj = project(tmp_path, p, repo, Scripts())
    crashed = tmp_path / "state" / "gone" / "attempt-1"
    crashed.mkdir(parents=True)
    (crashed / "events.jsonl").write_text(json.dumps({"type": "model_call", "cost_usd": 5.0})
                                          + "\n")
    proj.state["milestones"]["gone"] = {"status": "running", "attempts": [],
                                        "running": {"attempt": 1, "run_dir": str(crashed)}}
    proj._save()
    resumed = project(tmp_path, p, repo, Scripts(write("a.txt", "a\n")))
    resumed.run()
    assert resumed.state["spent_usd"] >= 5.0 and resumed.state["cost_unknown"]


SOLO = '[[milestone]]\nid = "m"\ntask = "Create a.txt."\ndone = "test -f a.txt"\nretries = 0\n'
FLAG = "claude -p error: API Error: Opus 5.5's safeguards flagged this message"


def test_a_backend_failure_is_not_one_of_the_retries_and_the_prompt_tells_the_truth(tmp_path,
                                                                                    repo):
    s = Scripts([ProviderError("flagged", FLAG)], write("a.txt", "a\n"))
    p = project(tmp_path, plan(tmp_path, SOLO), repo, s)
    assert p.run() == DONE and subjects(repo)[0] == "m: m"  # retries = 0, yet it ran again
    assert "was cut short before it finished (the model's safety filter stopped a step)" \
        in s.tasks[1]
    assert "left no changes in the working tree" in s.tasks[1]
    assert "still in the working tree" not in s.tasks[1]
    rec = json.loads((tmp_path / "state" / "state.json").read_text())["milestones"]["m"]
    assert [a.get("cut_short") for a in rec["attempts"]] == ["flagged", None]
    assert rec["cut_short"] is None


def test_a_cut_short_attempt_that_left_work_says_so(tmp_path, repo):
    half = [say("", call("write_file", path="half.txt", content="x\n")),
            ProviderError("transient", "claude -p error: overloaded")]
    s = Scripts(half, write("a.txt", "a\n"))
    assert project(tmp_path, plan(tmp_path, SOLO), repo, s).run() == DONE
    assert "the model backend kept failing" in s.tasks[1]
    assert "Its changes are still in the working tree; continue from them." in s.tasks[1]


def test_repeated_backend_failures_stop_resumably_instead_of_failing(tmp_path, repo):
    flagged = [[ProviderError("flagged", FLAG)] for _ in range(3)]
    p = project(tmp_path, plan(tmp_path, SOLO), repo, Scripts(*flagged, write("a.txt", "a\n")))
    assert p.run() == STOPPED and "3 times in a row" in p.logs[-1]
    state = json.loads((tmp_path / "state" / "state.json").read_text())
    assert state["milestones"]["m"]["status"] == "stopped"
    again = project(tmp_path, plan(tmp_path, SOLO), repo, Scripts(write("a.txt", "a\n")))
    assert again.run() == DONE


def test_waiting_on_the_usage_limit_resumes_without_a_person(tmp_path, repo):
    limit = [say("", call("write_file", path="half.txt", content="x\n")),
             ProviderError("usage_limit", "claude -p error: You've hit your limit")]
    slept: list[float] = []
    s = Scripts(limit, list(limit), write("a.txt", "a\n"))
    p = project(tmp_path, plan(tmp_path, SOLO), repo, s)
    assert p.run_waiting(1800, 5, sleep=slept.append) == DONE
    assert slept == [1800, 1800] and len(s.tasks) == 3
    assert sum("usage limit reached at" in x and "of 5)" in x for x in p.logs) == 2
    q = project(tmp_path / "q", plan(tmp_path, SOLO.replace('"m"', '"n"').replace("a.txt", "c.txt")),
                repo, Scripts(list(limit), list(limit)))
    assert q.run_waiting(60, 1, sleep=slept.append) == STOPPED, "gives up after max_waits"
    failing = project(tmp_path / "f", plan(tmp_path, SOLO.replace('"m"', '"o"').replace(
        "test -f a.txt", "false")), repo, Scripts())
    git(repo, "checkout", "-q", "--", ".")
    git(repo, "clean", "-qfd")
    assert failing.run_waiting(60, 3, sleep=slept.append) == FAILED and len(slept) == 3, \
        "only a usage limit is waited on"


def test_the_builders_notes_file_is_named_and_survives_markdown_protection(tmp_path, repo):
    body = 'notes_file = "docs/NOTES.md"\nprotect = ["**/*.md"]\n' + SOLO
    run = [say("", call("write_file", path="a.txt", content="a\n")),
           say("", call("write_file", path="docs/NOTES.md", content="Money is whole coins.\n")),
           say("Done.")]
    s = Scripts(run)
    assert project(tmp_path, plan(tmp_path, body), repo, s).run() == DONE
    assert "builders' own notes are in `docs/NOTES.md`" in s.tasks[0]
    assert "(except `docs/NOTES.md`)" in s.tasks[0]
    assert (repo / "docs/NOTES.md").read_text() == "Money is whole coins.\n", "kept, not reverted"
    assert "docs/NOTES.md" in git(repo, "show", "--name-only", "--format=", "HEAD")
    for bad in ('"/etc/notes.md"', '" /tmp/outside.md"', '"../notes.md"', '"docs/../../n.md"', '""',
                "3", '"tests/test_gate.py"', '"notes"'):
        with pytest.raises(ProjectError, match="notes_file"):
            load_plan(plan(tmp_path, f"notes_file = {bad}\n" + SOLO))
    with pytest.raises(ProjectError, match="which this plan protects"):
        load_plan(plan(tmp_path, 'notes_file = "tests/NOTES.md"\nprotect = ["tests/**"]\n' + SOLO))
    with pytest.raises(ProjectError, match="which this plan protects"):
        load_plan(plan(tmp_path, 'notes_file = "spec/n.txt"\n' + SOLO + 'protect = ["spec/**"]\n'))
    late = load_plan(plan(tmp_path, 'notes_file = "fixtures/n.txt"\n' + SOLO))
    late.protect.append("fixtures/**")  # as LINTEL_PROTECT does, after the plan is read
    with pytest.raises(ProjectError, match="which is protected"):
        Project(late, repo, tmp_path / "late", ModelConfig(provider="scripted"),
                HarnessConfig(approval="auto"), provider_factory=Scripts())
    assert load_plan(plan(tmp_path, 'notes_file = "./docs//NOTES.md"\n' + SOLO)).notes_file == \
        "docs/NOTES.md", "stored as git names it, so the exemption still matches"
    (repo / "docs").mkdir(exist_ok=True)
    (repo / "docs" / "LINK.md").symlink_to("/etc/hosts")
    with pytest.raises(ProjectError, match="does not stay inside"):
        project(tmp_path / "s", plan(tmp_path, 'notes_file = "docs/LINK.md"\n' + SOLO), repo, Scripts())
    (repo / "real").mkdir()
    (repo / "linked").symlink_to("real")
    with pytest.raises(ProjectError, match="does not stay inside"):
        project(tmp_path / "s", plan(tmp_path, 'notes_file = "linked/NOTES.md"\n' + SOLO), repo, Scripts())


def test_a_review_the_backend_cut_short_is_never_skipped(tmp_path, repo):
    down = ProviderError("transient", "claude -p error: Can't reach the API server (ENOTFOUND)")
    slept: list[float] = []
    s = Scripts(write("a.txt", "a\n"), [down], [say("Still done.")], [say(verdict())])
    p = project(tmp_path, plan(tmp_path, SOLO), repo, s, reviewer=True)
    assert p.run_waiting(600, 3, sleep=slept.append) == DONE and slept == [600]
    assert subjects(repo)[0] == "m: m" and len(s.tasks) == 4, "build, broken review, build, review"
    assert any("model backend unreachable at" in x for x in p.logs)
    assert "You are reviewing work" in s.tasks[3]
    git(repo, "rm", "-q", "a.txt")
    git(repo, "commit", "-qm", "again")
    fatal = Scripts(write("a.txt", "a\n"), [ProviderError("fatal", "claude -p error: not signed in")])
    q = project(tmp_path / "q", plan(tmp_path, SOLO), repo, fatal, reviewer=True)
    assert q.run_waiting(600, 3, sleep=slept.append) == STOPPED and slept == [600], \
        "an error waiting cannot cure stops for a person, and still commits nothing"
    assert subjects(repo)[0] == "again"


def test_prove_red_names_checks_that_already_pass_and_builds_nothing(tmp_path, repo):
    body = TWO.replace('done = "test -f b.txt"', 'done = "true"')
    s = Scripts()
    p = project(tmp_path, plan(tmp_path, body), repo, s)
    assert p.prove_red() == FAILED and not s.tasks and subjects(repo) == ["start"]
    assert any("first" in x and "fails now" in x for x in p.logs)
    assert any("second" in x and "ALREADY PASSES" in x for x in p.logs)
    assert project(tmp_path, plan(tmp_path, TWO), repo, Scripts()).prove_red() == DONE
    leaky = TWO.replace('done = "test -f a.txt"', 'done = "touch ready; false"').replace(
        'done = "test -f b.txt"', 'done = "test -f ready"')
    q = project(tmp_path, plan(tmp_path, leaky), repo, Scripts())
    assert q.prove_red() == DONE, "what the first check left behind must not pass the second"
    assert git(repo, "status", "--porcelain") == "" and not (repo / "ready").exists()
    (repo / ".gitignore").write_text("build/\ncache.txt\n")
    (repo / "cache.txt").write_text("mine")
    git(repo, "add", ".gitignore")
    git(repo, "commit", "-qm", "ignore build output")
    hidden = TWO.replace('done = "test -f a.txt"', 'done = "mkdir -p build; touch build/ready; false"').replace(
        'done = "test -f b.txt"', 'done = "test -f build/ready"')
    h = project(tmp_path, plan(tmp_path, hidden), repo, Scripts())
    assert h.prove_red() == DONE, "an ignored file the first check made must not pass the second"
    assert not (repo / "build").exists() and (repo / "cache.txt").read_text() == "mine"
    (repo / "stray.txt").write_text("x")
    git(repo, "config", "status.showUntrackedFiles", "no")  # git then calls this tree clean
    with pytest.raises(ProjectError, match="clean working tree"):
        q.prove_red()
    assert (repo / "stray.txt").read_text() == "x", "a file git was told not to list is still not removed"
    git(repo, "config", "--unset", "status.showUntrackedFiles")
    (repo / "stray.txt").unlink()


def test_old_milestone_notes_shrink_to_a_line_so_prompts_stay_bounded(tmp_path, repo):
    n = 9
    body = "".join(f'[[milestone]]\nid = "m{i}"\ntask = "Create f{i}.txt."\n'
                   f'done = "test -f f{i}.txt"\n' for i in range(n))
    runs = [[say("", call("write_file", path=f"f{i}.txt", content="x\n")),
             say(f"Headline {i}.\nDETAIL-{i} " + "more " * 30)] for i in range(n)]
    s = Scripts(*runs)
    assert project(tmp_path, plan(tmp_path, body), repo, s).run() == DONE
    last = s.tasks[-1]
    assert all(f"Headline {i}." in last for i in range(n - 1)), "every earlier milestone is named"
    assert "DETAIL-0" not in last and "DETAIL-1" not in last, "the oldest keep one line"
    assert all(f"DETAIL-{i}" in last for i in range(2, n - 1)), "the newest six stay in full"


def test_a_usage_limit_pauses_the_project_until_it_is_run_again(tmp_path, repo):
    limit = [say("", call("write_file", path="half.txt", content="x\n")),
             ProviderError("usage_limit", "claude -p error: You've hit your limit")]
    s = Scripts(limit, write("a.txt", "a\n"))
    p = project(tmp_path, plan(tmp_path, SOLO), repo, s)
    assert p.run() == STOPPED and len(s.tasks) == 1  # no second attempt against the limit
    assert "usage limit was reached; run the same command again" in p.logs[-1]
    assert (repo / "half.txt").exists() and subjects(repo) == ["start"]
    again = project(tmp_path, plan(tmp_path, SOLO), repo, Scripts(write("a.txt", "a\n")))
    assert again.run() == DONE
    assert set(git(repo, "show", "--name-only", "--format=", "HEAD").split()) == {
        "a.txt", "half.txt"}


def test_later_milestones_get_each_earlier_summary_not_a_300_character_stub(tmp_path, repo):
    long = "Added the parser in app/parse.py. " * 20 + "The CLI command is `app parse FILE`."
    first = [say("", call("write_file", path="a.txt", content="a\n")), say(long)]
    s = Scripts(first, write("b.txt", "b\n"))
    assert project(tmp_path, plan(tmp_path, TWO), repo, s).run() == DONE
    assert "The CLI command is `app parse FILE`." in s.tasks[1]
    assert "Finish with a short summary for whoever builds the next milestone" in s.tasks[0]


def test_project_defaults_to_a_larger_window_and_a_fallback_model(tmp_path, repo, monkeypatch):
    import lintel_harness.cli as cli

    seen = {}

    class Fake:
        def __init__(self, plan, ws, out, mc, cfg, **kw):
            seen.update(mc=mc, cfg=cfg)
            self.state = {"milestones": {}}

        def dry_run(self):
            return DONE

    monkeypatch.setattr("lintel_harness.project.Project", Fake)
    args = ["project", str(plan(tmp_path, TWO)), "-w", str(repo), "--dry-run"]
    assert cli.main(args) == DONE
    assert seen["cfg"].context_window == 200_000
    assert seen["mc"].extra == {"sessions": True, "fallback_model": "auto"}
    assert cli.main([*args, "--context-window", "64k", "--no-sessions", "--fallback-model",
                     "none"]) == DONE
    assert seen["cfg"].context_window == 64_000 and seen["mc"].extra == {"sessions": False}


def verdict(blocking=(), later=()):
    return "Checked the diff.\n```json\n" + json.dumps(
        {"blocking": list(blocking), "later": list(later)}) + "\n```"


BUG = {"where": "a.txt:1", "problem": "a.txt is empty of the greeting the task asks for",
       "evidence": "cat a.txt printed only a newline"}
LATER = {"where": "", "problem": "the task does not say which language to greet in",
         "evidence": ""}


def test_a_review_sends_real_defects_back_before_the_commit(tmp_path, repo):
    reviewer = [say("", call("write_file", path="scratch.txt", content="reviewer was here\n")),
                say("", call("bash", command="echo tampered > a.txt")),
                say(verdict([BUG], [LATER]))]
    fix = [say("", call("read_file", path="a.txt")),
           say("", call("write_file", path="a.txt", content="hello\n", overwrite=True)),
           say("Fixed the greeting.")]
    s = Scripts(write("a.txt", "\n"), reviewer, fix, [say(verdict())])
    p = project(tmp_path, plan(tmp_path, SOLO + "checkpoint = true\n"), repo, s, reviewer=True,
                review=lambda text: seen.append(text) or True)
    seen: list[str] = []
    assert p.run() == DONE
    assert "You are reviewing work another engineer has just finished" in s.tasks[1]
    assert "Create a.txt." in s.tasks[1] and "a.txt |" in s.tasks[1]
    assert "an independent reviewer found the problems below" in s.tasks[2]
    assert "1. a.txt is empty of the greeting the task asks for (a.txt:1)" in s.tasks[2]
    assert "did not pass" not in s.tasks[2]  # the check passed; this is not a failed attempt
    assert (repo / "a.txt").read_text() == "hello\n" and not (repo / "scratch.txt").exists()
    assert git(repo, "show", "--name-only", "--format=", "HEAD").split() == ["a.txt"]
    assert git(repo, "status", "--porcelain") == ""
    state = json.loads((tmp_path / "state" / "state.json").read_text())
    rec = state["milestones"]["m"]
    assert len(rec["attempts"]) == 2 and rec["review_findings"] is None
    assert rec["reviews"][0]["blocking"] == [BUG] and rec["reviews"][0]["later"] == [LATER]
    assert state["spent_usd"] == pytest.approx(sum(
        x["cost_usd"] for x in rec["attempts"] + rec["reviews"]))
    assert "Left for you by the reviewer" in seen[0] and "which language to greet in" in seen[0]
    assert "sent back and fixed before the commit" in review_notes(state)


def test_the_reviewer_is_told_the_notes_file_is_meant_to_change(tmp_path, repo):
    body = 'notes_file = "docs/NOTES.md"\nprotect = ["**/*.md"]\n' + SOLO
    run = [say("", call("write_file", path="a.txt", content="hello\n")),
           say("", call("write_file", path="docs/NOTES.md", content="Greets in English.\n")), say("Done.")]
    s = Scripts(run, [say(verdict())])
    owner = [("rules.md#Code Style", "- Comments are terse: one line, always.")]
    assert project(tmp_path, plan(tmp_path, body), repo, s, reviewer=True, rules=owner).run() == DONE
    assert "keep `docs/NOTES.md` up to date and commit it. Changing it breaks no rule" in s.tasks[1]
    assert "Comments are terse" in s.tasks[1], "the owner's rules do not push the line about the notes file out"
    plain = Scripts(write("a.txt", "hello\n"), [say(verdict())])
    git(repo, "rm", "-q", "a.txt", "docs/NOTES.md")
    git(repo, "commit", "-qm", "again")
    assert project(tmp_path / "p", plan(tmp_path, SOLO), repo, plain, reviewer=True).run() == DONE
    assert "breaks no rule" not in plain.tasks[1], "no notes file, no such line"


def fix(text):
    return [say("", call("read_file", path="a.txt")),
            say("", call("write_file", path="a.txt", content=text, overwrite=True)), say("Fixed.")]


def test_a_second_review_round_checks_the_fix_itself(tmp_path, repo):
    fix1, fix2 = fix("helo\n"), fix("hello\n")
    both = [BUG, {**BUG, "problem": "a.txt has no newline at its end"}]
    s = Scripts(write("a.txt", "\n"), [say(verdict(both))], fix1, [say(verdict([BUG]))], fix2, [say(verdict())])
    p = project(tmp_path, plan(tmp_path, SOLO), repo, s, reviewer=True, review_rounds=2)
    assert p.run() == DONE and len(s.tasks) == 6, "every fix gets a review"
    assert "You are reviewing work" in s.tasks[3] and (repo / "a.txt").read_text() == "hello\n"
    rec = json.loads((tmp_path / "state" / "state.json").read_text())["milestones"]["m"]
    assert len(rec["reviews"]) == 3 and rec["review_rounds"] == 2
    assert rec["reviews"][-1]["blocking"] == [] and "fix_unreviewed" not in rec
    limit = ProviderError("usage_limit", "claude -p error: You've hit your limit")
    git(repo, "rm", "-q", "a.txt")
    git(repo, "commit", "-qm", "once more")
    cut = Scripts(write("a.txt", "\n"), [limit])
    r = project(tmp_path / "cut", plan(tmp_path, SOLO), repo, cut, reviewer=True)
    assert r.run() == STOPPED, "the review itself hit the usage limit"
    saved = tmp_path / "cut" / "state" / "state.json"
    marked = json.loads(saved.read_text())
    marked["milestones"]["m"]["fix_unreviewed"] = 1  # as an earlier pass would have left it
    saved.write_text(json.dumps(marked))
    again = Scripts(write("a.txt", "hello\n"), [say(verdict())])
    r2 = project(tmp_path / "cut", plan(tmp_path, SOLO), repo, again, reviewer=True)
    assert r2.run() == DONE and len(again.tasks) == 2, "an interrupted review is run again, not skipped"
    assert "You are reviewing work" in again.tasks[1]
    git(repo, "rm", "-q", "a.txt")
    git(repo, "commit", "-qm", "again")
    one = Scripts(write("a.txt", "\n"), [say(verdict([BUG]))], fix("hello\n"), [say(verdict())])
    q = project(tmp_path / "one", plan(tmp_path, SOLO), repo, one, reviewer=True)
    assert q.run() == DONE and len(one.tasks) == 4, "default also reviews the fix"
    clean = json.loads((tmp_path / "cut" / "state" / "state.json").read_text())["milestones"]["m"]
    assert "fix_unreviewed" not in clean, "a review that found nothing takes the mark away"
    with pytest.raises(ProjectError, match="review-rounds"):
        project(tmp_path, plan(tmp_path, SOLO), repo, Scripts(), review_rounds=0)


def test_interrupted_review_requires_clearance_unless_explicitly_disabled(tmp_path, repo):
    limit = ProviderError("usage_limit", "claude -p error: You've hit your limit")
    two = [BUG, {**BUG, "problem": "a.txt has no newline at its end"}]
    s = Scripts(write("a.txt", "\n"), [say(verdict(two))], fix("helo\n"), [limit])
    assert project(tmp_path, plan(tmp_path, SOLO), repo, s, reviewer=True, review_rounds=2).run() == STOPPED
    again = Scripts(fix("hello\n"), [say(verdict())])
    resumed = project(tmp_path, plan(tmp_path, SOLO), repo, again, reviewer=True)
    assert resumed.run() == DONE and "You are reviewing work" in again.tasks[1]
    assert "fix_unreviewed" not in resumed.state["milestones"]["m"]
    git(repo, "rm", "-q", "a.txt")
    git(repo, "commit", "-qm", "once more")
    cut = Scripts(write("a.txt", "\n"), [say(verdict([BUG]))], [limit])
    assert project(tmp_path / "off", plan(tmp_path, SOLO), repo, cut, reviewer=True).run() == STOPPED
    assert project(tmp_path / "off", plan(tmp_path, SOLO), repo, Scripts(fix("hello\n")), reviewer=False).run() == DONE
    off = json.loads((tmp_path / "off" / "state" / "state.json").read_text())["milestones"]["m"]
    assert off["fix_unreviewed"] == 1, "turning the review off does not hide that the fix went unseen"


def test_a_reply_without_a_blocking_list_is_no_verdict():
    from lintel_harness.project import parse_review

    assert parse_review('Done.\n```json\n{"summary": "Review incomplete"}\n```') == ([], [], False)
    assert parse_review('```json\n{"later": []}\n```')[2] is False
    assert parse_review('```json\n{"blocking": []}\n```') == ([], [], True)


def test_a_clean_review_commits_without_another_builder_pass(tmp_path, repo):
    s = Scripts(write("a.txt", "a\n"), [say(verdict())])
    p = project(tmp_path, plan(tmp_path, SOLO), repo, s, reviewer=True)
    assert p.run() == DONE and len(s.tasks) == 2 and subjects(repo)[0] == "m: m"
    assert any("review: 0 to fix now, 0 left for you" in line for line in p.logs)


def test_an_unreadable_review_is_asked_again_and_never_commits_unreviewed(tmp_path, repo):
    s = Scripts(write("a.txt", "a\n"), [say("Looks fine to me.")], [say(verdict())])
    p = project(tmp_path, plan(tmp_path, SOLO), repo, s, reviewer=True)
    assert p.run() == DONE and subjects(repo)[0] == "m: m" and len(s.tasks) == 3
    assert any("review: not usable (its reply had no usable findings list)" in x for x in p.logs)
    git(repo, "rm", "-q", "a.txt")
    git(repo, "commit", "-qm", "again")
    twice = Scripts(write("a.txt", "a\n"), [say("Fine.")], [say("Still fine.")])
    q = project(tmp_path / "q", plan(tmp_path, SOLO), repo, twice, reviewer=True)
    assert q.run() == STOPPED and subjects(repo)[0] == "again", "two unusable reviews: nothing committed"
    assert "nothing is committed unreviewed" in q.state["milestones"]["m"]["stopped_because"]
    later = Scripts([say("Still done.")], [say(verdict())])
    assert project(tmp_path / "q", plan(tmp_path, SOLO), repo, later, reviewer=True).run() == DONE
    assert subjects(repo)[0] == "m: m"


def test_a_fix_the_backend_cut_short_keeps_the_findings_open(tmp_path, repo):
    down = ProviderError("transient", "claude -p error: overloaded")
    s = Scripts(write("a.txt", "\n"), [say(verdict([BUG]))], [down], fix("hello\n"), [say(verdict())])
    p = project(tmp_path, plan(tmp_path, SOLO), repo, s, reviewer=True)
    assert p.run() == DONE and len(s.tasks) == 5, "the fix is asked for again, not waved on"
    assert (repo / "a.txt").read_text() == "hello\n" and "address each of them" in s.tasks[3]
    assert BUG["problem"] in s.tasks[3], "the findings are still in front of the builder"


def test_a_fix_that_breaks_the_check_is_a_failed_attempt(tmp_path, repo):
    body = SOLO.replace("retries = 0", "retries = 1")
    breaks = [say("", call("bash", command="rm a.txt")), say("Removed it.")]
    s = Scripts(write("a.txt", "\n"), [say(verdict([BUG]))], breaks, write("a.txt", "hi\n"), [say(verdict())])
    p = project(tmp_path, plan(tmp_path, body), repo, s, reviewer=True)
    assert p.run() == DONE and len(s.tasks) == 5
    assert "did not pass" in s.tasks[3] and "independent reviewer found" in s.tasks[3]


def test_reviews_can_be_switched_off_per_plan_and_per_milestone(tmp_path, repo):
    s = Scripts(write("a.txt", "a\n"))
    off = SOLO + "review = false\n"
    assert project(tmp_path, plan(tmp_path, off), repo, s, reviewer=True).run() == DONE
    assert len(s.tasks) == 1
    assert load_plan(plan(tmp_path, "review = false\n" + TWO)).review is False


def test_working_rules_and_the_plans_own_rules_reach_the_builder(tmp_path, repo):
    s = Scripts(write("a.txt", "a\n"))
    body = 'rules = ["Money is stored in halalas."]\n' + SOLO
    assert project(tmp_path, plan(tmp_path, body), repo, s).run() == DONE
    assert "Working rules:\n- The check is a floor, not the task" in s.tasks[0]
    assert "- Money is stored in halalas." in s.tasks[0]
    with pytest.raises(ProjectError, match="rules must be a list"):
        load_plan(plan(tmp_path, 'rules = "one"\n' + SOLO))


@pytest.mark.parametrize("text,counts", [
    (verdict([BUG], [LATER]), (1, 1, True)),
    ('Done. {"blocking": [], "later": ["decide the language"]}', (0, 1, True)),
    ("```json\n{\"blocking\": [{\"where\": \"x\"}]}\n```", (0, 0, False)),  # no problem text
    ("No findings.", (0, 0, False)),
    ("```json\n{\"blocking\": \"many\"}\n```", (0, 0, False)),
    ("", (0, 0, False)),
])
def test_review_replies_are_parsed_strictly(text, counts):
    blocking, later, ok = parse_review(text)
    assert (len(blocking), len(later), ok) == counts


GLOBAL_RULES = """# Global rules

## Tracker — work only
File a ticket after every commit.

## Code Style — all tracks
- Comments are terse: one line, always.

### Commits
- No attribution lines.

## Someone
Name and email.
"""


def test_rules_come_from_named_sections_and_the_repos_own_files(tmp_path, repo):
    rules = tmp_path / "rules.md"
    rules.write_text(GLOBAL_RULES)
    (repo / "AGENTS.md").write_text("Use tabs in Makefiles.\n")
    (repo / ".cursor" / "rules").mkdir(parents=True)
    (repo / ".cursor" / "rules" / "style.mdc").write_text("Prefer early returns.\n")
    got = load_rules(repo, [f"{rules}#code style"])
    assert [where for where, _ in got] == [f"{rules}#code style", "AGENTS.md",
                                           ".cursor/rules/style.mdc"]
    section = got[0][1]
    assert section.startswith("## Code Style") and "No attribution lines." in section
    assert "File a ticket" not in section and "Name and email" not in section
    assert load_rules(repo, [], repo=False) == []
    with pytest.raises(ProjectError, match="no section"):
        load_rules(repo, [f"{rules}#Deploys"])
    with pytest.raises(ProjectError, match="does not exist"):
        load_rules(repo, [str(tmp_path / "missing.md")])


def test_a_plan_names_the_rule_packs_the_harness_ships(tmp_path, repo):
    from lintel_harness.project import SHIPPED_RULES
    packs = sorted(x.stem for x in SHIPPED_RULES.glob("*.md"))
    assert {"going-live", "system-of-record", "replacing-a-system"} <= set(packs)
    got = load_rules(repo, [f"pack:{name}" for name in packs], repo=False)
    assert [where for where, _ in got] == [f"pack:{name}" for name in packs]
    assert all(text.startswith("# ") for _, text in got)
    part = load_rules(repo, ["pack:system-of-record#posted means final"], repo=False)[0][1]
    assert part.startswith("## Posted means final") and "## Every write" not in part
    for name in ("no-such-pack", "../README", ""):
        with pytest.raises(ProjectError, match="no rule pack named"):
            load_rules(repo, [f"pack:{name}"])
    body = 'rules_files = ["pack:replacing-a-system"]\n' + SOLO
    assert load_plan(plan(tmp_path, body)).rules_files == ["pack:replacing-a-system"]
    for _, text in got:  # shipped rules are for any project: no machine's paths
        assert "/Users/" not in text and "~/" not in text and "/home/" not in text
    wheel = tomllib.loads((Path(__file__).parents[1] / "pyproject.toml").read_text())
    included = wheel["tool"]["hatch"]["build"]["targets"]["wheel"]["force-include"]
    assert included == {"rules": "lintel_harness/rules", "kit": "lintel_harness/kit"}, "a wheel carries both folders"


def test_a_repo_rules_file_named_on_the_command_line_is_not_given_twice(tmp_path, repo):
    (repo / "CLAUDE.md").write_text("Keep functions short.\n")
    got = load_rules(repo, [str(repo / "CLAUDE.md")])
    assert len(got) == 1 and got[0][1] == "Keep functions short."


def test_owner_rules_reach_the_builder_and_the_reviewer(tmp_path, repo):
    owner = [("rules.md#Code Style", "- Comments are terse: one line, always.")]
    s = Scripts(write("a.txt", "a\n"), [say(verdict())])
    p = project(tmp_path, plan(tmp_path, SOLO), repo, s, reviewer=True, rules=owner)
    assert p.run() == DONE
    builder, reviewer = s.tasks
    assert "The project owner's standing rules follow." in builder
    assert "[from rules.md#Code Style]\n- Comments are terse: one line, always." in builder
    assert builder.index("Working rules:") < builder.index("standing rules follow")
    assert "A breach of one in this milestone's changes is a blocking finding" in reviewer
    assert "Comments are terse" in reviewer


def test_long_rules_are_cut_and_say_so():
    rules = [("a.md", "x" * 30_000), ("b.md", "never shown")]
    text = rules_text(rules, limit=24_000)
    assert "[… cut here for length]" in text and "never shown" not in text
    assert "[from b.md: left out" in text and len(text) < 25_000
    assert rules_cut(rules, limit=24_000) == ["a.md (cut after 24000 of 30000 characters)", "b.md (left out)"]
    assert rules_cut(rules) == [] and "never shown" in rules_text(rules), "the default limit carries both"


def test_the_limit_comes_from_the_environment_and_a_run_warns_when_rules_are_cut(tmp_path, repo, monkeypatch):
    monkeypatch.setenv("LINTEL_RULES_LIMIT", "2000")
    owner = [("long.md", "y" * 5000), ("late.md", "never shown")]
    kit = tmp_path / "kit"
    kit.mkdir()
    (kit / "kit.html").write_text("<p>kit</p>")
    s = Scripts(write("a.txt", "a\n"))
    p = project(tmp_path, plan(tmp_path, SOLO), repo, s, rules=owner, kit=kit)
    assert p.run() == DONE
    said = p.logs
    builder = s.tasks[0]
    assert builder.index("[from ui kit]") < builder.index("[from long.md]"), "the kit rule is never pushed out"
    assert "never shown" not in builder
    warning = [x for x in said if x.startswith("WARNING: the owner rules are longer")]
    assert len(warning) == 1 and "long.md (cut after" in warning[0] and "late.md (left out)" in warning[0]
    p.logs.clear()
    assert p.dry_run() == DONE and any(x.startswith("WARNING: the owner rules") for x in p.logs)
    monkeypatch.setenv("LINTEL_RULES_LIMIT", "lots")
    with pytest.raises(ProjectError, match="LINTEL_RULES_LIMIT"):
        project(tmp_path, plan(tmp_path, SOLO), repo, Scripts(), rules=owner)


def test_commit_subjects_follow_the_template_or_the_milestones_own(tmp_path, repo):
    body = 'commit = "feat({id}): {title}"\n' + TWO.replace(
        'done = "test -f b.txt"', 'done = "test -f b.txt"\ncommit = "fix(b): add the b file"')
    s = Scripts(write("a.txt", "a\n"), write("b.txt", "b\n"))
    assert project(tmp_path, plan(tmp_path, body), repo, s).run() == DONE
    assert subjects(repo)[:2] == ["fix(b): add the b file", "feat(first): First file"]
    with pytest.raises(ProjectError, match="commit template"):
        load_plan(plan(tmp_path, 'commit = "feat({scope}): {title}"\n' + TWO))
    with pytest.raises(ProjectError, match="commit template"):
        project(tmp_path, plan(tmp_path, TWO), repo, Scripts(), commit_template="{nope}")


def test_user_level_rules_protection_and_commit_style_come_from_the_environment(
        tmp_path, repo, monkeypatch, capsys):
    rules = tmp_path / "rules.md"
    rules.write_text(GLOBAL_RULES)
    (repo / "AGENTS.md").write_text("Use tabs in Makefiles.\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "rules")
    monkeypatch.setenv("LINTEL_RULES", f"{rules}#Code Style")
    monkeypatch.setenv("LINTEL_PROTECT", "**/*.md")
    monkeypatch.setenv("LINTEL_COMMIT_TEMPLATE", "feat({id}): {title}")
    args = ["project", str(plan(tmp_path, TWO)), "-w", str(repo), "--out", str(tmp_path / "st")]
    assert main([*args, "--dry-run"]) == DONE
    shown = capsys.readouterr().out
    assert "Comments are terse: one line, always." in shown and "Use tabs in Makefiles." in shown
    assert "changes to them are reverted: **/*.md" in shown and "File a ticket" not in shown
    assert main([*args, "--dry-run", "--no-rules"]) == DONE
    kit_only = capsys.readouterr().out
    assert "Comments are terse" not in kit_only and "[from ui kit]" in kit_only, "the kit is not a rules file"
    assert main([*args, "--dry-run", "--no-rules", "--no-kit"]) == DONE
    plain = capsys.readouterr().out
    assert "standing rules" not in plain and "**/*.md" not in plain


def test_a_markdown_file_is_reverted_when_the_owner_forbids_them(tmp_path, repo):
    body = 'protect = ["**/*.md"]\n' + SOLO
    notes = [say("", call("write_file", path="a.txt", content="a\n")),
             say("", call("write_file", path="NOTES.md", content="plan\n")), say("Done.")]
    p = project(tmp_path, plan(tmp_path, body), repo, Scripts(notes, write("a.txt", "a\n")))
    assert p.run() == FAILED and not (repo / "NOTES.md").exists()
    assert any("protected paths changed: NOTES.md (restored)" in line for line in p.logs)


SCREEN = """
[[milestone]]
id = "screen"
title = "Home screen"
task = "Create index.html."
done = "test -f index.html"
retries = 0
preview = "cp index.html $LINTEL_PREVIEW_DIR/home-phone.html && echo scratch > junk.txt"
"""


def test_a_preview_is_shown_at_a_checkpoint_and_leaves_the_work_alone(tmp_path, repo):
    seen: list[str] = []
    p = project(tmp_path, plan(tmp_path, SCREEN), repo, Scripts(write("index.html", "<h1>Hi</h1>\n")),
                review=lambda text: seen.append(text) or True)
    assert load_plan(plan(tmp_path, SCREEN)).milestones[0].checkpoint is True  # a preview always stops
    assert p.run() == DONE
    assert "Screens to look at before you approve" in seen[0] and "home-phone.html" in seen[0]
    state = json.loads((tmp_path / "state" / "state.json").read_text())
    shots = state["milestones"]["screen"]["preview"]
    assert shots["files"] == ["home-phone.html"] and (Path(shots["dir"]) / "home-phone.html").exists()
    assert not (repo / "junk.txt").exists() and git(repo, "status", "--porcelain") == ""
    assert git(repo, "show", "--name-only", "--format=", "HEAD").split() == ["index.html"]


def test_a_preview_that_fails_does_not_fail_the_milestone(tmp_path, repo):
    body = SCREEN.replace('preview = "cp index.html $LINTEL_PREVIEW_DIR/home-phone.html && echo scratch > junk.txt"',
                          'preview = "echo no browser here >&2; exit 3"')
    seen: list[str] = []
    p = project(tmp_path, plan(tmp_path, body), repo, Scripts(write("index.html", "x\n")),
                review=lambda text: seen.append(text) or True)
    assert p.run() == DONE and "wrote no files (exit 3)" in seen[0] and "no browser here" in seen[0]


def test_builders_and_reviewers_are_told_how_screens_are_judged(tmp_path, repo):
    s = Scripts(write("a.txt", "a\n"), [say(verdict())])
    assert project(tmp_path, plan(tmp_path, SOLO), repo, s, reviewer=True).run() == DONE
    builder, reviewer = s.tasks
    assert "A screen follows the design reference" in builder and "built for a phone first" in builder
    assert "never call a screen done because its tests pass" in builder and "ready to run there" in builder
    assert "7. For a screen" in reviewer and "layout audit" in reviewer


def test_the_ui_kit_is_copied_once_and_every_builder_is_pointed_at_it(tmp_path, repo):
    kit = tmp_path / "kit"
    kit.mkdir()
    for name in ("kit.css", "kit.js", "kit.html"):
        (kit / name).write_text(f"/* {name} */\n")
    s = Scripts(write("a.txt", "A\n"), write("b.txt", "B\n"))
    assert project(tmp_path, plan(tmp_path, TWO), repo, s, kit=kit).run() == DONE
    assert (repo / "ui-kit" / "kit.html").read_text() == "/* kit.html */\n"
    assert "ui-kit/kit.css" in git(repo, "show", "--name-only", "--format=", "HEAD~1")  # the first commit carries it
    assert len(s.tasks) == 2 and all("`kit.html`" in p and "phone first" in p for p in s.tasks)
    (repo / "ui-kit" / "kit.css").write_text("/* themed */\n")
    assert not seed_kit(repo, kit), "a kit the project already themed is never overwritten"
    assert (repo / "ui-kit" / "kit.css").read_text() == "/* themed */\n"
    with pytest.raises(ProjectError, match="UI kit"):
        project(tmp_path, plan(tmp_path, TWO), repo, Scripts(), kit=tmp_path / "missing")


def test_the_shipped_kit_is_the_default_and_a_plan_without_screens_opts_out(tmp_path, repo, capsys):
    from lintel_harness import cli

    assert {"kit.css", "kit.js", "kit.html", "audit.html", "audit.py"} <= {p.name for p in cli.SHIPPED_KIT.iterdir()}
    with_kit = plan(tmp_path, SOLO)
    assert main(["project", str(with_kit), "-w", str(repo), "--dry-run", "--provider", "scripted"]) == DONE
    said = capsys.readouterr().out
    assert "`kit.html`" in said and "audit.py" in said and not (repo / "ui-kit").exists(), "a dry run copies nothing"
    without = tmp_path / "noscreens.toml"
    without.write_text("kit = false\n" + with_kit.read_text())
    assert main(["project", str(without), "-w", str(repo), "--dry-run", "--provider", "scripted"]) == DONE
    assert "`kit.html`" not in capsys.readouterr().out
    assert main(["project", str(with_kit), "-w", str(repo), "--dry-run", "--provider", "scripted", "--no-kit"]) == DONE
    assert "`kit.html`" not in capsys.readouterr().out


@pytest.mark.parametrize("path", ["personal.md", "partial", "README.md"])
def test_resume_refuses_unrelated_edits_without_staging_them(tmp_path, repo, path):
    f = plan(tmp_path, SOLO)
    assert project(tmp_path, f, repo, Scripts(write("partial", "abc"))).run() == FAILED
    (repo / path).write_text("xyz")
    before = git(repo, "status", "--porcelain")
    scripts = Scripts(write("a.txt", "ok"))
    with pytest.raises(ProjectError, match="differ from the saved work"):
        project(tmp_path, f, repo, scripts, keep_commits=True).run()
    assert not scripts.tasks and subjects(repo) == ["start"]
    assert git(repo, "status", "--porcelain") == before and (repo / path).read_text() == "xyz"


@pytest.mark.parametrize("old,new", [("test -f a.txt", "false"), ("Create a.txt.", "New task")])
def test_changed_passed_milestone_requires_redo(tmp_path, repo, old, new):
    assert project(tmp_path, plan(tmp_path, SOLO), repo, Scripts(write("a.txt", "ok"))).run() == DONE
    p = project(tmp_path, plan(tmp_path, SOLO.replace(old, new)), repo, Scripts())
    for action in (p.run, p.dry_run, p.prove_red):
        with pytest.raises(ProjectError, match="--redo m"):
            action()
    assert p.run(redo="m") == (FAILED if new == "false" else DONE)


def test_provider_error_cannot_pass_an_already_green_check(tmp_path, repo):
    f = plan(tmp_path, SOLO.replace("test -f a.txt", "true"))
    scripts = Scripts(*[[ProviderError("transient", "down")] for _ in range(3)])
    p = project(tmp_path, f, repo, scripts, reviewer=True)
    assert p.run() == STOPPED
    rec = p.state["milestones"]["m"]
    assert not rec.get("reviews") and subjects(repo) == ["start"]
    assert all(a["stop_reason"] == "error" and not a["passed"] for a in rec["attempts"])


def test_last_review_can_block_commit_until_more_fixes_allowed(tmp_path, repo):
    f = plan(tmp_path, SOLO)
    block = [say(verdict([BUG]))]
    s = Scripts(write("a.txt", "\n"), block, fix("helo\n"), block)
    p = project(tmp_path, f, repo, s, reviewer=True)
    assert p.run() == STOPPED and subjects(repo) == ["start"]
    assert p.state["milestones"]["m"]["review_findings"]
    assert "sent back and fixed" not in review_notes(p.state)
    assert p.run() == STOPPED and len(s.tasks) == 4
    again = Scripts(fix("hello\n"), [say(verdict())])
    assert project(tmp_path, f, repo, again, reviewer=True, review_rounds=2).run() == DONE
    assert BUG["problem"] in again.tasks[0] and subjects(repo)[0] == "m: m"
