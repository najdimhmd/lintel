import io
import json
import os
import subprocess
import threading
import time
from pathlib import Path

import pytest

from lintel_harness import cli, onboard, runtime
from lintel_harness.environments import docker as backend
from lintel_harness.permissions import Decision, PermissionManager, classify_command
from lintel_harness.watch.studio import Studio, task_approval
from lintel_harness.workspace import PermissionDenied


def test_defaults_and_explicit_local(monkeypatch, tmp_path):
    monkeypatch.delenv("LINTEL_EXECUTION")
    monkeypatch.delenv("LINTEL_ACCESS")
    assert runtime.defaults() == {"execution": "docker", "approval": "interactive"}
    monkeypatch.setenv("LINTEL_ACCESS", "full")
    assert runtime.approval("docker") == "auto"
    assert runtime.approval("local") == "interactive"
    answers = io.StringIO("1\n\n\n2\n2\nn\n")
    monkeypatch.setattr(runtime, "probe", lambda: pytest.fail("Local must not probe Docker"))
    assert onboard.run(tmp_path / "env", answers, io.StringIO(), env={}) == (0, False)
    assert "LINTEL_EXECUTION=local\nLINTEL_ACCESS=full" in (tmp_path / "env").read_text()
    env = cli.make_env(type("Args", (), {"env": "local"}), str(tmp_path))
    assert env.exec("pwd").stdout.strip() == str(tmp_path.resolve())


def test_probe_install_start_and_retry(monkeypatch):
    from lintel_harness.plan_cli import pick

    monkeypatch.setattr(runtime.shutil, "which", lambda _: None)
    assert runtime.probe()["status"] == "missing"
    with pytest.raises(ValueError, match="Install Docker"):
        runtime.require("docker")
    monkeypatch.setattr(runtime.shutil, "which", lambda _: "/bin/docker")
    def stopped(*a, **kw):
        raise backend.DockerError("stopped")
    monkeypatch.setattr(runtime, "docker", stopped)
    assert runtime.probe()["status"] == "stopped"
    out = io.StringIO()
    t = onboard.Plain(io.StringIO("1\n"), out)
    def start(_):
        monkeypatch.setattr(runtime, "docker", lambda *a, **kw: "27.0")
    monkeypatch.setattr(runtime.time, "sleep", start)
    assert runtime.ready_choice(t, pick) == "retry"
    assert "Docker is ready" in out.getvalue()


def test_project_container_reuses_image_and_locks_workspace(tmp_path, monkeypatch):
    calls, questions = [], []
    info = {"Config": {"Image": runtime.IMAGE, "Labels": {"lintel.workspace": str(tmp_path)}},
            "Mounts": [{"Source": str(tmp_path), "Destination": "/workspace"}],
            "State": {"Running": False}, "HostConfig": {"Privileged": False}}

    def docker(*args, **kwargs):
        calls.append(args)
        if args[0] == "ps":
            return "container" if any(a[0] == "create" for a in calls) else ""
        if args[0] == "inspect":
            return json.dumps(info) if args[2] == "{{json .}}" else "container"
        return ""

    monkeypatch.setattr(backend, "docker", docker)
    def run(allow):
        def approve(kind, detail):
            questions.append(detail)
            return allow
        return backend.ProjectContainer(runtime.IMAGE, str(tmp_path), approve)
    with pytest.raises(backend.DockerError, match="declined"):
        run(False)
    assert not any(a[0] in {"pull", "start", "create"} for a in calls)
    env = run(True)
    with pytest.raises(backend.DockerError, match="Another"):
        run(True)
    env.close()
    second = run(False)
    second.close()
    create = next(a for a in calls if a[0] == "create")
    assert "127.0.0.1::8080" in create and "--privileged" not in create
    assert f"{tmp_path}:/workspace" in create and "0:0" in create
    assert [a[0] for a in calls].count("pull") == 1
    assert [a[0] for a in calls].count("start") == 2
    assert len(questions) == 2
    info["State"]["Running"] = True
    with pytest.raises(backend.DockerError, match="in use"):
        run(True)
    info["HostConfig"]["Privileged"] = True
    with pytest.raises(backend.DockerError, match="privileges"):
        run(True)


def test_never_mount_home_or_root():
    for path in ("/", str(Path.home())):
        with pytest.raises(backend.DockerError, match="folder"):
            backend.ProjectContainer(runtime.IMAGE, path, None)


@pytest.mark.parametrize("command", ["rm -r ~", "rm -r /", 'rm -R "$HOME"', "rm -rf /workspace",
                                     "mkfs.ext4 /dev/sample", "find / -delete", "reboot",
                                     "echo test && rm -r ~/*", "dd if=data of=/dev/sample"])
def test_critical_blocks_even_with_full_access(command):
    with pytest.raises(PermissionDenied):
        PermissionManager("auto").authorize_bash(command)


