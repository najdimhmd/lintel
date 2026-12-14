from __future__ import annotations

import os
import shutil
import time

from .environments.docker import DockerError, docker

IMAGE = "python:3.12-bookworm"
IMAGES = {"node": "node:22-bookworm", "npm": "node:22-bookworm",
          "go": "golang:1-bookworm", "cargo": "rust:1-bookworm"}
INSTALL = "https://www.docker.com/products/docker-desktop/"


class RuntimeChoiceError(ValueError):
    pass


def execution(value=None):
    selected = value if value is not None else os.getenv("LINTEL_EXECUTION", "docker")
    if selected not in ("docker", "local"):
        raise RuntimeChoiceError("Choose Docker or Local.")
    return selected


def approval(target):
    full = os.getenv("LINTEL_ACCESS") == "full" and target == execution()
    return "auto" if full else "interactive"


def defaults():
    target = execution()
    return {"execution": target, "approval": approval(target)}


def probe():
    if not shutil.which("docker"):
        return {"status": "missing", "url": INSTALL,
                "message": "Install Docker Desktop and open it, or choose Local."}
    try:
        version = docker("info", "--format", "{{.ServerVersion}}", timeout=4)
        if not version.partition(".")[0].isdigit() or "." not in version:
            raise DockerError("Docker is starting.")
    except DockerError:
        return {"status": "stopped", "message": "Docker is unreachable. Start Docker Desktop "
                "or your Docker engine, or choose Local."}
    return {"status": "ready", "message": f"Docker {version} is ready."}


def require(target):
    if target == "docker":
        status = probe()
        if status["status"] != "ready":
            raise ValueError(status["message"] + " " + status.get("url", "") +
                             " Retry when Docker is ready.")


def ready_choice(t, pick):
    status = probe()
    if status["status"] == "ready":
        return "docker"
    t.say("  " + status["message"] + " " + status.get("url", ""))
    action = pick(t, "How would you like to continue?", {
        "wait": "Wait while I install or start Docker", "local": "Run directly on this computer",
        "save": "Keep Docker and try again later"})
    if action != "wait":
        return action
    t.say("  Checking Docker for up to two minutes…")
    deadline = time.monotonic() + 120
    while time.monotonic() < deadline:
        time.sleep(3)
        if probe()["status"] == "ready":
            t.say("  Docker is ready. Start the build when you're ready.")
            return "retry"
    t.say("  Docker is still unavailable. Start it and retry. No build started.")
    return "save"
