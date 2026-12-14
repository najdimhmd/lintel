from threading import Barrier

from lintel_harness import parallel
from lintel_harness.cli import main
from lintel_harness.project import git


def test_parallel_builds(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    git(repo, "init")
    git(repo, "config", "user.name", "Test")
    git(repo, "config", "user.email", "test@example.org")
    (repo / "file").write_text("base")
    git(repo, "add", "file")
    git(repo, "commit", "-m", "base")
    (repo / "file").write_text("local edit")
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    plans = [tmp_path / f"{name}.toml" for name in ("one", "two")]
    for plan in plans:
        plan.write_text('[[milestone]]\nid="a"\ntask="edit"\ndone="true"\n')
    args = ["parallel", "-w", str(repo), *map(str, plans)]
    assert main(args) == 2
    assert main([*args, "--dry-run"]) == 0
    assert not (tmp_path / "state/lintel/worktrees").exists()

    both = Barrier(2, timeout=10)
    launch = parallel._build

    def build(plan, tree, options):
        assert (tree / "file").read_text() == "base"
        both.wait()
        result = launch(plan, tree, [*options, "--dry-run"])
        assert result == 0, tree.with_suffix(".log").read_text()
        (tree / "file").write_text(plan.stem)
        return 3 if plan == plans[0] else 0

    monkeypatch.setattr(parallel, "_build", build)
    assert main([*args, "--env", "local", "--yes", "--approval", "auto"]) == 1
    batch, = (tmp_path / "state/lintel/worktrees").iterdir()
    assert (batch / "1/file").read_text() == "one"
    assert (batch / "2/file").read_text() == "two"
    assert (repo / "file").read_text() == "local edit"
    report = (batch / "morning.md").read_text()
    assert "one · exited 3" in report and "two · finished" in report
    assert main(["morning"]) == 0

    def unattended(plan, tree, options):
        assert options[options.index("--session-max-cost") + 1] == "2.5"
        assert "--wait-on-limit" in options
        return 0

    monkeypatch.setattr(parallel, "_build", unattended)
    auto = ["autopilot", *args[1:], "--yes", "--approval", "auto"]
    assert main(auto) == 2
    assert main([*auto, "--budget", "5"]) == 0
