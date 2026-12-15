"""Project mode: build a repo milestone by milestone, each gated by a done-check and committed."""

from __future__ import annotations

import contextlib
import dataclasses
import errno
import fcntl
import hashlib
import json
import math
import os
import re
import secrets
import select
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import threading
import time
import tomllib
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .brief import Brief
from .config import HarnessConfig, ModelConfig, shipped
from .costlog import recorded_cost
from .director import (Direction, direct, failure_excerpt, learned_checks, read_lessons,
                       track_failure)
from .environments.base import withhold_env
from .environments.docker import DockerError
from .terminal import open_terminal
from .trajectory import write_new as _write_new

# no hook, no monitor, and no git started inside a repository an agent made in the workspace
GIT_SAFE = ["-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null",
            "-c", "diff.ignoreSubmodules=dirty", "-c", "diff.submodule=short",
            "-c", "color.ui=false"]
# said on the command too: a submodule's own `ignore` setting outranks the config, not the option
NO_SUBMODULES = {"status", "diff", "show"}
PLAN_KEYS = {"name", "goal", "specs", "protect", "milestone", "milestones", "rules", "review",
             "kit", "rules_files", "commit", "notes_file", "final", "final_timeout", "recheck",
             "kind", "design"}
# what a plan builds: its rule packs, whether it has screens, whether the kit is its default
KINDS: dict[str, tuple[tuple[str, ...], bool, bool]] = {
    "site": (("screens", "site"), True, False),
    "store": (("screens", "store", "going-live"), True, False),
    "portfolio": (("screens", "portfolio"), True, False),
    "app": (("screens", "app", "going-live"), True, False),
    "game": (("screens", "game"), True, False),
    "dashboard": (("ui",), True, True),
    "books": (("ui", "system-of-record", "going-live"), True, True),
    "api": (("api", "going-live"), False, False),
    "cli": (("cli",), False, False),
}
MILESTONE_KEYS = {"id", "title", "task", "task_file", "done", "checkpoint", "retries", "timeout",
                  "protect", "max_steps", "review", "commit", "preview", "criteria"}
COMMIT_TEMPLATE = "{id}: {title}"
# agent instruction files a repository may carry; the builder is given whichever exist
REPO_RULE_FILES = ("CLAUDE.md", ".claude/CLAUDE.md", "AGENTS.md", ".cursor/rules/*.mdc",
                   ".kiro/steering/*.md", ".github/copilot-instructions.md")
REPO_RULE_BYTES = 1_000_000  # the most that is read of one rule file a repository carries
RULES_LIMIT = 80_000  # characters of owner rules a prompt carries; LINTEL_RULES_LIMIT overrides
TAIL = 4000
UNCHECKED = "not checked yet"  # an attempt's verdict until its done-check has ended
NOTE_CHARS = 1200  # of each finished milestone's own summary, carried into later prompts
NOTES_FULL = 6  # newest finished milestones carried at that length; older ones get one line
NOTE_LINE = 160
ALIVE, BEAT_S = "alive.json", 2.0  # the file a run in progress keeps fresh, and how often
ANSWER = "answer-{}.json"  # one file per question: an answer is only ever for its own
ASK_TEXT = 16000  # most bytes of a question in the beat; a longer one is approved in the terminal
ASKS = {"approve": "\nApprove? [y/N] ", "checkpoint": "\nContinue to the next milestone? [y/N] "}
INFRA_RETRIES = 2  # attempts cut short by the model backend, on top of a milestone's retries
NO_SPACE = re.compile(r"no space left on device|database or disk is full|"
                      r"not enough space on the disk", re.I)  # the systems' own words only
LOW_SPACE = 2**30  # a check that says the disk filled is believed only if free space fell this low
DISK_FULL = "the disk filled up during the check"


class _LowWater:
    """The least free space on the workspace's and the temp folder's disks while a check runs."""

    def __init__(self, *paths: Path | str) -> None:
        self.paths, self.least, self._done = paths, None, threading.Event()
        self._watch = threading.Thread(target=self._run, daemon=True)

    def _look(self) -> None:
        for path in self.paths:
            with contextlib.suppress(OSError):
                free = shutil.disk_usage(path).free
                self.least = free if self.least is None else min(self.least, free)

    def _run(self) -> None:
        while not self._done.wait(1.0):
            self._look()

    def __enter__(self) -> _LowWater:
        self._look()
        self._watch.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._done.set()
        self._watch.join(5)
        self._look()

    def filled(self, output: str) -> bool:
        """Whether a failure was the disk filling up: said so, and seen."""
        return bool(NO_SPACE.search(output)) and self.least is not None and self.least < LOW_SPACE


def _no_space(ws: Path, during: str) -> str:
    """Why a check that ran out of disk judged nothing, and what to do."""
    try:
        free = f"{shutil.disk_usage(ws).free / 2**30:.1f} GB is free now"
    except OSError:
        free = "the free space could not be read"
    return (f"the disk filled up during {during}, so it judged nothing about the work ({free}, "
            "and a check can need more while it runs). Free some space and run the same command "
            "again")
INFRA_KINDS = ("flagged", "transient", "fatal")
# what passing checks did not catch in real builds; a plan's own `rules` are added after these
WORKING_RULES = [
    "The check is a floor, not the task: build everything the task and goal ask for, also where "
    "no test looks.",
    "Reuse what earlier milestones built instead of writing a second version of the same logic.",
    "If you leave a stub or placeholder, name it in your summary. When this milestone builds what "
    "an earlier stub stood in for, wire it in everywhere that stub is used.",
    "Fail loudly: a missing input, an unknown unit or a cut-off or refused reply from another "
    "service is an error or a logged warning, never a silent default or a reported success.",
    "Expected errors get a clean message; unexpected ones keep their traceback on stderr.",
    "A test you may not change that contradicts the task is not worked around: build what the "
    "task says, and name the test and the contradiction in your summary for a person to settle.",
    "Every outbound network call has a timeout.",
    "A screen follows the design direction the plan, its specs or the owner's rules give, and "
    "the brand's own logo, colours and type where there is a brand. With none given, the first "
    "milestone that draws a screen chooses one direction that fits the subject and the people it "
    "is for, keeps its colours, type and spacing in one place, and writes the choice in the "
    "notes; every later screen keeps to it.",
    "A screen is built for a phone first (344px to 430px wide) and then a desktop: no sideways "
    "scroll, nothing clipped, tap targets a thumb can hit, a few large blocks rather than many "
    "small widgets. You cannot see it, so run whatever layout check the project or its UI kit "
    "provides and report its result; never call a screen done because its tests pass.",
    "Anything that will run on a server is built ready to run there: capped logs, a restart "
    "policy, a health check, a nightly backup, every setting documented, and no secret given to "
    "a process that does not use it.",
]

# what the reviewer looks for, in order; the builder is shown the same list before it finishes
REVIEW_CHECKS = [
    "Something the task or the goal asks for that the code does not do, or does only in the exact "
    "shape the check looks at.",
    "Stubs, placeholders and \"not implemented\" paths left behind, including ones from earlier "
    "milestones that this milestone's work should now have replaced.",
    "Wrong results. Run the code with inputs the check never uses: other dates, empty data, bad "
    "input, options in a different order, a larger or dirtier dataset.",
    "Silent failure: a missing input turned into a default, a swallowed error, a failed or cut-off "
    "call to another service reported as success, a network call with no timeout.",
    "Logic written a second time instead of reused, where the two copies can disagree.",
    "Security and privacy problems.",
    "For a screen: whether it follows the design direction and rules below (type, colours, "
    "spacing, phone layout) and, where the project has a UI kit, uses the kit's components "
    "without restyling them. Run the project's layout audit (in `ui-kit/` or `ui-audit/`) if it "
    "has one and report what it says. Verify English forms start on the left, including "
    "amounts, and reject nonnumeric money values. Test requested RTL locales separately. "
    "You cannot see the page; say which of those you could not "
    "check.",
]


BUILDER_CHECKS = REVIEW_CHECKS[:-1]  # the screen check reaches builders as working rules


def _review_rounds(rec: dict[str, Any]) -> int:
    """Reviews that sent this milestone back; an interrupted or clean review is not one."""
    return rec.get("review_rounds", 1 if rec.get("review_findings") else 0)


def _numbered(items: list[str]) -> str:
    return "\n".join(f"{n}. {c}" for n, c in enumerate(items, 1))


REVIEW_PROMPT = """You are reviewing work another engineer has just finished, before it is \
committed. You did not write it. Find real defects. Do not fix anything: every change you make to \
the repository is thrown away when you finish.

{goal}The milestone that was just built ({position}): {mid}: {title}

{task}

Its done-check already passes, so that is not in question:
    {done}

What changed (see it all with `git diff --cached {base}`):
{stat}

Look for these, in this order:
""" + _numbered(REVIEW_CHECKS).replace("{", "{{").replace("}", "}}") + """

Confirm a defect by running something where that is cheap. Report only what you ran or can point \
to exactly. Leave out style, naming and anything you merely would have done differently.

End your reply with one JSON object in a ```json block, in this shape:
{{"blocking": [{{"where": "path:line", "problem": "what is wrong", "evidence": "what you ran or \
read, and what it showed"}}], "later": []}}
- "blocking": defects the builder must fix before this milestone is committed: the task is not \
met, a result is wrong, data can be lost, or something is unsafe.
- "later": the same shape, for real problems that can wait or that need a person to decide, such \
as a task that can be read two ways.
Use empty lists when you found nothing."""

# exit codes
DONE, FAILED, AWAITING_REVIEW, OVER_BUDGET, STOPPED = 0, 1, 2, 3, 4



def _put(path: Path, text: str) -> None:
    """Write a file so that whoever reads it sees the old one or the whole new one."""
    tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    _write_new(tmp, text.encode())  # never through a link left at the temporary name
    os.replace(tmp, path)


def _fresh_dir(parent: Path, name: str) -> Path:
    """A run dir never used before, so a redo cannot inherit an older attempt's result.json."""
    d, n = parent / name, 2
    while d.exists():
        d, n = parent / f"{name}-r{n}", n + 1
    return d

class ProjectError(Exception):
    pass


class CheckBlocked(ProjectError):
    pass


class DownloadDeclined(CheckBlocked):
    pass


@dataclass
class Milestone:
    id: str
    title: str
    task: str
    done: str
    checkpoint: bool = False
    retries: int = 1
    timeout: int = 900
    protect: list[str] = field(default_factory=list)
    max_steps: int | None = None
    review: bool | None = None  # None: follow the plan
    commit: str | None = None  # this milestone's commit subject, instead of the template
    preview: str | None = None  # command that writes screenshots into $LINTEL_PREVIEW_DIR
    criteria: list[str] = field(default_factory=list)  # what must be true, each proven by a test

    def digest(self) -> str:
        said = [self.task, self.done] + ([self.criteria] if self.criteria else [])
        return hashlib.sha256(json.dumps(said).encode()).hexdigest()[:12]


@dataclass
class Plan:
    name: str
    goal: str
    specs: list[str]
    protect: list[str]
    milestones: list[Milestone]
    path: Path
    rules: list[str] = field(default_factory=list)
    review: bool = True  # only when the run has reviewing switched on
    rules_files: list[str] = field(default_factory=list)
    commit: str | None = None  # commit subject template with {id} and {title}
    kit: bool | str | None = None  # true: the shipped UI kit; a folder: that kit; false: none
    kind: str | None = None  # one of KINDS: brings its rule packs and its defaults
    design: str | None = None  # the look the screens are built to, in words or as links
    notes_file: str | None = None  # a file in the repository the builders keep for each other
    final: list[str] = field(default_factory=list)  # checks run on the finished work, at the end
    final_timeout: int = 1800
    recheck: bool = True  # at the end every milestone's done-check runs again on the finished work


def load_plan(path: Path) -> Plan:
    path = Path(path).resolve()
    text = path.read_text()
    try:
        raw = json.loads(text) if path.suffix == ".json" else tomllib.loads(text)
    except (ValueError, tomllib.TOMLDecodeError) as e:
        raise ProjectError(f"{path.name}: {e}") from e
    unknown = set(raw) - PLAN_KEYS
    if unknown:
        raise ProjectError(f"{path.name}: unknown keys {sorted(unknown)}")
    items = raw.get("milestone") or raw.get("milestones") or []
    if not items:
        raise ProjectError(f"{path.name}: no [[milestone]] entries")
    milestones, seen = [], set()
    for i, m in enumerate(items, 1):
        where = f"{path.name} milestone {i}"
        unknown = set(m) - MILESTONE_KEYS
        if unknown:
            raise ProjectError(f"{where}: unknown keys {sorted(unknown)}")
        mid = m.get("id", "")
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", str(mid)):
            raise ProjectError(f"{where}: id must be letters, digits, '.', '_' or '-'")
        if mid in seen:
            raise ProjectError(f"{where}: duplicate id {mid!r}")
        seen.add(mid)
        if ("task" in m) == ("task_file" in m):
            raise ProjectError(f"{where} ({mid}): give exactly one of task or task_file")
        task = m["task"] if "task" in m else (path.parent / m["task_file"]).read_text()
        if not str(m.get("done", "")).strip():
            raise ProjectError(f"{where} ({mid}): done (the check command) is required")
        retries, timeout = m.get("retries", 1), m.get("timeout", 900)
        if not isinstance(retries, int) or retries < 0:
            raise ProjectError(f"{where} ({mid}): retries must be a whole number >= 0")
        if not isinstance(timeout, int) or timeout < 1:
            raise ProjectError(f"{where} ({mid}): timeout must be a whole number of seconds")
        preview = str(m["preview"]).strip() if m.get("preview") else None
        milestones.append(Milestone(
            id=mid, title=m.get("title", mid), task=task.strip(), done=m["done"].strip(),
            # screenshots nobody looks at prove nothing, so a preview always stops for review
            checkpoint=bool(m.get("checkpoint", False)) or bool(preview), retries=retries,
            timeout=timeout,
            protect=list(m.get("protect", [])), max_steps=m.get("max_steps"),
            review=m.get("review"), commit=m.get("commit"), preview=preview,
            criteria=_strings(m.get("criteria", []), f"{where} ({mid}): criteria")))
    rules, files = raw.get("rules", []), raw.get("rules_files", [])
    for key, value in (("rules", rules), ("rules_files", files)):
        if not isinstance(value, list) or not all(isinstance(r, str) for r in value):
            raise ProjectError(f"{path.name}: {key} must be a list of strings")
    if raw.get("commit") is not None:
        commit_subject(str(raw["commit"]), milestones[0])  # a bad template fails here, not later
    notes = _notes_path(path, raw.get("notes_file"), list(raw.get("protect", [])) + [
        g for m in milestones for g in m.protect])
    final = raw.get("final", [])
    final = _strings([final] if isinstance(final, str) else final, f"{path.name}: final")
    final_timeout = raw.get("final_timeout", 1800)
    if not isinstance(final_timeout, int) or isinstance(final_timeout, bool) or final_timeout <= 0:
        raise ProjectError(f"{path.name}: final_timeout must be a whole number of seconds > 0")
    if not isinstance(raw.get("recheck", True), bool):
        raise ProjectError(f"{path.name}: recheck must be true or false")
    kind = raw.get("kind")
    if kind is not None and kind not in KINDS:
        raise ProjectError(f"{path.name}: kind must be one of {', '.join(KINDS)}; got {kind!r}")
    design = raw.get("design")
    if design is not None and (not isinstance(design, str) or not design.strip()):
        raise ProjectError(f"{path.name}: design must be text saying how the screens should look")
    return Plan(name=raw.get("name", path.stem), goal=raw.get("goal", "").strip(),
                specs=list(raw.get("specs", [])), protect=list(raw.get("protect", [])),
                milestones=milestones, path=path, rules=rules,
                review=bool(raw.get("review", True)), rules_files=files,
                commit=raw.get("commit"), kit=_kit(raw.get("kit"), path), kind=kind,
                design=design,
                notes_file=notes, final=final, final_timeout=final_timeout,
                recheck=raw.get("recheck", True))


def _kit(value: Any, plan: Path) -> bool | str | None:
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, str) and value.strip():
        return str((plan.parent / Path(value.strip()).expanduser()).resolve())
    raise ProjectError(f"{plan.name}: kit must be true, false or the folder of a UI kit")


def kind_packs(plan: Plan, kit: bool | None = None) -> list[str]:
    """The shipped rule packs the plan's kind brings, named as a rules file would name them."""
    names = KINDS[plan.kind][0] if plan.kind else ()
    if not (wants_kit(plan) if kit is None else kit):  # the ui pack builds from a kit not there
        names = tuple("screens" if n == "ui" else n for n in names)
    return [f"pack:{name}" for name in names]


def wants_kit(plan: Plan) -> bool:
    """Whether the plan asks for a UI kit, by name or through its kind's default."""
    if plan.kit is None:
        return bool(plan.kind and KINDS[plan.kind][2])
    return plan.kit is not False


