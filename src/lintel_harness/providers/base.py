from __future__ import annotations

import ipaddress
import os
import re
import threading
import time
import urllib.parse
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from ..environments.base import withheld_names, withhold_env
from ..messages import AssistantMessage, History
from ..tools.base import Tool
from .pricing import Price


@dataclass
class Usage:
    input_tokens: int = 0  # uncached input
    output_tokens: int = 0
    cache_read: int = 0
    cache_write: int = 0
    # one entry per billed request once requests are merged; tiers are priced per request
    parts: list[Usage] = field(default_factory=list, repr=False, compare=False)
    model: str | None = field(default=None, compare=False)  # the model that served it
    cache_write_1h: int = field(default=0, compare=False)  # the 1-hour-TTL share of cache_write
    price: Any = field(default=None, repr=False, compare=False)  # set only on lower-bound parts

    @property
    def prompt_tokens(self) -> int:
        return self.input_tokens + self.cache_read + self.cache_write

    def requests(self) -> list[Usage]:
        if self.parts:
            return self.parts
        empty = not (self.input_tokens or self.output_tokens or self.cache_read
                     or self.cache_write)
        return [] if empty else [Usage(self.input_tokens, self.output_tokens, self.cache_read,
                                       self.cache_write, model=self.model,
                                       cache_write_1h=self.cache_write_1h, price=self.price)]

    def add(self, other: Usage) -> None:
        self.parts = self.requests() + other.requests()
        self.input_tokens += other.input_tokens
        self.output_tokens += other.output_tokens
        self.cache_read += other.cache_read
        self.cache_write += other.cache_write
        self.cache_write_1h += other.cache_write_1h

    def to_dict(self) -> dict:
        out = {"input_tokens": self.input_tokens, "output_tokens": self.output_tokens,
               "cache_read": self.cache_read, "cache_write": self.cache_write,
               "cache_write_1h": self.cache_write_1h}
        if self.model:
            out["model"] = self.model
        if isinstance(self.price, Price):
            from dataclasses import asdict

            out["rates"] = asdict(self.price)
        if self.parts:
            out["requests"] = [p.to_dict() for p in self.parts]
        return out


@dataclass
class ModelResponse:
    message: AssistantMessage
    usage: Usage
    # normalized: end_turn | tool_use | max_tokens | refusal | context_overflow | other
    stop_reason: str
    raw_stop_reason: str | None = None
    request_id: str | None = None
    model: str | None = None
    # size of the largest single model request behind this response, when it differs from usage
    prompt_tokens: int | None = None
    # why the backend asked more than once for this step, in order
    retries: list[str] = field(default_factory=list)

    @property
    def context_tokens(self) -> int:
        return self.prompt_tokens if self.prompt_tokens is not None else self.usage.prompt_tokens


def redact(text: str) -> str:
    """text with the value of every provider key the harness holds replaced by its name."""
    for name in sorted(withheld_names()):
        value = os.environ.get(name) or ""
        if len(value) >= 8:
            text = text.replace(value, f"[{name} withheld]")
        elif len(value) >= 3:  # a short one only where it stands alone, not inside another word
            text = re.sub(rf"(?<![A-Za-z0-9]){re.escape(value)}(?![A-Za-z0-9])",
                          f"[{name} withheld]", text)
    return text


def _this_machine(host: str) -> bool:
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def named_key(name: str) -> str:
    """The key the user named for an endpoint; from then on it is withheld and redacted."""
    withhold_env([name])
    key = os.environ.get(name)
    if not key:
        raise ProviderError("fatal", f"{name} is not set; add it to ~/.config/lintel/env "
                            "or the environment")
    if len(key) < 8:  # too short to tell from ordinary text when an error has to be cleaned
        raise ProviderError("fatal", f"{name} holds fewer than 8 characters; a key that short "
                            "cannot be kept out of logs, so use a longer one")
    return key


def check_endpoint(url: str, key_name: str | None) -> None:
    """A key travels over https, or over plain http only to this machine; else refuse."""
    if not key_name:
        return
    parts = urllib.parse.urlsplit(url)
    host = (parts.hostname or "").lower()
    if parts.scheme == "https" or (parts.scheme == "http" and _this_machine(host)):
        return
    raise ProviderError("fatal", f"refusing to send {key_name} to {url}: a key goes over "
                        "https, or over plain http only to this machine (localhost)")


class ProviderError(Exception):
    def __init__(self, kind: str, message: str, usage: Usage | None = None,
                 incomplete: bool = False):
        super().__init__(redact(message))  # an endpoint can echo the key it was sent
        self.kind = kind  # context_overflow | usage_limit | flagged | transient | fatal
        self.usage = usage  # tokens billed by failed attempts, charged by the agent
        self.incomplete = incomplete  # the request was cut off, so more may have been billed


