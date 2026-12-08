"""Aggregates results.jsonl into the paper's tables: SR, cost, overflow, and paired significance."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from statistics import mean, median
from typing import Any

from ..costlog import _amount, cost_exact

from .stats import benjamini_hochberg, mcnemar_exact, paired_counts


def read_results(path: Path) -> list[dict[str, Any]]:
    rows = []
    if not path.exists():
        return rows
    for i, line in enumerate(path.read_text().splitlines(), 1):
        if not line.strip():
            continue
        try:
            rows.append(json.loads(line))
        except json.JSONDecodeError:
            print(f"warning: skipping unreadable line {i} of {path}", file=sys.stderr)
    return rows


def model_of(r: dict[str, Any]) -> str:
    return r.get("requested_model") or r.get("model", "")


def _current_keys(out_dir: Path) -> dict[tuple[str, str, str], str]:
    """(model, config, task) -> the experiment key the latest invocation covering it asked for."""
    current: dict[tuple[str, str, str], str] = {}
    for inv in read_results(out_dir / "invocations.jsonl"):
        for e in inv.get("experiments", []):
            current[(e["model"], e["config"], e["task"])] = e["key"]
    return current


def load_rows(out_dir: Path) -> list[dict[str, Any]]:
    """One row per (model, config, task): the current task version's, else the latest."""
    current = _current_keys(out_dir)
    latest: dict[Any, dict[str, Any]] = {}
    for r in read_results(out_dir / "results.jsonl"):
        if r.get("stop_reason") == "suite_budget":
            continue  # cut off by the suite's budget, not an outcome of the agent
        config = r.get("config") or ("legacy", r.get("model", ""), r["setting"])
        k = (model_of(r), config, r["task"])
        want = current.get(k) if isinstance(config, str) else None
        if want is not None and r.get("key") != want:
            continue  # a row for a task version the latest invocation did not ask for
        latest.pop(k, None)
        latest[k] = r
    configs: dict[tuple[str, str], set[str]] = {}
    for r in latest.values():
        configs.setdefault((model_of(r), r["setting"]), set()).add(r.get("config", ""))
    out = []
    for r in latest.values():
        if len(configs[(model_of(r), r["setting"])]) > 1:
            r = {**r, "setting": f"{r['setting']}#{(r.get('config') or 'legacy')[:6]}"}
        out.append(r)
    return out


def _key(setting: str) -> tuple:
    m = re.match(r"T(\d)/(\d+)k(.*)", setting)
    if not m:
        return (9, 0, setting)
    return (int(m.group(2)), m.group(3), int(m.group(1)))


def _partial_cost(r: dict[str, Any]) -> bool:
    """The same rule the suite budget uses: exact only when flagged complete with an amount."""
    return not cost_exact(r)


def _median_turns(rs: list[dict[str, Any]]) -> float | None:
    known = [t for r in rs if isinstance(t := r.get("turns"), int) and not isinstance(t, bool)]
    return median(known) if known else None  # no known count is not a count of zero


def _mean_cost(xs: list[Any], lower_bound: bool = False) -> float | None:
    vals = [v for x in xs if (v := _amount(x)) is not None]
    if not vals:
        return None
    # a lower bound counts unknown charges as zero, so it divides by every run
    return sum(vals) / len(xs) if lower_bound else mean(vals)


def _fmt_cost(xs: list[float | None], lower_bound: bool = False) -> str:
    m = _mean_cost(xs, lower_bound)
    if m is None:
        return "n/a"
    return f"{'≥' if lower_bound else ''}${m:.3f}"


def families(settings: list[str], baseline: str) -> list[tuple[str, str, str]]:
    """(family, setting, reference) pairs: tiers vs T0 at the same window, ablations vs baseline."""
    out = []
    for s in settings:
        m = re.match(r"T([1-4])/(\d+)k$", s)
        if m and f"T0/{m.group(2)}k" in settings:
            out.append(("management vs T0", s, f"T0/{m.group(2)}k"))
        if s != baseline and s.startswith(baseline + "/") and baseline in settings:
            fam = "planning on vs off" if "-plan" in s else "full tools vs bash-only"
            out.append((fam, s, baseline))
    return out


def build_report(out_dir: Path, baseline: str = "T4/128k") -> str:
    rows = load_rows(out_dir)
    if not rows:
        return f"no results in {out_dir}"
    groups: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for r in rows:
        groups.setdefault((model_of(r), r.get("kind", "")), []).append(r)
    sections, summary = [], {}
    for (model, kind), grows in sorted(groups.items()):
        text, data = _section(grows, baseline)
        sections.append(f"## {model or 'model?'} | {kind or 'tasks'}\n\n{text}")
        summary[f"{model}|{kind}"] = data
    text = "\n\n".join(sections)
    (out_dir / "report.md").write_text(text + "\n")
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2))
    return text


