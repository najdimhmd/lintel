import pytest

from lintel_harness.branches import catalog, validate
from test_project import git, repo  # noqa: F401


def test_catalog_and_stale_remote(repo, tmp_path):  # noqa: F811
    origin = tmp_path / "origin"
    git(repo, "clone", "--bare", str(repo), str(origin))
    git(repo, "remote", "add", "origin", str(origin))
    git(repo, "fetch", "origin")
    git(repo, "remote", "set-head", "origin", "work")
    git(repo, "branch", "--set-upstream-to=origin/work")
    git(repo, "tag", "-a", "release", "-m", "Release notes")
    git(repo, "tag", "light")
    git(repo, "worktree", "add", "-b", "busy", str(tmp_path/"busy"))
    git(repo, "commit", "--allow-empty", "-m", "Checkout (#123)")
    git(repo, "update-ref", "refs/pull/456/head", "HEAD")
    git(repo, "config", "branch.work.github-pr-owner-number", "org#project#789")
    data = catalog(repo, {})
    rows = {r["name"]: r for r in data["rows"]}
    assert rows["work"]["ahead"] == 1 and set(rows["work"]["prs"]) == {"123", "456", "789"}
    assert rows["busy"]["checkout"].endswith("/busy")
    assert rows["release"]["subject"] == "start" and "light" not in rows
    remote = rows["origin/work"]
    assert validate(repo, remote["ref"], remote["oid"]) == remote["oid"]
    git(tmp_path/"busy", "commit", "--allow-empty", "-m", "Remote change")
    git(tmp_path/"busy", "push", str(origin), "HEAD:work")
    git(repo, "update-ref", "refs/remotes/origin/work", remote["oid"])
    with pytest.raises(ValueError, match="Stale tracking"):
        validate(repo, "refs/heads/work", rows["work"]["oid"])
    git(repo, "fetch", "origin")
    work = next(r for r in catalog(repo, {})["rows"] if r["name"] == "work")
    assert work["diverged"] and work["behind"] == 1
    with pytest.raises(ValueError, match="Base changed"):
        validate(repo, remote["ref"], remote["oid"])


def test_detached_creation_pins_tip(repo):  # noqa: F811
    git(repo, "switch", "--detach")
    data = catalog(repo, {})
    assert data["detached"] and data["current"] == "HEAD"
    with pytest.raises(ValueError, match="Checkout changed"):
        catalog(repo, dict(create="release", head="bad"))
    created = catalog(repo, dict(create="release", head=data["head"]))
    assert created["current"] == "refs/heads/release" and not created["detached"]
    assert created["head"] == data["head"]
