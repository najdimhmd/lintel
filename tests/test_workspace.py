from __future__ import annotations

import base64
import json
import threading
import time
import uuid

import pytest

from lintel_harness.config import HarnessConfig, ModelConfig
from lintel_harness.media import load_attachments
from lintel_harness.messages import History
from lintel_harness.providers.claude_code import ClaudeCodeProvider
from lintel_harness.tools import build_tools
from lintel_harness.watch import data
from lintel_harness.watch.studio import Studio, local_url
from test_claude_code import fake_claude, reply


def request(text="Check the workspace", **options):
    return {"request_id": uuid.uuid4().hex, "prompt": text,
            "options": {"provider": "scripted", "model": "scripted", **options}}


def test_spend_ledger_prices_cache_and_keeps_unknown_calls(tmp_path):
    from lintel_harness.watch.spend import estimate, ledger

    studio = Studio(tmp_path / "projects")
    state = studio.create({"workspace": str(tmp_path)})
    task = uuid.uuid4().hex
    folder = studio.folder(state["id"]) / "runs" / task
    folder.mkdir(parents=True)
    state["messages"].append(dict(id=task, role="user", time=10, status="completed",
                                  options=dict(model="demo", provider="test"),
                                  result=dict(cost_usd=.03, pricing=dict(
                                      rates=dict(input=10, output=20)))))
    studio.save(state)
    events = [dict(type="model_call", turn=i+1, time=11+i, cost_usd=cost,
                   text="private", quota_reset=1000, usage=dict(input_tokens=100, cache_read=500))
              for i, cost in enumerate([.03, 0, None])]
    (folder / "events.jsonl").write_text("".join(json.dumps(e)+"\n" for e in events))
    report = ledger(studio, state["id"])
    assert [r["cost"] for r in report["rows"]] == [.03, 0, None]
    assert report["rows"][0]["savings"] == pytest.approx(.0045)
    assert report["rows"][0]["input"] == .001
    assert report["quotas"]["test"] == dict(reset=1000, time=13)
    assert "private" not in json.dumps(report)
    assert estimate(state["messages"], "demo") == .03
    assert estimate(state["messages"], "other") is None


def wait_for(studio, sid):
    deadline = time.monotonic() + 20
    while time.monotonic() < deadline:
        with studio.lock:
            if sid not in studio.workers:
                return studio.session(sid)
        time.sleep(0.05)
    studio.close()
    pytest.fail("workspace worker did not finish")


def test_workspace_launches_cli_and_repeated_message_does_not_spend_twice(tmp_path):
    studio = Studio(tmp_path / "projects")
    state = studio.create({"workspace": str(tmp_path)})
    body = request()
    try:
        studio.submit(state["id"], body)
        studio.submit(state["id"], body)
        state = wait_for(studio, state["id"])
        assert state["status"] == "completed", studio.console(state["id"], body["request_id"])
        assert len(state["messages"]) == 2
        assert state["messages"][0]["result"]["cost_complete"]
        events = studio.events(state["id"], body["request_id"])
        assert events["events"][0]["type"] == "run_start"
        assert events["events"][-1]["type"] == "run_end"
        assert len({e["id"] for e in events["events"]}) == len(events["events"])
        assert studio.events(state["id"], body["request_id"], events["offset"])["events"] == []
    finally:
        studio.close()


def test_context_reserve_and_pinned_memory_survive_history_trim(tmp_path):
    studio = Studio(tmp_path / "projects")
    sid = studio.create({"workspace": str(tmp_path)})["id"]
    studio.memory(sid, {"text": "Keep the public API", "previous": ""})
    with pytest.raises(ValueError, match="1,024"):
        studio.options({"context_window": 4096, "output_reserve": 4095})
    state = studio.session(sid)
    state["messages"] = [dict(role="user", id=uuid.uuid4().hex, status="completed",
                              text=f"old-{i:02}") for i in range(14)]
    studio.save(state)
    body = request("Check it", context_window=32000, output_reserve=4096)
    studio.submit(sid, body)
    result = wait_for(studio, sid)
    assert result["status"] == "completed"
    text = (studio.folder(sid) / (body["request_id"]+".txt")).read_text()
    assert "Keep the public API" in text and "old-01" not in text and "old-02" in text
    assert result["messages"][-2]["options"]["output_reserve"] == 4096