class Provider(ABC):
    model: str
    price: Price | None = None
    # False for backends that cannot reproduce the paper's tool-calling and sampling setup
    paper_equivalent: bool = True
    # time.monotonic() value set by the agent; backends that can, cut request timeouts to it
    deadline: float | None = None
    stop_check: Any = None  # set by the agent: (usage so far) -> LimitReached | None, per retry
    lost_charges = False  # set once an attempt was billed but its usage never came back
    explicit_price = False  # prices given by the user, kept whatever model name is served
    summary_model: str | None = None  # the model that served the last summary
    cost_basis = "estimated_api"

    def pricing_record(self) -> dict[str, Any]:
        from dataclasses import asdict

        from .pricing import PRICE_SOURCE, PRICE_VERSION

        first_party = "claude" in self.model.lower() and not self.explicit_price
        return {"basis": self.cost_basis, "model": self.model,
                "version": PRICE_VERSION if first_party else "configured",
                "source": PRICE_SOURCE if first_party else None,
                "rates": asdict(self.price) if self.price is not None else None}

    def check_stop(self, usage: Usage | None = None) -> None:
        stop = self.stop_check(usage) if self.stop_check is not None else None
        if stop is not None:
            stop.in_flight = False  # asked between requests, so nothing was cut off
            raise stop

    def time_left(self) -> float | None:
        """Seconds before the run's deadline; raises LimitReached once it has passed."""
        if self.deadline is None:
            return None
        left = self.deadline - time.monotonic()
        if left <= 0:
            from ..config import LimitReached

            e = LimitReached("deadline", "the run's deadline passed before this request")
            e.in_flight = False
            raise e
        return left

    def sdk_client(self, client: Any) -> Any:
        """The SDK client with the remaining time as its timeout and no retries past a deadline."""
        left = self.time_left()
        if left is None:
            return client
        return client.with_options(timeout=min(900.0, max(left, 0.1)))

    def bounded(self, fn: Any, *args: Any, **kwargs: Any) -> Any:
        """Run a blocking request, giving up at the deadline even if the server keeps dripping."""
        left = self.time_left()
        if left is None:
            return fn(*args, **kwargs)
        box: dict[str, Any] = {}

        def work() -> None:
            try:
                box["ok"] = fn(*args, **kwargs)
            except BaseException as e:  # handed back to the caller
                box["err"] = e

        t = threading.Thread(target=work, daemon=True)
        t.start()
        t.join(left)
        if t.is_alive():
            from ..config import LimitReached

            raise LimitReached("deadline", "the run's deadline passed during a model request")
        if "err" in box:
            raise box["err"]
        return box["ok"]
    # True when stored per-call reminder copies are replayed as turn-scoped system messages
    replays_reminders: bool = False

    @abstractmethod
    def complete(self, history: History, tools: list[Tool], max_tokens: int) -> ModelResponse: ...

    @abstractmethod
    def summarize(self, prompt: str, max_tokens: int) -> tuple[str, Usage]: ...

    def _price_for(self, model: str | None) -> Any:
        """The serving model's price; None when it is unknown (never the requested one's)."""
        if not model or model == self.model or self.explicit_price:
            return self.price
        from .pricing import lookup

        found = lookup(model)
        if found is not None:
            return found
        a, b = model.lower().split("/")[-1], self.model.lower().split("/")[-1]
        return self.price if same_model(a, b) else None

    def priced(self, usage: Usage, served_by: str | None = None) -> tuple[float | None, bool]:
        """(cost of the requests with a known price, whether every request had one)."""
        if self.price is None and not self.explicit_price:
            return None, True  # an unpriced model: no cost at all, by design
        total, known = 0.0, True
        for u in usage.requests():
            price = u.price if u.price is not None else self._price_for(u.model or served_by)
            if price is None:
                known = False  # served by a model with no price; keep the rest of the total
                continue
            total += price.cost(u.input_tokens, u.output_tokens, u.cache_read, u.cache_write,
                                u.cache_write_1h)
        return total, known

    def cost(self, usage: Usage, served_by: str | None = None) -> float | None:
        """Each billed request at its own serving model's price and tier."""
        total, known = self.priced(usage, served_by)
        return total if known else None

    def retry_wait(self, n: int) -> None:
        """Back off before retry n within the deadline; the budget is asked before and after."""
        self.check_stop()
        delay = min(0.5 * 2 ** (n - 1), 8.0)
        left = self.time_left()
        if left is not None:
            delay = min(delay, max(0.0, left - 0.1))
        time.sleep(delay)
        self.check_stop()  # another run may have spent the budget during the wait

    def describe(self) -> str:
        return f"{type(self).__name__}({self.model})"


RETRIES = 4  # the SDKs' own retries are off, so every retry passes the budget check
NEVER_CONNECTED = {"ConnectError", "ConnectTimeout"}  # httpx, httpx2 and httpcore all use these


def maybe_billed(e: BaseException) -> bool:
    """A dropped connection may have been billed, unless it was never established."""
    seen: set[int] = set()
    cur: BaseException | None = e.__cause__ or e.__context__
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        if type(cur).__name__ in NEVER_CONNECTED:
            return False
        cur = cur.__cause__ or cur.__context__
    return True


def token_count(v: Any, optional: bool = False) -> int | None:
    """A usable token counter: a non-negative int (None counts as 0 only when optional)."""
    if v is None and optional:
        return 0
    if isinstance(v, int) and not isinstance(v, bool) and v >= 0:
        return v
    return None


def same_model(a: str, b: str) -> bool:
    """b is a, or a dated or -latest alias of it."""
    import re

    suffix = r"(-\d{8}|-latest)?"
    return bool(re.fullmatch(re.escape(a) + suffix, b) or re.fullmatch(re.escape(b) + suffix, a))


def retryable_status(code: int) -> bool:
    return code in (408, 409, 429) or code >= 500


def is_context_error(message: str) -> bool:
    m = message.lower()
    return any(s in m for s in (
        "prompt is too long", "context length", "context_length", "maximum context",
        "context window", "too many tokens", "input is too long", "reduce the length"))
