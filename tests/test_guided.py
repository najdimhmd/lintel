from __future__ import annotations

import base64
import io
import json
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from lintel_harness import cli, guided
from lintel_harness.plan_cli import change
from lintel_harness.planner import Planner
from lintel_harness.project import compose_prompt, compose_review_prompt, git, load_plan
from lintel_harness.watch.studio import Studio, read_json
from test_workspace import wait_for


@pytest.fixture
def planner(tmp_path, monkeypatch):
    monkeypatch.setenv("LINTEL_PROVIDER", "scripted")
    monkeypatch.setenv("LINTEL_MODEL", "test")
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    config = tmp_path / "identity"
    config.write_text("[user]\n\tname = Test\n\temail = test@example.org\n")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    studio = Studio(tmp_path / "projects")
    yield Planner(studio)
    studio.close()


def complete(p, draft=None, **answers):
    d = draft or p.request({"action": "new"})
    while d["next"]:
        q = next(q for q in d["questions"] if q["key"] == d["next"])
        value = answers.get(d["next"], q["default"] or "input-" + q["key"])
        if d["next"] == "folder" and "folder" not in answers:
            value = str(p.root.parent / "test app")
        d = change(p, d, "answer", key=d["next"], value=value)
    return d


def start(p, d):
    return change(p, d, "start", engine=d["engine"], allow_build=True)


def test_plan_revisions_preserve_edges_and_digest(planner, tmp_path):
    import hashlib

    d = complete(planner)
    first, second = [m["id"] for m in d["stages"][:2]]
    d = change(planner, d, "revise", op="split", stage=first, value="Add tests")
    assert d["stages"][2]["after"] == [first+"-2"]
    with pytest.raises(ValueError, match="cycle"):
        change(planner, d, "revise", op="after", stage=first, value=[second])
    d = change(planner, d, "revise", op="merge", stage=first)
    assert d["stages"][1]["after"] == [first]
    d = change(planner, d, "revise", op="lock", stage=first)
    d = change(planner, d, "revise", op="regenerate")
    assert "Add tests" in d["plan"]["milestones"][0]["task"]
    d = change(planner, d, "revise", op="optional", stage=second)
    assert second in d["excluded"] and len(d["plan"]["milestones"]) == 1
    d = change(planner, d, "revise", op="approve")
    assert hashlib.sha256(d["export"].encode()).hexdigest() == d["digest"]
    path = tmp_path / "reviewed.json"
    path.write_text(d["export"])
    assert load_plan(path).milestones[0].id == first


@pytest.mark.parametrize("kind", guided.TYPES)
@pytest.mark.parametrize("mode", guided.MODES)
def test_answers_reach_both_prompts_and_real_plan(planner, kind, mode, tmp_path):
    d = complete(planner, kind=kind, mode=mode, idea="Real examples in العربية", level="Premium",
                 budget="12.50")
    path = tmp_path / "preview.json"
    path.write_text(json.dumps(d["plan"]))
    plan = load_plan(path)
    assert plan.kind == guided.TYPES[kind][0]
    assert not Path(d["answers"]["folder"]).exists()
    assert "12.50" in d["policy"]
    assert all(m.retries == 2 and m.criteria and m.review for m in plan.milestones)
    assert plan.final == [guided.CHECKS[d["answers"]["stack"]][1].strip()]
    prompts = [compose_prompt(plan, plan.milestones[0], 0, {"milestones": {}}, None),
               compose_review_prompt(plan, plan.milestones[0], 0, "abcdef", "diff")]
    for key, value in d["answers"].items():
        if key not in {"folder", "budget", "level"}:
            assert all(value in prompt for prompt in prompts), key
    assert ("style" in d["answers"]) == (plan.kind in {"app", "dashboard", "site", "store"} and mode != "Quick")