def test_queue_dispatch_and_dependency_guards(tmp_path, monkeypatch):
    import subprocess

    subprocess.run(["git", "init", "-q", "-b", "initial", str(tmp_path)], check=True)
    studio = Studio(tmp_path / "projects")
    sid = studio.create({"workspace": str(tmp_path)})["id"]
    with monkeypatch.context() as patch:
        patch.setattr(studio, "start", lambda _: None)
        for text in ("first", "second", "third", "last"):
            studio.submit(sid, request(text))
    first, second, third, last = studio.session(sid)["queue"]

    def change(key, action, value=None):
        return studio.manage_queue(sid, dict(run=key, action=action, value=value))

    change(second, "requires", first)
    change(third, "requires", second)
    with pytest.raises(ValueError, match="cycle"):
        change(first, "requires", third)
    change(last, "front")
    change(last, "edit", "edited")
    change(first, "hold")
    subprocess.run(["git", "-C", str(tmp_path), "switch", "-c", "different"], check=True)
    studio.start(sid)
    waiting = wait_for(studio, sid)
    assert waiting["status"] == "waiting" and waiting["queue"][0] == last
    assert waiting["messages"][-1]["branch_change"] == "different"
    with pytest.raises(ValueError, match="Branch changed"):
        change(last, "confirm", "wrong")
    change(last, "confirm", "different")
    studio.start(sid)
    done = wait_for(studio, sid)
    assert done["queue"] == [first, second, third]
    assert done["messages"][3]["duration"] > 0
    assert "edited" in (studio.folder(sid) / (last+".txt")).read_text()
    assert not change(first, "discard")["queue"]


def test_retry_position_and_expiration(tmp_path, monkeypatch):
    studio = Studio(tmp_path / "projects")
    sid = studio.create({"workspace": str(tmp_path)})["id"]
    with monkeypatch.context() as patch:
        patch.setattr(studio, "start", lambda _: None)
        for text in ("first", "failed", "last"):
            studio.submit(sid, request(text))
    state = studio.session(sid)
    key = state["queue"].pop(1)
    state["messages"][1].update(status="failed", queue_position=1)
    studio.save(state)
    changed = studio.manage_queue(sid, dict(run=key, action="retry"))
    retry = changed["messages"][-1]["id"]
    assert changed["queue"][1] == retry
    with pytest.raises(ValueError, match="cannot be retried"):
        studio.manage_queue(sid, dict(run=key, action="retry"))
    changed["messages"][-1]["expires"] = time.time()-1
    studio.save(changed)
    studio.start(sid)
    result = wait_for(studio, sid)
    assert result["messages"][3]["status"] == "expired"
    assert not (studio.folder(sid) / (retry+".txt")).exists()


def test_workspace_queues_in_order_and_carries_forward_completed_context(tmp_path, monkeypatch):
    studio = Studio(tmp_path / "projects")
    state = studio.create({"workspace": str(tmp_path)})
    launch = studio.start
    monkeypatch.setattr(studio, "start", lambda sid: None)
    first, second, third = request("first request"), request("follow up"), request("last request")
    studio.submit(state["id"], first)
    studio.submit(state["id"], second)
    studio.submit(state["id"], third)
    monkeypatch.setattr(studio, "start", launch)
    with studio.lock:
        studio.start(state["id"])
    state = wait_for(studio, state["id"])
    assert state["status"] == "completed"
    assert [m["status"] for m in state["messages"]] == ["completed"] * 6
    task = (studio.folder(state["id"]) / (second["request_id"] + ".txt")).read_text()
    assert "Previous conversation" in task and "first request" in task and "follow up" in task
    task = (studio.folder(state["id"]) / (third["request_id"] + ".txt")).read_text()
    assert task.index("first request") < task.index("assistant (completed)") < task.index("follow up")


def test_workspace_rejects_conflicting_workers_before_accepting_message(tmp_path, monkeypatch):
    studio = Studio(tmp_path / "projects")
    one, two = [studio.create({"workspace": str(tmp_path)}) for _ in range(2)]
    studio.workers.add(one["id"])
    with pytest.raises(ValueError, match="already has"):
        studio.submit(two["id"], request())
    assert studio.session(two["id"])["messages"] == []


def test_workspace_stop_cancels_unsent_queue_without_launching(tmp_path, monkeypatch):
    studio = Studio(tmp_path / "projects")
    state = studio.create({"workspace": str(tmp_path)})
    monkeypatch.setattr(studio, "start", lambda sid: None)
    studio.submit(state["id"], request())
    stopped = studio.cancel(state["id"])
    assert stopped["status"] == "stopped"
    assert stopped["queue"] == [] and stopped["messages"][0]["status"] == "cancelled"


