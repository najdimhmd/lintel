from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path

import pytest

from lintel_harness.agent import Agent, LimitReached
from lintel_harness.config import HarnessConfig, ModelConfig
from lintel_harness.environments import LocalEnvironment
from lintel_harness.environments.docker import DockerEnvironment
from lintel_harness.eval.runner import run_suite
from lintel_harness.providers.base import ProviderError, Usage
from lintel_harness.providers.scripted import ScriptedProvider, call, say


def reap(what: str) -> None:
    """End whatever a test left running; a small image has no pkill, and then nothing is left to end."""
    if shutil.which("pkill"):
        subprocess.run(["pkill", "-f", what], check=False)



def agent(ws: Path, script, run_dir=None, provider=None, **cfg):
    p = provider or ScriptedProvider(script)
    return Agent(p, LocalEnvironment(str(ws)), HarnessConfig(**cfg), run_dir=run_dir), p


# F15: every numeric invariant is checked when the config is built

@pytest.mark.parametrize("kw", [
    {"max_parallel_reads": 0}, {"max_steps": 0}, {"max_output_tokens": -1},
    {"max_read_bytes": 0}, {"tool_result_max_chars": 10}, {"recent_window": 0},
    {"bash_default_timeout": 700}, {"output_reserve": 127_500}, {"max_cost_usd": 0},
    {"deadline_s": -5}, {"max_calls_per_turn": 0}, {"stuck_terminate_after": 0},
    {"max_steps": True},
])
def test_f15_invalid_configs_are_rejected(kw):
    with pytest.raises(ValueError):
        HarnessConfig(**kw)


# F8: the configured output cap is the cap

@pytest.mark.parametrize("cap", [32, 1023, 1024])
def test_f8_small_output_caps_are_respected(ws: Path, cap: int):
    a, p = agent(ws, [say("Done.")], max_output_tokens=cap)
    assert a.run("t").completed
    assert p.requests[0]["max_tokens"] == cap


# F9: a read counts only what reached the model

def test_f9_truncated_long_line_does_not_count_as_read(ws: Path):
    (ws / "large.txt").write_text("x" * 50_000 + "\nTAIL_NOT_SEEN\n")
    a, _ = agent(ws, [say("", call("read_file", path="large.txt")),
                      say("", call("edit_file", path="large.txt", old_text="TAIL_NOT_SEEN",
                                   new_text="CHANGED")),
                      say("", call("write_file", path="large.txt", content="new\n",
                                   overwrite=True)),
                      say("Done.")])
    r = a.run("t")
    obs = [o for t in a.history.turns for o in t.observations]
    assert "TAIL_NOT_SEEN" not in obs[0].content and "line truncated" in obs[0].content
    assert obs[1].is_error and "never shown to you" in obs[1].content
    assert obs[2].is_error and "never shown to you" in obs[2].content
    assert (ws / "large.txt").read_text().endswith("TAIL_NOT_SEEN\n") and r.completed


def test_f9_chunked_reads_need_a_full_request_but_count_as_seen(ws: Path):
    (ws / "big.py").write_text("".join(f"value_{i} = {i}  # padding padding\n"
                                       for i in range(1, 3001)))
    steps = [say("", call("read_file", path="big.py", offset=o, limit=400))
             for o in range(1, 3001, 400)]  # 400-line chunks fit the budget whole
    steps += [say("", call("edit_file", path="big.py", old_text="value_3000 = 3000",
                           new_text="value_3000 = 0")),
              say("", call("read_file", path="big.py", limit=3000)),
              say("", call("edit_file", path="big.py", old_text="value_3000 = 3000",
                           new_text="value_3000 = 0")),
              say("Done.")]
    a, _ = agent(ws, steps)
    assert a.run("t").completed
    obs = [o for t in a.history.turns for o in t.observations]
    assert all("were not shown" not in o.content for o in obs[:8])
    assert obs[8].is_error and "partially read" in obs[8].content  # chunks alone: no gate
    assert not obs[10].is_error  # full request read, and line 3000 was seen in a chunk
    assert "value_3000 = 0" in (ws / "big.py").read_text()


# F13: every run ends with a recorded status and the usage it incurred

def test_f13_crash_after_a_charged_turn_still_records_the_result(ws: Path, tmp_path: Path):
    run = tmp_path / "run"
    a, _ = agent(ws, [say("", call("list_files")), RuntimeError("provider exploded")],
                 run_dir=run)
    r = a.run("t")
    assert r.stop_reason == "error" and "provider exploded" in r.error
    assert r.cost_usd and r.cost_usd > 0 and r.turns == 1
    assert json.loads((run / "result.json").read_text())["stop_reason"] == "error"
    events = [json.loads(x)["type"] for x in (run / "events.jsonl").read_text().splitlines()]
    assert "internal_error" in events and events[-1] == "run_end"


