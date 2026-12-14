from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from .skills import project_skills

if TYPE_CHECKING:
    from .project import Milestone, Plan


@dataclass(frozen=True)
class Lesson:
    area: str
    pattern: str
    check: str


LESSONS = {
    "responsive": Lesson("interface", r"\b(mobile|viewport|horizontal overflow|clipped text)\b",
                         "Check the narrowest screen with long real labels for overflow and gaps."),
    "type": Lesson("interface", r"\b(fonts?|legib\w+|readab\w+|contrast|typography|rtl|arabic)\b",
                   "Check font loading, contrast and line breaks in each supported script."),
    "imagery": Lesson("interface", r"\b(placeholder\w*|stock photo|images?|photograph\w*|crop)\b",
                      "Verify every image matches its subject and survives the responsive crop."),
    "interaction": Lesson("interface", r"\b(animation\w*|motion|keyboard|focus|drag|touch)\b",
                          "Test keyboard, touch, scrolling and reduced motion on real controls."),
    "duplicate": Lesson("data", r"\b(duplicat\w*|idempoten\w*|double[- ]\w+|replay\w*)\b",
                        "Repeat a successful write and verify the resulting state and totals."),
    "atomicity": Lesson("data", r"\b(rollback|atomic|transaction\w*|concurren\w*|race)\b",
                        "Test a failure halfway through a write and two simultaneous updates."),
    "rounding": Lesson("data", r"\b(rounding|precision|decimals?|currency|float\w*)\b",
                       "Reconcile line items to totals at rounding boundaries."),
    "validation": Lesson("service", r"\b(invalid|malformed|validation|missing field)\b",
                         "Exercise invalid and missing inputs and verify no state was changed."),
    "pagination": Lesson("service", r"\b(paginat\w*|cursor|offset)\b",
                         "Test page boundaries for skipped and duplicated records."),
    "regression": Lesson("general", r"\b(regression|untested|missing test|no test)\b",
                         "Verify the regression test fails against the original."),
}


def learned_checks(state: dict) -> Counter[str]:
    counts: Counter[str] = Counter()
    for record in state.get("milestones", {}).values():
        if (not isinstance(record, dict) or record.get("status") != "passed"
                or record.get("fix_unreviewed") or record.get("pending_review")):
            continue
        reviews = record.get("reviews")
        if not isinstance(reviews, list) or len(reviews) < 2:
            continue
        last = reviews[-1]
        if (not isinstance(last, dict) or last.get("blocking") != [] or last.get("unusable")
                or last.get("skipped") or last.get("stop_reason") != "completed"):
            continue
        hits = set()
        for review in reviews[:-1]:
            if (not isinstance(review, dict) or review.get("unusable")
                    or not isinstance(review.get("blocking"), list)):
                continue
            for item in review["blocking"]:
                if isinstance(item, dict) and isinstance(item.get("problem"), str):
                    problem = item["problem"][:2000]
                    hits.update(k for k, rule in LESSONS.items()
                                if re.search(rule.pattern, problem, re.I))
        counts.update(sorted(hits))
    return counts


def read_lessons(folders: list[Path]) -> Counter[str]:
    counts: Counter[str] = Counter()
    if any(folder.is_symlink() for folder in folders):
        raise ValueError("choose a project state directory without links")
    for folder in dict.fromkeys(p.resolve() for p in folders):
        path = folder / "state.json"
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 8_000_000:
            raise ValueError(f"cannot load project lessons from {folder}")
        state = json.loads(path.read_bytes())
        if not isinstance(state, dict) or not isinstance(state.get("milestones"), dict):
            raise ValueError(f"invalid project state in {folder}")
        counts.update(learned_checks(state))
    return counts


STRATEGIES = {
    "build": "Trace the existing flow, implement one complete change and verify its outcome.",
    "design": "Compare two compositions against the brief and existing screens. Choose one "
              "before building. Verify the primary task on desktop and phone.",
    "repair": "Reproduce each blocker, fix its cause and rerun the full check.",
    "diagnose": "Isolate the first failure, reproduce it and fix the cause.",
    "replan": "The same check failed on unchanged work. Discard the prior hypothesis. Isolate "
              "the smallest failing input, inspect the boundary it crosses and test a new cause.",
    "resume": "Inspect the partial changes and rerun the nearest check before continuing.",
    "review": "Verify the actual changes independently and identify concrete regressions.",
}


