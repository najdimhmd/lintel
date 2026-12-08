from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

from lintel_harness.config import HarnessConfig, ModelConfig
from lintel_harness.environments.docker import DockerEnvironment
from lintel_harness.eval.runner import run_suite
from lintel_harness.providers.scripted import ScriptedProvider, call, say

IMAGE = "python:3.12-slim"


def docker_up() -> bool:
    if not shutil.which("docker"):
        return False
    try:  # a daemon that does not answer is not running, and must not hang the whole suite
        return subprocess.run(["docker", "info"], capture_output=True, check=False,
                              timeout=15).returncode == 0
    except subprocess.TimeoutExpired:
        return False


pytestmark = pytest.mark.skipif(not docker_up(), reason="Docker is not running")


@pytest.fixture
def box(tmp_path: Path):
    host = tmp_path / "ws"
    host.mkdir()
    env = DockerEnvironment(IMAGE, host_dir=str(host))
    yield env, host
    env.close()


def test_large_files_round_trip_intact(box):
    env, host = box
    blob = os.urandom(400_000)
    (host / "in.bin").write_bytes(blob)
    assert env.read_bytes("/workspace/in.bin") == blob
    env.write_bytes("/workspace/sub/out.bin", blob[::-1])
    assert (host / "sub" / "out.bin").read_bytes() == blob[::-1]
    st = env.stat("/workspace/in.bin")
    assert st.is_file and st.size == 400_000
    names = {e.path for e in env.list_tree("/workspace", True)}
    assert {"in.bin", "sub", "sub/out.bin"} <= names


def test_shell_search_and_realpath(box):
    env, host = box
    (host / "a.py").write_text("x = 1\n# TODO fix\n")
    (host / "link").symlink_to("a.py")
    assert env.grep("TODO", "/workspace", None, True, 10) == ["/workspace/a.py\x002:# TODO fix"]
    assert env.realpath("/workspace/link") == "/workspace/a.py"
    r = env.exec("python3 -c 'print(6 * 7)'", timeout=60)
    assert r.exit_code == 0 and r.stdout.strip() == "42"


def test_write_through_a_swapped_link_cannot_leave_the_workspace(box):
    env, _ = box
    env.exec("echo outside > /tmp/victim && ln -s /tmp/victim /workspace/esc", timeout=30)
    with pytest.raises(PermissionError):
        env.write_bytes("/workspace/esc", b"pwned\n")
    assert env.exec("cat /tmp/victim", timeout=30).stdout == "outside\n"


def _live(env) -> list[str]:
    """Command lines of live (non-zombie) processes in the container."""
    probe = ('for p in /proc/[0-9]*; do s=$(cut -d" " -f3 "$p/stat" 2>/dev/null); '
             '[ -n "$s" ] && [ "$s" != Z ] && tr "\\0" " " < "$p/cmdline" && echo; done')
    return env.exec(probe, timeout=30).stdout.splitlines()


def _running(env, cmd: str) -> bool:
    return any(line.strip() == cmd for line in _live(env))


def test_timeout_kills_the_command_inside_the_container(box):
    env, _ = box
    subprocess.run(["docker", "exec", "-d", env.name, "sleep", "77"], check=True)
    assert _running(env, "sleep 77")  # control: the probe sees a process the harness did not start
    t0 = time.monotonic()
    r = env._run("sleep 300 & sleep 300", None, 2, bounded=True)
    assert r.timed_out and time.monotonic() - t0 < 30
    deadline = time.monotonic() + 10
    while _running(env, "sleep 300") and time.monotonic() < deadline:
        time.sleep(0.2)
    assert not _running(env, "sleep 300")
    assert _running(env, "sleep 77")  # the tagged kill only hit the timed-out command


def test_agent_output_is_bounded_but_reads_are_not(box):
    env, host = box
    r = env.exec("python3 -c 'print(\"z\" * 5_000_000)'", timeout=60)
    assert r.exit_code == 0 and len(r.stdout) < 80_000 and "bytes of output dropped" in r.stdout
    (host / "big.txt").write_bytes(b"q" * 3_000_000)
    assert env.read_bytes("/workspace/big.txt") == b"q" * 3_000_000


def test_eval_runs_agent_and_verifier_in_containers(tmp_path: Path):
    fixed = ("def paginate(items, page, per_page=10):\n"
             "    if page < 1 or per_page < 1:\n        raise ValueError('bad')\n"
             "    return items[(page - 1) * per_page:page * per_page], "
             "-(-len(items) // per_page)\n")

    def factory(mc, task):
        return ScriptedProvider([
            say("", call("read_file", path="pager/core.py")),
            say("", call("bash", command="python3 -c 'import platform; print(platform.system())'")),
            say("", call("write_file", path="pager/core.py", content=fixed, overwrite=True)),
            say("Fixed."),
        ])

    out = run_suite(None, ["swe-paginate"], [HarnessConfig()],
                    ModelConfig(provider="scripted", model="solver"), tmp_path, parallel=1,
                    env_kind="docker", docker_image=IMAGE, provider_factory=factory)
    (row,) = [json.loads(x) for x in out.read_text().splitlines()]
    assert row["success"] is True and row["verify_status"] == "passed", row
    verify = (Path(row["run_dir"]) / "verify.txt").read_text()
    assert "verified in: docker" in verify and '"tests_run": 6' in verify
    turns = (Path(row["run_dir"]) / "turns.jsonl").read_text()
    assert "Linux" in turns  # the agent's bash really ran in the container
    assert row["env"] == {"kind": "docker", "image": IMAGE}


def test_inner_timeout_also_kills_detached_descendants(box):
    env, _ = box
    cmd = ("python3 -c \"import subprocess; subprocess.Popen(['sleep', '301'], "
           "start_new_session=True)\"; sleep 300")
    r = env.exec(cmd, timeout=2)
    assert r.timed_out
    deadline = time.monotonic() + 10
    while _running(env, "sleep 301") and time.monotonic() < deadline:
        time.sleep(0.2)
    assert not _running(env, "sleep 301") and not _running(env, "sleep 300")