def has_screens(plan: Plan) -> bool:
    return bool(plan.kind and KINDS[plan.kind][1])


def _strings(value: Any, what: str) -> list[str]:
    if not isinstance(value, list) or not all(isinstance(s, str) and s.strip() for s in value):
        raise ProjectError(f"{what} must be a list of non-empty strings")
    return [s.strip() for s in value]


def commit_subject(template: str, m: Milestone) -> str:
    try:
        subject = template.format(id=m.id, title=m.title).strip()
    except (KeyError, IndexError, ValueError) as e:
        raise ProjectError(f"commit template {template!r} is not usable ({e}); it may use {{id}} "
                           "and {title}") from e
    if not subject or "\n" in subject:
        raise ProjectError(f"commit template {template!r} must give one non-empty line")
    return subject


def _section(text: str, heading: str, source: str) -> str:
    """The markdown section whose heading contains `heading`, up to the next one at its level."""
    lines = text.splitlines()
    for i, line in enumerate(lines):
        m = re.match(r"(#{1,6})\s+(.*)", line)
        if m and heading.strip().lower() in m.group(2).lower():
            level, end = len(m.group(1)), len(lines)
            for j in range(i + 1, len(lines)):
                nxt = re.match(r"(#{1,6})\s", lines[j])
                if nxt and len(nxt.group(1)) <= level:
                    end = j
                    break
            return "\n".join(lines[i:end]).strip()
    raise ProjectError(f"rules file {source} has no section with {heading!r} in its heading")


SHIPPED_RULES = shipped("rules")
NAMED = r"(?:api[_-]?key|token|secret|password|passwd|pwd)"
SECRETS = [(re.compile(r"(://[^/\s:@]+:)[^@\s/]+@"), r"\1***@"),
           (re.compile(rf"(?i)\b({NAMED}\w*[\"']?\s*[=:]\s*)[\"']?(?=[^\s\"',;]*[A-Za-z])[^\s\"',;]{{6,}}"),
            r"\1***"),
           (re.compile(r"(?i)\b(bearer\s+)[A-Za-z0-9._~+/=-]{8,}"), r"\1***"),
           (re.compile(r"\b(?:sk|pk|rk)-[A-Za-z0-9_-]{16,}|\bgh[pousr]_[A-Za-z0-9]{20,}"
                       r"|\bxox[abprs]-[A-Za-z0-9-]{10,}|\bAKIA[0-9A-Z]{16}\b"), "***")]


def redact(text: str) -> str:
    """Text an agent wrote, with anything shaped like a credential masked before it is printed."""
    for rx, repl in SECRETS:
        text = rx.sub(repl, text or "")
    return text


def load_rules(ws: Path, specs: list[str], base: Path | None = None,
               repo: bool = True) -> list[tuple[str, str]]:
    """Owner rules as (source, text): named files (PATH or PATH#Heading), then the repo's own."""
    out: list[tuple[str, str]] = []
    seen: list[Path] = []
    for spec in specs:
        spec = spec.strip()
        if not spec:
            continue
        raw, _, heading = spec.partition("#")
        raw = raw.strip()
        if raw.startswith("pack:"):  # a rule pack that ships with the harness
            path = SHIPPED_RULES / f"{raw[5:].strip()}.md"
            if not path.is_file() or path.parent != SHIPPED_RULES:
                have = ", ".join(sorted(x.stem for x in SHIPPED_RULES.glob("*.md")))
                raise ProjectError(f"no rule pack named {raw[5:].strip()!r}; "
                                   f"the harness ships: {have}")
        else:
            path = Path(raw).expanduser()
            if not path.is_absolute():
                path = (base or Path.cwd()) / path
        if not path.is_file():
            raise ProjectError(f"rules file {path} does not exist")
        text = path.read_text(errors="replace")
        text = _section(text, heading, str(path)) if heading.strip() else text.strip()
        if text:
            out.append((spec, text))
        if not heading.strip():
            seen.append(path)
    if repo:
        for pattern in REPO_RULE_FILES:
            for path in sorted(Path(ws).glob(pattern)):
                text = _repo_rule(Path(ws), path)
                if text is None or any(path.samefile(x) for x in seen):
                    continue
                seen.append(path)
                if text.strip():
                    out.append((str(path.relative_to(ws)), text.strip()))
    return out


