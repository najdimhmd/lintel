from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from lintel_harness.config import Approval, HarnessConfig
from lintel_harness.environments import LocalEnvironment
from lintel_harness.environments.base import ExecResult
from lintel_harness.environments.shell import ShellEnvironment
from lintel_harness.permissions import PermissionManager
from lintel_harness.planning import PlanState
from lintel_harness.tools.base import ToolContext
from lintel_harness.workspace import Workspace


class LocalShellEnvironment(ShellEnvironment):
    """ShellEnvironment driven by a local /bin/sh, exercising the container code path."""

    supports_stdin = True

    def _run(self, command: str, cwd: str | None, timeout: int,
             bounded: bool = False, stdin: bytes | None = None) -> ExecResult:
        try:
            r = subprocess.run(["/bin/sh", "-c", command], cwd=cwd or self.root, input=stdin,
                               capture_output=True, timeout=timeout, check=False)
        except subprocess.TimeoutExpired as e:
            return ExecResult(-9, (e.stdout or b"").decode(), (e.stderr or b"").decode(), True)
        return ExecResult(r.returncode, r.stdout.decode("utf-8", "replace"),
                          r.stderr.decode("utf-8", "replace"))


@pytest.fixture(autouse=True)
def no_user_config(monkeypatch):
    """Tests never read the developer's own ~/.config/lintel/env or its rule settings."""
    monkeypatch.setenv("LINTEL_EXECUTION", "local")
    monkeypatch.setenv("LINTEL_ACCESS", "full")
    monkeypatch.setattr("lintel_harness.cli.load_env_file", lambda *a, **k: [])
    for name in ("LINTEL_RULES", "LINTEL_PROTECT", "LINTEL_COMMIT_TEMPLATE", "LINTEL_KIT"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def ws(tmp_path: Path) -> Path:
    root = tmp_path / "ws"
    root.mkdir()
    return root


def make_ctx(env, approval: Approval = Approval.AUTO, callback=None, **cfg) -> ToolContext:
    config = HarnessConfig(approval=approval, **cfg)
    return ToolContext(Workspace(env), config, PermissionManager(approval, callback), PlanState())


@pytest.fixture
def ctx(ws: Path) -> ToolContext:
    return make_ctx(LocalEnvironment(str(ws)))


@pytest.fixture
def shell_ctx(ws: Path) -> ToolContext:
    return make_ctx(LocalShellEnvironment(str(ws.resolve())))
