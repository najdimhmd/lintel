import json
import time
import uuid
import pytest
from lintel_harness.watch.studio import Studio
from test_guided import planner, complete, start, change  # noqa: F401
from test_project import git
from test_workspace import request, wait_for


@pytest.fixture(autouse=True)
def isolated(tmp_path, monkeypatch):
    monkeypatch.setenv("LINTEL_EXECUTION", "local")
    monkeypatch.setenv("LINTEL_ACCESS", "full")
    monkeypatch.setenv("LINTEL_ENV_FILE", str(tmp_path / "no-env"))
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "state"))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", "/dev/null")


def test_dependent_follows_resumed_prerequisite(tmp_path, monkeypatch):
    import sys

    studio = Studio(tmp_path / "projects")
    sid = studio.create({"workspace": str(tmp_path)})["id"]
    start = studio.command
    first, second = request("original task"), request("queued task")
    ready = tmp_path / "ready"

    def command(state, message):
        args, run = start(state, message)
        if message["id"] == first["request_id"]:
            args = [
                sys.executable,
                "-c",
                "import time, signal; "
                "signal.signal(signal.SIGINT, signal.default_int_handler); "
                "open('ready','w').close(); time.sleep(60)",
            ]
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
        studio.manage_queue(
            sid, dict(run=second["request_id"], action="requires", value=first["request_id"])
        )
        with pytest.raises(ValueError, match="no longer active"):
            studio.pause(sid, {"run": second["request_id"]})
        body = {"run": first["request_id"], "request_id": uuid.uuid4().hex}
        assert studio.pause(sid, body)["status"] == "pausing"
        paused = wait_for(studio, sid)
        assert paused["status"] == "paused" and paused["queue"] == [second["request_id"]]
        with pytest.raises(ValueError, match="cannot be resumed"):
            studio.resume(sid, {})
        studio.resume(sid, body)
        studio.resume(sid, body)
        finished = wait_for(studio, sid)
        assert finished["status"] == "completed" and not finished["queue"]
    finally:
        studio.close()


def test_retry_keeps_resume_ceiling_and_prepared_brief(tmp_path, monkeypatch):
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
    (path / "state.json").write_text(
        json.dumps(
            {"spent_usd": 6, "workspace_run": {"id": first["id"], "start_usd": 5, "prepared": True}}
        )
    )
    resume = {"run": first["id"], "request_id": uuid.uuid4().hex}
    monkeypatch.setattr(
        "lintel_harness.runtime.probe", lambda: {"status": "stopped", "message": "Start Docker Desktop."}
    )
    with pytest.raises(ValueError, match="Start Docker"):
        studio.resume(sid, resume)
    assert studio.session(sid)["messages"] == state["messages"]
    monkeypatch.setattr("lintel_harness.runtime.probe", lambda: {"status": "ready"})
    resumed = studio.resume(sid, resume)
    last = resumed["messages"][-1]
    args, _ = studio.command(resumed, last)
    assert first["project_id"] == last["project_id"]
    assert "--brief-file" not in args and "--docker-image" in args
    last["status"] = "failed"
    resumed.update(status="failed", queue=[], current=last["id"])
    studio.save(resumed)
    retried = studio.manage_queue(sid, dict(action="retry", run=last["id"]))
    retryargs, _ = studio.command(retried, retried["messages"][-1])
    flags = {
        k: retryargs[retryargs.index(k) + 1]
        for k in ("--max-cost", "--session-max-cost", "--brief-file")
        if k in retryargs
    }
    assert set(flags) == {"--max-cost"} and float(flags["--max-cost"]) == 8


def test_held_docker_does_not_block_local(tmp_path, monkeypatch):
    from lintel_harness.watch import queueing

    studio = Studio(tmp_path / "projects")
    sid = studio.create({"workspace": str(tmp_path)})["id"]
    monkeypatch.setattr(studio, "start", lambda sid: None)
    monkeypatch.setattr("lintel_harness.runtime.probe", lambda: dict(status="ready"))
    one, two = request(execution="docker"), request(execution="local")
    studio.submit(sid, one)
    state = studio.submit(sid, two)
    state = studio.manage_queue(sid, dict(run=one["request_id"], action="hold"))
    state.update(status="waiting")
    studio.save(state)
    monkeypatch.setattr(
        "lintel_harness.runtime.probe", lambda: dict(status="stopped", message="Docker offline.")
    )
    assert queueing.dispatch(state) == two["request_id"]
    studio.resume(sid, {})


