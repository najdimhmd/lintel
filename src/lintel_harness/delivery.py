from __future__ import annotations

import json
import shlex
from pathlib import Path

from .environments.docker import project_name
from .runtime import IMAGE


def launch(folder, docker):
    host = "0.0.0.0" if docker else "127.0.0.1"
    port = 8080 if docker else 0
    manifest = folder / "package.json"
    if manifest.is_file() and not manifest.is_symlink() and manifest.stat().st_size < 500_000:
        try:
            scripts = json.loads(manifest.read_text()).get("scripts", {})
            if "dev" in scripts:
                dev = scripts["dev"]
                if "vite" in dev:
                    flags = " --port 8080 --strictPort" if docker else ""
                    return f"npm run dev -- --host {host}{flags}"
                if "next" in dev:
                    return f"npm run dev -- --hostname {host} --port {port}"
                return f"HOST={host} PORT={port} npm run dev"
            if "start" in scripts:
                return f"HOST={host} PORT={port} npm start"
        except (ValueError, TypeError, AttributeError):
            pass
    if (folder / "index.html").is_file():
        return f"python3 -m http.server {port} --bind {host}"
    if (folder / "manage.py").is_file():
        return f"python3 manage.py runserver {host}:{port}"
    if (folder / "main.py").is_file():
        return f"PORT={port} python3 main.py"
    if (folder / "go.mod").is_file():
        return f"PORT={port} go run ."
    return ""


def delivery(state):
    folder = Path(state["workspace"])
    docker = state.get("execution") == "docker"
    try:
        run = launch(folder, docker)
    except OSError:
        run = ""
    if not run:
        return {"title": "Inspect the latest commit", "command":
                f"git -C {shlex.quote(str(folder))} show --stat -1"}
    if docker:
        name = project_name(str(folder), state.get("image") or IMAGE)
        command = (f'(test "$(docker inspect -f \'{{{{.State.Running}}}}\' {name})" = false && '
                   f'docker start {name} && trap "docker stop {name}" EXIT && '
                   'trap "exit 130" INT TERM HUP && '
                   f'echo "http://$(docker port {name} 8080/tcp)" && '
                   f'docker exec {name} sh -c {shlex.quote(run)})')
        command = "sh -c " + shlex.quote(command)
        title = "Run in Docker · use the published port for web apps · Ctrl+C to stop"
    else:
        command = f"cd {shlex.quote(str(folder))} && {run}"
        title = "Run on your computer"
    return {"title": title, "command": command}
