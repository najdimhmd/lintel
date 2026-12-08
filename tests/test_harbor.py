"""Harbor adapter against Harbor's real base classes, with a fake async environment."""

from __future__ import annotations

import asyncio
import subprocess
from pathlib import Path

import pytest

pytest.importorskip("harbor")

from harbor.environments.base import ExecResult as HarborExec
from harbor.models.agent.context import AgentContext

from lintel_harness.integrations import harbor as adapter
from lintel_harness.providers.scripted import ScriptedProvider, call, say


class FakeHarborEnv:
    """Duck-typed stand-in for harbor.environments.base.BaseEnvironment.exec."""

    def __init__(self, root: Path):
        self.root = root
        self.calls = 0

    async def exec(self, command, cwd=None, env=None, timeout_sec=None, user=None):
        self.calls += 1

        def run():
            return subprocess.run(["/bin/sh", "-c", command], cwd=cwd or self.root,
                                  capture_output=True, text=True, timeout=timeout_sec, check=False)

        r = await asyncio.to_thread(run)
        return HarborExec(stdout=r.stdout, stderr=r.stderr, return_code=r.returncode)


def test_harbor_agent_runs_and_fills_context(tmp_path: Path, monkeypatch):
    app = tmp_path / "app"
    app.mkdir()
    (app / "hello.py").write_text("print('hi')\n")
    script = [say("", call("read_file", path="hello.py")),
              say("", call("edit_file", path="hello.py", old_text="hi", new_text="hello")),
              say("", call("bash", command="python3 hello.py")),
              say("Changed the greeting.")]
    monkeypatch.setattr(adapter, "make_provider", lambda mc: ScriptedProvider(list(script)))
    agent = adapter.HarnessAgent(logs_dir=tmp_path / "logs", model_name="anthropic/claude-opus-5-5",
                                 tier="t2", context_window="64k", planning="false")
    assert agent.mc.provider == "anthropic" and agent.mc.model == "claude-opus-5-5"
    assert agent.cfg.tier.value == "T2" and agent.cfg.context_window == 64_000
    assert agent.cfg.planning is False and agent.name() == "lintel"
    env = FakeHarborEnv(app)
    ctx = AgentContext()

    async def go():
        await agent.setup(env)
        await agent.run("change the greeting", env, ctx)

    asyncio.run(go())
    assert (app / "hello.py").read_text() == "print('hello')\n"
    assert ctx.metadata["stop_reason"] == "completed" and ctx.metadata["turns"] == 4
    assert ctx.n_output_tokens == 200 and ctx.cost_usd is not None
    assert (tmp_path / "logs" / "lintel" / "result.json").exists()
    assert env.calls > 5  # file I/O went through the container exec API


def test_model_name_routing(tmp_path: Path):
    a = adapter.HarnessAgent(logs_dir=tmp_path, model_name="openrouter/nvidia/nemotron-3-550b")
    assert (a.mc.provider, a.mc.model) == ("openrouter", "nvidia/nemotron-3-550b")
    b = adapter.HarnessAgent(logs_dir=tmp_path, model_name="hosted/nemotron",
                             api_base="http://sglang:30000/v1")
    assert (b.mc.provider, b.mc.model, b.mc.base_url) == ("local", "hosted/nemotron",
                                                         "http://sglang:30000/v1")
