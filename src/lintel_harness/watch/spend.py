"""Local, itemized Workspace estimates. Never expose event text in the ledger."""

import math
from pathlib import Path

from ..providers.pricing import Price
from .studio import KEY, read_json


def estimate(messages, model):
    costs = []
    for message in messages:
        result = message.get("result") or {}
        if (message.get("role") == "user" and message.get("options", {}).get("model") == model
                and result.get("cost_complete", True) and result.get("cost_usd") is not None):
            costs.append(result["cost_usd"])
    return sum(costs[-10:]) / len(costs[-10:]) if costs else None


def ledger(studio, sid):
    workspace = studio.session(sid)["workspace"]
    rows, quotas, runs = [], {}, []
    for path in studio.root.glob("*/session.json"):
        key = path.parent.name
        if not KEY.fullmatch(key) or path.parent.is_symlink() or path.is_symlink():
            continue
        state = read_json(path)
        if not state or state.get("workspace") != workspace:
            continue
        for m in state["messages"]:
            if m["role"] != "user" or not KEY.fullmatch(m.get("id", "")):
                continue
            result = m.get("result") or {}
            options = m.get("options", {})
            pricing = result.get("pricing") or {}
            model = pricing.get("model") or options.get("model") or "Unknown"
            base = dict(session=key, task=m["id"], model=model, time=m.get("started") or m["time"],
                        provider=options.get("provider", "Unknown"))
            rate = pricing.get("rates")
            price = Price(**rate) if rate else None
            offset, charges = 0, []
            while not m.get("project_id"):
                page = studio.events(key, m["id"], offset)
                for event in page["events"]:
                    kind = event.get("type")
                    if kind not in ("model_call", "summary_call", "model_call_failed",
                                    "summary_failed"):
                        continue
                    when = event.get("time") or base["time"]
                    reset = event.get("quota_reset")
                    if isinstance(reset, (float, int)) and math.isfinite(reset):
                        provider = base["provider"]
                        if when >= quotas.get(provider, {}).get("time", 0):
                            quotas[provider] = dict(reset=reset, time=when)
                    row = dict(base, time=when, turn=event.get("turn") or event.get("id")
                               or len(charges)+1, kind=kind, cost=event.get("cost_usd"))
                    row["model"] = event.get("served_by") or model
                    if price and row["model"] == model:
                        u = event.get("usage") or {}
                        ordinary, cached = u.get("input_tokens", 0), u.get("cache_read", 0)
                        i, _, cr, *_ = price.rates(ordinary+cached+u.get("cache_write", 0))
                        row.update(input=ordinary*i/1e6, cached=cached*cr/1e6,
                                   savings=cached*(i-cr)/1e6)
                    charges.append(row)
                if not page.get("more") or page["offset"] <= offset:
                    break
                offset = page["offset"]
            actual = result.get("cost_usd")
            if not charges and (result or m["status"] not in ("queued", "running", "cancelled")):
                charges.append(dict(base, turn=None, kind="run", cost=actual))
            elif actual is not None:
                balance = actual - sum(c["cost"] or 0 for c in charges)
                if balance > 1e-8:
                    charges.append(dict(base, turn=None, kind="other", cost=balance))
            if result.get("cost_complete") is False and all(c["cost"] is not None for c in charges):
                charges.append(dict(base, turn=None, kind="unpriced", cost=None))
            rows.extend(charges)
            if charges:
                runs.append(dict(base, actual=actual, estimate=m.get("preflight_usd"),
                                 partial=result.get("cost_complete") is False))
    return dict(rows=sorted(rows, key=lambda r: r["time"]), quotas=quotas,
                runs=sorted(runs, key=lambda r: r["time"], reverse=True),
                repository=Path(workspace).name)
