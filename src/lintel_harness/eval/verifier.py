"""Isolated verification: snapshot the submission, install hidden tests, run a trusted check."""

from __future__ import annotations

import json
import os
import secrets
import shutil
import stat
import subprocess
import sys
import tempfile
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..proc import killpg, run_bounded
from .tasks import Task

RUNNER = Path(__file__).with_name("verify_runner.py")
MARK = "LINTEL-VERDICT "
STARTED = "lintel verifier started"
SKIP_DIRS = {".git", "__pycache__"}
MAX_BYTES = 2 << 30
MAX_FILES = 200_000  # files, directories and links together
MAX_DEPTH = 64
SNAPSHOT_SECONDS = 300.0
MAX_PATCH = 20 << 20
HEAD, TAIL = 16_000, 48_000


class SubmissionError(Exception):
    pass


@dataclass
class Verdict:
    # passed | failed | integrity_error | invalid_submission | timeout | verifier_error
    status: str
    detail: str = ""
    output: str = ""
    notes: list[str] = field(default_factory=list)
    counts: dict[str, Any] = field(default_factory=dict)
    mode: str = "local"

    @property
    def passed(self) -> bool:
        return self.status == "passed"

    def report(self) -> str:
        lines = [f"status: {self.status}", f"verified in: {self.mode}"]
        if self.detail:
            lines.append(f"detail: {self.detail}")
        if self.counts:
            lines.append(f"counts: {json.dumps(self.counts)}")
        lines += [f"note: {n}" for n in self.notes]
        return "\n".join(lines) + "\n\n" + self.output


def _budget(b: dict[str, Any], size: int, entry: bool = True) -> None:
    b["files"] += int(entry)
    b["bytes"] += size
    if b["files"] > MAX_FILES or b["bytes"] > MAX_BYTES:
        raise SubmissionError(f"submission exceeds {MAX_FILES} entries or {MAX_BYTES >> 30} GiB")
    if time.monotonic() > b["deadline"]:
        raise SubmissionError(f"copying the submission took over {SNAPSHOT_SECONDS:.0f}s")


def _copy_dir(dir_fd: int, dst: Path, rel: str, notes: list[str], b: dict[str, Any]) -> None:
    if rel.count("/") > MAX_DEPTH:
        raise SubmissionError(f"submission is nested deeper than {MAX_DEPTH} directories")
    names: list[str] = []
    with os.scandir(dir_fd) as it:
        for e in it:  # every entry counts, read incrementally, so a huge folder stops early
            _budget(b, 0)
            names.append(e.name)
    for name in sorted(names):
        if time.monotonic() > b["deadline"]:  # links and special files cost time too
            raise SubmissionError(f"copying the submission took over {SNAPSHOT_SECONDS:.0f}s")
        relp = rel + name
        st = os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
        target = dst / name
        if stat.S_ISDIR(st.st_mode):
            if name in SKIP_DIRS:
                continue
            fd = os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=dir_fd)
            try:
                target.mkdir()
                _copy_dir(fd, target, relp + "/", notes, b)
            finally:
                os.close(fd)
        elif stat.S_ISREG(st.st_mode):
            if name.endswith(".pyc"):
                continue
            _budget(b, st.st_size, entry=False)
            # non-blocking open, then check what was opened: a pipe swapped in cannot hang us
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dir_fd)
            if not stat.S_ISREG(os.fstat(fd).st_mode):
                os.close(fd)
                notes.append(f"dropped {relp} (it stopped being a regular file during the copy)")
                continue
            with os.fdopen(fd, "rb") as src, open(target, "xb") as out:
                left = st.st_size + 1
                while chunk := src.read(min(1 << 20, left)):
                    left -= len(chunk)
                    out.write(chunk)
                    if time.monotonic() > b["deadline"]:  # a slow source cannot stretch the cap
                        raise SubmissionError(
                            f"copying the submission took over {SNAPSHOT_SECONDS:.0f}s")
                if left <= 0:
                    raise SubmissionError(f"{relp} kept growing while it was copied")
            os.chmod(target, (stat.S_IMODE(st.st_mode) & 0o755) | 0o600)
        elif stat.S_ISLNK(st.st_mode):
            link = os.readlink(name, dir_fd=dir_fd)
            if os.path.isabs(link):
                notes.append(f"dropped symlink {relp} -> {link} (absolute)")
            else:
                os.symlink(link, target)
        else:
            notes.append(f"dropped special file {relp}")


