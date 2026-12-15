from __future__ import annotations

import argparse
import errno
import math
import json
import os
import re
import signal
import sys
import time
import urllib.parse
from pathlib import Path

from . import __version__, runtime
from .environments.docker import DockerError, ProjectContainer
from .config import ActionSpace, Approval, HarnessConfig, ModelConfig, Tier, shipped
from .environments.base import withhold_env

ENV_FILE = Path(os.environ.get("LINTEL_ENV_FILE", "~/.config/lintel/env")).expanduser()
FROM_FILE: list[str] = []  # the names this run took from ENV_FILE, not from the shell
FILED: dict[str, str] = {}  # what ENV_FILE itself says, whatever the shell sets
SHIPPED_KIT = shipped("kit")



def usd(text: str) -> float:
    """A budget: a finite amount above zero (nan or inf would disable every comparison)."""
    try:
        v = float(text)
    except ValueError as e:
        raise argparse.ArgumentTypeError(f"not a number: {text!r}") from e
    if not math.isfinite(v) or v <= 0:
        raise argparse.ArgumentTypeError(f"must be a finite amount above 0, got {text!r}")
    return v

def load_env_file(path: Path = ENV_FILE) -> list[str]:
    """Load KEY=VALUE lines (API keys) without overriding variables already set."""
    if not path.is_file():
        return []
    if path.stat().st_mode & 0o077:  # keys another account on this machine can read
        print(f"warning: {path} can be read by other accounts; run: chmod 600 {path}",
              file=sys.stderr)
    from .onboard import parse_env

    loaded, named = [], []
    pairs = parse_env(path.read_text())
    FILED.clear()
    FILED.update(reversed(pairs))
    for key, value in pairs:
        named += [key, value.strip()] if key == "LINTEL_API_KEY_ENV" else [key]  # and its key
        if key and key not in os.environ:
            os.environ[key] = value
            loaded.append(key)
    withhold_env(named)  # what this file names is a key: no command of an agent's inherits it
    return loaded


def withhold_named_key() -> None:
    """The key LINTEL_API_KEY_ENV names is kept from agents, also on runs that do not use it."""
    withhold_env([os.environ.get("LINTEL_API_KEY_ENV", "").strip()])


def parse_window(s: str) -> int:
    s = s.strip().lower()
    if s.endswith("k"):
        return int(float(s[:-1]) * 1000)
    return int(s)


def parse_setting(spec: str, base: HarnessConfig | None = None) -> HarnessConfig:
    """'T4/128k', 'T0/32k', 'T4/128k/-plan', 'T4/128k/bash' -> HarnessConfig."""
    parts = [p.strip() for p in spec.split("/") if p.strip()]
    d = (base or HarnessConfig()).to_dict()
    for p in parts:
        low = p.lower()
        if re.fullmatch(r"t[0-4]", low):
            d["tier"] = p.upper()
        elif re.fullmatch(r"\d+(\.\d+)?k?", low):
            d["context_window"] = parse_window(low)
        elif low in ("-plan", "noplan", "no-plan"):
            d["planning"] = False
        elif low in ("+plan", "plan"):
            d["planning"] = True
        elif low in ("bash", "bash-only"):
            d["action_space"] = "bash"
        elif low in ("tools", "full"):
            d["action_space"] = "full"
        else:
            raise ValueError(f"unknown setting component {p!r} in {spec!r}")
    return HarnessConfig(**d)


def setting_name(cfg: HarnessConfig) -> str:
    w = cfg.context_window
    name = f"{cfg.tier.value}/" + (f"{w // 1000}k" if w % 1000 == 0 else str(w))
    if not cfg.planning:
        name += "/-plan"
    if cfg.action_space == ActionSpace.BASH:
        name += "/bash"
    return name


PAPER_MATRIX = ([f"{t}/{w}k" for w in (32, 64, 96, 128) for t in ("T0", "T1", "T2", "T3", "T4")]
                + ["T4/128k/-plan", "T4/128k/bash"])


def add_model_args(p: argparse.ArgumentParser, prefix: str = "") -> None:
    p.add_argument(f"--{prefix}provider", default=os.environ.get("LINTEL_PROVIDER", "claude-code"),
                   help="claude-code (Claude subscription via `claude -p`) | anthropic (API key) "
                        "| openai | openrouter | local (OpenAI-compatible server)")
    p.add_argument(f"--{prefix}model", default=os.environ.get("LINTEL_MODEL", "claude-opus-5-5"))
    p.add_argument(f"--{prefix}base-url", default=os.environ.get("LINTEL_BASE_URL"))
    p.add_argument(f"--{prefix}api-key-env", default=None,
                   help="name of the env var holding the API key")
    p.add_argument(f"--{prefix}effort", default="high",
                   help="Anthropic effort: low|medium|high|xhigh|max ('none' to omit)")
    p.add_argument(f"--{prefix}thinking", default="adaptive", choices=["adaptive", "omit"])
    p.add_argument(f"--{prefix}thinking-display", default="summarized",
                   choices=["summarized", "omitted"])
    p.add_argument(f"--{prefix}no-fallbacks", action="store_true",
                   help="disable Anthropic server-side refusal fallbacks")
    p.add_argument(f"--{prefix}temperature", type=float, default=0.0)
    p.add_argument(f"--{prefix}top-p", type=float, default=0.95)
    p.add_argument(f"--{prefix}no-sessions", action="store_true",
                   help="claude-code: send the whole transcript on every step instead of "
                        "keeping one prompt-cached session per run")
    p.add_argument(f"--{prefix}fallback-model", default=None, metavar="MODEL",
                   help="claude-code: model that takes one step when the safety filter flags it "
                        "twice ('auto' picks one, 'none' disables; default: none)")
    p.add_argument(f"--{prefix}price-input", type=float, default=None, help="USD per 1M input")
    p.add_argument(f"--{prefix}price-output", type=float, default=None, help="USD per 1M output")


