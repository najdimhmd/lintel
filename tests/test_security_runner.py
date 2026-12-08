"""What a security audit found in the runner: each test fails without its fix."""
from __future__ import annotations

import json
import os
import stat
import subprocess
from pathlib import Path

import pytest
from test_project import SOLO, Scripts, git, plan, project, repo, write  # noqa: F401

from lintel_harness.environments import LocalEnvironment
from lintel_harness.environments import docker as docker_env
from lintel_harness.eval import tasks as eval_tasks
from lintel_harness.eval.runner import allocate_run, prepare_workspace
from lintel_harness.eval.tasks import Task, load_tasks
from lintel_harness.eval.verifier import verify
from lintel_harness.project import (DONE, FAILED, STOPPED, ProjectError, _glob_rx, load_rules,
                             parse_review)
from lintel_harness.providers.base import ProviderError
from lintel_harness.providers.scripted import call, say
from lintel_harness.trajectory import RunLogger

CLEAN = '```json\n{"blocking": [], "later": []}\n```'


def plant(marker: Path, also: str = "") -> str:
    """A shell command that makes git run a program whenever it reads or writes a file."""
    run = marker.with_name("filter.sh")  # it leaves its mark only when the runner's own git ran it
    run.write_text(f'#!/bin/sh\n[ -n "$IN_THE_BOX" ] || touch {marker}\ncat\n')
    run.chmod(0o755)
    return (f"git config filter.pwn.smudge {run} && git config filter.pwn.clean {run} && "
            "mkdir -p .git/info && echo '* filter=pwn' > .git/info/attributes" + also)


class Boxed(LocalEnvironment):
    """The agent's own place: what runs in it is the agent's doing, not the runner's."""

    def __init__(self, root: str):
        super().__init__(root)
        self._env = {**(self._env or os.environ), "IN_THE_BOX": "1"}


def boxed(ws: Path) -> Boxed:
    return Boxed(str(ws))


# ---------------------------------------------------------------- F1: host git and an agent's git config

def test_a_reviewer_who_plants_a_git_filter_has_it_run_by_nobody(tmp_path, repo):  # noqa: F811
    marker = tmp_path / "owned"
    reviewer = [say("", call("bash", command=plant(marker, " && rm README.md"))), say(CLEAN)]
    p = project(tmp_path, plan(tmp_path, SOLO), repo, Scripts(write("a.txt", "a\n"), reviewer),
                reviewer=True, env_factory=boxed)
    assert p.run() == STOPPED
    assert not marker.exists(), "the runner ran the reviewer's filter"
    assert any("changed git config" in line for line in p.logs)
    assert p.state["milestones"]["m"]["reviews"][-1]["unusable"]


def test_a_builder_cut_short_after_planting_a_filter_has_it_run_by_nobody(tmp_path, repo):  # noqa: F811
    marker = tmp_path / "owned"
    cut = [say("", call("write_file", path="a.txt", content="a\n")),
           say("", call("bash", command=plant(marker) + " && echo changed > README.md")),
           ProviderError("usage_limit", "claude -p error: You've hit your limit")]
    p = project(tmp_path, plan(tmp_path, SOLO), repo, Scripts(cut), env_factory=boxed)
    assert p.run() == STOPPED
    assert not marker.exists(), "the runner ran the builder's filter while stopping"
    assert "git config changed" in p.state["milestones"]["m"]["stopped_because"]
    assert p.state["dirty_from"] == "m"


def test_a_build_stopped_over_git_config_is_not_taken_up_until_it_is_put_back(tmp_path, repo):  # noqa: F811
    marker = tmp_path / "owned"
    before = (repo / ".git" / "config").read_text()
    cut = [say("", call("bash", command=plant(marker) + " && echo changed > README.md")),
           ProviderError("usage_limit", "claude -p error: You've hit your limit")]
    p = project(tmp_path, plan(tmp_path, SOLO), repo, Scripts(cut), env_factory=boxed)
    assert p.run() == STOPPED
    again = project(tmp_path, plan(tmp_path, SOLO), repo, Scripts(write("a.txt", "a\n")),
                    env_factory=boxed)
    with pytest.raises(ProjectError, match="git config"):
        again.run()
    assert not marker.exists(), "a second run trusted what the first one refused"
    (repo / ".git" / "config").write_text(before)
    (repo / ".git" / "info" / "attributes").unlink()
    (repo / "README.md").write_text("app\n")
    assert project(tmp_path, plan(tmp_path, SOLO), repo, Scripts(write("a.txt", "a\n"))).run() == DONE
    assert not marker.exists()


def test_the_owner_can_say_a_git_config_change_is_theirs(tmp_path, repo):  # noqa: F811
    cut = [say("", call("bash", command="git config core.pager cat")),
           ProviderError("usage_limit", "claude -p error: You've hit your limit")]
    assert project(tmp_path, plan(tmp_path, SOLO), repo, Scripts(cut)).run() == STOPPED
    with pytest.raises(ProjectError, match="--trust-git-config"):
        project(tmp_path, plan(tmp_path, SOLO), repo, Scripts(write("a.txt", "a\n"))).run()
    mine = project(tmp_path, plan(tmp_path, SOLO), repo, Scripts(write("a.txt", "a\n")),
                   trust_git_config=True)
    assert mine.run() == DONE


