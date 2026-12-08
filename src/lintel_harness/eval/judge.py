"""Trajectory analysis (Section 4, Appendix C): judge phase labels, failure stages, profiles."""

from __future__ import annotations

import json
import re
from pathlib import Path
from statistics import median
from typing import Any

from ..prompts import fill
from ..providers.base import Provider
from ..trajectory import load_turns
from .judge_prompts import (
    FAILURE_STAGE_PROMPT,
    FAILURE_STAGES,
    SWE_PHASES,
    SWE_TURN_PROMPT,
    TERMINAL_ACTION_PROMPT,
    TERMINAL_CODES,
)

SWE_CHUNK = 60
TERMINAL_CHUNK = 80


def extract_json(text: str) -> dict[str, Any]:
    t = text.strip()
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", t)
    start, end = t.find("{"), t.rfind("}")
    if start < 0 or end < start:
        raise ValueError(f"no JSON object in judge output: {text[:200]!r}")
    return json.loads(t[start:end + 1])


def _clip(s: str, n: int) -> str:
    return s if len(s) <= n else s[:n] + f" …[{len(s) - n} more chars]"


def _args(args: dict[str, Any], n: int = 600) -> str:
    return _clip(json.dumps(args, ensure_ascii=False), n)


def swe_turns_json(turns: list[dict[str, Any]]) -> str:
    out = {}
    for i, t in enumerate(turns, 1):
        results = {o["call_id"]: o for o in t["observations"]}
        out[f"Turn {i}"] = {
            "assistant": _clip(t.get("text") or "", 1200),
            "actions": [{"tool": c["name"], "args": _args(c["arguments"]),
                         "result": _clip(results.get(c["id"], {}).get("content", ""), 800),
                         "error": results.get(c["id"], {}).get("is_error", False)}
                        for c in t["tool_calls"]],
        }
    return json.dumps(out, indent=1, ensure_ascii=False)


def terminal_actions(turns: list[dict[str, Any]], start: int = 1) -> tuple[str, int]:
    lines, k = [], 0
    for i, t in enumerate(turns, start):
        lines.append(f"-- Turn {i} --")
        results = {o["call_id"]: o for o in t["observations"]}
        for c in t["tool_calls"]:
            k += 1
            o = results.get(c["id"], {})
            err = "ERR " if o.get("is_error") else ""
            lines.append(f"[{k}] {c['name']} {_args(c['arguments'], 800)}")
            lines.append(f"    => {err}{_clip(o.get('content', ''), 400)}")
    return "\n".join(lines), k


def _complete(provider: Provider, prompt: str) -> str:
    text, _ = provider.summarize(prompt, 8192)
    return text


def _code(value: Any, valid: Any) -> str | None:
    """The one-letter label in a judge answer, or None when it is missing or not a valid code."""
    if isinstance(value, dict):
        value = value.get("Label")
    code = str(value or "").strip()[:1].upper()
    return code if code and code in valid else None


def _labels(provider: Provider, prompt: str, keys: list[str], valid: Any, what: str) -> list[str]:
    """Ask once, re-ask for whatever is missing or invalid, and refuse to invent the rest."""
    data = extract_json(_complete(provider, prompt))
    got = {k: _code(data.get(k), valid) for k in keys}
    if any(v is None for v in got.values()):
        again = extract_json(_complete(provider, prompt))
        got = {k: v or _code(again.get(k), valid) for k, v in got.items()}
    bad = [k for k, v in got.items() if v is None]
    if bad:
        raise ValueError(f"judge gave no valid label for {len(bad)} {what} after a retry "
                         f"(first: {', '.join(bad[:5])})")
    return [got[k] for k in keys]


def label_swe(turns: list[dict[str, Any]], provider: Provider) -> list[str]:
    labels: list[str] = []
    for s in range(0, len(turns), SWE_CHUNK):
        chunk = turns[s:s + SWE_CHUNK]
        prompt = fill(SWE_TURN_PROMPT, turns_json=swe_turns_json(chunk), n_turns=len(chunk))
        labels += _labels(provider, prompt, [str(i) for i in range(1, len(chunk) + 1)],
                          SWE_PHASES, "turns")
    return labels


def label_terminal(turns: list[dict[str, Any]], provider: Provider) -> list[list[str]]:
    """Per-turn lists of action labels."""
    per_turn: list[list[str]] = []
    s = 0
    while s < len(turns):
        chunk, n = [], 0
        while s < len(turns) and (not chunk or n + len(turns[s]["tool_calls"]) <= TERMINAL_CHUNK):
            n += len(turns[s]["tool_calls"])
            chunk.append(turns[s])
            s += 1
        block, n_actions = terminal_actions(chunk, start=s - len(chunk) + 1)
        flat: list[str] = []
        if n_actions:
            prompt = fill(TERMINAL_ACTION_PROMPT, actions_block=block, n_actions=n_actions)
            flat = _labels(provider, prompt, [f"Turn{k}" for k in range(1, n_actions + 1)],
                           TERMINAL_CODES, "actions")
        it = iter(flat)
        for t in chunk:
            per_turn.append([next(it) for _ in t["tool_calls"]])
    return per_turn