def model_config(a: argparse.Namespace, prefix: str = "") -> ModelConfig:
    g = lambda k: getattr(a, prefix.replace("-", "_") + k)  # noqa: E731
    effort = g("effort")
    if "@" in urllib.parse.urlsplit(g("base_url") or "").netloc:
        sys.exit("a server address must not hold a name or password: put the key in a variable "
                 "and name it with --api-key-env")
    key_env = g("api_key_env")
    filed = "LINTEL_API_KEY_ENV" in FROM_FILE  # then it goes with the file's own address
    saved_with = FILED.get("LINTEL_BASE_URL") if filed else os.environ.get("LINTEL_BASE_URL")
    if (key_env is None and g("provider") in ("local", "openai-compat") and g("base_url")
            and g("base_url") == saved_with):
        key_env = os.environ.get("LINTEL_API_KEY_ENV") or None  # for the saved server only
    return ModelConfig(
        provider=g("provider"), model=g("model"), base_url=g("base_url"),
        api_key_env=key_env, effort=None if effort == "none" else effort,
        thinking=g("thinking"), thinking_display=g("thinking_display"),
        fallbacks=not g("no_fallbacks"), temperature=g("temperature"), top_p=g("top_p"),
        price_input=g("price_input"), price_output=g("price_output"),
        extra=provider_extra(g("provider"), g("no_sessions"), g("fallback_model")))


def provider_extra(provider: str, no_sessions: bool, fallback: str | None) -> dict:
    if provider != "claude-code":
        return {}
    extra: dict = {"sessions": not no_sessions}
    if fallback and fallback != "none":
        extra["fallback_model"] = fallback
    return extra


def add_harness_args(p: argparse.ArgumentParser) -> None:
    from .skills import CATALOG

    p.add_argument("--skill", action="append", default=[], choices=sorted(CATALOG),
                   help="load a focused task skill; repeatable")
    p.add_argument("--tier", default="T4", choices=[t.value for t in Tier])
    p.add_argument("--context-window", default=None,
                   help="token budget, e.g. 32k, 128000 (default: 128k; 200k for `project`)")
    p.add_argument("--no-planning", action="store_true")
    p.add_argument("--action-space", default="full", choices=["full", "bash"])
    p.add_argument("--max-steps", type=int, default=300)
    p.add_argument("--max-output-tokens", type=int, default=16_384)
    p.add_argument("--output-reserve", type=int, help="Context tokens reserved for output")
    p.add_argument("--approval", default=None, choices=[a.value for a in Approval],
                   help="auto approves 'ask' actions, the deny-list still "
                        "applies; interactive asks you first; deny refuses them")
    p.add_argument("--no-diagnostics", action="store_true")
    p.add_argument("--no-web-fetch", action="store_true")
    add_limit_args(p)


def add_limit_args(p: argparse.ArgumentParser) -> None:
    p.add_argument("--run-max-cost", type=usd, default=None, metavar="USD",
                   help="stop a run once it has cost this much (needs known prices)")
    p.add_argument("--deadline", type=float, default=None, metavar="SECONDS",
                   help="stop a run after this much wall-clock time")
    p.add_argument("--max-calls-per-turn", type=int, default=64)


def harness_config(a: argparse.Namespace, window: str = "128k") -> HarnessConfig:
    approval = a.approval or runtime.approval(runtime.execution(getattr(a, "env", None)))
    return HarnessConfig(
        skills=tuple(getattr(a, "skill", ())),
        tier=a.tier, context_window=parse_window(a.context_window or window),
        output_reserve=getattr(a, "output_reserve", None),
        planning=not a.no_planning,
        action_space=a.action_space, max_steps=a.max_steps, max_output_tokens=a.max_output_tokens,
        approval=approval, diagnostics=not a.no_diagnostics, web_fetch=not a.no_web_fetch,
        max_cost_usd=a.run_max_cost, deadline_s=a.deadline,
        max_calls_per_turn=a.max_calls_per_turn)


def make_env(a: argparse.Namespace, workspace: str, callback=None):
    if runtime.execution(a.env) == "docker":
        from .permissions import PermissionManager

        guard = PermissionManager(a.approval or runtime.approval("docker"), callback)
        return ProjectContainer(a.docker_image, workspace, guard.ask)
    from .environments import LocalEnvironment

    return LocalEnvironment(workspace)


