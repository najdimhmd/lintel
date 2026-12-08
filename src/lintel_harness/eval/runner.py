"""Runs tasks x harness settings: fresh workspace, agent run, patch capture, hidden verification."""

from __future__ import annotations

import contextlib
import fcntl
import functools
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import threading
import time
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import contextmanager
from pathlib import Path
from typing import Any

from ..config import HarnessConfig, ModelConfig
from ..costlog import _amount, cost_exact, recorded_cost, saved_turns
from ..providers.base import Provider
from .report import read_results
from .tasks import Task, load_tasks, safe_id
from .verifier import check_submission

GIT_ENV = {**os.environ, "GIT_AUTHOR_NAME": "lintel", "GIT_AUTHOR_EMAIL": "lintel@localhost",
           "GIT_COMMITTER_NAME": "lintel", "GIT_COMMITTER_EMAIL": "lintel@localhost"}
_lock = threading.Lock()
# rows with these stop reasons are retried on resume (quota limits, crashes, Ctrl-C)
RETRY = {"error", "harness_error", "interrupted", "suite_budget"}
RETRY_VERIFY = {"verifier_error"}  # infrastructure failures, not the agent's
NOT_IDENTITY = {"api_key_env", "price_input", "price_output"}


def _git(ws: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=ws, capture_output=True, text=True, env=GIT_ENV,
                          check=False)


def prepare_workspace(task: Task, ws: Path) -> None:
    if ws.exists():
        shutil.rmtree(ws)
    top = str(task.repo)
    # a task's own .git stays behind: its hooks and filters would run here, as this user
    shutil.copytree(task.repo, ws, symlinks=True,
                    ignore=lambda folder, names: [".git"] if folder == top else [])
    _git(ws, "init", "-q")
    _git(ws, "add", "-A")
    _git(ws, "commit", "-q", "-m", "task start", "--no-gpg-sign")


def slug(setting: str) -> str:
    return setting.replace("/", "_").replace("-", "no")


def _unknown_cost(row: dict[str, Any]) -> bool:
    """A charge that is not proven exact: no true flag, or a cost that is not a valid amount."""
    return not cost_exact(row)


def priced_model(mc: ModelConfig) -> Any:
    """The price the selected provider would use; Claude aliases only mean Claude on claude-code."""
    from ..providers.claude_code import ALIASES
    from ..providers.pricing import lookup

    name = ALIASES.get(mc.model, mc.model) if mc.provider in ("claude-code", "claude",
                                                              "subscription") else mc.model
    return lookup(name, mc.price_input, mc.price_output)


def model_slug(mc: ModelConfig) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", f"{mc.provider}_{mc.model}").strip("-")


def task_digest(task: Task) -> str:
    h = hashlib.sha256()
    for f in sorted(p for p in task.path.rglob("*") if p.is_file() and p.name != ".DS_Store"):
        h.update(str(f.relative_to(task.path)).encode() + b"\0" + f.read_bytes() + b"\0")
    return h.hexdigest()


@functools.cache
def code_digest() -> str:
    """Fingerprint of the harness source, so a resume never mixes results across code versions."""
    root = Path(__file__).resolve().parent.parent
    h = hashlib.sha256()
    for f in sorted(root.rglob("*.py")):
        rel = f.relative_to(root)
        if rel.parts[:2] != ("eval", "tasks"):  # task content is covered by task_digest
            h.update(str(rel).encode() + b"\0" + f.read_bytes() + b"\0")
    return h.hexdigest()[:12]


def env_identity(env_kind: str = "local", docker_image: str | None = None) -> dict[str, Any]:
    return {"kind": env_kind, "image": docker_image if env_kind == "docker" else None}


def config_key(cfg: HarnessConfig, mc: ModelConfig, env: dict[str, Any] | None = None) -> str:
    # prices only change behaviour when a cost cap stops the run on them
    skip = NOT_IDENTITY if cfg.max_cost_usd is None else {"api_key_env"}
    model = {k: v for k, v in mc.to_dict().items() if k not in skip}
    blob = json.dumps({"harness": cfg.to_dict(), "model": model, "code": code_digest(),
                       "env": env or env_identity()}, sort_keys=True, default=str)
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


def experiment_key(task: Task, cfg: HarnessConfig, mc: ModelConfig, digest: str,
                   env: dict[str, Any] | None = None) -> str:
    blob = f"{config_key(cfg, mc, env)}|{task.id}|{digest}"
    return hashlib.sha256(blob.encode()).hexdigest()[:16]