def test_f13_failed_attempts_are_charged(ws: Path):
    a, _ = agent(ws, [ProviderError("fatal", "gave up", usage=Usage(0, 1_000_000))])
    r = a.run("t")
    assert r.stop_reason == "error" and r.cost_usd == pytest.approx(2.0)


def test_f13_unwritable_log_does_not_stop_the_run(ws: Path, tmp_path: Path):
    run = tmp_path / "run"
    run.mkdir()
    (run / "events.jsonl").mkdir()  # makes every event write fail
    a, _ = agent(ws, [say("Done.")], run_dir=run)
    r = a.run("t")
    assert r.completed and "run log incomplete" in r.error
    assert json.loads((run / "result.json").read_text())["stop_reason"] == "completed"


def test_f13_interrupt_and_reuse(ws: Path, tmp_path: Path):
    def boom(history, tools):
        raise KeyboardInterrupt

    a, _ = agent(ws, [boom], run_dir=tmp_path / "run")
    assert a.run("t").stop_reason == "interrupted"
    assert (tmp_path / "run" / "result.json").exists()
    with pytest.raises(RuntimeError, match="runs once"):
        a.run("again")


# F14: spend, time and per-turn call limits

def test_f14_budget_stops_before_the_next_call(ws: Path):
    a, p = agent(ws, [say("", call("list_files")), say("", call("list_files")), say("Done.")],
                 max_cost_usd=0.00005)
    r = a.run("t")
    assert r.stop_reason == "budget" and len(p.requests) == 1


def test_f14_budget_also_guards_summary_calls(ws: Path):
    a, _ = agent(ws, [], max_cost_usd=0.01)
    a.cost = 0.02
    with pytest.raises(LimitReached):
        a._summarize("summarize this")


def test_f14_a_budget_needs_known_prices(ws: Path):
    a, p = agent(ws, [], provider=ScriptedProvider([say("Done.")], price=None),
                 max_cost_usd=1.0)
    r = a.run("t")
    assert r.stop_reason == "error" and "known prices" in r.error and p.requests == []


def test_f14_deadline_stops_the_run_and_limits_bash(ws: Path):
    slow = say("", call("bash", command="sleep 5; echo late"))
    a, _ = agent(ws, [slow, say("Done.")], deadline_s=1.5)
    t0 = time.monotonic()
    r = a.run("t")
    assert r.stop_reason == "deadline" and time.monotonic() - t0 < 4
    out = a.history.turns[0].observations[0]
    assert "late" not in out.content


def test_f14_extra_calls_in_one_turn_are_skipped(ws: Path):
    calls = [call("list_files") for _ in range(3)]
    a, _ = agent(ws, [say("", *calls), say("Done.")], max_calls_per_turn=2)
    assert a.run("t").completed
    obs = a.history.turns[0].observations
    assert [o.is_error for o in obs] == [False, False, True]
    assert "only 2 tool calls run per turn" in obs[2].content


def test_f14_suite_budget_starts_no_new_runs(tmp_path: Path):
    out = run_suite(None, ["swe-lru", "swe-paginate"], [HarnessConfig()],
                    ModelConfig(provider="scripted", model="m", price_input=1.0,
                                price_output=2.0), tmp_path, parallel=1,
                    provider_factory=lambda mc, t: ScriptedProvider([say("Done.")]),
                    max_cost=1e-9)
    assert len(out.read_text().splitlines()) == 1


# F11: output is bounded and no leftover child can keep exec waiting

PY = sys.executable


def test_f11_detached_child_holding_the_pipe_does_not_block(ws: Path):
    env = LocalEnvironment(str(ws))
    cmd = (f"{PY} -c \"import subprocess; p = subprocess.Popen(['sleep', '30'], "
           "start_new_session=True); print(p.pid)\"")
    t0 = time.monotonic()
    r = env.exec(cmd, timeout=20)
    assert time.monotonic() - t0 < 6 and r.exit_code == 0
    os.kill(int(r.stdout.split()[0]), 9)


def test_f11_timeout_returns_promptly_despite_a_detached_child(ws: Path):
    env = LocalEnvironment(str(ws))
    cmd = (f"{PY} -c \"import subprocess, time; p = subprocess.Popen(['sleep', '30'], "
           "start_new_session=True); print(p.pid, flush=True); time.sleep(30)\"")
    t0 = time.monotonic()
    r = env.exec(cmd, timeout=1)
    assert r.timed_out and time.monotonic() - t0 < 8
    os.kill(int(r.stdout.split()[0]), 9)