def _repo_rule(ws: Path, path: Path) -> str | None:
    """A rule file a repository carries: read only if it is a plain file inside the repository."""
    try:
        real = path.resolve(strict=True)
        real.relative_to(ws.resolve())  # a link, or a folder that is one, may not lead out
        fd = os.open(real, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except (OSError, ValueError):
        return None
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        return None  # a folder is no text, and a pipe or a device has no end to read to
    with os.fdopen(fd, "rb") as fh:
        return fh.read(REPO_RULE_BYTES).decode(errors="replace")


KIT_DIR = "ui-kit"
KIT_RULE = (
    "A UI kit is in `{dir}/` at the top of this repository: {files}. Open `kit.html` first; it "
    "shows every component the kit has, rendered, with the markup to copy. Every screen is built "
    "from the kit: ship `kit.css` and `kit.js` with the app (inlined, or served from the app's "
    "own static path), copy component markup from `kit.html`, and set the brand tokens at the "
    "top of `kit.css` from the client's own logo and colours. Do not write a second design "
    "system, and do not restyle a component for one page; if the kit lacks a component, add it "
    "to the kit's files and then use it. The kit is phone first, and you cannot see a screen, "
    "so prove it: in development serve `audit.html` from the app at `/_audit.html` and let the "
    "app be framed there, then run `python3 {dir}/audit.py <base url> <page paths>` for every "
    "page in every language the app speaks. It must exit 0 before a screen counts as done, and "
    "a milestone that changes a screen runs it in its done-check."
)


AUDIT_DIR = "ui-audit"
AUDIT_FILES = ("audit.html", "audit.py")
AUDIT_RULE = (
    "A layout check is in `{dir}/` at the top of this repository. You cannot see a screen, so "
    "prove it: in development serve `{dir}/audit.html` from the app at `/_audit.html` and let the "
    "app be framed there, then run `python3 {dir}/audit.py <base url> <page paths>` for every "
    "page in every language the app speaks. It fails on sideways scroll, clipped text, things "
    "off screen, small tap targets and a web font that did not load. It must exit 0 before a "
    "screen counts as done, and a milestone that changes a screen runs it in its done-check."
)


def audit_home(ws: Path) -> str:
    """Where the workspace's layout check is: a kit's own copy, else its own folder."""
    ws = Path(ws)
    if not (ws / AUDIT_DIR).exists() and all((ws / KIT_DIR / n).is_file() for n in AUDIT_FILES):
        return KIT_DIR
    return AUDIT_DIR


def seed_audit(ws: Path, kit: Path) -> bool:
    """Copy the layout check alone into a workspace that has none."""
    dest = Path(ws) / AUDIT_DIR
    if dest.exists() or audit_home(ws) != AUDIT_DIR:
        return False
    dest.mkdir()
    for name in AUDIT_FILES:
        shutil.copy2(kit / name, dest / name)
    return True


def kit_rule(kit: Path) -> tuple[str, str]:
    """The rule that points builders and reviewers at the owner's UI kit."""
    if not kit.is_dir():
        raise ProjectError(f"UI kit {kit} is not a directory")
    files = ", ".join(f"`{p.name}`" for p in sorted(kit.iterdir()) if p.is_file())
    return ("ui kit", KIT_RULE.format(dir=KIT_DIR, files=files))


def seed_kit(ws: Path, kit: Path) -> bool:
    """Copy the kit into a workspace that does not have one yet; its first commit carries it."""
    dest = Path(ws) / KIT_DIR
    if dest.exists():
        return False
    shutil.copytree(kit, dest)
    return True


def rules_limit() -> int:
    raw = os.environ.get("LINTEL_RULES_LIMIT", "").strip()
    if not raw:
        return RULES_LIMIT
    if not raw.isdigit() or int(raw) < 1000:
        raise ProjectError("LINTEL_RULES_LIMIT must be a whole number of at least 1000, "
                           f"got {raw!r}")
    return int(raw)


def rules_cut(rules: list[tuple[str, str]], limit: int | None = None) -> list[str]:
    """The rule sources a prompt would cut short or leave out, in order."""
    limit = rules_limit() if limit is None else limit
    out, used = [], 0
    for where, text in rules:
        room = limit - used
        if room <= 0:
            out.append(f"{where} (left out)")
        elif len(text) > room:
            out.append(f"{where} (cut after {room} of {len(text)} characters)")
        used += min(len(text), max(room, 0))
    return out


def rules_text(rules: list[tuple[str, str]], limit: int | None = None) -> str:
    limit = rules_limit() if limit is None else limit
    parts, used = [], 0
    for where, text in rules:
        room = limit - used
        if room <= 0:
            parts.append(f"[from {where}: left out, the rules above already fill the space]")
            continue
        body = text if len(text) <= room else text[:room].rstrip() + "\n[… cut here for length]"
        used += len(body)
        parts.append(f"[from {where}]\n{body}")
    return "\n\n".join(parts)


_TRUSTED: dict[str, str] = {}  # workspace -> the git config fingerprint a run began with
REVIEW_REFS = "refs/harness/reviews/"  # the builder's work while a review runs, one ref each
QUIET = {"rev-parse", "symbolic-ref"}  # what the fingerprint itself asks: they run no program
MOVED = ("git config changed under the run (config, config.worktree, info/ or hooks/), so no "
         "git command is run with it: inspect those files before anything else")


def git(ws: Path, *args: str, check: bool = True, stdin: str | bytes | None = None,
        env: dict[str, str] | None = None, binary: bool = False) -> subprocess.CompletedProcess:
    held = _TRUSTED.get(str(ws))
    # a filter, a signing program or a diff driver an agent wrote would run as this user
    if held is not None and args[0] not in QUIET and _git_fingerprint(ws) != held:
        raise ProjectError(MOVED)
    if args[0] in NO_SUBMODULES:
        args = (args[0], "--ignore-submodules=dirty", *args[1:])  # a moved commit still shows
    r = subprocess.run(["git", *GIT_SAFE, *args], cwd=ws, capture_output=True, text=not binary,
                       check=False, input=stdin, env={**os.environ, **env} if env else None)
    if check and r.returncode != 0:
        said = r.stderr or r.stdout
        said = said.decode(errors="replace") if binary else said
        raise ProjectError(f"git {args[0]} failed: {said.strip()}")
    return r


def _git_dirs(ws: Path) -> tuple[Path, Path]:
    """(this worktree's git dir, the shared common dir); .git can be a file in a worktree."""
    gd = Path(git(ws, "rev-parse", "--absolute-git-dir").stdout.strip())
    common = git(ws, "rev-parse", "--git-common-dir").stdout.strip()
    return gd, (ws / common).resolve()  # --git-common-dir is relative to the working directory


def _git_fingerprint(ws: Path, *, previous_root: Path | None = None) -> str:
    """Repo-level git config the agent could use to run code when the harness calls git."""
    h = hashlib.sha256()
    gd, common = _git_dirs(ws)
    files = [common / "config", gd / "config.worktree", *sorted((common / "info").glob("*")),
             *sorted((gd / "info").glob("*"))]
    files = [p for p in files if p.name != "refs"]  # what git gc writes for dumb http, never read
    for p in dict.fromkeys(files):
        if p.is_file():
            original = (previous_root / p.relative_to(ws)
                        if previous_root and p.is_relative_to(ws) else p)
            h.update(str(original).encode() + b"\0" + p.read_bytes())
    # every setting in force and the file it came from: an included file is config too
    hooks = common / "hooks"  # a hook runs as the owner on their next git command
    for p in sorted(hooks.iterdir()) if hooks.is_dir() else []:
        try:
            st = p.lstat()
            body = (os.fsencode(os.readlink(p)) if stat.S_ISLNK(st.st_mode)
                    else p.read_bytes() if stat.S_ISREG(st.st_mode) else b"")
        except OSError as e:  # gone or unreadable: a change all the same, never a crash
            st, body = None, f"unreadable: {e.errno}".encode()
        mode = b"%o" % st.st_mode if st else b"-"
        h.update(b"\0hook\0" + os.fsencode(p.name) + b"\0" + mode + b"\0" + body)
    listed = subprocess.run(["git", "config", "--includes", "--list", "--show-origin", "-z"],
                            cwd=ws, capture_output=True, check=False)
    h.update(b"\0in force\0" + listed.stdout)
    return h.hexdigest()


def _git_line(ws: Path) -> str:
    """The start of a git command for the owner, as guarded as the run's own."""
    return f"git -c core.fsmonitor=false -c core.hooksPath=/dev/null -C {_quoted(str(ws))}"


def _branch(ws: Path) -> str | None:
    r = git(ws, "symbolic-ref", "--short", "-q", "HEAD", check=False)
    return r.stdout.strip() or None


def _head(ws: Path) -> str:
    return git(ws, "rev-parse", "HEAD").stdout.strip()


def preflight(ws: Path, allow_main: bool, dirty_ok: bool) -> str:
    if git(ws, "rev-parse", "--is-inside-work-tree", check=False).returncode != 0:
        raise ProjectError(f"{ws} is not a git repository; run `git init` and commit once")
    top = Path(git(ws, "rev-parse", "--show-toplevel").stdout.strip()).resolve()
    if top != ws.resolve():
        raise ProjectError(f"point -w at the repository root ({top}), not a subfolder")
    if git(ws, "rev-parse", "--verify", "-q", "HEAD", check=False).returncode != 0:
        raise ProjectError("the repository has no commits yet; make a first commit")
    branch = _branch(ws)
    if branch is None:
        raise ProjectError("HEAD is detached; switch to a branch first")
    if branch in ("main", "master") and not allow_main:
        raise ProjectError(f"refusing to commit milestones to {branch}; create a branch first "
                           "(git switch -c project/NAME) or pass --allow-main")
    unhide(ws)  # a change hidden behind an index mark is an uncommitted change like any other
    if git(ws, "status", "--porcelain", "--untracked-files=all").stdout.strip() and not dirty_ok:
        raise ProjectError("the working tree has uncommitted changes; commit or stash them first")
    if not git(ws, "config", "user.email", check=False).stdout.strip():
        raise ProjectError("git user.email is not set for this repository")
    return branch


NOTES_SUFFIXES = (".md", ".txt")


BY_TYPE = re.compile(r"(\*\*/)?\*\.\w+")  # a pattern that protects a kind of file, like **/*.md


def _notes_clash(notes: str | None, protected: list[str]) -> str | None:
    """A protect pattern naming where the notes file is; only by-type patterns are exempted."""
    for pattern in protected:
        if notes and not BY_TYPE.fullmatch(pattern) and _glob_rx([pattern])[0].match(notes):
            return pattern
    return None


def _notes_path(plan_file: Path, raw: Any, protected: list[str]) -> str | None:
    """The plan's notes_file as git names it: a document, outside every path the plan protects."""
    if raw is None:
        return None
    text = raw.strip() if isinstance(raw, str) else ""
    norm = os.path.normpath(text) if text else ""
    if (not text or text.startswith(("/", "~")) or norm.startswith("..") or norm == "."
            or "\\" in text):
        raise ProjectError(f"{plan_file.name}: notes_file must be a path inside the repository")
    if not norm.lower().endswith(NOTES_SUFFIXES):
        raise ProjectError(f"{plan_file.name}: notes_file must be a document "
                           f"({' or '.join(NOTES_SUFFIXES)}), not code or a test")
    clash = _notes_clash(norm, protected)
    if clash:
        raise ProjectError(f"{plan_file.name}: notes_file {norm} is under {clash}, which this "
                           "plan protects")
    return norm


def _ignored(ws: Path) -> set[str]:
    """Every file git ignores in the working tree: caches and build output a check may leave."""
    out = git(ws, "ls-files", "--others", "--ignored", "--exclude-standard", "-z").stdout
    return {p for p in out.split("\0") if p}


def _glob_rx(patterns: list[str]) -> list[re.Pattern[str]]:
    from .tools.search import glob_to_regex

    made = [glob_to_regex(p[2:] if p.startswith("./") else p) for p in patterns]
    return [re.compile(rx.pattern, rx.flags | re.S) for rx in made]  # a name may hold a line break


_OWN_SPARSE: dict[str, set[str]] = {}  # workspace -> files a sparse checkout left out at the start


def _quoted(name: str) -> str:
    """A path a shell reads back exactly, a space, a line break or an odd byte included."""
    if name.isprintable() and _utf8(name):
        return shlex.quote(name)
    raw = os.fsencode(name)
    return "$'" + "".join(chr(b) if 32 <= b < 127 and b not in (39, 92) else f"\\x{b:02x}"
                          for b in raw) + "'"


def _utf8(name: str) -> bool:
    try:
        name.encode()
    except UnicodeEncodeError:  # a byte that is not UTF-8, kept by surrogateescape
        return False
    return True


def _names(paths: list[str]) -> str:
    """Files as a person can read them back, a space or a comma in a name included."""
    return ", ".join(_quoted(p) for p in paths[:8]) + (
        f" and {len(paths) - 8} more" if len(paths) > 8 else "")


def _nested(paths: Iterable[str]) -> bool:
    """Whether one path is a file and also a folder that holds another."""
    names = set(paths)
    return any(p[:i] in names for p in names for i, c in enumerate(p) if c == "/")


def unhide(ws: Path, env: dict[str, str] | None = None) -> list[str]:
    """Take off the index marks that make git pass over a changed file; the files they were on."""
    sparse = git(ws, "config", "--bool", "core.sparseCheckout", check=False).stdout.strip()
    listed = git(ws, "ls-files", "-v", "-z", env=env, binary=True).stdout
    entries = [(t.decode(), s_, os.fsdecode(path))
               for t, s_, path in (e.partition(b" ") for e in listed.split(b"\0") if e)]
    if str(ws) not in _OWN_SPARSE:  # the first look of a run: what is absent now is the owner's
        _OWN_SPARSE[str(ws)] = {path for tag, _, path in entries if sparse == "true"
                                and tag in ("S", "s") and not os.path.lexists(ws / path)}
    own = _OWN_SPARSE[str(ws)]
    marked: dict[str, list[str]] = {"--no-skip-worktree": [], "--no-assume-unchanged": []}
    for tag, _, path in entries:
        if tag in ("S", "s") and (path not in own or os.path.lexists(ws / path)):
            marked["--no-skip-worktree"].append(path)  # a sparse checkout's own stay as they are
        if tag.islower():
            marked["--no-assume-unchanged"].append(path)
    for flag, paths in marked.items():
        if paths:
            git(ws, "update-index", flag, "-z", "--stdin", env=env, binary=True,
                stdin=b"\0".join(os.fsencode(x) for x in paths) + b"\0")
    return sorted({p for paths in marked.values() for p in paths})


def nested_repos(ws: Path) -> list[str]:
    """Repositories inside the workspace: git started in one would run with its own config."""
    found: set[str] = set()
    for e in git(ws, "ls-files", "-z", binary=True).stdout.split(b"\0"):
        parts = os.fsdecode(e).split("/") if e else []  # git walks a tracked folder past its .git
        found.update("/".join(parts[:k]) for k in range(1, len(parts) + 1))
    others = git(ws, "ls-files", "-o", "--exclude-standard", "-z", binary=True).stdout.split(b"\0")
    found.update(os.fsdecode(e.rstrip(b"/")) for e in others if e.endswith(b"/"))
    links = {p for p in found if os.path.islink(ws / p)}  # a link to a checkout made nothing
    real = [p for p in found if not any("/".join(p.split("/")[:k]) in links
                                        for k in range(1, p.count("/") + 2))]
    return sorted(p for p in real if os.path.lexists(ws / p / ".git"))


def made_repos(ws: Path, base: str) -> list[str]:
    """Repositories in the workspace that the commit a milestone began from does not have."""
    tree = git(ws, "ls-tree", "-r", "-z", base).stdout.split("\0")
    known = {e.partition("\t")[2] for e in tree if e.startswith("160000 ")}
    made = [p for p in nested_repos(ws) if p not in known]
    for p in made:  # one an agent staged itself is taken out of the index again
        git(ws, "update-index", "--force-remove", "--", p)
    return made


def stage(ws: Path) -> None:
    """Stage all of the working tree, without ever starting git inside a repository in it."""
    skip = [f":(exclude,literal){p}" for p in nested_repos(ws)]
    git(ws, "add", "-A", "--", ".", *skip)


def changed_paths(ws: Path, base: str) -> list[str]:
    unhide(ws)  # a mark an agent set must not keep a protected file out of the comparison
    stage(ws)
    out = git(ws, "diff", "--cached", "--name-only", "--no-renames", "-z", base, binary=True).stdout
    return [os.fsdecode(p) for p in out.split(b"\0") if p]


def restore_paths(ws: Path, base: str, paths: list[str]) -> None:
    root = ws.resolve()
    for p in paths:
        if git(ws, "cat-file", "-e", f"{base}:{p}", check=False).returncode == 0:
            git(ws, "checkout", base, "--", p)
            continue
        git(ws, "rm", "-q", "--cached", "--ignore-unmatch", "--", p)
        target = (ws / p).resolve()
        if target.is_relative_to(root) and (ws / p).is_file():
            (ws / p).unlink()


def _clip(text: str, limit: int) -> str:
    """At most `limit` characters, cut at the end of a line or sentence where one is near."""
    text = text.strip()
    if len(text) <= limit:
        return text
    cut = text[:limit]
    stop = max(cut.rfind("\n"), cut.rfind(". ") + 1)
    return (cut[:stop] if stop > limit // 2 else cut).rstrip() + " […]"


def parse_review(text: str, *, screenshots: tuple[str, ...] = (),
                 evidence: dict | None = None,
                 coverage: dict | None = None) -> tuple[list[dict], list[dict], bool]:
    """(blocking, later, whether the reviewer's reply could be read)."""
    blocks = re.findall(r"```(?:json)?\s*(\{.*?\})\s*```", text or "", flags=re.S)
    start = (text or "").rfind('{"blocking"')
    candidates = blocks[::-1] + ([text[start:]] if start >= 0 else [])
    for raw in candidates:
        try:
            data, _ = json.JSONDecoder().raw_decode(raw.strip())
        except ValueError:
            continue
        if not isinstance(data, dict) or not isinstance(data.get("blocking"), list) \
                or not isinstance(data.get("later", []), list):
            continue  # no "blocking" list is no verdict, however the reply is fenced

        def clean(items: list) -> list[dict] | None:
            out = []
            for it in items:
                if isinstance(it, dict) and str(it.get("problem", "")).strip():
                    out.append({k: str(it.get(k, "")).strip()
                                for k in ("where", "problem", "evidence")})
                elif isinstance(it, str) and it.strip():
                    out.append({"where": "", "problem": it.strip(), "evidence": ""})
                else:
                    return None  # a finding that names no problem cannot be counted as none
            return out

        blocking, later = clean(data.get("blocking", [])), clean(data.get("later", []))
        if blocking is None or later is None:
            continue
        if screenshots:
            observations = data.get("visual")
            if not isinstance(observations, dict) or any(
                    not isinstance(observations.get(name), str) or not observations[name].strip()
                    for name in screenshots):
                return [], [], False
            if evidence is not None:
                evidence.update({name: observations[name][:1000] for name in screenshots})
        if coverage is not None and isinstance(data.get("criteria"), dict):
            coverage.update(data["criteria"])
        return blocking, later, True
    return [], [], False


def verified_criteria(criteria: list[str], coverage: dict, commands: set[str]) -> list[dict]:
    result = []
    for index, criterion in enumerate(criteria, 1):
        proof = coverage.get(str(index))
        if not isinstance(proof, dict):
            return []
        command, observation = proof.get("command"), proof.get("observed")
        if (not isinstance(command, str) or not command.strip() or command.strip() not in commands
                or not isinstance(observation, str) or not observation.strip()):
            return []
        if command.strip() in {"true", ":", "pwd", "ls", "exit 0"}:
            return []
        result.append({"criterion": redact(criterion)[:500], "command": redact(command)[:500],
                       "observed": redact(observation.strip())[:500]})
    return result


def findings_text(items: list[dict]) -> str:
    lines = []
    for n, it in enumerate(items, 1):
        where = f" ({it['where']})" if it.get("where") else ""
        lines.append(f"{n}. {it['problem']}{where}"
                     + (f"\n   Evidence: {it['evidence']}" if it.get("evidence") else ""))
    return "\n".join(lines)


def compose_review_prompt(plan: Plan, m: Milestone, index: int, base: str, stat: str,
                          owner_rules: str = "") -> str:
    extra = ""
    if m.criteria:
        extra = ("\n\nAcceptance criteria for this milestone:\n"
                 + "\n".join(f"{n}. {c}" for n, c in enumerate(m.criteria, 1))
                 + "\nFor each one, find the test that proves it and run it. A criterion that is "
                 "not met, or that no test would catch if it stopped being true, is a blocking "
                 "finding; quote the criterion.")
    if plan.notes_file:  # or every review reports the notes file against a rule on documents
        extra += (f"\n\nThe plan has the builders keep `{plan.notes_file}` up to date and commit "
                 "it. Changing it breaks no rule; do not report that. Do report a note that is "
                 "false, or one that was removed while still true.")
    if owner_rules:
        extra += ("\n\nThe project owner's standing rules for code are below. A breach of one "
                  "in this milestone's changes is a blocking finding; name the rule. Ignore parts "
                  "about tools or services the builder does not have.\n\n" + owner_rules)
    return REVIEW_PROMPT.format(
        goal=f"Project goal:\n{plan.goal}\n\n" if plan.goal else "",
        position=f"{index + 1} of {len(plan.milestones)}", mid=m.id, title=m.title, task=m.task,
        done=m.done, base=base[:12], stat=stat.rstrip() or "(no file changes)") + extra


def compose_prompt(plan: Plan, m: Milestone, index: int, state: dict[str, Any],
                   failure: str | None, dirty: bool = True, cut_short: str | None = None,
                   review: str | None = None, owner_rules: str = "",
                   reviewed: bool = False) -> str:
    parts = ["You are building a project one milestone at a time. The repository's files and "
             "git history are the source of truth for completed work."]
    if plan.goal:
        parts.append(f"Project goal:\n{plan.goal}")
    if plan.specs:
        parts.append("Read these specs before changing anything:\n"
                     + "\n".join(f"- {s}" for s in plan.specs))
    done = [x for x in plan.milestones[:index] if state["milestones"].get(x.id, {}).get(
        "status") == "passed"]
    if done:
        lines = []
        for n, x in enumerate(done):
            rec = state["milestones"][x.id]
            summary = (rec.get("summary") or "").strip()
            if len(done) - n > NOTES_FULL:  # old: its first line only, so the prompt stays bounded
                summary = (summary.splitlines() or [""])[0][:NOTE_LINE]
            note = _clip(summary, NOTE_CHARS)
            lines.append(f"## {x.id}: {x.title} (commit {str(rec.get('commit') or 'none')[:7]})"
                         + (f"\n{note}" if note else ""))
        parts.append("Already done, with each milestone's own closing summary (the code is the "
                     "truth where they differ; older ones are cut to a line):\n\n"
                     + "\n\n".join(lines))
    parts.append(f"Current milestone ({index + 1} of {len(plan.milestones)}): {m.id}: "
                 f"{m.title}\n\n{m.task}")
    rules = [f"This milestone is done when this command exits 0 from the repository root:\n"
             f"    {m.done}\nRun it yourself before you finish."]
    if m.criteria:
        rules.append("Acceptance criteria. Each must be true when you finish, and each needs a "
                     "test that fails if it stops being true; in your summary name that test "
                     "beside the criterion:\n"
                     + "\n".join(f"{n}. {c}" for n, c in enumerate(m.criteria, 1)))
    if plan.recheck or plan.final:
        gate = (["every milestone's done-check runs again"] if plan.recheck else []) + (
            ["checks you cannot see are run"] if plan.final else [])
        rules.append("When the last milestone is done the harness checks the finished work as a "
                     f"whole: {' and '.join(gate)}. Work that breaks what an earlier milestone "
                     "built, or that only satisfies its own check, fails the project.")
    protect = plan.protect + m.protect
    if protect:
        rules.append("Do not modify these paths; changes to them are reverted: "
                     + ", ".join(protect)
                     + (f" (except `{plan.notes_file}`)" if plan.notes_file else ""))
    if plan.notes_file:
        rules.append(f"The builders' own notes are in `{plan.notes_file}`. Read it before you "
                     "start. Before you finish, add what the next builder must know and the code "
                     "does not show: decisions and why, traps, commands. Keep it short, and "
                     "remove what is no longer true.")
    rules.append("Do not commit or switch branches; the harness commits after the check passes.")
    rules.append("Finish with a short summary for whoever builds the next milestone: the modules "
                 "and commands you added, and anything that behaves differently from the task.")
    parts.append("\n".join(rules))
    parts.append("Working rules:\n" + "\n".join(f"- {r}" for r in WORKING_RULES + plan.rules))
    if owner_rules:
        parts.append("The project owner's standing rules follow. They apply to everything you "
                     "write here and win over the working rules where the two differ. Parts about "
                     "tools or services you do not have (trackers, chat, pull requests, "
                     "pushing) do not apply to you.\n\n" + owner_rules)
    look = ("This milestone's work is not committed until a reviewer who did not write it has "
            "read it. It comes back to you for any of these that leaves the task unmet, a result "
            "wrong, data at risk or something unsafe; lesser problems are left for a person. Look "
            "for them in your own work before you finish:"
            if reviewed else "Before you finish, look for these in your own work:")
    sent = []
    if reviewed and owner_rules:
        sent.append("a breach of the owner's standing rules above")
    if reviewed and plan.notes_file:
        sent.append(f"a note in `{plan.notes_file}` that is false, or one removed while still true")
    parts.append(f"{look}\n{_numbered(BUILDER_CHECKS)}" + (
        f"\nIt also comes back for {' and for '.join(sent)}." if sent else "")
        + "\nFix what you find within this milestone's task, confirming it by running something "
        "where that is cheap. Protected paths stay as they are; a placeholder you leave and "
        "anything that needs a person to decide go in your summary, as the working rules say.")
    if review:
        parts.append("The done-check passes, but an independent reviewer found the problems below "
                     "in this milestone's work, which is still in the working tree. Fix each "
                     "one, or say in your summary why it is not a defect, then run the "
                     f"done-check again.\n{review}")
    if failure or cut_short:
        first = (f"A previous attempt at this milestone was cut short before it finished "
                 f"({cut_short})." if cut_short
                 else "A previous attempt at this milestone did not pass.")
        tree = ("Its changes are still in the working tree; continue from them." if dirty else
                "It left no changes in the working tree, so start this milestone from the "
                "beginning.")
        parts.append(f"{first} {tree}" + (f"\n{failure}" if failure else ""))
    return "\n\n".join(parts)


def _flush_input(tty: Any) -> None:
    """Drop what was typed and not yet read, so it never answers a question it was not for."""
    with contextlib.suppress(Exception):
        import termios
        termios.tcflush(tty.fileno(), termios.TCIFLUSH)


def _open_tty() -> Any:
    return open_terminal()


class Project:
    def __init__(self, plan: Plan, ws: Path, out: Path, mc: ModelConfig, cfg: HarnessConfig, *,
                 env_factory: Callable[[Path], Any] | None = None,
                 provider_factory: Callable[[ModelConfig], Any] | None = None,
                 yes: bool = False, max_cost: float | None = None, allow_main: bool = False,
                 review: Callable[[str], bool | None] | None = None, echo: bool = False,
                 log: Callable[[str], None] | None = None, reviewer: bool = False,
                 reviewer_mc: ModelConfig | None = None,
                 rules: list[tuple[str, str]] | None = None,
                 commit_template: str = COMMIT_TEMPLATE, kit: Path | None = None,
                 audit: Path | None = None,
                 review_rounds: int = 1, keep_commits: bool = False,
                 trust_git_config: bool = False, keep_tree: bool = False,
                 require_clean_review: bool = False, brief: str = "",
                 attachments: list[str] | None = None, clear_brief: bool = False,
                 session_max_cost: float | None = None, visual_review: bool = False,
                 execution: str = "local", image: str = "", feedback: str = "",
                 request_id: str | None = None, learn_from: list[Path] | None = None):
        try:
            self.lessons = read_lessons(learn_from or [])
        except (OSError, ValueError) as exc:
            raise ProjectError(f"cannot read lessons: {exc}") from exc
        if request_id is not None and not re.fullmatch(r"[0-9a-f]{32}", request_id):
            raise ProjectError("invalid workspace request ID")
        self.execution, self.image = execution, image
        self.feedback = feedback
        self.original = plan
        self.request_id = request_id
        self.session_unknown = False
        self.brief = Brief()
        self.brief_update, self.attachments = brief, attachments or []
        self.clear_brief = clear_brief
        self.session_max_cost, self.project_max_cost = session_max_cost, max_cost
        if session_max_cost is not None and not (math.isfinite(session_max_cost)
                                                 and session_max_cost > 0):
            raise ProjectError("--session-max-cost must be a positive finite amount")
        self.visual_review = visual_review
        if visual_review:
            previews = [m for m in plan.milestones if m.preview]
            if not previews or not reviewer or any(
                    not (plan.review if m.review is None else m.review) for m in previews):
                raise ProjectError("--visual-review requires preview commands and review enabled "
                                   "for each preview milestone")
            require_clean_review = True
        self.plan, self.ws, self.out = plan, Path(ws).resolve(), Path(out)
        self._beat_lock = threading.Lock()  # one beat, or one change of who beats, at a time
        self.keep_commits, self.trust_git_config = keep_commits, trust_git_config
        self.keep_tree = keep_tree
        if review_rounds < 1:
            raise ProjectError("--review-rounds must be at least 1")
        if plan.notes_file:
            root, notes = Path(ws).resolve(), Path(ws) / plan.notes_file
            parts = Path(plan.notes_file).parts
            linked = any(root.joinpath(*parts[:k]).is_symlink() for k in range(1, len(parts) + 1))
            if linked or root not in notes.resolve().parents:
                raise ProjectError(f"notes_file {plan.notes_file} does not stay inside the "
                                   "repository")
            clash = _notes_clash(plan.notes_file, plan.protect + [
                g for m in plan.milestones for g in m.protect])  # also what the environment added
            if clash:
                raise ProjectError(f"notes_file {plan.notes_file} is under {clash}, which is "
                                   "protected")
        self.review_rounds = review_rounds  # a fix made after a review is reviewed again up to this
        self.require_clean_review = require_clean_review
        self.mc, self.cfg = mc, cfg
        self.env_factory = env_factory or self._local_env
        self.provider_factory = provider_factory or self._provider
        if max_cost is not None and not (math.isfinite(max_cost) and max_cost > 0):
            raise ProjectError(f"--max-cost must be a finite amount above 0, got {max_cost!r}")
        self.yes, self.max_cost, self.allow_main = yes, max_cost, allow_main
        self.review = review or (lambda text: self.ask_person("checkpoint", text))
        self.reviewer, self.reviewer_mc = reviewer, reviewer_mc or mc
        # before any check runs: a key named for a model is no part of a command's environment
        withhold_env([mc.api_key_env or "", self.reviewer_mc.api_key_env or ""])
        self.rules = list(rules or [])
        self.kit = Path(kit).expanduser() if kit else None
        self.audit = None if self.kit or not audit else Path(audit).expanduser()
        if plan.design:
            look = "How the screens look: " + plan.design.strip()
            self.rules.insert(0, ("the plan's design", look))
        if self.audit:
            if not all((self.audit / name).is_file() for name in AUDIT_FILES):
                raise ProjectError(f"the layout check is not in {self.audit}")
            self.rules.insert(0, ("layout check", AUDIT_RULE.format(dir=audit_home(self.ws))))
        if self.kit:
            self.rules.insert(0, kit_rule(self.kit))  # first, so long rules can never push it out
        self.owner_rules = rules_text(self.rules)
        self.rules_cut = rules_cut(self.rules)
        self.limit_hit = False  # the last run stopped at the model's usage limit
        self.backend_down = False  # the last run stopped because the model backend kept failing
        self.commit_template = plan.commit or commit_template
        for m in plan.milestones:
            commit_subject(m.commit or self.commit_template, m)
        self.echo = echo
        self.log = log or (lambda s: print(s, flush=True))
        if self.out.resolve().is_relative_to(self.ws):
            raise ProjectError(f"--out {self.out} is inside the repository, so its state would be "
                               "committed; put it outside")
        self.state_path = self.out / "state.json"
        self.state = self._load_state()

    @staticmethod
    def _local_env(ws: Path):
        from .environments import LocalEnvironment

        return LocalEnvironment(str(ws))

    @staticmethod
    def _provider(mc: ModelConfig):
        from .providers import make_provider

        return make_provider(ModelConfig(**mc.to_dict()))

    def _load_state(self) -> dict[str, Any]:
        if self.state_path.exists():
            st = json.loads(self.state_path.read_text())
            if Path(st.get("workspace", "")) != self.ws:
                raise ProjectError(f"{self.state_path} belongs to {st.get('workspace')}; "
                                   "use a different --out for this repository")
            self._restore_feedback(st)
            return st
        return {"plan": str(self.plan.path), "name": self.plan.name, "workspace": str(self.ws),
                "spent_usd": 0.0, "cost_unknown": False, "dirty_from": None, "milestones": {}}

    def _restore_feedback(self, state):
        if not state.get("feedback"):
            return
        base = self.original.milestones
        stones = list(base)
        for i, text in enumerate(state["feedback"], 1):
            key = f"feedback-{i}"
            if any(m.id == key for m in stones) or not isinstance(text, str):
                raise ProjectError("Conflicting feedback history in the project.")
            task = ("Apply the owner's requested change to the completed project. "
                    "Add regression coverage, verify the result and explain how to try it.\n"
                    + text)
            stones.append(dataclasses.replace(base[-1], id=key, title=f"Feedback pass {i}",
                                               task=task, commit=None, criteria=[text]))
        self.plan = dataclasses.replace(self.original, milestones=stones)

    def _append_feedback(self):
        if self._next() is not None or not self.feedback.strip() or len(self.feedback) > 4000:
            raise ProjectError("Finish first and give 1 to 4,000 characters of feedback.")
        if self.plan.final or self.plan.recheck:
            gate = self.state.get("final") or {}
            if not gate.get("passed") or gate.get("commit") != _head(self.ws):
                raise ProjectError("Run the final checks on this commit before requesting changes.")
        if self.request_id and not self.state.get("pending_feedback"):
            self.state["pending_feedback"] = self.feedback.strip()
            self._save()
        self._check_history(preflight(self.ws, self.allow_main, False))
        self.state.setdefault("feedback", []).append(self.feedback.strip())
        self.state.pop("pending_feedback", None)
        self._restore_feedback(self.state)
        self.state.pop("final", None)
        self._save()
        self.feedback = ""

    def _save(self) -> None:
        self.out.mkdir(mode=0o700, parents=True, exist_ok=True)  # the owner's alone
        tmp = self.state_path.with_suffix(".tmp")
        _write_new(tmp, json.dumps(self.state, indent=2).encode())  # never through a link
        os.replace(tmp, self.state_path)
        self._pulse()  # the folder may be new: a watcher sees the run at once

    _beat: threading.Event | None = None  # set while this process says it is alive
    _holding = False  # this process holds the repository's project lock
    _no_flock = False  # the state folder's filesystem cannot lock: beats go unserialised
    waiting: dict[str, Any] | None = None  # asleep until the model can be used again
    asking: dict[str, Any] | None = None  # a question for the person, in the terminal and the beat

    def ask_person(self, kind: str, text: str) -> bool:
        """Ask in the terminal and on the watch page at once; the first answer counts."""
        qid = secrets.token_hex(8)
        for old in self.out.glob(ANSWER.format("*")):  # one left over is never taken for this one
            with contextlib.suppress(OSError):
                old.unlink()
        shown = redact(text)
        whole = len(json.dumps(shown)) <= ASK_TEXT  # as the beat holds it, every escape counted
        masked = kind == "approve" and shown != text  # a yes to a command is a yes to all of it
        keep = ASK_TEXT // 2
        while not whole:  # never a part that reads as the whole: both ends, and what is left out
            gap = f"\n\n[... {len(shown) - 2 * keep:,} characters not shown ...]\n\n"
            part = shown[:keep] + gap + shown[len(shown) - keep:]  # [-0:] would be all of it
            if len(json.dumps(part)) <= ASK_TEXT:
                shown = part
                break
            keep = keep * 3 // 4
        self.asking = {"id": qid, "kind": kind, "text": shown, "whole": whole and not masked,
                       "t": time.time()}
        self._pulse()
        tty = _open_tty()
        if tty is None:
            self.log("waiting for your answer on the watch page" + (
                "" if whole and not masked else " (not shown there in full: only a no is taken)"))
        try:
            if tty:
                try:
                    _flush_input(tty)  # nothing typed before the question answers it
                    tty.write(text + ASKS[kind])
                except OSError:
                    tty = self._lost_tty(tty)
            deadline = time.monotonic() + 900
            while True:
                if kind == "approve" and time.monotonic() >= deadline:
                    self.log("Approval timed out. Action declined.")
                    return False
                said = self._answer(qid)
                if said is not None:
                    if tty:
                        try:
                            if said and select.select([tty], [], [], 0)[0]:  # at once: a no wins
                                line = tty.readline()
                                said = line.strip().lower() in ("y", "yes") if line else said
                            _flush_input(tty)  # a reply half typed is not kept for the next one
                            tty.write(("yes" if said else "no") + " (answered on the watch page)\n")
                        except OSError:  # gone as the page answered: the page's answer stands
                            pass
                    return said
                if tty is None:
                    time.sleep(0.5)
                    continue
                try:
                    line = tty.readline() if select.select([tty], [], [], 0.5)[0] else None
                except OSError:
                    line = ""
                if line == "":  # the terminal hung up: the page still answers
                    tty = self._lost_tty(tty)
                elif line is not None:
                    typed = line.strip().lower() in ("y", "yes")
                    page = self._answer(qid)  # both at once: a no from either is the answer
                    return typed if page is None else typed and page
        finally:
            self.asking = None
            self._pulse()
            if tty:
                tty.close()

    def _lost_tty(self, tty: Any) -> None:
        """Let go of a terminal that failed or hung up, so the question waits for the page."""
        with contextlib.suppress(OSError):
            tty.close()
        with contextlib.suppress(OSError):  # the log may print to that very terminal
            self.log("the terminal went away: waiting for your answer on the watch page")

    def _answer(self, qid: str) -> bool | None:
        """The watch page's answer to this question, taken once."""
        path = self.out / ANSWER.format(qid)
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
        except OSError:
            return None
        with os.fdopen(fd, "rb") as fh:
            body = fh.read(4096) if stat.S_ISREG(os.fstat(fd).st_mode) else b""
        with contextlib.suppress(OSError):
            path.unlink()
        try:
            said = json.loads(body)
        except ValueError:
            return None
        if isinstance(said, dict) and said.get("id") == qid and isinstance(said.get("yes"), bool):
            return said["yes"]
        return None

    def _check(self, env, command, timeout):
        from .permissions import Decision, PermissionManager, classify_command, installs

        if classify_command(command) == Decision.DENY:
            raise CheckBlocked("Destructive command blocked in a project check.")
        if installs(command):
            guard = PermissionManager(self.cfg.approval, self._approve)
            if not guard.ask("check with a dependency download", command):
                raise DownloadDeclined("Download declined. Resume to retry the check.")
        return env.exec_agent(command, timeout=timeout)

    def _approve(self, kind: str, detail: str) -> bool:
        return self.ask_person("approve", f"The agent asks to run {kind}:\n{detail}")

    @contextlib.contextmanager
    def _beating(self):
        """While a run goes on, say so every 2 s in a file beside the state (never in it)."""
        if self._beat:  # run() inside run_waiting(): one heart
            yield
            return
        stop = threading.Event()
        self._beat, self.waiting = stop, None

        def beat() -> None:
            while not stop.wait(BEAT_S):
                self._pulse()

        self._pulse()
        heart = threading.Thread(target=beat, daemon=True)
        heart.start()
        try:
            yield
        finally:
            stop.set()
            heart.join(timeout=5)
            with self._beat_lock, self._beat_turn() as turn:
                self._beat = None
                if turn and self._beat_file()[0] == os.getpid():  # ours however old
                    with contextlib.suppress(OSError):
                        (self.out / ALIVE).unlink()

    def _beat_file(self) -> tuple[int | None, bool]:
        """Whose beat the file holds, and whether it is fresh enough for that run to be alive."""
        try:  # never waits and never trusts: anything may have been put where the file goes
            fd = os.open(self.out / ALIVE,
                         os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC)
        except OSError:
            return None, False
        try:  # the kind is asked of the descriptor itself: a folder cannot be read as a file
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode) or st.st_size > 65536:
                return None, False
            said = json.loads(os.read(fd, 65536))
        except (OSError, ValueError, RecursionError):
            return None, False
        finally:
            os.close(fd)
        pid = said.get("pid") if isinstance(said, dict) else None
        if isinstance(pid, bool) or not isinstance(pid, int):
            return None, False
        return pid, time.time() - st.st_mtime <= 3 * BEAT_S

    @contextlib.contextmanager
    def _beat_turn(self):
        """One process at a time looks at the beat and writes it; yields False when it cannot."""
        try:  # the lock is on the folder itself, so no file is left behind for it
            fd = os.open(self.out, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        except OSError:  # never make the folder for this
            yield False
            return
        try:
            for _ in range(0 if self._no_flock else 20):
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    time.sleep(0.02)
                except OSError:  # this folder's filesystem has no such lock: learnt once
                    self._no_flock = True
                    break
            else:
                if not self._no_flock:
                    yield False  # a beat is skipped before a run is held up for one
                    return
            yield True
        finally:
            os.close(fd)

    def _pulse(self) -> None:
        """One beat: this process, the time, and what it is waiting for if it sleeps."""
        if not self._beat:
            return
        with self._beat_lock, self._beat_turn() as turn:
            if not self._beat or not turn:
                return
            pid, fresh = self._beat_file()
            mine = self._holding or (self.waiting and (pid == os.getpid() or not fresh))
            if not mine:  # between runs it speaks only to say it sleeps, and never over a run
                return
            tmp = self.out / f"{ALIVE}.{os.getpid()}.tmp"  # two processes never share one
            said = json.dumps({"pid": os.getpid(), "t": time.time(), "waiting": self.waiting,
                               "asking": self.asking})
            try:
                _write_new(tmp, said.encode())
                os.replace(tmp, self.out / ALIVE)
            except OSError:
                with contextlib.suppress(OSError):
                    tmp.unlink()

    def redo(self, mid: str) -> None:
        with self._exclusive():
            self.state = self._load_state()
            self._trust_config()
            self._recover()
            self._redo(mid)

    def _redo(self, mid: str) -> None:
        ids = [m.id for m in self.plan.milestones]
        if mid not in ids:
            raise ProjectError(f"no milestone {mid!r} in the plan")
        for x in ids[ids.index(mid):]:
            rec = self.state["milestones"].get(x) or {}
            base = rec.get("base")
            if base and rec.get("status") != "passed" and not self.keep_commits:
                head = _head(self.ws)
                if head != base and git(self.ws, "merge-base", "--is-ancestor", base, head,
                                        check=False).returncode == 0:
                    raise ProjectError(
                        f"milestone {x} never passed, and the branch has commits on top of where "
                        f"it started ({base[:7]}): --redo would build on them unchecked. If they "
                        "are yours, add --keep-commits; otherwise "
                        f"`{_git_line(self.ws)} reset --soft {base[:7]}` first")
            self.state["milestones"].pop(x, None)
        self.state.pop("final", None)  # what the whole was found to be says nothing of the redo
        self._save()

    def _validate_passes(self) -> None:
        for m in self.plan.milestones:
            rec = self.state["milestones"].get(m.id, {})
            if rec.get("status") == "passed" and rec.get("digest") != m.digest():
                raise ProjectError(f"milestone {m.id} changed since it passed or has no saved "
                                   f"digest; run with --redo {m.id} to verify it and later work")

    def _next(self) -> int | None:
        self._validate_passes()
        for i, m in enumerate(self.plan.milestones):
            rec = self.state["milestones"].get(m.id, {})
            if rec.get("status") != "passed" or (m.checkpoint and not rec.get("reviewed")):
                return i
        return None

    def _warn_rules_cut(self) -> None:
        if self.rules_cut:
            self.log("WARNING: the owner rules are longer than a prompt carries; builders and "
                     "reviewers will not see: " + "; ".join(self.rules_cut)
                     + ". Shorten the rules or raise LINTEL_RULES_LIMIT.")

    def _prepare_brief(self) -> None:
        digest = self.state.get("brief_id")
        try:
            self.brief = Brief()
            if digest and not self.clear_brief:
                if self.state.get("brief_plan") != str(self.plan.path.resolve()):
                    raise ValueError("the saved brief belongs to another plan")
                self.brief = Brief.read(self.out, digest)
            self.brief.update(self.brief_update, self.attachments)
        except (OSError, ValueError, TypeError) as e:
            raise ProjectError(f"cannot load project brief: {e}") from e

    def _save_brief(self) -> None:
        digest = self.state.get("brief_id")
        if self.brief.updates or self.brief.images:
            new_id, raw = self.brief.encode()
            if digest != new_id or self.clear_brief:
                self.out.mkdir(mode=0o700, parents=True, exist_ok=True)
                _put(self.out / f"brief-{new_id}.json", raw)
                self.state.update(brief_id=new_id, brief_plan=str(self.plan.path.resolve()))
                self._save()
        elif digest:
            self.state.pop("brief_id")
            self.state.pop("brief_plan", None)
            self._save()

    def _direction(self, m: Milestone, rec: dict, *, review: bool = False) -> Direction:
        lessons = self.lessons + learned_checks(self.state)
        return direct(self.plan, m, rec, self.cfg.skills, lessons, review=review,
                      brief=self.brief.updates[-1] if self.brief.updates else "")

    def dry_run(self) -> int:
        self.log(f"project {self.plan.name}: {len(self.plan.milestones)} milestones "
                 "(dry run, nothing executed)")
        self._warn_rules_cut()
        for i, m in enumerate(self.plan.milestones, 1):
            status = self.state["milestones"].get(m.id, {}).get("status", "pending")
            self.log(f"  [{i}] {m.id:16s} {status:9s} done: {m.done}"
                     + ("  (checkpoint)" if m.checkpoint else ""))
        gate = ([f"every done-check again ({len(self.plan.milestones)})"] if self.plan.recheck
                else []) + [f"final: {c}" for c in self.plan.final]
        self.log("  final gate on the finished work: " + ("; ".join(gate) or "none"))
        i = self._next()
        if i is not None:
            m = self.plan.milestones[i]
            rec = self.state["milestones"].get(m.id, {})
            if rec.get("status") == "passed":  # built and committed; only your word is awaited
                self.log(f"\nnext: {m.id} passed and waits at its checkpoint for your review")
                return DONE
            self.log("\nprompt for the next milestone:\n")
            self._prepare_brief()
            direction = self._direction(m, rec)
            self.log(f"Strategy: {direction.strategy}. Skills: {', '.join(direction.skills)}")
            prompt = compose_prompt(self.plan, m, i, self.state, rec.get("last_failure"),
                                    cut_short=rec.get("cut_short"),
                                    review=rec.get("review_findings"),
                                    owner_rules=self.owner_rules,
                                    reviewed=self._reviewed(m, _review_rounds(rec)))
            self.log(self.brief.prompt() + direction.prompt() + prompt)
        return DONE

    @contextlib.contextmanager
    def _exclusive(self):
        """Lock the checkout's index and HEAD, not sibling worktrees' independent indexes."""
        gd, _ = _git_dirs(self.ws)
        lock = gd / "lintel-project.lock"
        try:  # opened as it is: a link is refused, and nothing in the file is thrown away
            fd = os.open(lock, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o644)
        except OSError as e:
            raise ProjectError(f"the project lock {lock} cannot be opened ({e.strerror}); if it "
                               "is a link, remove it") from e
        with os.fdopen(fd, "r+") as fh:
            try:
                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as e:
                raise ProjectError("another lintel project run is using this repository") from e
            self._holding = True
            try:
                yield
            finally:
                state = getattr(self, "state", None)
                trusted = str(self.ws) in _TRUSTED  # a run that was refused clears nothing
                if state and "git_held" in state and trusted and not self._config_moved():
                    del state["git_held"]  # it ended with the config it began with
                    try:
                        self._save()
                    except OSError as e:  # a full disk: the hold stays, and is the same config
                        if e.errno != errno.ENOSPC:
                            raise
                _TRUSTED.pop(str(self.ws), None)  # the next run takes its own look at the config
                _OWN_SPARSE.pop(str(self.ws), None)
                with self._beat_lock:  # a beat on its way is written before the lock is let go
                    self._holding = False

    def _trust_config(self) -> None:
        """Hold every git command of this run to the git config as it is now."""
        now, held = _git_fingerprint(self.ws), self.state.get("git_held")
        if held and held != now and not self.trust_git_config:
            raise ProjectError(
                "git config is not what the last run began with: it changed under that run, or "
                "after a run that did not end cleanly. Look at .git/config, config.worktree, "
                "info/, hooks/ and any file they include, and put them back. If the change is "
                "your own, run again with --trust-git-config")
        self.state["git_held"] = now  # written down first: a crash or a failed gate keeps it
        _TRUSTED[str(self.ws)] = now
        # what a sparse checkout left out is taken once per set of patterns, not on each resume
        rules = _git_dirs(self.ws)[0] / "info" / "sparse-checkout"  # a linked worktree has its own
        key = hashlib.sha256(rules.read_bytes() if rules.is_file() else b"").hexdigest()
        kept = self.state.get("sparse_own") or {}
        if kept.get("patterns") == key:
            _OWN_SPARSE[str(self.ws)] = set(kept["paths"])
        else:
            _OWN_SPARSE.pop(str(self.ws), None)
            unhide(self.ws)
            self.state["sparse_own"] = {"patterns": key,
                                        "paths": sorted(_OWN_SPARSE[str(self.ws)])}
        self._save()

    def _config_moved(self) -> bool:
        """Whether git config is no longer what this run began with."""
        held = _TRUSTED.get(str(self.ws))
        return held is not None and _git_fingerprint(self.ws) != held

    def _unknown_spend(self) -> bool:
        return self.session_unknown or bool(
            self.project_max_cost is not None and self.state.get("cost_unknown"))

    def _record_cost(self, result: Any) -> None:
        if result.cost_usd is None or not getattr(result, "cost_complete", True):
            self.state["cost_unknown"] = self.session_unknown = True
            if self.request_id:
                self.state["workspace_run"]["incomplete"] = True
        self.state["spent_usd"] += result.cost_usd or 0.0

    def run(self, redo: str | None = None, *, continuing: bool = False,
            retry_final: str | None = None) -> int:
        if git(self.ws, "rev-parse", "--is-inside-work-tree", check=False).returncode != 0:
            raise ProjectError(f"{self.ws} is not a git repository; run `git init` and commit once")
        self._warn_rules_cut()
        self.limit_hit = self.backend_down = False
        with self._exclusive():
            self.state = self._load_state()  # read only under the lock, so no run sees stale state
            self._trust_config()  # before any git command that could run a program the config names
            self._recover()  # before a redo drops the record of an attempt that was running
            if retry_final is not None:
                gate = self.state.get("final") or {}
                self._validate_passes()
                if (not retry_final or self.state.get("workspace_run", {}).get("id") != retry_final
                        or self.execution != "docker" or not gate.get("retry_docker")
                        or gate.get("commit") != _head(self.ws)
                        or gate.get("commands") != [c for _, c, _ in self._final_checks()]
                        or self.state.get("pending_feedback")
                        or any(self.state["milestones"].get(m.id, {}).get("status") != "passed"
                               for m in self.plan.milestones)):
                    raise ProjectError("Checks changed. Refresh the project to continue.")
            if not continuing:
                self.state.update(execution=self.execution, image=self.image)
                self.session_unknown = False
                self.max_cost = self.project_max_cost
                if self.request_id:
                    self.state["workspace_run"] = {"id": self.request_id,
                                                   "start_usd": self.state["spent_usd"]}
                    self._save()
                if self.session_max_cost is not None:
                    ceiling = self.state["spent_usd"] + self.session_max_cost
                    self.max_cost = min(self.max_cost or ceiling, ceiling)
                self._prepare_brief()
                if pending := self.state.get("pending_feedback"):
                    if self.feedback and self.feedback.strip() != pending:
                        raise ProjectError("Resume pending feedback before adding another change.")
                    self.feedback = pending
                if self.feedback:
                    if redo or self.brief_update or self.clear_brief or self.attachments:
                        raise ProjectError("Submit feedback separately from redo or brief edits.")
                    self._append_feedback()
            if redo:
                self._redo(redo)
            if (self.brief_update or self.attachments) and self._next() is None:
                self.log("No unfinished milestones. Add a milestone or explicitly use --redo "
                         "before submitting new instructions.")
                return STOPPED
            if not continuing:
                self._save_brief()
                if self.request_id:
                    self.state["workspace_run"]["prepared"] = True
                    self._save()
            with self._beating():
                try:
                    return self._run()
                except KeyboardInterrupt:  # in a check or between steps: a stop, not a crash
                    self.log("  stopped: interrupted; run the same command again to continue")
                    return STOPPED

    def run_waiting(self, wait_s: float, max_waits: int, redo: str | None = None,
                    sleep: Callable[[float], None] = time.sleep) -> int:
        """Run; after a stop at the usage limit or an unreachable backend, wait and run again."""
        waits = 0
        with self._beating():
            while True:
                code = self.run(redo=redo) if waits == 0 else self.run(continuing=True)
                if (code != STOPPED or not (self.limit_hit or self.backend_down)
                        or waits >= max_waits):
                    return code
                waits += 1
                why = "usage limit reached" if self.limit_hit else "model backend unreachable"
                self.log(f"{why} at {time.strftime('%Y-%m-%d %H:%M')}; trying again in "
                         f"{wait_s / 60:.0f} minutes (wait {waits} of {max_waits})")
                self.waiting = {"until": time.time() + wait_s, "why": why, "wait": waits,
                                "of": max_waits}
                self._pulse()
                try:
                    sleep(wait_s)
                except KeyboardInterrupt:
                    self.log("  stopped: interrupted while waiting")
                    return STOPPED
                finally:
                    self.waiting = None

    def prove_red(self) -> int:
        """Run each unfinished done-check on the tree as it is: one that passes proves nothing."""
        green: list[str] = []
        with self._exclusive():
            self.state = self._load_state()
            self._trust_config()
            self._validate_passes()
            if git(self.ws, "status", "--porcelain", "--untracked-files=all").stdout.strip():
                raise ProjectError("--prove-red needs a clean working tree: each check is run on "
                                   "the same starting files, and what a check leaves is removed")
            tree = git(self.ws, "write-tree").stdout.strip()
            kept = _ignored(self.ws)
            at = (_head(self.ws), _branch(self.ws), _git_fingerprint(self.ws))
            env = self.env_factory(self.ws)
            try:
                todo = [(m.id, m.done, m.timeout) for m in self.plan.milestones
                        if self.state["milestones"].get(m.id, {}).get("status") != "passed"]
                if todo:  # the plan's own final checks must be able to fail too
                    todo += [(f"final {n}", c, self.plan.final_timeout)
                             for n, c in enumerate(self.plan.final, 1)]
                for name, command, timeout in todo:
                    stopped = passes = False
                    try:
                        passes = self._check(env, command, timeout).exit_code == 0
                    except KeyboardInterrupt:  # its command is dead: what it did is still looked at
                        stopped = True
                    finally:  # one check's leftovers must not decide the next, nor block the run
                        moved, safe = self._check_moved(*at)
                        if safe:
                            self._put_back(tree, kept)
                    if moved:
                        raise ProjectError(("interrupted, and " if stopped else "")
                                           + f"the check of {name} {moved}")
                    if stopped:
                        self.log("  stopped: interrupted; the tree is as it was")
                        return STOPPED
                    self.log(f"  {name:16s} " + ("ALREADY PASSES before any work" if passes
                                                 else "fails now, as it should"))
                    if passes:
                        green.append(name)
            except KeyboardInterrupt:  # while the tree was looked at or put back: nothing is known
                self.log("  stopped: interrupted before the tree was put back; look at what "
                         "is left in it before anything else")
                return STOPPED
            finally:
                env.close()
        if green:
            self.log(f"{len(green)} check(s) cannot tell whether the work was done: "
                     + ", ".join(green))
        return FAILED if green else DONE

    def _check_moved(self, head: str, branch: str | None,
                     fingerprint: str) -> tuple[str | None, bool]:
        """What a check did to the repository itself, and whether the tree can be put back."""
        if _git_fingerprint(self.ws) != fingerprint:
            return ("changed git config (config, config.worktree or info/); inspect them before "
                    "anything else"), False
        if _branch(self.ws) != branch:
            return f"switched away from branch {branch}; switch back and look at what it did", False
        now = _head(self.ws)
        if now == head:
            return None, True
        if git(self.ws, "merge-base", "--is-ancestor", head, now, check=False).returncode:
            return (f"rewrote history: {head[:7]} is no longer an ancestor of HEAD; look at the "
                    "branch before anything else"), False
        git(self.ws, "reset", "-q", "--soft", head)  # its own commits are folded away
        return "made commits of its own (taken back)", True

    def _put_back(self, tree: str, kept: set[str]) -> None:
        """The working tree as it was before a check ran, down to the ignored files it made."""
        git(self.ws, "read-tree", tree)
        git(self.ws, "checkout-index", "-a", "-f")
        git(self.ws, "clean", "-fdq")
        for p in sorted(_ignored(self.ws) - kept):
            path = self.ws / p
            path.unlink(missing_ok=True)
            with contextlib.suppress(OSError):
                path.parent.rmdir()  # only when the check's file was all it held

    def _final(self, checked: dict | None = None) -> int:
        try:
            return self._check_final(checked)
        except DockerError as exc:
            reason = redact(str(exc))[:600]
            self.state["final"].update(passed=None, stopped_because=reason,
                                       retry_docker=self.execution == "docker")
            self._save()
            self.log(f"stopped: {reason}")
            return STOPPED

    def _final_checks(self) -> list[tuple[str, str, int]]:
        checks = ([(f"milestone {m.id}", m.done, m.timeout) for m in self.plan.milestones]
                  if self.plan.recheck else [])
        checks += [(f"final check {n}", c, self.plan.final_timeout)
                   for n, c in enumerate(self.plan.final, 1)]
        return checks

    def _check_final(self, checked: dict | None) -> int:
        """The finished work checked as a whole: every done-check again, then the plan's own."""
        checks = self._final_checks()
        if not checks:
            if self.state.pop("final", None) is not None:  # the plan's gate was switched off
                self._save()
            return DONE
        if git(self.ws, "status", "--porcelain", "--untracked-files=all").stdout.strip():
            raise ProjectError("the finished work has uncommitted changes, and the final gate "
                               "judges a commit: commit or discard them, then run the same "
                               "command again")
        head, was = _head(self.ws), self.state.get("final") or {}
        commands = [c for _, c, _ in checks]
        if ((checked is was or self.execution == was.get("execution", "local") == "local")
                and was.get("passed") and was.get("commit") == head
                and was.get("commands") == commands):
            self.log(f"final gate: passed on this commit ({head[:7]}) already")
            return DONE
        self.log(f"final gate: {len(checks)} check(s) on the finished work ({head[:7]})")
        self.state["final"] = {"commit": head, "passed": None, "commands": commands, "checks": []}
        self._save()  # a run killed in the middle leaves a gate that has not passed
        tree, kept = git(self.ws, "write-tree").stdout.strip(), _ignored(self.ws)
        at = (head, _branch(self.ws), _git_fingerprint(self.ws))
        results = self.state["final"]["checks"]
        env, text, unrestored = self.env_factory(self.ws), [], False
        try:
            for what, command, timeout in checks:
                output, moved, safe, stopped, lost = "", None, True, None, False
                low = _LowWater(self.ws, tempfile.gettempdir())
                try:
                    with low:
                        r = self._check(env, command, timeout)
                    passed = r.exit_code == 0 and not r.timed_out
                    verdict = (f"timed out after {timeout}s" if r.timed_out
                               else f"exit {r.exit_code}")
                    output = f"{r.stdout}\n{r.stderr}".strip()
                except KeyboardInterrupt as e:  # its command is dead: what it did still counts
                    stopped = e
                except DockerError:
                    raise
                except DownloadDeclined as exc:
                    self.state["final"]["stopped_because"] = str(exc)
                    self._save()
                    self.log(f"stopped: {exc}")
                    return STOPPED
                except Exception as e:  # a check that cannot run has not passed
                    passed, verdict = False, f"{type(e).__name__}: {e}"
                finally:
                    try:
                        moved, safe = self._check_moved(*at)
                        if safe:  # what a check leaves must not decide the next, nor stay behind
                            self._put_back(tree, kept)
                    except Exception:
                        if not low.filled(output):
                            raise
                        moved, safe, lost = None, False, True  # still full: stop here
                if stopped and not moved:
                    raise stopped  # nothing was judged: the gate has neither passed nor failed
                if moved:  # a check judges the work; it does not move the repository
                    passed = False
                    verdict = f"the check {moved}" + (", and was interrupted" if stopped else "")
                if lost or (not passed and low.filled(output)):  # a pass it could not tidy is none
                    passed, verdict = False, DISK_FULL
                unrestored = unrestored or lost
                results.append({"what": what, "command": command, "passed": passed,
                                "verdict": verdict})
                text.append(f"$ {command}\n{what}: {verdict}\n\n{redact(output)[-20000:]}")
                try:
                    self.log(f"  {what:24s} " + ("passes" if passed else f"FAILS ({verdict})"))
                except OSError:
                    if verdict != DISK_FULL:
                        raise
                if stopped or not safe or verdict == DISK_FULL:
                    break  # interrupted, the tree is not the one judged, or no room to judge
        finally:
            env.close()
        failed = [r["what"] for r in results if not r["passed"]]
        full = [r["what"] for r in results if r["verdict"] == DISK_FULL]
        folder = self.out / "final"
        only_space = bool(failed) and len(full) == len(failed)  # only the machine failed
        try:
            folder.mkdir(parents=True, exist_ok=True)
            _put(folder / "check.txt", "\n\n".join(text))
            self.state["final"] = {"commit": head, "execution": self.execution,
                                   "passed": not failed, "commands": commands,
                                   "checks": results, "time": time.strftime("%Y-%m-%dT%H:%M:%S")}
            if only_space:
                self.state["final"]["no_space"] = True
            self._save()
        except OSError:
            if not full:  # the disk filled during the gate: its report may not fit either
                raise
        if only_space:
            why = f"final gate stopped: {_no_space(self.ws, ', '.join(full))}"
            if unrestored:
                why += ("; the working tree could not be put back as the commit left it, so "
                        "look at `git status` first")
            try:
                self.log(why)
            except OSError:  # still full: the stop is said, if it cannot be written
                with contextlib.suppress(OSError):
                    print(why, file=sys.stderr, flush=True)
            return STOPPED
        if failed:
            said = (f"final gate FAILED: {', '.join(failed)}. Each milestone passed on its own, "
                     "so a later one broke an earlier one, or the whole does not meet the final "
                     f"checks. Output: {folder / 'check.txt'}. Fix it (--redo MILESTONE, or by "
                     "hand and commit) and run the same command again."
                     + (" The disk filled up during the last check and the working tree could not "
                        "be put back as the commit left it: look at `git status` first."
                        if unrestored else ""))
            try:
                self.log(said)
            except OSError:
                if not full:
                    raise
                with contextlib.suppress(OSError):
                    print(said, file=sys.stderr, flush=True)
            return FAILED
        self.log("final gate passed: the finished work meets every check")
        return DONE

    def _recover(self) -> None:
        """Account for an attempt that was running when the previous process died."""
        # every saved record, also milestones the plan no longer has: their spend still counts
        for mid, rec in list(self.state["milestones"].items()):
            for old in rec.get("attempts") or []:  # its check was running when the process died
                if old.get("verdict") == UNCHECKED:
                    old["verdict"] = "the harness stopped during this attempt's done-check"
                    self._save()
            running = rec.get("running")
            if not running:
                continue
            if running.get("attempt") == "review" and not running.get("undone"):
                self._after_review(mid, rec, running)  # stops here if the tree needs a look
            if not running.get("charged"):  # counted when it ended; only its tree was left to see
                cost, exact = recorded_cost(Path(running["run_dir"]))  # read while the record stays
                rec.pop("running")
                self.state["spent_usd"] = self.state["spent_usd"] + (cost or 0.0)
                if cost is None or not exact:
                    self.state["cost_unknown"] = True
                rec.setdefault("attempts", []).append({
                    "run_dir": running["run_dir"], "stop_reason": "crashed", "cost_usd": cost,
                    "passed": False, "verdict": "the harness stopped during this attempt"})
                self.state["dirty_from"] = mid  # a removed milestone's edits then need a clean tree
            rec.pop("running", None)
            self._save()  # settled on disk before the ref that kept its tree goes
            if running.get("ref"):
                git(self.ws, "update-ref", "-d", running["ref"], check=False)

    def _run(self) -> int:
        self._recover()
        start = self._next()
        if start is None:
            if self.state.get("branch"):
                current = _branch(self.ws)
                if current is None:
                    raise ProjectError("HEAD is detached; switch back to "
                                       f"{self.state['branch']} first")
                self._check_history(current)
            self.log(f"project {self.plan.name}: every milestone has passed")
            return self._final()
        dirty_ok = self.state.get("dirty_from") == self.plan.milestones[start].id
        branch = preflight(self.ws, self.allow_main, dirty_ok)
        self._check_history(branch)
        if (dirty_ok and not self.keep_tree
                and git(self.ws, "status", "--porcelain", "-uall").stdout
                and self.state.get("pending_patch") != self._pending_patch(self._tree_now())):
            raise ProjectError("uncommitted changes differ from the saved work or no snapshot "
                               "exists. Inspect and stash unrelated edits before resuming, or "
                               "use --keep-tree to include the inspected changes.")
        self.state["branch"] = branch
        if self.kit and seed_kit(self.ws, self.kit):
            self.log(f"UI kit copied into {KIT_DIR}/")
        if self.audit and seed_audit(self.ws, self.audit):
            self.log(f"layout check copied into {AUDIT_DIR}/")
        self.log(f"project {self.plan.name}: {len(self.plan.milestones)} milestones, "
                 f"branch {branch}, state {self.state_path}")
        checked = None
        for i in range(start, len(self.plan.milestones)):
            m = self.plan.milestones[i]
            rec = self.state["milestones"].setdefault(m.id, {"status": "pending", "attempts": []})
            if rec.get("status") != "passed":
                try:
                    code = self._milestone(i, m, rec, branch)
                except (CheckBlocked, DockerError) as exc:
                    if rec.get("running"):
                        raise
                    return self._stop(m, rec, STOPPED, str(exc))
                if code != DONE:
                    return code
            if m.checkpoint and not rec.get("reviewed"):
                if i == len(self.plan.milestones) - 1:  # nobody is asked to approve unchecked work
                    code = self._final()
                    if code != DONE:
                        return code
                    checked = self.state.get("final")
                code = self._checkpoint(i, m, rec)
                if code != DONE:
                    return code
        self.log(f"project {self.plan.name}: all {len(self.plan.milestones)} milestones passed")
        return self._final(checked)

    def _check_history(self, branch: str) -> None:
        """Resume only where the state still describes this branch and its history."""
        stored = self.state.get("branch")
        if stored and stored != branch:
            raise ProjectError(f"the saved state is for branch {stored}, but {branch} is checked "
                               "out; switch back, or use a different --out for this branch")
        for m in self.plan.milestones:
            commit = self.state["milestones"].get(m.id, {}).get("commit")
            if commit and git(self.ws, "merge-base", "--is-ancestor", commit, "HEAD",
                              check=False).returncode != 0:
                raise ProjectError(f"milestone {m.id}'s commit {commit[:7]} is no longer in "
                                   f"{branch}'s history; use --redo {m.id} to build it again")

    def _checkpoint(self, i: int, m: Milestone, rec: dict[str, Any]) -> int:
        commit = rec.get("commit")
        changed = commit and not rec.get("no_changes")
        stat = git(self.ws, "show", "--stat", "--format=", commit).stdout if changed else ""
        notes = review_notes(self.state, [x.id for x in self.plan.milestones[:i + 1]])
        shots = rec.get("preview") or {}
        if shots.get("files"):
            look = (f"Screens to look at before you approve, in {shots['dir']}:\n"
                    + "\n".join(f"  {name}" for name in shots["files"]) + "\n")
        elif shots:
            look = (f"The preview command wrote no files (exit {shots.get('exit')}): "
                    f"{shots.get('output', '')[-300:]}\n")
        else:
            look = ""
        text = (f"\ncheckpoint after [{i + 1}] {m.id}: {m.title}\n"
                f"commit {str(commit)[:7] if changed else '(no changes)'}\n{stat.rstrip()}\n"
                + (f"Left for you by the reviewer:\n{notes}\n" if notes else "") + look
                + "Review it now: run the app, read the diff.")
        ok = True if self.yes else self.review(text)
        if ok is None:
            rec["status"] = "passed"
            self._save()
            self.log(f"[{i + 1}] {m.id}: waiting for your review of commit "
                     f"{str(commit)[:7]}; re-run with --yes to continue")
            return AWAITING_REVIEW
        if not ok:
            self.log(f"[{i + 1}] {m.id}: not approved; fix it by hand or use --redo {m.id}")
            self._save()
            return AWAITING_REVIEW
        rec["reviewed"] = True
        self._save()
        return DONE

    def _review_scope(self, m: Milestone, base: str) -> str:
        inputs = [base, m.digest(), self.state.get("brief_id"), self.plan.goal, self.plan.specs,
                  self.plan.rules, self.owner_rules, self.plan.design, self.plan.kind,
                  self.plan.protect, m.protect, m.title]
        return hashlib.sha256(json.dumps(inputs).encode()).hexdigest()

    def _milestone(self, i: int, m: Milestone, rec: dict[str, Any], branch: str) -> int:
        n = len(self.plan.milestones)
        self.log(f"[{i + 1}/{n}] {m.id}: {m.title}")
        head = _head(self.ws)
        base = rec.get("base") or head
        left = rec.get("left_at")  # where a stop of our own left the branch; a crash leaves none
        if left and head != left and git(self.ws, "merge-base", "--is-ancestor", left, head,
                                         check=False).returncode == 0:
            base = self._moved(m, base, left, head)
        rec.pop("left_at", None)
        rec.update(base=base, status="running")
        self._save()
        protect = _glob_rx(self.plan.protect + m.protect)
        failure, cut_short = rec.get("last_failure"), rec.get("cut_short")
        findings = rec.get("review_findings")  # set while the builder is fixing what a review found
        rounds = _review_rounds(rec)
        base_cfg = dataclasses.replace(self.cfg, max_steps=m.max_steps) if m.max_steps else self.cfg
        if rec.get("needs_visual_review") and not (self.visual_review and m.preview):
            return self._stop(m, rec, STOPPED, "resume this pending review with --visual-review "
                              "and a preview command")
        scope = self._review_scope(m, base)
        if rec.get("pending_review") and rec.get("review_scope") != scope:
            rec.pop("pending_review")
        resume_review = rec.pop("retry_review", False) or self.require_clean_review
        if rec.get("pending_review") and resume_review and self._reviewed(m, 0):
            if not self._reviewed(m, rounds):
                return self._stop(m, rec, STOPPED, "the fix is awaiting independent review; "
                                  "raise --review-rounds to continue")
            unhide(self.ws)
            stage(self.ws)
            same = git(self.ws, "write-tree").stdout.strip() == rec["pending_review"]
            if same:
                env = self.env_factory(self.ws)
                fingerprint = _git_fingerprint(self.ws)
                try:
                    with _LowWater(self.ws, tempfile.gettempdir()) as low:
                        check = self._check(env, m.done, m.timeout)
                except KeyboardInterrupt:
                    return self._stop(m, rec, STOPPED, "interrupted during the resumed done-check")
                finally:
                    env.close()
                problem = self._guards(base, branch, fingerprint, "the resumed done-check")
                if problem:
                    return self._stop(m, rec, STOPPED, problem)
                touched = [p for p in changed_paths(self.ws, base)
                           if p != self.plan.notes_file and any(rx.match(p) for rx in protect)]
                if touched:
                    restore_paths(self.ws, base, touched)
                if touched or made_repos(self.ws, base) or check.exit_code or check.timed_out:
                    rec.pop("pending_review", None)
                    rec["last_failure"] = "the resumed done-check failed; inspect and retry"
                    return self._stop(m, rec, STOPPED, rec["last_failure"])
                if git(self.ws, "write-tree").stdout.strip() != rec["pending_review"]:
                    rec.pop("pending_review")
                    return self._stop(m, rec, STOPPED, "the resumed check changed the work; "
                                      "inspect the changes before resuming")
                self.log("  resuming independent review after a fresh passing check")
                code, findings = self._review(i, m, rec, base, branch, base_cfg)
                if code is not None:
                    return code
                rec.pop("pending_review", None)
                if not findings:
                    rec.pop("fix_unreviewed", None)
                    rec.pop("review_findings", None)
                    self._save()
                    if m.preview and not self.visual_review:
                        problem = self._preview(m, rec, Path(rec["attempts"][-1]["run_dir"]))
                        if problem:
                            return self._stop(m, rec, STOPPED, problem)
                    return self._commit(i, m, rec, base)
                rounds += 1
                failure = cut_short = None
                rec.update(last_failure=None, cut_short=None, review_findings=findings,
                           review_rounds=rounds)
            else:
                rec.pop("pending_review", None)
        attempt, tries_left, infra_left = len(rec["attempts"]), m.retries + 1, INFRA_RETRIES
        while tries_left > 0:
            attempt += 1
            if self.max_cost is not None and self.state["spent_usd"] >= self.max_cost:
                return self._stop(m, rec, OVER_BUDGET, f"spent ${self.state['spent_usd']:.2f} "
                                  f"of the ${self.max_cost:.2f} budget")
            if self.max_cost is not None and self._unknown_spend():
                return self._stop(m, rec, OVER_BUDGET, "some earlier cost is not fully known, "
                                  "so the budget cannot be enforced; raise --max-cost or drop "
                                  "it to continue")
            run_dir = _fresh_dir(self.out / f"{i + 1:02d}-{m.id}", f"attempt-{attempt}")
            cfg = base_cfg
            if self.max_cost is not None:
                left = self.max_cost - self.state["spent_usd"]
                cap = left if base_cfg.max_cost_usd is None else min(left, base_cfg.max_cost_usd)
                cfg = dataclasses.replace(base_cfg, max_cost_usd=cap)
            fingerprint = _git_fingerprint(self.ws)
            direction = self._direction(m, rec)
            cfg = dataclasses.replace(cfg, skills=direction.skills)
            env = self.env_factory(self.ws)
            res = check = low = None
            touched: list[str] = []
            made: list[str] = []
            try:
                if attempt == 1 and self._check(env, m.done, m.timeout).exit_code == 0:
                    rec["warning"] = ("the done-check already passed before any work, so it "
                                      "cannot tell whether this milestone was done")
                    self.log(f"  warning: {rec['warning']}")
                from .agent import Agent

                dirty = bool(git(self.ws, "status", "--porcelain").stdout.strip())
                prompt = compose_prompt(self.plan, m, i, self.state, failure, dirty, cut_short,
                                        findings, self.owner_rules, self._reviewed(m, rounds))
                prompt = self.brief.prompt() + direction.prompt() + prompt
                self.state.pop("pending_patch", None)
                rec["running"] = {"attempt": attempt, "run_dir": str(run_dir),
                                  **direction.record()}
                self.log(f"  strategy: {direction.strategy}, "
                         f"skills: {', '.join(cfg.skills) or 'base'}")
                self.state["dirty_from"] = m.id
                self._save()
                try:
                    res = Agent(self.provider_factory(self.mc), env, cfg, run_dir=run_dir,
                                echo=self.echo, end_status=False,
                                attachments=self.brief.images,
                                approval_callback=self._approve).run(prompt)
                except KeyboardInterrupt:
                    return self._stop(m, rec, STOPPED, "interrupted")
                except Exception as e:  # keep the state resumable whatever broke
                    return self._stop(m, rec, STOPPED, f"{type(e).__name__}: {e}")
                self._charge(rec, res, run_dir)
                if res.stop_reason == "interrupted":
                    return self._stop(m, rec, STOPPED, "interrupted")
                kind = getattr(res, "error_kind", None) if res.stop_reason == "error" else None
                if kind == "usage_limit":
                    self.limit_hit = True
                    rec["cut_short"] = "the model's usage limit was reached"
                    return self._stop(m, rec, STOPPED, "the model's usage limit was reached; run "
                                      "the same command again once it resets. Work so far is "
                                      "kept in the working tree")
                problem = self._guards(base, branch, fingerprint, "the agent")
                if problem:
                    return self._stop(m, rec, STOPPED, problem)
                touched = [p for p in changed_paths(self.ws, base)
                           if p != self.plan.notes_file and any(rx.match(p) for rx in protect)]
                made = made_repos(self.ws, base)
                if touched:
                    restore_paths(self.ws, base, touched)
                elif not made:
                    with _LowWater(self.ws, tempfile.gettempdir()) as low:
                        check = self._check(env, m.done, m.timeout)
                    problem = self._guards(base, branch, fingerprint, "the done-check")
                    if problem:
                        return self._stop(m, rec, STOPPED, problem)
                    touched = [p for p in changed_paths(self.ws, base) if p != self.plan.notes_file
                               and any(rx.match(p) for rx in protect)]
                    made = made_repos(self.ws, base)
                    if touched:  # the check itself edited protected paths
                        restore_paths(self.ws, base, touched)
                    if touched or made:
                        check = None
            except KeyboardInterrupt:  # in a done-check: its command is dead, the work is kept
                if res is None:
                    rec.pop("running", None)  # no agent ran in this attempt
                return self._stop(m, rec, STOPPED, "interrupted during the done-check")
            finally:
                env.close()
            cost = res.cost_usd
            passed = check is not None and check.exit_code == 0 and not check.timed_out
            if touched:
                verdict = "protected paths changed: " + ", ".join(touched) + " (restored)"
            elif made:  # git is never run inside one, so what is in it would not be committed
                verdict = ("a git repository was made inside the workspace (" + ", ".join(made)
                           + "): remove its .git folder so that its files can be committed")
            elif check.timed_out:
                verdict = f"check timed out after {m.timeout}s"
            else:
                verdict = f"check exit {check.exit_code}"
            output = "" if check is None else f"{check.stdout}\n{check.stderr}".strip()
            full = not passed and check is not None and low is not None and low.filled(output)
            incomplete = passed and res.stop_reason != "completed"
            if res.stop_reason != "completed":
                passed = False
                verdict = f"builder ended with {res.stop_reason}; {verdict}"
            if full:
                verdict = DISK_FULL
            try:
                (run_dir / "check.txt").parent.mkdir(parents=True, exist_ok=True)
                _put(run_dir / "check.txt", f"$ {m.done}\n{verdict}\n\n{output[-20000:]}")
            except OSError:
                if not full:
                    raise
            rec["attempts"][-1].update(passed=passed, verdict=verdict)
            if full:  # the machine, not the work: the builder is not sent to fix it
                why = _no_space(self.ws, "the done-check")
                try:
                    return self._stop(m, rec, STOPPED, why)
                except OSError:  # still full: the stop is said, if it cannot be written
                    with contextlib.suppress(OSError):
                        print(f"  stopped: {why}", file=sys.stderr, flush=True)
                    return STOPPED
            spent = "n/a" if cost is None else f"${cost:.3f}"
            self.log(f"  attempt {attempt}: agent {res.stop_reason} in {res.turns} turns "
                     f"({spent}); {'PASS' if passed else 'FAIL'}: {verdict}")
            if res.stop_reason == "budget" and self.max_cost is not None and (
                    self.state["spent_usd"] >= self.max_cost or self._unknown_spend()):
                return self._stop(m, rec, OVER_BUDGET, "budget exhausted during the build. "
                                  "Resume with a new budget to finish the attempt")
            unfixed = incomplete and bool(findings)
            if incomplete and rec.get("warning") and not unfixed:
                return self._stop(m, rec, STOPPED, "the check already passed before work began "
                                  f"and the builder stopped early ({res.stop_reason}). "
                                  "Resume with a check that verifies the requested change")
            if passed:
                rec["summary"] = res.final_text
                rec.pop("cut_short", None)
                if self._reviewed(m, rounds):
                    code, findings = self._review(i, m, rec, base, branch, base_cfg)
                    if code is not None:
                        return code
                    if findings:
                        rounds += 1
                        failure = cut_short = None
                        rec.update(last_failure=None, cut_short=None, review_findings=findings,
                                   review_rounds=rounds)
                        self._save()
                        continue  # one more builder pass; the check passed, so no retry is used
                    rec.pop("fix_unreviewed", None)  # a clean review saw whatever was fixed
                elif findings:  # a fix was owed and no review will see it
                    found = [r for r in rec.get("reviews") or [] if r.get("blocking")]
                    last = found[-1] if found else {}
                    rec["fix_unreviewed"] = n = len(last.get("blocking", []))
                    if self.require_clean_review and self._reviewed(m, 0):
                        stage(self.ws)
                        rec["review_scope"] = scope
                        rec["pending_review"] = git(self.ws, "write-tree").stdout.strip()
                        return self._stop(m, rec, STOPPED, "tests passed, but the fix is awaiting "
                                          "independent review; raise --review-rounds or explicitly "
                                          "use --allow-unreviewed-fixes after inspecting it")
                    self.log(f"  the fix for the last review's {n} finding(s) was checked by the "
                             "done-check only; look at it yourself")
                rec.pop("pending_review", None)
                if m.preview and not self.visual_review:
                    problem = self._preview(m, rec, run_dir)
                    if problem:
                        return self._stop(m, rec, STOPPED, problem)
                return self._commit(i, m, rec, base)
            rec["last_words"] = redact((res.final_text or "").strip())[:2000]
            failure = (f"The check passes, but your last pass ended early ({res.stop_reason}) "
                       "with the review findings still open; address each of them."
                       if unfixed else f"Last check result: {verdict}.\n" + (
                           f"Check output:\n{failure_excerpt(redact(output), TAIL)}"
                           if output else ""))
            cut_short = None
            if kind in INFRA_KINDS:  # the backend failed, not the work: not one of the retries
                cut_short = {"flagged": "the model's safety filter stopped a step",
                             "transient": "the model backend kept failing"}.get(
                                 kind, "the model backend returned an error")
                rec["attempts"][-1]["cut_short"] = kind
                infra_left -= 1
                if infra_left < 0:
                    self.backend_down = kind == "transient"  # worth a wait; others need a person
                    rec.update(last_failure=failure, cut_short=cut_short)
                    return self._stop(m, rec, STOPPED, f"{cut_short} {INFRA_RETRIES + 1} times "
                                      f"in a row ({(res.error or '')[:300]}); run the same "
                                      "command again to continue")
            else:
                infra_left = INFRA_RETRIES
                tries_left -= 1
                if not passed and check is not None:
                    tree = git(self.ws, "write-tree").stdout.strip()
                    count = track_failure(rec["attempts"], tree, scope, failure)
                    if count >= 3 and tries_left:
                        rec.update(last_failure=failure, cut_short=None)
                        return self._stop(m, rec, STOPPED, "the same check failed three times "
                                          "on identical code. Inspect the check and failure "
                                          "before spending more on this milestone")
            rec.update(last_failure=failure, cut_short=cut_short)
            self._save()
        if rec.get("last_words"):  # a builder that says the check cannot pass is often right
            self.log("  the builder's last words: " + " ".join(rec["last_words"].split())[:600])
        return self._stop(m, rec, FAILED, f"failed after {m.retries + 1} attempts; see "
                          f"{self.out / f'{i + 1:02d}-{m.id}'}")

    def _reviewed(self, m: Milestone, rounds: int = 0) -> bool:
        """Whether work on this milestone that passes its check is reviewed before its commit."""
        wanted = self.plan.review if m.review is None else m.review
        return bool(self.reviewer and wanted and rounds < self.review_rounds)

    def _preview(self, m: Milestone, rec: dict[str, Any], run_dir: Path) -> str | None:
        """Run the preview command for the person at the checkpoint; returns a reason to stop."""
        import shlex

        out_dir = run_dir / "preview"
        out_dir.mkdir(parents=True, exist_ok=True)
        stage(self.ws)
        tree = git(self.ws, "write-tree").stdout.strip()  # the command must not change the work
        env = self.env_factory(self.ws)
        try:
            where = shlex.quote(env.prepare_preview() if hasattr(env, "prepare_preview")
                                else str(out_dir))
            r = self._check(env, f"export LINTEL_PREVIEW_DIR={where}; {m.preview}",
                               timeout=m.timeout)
            if hasattr(env, "collect_preview"):
                env.collect_preview(str(out_dir))
            code, output = r.exit_code, f"{r.stdout}\n{r.stderr}".strip()
        except CheckBlocked:
            raise
        except Exception as e:  # evidence for a person: its failure never fails the work
            code, output = -1, f"{type(e).__name__}: {e}"
        finally:
            env.close()
        if self._config_moved():  # before the tree is put back: that would run what it names
            return ("the preview command changed git config (config, config.worktree or info/); "
                    "nothing was committed. Inspect them first.")
        git(self.ws, "read-tree", tree)
        git(self.ws, "checkout-index", "-a", "-f")
        git(self.ws, "clean", "-fdq")
        if out_dir.is_symlink() or not out_dir.is_dir():
            return "the preview command removed or replaced its output directory"
        files = sorted(p.name for p in out_dir.iterdir() if not p.is_symlink() and p.is_file())
        rec["preview"] = {"dir": str(out_dir), "exit": code, "files": files,
                          "output": output[-TAIL:]}
        self.log(f"  preview: {len(files)} files in {out_dir}" if files
                 else f"  preview: nothing written (exit {code})")
        self._save()
        return None

    def _review(self, i: int, m: Milestone, rec: dict[str, Any], base: str, branch: str,
                base_cfg: HarnessConfig, again: bool = False) -> tuple[int | None, str | None]:
        """Have a fresh agent check work that passed: (a stop code, or findings to fix first)."""
        rec["review_scope"] = self._review_scope(m, base)
        if self.max_cost is not None and (self.state["spent_usd"] >= self.max_cost
                                          or self._unknown_spend()):
            if self.require_clean_review:
                stage(self.ws)
                rec["pending_review"] = git(self.ws, "write-tree").stdout.strip()
                if self.visual_review and m.preview:
                    rec["needs_visual_review"] = True
            rec.setdefault("reviews", []).append({"skipped": "budget"})
            rec["cut_short"] = "the budget ran out before the review"
            if self.session_max_cost is not None:
                return self._stop(m, rec, OVER_BUDGET, "review paused because the run budget "
                                  "is spent or usage is incomplete. Resume with a new budget"), None
            return self._stop(m, rec, STOPPED, "the budget is spent before this milestone's "
                              "review, and nothing is committed unreviewed; raise --max-cost and "
                              "run the same command again (or pass --no-review). Work so far is "
                              "kept in the working tree"), None
        stage(self.ws)
        tree = git(self.ws, "write-tree").stdout.strip()  # the builder's work, exactly
        if i >= len(self.original.milestones) and not git(
                self.ws, "diff", "--cached", "--quiet", base, check=False).returncode:
            rec.pop("pending_review", None)
            return self._stop(m, rec, STOPPED, "Feedback produced no file changes. "
                              "Review skipped. Check the request before continuing."), None
        stat = git(self.ws, "diff", "--cached", "--stat", base).stdout
        run_dir = _fresh_dir(self.out / f"{i + 1:02d}-{m.id}", "review")
        screenshots = []
        if self.require_clean_review:
            rec["pending_review"] = tree
        if self.visual_review and m.preview:
            from .media import preview_images

            rec["needs_visual_review"] = True
            self._save()
            problem = self._preview(m, rec, run_dir)
            if problem:
                return self._stop(m, rec, STOPPED, problem), None
            try:
                if rec["preview"]["exit"] != 0:
                    raise ValueError("preview command failed")
                screenshots = preview_images(run_dir / "preview")
            except (ValueError, OSError) as e:
                return self._stop(m, rec, STOPPED, f"visual review paused: {e}"), None
        names = tuple(image["name"] for image in screenshots)
        cfg = base_cfg
        if self.max_cost is not None:
            left = self.max_cost - self.state["spent_usd"]
            cap = left if base_cfg.max_cost_usd is None else min(left, base_cfg.max_cost_usd)
            cfg = dataclasses.replace(base_cfg, max_cost_usd=cap)
        fingerprint = _git_fingerprint(self.ws)
        ref = REVIEW_REFS + secrets.token_hex(16)  # its own: another worktree's review keeps its
        git(self.ws, "update-ref", ref, tree)  # kept from git gc until it is settled
        direction = self._direction(m, rec, review=True)
        cfg = dataclasses.replace(cfg, skills=direction.skills)
        rec["running"] = {"attempt": "review", "run_dir": str(run_dir), "tree": tree, "ref": ref,
                          **direction.record(),
                          "moved": {x: out for x, (want, out, _) in self._submodules(tree).items()
                                    if out != want}}  # the builder's own moves, by commit
        try:
            env = self.env_factory(self.ws)
        except BaseException:
            rec.pop("running", None)
            rec.update(pending_review=tree, retry_review=True)
            git(self.ws, "update-ref", "-d", ref)
            raise
        from .agent import Agent

        failed = None
        try:
            self._save()
            from .impact import impact

            ask = compose_review_prompt(self.plan, m, i, base, stat, self.owner_rules)
            with contextlib.suppress(OSError, ProjectError, ValueError):
                if hints := impact(self.ws, base, tree):
                    ask += "\n\n" + hints
            if m.criteria and self.require_clean_review:
                ask += ('\n\nTo approve, run the relevant tests with bash during this review. '
                        'Include a "criteria" object in the same verdict JSON with one entry per '
                        'number, for example {"1":{"command":"exact bash command",'
                        '"observed":"specific behavior verified"}}. Each command must have '
                        'succeeded in this review. If verification is impossible, report a '
                        'blocker. Do not invent results.')
            if again:
                ask += ("\n\nThe prior verdict was unusable. Check all required evidence fields "
                        "before replying and return one fenced JSON object.")
            if names:
                ask += ("\n\nReview the rendered UI. After any reference images come these current "
                        f"screenshots in order: {json.dumps(names)}. Inspect each viewport for "
                        "clipping, typography, layout balance, copy density, missing assets, "
                        "hierarchy and compliance with the brief. Cite visible evidence by file "
                        "and region for blockers. Check motion in code or tests. A still cannot "
                        "prove motion. Include a visual object in the verdict JSON mapping each "
                        "exact screenshot filename to a concrete observation about its layout.")
            reviewer = Agent(self.provider_factory(self.reviewer_mc), env, cfg, run_dir=run_dir,
                             attachments=self.brief.images + screenshots, echo=self.echo,
                             end_status=False, approval_callback=self._approve)
            res = reviewer.run(self.brief.prompt() + direction.prompt() + ask)
        except KeyboardInterrupt:
            failed = "interrupted"
        except Exception as e:
            failed = f"{type(e).__name__}: {e}"
        finally:
            env.close()  # what the reviewer left running stops before its edits are undone
        if failed is not None:
            self._reviewer_undone(rec, tree, base, branch)
            return self._stop(m, rec, STOPPED, failed), None
        problem = self._guards(base, branch, fingerprint, "the reviewer")
        back = self._undo_reviewer(tree, base, branch, rec["running"])
        if not back:  # kept, counted: the next run looks at the tree before anything is built on it
            rec["running"]["charged"] = True
            problem = problem or "the builder's work could not be put back after the review"
        self._record_cost(res)
        entry = {"run_dir": str(run_dir), "stop_reason": res.stop_reason, "turns": res.turns,
                 "cost_usd": res.cost_usd, "time": time.strftime("%Y-%m-%dT%H:%M:%S")}
        entry.update(direction.record())
        if names:
            entry["screenshots"] = list(names)
        if self.state.get("brief_id"):
            entry["brief_id"] = self.state["brief_id"]
        rec.setdefault("reviews", []).append(entry)
        if back:
            self.state["pending_patch"] = self._pending_patch(tree)
            rec.pop("running", None)
        self._save()  # counted and settled on disk before the ref that guards the tree goes
        if back:
            git(self.ws, "update-ref", "-d", ref, check=False)
        if problem:  # every way out below that is not a finished review says so in its record
            entry["unusable"] = "the reviewer broke a rule of the run"
            return self._stop(m, rec, STOPPED, problem), None
        if res.stop_reason == "interrupted":
            entry["unusable"] = "it was interrupted"
            return self._stop(m, rec, STOPPED, "interrupted"), None
        if res.stop_reason == "error" and getattr(res, "error_kind", None) == "usage_limit":
            self.limit_hit = True
            entry["unusable"] = "the model's usage limit was reached"
            rec["cut_short"] = "the model's usage limit was reached"
            return self._stop(m, rec, STOPPED, "the model's usage limit was reached during the "
                              "review; run the same command again once it resets. Work so far "
                              "is kept in the working tree"), None
        kind = getattr(res, "error_kind", None) if res.stop_reason == "error" else None
        if kind in INFRA_KINDS:  # the backend failed, not the reviewer: never commit unreviewed
            self.backend_down = kind == "transient"
            if self.backend_down:
                rec.update(pending_review=tree, retry_review=True)
            entry["unusable"] = f"the model backend failed ({kind})"
            rec["cut_short"] = "the model backend failed during the review"
            return self._stop(m, rec, STOPPED, "the model backend failed during the review "
                              f"({(res.error or '')[:200]}); run the same command again. Work so "
                              "far is kept in the working tree"), None
        evidence, coverage = {}, {}
        blocking, later, readable = parse_review(
            res.final_text, screenshots=names, evidence=evidence, coverage=coverage)
        if evidence:
            entry["visual"] = evidence
        missing = False
        if readable and not blocking and m.criteria and self.require_clean_review:
            entry["criteria"] = verified_criteria(
                m.criteria, coverage, reviewer.successful_commands)
            missing = not entry["criteria"]
        if res.stop_reason != "completed" or not readable or missing:
            why = (f"it ended with {res.stop_reason}" if res.stop_reason != "completed"
                   else "criteria lacked matching successful test commands" if missing
                   else "missing findings or screenshot observations" if names
                   else "its reply had no findings list")
            entry["unusable"] = why
            self.log(f"  review: not usable ({why}); see {run_dir}")
            self._save()
            if not again:
                return self._review(i, m, rec, base, branch, base_cfg, again=True)
            rec["cut_short"] = "the review did not finish"
            return self._stop(m, rec, STOPPED, f"two reviews in a row could not be used ({why}), "
                              "and nothing is committed unreviewed; run the same command again "
                              "to review once more, or pass --no-review. Work so far is kept in "
                              "the working tree"), None
        rec.pop("pending_review", None)
        if not blocking:
            rec.pop("needs_visual_review", None)
        entry.update(blocking=blocking, later=later)
        spent = "n/a" if res.cost_usd is None else f"${res.cost_usd:.3f}"
        self.log(f"  review: {len(blocking)} to fix now, {len(later)} left for you ({spent})")
        self._save()
        return None, (findings_text(blocking) if blocking else None)

    def _undo_reviewer(self, tree: str, base: str, branch: str, running: dict[str, Any]) -> bool:
        """Put the builder's work back, on its own branch and history only; whether it was."""
        if self._config_moved() or _branch(self.ws) != branch:  # git would run its programs
            return False
        head = _head(self.ws)
        if head != base and git(self.ws, "merge-base", "--is-ancestor", base, head,
                                check=False).returncode:
            return False
        git(self.ws, "read-tree", tree)
        git(self.ws, "checkout-index", "-a", "-f")
        git(self.ws, "clean", "-fdq")
        return not self._left_by_reviewer(tree, running)  # git clean leaves a repository be

    def _left_by_reviewer(self, tree: str, running: dict[str, Any]) -> list[str]:
        """Repositories made and submodules moved since the review began, seen from outside."""
        known = self._files(tree)
        made = [x for x in nested_repos(self.ws) if not known.get(x, "").startswith("160000 ")]
        was = running.get("moved") or {}
        moved = [x for x, (want, out, staged) in self._submodules(tree).items()
                 if out != was.get(x, want) or staged != want]
        return sorted(set(made) | set(moved))

    def _reviewer_undone(self, rec: dict[str, Any], tree: str, base: str, branch: str) -> None:
        """A review that ended in an error: its edits go, and its record stays for its cost."""
        if self._undo_reviewer(tree, base, branch, rec["running"]):
            rec["running"]["undone"] = True

    def _pending_patch(self, tree: str) -> str:
        # A separate commit between runs must not invalidate an unchanged pending patch.
        diff = git(self.ws, "diff-tree", "-r", "--raw", "--no-renames", "--no-abbrev", "-z",
                   "HEAD", tree, binary=True)
        return hashlib.sha256(diff.stdout).hexdigest()

    def _tree_now(self) -> str:
        """The working tree as a tree object, new files included, leaving the index as it is."""
        index = Path(git(self.ws, "rev-parse", "--git-path", "index").stdout.strip())
        index = index if index.is_absolute() else self.ws / index
        with tempfile.TemporaryDirectory() as d:
            env = {"GIT_INDEX_FILE": str(Path(d) / "index")}
            if index.exists():
                shutil.copyfile(index, env["GIT_INDEX_FILE"])
            unhide(self.ws, env)  # a file behind an index mark is looked at like any other
            sparse = git(self.ws, "config", "--bool", "core.sparseCheckout",
                         check=False).stdout.strip() == "true"
            skip = [f":(exclude,literal){x}" for x in nested_repos(self.ws)]  # git never runs there
            git(self.ws, "add", "-A", *(["--sparse"] if sparse else []), "--", ".", *skip, env=env)
            return git(self.ws, "write-tree", env=env).stdout.strip()

    def _submodules(self, tree: str) -> dict[str, tuple[str, str, str]]:
        """Each submodule of a tree: (its commit there, checked out, staged), read from outside."""
        links = {x: e.split()[2] for x, e in self._files(tree).items() if e.startswith("160000 ")}
        if not links:
            return {}
        staged = {os.fsdecode(e.partition(b"\t")[2]): e.split()[1].decode()
                  for e in git(self.ws, "ls-files", "-s", "-z", binary=True).stdout.split(b"\0")
                  if e.startswith(b"160000 ")}
        found = {}
        for x, want in links.items():  # git reads its HEAD itself: nothing starts in the submodule
            said = git(self.ws, "diff", "--no-ext-diff", "--no-textconv", "--no-color",
                       "--submodule=short", "--full-index", tree, "--", f":(literal){x}",
                       binary=True).stdout  # a longer format starts git inside the submodule
            out = re.search(rb"^\+Subproject commit ([0-9a-f]+)", said, re.M)
            found[x] = (want, out.group(1).decode() if out else want, staged.get(x, ""))
        return found

    def _files(self, rev: str) -> dict[str, str]:
        out = git(self.ws, "ls-tree", "-r", "-z", "--full-tree", rev, binary=True).stdout
        return {os.fsdecode(e.partition(b"\t")[2]): e.partition(b"\t")[0].decode()
                for e in out.split(b"\0") if e}

    def _with_commits(self, tree: str, base: str, head: str) -> str | None:
        """The builder's tree with what commits since its base changed, file by file; None if
        a file was changed by both."""
        if head == base:
            return tree
        was, now, built = self._files(base), self._files(head), self._files(tree)
        merged, gone, put = dict(built), [], []
        for path in sorted(was.keys() | now.keys()):
            if was.get(path) == now.get(path) or built.get(path) == now.get(path):
                continue
            if built.get(path) != was.get(path):
                return None
            if path in now:
                mode, _, sha = now[path].split(" ")
                put.append(f"{mode} {sha}\t".encode() + os.fsencode(path))
                merged[path] = now[path]
            else:
                gone.append(os.fsencode(path))
                merged.pop(path, None)
        if _nested(merged):  # git would drop one of them without a word
            return None
        with tempfile.TemporaryDirectory() as d:
            env = {"GIT_INDEX_FILE": str(Path(d) / "index")}
            git(self.ws, "read-tree", tree, env=env)
            if gone:
                git(self.ws, "update-index", "--force-remove", "-z", "--stdin", env=env,
                    stdin=b"\0".join(gone) + b"\0", binary=True)
            if put:
                git(self.ws, "update-index", "-z", "--index-info", env=env,
                    stdin=b"\0".join(put) + b"\0", binary=True)
            return git(self.ws, "write-tree", env=env).stdout.strip()

    def _after_review(self, mid: str, rec: dict[str, Any], running: dict[str, Any]) -> None:
        """A review the process died in may have left edits: go on only from the builder's work."""
        tree, base, branch = running.get("tree"), rec.get("base"), self.state.get("branch")
        at = f"milestone {mid}: a review was running when the harness stopped"
        if branch and _branch(self.ws) != branch:
            raise ProjectError(f"{at}, on {branch}; switch back to it first")
        head = _head(self.ws)
        if base and head != base:
            if git(self.ws, "merge-base", "--is-ancestor", base, head, check=False).returncode:
                raise ProjectError(f"{at}, and {base[:7]}, where it began, is no longer in the "
                                   "branch's history; put the branch back first")
            if not self.keep_commits:
                new = git(self.ws, "log", "--format=%h %s", f"{base}..{head}").stdout.splitlines()
                raise ProjectError(
                    f"{at}, and the branch has {len(new)} commit(s) since: "
                    + "; ".join(new[:8]) + (f"; and {len(new) - 8} more" if len(new) > 8 else "")
                    + ". A reviewer can commit too. If you made them, run again with "
                    "--keep-commits. If not, remove them with "
                    f"`{_git_line(self.ws)} reset --soft {base[:7]}` and run again: "
                    "what they changed is then looked at in the tree")
        kept = bool(tree) and not git(self.ws, "cat-file", "-e", f"{tree}^{{tree}}",
                                      check=False).returncode
        expected = self._with_commits(tree, base, head) if kept and base else None
        left = added = None
        if expected:
            now = self._tree_now()
            diff = ["diff", "--name-only", "-z", "--no-relative", "--no-renames"]
            left = [os.fsdecode(x) for x in git(self.ws, *diff, expected, now,
                                                binary=True).stdout.split(b"\0") if x]
            added = [os.fsdecode(x) for x in git(self.ws, *diff, "--diff-filter=A", expected,
                                                 now, binary=True).stdout.split(b"\0") if x]
            left = sorted(set(left) | set(self._left_by_reviewer(expected, running)))
        if left and not self.keep_tree:
            how = self._how_to_put_back(expected, left, added, running)
            raise ProjectError(f"{at}, and the working tree is not the builder's work in: "
                               f"{_names(left)}. Reviewers change code to see whether the tests "
                               f"notice.{how}, then run again; if the changes are yours, run "
                               "again with --keep-tree")
        if left is None and not self.keep_tree:
            why = ("no record of the builder's work was kept by the version that ran it" if not tree
                   else "the builder's work recorded then is no longer in the repository"
                   if not kept else "a file was changed both by the builder and by the commits "
                   "made since, or is a file in one and a folder in the other")
            raise ProjectError(
                f"{at}, and its changes cannot be told from the builder's work ({why}). Look at "
                "`git status` and `git diff`, put back what the reviewer changed, then run again "
                "with --keep-tree")
        accepted = expected if not left and expected else self._tree_now()
        self.state["pending_patch"] = self._pending_patch(accepted)
        if left:
            self.log(f"  {mid}: kept as you asked, after the review that was cut off: "
                     + _names(left))
        if head != base:  # taken on as after any stop: _moved keeps them, with --keep-commits
            rec["left_at"] = base

    def _how_to_put_back(self, expected: str, left: list[str], added: list[str],
                         running: dict[str, Any]) -> str:
        """The commands that make the tree the builder's work again, the removals first."""
        wanted = self._files(expected)
        subs = [x for x in left if wanted.get(x, "").startswith("160000 ")]
        back = [x for x in left if x in wanted and x not in subs]
        gone: set[str] = set()
        for x in set(nested_repos(self.ws)) & set(left) - set(subs):  # one the reviewer made
            held = any(w.startswith(x + "/") for w in wanted)  # the builder's folder keeps the rest
            gone.add(f"{x}/.git" if held else x)
        for x in added:  # a folder where the builder had a file goes whole, before it comes back
            parts = x.split("/")
            gone.add(next(("/".join(parts[:k]) for k in range(1, len(parts))
                           if "/".join(parts[:k]) in back), x))
        steps = []
        if gone:
            steps.append("`rm -rf -- " + " ".join(_quoted(str(self.ws / x)) for x in sorted(gone))
                         + "`")
        if back:  # only these paths: the owner's sparse checkout stays as it is
            steps.append(f"`{_git_line(self.ws)} --literal-pathspecs checkout "
                         f"--ignore-skip-worktree-bits {expected} -- "
                         + " ".join(_quoted(x) for x in back) + "`")
        now = self._submodules(expected)
        staged = [x for x in subs if x in now and now[x][2] != now[x][0]]
        for x in staged:  # the index alone: nothing runs in the submodule
            steps.append(f"`{_git_line(self.ws)} update-index --cacheinfo "
                         + _quoted(f"160000,{now[x][0]},{x}") + "`")
        said = f" Put the builder's work back with {' and '.join(steps)}" if steps else ""
        had = {x: (running.get("moved") or {}).get(x, now[x][0]) for x in subs if x in now}
        out = [x for x in had if now[x][1] != had[x]]  # the builder's own move is its work
        if out:  # git run in a submodule uses its own config and attributes: no command for it
            at = ", ".join(f"{_quoted(x)} (the builder's work has {had[x]})" for x in out)
            said += (("; " if steps else " ") + f"a submodule is at another commit: {at}. Git run "
                     "inside it reads its own config and attributes, which a reviewer can change: "
                     "look at those first, then put it back to that commit yourself")
        return said

    def _charge(self, rec: dict[str, Any], res: Any, run_dir: Path) -> None:
        """Record the attempt and its cost the moment the agent returns, before any guard."""
        self._record_cost(res)
        rec["attempts"].append({
            "run_dir": str(run_dir), "stop_reason": res.stop_reason, "turns": res.turns,
            "cost_usd": res.cost_usd, "passed": False, "verdict": UNCHECKED,
            "time": time.strftime("%Y-%m-%dT%H:%M:%S")})
        for key in ("strategy", "skills", "checks"):
            if value := rec.get("running", {}).get(key):
                rec["attempts"][-1][key] = value if isinstance(value, str) else list(value)
        if self.state.get("brief_id"):
            rec["attempts"][-1]["brief_id"] = self.state["brief_id"]
        rec.pop("running", None)  # with its charge, never before it
        self._save()

    def _guards(self, base: str, branch: str, fingerprint: str, who: str) -> str | None:
        if _git_fingerprint(self.ws) != fingerprint:
            return (f"{who} changed git config (config, config.worktree, info/ or hooks/); "
                    "nothing was committed. Inspect them first.")
        return self._history(base, branch)

    def _history(self, base: str, branch: str) -> str | None:
        if _branch(self.ws) != branch:
            return f"the agent switched away from branch {branch}; nothing was committed"
        head = _head(self.ws)
        if head == base:
            return None
        if git(self.ws, "merge-base", "--is-ancestor", base, head, check=False).returncode:
            return (f"history was rewritten: {base[:7]} is no longer an ancestor of HEAD; "
                    "nothing was committed")
        git(self.ws, "reset", "-q", "--soft", base)  # fold the agent's own commits into one
        return None

    def _commit(self, i: int, m: Milestone, rec: dict[str, Any], base: str) -> int:
        stage(self.ws)
        if git(self.ws, "diff", "--cached", "--quiet", base, check=False).returncode == 0:
            if i >= len(self.original.milestones):
                return self._stop(m, rec, STOPPED, "Feedback produced no file changes. "
                                  "Check the request before continuing.")
            commit = base  # still a point in history that resume can check
            rec["no_changes"] = True
            self.log("  no file changes to commit")
        else:
            subject = commit_subject(m.commit or self.commit_template, m)
            git(self.ws, "commit", "-q", "--no-verify", "-m", subject, "-m",
                f"Done when: {m.done}")
            commit = _head(self.ws)
            self.log(f"  committed {commit[:7]} {subject}")
        rec.update(status="passed", commit=commit, digest=m.digest(), last_failure=None,
                   cut_short=None, review_findings=None)
        rec.pop("last_words", None)
        self.state["dirty_from"] = None
        self.state.pop("pending_patch", None)
        self._save()
        return DONE

    def _moved(self, m: Milestone, base: str, left: str, head: str) -> str:
        """The branch gained commits between runs: only the owner's word makes them the base."""
        new = git(self.ws, "log", "--format=%h %s", f"{left}..{head}").stdout.strip().splitlines()
        listed = "; ".join(new[:8]) + (f"; and {len(new) - 8} more" if len(new) > 8 else "")
        if not self.keep_commits:
            raise ProjectError(
                f"the branch has {len(new)} new commit(s) since milestone {m.id} stopped: "
                f"{listed}. "
                "If you made them (a corrected test, say), run again with --keep-commits and the "
                "milestone continues from them. If you did not, a process the agent left running "
                f"did: remove them (`{_git_line(self.ws)} reset --soft {left[:7]}`) and look at "
                "what they changed")
        if left != base:
            raise ProjectError(
                f"milestone {m.id} stopped with the agent's own commits still on the branch "
                f"({base[:7]}..{left[:7]}), so yours on top cannot be kept apart from them: "
                f"`{_git_line(self.ws)} reset --soft {base[:7]}`, commit your own change alone, "
                "and run again")
        self.log(f"  kept {len(new)} commit(s) made since this milestone stopped ({listed}); "
                 f"continuing from {head[:7]}")
        return head

    def _fold(self, rec: dict[str, Any]) -> None:
        """Leave no commit of the agent's on the branch at a stop: fold them back into the tree."""
        base, head = rec.get("base"), _head(self.ws)
        if base and head != base and _branch(self.ws) == self.state.get("branch") and git(
                self.ws, "merge-base", "--is-ancestor", base, head, check=False).returncode == 0:
            git(self.ws, "reset", "-q", "--soft", base)

    def _stop(self, m: Milestone, rec: dict[str, Any], code: int, why: str) -> int:
        rec["status"] = "failed" if code == FAILED else "stopped"
        moved = self._config_moved()
        if moved:  # nothing of git's is run with a config this run did not begin with
            if "git config" not in why:
                why += ("; git config changed during the run (config, config.worktree or info/): "
                        "inspect them before anything else")
            self.state["git_held"] = _TRUSTED[str(self.ws)]  # the next run is held to it too
            self.state["dirty_from"] = m.id
        rec["stopped_because"] = why
        if not moved:
            self._fold(rec)
        rec["left_at"] = _head(self.ws)
        self.state.pop("pending_patch", None)
        if not moved:
            self.state["dirty_from"] = None
            if git(self.ws, "status", "--porcelain", "-uall", check=False).stdout:
                self.state["dirty_from"] = m.id
                try:
                    self.state["pending_patch"] = self._pending_patch(self._tree_now())
                except (OSError, ProjectError) as exc:
                    self.log(f"  could not snapshot pending changes: {exc}")
        self._save()
        self.log(f"  stopped: {why}")
        if self.state.get("cost_unknown"):
            self.log("  note: some costs were unknown, so the spend total is a lower bound")
        return code


def review_notes(state: dict[str, Any], ids: list[str] | None = None) -> str:
    """What reviewers left for a person, and what they sent back to the builder."""
    out = []
    for mid, rec in state["milestones"].items():
        if ids is not None and mid not in ids:
            continue
        resolved = rec.get("status") == "passed" and not rec.get("fix_unreviewed")
        blocking = "sent back and fixed before the commit" if resolved else "blocking findings"
        for r in rec.get("reviews", []):
            for label, key in ((blocking, "blocking"),
                               ("left for you", "later")):
                if r.get(key):
                    out.append(f"[{mid}] {label}:\n{findings_text(r[key])}")
            if r.get("unusable") or r.get("skipped"):
                out.append(f"[{mid}] no review: {r.get('unusable') or r.get('skipped')}")
        if rec.get("status") == "failed" and rec.get("last_words"):
            out.append(f"[{mid}] failed; the builder's last words:\n{rec['last_words']}")
        if rec.get("fix_unreviewed"):
            out.append(f"[{mid}] the fix for the last review's {rec['fix_unreviewed']} finding(s) "
                       "was checked by the done-check only")
    return "\n".join(out)


def summary_line(state: dict[str, Any]) -> str:
    done = sum(1 for r in state["milestones"].values() if r.get("status") == "passed")
    spent = f"${state.get('spent_usd', 0):.2f}" + ("+" if state.get("cost_unknown") else "")
    gate = (state.get("final") or {}).get("passed")
    reason = (state.get("final") or {}).get("stopped_because")
    final = (f", final gate stopped: {reason}" if reason else ""
             if gate is None else ", final gate stopped: the disk filled up"
             if (state.get("final") or {}).get("no_space")
             else f", final gate {'passed' if gate else 'FAILED'}")
    return f"{done} milestones passed{final}, {spent} spent (API-equivalent)"
