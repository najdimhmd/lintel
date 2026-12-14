from __future__ import annotations

import contextlib
import importlib.util
import json
import os
import re
import shutil
import threading
import time
import tomllib
import urllib.error
import urllib.request
from pathlib import Path

import pytest
from test_project import TWO, Scripts, plan, project, repo, write  # noqa: F401

from lintel_harness import cli
from lintel_harness.agent import Agent
from lintel_harness.config import HarnessConfig
from lintel_harness.environments import LocalEnvironment
from lintel_harness.project import ALIVE, DONE, FAILED, load_plan
from lintel_harness.providers.base import ProviderError
from lintel_harness.providers.scripted import ScriptedProvider, call, say
from lintel_harness.watch import data, server
from lintel_harness.watch.demo import Demo

PLANES = "paper-planes-demo0001"
_spec = importlib.util.spec_from_file_location("kit_audit", server.KIT / "audit.py")
audit = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(audit)
CHROME = audit.chrome()
in_a_browser = pytest.mark.skipif(CHROME is None, reason="no Chrome or Chromium to open the page")


@pytest.fixture(autouse=True)
def fresh_cache():
    data._runs.clear()
    data._sums.clear()
    data._lights.clear()


_beats = threading.Lock()  # a beat is written, or kept fresh, by one hand at a time
_kept: dict[Path, int] = {}  # the fresh beats written here, as they were left


def beat(folder: Path, age: float = 0.0, **said) -> None:
    """What a run in progress writes, as if it was written `age` seconds ago."""
    with _beats:
        file = folder / ALIVE
        file.write_text(json.dumps({"pid": os.getpid(), "t": time.time() - age, **said}))
        when = time.time() - age
        os.utime(file, (when, when))
        _kept.pop(file, None)
        if age < data.BEAT_STALE_S - 2:
            _kept[file] = file.stat().st_mtime_ns


def keep_beats(base: Path) -> None:
    """Keep fresh beats fresh, however late this comes; one aged or removed since is left alone."""
    for file in base.glob(f"*/{ALIVE}"):
        with _beats, contextlib.suppress(OSError, ValueError):
            st = file.stat()
            ours = _kept.get(file) == st.st_mtime_ns  # as this left it: nobody has aged it since
            if ours or time.time() - st.st_mtime < data.BEAT_STALE_S - 2:
                said = json.loads(file.read_text())
                file.with_suffix(".keep").write_text(json.dumps({**said, "t": time.time()}))
                if file.stat().st_mtime_ns != st.st_mtime_ns:  # written or removed meanwhile
                    file.with_suffix(".keep").unlink()
                    continue
                os.replace(file.with_suffix(".keep"), file)
                _kept[file] = file.stat().st_mtime_ns


@pytest.fixture
def demo(tmp_path: Path) -> Path:
    Demo(tmp_path).build()
    beat(tmp_path / PLANES, age=3600)  # nobody is working on it
    return tmp_path


def log(run: Path, *events: dict) -> None:
    run.mkdir(parents=True, exist_ok=True)
    with open(run / "events.jsonl", "a") as fh:
        for e in events:
            fh.write(json.dumps(e) + "\n")


def start(**cfg) -> dict:
    return {"t": 0, "type": "run_start", "model": "claude-sonnet-5-5",
            "provider": "AnthropicProvider(claude-sonnet-5-5)", "tools": ["bash", "read_file"],
            "config": {"tier": "T4", "context_window": 1000, "soft_threshold": 0.6,
                       "hard_threshold": 0.85, "action_space": "full", **cfg}}


def model(turn: int, *tools: str, t: float = 1.0, cost: float = 0.1, **more) -> dict:
    return {"t": t, "type": "model_call", "turn": turn, "text": f"turn {turn}", "cost_usd": cost,
            "prompt_tokens": 100 * turn, "stop_reason": "tool_use", "tool_calls": list(tools), **more}


def result(turn: int, name: str, t: float = 2.0, **more) -> dict:
    return {"t": t, "type": "tool_result", "turn": turn, "name": name, "is_error": False,
            "seconds": 0.5, **more}


def message(run: Path, n: int, turn: int, *calls: tuple[str, dict]) -> None:
    (run / "events").mkdir(parents=True, exist_ok=True)
    (run / "events" / f"{n}.json").write_text(json.dumps({
        "id": n, "kind": "assistant", "turn": turn,
        "tool_calls": [{"name": name, "arguments": args} for name, args in calls]}))


def working(demo: Path, *events: dict, role: str = "builder", mid: str = "booking") -> Path:
    """Put an agent to work on the made-up build's third milestone; returns its run folder."""
    folder = demo / PLANES
    name = "review" if role == "reviewer" else "attempt-1"
    run = folder / "03-booking" / name
    log(run, start(), *events)
    state = json.loads((folder / "state.json").read_text())
    rec = state["milestones"].setdefault(mid, {"status": "running", "attempts": [], "reviews": []})
    rec["running"] = {"attempt": "review" if role == "reviewer" else 1, "run_dir": str(run)}
    (folder / "state.json").write_text(json.dumps(state))
    beat(folder)
    return run


@pytest.fixture
def site(demo: Path):
    with serving(demo) as url:
        yield url


