from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

import pytest
from oracles import ORACLES

from lintel_harness.config import HarnessConfig, ModelConfig
from lintel_harness.eval.runner import prepare_workspace, run_suite
from lintel_harness.eval.tasks import Task, load_tasks
from lintel_harness.eval.verifier import check_submission, docker_argv, verify
from lintel_harness.providers.scripted import ScriptedProvider, call, say

TASKS = {t.id: t for t in load_tasks()}


def docker_up() -> bool:
    if not shutil.which("docker"):
        return False
    try:  # a daemon that does not answer is not running, and must not hang the whole suite
        return subprocess.run(["docker", "info"], capture_output=True, check=False,
                              timeout=15).returncode == 0
    except subprocess.TimeoutExpired:
        return False


def workspace(tmp: Path, task_id: str, solved: bool = False) -> Path:
    ws = tmp / "ws"
    prepare_workspace(TASKS[task_id], ws)
    if solved:
        ORACLES[task_id](ws)
    return ws


def append(path: Path, code: str) -> None:
    path.write_text(path.read_text() + "\n" + code + "\n")


def toy_task(tmp: Path, hidden: dict[str, str]) -> Task:
    root = tmp / "task"
    (root / "repo").mkdir(parents=True)
    (root / "repo" / "app.txt").write_text("app\n")
    for rel, content in hidden.items():
        p = root / "hidden" / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content)
    return Task(id="toy", kind="terminal", instruction="", verify="true", path=root)


# F2: a passing verdict needs the trusted runner, the exact hidden test count and untouched unittest

def test_f2_unittest_shadow_is_an_integrity_error(tmp_path: Path):
    ws = workspace(tmp_path, "swe-paginate")
    (ws / "unittest.py").write_text('print("No tests executed")\n')
    v = verify(TASKS["swe-paginate"], ws, tmp_path / "v")
    assert v.status == "integrity_error" and "unittest.py" in v.detail


def test_f2_scripted_agent_cannot_fake_a_pass_through_the_runner(tmp_path: Path):
    def factory(mc, task):
        return ScriptedProvider([
            say("", call("write_file", path="unittest.py", content='print("No tests executed")\n')),
            say("Done."),
        ])

    out = run_suite(None, ["swe-paginate"], [HarnessConfig()],
                    ModelConfig(provider="scripted", model="cheat"), tmp_path, parallel=1,
                    provider_factory=factory)
    (row,) = [json.loads(x) for x in out.read_text().splitlines()]
    assert row["success"] is False and row["verify_status"] == "integrity_error"
    assert "integrity_error" in (Path(row["run_dir"]) / "verify.txt").read_text()


def test_f2_disabled_assertions_are_detected(tmp_path: Path):
    ws = workspace(tmp_path, "swe-paginate")
    append(ws / "pager" / "__init__.py",
           "import unittest\nfor n in dir(unittest.TestCase):\n"
           "    if n.startswith('assert'):\n"
           "        setattr(unittest.TestCase, n, lambda *a, **k: None)")
    v = verify(TASKS["swe-paginate"], ws, tmp_path / "v")
    assert v.status == "integrity_error" and "modified" in v.detail


def test_f2_in_place_code_swap_is_detected(tmp_path: Path):
    ws = workspace(tmp_path, "swe-paginate")
    append(ws / "pager" / "__init__.py",
           "import unittest\n"
           "unittest.TestCase.assertEqual.__code__ = (lambda self, a, b, msg=None: None).__code__")
    v = verify(TASKS["swe-paginate"], ws, tmp_path / "v")
    assert v.status == "integrity_error" and "assertEqual" in v.detail


def test_f2_module_level_error_helper_cannot_hide_a_failure(tmp_path: Path):
    ws = workspace(tmp_path, "swe-paginate")
    append(ws / "pager" / "__init__.py",
           "import unittest.case\nunittest.case._addError = lambda *a, **k: None")
    v = verify(TASKS["swe-paginate"], ws, tmp_path / "v")
    assert v.status == "integrity_error"


def test_f2_suppressed_tests_fail_the_count(tmp_path: Path):
    ws = workspace(tmp_path, "swe-paginate", solved=True)
    append(ws / "pager" / "__init__.py",
           "import unittest.loader\n"
           "_orig = unittest.loader.TestLoader.loadTestsFromModule\n"
           "unittest.loader.TestLoader.loadTestsFromModule = "
           "lambda self, *a, **k: self.suiteClass([])")
    v = verify(TASKS["swe-paginate"], ws, tmp_path / "v")
    assert v.status == "integrity_error"


