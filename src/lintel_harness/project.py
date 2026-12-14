"""Project mode: build a repo milestone by milestone, each gated by a done-check and committed."""

from __future__ import annotations

import contextlib
import dataclasses
import fcntl
import hashlib
import json
import math
import os
import re
import shutil
import subprocess
import tempfile
import time
import tomllib
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .config import HarnessConfig, ModelConfig, shipped
from .costlog import recorded_cost

GIT_SAFE = ["-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null"]
PLAN_KEYS = {"name", "goal", "specs", "protect", "milestone", "milestones", "rules", "review",
             "kit", "rules_files", "commit", "notes_file"}
MILESTONE_KEYS = {"id", "title", "task", "task_file", "done", "checkpoint", "retries", "timeout",
                  "protect", "max_steps", "review", "commit", "preview"}
COMMIT_TEMPLATE = "{id}: {title}"
# agent instruction files a repository may carry; the builder is given whichever exist
REPO_RULE_FILES = ("CLAUDE.md", ".claude/CLAUDE.md", "AGENTS.md", ".cursor/rules/*.mdc",
                   ".kiro/steering/*.md", ".github/copilot-instructions.md")
RULES_LIMIT = 80_000  # characters of owner rules a prompt carries; LINTEL_RULES_LIMIT overrides
TAIL = 4000
NOTE_CHARS = 1200  # of each finished milestone's own summary, carried into later prompts
NOTES_FULL = 6  # newest finished milestones carried at that length; older ones get one line
NOTE_LINE = 160
INFRA_RETRIES = 2  # attempts cut short by the model backend, on top of a milestone's retries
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
    "Every outbound network call has a timeout.",
    "A screen follows the design reference the owner's rules or the plan name. With none to "
    "follow, say so in your summary instead of inventing a look.",
    "A screen is built for a phone first (344px to 430px wide) and then a desktop: no sideways "
    "scroll, nothing clipped, tap targets a thumb can hit, a few large blocks rather than many "
    "small widgets. You cannot see it, so run whatever layout check the project or its UI kit "
    "provides and report its result; never call a screen done because its tests pass.",
    "Anything that will run on a server is built ready to run there: capped logs, a restart "
    "policy, a health check, a nightly backup, every setting documented, and no secret given to "
    "a process that does not use it.",
]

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
1. Something the task or the goal asks for that the code does not do, or does only in the exact \
shape the check looks at.
2. Stubs, placeholders and "not implemented" paths left behind, including ones from earlier \
milestones that this milestone's work should now have replaced.
3. Wrong results. Run the code with inputs the check never uses: other dates, empty data, bad \
input, options in a different order, a larger or dirtier dataset.
4. Silent failure: a missing input turned into a default, a swallowed error, a failed or cut-off \
call to another service reported as success, a network call with no timeout.
5. Logic written a second time instead of reused, where the two copies can disagree.
6. Security and privacy problems.
7. For a screen: whether its markup and styles follow the owner's design rules and UI kit below \
(typeface, colours, a few large titled blocks, phone layout, components taken from the kit and not \
restyled). Run the kit's layout audit if the project has one and report what it says. You cannot \
see the page; say which of those you could not check.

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



def _fresh_dir(parent: Path, name: str) -> Path:
    """A run dir never used before, so a redo cannot inherit an older attempt's result.json."""
    d, n = parent / name, 2
    while d.exists():
        d, n = parent / f"{name}-r{n}", n + 1
    return d