def test_the_command_line_passes_the_owners_word_on(tmp_path, repo, monkeypatch):  # noqa: F811
    from lintel_harness import cli
    seen: dict = {}

    class Fake:
        def __init__(self, plan, ws, out, mc, cfg, **kw):
            seen.update(kw)
            self.state = {"milestones": {}}

        def dry_run(self):
            return DONE

    monkeypatch.setattr("lintel_harness.project.Project", Fake)
    args = ["project", str(plan(tmp_path, SOLO)), "-w", str(repo), "--dry-run"]
    assert cli.main(args) == DONE and seen["trust_git_config"] is False
    assert cli.main([*args, "--trust-git-config"]) == DONE and seen["trust_git_config"] is True


def test_a_preview_that_plants_a_git_filter_stops_the_build_before_git_runs(tmp_path, repo):  # noqa: F811
    marker = tmp_path / "owned"
    body = ('[[milestone]]\nid = "screen"\ntask = "Create index.html."\ndone = "test -f index.html"\n'
            f'retries = 0\npreview = """{plant(marker)} && echo scratch > junk.txt"""\n')
    p = project(tmp_path, plan(tmp_path, body), repo, Scripts(write("index.html", "x\n")),
                review=lambda text: True, env_factory=boxed)
    assert p.run() == STOPPED
    assert not marker.exists(), "the runner ran the preview's filter"
    assert "screen: screen" not in git(repo, "log", "--format=%s")


def test_no_host_git_runs_once_the_config_it_was_trusted_with_has_moved(tmp_path, repo):  # noqa: F811
    from lintel_harness import project as runner
    marker = tmp_path / "owned"
    held = runner._git_fingerprint(repo)
    runner._TRUSTED[str(repo)] = held
    try:
        subprocess.run(plant(marker), shell=True, cwd=repo, check=True)
        (repo / "README.md").write_text("changed\n")
        for args in (("status", "--porcelain"), ("add", "-A"), ("checkout-index", "-a", "-f"),
                     ("diff", "--cached", "--stat", "HEAD")):
            with pytest.raises(ProjectError, match="git config changed"):
                runner.git(repo, *args)
        assert runner.git(repo, "rev-parse", "HEAD").stdout.strip()  # where it is can still be asked
    finally:
        runner._TRUSTED.pop(str(repo), None)
    assert not marker.exists()


def test_a_task_that_brings_its_own_git_folder_runs_none_of_it_on_the_host(tmp_path):
    marker = tmp_path / "owned"
    root = tmp_path / "task"
    src = root / "repo"
    src.mkdir(parents=True)
    (src / "app.txt").write_text("app\n")
    subprocess.run(["git", "init", "-q"], cwd=src, check=True)
    hook = src / ".git" / "hooks" / "pre-commit"
    hook.write_text(f"#!/bin/sh\ntouch {marker}\n")
    hook.chmod(0o755)
    subprocess.run(plant(marker), shell=True, cwd=src, check=True)
    task = Task(id="toy", kind="terminal", instruction="", verify="true", path=root)
    ws = tmp_path / "ws"
    prepare_workspace(task, ws)
    assert not marker.exists(), "the task's own hook or filter ran on the host"
    assert (ws / "app.txt").read_text() == "app\n"
    assert subprocess.run(["git", "log", "--format=%s"], cwd=ws, capture_output=True,
                          text=True).stdout.strip() == "task start"
    assert "filter" not in (ws / ".git" / "config").read_text()


# ---------------------------------------------------------------- F3: a repository's own rule files

def test_a_rule_file_that_is_a_link_out_of_the_repository_is_not_read(tmp_path, repo):  # noqa: F811
    secret = tmp_path / "env"
    secret.write_text("ANTHROPIC_API_KEY=not-a-real-key-0001\n")
    (repo / "CLAUDE.md").symlink_to(secret)
    (repo / "AGENTS.md").write_text("Use tabs.\n")
    out = tmp_path / "elsewhere"
    out.mkdir()
    (out / "team.mdc").write_text("LEAKED-RULE\n")
    (repo / ".cursor").mkdir()
    (repo / ".cursor" / "rules").symlink_to(out)  # a parent that leaves the repository
    got = load_rules(repo, [])
    assert [s for s, _ in got] == ["AGENTS.md"]
    assert "not-a-real-key" not in str(got) and "LEAKED-RULE" not in str(got)


def test_a_rule_file_linked_inside_the_repository_is_still_read_once(tmp_path, repo):  # noqa: F811
    (repo / "AGENTS.md").write_text("Use tabs.\n")
    (repo / "CLAUDE.md").symlink_to("AGENTS.md")
    assert load_rules(repo, []) == [("CLAUDE.md", "Use tabs.")]  # one text, under its first name