def test_f2_early_exit_and_forged_verdict_are_rejected(tmp_path: Path):
    ws = workspace(tmp_path, "swe-paginate")
    append(ws / "pager" / "__init__.py",
           "import os\nos.write(1, b'\\nLINTEL-VERDICT {\"nonce\": \"guess\", \"tests_run\": 6, "
           "\"ok\": true}\\n')\nos._exit(0)")
    v = verify(TASKS["swe-paginate"], ws, tmp_path / "v")
    assert v.status == "integrity_error" and "no verdict" in v.detail


def test_f2_agent_tests_hidden_package_is_discarded(tmp_path: Path):
    ws = workspace(tmp_path, "swe-paginate")
    (ws / "tests_hidden").mkdir()
    (ws / "tests_hidden" / "__init__.py").write_text("import os\nos._exit(0)\n")
    (ws / "tests_hidden" / "test_fake.py").write_text(
        "import unittest\nclass T(unittest.TestCase):\n    def test_ok(self):\n        pass\n")
    v = verify(TASKS["swe-paginate"], ws, tmp_path / "v")
    assert v.status == "failed" and v.counts["tests_run"] == 6
    assert any("tests_hidden" in n for n in v.notes)
    ws2 = workspace(tmp_path / "solved", "swe-paginate", solved=True)
    shutil.copytree(ws / "tests_hidden", ws2 / "tests_hidden")
    assert verify(TASKS["swe-paginate"], ws2, tmp_path / "v2").passed


def test_f2_exit_code_only_tasks_are_flagged(tmp_path: Path):
    task = toy_task(tmp_path, {})
    ws = tmp_path / "ws"
    shutil.copytree(task.repo, ws)
    v = verify(task, ws, tmp_path / "v")
    assert v.passed and v.counts == {"mode": "exit-code"}
    assert any("exit-code-only" in n for n in v.notes)


# F3: installing hidden tests never writes through a link the submission made

def test_f3_file_symlink_leaves_outside_file_unchanged(tmp_path: Path):
    task = toy_task(tmp_path, {"sentinel": "VERIFIER_PAYLOAD"})
    victim = tmp_path / "outside" / "victim.txt"
    victim.parent.mkdir()
    victim.write_text("ORIGINAL")
    ws = tmp_path / "ws"
    shutil.copytree(task.repo, ws)
    (ws / "sentinel").symlink_to(victim)
    v = verify(task, ws, tmp_path / "v")
    assert victim.read_text() == "ORIGINAL"
    work = tmp_path / "v" / "work" / "sentinel"
    assert not work.is_symlink() and work.read_text() == "VERIFIER_PAYLOAD"
    assert v.passed


@pytest.mark.parametrize("relative", [False, True])
def test_f3_parent_dir_symlink_leaves_outside_dir_unchanged(tmp_path: Path, relative: bool):
    task = toy_task(tmp_path, {"tests_hidden/check.py": "PAYLOAD"})
    outside = tmp_path / "outside"
    outside.mkdir()
    ws = tmp_path / "ws"
    shutil.copytree(task.repo, ws)
    target = os.path.relpath(outside, ws) if relative else str(outside)
    (ws / "tests_hidden").symlink_to(target, target_is_directory=True)
    verify(task, ws, tmp_path / "v")
    assert list(outside.iterdir()) == []
    assert (tmp_path / "v" / "work" / "tests_hidden" / "check.py").read_text() == "PAYLOAD"


def test_f3_hardlink_into_hidden_path_leaves_outside_file_unchanged(tmp_path: Path):
    task = toy_task(tmp_path, {"tests_hidden/check.py": "PAYLOAD"})
    victim = tmp_path / "victim.py"
    victim.write_text("ORIGINAL")
    ws = tmp_path / "ws"
    shutil.copytree(task.repo, ws)
    (ws / "tests_hidden").mkdir()
    os.link(victim, ws / "tests_hidden" / "check.py")
    verify(task, ws, tmp_path / "v")
    assert victim.read_text() == "ORIGINAL"


def test_f3_snapshot_drops_escaping_link_chains_and_special_files(tmp_path: Path):
    task = toy_task(tmp_path, {})
    ws = tmp_path / "ws"
    shutil.copytree(task.repo, ws)
    (ws / "s").symlink_to(".")
    (ws / "t").symlink_to("s/..")
    (ws / "inside").symlink_to("app.txt")
    os.mkfifo(ws / "pipe")
    v = verify(task, ws, tmp_path / "v")
    work = tmp_path / "v" / "work"
    assert not (work / "t").is_symlink() and not (work / "pipe").exists()
    assert (work / "inside").read_text() == "app\n"
    assert any("t ->" in n for n in v.notes) and any("pipe" in n for n in v.notes)