def test_suggest_edit_and_resume(planner, monkeypatch):
    d = complete(planner, kind="Website", flow="old action", style="old style")
    seen = []
    def respond(history, tools, size):
        seen.append((history.task, tools))
        return SimpleNamespace(usage=None, model="test", message=SimpleNamespace(text=json.dumps({
            "question": "What is shown after booking?", "choices": ["Receipt", "Message"]})))

    monkeypatch.setattr("lintel_harness.providers.make_provider", lambda mc: SimpleNamespace(complete=respond, cost=lambda usage, model: 0.03))
    follow = change(planner, d, "suggest")
    assert len(seen) == 1 and "old action" in seen[0][0] and seen[0][1] == []
    assert d["answers"]["folder"] not in seen[0][0]
    assert "plan" not in follow and "$0.0300" in follow["planning"]
    updated = complete(planner, follow, follow="A calendar link")
    assert "A calendar link" in updated["plan"]["goal"]
    with pytest.raises(ValueError, match="changed"):
        start(planner, d)
    edited = change(planner, updated, "answer", key="kind", value="API")
    assert not edited.get("plan")
    new = complete(planner, edited, flow="Return the saved reservation")
    assert "calendar link" not in str(new["plan"]) and "old" not in new["plan"]["goal"]
    assert "Return the saved reservation" in new["plan"]["goal"]
    assert Planner(planner.studio).request({"action": "get", "id": d["id"]}) == new


def test_start_prepares_git_and_uses_the_reviewed_settings(planner, monkeypatch):
    d = complete(planner, level="Premium", budget="9.75", stack="Python · pytest")
    d = change(planner, d, "files", files=[dict(name="example.txt", data=base64.b64encode(b"sample").decode())])
    monkeypatch.setattr(planner.studio, "start", lambda sid: None)
    launched = start(planner, d)
    ws = Path(d["answers"]["folder"])
    assert git(ws, "branch", "--show-current").stdout.strip() == d["branch"]
    assert git(ws, "status", "--porcelain").stdout == ""
    session = planner.studio.session(launched["session"])
    args, _ = planner.studio.command(session, session["messages"][0])
    path = Path(session["messages"][0]["options"]["plan"])
    assert not path.is_relative_to(ws) and read_json(path) == d["plan"]
    assert args[args.index("--review-rounds") + 1] == "3"
    assert args[args.index("--max-cost") + 1] == "9.75" and "--session-max-cost" not in args
    assert Path(args[args.index("--attachment") + 1]).read_bytes() == b"sample"
    with pytest.raises(ValueError, match="changed"):
        start(planner, d)
    with pytest.raises(ValueError, match="read-only"):
        change(planner, launched, "answer", key="idea", value="wrong")


def test_real_worker_gets_plan_and_fails_an_empty_suite(planner):
    d = complete(planner, mode="Quick", kind="API", level="Economy")
    result = start(planner, d)
    session = wait_for(planner.studio, result["session"])
    user = session["messages"][0]
    record = read_json(planner.studio.base / user["project_id"] / "state.json")
    assert "first" in record.get("milestones", {}), planner.studio.console(session["id"], user["id"])
    assert session["status"] != "completed"
    assert record["milestones"]["first"]["status"] != "passed"


def test_dirty_repo_and_exploration_cannot_start(planner, tmp_path):
    ws = tmp_path / "target"
    ws.mkdir()
    git(ws, "init", "-b", "main")
    git(ws, "commit", "--allow-empty", "-m", "initial")
    file = ws / "work.txt"
    file.write_text("keep")
    d = complete(planner, folder=str(ws), path=guided.PATHS[1], kind="API")
    assert "Uncommitted" in d["folder_issue"]
    file.unlink()
    assert "folder_issue" not in planner.request({"action": "get", "id": d["id"]})
    file.write_text("keep")
    with pytest.raises(ValueError, match="Uncommitted"):
        start(planner, d)
    assert git(ws, "branch", "--show-current").stdout.strip() == "main"
    assert file.read_text() == "keep"
    d = complete(planner, path=guided.PATHS[2])
    with pytest.raises(ValueError, match="Complete"):
        start(planner, d)
    assert not Path(d["answers"]["folder"]).exists()


@pytest.mark.parametrize("bad", ["nan", "0", "1e309", "-2", "50;exit", None])
def test_reject_bad_budget(planner, bad):
    d = complete(planner)
    with pytest.raises(ValueError):
        change(planner, d, "answer", key="budget", value=bad)
    assert planner.request(dict(action="get", id=d["id"])) == d


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
def test_node_check_needs_passing_tests(tmp_path):
    command = guided.CHECKS["Node · built-in tests"][1]
    def status():
        return subprocess.run(command, cwd=tmp_path, shell=True).returncode
    assert status() != 0
    test = tmp_path / "thing.test.js"
    test.write_text("require('node:test')('works', () => {})")
    assert status() == 0
    test.write_text(test.read_text() + "\nrequire('node:test')('fails', () => {throw Error()})")
    assert status() != 0


