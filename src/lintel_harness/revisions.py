"""User-reviewed dependency graph, compiled into sequential project milestones."""
import hashlib
import json
from copy import deepcopy


def graph(plan):
    rows = deepcopy(plan["milestones"])
    for i, row in enumerate(rows):
        row["after"] = [rows[i-1]["id"]] if i else []
    return rows


def waves(rows):
    pending = {row["id"]: set(row["after"]) for row in rows}
    if len(pending) != len(rows):
        raise ValueError("Duplicate milestone ID.")
    result = []
    while pending:
        ready = [key for key, deps in pending.items() if not deps]
        if not ready:
            raise ValueError("Dependency cycle or missing milestone.")
        result.append(ready)
        for key in ready:
            del pending[key]
        for deps in pending.values():
            deps.difference_update(ready)
    return result


def redirect(rows, source, target):
    for row in rows:
        if source in row["after"]:
            if row.get("locked"):
                raise ValueError("Unlock affected downstream milestones first.")
            row["after"] = list(dict.fromkeys(target if k == source else k for k in row["after"]))


def regenerate(d, plan):
    old = d.get("stages", [])
    locked = {r["id"]: r for r in old if r.get("locked")}
    rows = graph(plan)
    keys = {r["id"] for r in rows}
    for i, row in enumerate(old):
        if row["id"] in locked and row["id"] not in keys:
            rows.insert(i, row)
    d["stages"] = [locked.get(row["id"], row) for row in rows]
    waves(d["stages"])


def revise(d, body, plan):
    rows = d.setdefault("stages", graph(plan))
    before = deepcopy(rows)
    op, key = body.get("op"), body.get("stage")
    row = next((r for r in rows if r["id"] == key), None)
    value = body.get("value")
    if op == "note":
        if not isinstance(value, str) or len(value) > 2000:
            raise ValueError("Use at most 2,000 characters for a note.")
        d.setdefault("notes", []).append({"revision": d["rev"]+1, "text": value})
    elif op == "regenerate":
        regenerate(d, plan)
    elif op == "approve":
        d["approved"] = d["rev"]+1
    elif not row:
        raise ValueError("Choose a milestone.")
    elif op == "lock":
        row["locked"] = not row.get("locked")
    elif row.get("locked"):
        raise ValueError("Unlock the milestone before editing.")
    elif op == "optional":
        row["optional"] = not row.get("optional")
    elif op == "criteria":
        if not isinstance(value, str) or not value.strip() or len(value) > 6000:
            raise ValueError("Enter criteria up to 6,000 characters.")
        row["criteria"] = [line.strip() for line in value.splitlines() if line.strip()]
    elif op == "after":
        if not isinstance(value, list) or not all(isinstance(k, str) for k in value):
            raise ValueError("Select prerequisite milestones.")
        row["after"] = list(dict.fromkeys(value))
    elif op == "split":
        if len(rows) >= 50 or not isinstance(value, str) or not 0 < len(value.strip()) <= 4000:
            raise ValueError("Enter a follow-up task. Maximum 50 milestones.")
        suffix = 2
        while any(r["id"] == f"{key}-{suffix}" for r in rows):
            suffix += 1
        new = f"{key}-{suffix}"
        redirect(rows, key, new)
        follow = {**row, "id": new, "title": value[:80], "task": value,
                  "after": [key], "criteria": [value]}
        rows.insert(rows.index(row)+1, follow)
    elif op == "merge" and rows.index(row)+1 < len(rows):
        other = rows[rows.index(row)+1]
        if other.get("locked"):
            raise ValueError("Unlock the adjacent milestone first.")
        row["after"] = list(dict.fromkeys(k for k in row["after"]+other["after"]
                                         if k not in (key, other["id"])))
        row["task"] += "\n"+other["task"]
        row["criteria"] += other["criteria"]
        row["optional"] = row.get("optional", False) and other.get("optional", False)
        rows.remove(other)
        redirect(rows, other["id"], key)
    else:
        raise ValueError("Unknown revision action.")
    waves(d["stages"])
    if op != "approve":
        d.pop("approved", None)
    if before != d["stages"]:
        d["previous_stages"] = before


def present(d, plan):
    rows = d.get("stages") or graph(plan)
    prior = d.get("previous_stages", rows)
    old = {r["id"]: r for r in prior}
    current = {r["id"]: r for r in rows}
    order = waves(rows)
    impacted = {r["id"] for r in rows if r.get("optional")}
    for group in order:
        for key in group:
            if impacted.intersection(current[key]["after"]):
                impacted.add(key)
    include = [k for group in order for k in group if k not in impacted]
    if not include:
        raise ValueError("Keep at least one required milestone.")
    compiled = {**plan, "milestones": [
        {k: v for k, v in current[mid].items() if k not in {"after", "locked", "optional"}}
        for mid in include]}
    content = json.dumps(compiled, ensure_ascii=False, sort_keys=True, indent=2)
    changes = {k: "added" if k not in old else "removed" if k not in current else "edited"
               for k in sorted(old.keys() | current.keys()) if old.get(k) != current.get(k)}
    return dict(stages=rows, plan=compiled, changes=changes, excluded=sorted(impacted),
                waves=order, previous_waves=waves(prior),
                digest=hashlib.sha256(content.encode()).hexdigest(), export=content)
