"""Manage only registered delivery checkouts; preserve history and all Git refs."""

import fcntl
import hashlib
import json
import os
import re
import subprocess
import time
from pathlib import Path

from .delivery_ops import folders, outcome
from .project import ProjectError, _git_dirs, _git_fingerprint, git
from .shipping_github import github


def location(folder, state, name):
    return Path(state.get("locations", {}).get(name, folder / name))


def _names(folder, state):
    names = state.get("checkouts")
    if names is None:
        names = ["integrated", *("task-"+key for key in state["built"])]
        names += [p.name for p in folder.glob("task-*") if p.is_dir()]
        if (folder / "baseline").is_dir():
            names.append("baseline")
    return [n for n in dict.fromkeys(names)
            if re.fullmatch(r"integrated|baseline|task-[a-z][a-z0-9-]{0,47}", n)]


def _usage(path):
    size, last = 0, path.stat().st_mtime
    for parent, _, files in os.walk(path):
        for name in files:
            st = (Path(parent) / name).lstat()
            last = max(last, st.st_mtime)
            if st.st_nlink == 1:
                size += st.st_blocks * 512
    return size, last


def _dependencies(folder, state, rows):
    by_commit = {}
    for other in folders():
        file = other / "progress.json"
        if file.is_symlink():
            continue
        try:
            saved = state if other == folder else json.loads(file.read_text())
            if saved["root"] != state["root"]:
                continue
            commits = {saved["base"], saved["head"], *saved["built"].values(),
                       *saved.get("checkpoint_trees", {})}
            for oid in commits:
                by_commit.setdefault(oid, []).append(other.name)
        except (OSError, ValueError, KeyError, TypeError):
            continue
    for row in rows:
        row["needed_by"] = by_commit.get(row["checkpoint"], [])


def _inspect(folder, state, name, days, merged):
    root, path = Path(state["root"]), location(folder, state, name)
    pinned = name in state.get("pins", [])
    checkpoint = state["built"].get(name.removeprefix("task-")) if name.startswith("task-") else (
        state["head"] if name == "integrated" else state["base"])
    row = dict(name=name, path=str(path), pinned=pinned, bytes=0, eligible=False,
               checkpoint=checkpoint, last=(folder / "progress.json").stat().st_mtime,
               managed=False, abandoned=False)
    if not path.exists():
        return dict(row, reason="Removed" if name in state.get("removed", []) else "Missing")
    if path.is_symlink() or not (path / ".git").is_file() or (path / ".git").is_symlink():
        return dict(row, reason="Unrecognized checkout")
    if not root.is_dir():
        return dict(row, reason="Repository moved")
    try:
        gd, common = _git_dirs(path)
        expected = "refs/heads/lintel/"+folder.name+("-"+name if name.startswith("task-") else "")
        ref = git(path, "symbolic-ref", "-q", "HEAD", check=False).stdout.strip()
        if (common != _git_dirs(root)[1] or gd.parent != common / "worktrees"
                or Path((gd / "gitdir").read_text().strip()).resolve() != (path / ".git").resolve()
                or ref != ("" if name == "baseline" else expected)):
            return dict(row, reason="Checkout identity changed")
        row["managed"] = True
        row["branch"] = ref.removeprefix("refs/heads/")
        row["head"] = git(path, "rev-parse", "HEAD").stdout.strip()
        dirty = git(path, "status", "--porcelain", "--ignored", "--untracked-files=all",
                    "--ignore-submodules=none", binary=True).stdout
        row["bytes"], row["last"] = _usage(path)
    except (OSError, ProjectError):
        return dict(row, reason="Checkout metadata needs repair", managed=False)
    age = (time.time()-row["last"])/86400
    inactive = outcome(state) in ("verified", "stopped")
    row["abandoned"] = inactive and age >= days and not pinned and name != "integrated"
    if pinned:
        reason = "Pinned for investigation"
    elif dirty:
        reason = "Uncommitted, untracked or ignored files"
    elif (gd / "locked").exists():
        reason = "Git worktree lock"
    elif not state["finished"]:
        reason = "Unfinished delivery · retained for resume"
    elif name == "integrated":
        reason = "Integrated checkpoint · retained for recovery"
    elif row["head"] != checkpoint:
        reason = "Checkout differs from checkpoint"
    elif merged is False:
        reason = "PR merge not confirmed"
    elif age < days:
        reason = "Within retention period"
    else:
        reason = "Eligible"
        row["eligible"] = True
    return dict(row, reason=reason)


