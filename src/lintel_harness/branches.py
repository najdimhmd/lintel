"""Resolve and pin delivery bases without switching the user's checkout."""

import os
import re
import subprocess
from functools import lru_cache
from pathlib import Path

from .project import GIT_SAFE, ProjectError, _git_dirs, git


@lru_cache(maxsize=4096)
def counts(root, base, other):
    if base == other:
        return 0, 0
    result = git(root, "rev-list", "--left-right", "--count", base+"..."+other)
    return tuple(map(int, result.stdout.split()))


def _catalog(root):
    head = git(root, "rev-parse", "--verify", "HEAD").stdout.strip()
    current = git(root, "symbolic-ref", "-q", "HEAD", check=False).stdout.strip()
    fmt = ("%00".join("%("+key+")" for key in (
        "refname", "objecttype", "objectname", "subject", "upstream", "worktreepath",
        "symref", "*objecttype", "*objectname", "*subject")))
    refs = git(root, "for-each-ref", "--format="+fmt, "refs/heads", "refs/remotes",
               "refs/tags", "refs/pull").stdout.split("\n")
    default, rows, prs = "", [], {}
    associations = {}
    config = git(root, "config", "--get-regexp", r"^branch\..*\.github-pr-owner-number$",
                 check=False)
    for line in config.stdout.splitlines():
        match = re.fullmatch(r"branch\.(.+)\.github-pr-owner-number .+#(\d+)", line)
        if match:
            associations[match[1]] = match[2]
    for line in refs:
        if not line:
            continue
        ref, kind, oid, subject, upstream, path, link, peeled, commit, title = line.split("\0")
        if link:
            if ref == "refs/remotes/origin/HEAD" or (
                    not default and ref.startswith("refs/remotes/") and ref.endswith("/HEAD")):
                default = link
            continue
        if match := re.fullmatch(r"refs/pull/(\d+)/head", ref):
            prs.setdefault(oid, []).append(match[1])
            continue
        if ref.startswith("refs/tags/"):
            if kind != "tag" or peeled != "commit":
                continue
            oid, subject = commit, title
        elif kind != "commit":
            continue
        group, name = ref.split("/", 2)[1:]
        rows.append(dict(ref=ref, name=name, group=group, oid=oid, subject=subject,
                         upstream=upstream, checkout=path if ref != current else ""))
    if not current:
        subject = git(root, "log", "-1", "--format=%s", head).stdout.strip()
        rows.insert(0, dict(ref="HEAD", name="Detached HEAD", group="heads", oid=head,
                            subject=subject, upstream="", checkout=""))
    mapping = {r["ref"]: r for r in rows}
    for row in rows:
        comparison = mapping.get(row["upstream"]) or mapping.get(default)
        row["against"] = comparison["name"] if comparison else "HEAD"
        row["ahead"], row["behind"] = counts(root, row["oid"],
                                             comparison["oid"] if comparison else head)
        row["prs"] = prs.get(row["oid"], []) + re.findall(
            r"(?:#|(?:^|/)pr[-/])(\d+)\b", row["subject"]+" "+row["name"], re.I)
        if row["group"] == "heads" and row["name"] in associations:
            row["prs"].append(associations[row["name"]])
        if default in mapping:
            ahead, behind = counts(root, row["oid"], mapping[default]["oid"])
            row["diverged"] = bool(ahead and behind)
    return dict(rows=rows, current=current or "HEAD", detached=not current, head=head,
                repository=str(_git_dirs(root)[1]), default=default.removeprefix("refs/remotes/"))


def catalog(workspace, body):
    try:
        root = Path(workspace)
        if "create" in body:
            name = body["create"]
            if (not isinstance(name, str) or name.startswith("-") or not name
                    or git(root, "check-ref-format", "refs/heads/"+name, check=False).returncode):
                raise ValueError("Enter a valid new branch name.")
            head = git(root, "rev-parse", "HEAD").stdout.strip()
            if head != body.get("head") or not git(
                    root, "symbolic-ref", "-q", "HEAD", check=False).returncode:
                raise ValueError("Checkout changed. Reopen the base picker.")
            git(root, "switch", "-c", name, head)
        return _catalog(root)
    except ProjectError as error:
        raise ValueError(f"Cannot read delivery branches: {error}") from error


def validate(root, ref, oid):
    """Recheck both the saved local tip and the server's tracking tip at dispatch."""
    if not isinstance(ref, str) or not isinstance(oid, str):
        raise ValueError("Choose a delivery base.")
    row = next((r for r in catalog(root, {})["rows"] if r["ref"] == ref), None)
    if not row or row["oid"] != oid:
        raise ValueError("Base changed or disappeared. Refresh branches and select it again.")
    tracking = ref if row["group"] == "remotes" else row["upstream"]
    if tracking.startswith("refs/remotes/"):
        remote, _, branch = tracking.removeprefix("refs/remotes/").partition("/")
        cached = git(root, "rev-parse", "--verify", tracking, check=False)
        if cached.returncode or not branch or remote.startswith("-"):
            raise ValueError("Missing tracking reference. Fetch and refresh branches.")
        try:
            result = subprocess.run(
                ["git", *GIT_SAFE, "ls-remote", "--refs", "--", remote, "refs/heads/"+branch],
                cwd=root, capture_output=True, text=True, timeout=12,
                env={**os.environ, "GIT_TERMINAL_PROMPT": "0",
                     "GIT_SSH_COMMAND": "ssh -oBatchMode=yes",
                     "GIT_ALLOW_PROTOCOL": "https:ssh:file"})
        except subprocess.TimeoutExpired:
            raise ValueError("Remote check timed out. Check your connection and retry.") from None
        if result.returncode:
            raise ValueError("Cannot verify the remote. Check access and retry.")
        if not result.stdout.startswith(cached.stdout.strip()+"\t"):
            raise ValueError("Stale tracking reference. Fetch the remote and refresh branches.")
    return oid
