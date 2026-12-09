from __future__ import annotations

import json
import contextlib
import urllib.parse
from typing import Any

import openai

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

OPENAI_URL = "https://api.openai.com/v1"  # said outright, so OPENAI_BASE_URL cannot move the key
OPENROUTER_URL = "https://openrouter.ai/api/v1"
STOP_MAP = {"stop": "end_turn", "tool_calls": "tool_use", "function_call": "tool_use",
            "length": "max_tokens", "content_filter": "refusal"}


def _is_openrouter(url: str) -> bool:
    parts = urllib.parse.urlsplit(url)
    host = (parts.hostname or "").lower()
    return parts.scheme == "https" and (host == "openrouter.ai" or host.endswith(".openrouter.ai"))


def _key_name(mc: ModelConfig) -> str | None:
    """Each endpoint gets only its own key; another service's key is never sent to it."""
    if mc.api_key_env:
        return mc.api_key_env
    if mc.base_url is None:
        return "OPENAI_API_KEY"
    if _is_openrouter(mc.base_url):
        return "OPENROUTER_API_KEY"
    return None  # local or custom server: pass --api-key-env if it needs a key


def _api_key(mc: ModelConfig) -> str:
    name = _key_name(mc)
    check_endpoint(mc.base_url or OPENAI_URL, name)
    return named_key(name) if name else "EMPTY"


