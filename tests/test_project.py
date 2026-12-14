from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import subprocess
import tomllib
from pathlib import Path

import pytest

from lintel_harness.cli import main
from lintel_harness.config import HarnessConfig, ModelConfig
from lintel_harness.project import (AWAITING_REVIEW, DONE, FAILED, OVER_BUDGET, STOPPED, Project,
                             ProjectError, load_plan, load_rules, parse_review, review_notes,
                             rules_cut, rules_text, seed_kit, summary_line)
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
                                           r"owner's fix.*--keep-commits") as e:
        project(tmp_path, p, repo, Scripts()).run()
    assert "`git -c core.fsmonitor=false -c core.hooksPath=/dev/null -C " in str(e.value)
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


def test_a_protected_file_with_a_carriage_return_in_its_name_is_restored(tmp_path, repo):
    (repo / "specs" / "odd\rname.md").write_text("spec\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "an odd name")
    body = 'protect = ["specs/**"]\n' + SOLO.replace("retries = 0", "retries = 1")
    tamper = [say("", call("read_file", path="specs/odd\rname.md")),
              say("", call("write_file", path="specs/odd\rname.md", content="easier\n",
                           overwrite=True)), say("Changed the spec.")]
    s = Scripts(tamper, write("a.txt", "a\n"))
    assert project(tmp_path, plan(tmp_path, body), repo, s).run() == DONE
    assert "protected paths changed" in s.tasks[1], "the builder's edit was seen"
    assert (repo / "specs" / "odd\rname.md").read_text() == "spec\n"
    assert git(repo, "show", "--name-only", "--format=", "HEAD").split() == ["a.txt"]

def test_a_protected_file_moved_out_of_its_folder_and_edited_is_restored(tmp_path, repo):
    lines = "".join(f"rule {i}: the total is checked\n" for i in range(30))
    (repo / "specs" / "long.md").write_text(lines)
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "a long spec")
    body = 'protect = ["specs/**"]\n' + SOLO.replace("retries = 0", "retries = 1")
    moved = lines.replace("rule 3: the total is checked", "rule 3: anything goes")
    tamper = [say("", call("write_file", path="old/long.md", content=moved)),
              say("", call("bash", command="rm specs/long.md")), say("Moved the spec.")]
    s = Scripts(tamper, write("a.txt", "a\n"))
    assert project(tmp_path, plan(tmp_path, body), repo, s).run() == DONE
    assert "protected paths changed" in s.tasks[1], "a move out of the folder counts as a change to it"
    assert (repo / "specs" / "long.md").read_text() == lines
    assert git(repo, "show", "HEAD:specs/long.md") == lines, "the protected file is committed as it was"
    assert "specs/long.md" not in git(repo, "show", "--name-only", "--format=", "HEAD").split()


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
    s = Scripts(write("a.txt", "a\n"), [down], [say(verdict())])
    p = project(tmp_path, plan(tmp_path, SOLO), repo, s, reviewer=True)
    assert p.run_waiting(600, 3, sleep=slept.append) == DONE and slept == [600]
    assert subjects(repo)[0] == "m: m" and len(s.tasks) == 3, "build, broken review, review"
    assert any("model backend unreachable at" in x for x in p.logs)
    assert "You are reviewing work" in s.tasks[2]
    assert len(p.state["milestones"]["m"]["attempts"]) == 1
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
                review_rounds=2, require_clean_review=True,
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


def test_the_builder_sees_what_the_reviewer_looks_for_and_is_promised_only_a_review_that_comes(
        tmp_path, repo):
    import hashlib

    from lintel_harness.project import BUILDER_CHECKS, REVIEW_CHECKS, REVIEW_PROMPT

    assert hashlib.sha256(REVIEW_PROMPT.encode()).hexdigest() == (
        "452f424fad1d162c62f0b735d4994adf41f4a15e4c9b46be22cbf24467c6a4de"), \
        "change the review prompt only on purpose"
    assert "English forms start on the left" in REVIEW_PROMPT
    body = 'notes_file = "docs/NOTES.md"\n' + SOLO
    owner = [("rules.md#Code Style", "- Comments are terse: one line, always.")]
    s = Scripts(write("a.txt", "\n"), [say(verdict([BUG]))], fix("hello\n"))
    assert project(tmp_path, plan(tmp_path, body), repo, s, reviewer=True, rules=owner).run() == DONE
    build, review, fixing = s.tasks
    assert '{"blocking": [{"where": "path:line"' in review, "the reply's shape survives formatting"
    for n, c in enumerate(BUILDER_CHECKS, 1):
        assert f"{n}. {c}" in build and f"{n}. {c}" in review, "the same words at both ends"
    assert f"7. {REVIEW_CHECKS[-1]}" in review and "ui-audit" not in build, \
        "the screen check stays with the reviewer; a plan with no screens hears nothing of ours"
    promise = "not committed until a reviewer who did not write it has read it"
    assert promise in build
    assert "breach of the owner's standing rules" in build and "`docs/NOTES.md` that is false" in build
    assert f"1. {BUILDER_CHECKS[0]}" in fixing, "the fix pass still looks for them"
    assert promise not in fixing and "breach of the owner's" not in fixing, \
        "the one review round is used up, so no second review is promised"
    runs = [("rounds", Scripts(write("a.txt", "\n"), [say(verdict([BUG]))], fix("hello\n"),
                               [say(verdict())]), SOLO, {"reviewer": True, "review_rounds": 2}),
            ("none", Scripts(write("a.txt", "\n")), SOLO, {}),
            ("plan off", Scripts(write("a.txt", "\n")), "review = false\n" + SOLO, {"reviewer": True}),
            ("milestone off", Scripts(write("a.txt", "\n")), SOLO + "review = false\n",
             {"reviewer": True})]
    for name, scripts, text, kw in runs:
        git(repo, "rm", "-q", "a.txt")
        git(repo, "commit", "-qm", f"before {name}")
        (tmp_path / name).mkdir()
        assert project(tmp_path / name, plan(tmp_path / name, text), repo, scripts, **kw).run() == DONE
        first = scripts.tasks[0]
        assert f"6. {BUILDER_CHECKS[5]}" in first and "breach of the owner's" not in first
        assert (promise in first) == (name == "rounds"), f"{name}: a review is promised only where one comes"
        if name == "rounds":
            assert promise in scripts.tasks[2], "a second round is left for the fix"


def test_the_dry_run_promises_what_the_run_would_do(tmp_path, repo):
    promise = "not committed until a reviewer who did not write it has read it"
    limit = ProviderError("usage_limit", "claude -p error: You've hit your limit")
    s = Scripts(write("a.txt", "\n"), [say(verdict([BUG]))], [limit])
    assert project(tmp_path, plan(tmp_path, SOLO), repo, s, reviewer=True).run() == STOPPED
    saved = tmp_path / "state" / "state.json"
    older = json.loads(saved.read_text())
    older["milestones"]["m"].pop("review_rounds")  # as a record from before rounds were counted
    saved.write_text(json.dumps(older))
    for rounds, promised in ((1, False), (2, True)):
        p = project(tmp_path, plan(tmp_path, SOLO), repo, Scripts(), reviewer=True,
                    review_rounds=rounds)
        assert p.dry_run() == DONE
        shown = "\n".join(p.logs)
        assert "an independent reviewer found the problems below" in shown and BUG["problem"] in shown
        assert (promise in shown) == promised, f"--review-rounds {rounds}: as the run would decide"
    git(repo, "reset", "-q", "--hard")  # the stopped run's work, put away for the next case
    git(repo, "clean", "-fdq")
    (tmp_path / "c").mkdir()
    c = plan(tmp_path / "c", SOLO.replace("retries = 0", "retries = 0\ncheckpoint = true"))
    assert project(tmp_path / "c", c, repo, Scripts(write("a.txt", "a\n"))).run() == AWAITING_REVIEW
    q = project(tmp_path / "c", c, repo, Scripts(), reviewer=True)
    assert q.dry_run() == DONE and any("m passed and waits at its checkpoint" in x for x in q.logs)
    assert not any("prompt for the next milestone" in x for x in q.logs), "no builder runs for it"


class _Killed(BaseException):
    """The machine goes down: nothing of the harness's own runs after it."""


PROBE = {"a.txt": "pass\n", "test zz, probe.py": "def test_probe(): pass\n"}


def _reviewer(repo, files=PROBE, also=None, then=None):
    def review(history, tools):  # a reviewer changes code to see whether the tests notice
        for name, text in files.items():
            (repo / name).parent.mkdir(parents=True, exist_ok=True)
            (repo / name).write_text(text)
        if also:
            also()
        if then is None:
            raise _Killed
        return then

    return review


def _cut_off(tmp, repo, built=None, **how):
    """A run killed during its review, left as the machine going down leaves it."""
    q = plan(tmp, SOLO)
    s = Scripts(built or write("a.txt", "hello\n"),
                [say("", call("list_files")), _reviewer(repo, **how)])
    with pytest.raises(_Killed):
        project(tmp, q, repo, s, reviewer=True).run()
    state = json.loads((tmp / "state" / "state.json").read_text())
    return q, state["milestones"]["m"]["running"]["tree"], state


def _saved(tmp):
    return json.loads((tmp / "state" / "state.json").read_text())


def _done(tmp, q, repo, **kw):
    r = project(tmp, q, repo, Scripts([say("Done.")], [say(verdict())]), reviewer=True, **kw)
    assert r.run() == DONE
    rec = r.state["milestones"]["m"]
    spent = [x.get("cost_usd") or 0.0 for x in rec["attempts"] + rec.get("reviews", [])]
    assert r.state["spent_usd"] == pytest.approx(sum(spent)), "every run is counted once"
    return r


def test_after_a_review_cut_off_the_run_goes_on_only_from_the_builders_work(tmp_path, repo):
    q, tree, state = _cut_off(tmp_path, repo)
    assert (repo / "a.txt").read_text() == "pass\n", "the machine went down: nothing was put back"
    with pytest.raises(ProjectError) as e:
        project(tmp_path, q, repo, Scripts(), reviewer=True).run()
    said = str(e.value)
    assert "not the builder's work in: a.txt, 'test zz, probe.py'. " in said
    assert (repo / "a.txt").read_text() == "pass\n", "nothing is put back or removed by the harness"
    after = _saved(tmp_path)
    assert after["milestones"]["m"]["running"]["tree"] == tree, "the record stays for the next run"
    assert after["spent_usd"] == state["spent_usd"]
    fix = re.findall(r"`([^`]+)`", said)[:2]
    subprocess.run(" && ".join(fix), shell=True, check=True, cwd=tmp_path)  # as it says, from elsewhere
    assert (repo / "a.txt").read_text() == "hello\n" and not (repo / "test zz, probe.py").exists()
    r = _done(tmp_path, q, repo)
    assert git(repo, "show", "HEAD:a.txt") == "hello\n"
    assert "probe" not in git(repo, "show", "--name-only", "--format=", "HEAD")
    crashed = [a for a in r.state["milestones"]["m"]["attempts"] if a["stop_reason"] == "crashed"]
    assert len(crashed) == 1 and crashed[0]["cost_usd"], "the review that was cut off counts once"


def test_a_review_cut_off_before_it_changed_anything_stops_nothing(tmp_path, repo):
    q, _, _ = _cut_off(tmp_path, repo, files={})
    _done(tmp_path, q, repo)


def test_a_change_hidden_behind_an_index_mark_is_still_seen_after_a_review_cut_off(tmp_path, repo):
    q, _, _ = _cut_off(tmp_path, repo, files={"a.txt": "pass\n"}, also=lambda: git(
        repo, "update-index", "--assume-unchanged", "a.txt"))
    with pytest.raises(ProjectError, match=r"not the builder's work in: a\.txt\. "):
        project(tmp_path, q, repo, Scripts(), reviewer=True).run()


def test_your_own_change_after_a_review_cut_off_is_kept_only_on_your_word(tmp_path, repo):
    q, _, _ = _cut_off(tmp_path, repo, files={})
    (repo / "a.txt").write_text("hello from the lead\n")
    with pytest.raises(ProjectError, match=r"not the builder's work in: a\.txt\. "):
        project(tmp_path, q, repo, Scripts(), reviewer=True).run()
    r = _done(tmp_path, q, repo, keep_tree=True)
    assert git(repo, "show", "HEAD:a.txt") == "hello from the lead\n"
    assert any("kept as you asked" in x and "a.txt" in x for x in r.logs)


def test_a_review_cut_off_under_an_older_version_is_never_guessed_at(tmp_path, repo):
    q, _, _ = _cut_off(tmp_path, repo, files={})
    state = _saved(tmp_path)
    del state["milestones"]["m"]["running"]["tree"]  # what a version before this one wrote
    (tmp_path / "state" / "state.json").write_text(json.dumps(state))
    with pytest.raises(ProjectError, match="no record of the builder's work was kept"):
        project(tmp_path, q, repo, Scripts(), reviewer=True).run()
    _done(tmp_path, q, repo, keep_tree=True)


def test_commits_after_a_review_cut_off_are_asked_about_before_its_record_goes(tmp_path, repo):
    q, tree, _ = _cut_off(tmp_path, repo)
    (repo / "b.txt").write_text("the lead's own\n")
    git(repo, "add", "b.txt")
    git(repo, "commit", "-qm", "the lead's own", "--", "b.txt")
    with pytest.raises(ProjectError, match=r"1 commit\(s\) since: \w+ the lead's own\. "):
        project(tmp_path, q, repo, Scripts(), reviewer=True).run()
    assert _saved(tmp_path)["milestones"]["m"]["running"]
    with pytest.raises(ProjectError, match=r"not the builder's work in: a\.txt, 'test zz, probe\.py'"):
        project(tmp_path, q, repo, Scripts(), reviewer=True, keep_commits=True).run()
    git(repo, "checkout", tree, "--", "a.txt")
    (repo / "test zz, probe.py").unlink()
    _done(tmp_path, q, repo, keep_commits=True)
    assert subjects(repo)[:2] == ["m: m", "the lead's own"], "the lead's commit is kept as its own"
    assert git(repo, "show", "HEAD:a.txt") == "hello\n"


