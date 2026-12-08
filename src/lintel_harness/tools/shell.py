from __future__ import annotations

import posixpath
import re
from typing import Any

from .. import prompts
from ..permissions import (
    ALLOWED_COMMANDS,
    Decision,
    far_paths,
    git_probes,
    is_sensitive_file,
    is_sensitive_target,
    read_targets,
    runs,
)
from ..workspace import ToolError
from .base import Tool, ToolContext, ToolOutput, error


def _reads_sensitive(ctx: ToolContext, command: str, cwd: str) -> bool:
    # a word is a name as written: a command with an unquoted glob is never allowed unasked
    for word, recursive in read_targets(command):
        try:
            abs_path, rel = ctx.workspace.resolve_exact(
                word if word.startswith("/") else f"{cwd.rstrip('/')}/{word}")
        except ToolError:
            continue  # outside the workspace: not this policy's business
        if is_sensitive_file(ctx.workspace, abs_path, rel):
            return True
        st = ctx.env.stat(abs_path) if recursive else None
        if st is not None and st.is_dir:
            # which files a search skips is ripgrep's business, with its globs, types and
            # ignore rules: it is not guessed here, so any secret file under the folder asks
            files = ctx.env.files_under(abs_path)
            if files is None or any(is_sensitive_target(f if rel == "." else f"{rel}/{f}")
                                    for f in files):
                return True
    for probe, any_answer in git_probes(command):
        # which files a diff, a show or a log -p prints is git's business: git is asked first
        r = ctx.env.exec_agent(GIT_READ_ONLY + probe, cwd=cwd, timeout=60)
        names = [name for name in re.split("[\0\n]", r.stdout) if name]
        long = len(r.stdout.encode("utf-8", "replace")) > PROBE_MOST  # bytes, as the cut is made
        if r.exit_code != 0 or long or (any_answer and names) or any(
                is_sensitive_target(name) for name in names):
            return True
    return False


# an allowed git takes no folder with HEAD and config in it for a repository, rewrites no index
# and fetches no object a partial clone left out
GIT_READ_ONLY = ('export GIT_OPTIONAL_LOCKS=0 GIT_NO_LAZY_FETCH=1; _n=${GIT_CONFIG_COUNT:-0}; '
                 'export GIT_CONFIG_COUNT=$((_n+2)) '
                 '"GIT_CONFIG_KEY_$_n=safe.bareRepository" "GIT_CONFIG_VALUE_$_n=explicit" '
                 '"GIT_CONFIG_KEY_$((_n+1))=diff.autoRefreshIndex" '
                 '"GIT_CONFIG_VALUE_$((_n+1))=false"\n')
PROBE_MOST = 30_000  # bytes; past this the list of names may have been cut: ask
NO_RG_CONFIG = "unset RIPGREP_CONFIG_PATH\n"  # a container's own environment may name one too
# ripgrep prints a line it cannot read of an ignore file, wherever that file links to: not here
QUIET_RG = 'rg() { command rg --no-ignore-messages "$@"; }\n'
HARMLESS = {"/dev/null", "/dev/stdin", "/dev/stdout", "/dev/stderr"}


def _planted(ctx: ToolContext, command: str, cwd: str) -> bool:
    """Whether a program the rules allow is found inside the workspace, where a task can put one."""
    names = [name for name in sorted(ALLOWED_COMMANDS | {"git"}) if runs(command, name)]
    if not names:
        return False
    # one question a name: some shells answer for the first name only
    asked = "; ".join(f"command -v {name} || echo" for name in names)
    lines = ctx.env.exec_agent(asked, cwd=cwd, timeout=30).stdout.splitlines()
    if len(lines) != len(names):
        return True
    for name, line in zip(names, lines, strict=True):
        if line == name == "pwd":
            continue  # the shell's own
        if "/" not in line or ".." in line.split("/"):
            return True  # no answer, a bare name found where the command runs, a climb past a link
        path = posixpath.normpath(posixpath.join(cwd, line))
        bases = [base.rstrip("/") + "/" for base in (ctx.workspace.root, ctx.workspace.root_real)]
        if any((path + "/").startswith(base) for base in bases):
            return True  # by the name it is found under, whatever that links to
        if ctx.workspace.canonical_rel(path) is not None:
            return True  # or by where a folder on PATH leads
    return False


def _leaves_workspace(ctx: ToolContext, command: str, cwd: str) -> bool:
    """Whether a command the rules would allow names a path outside the workspace."""
    for word, _ in read_targets(command):  # a name inside it may be a link that leads out
        if word in HARMLESS:
            continue
        try:
            ctx.workspace.resolve_exact(word if word.startswith("/") else
                                        f"{cwd.rstrip('/')}/{word}")
        except ToolError:
            return True
    for word in far_paths(command):
        if word in HARMLESS:
            continue
        if word.startswith("~"):
            return True  # the shell makes it a home folder
        try:
            ctx.workspace.resolve_exact(word if word.startswith("/") else
                                        f"{cwd.rstrip('/')}/{word}")
        except ToolError:
            return True
    return False


def bash(args: dict[str, Any], ctx: ToolContext) -> ToolOutput:
    command: str = args["command"]
    timeout = args.get("timeout_seconds", ctx.config.bash_default_timeout)
    timeout = max(1, min(int(timeout), ctx.config.bash_max_timeout))
    left = ctx.remaining(timeout)
    if left < 0.5:
        return error("Error: the run's deadline has been reached; the command was not run")
    timeout = left
    cwd = ctx.workspace.root
    if args.get("cwd"):
        cwd, rel = ctx.workspace.resolve(args["cwd"])
        st = ctx.env.stat(cwd)
        if st is None or not st.is_dir:
            return error(f"Error: cwd is not an existing directory: {rel}")
    run = command
    if ctx.permissions.authorize_bash(command) == Decision.ALLOW:
        # the file tools are held to the workspace; a command the rules allow is held to it too
        if _planted(ctx, command, cwd):  # first: the questions below are put to git itself
            ctx.permissions.authorize("bash (a program inside the workspace)", command)
        elif _reads_sensitive(ctx, command, cwd):
            ctx.permissions.authorize("bash (sensitive path)", command)
        elif _leaves_workspace(ctx, command, cwd):
            ctx.permissions.authorize("bash (path outside the workspace)", command)
        if runs(command, "git"):
            run = GIT_READ_ONLY + command
        if runs(command, "rg"):
            run = QUIET_RG + run
        run = NO_RG_CONFIG + run
    r = ctx.env.exec_agent(run, cwd=cwd, timeout=timeout)
    head = f"exit_code: {r.exit_code}"
    if r.timed_out:
        head += f"\ntimed_out: true (killed after {timeout}s; partial output below)"
    body = f"{head}\nstdout:\n{r.stdout.rstrip()}\nstderr:\n{r.stderr.rstrip()}"
    return ToolOutput(body, is_error=r.exit_code != 0 or r.timed_out,
                      metadata={"exit_code": r.exit_code, "timed_out": r.timed_out})


def _schema() -> dict[str, Any]:
    return {"type": "object", "additionalProperties": False, "required": ["command"],
            "properties": {
                "command": {"type": "string", "description": "Shell command run via /bin/sh -c."},
                "timeout_seconds": {"type": "integer", "minimum": 1, "maximum": 600,
                                    "description": "Default 120, max 600."},
                "cwd": {"type": "string", "description": "Working directory inside the workspace."},
            }}


BASH_FULL = Tool("bash", prompts.DESC_BASH_FULL, _schema(), False, bash)
BASH_ONLY = Tool("bash", prompts.DESC_BASH_ONLY, _schema(), False, bash)