def test_ask_or_full_access_for_installs():
    asked = []
    def allow(kind, text):
        asked.append((kind, text))
        return True
    for cmd in ("apt-get update && apt-get install -y golang", "pip install pytest",
                "npm ci", "go get example.com/tool", "cargo install tool"):
        assert classify_command(cmd) == Decision.ASK
        PermissionManager("interactive", allow).authorize_bash(cmd)
        assert asked.pop() == ("install dependencies", cmd)
        PermissionManager("auto", allow).authorize_bash(cmd)
        assert not asked


def test_approval_argument_change_reason_and_withdrawal(tmp_path):
    from lintel_harness.watch.studio import approval_stamp, write_json

    studio = Studio(tmp_path / "projects")
    state = studio.create({"workspace": str(tmp_path)})
    sid = state["id"]
    studio.workers.add(sid)
    state.update(status="running", current="c"*32)
    studio.save(state)
    path = studio.folder(sid) / "question.json"
    q = dict(id="a"*32, kind="approve", text="first", whole=True, t=time.time()-4)
    stamp = approval_stamp(q)
    write_json(path, {**q, "text": "changed"})
    with pytest.raises(ValueError, match="Arguments changed"):
        studio.answer(sid, dict(id=q["id"], yes=True, stamp=stamp))
    studio.answer(sid, dict(id=q["id"], yes=False, reason="Needs review"))
    entry = studio.session(sid)["approvals"][-1]
    assert entry["reason"] == "Needs review" and entry["wait"] >= 4
    write_json(path, {**q, "id": "b"*32})
    studio.cancel(sid)
    assert studio.session(sid)["approvals"][-1]["decision"] == "Withdrawn"
    assert not path.exists()


def test_workspace_task_approval_only_accepts_current_question(tmp_path):
    studio = Studio(tmp_path / "projects")
    state = studio.create({"workspace": str(tmp_path)})
    sid = state["id"]
    studio.workers.add(sid)
    state.update(status="running", pid=os.getpid(), pinned=True)
    studio.save(state)
    result = []
    ask = task_approval(studio.folder(sid))
    t = threading.Thread(target=lambda: result.append(ask("install", "pip install pytest")),
                         daemon=True)
    t.start()
    for _ in range(100):
        if question := studio.question(state):
            break
        time.sleep(0.02)
    assert question["whole"] and "pytest" in question["text"]
    assert studio.listing()[0]["status"] == "Approval needed"
    with pytest.raises(ValueError):
        studio.answer(sid, {"id": "stale", "yes": True})
    other = Studio(studio.base)
    row = other.listing()[0]
    assert row["status"] == "Approval needed" and row["pinned"]
    with pytest.raises(ValueError, match="Workspace running it"):
        other.cancel(sid)
    assert studio.session(sid)["status"] == "running"
    other.answer(sid, {"id": question["id"], "yes": True})
    other.close()
    t.join(timeout=3)
    assert result == [True] and not studio.question(state)


@pytest.mark.skipif(os.getenv("LINTEL_DOCKER_TEST") != "1", reason="opt-in live Docker engine")
def test_real_docker_reuse_and_local_port(tmp_path):
    folder = str(tmp_path)
    name = backend.project_name(folder, runtime.IMAGE)
    try:
        original = None
        for step in range(2):
            env = backend.ProjectContainer(runtime.IMAGE, folder, lambda *_, i=step: not i)
            try:
                if step:
                    assert env.container == original
                else:
                    original = env.container
                    assert env.exec_agent("touch /opt/tool && echo test > output").exit_code == 0
                assert env.exec_agent("test -f /opt/tool && test -f output").exit_code == 0
                assert backend.docker("port", name, "8080/tcp").startswith("127.0.0.1:")
            finally:
                env.close()
        assert (tmp_path / "output").read_text().strip() == "test"
    finally:
        subprocess.run(["docker", "rm", "-f", name], check=False)


def test_docker_is_not_ready_on_desktop_startup_error(monkeypatch):
    monkeypatch.setattr(runtime.shutil, "which", lambda _: "/bin/docker")
    monkeypatch.setattr(runtime, "docker", lambda *a, **kw: "request returned 500")
    assert runtime.probe()["status"] == "stopped"


def test_delivery_uses_same_container_or_direct_local_server(tmp_path):
    from lintel_harness.delivery import delivery

    (tmp_path / "index.html").write_text("test")
    state = {"workspace": str(tmp_path), "image": runtime.IMAGE}
    local = delivery(state)["command"]
    assert "docker" not in local and "--bind 127.0.0.1" in local
    container = delivery({**state, "execution": "docker"})["command"]
    name = backend.project_name(str(tmp_path), runtime.IMAGE)
    assert f"docker port {name} 8080/tcp" in container
    assert "http://" in container and "--bind 0.0.0.0" in container
    assert "docker stop" in container and "State.Running" in container
    subprocess.run(["sh", "-n", "-c", container], check=True)