def test_f11_a_timed_out_command_gets_to_clean_up_before_it_is_killed(ws: Path, monkeypatch):
    from lintel_harness.environments import local

    monkeypatch.setattr(local, "TERM_GRACE", 3.0)
    env, mark = LocalEnvironment(str(ws)), ws / "cleaned"
    t0 = time.monotonic()
    r = env.exec(f"trap 'echo done > {mark}' EXIT; trap 'exit 143' TERM; sleep 30", timeout=1)
    assert r.timed_out and mark.read_text() == "done\n", "its trap ran"
    assert time.monotonic() - t0 < 3, "and it did not wait out the grace"
    t0 = time.monotonic()
    r = env.exec("trap '' TERM; sleep 30", timeout=1)
    assert r.timed_out and 3.5 < time.monotonic() - t0 < 10, "one that ignores TERM is killed after the grace"


def test_f11_a_child_of_the_shell_gets_to_clean_up_before_it_is_killed(ws: Path, monkeypatch):
    from lintel_harness.environments import local

    monkeypatch.setattr(local, "TERM_GRACE", 3.0)
    (ws / "c.py").write_text("import signal, sys, time\n"
                             "def done(*_):\n"
                             "    time.sleep(1)\n"
                             "    open(sys.argv[1], 'w').write('done')\n"
                             "    sys.exit(0)\n"
                             "signal.signal(signal.SIGTERM, done)\n"
                             "time.sleep(30)\n")
    mark = ws / "cleaned"
    t0 = time.monotonic()
    r = LocalEnvironment(str(ws)).exec(f"cd {ws} && {PY} c.py {mark}; echo after", timeout=1)
    assert r.timed_out and mark.read_text() == "done", "the shell died at once; its child's trap ran"
    assert time.monotonic() - t0 < 3.5, "and the grace ended when the last of them was gone"


def test_f11_huge_output_is_bounded(ws: Path):
    r = LocalEnvironment(str(ws)).exec(f"{PY} -c 'print(\"x\" * 10_000_000)'", timeout=60)
    assert r.exit_code == 0 and len(r.stdout) < 80_000 and "bytes of output dropped" in r.stdout


@pytest.mark.skipif(not shutil.which("rg"), reason="ripgrep not installed")
def test_f11_native_search_stops_at_max_matches(ws: Path):
    (ws / "many.txt").write_text("hit\n" * 100_000)
    env = LocalEnvironment(str(ws))
    assert len(env.grep("hit", str(ws), None, True, 50)) == 50


