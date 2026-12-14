from __future__ import annotations

import fcntl
import json
import os
import sys
from pathlib import Path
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


class DockerError(RuntimeError):
    pass


def docker(*args: str, timeout: int = 30) -> str:
    try:
        result = subprocess.run(["docker", *args], capture_output=True, text=True, timeout=timeout)
    except FileNotFoundError as exc:
        from ..runtime import INSTALL

        raise DockerError(f"Install Docker Desktop at {INSTALL} or choose --env local.") from exc
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise DockerError("Docker is unavailable. Start Docker or select Local in setup.") from exc
    if result.returncode:
        raise DockerError(f"Docker {args[0]} failed. Start Docker or select Local in setup. "
                          + result.stderr.strip()[-600:])
    return result.stdout.strip()


def project_name(folder: str, image: str) -> str:
    import hashlib

    key = hashlib.sha256((os.path.realpath(folder) + "\0" + image).encode()).hexdigest()[:20]
    return f"lintel-project-{key}"


class ProjectContainer(DockerEnvironment):
    """Keep installed tools while stopping all processes between stages."""

    def __init__(self, image: str, folder: str, approve, *, existing_only=False):
        ShellEnvironment.__init__(self, "/workspace")
        folder = os.path.realpath(folder)
        if (not os.path.isdir(folder) or Path(folder) in (Path.home(), *Path.home().parents)
                or ":" in folder or (Path(folder) / "docker.sock").exists()):
            raise DockerError("Choose a project folder Docker can mount.")
        if not image or image.startswith("-"):
            raise DockerError("Choose a Docker image.")
        self.network, self.image = True, image
        self.name = self.project = project_name(folder, image)
        self.preview = f"/tmp/lintel-preview-{uuid.uuid4().hex}"
        self.lock = os.open(folder, os.O_RDONLY | os.O_CLOEXEC)
        try:
            try:
                fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise DockerError("Another Docker run is using this workspace.") from exc
            self._open(folder, approve, existing_only)
        except BaseException:
            os.close(self.lock)
            raise

    def _open(self, folder, approve, existing_only):
        image = self.image
        found = docker("ps", "-aq", "--filter", f"name=^/{self.name}$")
        if not found and existing_only:
            raise DockerError("Project container missing. Rebuild the project before previewing.")
        if not found:
            cached = docker("image", "ls", "--quiet", "--no-trunc", image)
            if not cached:
                if not approve("download Docker image", f"docker pull {image}"):
                    raise DockerError(f"Download declined for {image}. Retry or choose Local.")
                print(f"Downloading Docker image {image}…", file=sys.stderr, flush=True)
                docker("pull", image, timeout=600)
            docker("create", "--pull=never", "--name", self.name, "--init", "--user", "0:0",
                   *HARDENING,
                   "--label", f"lintel.workspace={folder}", "-v", f"{folder}:{self.root}",
                   "-w", self.root, "-p", "127.0.0.1::8080", image, "sleep", "infinity",
                   timeout=600)
        else:
            info = json.loads(docker("inspect", "--format", "{{json .}}", self.name))
            mounts = info.get("Mounts", [])
            if (len(mounts) != 1 or mounts[0]["Destination"] != self.root
                    or mounts[0]["Source"] != folder or info["HostConfig"]["Privileged"]):
                raise DockerError("Unexpected project mounts or privileges. Inspect " + self.name)
            if ((info["Config"].get("Labels") or {}).get("lintel.workspace") != folder
                    or info["Config"]["Image"] != image):
                raise DockerError(f"Container {self.name} does not belong to this project.")
            if info["State"]["Running"]:
                raise DockerError(f"Container {self.name} is in use. Stop its preview first "
                                  f"with docker stop {self.name}.")
        self.container = docker("inspect", "--format", "{{.Id}}", self.name)
        verb = "Reusing" if found else "Starting"
        print(f"{verb} Docker project {self.name}…", file=sys.stderr, flush=True)
        try:
            docker("start", self.container, timeout=120)
            docker("exec", self.container, "sh", "-c",
                   "test -d /workspace && test -w /workspace && command -v sleep")
        except BaseException:
            docker("stop", "-t", "1", self.container)
            raise
        print("Docker project ready.", file=sys.stderr, flush=True)
        self.name = self.container

    def prepare_preview(self):
        docker("exec", self.container, "mkdir", "-m", "700", self.preview)
        return self.preview

    def describe(self) -> str:
        return (f"Docker Linux project {self.project} ({self.image}), root inside the container. "
                "Install missing runtimes and dependencies here using apt-get or package tools. "
                "Tools persist across stages. Only /workspace is shared with the host. "
                "For a user-facing web preview listen on 0.0.0.0:8080 inside the container.")

    def collect_preview(self, destination: str) -> None:
        docker("cp", f"{self.name}:{self.preview}/.", destination)

    def close(self) -> None:
        if self.lock is not None:
            try:
                docker("stop", "-t", "1", self.container)
            finally:
                os.close(self.lock)
                self.lock = None
