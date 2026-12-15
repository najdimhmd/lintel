"""Claude subscription backend: drives the `claude` CLI headless (`claude -p`) as the model.

Claude Code's own tools are disabled and its system prompt is replaced by the harness's, so the
harness keeps full control of tools, history and context management. Tool calls come back as
structured output (--json-schema) instead of native tool_use blocks. Without sessions every call
is stateless and re-sends the whole transcript; with `extra={"sessions": True}` one Claude Code
session is kept per run, so each step sends only what is new and the rest is read from the prompt
cache. A session is replaced whenever the harness edits history (elision, summarization).
"""

from __future__ import annotations

import atexit
import copy
import hashlib
import itertools
import json
import math
import os
import shutil
import subprocess
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any

from ..config import LimitReached, ModelConfig
from ..messages import AssistantMessage, History, ToolCall, Turn
from ..prompts import TOOLS_VIA_API
from ..tools.base import Tool
from .base import (
    RETRIES,
    ModelResponse,
    Provider,
    ProviderError,
    Usage,
    is_context_error,
    retryable_status,
    token_count,
)
from .pricing import Price, lookup

ALIASES = {"opus": "claude-opus-5-5", "sonnet": "claude-sonnet-5-5", "haiku": "claude-haiku-5-5",
           "fable": "claude-fable-5-1"}

RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        "thought": {"type": "string", "description": "One or two sentences on what you are about "
                    "to do; a progress note, not your full reasoning."},
        "tool_calls": {
            "type": "array",
            "items": {"type": "object", "properties": {
                "name": {"type": "string"},
                "arguments": {"type": "object"},
            }, "required": ["name", "arguments"]},
        },
        "final_answer": {"type": "string"},
    },
    "required": ["thought", "tool_calls"],
}

NATIVE_TOOLS_SENTENCE = TOOLS_VIA_API  # the one sentence of the system prompt that is not true here
LISTED_TOOLS_SENTENCE = ("Each tool's name, inputs and outputs are listed under \"# Tools\" below; "
                         "call them through the `tool_calls` field of your structured output.")
RETRY_NOTE = ("<harness_note>\nYour previous attempt returned no tool calls after trying to call "
              "tools directly. Call tools only by listing them in \"tool_calls\" of your "
              "structured output. If the task is truly finished, return an empty \"tool_calls\" "
              "and a \"final_answer\".\n</harness_note>")
INVALID_NOTE = ("<harness_note>\nYour previous reply carried no usable structured output. Return "
                "your next step as structured output.\n</harness_note>")
NEXT_STEP = "Return your next step as structured output."
# the step the model would take on the same model once more, then on the other one
FALLBACKS = {"claude-opus-5-5": "claude-sonnet-5-5", "claude-sonnet-5-5": "claude-opus-5-5",
             "claude-haiku-5-5": "claude-sonnet-5-5", "claude-fable-5-1": "claude-opus-5-5"}
ARG_PREVIEW = 200

PROTOCOL = """# Tool calling protocol
You act through structured output with these fields:
- "thought": one or two sentences saying what you are about to do and why. It is a progress note for the log, not a transcript of your reasoning.
- "tool_calls": the tool calls to execute now, each {{"name": <tool name>, "arguments": {{...}}}}. Independent read-only calls may be issued together in one step.
- "final_answer": when the task is done, return an empty "tool_calls" list and put your final summary here.
The conversation so far is the transcript in the user message: your earlier steps appear in <assistant> blocks and each <tool_result> belongs to the <tool_call> with the same id.
The tools below are executed by the harness, not by this session: the only tool you can call directly here is the structured-output one. Calling read_file, bash, update_plan or any other tool below directly fails with "No such tool available" — that does not mean the tool is unavailable; list the call in "tool_calls" instead and its result will appear in the next transcript.

# Tools
{tools}"""


def _tool_docs(tools: list[Tool]) -> str:
    return "\n\n".join(f"## {t.name}\n{t.description}\nInput schema: {json.dumps(t.input_schema)}"
                       for t in tools)


