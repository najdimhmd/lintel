"""The fixed ReAct execution loop that planning, action space and context management plug into."""

from __future__ import annotations

import json
import platform
import time
import traceback
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass, field
from datetime import date
from pathlib import Path
from typing import Any

from . import prompts
from .config import ActionSpace, HarnessConfig, LimitReached
from .context import ContextManager, EventStore, TokenCounter
from .environments.base import Environment
from .messages import History, Observation, ToolCall, Turn
from .permissions import ApprovalCallback, PermissionManager
from .planning import PlanState
from .providers.base import Provider, ProviderError, Usage, redact
from .stuck import StuckDetector
from .tools import Tool, ToolContext, build_tools, run_tool, truncate
from .trajectory import RunLogger
from .workspace import Workspace

TRUNCATED_CALL = ("Error: your response hit the output token limit before this call's input was "
                  "complete, so it was not executed. Re-issue it with less input.")


@dataclass
class RunResult:
    stop_reason: str
    final_text: str = ""
    turns: int = 0
    tool_calls: int = 0
    usage: dict[str, Any] = field(default_factory=dict)
    summary_usage: dict[str, Any] = field(default_factory=dict)
    cost_usd: float | None = None
    summary_cost_usd: float | None = None
    peak_prompt_tokens: int = 0
    peak_context_ratio: float = 0.0
    context: dict[str, int] = field(default_factory=dict)
    recall_calls: int = 0
    stuck_reminders: int = 0
    plan: list[dict[str, str]] = field(default_factory=list)
    plan_updates: int = 0
    changed_files: list[str] = field(default_factory=list)
    git_status: str | None = None
    tool_counts: dict[str, int] = field(default_factory=dict)
    tool_errors: int = 0
    permission_denials: int = 0
    duration_s: float = 0.0
    error: str | None = None
    # for a model-side failure: usage_limit | flagged | transient | fatal
    error_kind: str | None = None
    config: dict[str, Any] = field(default_factory=dict)
    model: str = ""
    paper_equivalent: bool = True
    # False when a request was cut off mid-flight, so cost_usd is a lower bound
    cost_complete: bool = True
    pricing: dict[str, Any] = field(default_factory=dict)

    @property
    def completed(self) -> bool:
        return self.stop_reason == "completed"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class Agent:
    """One run per instance: state such as plan, store and usage is not reset between runs."""

    def __init__(self, provider: Provider, env: Environment, config: HarnessConfig | None = None,
                 run_dir: str | Path | None = None,
                 approval_callback: ApprovalCallback | None = None, echo: bool = False,
                 stop_check: Callable[[float, bool], str | None] | None = None,
                 end_status: bool = True, attachments: list[dict] | None = None):
        self.attachments = list(attachments or [])
        self.stop_check = stop_check  # an outside budget, given this run's cost before requests
        self.end_status = end_status  # a caller that guards git itself asks for no status here
        self.provider = provider
        self.env = env
        self.cfg = config or HarnessConfig()
        self.run_dir = Path(run_dir) if run_dir else None
        self.log = RunLogger(self.run_dir, echo=echo)
        self.workspace = Workspace(env)
        self.permissions = PermissionManager(self.cfg.approval, approval_callback)
        self.plan = PlanState() if self.cfg.planning else None
        self.store = (EventStore(self.run_dir / "events" if self.run_dir else None)
                      if self.cfg.tier.recall else None)
        self._said: set[int] = set()  # turns whose message this agent has put in the store
        self.tools: list[Tool] = build_tools(self.cfg)
        self.tool_map = {t.name: t for t in self.tools}
        self.ctx = ToolContext(self.workspace, self.cfg, self.permissions, self.plan, self.store)
        self.counter = TokenCounter()
        self.tools_json = json.dumps([t.spec() for t in self.tools])
        self.cm = ContextManager(self.cfg, self.counter, self.tools_json, self._summarize,
                                 log=self.log.event)
        self.stuck = StuckDetector(self.cfg)
        self.usage = Usage()
        self.summary_usage = Usage()
        self.cost = 0.0
        self.summary_cost = 0.0
        self.priced = provider.price is not None
        self.history: History | None = None
        self.successful_commands: set[str] = set()
        self._deadline: float | None = None
        self._cost_partial = False

    def system_prompt(self) -> str:
        from .skills import instructions

        bash_only = self.cfg.action_space == ActionSpace.BASH
        parts = [prompts.BASE_SYSTEM_BASH if bash_only else prompts.BASE_SYSTEM_FULL]
        if bash_only:
            parts.append(prompts.BASH_ONLY_BLOCK)
        parts.append(prompts.tool_rules([t.name for t in self.tools]))
        parts.append("For local servers, bind loopback port 0 when possible, read the actual URL "
                     "after binding and use it for checks. On a busy port retry on a free one. "
                     "Never stop unrelated processes. For UI, default to English LTR. Align "
                     "editable fields including amounts at the left in English. Only use RTL "
                     "where requested or selected by an RTL locale such as Arabic. Test entry.")
        if self.cfg.planning:
            parts.append(prompts.PLANNING_SYSTEM)
        if self.cfg.skills:
            parts.append(instructions(self.cfg.skills))
        parts.append(f"# Session\nWorkspace root: {self.workspace.root}\n"
                     f"Environment: {self.env.describe()}\nHarness host: {platform.system()}\n"
                     f"Date: {date.today().isoformat()}")
        return "\n\n".join(parts)

    def _charge(self, usage: Usage, summary: bool = False, served_by: str | None = None) -> float:
        usage.parts = usage.requests()
        for request in usage.parts:
            request.model = request.model or served_by or self.provider.model
            if request.price is None:
                request.price = self.provider._price_for(request.model)
        c, known = self.provider.priced(usage, served_by)
        if not known:
            self._cost_partial = True  # a request served by a model with no known price
        c = c or 0.0
        (self.summary_usage if summary else self.usage).add(usage)
        if summary:
            self.summary_cost += c
        self.cost += c
        return c

    def _check_limits(self) -> None:
        cap = self.cfg.max_cost_usd
        if cap is not None and self.cost >= cap:
            raise LimitReached("budget", f"spent ${self.cost:.4f} of the ${cap:.4f} budget")
        if cap is not None and (self._cost_partial or self.provider.lost_charges):
            raise LimitReached("budget", "some of this run's spend is not known, so its "
                               f"${cap:.4f} budget cannot be enforced")
        if self._deadline is not None and time.monotonic() >= self._deadline:
            raise LimitReached("deadline", f"the {self.cfg.deadline_s:.0f}s deadline passed")
        why = (self.stop_check(self.cost, self._cost_partial) if self.stop_check is not None
               else None)
        if why:
            raise LimitReached("suite_budget", why)

    def _provider_stop(self, usage: Usage | None) -> LimitReached | None:
        """Asked by a backend before it retries; counts what this call has billed so far."""
        sub, known = self.provider.priced(usage) if usage is not None else (0.0, True)
        cost = self.cost + (sub or 0.0)
        cap = self.cfg.max_cost_usd
        if cap is not None and cost >= cap:
            return LimitReached("budget", f"spent ${cost:.4f} of the ${cap:.4f} budget")
        partial = self._cost_partial or self.provider.lost_charges or not known
        if cap is not None and partial:
            return LimitReached("budget", "some of this run's spend is not known, so its "
                                f"${cap:.4f} budget cannot be enforced")
        if self._deadline is not None and time.monotonic() >= self._deadline:
            return LimitReached("deadline", f"the {self.cfg.deadline_s:.0f}s deadline passed")
        why = self.stop_check(cost, partial) if self.stop_check is not None else None
        return LimitReached("suite_budget", why) if why else None

    def _publish(self) -> None:
        if self.stop_check is not None:  # the reason is acted on before the next request
            self.stop_check(self.cost, self._cost_partial)

    def _lost(self) -> None:
        if getattr(self.provider, "lost_charges", False):
            self._cost_partial = True  # an attempt was billed but its usage never came back

    def _stopped(self, e: LimitReached, summary: bool = False) -> None:
        if e.usage is not None:
            c = self._charge(e.usage, summary=summary)
            self.log.event("summary_failed" if summary else "model_call_failed",
                           usage=e.usage.to_dict(), cost_usd=c)
        if e.in_flight:
            self._cost_partial = True  # cut off mid-request: its charge is unknown

    def _summarize(self, prompt: str) -> str:
        self._check_limits()
        try:
            text, usage = self.provider.summarize(prompt, self.cfg.summary_max_tokens)
            c = self._charge(usage, summary=True,
                             served_by=getattr(self.provider, "summary_model", None))
        except LimitReached as e:
            self._stopped(e, summary=True)
            raise
        except KeyboardInterrupt:
            self._cost_partial = True  # cut off mid-request: its charge is unknown
            raise
        except ProviderError as e:
            if e.incomplete:
                self._cost_partial = True
            if e.usage is not None:
                c = self._charge(e.usage, summary=True)  # a failed summary was still billed
                self.log.event("summary_failed", usage=e.usage.to_dict(), cost_usd=c)
            raise
        except Exception:
            self._cost_partial = True
            raise
        finally:
            self._lost()
            self._publish()
        self.log.event("summary_call", prompt_chars=len(prompt), summary_chars=len(text),
                       usage=usage.to_dict(), cost_usd=c)
        return text

    def _store_said(self, turn: Turn) -> None:
        if self.store is None or turn.event_id in self._said:
            return
        self._said.add(turn.event_id)  # by this agent: a folder used before holds the same numbers
        a = turn.assistant
        self.store.put(turn.event_id, {"kind": "assistant", "turn": turn.index, "text": a.text,
                                       "tool_calls": [{"name": c.name, "arguments": c.arguments}
                                                      for c in a.tool_calls]})

    def _store_turn(self, turn: Turn) -> None:
        if self.store is None:
            return
        self._store_said(turn)
        for o in turn.observations:
            self.store.put(o.event_id, {"kind": "observation", "turn": turn.index,
                                        "name": o.name, "call_id": o.call_id,
                                        "content": o.content, "is_error": o.is_error})

    def _run_call(self, call: ToolCall) -> tuple[str, bool, dict[str, Any], float]:
        if self._deadline is not None and time.monotonic() >= self._deadline:
            return ("Error: the run's deadline has been reached; this call was not executed.",
                    True, {"deadline": True}, 0.0)
        t0 = time.time()
        out = run_tool(self.tool_map.get(call.name), call.name, call.arguments, call.parse_error,
                       call.raw_arguments, self.ctx, list(self.tool_map))
        content, cut = truncate(out.content, self.cfg.tool_result_max_chars)
        meta = dict(out.metadata)
        if cut:
            meta["truncated_from"] = len(out.content)
        return content, out.is_error, meta, time.time() - t0

    def _is_parallel(self, call: ToolCall) -> bool:
        tool = self.tool_map.get(call.name)
        return bool(tool and tool.read_only and call.parse_error is None)

    def _execute(self, calls: list[ToolCall], turn_index: int) -> list[tuple]:
        results: list[tuple | None] = [None] * len(calls)

        def begin(k: int) -> tuple:
            self.log.event("tool_start", turn=turn_index, name=calls[k].name,
                           call_id=calls[k].id, index=k,
                           arguments=json.loads(redact(json.dumps(calls[k].arguments))))
            return self._run_call(calls[k])

        def done(k: int) -> None:  # logged as each ends, so the log says when it did
            content, is_error, meta, dt = results[k]
            if calls[k].name == "bash" and isinstance(calls[k].arguments, dict):
                command = calls[k].arguments.get("command")
                if isinstance(command, str):
                    if not is_error and meta.get("exit_code") == 0:
                        self.successful_commands.add(command.strip())
                    else:
                        self.successful_commands.discard(command.strip())
            self.log.event("tool_result", turn=turn_index, name=calls[k].name,
                           call_id=calls[k].id, index=k, is_error=is_error, chars=len(content),
                           seconds=round(dt, 3),
                           **{key: v for key, v in meta.items() if key != "changed_file"})

        i = 0
        while i < len(calls):
            j = i + 1
            if self.cfg.max_parallel_reads > 1 and self._is_parallel(calls[i]):
                while j < len(calls) and self._is_parallel(calls[j]):
                    j += 1
            if j - i == 1:
                results[i] = begin(i)
                done(i)
            else:
                broke: dict[int, BaseException] = {}
                workers = min(j - i, self.cfg.max_parallel_reads)
                with ThreadPoolExecutor(max_workers=workers) as pool:
                    going = {pool.submit(begin, k): k for k in range(i, j)}
                    try:
                        for ended in as_completed(going):  # in this thread: the log has one writer
                            try:
                                results[going[ended]] = ended.result()
                            except BaseException as e:  # the others still say how they ended
                                broke[going[ended]] = e
                            else:
                                done(going[ended])
                    except KeyboardInterrupt:  # the reads under way end; each still says how
                        pool.shutdown(wait=True, cancel_futures=True)
                        for ended, k in going.items():
                            if (not ended.cancelled() and results[k] is None
                                    and k not in broke and not ended.exception()):
                                results[k] = ended.result()
                                done(k)
                        raise
                if broke:
                    raise broke[min(broke)]  # the first by position, as before
            i = j
        return results  # type: ignore[return-value]

    def _finish(self, reason: str, final_text: str = "", error: str | None = None,
                t0: float = 0.0, error_kind: str | None = None) -> RunResult:
        try:
            getattr(self.provider, "close", lambda: None)()  # e.g. a session kept for the run
        except Exception:
            pass
        tool_counts: dict[str, int] = {}
        for name in self._tool_log:
            tool_counts[name] = tool_counts.get(name, 0) + 1
        git = None
        try:
            if self.end_status:
                # run where the agent's own commands ran, with their reach: no keys, no monitor
                r = self.env.exec_agent("git -c core.fsmonitor=false status --porcelain "
                                        "--ignore-submodules=dirty 2>/dev/null | head -200",
                                        timeout=30)
                git = r.stdout.strip() if r.exit_code == 0 else None
        except Exception:
            pass
        res = RunResult(
            stop_reason=reason, final_text=final_text, turns=self._turns,
            tool_calls=len(self._tool_log), usage=self.usage.to_dict(),
            summary_usage=self.summary_usage.to_dict(),
            cost_usd=self.cost if self.priced else None,  # unrounded: budgets add these up
            summary_cost_usd=self.summary_cost if self.priced else None,
            peak_prompt_tokens=self._peak,
            peak_context_ratio=round(self._peak / self.cfg.context_window, 4),
            context=self.cm.stats.to_dict(), recall_calls=self.ctx.stats.get("recall_calls", 0),
            stuck_reminders=self.stuck.reminders,
            plan=self.plan.to_list() if self.plan else [],
            plan_updates=self.plan.updates if self.plan else 0,
            changed_files=list(self.workspace.changed_files), git_status=git,
            tool_counts=tool_counts, tool_errors=self._tool_errors,
            permission_denials=self._denials, duration_s=round(time.time() - t0, 2),
            error=error, error_kind=error_kind, config=self.cfg.to_dict(),
            model=self.provider.model,
            paper_equivalent=self.provider.paper_equivalent,
            cost_complete=not self._cost_partial, pricing=self.provider.pricing_record())
        self.log.event("run_end", stop_reason=reason, turns=self._turns, cost_usd=res.cost_usd,
                       error=error)
        # warnings known so far go into the saved result, not only the returned one
        for warning in (self.log.write_error and f"run log incomplete: {self.log.write_error}",
                        self.store is not None and self.store.write_error
                        and f"recall store kept some events in memory only: "
                            f"{self.store.write_error}"):
            if warning:
                res.error = (res.error + "; " if res.error else "") + warning
        before = self.log.write_error
        self.log.write_json("result.json", res.to_dict())
        if self.log.write_error and self.log.write_error != before:
            res.error = (res.error + "; " if res.error else "") + (
                f"run log incomplete: {self.log.write_error}")
        return res

    def run(self, task: str) -> RunResult:
        if getattr(self, "_started", False):
            raise RuntimeError("an Agent runs once; create a new Agent for each run")
        self._started = True
        t0 = time.time()
        self._turns, self._peak, self._tool_errors, self._denials = 0, 0, 0, 0
        self._tool_log: list[str] = []
        self._deadline = (time.monotonic() + self.cfg.deadline_s if self.cfg.deadline_s
                          else None)
        self.ctx.deadline = self._deadline
        self.provider.deadline = self._deadline
        self.provider.stop_check = self._provider_stop
        h = History(system=self.system_prompt(), task=task, attachments=self.attachments)
        self.history = h
        self.log.event("run_start", tool_events=True, config=self.cfg.to_dict(),
                       model=self.provider.model, provider=self.provider.describe(),
                       env=self.env.describe(),
                       tools=list(self.tool_map), pricing=self.provider.pricing_record())
        self.log.write_json("system_prompt.json", {"system": h.system, "tools":
                                                   [t.spec() for t in self.tools]})
        if self.cfg.max_cost_usd is not None and not self.priced:
            return self._finish("error", error="max_cost_usd needs a model with known prices; "
                                "pass --price-input and --price-output", t0=t0)
        try:
            return self._loop(h, task, t0)
        except KeyboardInterrupt:
            return self._finish("interrupted", t0=t0)
        except LimitReached as e:
            self.log.event("limit", reason=e.reason, detail=str(e))
            return self._finish(e.reason, error=str(e), t0=t0)
        except Exception as e:  # any crash still ends with a recorded status and the usage so far
            self.log.event("internal_error", error=f"{type(e).__name__}: {e}",
                           traceback=traceback.format_exc()[-4000:])
            return self._finish("error", error=f"internal error: {type(e).__name__}: {e}",
                                t0=t0)

    def _loop(self, h: History, task: str, t0: float) -> RunResult:
        cfg = self.cfg
        for step in range(1, cfg.max_steps + 1):
            if self.plan is not None:
                h.set_latest_reminder(self.plan.reminder())
            self._check_limits()
            est = self.cm.tokens(h)
            if est > cfg.usable_window:
                self.log.event("context", action="overflow", tokens=est,
                               usable=cfg.usable_window)
                return self._finish("context_overflow", t0=t0)
            max_tokens = min(cfg.max_output_tokens, cfg.context_window - est)
            if max_tokens < 1:
                self.log.event("context", action="overflow", tokens=est,
                               usable=cfg.usable_window)
                return self._finish("context_overflow", t0=t0)
            est_raw = self.cm.raw_tokens(h)
            self.log.event("model_start", turn=step)
            try:
                resp = self.provider.complete(h, self.tools, max_tokens)
                call_cost = self._charge(resp.usage, served_by=resp.model)
            except LimitReached as e:
                self._stopped(e)
                raise
            except KeyboardInterrupt:
                self._cost_partial = True  # cut off mid-request: its charge is unknown
                raise
            except ProviderError as e:
                if e.incomplete:
                    self._cost_partial = True  # cut off: more may have been billed than we know
                if e.usage is not None:
                    c = self._charge(e.usage)  # logged so a crashed run's cost can be rebuilt
                    self.log.event("model_call_failed", usage=e.usage.to_dict(), cost_usd=c)
                self._lost()  # before _finish builds the result; finally runs too late here
                self._publish()
                if e.kind == "context_overflow":
                    self.log.event("context", action="overflow", source="provider",
                                   error=str(e)[:500])
                    return self._finish("context_overflow", error=str(e), t0=t0)
                return self._finish("error", error=str(e), t0=t0, error_kind=e.kind)
            except Exception:
                self._cost_partial = True  # a backend crash mid-request: its charge is unknown
                raise
            finally:
                self._lost()
                self._publish()  # failures included, so other runs see this spend at once
            prompt_tokens = resp.context_tokens
            self.counter.calibrate(est_raw, prompt_tokens)
            self._peak = max(self._peak, prompt_tokens or est)
            msg = resp.message
            self._turns = step
            self.log.event("model_call", turn=step, prompt_tokens=prompt_tokens,
                           **({"quota_reset": self.provider.quota_reset}
                              if getattr(self.provider, "quota_reset", None) else {}),
                           estimated_tokens=est, max_tokens=max_tokens,
                           usage=resp.usage.to_dict(), cost_usd=call_cost,
                           stop_reason=resp.stop_reason, raw_stop_reason=resp.raw_stop_reason,
                           request_id=resp.request_id, text=msg.text[:2000],
                           reasoning=msg.reasoning[:2000],
                           tool_calls=[c.name for c in msg.tool_calls],
                           **({"retries": resp.retries} if resp.retries else {}),
                           **({"served_by": resp.model} if resp.model
                              and resp.model != self.provider.model else {}))
            if resp.stop_reason == "refusal":
                return self._finish("refusal", final_text=msg.text, t0=t0)
            if resp.stop_reason == "context_overflow":
                return self._finish("context_overflow", t0=t0)
            turn = Turn(index=step, event_id=h.new_event_id(), assistant=msg)
            if not msg.tool_calls:
                if resp.stop_reason == "max_tokens":
                    turn.notes.append(prompts.MAX_TOKENS_NOTE)
                    self._append_turn(h, turn)
                    outcome = self.cm.after_turn(h)
                    if outcome.overflow:
                        return self._finish("context_overflow", t0=t0)
                    continue
                self.log.turn(turn)
                return self._finish("completed", final_text=msg.text, t0=t0)
            if resp.stop_reason == "max_tokens":
                results = [(TRUNCATED_CALL, True, {}, 0.0) for _ in msg.tool_calls]
            else:
                cap = cfg.max_calls_per_turn
                over = [(f"Error: only {cap} tool calls run per turn; this one was skipped. "
                         "Make fewer calls per turn.", True, {}, 0.0)
                        for _ in msg.tool_calls[cap:]]
                self._store_said(turn)  # on disk before its tools run: a watcher sees what runs
                self.ctx.turn = step  # reads made now reach the model only with the next call
                results = self._execute(msg.tool_calls[:cap], step) + over
            terminate = None
            for c, (content, is_error, meta, _) in zip(msg.tool_calls, results, strict=True):
                obs = Observation(c.id, c.name, content, is_error, h.new_event_id(),
                                  permission_denied=bool(meta.get("permission_denied")))
                turn.observations.append(obs)
                self._tool_log.append(c.name)
                self._tool_errors += int(is_error)
                self._denials += int(obs.permission_denied)
                signal = self.stuck.observe(c, obs)
                if signal is None:
                    continue
                self.log.event("stuck", kind=signal.kind, tool=c.name)
                if signal.kind == "terminate":
                    terminate = signal.text
                else:
                    turn.notes.append(signal.text)
            self._append_turn(h, turn)
            if terminate:
                return self._finish("stuck", error=terminate, t0=t0)
            if self.plan is not None:
                h.set_latest_reminder(self.plan.reminder())
            outcome = self.cm.after_turn(h)
            # a read trimmed or summarized before the model's next call was never seen by it
            kept = any(t is turn for t in h.turns)
            for obs, (_, _, meta, _) in zip(turn.observations, results, strict=True):
                rel = meta.get("read_rel")
                if rel and (obs.elided or not kept):
                    self.workspace.drop_pending(rel, meta.get("read_token", ""))
            if outcome.actions:
                self.log.event("context", action="after_turn", actions=outcome.actions,
                               tokens=outcome.tokens)
            if outcome.overflow:
                self.log.event("context", action="overflow", tokens=outcome.tokens,
                               usable=cfg.usable_window)
                return self._finish("context_overflow", t0=t0)
        return self._finish("max_steps", t0=t0)

    def _append_turn(self, h: History, turn: Turn) -> None:
        h.turns.append(turn)
        self._store_turn(turn)
        self.log.turn(turn)