def claim_dir(base: Path) -> Path:
    """A fresh directory; mkdir is the atomic claim, so two runs never share one."""
    base.parent.mkdir(parents=True, exist_ok=True)
    for n in range(1000):
        d = base if n == 0 else base.with_name(f"{base.name}-{n}")
        try:
            d.mkdir(mode=0o700)  # prompts, tool output and file contents: the owner's alone
            return d
        except FileExistsError:
            continue
    raise RuntimeError(f"could not allocate a run directory near {base}")


def cmd_run(a: argparse.Namespace) -> int:
    from .agent import Agent
    from .providers import make_provider

    if a.task_file:
        task = Path(a.task_file).read_text()
    elif a.task:
        task = a.task
    elif not sys.stdin.isatty():
        task = sys.stdin.read()
    else:
        print("error: give --task, --task-file, or pipe the task on stdin", file=sys.stderr)
        return 2
    cfg = harness_config(a)
    from .media import load_attachments

    try:
        task, attachments = load_attachments(task, getattr(a, "attachment", ()))
    except (ValueError, OSError) as error:
        print(f"error: {error}", file=sys.stderr)
        return 2
    slug = re.sub(r"[^a-z0-9]+", "-", task.lower())[:40].strip("-") or "task"
    stamp = time.strftime("%Y%m%d-%H%M%S")
    if a.run_dir:
        run_dir = Path(a.run_dir)
        run_dir.mkdir(mode=0o700, parents=True, exist_ok=True)
        try:  # the lock file is the atomic claim, so two processes cannot share one directory
            os.close(os.open(run_dir / ".claimed", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644))
        except FileExistsError:
            print(f"error: --run-dir {run_dir} already holds a run; choose a new directory",
                  file=sys.stderr)
            return 2
        if any(p.name != ".claimed" for p in run_dir.iterdir()):
            print(f"error: --run-dir {run_dir} already holds a run; choose a new directory",
                  file=sys.stderr)
            return 2
    else:
        run_dir = claim_dir(Path("runs") / f"{stamp}-{slug}")
    provider = make_provider(model_config(a))
    callback = None
    if a.approval_dir:
        from .watch.studio import task_approval

        callback = task_approval(Path(a.approval_dir))
    env = make_env(a, a.workspace, callback)
    try:
        agent = Agent(provider, env, cfg, run_dir=run_dir, echo=not a.quiet,
                      attachments=attachments, approval_callback=callback)
        res = agent.run(task)
    finally:
        env.close()
    out = res.to_dict()
    out["run_dir"] = str(run_dir)
    if a.json:
        print(json.dumps(out, indent=2))
    else:
        print_summary(out)
    return 0 if res.completed else 1