def render_turn(t: Turn, results_only: bool = False) -> str:
    """results_only: the session already holds the step itself, so calls are only named."""
    a = t.assistant
    lines = [f'<turn n="{t.index}">']
    if results_only:
        for c in a.tool_calls:
            args = "{}" if c.parse_error else json.dumps(c.arguments, ensure_ascii=False)
            if len(args) > ARG_PREVIEW:
                args = args[:ARG_PREVIEW] + "…"
            lines.append(f'<your_call id="{c.id}" name="{c.name}">{args}</your_call>')
    else:
        lines.append("<assistant>")
        if a.text:
            lines.append(f"<thought>\n{a.text}\n</thought>")
        for c in a.tool_calls:
            args = "{}" if c.parse_error else json.dumps(c.arguments, ensure_ascii=False)
            lines.append(f'<tool_call id="{c.id}" name="{c.name}">{args}</tool_call>')
        lines.append("</assistant>")
    for o in t.observations:
        status = "error" if o.is_error else "ok"
        lines.append(f'<tool_result id="{o.call_id}" name="{o.name}" status="{status}">\n'
                     f"{o.content}\n</tool_result>")
    lines += [f"<harness_note>\n{n}\n</harness_note>" for n in t.notes]
    lines.append("</turn>")
    return "\n".join(lines)


def _segments(history: History) -> list[str]:
    """The transcript's stable pieces: the head, then one per turn."""
    head = f"<task>\n{history.task}\n</task>"
    if history.summary:
        head += "\n\n" + history.summary.wrapped
    return [head] + [render_turn(t) for t in history.turns]


def _tail(history: History) -> list[str]:
    latest = history.latest_reminder()
    return ([latest] if latest else []) + [NEXT_STEP]


def render_transcript(history: History) -> str:
    return "\n\n".join(_segments(history) + _tail(history))


def classify_error(message: str, status: Any = None) -> str:
    """context_overflow | usage_limit | flagged | transient | fatal, from a failed call's text."""
    m = message.lower()
    if is_context_error(m):
        return "context_overflow"
    if any(k in m for k in ("usage limit", "hit your limit", "limit reached", "out of extra usage")):
        return "usage_limit"
    if "legal/aup" in m or "safeguards flagged" in m or "usage policy" in m:
        return "flagged"
    if isinstance(status, int) and not isinstance(status, bool) and retryable_status(status):
        return "transient"
    if any(k in m for k in ("overloaded", "rate limit", "internal server error", "bad gateway",
                            "service unavailable", "gateway timeout", "connection error",
                            "econnreset", "etimedout", "socket hang up", "fetch failed",
                            "can't reach the api", "enotfound", "econnrefused", "eai_again",
                            "check your internet", "network is unreachable")):
        return "transient"
    return "fatal"


