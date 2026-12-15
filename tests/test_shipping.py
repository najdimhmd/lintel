import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace

import pytest
from PIL import Image

from lintel_harness import shipping_github
from lintel_harness.cli import main
from lintel_harness.shipping import Delivery, route, waves
from lintel_harness.visual import compare
from lintel_harness.watch.studio import Studio
from test_project import git, repo  # noqa: F401


def milestone(name, *deps):
    return dict(id=name, task=f"Write {name}.txt", complexity="simple", depends=list(deps))


def test_waves_and_routing():
    a, b, c = milestone("a"), milestone("b"), milestone("c", "a", "b")
    assert waves([c, a, b]) == [[a, b], [c]]
    for bad in ([a, a], [c], [milestone("a", "b"), milestone("b", "a")]):
        with pytest.raises(ValueError):
            waves(bad)
    assert route("primary", "fast", "simple", []) == "fast"
    assert route("primary", "fast", "complex", []) == "primary"
    failure = dict(model="fast", level="simple", ok=False, cost=0.1)
    assert route("primary", "fast", "simple", [failure]) == "primary"


def test_visual_gate(tmp_path):
    for phase in ("before", "after"):
        folder = tmp_path / phase
        folder.mkdir()
        image = Image.new("RGB", (10, 10), "white")
        if phase == "after":
            image.putpixel((2, 4), (0, 0, 0))
        image.save(folder / "home.png")
    assert not compare(tmp_path, 0)
    assert compare(tmp_path, 0.01)
    assert Image.open(tmp_path / "diff/home.png").getpixel((2, 4)) == (239, 36, 85)
    (tmp_path / "before/home.png").unlink()
    assert not compare(tmp_path, 1)


def test_merge_pins_head_and_requires_green(monkeypatch, tmp_path):
    calls = []
    checks = []

    def gh(root, *args):
        calls.append(args)
        if args[1] == "view":
            return json.dumps(dict(headRefOid="abc", mergeStateStatus="CLEAN",
                                   reviewDecision="APPROVED", isDraft=False))
        return json.dumps(checks)

    monkeypatch.setattr(shipping_github, "github", gh)
    with pytest.raises(ValueError):
        shipping_github.merge_green(tmp_path, 1, "abc")
    checks.append({"bucket": "fail"})
    with pytest.raises(ValueError):
        shipping_github.merge_green(tmp_path, 1, "abc")
    assert all(args[1] != "merge" for args in calls)
    checks[0]["bucket"] = "pass"
    shipping_github.merge_green(tmp_path, 1, "abc")
    assert calls[-1][-2:] == ("--match-head-commit", "abc")


def test_conflict_reapplies_feature_on_clean_integration_tip(tmp_path, repo):  # noqa: F811
    args = SimpleNamespace(provider="local", model="one", economy_model=None,
                           jobs=2, check="grep 'first and second' README.md")
    folder = tmp_path / "ship-test"
    folder.mkdir()
    run = Delivery(args, repo, folder)

    def fake_build(task, tree, label, model):
        path = tree / "README.md"
        if task["id"] == "repair":
            assert path.read_text() == "first\n"
            assert "+second" in task["task"]
            path.write_text("first and second\n")
        else:
            path.write_text(task["id"] + "\n")
        git(tree, "commit", "-am", label)
        return dict(ok=True, model=model, commit=git(tree, "rev-parse", "HEAD").strip())

    run.build = fake_build
    run.run([[milestone("first"), milestone("second")]], git(repo, "rev-parse", "HEAD").strip())
    assert len(run.records) == 3
    assert (repo / "README.md").read_text() == "app\n"


def test_review_feedback_is_pinned(monkeypatch, tmp_path):
    def gh(root, *args):
        if args[0] == "api":
            return "index.js:4 Fix empty results"
        return json.dumps(dict(state="OPEN", headRefOid="abc", headRefName="fix",
                               isCrossRepository=False, reviews=[dict(body="Add tests")]))

    monkeypatch.setattr(shipping_github, "github", gh)
    with pytest.raises(ValueError):
        shipping_github.reviews(tmp_path, 4, "moved")
    _, brief = shipping_github.reviews(tmp_path, 4, "abc")
    assert "Add tests" in brief and "Fix empty results" in brief


@pytest.mark.parametrize("failed", ["task-right", "fix-2"])
def test_resume_reuses_passed_builds_and_merges(repo, tmp_path, monkeypatch, failed):  # noqa: F811
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    plan = tmp_path / "delivery.json"
    plan.write_text(json.dumps([milestone("base"), milestone("left", "base"),
                                milestone("right", "base")]))
    calls = []

    def build(self, task, tree, label, model):
        calls.append(label)
        row = dict(provider=self.a.provider, model=model, level=task["complexity"],
                   label=label, cost=0)
        if label == failed and calls.count(label) == 1:
            (tree / "unfinished").write_text("preserve me")
            return dict(row, ok=False)
        (tree / label).write_text(label)
        git(tree, "add", label)
        git(tree, "commit", "-qm", label)
        return dict(row, ok=True, commit=git(tree, "rev-parse", "HEAD").strip())

    monkeypatch.setattr(Delivery, "build", build)
    options = ["--execute", "--yes", "--max-cost", "1", "--check",
               "test ! -f task-left || test ! -f task-right || test -f fix-2"]
    args = ["ship", "-w", str(repo)]
    assert main([*args, "--plan", str(plan), *options]) == 1
    deliveries = tmp_path / "lintel" / "deliveries"
    first, = deliveries.iterdir()
    resume = [*args, "--resume", str(first)]
    assert main(resume) == 0
    assert main([*resume, *options[:-1], "true"]) == 1
    git(repo, "config", "test.changed", "yes")
    assert main([*resume, *options]) == 1
    git(repo, "config", "--remove-section", "test")
    checkpoint = first / "progress.json"
    saved = checkpoint.read_text()
    checkpoint.write_text(json.dumps({**json.loads(saved), "verified_waves": 99}))
    assert main([*resume, *options]) == 1
    checkpoint.write_text(saved)
    assert main([*resume, *options]) == 0
    second, = set(deliveries.iterdir()) - {first}
    tree = second / "integrated"
    for label in ("task-base", "task-left", "task-right", "fix-2"):
        assert calls.count(label) == (2 if label == failed else 1)
        assert (tree / label).read_text() == label
    assert git(tree, "rev-list", "--count", "--merges", "HEAD").strip() == "3"
    assert not (tree / "unfinished").exists()
    assert next(first.glob("*/unfinished")).read_text() == "preserve me"
    assert main([*args, "--resume", str(second), *options]) == 1
    assert not git(repo, "status", "--porcelain")


