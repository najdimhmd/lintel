"""Harbor external agent; load it with
--agent-import-path lintel_harness.integrations.harbor:HarnessAgent.

Agent kwargs (--ak): tier, context_window, planning, action_space, max_steps, effort,
provider, api_base, fallbacks. The model comes from -m, e.g. anthropic/claude-opus-5-5.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
from pathlib import Path
from typing import Any

from harbor.agents.base import BaseAgent
from harbor.environments.base import BaseEnvironment
from harbor.models.agent.context import AgentContext

from .. import __version__
from ..agent import Agent
from ..config import HarnessConfig, ModelConfig
from ..environments.base import ExecResult
from ..environments.shell import ShellEnvironment
from ..providers import make_provider

KNOWN_PROVIDERS = {"anthropic": "anthropic", "openrouter": "openrouter", "openai": "openai",
                   "claude-code": "claude-code"}


def _bool(v: Any) -> bool:
    return v if isinstance(v, bool) else str(v).strip().lower() in ("1", "true", "yes", "on")


class HarborEnvironment(ShellEnvironment):
    """Bridges the harness's synchronous tool calls onto Harbor's async environment."""

    def __init__(self, environment: Any, loop: asyncio.AbstractEventLoop, root: str):
        super().__init__(root)
        self._h = environment
        self._loop = loop

    def _run(self, command: str, cwd: str | None, timeout: int,
             bounded: bool = False) -> ExecResult:
        fut = asyncio.run_coroutine_threadsafe(
            self._h.exec(command=command, cwd=cwd, timeout_sec=timeout), self._loop)
        try:
            r = fut.result(timeout=timeout + 60)
        except concurrent.futures.TimeoutError:
            fut.cancel()
            return ExecResult(-9, "", f"harbor exec timed out after {timeout}s", True)
        except Exception as e:  # surface environment failures to the model as tool errors
            return ExecResult(-1, "", f"harbor exec failed: {type(e).__name__}: {e}")
        return ExecResult(r.return_code, r.stdout or "", r.stderr or "")

    def describe(self) -> str:
        return f"harbor environment ({type(self._h).__name__})"


class HarnessAgent(BaseAgent):
    @staticmethod
    def name() -> str:
        return "lintel"

    def __init__(self, logs_dir: Path, model_name: str | None = None, tier: str = "T4",
                 context_window: int | str = 128_000, planning: bool | str = True,
                 action_space: str = "full", max_steps: int | str = 300,
                 effort: str = "high", provider: str | None = None,
                 api_base: str | None = None, fallbacks: bool | str = True, **kwargs: Any):
        super().__init__(logs_dir=logs_dir, model_name=model_name, **kwargs)
        from ..cli import parse_window

        self.cfg = HarnessConfig(tier=str(tier).upper(),
                                 context_window=parse_window(str(context_window)),
                                 planning=_bool(planning), action_space=str(action_space),
                                 max_steps=int(max_steps), approval="auto")
        raw = model_name or "anthropic/claude-opus-5-5"
        prefix, _, rest = raw.partition("/")
        if provider is None:
            provider = KNOWN_PROVIDERS.get(prefix, "openai" if api_base is None else "local")
        model = rest if prefix in KNOWN_PROVIDERS and rest else raw
        self.mc = ModelConfig(provider=provider, model=model, base_url=api_base,
                              effort=None if effort == "none" else effort,
                              fallbacks=_bool(fallbacks))

    def version(self) -> str:
        return __version__

    async def setup(self, environment: BaseEnvironment) -> None:
        return None

    async def run(self, instruction: str, environment: BaseEnvironment,
                  context: AgentContext) -> None:
        loop = asyncio.get_running_loop()
        pwd = await environment.exec(command="pwd")
        root = (pwd.stdout or "").strip().splitlines()[-1] if pwd.stdout else "/"
        env = HarborEnvironment(environment, loop, root)
        run_dir = Path(self.logs_dir) / "lintel"
        agent = Agent(make_provider(self.mc), env, self.cfg, run_dir=run_dir)
        res = await asyncio.to_thread(agent.run, instruction)
        u = res.usage
        context.n_input_tokens = u["input_tokens"] + u["cache_read"] + u["cache_write"]
        context.n_cache_tokens = u["cache_read"]
        context.n_output_tokens = u["output_tokens"]
        context.cost_usd = res.cost_usd
        context.metadata = {"stop_reason": res.stop_reason, "turns": res.turns,
                            "tool_calls": res.tool_calls, "setting": self.cfg.to_dict(),
                            "context": res.context, "recall_calls": res.recall_calls,
                            "peak_prompt_tokens": res.peak_prompt_tokens, "error": res.error}
