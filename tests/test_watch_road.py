from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from lintel_harness.watch import data


@pytest.fixture(autouse=True)
def fresh_cache():
    data._runs.clear()
    data._sums.clear()
    data._lights.clear()
    data._kept.clear()
    data._roads.clear()


def plan(folder: Path, name: str, *ids: str) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_text("".join(f'[[milestone]]\nid = "{i}"\ntitle = "Do {i}"\ntask = "t"\n'
                            f'done = "true"\n\n' for i in ids))
    return path


def build(base: Path, pid: str, path: Path | str, done: dict[str, str],
          workspace: str = "/work/app", spent: float = 1.5) -> Path:
    folder = base / pid
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "state.json").write_text(json.dumps({
        "plan": str(path), "name": pid, "workspace": workspace, "spent_usd": spent,
        "milestones": {k: {"status": v, "attempts": [], "reviews": []} for k, v in done.items()}}))
    return folder


def road(folder: Path, text: str) -> None:
    (folder / data.ROAD).write_text(text)


ROAD = '''title = "The app"
goal = "Ship it"
due = 2027-07-04

[[phase]]
title = "Prepare"
due = 2026-12-24
steps = [{title = "Pick a stack", done = true}, {title = "Ask the client", due = 2026-12-14}]

[[phase]]
title = "Build"
plans = ["a.toml", {file = "b.toml", title = "The second plan"}]

[[phase]]
plans = ["c.toml", {title = "Later", milestones = 4}, {title = "Unsized"}]
'''


@pytest.fixture
def series(tmp_path: Path) -> tuple[Path, Path]:
    base, plans = tmp_path / "state", tmp_path / "plans"
    a = plan(plans, "a.toml", "a1", "a2")
    b = plan(plans, "b.toml", "b1", "b2", "b3")
    plan(plans, "c.toml", "c1", "c2")
    build(base, "app-a", a, {"a1": "passed", "a2": "passed"}, spent=2.0)
    build(base, "app-b", b, {"b1": "passed", "b2": "failed"}, spent=3.25)
    road(plans, ROAD)
    return base, plans


def test_a_road_lays_out_every_phase_and_ties_each_plan_to_its_build(series):
    base, plans = series
    roads = data.listing(base)["roads"]
    assert len(roads) == 1
    r = roads[0]
    assert (r["title"], r["goal"], r["due"], r["folder"]) == ("The app", "Ship it", "2027-07-04",
                                                              str(plans))
    assert r["workspace"] == "/work/app"
    assert [p["title"] for p in r["phases"]] == ["Prepare", "Build", "Phase 3"], "an untitled phase"
    legs = [leg for p in r["phases"] for leg in p["legs"]]
    assert [(x["title"], x["status"], x["passed"], x["milestones"], x["about"]) for x in legs] == [
        ("a", "done", 2, 2, False), ("The second plan", "failed", 1, 3, False),
        ("c", "ready", 0, 2, False), ("Later", "planned", 0, 4, True),
        ("Unsized", "planned", 0, 0, True)]
    assert [x["build"] for x in legs] == ["app-a", "app-b", None, None, None]
    assert [s["id"] for s in legs[2]["stones"]] == ["c1", "c2"], "a written plan says what it holds"
    assert (r["plans"], r["built"], r["milestones"], r["passed"], r["about"]) == (5, 1, 11, 3, True)
    assert (r["spent"], r["steps"], r["steps_done"]) == (5.25, 2, 1)
    assert (r["here"], r["phase"]) == (1, 1), "the work stands at the plan that stopped"
    steps = r["phases"][0]["steps"]
    assert steps == [{"title": "Pick a stack", "done": True, "due": ""},
                     {"title": "Ask the client", "done": False, "due": "2026-12-14"}]
    assert r["others"] == []


def test_the_work_stands_at_the_first_plan_not_built_when_nothing_is_at_work(series):
    base, plans = series
    build(base, "app-b", plans / "b.toml", {"b1": "passed", "b2": "passed", "b3": "passed"})
    r = data.listing(base)["roads"][0]
    assert (r["here"], r["phase"], r["built"]) == (2, 2, 2)


