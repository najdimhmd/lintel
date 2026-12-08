from __future__ import annotations

import os

import pytest

from lintel_harness import terminal
from lintel_harness.permissions import tty_approval
from lintel_harness.terminal import open_terminal


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="needs a named pipe")
def test_a_terminal_that_cannot_seek_still_opens(tmp_path):
    pipe = tmp_path / "pipe"
    os.mkfifo(pipe)  # cannot seek, as a terminal on Linux cannot
    with open_terminal(str(pipe)) as t:
        t.write("نعم yes\n")
        assert t.readline() == "نعم yes\n"


@pytest.mark.skipif(not hasattr(os, "openpty"), reason="needs a pseudo-terminal")
@pytest.mark.parametrize(("typed", "approved"), [(b"y\n", True), (b"yes\n", True), (b"n\n", False),
                                                 (b"\n", False)])
def test_the_approval_prompt_reads_the_terminal(monkeypatch, typed, approved):
    main_fd, side_fd = os.openpty()
    try:
        monkeypatch.setattr(terminal, "TTY", os.ttyname(side_fd))
        os.write(main_fd, typed)
        assert tty_approval("bash", "ls") is approved
        assert b"approve bash?" in os.read(main_fd, 4096)
    finally:
        os.close(main_fd)
        os.close(side_fd)


def test_no_terminal_denies(monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(terminal, "TTY", str(tmp_path / "none"))
    assert open_terminal() is None
    assert tty_approval("bash", "ls") is False
    assert "no terminal to approve bash; denying" in capsys.readouterr().err
