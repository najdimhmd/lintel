import fcntl
import json

import pytest

from lintel_harness.project import _git_fingerprint
from lintel_harness.recovery import record, recover
from test_project import git, repo  # noqa: F401


@pytest.fixture
def delivery(repo, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    folder = tmp_path / "lintel/deliveries/ship-recover"
    folder.mkdir(parents=True)
    tree = folder / "integrated"
    base = git(repo, "rev-parse", "HEAD").strip()
    git(repo, "worktree", "add", "-b", "lintel/ship-recover", str(tree), base)
    (tree / "README.md").write_text("release\n")
    (tree / "specs/product.md").unlink()
    git(tree, "commit", "-am", "update")
    state = dict(base=base, root=str(repo), finished=True, git_config=_git_fingerprint(repo),
                 head=git(tree, "rev-parse", "HEAD").strip())
    record(repo, state)
    (folder / "progress.json").write_text(json.dumps(state))
    return folder, tree, state


def test_preview_single_restore_and_undo(delivery):
    folder, tree, state = delivery
    request = dict(delivery=folder.name, target=state["base"], path="README.md")
    preview = recover(request)
    assert preview["paths"] == ["README.md", "specs/product.md"]
    assert preview["actions"] == {"README.md": "Replace", "specs/product.md": "Add"}
    assert (tree / "README.md").read_text() == "release\n"
    assert len(git(tree, "worktree", "list").splitlines()) == 2
    with pytest.raises(ValueError, match="Preview again"):
        recover(dict(request, apply=True, reason="stale", preview="bad"))
    result = recover(dict(request, apply=True, reason="fix copy", preview=preview["preview"]))
    assert (tree / "README.md").read_text() == "app\n"
    assert not (tree / "specs/product.md").exists()
    entry = result["history"][0]
    assert entry["operator"] and entry["reason"] == "fix copy"
    assert git(tree, "rev-parse", entry["snapshot"]).strip() == state["head"]
    undo = dict(delivery=folder.name, target=result["snapshot"])
    recover(dict(undo, apply=True, reason="undo", preview=recover(undo)["preview"]))
    assert (tree / "README.md").read_text() == "release\n"
    assert not git(tree, "status", "--porcelain")


def test_collision_lock_and_integrity(delivery):
    folder, tree, state = delivery
    request = dict(delivery=folder.name, target=state["base"])
    (tree / "specs").mkdir(exist_ok=True)
    untracked = tree / "specs/product.md"
    untracked.write_text("keep")
    assert recover(request)["collisions"] == ["specs/product.md"]
    with pytest.raises(ValueError, match="untracked"):
        recover(dict(request, apply=True))
    assert untracked.read_text() == "keep"
    with (folder / "recovery.lock").open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        with pytest.raises(ValueError, match="in progress"):
            recover(request)
    state["checkpoint_trees"][state["base"]] = "0"*40
    state["checkpoint_trees"]["1"*40] = "2"*40
    (folder / "progress.json").write_text(json.dumps(state))
    with pytest.raises(ValueError, match="mismatch"):
        recover(request)
    with pytest.raises(ValueError, match="Fetch its branch"):
        recover(dict(request, target="1"*40))


def test_changed_worktree_cannot_use_old_preview(delivery):
    folder, tree, state = delivery
    request = dict(delivery=folder.name, target=state["base"])
    preview = recover(request)
    (tree / "README.md").write_text("manual edits\n")
    with pytest.raises(ValueError, match="tracked edits"):
        recover(dict(request, apply=True, reason="test", preview=preview["preview"]))
    assert (tree / "README.md").read_text() == "manual edits\n"
    assert not (folder / "recovery.json").exists()