def test_once_every_plan_is_built_the_road_stands_at_its_first_step_not_done(tmp_path):
    base, plans = tmp_path / "state", tmp_path / "plans"
    a = plan(plans, "a.toml", "a1")
    build(base, "app-a", a, {"a1": "passed"})
    road(plans, '[[phase]]\nplans = ["a.toml"]\n\n[[phase]]\nsteps = [{title = "Go live"}]\n')
    r = data.listing(base)["roads"][0]
    assert (r["here"], r["phase"]) == (None, 1)
    road(plans, '[[phase]]\nplans = ["a.toml"]\n\n[[phase]]\nsteps = [{title = "Go", done = true}]\n')
    r = data.listing(base)["roads"][0]
    assert (r["here"], r["phase"]) == (None, None), "the end of the road"


@pytest.mark.parametrize("name", ["../a.toml", "sub/a.toml", "/etc/a.toml", "a.txt", ".a.toml",
                                  "a.toml\n", "..", "", "a" * 195 + ".tomlx.toml"])
def test_a_road_opens_only_plans_in_its_own_folder(series, name, monkeypatch):
    base, plans = series
    road(plans, f'[[phase]]\nplans = [{{file = {json.dumps(name)}, title = "x", milestones = 2}}]\n')
    opened: list[Path] = []
    real = data._plan_kept
    monkeypatch.setattr(data, "_plan_kept", lambda p, *a: opened.append(p) or real(p, *a))
    leg = data.listing(base)["roads"][0]["phases"][0]["legs"][0]
    assert (leg["status"], leg["build"], leg["stones"], leg["file"]) == ("planned", None, [], "")
    assert leg.get("bad") == ("not a plan file in the road's own folder" if name else None)
    assert opened == [], "no plan the road names is opened"


def test_a_plan_a_road_names_through_a_link_is_not_read(series, tmp_path):
    base, plans = series
    elsewhere = plan(tmp_path / "elsewhere", "x.toml", "x1", "x2", "x3")
    (plans / "x.toml").symlink_to(elsewhere)
    road(plans, '[[phase]]\nplans = ["x.toml"]\n')
    leg = data.listing(base)["roads"][0]["phases"][0]["legs"][0]
    assert (leg["status"], leg["stones"], leg["milestones"]) == ("planned", [], 0)


def test_a_road_file_that_is_a_link_or_too_long_is_not_read(series, tmp_path, monkeypatch):
    base, plans = series
    real = tmp_path / "real-road.toml"
    real.write_text(ROAD)
    (plans / data.ROAD).unlink()
    (plans / data.ROAD).symlink_to(real)
    assert data.listing(base)["roads"] == []
    (plans / data.ROAD).unlink()
    road(plans, ROAD)
    monkeypatch.setattr(data, "MAX_ROAD", len(ROAD.encode()) - 1)
    assert data.listing(base)["roads"] == []
    monkeypatch.setattr(data, "MAX_ROAD", len(ROAD.encode()))
    assert len(data.listing(base)["roads"]) == 1


def test_builds_with_no_road_beside_their_plans_have_none(tmp_path):
    base, plans = tmp_path / "state", tmp_path / "plans"
    build(base, "app-a", plan(plans, "a.toml", "a1"), {})
    build(base, "app-b", "relative/b.toml", {})
    assert data.listing(base)["roads"] == []
    assert data.project(base, "app-a")["road"] is None
    assert data.project(base, "app-b")["road"] is None


def test_a_road_that_cannot_be_read_says_so(series):
    base, plans = series
    road(plans, 'title = "The app"\n[[phase]\n')
    r = data.listing(base)["roads"][0]
    assert r["broken"].startswith(f"{data.ROAD} could not be read")
    assert r["phases"] == []
    assert data.project(base, "app-a")["road"] is None


def test_a_build_from_this_folder_that_is_not_on_the_road_is_named(series):
    base, plans = series
    build(base, "app-z", plan(plans, "z.toml", "z1"), {"z1": "passed"})
    assert data.listing(base)["roads"][0]["others"] == [{"id": "app-z", "name": "app-z"}]


def test_a_plan_built_twice_is_shown_by_its_build_in_a_real_folder_then_the_newest(series):
    base, plans = series
    scratch = build(base, "app-a-scratch", plans / "a.toml", {"a1": "failed"},
                    workspace="/private/tmp/x/app")
    os.utime(base / "app-a" / "state.json", (1, 1))
    leg = data.listing(base)["roads"][0]["phases"][1]["legs"][0]
    assert (leg["build"], leg["status"]) == ("app-a", "done"), "a scratch copy is not the build"
    newer = build(base, "app-a-again", plans / "a.toml", {"a1": "passed"})
    os.utime(newer / "state.json", (2, 2))
    os.utime(scratch / "state.json", (3, 3))
    leg = data.listing(base)["roads"][0]["phases"][1]["legs"][0]
    assert (leg["build"], leg["status"]) == ("app-a-again", "stopped")


