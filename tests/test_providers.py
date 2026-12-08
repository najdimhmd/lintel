from __future__ import annotations

import json

import anthropic
import httpx2
import openai
import pytest

from lintel_harness.config import HarnessConfig, ModelConfig
from lintel_harness.messages import History, Observation, Turn
from lintel_harness.providers.anthropic_provider import AnthropicProvider, normalize_blocks
from lintel_harness.providers.base import ProviderError, Usage
from lintel_harness.providers.openai_provider import OpenAICompatProvider
from lintel_harness.tools import build_tools

TOOLS = build_tools(HarnessConfig())


def sse(blocks: list[dict], stop: str = "tool_use", usage: dict | None = None) -> bytes:
    u = {"input_tokens": 120, "output_tokens": 1, "cache_read_input_tokens": 30,
         "cache_creation_input_tokens": 10, **(usage or {})}
    ev = [("message_start", {"type": "message_start", "message": {
        "id": "msg_1", "type": "message", "role": "assistant", "model": "claude-opus-5-5",
        "content": [], "stop_reason": None, "stop_sequence": None, "usage": u}})]
    for i, b in enumerate(blocks):
        if b["type"] == "thinking":
            ev.append(("content_block_start", {"type": "content_block_start", "index": i,
                       "content_block": {"type": "thinking", "thinking": "", "signature": ""}}))
            ev.append(("content_block_delta", {"type": "content_block_delta", "index": i,
                       "delta": {"type": "thinking_delta", "thinking": b["thinking"]}}))
            ev.append(("content_block_delta", {"type": "content_block_delta", "index": i,
                       "delta": {"type": "signature_delta", "signature": b["signature"]}}))
        elif b["type"] == "text":
            ev.append(("content_block_start", {"type": "content_block_start", "index": i,
                       "content_block": {"type": "text", "text": ""}}))
            ev.append(("content_block_delta", {"type": "content_block_delta", "index": i,
                       "delta": {"type": "text_delta", "text": b["text"]}}))
        else:
            ev.append(("content_block_start", {"type": "content_block_start", "index": i,
                       "content_block": {"type": "tool_use", "id": b["id"], "name": b["name"],
                                         "input": {}}}))
            ev.append(("content_block_delta", {"type": "content_block_delta", "index": i,
                       "delta": {"type": "input_json_delta",
                                 "partial_json": json.dumps(b["input"])}}))
        ev.append(("content_block_stop", {"type": "content_block_stop", "index": i}))
    ev.append(("message_delta", {"type": "message_delta",
                                 "delta": {"stop_reason": stop, "stop_sequence": None},
                                 "usage": {"output_tokens": 42}}))
    ev.append(("message_stop", {"type": "message_stop"}))
    return "".join(f"event: {k}\ndata: {json.dumps(v)}\n\n" for k, v in ev).encode()