def allocate_run(out_dir: Path, mc: ModelConfig, setting: str, task: Task,
                 key: str) -> tuple[Path, Path]:
    """Fresh run and workspace dirs; mkdir is the atomic claim, so nothing is ever reused."""
    rel = Path(model_slug(mc)) / slug(setting) / safe_id(task.id)  # also for a task made in code
    if ".." in rel.parts or rel.is_absolute():
        raise ValueError(f"run folder {rel} would leave {out_dir}")
    stamp = time.strftime("%Y%m%dT%H%M%S")
    for n in range(1000):
        attempt = f"{stamp}-{key[:8]}" + (f"-{n}" if n else "")
        run_dir = out_dir / "runs" / rel / attempt
        try:
            run_dir.mkdir(parents=True)
        except FileExistsError:
            continue
        return run_dir, out_dir / "workspaces" / rel / attempt
    raise RuntimeError(f"could not allocate a run directory under {out_dir / 'runs' / rel}")


def append_row(results: Path, row: dict[str, Any]) -> None:
    with _lock, open(results, "ab+") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        fh.seek(0, os.SEEK_END)
        if fh.tell():
            fh.seek(-1, os.SEEK_END)
            if fh.read(1) != b"\n":  # a crash left a partial line; don't glue onto it
                fh.write(b"\n")
        fh.write((json.dumps(row) + "\n").encode())


def done_keys(results: Path, mc: ModelConfig) -> set[str]:
    """Finished experiment keys; rows from before identities existed never count as done."""
    keys = set()
    for r in read_results(results):
        if r.get("stop_reason") in RETRY or r.get("verify_status") in RETRY_VERIFY:
            continue
        if r.get("key"):
            keys.add(r["key"])
    return keys


@contextmanager
def claim(out_dir: Path, key: str) -> Iterator[bool]:
    """Per-experiment lock across processes; False if another process is running it."""
    locks = out_dir / "locks"
    locks.mkdir(exist_ok=True)
    with open(locks / f"{key}.lock", "w") as fh:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            yield False
            return
        yield True


class _NotChecked(Exception):
    def __init__(self, verdict: Any):
        super().__init__(verdict.detail)
        self.verdict = verdict


def unfinished_attempts(out_dir: Path, keys: set[str],
                        rows: list[dict[str, Any]]) -> list[Path]:
    """Run dirs of these experiments that never got a results row (a crash or a live run)."""
    recorded = {str(Path(r["run_dir"]).resolve()) for r in rows if r.get("run_dir")}
    found = []
    for marker in sorted((out_dir / "runs").glob("**/attempt.json")):
        with contextlib.suppress(ValueError, OSError):
            if (json.loads(marker.read_text()).get("key") in keys
                    and str(marker.parent.resolve()) not in recorded):
                found.append(marker.parent)
    return found


def run_one(task: Task, cfg: HarnessConfig, mc: ModelConfig, out_dir: Path, env_kind: str,
            docker_image: str, echo: bool,
            provider_factory: Callable[[ModelConfig, Task], Provider] | None = None,
            key: str | None = None,
            stop_check: Callable[[float, bool], str | None] | None = None,
            info: dict[str, Any] | None = None) -> dict[str, Any]:
    from ..agent import Agent
    from ..cli import setting_name
    from ..environments import LocalEnvironment
    from ..providers import make_provider

    setting = setting_name(cfg)
    env_id = env_identity(env_kind, docker_image)
    key = key or experiment_key(task, cfg, mc, task_digest(task), env_id)
    run_dir, ws = allocate_run(out_dir, mc, setting, task, key)
    (run_dir / "attempt.json").write_text(json.dumps({"key": key}))  # finds it after a crash
    if info is not None:
        info["run_dir"] = run_dir
    prepare_workspace(task, ws)
    if env_kind == "docker":
        from ..environments.docker import DockerEnvironment

        env = DockerEnvironment(docker_image, host_dir=str(ws.resolve()))
    else:
        env = LocalEnvironment(str(ws))
    try:
        provider = (provider_factory(mc, task) if provider_factory
                    else make_provider(ModelConfig(**mc.to_dict())))
        if info is not None:
            info["agent_started"] = True  # from here on a request may have been billed
        res = Agent(provider, env, cfg, run_dir=run_dir, echo=echo,
                    stop_check=stop_check).run(task.instruction)
    finally:
        try:
            env.close()
        except Exception as e:  # a cleanup failure must not discard a finished, paid run
            close_error = f"closing the environment failed: {type(e).__name__}: {e}"
        else:
            close_error = None
    scratch = out_dir / "verify" / run_dir.relative_to(out_dir / "runs")
    patch = ""
    try:
        if res.stop_reason == "suite_budget":
            from .verifier import Verdict

            raise _NotChecked(Verdict("not_run", "stopped by the suite budget", mode=env_kind))
        verdict, patch = check_submission(task, ws, scratch, env_kind, docker_image)
        (run_dir / "patch.diff").write_text(patch)
        (run_dir / "verify.txt").write_text(verdict.report())
        (run_dir / "task.json").write_text(json.dumps({
            "id": task.id, "kind": task.kind, "instruction": task.instruction,
            "gold_files": task.gold_files, "setting": setting, "resolved": verdict.passed,
            "verify_status": verdict.status}, indent=2))
    except _NotChecked as e:
        verdict = e.verdict
    except Exception as e:  # keep the paid agent run's usage even if checking it broke
        from .verifier import Verdict

        verdict = Verdict("verifier_error", f"{type(e).__name__}: {e}", mode=env_kind)
    return {
        "task": task.id, "kind": task.kind, "setting": setting, "success": verdict.passed,
        "verify_status": verdict.status, "verify_detail": verdict.detail,
        "stop_reason": res.stop_reason, "cost_usd": res.cost_usd, "turns": res.turns,
        "tool_calls": res.tool_calls, "peak_prompt_tokens": res.peak_prompt_tokens,
        "peak_context_ratio": res.peak_context_ratio,
        "overflow": res.stop_reason == "context_overflow", "context": res.context,
        "recall_calls": res.recall_calls, "plan_updates": res.plan_updates,
        "tool_counts": res.tool_counts, "duration_s": res.duration_s, "error": res.error,
        "model": res.model, "requested_model": mc.model, "provider": mc.provider,
        "paper_equivalent": res.paper_equivalent, "cost_complete": res.cost_complete,
        "key": key, "config": config_key(cfg, mc, env_id), "code": code_digest(),
        "env": env_id, "task_digest": task_digest(task),
        "run_dir": str(run_dir),
        "workspace": str(ws), "patch_lines": patch.count("\n"), "env_close_error": close_error,
    }