def diagnose_failure(meta: dict[str, Any], patch: str, turns: list[dict[str, Any]],
                  provider: Provider, tail_turns: int = 40) -> dict[str, str]:
    tail = turns[-tail_turns:]
    transcript = "\n".join(
        f"Turn {t['turn']}: {_clip(t.get('text') or '', 500)}\n" + "\n".join(
            f"  {c['name']} {_args(c['arguments'], 400)}" for c in t["tool_calls"])
        for t in tail)
    prompt = fill(FAILURE_STAGE_PROMPT, labels=", ".join(FAILURE_STAGES),
                  issue=meta.get("instruction", ""),
                  gold_files="\n".join(meta.get("gold_files", [])) or "(unknown)",
                  patch=_clip(source_only_patch(patch), 12000) or "(empty patch)",
                  transcript=_clip(transcript, 30000))
    data = extract_json(_complete(provider, prompt))
    label = data.get("label", "")
    return {"label": label if label in FAILURE_STAGES else None,
            "reason": str(data.get("reason", ""))}


TEST_PATH = re.compile(r"(^|/)(tests?|testing)/|(^|/)test_[^/]*\.py$|_test\.py$|"
                       r"(^|/)(repro|reproduce)[^/]*$|(^|/)conftest\.py$")


def source_only_patch(patch: str) -> str:
    """Keep only diffs of source files (drop tests and repro scripts), as the paper's judge saw."""
    chunks = re.split(r"(?m)^(?=diff --git )", patch)
    keep = []
    for c in chunks:
        m = re.match(r"diff --git a/(\S+) b/(\S+)", c)
        if m and TEST_PATH.search(m.group(2)):
            continue
        keep.append(c)
    return "".join(keep)


def termination(kind: str, labels: list[Any], resolved: bool | None) -> dict[str, bool]:
    if kind == "swe":
        flat = list(labels)
        no_edit = "F" not in flat
        at_loc = no_edit and all(x in ("L", "O") for x in flat)
    else:
        flat = [x for turn in labels for x in turn]
        no_edit = not any(x in ("C", "M") for x in flat)
        at_loc = no_edit and all(x in ("I", "S", "N", "G") for x in flat)
    return {"without_edit": no_edit, "stalled_at_localization": at_loc,
            "edited_unresolved": (not no_edit) and resolved is False}


def profile(kind: str, runs: list[list[Any]]) -> dict[str, Any]:
    """Fraction of runs active at each step, split by phase (Figures 8/9 and 32-39)."""
    if kind == "swe":
        seqs = [[SWE_PHASES[x] for x in r] for r in runs]
        phases = list(dict.fromkeys(SWE_PHASES.values()))
    else:
        seqs = [[TERMINAL_CODES[x] for turn in r for x in turn] for r in runs]
        phases = ["Understand", "Write code", "Verify", "Other"]
    if not seqs:
        return {}
    longest = max(len(s) for s in seqs)
    curve = []
    for i in range(longest):
        counts = {p: 0 for p in phases}
        for s in seqs:
            if i < len(s):
                counts[s[i]] += 1
        curve.append({p: counts[p] / len(seqs) for p in phases})
    return {"phases": phases, "median_length": median(len(s) for s in seqs),
            "active_fraction": curve}


def _run_dirs(paths: list[Path]) -> list[tuple[Path, dict[str, Any] | None]]:
    """Run dirs to judge; for an eval dir, only the rows the report selects (latest attempts)."""
    from .report import load_rows

    out: list[tuple[Path, dict[str, Any] | None]] = []
    for p in paths:
        if (p / "turns.jsonl").exists():
            out.append((p, None))
        elif (p / "results.jsonl").exists():
            out += [(Path(r["run_dir"]), r) for r in load_rows(p)
                    if r.get("run_dir") and (Path(r["run_dir"]) / "turns.jsonl").exists()]
        else:
            out += [(d.parent, None) for d in sorted(p.glob("**/turns.jsonl"))]
    return out


