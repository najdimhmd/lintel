"""Offline delivery discovery and reports from local checkpoints."""
import json
import math
import os
import re
import sys
from datetime import UTC, datetime
from pathlib import Path

from .parallel import _home
from .project import ProjectError, git, redact


def folders():
    return sorted((d for d in (_home() / "deliveries").glob("ship-*")
                   if not d.is_symlink() and (d / "progress.json").is_file()),
                  key=lambda d: (d / "plan.json").stat().st_mtime_ns
                  if (d / "plan.json").is_file() else 0, reverse=True)


def resolve_delivery(value: str) -> Path:
    path = Path(value).expanduser()
    if (path / "progress.json").is_file():
        return path.resolve()
    choices = folders()
    if value == "latest" and choices:
        return choices[0]
    matches = [p for p in choices if p.name.removeprefix("ship-").startswith(
        value.removeprefix("ship-"))]
    if len(matches) != 1:
        raise ValueError("ambiguous delivery prefix" if matches else "delivery not found")
    return matches[0]


def outcome(state):
    if state["finished"]:
        return "verified"
    if state.get("paused"):
        return "paused"
    if state.get("pid"):
        try:
            os.kill(state["pid"], 0)
            return "running"
        except OSError:
            pass
    return "stopped"


def summary(folder, state):
    stamp = (folder / "progress.json").stat().st_mtime
    return dict(id=folder.name, root=state["root"], status=outcome(state),
                updated=datetime.fromtimestamp(stamp, UTC).isoformat(timespec="seconds"),
                verified_waves=state["verified_waves"], passed=len(state["built"]),
                base=state["base"], head=state["head"])


def list_deliveries(a):
    try:
        rows = []
        for folder in folders():
            try:
                row = summary(folder, json.loads((folder / "progress.json").read_text()))
            except (OSError, KeyError, TypeError, ValueError) as exc:
                print(f"Skipping {folder.name}: {exc}", file=sys.stderr)
                continue
            if a.workspace and row["root"] != str(a.workspace.resolve()):
                continue
            if not a.status or row["status"] == a.status:
                rows.append(row)
        if a.json:
            print(json.dumps(rows, indent=2))
        elif not rows:
            print("No matching deliveries.")
        else:
            for row in rows:
                print("{updated}  {id}  {status:8}  {passed} built  {root}".format(**row))
        return 0
    except (OSError, ValueError) as exc:
        print(f"deliveries: {exc}", file=sys.stderr)
        return 1


def route_cost(folder):
    path = folder / "routes.json"
    try:
        if path.is_symlink() or path.stat().st_size > 8_000_000:
            return {"cost_complete": False}
        routes = json.loads(path.read_text())
        if not isinstance(routes, list) or not routes:
            return {"cost_complete": False}
        costs = [r.get("cost") for r in routes if isinstance(r, dict)]
        known = [v for v in costs if type(v) in (int, float) and math.isfinite(v) and v >= 0]
        return dict(cost_usd=round(sum(known), 6), cost_complete=len(known) == len(routes))
    except (OSError, ValueError, OverflowError):
        return {"cost_complete": False}


def report(folder, state):
    from .shipping import waves

    data = summary(folder, state)
    stages = folder / "setup.jsonl"
    if stages.is_file() and not stages.is_symlink():
        lines = stages.read_text().splitlines(keepends=True)
        data["setup"] = [json.loads(line) for line in lines if line.endswith("\n")]
    audit = folder / "recovery.json"
    if audit.is_file() and not audit.is_symlink():
        history = json.loads(audit.read_text())
        if any(row.get("status") == "restored" for row in history):
            data["status"] = "restored"
    groups = waves(json.loads((folder / "plan.json").read_text()))
    path = folder / "routes.json"
    routes = json.loads(path.read_text()) if path.exists() else []
    merged = set(state["merged"])
    tasks = []
    for index, group in enumerate(groups, 1):
        for task in group:
            name = task["id"]
            waiting = [d for d in task["depends"] if d not in merged]
            status = ("integrated" if name in merged else "built" if name in state["built"]
                      else "blocked" if waiting or index > state["verified_waves"] + 1
                      else "pending")
            tasks.append(dict(id=name, wave=index, status=status, waiting_for=waiting,
                              commit=state["built"].get(name)))
    receipt = folder / "publication.json"
    data.update(tasks=tasks, waves=len(groups), attempts=routes,
                publication=json.loads(receipt.read_text()) if receipt.exists() else None,
                cost_usd=round(sum(r.get("cost") or 0 for r in routes), 6),
                partial=any(r.get("cost") is None for r in routes),
                model_seconds=round(sum(r.get("model_seconds", 0) for r in routes), 3),
                worker_seconds=round(sum(r.get("seconds", 0) for r in routes), 2),
                resumed_from=state.get("resumed_from"), error=state.get("error"))
    return data