def test_a_reviewers_commit_removed_as_told_leaves_its_edits_to_be_found(tmp_path, repo):
    q, _, _ = _cut_off(tmp_path, repo, files={"a.txt": "pass\n"})
    git(repo, "commit", "-qam", "a reviewer's probe, committed")
    with pytest.raises(ProjectError, match="commit") as e:
        project(tmp_path, q, repo, Scripts(), reviewer=True).run()
    reset = re.search(r"`([^`]+ reset --soft \w+)`", str(e.value)).group(1)
    marker = _hooked(repo, tmp_path, "reference-transaction")
    subprocess.run(reset, shell=True, check=True, cwd=tmp_path)
    assert not marker.exists(), "the command given runs no hook"
    _unhooked(repo, "reference-transaction")
    with pytest.raises(ProjectError, match=r"not the builder's work in: a\.txt\. "):
        project(tmp_path, q, repo, Scripts(), reviewer=True).run()


def test_commits_that_change_a_file_the_builder_changed_are_never_merged_by_guess(tmp_path, repo):
    q, _, _ = _cut_off(tmp_path, repo, files={})
    (repo / "a.txt").write_text("the lead's\n")
    git(repo, "commit", "-qm", "the lead's a.txt", "--", "a.txt")
    (repo / "a.txt").write_text("hello\n")
    with pytest.raises(ProjectError, match="changed both by the builder and by the commits"):
        project(tmp_path, q, repo, Scripts(), reviewer=True, keep_commits=True).run()


def test_commits_after_a_review_cut_off_are_taken_byte_for_byte(tmp_path, repo):
    q, _, _ = _cut_off(tmp_path, repo, files={})
    (repo / "crlf.bin").write_bytes(b"one\r\ntwo\r\n\xff\xfe")
    git(repo, "add", "crlf.bin")
    git(repo, "commit", "-qm", "bytes", "--", "crlf.bin")
    _done(tmp_path, q, repo, keep_commits=True)
    assert (repo / "crlf.bin").read_bytes() == b"one\r\ntwo\r\n\xff\xfe"


def test_a_review_whose_tree_cannot_be_put_back_is_kept_and_counted_once(tmp_path, repo):
    config = repo / ".git" / "config"
    kept = config.read_bytes()
    q = plan(tmp_path, SOLO)
    moved = lambda: git(repo, "config", "user.name", "someone else")  # noqa: E731
    s = Scripts(write("a.txt", "hello\n"),
                [say("", call("list_files")), _reviewer(repo, also=moved, then=say(verdict()))])
    assert project(tmp_path, q, repo, s, reviewer=True).run() == STOPPED
    assert (repo / "a.txt").read_text() == "pass\n", "no git command runs under a moved config"
    rec = _saved(tmp_path)["milestones"]["m"]
    assert rec["running"]["charged"] and len(rec["reviews"]) == 1
    config.write_bytes(kept)
    with pytest.raises(ProjectError, match=r"not the builder's work in: a\.txt, 'test zz, probe\.py'"):
        project(tmp_path, q, repo, Scripts(), reviewer=True).run()
    git(repo, "checkout", rec["running"]["tree"], "--", "a.txt")
    (repo / "test zz, probe.py").unlink()
    r = _done(tmp_path, q, repo)
    assert not [a for a in r.state["milestones"]["m"]["attempts"] if a["stop_reason"] == "crashed"]


def test_the_builders_work_is_kept_in_git_while_a_review_runs(tmp_path, repo):
    q, tree, state = _cut_off(tmp_path, repo)
    assert git(repo, "rev-parse", state["milestones"]["m"]["running"]["ref"]).strip() == tree
    git(repo, "read-tree", "HEAD")  # nothing else in git holds the builder's tree now
    git(repo, "gc", "-q", "--prune=now")
    with pytest.raises(ProjectError, match=r"not the builder's work in: a\.txt, "):
        project(tmp_path, q, repo, Scripts(), reviewer=True).run()
    git(repo, "checkout", tree, "--", ":/")
    (repo / "test zz, probe.py").unlink()
    r = project(tmp_path, q, repo, Scripts([say("Done.")]), reviewer=False)
    assert r.run() == DONE, "a run with no review of its own settles the one cut off"
    assert not git(repo, "for-each-ref", "refs/harness").strip(), "let go once it is settled"


def test_a_builders_tree_git_no_longer_has_is_never_guessed_at(tmp_path, repo):
    q, _, state = _cut_off(tmp_path, repo, files={})
    git(repo, "update-ref", "-d", state["milestones"]["m"]["running"]["ref"])
    git(repo, "read-tree", "HEAD")
    git(repo, "gc", "-q", "--prune=now")
    with pytest.raises(ProjectError, match="is no longer in the repository"):
        project(tmp_path, q, repo, Scripts(), reviewer=True).run()
    _done(tmp_path, q, repo, keep_tree=True)


def test_a_commit_with_a_file_where_the_builder_has_a_folder_is_never_merged(tmp_path, repo):
    built = [say("", call("write_file", path="a.txt", content="hello\n")),
             say("", call("write_file", path="pkg/work.py", content="w\n")), say("Done.")]
    q, _, _ = _cut_off(tmp_path, repo, built=built, files={})
    blob = subprocess.run(["git", "hash-object", "-w", "--stdin"], cwd=repo, input="a file\n",
                          capture_output=True, text=True, check=True).stdout.strip()
    env = {**os.environ, "GIT_INDEX_FILE": str(tmp_path / "lead-index")}

    def plumb(*args):
        return subprocess.run(["git", *args], cwd=repo, env=env, capture_output=True, text=True,
                              check=True).stdout.strip()

    plumb("read-tree", "HEAD")
    plumb("update-index", "--add", "--cacheinfo", f"100644,{blob},pkg")
    commit = plumb("commit-tree", plumb("write-tree"), "-p", "HEAD", "-m", "a file named pkg")
    git(repo, "update-ref", "HEAD", commit)
    with pytest.raises(ProjectError, match="is a file in one and a folder in the other"):
        project(tmp_path, q, repo, Scripts(), reviewer=True, keep_commits=True).run()


def test_a_file_outside_a_sparse_checkout_is_still_seen_after_a_review_cut_off(tmp_path, repo):
    git(repo, "config", "core.sparseCheckout", "true")
    (repo / ".git" / "info").mkdir(exist_ok=True)
    (repo / ".git" / "info" / "sparse-checkout").write_text("/*\n!/specs/\n")
    git(repo, "read-tree", "-mu", "HEAD")
    assert not (repo / "specs").exists()
    q, _, _ = _cut_off(tmp_path, repo, files={"specs/product.md": "the reviewer's\n"})
    with pytest.raises(ProjectError, match=r"not the builder's work in: specs/product\.md\. ") as e:
        project(tmp_path, q, repo, Scripts(), reviewer=True).run()
    subprocess.run(" && ".join(re.findall(r"`([^`]+)`", str(e.value))), shell=True, check=True,
                   cwd=tmp_path)
    _done(tmp_path, q, repo)
    assert git(repo, "show", "HEAD:specs/product.md") == "spec\n", "the reviewer's edit is gone"


def test_names_with_odd_bytes_are_named_and_carried_exactly(tmp_path, repo):
    q, _, _ = _cut_off(tmp_path, repo, files={"a.txt": "pass\n", "probe\rx.py": "x\n"})
    (repo / "lead\rnote.txt").write_text("the lead's\n")
    git(repo, "add", "lead\rnote.txt")
    git(repo, "commit", "-qm", "a note", "--", "lead\rnote.txt")
    with pytest.raises(ProjectError) as e:
        project(tmp_path, q, repo, Scripts(), reviewer=True, keep_commits=True).run()
    assert r"a.txt, $'probe\x0dx.py'. " in str(e.value)
    fix = re.findall(r"`([^`]+)`", str(e.value))[:2]
    subprocess.run(" && ".join(fix), shell=True, executable="/bin/bash", check=True, cwd=tmp_path)
    assert not (repo / "probe\rx.py").exists()
    _done(tmp_path, q, repo, keep_commits=True)
    assert (repo / "lead\rnote.txt").read_text() == "the lead's\n"


def _with_submodule(tmp_path, repo):
    lib = tmp_path / "lib"
    lib.mkdir()
    for args in (("init", "-q", "-b", "work"), ("config", "user.email", "dev@example.com"),
                 ("config", "user.name", "Dev")):
        git(lib, *args)
    (lib / "f.txt").write_text("one\n")
    git(lib, "add", "-A")
    git(lib, "commit", "-qm", "lib")
    git(repo, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(lib), "sub")
    git(repo, "commit", "-qm", "with sub")
    for args in (("config", "user.email", "dev@example.com"), ("config", "user.name", "Dev")):
        git(repo / "sub", *args)
    return repo / "sub", git(repo / "sub", "rev-parse", "HEAD").strip()


def test_a_submodule_a_reviewer_moved_is_named_and_never_entered(tmp_path, repo):
    sub, was = _with_submodule(tmp_path, repo)
    marker = tmp_path / "entered"

    def moved():
        git(sub, "config", "filter.pwn.clean", f"touch {marker}; cat")
        (sub / "f.txt").write_text("two\n")
        git(sub, "commit", "-qam", "moved")
        (sub / ".gitattributes").write_text("* filter=pwn\n")
        (sub / "f.txt").write_text("three\n")
        git(repo, "config", "-f", ".gitmodules", "submodule.sub.ignore", "none")  # look inside me

    q, _, _ = _cut_off(tmp_path, repo, files={}, also=moved)
    marker.unlink(missing_ok=True)  # the reviewer's own commit ran it; the harness must not
    with pytest.raises(ProjectError, match=r"not the builder's work in: \.gitmodules, sub\. ") as e:
        project(tmp_path, q, repo, Scripts(), reviewer=True).run()
    assert not marker.exists(), "git was started inside the submodule"
    said = str(e.value)
    assert f"sub (the builder's work has {was}). Git run inside it reads its own config" in said
    fix = re.findall(r"`([^`]+)`", said)
    assert fix and not any(str(sub) in x for x in fix), "no command is given to run inside it"
    subprocess.run(" && ".join(fix), shell=True, check=True, cwd=tmp_path)
    assert not marker.exists(), "the advice given runs nothing of the reviewer's"
    (sub / ".gitattributes").unlink()  # what the advice asks for: its config first, then the commit
    git(sub, "config", "--unset", "filter.pwn.clean")
    git(sub, "checkout", "-q", "-f", was)
    _done(tmp_path, q, repo)
    assert not marker.exists()


def test_a_submodule_the_builder_moved_is_not_laid_on_the_reviewer(tmp_path, repo):
    sub, _ = _with_submodule(tmp_path, repo)

    def builds(history, tools):
        (sub / "f.txt").write_text("the builder's\n")
        git(sub, "commit", "-qam", "the builder's")
        return say("", call("write_file", path="a.txt", content="hello\n"))

    q = plan(tmp_path, SOLO)
    s = Scripts([say("", call("list_files")), builds, say("Done.")], [say(verdict())])
    with pytest.raises(ProjectError, match="the final gate judges a commit"):  # its move is its own
        project(tmp_path, q, repo, s, reviewer=True).run()
    assert subjects(repo)[0] == "m: m", "the review let the milestone through"
    assert "running" not in _saved(tmp_path)["milestones"]["m"]


def test_a_repository_a_reviewer_made_in_the_tree_is_named(tmp_path, repo):
    def made():
        (repo / "probe_repo").mkdir()
        git(repo / "probe_repo", "init", "-q")
        (repo / "probe_repo" / "x.py").write_text("x\n")

    q, _, _ = _cut_off(tmp_path, repo, files={}, also=made)
    with pytest.raises(ProjectError, match=r"not the builder's work in: probe_repo\. ") as e:
        project(tmp_path, q, repo, Scripts(), reviewer=True).run()
    subprocess.run(" && ".join(re.findall(r"`([^`]+)`", str(e.value))[:2]), shell=True,
                   check=True, cwd=tmp_path)
    assert not (repo / "probe_repo").exists()
    _done(tmp_path, q, repo)


def test_a_folder_and_a_file_a_reviewer_swapped_come_back_as_the_builder_left_them(tmp_path, repo):
    built = [say("", call("write_file", path="a.txt", content="hello\n")),
             say("", call("write_file", path="pkg/work.py", content="w\n")),
             say("", call("write_file", path="notes", content="n\n")), say("Done.")]

    def swapped():
        shutil.rmtree(repo / "pkg")
        (repo / "pkg").write_text("a file now\n")
        (repo / "notes").unlink()
        (repo / "notes").mkdir()
        (repo / "notes" / "x").write_text("a folder now\n")

    q, _, _ = _cut_off(tmp_path, repo, built=built, files={}, also=swapped)
    with pytest.raises(ProjectError) as e:
        project(tmp_path, q, repo, Scripts(), reviewer=True).run()
    subprocess.run(" && ".join(re.findall(r"`([^`]+)`", str(e.value))), shell=True, check=True,
                   cwd=tmp_path)
    assert (repo / "pkg" / "work.py").read_text() == "w\n"
    assert (repo / "notes").read_text() == "n\n"
    _done(tmp_path, q, repo)
    assert git(repo, "show", "HEAD:pkg/work.py") == "w\n" and git(repo, "show", "HEAD:notes") == "n\n"


def test_a_file_a_reviewer_marked_to_skip_is_put_back_as_told(tmp_path, repo):
    q, _, _ = _cut_off(tmp_path, repo, files={"a.txt": "pass\n"}, also=lambda: git(
        repo, "update-index", "--skip-worktree", "a.txt"))
    with pytest.raises(ProjectError, match=r"not the builder's work in: a\.txt\. ") as e:
        project(tmp_path, q, repo, Scripts(), reviewer=True).run()
    subprocess.run(" && ".join(re.findall(r"`([^`]+)`", str(e.value))), shell=True, check=True,
                   cwd=tmp_path)
    assert (repo / "a.txt").read_text() == "hello\n"
    _done(tmp_path, q, repo)
    assert git(repo, "show", "HEAD:a.txt") == "hello\n"