def test_delivery_cost_matches_ledger(tmp_path, monkeypatch):
    import sys
    from lintel_harness.watch.spend import ledger
    from lintel_harness.parallel import _home
    from lintel_harness.delivery_ops import report

    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    studio = Studio(tmp_path / "projects")
    sid = studio.create({"workspace": str(tmp_path)})["id"]
    folder = _home() / "deliveries/ship-qa"
    folder.mkdir(parents=True)
    state = dict(
        root=str(tmp_path),
        head="demo",
        base="demo",
        merged=["one"],
        built={"one": "demo"},
        verified_waves=1,
        finished=True,
    )
    for key, data_ in {
        "routes": [{"cost": 2.50}],
        "plan": [dict(id="one", task="test", complexity="simple", depends=[])],
        "progress": state,
    }.items():
        (folder / f"{key}.json").write_text(json.dumps(data_))
    monkeypatch.setattr(
        studio,
        "command",
        lambda s, m: ([sys.executable, "-c", f"print('Delivery: {folder}')"], folder),
    )
    studio.submit(sid, request(budget=5), shipping=dict(check="true", economy=""))
    done = wait_for(studio, sid)
    assert done["status"] == "completed" and done["delivery_id"] == folder.name
    assert (
        sum(r["cost"] or 0 for r in ledger(studio, sid)["rows"])
        == report(folder, state)["cost_usd"]
    )


def test_retry_respects_reduced_access(tmp_path, monkeypatch):
    from lintel_harness import runtime

    studio = Studio(tmp_path / "projects")
    sid = studio.create({"workspace": str(tmp_path)})["id"]
    monkeypatch.setattr(studio, "start", lambda sid: None)
    state = studio.submit(sid, request(approval="auto"))
    item = state["messages"][0]
    item["status"] = "failed"
    state.update(status="failed", queue=[])
    studio.save(state)
    monkeypatch.setenv("LINTEL_ACCESS", "ask")
    fresh = Studio(tmp_path / "projects")
    retried = fresh.manage_queue(sid, dict(run=item["id"], action="retry"))["messages"][-1]
    assert retried["options"]["approval"] == runtime.approval("local") == "interactive"


@pytest.fixture
def repo(tmp_path):
    app = tmp_path / "app"
    app.mkdir()
    git(app, "init", "-q", "-b", "fix/review")
    git(app, "config", "user.email", "review@example.invalid")
    git(app, "config", "user.name", "Review Fixture")
    (app / "requirements.txt").write_text("")
    (app / "setup.sh").write_text("mkdir deps && echo v1 > deps/installed")
    (app / ".git/info/exclude").write_text("deps/\n")
    git(app, "add", "requirements.txt", "setup.sh")
    git(app, "commit", "-qm", "test: set up local fixture")
    return app


def test_setup_script_invalidates_cache(repo, tmp_path, monkeypatch):
    from lintel_harness.worktree_setup import prepare, recipe, inspect_base

    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    for version in ("v1", "v2"):
        if version == "v2":
            (repo / "deps").rename(tmp_path / "first")
            (repo / "setup.sh").write_text("mkdir deps && echo v2 > deps/installed")
            git(repo, "commit", "-qm", "test: change setup script", "setup.sh")
        info = inspect_base(repo, git(repo, "rev-parse", "HEAD").strip(), 1)
        prepare(
            tmp_path,
            repo,
            [(None, repo, version, None)],
            recipe(dict(artifact="deps", install="sh setup.sh")),
            info,
        )
        assert (repo / "deps/installed").read_text().strip() == version


def test_do_not_resume_running_delivery(repo, tmp_path, monkeypatch):
    import os
    from lintel_harness.shipping import _resume, _signature
    from lintel_harness.project import _git_fingerprint
    from types import SimpleNamespace
    from lintel_harness.delivery_ops import outcome

    base = git(repo, "rev-parse", "HEAD").strip()
    tasks = [dict(id="one", task="test", depends=[], complexity="simple")]
    args = SimpleNamespace(check="true", site=None, preview=None, tolerance=0)
    s = dict(
        built={},
        head=base,
        base=base,
        root=str(repo),
        git_config=_git_fingerprint(repo),
        signature=_signature(tasks, "true", None, None, 0),
        finished=False,
        review_pr=None,
        issue=None,
        verified_waves=0,
        merged=[],
        pid=os.getpid(),
    )
    (tmp_path / "progress.json").write_text(json.dumps(s))
    assert outcome(s) == "running"
    with pytest.raises(ValueError):
        _resume(tmp_path, repo, base, tasks, args)