@contextlib.contextmanager
def serving(base: Path):
    """The page over `base`; a beat that is fresh stays so, however long a browser takes to open."""
    srv = server.serve(base, port=0, dev=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    over = threading.Event()
    keep_beats(base)  # the ones fresh now are known before anything can hold the keeper up

    def keep() -> None:
        while not over.wait(1):
            keep_beats(base)

    keeper = threading.Thread(target=keep, daemon=True)
    keeper.start()
    try:
        yield f"http://127.0.0.1:{srv.server_address[1]}"
    finally:
        over.set()
        keeper.join(10)  # it writes nothing after the test that started it
        srv.shutdown()
        srv.server_close()


def get(url: str, host: str | None = None) -> tuple[int, dict[str, str], bytes]:
    req = urllib.request.Request(url, headers={"Host": host} if host else {})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read()


# ---------------------------------------------------------------- what a real run writes

def test_the_page_reads_what_a_real_run_writes(tmp_path, repo):  # noqa: F811
    s = Scripts(write("a.txt", "a\n"), write("b.txt", "b\n"))
    assert project(tmp_path, plan(tmp_path, TWO), repo, s).run() == DONE
    listed = data.projects(tmp_path)
    assert [(x["id"], x["name"], x["status"], x["passed"], x["milestones"]) for x in listed] == [
        ("state", "demo", "done", 2, 2)]
    shown = data.project(tmp_path, "state")
    assert [(m["id"], m["title"], m["status"], m["stage"]) for m in shown["stones"]] == [
        ("first", "First file", "passed", "save"), ("second", "Second file", "passed", "save")]
    first = shown["stones"][0]
    assert first["commit"] and first["runs"][0]["kind"] == "build" and first["runs"][0]["passed"]
    assert (first["done"], first["tries"], first["tried"], first["check"]) == (
        "test -f a.txt", 2, 1, "check exit 0")
    assert shown["agents"] == []  # nobody is working once the run has ended
    run = data.run(tmp_path, "state", first["runs"][0]["stage"], first["runs"][0]["name"])
    assert run["end"]["stop_reason"] == "completed" and run["settled"]
    assert run["start"]["maker"] and run["totals"]["tools"] == 1
    assert run["totals"]["places"] == {"desk": 1}
    assert [(c["name"], c["brief"], c["place"]) for t in run["turns"] for c in t["calls"]] == [
        ("write_file", "a.txt", "desk")]
    assert run["check"].startswith("$ test -f a.txt")


def test_a_run_says_it_is_alive_while_it_works_and_not_after(tmp_path, repo):  # noqa: F811
    seen: list[dict] = []

    def peek(history, tools):
        said = json.loads((tmp_path / "state" / ALIVE).read_text())
        seen.append({"said": said, "listed": data.projects(tmp_path)[0],
                     "agents": data.project(tmp_path, "state")["agents"],
                     "state": json.loads((tmp_path / "state" / "state.json").read_text())})
        return say("", call("write_file", path="a.txt", content="a\n"))

    one = TWO.split("[[milestone]]")[1]
    p = project(tmp_path, plan(tmp_path, "[[milestone]]" + one), repo,
                lambda mc: ScriptedProvider([peek, say("Done.")]))
    assert p.run() == DONE, p.logs
    assert seen[0]["said"]["pid"] == os.getpid() and seen[0]["said"]["waiting"] is None
    assert seen[0]["listed"]["status"] == "running" and seen[0]["listed"]["running"] == "first"
    assert seen[0]["listed"]["now"]["title"] == "First file"
    agent = seen[0]["agents"][0]
    assert (agent["milestone"], agent["role"], agent["phase"], agent["attempt"], agent["tries"]) == (
        "first", "builder", "building", 1, 2)
    assert "runner" not in seen[0]["state"] and "waiting" not in seen[0]["state"], \
        "the state file is the run's own: nothing is written into it for the page"
    assert not (tmp_path / "state" / ALIVE).exists()
    assert data.projects(tmp_path)[0]["status"] == "done"


def test_a_run_that_was_killed_stops_being_shown_as_working(demo):
    run = working(demo, model(1, "bash"))
    shown = data.project(demo, PLANES)
    assert shown["status"] == "running" and [a["name"] for a in shown["agents"]] == ["attempt-1"]
    beat(demo / PLANES, age=data.BEAT_STALE_S + 5)  # it said so last a while ago: it is gone
    shown = data.project(demo, PLANES)
    assert shown["status"] == "stopped" and shown["agents"] == []
    assert next(s for s in shown["stones"] if s["id"] == "booking")["status"] == "stopped"
    (demo / PLANES / ALIVE).unlink()  # a run by a harness that wrote no such file
    assert data.project(demo, PLANES)["status"] == "running", "its log moved a moment ago"
    old = time.time() - data.LEGACY_STALE_S - 5
    os.utime(run / "events.jsonl", (old, old))
    assert data.project(demo, PLANES)["status"] == "stopped"


def test_a_copied_heartbeat_does_not_make_a_build_look_alive(demo):
    working(demo, model(1, "bash"))
    (demo / PLANES / ALIVE).write_text(json.dumps({"pid": 1, "t": time.time() - 3600}))
    assert data.project(demo, PLANES)["status"] == "stopped", "the file is new, its word is old"
    (demo / PLANES / ALIVE).write_text(json.dumps({"pid": 1}))  # a word with no time in it
    assert data.project(demo, PLANES)["status"] == "running"
    old = time.time() - data.BEAT_STALE_S - 5
    os.utime(demo / PLANES / ALIVE, (old, old))
    assert data.project(demo, PLANES)["status"] == "stopped", "then the file's own age decides"


def test_a_broken_file_costs_one_answer_not_the_server(site, demo, monkeypatch, capsys):
    monkeypatch.setattr(data, "project", lambda *a: 1 / 0)
    code, _, body = get(site + f"/api/projects/{PLANES}")
    assert code == 500 and json.loads(body) == {"error": "could not read this"}
    assert "ZeroDivisionError" in capsys.readouterr().err
    assert get(site + "/api/projects")[0] == 200


def test_a_run_asleep_at_the_usage_limit_says_until_when(tmp_path, repo):  # noqa: F811
    limit = [say("", call("write_file", path="half.txt", content="x\n")),
             ProviderError("usage_limit", "claude -p error: You've hit your limit")]
    seen: list[dict] = []

    def sleep(seconds: float) -> None:
        seen.append({"said": json.loads((tmp_path / "state" / ALIVE).read_text()),
                     "listed": data.projects(tmp_path)[0],
                     "agents": data.project(tmp_path, "state")["agents"]})

    one = "[[milestone]]" + TWO.split("[[milestone]]")[1]
    p = project(tmp_path, plan(tmp_path, one), repo, Scripts(limit, write("a.txt", "a\n")))
    before = time.time()
    assert p.run_waiting(1800, 5, sleep=sleep) == DONE
    said = seen[0]["said"]["waiting"]
    assert said["why"] == "usage limit reached" and (said["wait"], said["of"]) == (1, 5)
    assert before + 1799 < said["until"] < time.time() + 1801
    assert seen[0]["listed"]["status"] == "waiting" and seen[0]["agents"] == []
    assert seen[0]["listed"]["waiting"]["until"] == said["until"]
    assert not (tmp_path / "state" / ALIVE).exists() and data.projects(tmp_path)[0]["status"] == "done"


def test_a_sleeping_run_never_speaks_over_or_removes_another_runs_word(tmp_path, repo):  # noqa: F811
    p = project(tmp_path, plan(tmp_path, TWO), repo, Scripts())
    p.out.mkdir(parents=True)
    other = {"pid": os.getpid() + 1, "t": time.time(), "waiting": None}
    with p._beating():
        assert not (p.out / ALIVE).exists(), "it has nothing to say before it holds the lock"
        (p.out / ALIVE).write_text(json.dumps(other))
        p.waiting = {"until": time.time() + 60, "why": "usage limit reached", "wait": 1, "of": 3}
        p._pulse()
        assert json.loads((p.out / ALIVE).read_text()) == other
    assert json.loads((p.out / ALIVE).read_text()) == other, "the other run's file is not removed"
    old = time.time() - 60
    os.utime(p.out / ALIVE, (old, old))  # the other run is gone
    with p._beating():
        p.waiting = {"until": 1.0, "why": "w", "wait": 1, "of": 3}
        p._pulse()
        assert json.loads((p.out / ALIVE).read_text())["pid"] == os.getpid()
    assert not (p.out / ALIVE).exists()


def test_a_plan_that_is_refused_leaves_no_folder_behind(tmp_path, repo):  # noqa: F811
    (repo / "dirty.txt").write_text("x\n")
    p = project(tmp_path, plan(tmp_path, TWO), repo, Scripts())
    code = None
    try:
        code = p.run()
    except Exception:
        pass
    assert code != DONE and not (p.out / ALIVE).exists()


def test_each_tool_result_is_logged_when_it_ends_not_when_the_turn_does(tmp_path):
    ws, run = tmp_path / "ws", tmp_path / "run"
    ws.mkdir()
    order: list[str] = []
    script = [say("", call("write_file", path="a.txt", content="a\n"), call("bash", command="true")),
              say("Done.")]
    agent = Agent(ScriptedProvider(script), LocalEnvironment(str(ws)), HarnessConfig(), run_dir=run)
    ran, logged = agent._run_call, agent.log.event

    def run_call(c):
        order.append(f"run {c.name}")
        return ran(c)

    def event(kind, /, **e):
        if kind == "tool_result":
            order.append(f"log {e['name']}")
        logged(kind, **e)

    agent._run_call, agent.log.event = run_call, event
    assert agent.run("t").completed
    assert order == ["run write_file", "log write_file", "run bash", "log bash"]


def test_reads_made_together_are_each_logged_as_they_end_even_when_one_breaks(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    for name in ("slow.txt", "fast.txt"):
        (ws / name).write_text(name)

    def batch(run: Path, breaks: bool) -> tuple[list[int], bool]:
        script = [say("", call("read_file", path="slow.txt"), call("read_file", path="fast.txt")),
                  say("Done.")]
        agent = Agent(ScriptedProvider(script), LocalEnvironment(str(ws)), HarnessConfig(),
                      run_dir=run)
        ran, logged, let_go, order = agent._run_call, agent.log.event, threading.Event(), []

        def run_call(c):
            if c.arguments["path"] == "slow.txt":
                assert let_go.wait(10), "the quick read's line was not logged while this one ran"
                if breaks:
                    raise RuntimeError("the slow read broke")
            return ran(c)

        def event(kind, /, **e):
            if kind == "tool_result":
                order.append(e["index"])
                let_go.set()  # only the quick read's line in the log lets the slow one finish
            logged(kind, **e)

        agent._run_call, agent.log.event = run_call, event
        return order, agent.run("t").completed

    assert batch(tmp_path / "a", breaks=False) == ([1, 0], True)
    assert batch(tmp_path / "b", breaks=True) == ([1], False), "the one that ended still says so"


# ---------------------------------------------------------------- what the page is told

def test_a_failed_milestone_puts_its_last_words_in_front_of_the_owner(demo):
    shown = data.project(demo, "tide-table-demo0002")
    assert shown["status"] == "failed"
    assert [(n["kind"], n["milestone"]) for n in shown["needs"]] == [("failed", "reader")]
    assert "06:21" in shown["needs"][0]["text"]
    stone = shown["stones"][0]
    assert (stone["stage"], stone["check"], stone["check_passed"]) == ("check", "check exit 1", False)


def test_who_made_a_model_and_how_it_is_reached():
    def v(model, provider):
        got = data.vendor(model, provider)
        return got["maker"], got["via"]

    assert v("claude-sonnet-5-5", "AnthropicProvider(claude-sonnet-5-5)")[0] == "Claude"
    assert "subscription" in v("claude-opus-5-5", "ClaudeCodeProvider(claude-opus-5-5 via "
                               "claude -p, subscription)")[1].lower()
    assert v("gpt-5-codex", "OpenAIProvider(gpt-5-codex at https://api.openai.com/v1)")[0] == "OpenAI"
    maker, via = v("llama-3.3-70b", "OpenAIProvider(llama-3.3-70b at http://localhost:8080/v1)")
    assert (maker, via) == ("Llama", "local server")
    assert v("some-new-thing", "Other(x)") == ("Some", "Other")


@pytest.mark.parametrize("name, args, where", [
    ("read_file", {"path": "a"}, "shelf"), ("grep_text", {"query": "x"}, "shelf"),
    ("list_files", {}, "shelf"), ("glob_files", {}, "shelf"), ("recall_event", {}, "shelf"),
    ("edit_file", {}, "desk"), ("write_file", {}, "desk"), ("update_plan", {}, "board"),
    ("web_fetch", {}, "window"), ("bash", {"command": "ls -la"}, "terminal"),
    ("bash", {"command": "pytest -q"}, "bench"), ("bash", {"command": "cd app && npm test"}, "bench"),
    ("bash", {"command": ".venv/bin/pytest tests"}, "bench"),
    ("bash", {"command": "go test ./..."}, "bench"), ("bash", {"command": "cargo test"}, "bench"),
    ("bash", {"command": "python -m unittest"}, "bench"), ("bash", {"command": "make test"}, "bench"),
    ("bash", {"command": "cat tests/test_a.py"}, "terminal"),
    ("bash", {"command": "git status"}, "terminal"), ("bash", None, "terminal")])
def test_where_in_the_workshop_a_tool_call_happens(name, args, where):
    assert data.place(name, args) == where


def test_only_new_turns_are_sent_after_the_first_read(demo):
    whole = data.run(demo, PLANES, "01-skeleton", "attempt-1")
    assert len(whole["turns"]) == whole["totals"]["turns"] > 3
    later = data.run(demo, PLANES, "01-skeleton", "attempt-1", after=whole["last_turn"] - 1)
    last = whole["last_turn"]  # the turn already shown comes again: its tools may have ended
    assert [t["turn"] for t in later["turns"]] == [last - 1, last]
    assert later["totals"] == whole["totals"]


def test_the_made_up_build_shows_everything_a_real_one_can(demo):
    run = data.run(demo, PLANES, "02-flights", "attempt-1")
    assert run["start"]["tier"] == "T4" and run["start"]["tools"] == "full tools"
    assert (run["start"]["soft"], run["start"]["hard"], run["start"]["window"]) == (0.6, 0.85, 200000)
    assert "bash" in run["start"]["tool_names"] and run["plan"]
    calls = [c for t in run["turns"] for c in t["calls"]]
    assert {c["place"] for c in calls} >= {"shelf", "desk", "board", "bench"}
    assert [c["exit"] for c in calls if c["place"] == "bench"] == [1, 1, 0]
    assert [m["kind"] for m in run["moments"]] == ["tidy"]
    flights = data.project(demo, PLANES)["stones"][1]
    assert [(e["kind"], e.get("passed")) for e in flights["runs"]] == [
        ("build", False), ("build", True), ("review", None)]
    assert (flights["tried"], flights["tries"], flights["left"], flights["protected"]) == (2, 2, 1, 1)


def test_the_made_up_build_plays_every_stage_and_never_breaks_the_page(tmp_path):
    made = Demo(tmp_path, pause=0.004)
    made.start()
    seen: set[str] = set()
    until = time.time() + 60
    want = {"building", "checking", "in review", "fixing", "waiting", "yours", "stuck", "sent back"}
    try:
        while not want <= seen and time.time() < until:
            shown = data.project(tmp_path, PLANES)
            seen.add(shown["status"])
            for a in shown["agents"]:
                seen.add(a["phase"])
                seen.update(m["kind"] for m in a["moments"])
                assert data.run(tmp_path, PLANES, a["stage"], a["name"], after=a["last_turn"])
            seen.update("sent back" for s in shown["stones"] if s["sent_back"])
    finally:
        made.close()
    assert want <= seen, sorted(want - seen)
    assert not any(t.is_alive() for t in made.threads)


def test_what_happened_to_an_agent_apart_from_its_tool_calls(demo):
    working(demo, model(1, "bash"), result(1, "bash", exit_code=2, is_error=True),
            {"t": 3, "type": "context", "action": "after_turn"},
            {"t": 3, "type": "context", "action": "elide", "observations": 4},
            {"t": 4, "type": "summary_call", "cost_usd": 0.5},
            {"t": 5, "type": "stuck", "kind": "reminder", "tool": "bash"},
            {"t": 6, "type": "model_call_failed", "cost_usd": 0.25},
            {"t": 7, "type": "limit", "reason": "steps", "detail": "300 steps used"},
            {"t": 8, "type": "context", "action": "overflow"})
    agent = data.project(demo, PLANES)["agents"][0]
    assert [m["kind"] for m in agent["moments"]] == ["tidy", "summary", "stuck", "trouble", "limit",
                                                     "overflow"]
    assert [m["seq"] for m in agent["moments"]] == [1, 2, 3, 4, 5, 6]
    assert "4 old results" in agent["moments"][0]["text"] and "bash" in agent["moments"][2]["text"]
    assert agent["turns"][0]["calls"][0]["exit"] == 2 and agent["totals"]["errors"] == 1
    assert agent["totals"]["cost"] == 0.85, "a summary and a failed call are paid for too"


@pytest.mark.parametrize("events, phase, stage, doing", [
    ([], "building", "build", "thinking"),
    ([model(1, "bash")], "building", "build", "tool"),
    ([model(1, "bash"), result(1, "bash"),
      {"t": 3, "type": "run_end", "stop_reason": "completed", "cost_usd": 0.4}],
     "checking", "check", "done"),
])
def test_where_a_working_builder_is_on_the_line(demo, events, phase, stage, doing):
    working(demo, *events)
    shown = data.project(demo, PLANES)
    agent, stone = shown["agents"][0], shown["stones"][2]
    assert (agent["phase"], stone["stage"], agent["doing"]["state"]) == (phase, stage, doing)
    assert stone["tried"] == 1 and stone["now"]["name"] == "attempt-1"


def test_a_reviewer_at_work_is_shown_in_review(demo):
    working(demo, model(1, "read_file"), role="reviewer")
    shown = data.project(demo, PLANES)
    agent = shown["agents"][0]
    assert (agent["role"], agent["phase"], agent["round"]) == ("reviewer", "in review", 1)
    assert shown["stones"][2]["stage"] == "review"


BUILT = {"time": "2026-01-01T10:00:00", "passed": True}
SEEN = {"time": "2026-01-01T11:00:00", "blocking": [], "later": [], "unusable": None}


@pytest.mark.parametrize("status, rec, m, builds, reviews, stage", [
    ("pending", {}, {}, [], [], "task"),
    ("stopped", {}, {"review": True}, [{**BUILT, "passed": None}], [], "build"),
    ("failed", {}, {"review": True}, [{**BUILT, "passed": False}], [], "check"),
    ("stopped", {}, {"review": True}, [BUILT], [], "review"),
    ("stopped", {}, {"review": False}, [BUILT], [], "save"),
    ("stopped", {}, {"review": True}, [BUILT], [{**SEEN, "blocking": [{}]}], "review"),
    ("stopped", {}, {"review": True}, [BUILT], [{**SEEN, "unusable": "the backend failed"}],
     "review"),
    ("stopped", {}, {"review": True}, [BUILT], [SEEN], "save"),
    ("stopped", {}, {"review": True}, [{**BUILT, "time": "2026-01-01T12:00:00", "passed": False}],
     [{**SEEN, "blocking": [{}]}], "check"),
    ("passed", {}, {"checkpoint": False}, [BUILT], [SEEN], "save"),
    ("passed", {}, {"checkpoint": True}, [BUILT], [SEEN], "you"),
    ("passed", {"reviewed": True}, {"checkpoint": True}, [BUILT], [SEEN], "save"),
])
def test_where_a_milestone_stands_between_two_agents(status, rec, m, builds, reviews, stage):
    assert data._stage(status, None, rec, m, builds, reviews) == stage


def test_a_review_that_could_not_be_used_is_never_shown_as_a_good_one(demo):
    path = demo / PLANES / "state.json"
    state = json.loads(path.read_text())
    review = state["milestones"]["skeleton"]["reviews"][0]
    review.update(blocking=[], later=[], unusable="the model backend failed (transient)")
    path.write_text(json.dumps(state))
    shown = data.project(demo, PLANES)
    assert shown["stones"][0]["runs"][-1]["unusable"] == "the model backend failed (transient)"
    assert ("no review", "skeleton") in [(n["kind"], n["milestone"]) for n in shown["needs"]]


def test_done_means_every_milestone_of_the_plan_as_it_is_now(tmp_path, repo):  # noqa: F811
    s = Scripts(write("a.txt", "a\n"), write("b.txt", "b\n"))
    assert project(tmp_path, plan(tmp_path, TWO), repo, s).run() == DONE
    assert data.projects(tmp_path)[0]["status"] == "done"
    plan(tmp_path, TWO.replace('id = "first"', 'id = "other"'))  # one was swapped for a new one
    shown = data.project(tmp_path, "state")
    assert (shown["status"], shown["passed"], shown["milestones"]) == ("stopped", 1, 2)
    assert [(m["id"], m.get("removed", False)) for m in shown["stones"]] == [
        ("other", False), ("second", False), ("first", True)]
    plan(tmp_path, TWO.replace('done = "test -f b.txt"', 'done = "test -f b.txt"\ncheckpoint = true'))
    shown = data.project(tmp_path, "state")
    assert shown["status"] == "yours" and shown["stones"][1]["stage"] == "you"
    assert [n["kind"] for n in shown["needs"]] == ["checkpoint"]


BREAKS = [say("", call("bash", command="rm a.txt && echo b > b.txt")), say("Done.")]


def gate(folder: Path, **said) -> None:
    """Change what the state file says of the final gate; `passed=...` or `drop=True`."""
    state = json.loads((folder / "state.json").read_text())
    state.pop("final") if said.get("drop") else state["final"].update(said)
    (folder / "state.json").write_text(json.dumps(state))


def test_done_also_means_the_finished_work_passed_its_gate(tmp_path, repo):  # noqa: F811
    p = project(tmp_path, plan(tmp_path, TWO), repo, Scripts(write("a.txt", "a\n"), BREAKS))
    assert p.run() == FAILED, "the second milestone removed what the first built"
    shown = data.project(tmp_path, "state")
    assert (shown["status"], shown["passed"], shown["milestones"]) == ("failed", 2, 2)
    assert shown["final"]["state"] == "failed" and shown["final"]["checks"] == [
        {"what": "milestone first", "passed": False, "verdict": "exit 1"},
        {"what": "milestone second", "passed": True, "verdict": "exit 0"}]
    need = shown["needs"][0]
    assert (need["kind"], need["where"]) == ("final", "milestone first")
    assert "$ test -f a.txt" in need["text"]
    assert data.projects(tmp_path)[0]["status"] == "failed"
    gate(tmp_path / "state", passed=None)  # as a run killed in the middle of the gate leaves it
    shown = data.project(tmp_path, "state")
    assert shown["status"] == "stopped" and shown["final"]["state"] == "checking"
    assert not [n for n in shown["needs"] if n["kind"] == "final"]
    beat(tmp_path / "state")
    assert data.project(tmp_path, "state")["status"] == "running"
    (tmp_path / "state" / ALIVE).unlink()
    gate(tmp_path / "state", passed=True)
    shown = data.project(tmp_path, "state")
    assert shown["status"] == "done" and shown["final"]["state"] == "passed"
    gate(tmp_path / "state", drop=True)  # a build from before there was a gate
    shown = data.project(tmp_path, "state")
    assert shown["status"] == "done" and shown["final"] is None


def test_the_page_reads_a_plan_the_way_the_harness_does(tmp_path):
    body = TWO.replace('done = "test -f a.txt"', 'done = "test -f a.txt"\nretries = 3\n'
                       'checkpoint = true\nprotect = ["x/**"]\nreview = false')
    body = 'protect = ["tests/**"]\n' + body.replace('done = "test -f b.txt"',
                                                     'done = "test -f b.txt"\npreview = "/"')
    path = plan(tmp_path, body)
    real = load_plan(path)
    mine = data._plan({"plan": str(path)})
    assert [(m["id"], m["title"], m["done"], m["checkpoint"], m["tries"]) for m in mine] == [
        (m.id, m.title, m.done, m.checkpoint, m.retries + 1) for m in real.milestones]
    assert [m["review"] for m in mine] == [False, True] and [m["protected"] for m in mine] == [2, 1]
    assert mine[1]["checkpoint"] is True, "a milestone with a preview always stops for its owner"


# ---------------------------------------------------------------- nothing outside its folder

@pytest.mark.parametrize("pid, stage, name", [
    ("..", "01-skeleton", "attempt-1"), (PLANES, "..", "state.json"),
    (PLANES, "01-skeleton", ".."), ("nope", "01-skeleton", "attempt-1"),
    (PLANES, "01-skeleton", "attempt-99"), (PLANES, "", "attempt-1"), ("", "", "")])
def test_a_name_that_is_not_a_run_reads_nothing(demo, pid, stage, name):
    assert data.run(demo, pid, stage, name) is None


def test_a_run_folder_named_in_state_but_lying_elsewhere_is_not_read(demo, tmp_path_factory):
    outside = tmp_path_factory.mktemp("elsewhere") / "x" / "attempt-1"
    log(outside, {"t": 0, "type": "run_start", "model": "secret-model", "provider": "P"})
    path = demo / PLANES / "state.json"
    saved = json.loads(path.read_text())
    saved["milestones"]["skeleton"]["attempts"][0]["run_dir"] = str(outside)
    saved["milestones"]["booking"] = {"status": "running", "attempts": [], "reviews": [],
                                      "running": {"attempt": 1, "run_dir": str(outside)}}
    path.write_text(json.dumps(saved))
    beat(demo / PLANES)
    assert "secret-model" not in json.dumps(data.project(demo, PLANES))


def test_a_build_copied_to_another_folder_still_shows_its_runs(demo, tmp_path_factory, monkeypatch):
    there = tmp_path_factory.mktemp("copies")
    (demo / PLANES).rename(there / PLANES)  # every run_dir in its state names the old place
    shown = data.project(there, PLANES)
    assert [len(s["runs"]) for s in shown["stones"][:2]] == [2, 3]
    assert shown["stones"][0]["runs"][0]["model"] == "claude-sonnet-5-5"
    assert data.run(there, PLANES, "01-skeleton", "attempt-1")["totals"]["turns"] > 3
    monkeypatch.chdir(there)
    assert len(data.project(Path("."), PLANES)["stones"][0]["runs"]) == 2, "a relative root too"


def test_a_plan_cannot_make_the_page_show_a_file(demo, tmp_path_factory):
    secret = tmp_path_factory.mktemp("private") / "secret.txt"
    secret.write_text("the-secret-words")
    folder = demo / PLANES
    (folder / "plan.toml").write_text(
        f'name = "x"\n[[milestone]]\nid = "skeleton"\ntask_file = "{secret}"\ndone = "true"\n'
        '[[milestone]]\nid = "flights"\ntask_file = "../../../../etc/hosts"\ndone = "true"\n')
    shown = data.project(demo, PLANES)
    assert "the-secret-words" not in json.dumps(shown) and "localhost" not in json.dumps(shown)
    assert [(s["task"], s["task_file"]) for s in shown["stones"][:2]] == [
        ("", "secret.txt"), ("", "hosts")]


def test_a_link_out_of_the_folder_is_not_followed(demo, tmp_path_factory):
    outside = tmp_path_factory.mktemp("outside")
    (outside / "secret.txt").write_text("the-secret-words")
    log(outside / "attempt-1", {"t": 0, "type": "run_start", "model": "secret-model"},
        {"t": 1, "type": "model_call", "turn": 1, "text": "the-secret-words", "tool_calls": []})
    (outside / "state.json").write_text(json.dumps({"name": "the-secret-words", "milestones": {}}))
    run = demo / PLANES / "01-skeleton" / "attempt-1"
    for name in ("check.txt", "result.json", "turns.jsonl"):
        (run / name).unlink(missing_ok=True)
        (run / name).symlink_to(outside / "secret.txt")
    (run / "events" / "1.json").unlink()
    (run / "events" / "1.json").symlink_to(outside / "secret.txt")
    (demo / PLANES / "01-skeleton" / "attempt-7").symlink_to(outside / "attempt-1")
    (demo / "linked-build").symlink_to(outside)
    (demo / PLANES / ALIVE).unlink()
    (demo / PLANES / ALIVE).symlink_to(outside / "secret.txt")
    shown = data.run(demo, PLANES, "01-skeleton", "attempt-1")
    assert "check" not in shown and shown["final"] == "" and not shown["settled"]
    assert data.run(demo, PLANES, "01-skeleton", "attempt-7") is None
    assert data.project(demo, "linked-build") is None
    everything = json.dumps([data.projects(demo), data.project(demo, PLANES), shown])
    assert "the-secret-words" not in everything and "secret-model" not in everything


# ---------------------------------------------------------------- files that hold nonsense

WRONG = [None, True, 0, -3, 2.5, 1e308, 10**400, float("nan"), float("-inf"), "", "x y.z<b>&", "../..",
         [], [1, "a", None, {}], {}, {"a": {"b": [1]}}]


def places(value, at=()):
    """Every place in a JSON value, as the keys and positions that lead to it."""
    yield at
    if isinstance(value, dict):
        for k, v in value.items():
            yield from places(v, (*at, k))
    elif isinstance(value, list):
        for i, v in enumerate(value):
            yield from places(v, (*at, i))


def swapped(value, at, new):
    if not at:
        return new
    if isinstance(value, dict):
        return {k: swapped(v, at[1:], new) if k == at[0] else v for k, v in value.items()}
    return [swapped(v, at[1:], new) if i == at[0] else v for i, v in enumerate(value)]


def kinds(value, at="", into=None) -> dict[str, set[str]]:
    """Which kinds of value sit at each place of what the page is told."""
    into = {} if into is None else into
    kind = "number" if type(value) in (int, float) else type(value).__name__
    into.setdefault(at, set()).add(kind)
    if isinstance(value, dict):
        for k, v in value.items():
            kinds(v, f"{at}.{k}", into)
    elif isinstance(value, list):
        for v in value:
            kinds(v, at + "[]", into)
    return into


def told(base: Path, run: tuple[str, str] | None = None) -> list:
    out = [data.projects(base), data.project(base, PLANES)]
    return [*out, data.run(base, PLANES, *run)] if run else out


def a_busy_build(demo: Path) -> Path:
    """The made-up build with an agent at work whose log holds one of everything."""
    folder = demo / PLANES
    plan_file = folder / "plan.json"
    plan_file.write_text(json.dumps(tomllib.loads((folder / "plan.toml").read_text())))
    state = json.loads((folder / "state.json").read_text())
    state["plan"] = str(plan_file)
    state["milestones"]["skeleton"].update(warning="w", fix_unreviewed=2, stopped_because="b")
    state["final"] = {"commit": "abc1234def", "passed": False, "commands": ["true"], "checks": [
        {"what": "milestone skeleton", "command": "true", "passed": True, "verdict": "exit 0"},
        {"what": "final check 1", "command": "false", "passed": False, "verdict": "exit 1"}]}
    (folder / "final").mkdir()
    (folder / "final" / "check.txt").write_text("$ false\nfinal check 1: exit 1\n")
    state["milestones"]["flights"]["reviews"][0].update(
        unusable="the backend failed", blocking=[{"where": "a.py:1", "problem": "p",
                                                  "evidence": "e", "severity": "high"}])
    (folder / "state.json").write_text(json.dumps(state))
    run = working(
        demo, model(1, "bash", "read_file", "update_plan"),
        result(1, "bash", exit_code=1, is_error=True, timed_out=True),
        result(1, "read_file", permission_denied=True), result(1, "update_plan"),
        {"t": 3, "type": "context", "action": "elide", "observations": 4},
        {"t": 4, "type": "summary_call", "cost_usd": 0.5}, {"t": 4, "type": "summary_failed"},
        {"t": 5, "type": "stuck", "kind": "reminder", "tool": "bash"},
        {"t": 6, "type": "model_call_failed", "cost_usd": 0.25},
        {"t": 6, "type": "internal_error", "error": "boom"},
        {"t": 7, "type": "limit", "reason": "steps", "detail": "300 steps used"},
        {"t": 8, "type": "context", "action": "overflow"}, model(2, "bash"),
        {"t": 9, "type": "run_end", "stop_reason": "completed", "turns": 2, "cost_usd": 1.5,
         "error": "e"})
    steps = [{"content": "do it", "status": "in_progress", "activeForm": "doing it"}]
    message(run, 1, 1, ("bash", {"command": "pytest -q"}), ("read_file", {"path": "a.py"}),
            ("update_plan", {"plan": steps}))
    (run / "result.json").write_text(json.dumps({"final_text": "Done."}))
    (run / "check.txt").write_text("$ pytest -q\nexit 0\n")
    beat(folder, waiting=None)
    return run


def the_usual_kinds(demo: Path, run: Path) -> dict[str, set[str]]:
    usual: dict[str, set[str]] = {}
    for stage, name in (("03-booking", "attempt-1"), ("01-skeleton", "attempt-1"),
                        ("02-flights", "review")):
        kinds(told(demo, (stage, name)), into=usual)
    beat(demo / PLANES, waiting={"until": time.time() + 60, "why": "w", "wait": 1, "of": 3})
    kinds(told(demo), into=usual)
    log(run.with_name("attempt-2"), start(), model(1, "bash"))  # one still at work
    kinds([data.run(demo, PLANES, "03-booking", "attempt-2")], into=usual)
    beat(demo / PLANES, waiting=None)
    for at in [at for at in usual if at.startswith("[].")]:  # an agent is shown as its run is
        usual.setdefault("[].agents[]" + at[2:], set()).update(usual[at])
        if at.startswith("[].doing"):  # and so is the one named on a build's line in the list
            usual.setdefault("[][].now" + at[2:], set()).update(usual[at])
    for where in {*data.PLACES.values(), "terminal", "bench"}:  # a count for each place used
        usual[f"[].totals.places.{where}"] = usual[f"[].agents[].totals.places.{where}"] = {
            "number"}
    return usual


# the places where the page is ready for "not known"
MAYBE = (".final", ".gate", ".end", ".end.cost", ".end.turns", ".end.error", ".start.window", ".start.soft",
         ".start.hard", ".start.max_steps", ".totals.window", ".totals.cost", ".turns[].cost",
         ".runs[].cost",
         ".runs[].turns", ".runs[].passed")


def strange(usual: dict[str, set[str]], got: list) -> list[str]:
    json.dumps(got, allow_nan=False)  # a page cannot read NaN or Infinity
    seen = kinds(got)
    for at in seen:
        if at.endswith(MAYBE):
            seen[at].discard("NoneType")
    return sorted(f"{at}: {sorted(seen[at] - usual.get(at, set()))}" for at in seen
                  if not seen[at] <= usual.get(at, set()))


def test_a_state_file_that_holds_nonsense_never_breaks_the_page(demo):
    run = a_busy_build(demo)
    usual = the_usual_kinds(demo, run)
    path = demo / PLANES / "state.json"
    good = json.loads(path.read_text())
    tried = 0
    for at in places(good):
        for wrong in WRONG:
            path.write_text(json.dumps(swapped(good, at, wrong)))
            beat(demo / PLANES)
            got = [x for x in told(demo, ("03-booking", "attempt-1")) if x is not None]
            assert strange(usual, got) == [], (at, wrong)
            tried += 1
    assert tried > 1000


@pytest.mark.parametrize("which", ["events.jsonl", "turns.jsonl", "events/1.json", "result.json",
                                   "alive.json", "plan.json"])
def test_a_run_file_that_holds_nonsense_never_breaks_the_page(demo, which):
    run = a_busy_build(demo)
    if which == "turns.jsonl":  # the tiers that keep whole turns and no message files
        (run / "events" / "1.json").unlink()
        (run / "events").rmdir()
        (run / which).write_text(json.dumps({
            "turn": 1, "text": "t", "tool_calls": [
                {"id": "c1", "name": "bash", "arguments": {"command": "pytest -q"}},
                {"id": "c2", "name": "read_file", "arguments": {"path": "a.py"}},
                {"id": "c3", "name": "update_plan", "arguments": {"plan": [
                    {"content": "do it", "status": "in_progress", "activeForm": "doing"}]}}],
            "observations": [{"call_id": "c1", "content": "x"}]}) + "\n")
    usual = the_usual_kinds(demo, run)
    path = demo / PLANES / which if which in ("alive.json", "plan.json") else run / which
    if which == "alive.json":
        beat(demo / PLANES, waiting={"until": time.time() + 60, "why": "w", "wait": 1, "of": 3})
    lines = [json.loads(line) for line in path.read_text().splitlines()]
    tried = 0
    for n, line in enumerate(lines):
        for at in places(line):
            for wrong in WRONG:
                data._runs.clear()
                data._sums.clear()
                changed = [swapped(line, at, wrong) if i == n else x for i, x in enumerate(lines)]
                path.write_text("\n".join(json.dumps(x) for x in changed) + "\n")
                got = [x for x in told(demo, ("03-booking", "attempt-1")) if x is not None]
                assert strange(usual, got) == [], (n, at, wrong)
                tried += 1
    assert tried >= 30


# ---------------------------------------------------------------- reading a log that is still written

def test_a_run_costs_what_it_says_it_cost(demo):
    run = demo / PLANES / "09-x" / "attempt-1"
    log(run, start(), model(1, cost=1.0), {"t": 2, "type": "summary_call", "cost_usd": 2.0},
        {"t": 3, "type": "model_call_failed", "cost_usd": 3.0},
        {"t": 4, "type": "summary_failed", "cost_usd": 0.5})
    assert data.run(demo, PLANES, "09-x", "attempt-1")["totals"]["cost"] == 6.5
    log(run, {"t": 5, "type": "run_end", "stop_reason": "completed", "cost_usd": 7.25})
    assert data.run(demo, PLANES, "09-x", "attempt-1")["totals"]["cost"] == 7.25, "its own total"


@pytest.mark.parametrize("second", ["longer", "same size", "shorter"])
def test_a_log_started_again_is_read_from_its_start(demo, second):
    run = demo / PLANES / "09-x" / "attempt-1"
    log(run, start(), model(1, "bash", cost=1.0, text="old"), result(1, "bash"),
        {"t": 3, "type": "run_end", "stop_reason": "completed", "cost_usd": 1.0})
    old = data.run(demo, PLANES, "09-x", "attempt-1")
    assert old["end"] and old["totals"]["cost"] == 1.0
    size = (run / "events.jsonl").stat().st_size
    (run / "events.jsonl").unlink()
    again = [{**start(), "model": "gpt-5-codex"}, model(1, "read_file", cost=0.5)]
    if second == "longer":
        again += [result(1, "read_file"), model(2, "bash", cost=0.5), result(2, "bash")] * 3
    log(run, *again)
    if second == "same size":
        with open(run / "events.jsonl", "a") as fh:
            fh.write(" " * (size - (run / "events.jsonl").stat().st_size - 1) + "\n")
        assert (run / "events.jsonl").stat().st_size == size
    new = data.run(demo, PLANES, "09-x", "attempt-1")
    assert new["end"] is None and new["start"]["model"] == "gpt-5-codex"
    assert new["turns"][0]["calls"][0]["name"] == "read_file"
    assert new["totals"]["cost"] == (2.0 if second == "longer" else 0.5)


def test_a_line_still_being_written_waits_for_the_next_read(demo):
    run = demo / PLANES / "09-x" / "attempt-1"
    log(run, start())
    half = json.dumps(model(1, "bash"))
    with open(run / "events.jsonl", "a") as fh:
        fh.write(half[:40])
    assert data.run(demo, PLANES, "09-x", "attempt-1")["totals"]["turns"] == 0
    with open(run / "events.jsonl", "a") as fh:
        fh.write(half[40:] + "\n")
    assert data.run(demo, PLANES, "09-x", "attempt-1")["totals"]["turns"] == 1


def test_what_a_tool_was_given_is_shown_whichever_file_arrives_first(demo):
    run = demo / PLANES / "09-x" / "attempt-1"
    log(run, start(), model(1, "bash"))
    message(run, 1, 1, ("bash", {"command": "ls"}))
    assert data.run(demo, PLANES, "09-x", "attempt-1")["doing"]["brief"] == "ls"
    message(run, 2, 2, ("bash", {"command": "pytest -q"}))  # its line in the log comes later
    assert data.run(demo, PLANES, "09-x", "attempt-1")["last_turn"] == 1
    log(run, result(1, "bash"), model(2, "bash"))
    shown = data.run(demo, PLANES, "09-x", "attempt-1")
    assert [(c["brief"], c["place"]) for c in shown["turns"][1]["calls"]] == [("pytest -q", "bench")]
    (run / "events" / "3.json").write_text('{"id": 3, "kind": "assi')  # half written
    log(run, result(2, "bash"), model(3, "read_file"))
    assert data.run(demo, PLANES, "09-x", "attempt-1")["turns"][2]["calls"][0]["brief"] == ""
    message(run, 3, 3, ("read_file", {"path": "a.py"}))
    assert data.run(demo, PLANES, "09-x", "attempt-1")["turns"][2]["calls"][0]["brief"] == "a.py"
    (run / "events" / "4.json").write_text("not json at all")  # broken for good, and not new
    old = time.time() - data.SETTLE_S - 1
    os.utime(run / "events" / "4.json", (old, old))
    log(run, result(3, "read_file"), model(4, "bash"), result(4, "bash"), model(5, "bash"))
    message(run, 5, 5, ("bash", {"command": "make"}))
    shown = data.run(demo, PLANES, "09-x", "attempt-1")
    assert [t["calls"][0]["brief"] for t in shown["turns"][3:]] == ["", "make"], \
        "one file that cannot be read does not hide the ones after it"


def test_a_run_in_a_tier_that_keeps_no_message_files_still_shows_its_plan_and_commands(tmp_path):
    ws, out = tmp_path / "ws", tmp_path / "builds" / "p" / "01-m" / "attempt-1"
    ws.mkdir()
    steps = [{"content": "do it", "status": "in_progress", "activeForm": "doing it"}]
    script = [say("plan", call("update_plan", plan=steps)),
              say("go", call("bash", command="echo hi")), say("Done.")]
    for tier in ("T0", "T4"):
        run = out.with_name(f"attempt-{tier}")
        Agent(ScriptedProvider(list(script)), LocalEnvironment(str(ws)),
              HarnessConfig(tier=tier), run_dir=run).run("t")
        assert (run / "events").is_dir() == (tier == "T4")
    (out.parents[1] / "state.json").write_text(json.dumps({"name": "p", "milestones": {}}))
    for tier in ("T0", "T4"):
        shown = data.run(tmp_path / "builds", "p", "01-m", f"attempt-{tier}")
        assert [s["content"] for s in shown["plan"]] == ["do it"], tier
        assert [(c["name"], c["brief"]) for t in shown["turns"] for c in t["calls"]] == [
            ("update_plan", "1 steps"), ("bash", "echo hi")], tier


def test_reading_while_a_log_is_started_again_never_breaks(demo):
    run = demo / PLANES / "09-x" / "attempt-1"
    stop, broke = threading.Event(), []

    def read() -> None:
        while not stop.is_set():
            try:
                data.run(demo, PLANES, "09-x", "attempt-1")
                data.project(demo, PLANES)
            except Exception as e:
                broke.append(repr(e))
                return

    log(run, start(), model(1, "bash"))
    readers = [threading.Thread(target=read) for _ in range(4)]
    for r in readers:
        r.start()
    for i in range(60):
        (run / "events.jsonl").unlink()
        log(run, start(), *[model(n, "bash", cost=i) for n in range(1, 2 + i % 7)])
    stop.set()
    for r in readers:
        r.join(timeout=10)
    assert broke == []


def test_old_runs_are_not_kept_in_memory_nor_read_again(demo, monkeypatch):
    folder = demo / PLANES
    state = json.loads((folder / "state.json").read_text())
    attempts = state["milestones"]["skeleton"]["attempts"]
    for i in range(data.KEEP + 16):
        run = folder / "01-skeleton" / f"old-{i}"
        log(run, start(), model(1, "bash"), {"t": 2, "type": "run_end", "stop_reason": "completed"})
        attempts.append({"run_dir": str(run), "passed": True, "time": f"2026-01-01T00:{i:02d}:00"})
        assert data.run(demo, PLANES, "01-skeleton", f"old-{i}")
    (folder / "state.json").write_text(json.dumps(state))
    assert len(data._runs) <= data.KEEP
    assert len(data.project(demo, PLANES)["stones"][0]["runs"]) == data.KEEP + 16 + 2
    assert len(data._runs) <= data.KEEP
    reads: list[Path] = []
    monkeypatch.setattr(data._Run, "read", lambda self: reads.append(self.path))
    data.project(demo, PLANES)
    assert reads == [], "a run that has ended is looked at, not read again"


# ---------------------------------------------------------------- the server

def test_the_server_answers_reads_only_and_only_by_a_local_name(site):
    code, headers, body = get(site + "/api/projects")
    assert code == 200 and {p["name"] for p in json.loads(body)["projects"]} == {
        "paper-planes", "tide-table"}
    assert headers["Cache-Control"] == "no-store"
    assert "default-src 'self'" in headers["Content-Security-Policy"]
    assert "unsafe-inline" not in headers["Content-Security-Policy"].split("style-src")[0]
    for part in ("base-uri 'none'", "form-action 'none'", "object-src 'none'", "frame-ancestors 'self'"):
        assert part in headers["Content-Security-Policy"]
    assert headers["Cross-Origin-Resource-Policy"] == "same-origin"
    assert headers["Server"].strip() == "lintel-watch", "it does not say which Python serves it"
    assert get(site + "/api/projects", host="evil.example")[0] == 403
    assert get(site + "/api/projects", host="evil.example:8787")[0] == 403
    for path in ("/", f"/p/{PLANES}", "/app.js", "/room.css", "/buddy.css",
                 "/theme.js", "/kit/logo.svg", "/kit/kit.css", "/kit/fonts/noto-arabic.woff2"):
        assert get(site + path)[0] == 200, path
    for path in ("/kit/audit.py", "/kit/../pyproject.toml", "/kit/%2e%2e/pyproject.toml",
                 "/p/..", "/api/projects/../..", "/state.json", "/static/room.js", "/watch.js",
                 f"/api/projects/{PLANES}/runs/01-skeleton/..", f"/api/projects/{PLANES}/alive.json"):
        assert get(site + path)[0] == 404, path
    req = urllib.request.Request(site + "/api/projects", data=b"{}", method="POST")
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(req, timeout=5)
    assert e.value.code == 403, "the one writing route wants the page's token"
    for method in ("PUT", "DELETE", "PATCH"):
        req = urllib.request.Request(site + "/api/projects", data=b"{}", method=method)
        with pytest.raises(urllib.error.HTTPError) as e:
            urllib.request.urlopen(req, timeout=5)
        assert e.value.code == 501, method


@pytest.mark.parametrize("host, allowed, ok", [
    ("127.0.0.1:8787", (), True), ("localhost", (), True), ("[::1]:8787", (), True),
    ("LOCALHOST:9", (), True), ("192.168.1.20:8787", (), True), ("[fe80::1]:8787", (), True),
    ("evil.example:8787", (), False), ("evil.example", (), False), ("", (), False),
    ("127.0.0.1.evil.example", (), False), ("mybox.lan:8787", ("mybox.lan",), True),
    ("MyBox.lan", ("mybox.lan",), True), ("other.lan", ("mybox.lan",), False),
    ("localhost.evil.example", (), False), ("0x7f.1", (), False)])
def test_which_names_the_page_answers_to(host, allowed, ok):
    assert server.named(host, allowed) is ok


def test_listening_on_every_address_still_refuses_a_name_that_is_not_ours(demo):
    srv = server.serve(demo, host="0.0.0.0", port=0, allowed=("Mybox.lan",))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    site = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        assert get(site + "/api/projects", host="evil.example:8787")[0] == 403
        assert get(site + "/api/projects", host="10.0.0.5:8787")[0] == 200
        assert get(site + "/api/projects", host="mybox.lan:8787")[0] == 200
    finally:
        srv.shutdown()
        srv.server_close()


def test_the_kit_the_page_is_built_from_closes_every_block_it_opens():
    css = re.sub(r"/\*.*?\*/", "", (server.KIT / "kit.css").read_text(), flags=re.S)

    def depth_at(text: str) -> int:
        return css[:css.index(text)].count("{") - css[:css.index(text)].count("}")

    assert css.count("{") == css.count("}")
    for rule in (":root[data-theme=dark]{", "*,*::before,*::after{box-sizing:border-box}", "body{",
                 ".card{", ".btn{", ".modal"):
        assert depth_at(rule) == 0, f"{rule} sits inside another block, so it only applies there"
    broken = css.replace("}}\n:root[data-theme=dark]{", "}\n:root[data-theme=dark]{", 1) + "}"
    assert broken != css and broken.count("{") == broken.count("}")
    inside = broken[:broken.index("body{")]
    assert inside.count("{") - inside.count("}") == 1, "this test would not see the old mistake"


# ---------------------------------------------------------------- the command

class Stopped:
    server_address = ("127.0.0.1", 8787)

    def __init__(self, asked: list):
        self.asked = asked

    def serve_forever(self):
        self.asked.append(sorted(p.name for p in self.asked[0][0].iterdir()))
        raise KeyboardInterrupt

    def server_close(self):
        pass


def test_watch_listens_on_this_computer_by_default_and_tidies_its_made_up_build(monkeypatch,
                                                                                capsys):
    asked: list = []

    def serve(base, host, port, dev=False, allowed=(), demo=None):
        if demo:
            assert base == data.root() and demo != base
        asked.append((demo or base, host, port, dev, allowed))
        return Stopped(asked)

    monkeypatch.setattr(server, "serve", serve)
    assert cli.main(["watch", "--demo"]) == 0
    (base, host, port, dev, allowed), listed = asked
    assert (host, port, dev, allowed) == ("127.0.0.1", 8787, False, ())
    assert listed == [PLANES, "tide-table-demo0002"] and not base.exists()
    assert "http://127.0.0.1:8787/" in capsys.readouterr().out
    asked.clear()
    assert cli.main(["watch", "--root", "/tmp", "--host", "0.0.0.0", "--allow-host", "box.lan",
                     "--allow-host", "box"]) == 0
    assert asked[0][4] == ("box.lan", "box") and "--allow-host" in capsys.readouterr().err


def test_watch_opens_actual_free_port_when_busy(site, tmp_path, monkeypatch, capsys):
    opened = []
    monkeypatch.setattr("webbrowser.open", opened.append)
    monkeypatch.setattr(server.WatchServer, "serve_forever", lambda self: None)
    port = site.rsplit(":", 1)[1]
    assert cli.main(["watch", "--root", str(tmp_path), "--workspace", "--open",
                     "--port", port]) == 0
    output = capsys.readouterr()
    assert "is busy" in output.err and opened[0] in output.out
    assert opened[0].endswith("/workspace") and opened[0] != site + "/workspace"
    assert get(site + "/")[0] == 200


def test_a_port_in_use_is_said_plainly_and_leaves_nothing_behind(site, capsys, tmp_path,
                                                                 monkeypatch):
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    port = site.rsplit(":", 1)[1]
    assert cli.main(["watch", "--demo", "--port", port, "--strict-port"]) == 4
    assert "try another --port" in capsys.readouterr().err
    assert [p.name for p in tmp_path.iterdir() if p.name.startswith("lintel-demo-")] == []


@pytest.mark.parametrize("error", [KeyboardInterrupt, OSError])
def test_a_made_up_build_that_cannot_start_leaves_nothing_behind(tmp_path, monkeypatch, error):
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))

    def broken(self):
        (self.root / "half").mkdir()
        raise error("no")

    monkeypatch.setattr(Demo, "build", broken)
    try:
        cli.main(["watch", "--demo", "--port", "0"])
    except OSError:
        pass
    assert [p.name for p in tmp_path.iterdir() if p.name.startswith("lintel-demo-")] == []