def cmd_project(a: argparse.Namespace) -> int:
    from .project import (COMMIT_TEMPLATE, STOPPED, Project, ProjectError, has_screens,
                          kind_packs, load_plan, load_rules, summary_line, wants_kit)

    try:
        plan = load_plan(Path(a.plan))
        from .parallel import project_folder
        out = Path(a.out) if a.out else project_folder(Path(a.workspace), plan.name)
        from .watch.studio import read_json

        saved = read_json(out / "state.json")
        if saved and saved.get("workspace") == os.path.realpath(a.workspace):
            a.env = a.env or saved.get("execution", "local")
            a.docker_image = a.docker_image or saved.get("image")
        a.docker_image = a.docker_image or runtime.IMAGE
        mc = model_config(a)
        if mc.provider == "claude-code" and a.fallback_model is None:
            mc.extra["fallback_model"] = "auto"  # a long build should survive a flagged step
        kit = audit = None
        shipped = str(SHIPPED_KIT) if SHIPPED_KIT.is_dir() else None
        if not a.no_kit and plan.kit is not False and (a.kit or wants_kit(plan)):
            named = plan.kit if isinstance(plan.kit, str) else None
            kit = a.kit or named or os.environ.get("LINTEL_KIT", "").strip() or shipped
        elif has_screens(plan) and shipped:  # no kit, yet screens: the layout check alone
            audit = shipped
        rules, template = [], COMMIT_TEMPLATE
        if not a.no_rules:
            env_rules = [x for x in os.environ.get("LINTEL_RULES", "").split(";") if x.strip()]
            rules = load_rules(Path(a.workspace), env_rules + a.rules, Path.cwd())
            rules += load_rules(Path(a.workspace), kind_packs(plan, bool(kit)) + plan.rules_files,
                                plan.path.parent, repo=False)
            rules = [r for i, r in enumerate(rules) if r[1] not in [x[1] for x in rules[:i]]]
            plan.protect += [x.strip() for x in os.environ.get("LINTEL_PROTECT", "").split(";")
                             if x.strip() and x.strip() not in plan.protect]
            template = os.environ.get("LINTEL_COMMIT_TEMPLATE", "").strip() or COMMIT_TEMPLATE
        rmc = None
        if a.review_model:
            rmc = ModelConfig(**{**mc.to_dict(), "model": a.review_model,
                                 "extra": dict(mc.extra)})
        brief = ""
        if a.brief_file:
            try:
                with Path(a.brief_file).open(encoding="utf-8") as stream:
                    brief = stream.read(24_001)
            except (ValueError, OSError) as e:
                raise ProjectError(f"cannot read project brief: {e}") from e
            if not brief.strip() or len(brief) > 24_000:
                raise ProjectError("provide a nonempty project brief up to 24,000 characters")
        feedback = ""
        if a.feedback_file:
            try:
                with Path(a.feedback_file).open(encoding="utf-8") as stream:
                    feedback = stream.read(4001)
            except (ValueError, OSError) as exc:
                raise ProjectError(f"Cannot read feedback. {exc}") from exc
            if not feedback.strip() or len(feedback) > 4000:
                raise ProjectError("Give 1 to 4,000 characters of feedback.")
        proj = Project(plan, Path(a.workspace), out, mc, harness_config(a, window="200k"),
                       feedback=feedback,
                       brief=brief, attachments=a.attachment, clear_brief=a.clear_brief,
                       request_id=a.workspace_request, learn_from=a.learn_from,
                       session_max_cost=a.session_max_cost, visual_review=a.visual_review,
                       execution=runtime.execution(a.env), image=a.docker_image,
                       env_factory=lambda ws: make_env(a, str(ws), proj._approve), yes=a.yes,
                       max_cost=a.max_cost, allow_main=a.allow_main, echo=a.verbose,
                       reviewer=not a.no_review, reviewer_mc=rmc, rules=rules,
                       commit_template=template, kit=Path(kit) if kit else None,
                       audit=Path(audit) if audit else None,
                       review_rounds=a.review_rounds, keep_commits=a.keep_commits,
                       trust_git_config=a.trust_git_config, keep_tree=a.keep_tree,
                       require_clean_review=not a.allow_unreviewed_fixes)
        if a.notes:
            from .project import review_notes

            print(review_notes(proj.state) or "no review findings recorded")
            return 0
        if a.prove_red:
            code = proj.prove_red()
        elif a.dry_run:
            code = proj.dry_run()
        elif a.retry_final is not None:
            code = proj.run(retry_final=a.retry_final)
        elif a.wait_on_limit:
            code = proj.run_waiting(a.wait_on_limit * 60, a.max_waits, redo=a.redo)
        else:
            code = proj.run(redo=a.redo)
    except (ProjectError, DockerError, runtime.RuntimeChoiceError) as e:
        print(f"error: {e}", file=sys.stderr)
        return STOPPED
    print(summary_line(proj.state))
    if code == 0 and not (a.dry_run or a.prove_red):
        from .delivery import delivery

        handoff = delivery(proj.state)
        print(handoff["title"] + "\n" + handoff["command"])
        print("Want changes? Run this project again with --feedback-file <path>.")
    return code


def print_summary(r: dict) -> None:
    cost = r.get("cost_usd")
    print(f"\nstop_reason: {r['stop_reason']}  turns: {r['turns']}  tool calls: {r['tool_calls']}"
          f"  cost: {'n/a' if cost is None else f'${cost:.4f}'}")
    print(f"peak prompt: {r['peak_prompt_tokens']} tokens ({r['peak_context_ratio']:.0%} of "
          f"window)  context: {r['context']}  recall calls: {r['recall_calls']}")
    if r.get("changed_files"):
        print(f"changed files (tools): {', '.join(r['changed_files'])}")
    if r.get("git_status"):
        print("git status:\n" + r["git_status"])
    if r.get("error"):
        print(f"error: {r['error']}")
    if r.get("final_text"):
        print("\nfinal answer:\n" + r["final_text"])
    print(f"\nrun artifacts: {r.get('run_dir')}")


def cmd_watch(a: argparse.Namespace) -> int:
    import shutil
    import tempfile
    import webbrowser

    from .watch import data, server
    base = Path(a.root).expanduser().resolve() if a.root else data.root()
    demo = srv = made = None
    try:
        if a.demo:
            from .watch.demo import Demo
            made = Path(tempfile.mkdtemp(prefix="lintel-demo-"))
            demo = Demo(made)
            if not server._loopback(a.host) or a.allow_host:
                base = made
            demo.start()
        try:
            try:
                srv = server.serve(base, a.host, a.port, dev=a.dev, allowed=tuple(a.allow_host),
                                   demo=made if made != base else None)
            except OSError as error:
                if (error.errno != errno.EADDRINUSE or not a.port
                        or getattr(a, "strict_port", False) or not server._loopback(a.host)):
                    raise
                srv = server.serve(base, a.host, 0, dev=a.dev, allowed=tuple(a.allow_host),
                                   demo=made if made != base else None)
                print(f"Port {a.port} is busy. Using {srv.server_port} instead.", file=sys.stderr)
        except (OSError, OverflowError) as e:
            print(f"cannot listen on {a.host}:{a.port}: {e}; try another --port", file=sys.stderr)
            return 4
        shown = "127.0.0.1" if a.host in ("127.0.0.1", "localhost") else a.host
        url = f"http://{shown}:{srv.server_address[1]}/"
        if getattr(a, "workspace_view", False):
            url += "workspace"
        if a.host not in ("127.0.0.1", "localhost", "::1"):
            print("WARNING: anyone who can reach this address can read every agent's steps, "
                  "commands and file names. There is no sign-in. It answers to an address, and "
                  "to a name only when --allow-host gives it.", file=sys.stderr)
        print(f"watching {'a made-up build' if a.demo else base}\n{url}   (Ctrl-C to stop)",
              flush=True)
        if a.open:
            webbrowser.open(url)
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        if srv:
            srv.server_close()
        try:
            if demo:
                demo.close()  # or it writes into the folder being removed
        finally:
            if made:
                shutil.rmtree(made, ignore_errors=True)
    return 0


