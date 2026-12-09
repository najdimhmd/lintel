from __future__ import annotations

import contextlib
import json
import os
import threading
from typing import Any

import anthropic

from ..config import LimitReached, ModelConfig
from ..messages import AssistantMessage, History, ToolCall
from ..tools.base import Tool
from .base import (
    RETRIES,
    ModelResponse,
    Provider,
    ProviderError,
    Usage,
    check_endpoint,
    is_context_error,
    maybe_billed,
    named_key,
    retryable_status,
    token_count,
)
from .pricing import lookup

_ENV_LOCK = threading.Lock()
HEADERS_ENV = "ANTHROPIC_CUSTOM_HEADERS"
ANTHROPIC_URL = "https://api.anthropic.com"  # said outright, so ANTHROPIC_BASE_URL cannot move it
CLEAR_AT_BETA = "mid-conversation-system-clear-at-2026-08-21"
FALLBACK_BETA = "server-side-fallback-2026-07-01"
# models that accept mid-conversation system messages (and so turn-scoped reminders)
CLEAR_AT_MODELS = ("claude-opus-5-5", "claude-opus-5", "claude-opus-4-8", "claude-fable-5-1",
                   "claude-fable-5", "claude-mythos-5-1", "claude-mythos-5", "claude-sonnet-5-5",
                   "claude-haiku-5-5")
FALLBACK_MODELS = ("claude-fable-5-1", "claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5")
NO_ADAPTIVE = ("claude-haiku-4-5", "claude-sonnet-4-5", "claude-opus-4-5", "claude-opus-4-1",
               "claude-opus-4-0", "claude-sonnet-4-0", "claude-3")
NO_EFFORT = ("claude-haiku-4-5", "claude-sonnet-4-5", "claude-opus-4-1", "claude-opus-4-0",
             "claude-sonnet-4-0", "claude-3")
STOP_MAP = {"end_turn": "end_turn", "stop_sequence": "end_turn", "tool_use": "tool_use",
            "max_tokens": "max_tokens", "refusal": "refusal",
            "model_context_window_exceeded": "context_overflow"}
THINKING_TYPES = ("thinking", "redacted_thinking")


def _is(model: str, names: tuple[str, ...]) -> bool:
    m = model.lower()
    return any(m == n or m.startswith(n + "-") or m.startswith(n + "@") for n in names)


def normalize_blocks(blocks: list[dict]) -> list[dict]:
    """Apply the echo rule for mid-output fallbacks: drop model-internal blocks before the last
    fallback marker."""
    idx = max((i for i, b in enumerate(blocks) if b.get("type") == "fallback"), default=-1)
    if idx < 0:
        return blocks
    kept = [b for b in blocks[:idx]
            if b.get("type") == "text" or b.get("type", "").endswith("_tool_result")]
    return kept + blocks[idx:]


def _without_headers(make: Any, custom: bool) -> Any:
    """Make a client; one for an endpoint of the user's own carries no header nobody named."""
    # the SDK reads ANTHROPIC_CUSTOM_HEADERS each time a client is made, a copy included
    with _ENV_LOCK:
        kept = os.environ.pop(HEADERS_ENV, None) if custom else None
        try:
            made = make()
        finally:
            if kept is not None:
                os.environ[HEADERS_ENV] = kept
    values = [ln.split(":", 1)[1].strip() for ln in (kept or "").split("\n") if ":" in ln]
    sent = [str(v) for v in getattr(made, "default_headers", {}).values()]
    if any(v and v in sent for v in values):
        raise ProviderError("fatal", f"{HEADERS_ENV} would be sent to an endpoint of your own; "
                            "unset it for this run")
    return made


