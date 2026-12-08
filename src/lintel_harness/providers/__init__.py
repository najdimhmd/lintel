from __future__ import annotations

from ..config import ModelConfig
from .base import ModelResponse, Provider, ProviderError, Usage


def make_provider(mc: ModelConfig) -> Provider:
    kind = mc.provider.lower()
    if kind == "anthropic":
        from .anthropic_provider import AnthropicProvider

        return AnthropicProvider(mc)
    if kind in ("openai", "openai-compat", "openrouter", "local"):
        from .openai_provider import OPENROUTER_URL, OpenAICompatProvider

        if kind == "openrouter" and not mc.base_url:
            mc.base_url = OPENROUTER_URL
        return OpenAICompatProvider(mc)
    if kind in ("claude-code", "claude", "subscription"):
        from .claude_code import ClaudeCodeProvider

        return ClaudeCodeProvider(mc)
    if kind == "scripted":
        from .scripted import ScriptedProvider

        return ScriptedProvider([])
    raise ValueError(f"unknown provider {mc.provider!r} (use claude-code, anthropic, openai, "
                     "openrouter, local)")


__all__ = ["ModelResponse", "Provider", "ProviderError", "Usage", "make_provider"]