def test_cli_to_workspace(tmp_path, monkeypatch, planner, capsys):
    monkeypatch.setattr("lintel_harness.watch.data.root", lambda: planner.studio.base)
    monkeypatch.setattr(sys, "stdin", io.StringIO("\n1\nBooking website\n\n\n3\nBook a table\n\n\n\n\n"))
    assert cli.main(["plan"]) == 0
    d = planner.request({"action": "get", "id": planner.listing()[0]["id"]})
    assert d["answers"]["flow"] == "Book a table" and d["answers"]["mode"] == "Quick"
    assert d["plan"]["goal"] in capsys.readouterr().out
    assert not Path(d["answers"]["folder"]).exists()


@pytest.mark.skipif(not shutil.which("node"), reason="needs node")
def test_build_through_studio_reviewer_and_final_gate(planner, tmp_path, monkeypatch):
    import os

    from test_claude_code import fake_claude, reply

    def run(name, **args):
        return reply({"thought": "test", "tool_calls": [{"name": name, "arguments": args}]})

    def finish(text):
        return reply({"thought": "finished", "tool_calls": [], "final_answer": text})

    command = "node --test"
    review = finish(json.dumps({"blocking": [], "later": [], "criteria": {
        "1": {"command": command, "observed": "The tests passed."}}}))
    replies = []
    for name, expr in [("valid", "1 + 2 === 3"), ("invalid", "Number.isNaN(Number('x'))")]:
        replies += [run("write_file", path=f"{name}.test.js",
                        content=f"require('node:test')('{name}', () => require('node:assert')({expr}))\n"),
                    finish("Tested the behavior."), run("bash", command=command), review]
    replies += [run("write_file", path="feedback.test.js",
                    content="require('node:test')('feedback', () => {})\n"),
                finish("Implemented the requested changes."), run("bash", command=command), review]
    binary, log = fake_claude(tmp_path, replies, monkeypatch)
    monkeypatch.setenv("PATH", str(binary.parent) + os.pathsep + os.environ["PATH"])
    monkeypatch.setenv("LINTEL_PROVIDER", "claude-code")
    monkeypatch.setenv("LINTEL_MODEL", "haiku")
    d = complete(planner, mode="Quick", kind="Automation", idea="Check numeric inputs",
                 flow="Sum numbers", stack="Node · built-in tests")
    d = change(planner, d, "files", files=[dict(name="contract.txt", data="SGVsbG8=")])
    result = start(planner, d)
    session = wait_for(planner.studio, result["session"])
    user = session["messages"][0]
    assert session["status"] == "completed", planner.studio.console(session["id"], user["id"])
    record = read_json(planner.studio.base / user["project_id"] / "state.json")
    assert all(r["status"] == "passed" for r in record["milestones"].values())
    assert record["final"]["passed"] and record["final"]["commands"] == d["plan"]["final"]
    assert "Hello" in log.read_text() and "Sum numbers" in log.read_text()
    assert git(Path(d["answers"]["folder"]), "rev-list", "--count", "HEAD").stdout.strip() == "3"
    assert not planner.request({"action": "get", "id": d["id"]})["can_resume"]
    assert session["messages"][-1]["delivery"]["command"]
    body = {"request_id": "a"*32, "run": user["id"], "prompt": "Check zero as well"}
    sid = session["id"]
    planner.studio.feedback(sid, body)
    planner.studio.feedback(sid, body)
    session = wait_for(planner.studio, sid)
    assert session["status"] == "completed", planner.studio.console(sid, body["request_id"])
    assert session["messages"][-1]["delivery"] and len(session["messages"]) == 4
    assert "Check zero as well" in log.read_text()
    record = read_json(planner.studio.base / user["project_id"] / "state.json")
    assert record["milestones"]["feedback-1"]["status"] == "passed"
    assert record["final"]["passed"] and len(record["milestones"]) == 3
    with pytest.raises(ValueError, match="latest"):
        planner.studio.feedback(sid, {**body, "request_id": "b"*32})


