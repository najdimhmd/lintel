"""The terminal a person sits at, read and written without buffers or seeking."""
from __future__ import annotations

import os
from typing import Any

TTY = "/dev/tty"


class Terminal:
    """One file for reading and writing; Python's r+ refuses a terminal it cannot seek (Linux)."""

    def __init__(self, fd: int):
        self.fd = fd

    def fileno(self) -> int:
        return self.fd

    def write(self, text: str) -> None:
        data = text.encode("utf-8", "replace")
        while data:
            data = data[os.write(self.fd, data):]

    def flush(self) -> None:  # nothing is held back
        pass

    def readline(self) -> str:
        line = bytearray()
        while not line.endswith(b"\n"):  # a byte at a time: nothing read ahead hides from select
            got = os.read(self.fd, 1)
            if not got:
                break
            line += got
        return line.decode("utf-8", "replace")

    def close(self) -> None:
        if self.fd >= 0:
            fd, self.fd = self.fd, -1
            os.close(fd)

    def __enter__(self) -> Terminal:
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()


def open_terminal(path: str | None = None) -> Terminal | None:
    """The terminal, or None when there is none to ask at."""
    try:
        return Terminal(os.open(path or TTY, os.O_RDWR | getattr(os, "O_NOCTTY", 0)))
    except OSError:
        return None