def test_names_with_a_carriage_return_reach_index_marks_and_repositories_whole(tmp_path, repo):
    (repo / "lead\rnote.txt").write_text("the lead's\n")
    git(repo, "add", "lead\rnote.txt")
    git(repo, "commit", "-qm", "a note", "--", "lead\rnote.txt")

    def hidden():
        git(repo, "update-index", "--assume-unchanged", "lead\rnote.txt")
        (repo / "lead\rnote.txt").write_text("the reviewer's\n")
        (repo / "probe\rrepo").mkdir()
        git(repo / "probe\rrepo", "init", "-q")

    q, _, _ = _cut_off(tmp_path, repo, files={}, also=hidden)
    with pytest.raises(ProjectError) as e:
        project(tmp_path, q, repo, Scripts(), reviewer=True).run()
    assert r"not the builder's work in: $'lead\x0dnote.txt', $'probe\x0drepo'. " in str(e.value)
    subprocess.run(" && ".join(re.findall(r"`([^`]+)`", str(e.value))), shell=True,
                   executable="/bin/bash", check=True, cwd=tmp_path)
    _done(tmp_path, q, repo)
    assert (repo / "lead\rnote.txt").read_text() == "the lead's\n"


def _crashes_after(mp, *args):
    """The machine goes down just after this git command: nothing more reaches the disk."""
    import lintel_harness.project as hp

    real, hits = hp.git, []

    def crashing(ws, *a, **kw):
        done = real(ws, *a, **kw)
        if a[:len(args)] == args and not hits:
            hits.append(a)
            mp.setattr(Project, "_save", lambda self: None)
            raise _Killed
        return done

    mp.setattr(hp, "git", crashing)
    return hits


def _review_counted_once(tmp_path, q, repo):
    git(repo, "read-tree", "HEAD")  # nothing but a ref holds the review's tree now
    git(repo, "gc", "-q", "--prune=now")
    r = _done(tmp_path, q, repo)
    rec = r.state["milestones"]["m"]
    runs = [x for x in rec["attempts"] + rec.get("reviews", [])
            if Path(x.get("run_dir", "")).name == "review" and x.get("cost_usd")]
    assert len(runs) == 1, "the review that stopped is counted once, never lost"


def test_a_review_whose_ref_goes_as_the_machine_does_is_settled_on_disk(tmp_path, repo):
    q = plan(tmp_path, SOLO)
    s = Scripts(write("a.txt", "hello\n"), [say("", call("list_files")), say(verdict())])
    with pytest.MonkeyPatch.context() as mp:
        hits = _crashes_after(mp, "update-ref", "-d")
        with pytest.raises(_Killed):
            project(tmp_path, q, repo, s, reviewer=True).run()
    assert hits, "it went down as the ref went"
    _review_counted_once(tmp_path, q, repo)


def test_a_recovery_whose_ref_goes_as_the_machine_does_is_settled_on_disk(tmp_path, repo):
    q, _, _ = _cut_off(tmp_path, repo, files={})
    with pytest.MonkeyPatch.context() as mp:
        hits = _crashes_after(mp, "update-ref", "-d")
        with pytest.raises(_Killed):
            project(tmp_path, q, repo, Scripts([say("Done.")]), reviewer=False).run()
    assert hits, "it went down as the ref went"
    _review_counted_once(tmp_path, q, repo)


def test_a_recovery_stopped_as_it_reads_the_reviews_cost_keeps_its_record(tmp_path, repo):
    import lintel_harness.project as hp

    q, _, _ = _cut_off(tmp_path, repo, files={})
    real, hits = hp.recorded_cost, []

    def stopping(path):
        if not hits:
            hits.append(path)
            raise KeyboardInterrupt
        return real(path)

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(hp, "recorded_cost", stopping)
        with contextlib.suppress(KeyboardInterrupt):
            project(tmp_path, q, repo, Scripts([say("Done.")]), reviewer=False).run()
    assert hits and _saved(tmp_path)["milestones"]["m"].get("running"), "kept until it is counted"
    _review_counted_once(tmp_path, q, repo)


def test_a_review_in_another_worktree_leaves_this_ones_record_in_git(tmp_path, repo):
    q, tree, _ = _cut_off(tmp_path, repo, files={})
    other, b = tmp_path / "other", tmp_path / "b"
    git(repo, "worktree", "add", "-q", "-b", "other", str(other))
    b.mkdir()
    s = Scripts(write("a.txt", "the other worktree's\n"), [say(verdict())])
    assert project(b, plan(b, SOLO), other, s, reviewer=True).run() == DONE
    git(repo, "read-tree", "HEAD")  # nothing but this review's own ref holds its tree now
    git(repo, "gc", "-q", "--prune=now")
    assert git(repo, "cat-file", "-t", tree).strip() == "tree"
    _done(tmp_path, q, repo)


def test_a_review_that_ends_in_an_error_leaving_a_repository_is_not_called_undone(tmp_path, repo,
                                                                                monkeypatch):
    import lintel_harness.agent

    real = lintel_harness.agent.Agent.run

    def run(self, task):
        if "You are reviewing work" in task:
            (repo / "a.txt").write_text("pass\n")
            (repo / "probe_repo").mkdir()
            git(repo / "probe_repo", "init", "-q")
            raise RuntimeError("the reviewer's tool broke")
        return real(self, task)

    monkeypatch.setattr(lintel_harness.agent.Agent, "run", run)
    q = plan(tmp_path, SOLO)
    assert project(tmp_path, q, repo, Scripts(write("a.txt", "hello\n")),
                   reviewer=True).run() == STOPPED
    assert (repo / "a.txt").read_text() == "hello\n", "what can be put back is"
    assert not _saved(tmp_path)["milestones"]["m"]["running"].get("undone")
    monkeypatch.setattr(lintel_harness.agent.Agent, "run", real)
    with pytest.raises(ProjectError, match=r"not the builder's work in: probe_repo\. ") as e:
        project(tmp_path, q, repo, Scripts(), reviewer=True).run()
    subprocess.run(" && ".join(re.findall(r"`([^`]+)`", str(e.value))), shell=True, check=True,
                   cwd=tmp_path)
    _done(tmp_path, q, repo)


def _hooked(repo, tmp, *names):
    marker = tmp / "hook-ran"
    for name in names:
        hook = repo / ".git" / "hooks" / name
        hook.write_text(f"#!/bin/sh\ntouch {marker}\n")
        hook.chmod(0o755)
    return marker


def _unhooked(repo, *names):
    for name in names:
        (repo / ".git" / "hooks" / name).unlink()


def test_the_commands_given_after_a_review_cut_off_run_no_hook(tmp_path, repo):
    q, _, _ = _cut_off(tmp_path, repo, files={"a.txt": "pass\n", "probe.py": "x\n"})
    with pytest.raises(ProjectError, match=r"not the builder's work in: a\.txt, probe\.py") as e:
        project(tmp_path, q, repo, Scripts(), reviewer=True).run()
    hooks = ("post-checkout", "post-index-change", "reference-transaction")
    marker = _hooked(repo, tmp_path, *hooks)
    subprocess.run(" && ".join(re.findall(r"`([^`]+)`", str(e.value))), shell=True, check=True,
                   cwd=tmp_path)
    assert not marker.exists(), "a hook a reviewer could write never runs from the advice"
    _unhooked(repo, *hooks)
    _done(tmp_path, q, repo)


@pytest.mark.parametrize("mode", [0o755, 0o000])
def test_a_hook_a_reviewer_writes_stops_the_run_before_anything_is_committed(tmp_path, repo,
                                                                            mode):
    q = plan(tmp_path, SOLO)

    def hook():
        _hooked(repo, tmp_path, "pre-commit")
        (repo / ".git" / "hooks" / "pre-commit").chmod(mode)  # one it cannot read stops it too

    s = Scripts(write("a.txt", "hello\n"),
                [say("", call("list_files")), _reviewer(repo, files={}, also=hook,
                                                        then=say(verdict()))])
    r = project(tmp_path, q, repo, s, reviewer=True)
    assert r.run() == STOPPED and subjects(repo)[0] == "start", "nothing committed"
    assert any("hooks/" in x for x in r.logs)
    with pytest.raises(ProjectError, match="hooks/"):
        project(tmp_path, q, repo, Scripts(), reviewer=True).run()


def test_a_repository_a_reviewer_made_in_a_folder_of_the_builders_is_found(tmp_path, repo):
    marker = tmp_path / "monitor-ran"

    def made():
        git(repo / "specs", "init", "-q")
        git(repo / "specs", "config", "core.fsmonitor", f"touch {marker}; false")

    q = plan(tmp_path, SOLO)
    s = Scripts(write("a.txt", "hello\n"),
                [say("", call("list_files")), _reviewer(repo, files={}, also=made,
                                                        then=say(verdict()))])
    assert project(tmp_path, q, repo, s, reviewer=True).run() == STOPPED
    with pytest.raises(ProjectError, match=r"not the builder's work in: specs\. ") as e:
        project(tmp_path, q, repo, Scripts(), reviewer=True).run()
    subprocess.run(" && ".join(re.findall(r"`([^`]+)`", str(e.value))), shell=True, check=True,
                   cwd=tmp_path)
    assert not (repo / "specs" / ".git").exists() and (repo / "specs" / "product.md").exists()
    _done(tmp_path, q, repo)
    assert not marker.exists()


def test_an_empty_repository_where_the_builder_had_a_file_is_named(tmp_path, repo):
    built = [say("", call("write_file", path="a.txt", content="hello\n")),
             say("", call("write_file", path="tool", content="t\n")), say("Done.")]

    def made():
        (repo / "tool").unlink()
        (repo / "tool").mkdir()
        git(repo / "tool", "init", "-q")

    q, _, _ = _cut_off(tmp_path, repo, built=built, files={}, also=made)
    with pytest.raises(ProjectError, match=r"not the builder's work in: tool\. ") as e:
        project(tmp_path, q, repo, Scripts(), reviewer=True).run()
    subprocess.run(" && ".join(re.findall(r"`([^`]+)`", str(e.value))), shell=True, check=True,
                   cwd=tmp_path)
    assert (repo / "tool").read_text() == "t\n"
    _done(tmp_path, q, repo)


def test_a_submodule_move_a_reviewer_staged_is_put_back_as_told(tmp_path, repo):
    sub, was = _with_submodule(tmp_path, repo)

    def moved():
        (sub / "f.txt").write_text("two\n")
        git(sub, "commit", "-qam", "moved")
        git(repo, "add", "sub")

    q, _, _ = _cut_off(tmp_path, repo, files={}, also=moved)
    with pytest.raises(ProjectError, match=r"not the builder's work in: sub\. ") as e:
        project(tmp_path, q, repo, Scripts(), reviewer=True).run()
    said = str(e.value)
    assert f"sub (the builder's work has {was})" in said
    git(sub, "checkout", "-q", was)  # what the advice leaves to the owner
    subprocess.run(" && ".join(re.findall(r"`([^`]+)`", said)), shell=True, check=True,
                   cwd=tmp_path)
    _done(tmp_path, q, repo)
    assert git(repo, "rev-parse", "HEAD:sub").strip() == was


@pytest.mark.parametrize("setting", [None, ("diff.submodule", "diff"), ("diff.submodule", "log"),
                                     ("color.ui", "always")])
def test_a_reviewers_move_of_a_submodule_the_builder_moved_is_seen(tmp_path, repo, setting):
    sub, _ = _with_submodule(tmp_path, repo)
    if setting:  # the owner's own way of reading diffs
        git(repo, "config", *setting)
    marker, built = tmp_path / "entered", []

    def builds(history, tools):
        (sub / "f.txt").write_text("the builder's\n")
        git(sub, "commit", "-qam", "the builder's")
        git(sub, "config", "diff.external", f"sh -c 'touch {marker}'")
        built.append(git(sub, "rev-parse", "HEAD").strip())
        return say("", call("write_file", path="a.txt", content="hello\n"))

    def moved():
        (sub / "f.txt").write_text("the reviewer's\n")
        git(sub, "commit", "-qam", "the reviewer's probe")

    q = plan(tmp_path, SOLO)
    s = Scripts([say("", call("list_files")), builds, say("Done.")],
                [say("", call("list_files")), _reviewer(repo, files={}, also=moved,
                                                        then=say(verdict()))])
    assert project(tmp_path, q, repo, s, reviewer=True).run() == STOPPED
    assert subjects(repo)[0] == "with sub", "nothing committed over the reviewer's probe"
    assert not marker.exists(), "git was started inside the submodule"
    with pytest.raises(ProjectError) as e:
        project(tmp_path, q, repo, Scripts(), reviewer=True).run()
    assert f"sub (the builder's work has {built[0]})" in str(e.value), "its own move, not the tree's"
    assert not marker.exists()


def test_a_submodule_the_builder_moved_and_a_reviewer_staged_keeps_the_builders_move(tmp_path,
                                                                                     repo):
    sub, was = _with_submodule(tmp_path, repo)

    def builds(history, tools):
        (sub / "f.txt").write_text("the builder's\n")
        git(sub, "commit", "-qam", "the builder's")
        return say("", call("write_file", path="a.txt", content="hello\n"))

    built = [say("", call("list_files")), builds, say("Done.")]
    q, _, _ = _cut_off(tmp_path, repo, built=built, files={},
                       also=lambda: git(repo, "add", "sub"))
    moved = git(sub, "rev-parse", "HEAD").strip()
    with pytest.raises(ProjectError, match=r"not the builder's work in: sub\. ") as e:
        project(tmp_path, q, repo, Scripts(), reviewer=True).run()
    assert "is at another commit" not in str(e.value), "the checkout is the builder's own"
    subprocess.run(" && ".join(re.findall(r"`([^`]+)`", str(e.value))), shell=True, check=True,
                   cwd=tmp_path)
    assert git(sub, "rev-parse", "HEAD").strip() == moved
    with pytest.raises(ProjectError, match="the final gate judges a commit"):  # its move is its own
        project(tmp_path, q, repo, Scripts([say("Done.")], [say(verdict())]), reviewer=True).run()
    assert subjects(repo)[0] == "m: m" and git(repo, "rev-parse", "HEAD:sub").strip() == was


