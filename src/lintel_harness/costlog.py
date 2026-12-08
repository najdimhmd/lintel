"""Rebuild what a run cost from its saved artifacts, after the process that ran it is gone."""

from __future__ import annotations

import contextlib
import json
import math
from pathlib import Path
from typing import Any

CHARGED = ("model_call", "summary_call", "model_call_failed", "summary_failed")


def _amount(x: Any) -> float | None:
    """A usable charge: a finite, non-negative number (not a bool)."""
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        return None
    try:
        v = float(x)
    except OverflowError:
        return None
    return v if math.isfinite(v) and v >= 0 else None


def cost_exact(row: dict[str, Any]) -> bool:
    """A results row's cost is exact only when flagged complete and a valid amount."""
    return row.get("cost_complete") is True and _amount(row.get("cost_usd")) is not None


def recorded_cost(run_dir: Path) -> tuple[float | None, bool]:
    """(cost, exact) from result.json, else the per-call events; a started run is never exact."""
    result = run_dir / "result.json"
    with contextlib.suppress(ValueError, OSError):
        if result.exists():
            data = json.loads(result.read_text())
            flag = data.get("cost_complete") if isinstance(data, dict) else None
            if isinstance(flag, bool) and "cost_usd" in data:
                raw = data["cost_usd"]
                if raw is None:
                    return None, flag  # an unpriced model
                if _amount(raw) is not None:
                    return _amount(raw), flag
            # a malformed result falls back to the events, and is never exact
    try:
        raw = (run_dir / "events.jsonl").read_bytes()
    except OSError:
        return None, False  # no usable log: a request may still have been billed
    total, seen = 0.0, False
    for line in raw.splitlines():
        with contextlib.suppress(ValueError):  # a torn last line is skipped, not fatal
            ev = json.loads(line.decode())
            if isinstance(ev, dict) and ev.get("type") in CHARGED:
                c = _amount(ev.get("cost_usd"))
                if c is not None:
                    total += c
                    seen = True
    return (total if seen else None), False  # an in-flight request may also have been billed


def saved_turns(run_dir: Path) -> int | None:
    with contextlib.suppress(ValueError, OSError):
        data = json.loads((run_dir / "result.json").read_text())
        turns = data.get("turns") if isinstance(data, dict) else None
        if isinstance(turns, int) and not isinstance(turns, bool) and turns >= 0:
            return turns
    return None