def test_resume_respects_lower_guided_budget(planner, monkeypatch):  # noqa: F811
    studio = planner.studio
    monkeypatch.setattr(studio, "start", lambda sid: None)
    d = complete(planner, kind="API", budget="50")
    d = start(planner, d)
    sid = d["session"]
    state = studio.session(sid)
    m = state["messages"][0]
    m["status"] = "paused"
    studio.command(state, m)
    state.update(status="paused", current=m["id"], queue=[])
    studio.save(state)
    d = change(planner, d, "budget", value="3")
    resumed = studio.resume(sid, dict(run=m["id"], request_id=uuid.uuid4().hex))
    args, _ = studio.command(resumed, resumed["messages"][-1])
    assert float(args[args.index("--max-cost") + 1]) == float(d["answers"]["budget"])


def test_second_server_read_preserves_active_session(tmp_path, monkeypatch):
    studio = Studio(tmp_path / "projects")
    other = Studio(tmp_path / "projects")
    sid = studio.create({"workspace": str(tmp_path)})["id"]
    monkeypatch.setattr(studio, "start", lambda sid: None)
    state = studio.submit(sid, request())
    studio.workers.add(sid)
    state.update(status="running", current=state["messages"][0]["id"], queue=[])
    state["messages"][0]["status"] = "running"
    studio.save(state)
    other.session(sid)
    assert studio.session(sid)["status"] == "running"


def test_server_closes_during_ship(tmp_path, monkeypatch):
    import sys

    studio = Studio(tmp_path / "projects")
    sid = studio.create({"workspace": str(tmp_path)})["id"]
    monkeypatch.setattr(
        studio,
        "command",
        lambda s, m: ([sys.executable, "-c", "import time; time.sleep(20)"], tmp_path),
    )
    try:
        studio.submit(sid, request(), shipping=dict(check="true", economy=""))
        for _ in range(100):
            if sid in studio.processes:
                break
            time.sleep(0.02)
        assert sid in studio.processes
        queued = studio.submit(sid, request("follow-up"))
        assert len(queued["queue"]) == 1
    finally:
        studio.close()
    result = wait_for(studio, sid)
    assert result["queue"] == queued["queue"]


def test_review_key_changes_on_executable_bit(tmp_path, repo):
    from lintel_harness.watch.changes import inspect

    session = dict(workspace=str(repo), messages=[])
    script = repo / "setup.sh"
    script.write_text("echo edited")
    rows = []
    for mode in (0o644, 0o755):
        script.chmod(mode)
        rows.append(inspect(tmp_path, session, "setup.sh"))
    assert rows[0]["text"] != rows[1]["text"]
    assert rows[0]["review"] != rows[1]["review"]


def test_setup_reaches_integration(tmp_path, repo, monkeypatch):
    from lintel_harness import shipping, worktree_setup
    from types import SimpleNamespace
    import shutil

    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    realgit = shipping.git

    def clone(root, *args, **kwargs):
        if args[:2] == ("worktree", "add"):
            shutil.copytree(root, args[-2])
            return
        return realgit(root, *args, **kwargs)

    monkeypatch.setattr(shipping, "git", clone)
    folder = tmp_path / "ship-probe"
    folder.mkdir()
    obj = shipping.Delivery(
        SimpleNamespace(
            provider="scripted",
            model="test",
            economy_model=None,
            jobs=1,
            check="test -f deps/installed",
        ),
        repo,
        folder,
    )
    base = git(repo, "rev-parse", "HEAD").strip()
    obj.progress = dict(
        base=base, setup=worktree_setup.recipe(dict(artifact="deps", install="sh setup.sh"))
    )

    def build(task, tree, label, model):

        return dict(ok=(tree / "deps/installed").exists(), commit=base)

    monkeypatch.setattr(obj, "build", build)
    obj.run([[dict(id="test", complexity="simple", task="test", depends=[])]], base)