def test_a_build_knows_where_it_lies_on_its_road(series):
    base, _ = series
    assert data.project(base, "app-b")["road"] == {
        "id": data.listing(base)["roads"][0]["id"], "title": "The app", "leg": 2, "legs": 5,
        "phase": 2, "phases": 3, "phase_title": "Build"}


def test_a_plan_that_changed_is_read_again_and_one_that_did_not_is_not(series, monkeypatch):
    base, plans = series
    c = plans / "c.toml"
    os.utime(c, (1000, 1000))
    legs = lambda: [x for p in data.listing(base)["roads"][0]["phases"] for x in p["legs"]]  # noqa: E731
    assert legs()[2]["milestones"] == 2
    reads: list[Path] = []
    real = data._plan_at
    monkeypatch.setattr(data, "_plan_at", lambda p, *a: reads.append(p) or real(p, *a))
    assert legs()[2]["milestones"] == 2 and c not in reads, "kept while it is as it was"
    plan(plans, "c.toml", "c1", "c2", "c3")
    os.utime(c, (2000, 2000))
    assert legs()[2]["milestones"] == 3, "read again once it changed"


def test_a_road_is_told_only_so_many_plans(series, monkeypatch):
    base, plans = series
    monkeypatch.setattr(data, "ROAD_LEGS", 3)
    road(plans, '[[phase]]\nplans = ["a.toml", "b.toml"]\n\n[[phase]]\nplans = ["c.toml", "a.toml"]\n'
         '\n[[phase]]\ntitle = "Last"\nplans = ["b.toml"]\nsteps = [{title = "s"}]\n')
    r = data.listing(base)["roads"][0]
    assert r["broken"] == f"{data.ROAD} names 5 plans; the page shows at most 3 across every road"
    assert r["phases"] == [] and "here" not in r, "a road cut short would look finished"
    assert data.project(base, "app-b")["road"] is None, "nor is a build placed on it"
    road(plans, '[[phase]]\nplans = ["c.toml", "a.toml", "b.toml"]\n')
    assert data.project(base, "app-b")["road"]["leg"] == 3


@pytest.mark.parametrize("due, said", [("2027-01-02", "2027-01-02"), ('"2027-01-02"', "2027-01-02"),
                                       ("2027-01-02T10:00:00", "2027-01-02"), ('"soon"', ""),
                                       ("12", ""), ('"2027-1-2"', ""), ('"2027-02-31"', ""),
                                       ('"2027-99-99"', ""), ('"2027-01-02garbage"', ""),
                                       ('"２０２７-01-02"', "")])
def test_a_date_is_a_day_or_nothing(series, due, said):
    base, plans = series
    road(plans, f'due = {due}\n[[phase]]\ndue = {due}\nsteps = [{{title = "s", due = {due}}}]\n')
    r = data.listing(base)["roads"][0]
    assert r["due"] == r["phases"][0]["due"] == r["phases"][0]["steps"][0]["due"] == said


def test_what_a_road_says_is_only_words_of_a_sensible_length(series):
    base, plans = series
    road(plans, 'title = ["x"]\ngoal = 7\n[[phase]]\ntitle = "' + "p" * 500 + '"\nplans = [3, '
         '{title = "' + "t" * 500 + '", milestones = -1}, {title = "big", milestones = 100000}, '
         '{title = "flag", milestones = true}]\nsteps = ["not a table", {done = "yes"}]\n')
    r = data.listing(base)["roads"][0]
    assert (r["title"], r["goal"]) == ("plans", "")
    ph = r["phases"][0]
    assert len(ph["title"]) == 120 and len(ph["legs"]) == 3
    assert [(len(x["title"]), x["milestones"]) for x in ph["legs"]] == [(120, 0), (3, 0), (4, 0)]
    assert ph["steps"] == [{"title": "a step", "done": False, "due": ""}]


