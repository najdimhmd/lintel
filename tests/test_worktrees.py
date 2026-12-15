import json
import shutil

import pytest

from lintel_harness import worktrees
from lintel_harness.delivery_ops import report
from lintel_harness.project import _git_fingerprint
from lintel_harness.worktrees import manage
from test_project import git, repo  # noqa: F401


def create(root, base):
    folder = base / "lintel/deliveries/ship-demo"
    folder.mkdir(parents=True)
    tip = git(root, "rev-parse", "HEAD").strip()
    names = ["integrated", "task-cart", "task-tax", "task-docs"]
    for name in names:
        branch = "lintel/ship-demo"+("-"+name if name != "integrated" else "")
        git(root, "worktree", "add", "-b", branch, str(folder/name), tip)
    state = dict(root=str(root), base=tip, head=tip, finished=True, verified_waves=1,
                 git_config=_git_fingerprint(root), checkouts=names,
                 built={n[5:]: tip for n in names[1:]}, merged=[n[5:] for n in names[1:]])
    (folder/"progress.json").write_text(json.dumps(state))
    (folder/"plan.json").write_text(json.dumps([
        dict(id=k, task=k, depends=[], complexity="simple") for k in state["built"]]))
    return folder


def test_retention_rechecks_changes_and_preserves_history(repo, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    folder = create(repo, tmp_path)
    request = dict(delivery=folder.name, days=0)
    assert not manage(dict(request, days=30))["reclaimable"]
    preview = manage(request)
    assert preview["rows"][1]["needed_by"] == [folder.name]
    assert len([r for r in preview["rows"] if r["eligible"]]) == 3
    assert preview["reclaimable"] > 0
    (folder/"task-tax"/"README.md").write_text("mine")
    with pytest.raises(ValueError, match="preview changed"):
        manage(dict(request, action="cleanup", preview=preview["preview"]))
    pinned = manage(dict(request, action="pin", name="task-cart", pinned=True))
    assert [r["name"] for r in pinned["rows"] if r["eligible"]] == ["task-docs"]
    manage(dict(request, action="cleanup", preview=pinned["preview"]))
    assert (folder/"task-tax"/"README.md").read_text() == "mine"
    assert (folder/"task-cart").exists() and not (folder/"task-docs").exists()
    assert git(repo, "rev-parse", "lintel/ship-demo-task-docs").strip()
    assert report(folder, json.loads((folder/"progress.json").read_text()))["passed"] == 3


def test_move_repair_and_missing(repo, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    folder = create(repo, tmp_path)
    request = dict(delivery=folder.name, days=0)
    moved = tmp_path/"investigation"
    result = manage(dict(request, action="move", name="integrated", destination=str(moved)))
    assert result["rows"][0]["path"] == str(moved)
    shutil.rmtree(folder/"task-docs")
    new = repo.rename(tmp_path/"relocated")
    assert manage(request)["moved"]
    repaired = manage(dict(request, action="repair", destination=str(new)))
    assert repaired["rows"][-1]["reason"] == "Missing"
    assert repaired["rows"][0]["managed"]
    assert not git(moved, "status", "--porcelain")


def test_remote_confirmation_requires_exact_head(repo, tmp_path, monkeypatch):  # noqa: F811
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    folder = create(repo, tmp_path)
    tip = git(repo, "rev-parse", "HEAD").strip()
    receipt = dict(head=tip, number=7, url="https://github.com/example/app/pull/7", merged=False)
    (folder/"publication.json").write_text(json.dumps(receipt))
    request = dict(delivery=folder.name, days=0)
    assert not manage(request)["reclaimable"]
    response = dict(state="MERGED", url=receipt["url"], headRefOid="0"*40)
    monkeypatch.setattr(worktrees, "github", lambda *_: json.dumps(response))
    with pytest.raises(ValueError, match="matching merged"):
        manage(dict(request, action="verify"))
    response["headRefOid"] = tip
    assert manage(dict(request, action="verify"))["reclaimable"] > 0
