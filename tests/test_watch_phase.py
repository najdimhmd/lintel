from __future__ import annotations

import threading
import time
from pathlib import Path

from test_project import Scripts, plan, project, repo, write  # noqa: F401

from lintel_harness.project import DONE, UNCHECKED
from lintel_harness.watch import data


def test_while_the_done_check_runs_the_builder_is_checking_not_failed(tmp_path: Path, repo):  # noqa: F811
    go = tmp_path / "go"
    body = f'''
[[milestone]]
id = "first"
title = "First file"
task = "Create a.txt."
done = "test -f a.txt && while [ ! -f {go} ]; do sleep 0.05; done"
'''
    p = project(tmp_path, plan(tmp_path, body), repo, Scripts(write("a.txt", "a\n")))
    out: list[int] = []
    t = threading.Thread(target=lambda: out.append(p.run()))
    t.start()
    try:
        deadline, seen = time.time() + 30, None
        while time.time() < deadline:
            shown = data.project(tmp_path, "state")
            # the builder ends, then the runner drops its marker: only then is the attempt on record
            if (shown and shown["agents"] and shown["agents"][0]["phase"] == "checking"
                    and shown["stones"][0]["runs"]):
                seen = shown
                break
            time.sleep(0.05)
        assert seen, "the check was never shown as running"
        stone, agent = seen["stones"][0], seen["agents"][0]
        assert (seen["status"], stone["status"], stone["stage"]) == ("running", "running", "check")
        assert (stone["check_passed"], stone["check"]) == (None, "the done-check is running")
        run = stone["runs"][-1]
        assert (run["passed"], run["checking"], stone["tried"]) == (None, True, 1)
        assert (agent["role"], agent["attempt"], agent["counted"]) == ("builder", 1, True)
        assert agent["end"] and agent["doing"]["state"] == "done"
        listed = data.projects(tmp_path)[0]
        assert listed["now"]["phase"] == "checking" and listed["going"] == 0  # its cost is in spent
        assert listed["spent"] == round(run["cost"], 2)
    finally:
        go.write_text("")
        t.join(30)
    assert out == [DONE]
    assert (tmp_path / "state").stat().st_mode & 0o777 == 0o700, "a build's records are its owner's"
    after = data.project(tmp_path, "state")["stones"][0]
    assert (after["status"], after["check_passed"], after["runs"][-1]["passed"]) == (
        "passed", True, True)
    assert "checking" not in after["runs"][-1]


def test_a_pass_whose_check_died_with_the_runner_is_settled_when_the_build_is_taken_up(tmp_path: Path, repo):  # noqa: F811
    body = '''
[[milestone]]
id = "first"
title = "First file"
task = "Create a.txt."
done = "test -f a.txt"
'''
    p = project(tmp_path, plan(tmp_path, body), repo, Scripts(write("a.txt", "a\n")))
    p.state["milestones"]["first"] = {"status": "running", "reviews": [], "attempts": [{
        "run_dir": str(tmp_path / "state" / "01-first" / "attempt-1"), "stop_reason": "completed",
        "turns": 1, "cost_usd": 0.1, "passed": False, "verdict": UNCHECKED,
        "time": "2026-01-01T10:00:00"}]}
    p._recover()
    old = p.state["milestones"]["first"]["attempts"][0]
    assert (old["passed"], old["verdict"]) == (
        False, "the harness stopped during this attempt's done-check")
