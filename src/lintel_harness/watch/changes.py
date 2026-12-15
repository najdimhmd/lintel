"""Structured working-tree changes, with bounded per-file previews."""
import hashlib
import os
import re
import stat
import subprocess
import tempfile
from pathlib import Path

from ..project import GIT_SAFE, ProjectError, git

GENERATED = re.compile(
    r"(^|/)(dist|generated|build|vendor|node_modules|__generated__)/"
    r"|\.(min\.(js|css)|map|generated\.\w+|lock)$|(^|/)(package-lock\.json|pnpm-lock\.yaml)$"
    r"|^src/lintel_harness/watch/static/app\.js$", re.I)
SENSITIVE = re.compile(
    r"(^|[/_.-])(auth|security|permissions?|billing|payments?|migration[s]?|secrets?|"
    r"deploy|credentials|\.github)([/_.-]|$)", re.I)


def _owners(base, session):
    from .studio import read_json

    owners = {}
    root = Path(session["workspace"])
    ids = dict.fromkeys(m.get("project_id") for m in session["messages"])
    for pid in ids:
        if not pid or not re.fullmatch(r"[\w.-]+", pid) or pid in (".", ".."):
            continue
        folder = base / pid
        state = read_json(folder / "state.json")
        if state.get("workspace") != str(root):
            continue
        for mid, row in state.get("milestones", {}).items():
            commit = row.get("commit")
            if commit and re.fullmatch(r"[a-f0-9]{40}(?:[a-f0-9]{24})?", commit):
                names = git(root, "diff-tree", "--root", "--no-commit-id", "--name-only",
                            "-r", "-z", commit, "--", check=False).stdout
                for name in names.split("\0"):
                    if name:
                        owners.setdefault(name, set()).add(mid)
            for attempt in [*row.get("attempts", []), row.get("running") or {}]:
                if not attempt.get("run_dir"):
                    continue
                result = (Path(attempt["run_dir"]) / "result.json").resolve()
                if result.is_relative_to(folder.resolve()):
                    for name in read_json(result).get("changed_files", []):
                        owners.setdefault(name, set()).add(mid)
    return owners


def _blob(root, name, algorithm):
    path = root / name
    if not path.parent.resolve().is_relative_to(root.resolve()):
        raise ValueError("Changed path leaves the workspace.")
    try:
        mode = path.lstat().st_mode
    except (FileNotFoundError, NotADirectoryError):
        return None, 0, False
    digest = hashlib.new(algorithm)
    if stat.S_ISLNK(mode):
        data = os.fsencode(os.readlink(path))
        digest.update(f"blob {len(data)}\0".encode()+data)
        return digest.hexdigest(), 1, False
    if not stat.S_ISREG(mode):
        return None, 0, True
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
        digest.update(f"blob {os.fstat(f.fileno()).st_size}\0".encode())
        lines, binary, tail = 0, False, b""
        while chunk := f.read(131072):
            digest.update(chunk)
            binary |= b"\0" in chunk
            lines += chunk.count(b"\n")
            tail = chunk[-1:]
    return digest.hexdigest(), lines+int(bool(tail and tail != b"\n")), binary


def _patch(root, head, row):
    args = ["git", *GIT_SAFE, "diff", "--no-ext-diff", "--no-textconv", "--no-color"]
    if row["untracked"]:
        args += ["--no-index", "--", os.devnull, row["path"]]
    else:
        args += ["--find-renames", head, "--", *filter(None, [row["origin"], row["path"]])]
    with tempfile.TemporaryFile() as output:
        result = subprocess.run(args, cwd=root, stdout=output, stderr=subprocess.PIPE,
                                env={**os.environ, "GIT_LITERAL_PATHSPECS": "1"}, timeout=15)
        if result.returncode and not (row["untracked"] and result.returncode == 1):
            raise ValueError(result.stderr[:500].decode(errors="replace"))
        output.seek(0)
        data = output.read(300001)
    return data[:300000].decode(errors="replace")+("\n[display truncated]" if len(data)>300000
                                                 else "")


def inspect(base, session, selected=None):
    root = Path(session["workspace"])
    try:
        head = git(root, "rev-parse", "--verify", "HEAD", check=False)
        revision = head.stdout.strip() if not head.returncode else git(
            root, "hash-object", "-t", "tree", "--stdin", stdin="").stdout.strip()
        stats = git(root, "diff", "--no-ext-diff", "--no-textconv", "--find-renames",
                    "--numstat", "-z", revision, "--", binary=True).stdout
        parts = iter(stats.decode().split("\0"))
        entries = []
        for part in parts:
            if not part:
                continue
            added, removed, name = part.split("\t", 2)
            origin = None
            if not name:
                origin, name = next(parts), next(parts)
            entries.append((name, origin, added, removed))
        others = git(root, "ls-files", "--others", "--exclude-standard", "-z",
                     binary=True).stdout.decode()
        entries.extend((name, None, None, None) for name in others.split("\0") if name)
        owners = _owners(base, session) if selected is None else {}
        rows = []
        for name, origin, added, removed in entries:
            if selected is not None and selected != name:
                continue
            blob, lines, binary = _blob(root, name, "sha256" if len(revision) == 64 else "sha1")
            untracked = added is None
            plus = (0 if binary else lines) if untracked else int(added) if added != "-" else 0
            minus = int(removed) if removed and removed != "-" else 0
            generated = bool(GENERATED.search(name))
            risk = ("High" if SENSITIVE.search(name) or plus+minus >= 400 or not blob else
                    "Low" if generated or plus+minus < 20 else "Medium")
            review = blob or "absent:"+revision
            if blob:
                mode = (root / name).lstat().st_mode
                if stat.S_ISLNK(mode):
                    review = "link:"+blob
                elif mode & stat.S_IXUSR:
                    review = "executable:"+blob
            row = dict(path=name, origin=origin, added=plus, removed=minus, blob=blob,
                       review=review, generated=generated, risk=risk,
                       binary=binary or added == "-", untracked=untracked,
                       owners=sorted(owners.get(name, set()) | owners.get(origin, set())))
            if selected is not None:
                return dict(text=_patch(root, revision, row), review=row["review"])
            rows.append(row)
        if selected is not None:
            raise ValueError("File changed. Refresh Changes.")
        return dict(files=rows, head=revision, workspace=str(root))
    except (ProjectError, OSError, subprocess.TimeoutExpired) as exc:
        raise ValueError(f"Cannot inspect working tree: {exc}") from exc
