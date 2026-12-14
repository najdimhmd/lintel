"""Run independent project builds from one pinned Git commit."""
import argparse
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from .onboard import NAME


def _home() -> Path:
    return Path(os.getenv("XDG_STATE_HOME", "~/.local/state")).expanduser() / "lintel"


def project_folder(workspace: Path, name: str) -> Path:
    key = hashlib.sha256(os.path.realpath(workspace).encode()).hexdigest()[:8]
    return _home() / "projects" / (re.sub(r"[^A-Za-z0-9._-]+", "-", name) + f"-{key}")


def _save(batch: Path, records: list[dict]) -> None:
    temp = batch / "queue.tmp"
    temp.write_text(json.dumps(records, indent=2))
    temp.replace(batch / "queue.json")


def morning(batch: Path) -> str:
    records = json.loads((batch / "queue.json").read_text())
    lines = [f"# Morning report · {batch.name}"]
    total = 0.0
    unknown = False
    for item in records:
        folder = Path(item["folder"])
        file = folder / "state.json"
        state = json.loads(file.read_text()) if file.is_file() else {}
        spent = state.get("spent_usd", 0)
        total += spent
        unknown |= bool(state.get("cost_unknown") or not state)
        steps = state.get("milestones", {})
        passed = [mid for mid, rec in steps.items() if rec.get("status") == "passed"]
        lines.extend(["", f"## {item['name']} · {item['status']}",
                      f"{item['branch']} · {len(passed)}/{item['count']} passed · "
                      f"${spent:.4f} recorded", f"Log: {item['tree']}.log"])
        for mid, rec in steps.items():
            if mid in passed:
                lines.append(f"- {mid} ({rec.get('commit', '')[:8]}): "
                             f"{(rec.get('summary') or '')[:400]}")
            elif rec.get("stopped_because"):
                lines.append(f"- {mid}: {rec['stopped_because']}")
        gate = state.get("final") or {}
        if gate:
            lines.append("Final checks: " + ("passed" if gate.get("passed") else
                         gate.get("stopped_because") or "not passed"))
        for image in sorted(folder.glob("**/preview/*")):
            if image.suffix.lower() in {".png", ".jpg", ".jpeg", ".webp"}:
                lines.append(f"![Preview]({image.absolute().as_uri()})")
        if item["status"] not in {"finished", "queued", "running"}:
            lines.append("Inspect before resuming: " + shlex.join(
                [NAME, "project", item["plan"], "-w", item["tree"]]))
    lines.insert(1, f"Recorded API-equivalent: ${total:.4f}" + (" (partial)" if unknown else ""))
    return "\n".join(lines) + "\n"


def cmd_report(a: argparse.Namespace) -> int:
    try:
        batch = a.batch
        if batch is None:
            latest = max((_home() / "worktrees").glob("batch-*/queue.json"),
                         key=lambda p: p.stat().st_mtime, default=None)
            if latest is None:
                raise ValueError("no batches yet")
            batch = latest.parent
        print(morning(batch), end="")
        return 0
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print(f"morning: {exc}", file=sys.stderr)
        return 2


def _build(plan: Path, tree: Path, options: list[str]) -> int:
    command = [sys.executable, "-m", "lintel_harness.cli", "project", str(plan), "-w", str(tree),
               *options]
    log = tree.with_suffix(".log")
    with log.open("xb") as output:
        return subprocess.run(command, stdin=subprocess.DEVNULL, stdout=output,
                              stderr=subprocess.STDOUT).returncode


def cmd_parallel(a: argparse.Namespace) -> int:
    from .project import ProjectError, git, load_plan

    try:
        plans = [path.resolve() for path in a.plans]
        auto = a.cmd == "autopilot"
        if len(set(plans)) != len(plans) or (not auto and len(plans) < 2):
            raise ProjectError("use distinct plans (at least two for parallel)")
        if auto and not a.budget and not a.dry_run:
            raise ProjectError("autopilot requires --budget USD")
        if a.budget and a.max_cost:
            raise ProjectError("choose --budget or --max-cost")
        if a.jobs < 1:
            raise ProjectError("--jobs must be positive")
        if not a.dry_run and not (a.yes and a.approval == "auto"):
            raise ProjectError("parallel builds require --yes --approval auto or --dry-run")
        parsed = [load_plan(plan) for plan in plans]
        ws = a.workspace.resolve()
        root = Path(git(ws, "rev-parse", "--show-toplevel").stdout.strip()).resolve()
        base = git(root, "rev-parse", "--verify", "HEAD^{commit}").stdout.strip()
        print(f"Base: {base} (committed files only), up to {a.jobs} builds at once")
        if a.dry_run:
            for plan in plans:
                print(plan)
            return 0

        parent = (_home() / "worktrees").resolve()
        if parent.is_relative_to(root):
            raise ProjectError("set XDG_STATE_HOME outside the repository")
        parent.mkdir(parents=True, exist_ok=True)
        batch = Path(tempfile.mkdtemp(prefix="batch-", dir=parent))
        print(f"Worktrees and logs: {batch}", flush=True)
        builds = []
        records = []
        for index, plan in enumerate(plans, 1):
            tree = batch / str(index)
            branch = f"lintel/{batch.name}/{index}"
            git(root, "worktree", "add", "-b", branch, str(tree), base)
            print(f"{index}: {plan} → {branch} ({tree})", flush=True)
            builds.append((plan, tree))
            spec = parsed[index - 1]
            records.append(dict(plan=str(plan), tree=str(tree), branch=branch, name=spec.name,
                                folder=str(project_folder(tree, spec.name).resolve()),
                                count=len(spec.milestones), status="queued"))
        _save(batch, records)

        options = ["--yes", "--approval", "auto", "--env", a.env]
        if auto:
            options.extend(["--wait-on-limit", "15", "--max-waits", "32"])
        if a.budget:
            options.extend(["--session-max-cost", str(a.budget / len(plans))])
        if a.max_cost is not None:
            options.extend(["--max-cost", str(a.max_cost)])
        lock = threading.Lock()

        def update(tree: Path, status: str) -> None:
            with lock:
                records[int(tree.name) - 1]["status"] = status
                _save(batch, records)

        def run(plan: Path, tree: Path) -> int:
            update(tree, "running")
            return _build(plan, tree, options)

        failed = False
        with ThreadPoolExecutor(max_workers=a.jobs) as pool:
            pending = {pool.submit(run, plan, tree): tree for plan, tree in builds}
            try:
                for future in as_completed(pending):
                    tree = pending[future]
                    try:
                        code = future.result()
                        status = "finished" if code == 0 else f"exited {code}"
                    except OSError as exc:
                        code, status = 1, str(exc)
                    failed |= code != 0
                    update(tree, status)
                    print(f"{tree.name}: {status} — {tree.with_suffix('.log')}", flush=True)
            except KeyboardInterrupt:
                for future in pending:
                    future.cancel()
                raise
        report = batch / "morning.md"
        report.write_text(morning(batch))
        print(f"Morning report: {report}")
        return int(failed)
    except (OSError, ProjectError, ValueError) as exc:
        print(f"parallel: {exc}", file=sys.stderr)
        return 2