def run_suite(suite: str | None, task_ids: list[str] | None, configs: list[HarnessConfig],
              mc: ModelConfig, out_dir: Path, parallel: int = 4, env_kind: str = "local",
              docker_image: str = "python:3.12-slim", echo: bool = False,
              provider_factory: Callable[[ModelConfig, Task], Provider] | None = None,
              max_cost: float | None = None) -> Path:
    if max_cost is not None and not (math.isfinite(max_cost) and max_cost > 0):
        raise ValueError(f"--max-cost must be a finite amount above 0, got {max_cost!r}")
    if max_cost is not None and priced_model(mc) is None:
        raise ValueError(f"--max-cost needs known prices for {mc.model} on {mc.provider}; pass "
                         "--price-input and --price-output")
    tasks = load_tasks(suite, task_ids)
    out_dir.mkdir(parents=True, exist_ok=True)
    with _budget_lock(out_dir, max_cost):
        return _run_suite(tasks, configs, mc, out_dir, parallel, env_kind, docker_image, echo,
                          provider_factory, max_cost)


@contextmanager
def _budget_lock(out_dir: Path, max_cost: float | None) -> Iterator[None]:
    """Uncapped suites share the out dir; a capped one has it alone, so all spend is counted."""
    with open(out_dir / "budget.lock", "a") as fh:
        try:
            fcntl.flock(fh, (fcntl.LOCK_EX if max_cost is not None else fcntl.LOCK_SH)
                        | fcntl.LOCK_NB)
        except BlockingIOError as e:
            raise ValueError(f"another eval is running on {out_dir} while one of the two has a "
                             "--max-cost; their spend would not be counted together") from e
        yield