def test_a_made_up_build_whose_writers_never_started_is_still_cleared_away(tmp_path, monkeypatch):
    monkeypatch.setattr("tempfile.tempdir", str(tmp_path))
    real, started = threading.Thread.start, []

    def start(self):
        started.append(self)
        if len(started) == 2:
            raise RuntimeError("can't start new thread")
        real(self)

    monkeypatch.setattr(threading.Thread, "start", start)
    with pytest.raises(RuntimeError, match="new thread"):
        cli.main(["watch", "--demo", "--port", "0"])
    monkeypatch.setattr(threading.Thread, "start", real)
    assert [p.name for p in tmp_path.iterdir() if p.name.startswith("lintel-demo-")] == []


# ---------------------------------------------------------------- what a second review found

def quick(fn, seconds: float = 15, pipes: tuple[Path, ...] = ()):
    """What `fn` gives, and a failure if it never does: nothing may wait on a file."""
    box: list = []

    def run() -> None:
        try:
            box.append((fn(), None))
        except BaseException as e:  # told to the test, not lost in a thread
            box.append((None, e))

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(seconds)
    if thread.is_alive():  # let it go first: left waiting, it keeps a lock the next test needs
        ends = []
        for pipe in pipes:  # both ends of a pipe opened let whoever waits on it go on
            for how in (os.O_RDONLY, os.O_WRONLY):
                with contextlib.suppress(OSError):
                    ends.append(os.open(pipe, how | os.O_NONBLOCK))
        for fd in reversed(ends):
            os.close(fd)
        thread.join(10)
        pytest.fail("something waited on a file that never answers"
                    + (", and still does" if thread.is_alive() else ""))
    got, broke = box[0]
    if broke is not None:
        raise broke
    return got