def test_f11_docker_timeout_kills_the_command_inside_the_container(tmp_path: Path, monkeypatch):
    log = tmp_path / "docker.log"
    fake = tmp_path / "bin" / "docker"
    fake.parent.mkdir()
    fake.write_text(f"""#!/bin/sh
echo "$@" >> {log}
case "$1" in
  run) echo cid; exit 0 ;;
  rm) exit 0 ;;
  exec)
    shift
    while [ "$1" != "/bin/sh" ]; do shift; done
    shift; shift
    case "$1" in *LINTEL_EXEC_ID=*) echo "KILLED $1" >> {log}; exit 0 ;; esac
    exec /bin/sh -c "$1" ;;
esac
""")
    fake.chmod(fake.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{fake.parent}{os.pathsep}{os.environ['PATH']}")
    env = DockerEnvironment("img")
    t0 = time.monotonic()
    r = env._run("sleep 30", None, 1)
    assert r.timed_out and time.monotonic() - t0 < 10
    text = log.read_text()
    line = next(x for x in text.splitlines() if x.startswith("exec") and "sleep 30" in x)
    tag = line.split("LINTEL_EXEC_ID=")[1].split()[0]
    assert f"grep -qx 'LINTEL_EXEC_ID={tag}'" in text and "KILLED" in text
    reap("sleep 30")


def test_f9_long_path_cannot_make_an_unseen_tail_count(ws: Path):
    deep = ws / ("d" * 200) / ("e" * 200) / ("f" * 200)
    deep.mkdir(parents=True)
    rel = str((deep / "x.txt").relative_to(ws))
    (deep / "x.txt").write_text("".join(f"line {i} " + "y" * 60 + "\n" for i in range(1, 400)))
    a, _ = agent(ws, [say("", call("read_file", path=rel)), say("Done.")],
                 tool_result_max_chars=8000)
    assert a.run("t").completed
    obs = a.history.turns[0].observations[0]
    assert "output truncated" not in obs.content and len(obs.content) <= 8000
    shown = [ln for ln in obs.content.splitlines() if ln.strip()[:1].isdigit()]
    rec = a.workspace.files[rel]
    ranges = rec.seen + [(p[0], p[1]) for p in rec.pending]
    asked_all = rec.full_read or bool(rec.full_pending)
    assert asked_all and ranges == [(1, len(shown))]  # asked for all, shown only part


def test_f13_recall_store_survives_a_disk_that_refuses_writes(tmp_path: Path):
    from lintel_harness.context.store import EventStore

    store = EventStore(tmp_path / "events")
    (tmp_path / "events" / "1.json").mkdir()  # the write for event 1 now fails
    store.put(1, {"kind": "observation", "name": "x", "content": "kept", "is_error": False})
    assert store.get(1)["content"] == "kept" and store.write_error


def test_standalone_runs_never_share_a_directory(tmp_path: Path, monkeypatch, capsys):
    from lintel_harness.cli import claim_dir, main

    a, b = claim_dir(tmp_path / "runs" / "x"), claim_dir(tmp_path / "runs" / "x")
    assert a != b and a.is_dir() and b.is_dir()
    used = tmp_path / "used"
    used.mkdir()
    (used / "result.json").write_text("{}")
    ws = tmp_path / "w"
    ws.mkdir()
    assert main(["run", "-w", str(ws), "-t", "noop", "--provider", "scripted",
                 "--run-dir", str(used), "--approval", "auto", "-q"]) == 2
    assert "already holds a run" in capsys.readouterr().err


def test_f14_failed_summary_is_charged_and_limits_escape_summarization(ws: Path):
    class Summ(ScriptedProvider):
        def summarize(self, prompt, max_tokens):
            raise ProviderError("fatal", "summary broke", usage=Usage(0, 1_000_000))

    a, _ = agent(ws, [], provider=Summ([]))
    with pytest.raises(ProviderError):
        a._summarize("x")
    assert a.cost == pytest.approx(2.0) and a.summary_cost == pytest.approx(2.0)


def test_f14_limit_inside_summarization_is_not_swallowed(ws: Path):
    from lintel_harness.config import LimitReached

    a, _ = agent(ws, [say("", call("list_files")), say("", call("list_files"))], tier="T3")
    a.run("t")

    def over(prompt):
        raise LimitReached("budget", "spent it all")

    a.cm.summarize_fn = over
    with pytest.raises(LimitReached):
        a.cm._summarize(a.history, len(a.history.turns), 0)
    assert a.cm.stats.summary_failures == 0


def test_f11_uncapped_transfer_fails_instead_of_hanging(ws: Path, monkeypatch):
    from lintel_harness import proc

    monkeypatch.setattr(proc, "UNCAPPED_GRACE", 1.0)
    cmd = (f"{PY} -c \"import subprocess; p = subprocess.Popen(['sleep', '20'], "
           "start_new_session=True); print(p.pid, flush=True)\"")
    t0 = time.monotonic()
    with pytest.raises(OSError, match="still streaming"):
        proc.run_bounded(["/bin/sh", "-c", cmd], timeout=10, head=None)
    assert time.monotonic() - t0 < 8
    reap("sleep 20")


def test_f11_abandoned_capture_stops_buffering_and_breaks_the_pipe(monkeypatch):
    from lintel_harness import proc

    monkeypatch.setattr(proc, "UNCAPPED_GRACE", 0.5)
    script = ("import os, subprocess, sys, time\n"
              "if len(sys.argv) > 1:\n"
              "    t0 = time.time()\n"
              "    while time.time() - t0 < 10:\n"
              "        try:\n"
              "            sys.stdout.write('y' * 4000); sys.stdout.flush()\n"
              "        except BrokenPipeError:\n"
              "            open(sys.argv[1], 'w').write('epipe'); os._exit(0)\n"
              "        time.sleep(0.05)\n"
              "    os._exit(0)\n"
              "subprocess.Popen([sys.executable, __file__, sys.argv[0] + '.flag'],\n"
              "                 start_new_session=True)\n")
    import tempfile
    d = Path(tempfile.mkdtemp())
    (d / "w.py").write_text(script.replace("__file__", repr(str(d / "w.py"))).replace(
        "sys.argv[0] + '.flag'", repr(str(d / "flag"))))
    with pytest.raises(OSError):
        proc.run_bounded([PY, str(d / "w.py")], timeout=10, head=None)
    deadline = time.monotonic() + 8
    while not (d / "flag").exists() and time.monotonic() < deadline:
        time.sleep(0.1)
    assert (d / "flag").read_text() == "epipe"  # the leftover writer was cut off


@pytest.mark.parametrize("kw", [{"recent_min_turns": 1.5}, {"tool_result_max_chars": 1000.5},
                                {"context_window": float("nan")}, {"recent_window": float("inf")},
                                {"deadline_s": float("nan")}, {"output_reserve": 2.5}])
def test_f20_fractional_and_non_finite_numbers_are_rejected(kw):
    with pytest.raises(ValueError):
        HarnessConfig(**kw)


@pytest.mark.parametrize("kw", [{"price_input": float("nan")}, {"top_p": float("inf")},
                                {"temperature": -1.0}, {"price_output": True}])
def test_f20_model_numbers_are_validated(kw):
    with pytest.raises(ValueError):
        ModelConfig(provider="scripted", model="m", **kw)


def test_f21_every_output_fits_its_cap(ws: Path):
    from lintel_harness.tools.base import truncate

    text, cut = truncate("x" * 5000, 1000)
    assert cut and len(text) <= 1000
    deep = ws / ("p" * 250) / ("q" * 250) / ("r" * 250)
    deep.mkdir(parents=True)
    (deep / "empty.txt").write_text("")
    rel = str((deep / "empty.txt").relative_to(ws))
    a, _ = agent(ws, [say("", call("read_file", path=rel)), say("Done.")],
                 tool_result_max_chars=1000)
    assert a.run("t").completed
    assert len(a.history.turns[0].observations[0].content) <= 1000


def test_explicit_run_dir_is_claimed_atomically(tmp_path: Path, capsys):
    from lintel_harness.cli import main

    ws = tmp_path / "w"
    ws.mkdir()
    target = tmp_path / "shared"
    args = ["run", "-w", str(ws), "-t", "noop", "--provider", "scripted", "--run-dir",
            str(target), "--approval", "auto", "-q"]
    assert main(args) == 0
    assert main(args) == 2 and "already holds a run" in capsys.readouterr().err
    empty = tmp_path / "empty"
    empty.mkdir()
    (empty / ".claimed").write_text("")  # another process got there first
    assert main([*args[:8], str(empty), *args[9:]]) == 2


def test_f_recall_store_writes_are_atomic_and_failures_surface(ws: Path, tmp_path: Path):
    from lintel_harness.context.store import EventStore

    store = EventStore(tmp_path / "ev")
    store.put(1, {"kind": "observation", "name": "x", "content": "c", "is_error": False})
    assert (tmp_path / "ev" / "1.json").exists()
    assert not list((tmp_path / "ev").glob(".*.tmp"))
    a, _ = agent(ws, [say("", call("list_files")), say("Done.")], run_dir=tmp_path / "run",
                 tier="T2")
    a.store.write_error = "disk full"
    r = a.run("t")
    assert "recall store kept some events in memory only" in r.error


def test_f9_one_full_read_of_a_big_file_allows_edits_only_where_it_was_shown(ws: Path):
    (ws / "big.py").write_text("".join(f"value_{i} = {i}  # padding padding\n"
                                       for i in range(1, 3001)))
    a, _ = agent(ws, [say("", call("read_file", path="big.py", limit=3000)),
                      say("", call("edit_file", path="big.py", old_text="value_3 = 3",
                                   new_text="value_3 = 0")),
                      say("", call("edit_file", path="big.py", old_text="value_2999 = 2999",
                                   new_text="value_2999 = 0")),
                      say("", call("write_file", path="big.py", content="x\n", overwrite=True)),
                      say("Done.")])
    assert a.run("t").completed
    read, seen_edit, unseen_edit, overwrite = [o for t in a.history.turns for o in t.observations]
    assert "(full read)" in read.content and "were not shown" in read.content
    assert not seen_edit.is_error  # the paper's full-read gate, and line 3 was shown
    assert unseen_edit.is_error and "read_file(offset=" in unseen_edit.content
    assert overwrite.is_error and "never shown" in overwrite.content
    text = (ws / "big.py").read_text()
    assert "value_3 = 0" in text and "value_2999 = 2999" in text


def test_new3_request_cut_by_the_deadline_marks_cost_incomplete(ws: Path):
    from lintel_harness.config import LimitReached

    def slow(history, tools):
        raise LimitReached("deadline", "passed mid-request")

    a, _ = agent(ws, [say("", call("list_files")), slow])
    r = a.run("t")
    assert r.stop_reason == "deadline" and r.cost_complete is False and r.cost_usd > 0


def test_new4_failed_billed_calls_are_journaled(ws: Path, tmp_path: Path):
    run = tmp_path / "run"
    a, _ = agent(ws, [say("", call("list_files")),
                      ProviderError("fatal", "boom", usage=Usage(0, 1_000_000))], run_dir=run)
    a.run("t")
    events = [json.loads(x) for x in (run / "events.jsonl").read_text().splitlines()]
    failed = [e for e in events if e["type"] == "model_call_failed"]
    assert len(failed) == 1 and failed[0]["cost_usd"] == pytest.approx(2.0)


def test_new6_saved_result_carries_persistence_warnings(ws: Path, tmp_path: Path):
    a, _ = agent(ws, [say("", call("list_files")), say("Done.")], run_dir=tmp_path / "run",
                 tier="T2")
    a.store.write_error = "disk full"
    a.run("t")
    saved = json.loads((tmp_path / "run" / "result.json").read_text())
    assert "recall store kept some events in memory only" in saved["error"]


def test_new11_both_streams_are_abandoned_when_one_fails(monkeypatch):
    from lintel_harness import proc

    monkeypatch.setattr(proc, "UNCAPPED_GRACE", 0.5)
    seen = []
    real = proc.Capture

    class Spy(real):
        def __init__(self, *a, **k):
            super().__init__(*a, **k)
            seen.append(self)

    monkeypatch.setattr(proc, "Capture", Spy)
    cmd = (f"{PY} -c \"import subprocess; subprocess.Popen(['sleep', '15'], "
           "start_new_session=True)\"")
    with pytest.raises(OSError):
        proc.run_bounded(["/bin/sh", "-c", cmd], timeout=10, head=None)
    assert all(c.abandoned.is_set() for c in seen)
    reap("sleep 15")


def test_same_step_read_cannot_authorize_a_change(ws: Path):
    (ws / "f.txt").write_text("secret plan\n")
    a, _ = agent(ws, [say("", call("read_file", path="f.txt"),
                          call("write_file", path="f.txt", content="x\n", overwrite=True)),
                      say("", call("write_file", path="f.txt", content="x\n", overwrite=True)),
                      say("Done.")])
    assert a.run("t").completed
    first, second = a.history.turns[0].observations[1], a.history.turns[1].observations[0]
    assert first.is_error and "this same step" in first.content
    assert not second.is_error and (ws / "f.txt").read_text() == "x\n"


def test_edit_ending_at_the_final_newline_is_allowed(ws: Path):
    (ws / "f.txt").write_text("a\n")
    a, _ = agent(ws, [say("", call("read_file", path="f.txt")),
                      say("", call("edit_file", path="f.txt", old_text="a\n", new_text="b\n")),
                      say("Done.")])
    assert a.run("t").completed
    assert not a.history.turns[1].observations[0].is_error
    assert (ws / "f.txt").read_text() == "b\n"


def test_seen_lines_survive_random_edit_sequences(ws: Path):
    import random

    from lintel_harness.config import Approval
    from lintel_harness.permissions import PermissionManager
    from lintel_harness.planning import PlanState
    from lintel_harness.tools.base import ToolContext
    from lintel_harness.tools.files import edit_file, read_file
    from lintel_harness.workspace import Workspace, _first_unseen

    rng = random.Random(7)
    alphabet = ["a", "b", "\n", "c", "\n"]
    for case in range(300):
        text = "".join(rng.choice(alphabet) for _ in range(rng.randint(3, 40)))
        (ws / "f.txt").write_text(text)
        ctx = ToolContext(Workspace(LocalEnvironment(str(ws))), HarnessConfig(),
                          PermissionManager(Approval.AUTO), PlanState())
        read_file({"path": "f.txt", "limit": 1000}, ctx)
        for _ in range(8):
            cur = (ws / "f.txt").read_text()
            if not cur:
                break
            i = rng.randrange(len(cur))
            old = cur[i:i + rng.randint(1, 6)]
            new = "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 6)))
            if old == new:
                continue
            out = edit_file({"path": "f.txt", "old_text": old, "new_text": new,
                             "replace_all": True}, ctx)
            assert not out.is_error or "not found" in out.content, (case, cur, old, new,
                                                                     out.content)
            now = (ws / "f.txt").read_text()
            lines = now.count("\n") + (1 if now and not now.endswith("\n") else 0)
            rec = ctx.workspace.files["f.txt"]
            assert _first_unseen(rec.seen, 1, lines) is None if lines else True, (
                case, cur, old, new, now, rec.seen)


def test_a_read_trimmed_before_delivery_authorizes_nothing(ws: Path):
    (ws / "f.txt").write_text("".join(f"line {i} " + "x" * 60 + "\n" for i in range(1, 200)))
    a, _ = agent(ws, [say("", call("read_file", path="f.txt")),
                      say("", call("write_file", path="f.txt", content="gone\n", overwrite=True)),
                      say("Done.")],
                 tier="T1", context_window=8000, output_reserve=0, recent_min_turns=0,
                 recent_window=0.01, elide_min_tokens=10)
    a.run("t")
    read = a.history.turns[0].observations[0]
    overwrite = a.history.turns[1].observations[0]
    assert read.elided  # it was trimmed before the model's next call
    assert overwrite.is_error and (ws / "f.txt").read_text().startswith("line 1 ")


def test_report_summary_flags_lower_bound_costs(tmp_path: Path):
    from lintel_harness.eval.report import build_report

    row = {"model": "m", "kind": "swe", "task": "t", "setting": "T4/128k", "success": True,
           "stop_reason": "deadline", "cost_usd": 0.1, "cost_complete": False, "turns": 2}
    (tmp_path / "results.jsonl").write_text(json.dumps(row) + "\n")
    build_report(tmp_path)
    summary = json.loads((tmp_path / "summary.json").read_text())
    assert summary["m|swe"]["T4/128k"]["cost_lower_bound"] is True


def test_interrupt_during_a_request_leaves_the_cost_open(ws: Path):
    class Interrupting(ScriptedProvider):
        def complete(self, history, tools, max_tokens):
            raise KeyboardInterrupt

    a, _ = agent(ws, [], provider=Interrupting([]))
    res = a.run("t")
    assert res.stop_reason == "interrupted" and res.cost_complete is False


def test_outside_stop_check_ends_the_run_before_the_next_request(ws: Path):
    asked = []

    def stop(cost: float, partial: bool):
        asked.append(cost)
        return "suite over budget" if len(asked) > 1 else None

    p = ScriptedProvider([say("", call("list_files", path=".")), say("Done.")])
    a = Agent(p, LocalEnvironment(str(ws)), HarnessConfig(), stop_check=stop)
    res = a.run("t")
    assert res.stop_reason == "suite_budget" and res.turns == 1 and res.cost_complete


def test_empty_file_reads_follow_the_same_rules(ws: Path):
    (ws / "e.txt").write_text("")
    a, _ = agent(ws, [say("", call("read_file", path="e.txt", offset=2),
                          call("read_file", path="e.txt"),
                          call("write_file", path="e.txt", content="x\n", overwrite=True)),
                      say("", call("write_file", path="e.txt", content="x\n", overwrite=True)),
                      say("Done.")])
    assert a.run("t").completed
    past, read, same = a.history.turns[0].observations
    assert past.is_error and not read.is_error and same.is_error
    assert not a.history.turns[1].observations[0].is_error


def test_dropping_one_read_keeps_another_from_the_same_step(ws: Path):
    from lintel_harness.workspace import Workspace

    w = Workspace(LocalEnvironment(str(ws)))
    data = b"a\n"
    w.record_read("f", data, True, (1, 1), 1, turn=1, token="one")
    w.record_read("f", data, True, (1, 1), 1, turn=1, token="two")
    w.drop_pending("f", "one")
    w.check_writable("f", data, [(1, 1)], 1, turn=2)
    w.drop_pending("f", "two")  # settled already, so nothing changes
    w.check_writable("f", data, [(1, 1)], 1, turn=3)


def test_backend_crash_mid_request_leaves_the_cost_open(ws: Path):
    class Broken(ScriptedProvider):
        def complete(self, history, tools, max_tokens):
            raise AttributeError("'list' object has no attribute 'get'")

    a, _ = agent(ws, [], provider=Broken([]))
    res = a.run("t")
    assert res.stop_reason == "error" and res.cost_complete is False


def test_recovery_never_reads_a_missing_or_torn_log_as_exact(tmp_path: Path):
    from lintel_harness.costlog import recorded_cost

    assert recorded_cost(tmp_path) == (None, False)
    (tmp_path / "events.jsonl").write_bytes(
        json.dumps({"type": "model_call", "cost_usd": 0.5}).encode() + b"\n"
        + b'{"type": "model_call", "cost_usd": 0.25, "note": "\xe2\x82')
    assert recorded_cost(tmp_path) == (0.5, False)


def test_a_billed_attempt_without_usage_leaves_the_cost_open(ws: Path):
    class Lossy(ScriptedProvider):
        def complete(self, history, tools, max_tokens):
            self.lost_charges = True  # e.g. a stream whose tool input could not be parsed
            return super().complete(history, tools, max_tokens)

    a, _ = agent(ws, [], provider=Lossy([say("Done.")]))
    assert a.run("t").cost_complete is False


def test_recovery_rejects_impossible_costs_and_turns(tmp_path: Path):
    from lintel_harness.costlog import recorded_cost, saved_turns

    (tmp_path / "events.jsonl").write_text(
        "\n".join(json.dumps({"type": "model_call", "cost_usd": c}) for c in (0.5, -1, True))
        + "\n")
    for bad in ('{"cost_usd": NaN, "turns": true}', '{"cost_usd": -2}', "[]"):
        (tmp_path / "result.json").write_text(bad)
        assert recorded_cost(tmp_path) == (0.5, False)
        assert saved_turns(tmp_path) is None
    (tmp_path / "result.json").write_text('{"cost_usd": null, "cost_complete": true, "turns": 3}')
    assert recorded_cost(tmp_path) == (None, True) and saved_turns(tmp_path) == 3


def test_lost_charges_count_even_when_the_call_then_fails(ws: Path):
    class LossyThenTooBig(ScriptedProvider):
        def complete(self, history, tools, max_tokens):
            self.lost_charges = True
            raise ProviderError("context_overflow", "request too large")

    a, _ = agent(ws, [], provider=LossyThenTooBig([]))
    assert a.run("t").cost_complete is False


def test_a_failed_calls_spend_is_published_at_once(ws: Path):
    seen = []

    class Billed(ScriptedProvider):
        def complete(self, history, tools, max_tokens):
            raise ProviderError("fatal", "boom", usage=Usage(1_000_000, 0), incomplete=True)

    a = Agent(Billed([]), LocalEnvironment(str(ws)), HarnessConfig(),
              stop_check=lambda cost, partial: seen.append((cost, partial)))
    a.run("t")
    assert seen[-1] == (1.0, True)


def test_recovery_needs_a_well_formed_result(tmp_path: Path):
    from lintel_harness.costlog import recorded_cost

    (tmp_path / "events.jsonl").write_text(json.dumps({"type": "model_call", "cost_usd": 3})
                                           + "\n")
    for bad in ("{}", '{"cost_usd": 1, "cost_complete": "false"}', '{"cost_usd": 1' + "0" * 400
                + "}"):
        (tmp_path / "result.json").write_text(bad)
        assert recorded_cost(tmp_path) == (3.0, False)
    (tmp_path / "events.jsonl").write_text(json.dumps({"type": "model_call",
                                                       "cost_usd": 10 ** 400}) + "\n")
    (tmp_path / "result.json").unlink()
    assert recorded_cost(tmp_path) == (None, False)


def test_a_result_without_its_completeness_flag_is_not_trusted(tmp_path: Path):
    from lintel_harness.costlog import recorded_cost

    (tmp_path / "events.jsonl").write_text(json.dumps({"type": "model_call", "cost_usd": 3})
                                           + "\n")
    (tmp_path / "result.json").write_text('{"cost_usd": 0}')
    assert recorded_cost(tmp_path) == (3.0, False)


def test_each_billed_request_is_priced_on_its_own_tier():
    from lintel_harness.providers.pricing import CLAUDE

    p = ScriptedProvider([], price=CLAUDE["claude-haiku-5-5"])
    one = Usage(60_000, 10)
    both = Usage()
    both.add(one)
    both.add(Usage(60_000, 10))
    assert abs(p.cost(both) - 2 * p.cost(one)) < 1e-12  # 120k merged is still two 60k prompts
    saved = both.to_dict()
    assert {k: saved[k] for k in ("input_tokens", "output_tokens", "cache_read", "cache_write")} == {
        "input_tokens": 120_000, "output_tokens": 20, "cache_read": 0, "cache_write": 0}
    assert len(saved["requests"]) == 2 and saved["cache_write_1h"] == 0


def test_explicit_prices_survive_a_served_model_name():
    from lintel_harness.providers.pricing import Price

    p = ScriptedProvider([], price=Price(1.0, 1.0), model="claude-opus-5-5-latest")
    p.explicit_price = True
    assert abs(p.cost(Usage(1000, 0), served_by="claude-opus-5-5") - 0.001) < 1e-12


def test_summaries_are_priced_at_the_model_that_served_them(ws: Path):
    from lintel_harness.providers.pricing import Price

    class Served(ScriptedProvider):
        def summarize(self, prompt, max_tokens):
            self.summary_model = "claude-sonnet-5-5"
            return "## Goal\nsum", Usage(1_000_000, 0)

    a, _ = agent(ws, [], provider=Served([], price=Price(4.0, 20.0), model="claude-opus-5-5"))
    a._summarize("p")
    assert abs(a.summary_cost - 2.0) < 1e-9  # sonnet's $2/M, not opus's $4/M


def test_the_run_cap_also_governs_backend_retries(ws: Path):
    cfg = HarnessConfig(max_cost_usd=1.0)
    p = ScriptedProvider([])
    a = Agent(p, LocalEnvironment(str(ws)), cfg)
    a.provider.stop_check = a._provider_stop
    stop = a._provider_stop(Usage(1_000_000, 0))  # $1 billed inside the current call
    assert isinstance(stop, LimitReached) and stop.reason == "budget"


def test_a_capped_run_stops_once_its_spend_is_uncertain(ws: Path):
    class Lossy(ScriptedProvider):
        def complete(self, history, tools, max_tokens):
            self.lost_charges = True
            return super().complete(history, tools, max_tokens)

    a, _ = agent(ws, [], provider=Lossy([say("", call("list_files", path=".")), say("Done.")]),
                 max_cost_usd=100.0)
    res = a.run("t")
    assert res.stop_reason == "budget" and res.turns == 1 and res.cost_complete is False


def test_tiny_costs_are_not_rounded_away(ws: Path):
    from lintel_harness.providers.pricing import Price

    a, _ = agent(ws, [say("Done.")], provider=ScriptedProvider([say("Done.")],
                                                               price=Price(0.001, 0.001)))
    res = a.run("t")
    assert res.cost_usd and res.cost_usd > 0  # 50 tokens at $0.001/M is 5e-8, not 0


def test_tool_calls_are_approved_without_asking_unless_asked_to_ask(monkeypatch):
    import argparse
    import io

    from lintel_harness import cli

    class Tty(io.StringIO):
        def isatty(self):
            return True

    monkeypatch.setattr("sys.stdin", Tty())
    p = argparse.ArgumentParser()
    cli.add_harness_args(p)
    assert cli.harness_config(p.parse_args([])).approval == "auto", "a terminal does not make it ask"
    assert cli.harness_config(p.parse_args(["--approval", "interactive"])).approval == "interactive"