def judge_runs(paths: list[Path], provider: Provider, kind: str = "auto",
               failure_stage: bool = True) -> str:
    groups: dict[tuple[str, str, str], list[dict[str, Any]]] = {}
    for rd, row in _run_dirs(paths):
        turns = load_turns(rd)
        meta = json.loads((rd / "task.json").read_text()) if (rd / "task.json").exists() else {}
        res = json.loads((rd / "result.json").read_text()) if (rd / "result.json").exists() else {}
        model = (row and (row.get("requested_model") or row.get("model"))) or res.get(
            "model") or "model?"
        k = meta.get("kind", "swe") if kind == "auto" else kind
        resolved = meta.get("resolved")
        rec: dict[str, Any] = {"run_dir": str(rd), "kind": k, "turns": len(turns),
                               "resolved": resolved, "model": model}
        try:
            labels = label_swe(turns, provider) if k == "swe" else label_terminal(turns, provider)
            rec["labels"] = labels
            rec["termination"] = termination(k, labels, resolved)
            if failure_stage and k == "swe" and resolved is False:
                patch = (rd / "patch.diff").read_text() if (rd / "patch.diff").exists() else ""
                rec["failure_stage"] = diagnose_failure(meta, patch, turns, provider)
        except Exception as e:  # keep judging the remaining runs
            rec["error"] = f"{type(e).__name__}: {e}"
        (rd / "judge.json").write_text(json.dumps(rec, indent=1))
        setting = (row or {}).get("setting") or meta.get("setting", "run")
        groups.setdefault((model, setting, k), []).append(rec)
    lines = ["| model | setting | kind | labeled / runs | median len | w/o edit % | at loc % | "
             "edited-unres % | failure stages |", "|---|---|---|---|---|---|---|---|---|"]
    report: dict[str, Any] = {}
    for (model, setting, k), recs in sorted(groups.items()):
        ok = [r for r in recs if "labels" in r]
        prof = profile(k, [r["labels"] for r in ok])
        n = max(len(ok), 1)
        term = {key: 100 * sum(r["termination"][key] for r in ok) / n
                for key in ("without_edit", "stalled_at_localization", "edited_unresolved")}
        stages: dict[str, int] = {}
        for r in ok:
            label = (r.get("failure_stage") or {}).get("label")
            if label:
                stages[label] = stages.get(label, 0) + 1
        report[f"{model}|{setting}|{k}"] = {
            "profile": prof, "termination": term, "failure_stages": stages,
            "labeled": len(ok), "runs": len(recs),
            "errors": [r["error"] for r in recs if "error" in r]}
        lines.append(f"| {model} | {setting} | {k} | {len(ok)} / {len(recs)} | "
                     f"{prof.get('median_length', 0)} | "
                     f"{term['without_edit']:.1f} | {term['stalled_at_localization']:.1f} | "
                     f"{term['edited_unresolved']:.1f} | {stages or '-'} |")
    root = paths[0] if len(paths) == 1 and not (paths[0] / "turns.jsonl").exists() else None
    if root is not None:
        (root / "judge_report.json").write_text(json.dumps(report, indent=1))
        (root / "judge_report.md").write_text("\n".join(lines) + "\n")
    return "\n".join(lines)



def agreement(human_file: Path) -> dict[str, Any]:
    """Judge-vs-human agreement (Appendix C.2): raw agreement and Cohen's kappa per unit type.

    human_file maps run directories to {"labels": [...], "failure_stage": "..."} in the same
    shape judge.json uses (SWE: one label per turn; terminal: a list of labels per turn).
    """
    from .stats import cohen_kappa

    human = json.loads(Path(human_file).read_text())
    units: dict[str, tuple[list[str], list[str]]] = {}
    for run_dir, h in human.items():
        rec = json.loads((Path(run_dir) / "judge.json").read_text())
        kind = rec.get("kind", "swe")
        if "labels" in h and "labels" in rec:
            flat = (lambda x: [y for t in x for y in t]) if kind == "terminal" else list
            a, b = flat(h["labels"]), flat(rec["labels"])
            if len(a) != len(b):
                raise ValueError(f"{run_dir}: {len(a)} human labels vs {len(b)} judge labels")
            ha, ja = units.setdefault(f"{kind}_actions", ([], []))
            ha += a
            ja += b
        if h.get("failure_stage") and (rec.get("failure_stage") or {}).get("label"):
            ha, ja = units.setdefault("failure_stage", ([], []))
            ha.append(h["failure_stage"])
            ja.append(rec["failure_stage"]["label"])
    out = {}
    for unit, (a, b) in units.items():
        raw = sum(x == y for x, y in zip(a, b, strict=True)) / len(a)
        out[unit] = {"n": len(a), "raw_agreement": raw, "kappa": cohen_kappa(a, b)}
    n = sum(v["n"] for v in out.values())
    if n:
        out["overall"] = {
            "n": n,
            "raw_agreement": sum(v["raw_agreement"] * v["n"] for v in out.values()) / n,
            "weighted_kappa": sum(v["kappa"] * v["n"] for v in out.values() if "kappa" in v) / n,
        }
    return out