def test_media_signature_and_text_are_passed_to_model(tmp_path):
    image = tmp_path / "shot.png"
    image.write_bytes(b"\x89PNG\r\n\x1a\nimage-data")
    text = tmp_path / "notes.txt"
    text.write_text("Reference only")
    task, images = load_attachments("Build it", [str(image), str(text)])
    assert "Reference only" in task and "<attachment>" in task
    assert images[0]["media_type"] == "image/png"
    assert base64.b64decode(images[0]["data"]) == image.read_bytes()
    with pytest.raises(ValueError):
        load_attachments("Build", [str(image)] * 5)


def test_claude_images_use_stream_json_and_parse_final_usage(tmp_path, monkeypatch):
    final = reply({"thought": "seen", "tool_calls": [], "final_answer": "Image received."})
    lines = json.dumps({"type": "system", "subtype": "init"}) + "\n" + json.dumps(final)
    binary, log = fake_claude(tmp_path, [lines], monkeypatch)
    provider = ClaudeCodeProvider(ModelConfig(provider="claude-code", model="haiku"), binary=str(binary))
    history = History("system", "Read this image", attachments=[{"media_type": "image/png", "data": "YWJj"}])
    response = provider.complete(history, build_tools(HarnessConfig()), 100)
    call = json.loads(log.read_text().splitlines()[0])
    assert "--input-format" in call["argv"] and "--verbose" in call["argv"]
    message = json.loads(call["stdin"])["message"]
    assert message["content"][-1]["source"] == {"type": "base64", "media_type": "image/png", "data": "YWJj"}
    assert response.message.text == "Image received."
    assert response.usage.output_tokens == 50


def test_event_cursor_waits_for_complete_lines_and_large_events(tmp_path, monkeypatch):
    studio = Studio(tmp_path / "projects")
    state = studio.create({"workspace": str(tmp_path)})
    monkeypatch.setattr(studio, "start", lambda sid: None)
    body = request()
    studio.submit(state["id"], body)
    file = studio.event_file(state["id"], body["request_id"])
    file.parent.mkdir(parents=True)
    file.write_text('{"id":"one"}\n{"id":"two"')
    first = studio.events(state["id"], body["request_id"])
    assert first["events"] == [{"id": "one"}]
    with file.open("a") as stream:
        stream.write('}\n' + json.dumps({"id": "large", "text": "x" * 1_100_000}) + "\n")
    second = studio.events(state["id"], body["request_id"], first["offset"])
    assert second["events"] == [{"id": "two"}] and second["more"]
    third = studio.events(state["id"], body["request_id"], second["offset"])
    assert third["events"][0]["id"] == "large" and not third["more"]


def test_watch_deduplicates_identities_but_preserves_real_repeated_calls(tmp_path):
    run = data._Run(tmp_path, tmp_path)
    event = {"id": "a:1", "type": "model_call", "turn": 1, "cost_usd": 1, "tool_calls": ["bash", "bash"]}
    run._event(event)
    run._event(event)
    assert run.cost == 1
    for index in range(2):
        run._event({"id": f"a:{index + 2}", "type": "tool_start", "name": "bash", "turn": 1,
                    "call_id": str(index), "index": index, "arguments": {"command": "pytest -q"}})
    assert len(run.view()["active_calls"]) == 2
    assert run.view()["doing"]["place"] == "bench"
    run._event({"id": "a:4", "type": "tool_result", "name": "bash", "call_id": "0", "turn": 1,
                "index": 0, "seconds": 1})
    assert [c["call_id"] for c in run.view()["active_calls"]] == ["1"]
    run._event({"id": "a:5", "type": "tool_result", "name": "bash", "call_id": "1", "turn": 1,
                "index": 1, "seconds": 1})
    assert run.tools == 2 and run.view()["doing"]["state"] == "thinking"


@pytest.mark.parametrize("value", ["https://example.com:3000", "file:///tmp/foo", "http://localhost", "http://name@localhost:3000"])
def test_preview_only_accepts_explicit_local_address(value):
    with pytest.raises(ValueError):
        local_url(value)


def test_preview_accepts_local_ipv4_ipv6():
    for url in ("http://localhost:3000/", "http://127.0.0.1:8080", "http://[::1]:8080/path"):
        assert local_url(url) == url