class ProjectError(Exception):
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

    def digest(self) -> str:
        return hashlib.sha256(json.dumps([self.task, self.done]).encode()).hexdigest()[:12]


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
    kit: bool = True  # false for a project with no screens: no UI kit is copied in or named
    notes_file: str | None = None  # a file in the repository the builders keep for each other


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
            review=m.get("review"), commit=m.get("commit"), preview=preview))
    rules, files = raw.get("rules", []), raw.get("rules_files", [])
    for key, value in (("rules", rules), ("rules_files", files)):
        if not isinstance(value, list) or not all(isinstance(r, str) for r in value):
            raise ProjectError(f"{path.name}: {key} must be a list of strings")
    if raw.get("commit") is not None:
        commit_subject(str(raw["commit"]), milestones[0])  # a bad template fails here, not later
    notes = _notes_path(path, raw.get("notes_file"), list(raw.get("protect", [])) + [
        g for m in milestones for g in m.protect])
    return Plan(name=raw.get("name", path.stem), goal=raw.get("goal", "").strip(),
                specs=list(raw.get("specs", [])), protect=list(raw.get("protect", [])),
                milestones=milestones, path=path, rules=rules,
                review=bool(raw.get("review", True)), rules_files=files,
                commit=raw.get("commit"), kit=bool(raw.get("kit", True)),
                notes_file=notes)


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
                if not path.is_file() or any(path.samefile(x) for x in seen):
                    continue
                seen.append(path)
                text = path.read_text(errors="replace").strip()
                if text:
                    out.append((str(path.relative_to(ws)), text))
    return out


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


