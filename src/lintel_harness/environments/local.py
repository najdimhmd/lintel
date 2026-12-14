from __future__ import annotations

import contextlib
import os
import platform
import shutil
import stat as stat_mod
import subprocess
import sys
import threading
import uuid

from ..proc import run_bounded, termpg
from .base import IGNORED_DIRS, Entry, Environment, ExecResult, Stat, agent_env, is_ignored

TERM_GRACE = 10.0  # seconds a timed-out command has to clean up after SIGTERM

# a small program of its own enters the opened folder and becomes the search: no code runs in a fork
_STEP_IN = ("import os,sys\nfd=int(sys.argv[1]);os.fchdir(fd);os.close(fd)\n"
            "os.execv(sys.argv[2],sys.argv[2:])")


class LocalEnvironment(Environment):
    """Runs tools directly on this machine, rooted at a host directory."""

    def __init__(self, root: str, env: dict[str, str] | None = None):
        self.root = os.path.realpath(root)
        if not os.path.isdir(self.root):
            raise FileNotFoundError(f"workspace root does not exist: {root}")
        self._env = env
        self._rg = shutil.which("rg")

    def exec(self, command: str, cwd: str | None = None, timeout: int = 120) -> ExecResult:
        return self._exec(command, cwd, timeout, self._env)

    def exec_agent(self, command: str, cwd: str | None = None, timeout: int = 120) -> ExecResult:
        return self._exec(command, cwd, timeout, agent_env(self._env))

    def _exec(self, command: str, cwd: str | None, timeout: int,
              env: dict[str, str] | None) -> ExecResult:
        r = run_bounded(["/bin/sh", "-c", command], cwd=cwd or self.root, env=env,
                        timeout=timeout, term=termpg, term_grace=TERM_GRACE)
        return ExecResult(exit_code=-9 if r.timed_out else r.returncode, stdout=r.stdout,
                          stderr=r.stderr, timed_out=r.timed_out)

    def _parts(self, path: str) -> list[str]:
        """Components of path's real target under the root; refuses anything resolving outside."""
        real = os.path.realpath(path)
        if real == self.root:
            raise IsADirectoryError(path)
        if not real.startswith(self.root.rstrip(os.sep) + os.sep):
            raise PermissionError(f"{path} resolves outside the workspace")
        return real[len(self.root.rstrip(os.sep)) + 1:].split(os.sep)

    def _open_dir(self, parts: list[str], create: bool) -> int:
        # every component is opened without following links, so a swap fails instead of escaping
        fd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY)
        try:
            for part in parts:
                flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
                try:
                    nfd = os.open(part, flags, dir_fd=fd)
                except FileNotFoundError:
                    if not create:
                        raise
                    os.mkdir(part, 0o755, dir_fd=fd)
                    nfd = os.open(part, flags, dir_fd=fd)
                os.close(fd)
                fd = nfd
        except BaseException:
            os.close(fd)
            raise
        return fd

    def read_bytes(self, path: str) -> bytes:
        return self._read_at(self._parts(path), path)

    def read_capped(self, path: str, limit: int) -> bytes:
        return self._read_at(self._parts(path), path, limit + 1)

    def _read_at(self, parts: list[str], path: str, most: int = -1) -> bytes:
        dfd = self._open_dir(parts[:-1], create=False)
        try:
            fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dfd)
        finally:
            os.close(dfd)
        with os.fdopen(fd, "rb") as f:
            if not stat_mod.S_ISREG(os.fstat(f.fileno()).st_mode):
                raise OSError(f"{path} is not a regular file")
            return f.read(most)

    def write_bytes(self, path: str, data: bytes) -> None:
        """Write a temp file beside the target, then rename it over; never writes through a link."""
        self._write_at(self._parts(path), data, path)

    def _write_at(self, parts: list[str], data: bytes, path: str) -> None:
        dfd = self._open_dir(parts[:-1], create=True)
        name, tmp = parts[-1], f".{parts[-1]}.lintel-{uuid.uuid4().hex[:8]}"
        try:
            mode = 0o644
            try:
                st = os.stat(name, dir_fd=dfd, follow_symlinks=False)
            except FileNotFoundError:
                st = None
            if st is not None and stat_mod.S_ISDIR(st.st_mode):
                raise IsADirectoryError(path)
            if st is not None and stat_mod.S_ISREG(st.st_mode):
                mode = stat_mod.S_IMODE(st.st_mode)
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600,
                         dir_fd=dfd)
            try:
                with os.fdopen(fd, "wb") as f:
                    f.write(data)
                    f.flush()
                    os.fchmod(f.fileno(), mode)
                    os.fsync(f.fileno())
                os.rename(tmp, name, src_dir_fd=dfd, dst_dir_fd=dfd)
            except BaseException:
                with contextlib.suppress(OSError):
                    os.unlink(tmp, dir_fd=dfd)
                raise
        finally:
            os.close(dfd)

    def stat(self, path: str) -> Stat | None:
        is_link = os.path.islink(path)
        try:
            st = os.stat(path)
        except (FileNotFoundError, NotADirectoryError):
            return Stat(False, False, 0, True) if is_link else None
        is_dir = os.path.isdir(path)
        return Stat(is_dir=is_dir, is_file=not is_dir, size=0 if is_dir else st.st_size,
                    is_symlink=is_link)

    def realpath(self, path: str) -> str:
        return os.path.realpath(path)

    def files_under(self, path: str, limit: int = 200_000) -> list[str] | None:
        out: list[str] = []
        for dirpath, dirnames, filenames in os.walk(path):  # links to folders are not entered
            rel = os.path.relpath(dirpath, path)
            names = filenames + [d for d in dirnames if os.path.islink(os.path.join(dirpath, d))]
            out += [n if rel == "." else f"{rel}/{n}".replace(os.sep, "/") for n in names]
            if len(out) > limit:
                return None
        return out

    def list_tree(self, path: str, recursive: bool) -> list[Entry]:
        out: list[Entry] = []
        for dirpath, dirnames, filenames in os.walk(path):
            rel_dir = os.path.relpath(dirpath, path)
            rel_dir = "" if rel_dir == "." else rel_dir.replace(os.sep, "/")
            dirnames[:] = sorted(d for d in dirnames if d not in IGNORED_DIRS)
            for d in dirnames:
                out.append(Entry(f"{rel_dir}/{d}" if rel_dir else d, True))
            for fn in sorted(filenames):
                rel = f"{rel_dir}/{fn}" if rel_dir else fn
                try:
                    size = os.path.getsize(os.path.join(dirpath, fn))
                except OSError:
                    size = 0
                out.append(Entry(rel, False, size))
            if not recursive:
                break
        return [e for e in out if not is_ignored(e.path)]

    def grep(self, query: str, path: str, include: str | None, case_sensitive: bool,
             max_matches: int) -> list[str] | None:
        if not self._rg or not os.path.isdir(path):
            return None  # a single file is read by the harness itself, through one checked open
        try:
            parts = self._parts(path)
        except IsADirectoryError:
            parts = []
        # rg starts inside the opened folder, so a path swapped after the check changes nothing
        dfd = self._open_dir(parts, create=False)
        args = [self._rg, "--line-number", "--with-filename", "--no-heading", "--color", "never",
                "--null",
                "--max-filesize", "10M", "--max-columns", "2000", "--max-columns-preview",
                "--hidden", "--sort", "path"]
        for d in IGNORED_DIRS:
            args += ["--glob", f"!{d}"]
        if include:
            args += ["--glob", include]
        q = query if case_sensitive else f"(?i){query}"
        args += ["--regexp", q, "--", "."]
        # read only as many lines as will be shown, then stop rg, so memory stays bounded
        try:
            proc = subprocess.Popen([sys.executable, "-I", "-S", "-c", _STEP_IN, str(dfd), *args],
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                    errors="replace", start_new_session=True, pass_fds=[dfd])
        finally:
            os.close(dfd)
        base = path.rstrip("/")
        timer = threading.Timer(60, proc.kill)
        timer.start()
        lines: list[str] = []
        try:
            for ln in proc.stdout:
                if ln.strip():
                    lines.append(f"{base}/{ln[2:]}".rstrip("\n") if ln.startswith("./") else
                                 ln.rstrip("\n"))
                if len(lines) >= max_matches:
                    break
        finally:
            stopped = proc.poll() is None
            proc.kill()
            proc.wait()
            timer.cancel()
        err = proc.stderr.read(8000)
        if not lines and not stopped and proc.returncode not in (0, 1):
            raise ValueError(err.strip() or "ripgrep failed")
        return lines

    def has_command(self, name: str) -> bool:
        return shutil.which(name) is not None

    def describe(self) -> str:
        return (f"local ({platform.system()} {platform.release()}). Run directly on the host. "
                "Prefer project-local dependencies. Use Docker only when explicitly requested.")
