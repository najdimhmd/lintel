import json
from pathlib import Path

import pytest

from lintel_harness.cli import main
from lintel_harness.watch.studio import Studio
from test_project import SOLO, git, plan, repo  # noqa: F401


def test_restore_and_handoff(tmp_path, repo, capsys):  # noqa: F811
    source = plan(tmp_path, SOLO)
    folder = tmp_path / "run"
    folder.mkdir()
    commit = git(repo, "rev-parse", "HEAD").strip()
    state = {"workspace": str(repo), "plan": str(source), "name": "demo", "spent_usd": 0,
             "milestones": {"early": {"status": "passed", "commit": commit}}}
    (folder / "state.json").write_text(json.dumps(state))
    (repo / "README.md").write_text("unsaved")
    target = tmp_path / "recovered"
    args = ["checkpoints", str(folder), "--restore"]
    assert main([*args, "missing", str(target)]) == 2
    assert main([*args, "early", str(target)]) == 0
    assert (target / "README.md").read_text() == "app\n"
    assert (repo / "README.md").read_text() == "unsaved"
    assert main(["handoff", str(folder), "--provider", "openai", "--model", "test",
                 "--dry-run"]) == 0
    assert "prompt for the next milestone" in capsys.readouterr().out


def test_folder_memory(tmp_path):
    studio = Studio(tmp_path / "projects")
    a, b = [studio.create({"workspace": str(tmp_path)}) for _ in range(2)]
    studio.memory(a["id"], {"text": "Prefer SQLite", "previous": ""})
    assert studio.memory(b["id"]) == "Prefer SQLite"
    with pytest.raises(ValueError):
        studio.memory(b["id"], {"text": "stale", "previous": ""})
    options = studio.options({"execution": "local"})
    message = {"id": "example", "text": "Design a table", "options": options, "attachments": []}
    args, _ = studio.command(b, message)
    task = Path(args[args.index("--task-file") + 1])
    assert "Prefer SQLite" in task.read_text()
    studio.memory(b["id"], {"text": "", "previous": "Prefer SQLite"})
    assert not studio.memory(a["id"])