@dataclass(frozen=True)
class Direction:
    strategy: str
    skills: tuple[str, ...]
    checks: tuple[str, ...]

    def record(self) -> dict:
        return asdict(self)

    def prompt(self) -> str:
        lines = [STRATEGIES[self.strategy]]
        if self.checks:
            lines.append("Regression checks from prior reviews, where relevant:")
            lines.extend("- " + LESSONS[k].check for k in self.checks)
        return "\n".join(lines) + "\n\n"


def direct(plan: Plan, milestone: Milestone, record: dict, selected: tuple[str, ...],
           lessons: Counter[str], *, review: bool = False, brief: str = "") -> Direction:
    text = "\n".join((milestone.title, milestone.task, *milestone.criteria))
    skills = list(project_skills(selected, plan.kind, text))
    interface = bool(milestone.preview or re.search(
        r"\b(ui|landing page|homepage|hero|frontend|layout|typography|visual design|responsive|"
        r"component|navigation|animation|css|stylesheet|dashboard|rtl)\b", text, re.I))
    if plan.kind in {"site", "portfolio", "store"} and not re.search(
            r"\b(backend|server|database|migration|endpoint|api)\b", text, re.I):
        interface = True
    areas = {"general"}
    if interface or "interface" in skills:
        areas.add("interface")
        skills.append("interface")
        if plan.kind in {"site", "portfolio", "store"}:
            skills.append("creative-direction")
        if re.search(r"\b(animation\w*|motion|drag|transition\w*|3d|scroll\w*)\b",
                     text + "\n" + brief, re.I):
            skills.append("motion")
    if "api-contracts" in skills or re.search(r"\b(api|endpoint|service)\b", text, re.I):
        areas.add("service")
    if (plan.kind == "books" or "postgres" in skills
            or re.search(r"\b(database|migration|transaction|ledger|invoice|inventory)\b",
                         text, re.I)):
        areas.update({"data", "service"})
        skills.append("data-integrity")
    checks = tuple(k for k, _ in lessons.most_common()
                   if k in LESSONS and LESSONS[k].area in areas)[:3]
    attempts = record.get("attempts") or []
    if review:
        strategy = "review"
    elif record.get("cut_short"):
        strategy = "resume"
    elif attempts and attempts[-1].get("repeat", 0) >= 2:
        strategy = "replan"
    elif record.get("review_findings"):
        strategy = "repair"
    elif record.get("last_failure"):
        strategy = "diagnose"
    else:
        strategy = "design" if interface else "build"
    if strategy in ("diagnose", "repair", "replan"):
        skills.append("debugging")
    return Direction(strategy, tuple(dict.fromkeys(skills)), checks)


_ERROR = re.compile(
    r"\b(?:\w*Error|\w*Exception|FAIL(?:ED|URE)?|panic|fatal|Traceback)\b|^[ \t]*E[ \t]+assert\b",
    re.I | re.M)
_DURATION = re.compile(r"(?<=\bin )\d+(?:\.\d+)?s\b|(?<=\()\d+(?:\.\d+)?ms(?=\))")


def failure_excerpt(output: str, limit: int) -> str:
    """Preserve the first diagnostic and the final summary within one context budget."""
    if len(output) <= limit:
        return output
    tail = len(output) - limit
    match = _ERROR.search(output, 0, tail)
    if not match or limit < 128:
        return output[-limit:]
    start = max(0, match.start() - min(limit // 8, 360))
    gap = "\n[… intervening output omitted …]\n"
    end = start + limit // 2
    return output[start:end] + gap + output[-(limit - len(gap) - (end - start)):]


def track_failure(attempts: list[dict], tree: str, scope: str, failure: str) -> int:
    # Timing noise in test summaries must not buy another identical retry.
    stable = _DURATION.sub("<duration>", failure)
    signature = hashlib.sha256(json.dumps([tree, scope, stable]).encode()).hexdigest()
    previous = attempts[-2] if len(attempts) > 1 else {}
    count = previous.get("repeat", 1) + 1 if previous.get("failure_id") == signature else 1
    attempts[-1].update(failure_id=signature, repeat=count)
    return count