@pytest.mark.parametrize("where", [
    "01-skeleton/attempt-1/events.jsonl", "01-skeleton/attempt-1/turns.jsonl",
    "01-skeleton/attempt-1/check.txt", "01-skeleton/attempt-1/result.json",
    "01-skeleton/attempt-1/events", "01-skeleton/attempt-1", "01-skeleton", ALIVE, "state.json",
    "the plan"])
def test_a_pipe_where_a_file_should_be_holds_nothing_up(demo, tmp_path_factory, where):
    folder = demo / PLANES
    if where == "the plan":
        path = tmp_path_factory.mktemp("plans") / "plan.toml"
        state = json.loads((folder / "state.json").read_text())
        state["plan"] = str(path)
        (folder / "state.json").write_text(json.dumps(state))
    else:
        path = folder / where
    if path.is_dir():
        shutil.rmtree(path)
    else:
        path.unlink(missing_ok=True)
    os.mkfifo(path)
    quick(lambda: data.projects(demo), pipes=(path,))
    quick(lambda: data.project(demo, PLANES), pipes=(path,))
    quick(lambda: data.run(demo, PLANES, "01-skeleton", "attempt-1"), pipes=(path,))
    other = quick(lambda: data.run(demo, "tide-table-demo0002", "01-reader", "attempt-1"),
                  pipes=(path,))
    assert other["totals"]["turns"] > 0, "and everything else is still answered"


