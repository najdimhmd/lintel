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