def cmd_eval(a: argparse.Namespace) -> int:
    from .eval.runner import run_suite

    raw = [s for item in (a.settings or []) for s in re.split(r"[\s,]+", item) if s]
    settings = PAPER_MATRIX if a.matrix == "paper" else (raw or ["T4/128k"])
    base = HarnessConfig(max_steps=a.max_steps, approval="auto", max_cost_usd=a.run_max_cost,
                         deadline_s=a.deadline, max_calls_per_turn=a.max_calls_per_turn)
    configs = [parse_setting(s, base) for s in settings]
    try:
        out = run_suite(suite=a.suite, task_ids=a.tasks, configs=configs, mc=model_config(a),
                        out_dir=Path(a.out), parallel=a.parallel, env_kind=a.env,
                        docker_image=a.docker_image, echo=a.verbose, max_cost=a.max_cost)
    except ValueError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    print(f"results: {out}")
    from .eval.report import build_report

    print(build_report(Path(a.out)))
    return 0


def cmd_insights(a: argparse.Namespace) -> int:
    from .insights import project_insights

    try:
        print(json.dumps(project_insights(a.folders), ensure_ascii=False, indent=2))
    except (OSError, KeyError, TypeError, AttributeError, ValueError) as exc:
        print(f"cannot read project state: {exc}", file=sys.stderr)
        return 1
    return 0


def cmd_report(a: argparse.Namespace) -> int:
    from .eval.report import build_report

    print(build_report(Path(a.out), baseline=a.baseline))
    return 0


def cmd_judge(a: argparse.Namespace) -> int:
    from .eval.judge import judge_runs
    from .providers import make_provider

    provider = make_provider(model_config(a))
    report = judge_runs([Path(p) for p in a.runs], provider, kind=a.kind,
                        failure_stage=not a.no_failure_stage)
    print(report)
    return 0


def cmd_agreement(a: argparse.Namespace) -> int:
    from .eval.judge import agreement

    print(json.dumps(agreement(Path(a.human)), indent=2))
    return 0


def cmd_tasks(a: argparse.Namespace) -> int:
    from .eval.tasks import load_tasks

    for t in load_tasks(a.suite):
        print(f"{t.id:28s} {t.kind:9s} {t.instruction.splitlines()[0][:80]}")
    return 0


def cmd_show(a: argparse.Namespace) -> int:
    r = json.loads((Path(a.run_dir) / "result.json").read_text())
    r["run_dir"] = a.run_dir
    print_summary(r)
    return 0


def cmd_setup(a: argparse.Namespace) -> int:
    from . import onboard

    code, demo = onboard.run(ENV_FILE, from_file=FROM_FILE)
    return main(["watch", "--demo", "--open"]) if demo else code


def cmd_guided(a: argparse.Namespace) -> int:
    from .plan_cli import command

    return command(a)


