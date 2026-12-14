from __future__ import annotations

import json
import math
from pathlib import Path


def project_insights(folders: list[Path]) -> dict:
    files = set()
    for folder in folders:
        if (folder / "state.json").is_file():
            files.add((folder / "state.json").resolve())
        else:
            files.update(p.resolve() for p in folder.glob("*/state.json")
                         if not p.is_symlink() and not p.parent.is_symlink())
    if not files:
        raise ValueError("no project state found")
    first = followup = review = total = unassigned = 0.0
    complete = True
    passed = milestones = first_pass = sent_back = unreviewed = visual = pending = 0
    rework = []

    def cost(record: dict) -> float:
        nonlocal complete
        value = record.get("cost_usd")
        if not isinstance(value, (float, int)) or not math.isfinite(value) or value < 0:
            complete = False
            return 0.0
        return value

    for file in sorted(files):
        state = json.loads(file.read_text())
        spent = float(state["spent_usd"])
        if not math.isfinite(spent) or spent < 0:
            raise ValueError(f"invalid total in {file}")
        total += spent
        complete &= not state.get("cost_unknown")
        assigned = 0.0
        for mid, record in state["milestones"].items():
            milestones += 1
            complete &= not record.get("running")
            passed += record.get("status") == "passed"
            pending += bool(record.get("pending_review"))
            unreviewed += bool(record.get("fix_unreviewed") and record.get("status") == "passed")
            builds = []
            for attempt in record.get("attempts", []):
                if (attempt.get("stop_reason") == "crashed"
                        and Path(attempt.get("run_dir", "")).name.startswith("review")):
                    amount = cost(attempt)
                    review += amount
                    assigned += amount
                else:
                    builds.append(attempt)
            if builds:
                first_pass += builds[0].get("passed") is True
                initial = cost(builds[0])
                extra = sum(cost(a) for a in builds[1:])
                first += initial
                followup += extra
                assigned += initial + extra
                if extra:
                    rework.append({"project": file.parent.name, "milestone": mid,
                                   "attempts": len(builds), "followup_usd": round(extra, 6)})
            reviews = record.get("reviews", [])
            sent_back += any(r.get("blocking") for r in reviews)
            visual += any(r.get("visual") and not r.get("unusable") for r in reviews)
            for entry in reviews:
                if not entry.get("skipped"):
                    amount = cost(entry)
                    review += amount
                    assigned += amount
        unassigned += max(0.0, spent - assigned)
        if assigned > spent + 1e-6:
            complete = False

    return {"projects": len(files), "recorded_milestones": milestones, "passed": passed,
            "first_check_passed": first_pass, "sent_back_by_review": sent_back,
            "pending_review": pending, "passed_with_unreviewed_fixes": unreviewed,
            "visually_reviewed": visual,
            "api_equivalent_usd": {"total": round(total, 6), "first_builds": round(first, 6),
                                   "followup_builds": round(followup, 6),
                                   "reviews": round(review, 6),
                                   "unassigned": round(unassigned, 6), "complete": complete},
            "largest_followups": sorted(rework, key=lambda r: -r["followup_usd"])[:5]}