def _run_suite(tasks: list[Task], configs: list[HarnessConfig], mc: ModelConfig, out_dir: Path,
               parallel: int, env_kind: str, docker_image: str, echo: bool,
               provider_factory: Callable[[ModelConfig, Task], Provider] | None,
               max_cost: float | None) -> Path:
    from ..cli import setting_name

    results = out_dir / "results.jsonl"
    keys = done_keys(results, mc)
    digests = {t.id: task_digest(t) for t in tasks}
    jobs: dict[str, tuple[Task, HarnessConfig]] = {}
    covered: set[str] = set()
    manifest: list[dict[str, Any]] = []
    skipped = 0
    env_id = env_identity(env_kind, docker_image)
    cfg_keys: dict[int, str] = {}  # computed once, so a failing run can still be labelled
    for c in configs:
        for t in tasks:
            k = experiment_key(t, c, mc, digests[t.id], env_id)
            covered.add(k)
            ck = cfg_keys.setdefault(id(c), config_key(c, mc, env_id))
            manifest.append({"key": k, "task": t.id, "config": ck,
                             "model": mc.model, "task_digest": digests[t.id]})
            if k in keys:
                skipped += 1
            else:
                jobs.setdefault(k, (t, c))  # duplicate settings collapse to one job
    append_row(out_dir / "invocations.jsonl", {
        "started": time.strftime("%Y-%m-%dT%H:%M:%S"), "model": mc.to_dict(),
        "settings": [setting_name(c) for c in configs], "tasks": [t.id for t in tasks],
        "experiments": manifest})  # the report shows exactly these versions
    print(f"{len(jobs)} runs to do ({skipped} already recorded) -> {out_dir}", flush=True)

    # spend already recorded for these experiments counts, so a resume cannot reset the budget
    history = [r for r in read_results(results) if r.get("key") in covered]
    spent = {"usd": sum(_amount(r.get("cost_usd")) or 0.0 for r in history),
             "unknown": any(_unknown_cost(r) for r in history)}
    if max_cost is not None:
        for d in unfinished_attempts(out_dir, covered, read_results(results)):
            cost, exact = recorded_cost(d)  # a crashed run's spend still counts
            spent["usd"] += cost or 0.0
            if cost is None or not exact:
                spent["unknown"] = True
                print(f"  cost of {d} is not fully known (it crashed or is still running)",
                      flush=True)

    live: dict[str, float] = {}  # cost so far of each run still going

    def over_budget() -> str | None:
        if max_cost is None:
            return None
        with _lock:
            total = spent["usd"] + sum(live.values())
        if spent["unknown"]:
            return "some of the suite's spend is not fully known"
        if total >= max_cost:
            return f"the suite spent ${total:.3f} of its ${max_cost:.2f} budget"
        return None

    def work(k: str, t: Task, c: HarnessConfig) -> dict[str, Any] | None:
        def check(cost: float, partial: bool) -> str | None:
            with _lock:
                live[k] = cost
                if partial:
                    spent["unknown"] = True  # this run's own spend is no longer fully known
            return over_budget()

        if over_budget():
            return {"skipped": "budget"}  # an unpriced run that happened means the total is unknown
        with claim(out_dir, k) as mine:
            if not mine or k in done_keys(results, mc):
                return None  # another process has it or just finished it
            info: dict[str, Any] = {}
            try:
                row = run_one(t, c, mc, out_dir, env_kind, docker_image, echo, provider_factory, k,
                              check, info)
            except Exception as e:  # one broken run must not sink the suite
                started = bool(info.get("agent_started"))
                cost, exact = recorded_cost(info["run_dir"]) if started else (0.0, True)
                turns = (saved_turns(info["run_dir"]) if started else 0)
                row = {"task": t.id, "kind": t.kind, "setting": setting_name(c), "success": False,
                       "stop_reason": "harness_error", "error": f"{type(e).__name__}: {e}",
                       "model": mc.model, "requested_model": mc.model, "provider": mc.provider,
                       "key": k, "config": cfg_keys[id(c)],
                       "task_digest": digests[t.id], "cost_usd": cost, "cost_complete": exact,
                       "turns": turns, "run_dir": str(info.get("run_dir", ""))}
                if started and turns is None:
                    row["cost_complete"] = False  # the run happened but its record is gone
            append_row(results, row)
            with _lock:
                live.pop(k, None)
                if _unknown_cost(row):
                    spent["unknown"] = True
                spent["usd"] += _amount(row.get("cost_usd")) or 0.0
            return row

    with ThreadPoolExecutor(max_workers=max(1, parallel)) as pool:
        futs = {pool.submit(work, k, t, c): (t.id, setting_name(c)) for k, (t, c) in jobs.items()}
        for f in as_completed(futs):
            row = f.result()
            if row is not None and row.get("skipped") == "budget":
                task_id, setting = futs[f]
                print(f"  {setting:16s} {task_id:24s} skip  suite budget of ${max_cost:.2f} "
                      "reached", flush=True)
                continue
            if row is None:
                task_id, setting = futs[f]
                print(f"  {setting:16s} {task_id:24s} skip  running or done in another process",
                      flush=True)
                continue
            cost = row.get("cost_usd")
            print(f"  {row['setting']:16s} {row['task']:24s} "
                  f"{'PASS' if row['success'] else 'fail'}  {row['stop_reason']:16s} "
                  f"turns={'?' if row.get('turns') is None else row['turns']:<3} "
                  f"cost={'n/a' if cost is None else f'${cost:.3f}'}", flush=True)
    if max_cost is not None:
        note = " (some costs unknown, so this is a lower bound)" if spent["unknown"] else ""
        print(f"suite spent ${spent['usd']:.3f} of ${max_cost:.2f}{note}", flush=True)
    return results
