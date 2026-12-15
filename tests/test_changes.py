import json

from lintel_harness.watch.changes import inspect
from test_project import git, repo  # noqa: F401


def populate(root, base):
    (root/"src").mkdir()
    (root/"src/auth.py").write_text("old\n")
    git(root, "add", ".")
    git(root, "commit", "-qm", "initial")
    pid = "workspace-demo"
    (base/pid).mkdir()
    state = dict(workspace=str(root), milestones={"login": {
        "commit": git(root, "rev-parse", "HEAD").strip()}})
    (base/pid/"state.json").write_text(json.dumps(state))
    git(root, "mv", "README.md", "src/Guide book.md")
    (root/"src/auth.py").write_text("new\nsecond\n")
    (root/"bundle.min.js").write_text("generated")
    (root/"notes").write_text("notes\n")
    return dict(workspace=str(root), messages=[dict(project_id=pid)])


def test_diff_navigation(repo, tmp_path):  # noqa: F811
    session = populate(repo, tmp_path)
    rows = {r["path"]: r for r in inspect(tmp_path, session)["files"]}
    assert rows["src/Guide book.md"]["origin"] == "README.md"
    assert rows["bundle.min.js"]["generated"]
    assert "+notes" in inspect(tmp_path, session, "notes")["text"]
    auth = rows["src/auth.py"]
    assert auth["owners"] == ["login"] and auth["risk"] == "High"
    assert (auth["added"], auth["removed"]) == (2, 1)
    assert auth["review"] == git(repo, "hash-object", "src/auth.py").strip()
    (repo/"src/auth.py").write_text("updated")
    assert inspect(tmp_path, session, "src/auth.py")["review"] != auth["review"]