def test_fast_defaults_keep_custom_answers(planner):
    d = complete(planner, mode="Quick", idea="My website", budget="31", flow="Custom booking")
    changed = change(planner, d, "answer", key="mode", value="Guided")
    defaults = change(planner, changed, "defaults")
    assert defaults["next"] is None and "Custom booking" in defaults["plan"]["goal"]
    assert defaults["answers"]["budget"] == "31"
    assert "scope" in defaults["answers"] and defaults["answers"]["scope"] == ""


def test_switching_modes_discloses_removed_answers(planner):
    d = complete(planner, mode="Advanced", kind="Store", limits="Only local orders")
    new = change(planner, d, "answer", key="mode", value="Quick")
    assert "Only local orders" in new["removed"]["limits"]
    assert "Only local orders" not in new["plan"]["goal"]


def test_authorization_and_stopped_budget(planner, monkeypatch):
    d = complete(planner, kind="API", budget="3.00")
    with pytest.raises(ValueError, match="Confirm permission"):
        change(planner, d, "start", engine=d["engine"])
    assert not Path(d["answers"]["folder"]).exists()
    monkeypatch.setattr(planner.studio, "start", lambda sid: None)
    started = start(planner, d)
    state = planner.studio.session(started["session"])
    state.update(status="over budget", queue=[])
    planner.studio.save(state)
    more = change(planner, started, "budget", value="6.00")
    assert more["plan"] == d["plan"]
    assert start(planner, more)["session"] == started["session"]
    fresh = planner.studio.session(started["session"])
    args, _ = planner.studio.command(fresh, fresh["messages"][-1])
    assert args[args.index("--max-cost") + 1] == "6.0"
    assert args[args.index("--approval") + 1] == "auto"
    assert "--brief-file" not in args


def test_existing_repo_on_main_gets_its_own_branch(planner, tmp_path, monkeypatch):
    ws = tmp_path / "existing"
    ws.mkdir()
    git(ws, "init", "-b", "main")
    (ws / "pyproject.toml").write_text("")
    git(ws, "add", "pyproject.toml")
    git(ws, "commit", "-m", "initial")
    d = complete(planner, path=guided.PATHS[1], folder=str(ws))
    assert d["answers"]["stack"] == "Python · pytest"
    monkeypatch.setattr(planner.studio, "start", lambda sid: None)
    start(planner, d)
    assert git(ws, "branch", "--show-current").stdout.strip() == d["branch"]
    assert git(ws, "diff", "main").stdout == ""


def test_unpriced_model_needs_a_deliberate_choice(planner, monkeypatch):
    monkeypatch.setenv("LINTEL_PROVIDER", "local")
    monkeypatch.setenv("LINTEL_BASE_URL", "http://127.0.0.1:8100/v1")
    d = planner.request({"action": "new"})
    assert not d["engine"]["priced"]
    field = next(q for q in d["questions"] if q["key"] == "budget")
    assert not field["default"] and field["choices"] == ["No limit"]
    with pytest.raises(ValueError):
        guided.validate(field, "15")
    assert guided.validate(field, "No limit") == "No limit"


def test_unknown_or_missing_input_never_launches(planner):
    d = planner.request({"action": "new"})
    with pytest.raises(ValueError, match="Complete"):
        start(planner, d)
    with pytest.raises(ValueError, match="question"):
        change(planner, d, "answer", key="unknown", value="x")
    with pytest.raises(ValueError, match="Choose a saved project"):
        planner.request({"action": "get", "id": "../oops"})