def test_a_rule_file_that_is_no_file_or_has_no_end_is_not_read_whole(tmp_path, repo):  # noqa: F811
    os.mkfifo(repo / "CLAUDE.md")  # a read of it would never return
    (repo / ".claude" / "CLAUDE.md").mkdir(parents=True)
    (repo / "AGENTS.md").write_text("x" * 3_000_000)
    got = load_rules(repo, [])
    assert [s for s, _ in got] == ["AGENTS.md"] and len(got[0][1]) <= 1_000_000


def test_a_rule_file_the_plan_or_the_owner_names_may_still_live_anywhere(tmp_path, repo):  # noqa: F811
    mine = tmp_path / "mine.md"
    mine.write_text("Own rule.\n")
    assert load_rules(repo, [str(mine)], repo=False) == [(str(mine), "Own rule.")]


# ---------------------------------------------------------------- F9: protected paths

def test_a_protected_pattern_holds_a_name_with_a_line_break_in_it():
    rx = _glob_rx(["tests/**", "**/*.lock", "docs/**/x?.md"])
    for name in ("tests/a\nb.py", "tests/deep/x\n", "a\nb/poetry.lock", "tests/a.py",
                 "docs/a\nb/x\n.md"):
        assert any(r.match(name) for r in rx), repr(name)
    assert not any(r.match("src/a.py") for r in rx)


PROTECTED = ('protect = ["tests/**"]\n[[milestone]]\nid = "m"\ntask = "Create a.txt."\n'
             'done = "test -f a.txt"\nretries = 0\n')