def git(ws: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    r = subprocess.run(["git", *GIT_SAFE, *args], cwd=ws, capture_output=True, text=True,
                       check=False)
    if check and r.returncode != 0:
        raise ProjectError(f"git {args[0]} failed: {(r.stderr or r.stdout).strip()}")
    return r


def _git_dirs(ws: Path) -> tuple[Path, Path]:
    """(this worktree's git dir, the shared common dir); .git can be a file in a worktree."""
    gd = Path(git(ws, "rev-parse", "--absolute-git-dir").stdout.strip())
    common = git(ws, "rev-parse", "--git-common-dir").stdout.strip()
    return gd, (ws / common).resolve()  # --git-common-dir is relative to the working directory


def _git_fingerprint(ws: Path) -> str:
    """Repo-level git config the agent could use to run code when the harness calls git."""
    h = hashlib.sha256()
    gd, common = _git_dirs(ws)
    files = [common / "config", gd / "config.worktree", *sorted((common / "info").glob("*")),
             *sorted((gd / "info").glob("*"))]
    for p in dict.fromkeys(files):
        if p.is_file():
            h.update(str(p).encode() + b"\0" + p.read_bytes())
    return h.hexdigest()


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

    return [glob_to_regex(p[2:] if p.startswith("./") else p) for p in patterns]


def _pending_patch(ws: Path) -> str:
    """Fingerprint what add -A would commit, without touching the real index."""
    with tempfile.TemporaryDirectory() as tmp:
        index = Path(tmp) / "index"
        current = _git_dirs(ws)[0] / "index"
        if current.exists():
            shutil.copyfile(current, index)
        env = dict(os.environ, GIT_INDEX_FILE=str(index))
        for args in (["add", "-A"], ["diff-index", "--cached", "--no-renames",
                                     "--raw", "--no-abbrev", "-z", "HEAD"]):
            result = subprocess.run(["git", *GIT_SAFE, *args], cwd=ws, env=env,
                                    capture_output=True, check=False)
            if result.returncode:
                raise ProjectError(f"cannot snapshot pending changes: {result.stderr.decode()}")
        return hashlib.sha256(result.stdout).hexdigest()


def changed_paths(ws: Path, base: str) -> list[str]:
    git(ws, "add", "-A")
    out = git(ws, "diff", "--cached", "--name-only", "-z", base).stdout
    return [p for p in out.split("\0") if p]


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


def parse_review(text: str) -> tuple[list[dict], list[dict], bool]:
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

        def clean(items: list) -> list[dict]:
            out = []
            for it in items:
                if isinstance(it, dict) and str(it.get("problem", "")).strip():
                    out.append({k: str(it.get(k, "")).strip()
                                for k in ("where", "problem", "evidence")})
                elif isinstance(it, str) and it.strip():
                    out.append({"where": "", "problem": it.strip(), "evidence": ""})
            return out

        blocking = clean(data["blocking"])
        if len(blocking) != len(data["blocking"]):
            return [], [], False  # a malformed blocker cannot count as clearance
        return blocking, clean(data.get("later", [])), True
    return [], [], False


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
    if plan.notes_file:  # or every review reports the notes file against a rule on documents
        extra = (f"\n\nThe plan has the builders keep `{plan.notes_file}` up to date and commit "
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
                   review: str | None = None, owner_rules: str = "") -> str:
    parts = ["You are building a project one milestone at a time. The repository's files and "
             "git history are the only memory between milestones."]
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


def _tty_review(text: str) -> bool | None:
    try:
        with open("/dev/tty", "r+") as tty:
            tty.write(text + "\nContinue to the next milestone? [y/N] ")
            tty.flush()
            return tty.readline().strip().lower() in ("y", "yes")
    except OSError:
        return None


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
                 review_rounds: int = 1, keep_commits: bool = False):
        self.plan, self.ws, self.out = plan, Path(ws).resolve(), Path(out)
        self.keep_commits = keep_commits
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
        self.mc, self.cfg = mc, cfg
        self.env_factory = env_factory or self._local_env
        self.provider_factory = provider_factory or self._provider
        if max_cost is not None and not (math.isfinite(max_cost) and max_cost > 0):
            raise ProjectError(f"--max-cost must be a finite amount above 0, got {max_cost!r}")
        self.yes, self.max_cost, self.allow_main = yes, max_cost, allow_main
        self.review = review or _tty_review
        self.reviewer, self.reviewer_mc = reviewer, reviewer_mc or mc
        self.rules = list(rules or [])
        self.kit = Path(kit).expanduser() if kit else None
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
            return st
        return {"plan": str(self.plan.path), "name": self.plan.name, "workspace": str(self.ws),
                "spent_usd": 0.0, "cost_unknown": False, "dirty_from": None, "milestones": {}}

    def _save(self) -> None:
        self.out.mkdir(parents=True, exist_ok=True)
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.state, indent=2))
        os.replace(tmp, self.state_path)

    def redo(self, mid: str) -> None:
        with self._exclusive():
            self.state = self._load_state()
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
                        "are "
                        f"yours, add --keep-commits; otherwise git reset --soft {base[:7]} first")
            self.state["milestones"].pop(x, None)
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

    def dry_run(self) -> int:
        self.log(f"project {self.plan.name}: {len(self.plan.milestones)} milestones "
                 "(dry run, nothing executed)")
        self._warn_rules_cut()
        for i, m in enumerate(self.plan.milestones, 1):
            status = self.state["milestones"].get(m.id, {}).get("status", "pending")
            self.log(f"  [{i}] {m.id:16s} {status:9s} done: {m.done}"
                     + ("  (checkpoint)" if m.checkpoint else ""))
        i = self._next()
        if i is not None:
            self.log("\nprompt for the next milestone:\n")
            self.log(compose_prompt(self.plan, self.plan.milestones[i], i, self.state, None,
                                    owner_rules=self.owner_rules))
        return DONE

    @contextlib.contextmanager
    def _exclusive(self):
        """One project run per repository at a time; the lock lives in the git dir."""
        _, common = _git_dirs(self.ws)
        with open(common / "lintel-project.lock", "w") as fh:
            try:
                fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as e:
                raise ProjectError("another lintel project run is using this repository") from e
            yield

    def run(self, redo: str | None = None) -> int:
        if git(self.ws, "rev-parse", "--is-inside-work-tree", check=False).returncode != 0:
            raise ProjectError(f"{self.ws} is not a git repository; run `git init` and commit once")
        self._warn_rules_cut()
        self.limit_hit = self.backend_down = False
        with self._exclusive():
            self.state = self._load_state()  # read only under the lock, so no run sees stale state
            self._recover()  # before a redo drops the record of an attempt that was running
            if redo:
                self._redo(redo)
            return self._run()

    def run_waiting(self, wait_s: float, max_waits: int, redo: str | None = None,
                    sleep: Callable[[float], None] = time.sleep) -> int:
        """Run; after a stop at the usage limit or an unreachable backend, wait and run again."""
        waits = 0
        while True:
            code = self.run(redo=redo if waits == 0 else None)
            if code != STOPPED or not (self.limit_hit or self.backend_down) or waits >= max_waits:
                return code
            waits += 1
            why = "usage limit reached" if self.limit_hit else "model backend unreachable"
            self.log(f"{why} at {time.strftime('%Y-%m-%d %H:%M')}; trying again in "
                     f"{wait_s / 60:.0f} minutes (wait {waits} of {max_waits})")
            sleep(wait_s)

    def prove_red(self) -> int:
        """Run each unfinished done-check on the tree as it is: one that passes proves nothing."""
        green: list[str] = []
        with self._exclusive():
            self.state = self._load_state()
            self._validate_passes()
            if git(self.ws, "status", "--porcelain", "--untracked-files=all").stdout.strip():
                raise ProjectError("--prove-red needs a clean working tree: each check is run on "
                                   "the same starting files, and what a check leaves is removed")
            tree = git(self.ws, "write-tree").stdout.strip()
            kept = _ignored(self.ws)
            env = self.env_factory(self.ws)
            try:
                for m in self.plan.milestones:
                    if self.state["milestones"].get(m.id, {}).get("status") == "passed":
                        continue
                    try:
                        passes = env.exec(m.done, timeout=m.timeout).exit_code == 0
                    finally:  # one check's leftovers must not decide the next, nor block the run
                        git(self.ws, "read-tree", tree)
                        git(self.ws, "checkout-index", "-a", "-f")
                        git(self.ws, "clean", "-fdq")
                        for p in sorted(_ignored(self.ws) - kept):  # ignored files it made, too
                            path = self.ws / p
                            path.unlink(missing_ok=True)
                            with contextlib.suppress(OSError):
                                path.parent.rmdir()  # only when the check's file was all it held
                    self.log(f"  {m.id:16s} " + ("ALREADY PASSES before any work" if passes
                                                else "fails now, as it should"))
                    if passes:
                        green.append(m.id)
            finally:
                env.close()
        if green:
            self.log(f"{len(green)} check(s) cannot tell whether the work was done: "
                     + ", ".join(green))
        return FAILED if green else DONE

    def _recover(self) -> None:
        """Account for an attempt that was running when the previous process died."""
        # every saved record, also milestones the plan no longer has: their spend still counts
        for mid, rec in list(self.state["milestones"].items()):
            running = rec.pop("running", None)
            if not running:
                continue
            cost, exact = recorded_cost(Path(running["run_dir"]))
            self.state["spent_usd"] = self.state["spent_usd"] + (cost or 0.0)
            if cost is None or not exact:
                self.state["cost_unknown"] = True
            rec.setdefault("attempts", []).append({
                "run_dir": running["run_dir"], "stop_reason": "crashed", "cost_usd": cost,
                "passed": False, "verdict": "the harness stopped during this attempt"})
            self.state["dirty_from"] = mid  # a removed milestone's edits then need a clean tree
            self._save()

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
            return DONE
        dirty_ok = self.state.get("dirty_from") == self.plan.milestones[start].id
        branch = preflight(self.ws, self.allow_main, dirty_ok)
        self._check_history(branch)
        if (dirty_ok and git(self.ws, "status", "--porcelain", "-uall").stdout
                and self.state.get("pending_patch") != _pending_patch(self.ws)):
            raise ProjectError("uncommitted changes differ from the saved work or no snapshot "
                               "exists; inspect and stash unrelated edits before resuming. "
                               "After a crash, stash all pending changes first.")
        self.state["branch"] = branch
        if self.kit and seed_kit(self.ws, self.kit):
            self.log(f"UI kit copied into {KIT_DIR}/")
        self.log(f"project {self.plan.name}: {len(self.plan.milestones)} milestones, "
                 f"branch {branch}, state {self.state_path}")
        for i in range(start, len(self.plan.milestones)):
            m = self.plan.milestones[i]
            rec = self.state["milestones"].setdefault(m.id, {"status": "pending", "attempts": []})
            if rec.get("status") != "passed":
                code = self._milestone(i, m, rec, branch)
                if code != DONE:
                    return code
            if m.checkpoint and not rec.get("reviewed"):
                code = self._checkpoint(i, m, rec)
                if code != DONE:
                    return code
        self.log(f"project {self.plan.name}: all {len(self.plan.milestones)} milestones passed")
        return DONE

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
        # reviews that sent this milestone back; an interrupted or clean review is not one
        rounds = rec.get("review_rounds", 1 if findings else 0)
        base_cfg = dataclasses.replace(self.cfg, max_steps=m.max_steps) if m.max_steps else self.cfg
        wanted = self.reviewer and (self.plan.review if m.review is None else m.review)
        attempt, tries_left, infra_left = len(rec["attempts"]), m.retries + 1, INFRA_RETRIES
        while tries_left > 0:
            if wanted and findings and rounds > self.review_rounds:
                return self._stop(m, rec, STOPPED, "blocking findings remain; "
                                  f"raise --review-rounds to {rounds} to allow another fix")
            attempt += 1
            if self.max_cost is not None and self.state["spent_usd"] >= self.max_cost:
                return self._stop(m, rec, OVER_BUDGET, f"spent ${self.state['spent_usd']:.2f} "
                                  f"of the ${self.max_cost:.2f} budget")
            if self.max_cost is not None and self.state.get("cost_unknown"):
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
            self.state.pop("pending_patch", None)
            rec["running"] = {"attempt": attempt, "run_dir": str(run_dir)}
            self.state["dirty_from"] = m.id
            self._save()
            env = self.env_factory(self.ws)
            res = check = None
            touched: list[str] = []
            try:
                if attempt == 1 and env.exec(m.done, timeout=m.timeout).exit_code == 0:
                    rec["warning"] = ("the done-check already passed before any work, so it "
                                      "cannot tell whether this milestone was done")
                    self.log(f"  warning: {rec['warning']}")
                from .agent import Agent

                dirty = bool(git(self.ws, "status", "--porcelain").stdout.strip())
                prompt = compose_prompt(self.plan, m, i, self.state, failure, dirty, cut_short,
                                        findings, self.owner_rules)
                try:
                    res = Agent(self.provider_factory(self.mc), env, cfg, run_dir=run_dir,
                                echo=self.echo).run(prompt)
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
                if touched:
                    restore_paths(self.ws, base, touched)
                else:
                    check = env.exec(m.done, timeout=m.timeout)
                    problem = self._guards(base, branch, fingerprint, "the done-check")
                    if problem:
                        return self._stop(m, rec, STOPPED, problem)
                    touched = [p for p in changed_paths(self.ws, base) if p != self.plan.notes_file
                               and any(rx.match(p) for rx in protect)]
                    if touched:  # the check itself edited protected paths
                        restore_paths(self.ws, base, touched)
                        check = None
            finally:
                env.close()
            cost = res.cost_usd
            passed = check is not None and check.exit_code == 0 and not check.timed_out
            if touched:
                verdict = "protected paths changed: " + ", ".join(touched) + " (restored)"
            elif check.timed_out:
                verdict = f"check timed out after {m.timeout}s"
            else:
                verdict = f"check exit {check.exit_code}"
            if res.stop_reason != "completed":
                passed = False
                verdict = f"builder ended with {res.stop_reason}; {verdict}"
            output = "" if check is None else f"{check.stdout}\n{check.stderr}".strip()
            (run_dir / "check.txt").parent.mkdir(parents=True, exist_ok=True)
            (run_dir / "check.txt").write_text(f"$ {m.done}\n{verdict}\n\n{output[-20000:]}")
            rec["attempts"][-1].update(passed=passed, verdict=verdict)
            spent = "n/a" if cost is None else f"${cost:.3f}"
            self.log(f"  attempt {attempt}: agent {res.stop_reason} in {res.turns} turns "
                     f"({spent}); {'PASS' if passed else 'FAIL'}: {verdict}")
            if passed:
                rec["summary"] = res.final_text
                rec.pop("cut_short", None)
                if wanted:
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
                    self.log(f"  the fix for the last review's {n} finding(s) was checked by the "
                             "done-check only; look at it yourself")
                if m.preview:
                    self._preview(m, rec, run_dir)
                return self._commit(i, m, rec, base)
            rec["last_words"] = redact((res.final_text or "").strip())[:2000]
            failure = f"Last check result: {verdict}."
            if findings and res.stop_reason != "completed":
                failure += " The review findings remain open. Please address each of them."
            if output:
                failure += f"\nCheck output (last {TAIL} characters):\n{output[-TAIL:]}"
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
                tries_left -= 1
            rec.update(last_failure=failure, cut_short=cut_short)
            self._save()
        if rec.get("last_words"):  # a builder that says the check cannot pass is often right
            self.log("  the builder's last words: " + " ".join(rec["last_words"].split())[:600])
        return self._stop(m, rec, FAILED, f"failed after {m.retries + 1} attempts; see "
                          f"{self.out / f'{i + 1:02d}-{m.id}'}")

    def _preview(self, m: Milestone, rec: dict[str, Any], run_dir: Path) -> None:
        """Run the milestone's preview command; its files are for the person at the checkpoint."""
        import shlex

        out_dir = run_dir / "preview"
        out_dir.mkdir(parents=True, exist_ok=True)
        git(self.ws, "add", "-A")
        tree = git(self.ws, "write-tree").stdout.strip()  # the command must not change the work
        env = self.env_factory(self.ws)
        try:
            r = env.exec(f"export LINTEL_PREVIEW_DIR={shlex.quote(str(out_dir))}; {m.preview}",
                         timeout=m.timeout)
            code, output = r.exit_code, f"{r.stdout}\n{r.stderr}".strip()
        except Exception as e:  # evidence for a person: its failure never fails the work
            code, output = -1, f"{type(e).__name__}: {e}"
        finally:
            env.close()
        git(self.ws, "read-tree", tree)
        git(self.ws, "checkout-index", "-a", "-f")
        git(self.ws, "clean", "-fdq")
        files = sorted(p.name for p in out_dir.iterdir() if p.is_file())
        rec["preview"] = {"dir": str(out_dir), "exit": code, "files": files,
                          "output": output[-TAIL:]}
        self.log(f"  preview: {len(files)} files in {out_dir}" if files
                 else f"  preview: nothing written (exit {code})")
        self._save()

    def _review(self, i: int, m: Milestone, rec: dict[str, Any], base: str, branch: str,
                base_cfg: HarnessConfig, again: bool = False) -> tuple[int | None, str | None]:
        """Have a fresh agent check work that passed: (a stop code, or findings to fix first)."""
        if self.max_cost is not None and (self.state["spent_usd"] >= self.max_cost
                                          or self.state.get("cost_unknown")):
            rec.setdefault("reviews", []).append({"skipped": "budget"})
            rec["cut_short"] = "the budget ran out before the review"
            return self._stop(m, rec, STOPPED, "the budget is spent before this milestone's "
                              "review, and nothing is committed unreviewed; raise --max-cost and "
                              "run the same command again (or pass --no-review). Work so far is "
                              "kept in the working tree"), None
        git(self.ws, "add", "-A")
        tree = git(self.ws, "write-tree").stdout.strip()  # the builder's work, exactly
        stat = git(self.ws, "diff", "--cached", "--stat", base).stdout
        run_dir = _fresh_dir(self.out / f"{i + 1:02d}-{m.id}", "review")
        cfg = base_cfg
        if self.max_cost is not None:
            left = self.max_cost - self.state["spent_usd"]
            cap = left if base_cfg.max_cost_usd is None else min(left, base_cfg.max_cost_usd)
            cfg = dataclasses.replace(base_cfg, max_cost_usd=cap)
        fingerprint = _git_fingerprint(self.ws)
        rec["running"] = {"attempt": "review", "run_dir": str(run_dir)}
        self._save()
        env = self.env_factory(self.ws)
        from .agent import Agent

        try:
            res = Agent(self.provider_factory(self.reviewer_mc), env, cfg, run_dir=run_dir,
                        echo=self.echo).run(compose_review_prompt(self.plan, m, i, base, stat,
                                                                  self.owner_rules))
        except KeyboardInterrupt:
            return self._stop(m, rec, STOPPED, "interrupted"), None
        except Exception as e:
            return self._stop(m, rec, STOPPED, f"{type(e).__name__}: {e}"), None
        finally:
            env.close()
        rec.pop("running", None)
        if res.cost_usd is None or not getattr(res, "cost_complete", True):
            self.state["cost_unknown"] = True
        self.state["spent_usd"] = self.state["spent_usd"] + (res.cost_usd or 0.0)
        entry = {"run_dir": str(run_dir), "stop_reason": res.stop_reason, "turns": res.turns,
                 "cost_usd": res.cost_usd, "time": time.strftime("%Y-%m-%dT%H:%M:%S")}
        rec.setdefault("reviews", []).append(entry)
        self._save()
        problem = self._guards(base, branch, fingerprint, "the reviewer")
        git(self.ws, "read-tree", tree)  # whatever the reviewer touched goes back
        git(self.ws, "checkout-index", "-a", "-f")
        git(self.ws, "clean", "-fdq")
        if problem:
            return self._stop(m, rec, STOPPED, problem), None
        if res.stop_reason == "interrupted":
            return self._stop(m, rec, STOPPED, "interrupted"), None
        if res.stop_reason == "error" and getattr(res, "error_kind", None) == "usage_limit":
            self.limit_hit = True
            rec["cut_short"] = "the model's usage limit was reached"
            return self._stop(m, rec, STOPPED, "the model's usage limit was reached during the "
                              "review; run the same command again once it resets. Work so far "
                              "is kept in the working tree"), None
        kind = getattr(res, "error_kind", None) if res.stop_reason == "error" else None
        if kind in INFRA_KINDS:  # the backend failed, not the reviewer: never commit unreviewed
            self.backend_down = kind == "transient"
            entry["unusable"] = f"the model backend failed ({kind})"
            rec["cut_short"] = "the model backend failed during the review"
            return self._stop(m, rec, STOPPED, "the model backend failed during the review "
                              f"({(res.error or '')[:200]}); run the same command again. Work so "
                              "far is kept in the working tree"), None
        blocking, later, readable = parse_review(res.final_text)
        if res.stop_reason != "completed" or not readable:
            why = (f"it ended with {res.stop_reason}" if res.stop_reason != "completed"
                   else "its reply had no usable findings list")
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
        entry.update(blocking=blocking, later=later)
        spent = "n/a" if res.cost_usd is None else f"${res.cost_usd:.3f}"
        self.log(f"  review: {len(blocking)} to fix now, {len(later)} left for you ({spent})")
        self._save()
        return None, (findings_text(blocking) if blocking else None)

    def _charge(self, rec: dict[str, Any], res: Any, run_dir: Path) -> None:
        """Record the attempt and its cost the moment the agent returns, before any guard."""
        rec.pop("running", None)
        if res.cost_usd is None or not getattr(res, "cost_complete", True):
            self.state["cost_unknown"] = True
        self.state["spent_usd"] = self.state["spent_usd"] + (res.cost_usd or 0.0)
        rec["attempts"].append({
            "run_dir": str(run_dir), "stop_reason": res.stop_reason, "turns": res.turns,
            "cost_usd": res.cost_usd, "passed": False, "verdict": "not checked yet",
            "time": time.strftime("%Y-%m-%dT%H:%M:%S")})
        self._save()

    def _guards(self, base: str, branch: str, fingerprint: str, who: str) -> str | None:
        if _git_fingerprint(self.ws) != fingerprint:
            return (f"{who} changed git config (config, config.worktree or info/); nothing was "
                    "committed. Inspect them first.")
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
        git(self.ws, "add", "-A")
        if git(self.ws, "diff", "--cached", "--quiet", base, check=False).returncode == 0:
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
                f"did: remove them (git reset --soft {left[:7]}) and look at what they changed")
        if left != base:
            raise ProjectError(
                f"milestone {m.id} stopped with the agent's own commits still on the branch "
                f"({base[:7]}..{left[:7]}), so yours on top cannot be kept apart from them: "
                f"git reset --soft {base[:7]}, commit your own change alone, and run again")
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
        rec["stopped_because"] = why
        self._fold(rec)
        rec["left_at"] = _head(self.ws)
        self.state["dirty_from"] = None
        if git(self.ws, "status", "--porcelain", "-uall").stdout:
            self.state["pending_patch"] = _pending_patch(self.ws)
            self.state["dirty_from"] = m.id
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
    return f"{done} milestones passed, {spent} spent (API-equivalent)"