def test_no_link_under_the_builds_folder_is_followed_even_to_a_place_inside_it(demo):
    folder = demo / PLANES
    (folder / "01-skeleton" / "attempt-1").rename(folder / "01-skeleton" / "real")
    (folder / "01-skeleton" / "attempt-1").symlink_to(folder / "01-skeleton" / "real")
    assert data.run(demo, PLANES, "01-skeleton", "attempt-1") is None
    assert data.run(demo, PLANES, "01-skeleton", "real")["totals"]["turns"] > 3
    (demo / "linked").symlink_to(folder)
    assert data.project(demo, "linked") is None
    assert "linked" not in [p["id"] for p in data.projects(demo)]


def over(turns: int = 2) -> dict:
    return {"t": 9.0, "type": "run_end", "stop_reason": "completed", "turns": turns,
            "cost_usd": 0.2}


def test_a_log_of_any_size_is_read_in_pieces_and_only_its_latest_turns_are_kept(demo, monkeypatch):
    run = demo / PLANES / "09-long" / "attempt-1"
    log(run, start(), *[e for n in range(1, 61) for e in (model(n, "bash"), result(n, "bash"))])
    monkeypatch.setattr(data, "PER_READ", 2000)
    monkeypatch.setattr(data, "ROUNDS", 2)
    monkeypatch.setattr(data, "MAX_TURNS", 20)

    def look() -> dict:
        return data.run(demo, PLANES, "09-long", "attempt-1")

    first = look()
    assert 0 < first["last_turn"] < 60, "one look takes in only so much"
    for _ in range(40):
        seen = look()
    assert seen["last_turn"] == 60 and seen["totals"]["tools"] == 60
    assert 20 <= len(seen["turns"]) <= 22 and seen["turns"][-1]["turn"] == 60
    with data._lock:
        assert len(data._run(run, demo).turns) <= 22


def test_a_line_too_long_to_be_a_log_line_goes_by_and_what_follows_is_read(demo, monkeypatch):
    run = demo / PLANES / "09-wide" / "attempt-1"
    log(run, start(), model(1, "bash"))
    with open(run / "events.jsonl", "a") as fh:
        fh.write("x" * 5000)  # no end to it yet
    monkeypatch.setattr(data, "PER_READ", 600)
    monkeypatch.setattr(data, "LINE", 500)
    monkeypatch.setattr(data, "ROUNDS", 1)

    def look() -> dict:
        return data.run(demo, PLANES, "09-wide", "attempt-1")

    for _ in range(20):
        assert look()["last_turn"] == 1
    with data._lock:
        assert data._run(run, demo).events.offset > 4000, "it is not read again on every look"
    with open(run / "events.jsonl", "a") as fh:
        fh.write("x" * 300 + "\n" + json.dumps(model(2, "bash")) + "\n")
    for _ in range(20):
        seen = look()
    assert seen["last_turn"] == 2 and [t["turn"] for t in seen["turns"]] == [1, 2]


def briefs(seen: dict) -> list[str]:
    return [c["brief"] for t in seen["turns"] for c in t["calls"]]


def test_what_a_call_was_given_is_still_taken_in_after_the_run_is_over(demo):
    run = demo / PLANES / "09-late" / "attempt-1"
    log(run, start(), model(1, "bash"), result(1, "bash"), model(2, "bash"), result(2, "bash"),
        over())
    (run / "events").mkdir()

    def look() -> dict:
        return data.run(demo, PLANES, "09-late", "attempt-1")

    assert briefs(look()) == ["", ""] and briefs(look()) == ["", ""]  # a quiet look in between
    message(run, 10, 2, ("bash", {"command": "second"}))  # a copy brings 10 before 2
    assert briefs(look()) == ["", "second"]
    message(run, 2, 1, ("bash", {"command": "first"}))
    assert briefs(look()) == ["first", "second"]
    whole = demo / PLANES / "09-late" / "attempt-2"  # a tier that keeps only the whole turns
    log(whole, start(tier="T0"), model(1, "bash"), result(1, "bash"), over(1))
    assert briefs(data.run(demo, PLANES, "09-late", "attempt-2")) == [""]
    assert briefs(data.run(demo, PLANES, "09-late", "attempt-2")) == [""]
    (whole / "turns.jsonl").write_text(json.dumps({"turn": 1, "text": "t", "tool_calls": [
        {"name": "bash", "arguments": {"command": "late"}}]}) + "\n")
    assert briefs(data.run(demo, PLANES, "09-late", "attempt-2")) == ["late"]


def test_a_log_written_over_where_it_was_already_read_is_read_again(demo):
    run = demo / PLANES / "09-over" / "attempt-1"
    head = start(note="n" * 5000)  # longer than the part of a log kept to know it by

    def look() -> dict:
        return data.run(demo, PLANES, "09-over", "attempt-1")

    log(run, head, model(1, "bash", text="aaaa"), *[model(n, "bash") for n in (2, 3, 4)])
    size = (run / "events.jsonl").stat().st_size
    assert (look()["turns"][0]["text"], look()["gen"]) == ("aaaa", 0)
    with open(run / "events.jsonl", "r+b") as fh:  # the same length, other words in its middle
        fh.write((run / "events.jsonl").read_bytes().replace(b"aaaa", b"bbbb"))
    later = time.time() + 5
    os.utime(run / "events.jsonl", (later, later))
    assert (run / "events.jsonl").stat().st_size == size
    seen = look()
    assert (seen["turns"][0]["text"], seen["gen"]) == ("bbbb", 1)
    with open(run / "events.jsonl", "r+b") as fh:  # and one that grew, its last line read changed
        fh.write((run / "events.jsonl").read_bytes().replace(b"turn 4", b"TURN 4")
                 + (json.dumps(model(5, "bash")) + "\n").encode())
    seen = look()
    assert ([t["text"] for t in seen["turns"]][3:], seen["gen"]) == (["TURN 4", "turn 5"], 2)
    assert seen["totals"]["cost"] == pytest.approx(0.5), "nothing of the old run is counted"


def test_a_done_check_still_being_written_has_not_said_anything_yet(demo):
    run = working(demo, model(1, "bash"), result(1, "bash"), over(1))
    (run / "result.json").write_text(json.dumps({"final_text": "done"}))
    (run / "check.txt").write_text("")
    assert "check" not in data.run(demo, PLANES, "03-booking", "attempt-1")
    assert data.project(demo, PLANES)["agents"][0]["phase"] == "checking"
    (run / "check.txt").write_text("$ true\ncheck exit 0\n")
    assert data.run(demo, PLANES, "03-booking", "attempt-1")["check"].startswith("$ true")
    assert data.project(demo, PLANES)["agents"][0]["phase"] != "checking"
    (run / "check.txt").write_text("")
    long_ago = time.time() - 60
    os.utime(run / "check.txt", (long_ago, long_ago))
    assert data.run(demo, PLANES, "03-booking", "attempt-1")["check"] == "", "empty, and final"


def test_a_check_file_is_put_in_place_whole(tmp_path):
    from lintel_harness.project import _put

    (tmp_path / "check.txt").write_text("old")
    seen: list[str] = []
    real = os.replace

    def replace(a, b):
        seen.append((tmp_path / "check.txt").read_text())  # just before the new one takes its place
        real(a, b)

    try:
        os.replace = replace
        _put(tmp_path / "check.txt", "new words")
    finally:
        os.replace = real
    assert seen == ["old"] and (tmp_path / "check.txt").read_text() == "new words"
    assert [p.name for p in tmp_path.iterdir()] == ["check.txt"]


def test_a_review_that_was_cut_short_is_not_shown_as_one_that_found_nothing(demo):
    path = demo / PLANES / "state.json"
    state = json.loads(path.read_text())
    review = state["milestones"]["skeleton"]["reviews"][0]
    for key in ("blocking", "later", "unusable"):
        review.pop(key, None)
    review["stop_reason"] = "interrupted"  # what the harness recorded before it said why
    path.write_text(json.dumps(state))
    stone = data.project(demo, PLANES)["stones"][0]
    shown = next(r for r in stone["runs"] if r["kind"] == "review")
    assert shown["unusable"] == "it was cut short" and shown["blocking"] == []
    assert {"milestone": "skeleton", "kind": "no review", "where": "",
            "text": "it was cut short"} in data.project(demo, PLANES)["needs"]


def test_a_tool_result_goes_to_the_call_it_names_when_two_have_the_same_name(demo):
    run = working(demo, model(1, "read_file", "read_file"), result(1, "read_file", index=1))
    calls = data.run(demo, PLANES, "03-booking", "attempt-1")["turns"][0]["calls"]
    assert "seconds" not in calls[0] and calls[1]["seconds"] == 0.5
    log(run, result(1, "read_file", index=7))  # a place that is not there: the first one waiting
    calls = data.run(demo, PLANES, "03-booking", "attempt-1")["turns"][0]["calls"]
    assert calls[0]["seconds"] == 0.5


@pytest.mark.parametrize("junk", ['{"pid":1e999}', "[" * 100_000, '{"pid": true}',
                                  '{"pid": "7"}', "x" * 70_000, "a pipe"])
def test_whatever_sits_where_the_beat_goes_never_breaks_a_run(tmp_path, repo, junk):  # noqa: F811
    p = project(tmp_path, plan(tmp_path, TWO), repo,
                Scripts(write("a.txt", "a\n"), write("b.txt", "b\n")))
    p.out.mkdir(parents=True, exist_ok=True)
    if junk == "a pipe":
        os.mkfifo(p.out / ALIVE)
    else:
        (p.out / ALIVE).write_text(junk)
    assert quick(p._beat_file, pipes=(p.out / ALIVE,)) == (None, False)
    assert quick(p.run, 60, pipes=(p.out / ALIVE,)) == DONE and not (p.out / ALIVE).exists()
    assert [f.name for f in p.out.iterdir() if f.name.endswith(".tmp")] == []


def test_a_run_takes_its_own_beat_away_however_old_and_never_anothers(tmp_path, repo):  # noqa: F811
    p = project(tmp_path, plan(tmp_path, TWO), repo, Scripts())
    p.out.mkdir(parents=True, exist_ok=True)
    with p._exclusive(), p._beating():
        assert json.loads((p.out / ALIVE).read_text())["pid"] == os.getpid()
        long_ago = time.time() - 60
        os.utime(p.out / ALIVE, (long_ago, long_ago))
    assert not (p.out / ALIVE).exists(), "its own, though it had gone stale"
    with p._exclusive(), p._beating():
        (p.out / ALIVE).write_text(json.dumps({"pid": os.getpid() + 1, "t": time.time()}))
    assert (p.out / ALIVE).exists(), "another run's is left alone"


def test_the_lock_is_not_let_go_while_a_beat_is_on_its_way(tmp_path, repo, monkeypatch):  # noqa: F811
    p = project(tmp_path, plan(tmp_path, TWO), repo, Scripts())
    p.out.mkdir(parents=True, exist_ok=True)
    inside, go, held, real = threading.Event(), threading.Event(), [], os.replace

    def slow(a, b):
        if threading.current_thread().name == "late":
            inside.set()
            go.wait(10)
            held.append(p._holding)
        real(a, b)

    with p._beating():  # as a run that waits out a usage limit keeps it
        with p._exclusive():  # and as each run inside it holds the repository
            monkeypatch.setattr(os, "replace", slow)
            late = threading.Thread(target=p._pulse, name="late")
            late.start()
            assert inside.wait(10)
            threading.Timer(0.3, go.set).start()
        late.join(10)
        monkeypatch.setattr(os, "replace", real)
    assert held == [True], "the beat was published after the repository was let go"


def test_a_beat_is_skipped_while_another_process_has_its_turn(tmp_path, repo):  # noqa: F811
    p = project(tmp_path, plan(tmp_path, TWO), repo, Scripts())
    q = project(tmp_path, plan(tmp_path, TWO), repo, Scripts())
    p.out.mkdir(parents=True, exist_ok=True)
    with q._beat_turn() as turn:
        assert turn
        with p._exclusive(), p._beating():
            assert not (p.out / ALIVE).exists(), "it does not write while another looks and writes"
    with p._exclusive(), p._beating():
        assert (p.out / ALIVE).exists()
    assert not (p.out / ALIVE).exists()
    gone = project(tmp_path / "nowhere", plan(tmp_path, TWO), repo, Scripts())
    with gone._beat_turn() as turn:
        assert turn is False and not gone.out.exists(), "the folder is never made for a beat"


# ---------------------------------------------------------------- what a third review found

def fds() -> int:
    return len(os.listdir("/dev/fd"))


def test_the_helper_lets_go_of_what_it_gave_up_on(tmp_path):
    os.mkfifo(tmp_path / "pipe")
    before = threading.active_count()

    def waits() -> None:
        with open(tmp_path / "pipe") as fh:  # nobody writes: this waits for as long as it is let
            fh.read()

    with pytest.raises(pytest.fail.Exception, match=r"never answers$"):
        quick(waits, 0.3, pipes=(tmp_path / "pipe",))
    assert threading.active_count() == before, "no thread is left waiting, holding what it held"
    with pytest.raises(ZeroDivisionError):
        quick(lambda: 1 / 0)


def test_a_beat_is_kept_fresh_however_late_and_never_once_aged_or_removed(demo, monkeypatch):
    folder = demo / PLANES
    beat(folder)
    late = time.time() + 60  # as a keeper that was held up for a minute finds it
    monkeypatch.setattr(time, "time", lambda: late)
    keep_beats(demo)
    assert json.loads((folder / ALIVE).read_text())["t"] == late, "one it knew fresh is kept so"
    keep_beats(demo)
    assert json.loads((folder / ALIVE).read_text())["t"] == late
    monkeypatch.undo()
    beat(folder, age=3600)
    aged = (folder / ALIVE).read_text()
    keep_beats(demo)
    assert (folder / ALIVE).read_text() == aged, "one aged since is left to be stale"
    assert data.project(demo, PLANES)["status"] != "running"
    beat(folder)
    (folder / ALIVE).unlink()
    keep_beats(demo)
    assert not (folder / ALIVE).exists() and not list(folder.glob("*.keep"))
    busy, real = threading.Event(), keep_beats

    def slow(base: Path) -> None:
        if threading.current_thread() is not threading.main_thread():
            busy.set()
            time.sleep(0.5)  # in the middle of its round when the test that started it ends
        real(base)

    monkeypatch.setitem(globals(), "keep_beats", slow)
    with serving(demo):
        assert busy.wait(10)
        keepers = [t for t in threading.enumerate() if "(keep)" in repr(t)]
    assert keepers and not any(t.is_alive() for t in keepers), "it is waited for, not left behind"


