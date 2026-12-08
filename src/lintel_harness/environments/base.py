from __future__ import annotations

import os
import posixpath
from abc import ABC, abstractmethod
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

IGNORED_DIRS = (".git", "__pycache__", ".venv", "node_modules")
# the harness's own provider credentials: a command the agent chose never inherits them
PROVIDER_KEYS = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_CUSTOM_HEADERS",
                 "OPENAI_API_KEY", "OPENAI_ADMIN_KEY", "OPENROUTER_API_KEY",
                 "CLAUDE_CODE_OAUTH_TOKEN")
_withheld = set(PROVIDER_KEYS)
AGENT_UNSET = ("RIPGREP_CONFIG_PATH",)  # a file of ripgrep options no check of a command would see


def withhold_env(names: Iterable[str]) -> None:
    """More variables kept from the agent's commands: a model's api_key_env, the env file's."""
    _withheld.update(n for n in names if n)


def withheld_names() -> frozenset[str]:
    return frozenset(_withheld)


def agent_env(env: Mapping[str, str] | None = None) -> dict[str, str]:
    """The environment an agent's command runs with: everything but the withheld names."""
    return {k: v for k, v in (os.environ if env is None else env).items()
            if k not in _withheld and k not in AGENT_UNSET}


@dataclass
class ExecResult:
    exit_code: int
    stdout: str
    stderr: str
    timed_out: bool = False
    tag: str | None = None  # container backends: marks the command's processes for cleanup


@dataclass
class Stat:
    is_dir: bool
    is_file: bool
    size: int
    is_symlink: bool = False


@dataclass
class Entry:
    path: str  # relative to the listed directory, posix separators
    is_dir: bool
    size: int = 0


def is_ignored(relpath: str, ignore: tuple[str, ...] = IGNORED_DIRS) -> bool:
    return any(part in ignore for part in relpath.split("/"))


class Environment(ABC):
    """Where tools act: a filesystem plus a shell, rooted at the workspace."""

    root: str
    # whether commands here can reach the network at all
    network: bool = True
    # whether this environment shares the harness host's network (localhost, private ranges)
    host_network: bool = True

    @abstractmethod
    def exec(self, command: str, cwd: str | None = None, timeout: int = 120) -> ExecResult: ...

    def exec_agent(self, command: str, cwd: str | None = None, timeout: int = 120) -> ExecResult:
        """A command the agent chose; a backend sharing the harness's environment drops its keys."""
        return self.exec(command, cwd, timeout)

    @abstractmethod
    def read_bytes(self, path: str) -> bytes: ...

    def read_capped(self, path: str, limit: int) -> bytes:
        """At most limit + 1 bytes of a file, so a caller can tell a file over the limit."""
        return self.read_bytes(path)[:limit + 1]

    @abstractmethod
    def write_bytes(self, path: str, data: bytes) -> None: ...

    @abstractmethod
    def stat(self, path: str) -> Stat | None: ...

    @abstractmethod
    def realpath(self, path: str) -> str: ...

    @abstractmethod
    def list_tree(self, path: str, recursive: bool) -> list[Entry]: ...

    def files_under(self, path: str, limit: int = 200_000) -> list[str] | None:
        """Every file and link under a folder, none left out; None when there are too many."""
        found = [e.path for e in self.list_tree(path, True) if not e.is_dir]  # backends do better
        return found if len(found) <= limit else None

    def grep(self, query: str, path: str, include: str | None, case_sensitive: bool,
             max_matches: int) -> list[str] | None:
        """Lines of `file\\0line:text` under path; None means fall back to Python `re`."""
        return None

    def has_command(self, name: str) -> bool:
        r = self.exec(f"command -v {name} >/dev/null 2>&1", timeout=15)
        return r.exit_code == 0

    def describe(self) -> str:
        return type(self).__name__

    def close(self) -> None:
        return None

    def join(self, *parts: str) -> str:
        return posixpath.normpath(posixpath.join(*parts))