def format_report(data):
    lines = [f"# {data['id']} · {data['status']}", "", f"Repository: `{data['root']}`",
             f"Verified waves: {data['verified_waves']}/{data['waves']}",
             f"Recorded builds and repairs: ${data['cost_usd']:.4f}"
             + (" (partial)" if data["partial"] else "")
             + f" · {data['worker_seconds']} worker seconds", "",
             "| Wave | Task | Status | Commit | Waiting for |",
             "| --- | --- | --- | --- | --- |"]
    for t in data["tasks"]:
        lines.append(f"| {t['wave']} | {t['id']} | {t['status']} | "
                     f"{(t['commit'] or '')[:10]} | {', '.join(t['waiting_for'])} |")
    for row in data["attempts"]:
        lines.append(f"\n- {row['label']}: {row['model']} · "
                     f"{'passed' if row['ok'] else 'failed'} · {row.get('seconds', '?')}s")
    if data["error"]:
        lines.append("\nStopped: " + data["error"])
    if data["publication"]:
        lines.append("\nPR: " + data["publication"]["url"])
    return "\n".join(lines)


def inspect_delivery(a):
    try:
        folder = resolve_delivery(a.delivery)
        state = json.loads((folder / "progress.json").read_text())
        if a.log:
            if not re.fullmatch("[a-z][a-z0-9-]*", a.log) or not 1 <= a.lines <= 2000:
                raise ValueError("use a task ID and 1–2000 lines")
            path = folder / f"task-{a.log}.log"
            if not path.exists():
                path = folder / f"{a.log}.log"
            if path.is_symlink() or not path.is_file():
                raise ValueError("no local log for this task")
            with path.open("rb") as stream:
                stream.seek(max(0, path.stat().st_size - 2_000_000))
                print(redact("\n".join(stream.read().decode(errors="replace")
                                       .splitlines()[-a.lines:])))
        elif a.stat or a.patch:
            if a.patch and not state["finished"]:
                raise ValueError("a patch requires a verified delivery")
            refs = [state["base"], state["head"]]
            if not all(re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", ref) for ref in refs):
                raise ValueError("invalid delivery commits")
            result = git(Path(state["root"]), "diff", "--no-ext-diff", "--no-textconv",
                         "--binary" if a.patch else "--stat", *refs, "--", binary=True)
            if a.patch:
                with a.patch.open("xb") as file:
                    file.write(result.stdout)
            else:
                print(result.stdout.decode(errors="replace"), end="")
        else:
            data = report(folder, state)
            if a.json:
                print(json.dumps(data, indent=2))
            elif a.markdown:
                print(format_report(data))
            else:
                print("{id} · {status} · {verified_waves}/{waves} waves · "
                      "${cost_usd:.4f} recorded".format(**data))
                for task in data["tasks"]:
                    print("  {wave}  {status:11}  {id}".format(**task))
                if data["error"]:
                    print(data["error"])
                if data["publication"]:
                    print(data["publication"]["url"])
        return 0
    except (OSError, ValueError, KeyError, TypeError, ProjectError) as exc:
        print(f"delivery: {exc}", file=sys.stderr)
        return 1