@pytest.mark.parametrize("previous,current,expected", [
    ("auto", "ask", "interactive"), ("interactive", "full", "interactive"),
    ("deny", "full", "deny"), ("auto", "full", "auto")])
def test_feedback_uses_current_and_original_limits(monkeypatch, previous, current, expected):
    monkeypatch.setenv("LINTEL_ACCESS", current)
    original = {"options": {"approval": previous, "execution": "local"}}
    assert Studio.feedback_options(original)["approval"] == expected
    monkeypatch.setenv("LINTEL_EXECUTION", "docker")
    assert Studio.feedback_options(original)["approval"] != "auto"
    assert original["options"]["approval"] == previous


def preview_session(tmp_path):
    from lintel_harness.delivery import launch

    ws = tmp_path / "web"
    ws.mkdir()
    (ws / "index.html").write_text("Welcome")
    studio = Studio(tmp_path / "projects")
    state = studio.create({"workspace": str(ws)})
    run = "a" * 32
    options = studio.options({"mode": "project", "execution": "docker", "approval": "interactive"})
    state.update(status="completed", current=run, messages=[
        {"id": run, "role": "user", "options": options},
        {"id": "b" * 32, "role": "assistant", "run": run,
         "delivery": {"preview_command": launch(ws, True)}}])
    studio.save(state)
    return studio, state, {"action": "start", "run": run}


def test_preview_requires_latest_docker_project_and_current_command(tmp_path):
    studio, state, body = preview_session(tmp_path)
    sid = state["id"]
    with pytest.raises(ValueError, match="latest"):
        studio.preview_action(sid, {**body, "run": "old"})
    for key, value in [("approval", "deny"), ("execution", "local"), ("mode", "task")]:
        options = state["messages"][0]["options"]
        previous = options[key]
        options[key] = value
        studio.save(state)
        with pytest.raises(ValueError, match="No Docker preview"):
            studio.preview_action(sid, body)
        options[key] = previous
    studio.save(state)
    (Path(state["workspace"]) / "index.html").unlink()
    with pytest.raises(ValueError, match="changed"):
        studio.preview_action(sid, body)
    assert not studio.previews


def test_preview_missing_container_never_downloads(tmp_path, monkeypatch):
    studio, state, body = preview_session(tmp_path)
    calls = []
    monkeypatch.setattr(backend, "docker", lambda *args, **kw: calls.append(args[0]) or "")
    sid = state["id"]
    studio.preview_action(sid, body)
    studio.previews[sid].worker.join(timeout=3)
    result = studio.preview_status(sid, body["run"])
    assert calls == ["ps"] and result["state"] == "error"
    assert "missing" in result["message"]


def test_stop_preview_during_start_and_repeated_clicks(tmp_path, monkeypatch):
    from lintel_harness.watch.preview import Preview

    ready = threading.Event()
    release = threading.Event()
    studio, state, body = preview_session(tmp_path)
    sid = state["id"]

    def wait(self):
        ready.set()
        release.wait(5)
        self.status = {"state": "stopped"}

    monkeypatch.setattr(Preview, "_serve", wait)
    try:
        studio.preview_action(sid, body)
        assert ready.wait(2)
        first = studio.previews[sid]
        studio.preview_action(sid, body)
        assert studio.previews[sid] is first
        with pytest.raises(ValueError, match="preview"):
            studio.remove(sid)
        state["queue"] = ["c" * 32]
        studio.save(state)
        studio.preview_action(sid, {**body, "action": "stop"})
        assert studio.preview_status(sid, body["run"])["state"] == "stopping"
    finally:
        release.set()
        studio.close()
    assert not first.worker.is_alive()


@pytest.mark.skipif(os.getenv("LINTEL_DOCKER_TEST") != "1", reason="opt-in live Docker engine")
def test_real_preview_ready_stops_before_next_build_and_on_shutdown(tmp_path):
    from urllib.request import urlopen

    studio, state, body = preview_session(tmp_path)
    workspace, sid = state["workspace"], state["id"]
    name = backend.project_name(workspace, runtime.IMAGE)
    try:
        backend.ProjectContainer(runtime.IMAGE, workspace, lambda *_: True).close()
        for index in range(2):
            studio.preview_action(sid, body)
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                result = studio.preview_status(sid, body["run"])
                if result["state"] != "starting":
                    break
                time.sleep(0.1)
            assert result["state"] == "ready", result
            with urlopen(result["url"], timeout=3) as response:
                assert response.read() == b"Welcome"
            if index == 0:
                studio.stop_previews(workspace)
            else:
                studio.close()
            assert backend.docker("inspect", "--format", "{{.State.Running}}", name) == "false"
    finally:
        studio.close()
        subprocess.run(["docker", "rm", "-f", name], check=False)