class Recorder:
    def __init__(self, responses):
        self.responses = list(responses)
        self.requests: list[dict] = []
        self.headers: list[dict] = []

    def __call__(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(json.loads(request.content))
        self.headers.append(dict(request.headers))
        status, body = self.responses.pop(0)
        ctype = "text/event-stream" if isinstance(body, bytes) else "application/json"
        content = body if isinstance(body, bytes) else json.dumps(body).encode()
        return httpx2.Response(status, content=content, headers={"content-type": ctype,
                                                                 "request-id": "req_test"})


def anthropic_provider(rec: Recorder, model: str = "claude-opus-5-5", **mc) -> AnthropicProvider:
    client = anthropic.Anthropic(api_key="test", max_retries=0,
                                 http_client=anthropic.DefaultHttpxClient(
                                     transport=httpx2.MockTransport(rec)))
    return AnthropicProvider(ModelConfig(model=model, **mc), client=client)


TOOL_TURN = [{"type": "thinking", "thinking": "Look first.", "signature": "sig-1"},
             {"type": "text", "text": "Reading the file."},
             {"type": "tool_use", "id": "toolu_1", "name": "read_file", "input": {"path": "a.py"}}]


def test_anthropic_first_request_and_parse():
    rec = Recorder([(200, sse(TOOL_TURN))])
    p = anthropic_provider(rec)
    h = History(system="SYS", task="Fix it")
    h.preamble_reminder = "<system-reminder>plan first</system-reminder>"
    r = p.complete(h, TOOLS, 16384)
    body, hdr = rec.requests[0], rec.headers[0]
    assert body["model"] == "claude-opus-5-5" and body["max_tokens"] == 16384 and body["stream"]
    assert body["system"] == [{"type": "text", "text": "SYS", "cache_control": {"type": "ephemeral"}}]
    assert body["thinking"] == {"type": "adaptive", "display": "summarized"}
    assert body["output_config"] == {"effort": "high"}
    assert body["fallbacks"] == "default"
    assert "temperature" not in body and "top_p" not in body
    betas = hdr["anthropic-beta"]
    assert "mid-conversation-system-clear-at-2026-08-21" in betas
    assert "server-side-fallback-2026-07-01" in betas
    assert [t["name"] for t in body["tools"]][:3] == ["read_file", "write_file", "edit_file"]
    assert all(t["eager_input_streaming"] is True for t in body["tools"])
    assert body["messages"] == [
        {"role": "user", "content": [{"type": "text", "text": "Fix it",
                                      "cache_control": {"type": "ephemeral"}}]},
        {"role": "system", "clear_at": "next_user_message",
         "content": "<system-reminder>plan first</system-reminder>"}]
    assert r.stop_reason == "tool_use" and r.request_id == "req_test"
    assert r.message.text == "Reading the file." and r.message.reasoning == "Look first."
    assert [(c.name, c.arguments) for c in r.message.tool_calls] == [("read_file", {"path": "a.py"})]
    assert r.message.provider_blocks[0] == {"type": "thinking", "thinking": "Look first.",
                                            "signature": "sig-1"}
    assert (r.usage.input_tokens, r.usage.cache_read, r.usage.cache_write,
            r.usage.output_tokens) == (120, 30, 10, 42)


def _history_with_turn(p: AnthropicProvider, rec: Recorder) -> History:
    h = History(system="SYS", task="Fix it")
    h.preamble_reminder = "R0"
    r = p.complete(h, TOOLS, 1000)
    t = Turn(1, h.new_event_id(), r.message)
    t.observations.append(Observation("toolu_1", "read_file", "file body", False, h.new_event_id()))
    t.notes.append("<system-reminder>stuck note</system-reminder>")
    h.turns.append(t)
    h.set_latest_reminder("R1")
    return h


def test_anthropic_replays_history_append_only():
    rec = Recorder([(200, sse(TOOL_TURN)), (200, sse([{"type": "text", "text": "Done."}],
                                                     stop="end_turn"))])
    p = anthropic_provider(rec)
    h = _history_with_turn(p, rec)
    r = p.complete(h, TOOLS, 1000)
    msgs = rec.requests[1]["messages"]
    assert [m["role"] for m in msgs] == ["user", "system", "assistant", "user", "system"]
    assert "cache_control" not in msgs[0]["content"][0]  # breakpoint moved to the newest turn
    assert msgs[1] == {"role": "system", "clear_at": "next_user_message", "content": "R0"}
    assert msgs[2]["content"] == TOOL_TURN  # thinking + text + tool_use replayed verbatim
    assert msgs[3]["content"] == [
        {"type": "tool_result", "tool_use_id": "toolu_1", "content": "file body", "is_error": False},
        {"type": "text", "text": "<system-reminder>stuck note</system-reminder>",
         "cache_control": {"type": "ephemeral"}}]
    assert msgs[4] == {"role": "system", "clear_at": "next_user_message", "content": "R1"}
    # the earlier request is a strict prefix of this one (append-only history)
    first = rec.requests[0]["messages"]
    assert first[0]["content"][0]["text"] == msgs[0]["content"][0]["text"] and first[1] == msgs[1]
    assert r.stop_reason == "end_turn" and r.message.text == "Done."


def test_anthropic_boundary_cache_breakpoint():
    rec = Recorder([(200, sse(TOOL_TURN))] * 3 + [(200, sse([{"type": "text", "text": "x"}],
                                                            stop="end_turn"))])
    p = anthropic_provider(rec)
    h = History(system="SYS", task="T")
    for i in range(3):
        r = p.complete(h, TOOLS, 100)
        t = Turn(i + 1, h.new_event_id(), r.message)
        t.observations.append(Observation("toolu_1", "read_file", f"body {i}", False,
                                          h.new_event_id()))
        h.turns.append(t)
    h.cache_turn = 0
    p.complete(h, TOOLS, 100)
    users = [m for m in rec.requests[-1]["messages"] if m["role"] == "user"]
    marked = [i for i, m in enumerate(users) if "cache_control" in m["content"][-1]]
    assert marked == [1, 3]  # boundary turn and the newest turn; system is the third breakpoint


def test_anthropic_strips_thinking_and_retries_on_signature_error():
    err = {"type": "error", "error": {"type": "invalid_request_error", "message":
           "messages.2.content.0: Invalid `signature` in `thinking` block. The block is bound "
           "to a different conversation."}}
    rec = Recorder([(200, sse(TOOL_TURN)), (400, err),
                    (200, sse([{"type": "text", "text": "ok"}], stop="end_turn"))])
    p = anthropic_provider(rec)
    h = _history_with_turn(p, rec)
    r = p.complete(h, TOOLS, 1000)
    assert r.message.text == "ok" and p.thinking_stripped_retries == 1
    assert rec.requests[1]["messages"][2]["content"][0]["type"] == "thinking"
    assert [b["type"] for b in rec.requests[2]["messages"][2]["content"]] == ["text", "tool_use"]


def test_anthropic_errors_map_to_provider_errors():
    too_long = {"type": "error", "error": {"type": "invalid_request_error",
                                           "message": "prompt is too long: 300000 tokens > 200000"}}
    p = anthropic_provider(Recorder([(400, too_long)]))
    with pytest.raises(ProviderError) as e:
        p.complete(History("S", "T"), TOOLS, 100)
    assert e.value.kind == "context_overflow"
    bad = {"type": "error", "error": {"type": "invalid_request_error", "message": "bad field"}}
    with pytest.raises(ProviderError) as e:
        anthropic_provider(Recorder([(400, bad)])).complete(History("S", "T"), TOOLS, 100)
    assert e.value.kind == "fatal"


def test_anthropic_older_model_inlines_reminder_without_betas():
    rec = Recorder([(200, sse([{"type": "text", "text": "hi"}], stop="end_turn"))])
    p = anthropic_provider(rec, model="claude-haiku-4-5")
    h = History(system="S", task="T")
    h.preamble_reminder = "R0"
    p.complete(h, TOOLS, 100)
    body, hdr = rec.requests[0], rec.headers[0]
    assert "anthropic-beta" not in hdr and "fallbacks" not in body
    assert "thinking" not in body and "output_config" not in body
    assert body["messages"] == [{"role": "user", "content": [
        {"type": "text", "text": "T", "cache_control": {"type": "ephemeral"}},
        {"type": "text", "text": "R0"}]}]


def test_anthropic_summarize_is_tool_free():
    rec = Recorder([(200, sse([{"type": "text", "text": "## Goal\nx"}], stop="end_turn"))])
    text, _ = anthropic_provider(rec).summarize("PROMPT", 4096)
    body = rec.requests[0]
    assert text == "## Goal\nx" and "tools" not in body and body["max_tokens"] == 4096
    assert "thinking" not in body  # the cap bounds the summary, not a thinking budget
    assert body["messages"] == [{"role": "user", "content": "PROMPT"}]


def test_normalize_blocks_after_fallback():
    blocks = [{"type": "thinking", "thinking": "", "signature": "a"},
              {"type": "text", "text": "partial"},
              {"type": "tool_use", "id": "t0", "name": "bash", "input": {}},
              {"type": "fallback", "from": {"model": "x"}, "to": {"model": "y"}},
              {"type": "tool_use", "id": "t1", "name": "bash", "input": {}}]
    assert [b["type"] for b in normalize_blocks(blocks)] == ["text", "fallback", "tool_use"]
    assert normalize_blocks(blocks[:3]) == blocks[:3]


# ---------- OpenAI-compatible

def completion(message: dict, finish: str = "tool_calls", cached: int = 0) -> dict:
    return {"id": "chatcmpl-1", "object": "chat.completion", "created": 1, "model": "m",
            "choices": [{"index": 0, "message": {"role": "assistant", **message},
                         "finish_reason": finish}],
            "usage": {"prompt_tokens": 200, "completion_tokens": 30, "total_tokens": 230,
                      "prompt_tokens_details": {"cached_tokens": cached}}}


def openai_provider(rec: Recorder, base_url: str | None = "http://sglang:30000/v1",
                    model: str = "nvidia/nemotron-3-120b") -> OpenAICompatProvider:
    client = openai.OpenAI(api_key="x", base_url=base_url or "https://api.openai.com/v1",
                           max_retries=0, http_client=openai.DefaultHttpxClient(
                               transport=httpx2.MockTransport(rec)))
    return OpenAICompatProvider(ModelConfig(provider="local", model=model, base_url=base_url),
                                client=client)


def test_openai_compat_request_and_parse():
    msg = {"content": "Let me look.", "reasoning_content": "thinking...", "tool_calls": [
        {"id": "call_1", "type": "function", "function": {"name": "read_file",
                                                          "arguments": '{"path": "a.py"}'}},
        {"id": "call_2", "type": "function", "function": {"name": "bash", "arguments": "{oops"}}]}
    rec = Recorder([(200, completion(msg, cached=50))])
    p = openai_provider(rec)
    assert p.price is not None and p.price.input == 0.08  # paper's OpenRouter rate
    h = History(system="SYS", task="Fix it")
    h.preamble_reminder = "R0"
    r = p.complete(h, TOOLS, 4096)
    body = rec.requests[0]
    assert body["max_tokens"] == 4096 and body["temperature"] == 0.0 and body["top_p"] == 0.95
    assert body["messages"] == [{"role": "system", "content": "SYS"},
                                {"role": "user", "content": "Fix it\n\nR0"}]
    assert body["tools"][0] == {"type": "function", "function": {
        "name": "read_file", "description": TOOLS[0].description,
        "parameters": TOOLS[0].input_schema}}
    a, b = r.message.tool_calls
    assert a.arguments == {"path": "a.py"} and a.parse_error is None
    assert b.parse_error and b.raw_arguments == "{oops"
    assert r.message.reasoning == "thinking..." and r.stop_reason == "tool_use"
    assert (r.usage.input_tokens, r.usage.cache_read, r.usage.output_tokens) == (150, 50, 30)


def test_openai_compat_history_rendering():
    msg = {"content": None, "tool_calls": [{"id": "call_1", "type": "function", "function": {
        "name": "read_file", "arguments": '{"path": "a.py"}'}}]}
    rec = Recorder([(200, completion(msg)), (200, completion({"content": "Done."}, "stop"))])
    p = openai_provider(rec)
    h = History(system="SYS", task="T")
    r = p.complete(h, TOOLS, 100)
    t = Turn(1, h.new_event_id(), r.message)
    t.observations.append(Observation("call_1", "read_file", "body", False, h.new_event_id()))
    t.notes.append("note")
    h.turns.append(t)
    h.set_latest_reminder("R1")
    r2 = p.complete(h, TOOLS, 100)
    msgs = rec.requests[1]["messages"]
    assert msgs[2] == {"role": "assistant", "content": None, "tool_calls": [
        {"id": "call_1", "type": "function",
         "function": {"name": "read_file", "arguments": '{"path": "a.py"}'}}]}
    assert msgs[3] == {"role": "tool", "tool_call_id": "call_1", "content": "body"}
    assert msgs[4] == {"role": "user", "content": "note\n\nR1"}
    assert r2.stop_reason == "end_turn" and r2.message.text == "Done."


def test_openai_native_uses_completion_tokens_param():
    rec = Recorder([(200, completion({"content": "hi"}, "stop"))])
    p = openai_provider(rec, base_url=None, model="gpt-5.5")
    p.complete(History("S", "T"), TOOLS, 500)
    body = rec.requests[0]
    assert body["max_completion_tokens"] == 500
    assert "max_tokens" not in body and "temperature" not in body


def test_openai_context_error():
    err = {"error": {"message": "This model's maximum context length is 32768 tokens",
                     "type": "invalid_request_error"}}
    with pytest.raises(ProviderError) as e:
        openai_provider(Recorder([(400, err)])).complete(History("S", "T"), TOOLS, 100)
    assert e.value.kind == "context_overflow"


def test_api_keys_only_go_to_their_own_endpoint(monkeypatch):
    from lintel_harness.providers.openai_provider import OPENROUTER_URL, _api_key

    monkeypatch.setenv("OPENAI_API_KEY", "sk-openai")
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    with pytest.raises(ProviderError, match="OPENROUTER_API_KEY is not set"):
        _api_key(ModelConfig(provider="openrouter", model="m", base_url=OPENROUTER_URL))
    assert _api_key(ModelConfig(provider="local", model="m", base_url="http://h:1/v1")) == "EMPTY"
    assert _api_key(ModelConfig(provider="openai", model="m")) == "sk-openai"
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-made-up")
    assert _api_key(ModelConfig(provider="openrouter", model="m", base_url=OPENROUTER_URL)) == \
        "sk-or-made-up"
    monkeypatch.setenv("MY_KEY", "sk-mine-made-up")
    assert _api_key(ModelConfig(provider="local", model="m", base_url="https://h:1/v1",
                                api_key_env="MY_KEY")) == "sk-mine-made-up"
    monkeypatch.delenv("OPENAI_API_KEY")
    with pytest.raises(ProviderError, match="OPENAI_API_KEY is not set"):
        _api_key(ModelConfig(provider="openai", model="m"))


def test_deadline_cuts_sdk_timeout_and_retries():
    import time

    class FakeClient:
        def with_options(self, **kw):
            self.kw = kw
            return self

    p = OpenAICompatProvider.__new__(OpenAICompatProvider)
    client = FakeClient()
    assert p.sdk_client(client) is client and not hasattr(client, "kw")
    p.deadline = time.monotonic() + 30
    p.sdk_client(client)
    assert client.kw["timeout"] <= 30  # SDK retries are off at construction; the harness owns them
    from lintel_harness.config import LimitReached

    p.deadline = time.monotonic() + 0.5  # a short deadline with time left is still usable
    p.sdk_client(client)
    assert 0 < client.kw["timeout"] <= 0.5
    p.deadline = time.monotonic() - 1
    with pytest.raises(LimitReached):
        p.sdk_client(client)
    p.deadline = time.monotonic() + 0.5
    t0 = time.monotonic()
    with pytest.raises(LimitReached):
        p.bounded(time.sleep, 5)  # a request that never finishes is abandoned at the deadline
    assert time.monotonic() - t0 < 2
    p.deadline = time.monotonic() + 5
    assert p.bounded(lambda x: x * 2, 21) == 42


def test_openrouter_key_needs_the_exact_origin(monkeypatch):
    from lintel_harness.providers.openai_provider import _api_key

    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-made-up")
    for url in ("https://openrouter.ai.example.test/v1", "https://evil.test/openrouter.ai/v1",
                "http://openrouter.ai/api/v1"):
        assert _api_key(ModelConfig(provider="local", model="m", base_url=url)) == "EMPTY"
    assert _api_key(ModelConfig(provider="openrouter", model="m",
                                base_url="https://openrouter.ai/api/v1")) == "sk-or-made-up"


def test_anthropic_stream_is_closed_at_the_deadline(monkeypatch):
    import time

    from lintel_harness.config import LimitReached

    p = anthropic_provider(Recorder([]))
    closed = []

    class Slow:
        def close(self):
            closed.append(True)

    def stalls(params, holder):
        holder["stream"] = Slow()
        time.sleep(5)

    monkeypatch.setattr(p, "_stream_once", stalls)
    p.deadline = time.monotonic() + 0.5
    t0 = time.monotonic()
    with pytest.raises(LimitReached):
        p._stream({})
    assert time.monotonic() - t0 < 2 and closed == [True]


def test_late_stream_and_abandoned_openai_request_are_cancelled(monkeypatch):
    import time

    from lintel_harness.config import LimitReached

    p = anthropic_provider(Recorder([]))

    class Stream:
        closed = False

        def close(self):
            Stream.closed = True

        def get_final_message(self):
            raise AssertionError("a cancelled stream must not be read")

    class Ctx:
        def __enter__(self):
            return Stream()

        def __exit__(self, *a):
            return False

    opened = []

    class Client:
        class messages:
            @staticmethod
            def stream(**kw):
                opened.append(True)
                return Ctx()

        def with_options(self, **kw):
            return self

    p.client, p.betas = Client(), []
    with pytest.raises(LimitReached):
        p._stream_once({}, {"cancelled": True})
    assert opened == [] and not Stream.closed  # never even sent

    o = OpenAICompatProvider.__new__(OpenAICompatProvider)
    closed = []

    class Slow:
        def with_options(self, **kw):
            return self

        def close(self):
            closed.append(True)

        class chat:
            class completions:
                @staticmethod
                def create(**kw):
                    time.sleep(5)

    o.client = Slow()
    o.deadline = time.monotonic() + 0.3
    with pytest.raises(LimitReached):
        o._create({})
    assert closed == [True]


def test_openai_reply_without_usage_or_choices_is_not_free():
    from types import SimpleNamespace as NS

    from lintel_harness.providers.pricing import Price

    o = OpenAICompatProvider.__new__(OpenAICompatProvider)
    o.price = Price(1.0, 1.0)
    assert o._usage(NS(usage=None)) == Usage() and o.lost_charges
    o2 = OpenAICompatProvider.__new__(OpenAICompatProvider)
    o2.price = Price(1.0, 1.0)
    o2._params = lambda max_tokens: {}
    o2.render = lambda h: []
    o2.tool_params = lambda t: []
    usage = NS(prompt_tokens=10, completion_tokens=5, prompt_tokens_details=None)
    o2._create = lambda params: NS(choices=[], usage=usage)
    with pytest.raises(ProviderError) as e:
        o2.complete(History("S", "T"), [], 100)
    assert e.value.usage.input_tokens == 10


def test_own_retries_ask_the_budget_and_keep_a_dropped_charge_open(monkeypatch):
    import openai

    from lintel_harness.config import LimitReached
    from lintel_harness.providers.pricing import Price

    monkeypatch.setattr("time.sleep", lambda s: None)
    o = OpenAICompatProvider.__new__(OpenAICompatProvider)
    o.price, o.deadline = Price(1.0, 1.0), None
    req = httpx2.Request("POST", "https://example.invalid/v1/chat/completions")
    attempts = []

    def flaky(params):
        attempts.append(1)
        if len(attempts) == 1:
            raise openai.APIConnectionError(request=req)  # read failed after sending
        return "ok"

    o._create_once = flaky
    assert o._create({}) == "ok" and o.lost_charges and len(attempts) == 2

    o2 = OpenAICompatProvider.__new__(OpenAICompatProvider)
    o2.price, o2.deadline = Price(1.0, 1.0), None
    o2.stop_check = lambda usage: LimitReached("suite_budget", "spent")
    sent = []

    def unavailable(params):
        sent.append(1)
        raise openai.APIStatusError("overloaded", response=httpx2.Response(529, request=req),
                                    body=None)

    o2._create_once = unavailable
    with pytest.raises(LimitReached):
        o2._create({})
    assert sent == [1] and not o2.lost_charges  # no retry once the budget said stop

    def refused(params):
        try:
            raise httpx2.ConnectError("refused")
        except httpx2.ConnectError as e:
            raise openai.APIConnectionError(request=req) from e

    o3 = OpenAICompatProvider.__new__(OpenAICompatProvider)
    o3.price, o3.deadline = Price(1.0, 1.0), None
    o3._create_once = refused
    with pytest.raises(ProviderError):
        o3._create({})
    assert not o3.lost_charges  # never connected, so nothing was billed


def test_merged_usage_keeps_each_requests_serving_model():
    from lintel_harness.providers.pricing import CLAUDE
    from lintel_harness.providers.scripted import ScriptedProvider

    p = ScriptedProvider([], price=CLAUDE["claude-sonnet-5-5"], model="claude-sonnet-5-5")
    u = Usage()
    u.add(Usage(1000, 0, model="claude-fable-5-1"))
    u.add(Usage(1000, 0, model="claude-sonnet-5-5"))
    assert abs(p.cost(u) - 0.012) < 1e-12


def test_one_price_without_the_other_is_rejected():
    from lintel_harness.config import ModelConfig

    with pytest.raises(ValueError, match="both"):
        ModelConfig(provider="anthropic", model="claude-opus-5-5", price_input=1.0)


def test_a_boundary_stop_is_not_an_open_cost_and_retries_recheck_after_waiting(monkeypatch):
    from lintel_harness.config import LimitReached
    from lintel_harness.providers.scripted import ScriptedProvider

    p = ScriptedProvider([])
    answers = iter([None, LimitReached("suite_budget", "spent during the wait")])
    p.stop_check = lambda usage: next(answers)
    monkeypatch.setattr("time.sleep", lambda s: None)
    with pytest.raises(LimitReached) as e:
        p.retry_wait(1)
    assert e.value.in_flight is False


def test_supplied_clients_get_their_sdk_retries_turned_off():
    import anthropic

    from lintel_harness.config import ModelConfig
    from lintel_harness.providers.anthropic_provider import AnthropicProvider

    client = anthropic.Anthropic(api_key="x", max_retries=5)
    p = AnthropicProvider(ModelConfig(provider="anthropic", model="claude-opus-5-5"), client=client)
    assert p.client.max_retries == 0


def test_a_serving_model_without_a_price_is_unknown_not_guessed():
    from lintel_harness.providers.pricing import CLAUDE
    from lintel_harness.providers.scripted import ScriptedProvider

    p = ScriptedProvider([], price=CLAUDE["claude-sonnet-5-5"], model="claude-sonnet-5-5")
    u = Usage()
    u.add(Usage(1000, 0, model="claude-sonnet-5-5"))
    u.add(Usage(1000, 0, model="mystery-model"))
    total, known = p.priced(u)
    assert not known and abs(total - 0.002) < 1e-12 and p.cost(u) is None
    assert p._price_for("claude-sonnet-5-5-20261101") is CLAUDE["claude-sonnet-5-5"]


def test_model_names_match_only_real_aliases():
    from lintel_harness.providers.base import same_model
    from lintel_harness.providers.pricing import lookup

    assert lookup("claude-sonnet-5-5-20261101") is not None
    assert lookup("claude-sonnet-5-5-latest") is not None
    assert lookup("claude-sonnet-5-5-pro") is None and lookup("claude-sonnet") is None
    assert same_model("claude-sonnet-5-5", "claude-sonnet-5-5-20261101")
    assert not same_model("claude-sonnet-5-5", "claude-sonnet-5-5-pro")


def test_never_connected_is_recognised_on_any_transport():
    from lintel_harness.providers.base import maybe_billed

    class ConnectTimeout(Exception):
        pass

    class ReadError(Exception):
        pass

    def wrapped(cause):
        try:
            raise cause
        except Exception as c:
            try:
                raise RuntimeError("sdk wrapper") from c
            except RuntimeError as e:
                return e

    assert not maybe_billed(wrapped(ConnectTimeout()))
    assert maybe_billed(wrapped(ReadError()))


def test_untrustworthy_sdk_counters_leave_the_cost_open():
    from types import SimpleNamespace as NS

    from lintel_harness.providers.pricing import Price

    p = anthropic_provider(Recorder([]))
    u = p._usage(NS(usage=NS(input_tokens=None, output_tokens=5), model="m"))
    assert p.lost_charges and u.output_tokens == 5
    o = OpenAICompatProvider.__new__(OpenAICompatProvider)
    o.price = Price(1.0, 1.0)
    bad = NS(prompt_tokens=10, completion_tokens=1, prompt_tokens_details=NS(cached_tokens=50))
    u = o._usage(NS(usage=bad, model="m"))
    assert o.lost_charges and u.input_tokens >= 0 and u.cache_read <= 10


def test_paper_model_prices_need_the_real_family_id():
    from lintel_harness.providers.pricing import lookup

    assert lookup("nvidia/nemotron-3-super-120b-a12b") is not None
    assert lookup("mistralai/mistral-medium-3.5") is not None
    assert lookup("custom/nemotron-120b-new") is None
    assert lookup("mistral-medium-3.5-free-new") is None
    assert lookup("nvidia/nemotron-3-new-120b-a999b") is None


def test_anthropic_one_hour_writes_are_priced_at_their_rate():
    from types import SimpleNamespace as NS

    from lintel_harness.providers.pricing import Price

    p = anthropic_provider(Recorder([]))
    u = p._usage(NS(usage=NS(input_tokens=0, output_tokens=0, cache_read_input_tokens=0,
                             cache_creation_input_tokens=1_000_000,
                             cache_creation=NS(ephemeral_1h_input_tokens=1_000_000)), model="m"))
    assert u.cache_write_1h == 1_000_000 and not p.lost_charges
    assert Price(1.0, 1.0).cost(0, 0, 0, 1_000_000, 1_000_000) == 2.0  # 2x input
    assert Price(1.0, 1.0, 1.0, 1.0).cost(0, 0, 0, 1_000_000, 1_000_000) == 1.0  # flat stays flat


@pytest.mark.parametrize("model", ["nvidia/nemotron-3-nano-30b-a3b",
                                   "nvidia/nemotron-3-super-120b-a12b",
                                   "nvidia/nemotron-3-ultra-550b-a55b",
                                   "mistralai/mistral-medium-3-5", "mistralai/mistral-medium-3.5"])
def test_every_paper_model_id_in_the_docs_is_priced(model: str):
    from lintel_harness.providers.pricing import lookup

    assert lookup(model) is not None