def test_http_workspace_requires_local_origin_and_token(tmp_path):
    import urllib.error
    import urllib.request

    from lintel_harness.watch.server import serve

    server = serve(tmp_path / "projects", port=0)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        with urllib.request.urlopen(base + "/api/workspace") as response:
            token = json.load(response)["token"]
        body = json.dumps({"workspace": str(tmp_path)}).encode()
        for headers in ({}, {"X-Watch-Token": token, "Origin": "http://other.invalid"}):
            req = urllib.request.Request(base + "/api/workspace", data=body, headers=headers)
            with pytest.raises(urllib.error.HTTPError) as error:
                urllib.request.urlopen(req)
            assert error.value.code == 403
        req = urllib.request.Request(base + "/api/workspace", data=body, headers={"X-Watch-Token": token})
        with urllib.request.urlopen(req) as response:
            state = json.load(response)
        assert state["workspace"] == str(tmp_path)
        with urllib.request.urlopen(base + "/workspace") as response:
            assert "frame-src" in response.headers["Content-Security-Policy"]
            assert b"app.js" in response.read()
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


def test_restarted_server_will_not_launch_alongside_detached_process(tmp_path, monkeypatch):
    import os

    studio = Studio(tmp_path / "projects")
    state = studio.create({"workspace": str(tmp_path)})
    state.update(status="running", pid=os.getpid())
    studio.save(state)
    restarted = Studio(tmp_path / "projects")
    assert restarted.session(state["id"])["status"] == "detached"
    with pytest.raises(ValueError, match="earlier server"):
        restarted.submit(state["id"], request())
    assert restarted.session(state["id"])["messages"] == []


def test_raw_project_log_cursor_restarts_when_log_is_replaced(tmp_path):
    from test_watch import PLANES, Demo

    Demo(tmp_path).build()
    project = data.project(tmp_path, PLANES)
    run = project["stones"][0]["runs"][0]
    first = data.raw_events(tmp_path, PLANES, run["stage"], run["name"])
    assert first["events"]
    file = tmp_path / PLANES / run["stage"] / run["name"] / "events.jsonl"
    new = file.with_suffix(".new")
    new.write_text('{"type":"run_start","id":"replacement:1"}\n')
    new.replace(file)
    again = data.raw_events(tmp_path, PLANES, run["stage"], run["name"], first["offset"], first["generation"])
    assert again["reset"]
    assert again["events"] == [{"type": "run_start", "id": "replacement:1"}]
    assert data.event_fd(tmp_path, PLANES, "..", "outside") is None


def test_task_guidance_is_selected_explicitly_and_once():
    from lintel_harness.skills import instructions

    assert instructions([]) == ""
    assert instructions(["debugging", "debugging"]).count("Task skill:") == 1
    with pytest.raises(ValueError, match="unknown skills"):
        instructions(["missing"])


def test_tool_starts_correct_station_without_starting_queued_calls(tmp_path):
    run = data._Run(tmp_path, tmp_path)
    run._event({"type": "run_start", "tool_events": True})
    run._event({"type": "model_call", "turn": 1, "tool_calls": ["bash", "bash"]})
    assert run.view()["totals"]["places"] == {}
    rev = run.rev
    run._event({"type": "tool_start", "name": "bash", "index": 1, "call_id": "test",
                "turn": 1, "arguments": {"command": "pytest -q"}})
    view = run.view(after=2, rev=rev)
    assert view["totals"]["places"] == {"bench": 1}
    assert view["turns"][0]["calls"][1]["brief"] == "pytest -q"
    rev = run.rev
    run._event({"type": "tool_result", "name": "bash", "call_id": "test", "seconds": 2})
    view = run.view(after=2, rev=rev)
    first, second = view["turns"][0]["calls"]
    assert "seconds" not in first and second["seconds"] == 2
    assert not view["active_calls"]


def test_workspace_passes_selected_effort_to_cli(tmp_path):
    studio = Studio(tmp_path / "projects")
    state = studio.create({"workspace": str(tmp_path)})
    options = studio.options({"effort": "medium"})
    args, _ = studio.command(state, {"id": uuid.uuid4().hex, "options": options,
                                     "text": "test", "attachments": []})
    assert args[args.index("--effort") + 1] == "medium"
    assert studio.options({})["effort"] == "high"
    with pytest.raises(ValueError, match="effort"):
        studio.options({"effort": "--invalid"})


