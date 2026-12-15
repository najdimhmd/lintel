"""Preview and reverse changes to an integrated delivery without rewriting its history."""

import fcntl
import getpass
import hashlib
import json
import os
import re
import tempfile
import time
import uuid
from pathlib import Path

from .delivery_ops import folders, outcome
from .project import ProjectError, _git_dirs, _git_fingerprint, git, redact


def tree_hash(root, commit):
    if isinstance(commit, str) and re.fullmatch(r"[a-f0-9]{40}(?:[a-f0-9]{24})?", commit):
        result = git(root, "rev-parse", "--verify", commit+"^{tree}", check=False)
        if not result.returncode:
            return result.stdout.strip()
    raise ValueError(f"Checkpoint commit {commit} is missing. Fetch its branch or recover "
                     "the object from the original repository backup, then preview again.")


def record(root, state):
    hashes = state.setdefault("checkpoint_trees", {})
    for key in ("base", "head"):
        commit = state.get(key)
        if commit and commit not in hashes:
            hashes[commit] = tree_hash(root, commit)


def _paths(tree, *args):
    raw = git(tree, *args, binary=True).stdout
    return [name.decode() for name in raw.split(b"\0") if name]


def _checkouts(folder, state, known):
    lineage = []
    while folder.name not in lineage:
        lineage.append(folder.name)
        parent = known.get(Path(state.get("resumed_from") or "").name)
        if not parent or str(parent.resolve()) != state.get("resumed_from"):
            break
        folder = parent
        state = json.loads((folder / "progress.json").read_text())
    return lineage


def _trial(tree, head, target, selected):
    with tempfile.TemporaryDirectory(prefix="lintel-preview-") as temp:
        trial = Path(temp) / "checkout"
        git(tree, "worktree", "add", "--detach", str(trial), head)
        try:
            git(trial, "restore", "--source="+target, "--staged", "--worktree", "--",
                selected or ".", env={"GIT_LITERAL_PATHSPECS": "1"})
            result = git(trial, "write-tree").stdout.strip()
            if git(trial, "diff", "--name-only").stdout:
                raise ValueError("Temporary checkout failed verification.")
            return result
        finally:
            git(tree, "worktree", "remove", "--force", str(trial))


def recover(body):
    known = {folder.name: folder for folder in folders()}
    folder = known.get(body.get("delivery"))
    if not folder or (folder / "progress.json").is_symlink():
        raise ValueError("Unknown delivery.")
    with os.fdopen(os.open(folder / "recovery.lock", os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW,
                           0o600), "r+") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("Another restore is in progress for this delivery.") from None
        try:
            return _locked(folder, known, body)
        except ProjectError as exc:
            raise ValueError(redact(str(exc))) from exc


def _locked(folder, known, body):
    state = json.loads((folder / "progress.json").read_text())
    if outcome(state) == "running":
        raise ValueError("Wait for delivery work to stop before recovery.")
    from .worktrees import location

    root, tree = Path(state["root"]), location(folder, state, "integrated")
    branch = "refs/heads/lintel/"+folder.name
    if (tree.is_symlink() or not (tree / ".git").is_file()
            or _git_dirs(tree)[1] != _git_dirs(root)[1]
            or git(tree, "symbolic-ref", "-q", "HEAD", check=False).stdout.strip() != branch
            or _git_fingerprint(root) != state.get("git_config")):
        raise ValueError("Restore requires the original worktree, branch and Git config.")
    audit = folder / "recovery.json"
    if audit.is_symlink():
        raise ValueError("Invalid recovery log.")
    history = json.loads(audit.read_text()) if audit.exists() else []
    hashes = dict(state.get("checkpoint_trees", {}))
    for item in history:
        hashes[item["before"]] = item["tree"]
    if not hashes:
        raise ValueError("This older delivery has no recorded tree hashes. Resume it to record "
                         "verified checkpoints before restoring.")
    head = git(tree, "rev-parse", "HEAD").stdout.strip()
    choices = list(reversed(hashes))
    current_tree = tree_hash(tree, head)
    target = body.get("target") or next((c for c in choices if hashes[c] != current_tree),
                                        choices[0])
    if target not in hashes:
        raise ValueError("Choose a recorded checkpoint.")
    if tree_hash(tree, target) != hashes[target]:
        raise ValueError("Recorded tree hash mismatch. Restore stopped.")
    if git(tree, "status", "--porcelain", "--untracked-files=no").stdout:
        raise ValueError("Commit or stash tracked edits in the integrated worktree first.")
    diff = _paths(tree, "diff", "--name-status", "--no-renames", "-z", head, target, "--")
    actions = {name: {"A": "Add", "D": "Remove"}.get(status, "Replace")
               for status, name in zip(diff[::2], diff[1::2], strict=True)}
    paths = list(actions)
    selected = body.get("path") or ""
    if selected and selected not in paths:
        raise ValueError("Selected file changed. Preview again.")
    changes = [selected] if selected else paths
    untracked = _paths(tree, "ls-files", "--others", "-z")
    collisions = [name for name in untracked if any(
        name == p or name.startswith(p+"/") or p.startswith(name+"/") for p in changes)]
    view = dict(head=head, target=target, choices=choices, paths=paths, actions=actions,
                collisions=collisions,
                lineage=_checkouts(folder, state, known), history=history, tree=hashes[target])
    if not changes or collisions:
        if body.get("apply"):
            raise ValueError("Nothing to restore or an untracked path would be replaced.")
        return view
    result = _trial(tree, head, target, selected)
    if selected and _paths(tree, "diff", "--name-only", "--no-renames", "-z",
                           head, result, "--") != [selected]:
        raise ValueError("This file requires a directory change. Preview the full checkpoint.")
    if not selected and result != hashes[target]:
        raise ValueError("Dry-run tree does not match the checkpoint.")
    stamp = hashlib.sha256(json.dumps([folder.name, head, target, selected, result]).encode())
    view["preview"] = stamp.hexdigest()
    if body.get("apply") is not True:
        return view
    reason = body.get("reason")
    if not isinstance(reason, str) or not 0 < len(reason.strip()) <= 500:
        raise ValueError("Enter a rollback reason (1–500 characters).")
    if body.get("preview") != view["preview"]:
        raise ValueError("Delivery changed. Preview again before restoring.")
    ref = "refs/lintel/safety/"+uuid.uuid4().hex
    git(tree, "update-ref", ref, head)
    entry = dict(before=head, tree=current_tree, target=target, path=selected,
                 operator=getpass.getuser(), reason=redact(reason.strip()), time=time.time(),
                 snapshot=ref, status="pending")
    history.append(entry)

    def save():
        with tempfile.NamedTemporaryFile(dir=folder, mode="w", delete=False) as out:
            json.dump(history, out)
            out.flush()
            os.fsync(out.fileno())
        os.replace(out.name, audit)

    save()
    try:
        commit = git(tree, "commit-tree", result, "-p", head, "-m",
                     f"Restore {target[:12]}: {entry['reason']}").stdout.strip()
        if git(tree, "rev-parse", "HEAD").stdout.strip() != head:
            raise ValueError("Branch changed during restore.")
        git(tree, "read-tree", "-m", "-u", head, commit)
        try:
            git(tree, "update-ref", branch, commit, head)
        except ProjectError:
            git(tree, "read-tree", "-m", "-u", commit, head)
            raise
        entry.update(status="restored", after=commit)
    finally:
        if entry["status"] == "pending":
            entry["status"] = "failed"
        save()
    return dict(restored=commit, snapshot=head, history=history)