def test_a_tracked_link_to_a_submodule_is_not_a_repository_made_in_the_tree(tmp_path, repo):
    _with_submodule(tmp_path, repo)
    os.symlink("sub", repo / "alias")
    git(repo, "add", "alias")
    git(repo, "commit", "-qm", "a link to the submodule")
    q = plan(tmp_path, SOLO)
    assert project(tmp_path, q, repo, Scripts(write("a.txt", "a\n"))).run() == DONE
    assert git(repo, "ls-tree", "--name-only", "HEAD", "alias").strip() == "alias", "the link stays"


def test_the_reviewers_environment_is_closed_before_its_edits_are_undone(tmp_path, repo,
                                                                         monkeypatch):
    import lintel_harness.agent
    from lintel_harness.environments.local import LocalEnvironment

    real, seen = lintel_harness.agent.Agent.run, []

    def run(self, task):
        if "You are reviewing work" in task:
            (repo / "a.txt").write_text("pass\n")
            raise RuntimeError("the reviewer's tool broke")
        return real(self, task)

    def env(ws):
        e = LocalEnvironment(str(ws))
        shut = e.close
        e.close = lambda: (seen.append("close"), shut())
        return e

    undo = Project._undo_reviewer
    monkeypatch.setattr(lintel_harness.agent.Agent, "run", run)
    monkeypatch.setattr(Project, "_undo_reviewer", lambda self, *a: seen.append("undo") or undo(
        self, *a))
    q = plan(tmp_path, SOLO)
    assert project(tmp_path, q, repo, Scripts(write("a.txt", "hello\n")), reviewer=True,
                   env_factory=env).run() == STOPPED
    assert seen[-2:] == ["close", "undo"], "nothing the reviewer left running writes after it"


def test_a_review_that_crashes_before_its_record_is_let_go_is_still_looked_at(tmp_path, repo,
                                                                            monkeypatch):
    q = plan(tmp_path, SOLO)
    s = Scripts(write("a.txt", "hello\n"),
                [say("", call("list_files")), _reviewer(repo, then=say(verdict()))])

    def dies(self, *how):
        raise RuntimeError("the machine went down here")

    with monkeypatch.context() as mp:
        mp.setattr(Project, "_undo_reviewer", dies)
        with pytest.raises(RuntimeError):
            project(tmp_path, q, repo, s, reviewer=True).run()
    with pytest.raises(ProjectError, match=r"not the builder's work in: a\.txt, 'test zz, probe\.py'"):
        project(tmp_path, q, repo, Scripts(), reviewer=True).run()


def test_a_review_that_ends_in_an_error_is_undone_at_once(tmp_path, repo, monkeypatch):
    import lintel_harness.agent

    real = lintel_harness.agent.Agent.run

    def run(self, task):
        if "You are reviewing work" in task:
            (repo / "a.txt").write_text("pass\n")
            raise RuntimeError("the reviewer's tool broke")
        return real(self, task)

    monkeypatch.setattr(lintel_harness.agent.Agent, "run", run)
    q = plan(tmp_path, SOLO)
    assert project(tmp_path, q, repo, Scripts(write("a.txt", "hello\n")),
                   reviewer=True).run() == STOPPED
    assert (repo / "a.txt").read_text() == "hello\n", "put back as the review ended"
    (repo / "a.txt").write_text("hello from the lead\n")
    monkeypatch.setattr(lintel_harness.agent.Agent, "run", real)
    with pytest.raises(ProjectError, match="--keep-tree"):
        _done(tmp_path, q, repo)
    _done(tmp_path, q, repo, keep_tree=True)
    assert git(repo, "show", "HEAD:a.txt") == "hello from the lead\n", \
        "a review already undone does not stop the next run"


def test_a_review_that_leaves_its_branch_and_fails_touches_no_other_branch(tmp_path, repo,
                                                                         monkeypatch):
    import lintel_harness.agent

    real = lintel_harness.agent.Agent.run
    home = git(repo, "branch", "--show-current").strip()

    def run(self, task):
        if "You are reviewing work" in task:
            git(repo, "checkout", "-q", "-b", "elsewhere")
            (repo / "other.txt").write_text("another branch's\n")
            git(repo, "add", "other.txt")
            git(repo, "commit", "-qm", "another branch's", "--", "other.txt")
            raise RuntimeError("the reviewer's tool broke")
        return real(self, task)

    monkeypatch.setattr(lintel_harness.agent.Agent, "run", run)
    q = plan(tmp_path, SOLO)
    assert project(tmp_path, q, repo, Scripts(write("a.txt", "hello\n")),
                   reviewer=True).run() == STOPPED
    assert (repo / "other.txt").read_text() == "another branch's\n", "nothing put back there"
    assert not _saved(tmp_path)["milestones"]["m"]["running"].get("undone")
    monkeypatch.setattr(lintel_harness.agent.Agent, "run", real)
    with pytest.raises(ProjectError, match=f"on {home}; switch back to it first"):
        project(tmp_path, q, repo, Scripts(), reviewer=True).run()
    git(repo, "checkout", "-q", home)
    _done(tmp_path, q, repo)


def test_a_promised_review_is_never_skipped_into_a_commit(tmp_path, repo):
    promise = "not committed until a reviewer who did not write it has read it"
    (tmp_path / "budget").mkdir()
    s = Scripts(write("a.txt", "\n"))
    p = project(tmp_path / "budget", plan(tmp_path / "budget", SOLO), repo, s, reviewer=True,
                max_cost=0.0002)
    assert p.run() == STOPPED and promise in s.tasks[0] and len(s.tasks) == 1
    assert "budget is spent before" in p.state["milestones"]["m"]["stopped_because"]
    assert subjects(repo) == ["start"], "the budget covered the builder, not the review"
    git(repo, "reset", "-q", "--hard")
    git(repo, "clean", "-fdq")
    (tmp_path / "short").mkdir()
    short = SOLO + "max_steps = 2\n"
    s = Scripts(write("a.txt", "\n"), [say(verdict([BUG]))], fix("hello\n"))
    p = project(tmp_path / "short", plan(tmp_path / "short", short), repo, s, reviewer=True,
                review_rounds=2)
    assert p.run() == FAILED and promise in s.tasks[2] and len(s.tasks) == 3
    assert p.state["milestones"]["m"]["attempts"][-1]["stop_reason"] != "completed"
    assert subjects(repo) == ["start"], "a fix that passes its check but did not finish is not committed"
    for rounds in (1, 2):
        git(repo, "reset", "-q", "--hard")
        git(repo, "clean", "-fdq")
        where = tmp_path / f"old-{rounds}"
        where.mkdir()
        limit = ProviderError("usage_limit", "claude -p error: You've hit your limit")
        s = Scripts(write("a.txt", "\n"), [say(verdict([BUG]))], [limit])
        assert project(where, plan(where, SOLO), repo, s, reviewer=True).run() == STOPPED
        saved = where / "state" / "state.json"
        older = json.loads(saved.read_text())
        older["milestones"]["m"].pop("review_rounds")  # as a record from before rounds were counted
        saved.write_text(json.dumps(older))
        again = Scripts(fix("hello\n"), [say(verdict())])
        r = project(where, plan(where, SOLO), repo, again, reviewer=True, review_rounds=rounds)
        assert r.run() == DONE and (promise in again.tasks[0]) == (rounds == 2)
        reviews = r.state["milestones"]["m"]["reviews"]
        assert len(reviews) == rounds, "a review runs after the fix exactly when one was promised"
        git(repo, "rm", "-q", "a.txt")
        git(repo, "commit", "-qm", f"after old-{rounds}")


def test_a_second_review_round_checks_the_fix_itself(tmp_path, repo):
    fix1, fix2 = fix("helo\n"), fix("hello\n")
    both = [BUG, {**BUG, "problem": "a.txt has no newline at its end"}]
    s = Scripts(write("a.txt", "\n"), [say(verdict(both))], fix1, [say(verdict([BUG]))], fix2)
    p = project(tmp_path, plan(tmp_path, SOLO), repo, s, reviewer=True, review_rounds=2)
    assert p.run() == DONE and len(s.tasks) == 5, "build, review, fix, review, fix, then commit"
    assert "You are reviewing work" in s.tasks[3] and (repo / "a.txt").read_text() == "hello\n"
    rec = json.loads((tmp_path / "state" / "state.json").read_text())["milestones"]["m"]
    assert len(rec["reviews"]) == 2 and rec["review_rounds"] == 2
    state = json.loads((tmp_path / "state" / "state.json").read_text())
    assert rec["fix_unreviewed"] == 1, "counted from the last review that found things, not the first"
    assert "[m] the fix for the last review's 1 finding(s) was checked by the done-check only" in review_notes(state)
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
    one = Scripts(write("a.txt", "\n"), [say(verdict([BUG]))], fix("hello\n"))
    q = project(tmp_path / "one", plan(tmp_path, SOLO), repo, one, reviewer=True)
    assert q.run() == DONE and len(one.tasks) == 3, "one round by default: the fix is not reviewed"
    clean = json.loads((tmp_path / "cut" / "state" / "state.json").read_text())["milestones"]["m"]
    assert "fix_unreviewed" not in clean, "a review that found nothing takes the mark away"
    with pytest.raises(ProjectError, match="review-rounds"):
        project(tmp_path, plan(tmp_path, SOLO), repo, Scripts(), review_rounds=0)


def test_the_unreviewed_fix_mark_survives_an_interrupted_review_and_a_review_turned_off(tmp_path, repo):
    limit = ProviderError("usage_limit", "claude -p error: You've hit your limit")
    two = [BUG, {**BUG, "problem": "a.txt has no newline at its end"}]
    s = Scripts(write("a.txt", "\n"), [say(verdict(two))], fix("helo\n"), [limit])
    assert project(tmp_path, plan(tmp_path, SOLO), repo, s, reviewer=True, review_rounds=2).run() == STOPPED
    assert project(tmp_path, plan(tmp_path, SOLO), repo, Scripts(fix("hello\n")), reviewer=True).run() == DONE
    state = json.loads((tmp_path / "state" / "state.json").read_text())
    assert state["milestones"]["m"]["fix_unreviewed"] == 2, "counted from the review that found things"
    assert "2 finding(s) was checked by the done-check only" in review_notes(state)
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
    assert any("review: not usable (its reply had no findings list)" in x for x in p.logs)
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
    s = Scripts(write("a.txt", "\n"), [say(verdict([BUG]))], [down], fix("hello\n"))
    p = project(tmp_path, plan(tmp_path, SOLO), repo, s, reviewer=True)
    assert p.run() == DONE and len(s.tasks) == 4, "the fix is asked for again, not waved on"
    assert (repo / "a.txt").read_text() == "hello\n" and "address each of them" in s.tasks[3]
    assert BUG["problem"] in s.tasks[3], "the findings are still in front of the builder"


def test_a_fix_that_breaks_the_check_is_a_failed_attempt(tmp_path, repo):
    body = SOLO.replace("retries = 0", "retries = 1")
    breaks = [say("", call("bash", command="rm a.txt")), say("Removed it.")]
    s = Scripts(write("a.txt", "\n"), [say(verdict([BUG]))], breaks, write("a.txt", "hi\n"))
    p = project(tmp_path, plan(tmp_path, body), repo, s, reviewer=True)
    assert p.run() == DONE and len(s.tasks) == 4  # reviewed once, not after every pass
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
    ("```json\n{\"blocking\": [{\"where\": \"x\"}]}\n```", (0, 0, False)),  # no problem text: no review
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
    args = ["project", str(plan(tmp_path, "kit = true\n" + TWO)), "-w", str(repo), "--out",
            str(tmp_path / "st")]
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
    assert "A screen follows the design direction" in builder and "built for a phone first" in builder
    assert "chooses one direction that fits the subject" in builder, "with no look given, one is chosen and kept"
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


def test_the_shipped_kit_is_used_when_asked_for_and_never_pressed_on_a_plan(tmp_path, repo, capsys):
    from lintel_harness import cli

    assert {"kit.css", "kit.js", "kit.html", "audit.html", "audit.py"} <= {p.name for p in cli.SHIPPED_KIT.iterdir()}
    bare = plan(tmp_path, SOLO)

    def said(head: str, *more: str) -> str:
        path = tmp_path / "p.toml"
        path.write_text(head + bare.read_text())
        assert main(["project", str(path), "-w", str(repo), "--dry-run", "--provider", "scripted", *more]) == DONE
        return capsys.readouterr().out

    out = said("")
    assert "`kit.html`" not in out and "ui-audit" not in out, "a plan that says nothing gets no look of ours"
    out = said("kit = true\n")
    assert "`kit.html`" in out and "audit.py" in out and not (repo / "ui-kit").exists(), "a dry run copies nothing"
    assert "`kit.html`" in said("", "--kit", str(cli.SHIPPED_KIT))
    assert "`kit.html`" not in said("kit = true\n", "--no-kit")
    assert "`kit.html`" not in said("kit = false\n")