def _repair(folder, state, destination):
    old = Path(state["root"])
    root = Path(destination).expanduser().resolve()
    if (not destination or old.exists() or not (root / ".git").is_dir()
            or _git_fingerprint(root, previous_root=old) != state["git_config"]):
        raise ValueError("Select the moved original repository with unchanged Git settings.")
    paths = []
    for name in _names(folder, state):
        tree = location(folder, state, name)
        if not tree.exists():
            continue
        marker = tree / ".git"
        if tree.is_symlink() or marker.is_symlink() or not marker.is_file():
            raise ValueError("Cannot verify checkout metadata.")
        gd = Path(marker.read_text().strip().removeprefix("gitdir: "))
        if gd.parent not in (old / ".git/worktrees", root / ".git/worktrees"):
            raise ValueError("Checkout belongs to another repository.")
        backlink = root / ".git/worktrees" / gd.name / "gitdir"
        if Path(backlink.read_text().strip()).resolve() != marker.resolve():
            raise ValueError("Repository does not own this checkout.")
        paths.append(str(tree))
    if not paths:
        raise ValueError("No surviving linked checkouts to repair.")
    git(root, "worktree", "repair", *paths)
    state.update(root=str(root), git_config=_git_fingerprint(root))


def manage(body):
    folder = next((f for f in folders() if f.name == body.get("delivery")), None)
    if not folder or (folder / "progress.json").is_symlink():
        raise ValueError("Unknown delivery.")
    with os.fdopen(os.open(folder / "recovery.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW,
                           0o600), "r+") as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return _manage(folder, body)
        except BlockingIOError:
            raise ValueError("Delivery maintenance already in progress.") from None
        except (ProjectError, subprocess.TimeoutExpired) as exc:
            raise ValueError(str(exc)) from exc


def _manage(folder, body):
    from .shipping import _write

    progress = folder / "progress.json"
    state = json.loads(progress.read_text())
    root = Path(state["root"])
    action, days = body.get("action", "preview"), body.get("days", 30)
    if type(days) is not int or not 0 <= days <= 3650:
        raise ValueError("Choose a retention period from 0 to 3650 days.")
    if action != "preview" and outcome({**state, "finished": False, "paused": False}) == "running":
        raise ValueError("Stop delivery before maintenance.")
    receipt = folder / "publication.json"
    pr = json.loads(receipt.read_text()) if receipt.is_file() and not receipt.is_symlink() else {}
    merged = None if not pr else bool(pr.get("merged") and pr.get("head") == state["head"])
    if action == "verify":
        if not pr or not isinstance(pr.get("number"), int):
            raise ValueError("No published PR.")
        info = json.loads(github(root, "pr", "view", str(pr["number"]), "--json",
                                 "state,headRefOid,url"))
        if (info["state"] != "MERGED" or info["url"] != pr["url"]
                or info["headRefOid"] != pr["head"] or pr["head"] != state["head"]):
            raise ValueError("No matching merged PR for this checkpoint.")
        _write(receipt, {**pr, "merged": True})
        merged = True
    if action == "repair":
        _repair(folder, state, body.get("destination", ""))
        _write(progress, state)
        root = Path(state["root"])
    names = _names(folder, state)
    rows = [_inspect(folder, state, n, days, merged) for n in names]
    eligible = [r for r in rows if r["eligible"]]
    stamp = hashlib.sha256(json.dumps([folder.name, days, eligible], sort_keys=True).encode())
    if action in ("pin", "move", "cleanup"):
        name = body.get("name")
        row = next((r for r in rows if r["name"] == name), None)
        if action == "pin" and row:
            pins = set(state.get("pins", []))
            if body.get("pinned") is True:
                pins.add(name)
            else:
                pins.discard(name)
            state["pins"] = sorted(pins)
        elif not root.is_dir() or _git_fingerprint(root) != state["git_config"]:
            raise ValueError("Repository moved or Git settings changed.")
        elif action == "move" and row and row["managed"]:
            target = Path(body.get("destination", "")).expanduser()
            if (not target.is_absolute() or target.exists() or target.is_symlink()
                    or not target.parent.is_dir() or target.resolve().is_relative_to(root)):
                raise ValueError("Choose an unused absolute path outside the repository.")
            git(root, "worktree", "move", row["path"], str(target.resolve()))
            state.setdefault("locations", {})[name] = str(target.resolve())
        elif action == "cleanup":
            if not eligible or body.get("preview") != stamp.hexdigest():
                raise ValueError("Retention preview changed. Preview again.")
            for item in eligible:
                git(root, "worktree", "remove", item["path"])
                state.setdefault("removed", []).append(item["name"])
                _write(progress, state)
        else:
            raise ValueError("Choose a managed checkout.")
        _write(progress, state)
        return _manage(folder, {"days": days})
    _dependencies(folder, state, rows)
    return dict(rows=rows, preview=stamp.hexdigest(), merged=merged, moved=not root.is_dir(),
                reclaimable=sum(item["bytes"] for item in eligible))