def test_docker_preflight_and_image_approval(planner, tmp_path, monkeypatch):
    import os
    import time

    from lintel_harness.watch import data

    monkeypatch.delenv("LINTEL_EXECUTION")
    monkeypatch.delenv("LINTEL_ACCESS")
    d = complete(planner, stack="Go")
    assert d["engine"]["execution"] == "docker" and d["engine"]["approval"] == "interactive"
    monkeypatch.setattr("lintel_harness.runtime.shutil.which", lambda cmd: None if cmd == "docker" else cmd)
    with pytest.raises(ValueError, match="Install Docker"):
        start(planner, d)
    assert not Path(d["answers"]["folder"]).exists()
    script = tmp_path / "docker"
    script.write_text("#!/bin/sh\ncase $1 in\ninfo) echo 27.0 ;;\nimage|ps) exit 0 ;;\n"
                      "*) echo unexpected; exit 2 ;;\nesac\n")
    script.chmod(0o700)
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ["PATH"])
    monkeypatch.setattr("lintel_harness.runtime.shutil.which", lambda cmd: None if cmd == "go" else cmd)
    sid = start(planner, d)["session"]
    studio = planner.studio
    try:
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            state = studio.session(sid)
            msg = state["messages"][0]
            pid = msg.get("project_id")
            project = data.project(studio.base, pid) if pid else {}
            if (project or {}).get("asking") or sid not in studio.workers:
                break
            time.sleep(0.05)
        assert project and project.get("asking"), studio.console(sid, msg["id"])
        question = project["asking"]
        assert "docker pull golang:" in question["text"]
        assert data.answer(studio.base, pid, question["id"], False)
        state = wait_for(studio, sid)
        assert "Download declined" in state["messages"][-1]["text"]
        saved = read_json(studio.base / pid / "state.json")
        assert saved["execution"] == "docker" and not saved["cost_unknown"]
        assert all(not m.get("running") for m in saved["milestones"].values())
    finally:
        if sid in studio.workers:
            studio.cancel(sid)


def test_multiple_types_reach_the_build_and_review(planner, tmp_path):
    from lintel_harness.project import has_screens, kind_packs, load_rules, wants_kit

    kinds = ["API", "Web app", "Mobile app", "Automation", "Internal tool"]
    d = complete(planner, kind=kinds, flow="Schedule a delivery", style="High contrast")
    assert d["answers"]["stack"] == "Python · pytest"
    assert d["answers"]["kind"] == ", ".join(kinds)
    assert planner.request({"action": "get", "id": d["id"]}) == d
    path = tmp_path / "preview.json"
    path.write_text(json.dumps(d["plan"]))
    plan = load_plan(path)
    assert has_screens(plan) and wants_kit(plan) and plan.design == "High contrast"
    packs = kind_packs(plan) + plan.rules_files
    assert len(packs) == len(set(packs))
    assert set(packs) == {"pack:" + p for p in ("api", "app", "ui", "cli", "going-live", "screens")}
    assert len(load_rules(tmp_path, packs, repo=False)) == len(packs)
    integration = next(m for m in plan.milestones if m.id == "integrate")
    assert list(integration.criteria) == [guided.TYPE_CHECKS[k] for k in kinds]
    for prompt in (compose_prompt(plan, integration, 0, {"milestones": {}}, None),
                   compose_review_prompt(plan, integration, 0, "abcdef", "diff")):
        assert all(k in prompt and guided.TYPE_CHECKS[k] in prompt for k in kinds)
    edited = change(planner, d, "answer", key="kind", value=["API", "Automation"])
    assert "style" not in edited["answers"]
    assert edited["answers"]["flow"] == "Schedule a delivery"
    assert edited["answers"]["stack"] == d["answers"]["stack"]


def test_project_type_input(planner):
    d = complete(planner, kind="API")
    q = next(q for q in d["questions"] if q["key"] == "kind")
    assert q["multiple"] and guided.validate(q, ["API", "API"]) == "API"
    for bad in ([], None, ["API", 3], ["fake"], "API, ", "API, Unknown"):
        with pytest.raises(ValueError):
            change(planner, d, "answer", key="kind", value=bad)
    assert planner.request({"action": "get", "id": d["id"]}) == d


def test_terminal_selects_two_types(monkeypatch, planner):
    monkeypatch.setattr("lintel_harness.watch.data.root", lambda: planner.studio.base)
    monkeypatch.setattr(sys, "stdin", io.StringIO("\n1\nBooking website\n6\n\n\n:save\n"))
    cli.main(["plan"])
    d = planner.request({"action": "get", "id": planner.listing()[0]["id"]})
    assert d["answers"]["kind"] == "Website, API"

