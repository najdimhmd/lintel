"""Many questions, answered from the terminal and the page at random moments: what must always hold."""

from __future__ import annotations

import contextlib
import json
import os
import random
import select
import threading
import time

import pytest
from test_project import SOLO, Scripts, plan, project, repo  # noqa: F401

from lintel_harness import project as runner
from lintel_harness.watch import data

ROUNDS = int(os.environ.get("LINTEL_STRESS", "40"))  # LINTEL_STRESS=1000 for a long night
SEED = int(os.environ.get("LINTEL_STRESS_SEED", str(time.time_ns() % 10**9)))
KINDS = ("page yes", "page no", "terminal yes", "terminal no", "typed ahead, page no",
         "page no and terminal yes", "page yes and terminal no", "page twice", "stale, then page no",
         "too long, page yes then no", "too long in Arabic, page yes then no")


def _new_question(p, before: str | None, halt: threading.Event, budget: float = 10.0) -> dict:
    """The question as the page sees it: once the build's beat carries it."""
    end = time.time() + budget
    while time.time() < end and not halt.is_set():
        q = data._asking(data._beat(p.out))
        if q and q["id"] != before:
            return q
        halt.wait(0.005)  # not time.sleep, which a later test may be counting
    raise AssertionError("no question was put")


@pytest.mark.skipif(not hasattr(os, "openpty"), reason="needs a pseudo-terminal")
def test_answers_from_two_places_at_random_moments_keep_every_promise(tmp_path, repo,  # noqa: F811
                                                                       monkeypatch):
    rng = random.Random(SEED)
    main_fd, side_fd = os.openpty()
    name = os.ttyname(side_fd)

    over = threading.Event()

    def drain() -> None:  # a terminal shows what it is sent; unread, the build's writes would block
        while not over.is_set():  # never blocked in a read: closing a pty under one can hang macOS
            if select.select([main_fd], [], [], 0.05)[0]:
                with contextlib.suppress(OSError):
                    os.read(main_fd, 65536)

    reader = threading.Thread(target=drain, daemon=True)
    reader.start()
    with_tty = {"on": True}
    monkeypatch.setattr(runner, "_open_tty",
                        lambda: runner.open_terminal(name) if with_tty["on"] else None)
    halt, actors = threading.Event(), []
    p = project(tmp_path, plan(tmp_path, SOLO), repo, Scripts())
    p.out.mkdir(parents=True, exist_ok=True)
    base, pid = tmp_path, "state"
    last = None
    try:
        with p._exclusive(), p._beating():
            p.state = p._load_state()
            p._save()  # a build the page can find
            for n in range(ROUNDS):
                kind = rng.choice(KINDS)
                with_tty["on"] = kind.startswith(("terminal", "typed", "page no and", "page yes and"))
                if kind.startswith("typed"):
                    os.write(main_fd, b"y\n")  # typed while nothing was asked
                long = kind.startswith("too long")
                fill = "\u0628" * 11000 if "Arabic" in kind else "x" * (runner.ASK_TEXT + 100)
                text = "rm -rf build; " + fill if long else f"ls {n}"
                said: dict = {}
                log: list[tuple[str, float]] = []

                def act(kind=kind, said=said, log=log, before=last) -> None:
                    try:
                        answer(kind, said, log, before)
                    except BaseException as e:  # said, and the question let go, so nothing hangs
                        said["error"] = repr(e)
                        qid = said.get("id") or (p.asking or {}).get("id")
                        if qid:
                            (p.out / runner.ANSWER.format(qid)).write_text(
                                json.dumps({"id": qid, "yes": False}))

                def answer(kind, said, log, before) -> None:
                    q = _new_question(p, before, halt)
                    said["id"] = q["id"]
                    halt.wait(rng.random() * 0.3)
                    if kind == "page yes":
                        log.append(("page yes", time.time()))
                        assert data.answer(base, pid, q["id"], True)
                    elif kind in ("page no", "typed ahead, page no"):
                        log.append(("page no", time.time()))
                        assert data.answer(base, pid, q["id"], False)
                    elif kind == "terminal yes":
                        log.append(("terminal yes", time.time()))
                        os.write(main_fd, b"yes\n")
                    elif kind == "terminal no":
                        log.append(("terminal no", time.time()))
                        os.write(main_fd, b"n\n")
                    elif kind == "page no and terminal yes":
                        first = rng.random() < 0.5
                        if first:
                            log.append(("page no", time.time()))
                            data.answer(base, pid, q["id"], False)
                        halt.wait(rng.random() * 0.02)
                        log.append(("terminal yes", time.time()))
                        os.write(main_fd, b"yes\n")
                        if not first:
                            halt.wait(rng.random() * 0.02)
                            log.append(("page no", time.time()))
                            data.answer(base, pid, q["id"], False)
                    elif kind == "page yes and terminal no":
                        both = [("page yes", lambda: data.answer(base, pid, q["id"], True)),
                                ("terminal no", lambda: os.write(main_fd, b"no\n"))]
                        rng.shuffle(both)
                        for word, do in both:
                            log.append((word, time.time()))
                            do()
                            halt.wait(rng.random() * 0.02)
                    elif kind == "page twice":
                        log.append(("page no", time.time()))
                        assert data.answer(base, pid, q["id"], False)
                        assert not data.answer(base, pid, q["id"], True), "the first answer counts"
                    elif kind == "stale, then page no":
                        if before:
                            assert not data.answer(base, pid, before, True), "an old question's answer"
                        halt.wait(0.8)
                        log.append(("page no", time.time()))
                        assert data.answer(base, pid, q["id"], False)
                    elif kind.startswith("too long"):
                        assert q["whole"] is False and "rm -rf build" in q["text"]
                        assert not data.answer(base, pid, q["id"], True), "a yes to what was not seen"
                        log.append(("page no", time.time()))
                        assert data.answer(base, pid, q["id"], False)

                actor = threading.Thread(target=act, daemon=True)
                actors.append(actor)
                actor.start()
                start = time.time()
                got = p.ask_person("approve", text)
                took = time.time() - start
                actor.join(10)
                assert not actor.is_alive(), (SEED, n, kind, "the answering side is stuck")
                last = said.get("id")
                where = f"seed {SEED}, round {n}, {kind}, said {log}, answer {got}"
                assert "error" not in said, said.get("error", "") + " at " + where
                assert took < 8, "an answer given is taken: " + where
                yes = [t for w, t in log if w.endswith("yes")]
                no_first = [t for w, t in log if w.endswith(" no")]
                if got:
                    assert yes, "a yes needs someone saying yes: " + where
                    assert not (no_first and min(no_first) < min(yes)), "a no given first holds: " + where
                elif kind in ("page yes", "terminal yes"):
                    raise AssertionError("a yes alone is a yes: " + where)
                assert p.asking is None
    finally:
        halt.set()  # no helper outlives the test, whatever ended it
        for a in actors:
            a.join(5)
        over.set()
        reader.join(5)
        os.close(main_fd)
        os.close(side_fd)