def test_the_work_stands_at_the_plan_at_work_even_when_one_before_it_was_never_built(series):
    base, plans = series
    road(plans, '[[phase]]\nplans = ["c.toml", "a.toml", "b.toml"]\n')
    r = data.listing(base)["roads"][0]
    assert (r["here"], r["phase"]) == (2, 0), "not at the plan written and never started"


def test_a_plan_rewritten_in_place_at_its_old_time_and_size_is_read_again(series):
    base, plans = series
    c = plans / "c.toml"
    os.utime(c, (1000, 1000))
    legs = lambda: [x for p in data.listing(base)["roads"][0]["phases"] for x in p["legs"]]  # noqa: E731
    assert [s["id"] for s in legs()[2]["stones"]] == ["c1", "c2"]
    plan(plans, "c.toml", "c3", "c4")
    os.utime(c, (1000, 1000))
    assert [s["id"] for s in legs()[2]["stones"]] == ["c3", "c4"]


def test_a_road_folder_swapped_while_it_is_read_is_not_followed(series, tmp_path, monkeypatch):
    base, plans = series
    other = tmp_path / "other"
    plan(other, "a.toml", "secret")
    real = data._plain

    def swap(path, most=None, home=None):
        text = real(path, most, home)
        if str(path) == data.ROAD and not (tmp_path / "moved").exists():
            plans.rename(tmp_path / "moved")
            plans.symlink_to(other)
        return text
    monkeypatch.setattr(data, "_plain", swap)
    stones = data.listing(base)["roads"][0]["phases"][1]["legs"][0]["stones"]
    assert [s["id"] for s in stones] == ["a1", "a2"], "the plans of the folder the road was read in"


def test_a_look_reads_only_so_much_and_the_next_look_reads_on(series, monkeypatch):
    base, plans = series
    each = (plans / "a.toml").stat().st_size
    for name in ("a.toml", "b.toml", "c.toml"):
        os.utime(plans / name, (1000, 1000))  # written a while ago: one kept is not read again
    monkeypatch.setattr(data, "ROAD_BYTES", len((plans / data.ROAD).read_text()) + each)
    files = lambda: [(x["file"], len(x["stones"]), x.get("bad", ""))  # noqa: E731
                     for p in data.listing(base)["roads"][0]["phases"] for x in p["legs"] if x["file"]]
    late = "too much to read at once; it is read on a later look"
    assert files() == [("a.toml", 2, ""), ("b.toml", 0, late), ("c.toml", 0, late)]
    assert files() == [("a.toml", 2, ""), ("b.toml", 3, ""), ("c.toml", 0, late)]
    assert files() == [("a.toml", 2, ""), ("b.toml", 3, ""), ("c.toml", 2, "")]


def test_every_road_together_is_told_only_so_many_plans(series, tmp_path, monkeypatch):
    base, _ = series
    monkeypatch.setattr(data, "ROAD_LEGS", 7)
    more = tmp_path / "more"
    for n in range(3):
        build(base, f"more-{n}", plan(more, f"m{n}.toml", "x"), {})
    road(more, '[[phase]]\nplans = ["m0.toml", "m1.toml", "m2.toml"]\n')
    roads = data.listing(base)["roads"]
    assert [(Path(r["folder"]).name, r.get("plans"), bool(r.get("broken"))) for r in roads] == [
        ("more", 3, False), ("plans", None, True)], "5 more than the 4 left"


def test_the_work_stands_at_a_build_at_work_before_one_stopped_earlier(series):
    base, plans = series
    (base / "app-b" / data.ALIVE).write_text(json.dumps({"t": __import__("time").time()}))
    build(base, "app-a", plans / "a.toml", {"a1": "failed"})
    road(plans, '[[phase]]\nplans = ["a.toml"]\n\n[[phase]]\nplans = ["b.toml", "c.toml"]\n')
    r = data.listing(base)["roads"][0]
    assert [x["status"] for p in r["phases"] for x in p["legs"]] == ["failed", "running", "ready"]
    assert (r["here"], r["phase"]) == (1, 1)


def test_a_build_on_a_name_the_road_may_not_open_is_not_placed_on_it(tmp_path):
    base, plans = tmp_path / "state", tmp_path / "plans"
    build(base, "hid", plan(plans, ".hidden.toml", "h1"), {})
    road(plans, '[[phase]]\nplans = [".hidden.toml"]\n')
    leg = data.listing(base)["roads"][0]["phases"][0]["legs"][0]
    assert leg["bad"] and data.project(base, "hid")["road"] is None