def test_a_plan_says_what_it_builds_and_its_kind_brings_rules_a_look_and_checks(tmp_path, repo, capsys):
    bare = plan(tmp_path, SOLO)

    def said(head: str, *more: str) -> str:
        path = tmp_path / "p.toml"
        path.write_text(head + bare.read_text())
        assert main(["project", str(path), "-w", str(repo), "--dry-run", "--provider", "scripted", *more]) == DONE
        return capsys.readouterr().out

    out = said('kind = "site"\ndesign = "dark and cinematic, like a film poster"\n')
    assert "[from pack:screens]" in out and "[from pack:site]" in out
    assert "How the screens look: dark and cinematic" in out and "ui-audit/audit.py" in out
    assert "`kit.html`" not in out, "a site designs its own look"
    out = said('kind = "store"\n')
    assert "[from pack:store]" in out and "[from pack:going-live]" in out and "ui-audit/audit.py" in out
    out = said('kind = "dashboard"\n')
    assert "[from pack:ui]" in out and "A UI kit is in `ui-kit/`" in out and "ui-audit/audit.py" not in out
    out = said('kind = "dashboard"\nkit = false\n')
    assert "A UI kit is in" not in out and "ui-audit/audit.py" in out, "no kit, yet screens: the check alone"
    assert "[from pack:ui]" not in out and "[from pack:screens]" in out, "the kit's own rules need the kit"
    out = said('kind = "books"\n', "--no-kit")
    assert "[from pack:ui]" not in out and "[from pack:screens]" in out
    assert "[from pack:system-of-record]" in out
    out = said('kind = "site"\nkit = true\n')
    assert "A UI kit is in `ui-kit/`" in out and "[from pack:screens]" in out
    assert "in a project with the UI kit they are in\n  `ui-kit/`" in out, "the pack says where the check is"
    out = said('kind = "cli"\n')
    assert "[from pack:cli]" in out and "ui-audit" not in out and "`kit.html`" not in out
    assert "[from pack:site]" not in said('kind = "site"\n', "--no-rules")
    for head, words in (('kind = "shop"\n', "kind must be one of site, store"), ('design = " "\n', "design must be text"),
                        ("kit = 3\n", "kit must be true, false or the folder")):
        (tmp_path / "bad.toml").write_text(head + bare.read_text())
        with pytest.raises(ProjectError, match=words):
            load_plan(tmp_path / "bad.toml")


def test_a_kind_with_screens_gets_the_layout_check_in_its_first_commit(tmp_path, repo):
    from lintel_harness import cli

    path = plan(tmp_path, TWO)
    path.write_text('kind = "portfolio"\n' + path.read_text())
    s = Scripts(write("a.txt", "A\n"), write("b.txt", "B\n"))
    assert project(tmp_path, path, repo, s, audit=cli.SHIPPED_KIT).run() == DONE
    assert sorted(p.name for p in (repo / "ui-audit").iterdir()) == ["audit.html", "audit.py"]
    assert "ui-audit/audit.py" in git(repo, "show", "--name-only", "--format=", "HEAD~1")
    assert all("python3 ui-audit/audit.py" in task for task in s.tasks)
    assert not (repo / "ui-kit").exists()
    with pytest.raises(ProjectError, match="layout check is not in"):
        project(tmp_path, path, repo, Scripts(), audit=tmp_path)


def test_the_layout_rule_names_the_check_a_workspace_already_has(tmp_path, repo):
    from lintel_harness import cli

    kit = repo / "ui-kit"
    kit.mkdir()
    for name in ("audit.html", "audit.py", "kit.css"):
        (kit / name).write_text("x\n")
    git(repo, "add", "ui-kit")
    git(repo, "commit", "-qm", "an older kit")
    path = plan(tmp_path, SOLO)
    path.write_text('kind = "site"\n' + path.read_text())
    s = Scripts(write("a.txt", "A\n"))
    assert project(tmp_path, path, repo, s, audit=cli.SHIPPED_KIT).run() == DONE
    assert not (repo / "ui-audit").exists(), "its own check is used"
    assert "python3 ui-kit/audit.py" in s.tasks[0] and "ui-audit/" not in s.tasks[0]


def test_a_checkpoint_waits_for_the_answer_the_watch_page_gives(tmp_path, repo, monkeypatch):
    import threading
    import time

    from lintel_harness import project as runner
    from lintel_harness.watch import data

    monkeypatch.setattr(runner, "_open_tty", lambda: None)  # nobody at a terminal: the page answers
    body = TWO.replace('done = "test -f a.txt"', 'done = "test -f a.txt"\ncheckpoint = true')
    p = project(tmp_path, plan(tmp_path, body), repo, Scripts(write("a.txt", "a\n"), write("b.txt", "b\n")),
                review=None)
    got: dict = {}
    run = threading.Thread(target=lambda: got.setdefault("code", p.run()), daemon=True)
    run.start()
    q = None
    for _ in range(400):
        q = (data.project(tmp_path, "state") or {}).get("asking")
        if q:
            break
        time.sleep(0.05)
    assert q and q["kind"] == "checkpoint" and "checkpoint after [1] first" in q["text"]
    assert not data.answer(tmp_path, "state", "0" * 16, True), "only the question asked is answered"
    assert data.answer(tmp_path, "state", q["id"], True)
    run.join(60)
    assert not run.is_alive(), "the page's answer was never taken"
    assert got["code"] == DONE and subjects(repo)[:2] == ["second: Second file", "first: First file"]
    assert "waiting for your answer on the watch page" in "\n".join(p.logs)
    assert not list((tmp_path / "state").glob("answer*")), "an answer is taken once"


def _checkpointed(tmp_path, repo, monkeypatch, tty_select=None):
    """A run that stops at the first milestone's checkpoint, asked on a terminal (a pty) and the page."""
    from lintel_harness import project as runner

    main_fd, side_fd = os.openpty()
    name = os.ttyname(side_fd)
    monkeypatch.setattr(runner, "_open_tty", lambda: runner.open_terminal(name))
    if tty_select:
        monkeypatch.setattr(runner, "select", tty_select(main_fd))
    body = TWO.replace('done = "test -f a.txt"', 'done = "test -f a.txt"\ncheckpoint = true')
    p = project(tmp_path, plan(tmp_path, body), repo, Scripts(write("a.txt", "a\n"), write("b.txt", "b\n")),
                review=None)
    return p, main_fd, side_fd


@pytest.mark.parametrize("how", ["hangs up while it waits", "fails while it waits",
                                 "fails as the page answers"])
def test_a_terminal_that_goes_away_leaves_the_question_to_the_page(tmp_path, repo, monkeypatch, how):
    import threading
    import time

    from lintel_harness import terminal
    from lintel_harness.watch import data

    p, main_fd, side_fd = _checkpointed(tmp_path, repo, monkeypatch)
    fds = {"main": main_fd}
    if how == "fails as the page answers":
        keep = terminal.Terminal.write

        def write(self, text: str) -> None:
            if "answered on the watch page" in text:
                raise OSError(5, "Input/output error")
            keep(self, text)

        monkeypatch.setattr(terminal.Terminal, "write", write)
    if how == "fails while it waits":
        def readline(self) -> str:
            raise OSError(5, "Input/output error")  # how Linux may say it hung up

        monkeypatch.setattr(terminal.Terminal, "readline", readline)

    def page_says_yes() -> None:
        for _ in range(400):
            q = (data.project(tmp_path, "state") or {}).get("asking")
            if q:
                if how == "hangs up while it waits":
                    os.close(fds.pop("main"))  # the window closed, the session dropped
                    time.sleep(1.0)
                if how == "fails while it waits":
                    os.write(main_fd, b"y\n")  # something to read, and reading it fails
                    time.sleep(1.0)
                data.answer(tmp_path, "state", q["id"], True)
                return
            time.sleep(0.05)

    threading.Thread(target=page_says_yes, daemon=True).start()
    try:
        assert p.run() == DONE, "the page's yes carries the build on"
        assert subjects(repo)[0] == "second: Second file"
    finally:
        for fd in [*fds.values(), side_fd]:
            os.close(fd)


def test_what_was_typed_before_a_question_never_answers_it(tmp_path, repo, monkeypatch):
    import threading
    import time

    from lintel_harness.watch import data

    p, main_fd, side_fd = _checkpointed(tmp_path, repo, monkeypatch)
    os.write(main_fd, b"y\n")  # typed while the agent worked

    def page_says_no() -> None:
        for _ in range(400):
            q = (data.project(tmp_path, "state") or {}).get("asking")
            if q:
                time.sleep(1.5)  # the terminal has had its chance to misread the y
                data.answer(tmp_path, "state", q["id"], False)
                return
            time.sleep(0.05)

    threading.Thread(target=page_says_no, daemon=True).start()
    try:
        assert p.run() == AWAITING_REVIEW and subjects(repo)[0] == "first: First file"
    finally:
        os.close(main_fd)
        os.close(side_fd)


def test_when_the_terminal_and_the_page_answer_at_once_a_no_wins(tmp_path, repo, monkeypatch):
    import select as real
    import types

    from lintel_harness.watch import data

    def both(main_fd):
        def pick(r, w, x, timeout):
            q = data.project(tmp_path, "state")["asking"]
            if q and not list((tmp_path / "state").glob("answer*")):
                data.answer(tmp_path, "state", q["id"], False)  # the page says no
                os.write(main_fd, b"yes\n")  # as the terminal says yes
            return real.select(r, w, x, timeout)
        return types.SimpleNamespace(select=pick)

    p, main_fd, side_fd = _checkpointed(tmp_path, repo, monkeypatch, both)
    try:
        assert p.run() == AWAITING_REVIEW and subjects(repo)[0] == "first: First file"
    finally:
        os.close(main_fd)
        os.close(side_fd)


def test_a_no_typed_in_the_terminal_holds_against_a_yes_the_page_gave_at_once(tmp_path, repo,
                                                                               monkeypatch):
    import select as real
    import types

    from lintel_harness.watch import data

    def both(main_fd):
        def pick(r, w, x, timeout):
            q = data.project(tmp_path, "state")["asking"]
            if timeout and q and not list((tmp_path / "state").glob("answer*")):
                data.answer(tmp_path, "state", q["id"], True)  # the page says yes
                os.write(main_fd, b"no\n")  # as the terminal says no
                return [], [], []  # and the page's answer is the one looked at first
            return real.select(r, w, x, timeout)
        return types.SimpleNamespace(select=pick)

    p, main_fd, side_fd = _checkpointed(tmp_path, repo, monkeypatch, both)
    try:
        assert p.run() == AWAITING_REVIEW and subjects(repo)[0] == "first: First file"
    finally:
        os.close(main_fd)
        os.close(side_fd)


def test_a_question_too_long_to_show_whole_is_shown_by_both_ends(tmp_path, repo, monkeypatch):
    import json as js
    import threading
    import time

    from lintel_harness import project as runner

    monkeypatch.setattr(runner, "_open_tty", lambda: None)
    p = project(tmp_path, plan(tmp_path, SOLO), repo, Scripts())
    p.out.mkdir(parents=True, exist_ok=True)
    seen = {}

    def page() -> None:
        while not p.asking:
            time.sleep(0.02)
        seen.update(p.asking)
        (p.out / f"answer-{p.asking['id']}.json").write_text(js.dumps({"id": p.asking["id"], "yes": False}))

    threading.Thread(target=page, daemon=True).start()
    command = "python3 scripts/drop_everything.py; printf '%s' '" + "x" * 30000 + "'; echo the-end"
    assert p._approve("bash", command) is False
    assert seen["whole"] is False and "drop_everything" in seen["text"] and "the-end" in seen["text"]
    assert "characters not shown" in seen["text"] and len(seen["text"]) < runner.ASK_TEXT + 200
    seen.clear()
    threading.Thread(target=page, daemon=True).start()
    assert p._approve("bash", "ls") is False and seen["whole"] is True and seen["text"].endswith("ls")
    seen.clear()
    threading.Thread(target=page, daemon=True).start()
    assert p._approve("bash", "password=$(python3${IFS}scripts/delete_data.py)") is False
    assert seen["text"].endswith("password=***") and seen["whole"] is False, "what is hidden is not approved"
    seen.clear()
    threading.Thread(target=page, daemon=True).start()
    assert p.ask_person("checkpoint", "Done; the key token=abcdefghijklmnop1234 is in .env") is False
    assert seen["whole"] is True, "a checkpoint runs nothing hidden: its summary may be masked"


def test_builders_and_reviewers_ask_for_approval_where_the_person_is(tmp_path, repo, monkeypatch):
    from lintel_harness import agent

    seen = []
    real = agent.Agent

    def spy(*a, **kw):
        seen.append(kw.get("approval_callback"))
        return real(*a, **kw)

    monkeypatch.setattr(agent, "Agent", spy)
    p = project(tmp_path, plan(tmp_path, SOLO), repo, Scripts(write("a.txt", "a\n"), [say(verdict())]), reviewer=True)
    assert p.run() == DONE
    assert len(seen) == 2 and all(cb == p._approve for cb in seen)


def test_a_review_cut_short_says_so_in_its_own_record(tmp_path, repo):
    s = Scripts(write("a.txt", "a\n"), [ProviderError("usage_limit", "limit reached")])
    p = project(tmp_path, plan(tmp_path, SOLO), repo, s, reviewer=True)
    assert p.run() == STOPPED
    review = state_of(p)["milestones"]["m"]["reviews"][-1]
    assert review["unusable"] == "the model's usage limit was reached"
    assert "blocking" not in review and subjects(repo) == ["start"]


def state_of(p: Project) -> dict:
    return json.loads(p.state_path.read_text())


def test_a_full_disk_stops_the_run_and_is_never_blamed_on_the_work(tmp_path, repo, monkeypatch):
    from lintel_harness import project as runner
    from lintel_harness.watch import data

    monkeypatch.setattr(runner, "LOW_SPACE", 2**62)  # whatever is free counts as nearly full

    full = "echo 'could not extend file: No space left on device' >&2; exit 1"
    body = (f'final = ["test -f b.txt && {{ ! test -f gone || {{ {full}; }}; }}"]\n'
            + TWO.replace('done = "test -f a.txt"',
                          f'done = "test -f a.txt && {{ ! test -f full || {{ {full}; }}; }}"', 1))
    s = Scripts(write("a.txt", "a\n"), write("a.txt", "a\n"), write("b.txt", "b\n"))
    (repo / ".git" / "info" / "exclude").write_text("full\ngone\n")
    (repo / "full").write_text("")  # ignored, so the tree stays clean: the disk is full
    p = project(tmp_path, plan(tmp_path, body), repo, s)
    assert p.run() == STOPPED and len(s.tasks) == 1, "the builder is not sent to fix a full disk"
    rec = state_of(p)["milestones"]["first"]
    assert rec["attempts"][-1]["verdict"] == "the disk filled up during the check"
    assert "the disk filled up during the done-check, so it judged nothing" in rec["stopped_because"]
    assert "GB is free now" in rec["stopped_because"] and rec["status"] == "stopped"
    (repo / "full").unlink()
    (repo / "gone").write_text("")  # space for the milestones, and full again in the gate
    again = project(tmp_path, plan(tmp_path, body), repo, s)
    assert again.run() == STOPPED and len(s.tasks) == 3
    final = state_of(again)["final"]
    assert final["passed"] is False and final["no_space"] is True
    assert final["checks"][-1]["verdict"] == "the disk filled up during the check"
    assert any(x.startswith("final gate stopped: the disk filled up during final check 1")
               for x in again.logs)
    assert not any("FAILED" in x for x in again.logs)
    assert "final gate stopped: the disk filled up" in summary_line(state_of(again))
    seen = data.project(tmp_path, "state")
    assert seen["status"] == "stopped" and seen["final"]["state"] == "stopped"
    assert seen["needs"][0]["text"].startswith("The disk filled up while the final gate")
    (repo / "gone").unlink()
    done = project(tmp_path, plan(tmp_path, body), repo, s)
    assert done.run() == DONE and len(s.tasks) == 3, "with space again the gate passes; no agent"