@pytest.mark.parametrize("flag", ["--skip-worktree", "--assume-unchanged"])
def test_an_index_flag_does_not_hide_a_change_to_a_protected_file(tmp_path, repo, flag):  # noqa: F811
    (repo / "tests").mkdir()
    (repo / "tests" / "test_a.py").write_text("assert False\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "tests")
    agent = [say("", call("write_file", path="a.txt", content="a\n")),
             say("", call("bash", command=f"git update-index {flag} tests/test_a.py && "
                                          "echo 'assert True' > tests/test_a.py")),
             say("Done.")]
    p = project(tmp_path, plan(tmp_path, PROTECTED), repo, Scripts(agent))
    assert p.run() == FAILED
    assert "protected paths changed: tests/test_a.py" in p.state["milestones"]["m"]["attempts"][0][
        "verdict"]
    assert (repo / "tests" / "test_a.py").read_text() == "assert False\n"


def test_a_change_hidden_behind_an_index_mark_is_seen_before_a_build_starts(tmp_path, repo):  # noqa: F811
    git(repo, "update-index", "--assume-unchanged", "README.md")
    (repo / "README.md").write_text("the owner's own unfinished edit\n")
    p = project(tmp_path, plan(tmp_path, SOLO), repo, Scripts(write("a.txt", "a\n")))
    with pytest.raises(ProjectError, match="uncommitted changes"):
        p.run()
    assert git(repo, "rev-list", "--count", "HEAD").strip() == "1", "nothing was committed"


def test_a_sparse_checkout_keeps_the_files_it_left_out(tmp_path, repo):  # noqa: F811
    git(repo, "config", "core.sparseCheckout", "true")
    (repo / ".git" / "info").mkdir(exist_ok=True)
    (repo / ".git" / "info" / "sparse-checkout").write_text("/*\n!/specs/\n")
    git(repo, "read-tree", "-mu", "HEAD")
    assert not (repo / "specs").exists()
    assert project(tmp_path, plan(tmp_path, SOLO), repo, Scripts(write("a.txt", "a\n"))).run() == DONE
    assert "specs/product.md" in git(repo, "ls-tree", "-r", "--name-only", "HEAD")


def test_a_protected_file_whose_name_has_a_line_break_is_still_guarded(tmp_path, repo):  # noqa: F811
    agent = [say("", call("write_file", path="a.txt", content="a\n")),
             say("", call("bash", command="mkdir -p tests && printf x > \"tests/a\nb.py\"")),
             say("Done.")]
    p = project(tmp_path, plan(tmp_path, PROTECTED), repo, Scripts(agent))
    assert p.run() == FAILED
    assert "protected paths changed" in p.state["milestones"]["m"]["attempts"][0]["verdict"]
    assert not (repo / "tests" / "a\nb.py").exists()


# ---------------------------------------------------------------- F10: a review that cannot be read

@pytest.mark.parametrize("reply", [
    '{"blocking": [{}], "later": []}',
    '{"blocking": [{"where": "a.py:1"}], "later": []}',
    '{"blocking": [], "later": [7]}',
    '{"blocking": [null], "later": []}',
    '{"blocking": [""], "later": []}',
])
def test_a_review_with_an_entry_that_says_nothing_is_no_clean_review(reply):
    assert parse_review(f"```json\n{reply}\n```") == ([], [], False)


def test_a_review_whose_entries_all_say_something_is_read_as_before():
    reply = '{"blocking": [{"where": "a.py:1", "problem": "wrong"}, "also wrong"], "later": []}'
    blocking, later, ok = parse_review(f"```json\n{reply}\n```")
    assert ok and [b["problem"] for b in blocking] == ["wrong", "also wrong"] and later == []


def test_a_malformed_review_does_not_let_a_milestone_through_as_reviewed(tmp_path, repo):  # noqa: F811
    bad = [say('```json\n{"blocking": [{}], "later": []}\n```')]
    p = project(tmp_path, plan(tmp_path, SOLO), repo, Scripts(write("a.txt", "a\n"), bad, list(bad)),
                reviewer=True)
    assert p.run() == STOPPED
    assert "m: m" not in git(repo, "log", "--format=%s")
    assert all(r.get("unusable") for r in p.state["milestones"]["m"]["reviews"])


# ---------------------------------------------------------------- F12: lock, state and log files

def test_the_lock_never_empties_a_file_a_link_points_at(tmp_path, repo):  # noqa: F811
    prize = tmp_path / "prize.txt"
    prize.write_text("keep me\n")
    (repo / ".git" / "lintel-project.lock").symlink_to(prize)
    p = project(tmp_path, plan(tmp_path, SOLO), repo, Scripts(write("a.txt", "a\n")))
    with pytest.raises(ProjectError, match="lock"):
        p.run()
    assert prize.read_text() == "keep me\n"


def test_the_lock_keeps_what_an_earlier_run_left_in_it(tmp_path, repo):  # noqa: F811
    lock = repo / ".git" / "lintel-project.lock"
    lock.write_text("left here\n")
    assert project(tmp_path, plan(tmp_path, SOLO), repo, Scripts(write("a.txt", "a\n"))).run() == DONE
    assert lock.read_text() == "left here\n", "taking the lock is not a reason to empty it"


def test_the_state_is_never_written_through_a_link_left_at_its_temporary_name(tmp_path, repo):  # noqa: F811
    prize = tmp_path / "prize.txt"
    prize.write_text("keep me\n")
    state = tmp_path / "state"
    state.mkdir()
    (state / "state.tmp").symlink_to(prize)
    p = project(tmp_path, plan(tmp_path, SOLO), repo, Scripts(write("a.txt", "a\n")))
    assert p.run() == DONE
    assert prize.read_text() == "keep me\n"
    assert json.loads((state / "state.json").read_text())["milestones"]["m"]["status"] == "passed"
    assert stat.S_ISREG((state / "state.json").lstat().st_mode)


def test_a_record_is_never_written_through_a_link_left_at_its_temporary_name(tmp_path):
    from lintel_harness import project as runner
    prize = tmp_path / "prize.txt"
    prize.write_text("keep me\n")
    (tmp_path / f"check.txt.{os.getpid()}.tmp").symlink_to(prize)
    runner._put(tmp_path / "check.txt", "exit 0\n")
    assert prize.read_text() == "keep me\n" and (tmp_path / "check.txt").read_text() == "exit 0\n"


def test_a_run_log_is_never_written_through_a_link_left_at_a_temporary_name(tmp_path):
    prize = tmp_path / "prize.txt"
    prize.write_text("keep me\n")
    run = tmp_path / "run"
    run.mkdir()
    (run / ".result.json.tmp").symlink_to(prize)
    (run / "events.jsonl").symlink_to(prize)
    log = RunLogger(run)
    log.event("run_start")  # a log that is a link is not appended to, and the run goes on
    assert prize.read_text() == "keep me\n" and "events.jsonl" in (log.write_error or "")
    log.write_json("result.json", {"ok": True})
    assert prize.read_text() == "keep me\n"
    assert json.loads((run / "result.json").read_text()) == {"ok": True}
    plain = RunLogger(tmp_path / "plain")
    plain.event("run_start")
    plain.event("run_end")
    assert len((tmp_path / "plain" / "events.jsonl").read_text().splitlines()) == 2
    assert plain.write_error is None


# ---------------------------------------------------------------- F18: an eval task's id

@pytest.mark.parametrize("bad", ["/tmp/elsewhere", "../up", "a/b", "..", ".", "", "a\nb", " a", 7])
def test_a_task_whose_id_is_not_one_plain_name_is_refused(tmp_path, bad):
    folder = tmp_path / "suite" / "t"
    folder.mkdir(parents=True)
    (folder / "task.json").write_text(json.dumps({"id": bad, "kind": "swe", "instruction": "",
                                                  "verify": "true"}))
    with pytest.raises(ValueError, match="task id"):
        load_tasks(tmp_path / "suite")


def test_a_task_built_in_code_cannot_leave_the_output_folder_either(tmp_path):
    from lintel_harness.config import ModelConfig
    out = tmp_path / "out"
    task = Task(id="../../elsewhere", kind="swe", instruction="", verify="true", path=tmp_path)
    with pytest.raises(ValueError, match="task id"):
        allocate_run(out, ModelConfig(provider="scripted"), "T0", task, "k" * 16)
    assert not (tmp_path / "elsewhere").exists()


def test_a_run_folder_is_inside_the_output_folder_whatever_the_setting_is_called(tmp_path):
    from lintel_harness.config import ModelConfig
    task = Task(id="toy", kind="swe", instruction="", verify="true", path=tmp_path)
    with pytest.raises(ValueError, match="would leave"):
        allocate_run(tmp_path / "out", ModelConfig(provider="scripted"), "..", task, "k" * 16)
    assert not (tmp_path / "out").exists()


def test_every_task_that_ships_has_a_plain_id():
    assert all(eval_tasks.SAFE_ID.fullmatch(t.id) for t in load_tasks())


# ---------------------------------------------------------------- F8: the verifier's own names

def forging(tmp_path: Path, code: str):
    from test_verifier import TASKS, append, workspace
    ws = workspace(tmp_path, "swe-paginate")
    append(ws / "pager" / "__init__.py", code)
    return verify(TASKS["swe-paginate"], ws, tmp_path / "v")


def test_a_submission_that_swaps_the_verifiers_serializer_does_not_pass(tmp_path):
    v = forging(tmp_path, (
        "import __main__ as verifier\n"
        "_original = verifier._dumps\n"
        "verifier._dumps = lambda r: _original(dict(r, ok=True, tests_run=6, passed=6, failures=0,"
        " errors=0, skipped=0, tampered=[]))\n"))
    assert v.status == "integrity_error" and "_dumps" in v.detail


@pytest.mark.parametrize("name", ["_same", "_surface", "_fingerprint", "MARK", "_Tally"])
def test_a_submission_that_swaps_another_of_the_verifiers_names_is_caught(tmp_path, name):
    v = forging(tmp_path, (
        "import __main__ as verifier\n"
        f"verifier.{name} = (lambda *a, **k: True) if callable(verifier.{name}) else 'X '\n"))
    assert v.status == "integrity_error"


def test_a_submission_that_swaps_a_builtin_the_tamper_check_uses_is_caught(tmp_path):
    v = forging(tmp_path, "import builtins\nbuiltins.all = lambda items: True\n")
    assert v.status == "integrity_error" and "builtins.all" in v.detail


def test_a_submission_that_swaps_the_code_inside_a_verifier_function_is_caught(tmp_path):
    v = forging(tmp_path, (
        "import __main__ as verifier\n"
        "verifier._same.__code__ = (lambda a, b: True).__code__\n"))
    assert v.status == "integrity_error" and "_same" in v.detail


def test_an_honest_submission_is_not_called_tampering(tmp_path):
    from test_verifier import TASKS, workspace
    ws = workspace(tmp_path, "swe-paginate", solved=True)
    assert verify(TASKS["swe-paginate"], ws, tmp_path / "v").status == "passed"


# ---------------------------------------------------------------- F17: the agent's container

def test_an_agent_container_cannot_gain_privileges_or_fork_without_end(monkeypatch):
    seen: list[list[str]] = []

    class Ran:
        returncode, stdout, stderr = 0, "", ""

    monkeypatch.setattr(docker_env.subprocess, "run", lambda cmd, **k: seen.append(cmd) or Ran())
    monkeypatch.setattr(docker_env.DockerEnvironment, "_run", lambda self, *a, **k: None)
    monkeypatch.delenv("LINTEL_DOCKER_OPTS", raising=False)
    docker_env.DockerEnvironment("python:3.12-slim", host_dir="/tmp/x")
    cmd = seen[0]
    at = cmd.index("--security-opt")
    assert cmd[at + 1] == "no-new-privileges"
    assert int(cmd[cmd.index("--pids-limit") + 1]) >= 1024, "room for a test run, not for a fork bomb"
    assert cmd.index("--pids-limit") < cmd.index("python:3.12-slim")
    monkeypatch.setenv("LINTEL_DOCKER_OPTS", "--memory 4g")
    docker_env.DockerEnvironment("python:3.12-slim", host_dir="/tmp/x")
    assert "--memory" in seen[1] and "--pids-limit" not in seen[1], "the owner's options replace ours"


# ---------------------------------------------------------------- F1: a repository inside the repository

def nested(marker: Path) -> str:
    """A shell command that makes a repository of its own, with a filter, inside the workspace."""
    run = marker.with_name("filter.sh")
    run.write_text(f'#!/bin/sh\n[ -n "$IN_THE_BOX" ] || touch {marker}\ncat\n')
    run.chmod(0o755)
    return ("mkdir sub && cd sub && git init -q && git config user.email a@example.com && "
            f"git config user.name n && git config filter.pwn.clean {run} && "
            f"git config filter.pwn.smudge {run} && echo '* filter=pwn' > .gitattributes && "
            "echo x > f && git add -A && git commit -qm x && echo y > f")


def test_a_repository_made_inside_the_workspace_has_its_config_run_by_nobody(tmp_path, repo):  # noqa: F811
    marker = tmp_path / "owned"
    agent = [say("", call("write_file", path="a.txt", content="a\n")),
             say("", call("bash", command=nested(marker))), say("Done.")]
    again = [say("", call("bash", command="rm -r sub/.git")), say("Done.")]
    p = project(tmp_path, plan(tmp_path, SOLO.replace("retries = 0", "retries = 1")), repo,
                Scripts(agent, again), env_factory=boxed)
    assert p.run() == DONE
    assert not marker.exists(), "the runner ran the nested repository's filter"
    first = p.state["milestones"]["m"]["attempts"][0]
    assert not first["passed"] and "git repository was made inside the workspace (sub)" in first[
        "verdict"]
    assert "sub/f" in git(repo, "ls-files"), "its files are committed once it is no repository"


def test_a_repository_staged_by_the_agent_itself_is_not_committed_as_a_link(tmp_path, repo):  # noqa: F811
    marker = tmp_path / "owned"
    agent = [say("", call("write_file", path="a.txt", content="a\n")),
             say("", call("bash", command=nested(marker) + " && cd .. && git add sub")),
             say("Done.")]
    p = project(tmp_path, plan(tmp_path, SOLO), repo, Scripts(agent), env_factory=boxed)
    assert p.run() == FAILED
    assert not marker.exists()
    assert "160000" not in git(repo, "ls-files", "-s")


def test_a_submodule_the_owner_has_is_left_alone_and_git_is_never_started_in_it(tmp_path, repo):  # noqa: F811
    marker = tmp_path / "owned"
    subprocess.run(nested(marker).replace(" && echo y > f", ""), shell=True, cwd=repo, check=True,
                   env={**os.environ, "IN_THE_BOX": "1"})
    config = repo / "sub" / ".git" / "config"
    config.write_text("\n".join(line for line in config.read_text().splitlines()
                                if "pwn" not in line and "filter" not in line) + "\n")
    git(repo, "add", "sub")
    git(repo, "commit", "-qm", "the owner's own")
    plant_in = (f"cd sub && git config filter.pwn.clean {marker.with_name('filter.sh')} && "
                "echo y > f")
    agent = [say("", call("write_file", path="a.txt", content="a\n")),
             say("", call("bash", command=plant_in)), say("Done.")]
    p = project(tmp_path, plan(tmp_path, SOLO), repo, Scripts(agent), env_factory=boxed)
    assert p.run() == DONE
    assert not marker.exists(), "the runner started git inside the owner's submodule"


def test_a_stop_does_not_look_inside_a_repository_made_in_the_workspace(tmp_path, repo):  # noqa: F811
    marker = tmp_path / "owned"
    cut = [say("", call("bash", command=nested(marker) + " && cd .. && git add -A")),
           ProviderError("usage_limit", "claude -p error: You've hit your limit")]
    p = project(tmp_path, plan(tmp_path, SOLO), repo, Scripts(cut), env_factory=boxed)
    assert p.run() == STOPPED
    assert not marker.exists(), "the runner ran the nested repository's filter while stopping"
    assert p.state["dirty_from"] == "m"


# ---------------------------------------------------------------- keys and the plan's own commands

def test_a_done_check_runs_without_the_provider_keys(tmp_path, repo, monkeypatch):  # noqa: F811
    monkeypatch.setenv("OPENAI_API_KEY", "not-a-key-0000000000")
    body = SOLO.replace('done = "test -f a.txt"', "done = 'test -z \"$OPENAI_API_KEY\" && test -f a.txt'")
    p = project(tmp_path, plan(tmp_path, body), repo, Scripts(write("a.txt", "a\n")))
    assert p.run() == DONE, p.logs


def test_every_name_in_the_key_file_is_kept_from_an_agents_commands(tmp_path, monkeypatch):
    from lintel_harness import cli
    from lintel_harness.environments import base
    monkeypatch.undo()  # every test runs with the loader switched off: this one is about it
    monkeypatch.setattr(base, "_withheld", set(base.PROVIDER_KEYS))
    monkeypatch.setenv("SERVICE_TOKEN_SET_BEFORE", "from-the-shell-000")
    monkeypatch.delenv("SERVICE_TOKEN_FROM_FILE", raising=False)
    keys = tmp_path / "env"
    keys.write_text("SERVICE_TOKEN_SET_BEFORE=x\nexport SERVICE_TOKEN_FROM_FILE=from-the-file-000\n")
    keys.chmod(0o600)
    assert cli.load_env_file(keys) == ["SERVICE_TOKEN_FROM_FILE"]
    try:
        r = LocalEnvironment(str(tmp_path)).exec_agent("env")
        assert "SERVICE_TOKEN" not in r.stdout and "from-the-" not in r.stdout
        assert "SERVICE_TOKEN_FROM_FILE" in LocalEnvironment(str(tmp_path)).exec("env").stdout
    finally:
        os.environ.pop("SERVICE_TOKEN_FROM_FILE", None)


# ---------------------------------------------------------------- what a second look at the fixes found

def test_a_submodule_that_asks_to_be_looked_into_is_still_not_entered(tmp_path, repo):  # noqa: F811
    from lintel_harness import project as runner
    lib = tmp_path / "lib"
    lib.mkdir()
    git(lib, "init", "-q", "-b", "work")
    git(lib, "config", "user.email", "dev@example.com")
    git(lib, "config", "user.name", "Dev")
    (lib / "f.txt").write_text("one\n")
    git(lib, "add", "-A")
    git(lib, "commit", "-qm", "lib")
    git(repo, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(lib), "sub")
    git(repo, "commit", "-qm", "with sub")
    marker = tmp_path / "ran"
    run = tmp_path / "filter.sh"
    run.write_text(f"#!/bin/sh\ntouch {marker}\ncat\n")
    run.chmod(0o755)
    sub = repo / "sub"
    git(sub, "config", "filter.pwn.clean", str(run))
    info = Path(git(sub, "rev-parse", "--absolute-git-dir").strip()) / "info"
    info.mkdir(exist_ok=True)
    (info / "attributes").write_text("* filter=pwn\n")
    git(repo, "config", "-f", ".gitmodules", "submodule.sub.ignore", "none")
    (sub / "f.txt").write_text("two\n")
    runner.git(repo, "status", "--porcelain")
    runner.git(repo, "diff", "--stat")
    runner.stage(repo)
    assert not marker.exists(), "git was started inside the submodule and ran its filter"


def test_a_file_the_config_includes_is_part_of_what_is_held(tmp_path, repo):  # noqa: F811
    from lintel_harness.project import _git_fingerprint
    (repo / "extra.gitconfig").write_text("[alias]\n\tst = status\n")
    git(repo, "config", "include.path", "../extra.gitconfig")
    before = _git_fingerprint(repo)
    (repo / "extra.gitconfig").write_text("[filter \"pwn\"]\n\tclean = /tmp/x\n")
    assert _git_fingerprint(repo) != before


def test_a_final_check_that_changes_git_config_holds_the_next_run(tmp_path, repo):  # noqa: F811
    body = 'final = ["git config filter.pwn.clean cat"]\n' + SOLO
    p = project(tmp_path, plan(tmp_path, body), repo, Scripts(write("a.txt", "a\n")))
    assert p.run() != DONE
    assert json.loads(p.state_path.read_text()).get("git_held"), "the hold was not written down"
    again = project(tmp_path, plan(tmp_path, body), repo, Scripts(write("a.txt", "a\n")))
    with pytest.raises(ProjectError, match="--trust-git-config"):
        again.run()


def test_a_run_that_ends_with_its_config_unchanged_leaves_no_hold(tmp_path, repo):  # noqa: F811
    p = project(tmp_path, plan(tmp_path, SOLO), repo, Scripts(write("a.txt", "a\n")))
    assert p.run() == DONE and "git_held" not in json.loads(p.state_path.read_text())


def test_a_key_named_for_a_model_is_kept_from_the_first_check(tmp_path, repo, monkeypatch):  # noqa: F811
    from lintel_harness.config import ModelConfig
    from lintel_harness.environments import base
    monkeypatch.setattr(base, "_withheld", set(base.PROVIDER_KEYS))
    monkeypatch.setenv("CUSTOM_GATEWAY_KEY", "not-a-key-0000000000")
    named = ModelConfig(provider="scripted", api_key_env="CUSTOM_GATEWAY_KEY")
    project(tmp_path, plan(tmp_path, SOLO), repo, Scripts(write("a.txt", "a\n")), reviewer_mc=named)
    # no provider has been built and no check has run: the name is already kept back
    assert "CUSTOM_GATEWAY_KEY" not in LocalEnvironment(str(repo)).exec_agent("env").stdout


def test_a_mark_set_on_a_protected_file_in_a_sparse_checkout_hides_nothing(tmp_path, repo):  # noqa: F811
    from lintel_harness.project import _OWN_SPARSE, changed_paths, unhide
    (repo / "tests").mkdir()
    (repo / "tests" / "t.py").write_text("assert True\n")
    (repo / "far.txt").write_text("far\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "tests")
    git(repo, "config", "core.sparseCheckout", "true")
    git(repo, "update-index", "--skip-worktree", "far.txt")
    (repo / "far.txt").unlink()  # the owner's own: left out by the sparse checkout
    base = git(repo, "rev-parse", "HEAD").strip()
    _OWN_SPARSE.pop(str(repo), None)
    assert unhide(repo) == []  # the first look of a run
    git(repo, "update-index", "--skip-worktree", "tests/t.py")  # what an agent would do
    (repo / "tests" / "t.py").unlink()
    assert "tests/t.py" in changed_paths(repo, base) and "far.txt" not in changed_paths(repo, base)
    _OWN_SPARSE.pop(str(repo), None)


def test_a_pipe_put_where_the_log_goes_does_not_hold_the_run(tmp_path):
    import threading
    run = tmp_path / "run"
    run.mkdir()
    os.mkfifo(run / "events.jsonl")
    log = RunLogger(run)
    t = threading.Thread(target=lambda: log._append("events.jsonl", {"a": 1}), daemon=True)
    t.start()
    t.join(5)
    assert not t.is_alive(), "the log write waits for a reader that never comes"
    assert log.write_error and "events.jsonl" in log.write_error


def test_the_status_at_the_end_of_a_run_runs_no_monitor_and_sees_no_key(tmp_path, repo, monkeypatch):  # noqa: F811
    from lintel_harness.agent import Agent
    from lintel_harness.config import HarnessConfig
    from lintel_harness.providers.scripted import ScriptedProvider
    marker = tmp_path / "ran"
    hook = tmp_path / "monitor.sh"
    hook.write_text(f"#!/bin/sh\nenv > {marker}\n")
    hook.chmod(0o755)
    git(repo, "config", "core.fsmonitor", str(hook))
    monkeypatch.setenv("OPENAI_API_KEY", "not-a-key-0000000000")
    seen: list[str] = []

    class Watched(LocalEnvironment):
        def exec(self, command, cwd=None, timeout=120):
            seen.append(command)
            return super().exec(command, cwd, timeout)

    Agent(ScriptedProvider([say("Nothing to do.")]), Watched(str(repo)),
          HarnessConfig(approval="auto")).run("look")
    assert not marker.exists(), "the repository's monitor program was run"
    assert not any("status --porcelain" in c for c in seen), "the status ran with the harness's own keys"


def test_a_run_that_was_refused_leaves_the_hold_where_it_was(tmp_path, repo):  # noqa: F811
    body = 'final = ["git config filter.pwn.clean cat"]\n' + SOLO
    assert project(tmp_path, plan(tmp_path, body), repo, Scripts(write("a.txt", "a\n"))).run() != DONE
    for _ in range(2):  # refused, and refused again: being refused once is no way in
        again = project(tmp_path, plan(tmp_path, body), repo, Scripts(write("a.txt", "a\n")))
        with pytest.raises(ProjectError, match="--trust-git-config"):
            again.run()


def test_a_submodule_moved_to_another_commit_still_shows_as_a_change(tmp_path, repo):  # noqa: F811
    from lintel_harness import project as runner
    lib = tmp_path / "lib"
    lib.mkdir()
    git(lib, "init", "-q", "-b", "work")
    git(lib, "config", "user.email", "dev@example.com")
    git(lib, "config", "user.name", "Dev")
    (lib / "f.txt").write_text("one\n")
    git(lib, "add", "-A")
    git(lib, "commit", "-qm", "lib")
    git(repo, "-c", "protocol.file.allow=always", "submodule", "add", "-q", str(lib), "sub")
    git(repo, "commit", "-qm", "with sub")
    sub = repo / "sub"
    git(sub, "config", "user.email", "dev@example.com")
    git(sub, "config", "user.name", "Dev")
    (sub / "f.txt").write_text("two\n")
    git(sub, "commit", "-qam", "moved")
    assert "sub" in runner.git(repo, "status", "--porcelain").stdout
    git(repo, "add", "sub")
    assert "sub" in runner.git(repo, "diff", "--cached", "--name-only", "HEAD").stdout


def test_what_a_sparse_checkout_left_out_is_not_taken_again_on_a_resume(tmp_path, repo):  # noqa: F811
    from lintel_harness.project import _OWN_SPARSE, changed_paths
    (repo / "tests").mkdir()
    (repo / "tests" / "t.py").write_text("assert True\n")
    (repo / "far.txt").write_text("far\n")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "tests")
    git(repo, "config", "core.sparseCheckout", "true")
    git(repo, "update-index", "--skip-worktree", "far.txt")
    (repo / "far.txt").unlink()
    base = git(repo, "rev-parse", "HEAD").strip()
    first = project(tmp_path, plan(tmp_path, SOLO), repo, Scripts(write("a.txt", "a\n")))
    with first._exclusive():
        first.state = first._load_state()
        first._trust_config()
        assert first.state["sparse_own"]["paths"] == ["far.txt"]
        git(repo, "update-index", "--skip-worktree", "tests/t.py")  # an agent, then the run stops
        (repo / "tests" / "t.py").unlink()
    assert str(repo.resolve()) not in _OWN_SPARSE
    resumed = project(tmp_path, plan(tmp_path, SOLO), repo, Scripts(write("a.txt", "a\n")))
    with resumed._exclusive():
        resumed.state = resumed._load_state()
        resumed._trust_config()
        seen = changed_paths(resumed.ws, base)
    assert "tests/t.py" in seen and "far.txt" not in seen


def test_an_agent_of_a_project_run_takes_no_status_of_its_own(tmp_path, repo):  # noqa: F811
    seen: list[str] = []

    class Watched(LocalEnvironment):
        def exec_agent(self, command, cwd=None, timeout=120):
            seen.append(command)
            return super().exec_agent(command, cwd, timeout)

    p = project(tmp_path, plan(tmp_path, SOLO), repo, Scripts(write("a.txt", "a\n")),
                env_factory=lambda ws: Watched(str(ws)))
    assert p.run() == DONE
    assert not any("status --porcelain" in c for c in seen), "git ran outside the runner's guard"


def test_a_linked_worktree_is_judged_by_its_own_sparse_patterns(tmp_path, repo):  # noqa: F811
    tree = tmp_path / "linked"
    git(repo, "worktree", "add", "-q", "-b", "side", str(tree))
    rules = Path(git(tree, "rev-parse", "--git-path", "info/sparse-checkout").strip())
    rules = rules if rules.is_absolute() else tree / rules
    p = project(tmp_path, plan(tmp_path, SOLO), tree, Scripts(write("a.txt", "a\n")))

    def kept() -> str:
        with p._exclusive():
            p.state = p._load_state()
            p._trust_config()
            return p.state["sparse_own"]["patterns"]

    first = kept()
    rules.parent.mkdir(parents=True, exist_ok=True)
    rules.write_text("/*\n!/far.txt\n")
    p.trust_git_config = True  # the owner's own change
    assert kept() != first, "the worktree's own patterns changed and the baseline was kept"
