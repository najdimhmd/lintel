"""Subprocesses with bounded output capture and cleanup that cannot hang on leftover children."""

from __future__ import annotations

import contextlib
import os
import signal
import subprocess
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

HEAD, TAIL = 32_000, 32_000
UNCAPPED_GRACE = 30.0  # seconds an uncapped transfer may keep draining after its command exits


class Capture:
    """Drains a pipe in a thread; keeps the first `head` and last `tail` bytes, or all if None."""

    def __init__(self, pipe, head: int | None = HEAD, tail: int = TAIL):
        self.head_cap, self.tail_cap = head, tail
        self.head = bytearray()
        self.tail = bytearray()
        self.dropped = 0
        self.abandoned = threading.Event()
        self.thread = threading.Thread(target=self._drain, args=(pipe,), daemon=True)
        self.thread.start()

    def _drain(self, pipe) -> None:
        try:
            self._read(pipe)
        finally:
            pipe.close()  # once abandoned, a leftover writer gets EPIPE instead of buffering on

    def _read(self, pipe) -> None:
        fd = pipe.fileno()
        while not self.abandoned.is_set() and (chunk := os.read(fd, 65536)):
            if self.head_cap is None:
                self.head += chunk
                continue
            room = self.head_cap - len(self.head)
            if room > 0:
                self.head += chunk[:room]
                chunk = chunk[room:]
            self.tail += chunk
            if len(self.tail) > self.tail_cap:
                self.dropped += len(self.tail) - self.tail_cap
                del self.tail[:len(self.tail) - self.tail_cap]  # also right for tail_cap == 0

    def text(self, grace: float) -> str:
        # detached children may hold agent pipes open; uncapped transfers must arrive whole
        self.thread.join(UNCAPPED_GRACE if self.head_cap is None else grace)
        if self.thread.is_alive():
            self.abandoned.set()  # stop keeping whatever a leftover child still writes
            if self.head_cap is None:
                raise OSError("output was still streaming long after the command exited")
        head, tail = bytes(self.head), bytes(self.tail)
        gap = f"\n[... {self.dropped} bytes of output dropped ...]\n" if self.dropped else ""
        return head.decode("utf-8", "replace") + gap + tail.decode("utf-8", "replace")


@dataclass
class Completed:
    returncode: int
    stdout: str
    stderr: str
    timed_out: bool


def killpg(proc: subprocess.Popen) -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        pass


def termpg(proc: subprocess.Popen) -> None:
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except (ProcessLookupError, PermissionError):
        pass


def _group_alive(pgid: int) -> bool:
    try:
        os.killpg(pgid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass
    return True


def run_bounded(argv: list[str], *, timeout: float, cwd: str | os.PathLike | None = None,
                env: dict[str, str] | None = None, stdin: bytes | None = None,
                kill: Callable[[subprocess.Popen], None] = killpg, reap: bool = False,
                grace: float = 2.0, head: int | None = HEAD, tail: int = TAIL,
                term: Callable[[subprocess.Popen], None] | None = None,
                term_grace: float = 0.0) -> Completed:
    """Run argv in its own session; on timeout term() and term_grace to clean up, then kill()."""
    out = err = None
    timed_out = draining = False
    proc = subprocess.Popen(argv, cwd=cwd, env=env, start_new_session=True,
                            stdin=subprocess.PIPE if stdin is not None else subprocess.DEVNULL,
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:  # to the last byte drained: an interrupt anywhere in here must not leave the command
        out, err = Capture(proc.stdout, head, tail), Capture(proc.stderr, head, tail)
        if stdin is not None:
            def feed() -> None:  # in its own thread, so a child that stops reading cannot hang us
                try:
                    proc.stdin.write(stdin)
                    proc.stdin.close()
                except (BrokenPipeError, OSError, ValueError):
                    pass

            threading.Thread(target=feed, daemon=True).start()
        try:
            rc = proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            if term is not None:  # a cleanup trap in the command gets to run before the kill
                term(proc)
                end = time.monotonic() + term_grace
                with contextlib.suppress(subprocess.TimeoutExpired):
                    proc.wait(timeout=term_grace)
                while _group_alive(proc.pid) and time.monotonic() < end:  # its children's traps too
                    time.sleep(0.05)
            kill(proc)
            try:
                rc = proc.wait(timeout=grace + 5)
            except subprocess.TimeoutExpired:
                proc.kill()
                rc = -9
        if reap:
            kill(proc)
        draining = True
        return Completed(rc, out.text(grace), err.text(grace), timed_out)
    except BaseException as e:
        for stream in (out, err):
            if stream is not None:
                stream.abandoned.set()  # neither stream may keep buffering after we give up
        if not (draining and isinstance(e, OSError)):  # an interrupt: it would live on
            kill(proc)
            with contextlib.suppress(subprocess.TimeoutExpired):
                proc.wait(timeout=grace + 5)
        raise