@pytest.mark.parametrize("workspace", [False, True])
def test_ship_with_local_provider(repo, tmp_path, monkeypatch, workspace):  # noqa: F811
    """Exercise the real planner, subprocess builders, reviews and Git integration offline."""
    class Endpoint(BaseHTTPRequestHandler):
        def do_POST(self):
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            messages = data["messages"]
            text = json.dumps(messages)
            message = {"role": "assistant", "content": "Done."}
            if "Return only a JSON array" in text:
                message["content"] = json.dumps([milestone("first"), milestone("second"),
                                                 milestone("third", "first", "second")])
            elif "blocking" in text and "later" in text:
                message["content"] = '{"blocking":[],"later":[]}'
            elif not any(m["role"] == "tool" for m in messages):
                name = ("combined" if "Diagnose and fix" in text else
                        next(n for n in ("first", "second", "third") if f"Write {n}.txt" in text))
                args = json.dumps(dict(path=f"{name}.txt", content=name))
                message["tool_calls"] = [dict(id="test", type="function",
                                         function=dict(name="write_file", arguments=args))]
            reason = "tool_calls" if "tool_calls" in message else "stop"
            payload = json.dumps(dict(id="local", created=1, model=data["model"], object="chat.completion",
                                 usage=dict(prompt_tokens=100, completion_tokens=10, total_tokens=110),
                                 choices=[dict(message=message, index=0, finish_reason=reason)]))
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(payload.encode())

    endpoint = ThreadingHTTPServer(("127.0.0.1", 0), Endpoint)
    threading.Thread(target=endpoint.serve_forever, daemon=True).start()
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    monkeypatch.setenv("LINTEL_BASE_URL", f"http://127.0.0.1:{endpoint.server_port}/v1")
    monkeypatch.setenv("LINTEL_ENV_FILE", str(tmp_path / "empty"))
    monkeypatch.delenv("LINTEL_API_KEY_ENV", raising=False)
    original = git(repo, "rev-parse", "HEAD")
    check = "test ! -f first.txt || test ! -f second.txt || test -f combined.txt"
    studio = Studio(tmp_path / "custom-projects")
    try:
        if workspace:
            sid = studio.create({"workspace": str(repo)})["id"]
            body = dict(prompt="Make two files", check=check, request_id="1" * 32, options={
                "provider": "local", "base_url": f"http://127.0.0.1:{endpoint.server_port}/v1",
                "execution": "local", "approval": "auto", "model": "claude-sonnet-5-5",
                "budget": 1})
            with pytest.raises(ValueError, match="Confirm"):
                studio.ship(sid, body)
            body["confirmed"] = True
            git(repo, "switch", "-c", "release-base")
            (repo / "release.txt").write_text("selected\n")
            git(repo, "add", "release.txt")
            git(repo, "commit", "-m", "Release base")
            git(repo, "tag", "-a", "v1", "-m", "Release")
            body.update(base_ref="refs/tags/v1", base_oid=git(repo, "rev-parse", "HEAD").strip())
            git(repo, "switch", "work")
            studio.ship(sid, body)
            deadline = time.monotonic() + 120
            while sid in studio.workers and time.monotonic() < deadline:
                time.sleep(0.1)
            state = studio.session(sid)
            assert state["status"] == "completed", studio.console(sid, body["request_id"])
            assert "Verified: lintel/ship-" in state["messages"][-1]["text"]
            assert len(list(studio.base.glob("*/state.json"))) == 4
            code = state["messages"][0]["exit_code"]
        else:
            code = main(["ship", "--brief", "Make two files", "--provider", "local",
                         "--model", "gpt-4o", "-w", str(repo), "--execute", "--yes",
                         "--max-cost", "1", "--rates", "1", "2", "--check", check])
    finally:
        studio.close()
        endpoint.shutdown()
        endpoint.server_close()
    folder, = (tmp_path / "lintel" / "deliveries").iterdir()
    if workspace:
        assert state["delivery_id"] == folder.name
        assert (folder / "integrated/release.txt").read_text() == "selected\n"
        assert json.loads((folder / "progress.json").read_text())["base"] == body["base_oid"]
    assert code == 0, [p.read_text()[-1500:] for p in folder.glob("*.log")]
    for name in ("first", "second", "combined", "third"):
        assert (folder / f"integrated/{name}.txt").read_text().strip() == name
    assert (folder / "task-third/combined.txt").exists()
    assert (folder / "recheck-1.txt").exists()
    assert git(repo, "rev-parse", "HEAD") == original
    assert not git(repo, "status", "--porcelain")