def test_a_plan_says_which_of_its_milestones_passed_by_name_not_by_count(series):
    base, plans = series
    build(base, "app-b", plans / "b.toml", {"b2": "passed", "b3": "passed"})
    plan(plans, "b.toml", "b0", "b1", "b2", "b3")
    leg = data.listing(base)["roads"][0]["phases"][1]["legs"][1]
    assert [(s["id"], s["done"]) for s in leg["stones"]] == [
        ("b0", False), ("b1", False), ("b2", True), ("b3", True)]
    assert all("done_ids" not in p for p in data.listing(base)["projects"])


def test_a_state_naming_a_path_no_file_can_have_leaves_the_list_whole(tmp_path):
    base = tmp_path / "state"
    for n, path in enumerate(["/tmp/\ud800/p.toml", "/tmp/a\u0000b/p.toml", "/\udcff.toml"]):
        build(base, f"odd-{n}", path, {})
    assert len(data.listing(base)["projects"]) == 3
    assert all(data.project(base, f"odd-{n}")["road"] is None for n in range(3))


def test_roads_unchanged_are_kept_so_later_looks_read_the_ones_not_read_yet(tmp_path, monkeypatch):
    base = tmp_path / "state"
    for name in ("one", "two", "three"):
        folder = tmp_path / name
        build(base, f"b-{name}", plan(folder, "p.toml", "m"), {})
        road(folder, f'title = "{name}"\n[[phase]]\nsteps = [{{title = "s"}}]\n')
        os.utime(folder / data.ROAD, (1000, 1000))
        os.utime(folder / "p.toml", (1000, 1000))
    monkeypatch.setattr(data, "ROAD_BYTES", 1)
    titles = lambda: [r["title"] for r in data.listing(base)["roads"]]  # noqa: E731
    assert titles() == ["one"]
    assert titles() == ["one", "three"]
    assert titles() == ["one", "three", "two"]


def test_a_plan_named_twice_is_counted_once(series):
    base, plans = series
    road(plans, '[[phase]]\nplans = ["a.toml", {file = "a.toml", milestones = 3}]\n\n'
         '[[phase]]\nplans = ["b.toml", "a.toml"]\n')
    r = data.listing(base)["roads"][0]
    assert (r["plans"], r["built"], r["passed"], r["milestones"], r["spent"]) == (2, 1, 3, 5, 5.25)
    assert (r["here"], r["twice"]) == (1, ["a.toml"]), "the plan named again is no plan of its own"
    assert data.project(base, "app-b")["road"]["leg"] == 2


def test_a_plan_with_no_size_leaves_the_total_a_guess(series):
    base, plans = series
    road(plans, '[[phase]]\nplans = ["a.toml", {title = "Later"}]\n')
    r = data.listing(base)["roads"][0]
    assert (r["passed"], r["milestones"], r["about"], r["unsized"]) == (2, 2, True, 1)


@pytest.mark.parametrize("extra", ['[[phase]]\ntitle = "x"\n' * 41,
                                   '[[phase]]\nsteps = [' + '{title = "s"}, ' * 41 + ']\n'])
def test_a_road_with_more_phases_or_steps_than_shown_says_so(series, extra):
    base, plans = series
    road(plans, '[[phase]]\nplans = ["a.toml", "b.toml"]\n' + extra)
    r = data.listing(base)["roads"][0]
    assert r["broken"].startswith(f"{data.ROAD} has more than the page shows") and "here" not in r
    assert data.project(base, "app-b")["road"] is None


def test_only_the_roads_with_the_newest_builds_are_shown(tmp_path, monkeypatch):
    base = tmp_path / "state"
    for n, name in enumerate(("old", "new", "mid")):
        folder = tmp_path / name
        made = build(base, f"b-{name}", plan(folder, "p.toml", "m"), {})
        os.utime(made / "state.json", (1000 + n * 100, 1000 + n * 100))
        road(folder, f'title = "{name}"\n[[phase]]\nplans = ["p.toml"]\n')
    monkeypatch.setattr(data, "MAX_ROADS", 2)
    assert [r["title"] for r in data.listing(base)["roads"]] == ["mid", "new"]