@pytest.mark.parametrize("name", [PLANES + "\n", "x\n", "\n"])
def test_a_name_that_ends_in_a_new_line_is_no_name(demo, name):
    assert not data.SAFE.match(name) and data.SAFE.match(name.strip() or "x")
    if name != "\n":
        shutil.copytree(demo / PLANES, demo / name) if not (demo / name).exists() else None
    assert name not in [p["id"] for p in data.projects(demo)]
    assert data.project(demo, name) is None
    assert data.run(demo, PLANES, "01-skeleton\n", "attempt-1") is None
    assert data.run(demo, PLANES, "01-skeleton", "attempt-1\n") is None
    path = demo / "plan.json"
    path.write_text(json.dumps({"milestone": [{"id": "a\n", "task": "t", "done": "true"}]}))
    assert data._plan({"plan": str(path)}) == []


def test_a_folder_where_the_plan_should_be_is_no_plan_and_costs_nothing(demo, tmp_path_factory):
    path = tmp_path_factory.mktemp("plans") / "plan.toml"
    path.mkdir()
    state = json.loads((demo / PLANES / "state.json").read_text())
    state["plan"] = str(path)
    (demo / PLANES / "state.json").write_text(json.dumps(state))
    data.project(demo, PLANES)
    before = fds()
    for _ in range(50):
        assert data._plan({"plan": str(path)}) == []
        assert data.project(demo, PLANES)["milestones"] > 0, "shown from its records instead"
    assert fds() == before, "every look left a folder open"


def test_a_failed_gate_is_never_shown_as_waiting_for_approval(tmp_path, repo):  # noqa: F811
    body = TWO.replace('done = "test -f b.txt"', 'done = "test -f b.txt"\ncheckpoint = true')
    p = project(tmp_path, plan(tmp_path, body), repo, Scripts(write("a.txt", "a\n"), BREAKS))
    assert p.run() == FAILED
    shown = data.project(tmp_path, "state")
    assert shown["status"] == "failed" and data.projects(tmp_path)[0]["status"] == "failed"
    assert [n["kind"] for n in shown["needs"]] == ["final"], "nobody is asked to approve it"
    assert shown["stones"][-1]["stage"] == "save"
    gate(tmp_path / "state", passed=None, stopped_because="Download declined.", checks=[])
    paused = data.project(tmp_path, "state")
    assert paused["status"] == paused["final"]["state"] == "stopped"
    assert paused["needs"][0]["text"] == paused["final"]["reason"] == "Download declined."
    assert paused["stones"][-1]["stage"] == "save"
    gate(tmp_path / "state", passed=True, stopped_because="")
    shown = data.project(tmp_path, "state")
    assert shown["status"] == "yours" and shown["stones"][-1]["stage"] == "you"
    assert [n["kind"] for n in shown["needs"]] == ["checkpoint"]


def test_a_long_finished_logs_line_in_the_list_gets_to_its_end(demo, monkeypatch):
    run = demo / PLANES / "01-skeleton" / "old-long"
    log(run, start(), *[model(n, "bash", t=float(n)) for n in range(1, 100)],
        {"t": 99.0, "type": "run_end", "stop_reason": "completed"})
    monkeypatch.setattr(data, "PER_READ", 2000)
    monkeypatch.setattr(data, "ROUNDS", 1)
    seen = [data._sum(run, demo) for _ in range(40)]
    assert not seen[0]["ended"] and seen[0]["seconds"] < 99, "one look takes in only so much"
    assert [s["seconds"] for s in seen] == sorted(s["seconds"] for s in seen)
    assert seen[-1]["ended"] and seen[-1]["seconds"] == 99.0, "each look went on from the last"
    assert not data._lights and str(run) in data._sums, "ended: a few numbers are all that is kept"
    monkeypatch.setattr(data, "LIGHTS", 3)
    for i in range(8):
        log(demo / PLANES / "01-skeleton" / f"going-{i}", start(), model(1, "bash"))
        data._sum(demo / PLANES / "01-skeleton" / f"going-{i}", demo)
    assert len(data._lights) == 3, "and of runs that have not ended, only so many are held"


def whole(run: Path, *turns: int) -> None:
    """Whole turns as the tiers with no message files keep them."""
    with open(run / "turns.jsonl", "a") as fh:
        for n in turns:
            fh.write(json.dumps({"turn": n, "text": f"said {n}", "tool_calls": [
                {"id": f"c{n}", "name": "bash", "arguments": {"command": f"make step-{n}"}}]})
                + "\n")


@pytest.mark.parametrize("ahead", [2000, 5])
def test_details_that_run_ahead_of_the_log_push_no_known_turn_out(demo, monkeypatch, ahead):
    run = demo / PLANES / "09-ahead" / "attempt-1"
    monkeypatch.setattr(data, "MAX_TURNS", 20)
    monkeypatch.setattr(data, "AHEAD", ahead)
    log(run, start(), *[model(n, "bash") for n in range(1, 22)])
    whole(run, *range(1, 101))  # compact, and far ahead of what the log has said

    def look() -> dict:
        return data.run(demo, PLANES, "09-ahead", "attempt-1")

    for _ in range(3):
        seen = look()
    assert [t["turn"] for t in seen["turns"]] == list(range(1, 22)), "no turn the log knows is lost"
    assert seen["last_turn"] == 21 and seen["turns"][-1]["calls"][0]["brief"] == "make step-21"
    with data._lock:
        held = data._run(run, demo)
    assert len(held.turns) == 21 and len(held.ahead) <= ahead, "and only so many are held early"
    for n in range(22, 101):  # the log catches up, a turn at a look
        log(run, model(n, "bash"))
        seen = look()
        assert seen["last_turn"] == n and seen["turns"][-1]["calls"][0]["brief"] == f"make step-{n}"
    assert 20 <= len(seen["turns"]) <= 22 and not held.ahead and not held.late


def test_the_plan_is_kept_though_the_turn_that_made_it_is_no_longer(demo, monkeypatch):
    monkeypatch.setattr(data, "MAX_TURNS", 20)
    steps = [{"content": "do it", "status": "in_progress", "activeForm": "doing it"}]
    for kind in ("messages", "turns"):
        run = demo / PLANES / f"09-plan-{kind}" / "attempt-1"
        log(run, start(), *[model(n, "update_plan" if n == 1 else "bash") for n in range(1, 61)])
        if kind == "messages":
            message(run, 1, 1, ("update_plan", {"plan": steps}))
            for n in range(2, 61):
                message(run, n, n, ("bash", {"command": f"make step-{n}"}))
        else:
            with open(run / "turns.jsonl", "a") as fh:
                fh.write(json.dumps({"turn": 1, "text": "", "tool_calls": [
                    {"name": "update_plan", "arguments": {"plan": steps}}]}) + "\n")
            whole(run, *range(2, 61))
        seen = data.run(demo, PLANES, f"09-plan-{kind}", "attempt-1")  # read cold, all at once
        assert seen["turns"][0]["turn"] > 1, "the turn that made the plan is not among those kept"
        assert [s["content"] for s in seen["plan"]] == ["do it"], kind
        assert seen["turns"][-1]["calls"][0]["brief"] == "make step-60"


def test_message_files_are_taken_in_a_few_at_a_look_from_where_the_last_look_stopped(
        demo, monkeypatch):
    run = demo / PLANES / "09-many" / "attempt-1"
    log(run, start(), *[model(n, "bash") for n in range(1, 41)])
    for n in range(1, 41):
        message(run, n, n, ("bash", {"command": f"make step-{n}"}))
    monkeypatch.setattr(data, "MSG_FILES", 6)
    opened: list[str] = []
    real = os.open

    def counted(path, flags, *a, **kw):
        if kw.get("dir_fd") is not None and re.fullmatch(r"\d+\.json", str(path)):
            opened.append(str(path))
        return real(path, flags, *a, **kw)

    monkeypatch.setattr(os, "open", counted)

    def look() -> list[str]:
        opened.clear()
        return [t["calls"][0]["brief"] for t in
                data.run(demo, PLANES, "09-many", "attempt-1")["turns"]]

    first = look()
    assert sum(bool(b) for b in first) == 6 and len(opened) <= 7, "one look opens only so many"
    for _ in range(8):
        seen = look()
    assert seen == [f"make step-{n}" for n in range(1, 41)]
    look()
    assert len(opened) <= data.GAP + 1, "what was taken in is not opened again"
    monkeypatch.setattr(data, "MSG_FILES", 400)
    monkeypatch.setattr(data, "MSG_BYTES", 300)
    run = demo / PLANES / "09-heavy" / "attempt-1"
    log(run, start(), *[model(n, "bash") for n in range(1, 11)])
    for n in range(1, 11):
        message(run, n, n, ("bash", {"command": f"make step-{n}"}))
    got = data.run(demo, PLANES, "09-heavy", "attempt-1")["turns"]
    assert 0 < sum(bool(t["calls"][0]["brief"]) for t in got) < 10, "nor past so many bytes"


def test_a_message_that_could_not_be_read_is_asked_for_again(demo, monkeypatch):
    run = demo / PLANES / "09-late" / "attempt-1"
    log(run, start(), *[model(n, "bash") for n in range(1, 8)])

    def told() -> list[str]:
        return [t["calls"][0]["brief"] for t in
                data.run(demo, PLANES, "09-late", "attempt-1")["turns"]]

    message(run, 1, 1, ("bash", {"command": "one"}))
    (run / "events" / "2.json").write_text("not json at all")
    old = time.time() - data.SETTLE_S - 60
    os.utime(run / "events" / "2.json", (old, old))  # nothing new, and broken
    message(run, 4, 4, ("bash", {"command": "four"}))  # and number 3 is not there yet
    (run / "events" / "5.json").write_text(json.dumps(
        {"id": 5, "kind": "assistant", "turn": 10 ** 9, "tool_calls": []}))  # a turn never reached
    message(run, 6, 6, ("bash", {"command": "six"}))
    assert told() == ["one", "", "", "four", "", "six", ""], "none of them hides the ones after"
    assert told() == ["one", "", "", "four", "", "six", ""]
    message(run, 2, 2, ("bash", {"command": "two"}))  # made good long after it was first read
    message(run, 3, 3, ("bash", {"command": "three"}))
    message(run, 5, 5, ("bash", {"command": "five"}))
    assert told() == ["one", "two", "three", "four", "five", "six", ""]
    message(run, 400, 7, ("bash", {"command": "seven"}))  # the numbers jump, as a copy's may
    for _ in range(3):
        seen = told()
    assert seen[-1] == "seven"
    with data._lock:
        held = data._run(run, demo)
    assert not held.holes and not hasattr(held, "took"), "nothing is remembered for each file read"
    monkeypatch.setattr(data, "HOLES", 4)
    for n in range(410, 440, 2):
        (run / "events" / f"{n}.json").write_text("not json at all")
    told()
    assert 0 < len(held.holes) <= 4, "and of those asked for again, only so many"


def test_a_message_ahead_of_a_log_still_being_read_waits_where_it_is(demo, monkeypatch):
    run = demo / PLANES / "09-cold" / "attempt-1"
    log(run, start(), *[model(n, "bash") for n in range(1, 41)])
    for n in range(1, 41):
        message(run, n, n, ("bash", {"command": f"make step-{n}"}))
    monkeypatch.setattr(data, "PER_READ", 1500)
    monkeypatch.setattr(data, "ROUNDS", 1)
    monkeypatch.setattr(data, "HOLES", 4)
    for _ in range(60):
        seen = data.run(demo, PLANES, "09-cold", "attempt-1")
    assert [t["calls"][0]["brief"] for t in seen["turns"]] == [
        f"make step-{n}" for n in range(1, 41)], "none was dropped for coming before its turn"


def test_a_run_that_is_slow_to_read_holds_up_no_other_page(demo, monkeypatch):
    slow = demo / PLANES / "01-skeleton" / "attempt-1"
    inside, go, real = threading.Event(), threading.Event(), data._Run.read

    def read(self):
        if self.path == slow and not self.light:
            inside.set()
            go.wait(20)
        return real(self)

    monkeypatch.setattr(data._Run, "read", read)
    stuck = threading.Thread(target=data.run, args=(demo, PLANES, "01-skeleton", "attempt-1"))
    stuck.start()
    try:
        assert inside.wait(10)
        other = quick(lambda: data.run(demo, "tide-table-demo0002", "01-reader", "attempt-1"), 5)
        assert other["totals"]["turns"] > 0
        assert quick(lambda: data.projects(demo), 5)
    finally:
        go.set()
        stuck.join(10)


def test_a_folder_where_the_beat_goes_never_breaks_a_run(tmp_path, repo):  # noqa: F811
    p = project(tmp_path, plan(tmp_path, TWO), repo,
                Scripts(write("a.txt", "a\n"), write("b.txt", "b\n")))
    (p.out / ALIVE).mkdir(parents=True)
    assert p._beat_file() == (None, False)
    before = fds()
    for _ in range(50):
        assert p._beat_file() == (None, False)
    assert fds() == before, "every look left the folder open"
    assert p.run() == DONE and (p.out / ALIVE).is_dir()
    assert [f.name for f in p.out.iterdir() if f.name.endswith(".tmp")] == []


@pytest.mark.parametrize("what", ["a pipe", "a link", "a link to nowhere"])
def test_what_sits_where_a_beat_is_first_written_neither_holds_it_nor_takes_it(
        tmp_path, repo, what):  # noqa: F811
    p = project(tmp_path, plan(tmp_path, TWO), repo, Scripts())
    p.out.mkdir(parents=True, exist_ok=True)
    tmp, target = p.out / f"{ALIVE}.{os.getpid()}.tmp", tmp_path / "elsewhere.txt"
    if what == "a pipe":
        os.mkfifo(tmp)
    else:
        if what == "a link":
            target.write_text("not the harness's to write\n")
        tmp.symlink_to(target)

    def beats() -> str:
        with p._exclusive(), p._beating():
            return (p.out / ALIVE).read_text()

    assert json.loads(quick(beats, 10, pipes=(tmp,)))["pid"] == os.getpid()
    assert not tmp.exists() and not tmp.is_symlink()
    assert not target.exists() or target.read_text() == "not the harness's to write\n"