def test_workspace_rename_pin_and_delete(tmp_path):
    studio = Studio(tmp_path / "projects")
    state = studio.create({"workspace": str(tmp_path)})
    sid = state["id"]
    try:
        before = studio.session(sid)["updated"]
        renamed = studio.update(sid, {"title": "  Fix   the login  ", "pinned": True})
        assert renamed["title"] == "Fix the login"
        assert studio.session(sid)["updated"] == before
        listed = next(row for row in studio.listing() if row["id"] == sid)
        assert listed["pinned"] is True and listed["title"] == "Fix the login"
        with pytest.raises(ValueError):
            studio.update(sid, {"title": "   "})
        with pytest.raises(ValueError):
            studio.update(sid, {"pinned": "yes"})
        busy = studio.session(sid)
        busy["status"] = "running"
        studio.save(busy)
        studio.workers.add(sid)
        with pytest.raises(ValueError, match="stop this conversation"):
            studio.remove(sid)
        studio.workers.discard(sid)
        busy["status"] = "completed"
        studio.save(busy)
        assert studio.remove(sid)["deleted"] is True
        assert all(row["id"] != sid for row in studio.listing())
        with pytest.raises(ValueError):
            studio.session(sid)
    finally:
        studio.close()


@pytest.mark.parametrize("shutdown", [False, True])
def test_workspace_pause_preserves_queue_and_resumes_once(tmp_path, monkeypatch, shutdown):
    import sys

    studio = Studio(tmp_path / "projects")
    sid = studio.create({"workspace": str(tmp_path)})["id"]
    start = studio.command
    first, second = request("original task"), request("queued task")
    ready = tmp_path / "ready"

    def command(state, message):
        args, run = start(state, message)
        if message["id"] == first["request_id"]:
            args = [sys.executable, "-c", "import time, signal; "
                    "signal.signal(signal.SIGINT, signal.default_int_handler); "
                    "open('ready','w').close(); time.sleep(60)"]
        return args, run

    monkeypatch.setattr(studio, "command", command)
    try:
        studio.submit(sid, first)
        for _ in range(100):
            if ready.exists():
                break
            time.sleep(0.05)
        assert ready.exists()
        studio.submit(sid, second)
        with pytest.raises(ValueError, match="no longer active"):
            studio.pause(sid, {"run": second["request_id"]})
        body = {"run": first["request_id"], "request_id": uuid.uuid4().hex}
        if shutdown:
            studio.close()
        else:
            assert studio.pause(sid, body)["status"] == "pausing"
        paused = wait_for(studio, sid)
        if shutdown:
            studio = Studio(tmp_path / "projects")
        assert paused["status"] == "paused" and paused["queue"] == [second["request_id"]]
        with pytest.raises(ValueError, match="cannot be resumed"):
            studio.resume(sid, {})
        studio.resume(sid, body)
        studio.resume(sid, body)
        finished = wait_for(studio, sid)
        assert finished["status"] == "completed" and not finished["queue"]
        assert [m["run"] for m in finished["messages"] if m["role"] == "assistant"] == [
            body["run"], body["request_id"], second["request_id"]]
        with pytest.raises(ValueError, match="cannot be resumed"):
            studio.resume(sid, {**body, "request_id": uuid.uuid4().hex})
    finally:
        studio.close()


def test_project_resume_preserves_budget_and_handles_docker_offline(tmp_path, monkeypatch):
    from test_project import SOLO

    studio = Studio(tmp_path / "projects")
    sid = studio.create({"workspace": str(tmp_path)})["id"]
    (tmp_path / "plan.toml").write_text('name = "Test"\n' + SOLO)
    monkeypatch.setattr(studio, "start", lambda sid: None)
    body = request("original brief", mode="project", plan="plan.toml", budget=3)
    state = studio.submit(sid, body)
    first = state["messages"][0]
    first["options"]["execution"] = "docker"
    first["status"] = "stopped"
    studio.command(state, first)
    state.update(current=first["id"], queue=[], status="stopped")
    studio.save(state)
    path = studio.base / first["project_id"]
    path.mkdir(parents=True)
    (path / "state.json").write_text(json.dumps({"spent_usd": 6, "workspace_run": {
        "id": first["id"], "start_usd": 5, "prepared": True}}))
    resume = {"run": first["id"], "request_id": uuid.uuid4().hex}
    monkeypatch.setattr("lintel_harness.runtime.probe",
                        lambda: {"status": "stopped", "message": "Start Docker Desktop."})
    with pytest.raises(ValueError, match="Start Docker"):
        studio.resume(sid, resume)
    assert studio.session(sid)["messages"] == state["messages"]
    monkeypatch.setattr("lintel_harness.runtime.probe", lambda: {"status": "ready"})
    resumed = studio.resume(sid, resume)
    last = resumed["messages"][-1]
    args, _ = studio.command(resumed, last)
    assert first["project_id"] == last["project_id"]
    assert "--brief-file" not in args and "--docker-image" in args
    assert args[args.index("--max-cost") + 1] == "8"