class AnthropicProvider(Provider):
    def sdk_client(self, client: Any) -> Any:
        """The copy made for a deadline is a new client, so it is made the same guarded way."""
        return _without_headers(lambda: Provider.sdk_client(self, client), self._custom)

    def __init__(self, mc: ModelConfig, client: anthropic.Anthropic | None = None):
        self.mc = mc
        self.model = mc.model
        self._custom = client is None and bool(mc.base_url)  # our client, their endpoint
        kwargs: dict[str, Any] = {"max_retries": 0, "timeout": 900.0,  # retries are ours
                                  "base_url": mc.base_url or ANTHROPIC_URL}
        if client is None:
            check_endpoint(kwargs["base_url"], mc.api_key_env)
            if mc.api_key_env:
                kwargs["api_key"] = named_key(mc.api_key_env)
            elif mc.base_url:
                kwargs["api_key"] = "EMPTY"  # an endpoint of its own gets a key only by name
            self.client = _without_headers(lambda: anthropic.Anthropic(**kwargs), self._custom)
        else:
            self.client = client
            with contextlib.suppress(AttributeError, TypeError):
                self.client = self.client.with_options(max_retries=0)  # a supplied client too
        self.price = lookup(mc.model, mc.price_input, mc.price_output)
        self.explicit_price = mc.price_input is not None and mc.price_output is not None
        self.replays_reminders = _is(mc.model, CLEAR_AT_MODELS) and mc.extra.get("clear_at", True)
        self.fallbacks = mc.fallbacks and not mc.base_url and _is(mc.model, FALLBACK_MODELS)
        self.betas = [b for b, on in ((CLEAR_AT_BETA, self.replays_reminders),
                                      (FALLBACK_BETA, self.fallbacks)) if on]
        self.thinking_stripped_retries = 0
        self.last_request_id: str | None = None

    def _thinking(self) -> dict | None:
        if self.mc.thinking != "adaptive" or _is(self.model, NO_ADAPTIVE):
            return None
        return {"type": "adaptive", "display": self.mc.thinking_display}

    def _base_params(self, max_tokens: int) -> dict[str, Any]:
        p: dict[str, Any] = {"model": self.model, "max_tokens": max_tokens}
        thinking = self._thinking()
        if thinking:
            p["thinking"] = thinking
        if self.mc.effort and not _is(self.model, NO_EFFORT):
            p["output_config"] = {"effort": self.mc.effort}
        return p

    @staticmethod
    def _system_reminder(text: str) -> dict:
        return {"role": "system", "clear_at": "next_user_message", "content": text}

    @staticmethod
    def _assistant_content(msg: AssistantMessage) -> list[dict]:
        if msg.provider_blocks:
            return msg.provider_blocks
        blocks: list[dict] = []
        if msg.text:
            blocks.append({"type": "text", "text": msg.text})
        for c in msg.tool_calls:
            blocks.append({"type": "tool_use", "id": c.id, "name": c.name,
                           "input": c.arguments if c.parse_error is None else {}})
        return blocks or [{"type": "text", "text": "(no output)"}]

    def render(self, history: History) -> list[dict]:
        from ..media import image_blocks

        msgs: list[dict] = [{"role": "user", "content": [{"type": "text", "text": history.task}]}]
        msgs[0]["content"].extend(image_blocks(history.attachments))
        if history.summary:
            msgs.append({"role": "user",
                         "content": [{"type": "text", "text": history.summary.wrapped}]})
        elif self.replays_reminders and history.preamble_reminder and history.turns:
            msgs.append(self._system_reminder(history.preamble_reminder))
        for i, t in enumerate(history.turns):
            msgs.append({"role": "assistant", "content": self._assistant_content(t.assistant)})
            content: list[dict] = [
                {"type": "tool_result", "tool_use_id": o.call_id, "content": o.content,
                 "is_error": o.is_error} for o in t.observations]
            content += [{"type": "text", "text": n} for n in t.notes]
            if not content:
                content = [{"type": "text", "text": "(continue)"}]
            if i == history.cache_turn and i < len(history.turns) - 1:
                content[-1] = {**content[-1], "cache_control": {"type": "ephemeral"}}
            msgs.append({"role": "user", "content": content})
            if self.replays_reminders and t.reminder and i < len(history.turns) - 1:
                msgs.append(self._system_reminder(t.reminder))
        last_user = msgs[-1]["content"]
        last_user[-1] = {**last_user[-1], "cache_control": {"type": "ephemeral"}}
        latest = history.latest_reminder()
        if latest:
            if self.replays_reminders:
                msgs.append(self._system_reminder(latest))
            else:
                last_user.append({"type": "text", "text": latest})
        return msgs

    def tool_params(self, tools: list[Tool]) -> list[dict]:
        return [{**t.spec(), "eager_input_streaming": True} for t in tools]

    def _stream(self, params: dict[str, Any]) -> Any:
        if self.deadline is None:
            return self._stream_once(params, {})
        holder: dict[str, Any] = {}
        try:
            return self.bounded(self._stream_once, params, holder)
        except LimitReached:
            holder["cancelled"] = True  # a stream that opens after this closes itself at once
            stream = holder.get("stream")  # closing it ends the transfer and the billing
            if stream is not None:
                with contextlib.suppress(Exception):
                    stream.close()
            raise

    def _stream_once(self, params: dict[str, Any], holder: dict[str, Any]) -> Any:
        if holder.get("cancelled"):  # the caller already gave up; do not even send it
            raise LimitReached("deadline", "the run's deadline passed before the request")
        if self.betas:
            extra: dict[str, Any] = {"betas": self.betas}
            if self.fallbacks:
                extra["fallbacks"] = "default"
            ctx = self.sdk_client(self.client).beta.messages.stream(**params, **extra)
        else:
            ctx = self.sdk_client(self.client).messages.stream(**params)
        with ctx as stream:
            holder["stream"] = stream
            if holder.get("cancelled"):
                stream.close()
                raise LimitReached("deadline", "the run's deadline passed before the response")
            msg = stream.get_final_message()
            self.last_request_id = getattr(stream, "request_id", None)
            return msg

    def _call(self, params: dict[str, Any], history: History | None) -> Any:
        stripped = False
        json_retries = net_retries = 0
        while True:
            try:
                return self._stream(params)
            except ValueError as e:
                # the stream could not parse a streamed tool input at all; that reply was billed
                self.lost_charges = True
                json_retries += 1
                if json_retries > 2:
                    raise ProviderError("fatal", f"unparseable tool input from stream: {e}",
                                        incomplete=True) from e
                self.check_stop()
            except anthropic.RequestTooLargeError as e:
                raise ProviderError("context_overflow", str(e)) from e
            except anthropic.BadRequestError as e:
                text = str(e)
                if (history is not None and not stripped and "signature" in text
                        and "thinking" in text):
                    history.strip_thinking()
                    params["messages"] = self.render(history)
                    stripped = True
                    self.thinking_stripped_retries += 1
                    self.check_stop()
                    continue
                if is_context_error(text):
                    raise ProviderError("context_overflow", text) from e
                raise ProviderError("fatal", text) from e
            except anthropic.APIStatusError as e:
                if retryable_status(e.status_code) and net_retries < RETRIES:
                    net_retries += 1
                    self.retry_wait(net_retries)
                    continue
                raise ProviderError("fatal", f"HTTP {e.status_code}: {e.message}",
                                    incomplete=self.lost_charges) from e
            except anthropic.APIConnectionError as e:
                if maybe_billed(e):
                    self.lost_charges = True  # processed and billed, then the connection dropped
                if net_retries < RETRIES:
                    net_retries += 1
                    self.retry_wait(net_retries)
                    continue
                raise ProviderError("fatal", f"connection error: {e}",
                                    incomplete=self.lost_charges) from e

    def _usage(self, msg: Any) -> Usage:
        u = getattr(msg, "usage", None)
        vals = [token_count(getattr(u, "input_tokens", None)),
                token_count(getattr(u, "output_tokens", None)),
                token_count(getattr(u, "cache_read_input_tokens", None), optional=True),
                token_count(getattr(u, "cache_creation_input_tokens", None), optional=True)]
        if any(v is None for v in vals):
            self.lost_charges = True  # a counter that cannot be trusted is not a zero
        i, o, cr, cw = (v or 0 for v in vals)
        cc = getattr(u, "cache_creation", None)
        w1 = token_count(getattr(cc, "ephemeral_1h_input_tokens", None), optional=True)
        if w1 is None or w1 > cw:
            self.lost_charges, w1 = True, 0
        return Usage(input_tokens=i, output_tokens=o, cache_read=cr, cache_write=cw,
                     model=getattr(msg, "model", None), cache_write_1h=w1)

    def complete(self, history: History, tools: list[Tool], max_tokens: int) -> ModelResponse:
        params = self._base_params(max_tokens)
        params["system"] = [{"type": "text", "text": history.system,
                             "cache_control": {"type": "ephemeral"}}]
        params["tools"] = self.tool_params(tools)
        params["messages"] = self.render(history)
        msg = self._call(params, history)
        blocks = normalize_blocks([b.to_dict() for b in msg.content])
        text = "\n".join(b["text"] for b in blocks if b.get("type") == "text" and b.get("text"))
        reasoning = "\n".join(b.get("thinking", "") for b in blocks
                              if b.get("type") == "thinking" and b.get("thinking"))
        calls = []
        for b in blocks:
            if b.get("type") != "tool_use":
                continue
            inp = b.get("input")
            if isinstance(inp, dict):
                calls.append(ToolCall(b["id"], b["name"], inp))
            else:
                calls.append(ToolCall(b["id"], b["name"], {}, parse_error="input is not an object",
                                      raw_arguments=str(inp)))
        stop = msg.stop_reason or "end_turn"
        usage = self._usage(msg)
        visible = len(text) + sum(len(json.dumps(c.arguments)) for c in calls)
        thinking_tokens = max(0, usage.output_tokens - int(visible / 3.6))
        return ModelResponse(
            message=AssistantMessage(text=text, tool_calls=calls, reasoning=reasoning,
                                     provider_blocks=blocks, thinking_tokens=thinking_tokens),
            usage=usage, stop_reason=STOP_MAP.get(stop, "other"),
            raw_stop_reason=stop, request_id=self.last_request_id,
            model=getattr(msg, "model", self.model))

    def summarize(self, prompt: str, max_tokens: int) -> tuple[str, Usage]:
        params = self._base_params(max_tokens)
        params.pop("thinking", None)  # without thinking the cap bounds the summary itself
        params["messages"] = [{"role": "user", "content": prompt}]
        self.summary_model = None
        msg = self._call(params, None)
        self.summary_model = getattr(msg, "model", None)
        text = "\n".join(b.text for b in msg.content if getattr(b, "type", "") == "text")
        return text, self._usage(msg)