def _drop_escaping_links(root: Path, notes: list[str], deadline: float) -> None:
    real = os.path.realpath(root)
    while True:
        bad = []
        for dirpath, dirnames, filenames in os.walk(root):
            for name in dirnames + filenames:
                if time.monotonic() > deadline:
                    raise SubmissionError(
                        f"checking the submission took over {SNAPSHOT_SECONDS:.0f}s")
                p = os.path.join(dirpath, name)
                if os.path.islink(p):
                    r = os.path.realpath(p)
                    if os.path.commonpath([real, r]) != real:
                        bad.append(p)
        if not bad:
            return
        for p in bad:
            if time.monotonic() > deadline:
                raise SubmissionError(
                    f"checking the submission took over {SNAPSHOT_SECONDS:.0f}s")
            notes.append(f"dropped symlink {os.path.relpath(p, root)} -> {os.readlink(p)} "
                         "(resolves outside the submission)")
            os.unlink(p)


def take_snapshot(ws: Path, work: Path) -> list[str]:
    """Copy files, dirs and in-tree symlinks; skips .git, bytecode and special files."""
    notes: list[str] = []
    work.mkdir(parents=True)
    try:
        fd = os.open(ws, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError as e:
        raise SubmissionError(f"workspace is not a plain directory: {e}") from e
    try:
        deadline = time.monotonic() + SNAPSHOT_SECONDS
        _copy_dir(fd, work, "", notes, {"files": 0, "bytes": 0, "deadline": deadline})
    finally:
        os.close(fd)
    _drop_escaping_links(work, notes, deadline)
    return notes


def _lstat(name: str, dir_fd: int) -> os.stat_result | None:
    try:
        return os.stat(name, dir_fd=dir_fd, follow_symlinks=False)
    except FileNotFoundError:
        return None


def _remove(name: str, dir_fd: int) -> bool:
    st = _lstat(name, dir_fd)
    if st is None:
        return False
    if stat.S_ISDIR(st.st_mode):
        shutil.rmtree(name, dir_fd=dir_fd)
    else:
        os.unlink(name, dir_fd=dir_fd)
    return True


def _open_dir(name: str, dir_fd: int) -> int:
    return os.open(name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=dir_fd)


def _write(name: str, dir_fd: int, src: Path) -> None:
    fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o644, dir_fd=dir_fd)
    with os.fdopen(fd, "wb") as out:
        out.write(src.read_bytes())


def _copy_in(src: Path, dir_fd: int) -> None:
    for e in sorted(os.scandir(src), key=lambda e: e.name):
        if e.is_dir(follow_symlinks=False):
            os.mkdir(e.name, 0o755, dir_fd=dir_fd)
            fd = _open_dir(e.name, dir_fd)
            try:
                _copy_in(Path(e.path), fd)
            finally:
                os.close(fd)
        elif e.is_file(follow_symlinks=False):
            _write(e.name, dir_fd, Path(e.path))