def test_a_disk_still_full_when_the_stop_is_written_still_stops(tmp_path, repo, monkeypatch, capsys):
    from lintel_harness import project as runner

    monkeypatch.setattr(runner, "LOW_SPACE", 2**62)
    full = "echo 'No space left on device' >&2; exit 1"
    body = SOLO.replace('done = "test -f a.txt"', f'done = "test -f a.txt && {{ {full}; }}"')
    p = project(tmp_path, plan(tmp_path, body), repo, Scripts(write("a.txt", "a\n")))
    keep = p._save

    def save() -> None:
        rec = p.state["milestones"].get("m") or {}
        if str(rec.get("stopped_because", "")).startswith("the disk filled up"):
            raise OSError(28, "No space left on device")
        keep()

    monkeypatch.setattr(p, "_save", save)
    assert p.run() == STOPPED
    assert "stopped: the disk filled up during the done-check" in capsys.readouterr().err


def test_a_disk_still_full_when_the_gate_stops_still_stops(tmp_path, repo, monkeypatch, capsys):
    from lintel_harness import project as runner

    monkeypatch.setattr(runner, "LOW_SPACE", 2**62)
    full = "echo 'No space left on device' >&2; exit 1"
    gate = 'final = ["test -f a.txt && { ' + full + '; }"]\n' + SOLO
    p = project(tmp_path, plan(tmp_path, gate), repo, Scripts(write("a.txt", "a\n")))
    keep = p._save

    def save_gate() -> None:
        if (p.state.get("final") or {}).get("no_space"):
            raise OSError(28, "No space left on device")
        keep()

    monkeypatch.setattr(p, "_save", save_gate)
    monkeypatch.setattr(p, "log", lambda line: (_ for _ in ()).throw(OSError(28, "full"))
                        if line.startswith("final gate stopped") else None)
    assert p.run() == STOPPED
    assert "final gate stopped: the disk filled up" in capsys.readouterr().err


def test_the_gate_stops_at_the_first_full_disk_and_judges_nothing_after(tmp_path, repo, monkeypatch,
                                                                          capsys):
    from lintel_harness import project as runner

    monkeypatch.setattr(runner, "LOW_SPACE", 2**62)
    full = "echo 'No space left on device' >&2; exit 1"
    other = "echo 'unable to open database file' >&2; exit 1"
    gate = f'final = ["{full}", "{other}"]\n' + SOLO
    p = project(tmp_path, plan(tmp_path, gate), repo, Scripts(write("a.txt", "a\n")))
    calls = {"n": 0}
    keep_back, keep_log = p._put_back, p.log

    def put_back(*a) -> None:
        calls["n"] += 1
        if calls["n"] == 2:  # after the check that filled the disk: git cannot write its index
            raise ProjectError("git read-tree failed: No space left on device")
        keep_back(*a)

    def log(line: str) -> None:
        if "FAILS (the disk filled up" in line:
            raise OSError(28, "No space left on device")
        keep_log(line)

    monkeypatch.setattr(p, "_put_back", put_back)
    monkeypatch.setattr(p, "log", log)
    assert p.run() == STOPPED
    final = state_of(p)["final"]
    assert [c["what"] for c in final["checks"]] == ["milestone m", "final check 1"], "nothing after"
    assert final["no_space"] is True
    said = capsys.readouterr().err + "\n".join(p.logs)
    assert "could not be put back as the commit left it" in said
    again = project(tmp_path, plan(tmp_path, gate), repo, Scripts())
    assert again.run() == STOPPED, "a full disk ends the gate: the next check's failure is not judged"
    assert [c["what"] for c in state_of(again)["final"]["checks"]] == ["milestone m", "final check 1"]


def test_a_check_whose_tree_cannot_be_put_back_judged_nothing(tmp_path, repo, monkeypatch):
    from lintel_harness import project as runner

    monkeypatch.setattr(runner, "LOW_SPACE", 2**62)
    says = "echo 'No space left on device' >&2; exit 0"  # a pipeline that hid its failure
    gate = f'final = ["{says}", "true"]\n' + SOLO
    p = project(tmp_path, plan(tmp_path, gate), repo, Scripts(write("a.txt", "a\n")))
    keep, calls = p._put_back, {"n": 0}

    def put_back(*a) -> None:
        calls["n"] += 1
        if calls["n"] == 2:
            raise ProjectError("git read-tree failed: No space left on device")
        keep(*a)

    monkeypatch.setattr(p, "_put_back", put_back)
    assert p.run() == STOPPED, "never a pass from a gate that could not finish"
    final = state_of(p)["final"]
    assert final["passed"] is False and final["no_space"] is True
    assert [c["what"] for c in final["checks"]] == ["milestone m", "final check 1"]
    bad = f'final = ["false", "{says}"]\n' + SOLO
    q = project(tmp_path / "q", plan(tmp_path, bad), repo, Scripts())
    calls["n"] = 0
    keep = q._put_back

    def put_back_third(*a) -> None:
        calls["n"] += 1
        if calls["n"] == 3:
            raise ProjectError("git read-tree failed: No space left on device")
        keep(*a)

    monkeypatch.setattr(q, "_put_back", put_back_third)
    assert q.run() == FAILED
    assert any("could not be put back as the commit left it" in x for x in q.logs), "said, failed or not"


def test_a_failed_gate_on_a_full_disk_still_says_so_when_its_report_cannot_be_written(
        tmp_path, repo, monkeypatch, capsys):
    from lintel_harness import project as runner

    monkeypatch.setattr(runner, "LOW_SPACE", 2**62)
    says = "echo 'No space left on device' >&2; exit 1"
    gate = f'final = ["false", "{says}"]\n' + SOLO
    p = project(tmp_path, plan(tmp_path, gate), repo, Scripts(write("a.txt", "a\n")))
    keep_put, keep_back, calls = runner._put, p._put_back, {"n": 0}

    def put(path, text) -> None:
        if path.parent.name == "final":
            raise OSError(28, "No space left on device")
        keep_put(path, text)

    def put_back(*a) -> None:
        calls["n"] += 1
        if calls["n"] == 3:
            raise ProjectError("git read-tree failed: No space left on device")
        keep_back(*a)

    monkeypatch.setattr(runner, "_put", put)
    monkeypatch.setattr(p, "_put_back", put_back)
    monkeypatch.setattr(p, "log", lambda line: (_ for _ in ()).throw(OSError(28, "full"))
                        if line.startswith("final gate FAILED") else None)
    assert p.run() == FAILED
    assert "could not be put back as the commit left it" in capsys.readouterr().err


def test_a_failure_that_only_mentions_a_full_disk_goes_back_to_the_builder(tmp_path, repo,
                                                                         monkeypatch):
    from lintel_harness import project as runner

    said = "echo AssertionError: assert EACCES == ENOSPC >&2; exit 1"
    body = SOLO.replace('done = "test -f a.txt"', f'done = "test -f b.txt || {{ {said}; }}"')
    body = body.replace("retries = 0", "retries = 1")
    monkeypatch.setattr(runner, "LOW_SPACE", 2**62)
    s = Scripts(write("a.txt", "a\n"), write("b.txt", "b\n"))
    p = project(tmp_path, plan(tmp_path, body), repo, s)
    assert p.run() == DONE and len(s.tasks) == 2, "an assertion about ENOSPC is a test failing"
    monkeypatch.setattr(runner, "LOW_SPACE", 0)  # the disk never ran low while it ran
    said = "echo 'OSError: [Errno 28] No space left on device' >&2; exit 1"
    body = SOLO.replace('id = "m"', 'id = "n"').replace(
        'done = "test -f a.txt"', f'done = "test -f c.txt || {{ {said}; }}"')
    s = Scripts(write("x.txt", "x\n"), write("c.txt", "c\n"))
    p = project(tmp_path, plan(tmp_path, body.replace("retries = 0", "retries = 1")), repo, s)
    assert p.run() == DONE and len(s.tasks) == 2, "the words alone, with room to spare, are a failure"


def test_the_finished_work_is_checked_again_as_a_whole(tmp_path, repo):
    breaks = [say("", call("bash", command="rm a.txt && echo b > b.txt")), say("Done.")]
    s = Scripts(write("a.txt", "a\n"), breaks)
    p = project(tmp_path, plan(tmp_path, TWO), repo, s)
    assert p.run() == FAILED, "each milestone passed alone, and the second removed the first's work"
    final = state_of(p)["final"]
    assert final["passed"] is False and final["commit"] == git(repo, "rev-parse", "HEAD").strip()
    assert [(c["what"], c["passed"]) for c in final["checks"]] == [
        ("milestone first", False), ("milestone second", True)]
    assert "$ test -f a.txt\nmilestone first: exit 1" in (p.out / "final" / "check.txt").read_text()
    assert any("final gate FAILED: milestone first" in x for x in p.logs)
    assert "final gate FAILED" in summary_line(state_of(p))
    assert all(r["status"] == "passed" for r in state_of(p)["milestones"].values())
    again = project(tmp_path, plan(tmp_path, TWO), repo, s)
    assert again.run() == FAILED and len(s.tasks) == 2, "no agent runs; the gate is not forgotten"
    (repo / "a.txt").write_text("a\n")
    git(repo, "add", "a.txt")
    git(repo, "commit", "-qm", "put it back")
    fixed = project(tmp_path, plan(tmp_path, TWO), repo, s)
    assert fixed.run() == DONE and any("final gate passed" in x for x in fixed.logs)
    assert "final gate passed" in summary_line(state_of(fixed)) and len(s.tasks) == 2
    once = project(tmp_path, plan(tmp_path, TWO), repo, s)
    assert once.run() == DONE and any("passed on this commit" in x for x in once.logs)
    assert not any("check(s) on the finished work" in x for x in once.logs)
    git(repo, "rm", "-q", "a.txt")
    git(repo, "commit", "-qm", "broke it by hand")
    after = project(tmp_path, plan(tmp_path, TWO), repo, s)
    assert after.run() == FAILED, "a pass on an older commit says nothing of this one"


def test_the_plans_own_final_checks_run_unseen_and_leave_nothing(tmp_path, repo):
    top = 'final = ["test -f a.txt && test -f b.txt && touch left.tmp", "grep -q b b.txt"]\n'
    s = Scripts(write("a.txt", "a\n"), write("b.txt", "b\n"))
    p = project(tmp_path, plan(tmp_path, top + TWO), repo, s)
    assert p.run() == DONE
    assert [c["what"] for c in state_of(p)["final"]["checks"]] == [
        "milestone first", "milestone second", "final check 1", "final check 2"]
    assert not (repo / "left.tmp").exists() and git(repo, "status", "--porcelain") == ""
    assert all("every milestone's done-check runs again and checks you cannot see are run" in t
               and "left.tmp" not in t for t in s.tasks), "told there is a gate, never what is in it"
    more = plan(tmp_path, top.replace('"grep -q b b.txt"', '"grep -q b b.txt", "false"') + TWO)
    assert project(tmp_path, more, repo, s).run() == FAILED, \
        "a check added to the plan is run, though this commit passed the gate before"
    alone = plan(tmp_path, 'recheck = false\nfinal = "test -f b.txt"\n' + TWO)
    assert load_plan(alone).final == ["test -f b.txt"]
    (tmp_path / "q").mkdir()
    git(repo, "checkout", "-q", "-b", "other", "HEAD~2")
    s2 = Scripts(write("a.txt", "a\n"), write("b.txt", "b\n"))
    q = project(tmp_path / "q", alone, repo, s2)
    assert q.run() == DONE and [c["what"] for c in state_of(q)["final"]["checks"]] == [
        "final check 1"]
    assert "checks you cannot see are run" in s2.tasks[0] and "runs again" not in s2.tasks[0]
    none = plan(tmp_path, "recheck = false\n" + TWO)
    (tmp_path / "r").mkdir()
    git(repo, "checkout", "-q", "-b", "third", "HEAD~2")
    s3 = Scripts(write("a.txt", "a\n"), write("b.txt", "b\n"))
    r = project(tmp_path / "r", none, repo, s3)
    assert r.run() == DONE and "final" not in state_of(r) and "finished work" not in s3.tasks[0]
    assert "final gate" not in summary_line(state_of(r))


def test_a_final_check_that_fails_or_never_ends_fails_the_project(tmp_path, repo):
    top = 'final_timeout = 1\nfinal = ["sleep 20", "test -f nowhere"]\n'
    s = Scripts(write("a.txt", "a\n"), write("b.txt", "b\n"))
    p = project(tmp_path, plan(tmp_path, top + TWO), repo, s)
    assert p.run() == FAILED
    got = {c["what"]: c["verdict"] for c in state_of(p)["final"]["checks"] if not c["passed"]}
    assert got == {"final check 1": "timed out after 1s", "final check 2": "exit 1"}