def test_a_look_counts_what_it_read_in_bytes_not_letters(tmp_path, monkeypatch):
    base = tmp_path / "state"
    for name in ("one", "two"):
        folder = tmp_path / name
        build(base, f"b-{name}", plan(folder, "p.toml", "m"), {})
        road(folder, f'title = "{name}"\n# {"🛤" * 300}\n[[phase]]\nsteps = [{{title = "s"}}]\n')
        os.utime(folder / "p.toml", (1000, 1000))
    monkeypatch.setattr(data, "ROAD_BYTES", 1000)
    assert [r["title"] for r in data.listing(base)["roads"]] == ["one"], "1,200 bytes, though 330 letters"


def test_the_list_does_not_read_a_road_again_for_each_build_at_work(series, monkeypatch):
    base, _ = series
    for pid in ("app-a", "app-b"):
        (base / pid / data.ALIVE).write_text(json.dumps({"t": __import__("time").time()}))
    placed: list[object] = []
    real = data._place
    monkeypatch.setattr(data, "_place", lambda s: placed.append(s) or real(s))
    assert [p["status"] for p in data.listing(base)["projects"]] == ["running", "running"]
    assert placed == []


def test_a_build_waiting_for_review_stands_at_the_milestone_to_review(tmp_path):
    base, plans = tmp_path / "state", tmp_path / "plans"
    plans.mkdir(parents=True)
    (plans / "a.toml").write_text('[[milestone]]\nid = "m1"\ntitle = "One"\ntask = "t"\ndone = "true"\n'
                                  'checkpoint = true\n\n[[milestone]]\nid = "m2"\ntitle = "Two"\n'
                                  'task = "t"\ndone = "true"\n')
    build(base, "a", plans / "a.toml", {"m1": "passed"})
    road(plans, '[[phase]]\nplans = ["a.toml"]\n')
    leg = data.listing(base)["roads"][0]["phases"][0]["legs"][0]
    assert leg["status"] == "yours"
    assert [(s["id"], s["done"], s["now"]) for s in leg["stones"]] == [("m1", True, True), ("m2", False, False)]


def test_builds_with_no_road_do_not_crowd_out_one_that_has(tmp_path, monkeypatch):
    base = tmp_path / "state"
    for n, name in enumerate(("lone1", "lone2", "lone3", "road")):
        made = build(base, f"b-{name}", plan(tmp_path / name, "p.toml", "m"), {})
        os.utime(made / "state.json", (5000 - n * 100, 5000 - n * 100))
    road(tmp_path / "road", '[[phase]]\nplans = ["p.toml"]\n')
    monkeypatch.setattr(data, "MAX_ROADS", 2)
    assert [Path(r["folder"]).name for r in data.listing(base)["roads"]] == ["road"]


def test_a_build_that_fails_only_its_final_check_says_so(tmp_path):
    base, plans = tmp_path / "state", tmp_path / "plans"
    made = build(base, "a", plan(plans, "a.toml", "m1", "m2"), {"m1": "passed", "m2": "passed"})
    state = json.loads((made / "state.json").read_text())
    (made / "state.json").write_text(json.dumps({**state, "final": {"passed": False}}))
    road(plans, '[[phase]]\nplans = ["a.toml"]\n')
    listed = data.listing(base)
    leg = listed["roads"][0]["phases"][0]["legs"][0]
    assert (leg["status"], leg["gate"], leg["passed"]) == ("failed", "failed", 2)
    assert "gate" not in listed["projects"][0]


def test_partial_road_tracks_an_active_unlisted_build_without_inflating_totals(series):
    base, plans = series
    build(base, "app-b", plans / "b.toml", {"b1": "passed", "b2": "passed", "b3": "passed"})
    idle = data.listing(base)["roads"][0]
    assert idle["status"] == "partial"
    extra = build(base, "extra", plan(plans, "extra.toml", "new"), {})
    beat = extra / data.ALIVE
    beat.write_text("{}")
    active = data.listing(base)["roads"][0]
    assert active["status"] == "running" and active["active_extra"]["id"] == "extra"
    assert (active["passed"], active["spent"]) == (idle["passed"], idle["spent"])
    beat.unlink()
    assert data.listing(base)["roads"][0]["status"] == "partial"


def test_active_build_wins_over_a_newer_inactive_copy(series):
    base, plans = series
    (base / "app-b" / data.ALIVE).write_text("{}")
    build(base, "new-copy", plans / "b.toml", {})
    road = data.listing(base)["roads"][0]
    assert road["status"] == "running"
    assert road["phases"][1]["legs"][1]["build"] == "app-b"
