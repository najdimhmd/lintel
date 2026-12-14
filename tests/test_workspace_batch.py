from pathlib import Path

import pytest

from lintel_harness.watch.studio import Studio
from test_project import SOLO, git, repo  # noqa: F401


def test_workspace_batch(tmp_path, repo, monkeypatch):  # noqa: F811
    studio = Studio(tmp_path / "projects")
    sid = studio.create({"workspace": str(repo)})["id"]
    monkeypatch.setattr(studio, "start", lambda sid: None)
    (repo / "plans").mkdir()
    for name in ("a", "b"):
        (repo / f"plans/{name}.toml").write_text(f'name = "{name}"\n' + SOLO)
    git(repo, "add", "plans")
    git(repo, "commit", "-qm", "plans")
    request = {"second": "plans/b.toml", "options": {
        "plan": "plans/a.toml", "budget": 1, "execution": "local", "mode": "project"}}
    path = repo / "plans/b.toml"
    before = path.read_text()
    path.write_text("changed")
    with pytest.raises(ValueError, match="Commit both"):
        studio.parallel(sid, request)
    path.write_text(before)
    result = studio.parallel(sid, request)
    assert len(set(result["sessions"])) == 2
    for i, child in enumerate(result["sessions"], 1):
        state = studio.session(child)
        tree = Path(state["workspace"])
        assert git(tree, "branch", "--show-current").strip() == f"lintel/{result['batch']}/{i}"
        message, = state["messages"]
        assert message["options"]["budget"] == 1
        assert Path(message["options"]["plan"]).is_relative_to(tree)