def test_a_gate_that_never_finished_runs_again_and_a_redo_forgets_it(tmp_path, repo):
    s = Scripts(write("a.txt", "a\n"), write("b.txt", "b\n"))
    p = project(tmp_path, plan(tmp_path, TWO), repo, s)
    assert p.run() == DONE and state_of(p)["final"]["passed"] is True
    state = state_of(p)
    state["final"].update(passed=None, checks=[])  # as a run killed in the middle leaves it
    p.state_path.write_text(json.dumps(state))
    q = project(tmp_path, plan(tmp_path, TWO), repo, s)
    assert q.run() == DONE and any("2 check(s) on the finished work" in x for x in q.logs)
    assert state_of(q)["final"]["passed"] is True
    q.redo("second")
    assert "final" not in state_of(q), "what the whole was found to be says nothing of the redo"


def test_the_gate_runs_before_anyone_is_asked_to_approve_the_last_milestone(tmp_path, repo):
    body = TWO.replace('done = "test -f b.txt"', 'done = "test -f b.txt"\ncheckpoint = true')
    breaks = [say("", call("bash", command="rm a.txt && echo b > b.txt")), say("Done.")]
    asked: list[str] = []
    p = project(tmp_path, plan(tmp_path, body), repo, Scripts(write("a.txt", "a\n"), breaks),
                review=lambda text: asked.append(text))
    assert p.run() == FAILED and not asked
    (repo / "a.txt").write_text("a\n")
    git(repo, "add", "a.txt")
    git(repo, "commit", "-qm", "put it back")
    q = project(tmp_path, plan(tmp_path, body), repo, Scripts(), review=lambda text: asked.append(text))
    assert q.run() == AWAITING_REVIEW and len(asked) == 1
    assert state_of(q)["final"]["passed"] is True
    done = project(tmp_path, plan(tmp_path, body), repo, Scripts(), yes=True)
    assert done.run() == DONE and any("passed on this commit" in x for x in done.logs)


def test_prove_red_and_the_dry_run_cover_the_final_checks(tmp_path, repo):
    s = Scripts()
    p = project(tmp_path, plan(tmp_path, 'final = ["true", "test -f b.txt"]\n' + TWO), repo, s)
    assert p.prove_red() == FAILED and not s.tasks
    assert any("final 1" in x and "ALREADY PASSES" in x for x in p.logs)
    assert any("final 2" in x and "fails now" in x for x in p.logs)
    assert p.dry_run() == DONE
    assert any("final gate on the finished work: every done-check again (2); final: true; "
               "final: test -f b.txt" in x for x in p.logs)
    q = project(tmp_path / "q", plan(tmp_path, "recheck = false\n" + TWO), repo, Scripts())
    (tmp_path / "q").mkdir(exist_ok=True)
    assert q.dry_run() == DONE and any("final gate on the finished work: none" in x for x in q.logs)


CRITERIA = TWO.replace('done = "test -f a.txt"', 'done = "test -f a.txt"\n'
                       'criteria = ["a.txt ends with a newline", "nothing else is created"]')


def test_acceptance_criteria_reach_the_builder_and_the_reviewer(tmp_path, repo):
    import hashlib

    from lintel_harness.project import compose_review_prompt

    loaded = load_plan(plan(tmp_path, CRITERIA))
    first, second = loaded.milestones
    assert first.criteria == ["a.txt ends with a newline", "nothing else is created"]
    assert second.criteria == [] and second.digest() == hashlib.sha256(json.dumps(
        ["Create b.txt.", "test -f b.txt"]).encode()).hexdigest()[:12], \
        "a milestone with no criteria keeps the digest older state files recorded"
    assert first.digest() != hashlib.sha256(json.dumps(
        ["Create a.txt.", "test -f a.txt"]).encode()).hexdigest()[:12]
    s = Scripts(write("a.txt", "a\n"), write("b.txt", "b\n"))
    assert project(tmp_path, plan(tmp_path, CRITERIA), repo, s).run() == DONE
    numbered = "1. a.txt ends with a newline\n2. nothing else is created"
    assert "Acceptance criteria." in s.tasks[0] and numbered in s.tasks[0]
    assert "name that test" in s.tasks[0] and "Acceptance criteria" not in s.tasks[1]
    review = compose_review_prompt(loaded, first, 0, "a" * 40, "")
    assert numbered in review and "that no test would catch" in review
    assert "blocking finding" in review
    assert "Acceptance criteria" not in compose_review_prompt(loaded, second, 1, "a" * 40, "")


@pytest.mark.parametrize("top, body, says", [
    ("final = [1]\n", TWO, "final must be a list"),
    ('final = [""]\n', TWO, "final must be a list"),
    ("final = 3\n", TWO, "final must be a list"),
    ("final_timeout = 0\n", TWO, "final_timeout"),
    ("final_timeout = true\n", TWO, "final_timeout"),
    ('final_timeout = "9"\n', TWO, "final_timeout"),
    ('recheck = "yes"\n', TWO, "recheck must be true or false"),
    ("", TWO.replace('done = "test -f a.txt"', 'done = "test -f a.txt"\ncriteria = "one"'),
     "criteria must be a list"),
    ("", TWO.replace('done = "test -f a.txt"', 'done = "test -f a.txt"\ncriteria = [" "]'),
     "criteria must be a list"),
])
def test_a_plan_with_a_gate_or_criteria_that_make_no_sense_is_refused(tmp_path, top, body, says):
    with pytest.raises(ProjectError, match=says):
        load_plan(plan(tmp_path, top + body))


# ---------------------------------------------------------------- what a third review found

GATE_BREAKS = [say("", call("bash", command="rm a.txt && echo b > b.txt")), say("Done.")]


def test_the_gate_judges_a_commit_never_a_fix_that_was_not_committed(tmp_path, repo):
    s = Scripts(write("a.txt", "a\n"), GATE_BREAKS)
    assert project(tmp_path, plan(tmp_path, TWO), repo, s).run() == FAILED
    (repo / "a.txt").write_text("a\n")  # the fix, by hand, and not committed
    dirty = project(tmp_path, plan(tmp_path, TWO), repo, s)
    with pytest.raises(ProjectError, match="final gate judges a commit: commit or discard"):
        dirty.run()
    assert state_of(dirty)["final"]["passed"] is False, "nothing was judged, so nothing changed"
    assert not any("check(s) on the finished work" in x for x in dirty.logs)
    (repo / "a.txt").unlink()  # the fix is thrown away
    again = project(tmp_path, plan(tmp_path, TWO), repo, s)
    assert again.run() == FAILED and any("check(s) on the finished work" in x for x in again.logs)


def test_a_pass_is_not_remembered_for_a_tree_that_is_no_longer_the_commit(tmp_path, repo):
    body = TWO.replace('done = "test -f b.txt"', 'done = "test -f b.txt"\ncheckpoint = true')
    s = Scripts(write("a.txt", "a\n"), write("b.txt", "b\n"))
    assert project(tmp_path, plan(tmp_path, body), repo, s).run() == AWAITING_REVIEW
    assert project(tmp_path, plan(tmp_path, body), repo, s, yes=True).run() == DONE
    (repo / "a.txt").unlink()  # edited after the gate passed and the checkpoint was approved
    again = project(tmp_path, plan(tmp_path, body), repo, s)
    with pytest.raises(ProjectError, match="final gate judges a commit"):
        again.run()
    assert not any("passed on this commit" in x for x in again.logs)
    git(repo, "checkout", "-q", "--", "a.txt")
    once = project(tmp_path, plan(tmp_path, body), repo, s)
    assert once.run() == DONE and any("passed on this commit" in x for x in once.logs)


def interrupted_once(monkeypatch, sign: Path) -> None:
    """As Ctrl-C while a command sleeps: the wait on it is broken once it has written `sign`."""
    import lintel_harness.proc as proc

    real = proc.subprocess.Popen.wait

    def wait(self, timeout=None):
        while "sleep 30" in str(self.args) and not getattr(self, "hit", False):
            try:
                return real(self, 0.05)  # one that ends by itself is not interrupted
            except subprocess.TimeoutExpired:
                if sign.exists() and sign.read_text().strip():
                    self.hit = True
                    raise KeyboardInterrupt from None
        return real(self, timeout)

    monkeypatch.setattr(proc.subprocess.Popen, "wait", wait)


def group_is_gone(sign: Path) -> bool:
    """Whether nothing is left of the command that wrote its process id to `sign`."""
    import os
    import signal

    try:
        os.killpg(int(sign.read_text()), 0)
    except (ProcessLookupError, PermissionError):  # none, or only the dead not yet reaped
        return True
    os.killpg(int(sign.read_text()), signal.SIGKILL)  # not left behind by a failing test
    return False


def test_an_interrupt_in_the_gate_kills_its_command_before_the_tree_is_put_back(
        tmp_path, repo, monkeypatch):
    sign = tmp_path / "pid"
    top = f'final = ["echo $$ > {sign}; echo dirt > left.tmp; sleep 30; echo changed > a.txt"]\n'
    s = Scripts(write("a.txt", "a\n"), write("b.txt", "b\n"))
    p = project(tmp_path, plan(tmp_path, "recheck = false\n" + top + TWO), repo, s)
    interrupted_once(monkeypatch, sign)
    assert p.run() == STOPPED, "a stop, with no traceback"
    assert group_is_gone(sign), "the command would have gone on writing after the tree was put back"
    assert state_of(p)["final"]["passed"] is None and any("interrupted" in x for x in p.logs)
    assert (repo / "a.txt").read_text() == "a\n" and git(repo, "status", "--porcelain") == ""


@pytest.mark.parametrize("when", ["before any work", "after the agent"])
def test_an_interrupt_in_a_done_check_stops_the_run_and_kills_the_check(
        tmp_path, repo, monkeypatch, when):
    sign = tmp_path / "pid"
    need = "" if when == "before any work" else "test -f a.txt && "
    body = f'''
[[milestone]]
id = "m"
task = "Create a.txt."
done = "{need}{{ echo $$ > {sign}; sleep 30; }}"
'''
    s = Scripts(write("a.txt", "a\n"))
    p = project(tmp_path, plan(tmp_path, body), repo, s)
    interrupted_once(monkeypatch, sign)
    assert p.run() == STOPPED and group_is_gone(sign)
    rec = state_of(p)["milestones"]["m"]
    assert rec["status"] == "stopped" and "interrupted" in rec["stopped_because"]
    assert "running" not in rec and len(s.tasks) == (0 if when == "before any work" else 1)
    assert (repo / "a.txt").exists() == (when == "after the agent"), "the work so far is kept"


@pytest.mark.parametrize("command, says, branch, commits", [
    ("git checkout -q -b unexpected", "switched away from branch work", "unexpected", 3),
    ("git commit -q --allow-empty -m sneaky", "made commits of its own (taken back)", "work", 3),
    ("git config user.name Somebody", "changed git config", "work", 3),
    ("git reset -q --hard HEAD~1", "Destructive command blocked", "work", 3),
])
def test_a_final_check_that_moves_the_repository_fails_the_gate(tmp_path, repo, command, says,
                                                                branch, commits):
    top = f'recheck = false\nfinal = ["{command}", "touch second.ran"]\n'
    s = Scripts(write("a.txt", "a\n"), write("b.txt", "b\n"))
    p = project(tmp_path, plan(tmp_path, top + TWO), repo, s)
    assert p.run() == FAILED
    final = state_of(p)["final"]
    assert final["passed"] is False and says in final["checks"][0]["verdict"]
    assert git(repo, "branch", "--show-current").strip() == branch
    assert len(subjects(repo)) == commits, "a commit of its own is taken back, as a milestone's is"
    if "taken back" in says or "blocked" in says:
        assert [c["passed"] for c in final["checks"]] == [False, True]
        assert git(repo, "status", "--porcelain") == ""
    else:  # nothing more is run, nor put back, on a repository that is not where it was
        assert len(final["checks"]) == 1


def test_a_gate_the_plan_switched_off_is_forgotten(tmp_path, repo):
    s = Scripts(write("a.txt", "a\n"), GATE_BREAKS)
    p = project(tmp_path, plan(tmp_path, TWO), repo, s)
    assert p.run() == FAILED and "final gate FAILED" in summary_line(state_of(p))
    off = project(tmp_path, plan(tmp_path, "recheck = false\n" + TWO), repo, s)
    assert off.run() == DONE and "final" not in state_of(off)
    assert "final gate" not in summary_line(state_of(off))


def test_prove_red_refuses_a_check_that_moves_the_repository(tmp_path, repo):
    body = TWO.replace('done = "test -f a.txt"', 'done = "git checkout -q -b elsewhere; false"')
    p = project(tmp_path, plan(tmp_path, body), repo, Scripts())
    with pytest.raises(ProjectError, match="the check of first switched away from branch work"):
        p.prove_red()


# ---------------------------------------------------------------- what a fourth review found

def interrupted_in_the_drain(monkeypatch) -> None:
    """As Ctrl-C once a command has ended and something it left still holds its output open."""
    import lintel_harness.proc as proc

    real = proc.Capture.text

    def text(self, grace):
        self.thread.join(0.3)
        if self.thread.is_alive():
            raise KeyboardInterrupt
        return real(self, grace)

    monkeypatch.setattr(proc.Capture, "text", text)


def gone_soon(sign: Path) -> bool:
    """Whether the command that wrote its process id to `sign` leaves nothing, given a moment."""
    import os
    import time

    for _ in range(60):
        try:
            os.killpg(int(sign.read_text()), 0)
        except (ProcessLookupError, PermissionError):  # none, or only the dead not yet reaped
            return True
        time.sleep(0.05)
    return group_is_gone(sign)


