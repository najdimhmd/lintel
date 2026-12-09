from __future__ import annotations

import re

from dataclasses import dataclass


@dataclass(frozen=True)
class Price:
    input: float  # USD per 1M uncached input tokens
    output: float  # USD per 1M output tokens
    cache_read: float | None = None  # USD per 1M; defaults to 0.1x input
    cache_write: float | None = None  # USD per 1M; defaults to 1.25x input (5-minute TTL)
    cache_write_1h: float | None = None  # USD per 1M; 2x input, or cache_write when that is set
    # prompts above long_threshold tokens are billed at the long_* rates
    long_threshold: int | None = None
    long_input: float | None = None
    long_output: float | None = None

    def rates(self, prompt: int = 0) -> tuple[float, float, float, float, float]:
        """(input, output, cache read, 5-minute write, 1-hour write) per 1M at this prompt size."""
        p = self
        if self.long_threshold is not None and prompt > self.long_threshold:
            p = Price(self.long_input or self.input, self.long_output or self.output)
        cr = p.cache_read if p.cache_read is not None else p.input * 0.1
        cw = p.cache_write if p.cache_write is not None else p.input * 1.25
        cw1 = (p.cache_write_1h if p.cache_write_1h is not None
               else p.cache_write if p.cache_write is not None else p.input * 2.0)
        return p.input, p.output, cr, cw, cw1

    def cost(self, input_tokens: int, output_tokens: int, cache_read: int = 0,
             cache_write: int = 0, cache_write_1h: int = 0) -> float:
        """cache_write is every cache write; cache_write_1h is the part with a 1-hour TTL."""
        i, o, cr, cw, cw1 = self.rates(input_tokens + cache_read + cache_write)
        w1 = min(cache_write_1h, cache_write)
        return (input_tokens * i + output_tokens * o + cache_read * cr + (cache_write - w1) * cw
                + w1 * cw1) / 1_000_000


PRICE_VERSION = "anthropic-2026-12-09"
PRICE_SOURCE = "https://platform.claude.com/docs/en/about-claude/pricing"

# Anthropic first-party rates, checked on 2026-12-09.
CLAUDE = {
    "claude-fable-5-1": Price(10.0, 50.0, 0.25),
    "claude-mythos-5-1": Price(10.0, 50.0, 0.25),
    "claude-fable-5": Price(10.0, 50.0),
    "claude-opus-5-5": Price(4.0, 20.0, 0.20),
    "claude-opus-5": Price(5.0, 25.0),
    "claude-opus-4-8": Price(5.0, 25.0),
    "claude-opus-4-7": Price(5.0, 25.0),
    "claude-opus-4-6": Price(5.0, 25.0),
    "claude-sonnet-5-5": Price(2.0, 10.0, 0.10),
    "claude-sonnet-5": Price(2.0, 10.0),
    "claude-sonnet-4-6": Price(3.0, 15.0),
    "claude-haiku-5-5": Price(0.10, 0.50, long_threshold=100_000, long_input=0.50,
                              long_output=2.50),
    "claude-haiku-4-5": Price(1.0, 5.0),
}

# OpenRouter rates used in the paper (accessed August 2026), flat per token as the paper priced
# them (cached input is not discounted); matched by bounded family patterns
PAPER_MODELS = (  # the ids the paper used, with and without the variant name
    (r"nemotron-3-(ultra-)?550b(-a55b)?", Price(0.50, 2.20, 0.50, 0.50)),
    (r"nemotron-3-(super-)?120b(-a12b)?", Price(0.08, 0.45, 0.08, 0.08)),
    (r"nemotron-3-(nano-)?30b(-a3b)?", Price(0.05, 0.20, 0.05, 0.05)),
    (r"mistral-medium-3[.-]5", Price(1.50, 7.50, 1.50, 1.50)),
)


def lookup(model: str, price_input: float | None = None,
           price_output: float | None = None) -> Price | None:
    if price_input is not None and price_output is not None:
        return Price(price_input, price_output, price_input, price_input)
    m = model.lower().split("/")[-1]
    for name, price in sorted(CLAUDE.items(), key=lambda kv: -len(kv[0])):
        # the name itself, a dated snapshot or -latest, or a versioned platform id; not a guess
        if re.fullmatch(re.escape(name) + r"(-\d{8}|-latest|@[\w.:-]+)?", m):
            return price
    for pattern, price in PAPER_MODELS:  # the family id, optionally a dated snapshot
        if re.fullmatch(pattern + r"(-\d{8})?", m):
            return price
    return None