class ClaudeCodeProvider(Provider):
    """Uses the logged-in Claude subscription through `claude -p`."""

    paper_equivalent = False  # structured output instead of native tools; no sampling control
    cost_basis = "subscription_api_equivalent"

    def __init__(self, mc: ModelConfig, binary: str | None = None):
        self.mc = mc
        self.model = ALIASES.get(mc.model, mc.model)
        self.binary = binary or mc.extra.get("claude_binary") or shutil.which("claude") or str(
            Path.home() / ".local/bin/claude")
        if not Path(self.binary).exists():
            raise ProviderError("fatal", f"claude CLI not found at {self.binary}")
        self.price = lookup(self.model, mc.price_input, mc.price_output)
        self.explicit_price = mc.price_input is not None and mc.price_output is not None
        self._dir = Path(tempfile.mkdtemp(prefix="lintel-claude-code-"))
        (self._dir / "mcp.json").write_text('{"mcpServers": {}}')
        self._ids = itertools.count(1)
        self.calls = 0
        self.native_retries = 0
        self.sessions = bool(mc.extra.get("sessions", False))
        fb = mc.extra.get("fallback_model")
        if fb == "auto":
            fb = FALLBACKS.get(self.model)
        self.fallback = ALIASES.get(fb, fb) if fb else None
        self._sid: str | None = None  # the live session and the segment digests it holds
        self._sent: list[str] = []
        self._seen: dict[str, Any] = {}  # that session's cumulative counters after the last call
        self.session_starts = 0
        if self.sessions:
            atexit.register(self.close)  # a run that never finishes must not leave its session

    def _session_files(self, sid: str) -> list[Path]:
        home = Path(os.environ.get("CLAUDE_CONFIG_DIR") or Path.home() / ".claude")
        return list((home / "projects").glob(f"*/{sid}.jsonl"))

    def _drop_session(self) -> None:
        sid, self._sid, self._sent, self._seen = self._sid, None, [], {}
        if not sid:
            return
        for f in self._session_files(sid):
            try:
                f.unlink()
                f.parent.rmdir()  # only when that left the project folder empty
            except OSError:
                pass

    def close(self) -> None:
        self._drop_session()

    def _per_call(self, data: dict, resumed: bool) -> dict:
        """A resumed session reports modelUsage and total cost summed over the whole session."""
        seen = self._seen if resumed else {}
        mu = data.get("modelUsage") if isinstance(data.get("modelUsage"), dict) else {}
        cost = self._claude_total(data)
        self._seen = {"mu": copy.deepcopy(mu), "cost": cost}
        if not seen:
            return data
        out = dict(data)
        if cost is not None and seen.get("cost") is not None:
            out["total_cost_usd"] = max(0.0, cost - seen["cost"])
        fresh = {}
        for name, info in mu.items():
            old = (seen.get("mu") or {}).get(name)
            if not isinstance(info, dict) or not isinstance(old, dict):
                fresh[name] = info
                continue
            d = dict(info)
            for k in self.PER_MODEL:
                a, b = info.get(k), old.get(k)
                if isinstance(a, int) and isinstance(b, int) and not isinstance(a, bool):
                    d[k] = max(0, a - b)
            if any(d.get(k) for k in self.PER_MODEL):
                fresh[name] = d
        out["modelUsage"] = fresh or mu
        return out

    def _run(self, prompt: str, system: str, schema: dict | None, max_turns: int,
             max_tokens: int, model: str | None = None,
             session: tuple[str, str] | None = None, attachments: list[dict] | None = None) -> dict:
        model = model or self.model
        keep = (["--no-session-persistence"] if session is None else
                ["--session-id" if session[0] == "new" else "--resume", session[1]])
        args = [self.binary, "-p", "--output-format", "json", "--model", model,
                "--system-prompt", system, "--tools", "", *keep,
                "--strict-mcp-config", "--mcp-config", str(self._dir / "mcp.json"),
                "--disable-slash-commands", "--setting-sources", "", "--max-turns",
                str(max_turns)]
        if schema is not None:
            args += ["--json-schema", json.dumps(schema)]
        if self.mc.effort:
            args += ["--effort", self.mc.effort]
        stream = bool(attachments or os.environ.get("LINTEL_WORKSPACE_WORKER") == "1")
        if stream:
            args[args.index("--output-format") + 1] = "stream-json"
            args.append("--verbose")
        if attachments:
            from ..media import image_blocks

            args += ["--input-format", "stream-json"]
            prompt = json.dumps({"type": "user", "message": {"role": "user", "content": [
                {"type": "text", "text": prompt}, *image_blocks(attachments)]}}) + "\n"
        env = {k: v for k, v in os.environ.items() if k != "ANTHROPIC_API_KEY"}
        env["CLAUDE_CODE_MAX_OUTPUT_TOKENS"] = str(max_tokens)
        timeout = 1800.0
        if self.deadline is not None:
            timeout = max(1.0, min(timeout, self.deadline - time.monotonic()))
        try:
            r = subprocess.run(args, input=prompt, capture_output=True, text=True,
                               cwd=self._dir, env=env, timeout=timeout, check=False)
        except subprocess.TimeoutExpired as e:
            raise ProviderError("fatal", f"claude -p timed out after {timeout:.0f}s",
                                incomplete=True) from e
        self.calls += 1
        log_dir = os.environ.get("LINTEL_CLAUDE_CODE_LOG")
        if log_dir:
            p = Path(log_dir)
            p.mkdir(parents=True, exist_ok=True)
            (p / f"{os.getpid()}-{id(self)}-{self.calls:04d}.json").write_text(json.dumps(
                {"argv": args[:3] + args[5:], "stdout": r.stdout, "stderr": r.stderr[-4000:]}))
        try:
            if stream:
                records = [json.loads(line) for line in r.stdout.splitlines() if line.strip()]
                data = next((x for x in reversed(records)
                             if isinstance(x, dict) and x.get("type") == "result"), None)
                if data is None and len(records) == 1 and isinstance(records[0], dict):
                    data = records[0] if "type" not in records[0] else None
            else:
                data = json.loads(r.stdout)
            if not isinstance(data, dict):
                raise json.JSONDecodeError("not a JSON object", r.stdout, 0)
            self.quota_reset = None
            for record in (records if stream else [data]):
                if isinstance(record, dict):
                    info = record.get("rate_limit_info") or {}
                    if isinstance(info, dict) and isinstance(info.get("resetsAt"), (float, int)):
                        self.quota_reset = info["resetsAt"]
            if session is not None:
                data = self._per_call(data, session[0] == "resume")
            if not self._account(data, model, self._price_for)[1]:
                self.lost_charges = True  # a reply whose cost cannot be fully read
        except json.JSONDecodeError as e:
            msg = (r.stderr or r.stdout).strip()[:1000]
            # unreadable output carries no usage, yet the call may have been billed
            raise ProviderError(classify_error(msg), f"claude -p failed (exit {r.returncode}): "
                                f"{msg}", incomplete=True) from e
        if data.get("is_error") and data.get("subtype") != "error_max_turns":
            msg = str(data.get("result") or data.get("subtype"))[:1000]
            raise ProviderError(classify_error(msg, data.get("api_error_status")),
                                f"claude -p error: {msg}",
                                usage=self._usage(data, model, self._price_for))
        return data

    @staticmethod
    def _valid(out: Any, failed: bool) -> bool:
        # shape plus usable content; a malformed single call is reported back as a parse error
        if not (isinstance(out, dict) and isinstance(out.get("tool_calls", []), list)
                and isinstance(out.get("thought", ""), str)
                and isinstance(out.get("final_answer", ""), str)):
            return False
        if failed and any(k not in out for k in RESPONSE_SCHEMA["required"]):
            return False  # a failed stop must at least carry every required field
        acts = bool(out.get("tool_calls")) or bool(out.get("final_answer", "").strip())
        # after a failed (max-turns) stop only a real step counts; {} is not a finished answer
        return acts or (not failed and bool(out.get("thought", "").strip()))

    @staticmethod
    def _counts(u: Any, keys: tuple[str, str, str, str],
                output_optional: bool = False) -> Usage | None:
        """(input, output, cache read, cache write) when every counter is usable."""
        if not isinstance(u, dict):
            return None
        vals = [token_count(u.get(keys[0])), token_count(u.get(keys[1]), output_optional),
                token_count(u.get(keys[2]), optional=True),
                token_count(u.get(keys[3]), optional=True)]
        if any(v is None for v in vals):
            return None
        cc = u.get("cache_creation")
        w1 = token_count(cc.get("ephemeral_1h_input_tokens") if isinstance(cc, dict) else None,
                         optional=True)
        if w1 is None or w1 > vals[3]:
            return None
        return Usage(*vals, cache_write_1h=w1)

    AGG = ("input_tokens", "output_tokens", "cache_read_input_tokens",
           "cache_creation_input_tokens")
    PER_MODEL = ("inputTokens", "outputTokens", "cacheReadInputTokens",
                 "cacheCreationInputTokens")

    @classmethod
    def _usage(cls, data: dict, requested: str | None = None,
               price_for: Any = None) -> Usage:
        return cls._account(data, requested, price_for)[0]

    @staticmethod
    def _floor(u: Usage, limit: int) -> list[Usage]:
        """Pack an aggregate into requests of at most `limit` prompt tokens (the lower tier)."""
        pieces = [Usage(output_tokens=u.output_tokens, model=u.model)]  # output sets no tier
        w1_left = u.cache_write_1h
        for f in ("input_tokens", "cache_read", "cache_write"):
            left = getattr(u, f)
            while left:
                room = limit - pieces[-1].prompt_tokens
                if room <= 0:
                    pieces.append(Usage(model=u.model))
                    continue
                take = min(room, left)
                setattr(pieces[-1], f, getattr(pieces[-1], f) + take)
                if f == "cache_write":  # 1-hour writes go first, keeping the split exact
                    w1 = min(take, w1_left)
                    pieces[-1].cache_write_1h += w1
                    w1_left -= w1
                left -= take
        return [x for x in pieces if x.requests()]

    @staticmethod
    def _claude_total(data: dict) -> float | None:
        v = data.get("total_cost_usd")
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) \
                or v < 0:
            return None
        return float(v)

    @classmethod
    def _account(cls, data: dict, requested: str | None = None,
                 price_for: Any = None) -> tuple[Usage, bool]:
        """The reply's usage and whether its cost is exact; when not, it is a lower bound."""
        def price(model: str | None) -> Any:
            return price_for(model) if price_for else lookup(model or requested or "")

        fields = ("input_tokens", "output_tokens", "cache_read", "cache_write")
        total = cls._counts(data.get("usage"), cls.AGG)
        ok = total is not None
        if total is None:  # keep only the counters that can be read; the cost stays open
            u = data.get("usage") if isinstance(data.get("usage"), dict) else {}
            total = Usage(*(token_count(u.get(k), optional=True) or 0 for k in cls.AGG))
        # bound to this attempt now, so a later retry's model never reprices it
        total.model = cls._served_by(data, None) or requested
        mu = data.get("modelUsage")
        if isinstance(mu, dict) and len(mu) > 1:
            return cls._multi(mu, total, ok, price)
        limit = getattr(price(total.model), "long_threshold", None)
        if limit is None or total.prompt_tokens <= limit or data.get("num_turns") == 1:
            return total, ok  # the tier cannot differ from what the aggregate prices at
        floored = cls._floor(total, limit)
        its = [cls._counts(i, cls.AGG, output_optional=True)
               for i in (data.get("usage") or {}).get("iterations") or []]
        if its and all(p is not None for p in its):
            sums = {f: sum(getattr(p, f) for p in its) for f in fields}
            if len(its) > 1 and all(sums[f] == getattr(total, f) for f in fields) and sum(
                    p.cache_write_1h for p in its) == total.cache_write_1h:  # TTL split too
                for p in its:
                    p.model = total.model
                total.parts = its  # a full, consistent per-request breakdown
                return total, ok
            rest = total.prompt_tokens - sum(p.prompt_tokens for p in its)
            if all(sums[f] <= getattr(total, f) for f in fields) and rest <= limit \
                    and max(p.prompt_tokens for p in its) <= limit:
                total.parts = floored  # listed and unlisted requests are all under the tier
                return total, ok
        claude = cls._claude_total(data)
        pr = price(total.model)
        if claude is not None and pr is not None:
            lower = sum(pr.cost(p.input_tokens, p.output_tokens, p.cache_read, p.cache_write,
                                p.cache_write_1h) for p in floored)
            if abs(claude - lower) <= max(1e-9, 1e-6 * claude):
                total.parts = floored  # Claude Code priced every request at the lower tier too
                return total, ok
        total.parts = floored
        return total, False

    @classmethod
    def _multi(cls, mu: dict, total: Usage, ok: bool, price: Any) -> tuple[Usage, bool]:
        """A reply served by several models: exact per model, or a per-category lower bound."""
        fields = ("input_tokens", "output_tokens", "cache_read", "cache_write")
        claimed = [cls._counts(info, cls.PER_MODEL) for info in mu.values()]
        names = [(info.get("canonicalModel") if isinstance(info, dict) else None) or name
                 for name, info in mu.items()]
        consistent = all(c is not None for c in claimed) and all(
            sum(getattr(c, f) for c in claimed) == getattr(total, f) for f in fields)
        if consistent and not total.cache_write_1h:  # per-model 1-hour shares are not reported
            parts, exact = [], ok
            for model, c in zip(names, claimed, strict=True):
                c.model = model
                limit = getattr(price(model), "long_threshold", None)
                if limit is not None and c.prompt_tokens > limit:
                    parts.extend(cls._floor(c, limit))  # summed requests: tier unknown
                    exact = False
                else:
                    parts.append(c)
            total.parts = parts
            return total, exact
        # who served which token is unknown: each category at the lowest listed rate, and an
        # unpriced model among them means no positive minimum can be proven
        prices = [price(m) for m in names]
        if any(pr is None for pr in prices):
            floor_rate = Price(0.0, 0.0, 0.0, 0.0, 0.0)
        else:
            mins = [min(r[k] for r in (pr.rates() for pr in prices)) for k in range(5)]
            floor_rate = Price(*mins)
        total.parts = [Usage(total.input_tokens, total.output_tokens, total.cache_read,
                             total.cache_write, model=total.model,
                             cache_write_1h=total.cache_write_1h, price=floor_rate)]
        return total, False

    @classmethod
    def _largest_request(cls, data: dict) -> int | None:
        its = [cls._counts(i, cls.AGG, output_optional=True)
               for i in (data.get("usage") or {}).get("iterations") or []]
        sizes = [u.prompt_tokens for u in its if u is not None]
        return max(sizes) if sizes and len(sizes) == len(its) else None

    @staticmethod
    def _served_by(data: dict, default: str) -> str:
        mu = data.get("modelUsage") or {}
        if len(mu) == 1:
            name, info = next(iter(mu.items()))
            return info.get("canonicalModel") or name
        return default

    def _prompt(self, history: History, nudge: str | None
                ) -> tuple[str, tuple[str, str] | None, list[str]]:
        """(what to send, the session to send it in, the digests that session will then hold)."""
        if not self.sessions:
            return render_transcript(history) + (f"\n\n{nudge}" if nudge else ""), None, []
        keys = [hashlib.sha256(x.encode()).hexdigest() for x in _segments(history)]
        held = len(self._sent)
        if self._sid and held and keys[:held] == self._sent:
            new = [render_turn(t, results_only=True) for t in history.turns[held - 1:]]
            return ("\n\n".join(new + ([nudge] if nudge else _tail(history))),
                    ("resume", self._sid), keys)
        self._drop_session()  # history was edited (or nothing sent yet): start from the full text
        self.session_starts += 1
        return (render_transcript(history) + (f"\n\n{nudge}" if nudge else ""),
                ("new", str(uuid.uuid4())), keys)

    def _guarded(self, fn: Any, usage: Usage) -> None:
        try:
            fn()
        except LimitReached as e:
            e.usage, e.in_flight = usage, False  # earlier tries are known and billed
            raise

    def complete(self, history: History, tools: list[Tool], max_tokens: int) -> ModelResponse:
        system = (history.system.replace(NATIVE_TOOLS_SENTENCE, LISTED_TOOLS_SENTENCE)
                  + "\n\n" + PROTOCOL.format(tools=_tool_docs(tools)))
        usage = Usage()
        out = data = None
        retries: list[str] = []
        model, nudge = self.model, None
        ladder = [self.model] + ([self.fallback] if self.fallback else [])
        asked = flagged = transient = 0
        while asked < 3:
            if asked or retries:
                self._guarded(lambda: self.check_stop(usage), usage)  # counting the tries so far
            prompt, session, keys = self._prompt(history, nudge)
            try:
                media = history.attachments if not session or session[0] == "new" else []
                if media:
                    data = self._run(prompt, system, RESPONSE_SCHEMA, 6, max_tokens, model, session,
                                     attachments=media)
                else:
                    data = self._run(prompt, system, RESPONSE_SCHEMA, 6, max_tokens, model, session)
            except ProviderError as e:
                usage.add(e.usage or Usage())
                self._drop_session()  # a failed call leaves the session in an unknown state
                nudge = None
                if e.kind == "flagged" and flagged < len(ladder):
                    model = ladder[flagged]
                    flagged += 1
                    retries.append(f"safety filter flagged the step; retried on {model}")
                    continue
                if e.kind == "transient" and transient < RETRIES:
                    transient += 1
                    retries.append(f"transient error, retry {transient}: {str(e)[:160]}")
                    self._guarded(lambda n=transient: self.retry_wait(n), usage)
                    continue
                e.usage = usage  # every attempt so far was billed
                raise
            if session is not None:
                self._sid, self._sent = session[1], keys
            asked += 1
            usage.add(self._usage(data, model, self._price_for))
            out = data.get("structured_output")
            if not self._valid(out, bool(data.get("is_error"))):
                out = None
                if self._usage(data, model, self._price_for).output_tokens >= max_tokens:
                    # the reply was cut at the output limit; asking again would only repeat it
                    self._drop_session()  # the cut reply must not stay in the session
                    return ModelResponse(
                        message=AssistantMessage(text=str(data.get("result") or "")),
                        usage=usage, stop_reason="max_tokens",
                        raw_stop_reason=data.get("subtype"), request_id=data.get("session_id"),
                        model=self._served_by(data, model),
                        prompt_tokens=self._largest_request(data), retries=retries)
                retries.append(f"no usable structured output ({data.get('subtype')}); asked again")
                nudge = INVALID_NOTE if self.sessions else None
                continue  # no usable structured output (incl. a max-turns stop): ask again
            # more than one round inside `claude -p` means it tried to call harness tools natively
            native_attempt = (data.get("num_turns") or 0) > 2 and not out.get("tool_calls")
            if not native_attempt or asked == 3:
                break
            self.native_retries += 1
            retries.append("tried to call tools natively; asked again")
            nudge = RETRY_NOTE
        if not isinstance(out, dict):
            self._drop_session()
            raise ProviderError("fatal", "claude -p returned no structured output", usage=usage)
        calls = []
        for raw in out.get("tool_calls") or []:
            cid = f"call_{next(self._ids)}"
            name = str(raw.get("name", "")) if isinstance(raw, dict) else ""
            args = raw.get("arguments") if isinstance(raw, dict) else None
            if isinstance(args, dict):
                calls.append(ToolCall(cid, name, args))
            else:
                calls.append(ToolCall(cid, name, {}, parse_error="arguments is not an object",
                                      raw_arguments=json.dumps(args)))
        thought = str(out.get("thought") or "")
        final = str(out.get("final_answer") or "")
        text = thought if calls else (final or thought)
        return ModelResponse(
            message=AssistantMessage(text=text, tool_calls=calls, reasoning=thought),
            usage=usage, stop_reason="tool_use" if calls else "end_turn",
            raw_stop_reason=data.get("terminal_reason"), request_id=data.get("session_id"),
            model=self._served_by(data, model), prompt_tokens=self._largest_request(data),
            retries=retries)

    def summarize(self, prompt: str, max_tokens: int) -> tuple[str, Usage]:
        self.summary_model = None
        data = self._run(prompt, "You write concise, faithful summaries and answer in text only.",
                         None, 1, max_tokens)
        self.summary_model = self._served_by(data, self.model)
        return str(data.get("result") or ""), self._usage(data, self.model, self._price_for)

    def describe(self) -> str:
        mode = "one cached session per run" if self.sessions else "stateless calls"
        return (f"ClaudeCodeProvider({self.model} via claude -p, subscription, {mode}; not "
                "paper-equivalent: structured output, no sampling control)")