def test_a_folder_that_cannot_be_locked_is_found_out_once(tmp_path, repo, monkeypatch):  # noqa: F811
    import errno

    from lintel_harness import project as runner

    p = project(tmp_path, plan(tmp_path, TWO), repo, Scripts())
    p.out.mkdir(parents=True, exist_ok=True)
    asked: list[int] = []

    real = runner.fcntl.flock

    def flock(fd, how):
        if not isinstance(fd, int):
            return real(fd, how)  # the repository's own lock is on another filesystem
        asked.append(fd)
        raise OSError(errno.ENOTSUP, "Operation not supported")

    monkeypatch.setattr(runner.fcntl, "flock", flock)
    began = time.monotonic()
    with p._exclusive(), p._beating():
        for _ in range(10):
            p._pulse()
        assert json.loads((p.out / ALIVE).read_text())["pid"] == os.getpid(), "it still beats"
    assert len(asked) == 1 and time.monotonic() - began < 2
    assert not (p.out / ALIVE).exists()


def test_reads_made_together_that_ended_are_logged_though_the_batch_is_interrupted(
        tmp_path, monkeypatch):
    import lintel_harness.agent as agents

    ws = tmp_path / "ws"
    ws.mkdir()
    for name in ("one.txt", "two.txt", "three.txt"):
        (ws / name).write_text(name)
    script = [say("", *[call("read_file", path=n) for n in ("one.txt", "two.txt", "three.txt")]),
              say("Done.")]
    agent = Agent(ScriptedProvider(script), LocalEnvironment(str(ws)), HarnessConfig(),
                  run_dir=tmp_path / "run")
    logged, order, real = agent.log.event, [], agents.as_completed

    def event(kind, /, **e):
        if kind == "tool_result":
            order.append(e["index"])
        logged(kind, **e)

    def interrupted(going):
        first = next(iter(real(going)))
        yield first
        raise KeyboardInterrupt  # as Ctrl-C while the calling thread waits for the rest

    agent.log.event = event
    monkeypatch.setattr(agents, "as_completed", interrupted)
    try:
        res = agent.run("t")
    except KeyboardInterrupt:
        res = None
    assert sorted(order) == [0, 1, 2], "each read that ended says so in the log"
    assert res is None or res.stop_reason == "interrupted"


# ---------------------------------------------------------------- what a fourth review found

def test_a_plan_is_opened_by_no_link_and_never_read_past_what_a_plan_may_be(tmp_path, monkeypatch):
    real = tmp_path / "real.toml"
    real.write_text('[[milestone]]\nid = "a"\ntask = "t"\ndone = "true"\n')
    assert [m["id"] for m in data._plan({"plan": str(real)})] == ["a"]
    link = tmp_path / "plan.toml"
    link.symlink_to(real)
    assert data._plan({"plan": str(link)}) == [], "a link where the plan should be is not followed"
    monkeypatch.setattr(data, "MAX_TEXT", real.stat().st_size + 10)
    assert [m["id"] for m in data._plan({"plan": str(real)})] == ["a"], "under the most, it is read"
    fstat, read, taken = os.fstat, os.read, []

    def grows(fd):  # the file is small when its size is asked, and is written to before it is read
        st = fstat(fd)
        with open(real, "a") as fh:
            fh.write("# " + "x" * 5000 + "\n")
        return st

    def counted(fd, n):
        taken.append(read(fd, n))
        return taken[-1]

    monkeypatch.setattr(data.os, "fstat", grows)
    monkeypatch.setattr(data.os, "read", counted)
    assert data._plan({"plan": str(real)}) == [], "one that grew past the most is not shown"
    assert 0 < sum(map(len, taken)) <= data.MAX_TEXT + 1, "nor read any further than that"


def ended(run: Path) -> None:
    """The last file a run writes."""
    (run / "result.json").write_text(json.dumps({"final_text": "all done"}))


def a_page(base: Path, stage: str, name: str, looks: int = 40) -> tuple[dict[int, dict], int]:
    """What the page ends up holding, asking as it does: from its last turn, saying what it saw."""
    held: dict[int, dict] = {}
    last, rev = 0, None
    for n in range(1, looks + 1):
        got = data.run(base, PLANES, stage, name, after=last, rev=rev)
        held.update({t["turn"]: t for t in got["turns"]})
        last, rev = got["last_turn"] or last, got["rev"]
        if got["settled"]:
            return held, n
    raise AssertionError("the run never said it was all told")


def test_a_finished_run_is_not_all_told_until_every_detail_was_read(demo, monkeypatch):
    run = demo / PLANES / "09-long" / "attempt-1"
    log(run, start(), *[model(n, "bash") for n in range(1, 41)], over(40))
    for n in range(1, 21):
        message(run, n, n, ("bash", {"command": f"make step-{n}"}))
    for n in range(21, 41):  # and the numbers jump, as they do in a copy
        message(run, n + 79, n, ("bash", {"command": f"make step-{n}"}))
    ended(run)
    monkeypatch.setattr(data, "MSG_FILES", 6)
    first = data.run(demo, PLANES, "09-long", "attempt-1")
    assert len(first["turns"]) == 40 and sum(bool(b) for b in briefs(first)) == 6
    assert first["settled"] is False, "the page would stop asking with 34 commands never shown"
    data._runs.clear()
    held, looks = a_page(demo, "09-long", "attempt-1")
    assert [held[n]["calls"][0]["brief"] for n in range(1, 41)] == [
        f"make step-{n}" for n in range(1, 41)], "a turn filled in after it was sent is sent again"
    assert 7 <= looks <= 12, "and then the page is told to stop asking"
    again = data.run(demo, PLANES, "09-long", "attempt-1", after=40, rev=10 ** 17)
    assert again["settled"] and [t["turn"] for t in again["turns"]] == [40], "nothing changed since"


def test_turns_changed_since_the_page_last_asked_are_sent_whatever_their_number(demo, monkeypatch):
    run = demo / PLANES / "09-late" / "attempt-1"
    log(run, start(), *[model(n, "bash") for n in range(1, 6)])
    (run / "events").mkdir()

    def look(**asked) -> dict:
        return data.run(demo, PLANES, "09-late", "attempt-1", **asked)

    first = look()
    message(run, 1, 2, ("bash", {"command": "second"}))
    old = look(after=5)
    assert [t["turn"] for t in old["turns"]] == [5], "a page that says nothing of what it saw"
    message(run, 2, 2, ("bash", {"command": "second"}))  # the same again changes nothing
    assert [t["turn"] for t in look(after=5, rev=first["rev"])["turns"]] == [2, 5]
    assert [t["turn"] for t in look(after=5, rev=old["rev"])["turns"]] == [5], "sent once, not twice"
    assert old["rev"] > first["rev"] and look()["rev"] == old["rev"], "it moves only with a change"
    data._runs.clear()  # the server forgot the run, or was started again: it reads it afresh
    fresh = look(after=5, rev=old["rev"])
    assert fresh["rev"] > old["rev"] and [t["turn"] for t in fresh["turns"]] == [2, 5]
    whole_run = demo / PLANES / "09-late" / "attempt-2"  # a tier that keeps only the whole turns
    log(whole_run, start(tier="T0"), *[model(n, "bash") for n in range(1, 4)])
    seen = data.run(demo, PLANES, "09-late", "attempt-2")
    whole(whole_run, 1, 2)
    got = data.run(demo, PLANES, "09-late", "attempt-2", after=3, rev=seen["rev"])
    assert [t["turn"] for t in got["turns"]] == [1, 2, 3]


@pytest.mark.parametrize("kind", ["the log", "whole turns"])
def test_a_finished_run_read_in_pieces_is_not_all_told_at_the_first_piece(demo, monkeypatch, kind):
    run = demo / PLANES / "09-pieces" / "attempt-1"
    log(run, start(tier="T0"), *[model(n, "bash") for n in range(1, 41)], over(40))
    whole(run, *range(1, 41))
    ended(run)
    monkeypatch.setattr(data, "ROUNDS", 1)
    monkeypatch.setattr(data, "PER_READ", 2000 if kind == "the log" else 20_000)
    if kind == "whole turns":  # the log is read at one look; what its turns were given is long
        (run / "turns.jsonl").write_text("".join(json.dumps({
            "turn": n, "text": "x" * 3000, "tool_calls": [
                {"name": "bash", "arguments": {"command": f"make step-{n}"}}]}) + "\n"
            for n in range(1, 41)))
    assert data.run(demo, PLANES, "09-pieces", "attempt-1")["settled"] is False
    data._runs.clear()
    held, looks = a_page(demo, "09-pieces", "attempt-1")
    assert looks > 1 and [held[n]["calls"][0]["brief"] for n in range(1, 41)] == [
        f"make step-{n}" for n in range(1, 41)]


def test_whole_turns_the_log_never_reaches_do_not_keep_a_finished_run_open(demo, monkeypatch):
    run = demo / PLANES / "09-stuck" / "attempt-1"
    log(run, start(tier="T0"), *[model(n, "bash") for n in range(1, 6)], over(5))
    whole(run, *range(50, 250))  # of some other run: the log ended long before their numbers
    ended(run)
    monkeypatch.setattr(data, "AHEAD", 3)
    monkeypatch.setattr(data, "PER_READ", 2000)
    held, looks = a_page(demo, "09-stuck", "attempt-1")
    assert sorted(held) == [1, 2, 3, 4, 5] and looks <= 3, "nothing more of it will be told"


def test_the_server_takes_what_the_page_last_saw_and_no_nonsense_for_it(site, demo):
    run = demo / PLANES / "09-late" / "attempt-1"
    log(run, start(), *[model(n, "bash") for n in range(1, 6)])
    (run / "events").mkdir()
    at = f"{site}/api/projects/{PLANES}/runs/09-late/attempt-1"
    first = json.loads(get(at)[2])
    message(run, 1, 2, ("bash", {"command": "second"}))
    got = json.loads(get(f"{at}?after=5&rev={first['rev']}")[2])
    assert [t["turn"] for t in got["turns"]] == [2, 5] and got["rev"] > first["rev"]
    for junk in ("x", "-1", "%C2%B2", "9" * 5000, ""):
        code, _, body = get(f"{at}?after={junk}&rev={junk}")
        assert code == 200 and len(json.loads(body)["turns"]) == 5, junk


def test_a_message_that_comes_after_the_numbers_jumped_past_it_is_still_taken_in(demo, monkeypatch):
    run = demo / PLANES / "09-jump" / "attempt-1"
    log(run, start(), *[model(n, "bash") for n in range(1, 31)])

    def look() -> list[str]:
        return briefs(data.run(demo, PLANES, "09-jump", "attempt-1"))

    message(run, 100, 30, ("bash", {"command": "make step-30"}))  # a copy brings 100 before 2
    for _ in range(3):
        seen = look()
    assert seen == [""] * 29 + ["make step-30"]
    message(run, 2, 1, ("bash", {"command": "make step-1"}))
    assert look()[:2] == ["make step-1", ""], "behind where the reading had got to"
    monkeypatch.setattr(data, "MSG_FILES", 6)
    folder = run / "events"
    for n in range(3, 31):
        message(run, n, n - 1, ("bash", {"command": f"make step-{n - 1}"}))
    old = time.time() - 60
    os.utime(folder, (old, old))  # they came a while ago: the folder will not change again
    assert sum(bool(b) for b in look()) <= 2 + 6, "and the late ones cost a look no more than others"
    for _ in range(6):
        seen = look()
    assert seen == [f"make step-{n}" for n in range(1, 31)], "those a look had no room for, later"
    with data._lock:
        held = data._run(run, demo)
    assert held.gaps == [(1, 1), (31, 99)] and not held.holes, "what never came is still awaited"
    os.utime(folder)
    look()
    stamp = folder.stat().st_mtime_ns
    (folder / "1.json").write_text(json.dumps({"id": 1, "kind": "user", "content": "the task"}))
    os.utime(folder, ns=(stamp, stamp))  # a coarse clock: the folder's time did not move
    look()
    assert held.gaps == [(31, 99)], "a folder changed a moment ago is listed again all the same"
    os.utime(folder, (old, old))
    listed: list[int] = []
    opened: list[str] = []
    real, really_open = data._Run._listed, os.open

    def counted(path, flags, *a, **kw):
        if kw.get("dir_fd") is not None and re.fullmatch(r"\d+\.json", str(path)):
            opened.append(str(path))
        return really_open(path, flags, *a, **kw)

    monkeypatch.setattr(data._Run, "_listed", staticmethod(lambda at: listed.append(at) or real(at)))
    monkeypatch.setattr(os, "open", counted)
    for _ in range(4):
        look()
    assert len(listed) == 1, "a folder that has not changed is listed once, not at every look"
    assert len(opened) <= 4 * (data.GAP + 1), "and no file taken in is opened for being listed"
    monkeypatch.setattr(os, "open", really_open)
    monkeypatch.setattr(data, "GAPS", 3)
    for n in range(200, 240, 2):
        message(run, n, 30, ("bash", {"command": "make step-30"}))
    for _ in range(3):
        look()
    assert len(held.gaps) <= 3, "of the stretches passed over, only so many are remembered"


def test_messages_asked_for_again_are_read_within_what_one_look_may_read(demo, monkeypatch):
    taken: list[int] = []
    read = os.read

    def counted(fd, n):
        got = read(fd, n)
        taken.append(len(got))
        return got

    def run_of(name: str) -> Path:
        run = demo / PLANES / "09-again" / name
        log(run, start(), *[model(n, "bash") for n in range(1, 11)])
        (run / "events").mkdir()
        for n in range(1, 11):
            (run / "events" / f"{n}.json").write_text("not json yet")
        for _ in range(3):
            data.run(demo, PLANES, "09-again", name)
        for n in range(1, 11):  # every one of them is made good at once
            message(run, n, n, ("bash", {"command": f"make step-{n}"}))
        ended(run)
        return run

    def look(name: str) -> dict:
        taken.clear()
        return data.run(demo, PLANES, "09-again", name)

    monkeypatch.setattr(data.os, "read", counted)
    monkeypatch.setattr(data, "MSG_FILES", 6)
    run_of("attempt-1")
    seen = look("attempt-1")
    assert sum(bool(b) for b in briefs(seen)) == 3 and len(taken) == 3, "half a look's files"
    assert seen["settled"] is False, "and the rest is still to come"
    for _ in range(4):
        seen = look("attempt-1")
    assert briefs(seen) == [f"make step-{n}" for n in range(1, 11)] and not taken
    assert seen["settled"] is True
    monkeypatch.setattr(data, "MSG_FILES", 400)
    monkeypatch.setattr(data, "MSG_BYTES", 600)
    one = (run_of("attempt-2") / "events" / "1.json").stat().st_size
    seen = look("attempt-2")
    assert 0 < sum(taken) <= 300 + one, "and half a look's bytes, give or take one file"
    assert 0 < sum(bool(b) for b in briefs(seen)) < 10 and seen["settled"] is False
    monkeypatch.setattr(data, "MSG_BYTES", 32_000_000)
    monkeypatch.setattr(data, "MSG_FILES", 6)
    folder = demo / PLANES / "09-again" / "attempt-3" / "events"
    log(folder.parent, start(), *[model(n, "bash") for n in range(1, 11)])
    folder.mkdir()
    for n in range(1, 11):
        (folder / f"{n}.json").write_text("not json yet")
    for _ in range(3):
        look("attempt-3")
    message(folder.parent, 10, 10, ("bash", {"command": "make step-10"}))
    for k in range(4):  # the first three never stop changing, and never get any better
        for n in (1, 2, 3):
            (folder / f"{n}.json").write_text("not json yet" + "." * (k + 1))
        seen = look("attempt-3")
    assert briefs(seen)[-1] == "make step-10", "each waits its turn: none is kept out by the first"
    (folder / "5.json").unlink()  # one of them goes away, and is back later, made good
    look("attempt-3")
    message(folder.parent, 5, 5, ("bash", {"command": "make step-5"}))
    for _ in range(3):
        seen = look("attempt-3")
    assert briefs(seen)[4] == "make step-5", "one that went away is still looked for"


