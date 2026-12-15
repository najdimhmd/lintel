import json
import threading
import time

import pytest

from lintel_harness import worktree_setup as setup
from test_project import git, repo  # noqa: F401


def test_setup_limits_and_versions(tmp_path, repo, monkeypatch):  # noqa: F811
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    oid = git(repo, "rev-parse", "HEAD").strip()
    info = setup.inspect_base(repo, oid, 3)
    assert info["bytes"] >= 3*8192 and info["free"] > 0
    with pytest.raises(ValueError, match="Requires git"):
        setup._versions(repo, "git>=999")
    jobs = []
    for i in range(3):
        tree = tmp_path / f"job{i}"
        git(repo, "worktree", "add", "--detach", str(tree), oid)
        jobs.append(({}, tree, tree.name, "test"))
    active = peak = 0
    lock = threading.Lock()

    def install(*args):
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(active, peak)
        time.sleep(.3)
        with lock:
            active -= 1

    monkeypatch.setattr(setup, "_artifact", install)
    setup.prepare(tmp_path, repo, jobs, setup.recipe({"jobs": 1}), info)
    assert peak == 1
    rows = [json.loads(line) for line in (tmp_path/"setup.jsonl").read_text().splitlines()]
    assert len([r for r in rows if r["status"] == "ready"]) == 3


def test_module_detection_and_initialization(tmp_path, repo, monkeypatch):  # noqa: F811
    monkeypatch.setenv("GIT_ALLOW_PROTOCOL", "file")
    source = tmp_path / "library"
    git(repo, "clone", str(repo), str(source))
    git(repo, "submodule", "add", str(source), "vendor/lib")
    git(repo, "commit", "-am", "add library")
    git(repo, "config", "--remove-section", "submodule.vendor/lib")
    oid = git(repo, "rev-parse", "HEAD").strip()
    info = setup.inspect_base(repo, oid, 1)
    assert info["modules"] == ["vendor/lib"]
    tree = tmp_path / "fresh"
    git(repo, "worktree", "add", "--detach", str(tree), oid)
    setup.prepare(tmp_path, repo, [({}, tree, "lib", "test")],
                  setup.recipe({"submodules": True}), info)
    assert (tree/"vendor/lib/README.md").read_text() == "app\n"
