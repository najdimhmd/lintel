from __future__ import annotations

import re
from dataclasses import dataclass


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    instructions: str
    reference: str
    version: str = "1"


CATALOG = {
    "interface": Skill(
        "interface", "Verify a coherent interface across screen sizes and input methods.",
        "Trace the main user journey from entry through its outcome. Use real content and shared "
        "type, spacing, colors and controls across routes. Check small screens first, including "
        "long translations, empty, loading and error states. Inspect actual rendered views when "
        "available and say which views you could not verify.", ""),
    "creative-direction": Skill(
        "creative-direction", "Develop a visual concept grounded in the audience and assets.",
        "Identify the audience, decision and primary action. Inventory approved assets. Study "
        "available references for hierarchy, pacing and interaction. If research is requested "
        "and available, compare relevant competitors and record sources. Do not invent research, "
        "claims or clients. Carry one distinctive visual idea through secondary pages. Prefer "
        "authentic imagery, purposeful space and short mobile copy. Check awkward crops, repeated "
        "decorations, placeholder art, inconsistent framing and abrupt section transitions.", ""),
    "motion": Skill(
        "motion", "Test interaction, continuity and reduced motion.",
        "Give movement a purpose tied to the product or a user action. Check the resting state, "
        "intermediate frames, interruption and completion. Preserve scrolling on touch devices, "
        "keyboard control and a reduced-motion path. Test the interaction and timing beyond "
        "still screenshots.", ""),
    "data-integrity": Skill(
        "data-integrity", "Preserve invariants across writes and migrations.",
        "State which totals, units and relationships must remain true. Test repeated requests, "
        "boundary values and rollback on failure with disposable data. Verify reconciliation "
        "against a separately calculated expectation where applicable.", ""),
    "debugging": Skill(
        "debugging", "Investigate a failure before changing its implementation.",
        "Reproduce the reported failure with a focused check. Trace the failing data across "
        "component boundaries and identify the cause. Change one hypothesis at a time. Verify "
        "the original failure and the nearby behavior after the fix. If the reproduction is "
        "inconsistent, collect evidence before making speculative changes. Keep logs free of keys.",
        "https://github.com/obra/superpowers/tree/main/skills/systematic-debugging"),
    "api-contracts": Skill(
        "api-contracts", "Build API boundaries with explicit contracts and useful failure modes.",
        "Define the request and response shapes before implementation. Validate types, sizes, "
        "and required fields at the boundary. Make repeated requests idempotent where they "
        "create work. Set timeouts, bound retries, and preserve cancellation. Test a successful "
        "request, invalid input, dependency failure, and repeated delivery. Return actionable "
        "errors. Reuse the repository's authentication and authorization checks.",
        "https://github.com/anthropics/skills/tree/main/skills/mcp-builder"),
    "postgres": Skill(
        "postgres", "Review PostgreSQL schema, migration, and query behavior.",
        "Inspect the existing schema and query patterns before changing them. Define data "
        "invariants with appropriate constraints. Consider transaction boundaries, locks, "
        "and migration compatibility with old application instances. Examine query plans "
        "before adding indexes. Bound connection use. Verify tenant boundaries where relevant. "
        "Test migration behavior on representative disposable data and preserve existing data.",
        "https://github.com/supabase/agent-skills/tree/main/skills/supabase-postgres-best-practices"),
}


def select(names: list[str] | tuple[str, ...]) -> list[Skill]:
    missing = set(names) - CATALOG.keys()
    if missing:
        raise ValueError("unknown skills: " + ", ".join(sorted(missing)))
    return [CATALOG[name] for name in dict.fromkeys(names)]


def project_skills(selected: tuple[str, ...], kind: str | None, task: str, *,
                   debugging: bool = False) -> tuple[str, ...]:
    names = list(selected)
    if kind == "api" or re.search(r"\b(?:REST API|OpenAPI|GraphQL)\b", task, re.I):
        names.append("api-contracts")
    if re.search(r"\b(?:PostgreSQL|Postgres|psql)\b", task, re.I):
        names.append("postgres")
    if debugging:
        names.append("debugging")
    return tuple(dict.fromkeys(names))


def instructions(names: list[str] | tuple[str, ...]) -> str:
    return "\n\n".join(f"Task skill: {s.name} (v{s.version})\n{s.instructions}"
                       for s in select(names))