def _install(src: Path, dir_fd: int, repo: Path | None, rel: str, owned: list[str],
             notes: list[str]) -> None:
    for e in sorted(os.scandir(src), key=lambda e: e.name):
        relp = rel + e.name
        orig = repo / e.name if repo else None
        in_repo = orig is not None and (orig.exists() or orig.is_symlink())
        if e.is_dir(follow_symlinks=False) and in_repo and orig.is_dir() and not orig.is_symlink():
            st = _lstat(e.name, dir_fd)
            if st is None or not stat.S_ISDIR(st.st_mode):
                _remove(e.name, dir_fd)
                os.mkdir(e.name, 0o755, dir_fd=dir_fd)
            fd = _open_dir(e.name, dir_fd)
            try:
                _install(Path(e.path), fd, orig, relp + "/", owned, notes)
            finally:
                os.close(fd)
            continue
        if _remove(e.name, dir_fd) and not in_repo:
            notes.append(f"discarded the submission's own {relp} (verifier-owned path)")
        owned.append(relp)
        if e.is_dir(follow_symlinks=False):
            os.mkdir(e.name, 0o755, dir_fd=dir_fd)
            fd = _open_dir(e.name, dir_fd)
            try:
                _copy_in(Path(e.path), fd)
            finally:
                os.close(fd)
        elif e.is_file(follow_symlinks=False):
            _write(e.name, dir_fd, Path(e.path))