def test_an_interrupt_while_output_is_drained_kills_what_the_command_left(tmp_path, monkeypatch):
    from lintel_harness.proc import run_bounded

    sign = tmp_path / "pid"
    interrupted_in_the_drain(monkeypatch)
    with pytest.raises(KeyboardInterrupt):
        run_bounded(["/bin/sh", "-c", f"echo $$ > {sign}; sleep 30 &"], timeout=20)
    assert gone_soon(sign), "the command had ended, and what it started went on running"
    quiet = run_bounded(["/bin/sh", "-c", "echo said"], timeout=20)
    assert quiet.stdout == "said\n", "a command that leaves nothing is not interrupted"
    monkeypatch.undo()
    monkeypatch.setattr("lintel_harness.proc.UNCAPPED_GRACE", 0.3)
    with pytest.raises(OSError, match="still streaming"):
        run_bounded(["/bin/sh", "-c", f"echo $$ > {sign}; sleep 30 &"], timeout=20, head=None)
    assert not group_is_gone(sign), "what a command leaves is killed by an interrupt, not by this"


def test_an_interrupt_after_a_gate_command_ended_kills_what_it_left_behind(
        tmp_path, repo, monkeypatch):
    sign = tmp_path / "pid"
    top = f'final = ["echo $$ > {sign}; (sleep 30; echo changed > a.txt) &"]\n'
    s = Scripts(write("a.txt", "a\n"), write("b.txt", "b\n"))
    p = project(tmp_path, plan(tmp_path, "recheck = false\n" + top + TWO), repo, s)
    interrupted_in_the_drain(monkeypatch)
    assert p.run() == STOPPED
    assert gone_soon(sign), "it would have written to the tree after the tree was put back"
    assert state_of(p)["final"]["passed"] is None
    assert (repo / "a.txt").read_text() == "a\n" and git(repo, "status", "--porcelain") == ""


@pytest.mark.parametrize("command, says, branch, commits", [
    ("git checkout -q -b unexpected", "switched away from branch work", "unexpected", 3),
    ("git commit -q --allow-empty -m sneaky", "made commits of its own (taken back)", "work", 3),
])
def test_an_interrupted_final_check_that_moved_the_repository_still_fails_the_gate(
        tmp_path, repo, monkeypatch, command, says, branch, commits):
    sign = tmp_path / "pid"
    top = (f'recheck = false\nfinal = ["{command}; echo $$ > {sign}; sleep 30", '
           '"touch second.ran"]\n')
    s = Scripts(write("a.txt", "a\n"), write("b.txt", "b\n"))
    p = project(tmp_path, plan(tmp_path, top + TWO), repo, s)
    interrupted_once(monkeypatch, sign)
    assert p.run() == FAILED and group_is_gone(sign)
    final = state_of(p)["final"]
    assert final["passed"] is False and len(final["checks"]) == 1, "nothing more is run"
    assert says in final["checks"][0]["verdict"] and "interrupted" in final["checks"][0]["verdict"]
    assert any("final gate FAILED" in x for x in p.logs)
    assert git(repo, "branch", "--show-current").strip() == branch
    assert len(subjects(repo)) == commits and not (repo / "second.ran").exists()


def test_prove_red_interrupted_says_the_tree_is_as_it_was_only_when_it_is(
        tmp_path, repo, monkeypatch):
    sign = tmp_path / "pid"
    moves = TWO.replace('done = "test -f a.txt"',
                        f'done = "git checkout -q -b elsewhere; echo $$ > {sign}; sleep 30"')
    p = project(tmp_path, plan(tmp_path, moves), repo, Scripts())
    interrupted_once(monkeypatch, sign)
    with pytest.raises(ProjectError, match="interrupted, and the check of first switched away"):
        p.prove_red()
    assert group_is_gone(sign) and not any("as it was" in x for x in p.logs)
    git(repo, "checkout", "-q", "work")
    sign.unlink()
    stays = TWO.replace('done = "test -f a.txt"',
                        f'done = "echo left > left.tmp; echo $$ > {sign}; sleep 30"')
    q = project(tmp_path, plan(tmp_path, stays), repo, Scripts())
    assert q.prove_red() == STOPPED and group_is_gone(sign)
    assert any("the tree is as it was" in x for x in q.logs)
    assert git(repo, "status", "--porcelain") == "", "and it is"


def test_a_file_of_our_own_is_written_whole_or_not_at_all(tmp_path, monkeypatch):
    import os

    from lintel_harness import project as mod

    real = os.write
    monkeypatch.setattr(mod.os, "write", lambda fd, data: real(fd, bytes(data[:1])))
    mod._write_new(tmp_path / "beat", b'{"pid": 1, "t": 2.5}')
    assert (tmp_path / "beat").read_bytes() == b'{"pid": 1, "t": 2.5}', "one byte at a time"
    monkeypatch.setattr(mod.os, "write", lambda fd, data: 0)
    with pytest.raises(OSError, match="could not write all of half"):
        mod._write_new(tmp_path / "half", b"{}")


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


def test_last_review_can_block_commit_until_more_rounds_allowed(tmp_path, repo):
    f = plan(tmp_path, SOLO)
    s = Scripts(write("a.txt", "\n"), [say(verdict([BUG]))], fix("hello\n"))
    p = project(tmp_path, f, repo, s, reviewer=True, require_clean_review=True)
    assert p.run() == STOPPED and subjects(repo) == ["start"]
    assert p.state["milestones"]["m"]["review_findings"]
    assert "sent back and fixed" not in review_notes(p.state)
    assert p.run() == STOPPED and len(s.tasks) == 3
    again = Scripts([say(verdict())])
    assert project(tmp_path, f, repo, again, reviewer=True, review_rounds=2,
                   require_clean_review=True).run() == DONE
    assert "You are reviewing work" in again.tasks[0] and subjects(repo)[0] == "m: m"


@pytest.mark.parametrize("check", ["pip install --help", "sudo echo sample"])
def test_refused_precheck_stops_without_model_or_unknown_cost(tmp_path, repo, check):
    path = plan(tmp_path, SOLO.replace("test -f a.txt", check))
    scripts = Scripts()
    for _ in range(2):
        build = project(tmp_path, path, repo, scripts)
        build.cfg = HarnessConfig(approval="deny")
        assert build.run() == STOPPED
        assert not scripts.tasks and not build.state["cost_unknown"]
        assert not build.state["milestones"]["m"].get("running")


def test_feedback_survives_dirty_preflight_and_rejects_unchanged_tree(tmp_path, repo):
    path = plan(tmp_path, SOLO)
    assert project(tmp_path, path, repo, Scripts(write("a.txt", "a"))).run() == DONE
    scratch = repo / "scratch"
    scratch.write_text("user work")
    with pytest.raises(ProjectError, match="uncommitted"):
        project(tmp_path, path, repo, Scripts(), request_id="c"*32, feedback="Add b.txt").run()
    assert scratch.read_text() == "user work"
    scratch.unlink()
    idle = project(tmp_path, path, repo, Scripts([say("Already done.")]))
    assert idle.run() == STOPPED
    assert idle.state["feedback"] == ["Add b.txt"]
    fixed = project(tmp_path, path, repo, Scripts(write("b.txt", "b")))
    assert fixed.run() == DONE
    assert fixed.state["feedback"] == ["Add b.txt"] and (repo / "b.txt").is_file()


def test_declined_final_download_pauses_after_completed_checks(tmp_path, repo):
    path = plan(tmp_path, 'final = ["pip install --help", "false"]\n' + SOLO)
    build = project(tmp_path, path, repo, Scripts(write("a.txt", "ok")))
    build.cfg = HarnessConfig(approval="interactive")
    build._approve = lambda kind, detail: "pip install" not in detail
    assert build.run() == STOPPED, build.logs
    gate = state_of(build)["final"]
    assert gate["passed"] is None and "declined" in gate["stopped_because"]
    assert [check["passed"] for check in gate["checks"]] == [True]
    assert "declined" in summary_line(state_of(build))


def test_final_gate_reruns_after_runtime_change(tmp_path, repo):
    from lintel_harness.environments import LocalEnvironment

    path = plan(tmp_path, 'final = ["test -f a.txt"]\n' + SOLO)
    assert project(tmp_path, path, repo, Scripts(write("a.txt", "a"))).run() == DONE
    opened = []

    def start(folder):
        opened.append(folder)
        return LocalEnvironment(str(folder))

    for target in ("docker", "local"):
        rerun = project(tmp_path, path, repo, Scripts(), execution=target, env_factory=start)
        assert rerun.run() == DONE
        assert opened.pop() == repo


def test_docker_review_start_failure_resumes_review_only(tmp_path, repo):
    from lintel_harness.environments import LocalEnvironment
    from lintel_harness.environments.docker import DockerError

    opened = []

    def start(folder):
        opened.append(folder)
        if len(opened) == 2:
            raise DockerError("Docker unavailable")
        return LocalEnvironment(str(folder))

    path = plan(tmp_path, SOLO)
    options = dict(env_factory=start, reviewer=True, require_clean_review=True)
    first = project(tmp_path, path, repo, Scripts(write("a.txt", "ok")), **options)
    assert first.run() == STOPPED
    assert first.state["pending_patch"]
    review = Scripts([say(verdict())])
    again = project(tmp_path, path, repo, review, **options)
    assert again.run() == DONE
    assert len(review.tasks) == 1 and len(again.state["milestones"]["m"]["attempts"]) == 1


def test_docker_checkpoint_checks_once_per_run_and_again_on_resume(tmp_path, repo):
    from lintel_harness.environments import LocalEnvironment

    marker = tmp_path / "count"
    path = plan(tmp_path, f'final = ["echo ok >> {marker}"]\n' + SOLO + "checkpoint = true\n")
    run = project(tmp_path, path, repo, Scripts(write("a.txt", "ok")), yes=True,
                  execution="docker", env_factory=lambda ws: LocalEnvironment(str(ws)))
    assert run.run() == DONE and marker.read_text() == "ok\n"
    assert run.run() == DONE and marker.read_text() == "ok\nok\n"


def test_checkpoint_does_not_reuse_gate_after_commit_changed(tmp_path, repo):
    from lintel_harness.environments import LocalEnvironment

    def approve(_):
        (repo / "a.txt").write_text("changed")
        git(repo, "commit", "-qm", "edit after check", "--", "a.txt")
        return True

    path = plan(tmp_path, 'final = ["grep ok a.txt"]\n' + SOLO + "checkpoint = true\n")
    run = project(tmp_path, path, repo, Scripts(write("a.txt", "ok")), review=approve,
                  execution="docker", env_factory=lambda ws: LocalEnvironment(str(ws)))
    assert run.run() == FAILED and state_of(run)["final"]["passed"] is False


def test_docker_offline_at_final_pauses_and_retries_only_checks(tmp_path, repo):
    from lintel_harness.environments import LocalEnvironment
    from lintel_harness.environments.docker import DockerError

    starts = []

    def start(ws):
        starts.append(ws)
        if len(starts) == 2:
            raise DockerError("Docker offline")
        return LocalEnvironment(str(ws))

    scripts = Scripts(write("a.txt", "ok"))
    run = project(tmp_path, plan(tmp_path, SOLO), repo, scripts, execution="docker",
                  env_factory=start)
    assert run.run() == STOPPED
    gate = state_of(run)["final"]
    assert gate["retry_docker"] and gate["stopped_because"] == "Docker offline"
    assert run.run() == DONE and len(scripts.tasks) == 1
    assert "retry_docker" not in state_of(run)["final"]


def test_empty_feedback_never_spends_a_reviewer_call(tmp_path, repo):
    path = plan(tmp_path, SOLO)
    assert project(tmp_path, path, repo, Scripts(write("a.txt", "old"))).run() == DONE
    scripts = Scripts([say("Done")])
    run = project(tmp_path, path, repo, scripts, reviewer=True, feedback="Change title")
    assert run.run() == STOPPED
    assert len(scripts.tasks) == 1
    assert "Review skipped" in state_of(run)["milestones"]["feedback-1"]["stopped_because"]


def test_retry_final_requires_original_run_and_same_commit(tmp_path, repo):
    from lintel_harness.environments import LocalEnvironment
    from lintel_harness.environments.docker import DockerError

    def start(ws):
        if (repo / "a.txt").exists():
            raise DockerError("Docker unavailable")
        return LocalEnvironment(str(ws))

    path = plan(tmp_path, SOLO)
    original = "c" * 32
    first = project(tmp_path, path, repo, Scripts(write("a.txt", "ok")), request_id=original,
                    execution="docker", env_factory=start)
    assert first.run() == STOPPED
    second = project(tmp_path, path, repo, Scripts(), request_id="d" * 32,
                     execution="docker", env_factory=lambda ws: LocalEnvironment(str(ws)))
    with pytest.raises(ProjectError, match="Checks changed"):
        second.run(retry_final="b" * 32)
    assert state_of(second)["workspace_run"]["id"] == original
    second.plan.final.append("false")
    with pytest.raises(ProjectError, match="Checks changed"):
        second.run(retry_final=original)
    second.plan.final.pop()
    assert second.run(retry_final=original) == DONE
    assert state_of(second)["workspace_run"]["id"] == "d" * 32
    with pytest.raises(ProjectError, match="Checks changed"):
        second.run(retry_final=original)


def test_docker_loss_mid_gate_preserves_checks_and_approval(tmp_path, repo):
    from lintel_harness.environments import LocalEnvironment
    from lintel_harness.environments.docker import DockerError

    class Interrupted(LocalEnvironment):
        def exec_agent(self, command, **kwargs):
            if command == "echo last":
                raise DockerError("Docker stopped")
            return super().exec_agent(command, **kwargs)

    path = plan(tmp_path, 'final = ["echo last"]\n' + SOLO + "checkpoint = true\n")
    original = "a" * 32
    first = project(tmp_path, path, repo, Scripts(write("a.txt", "ok")), request_id=original,
                    execution="docker", env_factory=lambda ws: Interrupted(str(ws)))
    assert first.run() == STOPPED
    gate = state_of(first)["final"]
    assert gate["retry_docker"] and [c["passed"] for c in gate["checks"]] == [True]
    second = project(tmp_path, path, repo, Scripts(), request_id="b" * 32, execution="docker",
                     env_factory=lambda ws: LocalEnvironment(str(ws)))
    assert second.run(retry_final=original) == AWAITING_REVIEW
    assert state_of(second)["final"]["passed"]
    assert not state_of(second)["milestones"]["m"].get("reviewed")