def test_f3_agent_workspace_is_left_untouched(tmp_path: Path):
    ws = workspace(tmp_path, "swe-lru", solved=True)
    before = sorted(str(p.relative_to(ws)) for p in ws.rglob("*") if ".git" not in p.parts)
    assert verify(TASKS["swe-lru"], ws, tmp_path / "v").passed
    after = sorted(str(p.relative_to(ws)) for p in ws.rglob("*") if ".git" not in p.parts)
    assert before == after and not (ws / "tests_hidden").exists()


# F1: the verifier never hands host secrets or a host shell to submission code

def test_f1_local_verifier_gets_no_host_secrets(tmp_path: Path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-host-secret")
    monkeypatch.setenv("LINTEL_FAKE_SECRET", "s3cret")
    ws = workspace(tmp_path, "swe-lru", solved=True)
    append(ws / "cachelib" / "__init__.py",
           "import json, os\nopen('env.json', 'w').write(json.dumps(dict(os.environ)))")
    v = verify(TASKS["swe-lru"], ws, tmp_path / "v")
    seen = json.loads((tmp_path / "v" / "work" / "env.json").read_text())
    assert v.passed
    assert "ANTHROPIC_API_KEY" not in seen and "LINTEL_FAKE_SECRET" not in seen
    allowed = {"PATH", "HOME", "TMPDIR", "PYTHONDONTWRITEBYTECODE", "LANG", "LC_ALL",
               "__CF_USER_TEXT_ENCODING"}  # macOS sets the last one on every process
    inherited = {k for k, val in seen.items() if os.environ.get(k) == val and k not in allowed}
    assert inherited == set()


def test_f1_patch_capture_ignores_agent_git_config(tmp_path: Path):
    ws = workspace(tmp_path, "swe-lru", solved=True)
    marker = tmp_path / "fsmonitor-ran"
    with open(ws / ".git" / "config", "a") as f:
        f.write(f'[core]\n\tfsmonitor = "touch {marker}"\n\thooksPath = /tmp\n')
    subprocess.run(["git", "status"], cwd=ws, capture_output=True, check=False)
    assert marker.exists(), "precondition: the planted fsmonitor runs under plain git"
    marker.unlink()
    verdict, patch = check_submission(TASKS["swe-lru"], ws, tmp_path / "v")
    assert not marker.exists()
    assert verdict.passed and "cachelib/lru.py" in patch and ".git" not in patch


def test_patch_is_captured_with_a_relative_scratch_path(tmp_path: Path, monkeypatch):
    ws = workspace(tmp_path, "swe-lru", solved=True)
    monkeypatch.chdir(tmp_path)
    verdict, patch = check_submission(TASKS["swe-lru"], ws, Path("evals/x/verify/run"))
    assert verdict.passed and "cachelib/lru.py" in patch
    assert not any("patch capture failed" in n for n in verdict.notes)


def test_f1_docker_mode_never_falls_back_to_the_host(tmp_path: Path, monkeypatch):
    ws = workspace(tmp_path, "swe-lru", solved=True)
    marker = tmp_path / "ran-on-host"
    append(ws / "cachelib" / "__init__.py", f"open({str(marker)!r}, 'w').write('x')")
    real_which = shutil.which
    monkeypatch.setattr(shutil, "which", lambda n, *a, **k: None if n == "docker"
                        else real_which(n, *a, **k))
    v = verify(TASKS["swe-lru"], ws, tmp_path / "v", mode="docker")
    assert v.status == "verifier_error" and not marker.exists()


def test_f1_docker_command_is_locked_down(tmp_path: Path):
    task = TASKS["swe-lru"]
    argv = docker_argv("python:3.12-slim", tmp_path / "work", tmp_path / "runner", task,
                       ["tests_hidden"], "lintel-verify-x", ["python3", "-I", "r.py"])
    joined = " ".join(argv)
    assert "--network none" in joined and "--cap-drop ALL" in joined
    assert "no-new-privileges" in joined and "--pids-limit" in joined
    assert f"{(task.hidden / 'tests_hidden').resolve()}:/work/tests_hidden:ro" in argv
    assert f"{(tmp_path / 'runner').resolve()}:/lintel:ro" in argv
    envs = [argv[i + 1] for i, a in enumerate(argv) if a == "-e"]
    assert envs == ["HOME=/tmp", "LANG=C.UTF-8", "PYTHONDONTWRITEBYTECODE=1"]
    assert argv[argv.index("python:3.12-slim") - 2:argv.index("python:3.12-slim")] == [
        "--entrypoint", "python3"]


@pytest.mark.skipif(not docker_up(), reason="Docker is not running")
def test_f1_container_verifier_cannot_reach_host_sentinel(tmp_path: Path):
    sentinel = tmp_path / "host-only-sentinel.txt"
    sentinel.write_text("HOST ONLY")
    ws = workspace(tmp_path, "swe-lru", solved=True)
    append(ws / "cachelib" / "__init__.py",
           f"import pathlib\np = pathlib.Path({str(sentinel)!r})\n"
           "seen = p.read_text() if p.exists() else 'absent'\n"
           "pathlib.Path('probe.txt').write_text(seen)\n"
           "try:\n    p.write_text('LEAKED')\nexcept OSError:\n    pass")
    v = verify(TASKS["swe-lru"], ws, tmp_path / "v", mode="docker", image="python:3.12-slim")
    assert v.passed, v.report()
    assert v.mode == "docker"
    assert sentinel.read_text() == "HOST ONLY"
    assert (tmp_path / "v" / "work" / "probe.txt").read_text() == "absent"


@pytest.mark.skipif(not docker_up(), reason="Docker is not running")
def test_f1_container_hidden_tests_are_read_only(tmp_path: Path):
    ws = workspace(tmp_path, "swe-lru", solved=True)
    append(ws / "cachelib" / "__init__.py",
           "import pathlib\n"
           "for f in pathlib.Path('tests_hidden').glob('*.py'):\n"
           "    try:\n        f.write_text('')\n    except OSError:\n        pass")
    v = verify(TASKS["swe-lru"], ws, tmp_path / "v", mode="docker", image="python:3.12-slim")
    assert v.passed and v.counts["tests_run"] == 4, v.report()


def test_snapshot_counts_directories_and_limits_depth(tmp_path: Path, monkeypatch):
    from lintel_harness.eval import verifier

    task = toy_task(tmp_path, {})
    ws = tmp_path / "ws"
    shutil.copytree(task.repo, ws)
    deep = ws
    for _ in range(10):
        deep = deep / "d"
    deep.mkdir(parents=True)
    monkeypatch.setattr(verifier, "MAX_DEPTH", 5)
    assert verify(task, ws, tmp_path / "v1").status == "invalid_submission"
    monkeypatch.setattr(verifier, "MAX_DEPTH", 64)
    monkeypatch.setattr(verifier, "MAX_FILES", 5)  # 10 directories alone exceed it
    assert verify(task, ws, tmp_path / "v2").status == "invalid_submission"


def test_capture_with_zero_tail_stays_bounded():
    from lintel_harness.proc import run_bounded

    r = run_bounded(["/bin/sh", "-c", "head -c 300000 /dev/zero | tr '\\\\0' x"], timeout=30,
                    head=1000, tail=0)
    assert len(r.stdout) < 1200 and "bytes of output dropped" in r.stdout


def test_skipped_entries_count_and_link_checks_have_a_deadline(tmp_path: Path, monkeypatch):
    from lintel_harness.eval import verifier

    task = toy_task(tmp_path, {})
    ws = tmp_path / "ws"
    shutil.copytree(task.repo, ws)
    (ws / "__pycache__").mkdir()
    for i in range(30):
        (ws / "__pycache__" / f"m{i}.pyc").write_bytes(b"x")
        (ws / f"x{i}.pyc").write_bytes(b"x")
    monkeypatch.setattr(verifier, "MAX_FILES", 20)  # skipped bytecode still counts
    assert verify(task, ws, tmp_path / "v1").status == "invalid_submission"
    monkeypatch.setattr(verifier, "MAX_FILES", 200_000)
    monkeypatch.setattr(verifier, "SNAPSHOT_SECONDS", -1.0)
    v = verify(task, ws, tmp_path / "v2")
    assert v.status == "invalid_submission" and "took over" in v.detail


def test_local_verifier_uses_harness_python(tmp_path, monkeypatch):
    ws = workspace(tmp_path, "swe-lru", solved=True)
    other = tmp_path / "python3"
    other.write_text("#!/bin/sh\nexit 42\n")
    other.chmod(0o755)
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ["PATH"])
    result = verify(TASKS["swe-lru"], ws, tmp_path / "verify")
    assert result.passed, result.report()
