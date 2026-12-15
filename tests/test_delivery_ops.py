import json
from types import SimpleNamespace

import pytest

from lintel_harness import shipping_github
from lintel_harness.cli import main
from lintel_harness.delivery_ops import resolve_delivery
from lintel_harness.shipping import Delivery, select_tasks
from test_project import git, repo  # noqa: F401
from test_shipping import milestone


def test_target_graph_and_budget_estimate(tmp_path, repo, capsys):  # noqa: F811
    tasks = [milestone("end", "page"), milestone("docs"), milestone("page", "api"),
             milestone("api")]
    with pytest.raises(ValueError, match="unknown target"):
        select_tasks(tasks, ["missing"], [])
    plan = tmp_path / "all.json"
    plan.write_text(json.dumps(tasks))
    picked = tmp_path / "selected.json"
    graph = tmp_path / "graph.mmd"
    assert main(["ship", "-w", str(repo), "--plan", str(plan), "--target", "end",
                 "--tier", "page=economy", "--max-cost", "2", "--save-plan", str(picked),
                 "--graph", str(graph)]) == 0
    text = capsys.readouterr().out
    assert "api → page → end" in text and "Peak builders: 1" in text and "$6.00" in text
    assert "task_page --> task_end" in graph.read_text() and "docs" not in graph.read_text()
    assert json.loads(picked.read_text())[1]["tier"] == "economy"


def test_pause_inspect_resume_export(tmp_path, repo, monkeypatch, capsys):  # noqa: F811
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    (repo / ".gitignore").write_text("deps/\n")
    (repo / "requirements.txt").write_text("example==1\n")
    git(repo, "add", ".")
    git(repo, "commit", "-m", "Lock dependencies")
    setup = tmp_path / "setup.json"
    setup.write_text(json.dumps(dict(
        artifact="deps", retries=1, tools="git>=2",
        install="if ! test -d deps; then mkdir deps; exit 1; fi; echo ready > deps/status")))
    plan = tmp_path / "tasks.json"
    plan.write_text(json.dumps([milestone("first"), milestone("second", "first")]))
    calls = []

    def build(self, task, tree, label, model):
        assert (tree / "deps/status").read_text() == "ready\n"
        (tree / "deps/status").write_text("private edit\n")
        calls.append((label, model))
        (self.folder / f"{label}.log").write_text("one\ntwo\nthree\n")
        (tree / label).write_bytes(b"\0\xff\xaa")
        git(tree, "add", label)
        git(tree, "commit", "-qm", label)
        return dict(ok=True, commit=git(tree, "rev-parse", "HEAD").strip(), label=label,
                    model=model, provider="local", level="simple", cost=0.25, seconds=3)

    monkeypatch.setattr(Delivery, "build", build)
    args = ["ship", "-w", str(repo), "--execute", "--yes", "--max-cost", "1", "--check",
            "test -f task-first", "--model", "claude-sonnet-5-5", "--economy-model",
            "claude-haiku-5-5"]
    assert main([*args, "--plan", str(plan), "--setup-file", str(setup),
                 "--tier", "first=primary", "--pause-after",
                 "1", "--publish", "--draft"]) == 2
    assert calls == [("task-first", "claude-sonnet-5-5")]
    first = resolve_delivery("latest")
    assert "attempt 2" in (first / "setup.jsonl").read_text()
    cache, = (tmp_path / "lintel/setup-cache").glob("*.tar")
    assert not cache.stat().st_mode & 0o222
    assert resolve_delivery(first.name[5:9]) == first
    capsys.readouterr()
    assert main(["deliveries", "--status", "paused", "-w", str(repo), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)[0]["id"] == first.name
    assert main(["delivery", "--log", "first", "--lines", "2"]) == 0
    assert capsys.readouterr().out == "two\nthree\n"
    assert main(["delivery", "--json"]) == 0
    info = json.loads(capsys.readouterr().out)
    assert [t["status"] for t in info["tasks"]] == ["integrated", "pending"]
    assert info["worker_seconds"] == 3 and info["cost_usd"] == 0.25
    patch = tmp_path / "release.patch"
    assert main(["delivery", "--patch", str(patch)]) == 1
    assert not patch.exists()
    assert main([*args, "--resume", "latest"]) == 0
    assert len(calls) == 2 and resolve_delivery("latest") != first
    assert "Reusing cached" in (resolve_delivery("latest") / "setup.jsonl").read_text()
    assert main(["delivery", "--stat"]) == 0
    assert "task-second" in capsys.readouterr().out
    assert main(["delivery", "--markdown"]) == 0
    assert "Verified waves: 2/2" in capsys.readouterr().out
    assert main(["delivery", "--patch", str(patch)]) == 0
    git(repo, "apply", "--check", str(patch))
    assert "GIT binary patch" in patch.read_text()
    assert main(["delivery", "--patch", str(patch)]) == 1


def test_invalid_launch_never_creates_worktrees(tmp_path, repo, monkeypatch):  # noqa: F811
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    plan = tmp_path / "plan.json"
    plan.write_text(json.dumps([milestone("one")]))
    args = ["ship", "--plan", str(plan), "-w", str(repo), "--execute", "--yes", "--check",
            "true", "--max-cost", "2"]
    for flags in (["--model", "unknown"], ["--tier", "one=economy"], ["--check-timeout", "0"],
                  ["--pause-after", "1"], ["--publish", "--draft", "--merge"]):
        assert main([*args, *flags]) == 1
    assert not (tmp_path / "lintel" / "deliveries").exists()


def test_draft_receipt(tmp_path, monkeypatch):
    calls = []

    def gh(root, *args):
        calls.append(args)
        return "https://github.com/example/demo/pull/8"

    monkeypatch.setattr(shipping_github, "git", lambda *args: None)
    monkeypatch.setattr(shipping_github, "github", gh)
    args = SimpleNamespace(review=None, draft=True, merge=False, issue=1)
    run = SimpleNamespace(a=args, tree=tmp_path, branch="feature", folder=tmp_path)
    shipping_github.publish(run, [milestone("one")], "verified")
    assert len(calls) == 1 and "--draft" in calls[0]
    receipt = json.loads((tmp_path / "publication.json").read_text())
    assert receipt["head"] == "verified" and receipt["draft"] and receipt["number"] == 8


def test_verification_timeout_stops_before_repair(tmp_path, repo):  # noqa: F811
    folder = tmp_path / "ship-timeout"
    folder.mkdir()
    args = SimpleNamespace(check="echo started; sleep 20", check_timeout=1)
    run = Delivery(args, repo, folder)
    run.tree = repo
    with pytest.raises(ValueError, match="timed out after 1s"):
        run.verify("wave-1")
    assert "started" in (folder / "wave-1.txt").read_text()