def main(argv: list[str] | None = None) -> int:
    FROM_FILE[:] = load_env_file()  # before the options: their defaults read LINTEL_MODEL
    withhold_named_key()
    ap = argparse.ArgumentParser(prog="lintel", description=__doc__)
    ap.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = ap.add_subparsers(dest="cmd")

    for name, help_text in (
        ("plan", "plan a project with a guided interview"),
        ("build", "review and launch a saved plan"),
        ("continue", "resume a guided build"),
        ("projects", "list builds and saved plans"),
        ("status", "show progress and spend"),
        ("open", "open the local Workspace"),
        ("doctor", "check the provider and local tools"),
    ):
        guide = sub.add_parser(name, help=help_text)
        if name in ("plan", "build", "continue"):
            guide.add_argument("id", nargs="?", help="saved plan ID or unique prefix")
            guide.add_argument("--no-open", action="store_true", help="skip browser launch")
        guide.set_defaults(fn=cmd_guided)

    su = sub.add_parser("setup", help="a short welcome: what does the thinking, and how to watch")
    su.set_defaults(fn=cmd_setup)

    r = sub.add_parser("run", help="run the agent on one task in a workspace")
    r.add_argument("-w", "--workspace", default=".")
    r.add_argument("-t", "--task")
    r.add_argument("--task-file")
    r.add_argument("--attachment", action="append", default=[], metavar="FILE",
                   help="attach a PNG, JPEG, GIF, WebP image or UTF-8 text file; repeatable")
    r.add_argument("--run-dir")
    r.add_argument("--env", choices=["local", "docker"], help="defaults to setup or Docker")
    r.add_argument("--docker-image", default=runtime.IMAGE)
    r.add_argument("--approval-dir", help=argparse.SUPPRESS)
    r.add_argument("--json", action="store_true", help="print the full result as JSON")
    r.add_argument("-q", "--quiet", action="store_true")
    add_harness_args(r)
    add_model_args(r)
    r.set_defaults(fn=cmd_run)

    e = sub.add_parser("eval", help="run a task suite across harness settings")
    e.add_argument("--suite", default=None, help="task directory (default: built-in suite)")
    e.add_argument("--tasks", nargs="*", help="task ids to run (default: all)")
    e.add_argument("--settings", nargs="*", help="e.g. T4/128k T0/32k T4/128k/-plan T4/128k/bash")
    e.add_argument("--matrix", choices=["paper"], help="all 22 settings from the paper")
    e.add_argument("--out", default="evals/latest")
    e.add_argument("--parallel", type=int, default=4)
    e.add_argument("--max-steps", type=int, default=300)
    e.add_argument("--max-cost", type=usd, default=None, metavar="USD",
                   help="suite cap: no new run once spent, and running ones stop "
                   "before their next request")
    add_limit_args(e)
    e.add_argument("--env", default="local", choices=["local", "docker"])
    e.add_argument("--docker-image", default="python:3.12-slim")
    e.add_argument("-v", "--verbose", action="store_true")
    add_model_args(e)
    e.set_defaults(fn=cmd_eval)

    from .continuity import continuity
    from .delivery_ops import inspect_delivery, list_deliveries
    from .parallel import cmd_parallel, cmd_report as cmd_morning
    from .shipping import cmd_ship

    runs = sub.add_parser("deliveries", help="list recent delivery runs")
    runs.add_argument("-w", "--workspace", type=Path)
    runs.add_argument("--status", choices=["running", "paused", "stopped", "verified"])
    runs.add_argument("--json", action="store_true")
    runs.set_defaults(fn=list_deliveries)
    detail = sub.add_parser("delivery", help="inspect a delivery by ID, prefix or folder")
    detail.add_argument("delivery", nargs="?", default="latest")
    output = detail.add_mutually_exclusive_group()
    output.add_argument("--json", action="store_true")
    output.add_argument("--markdown", action="store_true")
    output.add_argument("--log", metavar="TASK")
    output.add_argument("--stat", action="store_true")
    output.add_argument("--patch", type=Path, metavar="FILE")
    detail.add_argument("--lines", type=int, default=40)
    detail.set_defaults(fn=inspect_delivery)

    ship = sub.add_parser("ship", help="decompose, build and verify an integrated branch")
    source = ship.add_mutually_exclusive_group(required=True)
    source.add_argument("--brief")
    source.add_argument("--brief-file", type=Path)
    source.add_argument("--plan", type=Path, help="saved delivery JSON")
    source.add_argument("--resume", type=Path, metavar="DELIVERY",
                        help="continue a stopped delivery in fresh worktrees")
    source.add_argument("--issue", type=int)
    source.add_argument("--review-pr", type=int)
    ship.add_argument("-w", "--workspace", type=Path, default=Path("."))
    ship.add_argument("--base-ref", help="Full branch or annotated tag ref to deliver from")
    ship.add_argument("--base-oid", help="Expected base commit for --base-ref")
    ship.add_argument("--save-plan", type=Path)
    ship.add_argument("--graph", type=Path, help="write a Mermaid dependency graph")
    ship.add_argument("--target", action="append", default=[], help="task and its prerequisites")
    ship.add_argument("--tier", action="append", default=[], metavar="TASK=primary|economy")
    ship.add_argument("--pause-after", type=int, metavar="WAVE")
    ship.add_argument("--check-timeout", type=int, default=1800, metavar="SECONDS")
    ship.add_argument("--projects-dir", type=Path, help=argparse.SUPPRESS)
    ship.add_argument("--base-url", default=os.getenv("LINTEL_BASE_URL"))
    ship.add_argument("--provider", default=os.getenv("LINTEL_PROVIDER", "claude-code"))
    ship.add_argument("--model", default=os.getenv("LINTEL_MODEL", "claude-opus-5-5"))
    ship.add_argument("--economy-model", help="lower-cost alternative on the same provider")
    ship.add_argument("--rates", type=usd, nargs=2, metavar=("INPUT", "OUTPUT"),
                      help="primary model USD per million tokens")
    ship.add_argument("--economy-rates", type=usd, nargs=2, metavar=("INPUT", "OUTPUT"))
    ship.add_argument("--execute", action="store_true", help="build in local Git worktrees")
    ship.add_argument("--yes", action="store_true", help="allow unattended local tools and checks")
    ship.add_argument("--check", help="full verification command")
    ship.add_argument("--max-cost", type=usd, help="USD threshold per build or repair")
    ship.add_argument("--jobs", type=int, default=2)
    ship.add_argument("--setup-file", type=Path, help="Local JSON worktree setup recipe")
    visual = ship.add_mutually_exclusive_group()
    visual.add_argument("--preview", help="command writing PNGs to $LINTEL_PREVIEW_DIR")
    visual.add_argument("--site", help="static HTML file to screenshot at mobile and desktop sizes")
    ship.add_argument("--tolerance", type=float, default=0.01)
    ship.add_argument("--notify", action="store_true", help="desktop alert when delivery stops")
    ship.add_argument("--publish", action="store_true", help="push and open or update a PR")
    ship.add_argument("--draft", action="store_true", help="publish a new PR as a draft")
    ship.add_argument("--merge", action="store_true", help="merge only a green verified PR")
    ship.set_defaults(fn=cmd_ship)

    checkpoints = sub.add_parser("checkpoints", help="list or restore passed milestones")
    checkpoints.add_argument("folder", type=Path, help="project state directory")
    checkpoints.add_argument("--restore", nargs=2, metavar=("MILESTONE", "NEW_FOLDER"))
    checkpoints.set_defaults(fn=continuity)
    handoff = sub.add_parser("handoff", help="resume a project with another provider and model")
    handoff.add_argument("folder", type=Path, help="project state directory")
    handoff.add_argument("--provider", required=True)
    handoff.add_argument("--model", required=True)
    handoff.add_argument("--budget", type=usd)
    handoff.add_argument("--dry-run", action="store_true")
    handoff.set_defaults(fn=continuity)

    report = sub.add_parser("morning", help="summarize a batch (defaults to the latest)")
    report.add_argument("batch", nargs="?", type=Path)
    report.set_defaults(fn=cmd_morning)
    parallel = sub.add_parser("parallel", aliases=["autopilot"],
                              help="build independent plans in separate Git worktrees")
    parallel.add_argument("plans", nargs="+", type=Path)
    parallel.add_argument("-w", "--workspace", type=Path, default=Path("."))
    parallel.add_argument("-j", "--jobs", type=int, default=2,
                          help="simultaneous builds (default 2)")
    parallel.add_argument("--dry-run", action="store_true",
                          help="validate plans and show the base commit")
    parallel.add_argument("--yes", action="store_true", help="approve all plan checkpoints")
    parallel.add_argument("--approval", choices=["auto"], help="allow unattended tool execution")
    parallel.add_argument("--env", choices=["local", "docker"], default="docker")
    parallel.add_argument("--max-cost", type=usd, help="USD threshold per plan")
    parallel.add_argument("--budget", type=usd, help="split a batch budget equally among plans")
    parallel.set_defaults(fn=cmd_parallel)

    pr = sub.add_parser("project", help="build a repo milestone by milestone from a plan file")
    pr.add_argument("plan", help="plan file (.toml or .json) listing the milestones")
    pr.add_argument("-w", "--workspace", default=".", help="the project's git repository")
    pr.add_argument("--out", help="state and run artifacts, outside the repository (default: "
                    "~/.local/state/lintel/projects/NAME-HASH)")
    pr.add_argument("--workspace-request", help=argparse.SUPPRESS)
    pr.add_argument("--retry-final", help=argparse.SUPPRESS)
    pr.add_argument("--feedback-file", help="request changes to a completed project")
    pr.add_argument("--brief-file", help="append requirements for unfinished milestones")
    pr.add_argument("--attachment", action="append", default=[], metavar="FILE",
                    help="attach text or replace the current project reference images")
    pr.add_argument("--clear-brief", action="store_true", help="forget the active project brief")
    pr.add_argument("--session-max-cost", type=usd, metavar="USD",
                    help="cap new spend across all builders, reviews and waits in this invocation")
    pr.add_argument("--learn-from", type=Path, action="append", default=[], metavar="STATE_DIR",
                    help="reuse relevant generic checks from a project with reviewed fixes")
    pr.add_argument("--visual-review", action="store_true",
                    help="send screenshots from milestone previews to the reviewer before commit")
    pr.add_argument("--yes", action="store_true", help="approve checkpoints without asking")
    pr.add_argument("--max-cost", type=usd, default=None,
                    help="stop before an attempt once this many USD (API-equivalent) are spent")
    pr.add_argument("--allow-main", action="store_true", help="allow committing to main/master")
    pr.add_argument("--redo", metavar="ID", help="forget milestone ID and every later one first")
    pr.add_argument("--keep-commits", action="store_true",
                    help="the commits made on the branch since the run stopped are yours: "
                         "continue the stopped milestone from them (without this, such a run "
                         "refuses to start)")
    pr.add_argument("--keep-tree", action="store_true",
                    help="resume a stopped milestone with the current uncommitted changes, "
                         "even after a crash or if they differ from the saved work. "
                         "Inspect them first, as they may be included in the next commit.")
    pr.add_argument("--trust-git-config", action="store_true",
                    help="the change to .git/config, config.worktree or info/ that stopped the "
                         "last run is yours: go on with it (without this, such a run refuses "
                         "to start)")
    pr.add_argument("--dry-run", action="store_true", help="show the plan and next prompt only")
    pr.add_argument("--prove-red", action="store_true",
                    help="run every unfinished milestone's done-check now and exit 1 if any "
                         "already passes; nothing is built")
    pr.add_argument("--wait-on-limit", type=float, default=None, metavar="MINUTES",
                    help="after a stop at the model's usage limit, wait this long and run again "
                         "(for unattended runs; use with --yes --approval auto)")
    pr.add_argument("--max-waits", type=int, default=48,
                    help="how many times --wait-on-limit may wait before giving up (default 48)")
    pr.add_argument("--no-review", action="store_true",
                    help="skip the independent review of each milestone before it is committed")
    pr.add_argument("--review-rounds", type=int, default=2, metavar="N",
                    help="review a milestone up to N times: with 2, the fix made after the first "
                         "review is itself reviewed (default 2); unresolved fixes pause the run")
    pr.add_argument("--allow-unreviewed-fixes", action="store_true",
                    help="allow a tested fix to be committed after its review allowance is spent")
    pr.add_argument("--review-model", default=None, metavar="MODEL",
                    help="model for that review (default: the build model)")
    pr.add_argument("--notes", action="store_true",
                    help="print what the reviews found so far, then exit")
    pr.add_argument("--rules", action="append", default=[], metavar="FILE[#HEADING]",
                    help="a rules file (or one section of it) every builder and reviewer must "
                         "follow; repeatable. LINTEL_RULES (';'-separated) adds more, and the "
                         "repository's own CLAUDE.md, AGENTS.md and editor rule files are included")
    pr.add_argument("--no-rules", action="store_true",
                    help="leave out every rules file, the repository's own included")
    pr.add_argument("--kit", metavar="DIR",
                    help="a UI kit (kit.css, kit.js, kit.html, audit.py) copied into the workspace "
                         "as ui-kit/ for every screen to be built from. Default: LINTEL_KIT, else "
                         "the kit shipped with the harness. A plan with `kit = false` gets none")
    pr.add_argument("--no-kit", action="store_true", help="build without the UI kit")
    pr.add_argument("--env", choices=["local", "docker"], help="defaults to setup or Docker")
    pr.add_argument("--docker-image")
    pr.add_argument("-v", "--verbose", action="store_true", help="echo every agent step")
    add_harness_args(pr)
    add_model_args(pr)
    pr.set_defaults(fn=cmd_project)

    w = sub.add_parser("watch",
                       help="a local page that shows project builds and the agents working on them")
    w.add_argument("--root", metavar="DIR",
                   help="the folder that holds project run folders (default: "
                   "$XDG_STATE_HOME/lintel/projects, where `lintel project` keeps them)")
    w.add_argument("--port", type=int, default=8787,
                   help="preferred port (8787). Local launches choose a free port if busy")
    w.add_argument("--strict-port", action="store_true",
                   help="fail if the requested port is occupied")
    w.add_argument("--host", default="127.0.0.1",
                   help="the address to listen on; the default answers on this computer only")
    w.add_argument("--allow-host", action="append", default=[], metavar="NAME",
                   help="with --host: a name this page may be reached by (repeatable). Without "
                   "it the page answers to an address only, so a page on another site cannot "
                   "read it through a name of its own")
    w.add_argument("--open", action="store_true", help="open the page in the browser")
    w.add_argument("--workspace", dest="workspace_view", action="store_true",
                   help="open the prompting workspace with attachments, logs, and preview")
    w.add_argument("--demo", action="store_true", help="show a made-up build that plays forever")
    w.add_argument("--dev", action="store_true", help=argparse.SUPPRESS)
    w.set_defaults(fn=cmd_watch)

    insights = sub.add_parser("insights", help="offline project quality and spend breakdown")
    insights.add_argument("folders", type=Path, nargs="+", help="project state folders or parent")
    insights.set_defaults(fn=cmd_insights)

    rp = sub.add_parser("report", help="summarize an eval directory (SR, cost, McNemar+BH)")
    rp.add_argument("out")
    rp.add_argument("--baseline", default="T4/128k")
    rp.set_defaults(fn=cmd_report)

    j = sub.add_parser("judge", help="LLM-judge trajectory analysis (phase labels, failure stage)")
    j.add_argument("runs", nargs="+", help="run directories or eval directories")
    j.add_argument("--kind", choices=["auto", "swe", "terminal"], default="auto")
    j.add_argument("--no-failure-stage", action="store_true")
    add_model_args(j)
    j.set_defaults(fn=cmd_judge)

    ag = sub.add_parser("agreement", help="judge-vs-human agreement (raw and Cohen's kappa)")
    ag.add_argument("human", help="JSON mapping run dirs to human labels")
    ag.set_defaults(fn=cmd_agreement)

    t = sub.add_parser("tasks", help="list tasks in a suite")
    t.add_argument("--suite", default=None)
    t.set_defaults(fn=cmd_tasks)

    s = sub.add_parser("show", help="print the summary of a finished run")
    s.add_argument("run_dir")
    s.set_defaults(fn=cmd_show)

    a = ap.parse_args(argv)
    if a.cmd is None:  # the bare command: a welcome the first time, else the list of commands
        if sys.stdin.isatty() and sys.stdout.isatty():
            return cmd_guided(a) if ENV_FILE.exists() else cmd_setup(a)
        ap.print_help()
        if not ENV_FILE.exists():
            print("\nFirst time here? lintel setup")
        return 0
    try:
        return a.fn(a)
    except (DockerError, runtime.RuntimeChoiceError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 4 if isinstance(exc, DockerError) else 2


if __name__ == "__main__":
    if os.environ.pop("LINTEL_WORKSPACE_WORKER", "") == "1":
        signal.signal(signal.SIGINT, signal.default_int_handler)
    sys.exit(main())