class OpenAICompatProvider(Provider):
    """Chat Completions endpoints: OpenAI, OpenRouter, vLLM/SGLang/Ollama servers."""

    def __init__(self, mc: ModelConfig, client: openai.OpenAI | None = None):
        self.mc = mc
        self.model = mc.model
        self.client = client or openai.OpenAI(base_url=mc.base_url or OPENAI_URL,
                                              api_key=_api_key(mc),
                                              max_retries=0, timeout=900.0)  # retries are ours
        with contextlib.suppress(AttributeError, TypeError):
            self.client = self.client.with_options(max_retries=0)  # a supplied client too
        # api.openai.com reasoning models take max_completion_tokens and no sampling params
        self.native_openai = mc.base_url is None
        self.price = lookup(mc.model, mc.price_input, mc.price_output)
        self.explicit_price = mc.price_input is not None and mc.price_output is not None

    def render(self, history: History) -> list[dict]:
        msgs: list[dict[str, Any]] = [{"role": "system", "content": history.system},
                                      {"role": "user", "content": history.task}]
        if history.attachments:
            msgs[1]["content"] = [{"type": "text", "text": history.task}] + [
                {"type": "image_url", "image_url": {
                    "url": f"data:{a['media_type']};base64,{a['data']}"}}
                for a in history.attachments]
        if history.summary:
            msgs.append({"role": "user", "content": history.summary.wrapped})
        for t in history.turns:
            a = t.assistant
            am: dict[str, Any] = {"role": "assistant", "content": a.text or None}
            if a.tool_calls:
                am["tool_calls"] = [
                    {"id": c.id, "type": "function", "function": {
                        "name": c.name,
                        "arguments": "{}" if c.parse_error else json.dumps(c.arguments),
                    }} for c in a.tool_calls]
            elif not a.text:
                am["content"] = "(no output)"
            msgs.append(am)
            for o in t.observations:
                msgs.append({"role": "tool", "tool_call_id": o.call_id, "content": o.content})
            if t.notes:
                msgs.append({"role": "user", "content": "\n\n".join(t.notes)})
        latest = history.latest_reminder()
        if latest:
            if msgs[-1]["role"] == "user" and isinstance(msgs[-1]["content"], str):
                msgs[-1] = {**msgs[-1], "content": msgs[-1]["content"] + "\n\n" + latest}
            else:
                msgs.append({"role": "user", "content": latest})
        return msgs

    @staticmethod
    def tool_params(tools: list[Tool]) -> list[dict]:
        return [{"type": "function", "function": {"name": t.name, "description": t.description,
                                                  "parameters": t.input_schema}} for t in tools]

    def _params(self, max_tokens: int) -> dict[str, Any]:
        p: dict[str, Any] = {"model": self.model}
        if self.native_openai:
            p["max_completion_tokens"] = max_tokens
            if self.mc.effort:
                p["reasoning_effort"] = self.mc.effort
        else:
            p["max_tokens"] = max_tokens
            if self.mc.temperature is not None:
                p["temperature"] = self.mc.temperature
            if self.mc.top_p is not None:
                p["top_p"] = self.mc.top_p
        if self.mc.extra.get("extra_body"):
            p["extra_body"] = self.mc.extra["extra_body"]
        return p

    def _create(self, params: dict[str, Any]) -> Any:
        retries = 0
        while True:
            try:
                return self._create_once(params)
            except openai.BadRequestError as e:
                text = str(e)
                if is_context_error(text):
                    raise ProviderError("context_overflow", text) from e
                raise ProviderError("fatal", text, incomplete=self.lost_charges) from e
            except openai.APIStatusError as e:
                if retryable_status(e.status_code) and retries < RETRIES:
                    retries += 1
                    self.retry_wait(retries)
                    continue
                raise ProviderError("fatal", f"HTTP {e.status_code}: {e.message}",
                                    incomplete=self.lost_charges) from e
            except openai.APIConnectionError as e:
                if maybe_billed(e):
                    self.lost_charges = True  # processed and billed, then the connection dropped
                if retries < RETRIES:
                    retries += 1
                    self.retry_wait(retries)
                    continue
                raise ProviderError("fatal", f"connection error: {e}",
                                    incomplete=self.lost_charges) from e

    def _create_once(self, params: dict[str, Any]) -> Any:
        try:
            return self.bounded(self.sdk_client(self.client).chat.completions.create, **params)
        except LimitReached:
            with contextlib.suppress(Exception):
                self.client.close()  # ends the abandoned request; the run stops here anyway
            raise

    def _usage(self, resp: Any) -> Usage:
        u = getattr(resp, "usage", None)
        if u is None:
            if self.price is not None:
                self.lost_charges = True  # a priced reply that does not say what it cost
            return Usage()
        details = getattr(u, "prompt_tokens_details", None)
        prompt = token_count(getattr(u, "prompt_tokens", None))
        out = token_count(getattr(u, "completion_tokens", None))
        cached = token_count(getattr(details, "cached_tokens", None) if details else None,
                             optional=True)
        if prompt is None or out is None or cached is None or cached > prompt:
            if self.price is not None:
                self.lost_charges = True  # counters that cannot be trusted are not zeros
            prompt, out = prompt or 0, out or 0
            cached = min(cached or 0, prompt)
        return Usage(input_tokens=prompt - cached, output_tokens=out, cache_read=cached,
                     model=getattr(resp, "model", None))

    def complete(self, history: History, tools: list[Tool], max_tokens: int) -> ModelResponse:
        params = self._params(max_tokens)
        params["messages"] = self.render(history)
        params["tools"] = self.tool_params(tools)
        resp = self._create(params)
        if not resp.choices:
            raise ProviderError("fatal", "response had no choices", usage=self._usage(resp))
        choice = resp.choices[0]
        m = choice.message
        extra = getattr(m, "model_extra", None) or {}
        reasoning = extra.get("reasoning_content") or extra.get("reasoning") or ""
        calls = []
        for tc in m.tool_calls or []:
            raw = tc.function.arguments or "{}"
            try:
                args = json.loads(raw)
                if not isinstance(args, dict):
                    raise ValueError("arguments are not a JSON object")
                calls.append(ToolCall(tc.id, tc.function.name, args, raw_arguments=raw))
            except (ValueError, json.JSONDecodeError) as e:
                calls.append(ToolCall(tc.id, tc.function.name, {}, parse_error=str(e),
                                      raw_arguments=raw))
        finish = choice.finish_reason or "stop"
        stop = STOP_MAP.get(finish, "other")
        if calls and stop == "end_turn":
            stop = "tool_use"
        return ModelResponse(
            message=AssistantMessage(text=m.content or "", tool_calls=calls,
                                     reasoning=str(reasoning)),
            usage=self._usage(resp), stop_reason=stop, raw_stop_reason=finish,
            request_id=getattr(resp, "id", None), model=getattr(resp, "model", self.model))

    def summarize(self, prompt: str, max_tokens: int) -> tuple[str, Usage]:
        params = self._params(max_tokens)
        params["messages"] = [{"role": "user", "content": prompt}]
        self.summary_model = None
        resp = self._create(params)
        self.summary_model = getattr(resp, "model", None)
        text = (resp.choices[0].message.content or "") if resp.choices else ""
        return text, self._usage(resp)