def install_hidden(task: Task, work: Path) -> tuple[list[str], list[str]]:
    """Copy hidden tests in via dir fds, never following a link; returns (owned paths, notes)."""
    owned: list[str] = []
    notes: list[str] = []
    if not task.hidden.is_dir():
        return owned, notes
    fd = os.open(work, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        _install(task.hidden, fd, task.repo, "", owned, notes)
    finally:
        os.close(fd)
    return owned, notes


def shadowing(task: Task, work: Path, owned: list[str]) -> list[str]:
    """New top-level entries that would shadow a stdlib module once the root is on sys.path."""
    repo = {p.name for p in task.repo.iterdir()} if task.repo.is_dir() else set()
    repo |= {o.split("/")[0] for o in owned}
    bad = []
    for e in sorted(os.scandir(work), key=lambda e: e.name):
        if e.name in repo:
            continue
        if e.is_dir(follow_symlinks=False):
            stem = e.name if os.path.exists(os.path.join(e.path, "__init__.py")) else None
        else:
            base, _, ext = e.name.partition(".")
            stem = base if ext.split(".")[-1] in ("py", "pyc", "so", "pyd") else None
        if stem and stem in sys.stdlib_module_names:
            bad.append(e.name)
    return bad


def _run(argv: list[str], cwd: Path | None, env: dict[str, str] | None, stdin: bytes,
         timeout: int, kill) -> tuple[int, str, str, bool]:
    r = run_bounded(argv, cwd=cwd, env=env, stdin=stdin, timeout=timeout, kill=kill, reap=True,
                    head=HEAD, tail=TAIL)
    return r.returncode, r.stdout, r.stderr, r.timed_out


def _local_env(home: Path) -> dict[str, str]:
    py = shutil.which("python3")
    dirs = ([os.path.dirname(py)] if py else []) + ["/usr/local/bin", "/usr/bin", "/bin"]
    env = {"PATH": os.pathsep.join(dict.fromkeys(dirs)), "HOME": str(home), "TMPDIR": str(home),
           "PYTHONDONTWRITEBYTECODE": "1"}
    for k in ("LANG", "LC_ALL"):
        if k in os.environ:
            env[k] = os.environ[k]
    return env


def docker_argv(image: str, work: Path, runner_dir: Path, task: Task, owned: list[str],
                name: str, command: list[str]) -> list[str]:
    argv = ["docker", "run", "--rm", "-i", "--name", name, "--network", "none",
            "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--pids-limit", "512",
            "--memory", "2g", "--user", f"{os.getuid()}:{os.getgid()}",
            "-e", "HOME=/tmp", "-e", "LANG=C.UTF-8", "-e", "PYTHONDONTWRITEBYTECODE=1",
            "-v", f"{work.resolve()}:/work", "-v", f"{runner_dir.resolve()}:/lintel:ro"]
    for rel in owned:
        argv += ["-v", f"{(task.hidden / rel).resolve()}:/work/{rel}:ro"]
    return [*argv, "-w", "/work", "--entrypoint", command[0], image, *command[1:]]


def _decide(check: dict[str, Any], rc: int, v: dict[str, Any] | None,
            err: str) -> tuple[str, str]:
    if v is None and STARTED not in err:
        return "verifier_error", f"the trusted runner never started (exit {rc}); see output"
    if v is None:
        return "integrity_error", (f"no verdict from the trusted runner (exit {rc}); "
                                   "something ended the verifier early")
    if v.get("tampered"):
        return "integrity_error", ("unittest or verifier internals were modified during the run: "
                                   + ", ".join(v["tampered"]))
    if v.get("crashed"):
        return "failed", "the check crashed (see output)"
    if "unittest" in check:
        want, got = check.get("tests"), v.get("tests_run", 0)
        if want is not None and got != want:
            return "integrity_error", f"expected {want} hidden tests to run, {got} ran"
        if want is None and got == 0:
            return "integrity_error", "no tests ran"
        accounted = sum(v.get(k, 0) for k in ("passed", "failures", "errors", "skipped"))
        if "passed" in v and accounted < got:
            return "integrity_error", (f"{got} hidden tests ran but only {accounted} reported a "
                                       "result; something suppressed the rest")
        if v.get("skipped"):
            return "failed", f"{v['skipped']} hidden tests were skipped"
        if not v.get("ok"):
            return "failed", f"{v.get('failures', 0)} failures, {v.get('errors', 0)} errors"
    elif not v.get("ok"):
        return "failed", f"check exited {v.get('exit_code')}"
    if rc != 0:
        return "integrity_error", f"verifier exited {rc} after reporting success"
    return "passed", ""


def _verdict_line(stdout: str, nonce: str) -> dict[str, Any] | None:
    for line in reversed(stdout.splitlines()):
        if line.startswith(MARK):
            try:
                v = json.loads(line[len(MARK):])
            except ValueError:
                continue
            if isinstance(v, dict) and v.get("nonce") == nonce:
                return v
    return None


def verify_snapshot(task: Task, work: Path, scratch: Path, mode: str = "local",
                    image: str | None = None, notes: list[str] | None = None) -> Verdict:
    notes = list(notes or [])
    scratch, work = scratch.resolve(), work.resolve()
    try:
        owned, more = install_hidden(task, work)
    except OSError as e:
        return Verdict("verifier_error", f"installing hidden tests failed: {e}", notes=notes,
                       mode=mode)
    notes += more
    check = task.check or {}
    if "unittest" in check:
        bad = shadowing(task, work, owned)
        if bad:
            return Verdict("integrity_error", f"submission adds {', '.join(bad)}, which shadows "
                           "the standard library", notes=notes, mode=mode)
    runner_dir = scratch / "runner"
    runner_dir.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(RUNNER, runner_dir / RUNNER.name)
    home = scratch / "home"
    home.mkdir(exist_ok=True)
    nonce = secrets.token_hex(16)
    if check:
        py = ["python3", "-I", "-B", "-X", "utf8"]
        inner = [f"/lintel/{RUNNER.name}" if mode == "docker" else str(runner_dir / RUNNER.name),
                 json.dumps(check)]
        command = py + inner
    else:
        notes.append("exit-code-only verifier: a zero exit does not prove the tests ran")
        command = ["/bin/sh", "-c", task.verify]
    if mode == "docker":
        if not shutil.which("docker"):
            return Verdict("verifier_error", "docker is not installed", notes=notes, mode=mode)
        name = f"lintel-verify-{uuid.uuid4().hex[:12]}"
        argv = docker_argv(image or "python:3.12-slim", work, runner_dir, task, owned, name,
                           command)
        cwd, env = None, None

        def kill(proc: subprocess.Popen) -> None:
            try:
                subprocess.run(["docker", "rm", "-f", name], capture_output=True, timeout=30,
                               check=False)
            except subprocess.TimeoutExpired:
                pass
            proc.kill()
    else:
        if command[0] == "python3":
            command[0] = shutil.which("python3") or "python3"
        argv, cwd, env, kill = command, work, _local_env(home), killpg
    try:
        rc, out, err, timed_out = _run(argv, cwd, env, (nonce + "\n").encode(),
                                       task.timeout + (60 if mode == "docker" else 0), kill)
    except OSError as e:
        return Verdict("verifier_error", f"could not start the verifier: {e}", notes=notes,
                       mode=mode)
    output = f"exit {rc}\n--- stderr\n{err}\n--- stdout\n{out}"
    if timed_out:
        return Verdict("timeout", f"verification timed out after {task.timeout}s", output,
                       notes, mode=mode)
    if not check:
        status = "passed" if rc == 0 else "failed"
        return Verdict(status, "" if rc == 0 else f"exit {rc}", output, notes,
                       {"mode": "exit-code"}, mode)
    v = _verdict_line(out, nonce)
    status, detail = _decide(check, rc, v, err)
    counts = {k: v[k] for k in ("tests_run", "passed", "failures", "errors", "skipped",
                                "exit_code")
              if v and k in v}
    return Verdict(status, detail, output, notes, counts, mode)


GIT_ENV = {**os.environ, "GIT_AUTHOR_NAME": "lintel", "GIT_AUTHOR_EMAIL": "lintel@localhost",
           "GIT_COMMITTER_NAME": "lintel", "GIT_COMMITTER_EMAIL": "lintel@localhost",
           "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull}


def _git(git_dir: Path, tree: Path, *args: str) -> Any:
    r = run_bounded(["git", "--git-dir", str(git_dir), "--work-tree", str(tree),
                     "-c", "core.fsmonitor=false", "-c", "core.hooksPath=/dev/null",
                     "-c", "core.autocrlf=false", *args],
                    cwd=tree, env=GIT_ENV, timeout=300, head=MAX_PATCH, tail=0)
    if r.timed_out:
        r.returncode, r.stderr = 1, f"timed out after 300s; {r.stderr}"
    return r


def snapshot_patch(task: Task, work: Path, git_dir: Path) -> str:
    """Diff the snapshot against the pristine task repo through a git dir the agent never saw."""
    repo, work, git_dir = task.repo.resolve(), work.resolve(), git_dir.resolve()
    steps = [(repo, ("init", "-q")), (repo, ("add", "-A")),
             (repo, ("commit", "-q", "--allow-empty", "-m", "task start", "--no-gpg-sign")),
             (work, ("add", "-A")), (work, ("diff", "--cached", "HEAD"))]
    r = None
    for tree, args in steps:
        r = _git(git_dir, tree, *args)
        if r.returncode != 0:
            raise RuntimeError(f"git {args[0]} failed: {r.stderr.strip()}")
    return r.stdout


def check_submission(task: Task, ws: Path, scratch: Path, mode: str = "local",
                     image: str | None = None) -> tuple[Verdict, str]:
    """Snapshot ws into scratch, capture its patch, verify the snapshot; ws is never touched."""
    scratch = scratch.resolve()
    work = scratch / "work"
    try:
        notes = take_snapshot(ws, work)
    except (SubmissionError, OSError) as e:
        return Verdict("invalid_submission", str(e), mode=mode), ""
    try:
        patch = snapshot_patch(task, work, scratch / "baseline.git")
    except RuntimeError as e:
        patch = ""
        notes.append(f"patch capture failed: {e}")
    return verify_snapshot(task, work, scratch, mode, image, notes), patch


def verify(task: Task, ws: Path, scratch: Path | None = None, mode: str = "local",
           image: str | None = None) -> Verdict:
    scratch = scratch or Path(tempfile.mkdtemp(prefix="lintel-verify-"))
    return check_submission(task, ws, scratch, mode, image)[0]