# ---------------------------------------------------------------- what a fifth review found

def unchecked(demo: Path, **also) -> Path:
    """The second milestone's third pass has ended and its done-check has not: returns its run."""
    folder = demo / PLANES
    state = json.loads((folder / "state.json").read_text())
    rec = state["milestones"]["flights"]
    run = folder / "02-flights" / "attempt-3"
    log(run, start(), model(1), {"t": 3, "type": "run_end", "stop_reason": "completed", "turns": 1,
                                 "cost_usd": 0.1})
    same = rec["reviews"][-1]["time"]  # the review and the pass after it ended in one second
    rec["attempts"].append({"run_dir": str(run), "stop_reason": "completed", "turns": 1,
                            "cost_usd": 0.1, "time": same, "passed": False,
                            "verdict": data.UNCHECKED})
    rec["status"] = "running"
    for mid, more in also.items():
        state["milestones"][mid].update(more)
    (folder / "state.json").write_text(json.dumps(state))
    beat(folder)
    return run


def test_a_check_is_running_also_when_a_review_ended_in_the_same_second(demo):
    unchecked(demo)
    shown = data.project(demo, PLANES)
    agent = shown["agents"][0]
    assert (agent["phase"], agent["name"], agent["counted"]) == ("checking", "attempt-3", True)
    assert shown["stones"][1]["stage"] == "check"
    assert [r["checking"] for r in shown["stones"][1]["runs"] if r.get("checking")] == [True]


def test_an_old_unchecked_pass_is_not_checking_while_an_agent_works_elsewhere(demo):
    unchecked(demo)
    run = working(demo, model(1, "bash"), mid="skeleton")
    shown = data.project(demo, PLANES)
    assert [(a["phase"], a["name"]) for a in shown["agents"]] == [("fixing", run.name)]
    assert not any(r.get("checking") for s in shown["stones"] for r in s["runs"])


def test_no_check_is_running_in_a_build_nobody_runs(demo):
    unchecked(demo)
    beat(demo / PLANES, age=3600)
    shown = data.project(demo, PLANES)
    assert shown["agents"] == [] and shown["stones"][1]["status"] == "stopped"
    assert not any(r.get("checking") for r in shown["stones"][1]["runs"])


def test_the_page_and_the_runner_call_an_unchecked_pass_the_same():
    from lintel_harness import project as runner
    assert data.UNCHECKED == runner.UNCHECKED


def test_a_run_nobody_could_price_has_no_cost_where_zero_would_be_a_lie(demo):
    run = working(demo, model(1, "bash", cost=None), result(1, "bash"), model(2, cost=0.25))
    agent = data.project(demo, PLANES)["agents"][0]
    assert agent["cost_unknown"] is True
    assert agent["totals"]["cost"] is None and agent["totals"]["cost_known"] == 0.25
    listed = next(p for p in data.projects(demo) if p["id"] == PLANES)
    assert listed["going"] == 0.25 and listed["cost_unknown"] is True, "a run going and unpriced"
    assert data.listing(demo)["roads"][0]["vague"] is True, "and the road's spend is not exact"
    log(run, {"t": 9, "type": "run_end", "stop_reason": "completed", "turns": 2, "cost_usd": None})
    totals = data.run(demo, PLANES, "03-booking", "attempt-1")["totals"]
    assert (totals["cost"], totals["cost_known"], totals["cost_unknown"]) == (None, 0.25, True)


def test_a_run_whose_end_names_its_cost_is_priced_whatever_its_calls_said(demo):
    run = working(demo, model(1, cost=None))
    log(run, {"t": 9, "type": "run_end", "stop_reason": "completed", "turns": 1, "cost_usd": 0.4})
    totals = data.run(demo, PLANES, "03-booking", "attempt-1")["totals"]
    assert (totals["cost"], totals["cost_known"], totals["cost_unknown"]) == (0.4, 0.4, False)
    priced = working(demo, model(1, cost=0.1))
    assert priced == run and data.project(demo, PLANES)["agents"][0]["cost_unknown"] is False


def test_a_run_the_runner_names_answers_before_its_log_is_there(demo):
    run = working(demo)
    (run / "events.jsonl").unlink()
    shown = data.run(demo, PLANES, "03-booking", "attempt-1")
    assert shown is not None and shown["turns"] == [] and shown["settled"] is False
    assert data.project(demo, PLANES)["agents"][0]["name"] == "attempt-1"
    assert data.run(demo, PLANES, "03-booking", "attempt-9") is None, "no runner names that one"


def test_a_builds_line_is_made_from_one_read_of_its_state(demo, monkeypatch):
    working(demo, model(1, "bash"))
    reads: list[str] = []
    real = data._state
    monkeypatch.setattr(data, "_state", lambda base, name: (reads.append(name), real(base, name))[1])
    listed = next(p for p in data.projects(demo) if p["id"] == PLANES)
    assert listed["now"]["phase"] and reads.count(PLANES) == 1


# ---------------------------------------------------------------- what a security audit found

def ask(url: str, **headers: str) -> int:
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


def test_another_sites_page_is_refused_before_any_work_and_a_followed_link_is_not(site):
    host = site.split("//")[1]
    api = site + "/api/projects"
    assert ask(api) == 200 and ask(api, Origin=site) == 200
    assert ask(api, **{"Sec-Fetch-Site": "same-origin"}) == 200
    assert ask(api, **{"Sec-Fetch-Site": "none"}) == 200, "typed into the address bar"
    assert ask(api, Origin="https://evil.example") == 403
    assert ask(api, Origin="null") == 403
    assert ask(api, Origin=f"http://{host}.evil.example") == 403
    cross = {"Sec-Fetch-Site": "cross-site"}
    assert ask(api, **cross) == 403 and ask(site + "/app.js", **cross) == 403
    link = {**cross, "Sec-Fetch-Mode": "navigate", "Sec-Fetch-Dest": "document"}
    assert ask(site + "/", **link) == 200, "a link from elsewhere may open the page"
    assert ask(api, **link) == 403 and ask(site + "/_audit.html", **link) == 403
    assert ask(site + "/", **{**link, "Sec-Fetch-Dest": "iframe"}) == 403


def test_the_audit_page_runs_its_own_script_by_its_hash_and_no_other(site):
    import base64
    import hashlib
    code, headers, body = get(site + "/_audit.html?p=/")
    policy = headers["Content-Security-Policy"]
    scripts = re.findall(rb"<script>(.*?)</script>", body, re.S)
    assert code == 200 and len(scripts) == 1
    want = "'sha256-" + base64.b64encode(hashlib.sha256(scripts[0]).digest()).decode() + "'"
    script_src = next(p for p in policy.split(";") if p.strip().startswith("script-src"))
    assert want in script_src and "unsafe-inline" not in script_src
    assert "unsafe-inline" not in policy.split("style-src")[0]


def test_a_served_file_is_read_through_no_link_and_not_past_its_cap(tmp_path, monkeypatch):
    real = tmp_path / "real.js"
    real.write_text("ok")
    (tmp_path / "link.js").symlink_to(real)
    assert server._read(real) == b"ok" and server._read(tmp_path / "link.js") is None
    assert server._read(tmp_path / "none.js") is None and server._read(tmp_path) is None
    monkeypatch.setattr(server, "MAX_FILE", 1)
    assert server._read(real) is None, "a file past its cap is not served in part"


def test_only_so_many_requests_are_answered_at_once(demo, monkeypatch):
    monkeypatch.setattr(server, "BUSY", 1)
    hold, held = threading.Event(), threading.Event()
    real = data.listing

    def slow(base):
        held.set()
        hold.wait(10)
        return real(base)

    monkeypatch.setattr(data, "listing", slow)
    with serving(demo) as url:
        first: list[int] = []
        t = threading.Thread(target=lambda: first.append(ask(url + "/api/projects")))
        t.start()
        assert held.wait(10)
        assert ask(url + "/app.js") == 503, "the one place is taken"
        hold.set()
        t.join(10)
        assert first == [200] and ask(url + "/app.js") == 200, "and it is given back"


def test_a_state_file_of_no_sensible_size_is_told_only_so_far(demo):
    folder = demo / PLANES
    state = json.loads((folder / "state.json").read_text())
    one = state["milestones"]["flights"]
    one["attempts"] = [dict(one["attempts"][0], time=f"2026-01-01T00:{i // 60:02d}:{i % 60:02d}")
                       for i in range(data.MAX_PASSES + 50)]
    for i in range(data.MAX_STONES + 50):
        state["milestones"][f"extra-{i}"] = {"status": "pending", "attempts": [], "reviews": []}
    (folder / "state.json").write_text(json.dumps(state))
    shown = data.project(demo, PLANES)
    assert len(shown["stones"]) <= data.MAX_STONES + 5, "the plan's own, and no more than the cap"
    builds = [r for r in shown["stones"][1]["runs"] if r["kind"] == "build"]
    assert len(builds) == data.MAX_PASSES and builds[-1]["time"].endswith("04:09"), "the latest"


def test_a_call_that_wrote_the_plan_carries_the_plan_it_wrote(demo):
    run = working(demo, model(1, "update_plan"), result(1, "update_plan"),
                  model(2, "update_plan"), result(2, "update_plan"))
    message(run, 1, 1, ("update_plan", {"plan": [
        {"content": "read it", "status": "in_progress", "activeForm": "reading"}]}))
    message(run, 3, 2, ("update_plan", {"plan": [
        {"content": "read it", "status": "completed", "activeForm": "reading"},
        {"content": "write it", "status": "in_progress", "activeForm": "writing"}]}))
    shown = data.run(demo, PLANES, "03-booking", "attempt-1")
    plans = [t["calls"][0]["plan"] for t in shown["turns"]]
    assert [[s["status"] for s in p] for p in plans] == [["in_progress"],
                                                         ["completed", "in_progress"]]
    assert plans[0][0] == {"content": "read it", "status": "in_progress", "active": "reading"}
    assert [s["content"] for s in shown["plan"]] == ["read it", "write it"]


def post(url: str, body: object, token: str = "", origin: str | None = None,
         raw: bytes | None = None) -> int:
    head = {"Content-Type": "application/json", "X-Watch-Token": token, **({"Origin": origin} if origin else {})}
    req = urllib.request.Request(url, data=raw if raw is not None else json.dumps(body).encode(), headers=head,
                                 method="POST")
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


def test_the_page_answers_only_the_question_a_build_asks_now(demo, site):
    folder = demo / PLANES
    url = f"{site}/api/projects/{PLANES}/answer"
    token = json.loads(get(site + "/api/projects")[2])["token"]
    assert token and post(url, {"id": "ab12cd34", "yes": True}, token) == 409, "nothing is asked"
    assert "token" not in json.loads(get(f"{site}/api/projects/{PLANES}")[2])
    beat(folder, asking={"id": "ab12cd34", "kind": "approve", "text": "The agent asks to run bash:\ncurl x"})
    assert data.project(demo, PLANES)["asking"] == {"id": "ab12cd34", "kind": "approve",
                                                    "text": "The agent asks to run bash:\ncurl x",
                                                    "whole": True}
    n = len(list(folder.iterdir())) + 1  # the answer, and no file left behind beside it
    assert json.loads(get(f"{site}/api/projects/{PLANES}")[2])["token"] == token
    assert post(url, {"id": "ab12cd34", "yes": True}) == 403, "without the page's token"
    assert post(url, {"id": "ab12cd34", "yes": True}, token, origin="http://elsewhere.example") == 403
    assert post(url, {"id": "ffff0000", "yes": True}, token) == 409, "a question not asked"
    assert post(url, {"id": "ab12cd34", "yes": "y"}, token) == 400
    assert post(url, None, token, raw=b"x" * 600) == 413
    assert post(f"{site}/api/projects/{PLANES}/other", {"id": "ab12cd34", "yes": True}, token) == 404
    assert not list(folder.glob("answer*"))
    assert post(url, {"id": "ab12cd34", "yes": False}, token) == 200
    said = folder / "answer-ab12cd34.json"
    assert json.loads(said.read_text()) == {"id": "ab12cd34", "yes": False}
    assert said.stat().st_mode & 0o777 == 0o600
    assert post(url, {"id": "ab12cd34", "yes": True}, token) == 409, "the first answer counts"
    assert json.loads(said.read_text())["yes"] is False and len(list(folder.iterdir())) == n
    said.unlink()
    beat(folder, asking={"id": "ab12cd34", "kind": "approve", "text": "head [...] tail",
                         "whole": False})
    assert data.project(demo, PLANES)["asking"]["whole"] is False
    assert post(url, {"id": "ab12cd34", "yes": True}, token) == 409, "a yes only to what was seen"
    assert post(url, {"id": "ab12cd34", "yes": False}, token) == 200
    beat(folder, asking={"id": "x", "kind": "approve", "text": "t"})
    assert data.project(demo, PLANES)["asking"] is None, "a question that is not well formed is not shown"


def test_a_page_open_to_the_network_takes_no_answers(demo):
    assert server._loopback("127.0.0.1") and server._loopback("::1") and server._loopback("localhost")
    assert not server._loopback("0.0.0.0") and not server._loopback("192.168.1.5")
    srv = server.serve(demo, host="0.0.0.0", port=0)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        at = f"http://127.0.0.1:{srv.server_address[1]}"
        assert json.loads(get(at + "/api/projects")[2])["token"] is None
        beat(demo / PLANES, asking={"id": "ab12cd34", "kind": "approve", "text": "t"})
        assert json.loads(get(f"{at}/api/projects/{PLANES}")[2])["token"] is None
        assert post(f"{at}/api/projects/{PLANES}/answer", {"id": "ab12cd34", "yes": True}, "guess") == 403
    finally:
        srv.shutdown()
        srv.server_close()


def test_watch_queues_parallel_asset_connections(tmp_path):
    """Two tabs may start loading styles and scripts before the accept loop runs."""
    import socket

    with server.serve(tmp_path, port=0) as srv, contextlib.ExitStack() as stack:
        clients = [stack.enter_context(socket.create_connection(srv.server_address, timeout=3))
                   for _ in range(12)]
        for conn in clients:
            conn.sendall(b"GET /app.js HTTP/1.0\r\nHost: 127.0.0.1\r\n\r\n")
        srv.timeout = 2
        for _ in clients:
            srv.handle_request()
        for conn in clients:
            with conn.makefile("rb") as response:
                assert b" 200 " in response.readline()
                response.read()