def _section(rows: list[dict[str, Any]], baseline: str) -> tuple[str, dict[str, Any]]:
    by_setting: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        by_setting.setdefault(r["setting"], []).append(r)
    settings = sorted(by_setting, key=_key)
    lines = ["| setting | n | SR % | mean cost | median turns | overflow % | peak ctx | "
             "elisions/task | summaries/task | recalls/task |",
             "|---|---|---|---|---|---|---|---|---|---|"]
    summary: dict[str, Any] = {}
    for s in settings:
        rs = by_setting[s]
        n = len(rs)
        sr = 100 * sum(r["success"] for r in rs) / n
        ctx = [r.get("context") or {} for r in rs]
        row = {
            "n": n, "success_rate": sr,
            "cost_lower_bound": any(map(_partial_cost, rs)) and any(
                _amount(r.get("cost_usd")) is not None for r in rs),
            "mean_cost": _mean_cost([r.get("cost_usd") for r in rs], any(map(_partial_cost, rs))),
            "median_turns": _median_turns(rs),
            "overflow_rate": 100 * sum(bool(r.get("overflow")) for r in rs) / n,
            "peak_ratio": mean([r.get("peak_context_ratio") or 0 for r in rs]),
            "elisions": mean([c.get("elisions", 0) for c in ctx]),
            "summaries": mean([c.get("summaries", 0) for c in ctx]),
            "recalls": mean([r.get("recall_calls", 0) for r in rs]),
        }
        summary[s] = row
        cost = _fmt_cost([r.get("cost_usd") for r in rs], any(map(_partial_cost, rs)))
        turns = "?" if row["median_turns"] is None else f"{row['median_turns']:.0f}"
        lines.append(f"| {s} | {n} | {sr:.1f} | {cost} | "
                     f"{turns} | {row['overflow_rate']:.1f} | "
                     f"{row['peak_ratio']:.2f} | {row['elisions']:.2f} | {row['summaries']:.2f} "
                     f"| {row['recalls']:.3f} |")
    # pair by task and task version, so different contents of one task id are never compared
    outcome = {s: {(r["task"], r.get("task_digest")): bool(r["success"]) for r in by_setting[s]}
               for s in settings}
    tests = families(settings, baseline)
    sig_lines = []
    if tests:
        per_family: dict[str, list[int]] = {}
        results = []
        for i, (fam, s, ref) in enumerate(tests):
            n, only_s, only_ref = paired_counts(outcome[s], outcome[ref])
            results.append((fam, s, ref, n, only_s, only_ref, mcnemar_exact(only_s, only_ref)))
            per_family.setdefault(fam, []).append(i)
        qvals = [1.0] * len(results)
        for idxs in per_family.values():
            for i, q in zip(idxs, benjamini_hochberg([results[i][6] for i in idxs]), strict=True):
                qvals[i] = q
        sig_lines = ["", "Paired exact McNemar, Benjamini-Hochberg within family (* q < 0.05):",
                     "| family | setting | vs | n | only setting | only ref | p | q |",
                     "|---|---|---|---|---|---|---|---|"]
        for (fam, s, ref, n, a, b, p), q in zip(results, qvals, strict=True):
            star = "*" if q < 0.05 else ""
            sig_lines.append(f"| {fam} | {s}{star} | {ref} | {n} | {a} | {b} | {p:.3g} | {q:.3g} |")
            summary[s].setdefault("tests", []).append({"vs": ref, "p": p, "q": q, "n": n})
    stop: dict[str, dict[str, int]] = {}
    for r in rows:
        stop.setdefault(r["setting"], {}).setdefault(r["stop_reason"], 0)
        stop[r["setting"]][r["stop_reason"]] += 1
    stop_lines = ["", "Stop reasons:"] + [f"- {s}: {stop[s]}" for s in settings]
    issues: dict[str, dict[str, int]] = {}
    for r in rows:
        v = r.get("verify_status")
        if v not in (None, "passed", "failed"):
            issues.setdefault(r["setting"], {}).setdefault(v, 0)
            issues[r["setting"]][v] += 1
    odd = sum(1 for r in rows if r.get("paper_equivalent") is False)
    if odd:
        stop_lines += ["", f"Note: {odd} runs used a backend that is not equivalent to the "
                       "paper's setup (claude-code: structured output, no sampling control)."]
    if issues:
        stop_lines += ["", "Verifier issues (counted as failures):"]
        stop_lines += [f"- {s}: {issues[s]}" for s in settings if s in issues]
    return "\n".join(lines + sig_lines + stop_lines), summary
