from __future__ import annotations

import os
import shlex
import subprocess
import uuid

from ..proc import HEAD, killpg, run_bounded
from .base import ExecResult
from .shell import ShellEnvironment

# kills every process in the container that inherited one exec call's tag
_KILL_TAGGED = ("for p in /proc/[0-9]*; do if tr '\\0' '\\n' < \"$p/environ\" 2>/dev/null"
                " | grep -qx 'LINTEL_EXEC_ID={tag}'; then kill -9 \"${{p##*/}}\" 2>/dev/null;"
                " fi; done")


# no setuid gain and no fork bomb; LINTEL_DOCKER_OPTS, when set, is used in place of these
HARDENING = ["--security-opt", "no-new-privileges", "--pids-limit", "4096"]


class DockerEnvironment(ShellEnvironment):
    """Starts a container from `image` and acts on it through `docker exec`."""

    def __init__(self, image: str, host_dir: str | None = None, workdir: str = "/workspace",
                 network: bool = True, options: list[str] | None = None):
        super().__init__(workdir)
        self.network = network
        self.image = image
        self.name = f"lintel-{uuid.uuid4().hex[:12]}"
        # --init reaps commands killed on timeout instead of leaving zombies
        cmd = ["docker", "run", "-d", "--rm", "--init", "--name", self.name, "-w", workdir]
        if host_dir:
            cmd += ["-v", f"{host_dir}:{workdir}"]
        if not network:
            cmd += ["--network", "none"]
        if options is None:
            given = os.environ.get("LINTEL_DOCKER_OPTS")
            options = HARDENING if given is None else shlex.split(given)
        cmd += [*options, image, "sleep", "infinity"]
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError(f"docker run failed: {r.stderr.strip()}")
        self._run(f"mkdir -p {workdir}", "/", 30)

    supports_stdin = True

    def _run(self, command: str, cwd: str | None, timeout: int,
             bounded: bool = False, stdin: bytes | None = None) -> ExecResult:
        tag = uuid.uuid4().hex
        args = ["docker", "exec", "-i", "-e", f"LINTEL_EXEC_ID={tag}"]
        if cwd:
            args += ["-w", cwd]
        args += [self.name, "/bin/sh", "-c", command]

        def kill(proc: subprocess.Popen) -> None:
            # killing the docker CLI alone leaves the command running inside the container
            self._kill_tag(tag)
            killpg(proc)

        r = run_bounded(args, timeout=timeout, kill=kill, stdin=stdin,
                        head=None if not bounded else HEAD)
        return ExecResult(-9 if r.timed_out else r.returncode, r.stdout, r.stderr, r.timed_out,
                          tag=tag)

    def _kill_tag(self, tag: str) -> None:
        try:
            subprocess.run(["docker", "exec", self.name, "/bin/sh", "-c",
                            _KILL_TAGGED.format(tag=tag)], capture_output=True, timeout=30,
                           check=False)
        except subprocess.TimeoutExpired:
            pass

    def _after_timeout(self, r: ExecResult) -> None:
        if r.tag:
            self._kill_tag(r.tag)

    def describe(self) -> str:
        return f"docker container {self.name} ({self.image})"

    def close(self) -> None:
        try:
            subprocess.run(["docker", "rm", "-f", self.name], capture_output=True, timeout=60,
                           check=False)
        except subprocess.TimeoutExpired:
            pass
