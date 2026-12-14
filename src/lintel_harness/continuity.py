"""Resume with another model or recover a milestone into a fresh checkout."""
import argparse
import json
import re
import secrets
import sys
from pathlib import Path


def continuity(a: argparse.Namespace) -> int:
    from .cli import main
    from .project import ProjectError, git

    try:
        folder = a.folder.resolve()
        state = json.loads((folder / "state.json").read_text())
        ws = Path(state["workspace"]).resolve()
        if a.cmd == "handoff":
            args = ["project", state["plan"], "-w", str(ws), "--out", str(folder),
                    "--provider", a.provider, "--model", a.model, "--approval", "interactive"]
            if a.budget:
                args.extend(["--session-max-cost", str(a.budget)])
            if a.dry_run:
                args.append("--dry-run")
            return main(args)

        checkpoints = {mid: rec["commit"] for mid, rec in state["milestones"].items()
                       if rec.get("status") == "passed" and rec.get("commit")}
        if not a.restore:
            for mid, commit in checkpoints.items():
                print(f"{mid}\t{commit}")
            if not checkpoints:
                print("No passed milestones yet.")
            return 0
        mid, location = a.restore
        commit = checkpoints.get(mid, "")
        if not re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", commit):
            raise ValueError("choose a passed milestone with a recorded commit")
        if state.get("git_held"):
            raise ValueError("resolve the project's Git configuration pause first")
        target = Path(location).expanduser().resolve()
        root = Path(git(ws, "rev-parse", "--show-toplevel").stdout.strip()).resolve()
        if target.exists() or target.is_relative_to(root) or target.is_relative_to(folder):
            raise ValueError("choose a new folder outside the repository and build state")
        branch = "lintel/restore-" + secrets.token_hex(5)
        git(root, "worktree", "add", "-b", branch, str(target), commit)
        print(f"Restored {mid} at {commit[:8]} on {branch} in {target}")
        return 0
    except (OSError, ValueError, KeyError, TypeError, ProjectError) as exc:
        print(f"{a.cmd}: {exc}", file=sys.stderr)
        return 2