def test_rewording_keeps_answers_and_removing_a_type_drops_its_example(planner):
    d = complete(planner, kind=["API", "Website"], flow=guided.TYPES["Website"][2])
    updated = change(planner, d, "answer", key="idea", value="A revised booking service")
    assert updated["answers"] == {**d["answers"], "idea": "A revised booking service"}
    revised = change(planner, updated, "answer", key="kind", value="API")
    assert revised["next"] == "flow"
    assert d["answers"]["flow"] in revised["removed"]["flow"]


def test_execution_change_is_scoped_to_the_draft_and_revision(planner):
    d = complete(planner)
    updated = change(planner, d, "execution", value="docker")
    with pytest.raises(ValueError, match="changed"):
        change(planner, d, "execution", value="local")
    with pytest.raises(ValueError, match="Docker or Local"):
        change(planner, updated, "execution", value="other")
    revised = change(planner, updated, "answer", key="budget", value="15")
    assert planner.request({"action": "get", "id": revised["id"]})["execution"] == "docker"
    assert "execution" not in planner.request({"action": "new"})


def test_guided_resume_after_chat_needs_extra_review_and_keeps_branch(planner, monkeypatch):
    studio = planner.studio
    monkeypatch.setattr(studio, "start", lambda sid: None)
    d = complete(planner, mode="Quick", kind="Automation", idea="Check numeric inputs",
                 flow="Sum numbers", stack="Python · pytest")
    sid = start(planner, d)["session"]
    state = studio.session(sid)
    first = state["messages"][0]
    first["status"] = "paused"
    studio.command(state, first)
    state.update(status="completed", current="d" * 32, queue=[])
    state["messages"].append({"role": "user", "status": "completed", "id": state["current"]})
    studio.save(state)
    project = studio.base / first["project_id"]
    project.mkdir(parents=True)
    limit = first["options"]["review_rounds"]
    (project / "state.json").write_text(json.dumps({"milestones": {
        "first": {"pending_review": "tree", "review_rounds": limit}}}))
    control = studio.project_control(first["project_id"])
    assert control == studio.listing()[0]["control"] and control["review"]
    assert control["action"] == "resume"
    body = {"request_id": "b" * 32, "run": first["id"]}
    with pytest.raises(ValueError, match="additional independent review"):
        studio.resume(sid, body)
    body["extra_review"] = True
    ws = Path(state["workspace"])
    git(ws, "switch", "-c", "elsewhere")
    with pytest.raises(ValueError, match="Switch back"):
        studio.resume(sid, body)
    git(ws, "switch", d["branch"])
    last = studio.resume(sid, body)["messages"][-1]
    assert last["guided"] and last["options"]["review_rounds"] == limit + 1
    assert last["options"]["budget"] == first["options"]["budget"]


def test_pause_real_project_at_docker_prompt(planner, tmp_path, monkeypatch):
    import os
    import signal
    import time

    from lintel_harness.watch import data

    monkeypatch.setenv("LINTEL_EXECUTION", "docker")
    monkeypatch.setenv("LINTEL_ACCESS", "interactive")
    d = complete(planner, stack="Go")
    script = tmp_path / "docker"
    script.write_text("#!/bin/sh\ncase $1 in\ninfo) echo 27.0 ;;\nimage|ps) exit 0 ;;\n"
                      "*) echo unexpected; exit 2 ;;\nesac\n")
    script.chmod(0o700)
    monkeypatch.setenv("PATH", str(tmp_path) + os.pathsep + os.environ["PATH"])
    studio = planner.studio
    old = signal.signal(signal.SIGINT, signal.SIG_IGN)
    try:
        sid = start(planner, d)["session"]
        for _ in range(200):
            state = studio.session(sid)
            pid = state["messages"][0].get("project_id")
            if pid and (data.project(studio.base, pid) or {}).get("asking"):
                break
            time.sleep(0.05)
        else:
            pytest.fail("No Docker approval appeared")
        control = studio.project_control(pid)
        assert control["action"] == "pause"
        studio.pause(sid, control)
        paused = wait_for(studio, sid)
        assert paused["status"] == "paused"
        assert studio.project_control(pid)["action"] == "resume"
        assert not data.project(studio.base, pid).get("asking")
    finally:
        signal.signal(signal.SIGINT, old)
