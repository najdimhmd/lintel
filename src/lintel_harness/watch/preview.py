from __future__ import annotations

import http.client
import re
import subprocess
import threading
import time

from ..environments.docker import DockerError, ProjectContainer, docker


def responds(port: int) -> bool:
    client = http.client.HTTPConnection("127.0.0.1", port, timeout=1)
    try:
        client.request("GET", "/")
        with client.getresponse() as response:
            return 200 <= response.status < 400 or response.status in (401, 403)
    except (OSError, http.client.HTTPException):
        return False
    finally:
        client.close()


class Preview:
    def __init__(self, workspace: str, image: str, command: str, run: str):
        self.workspace, self.image, self.command, self.run = workspace, image, command, run
        self.status = {"state": "starting"}
        self.cancel = threading.Event()
        self.worker = threading.Thread(target=self._serve, daemon=True)

    def stop(self):
        self.cancel.set()
        self.worker.join()

    def _serve(self):
        try:
            env = ProjectContainer(self.image, self.workspace, None, existing_only=True)
            try:
                if not self.cancel.is_set():
                    self._watch(env.name)
            finally:
                env.close()
        except (DockerError, OSError, ValueError) as exc:
            self.status = {"state": "error", "message": str(exc)[:600]}
        else:
            self.status = {"state": "stopped"}

    def _watch(self, container: str):
        ports = docker("port", container, "8080/tcp", timeout=5).splitlines()
        address = next((p for p in ports if re.fullmatch(r"127\.0\.0\.1:[0-9]{1,5}", p)), None)
        if not address:
            raise DockerError("No local preview port. Rebuild the project container.")
        port = int(address.split(":")[1])
        args = ["docker", "exec", container, "sh", "-c", self.command]
        proc = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL)
        try:
            deadline = time.monotonic() + 45
            ready = False
            while not self.cancel.is_set():
                if proc.poll() is not None:
                    raise DockerError(f"Preview exited ({proc.returncode}). "
                                      "Run the terminal command to see the app output.")
                ok = responds(port)
                if self.cancel.is_set():
                    break
                if ok and proc.poll() is None:
                    self.status = {"state": "ready", "url": f"http://{address}/"}
                    ready = True
                    deadline = time.monotonic() + 15
                elif time.monotonic() >= deadline:
                    raise DockerError("No response. Check that the app serves / on 0.0.0.0:8080.")
                elif ready:
                    self.status = {"state": "reconnecting"}
                self.cancel.wait(4 if ready else 0.35)
        finally:
            if proc.poll() is None:
                proc.kill()
            proc.wait()
