# ruff: noqa: F811
from __future__ import annotations

import html
import json
import re
import shutil
import subprocess
import time
from pathlib import Path

import pytest
from test_project import TWO, Scripts, plan, project, repo, write  # noqa: F401
from test_watch import (  # noqa: F401
    BREAKS,
    CHROME,
    PLANES,
    beat,
    demo,
    gate,
    in_a_browser,
    message,
    model,
    result,
    serving,
    site,
    working,
)

from lintel_harness.project import ALIVE, FAILED
from lintel_harness.watch import data, server

FEATURES = Path(__file__).resolve().parents[1] / "packages" / "features" / "src"
TIDE = "tide-table-demo0002"


@pytest.fixture(autouse=True)
def fresh_cache():
    data._runs.clear()
    data._sums.clear()


def dom(url: str, budget: int = 7000, flags: tuple[str, ...] = ()) -> str:
    """The page as a browser leaves it after its scripts and timers have run for a while."""
    argv = [CHROME, "--headless=new", "--disable-gpu", "--no-first-run", "--hide-scrollbars", *flags,
            f"--virtual-time-budget={budget}", "--window-size=1280,1000", "--dump-dom", url]
    try:
        out = subprocess.run(argv, capture_output=True, text=True, timeout=180).stdout
    except subprocess.TimeoutExpired:  # a headless Chrome that hangs on a busy CI machine, not the page
        out = subprocess.run(argv, capture_output=True, text=True, timeout=180).stdout
    assert 'data-ready="' in out, "the page never finished drawing"
    assert "data-error" not in out, re.findall(r'data-error="([^"]*)"', out)
    return out


def text_of(page: str) -> str:
    return html.unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", page)))


def part(page: str, start: str, end: str) -> str:
    """The piece of a page between two of its own marks."""
    piece = page[page.index(start):]
    return piece[:piece.index(end, len(start))] if end in piece[len(start):] else piece


# A page of the same site that opens the build in a frame, uses it as a person would, and writes down what it saw.
DRIVER = r"""<!doctype html><meta charset="utf-8"><title>drive</title><body><pre id="out"></pre>
<script>
(async function () {
  const sleep = ms => new Promise(r => setTimeout(r, ms));
  const f = document.createElement("iframe");
  f.width = 1280; f.height = 900; f.src = "%s";
  document.body.append(f);
  await new Promise(r => { f.onload = r; });
  const d = () => f.contentDocument, q = sel => d().querySelector(sel), all = sel => [...d().querySelectorAll(sel)];
  const flat = e => (e ? e.textContent : "").replace(/\s+/g, " ").trim();
  const until = async (test, ms) => {
    for (let i = 0; i < (ms || 20000) / 100; i++) { try { if (test()) return true; } catch (e) { /* not drawn yet */ } await sleep(100); }
    return false;
  };
  const button = (where, words) => all(where + " button").find(b => words.test(flat(b) + " " + (b.getAttribute("aria-label") || "")));
  const where = role => { const w = q(".worker." + role); return w.hidden ? "" : w.dataset.at; };
  const snap = () => ({mode: d().documentElement.dataset.mode, say: flat(q("#say")), at: where("builder"), rev: where("reviewer"),
    turns: all("#feed li.turn").length, deck: flat(q("#deck")) + " " + flat(q("#acts")), who: flat(q(".who")), hash: f.contentWindow.location.hash,
    later: all("button.run.todo").length, pill: flat(q("#here .pill")), facts: flat(q("#facts")), on: all("button.run.on").map(flat).join()});
  const sheet = () => ({open: q("#m-text").open, eye: flat(q("#m-text-e")), title: flat(q("#m-text-t")), body: flat(q("#m-text-b"))});
  // the server's answers changed on their way to the page: rule(url) gives {status}, {hang}, {url} or {edit}, or nothing
  const asked = [];
  const tamper = rule => {
    const w = f.contentWindow, real = w.fetch.bind(w);
    w.fetch = async (u, o) => {
      u = String(u); asked.push(u);
      const act = rule(u) || {};
      if (act.hang) return new Promise((yes, no) => { if (o && o.signal) o.signal.addEventListener("abort", () => no(new Error("given up"))); });
      if (act.status) return new w.Response("{}", {status: act.status});
      const r = await real(act.url || u, o);
      if (!act.edit || !r.ok) return r;
      return new w.Response(JSON.stringify(act.edit(await r.json())), {status: 200, headers: {"content-type": "application/json"}});
    };
  };
  const one = /\/api\/projects\/[^/]+$/;
  const focus = () => { const a = d().activeElement; return a ? a.getAttribute("data-f") || a.tagName : ""; };
  const seek = v => { const r = q("#deck input[type=range]"); r.value = v === "max" ? r.max : String(v); r.dispatchEvent(new Event("input", {bubbles: true})); };
  const out = {};
  try {
    await until(() => d().documentElement.dataset.ready);
%s
  } catch (e) { out.error = String((e && e.stack) || e); }
  if (d().documentElement.dataset.error) out.error = d().documentElement.dataset.error;
  document.getElementById("out").textContent = JSON.stringify(out);
  document.documentElement.dataset.ready = "driver";
})();
</script>"""


def drive(monkeypatch, tmp: Path, at: str, page: str, steps: str, budget: int = 60000,
          flags: tuple[str, ...] = ()) -> dict:
    """Run `steps` against a page of the site at `at`; the development route for the audit serves the driver."""
    tmp.mkdir(exist_ok=True)
    (tmp / "audit.html").write_text(DRIVER % (page, steps))
    monkeypatch.setattr(server, "KIT", tmp)
    shown = dom(at + "/_audit.html", budget=budget, flags=flags)
    out = json.loads(html.unescape(re.search(r'<pre id="out">(.*?)</pre>', shown, re.S).group(1)))
    assert "error" not in out, out["error"]
    return out


def apart_from(seen: dict, *keys: str) -> dict:
    return {k: v for k, v in seen.items() if k not in keys}


# ---------------------------------------------------------------- every build

@in_a_browser
def test_the_landing_page_draws_each_repository_as_a_picture(site, demo):
    page = dom(site + "/")
    words = text_of(page)
    assert 'data-ready="home"' in page and page.count('<section class="proj"') == 2
    assert page.count("<h1") == 1 and page.count('<a class="cap"') == 2
    assert page.count('<button class="stack') == 6, "a bar for every milestone of both builds"
    assert page.count('<button class="stack pending"') == 3 and page.count('<li class="lane"') == 2
    assert "Nothing is building right now." in words and "Open it" in words
    assert "no branch" not in words and "builder on milestone" not in words
    assert "paper-planes" in words and "tide-table" in words and "2/5" in words
    assert page.count('<div class="keeper"') == 2 and "paper-planes stopped" in words and "tide-table failed" in words
    assert page.count('<span class="stat"') == 10 and page.count('<details class="later"') == 2
    assert "builds 2" in words and "working 0" in words and "Where the money went" in words
    working(demo, model(1, "bash"))
    message(demo / PLANES / "03-booking" / "attempt-1", 1, 1, ("bash", {"command": "pytest -q"}))
    busy = dom(site + "/")
    assert "builder on milestone 3 · running the tests" in text_of(busy) and "working 1" in text_of(busy)
    assert "On milestone 3" in text_of(busy), "the keeper of the store room says what is being built"
    assert '<span class="duo"><span class="art a-trolley"' in busy, "and brings crates in while it is"
    assert page.count('a-trolley') == 0, "a room where nothing is being built has no hand truck"
    card = part(busy, '<a class="livecard"', "</a>")
    assert f'href="/p/{PLANES}"' in card and 'class="buddy b-claude r-builder mood-type"' in card
    assert re.search(r'<i class="on"><span class="art a-m-task".*?<em>task</em></i><i class="at"><span class="art a-m-build".*?'
                     r'<u class="pk">3</u><em>build</em></i>', card) and "Watch it work" in text_of(card)
    assert "Nothing is building right now." not in text_of(busy)


@in_a_browser
def test_a_bar_says_its_milestone_when_pointed_at_and_opens_it_when_clicked(site, demo, monkeypatch,
                                                                            tmp_path):
    out = drive(monkeypatch, tmp_path / "drive", site, "/", """
    const find = () => all(".proj").find(s => flat(s.querySelector("h2")) === "paper-planes");
    const bars = () => find().querySelectorAll("button.stack");
    const heights = () => [...bars()].map(b => b.style.height);
    out.name = flat(find().querySelector("h2"));
    out.first = flat(find().querySelector(".readout"));
    bars()[1].dispatchEvent(new MouseEvent("mouseenter"));
    out.pointed = flat(find().querySelector(".readout"));
    out.lit = [find().querySelectorAll("button.stack.sel").length, find().querySelectorAll("button.blk.sel").length];
    out.cost = {head: flat(find().querySelector(".chead h3")), heights: heights()};
    find().querySelector('.seg button[data-m="runs"]').click();
    out.runs = {head: flat(find().querySelector(".chead h3")), heights: heights(), pressed: [...find().querySelectorAll('.seg button[aria-pressed="true"]')].map(flat), kept: flat(find().querySelector(".readout"))};
    bars()[0].click();
    out.sheet = sheet();
    out.links = all("#m-text-b a").map(a => a.getAttribute("href"));
    q("#m-text [data-close]").click();
    find().querySelector("button.blk").click();
    out.block = sheet();
""")
    assert out["name"] == "paper-planes"
    assert "click for the whole story" in out["first"]
    assert "flights" in out["pointed"].lower() or "Search" in out["pointed"], out["pointed"]
    assert re.search(r"3 runs · \$\d", out["pointed"]) and out["lit"][0] == 1 and out["lit"][1] == 3
    assert out["cost"]["head"] == "Where the money went"
    assert out["runs"]["head"] == "How many runs each milestone took"
    assert out["runs"]["heights"] != out["cost"]["heights"] and out["runs"]["pressed"][0] == "Runs"
    assert out["runs"]["kept"] == out["pointed"], "what was pointed at stays lit when the measure changes"
    assert out["sheet"]["open"] is True and "milestone 1 of 5" in out["sheet"]["eye"].lower()
    assert out["links"] == [f"/p/{PLANES}#run:01-skeleton/review", f"/p/{PLANES}#replay:01-skeleton/attempt-1"]
    assert "builder pass" in out["sheet"]["body"] and out["block"]["open"] is True


@in_a_browser
def test_the_whole_road_says_where_the_work_stands_and_what_comes_next(site, demo, monkeypatch,
                                                                       tmp_path):
    steps = """
    await until(() => q(".road .r-fig"));
    const words = e => [...e.querySelectorAll("*")].filter(x => !x.children.length).map(flat).filter(Boolean).join(" ");
    out.title = flat(q(".road h2"));
    out.figs = all(".road .r-fig").map(words);
    out.signs = all(".road .r-sign").map(s => s.className + " " + words(s));
    out.pebbles = all(".road .r-peb").map(c => c.getAttribute("class"));
    out.diamonds = all(".road .r-dia").map(c => c.getAttribute("class"));
    out.bubble = flat(q(".road .r-bubble"));
    const vb = q(".road .r-svg").viewBox.baseVal.width;
    out.walks = [parseFloat(q(".road .r-walker").style.left) / 100 * vb, +all(".road .r-peb")[2].getAttribute("cx")];
    out.cards = words(q(".road .r-cards"));
    out.folded = q(".road .r-all").open;
    out.open = all(".road .r-phase details[open] summary b").map(flat);
    out.rows = all(".road .r-all .r-legrow").map(words);
    q(".road .r-sign.t-now").focus();
    q(".road .r-sign.t-now").click();
    out.phase = sheet();
    all("#m-text-b .r-legrow")[0].focus();
    all("#m-text-b .r-legrow")[0].click();
    out.sheet = sheet();
    out.links = all("#m-text-b a").map(a => a.getAttribute("href"));
    tamper(u => /\\/api\\/projects$/.test(u) ? {edit: r => { const l = r.roads[0].phases.flatMap(p => p.legs).find(l => l.build);
      Object.assign(l, {status: "failed", gate: "failed", now: null}); return r; }} : null);
    await until(() => /final check/.test(q(".road .r-card.r-now").textContent), 30000);
    out.gate = q(".road .r-card.r-now .r-sub").textContent;
    const spent = q(".road .r-spent").textContent;
    tamper(u => /\\/api\\/projects$/.test(u) ? {edit: r => { r.roads[0].spent += 1; return r; }} : null);
    await until(() => q(".road .r-spent").textContent !== spent, 30000);
    q("#m-text [data-close]").click();
    await until(() => !q("#m-text").open && focus() !== "BODY", 3000);
    out.back = focus();
    all(".road .r-all .r-legrow")[1].click();
    out.planned = sheet();
    q("#m-text [data-close]").click();
    tamper(u => /\\/api\\/projects$/.test(u) ? {edit: r => {
      Object.assign(r.roads[0].phases[1].legs[0], {status: "waiting", waiting: {until: 2000000000, why: "model backend unreachable"}});
      r.roads[0].title = '<img id="planted" src="x">'; r.roads[0].phases[0].title = '<b id="planted2">';
      return r; }} : null);
    await until(() => /asleep/.test(words(q(".road .r-cards"))), 30000);
    out.asleep = words(q(".road .r-card"));
    out.hostile = [flat(q(".road h2")), !!d().getElementById("planted") || !!d().getElementById("planted2"),
      all(".road .r-sign").map(s => s.getAttribute("data-f").split(":").slice(2).join(":"))[0]];
"""
    out = drive(monkeypatch, tmp_path / "drive", site, "/", steps, budget=150000)  # waits on the page's own polls
    assert out["title"] == "Paper planes"
    assert out["figs"][:3] == ["2 / 3 phase · Booking", "2 / ~8 milestones done · 25%", "0 / 2 plans built"]
    assert re.fullmatch(r"40 days to \d+ \w{3} \d{4}", out["figs"][3]), out["figs"][3]
    assert out["signs"] == ["r-sign t-ok r-up Ground work", "r-sign t-now r-down 2 Booking", "r-sign t-later r-up 3 Launch"]
    assert out["pebbles"] == ["r-peb t-ok"] * 2 + ["r-peb t-warn"] + ["r-peb t-todo"] * 2 + ["r-peb t-plan"] * 3, \
        "a stone on the road for each milestone, the ones not written yet drawn as guesses"
    assert out["diamonds"] == ["r-dia t-ok", "r-dia t-ok", "r-dia", "r-dia"], "and a diamond for each step by hand"
    assert out["bubble"] == "Paused here"
    assert abs(out["walks"][0] - out["walks"][1]) < 0.5, "the worker stands at the milestone the work stopped at"
    assert re.fullmatch(r"Now Seats, holds and bookings stopped before the end "
                        r"Next Payments and refunds about 3 milestones "
                        r"Due A friend books a flight \d+ \w{3} \d{4}, in 9 days", out["cards"]), out["cards"]
    assert out["folded"] is False and out["open"] == ["Booking"], "the list is folded, and in it the phase at work is open"
    assert re.fullmatch(r"Seats, holds and bookings 2 of 5 milestones · \$[\d.]+ you are here", out["rows"][0])
    assert out["rows"][1] == "Payments and refunds about 3 milestones not written yet"
    assert out["phase"]["open"] is True and out["phase"]["eye"] == "Paper planes · phase 2 of 3"
    assert out["phase"]["title"] == "Booking" and "1 of 2 plans" not in out["phase"]["body"]
    assert "0 of 2 plans built · 2 of about 8 milestones" in out["phase"]["body"]
    assert out["sheet"]["open"] is True and out["sheet"]["eye"] == "Paper planes · phase 2 of 3 · plan 1 of 2"
    assert out["sheet"]["title"] == "Seats, holds and bookings" and out["links"] == [f"/p/{PLANES}"]
    assert out["gate"] == "every milestone passed; the final check over the whole failed"
    assert "Search for a flight" in out["sheet"]["body"], "what the plan holds, milestone by milestone"
    assert re.fullmatch(r'rs:paper-planes-demo0001-[0-9a-f]{8}:\["Booking",1\]', out["back"]), "the keyboard is back on the sign"
    assert "Its plan is not written yet; its size is a guess." in out["planned"]["body"]
    assert out["hostile"][:2] == ['<img id="planted" src="x">', False], "a road's words are words"
    assert json.loads(out["hostile"][2]) == ['<b id="planted2">', 1]
    assert re.fullmatch(r"Now Seats, holds and bookings asleep until \d\d:\d\d, model backend unreachable",
                        out["asleep"]), "a build that waits says why, not always a usage limit"
    page = dom(site + f"/p/{PLANES}")
    crumb = part(page, '<a class="crumb"', "</a>")
    assert re.search(r'href="/#road-paper-planes-demo0001-[0-9a-f]{8}"', crumb)
    assert text_of(crumb).strip() == "Paper planes phase 2 of 3: Booking · plan 1 of 2 · see the whole road"
    assert '<div class="crumbs" hidden=""' in dom(site + f"/p/{TIDE}"), "a build on no road says nothing of one"
    working(demo, model(1, "bash"))
    message(demo / PLANES / "03-booking" / "attempt-1", 1, 1, ("bash", {"command": "pytest -q"}))
    shown = dom(site + "/")
    busy = text_of(part(shown, '<section class="road"', "</section>"))
    assert "Now Seats, holds and bookings the builder is on milestone 3 of 5, running the tests" in busy
    assert "working" in busy.split("Paper planes")[1][:20]
    assert re.search(r'<span class="r-walker r-busy"[^>]*><span class="r-bubble">Milestone 3 of 5</span>', shown)


def test_the_road_signs_never_cover_one_another(monkeypatch, tmp_path, site):
    steps = """
    await until(() => q(".road .r-sign"));
    tamper(u => /\\/api\\/projects$/.test(u) ? {edit: r => {
      const road = r.roads[0], leg = n => ({title: "Plan " + n, file: "", build: null, status: "planned", milestones: 3, passed: 0,
        about: true, spent: 0, now: null, stones: []});
      road.phases = Array.from({length: 12}, (_, n) => ({title: n === 4 ? "Data migration and deployment" : "Phase " + (n + 1) + " implementation",
        due: "", steps: [], legs: [leg(n)]}));
      Object.assign(road, {here: 4, phase: 4, plans: 12, milestones: 36, passed: 0});
      return r; }} : null);
    await until(() => all(".road .r-sign").length === 12, 30000);
    const covered = () => {
      const boxes = all(".road .r-plank").map(p => p.getBoundingClientRect()), out = [];
      boxes.forEach((a, i) => boxes.forEach((b, j) => { if (i < j && a.left < b.right && b.left < a.right && a.top < b.bottom && b.top < a.bottom) out.push([i + 1, j + 1]); }));
      return out;
    };
    out.wide = covered();
    f.style.width = "390px";
    await until(() => d().documentElement.clientWidth <= 390, 5000);
    await new Promise(go => setTimeout(go, 300));
    out.phone = [d().documentElement.clientWidth, covered()];
"""
    out = drive(monkeypatch, tmp_path / "drive", site, "/", steps, budget=90000)
    assert out["wide"] == [] and out["phone"][1] == [] and out["phone"][0] <= 390, out


def test_the_road_names_a_plan_left_behind_next_and_a_phase_due_soonest(monkeypatch, tmp_path, site):
    steps = """
    await until(() => q(".road .r-sign"));
    const words = e => [...e.querySelectorAll("*")].filter(x => !x.children.length).map(flat).filter(Boolean).join(" ");
    const sign = end => all(".road .r-sign").find(s => s.getAttribute("data-f").endsWith(end));
    sign(':["Launch",1]').focus();
    const t1 = new Date(Date.now() + 864e5), day = t1.getFullYear() + "-" + String(t1.getMonth() + 1).padStart(2, "0") + "-" + String(t1.getDate()).padStart(2, "0");
    tamper(u => /\\/api\\/projects$/.test(u) ? {edit: r => {
      const road = r.roads[0], seats = road.phases[1].legs[0];
      seats.stones.forEach((s, i) => { s.done = i === 1; s.now = false; });
      road.phases.unshift({title: "Before", due: day, steps: [], legs: [{title: "Skipped", file: "s.toml", build: null, status: "idle",
        milestones: 2, passed: 0, about: false, spent: 0, now: null, stones: [{id: "s1", title: "S one", done: false, now: false}]}]});
      road.here += 1; road.phase += 1; road.plans += 1;
      return r; }} : null);
    await until(() => q('.road .r-sign[data-f$=":Before"]'), 30000);
    out.cards = words(q(".road .r-cards"));
    out.kept = focus();
    out.pebbles = all(".road .r-peb").map(c => c.getAttribute("class").slice(6));
    const vb = q(".road .r-svg").viewBox.baseVal.width;
    out.walks = [parseFloat(q(".road .r-walker").style.left) / 100 * vb, +all(".road .r-peb")[2].getAttribute("cx")];
    all(".road .r-all .r-legrow")[1].click();
    out.stones = all("#m-text-b .stones li").map(li => li.className);
    q("#m-text [data-close]").click();
    tamper(u => /\\/api\\/projects$/.test(u) ? {edit: r => {
      const road = r.roads[0];  // on top of the change above: the plan left behind has no size, and a phase takes another's name
      Object.assign(road.phases[0].legs[0], {status: "planned", milestones: 0, about: true, stones: []});
      road.phases[3].title = "Booking"; road.unsized = 1; road.twice = ["a.toml"];
      return r; }} : null);
    await until(() => sign(':["Booking",2]'), 30000);
    all(".road .r-sign")[3].focus();
    out.figure = words(all(".road .r-fig")[1]);
    out.unsizedPhase = [words(all(".road .r-phase summary")[0]), !!all(".road .r-phase")[0].querySelector(".r-bar")];
    out.twice = all(".road .warnline").map(flat);
    out.spentBefore = q(".road .r-spent").textContent;
    tamper(u => /\\/api\\/projects$/.test(u) ? {edit: r => { r.roads[0].spent += 5; return r; }} : null);
    await until(() => q(".road .r-spent").textContent !== out.spentBefore, 30000);
    out.twin = focus();
"""
    out = drive(monkeypatch, tmp_path / "drive", site, "/", steps, budget=150000)  # four waits on the page's own polls
    assert re.fullmatch(r"Now Seats, holds and bookings stopped before the end "
                        r"Next Skipped 2 milestones, none built yet "
                        r"Due Before \d+ \w{3} \d{4}, tomorrow · the end of the phase", out["cards"]), out["cards"]
    assert out["kept"].endswith(':["Launch",1]'), "a phase added before it leaves the keyboard on the same sign"
    assert out["stones"] == ["", "t-ok", "", "", ""], "a milestone is done by its name, not by how many are"
    assert out["pebbles"][2:7] == ["t-warn", "t-ok", "t-todo", "t-todo", "t-todo"], "and so on the road"
    assert abs(out["walks"][0] - out["walks"][1]) < 0.5, "where the worker stands at the first not done"
    assert re.fullmatch(r"2 / \? milestones done · 1 plan not sized yet", out["figure"]), out["figure"]
    assert "0 of 1 plan built · 1 plan not sized yet" in out["unsizedPhase"][0] and out["unsizedPhase"][1] is False, \
        "a phase with a plan of no size has no full bar"
    assert out["twice"] == ["Named more than once on the road, counted at the first place: a.toml"]
    assert out["twin"].endswith(':["Booking",2]'), "of two phases of one name, the keyboard stays on the one it was on"


# ---------------------------------------------------------------- one build

@in_a_browser
def test_a_working_agent_is_shown_at_the_place_it_works_with_what_it_is_doing(site, demo):
    run = working(demo, model(1, "update_plan"), result(1, "update_plan"),
                  model(2, "bash", text="Running <b>the</b> suite", t=2.0),
                  {"t": 3, "type": "context", "action": "elide", "observations": 3})
    message(run, 2, 2, ("bash", {"command": "pytest -q <img src=x onerror=alert(1)>"}))
    page = dom(site + f"/p/{PLANES}")
    words = text_of(page)
    assert 'data-ready="project"' in page and 'data-mode="live"' in page and page.count("<h1") == 1
    assert re.search(r"the builder is running the tests · milestone 3 of 5, pass 1 of \d\.", words)
    assert page.count('<li class="stn ') == 6, "five milestones and the final gate"
    assert '<li class="stn running sel reached"' in page
    assert re.search(r'<button class="stg here busy"[^>]*data-k="build"', page)
    assert re.search(r'<button class="stg done"[^>]*data-k="task"', page)
    assert re.search(r'<button class="stg todo"[^>]*data-k="check"', page)
    assert re.search(r'<span class="worker builder[^"]*"[^>]*data-at="bench"', page), "at the test rig"
    assert not re.search(r'<span class="worker reviewer[^"]*"[^>]*data-at=', page), "nobody has reviewed it"
    assert re.search(r'<li class="spot p-bench[^"]* on', page) and page.count('<li class="spot ') == 6
    assert not re.search(r'<li class="spot p-(shelf|desk|window)[^"]* on', page)
    assert re.search(r'<span class="parcel[^"]*"[^>]*><b>3</b>', page), "the milestone's parcel is on the belt"
    assert page.count('<span class="art a-m-') == 5 and 'class="floor rolling"' in page
    assert len(re.findall(r'<g class="row done">', page)) == 0 and '<g class="row' in page
    assert 'class="buddy small b-claude r-builder mood-type"' in page
    assert ">Running the tests pytest -q &lt;img src=x onerror=a<" in page, "what it says, cut short"
    feed = part(page, 'id="feed"', "</ol>")
    assert feed.count('<li class="turn') == 2 and 'class="call p-bench going"' in feed
    assert "Running the tests" in text_of(feed) and "pytest -q" in text_of(feed)
    assert "Running &lt;b&gt;the&lt;/b&gt; suite" in feed and "<img src=x" not in page
    assert "Tidied its memory: 3 old results folded away." in text_of(feed)
    assert "builder pass 1" in words and re.search(r'<footer[^>]*id="deck"[^>]*hidden', page)
    assert "Replay" in text_of(part(page, 'class="phead"', "</header>")), "the replay starts from the log's header"
    cards = part(page, 'id="cards"', "</aside>")
    assert re.findall(r'data-k="(\w+)"', cards) == ["plan", "files", "check", "review", "you", "run"]
    assert "claude-sonnet-5-5" in text_of(cards) and "not run" in text_of(cards)


@in_a_browser
def test_a_reviewer_at_work_walks_the_floor_while_the_builder_waits(site, demo):
    working(demo, model(1, "read_file"), role="reviewer")
    message(demo / PLANES / "03-booking" / "review", 1, 1, ("read_file", {"path": "app/booking.py"}))
    page = dom(site + f"/p/{PLANES}")
    assert re.search(r'<button class="stg here busy"[^>]*data-k="review"', page)
    assert re.search(r'<span class="worker reviewer[^"]*"[^>]*data-at="shelf"', page)
    assert re.search(r'<span class="worker builder[^"]*idle[^"]*"[^>]*data-at="build"', page)
    assert "the reviewer is reading" in text_of(page) and ">Reading booking.py<" in page
    assert 'class="buddy small b-claude r-reviewer mood-look"' in page
    assert 'class="buddy small b- r-builder mood-sleep"' in page or "r-builder mood-sleep" in page


@in_a_browser
def test_a_build_with_nobody_on_it_says_why(site, demo):
    failed = dom(site + f"/p/{TIDE}", budget=20000)  # past its second look and third
    assert re.search(r'<button class="stg bad"[^>]*data-k="check"', failed) and 'data-mode="rest"' in failed
    assert "Failed at milestone 1 of 1: failed after 2 attempts" in text_of(failed)
    assert "06:21" in text_of(failed) and '<span class="lamp bad"' in failed
    assert re.search(r'<span class="worker builder[^"]*"[^>]*data-at="check"', failed) and "mood-sad" in failed
    check = part(failed, '<button class="card bad"', "</button>")
    assert 'data-k="check"' in check and "check exit 1" in text_of(check)
    beat(demo / PLANES, waiting={"until": time.time() + 600, "why": "usage limit reached",
                                 "wait": 1, "of": 3})
    asleep = text_of(dom(site + f"/p/{PLANES}", budget=20000))
    assert "Asleep until" in asleep and "usage limit reached (wait 1 of 3)" in asleep
    assert "It starts again by itself." in asleep, "the note is still there after later looks"
    gone = dom(site + "/p/no-such-build")
    assert gone.count("There is no build with this name here.") == 1 and gone.count("<h1") == 1


@in_a_browser
def test_the_final_gate_is_drawn_failed_running_passed_and_not_at_all(tmp_path, repo):
    p = project(tmp_path, plan(tmp_path, TWO), repo, Scripts(write("a.txt", "a\n"), BREAKS))
    assert p.run() == FAILED
    with serving(tmp_path) as at:
        url = at + "/p/state"
        failed = dom(url, budget=20000)
        assert "the finished work failed the final gate." in text_of(failed)
        assert '<li class="stn gate failed sel' in failed, "a build that ended at its gate opens on it"
        assert "milestone first" in text_of(failed) and "$ test -f a.txt" in text_of(failed)
        assert "the harness runs its checks itself" in text_of(failed)
        assert re.search(r'<button class="card bad"[^>]*data-k="gate"', failed)
        assert not re.search(r'<span class="worker \w+[^"]*"[^>]*data-at=', failed), "a gate has no worker"
        gate(tmp_path / "state", passed=None)
        beat(tmp_path / "state")
        running = dom(url)
        assert "Checking the finished work as a whole. The final gate is running." in text_of(running)
        assert '<li class="stn gate running sel' in running
        assert re.search(r'<button class="card live"[^>]*data-k="gate"', running)
        assert "running" in text_of(part(running, 'id="cards"', "</aside>"))
        (tmp_path / "state" / ALIVE).unlink()
        waiting = dom(url)
        assert "The final gate has not finished." in text_of(waiting)
        assert '<li class="stn gate stopped sel' in waiting
        assert re.search(r'<button class="card warn"[^>]*data-k="gate"', waiting), "nobody runs it: stopped"
        cards = text_of(part(waiting, 'id="cards"', "</aside>"))
        assert "stopped" in cards and "running" not in cards
        assert "here busy" not in part(waiting, 'id="line"', "</div>"), "its step is not drawn as at work"
        assert "…" not in part(waiting, '<li class="stn gate', "</li>") and "stopped" in part(waiting, '<li class="stn gate', "</li>")
        gate(tmp_path / "state", passed=True)
        passed = dom(url)
        assert "and the finished work passed the final gate." in text_of(passed)
        assert '<li class="stn gate passed' in passed
        assert '<span class="run ok">2 checks</span>' in passed
        gate(tmp_path / "state", drop=True)
        none = dom(url)
        assert "This build had no final gate" in text_of(none) and '<li class="stn gate' not in none
        assert none.count('<li class="stn ') == 2, "a gate that never ran is not drawn as one waiting"


@in_a_browser
def test_a_review_that_failed_is_drawn_as_no_review(site, demo):
    path = demo / PLANES / "state.json"
    state = json.loads(path.read_text())
    state["milestones"]["skeleton"]["reviews"][0].update(
        blocking=[], later=[], unusable="the model backend failed (transient)")
    path.write_text(json.dumps(state))
    page = dom(site + f"/p/{PLANES}#run:01-skeleton/review")
    assert re.search(r'<button class="run warn on"[^>]*title="Review round 1: the model backend failed', page)
    assert re.search(r'<button class="stg done warn"[^>]*data-k="review"', page)
    card = part(page, '<button class="card warn"', "</button>")
    assert 'data-k="review"' in card and "no review" in text_of(card)
    assert "the model backend failed (transient)" in text_of(card)
    assert "nothing to fix" not in text_of(card) and "found nothing" not in text_of(card)


@in_a_browser
def test_the_log_stays_where_it_is_read_and_follows_only_at_its_end(site, demo, monkeypatch, tmp_path):
    working(demo, model(1, "bash"))
    message(demo / PLANES / "03-booking" / "attempt-1", 1, 1, ("bash", {"command": "make build"}))
    out = drive(monkeypatch, tmp_path / "drive", site, f"/p/{PLANES}", """
    await until(() => d().documentElement.dataset.mode === "live" && all("#feed li.turn").length >= 1);
    const box = q(".pane .scroll"), turns = () => all("#feed li.turn").length;
    box.style.height = "160px"; box.style.flex = "none";
    let n = 100;
    const long = k => ({turn: k, t: k, text: "Turn " + k + " " + "words ".repeat(40), calls: []});
    tamper(u => !/\\/runs\\//.test(u) ? null : /03-booking/.test(u) ? {edit: r => { n += 1; r.turns = (r.turns || []).concat([long(n)]); return r; }}
      : {edit: r => { r.turns = (r.turns || []).concat([...Array(12).keys()].map(i => long(500 + i))); return r; }});
    await until(() => turns() >= 6, 60000);
    box.scrollTop = 0;
    let seen = turns();
    await until(() => turns() >= seen + 2, 60000);
    out.up = box.scrollTop;
    box.scrollTop = box.scrollHeight;
    seen = turns();
    await until(() => turns() >= seen + 2, 60000);
    out.end = box.scrollHeight - box.scrollTop - box.clientHeight;
    out.deck = {hidden: q("#deck").hidden, acts: flat(q("#acts"))};
    all(".stn")[0].querySelector("button.run").click();
    await until(() => d().documentElement.dataset.mode === "rest" && /Back to live/.test(flat(q("#acts"))) && turns() >= 12);
    box.scrollTop = 0;
    out.past = box.scrollHeight - box.clientHeight;
    button("#acts", /Back to live/).click();
    await until(() => d().documentElement.dataset.mode === "live");
    seen = turns();
    await until(() => turns() >= seen + 2, 60000);
    out.back = box.scrollHeight - box.scrollTop - box.clientHeight;
    q("button.run.live").click();
    await until(() => /Back to live/.test(flat(q("#acts"))) && turns() >= 12);
    box.scrollTop = 0;
    button("#acts", /Back to live/).click();
    seen = turns();
    await until(() => turns() >= seen + 2, 60000);
    out.same = box.scrollHeight - box.scrollTop - box.clientHeight;
"""
                , budget=150000)
    assert out["up"] == 0, "scrolled up to read, the log stays there"
    assert out["end"] < 80, "read at its end, it follows"
    assert out["deck"] == {"hidden": True, "acts": "Replay"}
    assert out["past"] > 400 and out["back"] < 80, "back to live, the log is read from its end again"
    assert out["same"] < 80, "back to live from the run at work itself, too"


@in_a_browser
def test_a_long_live_run_that_drops_its_oldest_turns_leaves_the_reader_where_they_are(site, demo, monkeypatch, tmp_path):
    working(demo, model(1, "bash"))
    message(demo / PLANES / "03-booking" / "attempt-1", 1, 1, ("bash", {"command": "make build"}))
    out = drive(monkeypatch, tmp_path / "drive", site, f"/p/{PLANES}", """
    await until(() => d().documentElement.dataset.mode === "live" && all("#feed li.turn").length >= 1);
    const box = q(".pane .scroll"), turns = () => all("#feed li.turn").length;
    box.style.height = "160px"; box.style.flex = "none";
    let n = 9000, bulk = false;
    const one = k => ({turn: k, t: k, text: "Turn " + k, calls: []});
    tamper(u => /\\/runs\\/.*03-booking/.test(u) ? {edit: r => {
      const add = bulk ? [] : [...Array(5480).keys()].map(i => one(10 + i)); bulk = true; n += 1;
      r.turns = (r.turns || []).concat(add, [one(n)]); return r; }} : null);
    await until(() => turns() >= 200, 60000);
    box.scrollTop = 0;
    out.before = n;
    await until(() => n >= 9022, 120000);
    const seen = n;
    await until(() => n >= seen + 2, 60000);
    out.after = n; out.top = box.scrollTop;
"""
                , budget=240000)
    assert out["before"] < 9010 and out["after"] >= 9024, "the oldest turns were dropped while the reader was up"
    assert out["top"] == 0, "scrolled up to read, the log stays there when its oldest turns go"


@in_a_browser
def test_a_link_opens_the_run_it_names(site, demo):
    working(demo, model(1, "bash"))
    message(demo / PLANES / "03-booking" / "attempt-1", 1, 1, ("bash", {"command": "make build"}))
    live = dom(site + f"/p/{PLANES}#run:03-booking/attempt-1")
    assert 'data-mode="live"' in live and "make build" in text_of(part(live, 'id="feed"', "</ol>"))
    assert re.search(r'<span class="tty"[^>]*><span>\$ make build</span><i class="cur">', live), "the screen shows the command"
    old = dom(site + f"/p/{PLANES}#run:02-flights/attempt-1")
    assert 'data-mode="rest"' in old and "Replay from this run" in text_of(old)
    assert re.search(r'<button class="run bad on"[^>]*>B1<', old) and "builder pass 1" in text_of(old)
    assert "Back to live" in text_of(old), "a way back to the agent at work"
    assert part(old, 'id="feed"', "</ol>").count('<li class="turn') >= 3
    wrong = dom(site + f"/p/{PLANES}#run:09-nothing/attempt-1")
    assert 'data-mode="live"' in wrong, "a run that is not there changes nothing"


# ---------------------------------------------------------------- the page in use

PLACES = {"shelf", "board", "desk", "terminal", "bench", "window"}


@in_a_browser
def test_a_finished_build_is_played_again_and_can_be_paused_moved_sped_up_and_left(site, demo,
                                                                                    monkeypatch, tmp_path):
    out = drive(monkeypatch, tmp_path / "drive", site, f"/p/{PLANES}#replay", """
    await until(() => d().documentElement.dataset.mode === "replay" && all("#feed li.turn").length >= 2);
    out.playing = snap();
    button("#deck", /Pause/).click();
    out.paused = snap(); await sleep(4000); out.still = snap();
    const range = q("#deck input[type=range]");
    range.value = range.max; range.dispatchEvent(new Event("input", {bubbles: true}));
    out.sought = snap(); await sleep(3000); out.soughtStill = snap();
    button("#deck", /The next run/).click(); out.next = snap();
    button("#deck", /The run before/).click(); out.back = snap();
    for (let i = 0; i < 3; i++) button("#deck", /Speed/).click();
    out.speed = flat(button("#deck", /Speed/));
    button("#deck", /Play/).click();
    const been = new Set();
    out.ended = await until(() => { been.add(q(".worker.builder").dataset.at); return /reached the end/.test(flat(q("#say"))); }, 120000);
    out.been = [...been];
    out.end = snap();
    button("#deck", /Play again/).click(); await sleep(400);
    out.again = snap();
    button("#deck", /Leave/).click();
    out.left = snap(); await sleep(5000); out.leftStill = snap();
""", budget=200000)
    playing = out["playing"]
    assert playing["mode"] == "replay" and playing["pill"] == "replay" and playing["hash"] == "#replay"
    assert playing["say"].startswith("Replaying milestone 1 of 5: builder pass 1, turn ")
    assert playing["at"] in PLACES | {"build"} and playing["rev"] == "", "nobody has reviewed it yet"
    assert playing["later"] >= 4 and "Pause" in playing["deck"]
    assert "milestones 0/5" in playing["facts"] and "spent so far" in playing["facts"]
    assert out["paused"]["turns"] == playing["turns"] and "Play" in out["paused"]["deck"]
    assert out["still"] == out["paused"], "a paused replay leaves nothing waiting to move it"
    assert re.search(r"turn (\d+) of \1\.$", out["sought"]["say"]), out["sought"]["say"]
    assert out["soughtStill"] == out["sought"]
    assert "Run 2 of 5" in out["next"]["deck"] and out["next"]["turns"] == 0
    assert out["next"]["say"].startswith("Replaying milestone 1 of 5: review round 1, turn 0 of")
    assert out["next"]["rev"] == "review" and out["next"]["at"] == "build" and out["next"]["on"] == "R1"
    assert "Run 1 of 5" in out["back"]["deck"] and out["back"]["at"] == "build" and out["back"]["rev"] == ""
    assert out["speed"] == "8×" and out["ended"] is True
    assert len(PLACES & set(out["been"])) >= 3 and {"check", "save"} <= set(out["been"]), out["been"]
    end = out["end"]
    assert end["say"] == "The replay has reached the end of the build." and "Play again" in end["deck"]
    assert end["later"] == 0 and end["at"] == "save" and "milestones 2/5" in end["facts"]
    spent = re.search(r"spent so far (\S+)", end["facts"]).group(1)
    assert f"spent {spent}" in out["left"]["facts"], "the replay ends on what the build cost"
    assert out["again"]["say"].startswith("Replaying milestone 1 of 5: builder pass 1")
    assert "Pause" in out["again"]["deck"]
    assert out["left"]["mode"] == "rest" and out["left"]["hash"] == "" and out["left"]["pill"] != "replay"
    assert apart_from(out["leftStill"], "facts") == apart_from(out["left"], "facts"), \
        "nothing moves after the replay was left"


@in_a_browser
def test_a_replay_shows_each_step_as_it_was_then_not_as_it_ended(site, demo, monkeypatch, tmp_path):
    out = drive(monkeypatch, tmp_path / "drive", site, f"/p/{PLANES}#replay:02-flights/attempt-1", """
    await until(() => d().documentElement.dataset.mode === "replay" && all("#feed li.turn").length >= 1);
    button("#deck", /Pause/).click();
    const line = () => Object.fromEntries(all("#line .stg").map(b => [b.dataset.k, b.className.replace("stg ", "") + ": " + flat(b.querySelector("small"))]));
    const card = k => flat(q('#cards .card[data-k="' + k + '"]'));
    const spots = () => Object.fromEntries(all(".spot").map(s => [s.dataset.p, Number(flat(s.querySelector("b")))]));
    out.first = {snap: snap(), line: line(), check: card("check"), keys: all("#cards .card").map(c => c.dataset.k)};
    const range = q("#deck input[type=range]");
    range.value = "1"; range.dispatchEvent(new Event("input", {bubbles: true})); out.one = spots();
    range.value = range.max; range.dispatchEvent(new Event("input", {bubbles: true})); out.all = spots();
    button("#deck", /The next run/).click();
    out.second = {snap: snap(), line: line(), check: card("check"), spots: spots()};
    button("#deck", /The next run/).click();
    out.review = {snap: snap(), line: line(), check: card("check")};
""")
    first, second, review = out["first"], out["second"], out["review"]
    assert first["snap"]["say"].startswith("Replaying milestone 2 of 5: builder pass 1")
    assert first["snap"]["hash"] == "#replay:02-flights/attempt-1"
    assert first["line"]["build"] == "here busy: 1 pass" and first["line"]["check"] == "todo: not run"
    assert "not run" in first["check"] and first["keys"] == ["plan", "files", "check", "review", "run"]
    assert sum(out["all"].values()) > sum(out["one"].values()) > 0, "the places fill as the run goes"
    assert sum(second["spots"].values()) == 0, "a run not yet played has been nowhere"
    assert second["line"]["build"] == "here busy: 2 passes"
    assert second["line"]["check"].startswith("todo: check exit 1"), "the first pass failed its check"
    assert "pass 1" in second["check"] and "check exit 1" in second["check"]
    assert review["line"]["review"] == "here busy: reading the work"
    assert review["line"]["check"].startswith("done: check exit 0") and review["line"]["save"] == "todo: not saved"
    assert review["snap"]["rev"] == "review" and review["snap"]["at"] == "build"


@in_a_browser
def test_stations_runs_steps_cards_and_the_bar_answer_a_click(site, demo, monkeypatch, tmp_path):
    out = drive(monkeypatch, tmp_path / "drive", site, f"/p/{PLANES}", """
    const open = k => { q('#cards .card[data-k="' + k + '"]').click(); const s = sheet(); q("#m-text [data-close]").click(); return s; };
    out.start = snap();
    all(".stn .node")[0].click(); out.station = snap();
    q('#line .stg[data-k="save"]').click(); out.saved = sheet(); q("#m-text [data-close]").click();
    all(".stn")[0].querySelector("button.run").click(); out.run = snap();
    await until(() => all("#feed li.turn").length >= 3);
    out.feed = all("#feed li.turn").length;
    q('#line .stg[data-k="task"]').click(); out.task = sheet();
    q("#m-text [data-close]").click(); out.closed = q("#m-text").open;
    q('#line .stg[data-k="save"]').click(); out.save = sheet(); q("#m-text [data-close]").click();
    q('#line .stg[data-k="check"]').click(); out.step = sheet(); q("#m-text [data-close]").click();
    out.cards = {plan: open("plan"), files: open("files"), check: open("check"), review: open("review"), you: open("you"), run: open("run")};
    q(".who").click(); out.who = sheet(); q("#m-text [data-close]").click();
    q("#foryou").click(); out.foryou = sheet(); q("#m-text [data-close]").click();
    all(".stn")[0].querySelectorAll("button.run")[1].click(); out.reviewed = open("review");
    all(".stn.gate .node")[0].click(); out.gate = {snap: snap(), cards: flat(q("#cards")), sheet: open("gate")};
    f.contentWindow.location.hash = "#run:02-flights/attempt-2";
    await until(() => /pass 2/.test(flat(q(".who"))));
    out.linked = snap();
    out.menu = all("#here .menu a").map(a => a.getAttribute("href"));
    const theme = () => d().documentElement.dataset.theme;
    q("#open-settings").click(); out.themes = [theme()]; q('[data-theme-choice="light"]').click(); out.themes.push(theme());
    q('[data-theme-choice="dark"]').click(); q('#settings').close(); out.themes.push(theme());
""")
    assert out["start"]["mode"] == "rest" and out["start"]["hash"] == ""
    assert "review round 1" in out["station"]["who"] and out["station"]["at"] == "save"
    assert out["station"]["rev"] == "review", "the reviewer of a reviewed milestone is on the floor too"
    assert out["run"]["hash"] == "#run:01-skeleton/attempt-1" and "builder pass 1" in out["run"]["who"]
    assert out["run"]["on"] == "B1" and "Replay from this run" in out["run"]["deck"] and out["feed"] >= 3
    task = out["task"]
    assert task["open"] is True and "The task" in task["body"] and "Done when" in task["body"]
    assert re.search(r"\d+ protected paths? · a failed check is tried again, up to \d+ times?", task["body"])
    assert out["closed"] is False
    assert out["saved"]["title"].startswith("Saved as "), "the milestone as it is now"
    assert out["save"]["title"] == "Not saved yet at this point", "and as it stood when its first pass ended"
    cards = out["cards"]
    assert all(c["open"] for c in cards.values())
    assert cards["plan"]["title"] == "The agent's plan" and "Read the spec" in cards["plan"]["body"]
    assert re.fullmatch(r"\d+ files? touched", cards["files"]["title"]) and "read" in cards["files"]["body"]
    assert cards["check"]["title"].startswith("Done-check") and "passed in" in cards["check"]["body"]
    assert out["step"]["title"] == cards["check"]["title"], "the step of the floor opens the same card"
    assert cards["review"]["title"] == "Review: not yet", "the first pass is shown as it stood: not reviewed yet"
    assert "Round 1" not in cards["review"]["body"] and "Round 1" in out["reviewed"]["body"]
    assert out["reviewed"]["title"].startswith("Review: ") and out["reviewed"]["title"] != "Review: not yet"
    assert re.fullmatch(r"\d+ things? for you", cards["you"]["title"])
    assert "context tier T4" in cards["run"]["body"] and out["who"]["title"] == cards["run"]["title"]
    assert re.fullmatch(r"\d+ things? for you", out["foryou"]["title"]) and "app/skeleton.py:12" in out["foryou"]["body"]
    assert "not yet" in out["gate"]["cards"] and "It runs after the last milestone." in out["gate"]["cards"]
    assert out["gate"]["sheet"]["title"] == "The final gate" and "It has not run." in out["gate"]["sheet"]["body"]
    assert out["gate"]["snap"]["at"] == "" and out["gate"]["snap"]["rev"] == "", "a gate has no worker"
    assert "builder pass 2" in out["linked"]["who"] and out["linked"]["on"] == "B2"
    assert f"/p/{TIDE}" in out["menu"] and out["menu"][-1] == "/"
    assert out["themes"] == ["dark", "light", "dark"]


@in_a_browser
def test_a_card_left_open_goes_on_showing_what_is_true_now(site, demo, monkeypatch, tmp_path):
    out = drive(monkeypatch, tmp_path / "drive", site, f"/p/{PLANES}#replay:01-skeleton/attempt-1", """
    await until(() => d().documentElement.dataset.mode === "replay" && all("#feed li.turn").length >= 1);
    button("#deck", /Pause/).click();
    const range = q("#deck input[type=range]");
    range.value = "1"; range.dispatchEvent(new Event("input", {bubbles: true}));
    q('#cards .card[data-k="files"]').click();
    out.before = sheet();
    range.value = range.max; range.dispatchEvent(new Event("input", {bubbles: true}));
    out.after = sheet();
    q("#m-text [data-close]").click();
    range.value = "1"; range.dispatchEvent(new Event("input", {bubbles: true}));
    out.shut = sheet();
""")
    count = lambda s: int(re.match(r"(\d+) files? touched", s["title"]).group(1))  # noqa: E731
    assert out["before"]["open"] and out["after"]["open"] and count(out["after"]) > count(out["before"])
    assert out["shut"]["open"] is False and out["shut"]["title"] == out["after"]["title"], \
        "a card that was closed is left as it was"


# ---------------------------------------------------------------- what the page is made of

def test_the_page_puts_run_text_on_screen_as_text_never_as_markup():
    for source in [*FEATURES.glob("*.js*"), *FEATURES.glob("*.tsx"), server.STATIC / "theme.js"]:
        name = source.name
        text = source.read_text()
        assert "dangerouslySetInnerHTML" not in text
        for line in text.splitlines():
            if "innerHTML" in line:  # only the page's own drawings, kept in two tables
                assert re.search(r"innerHTML = (ICON\[name\] \|\| \"\"|ART\.buddy|ART\[name\] \|\| \"\");", line), line
            assert "insertAdjacentHTML" not in line and "document.write" not in line
            assert "outerHTML" not in line and "eval(" not in line
            assert "querySelector(\"#\" +" not in line and "querySelector('#' +" not in line
            for way in ("createContextualFragment", "DOMParser", "setHTMLUnsafe", "srcdoc", "cssText",
                        'setAttribute("style"', 'setAttribute("href"', "new Function", "javascript:"):
                assert way not in line, f"{name}: {way}"
        # a style an element is given is a width worked out from numbers; a link is one of the page's own paths
        assert all(s.startswith(('"width:" + Math.round(', '"--x:" + (Math.random()'))
                   for s in re.findall(r"\bstyle: (.{24})", text)), name
        assert all(s.startswith('"/') for s in re.findall(r"\bhref: (.{3})", text)), name
        for table in re.findall(r"var (?:ICON|ART) = \{(.*?)\n  \};", text, re.S):
            assert not re.search(r"['\"] \+ (?!\n?\s*')", table), "a drawing built from a variable"
    assert "innerHTML" not in (FEATURES / "room.js").read_text()
    page = (server.STATIC / "index.html").read_text()
    assert "<script>" not in page and "onclick" not in page and "style=" not in page
    assert re.findall(r'<script src="([^"]+)"', page) == ["/theme.js", "/app.js"]
    assert re.findall(r'<link rel="stylesheet" href="([^"]+)"', page) == ["/room.css", "/buddy.css", "/app.css", "/settings.css"]


def test_every_file_the_page_asks_for_is_served_and_nothing_else(site):
    import urllib.error
    import urllib.request
    for name in ("index.html", "workspace.html"):
        page = (server.STATIC / name).read_text()
        for path in re.findall(r'(?:src|href)="(/[\w.]+\.(?:js|css))"', page):
            with urllib.request.urlopen(site + path, timeout=5) as r:
                assert r.status == 200 and len(r.read()) > 200, path
    assert sorted(p.name for p in server.STATIC.iterdir()) == [
        "app.css", "app.js", "buddy.css", "index.html", "lintel.svg", "live.js", "room.css",
        "settings.css", "theme.js", "workspace.css", "workspace.html"]
    for old in ("/watch.js", "/stage.js", "/watch.css", "/stage.css", "/live.js",
                "/_dev/live.js", "/_dev/assets"):
        with pytest.raises(urllib.error.HTTPError):
            urllib.request.urlopen(site + old, timeout=5)


def test_every_class_the_script_gives_a_part_has_a_style():
    css = "".join((server.STATIC / n).read_text() for n in ("room.css", "buddy.css", "app.css"))
    styled = set(re.findall(r"\.([a-zA-Z][\w-]*)", re.sub(r"\{[^{}]*\}", "{}", css)))
    script = (FEATURES / "room.js").read_text()
    named = set()
    for sel in re.findall(r'\bh\("([a-z0-9]+(?:\.[\w-]+)+)["\s]', script):
        named.update(sel.split(".")[1:])
    stems = {n for n in named if n.endswith("-")}  # the start of a name the script finishes, as in p-desk
    plain = {"gate", "mono"}  # marks with no look of their own
    assert named - stems - styled - plain == set(), "named in room.js, styled nowhere"
    assert all(any(s.startswith(stem) and s != stem for s in styled) for stem in stems), stems


@in_a_browser
def test_every_page_fits_a_phone(site, demo):
    working(demo, model(1, "bash"))
    out = subprocess.run(
        ["python3", str(server.KIT / "audit.py"), site, "/", f"/p/{PLANES}", f"/p/{TIDE}",
         f"/p/{PLANES}#replay", "/p/no-such-build"], capture_output=True, text=True, timeout=300)
    assert out.returncode == 0, out.stdout + out.stderr


# ---------------------------------------------------------------- what an outside review found in the page

def money(n: float) -> str:
    return "$" + (f"{n:.2f}" if n < 10 else f"{n:.1f}" if n < 100 else f"{n:.0f}")


def spent_on(demo: Path, pid: str) -> float:
    """What the list of builds says a build has cost: its state's sum, to the cent."""
    return round(json.loads((demo / pid / "state.json").read_text())["spent_usd"], 2)


def copy_of(demo: Path, source: str, name: str, **said) -> Path:
    """A build like `source` under another name, with runs of its own."""
    shutil.copytree(demo / source, demo / name)
    path = demo / name / "state.json"
    state = json.loads(path.read_text().replace(source, name))
    state.update(name=name, **said)
    path.write_text(json.dumps(state))
    return demo / name


def towers(page: str, of: str = "") -> list[str]:
    return [b for b in re.findall(r'<button class="stack.*?</button>', page, re.S) if of in b]


@in_a_browser
def test_a_build_a_repository_or_a_file_named_like_a_part_of_the_language_is_only_a_name(site, demo):
    copy_of(demo, TIDE, "constructor", workspace="constructor")
    copy_of(demo, TIDE, "toString", workspace="~/code/constructor")
    page = dom(site + "/")
    assert page.count('<section class="proj"') == 4 and 'href="/p/constructor"' in page
    assert 'href="/p/toString"' in page and "reading" not in text_of(page)
    assert len(towers(page)) == 8, "each of the four builds has its towers"
    run = working(demo, model(1, "read_file", "write_file", "read_file"))
    message(run, 1, 1, ("read_file", {"path": "constructor"}),
            ("write_file", {"path": "__proto__", "content": "x"}), ("read_file", {"path": "toString"}))
    card = part(dom(site + f"/p/{PLANES}"), 'data-k="files"', "</button>")
    assert "<b>3</b>" in card, "three files, whatever they are called"
    assert all(name in text_of(card) for name in ("constructor", "__proto__", "toString"))


@in_a_browser
def test_a_card_left_open_when_the_gate_takes_over_breaks_nothing(site, demo, monkeypatch, tmp_path):
    out = drive(monkeypatch, tmp_path / "drive", site, f"/p/{PLANES}", r"""
    q('#cards .card[data-k="check"]').click();
    out.read = await until(() => !/Reading what it said/.test(sheet().body));  // the run's log may come a moment late
    out.before = sheet();
    tamper(u => one.test(u) ? {edit: p => {
      p.stones.forEach(s => { s.status = "passed"; s.stage = "save"; });
      p.status = "running"; p.agents = []; p.final = {state: "checking", commit: "abc1234", checks: []};
      return p; }} : null);
    await sleep(9000);
    const mark = asked.length;
    out.after = sheet(); out.say = flat(q("#say")); out.cards = all("#cards .card").map(c => c.dataset.k);
    await sleep(7000);
    out.looks = asked.slice(mark).filter(u => one.test(u)).length;
    q("#m-text [data-close]").click();
    q('#cards .card[data-k="gate"]').click(); out.gate = sheet();
""")
    assert out["read"] is True and out["before"]["open"] and out["before"]["title"].startswith("Done-check")
    assert "The final gate is running." in out["say"] and out["cards"] == ["gate", "you"]
    assert out["after"] == out["before"], "what it showed is left as it was"
    assert out["looks"] >= 2, "the page goes on asking"
    assert out["gate"]["title"] == "The final gate" and "Running now." in out["gate"]["body"]


@in_a_browser
def test_in_a_replay_the_feed_the_floor_and_the_cards_agree_on_how_far_it_has_got(site, demo, monkeypatch,
                                                                                tmp_path):
    out = drive(monkeypatch, tmp_path / "drive", site, f"/p/{PLANES}#replay:02-flights/attempt-1", r"""
    const turns = () => all("#feed li.turn"), calls = () => all("#feed .call");
    const tally = () => all(".spot .plate b").reduce((n, b) => n + Number(flat(b)), 0);
    const files = () => Number(flat(q('#cards .card[data-k="files"] b')));
    const named = () => new Set(calls().filter(c => /^(Reading|Editing|Writing)$/.test(flat(c.querySelector(".v"))))
      .map(c => flat(c.querySelector(".a")))).size;
    out.read = await until(() => !isNaN(files()));  // until the run's log has come the card says it is reading
    out.seen = [];
    out.ended = await until(() => {
      const last = turns().slice(-1)[0];
      out.seen.push([turns().length, calls().length, tally(), files(), named(), last ? last.querySelectorAll(".call").length : 0]);
      return /the done-check/.test(flat(q("#say")));
    }, 60000);
""", budget=120000)
    seen = out["seen"]
    assert out["read"] is True and out["ended"] is True and seen[-1][0] == 10
    assert all(s[1] == s[2] for s in seen), "the feed shows the calls the floor has counted, and no more"
    off = [s for s in seen if s[3] != s[4]]
    assert not off, f"the files card counts the files the feed has shown: {off[:3]} of {len(seen)}"
    assert [3, 1] in [[s[0], s[5]] for s in seen], "a turn with two stops is shown one stop at a time"
    assert [3, 3] in [[s[0], s[5]] for s in seen]


@in_a_browser
def test_a_replay_moved_back_shows_nothing_that_came_later(site, demo, monkeypatch, tmp_path):
    out = drive(monkeypatch, tmp_path / "drive", site, f"/p/{PLANES}", r"""
    tamper(u => /runs\/02-flights\/attempt-1/.test(u) ? {edit: r => { (r.turns || []).forEach(t => { if (t.turn === 2) t.calls = []; }); return r; }} : null);
    f.contentWindow.location.hash = "#replay:02-flights/attempt-1";
    await until(() => d().documentElement.dataset.mode === "replay" && all("#feed li.turn").length >= 1);
    button("#deck", /Pause/).click();
    const plan = () => flat(q('#cards .card[data-k="plan"]'));
    seek(0); out.start = {plan: plan(), at: where("builder")};
    q('#cards .card[data-k="plan"]').click(); out.sheet = sheet(); q("#m-text [data-close]").click();
    q('#line .stg[data-k="save"]').click(); out.save = sheet(); q("#m-text [data-close]").click();
    q('#line .stg[data-k="build"]').click(); out.build = sheet(); q("#m-text [data-close]").click();
    seek("max"); out.end = {plan: plan(), at: where("builder")};
    q('#cards .card[data-k="plan"]').click(); out.endSheet = sheet(); q("#m-text [data-close]").click();
    seek(2); out.thinking = {at: where("builder"), says: flat(q(".worker.builder .says"))};
    seek(1); out.one = plan();
""")
    assert "none" in out["start"]["plan"] and "It has not written a plan yet." in out["start"]["plan"]
    assert out["start"]["at"] == "build" and "not written a plan yet at this point" in out["sheet"]["body"]
    assert out["save"]["title"] == "Not saved yet at this point" and "Saved as" not in out["save"]["title"]
    assert "closing summary appears here" in out["save"]["body"], "what was saved later is not told at turn zero"
    assert "at work at this point" in out["build"]["body"] and "check exit" not in out["build"]["body"]
    assert re.search(r"\d of 5", out["end"]["plan"]) and "As the run left it" not in out["end"]["plan"], \
        "no plan was written after the last one shown, so the plan held is the plan as it stood"
    assert out["endSheet"]["title"] == "The agent's plan, as it stood then"
    assert "Every step is done" not in out["end"]["plan"] and out["end"]["at"] == "desk"
    assert out["thinking"] == {"at": "board", "says": "Thinking"}, "it stands where it last was, not where it will be"
    assert re.search(r"0 of 5", out["one"]) and "As the run left it" not in out["one"], (
        "the run says what each call wrote, so the plan after the first turn is the plan as it stood")


@in_a_browser
def test_a_replay_shows_the_plan_each_call_wrote_when_the_run_says_what_it_was(site, demo, monkeypatch, tmp_path):
    out = drive(monkeypatch, tmp_path / "drive", site, f"/p/{PLANES}", r"""
    const steps = done => [{content: "Alpha step", status: done ? "completed" : "in_progress", active: "Doing alpha"},
      {content: "Beta step", status: done ? "in_progress" : "pending", active: "Doing beta"}];
    tamper(u => /runs\/02-flights\/attempt-1/.test(u) ? {edit: r => { (r.turns || []).forEach(t => t.calls.forEach(c => {
      if (c.name === "update_plan") c.plan = steps(t.turn > 1); })); return r; }} : null);
    f.contentWindow.location.hash = "#replay:02-flights/attempt-1";
    await until(() => d().documentElement.dataset.mode === "replay" && all("#feed li.turn").length >= 1);
    button("#deck", /Pause/).click();
    const plan = () => flat(q('#cards .card[data-k="plan"]'));
    const rows = () => all(".spot.p-board .row").map(r => r.getAttribute("class")).join();
    seek(1); out.one = plan(); out.rows1 = rows();
    q('#cards .card[data-k="plan"]').click(); out.sheet = sheet(); q("#m-text [data-close]").click();
    seek(3); out.three = plan(); out.rows3 = rows();
""")
    assert "0 of 2" in out["one"] and "Doing alpha" in out["one"] and "As the run left it" not in out["one"]
    assert "1 of 2" in out["three"] and "Doing beta" in out["three"]
    assert out["sheet"]["title"] == "The agent's plan, as it stood then" and "Beta step" in out["sheet"]["body"]
    assert "doing" in out["rows1"] and "done" not in out["rows1"] and "done" in out["rows3"], "the board on the floor too"


@in_a_browser
def test_a_run_picked_from_the_track_is_shown_as_the_milestone_stood_then(site, demo, monkeypatch, tmp_path):
    out = drive(monkeypatch, tmp_path / "drive", site, f"/p/{PLANES}", r"""
    const again = (e, more) => Object.assign(JSON.parse(JSON.stringify(e)), more);
    tamper(u => one.test(u) ? {edit: p => {
      const s = p.stones[0], b = s.runs[0], r = s.runs[1];
      s.runs = [b, again(r, {blocking: [{where: "app/a.py:1", problem: "It breaks", evidence: "seen"}]}),
        again(b, {n: 2, name: "attempt-2", verdict: "check exit 0 the second time"}), again(r, {n: 2, name: "review-2", later: []})];
      return p; }} : null);
    await sleep(9000);
    const card = k => flat(q('#cards .card[data-k="' + k + '"]'));
    const pills = () => all(".stn")[0].querySelectorAll("button.run");
    const line = () => Object.fromEntries(all("#line .stg").map(b => [b.dataset.k, b.className.replace("stg ", "") + ": " + flat(b.querySelector("small"))]));
    const floor = () => ({line: line(), at: where("builder"), rev: where("reviewer"), says: flat(q(".worker.builder .says"))});
    await until(() => pills().length === 4);
    pills()[0].click(); out.b1 = floor();
    q('#line .stg[data-k="save"]').click(); out.b1save = sheet(); q("#m-text [data-close]").click();
    q('#line .stg[data-k="build"]').click(); out.b1build = sheet(); q("#m-text [data-close]").click();
    pills()[1].click(); out.r1 = {check: card("check"), review: card("review"), on: snap().on, floor: floor()};
    pills()[3].click(); out.r2 = {check: card("check"), review: card("review"), on: snap().on, floor: floor()};
""")
    b1, r1, r2 = out["b1"], out["r1"]["floor"], out["r2"]["floor"]
    assert b1["line"]["check"].startswith("here: ") and "second time" not in b1["line"]["check"]
    assert b1["line"]["review"] == "todo: not yet" and b1["line"]["save"] == "todo: not saved"
    assert b1["line"]["build"] == "done: 1 pass" and b1["at"] == "check" and b1["rev"] == "", "nobody had reviewed it yet"
    assert out["b1save"]["title"] == "Not saved yet at this point" and "Pass 2" not in out["b1build"]["body"]
    assert r1["line"]["review"] == "here: 1 sent back" and r1["line"]["save"] == "todo: not saved"
    assert r1["at"] == "build" and r1["rev"] == "review" and r1["line"]["build"] == "done: 1 pass"
    assert r2["line"]["save"].startswith("done: ") and r2["line"]["build"] == "done: 2 passes"
    assert r2["line"]["check"].startswith("done: ") and r2["at"] == "save", "the last run is the milestone as it is"
    assert out["r1"]["on"] == "R1" and out["r2"]["on"] == "R2"
    assert "pass 1" in out["r1"]["check"] and "second time" not in out["r1"]["check"]
    assert "1 sent back" in out["r1"]["review"] and "It breaks" in out["r1"]["review"]
    assert "pass 2" in out["r2"]["check"] and "second time" in out["r2"]["check"]
    assert "sent back" not in out["r2"]["review"]


@in_a_browser
def test_a_replay_tells_how_the_gate_ended_only_when_it_has_got_there(tmp_path, repo, monkeypatch):
    p = project(tmp_path, plan(tmp_path, TWO), repo, Scripts(write("a.txt", "a\n"), BREAKS))
    assert p.run() == FAILED
    with serving(tmp_path) as at:
        out = drive(monkeypatch, tmp_path / "drive", at, "/p/state#replay", r"""
    await until(() => d().documentElement.dataset.mode === "replay");
    const gate = () => ({cls: q(".stn.gate").className, chip: flat(q(".stn.gate .runs")), label: q(".stn.gate .node").getAttribute("aria-label")});
    out.during = gate();
    for (let i = 0; i < 3; i++) button("#deck", /Speed/).click();
    out.ended = await until(() => /reached the end/.test(flat(q("#say"))), 120000);
    out.after = gate(); out.say = flat(q("#say"));
""", budget=200000)
    assert "pending" in out["during"]["cls"] and out["during"]["chip"] == "not yet"
    assert out["during"]["label"] == "The final gate: not run"
    assert out["ended"] is True and "failed" in out["after"]["cls"] and re.fullmatch(r"\d/\d", out["after"]["chip"])
    assert out["say"].endswith("The finished work then failed the final gate.")


@in_a_browser
def test_a_cost_nobody_knows_is_never_said_as_a_sum(site, demo, monkeypatch, tmp_path):
    path = demo / PLANES / "state.json"
    state = json.loads(path.read_text())
    state["cost_unknown"] = True
    first, second = state["milestones"]["skeleton"], state["milestones"]["flights"]
    for rec in first["attempts"] + first["reviews"]:
        rec["cost_usd"] = None
    second["attempts"][0]["cost_usd"] = None
    known = money(second["attempts"][1]["cost_usd"] + second["reviews"][0]["cost_usd"]) + "+"
    path.write_text(json.dumps(state))
    spent, other = spent_on(demo, PLANES), spent_on(demo, TIDE)
    page = dom(site + "/")
    labels = [html.unescape(x) for x in re.findall(r'<button class="stack[^>]*aria-label="([^"]*)"', towers_of(page))]
    assert labels[0].endswith(", cost not known") and labels[1].endswith(", " + known), labels
    assert "$0.00" not in " ".join(labels), "a sum that is not known is not nothing"
    words = text_of(page)
    assert f"spent {money(spent + other)}+" in words, "the page's own total says it misses a part"
    assert f"{money(spent)}+ spent" in words and f"· {money(spent)}+ ·" in words
    assert f"spent {money(spent)}+" in text_of(dom(site + f"/p/{PLANES}"))
    out = drive(monkeypatch, tmp_path / "drive", site, "/", r"""
    const find = () => all(".proj").find(s => flat(s.querySelector("h2")) === "paper-planes");
    find().querySelectorAll("button.stack")[1].click(); out.second = sheet(); q("#m-text [data-close]").click();
    find().querySelectorAll("button.stack")[0].click(); out.first = sheet();
""")
    assert known in out["second"]["body"] and "n/a" not in out["second"]["body"]
    assert "cost not known" in out["first"]["body"] and "$0.00" not in out["first"]["body"]


def towers_of(page: str) -> str:
    return part(page, '<h2>paper-planes</h2>', "</section>")


@in_a_browser
def test_a_replay_counts_a_run_that_has_ended_at_what_it_was_recorded_to_cost(site, demo, monkeypatch, tmp_path):
    path = demo / PLANES / "state.json"
    state = json.loads(path.read_text())
    state["milestones"]["skeleton"]["attempts"][0]["cost_usd"] = 2.5  # its turns alone come to less
    path.write_text(json.dumps(state))
    out = drive(monkeypatch, tmp_path / "drive", site, f"/p/{PLANES}#replay:01-skeleton/attempt-1", r"""
    await until(() => d().documentElement.dataset.mode === "replay" && all("#feed li.turn").length >= 2);
    out.early = flat(q("#facts"));
    for (let i = 0; i < 3; i++) button("#deck", /Speed/).click();
    await until(() => /the done-check/.test(flat(q("#say"))), 120000);
    button("#deck", /Pause/).click();
    out.facts = flat(q("#facts")); out.nums = flat(q(".nums"));
""", budget=120000)
    assert "spent so far $2.50" not in out["early"]
    assert "spent so far $2.50" in out["facts"] and "$2.50" in out["nums"]


@in_a_browser
def test_the_run_still_going_is_a_crate_on_its_shelf_and_money_in_every_sum(site, demo):
    spent, other = spent_on(demo, PLANES), spent_on(demo, TIDE)
    working(demo, model(1, "bash", cost=0.4))
    page = dom(site + "/")
    words = text_of(page)
    third = towers(page, "Milestone 3,")
    assert len(third) == 1 and re.search(r'<i class="live" style="flex-grow: ?[\d.]+;?"></i></button>', third[0])
    assert page.count('<i class="live"') == 1 and page.count('<li class="col lit">') == 1
    assert ": running, $0.40" in third[0], "its tower is as tall as what the run has cost so far"
    assert money(spent + 0.4) in text_of(part(page, '<a class="livecard"', "</a>"))
    assert f"spent {money(spent + other + 0.4)}" in words
    assert "builder pass 1 going · 0 runs ended · $0.40 so far" in words
    assert f"spent {money(spent + 0.4)}" in text_of(dom(site + f"/p/{PLANES}"))


@in_a_browser
def test_a_builder_whose_done_check_is_running_is_one_glowing_crate_counted_once(site, demo, monkeypatch,
                                                                               tmp_path):
    spent = spent_on(demo, PLANES)
    working(demo, model(1, "bash", cost=0.4))
    told = r"""
    const entry = {kind: "build", n: 1, stage: "03-booking", name: "attempt-1", passed: null, checking: true, verdict: "the done-check is running",
      cost: 0.4, seconds: 12, turns: 1, time: "2026-12-07T10:00:00", maker: "claude", model: "m", stop: "completed", cut_short: ""};
    tamper(u => /\/api\/projects$/.test(u) ? {edit: r => { r.projects.forEach(p => { if (p.status === "running") { p.spent += 0.4; p.going = 0; } }); return r; }}
      : one.test(u) ? {edit: p => { if (p.agents.length) { p.spent += 0.4; p.agents[0].counted = true; p.agents[0].phase = "checking"; p.stones[2].runs = [entry];
          p.stones[2].seconds = 3600; p.agents[0].totals.seconds = 3600; secs = p.stones.reduce((n, s) => n + (s.seconds || 0), 0); } return p; }} : null);
"""
    told = "    let secs = 0;" + told
    home = drive(monkeypatch, tmp_path / "drive", site, "/", told + r"""
    const find = () => all(".proj").find(s => flat(s.querySelector("h2")) === "paper-planes");
    await until(() => find().querySelector("button.blk.live"));
    const tower = find().querySelectorAll("button.stack")[2];
    out.crates = [...tower.children].map(i => i.className); out.label = tower.getAttribute("aria-label");
    out.block = find().querySelector("button.blk.live").getAttribute("aria-label");
    out.card = flat(q("a.livecard")); out.readout = flat(find().querySelector(".readout"));
""")
    assert home["crates"] == ["live"], "the entry itself glows; there is no second crate for its agent"
    assert home["label"].endswith(": running, $0.40") and "the done-check is running" in home["block"]
    assert money(spent + 0.4) in home["card"] and money(spent + 0.8) not in home["card"]
    assert "going" not in home["readout"] and "1 run · $0.40" in home["readout"]
    build = drive(monkeypatch, tmp_path / "drive", site, f"/p/{PLANES}", told + r"""
    await until(() => q("button.run.live") && /done-check/.test(q("button.run.live").getAttribute("aria-label")));
    out.pills = all(".stn")[2].querySelectorAll("button.run").length;
    out.pill = q("button.run.live").getAttribute("aria-label");
    out.facts = flat(q("#facts")); out.check = q('#cards .card[data-k="check"]').className + " " + flat(q('#cards .card[data-k="check"]'));
    out.time = "time " + f.contentWindow.HW.span(secs); out.twice = "time " + f.contentWindow.HW.span(secs + 3600);
""")
    assert build["pills"] == 1 and build["pill"] == "Builder pass 1: the done-check is running"
    assert f"spent {money(spent + 0.4)}" in build["facts"], "its cost is counted once"
    assert build["time"] != build["twice"] and build["time"] in build["facts"], "and so is its time"
    assert build["check"].startswith("card live") and "running" in build["check"]


@in_a_browser
def test_a_review_that_could_not_be_used_has_its_own_crate_and_its_own_words(site, demo, monkeypatch, tmp_path):
    path = demo / PLANES / "state.json"
    state = json.loads(path.read_text())
    state["milestones"]["skeleton"]["reviews"][0].update(blocking=[], later=[], unusable="the model backend failed")
    path.write_text(json.dumps(state))
    page = dom(site + "/")
    first = towers(towers_of(page))[0]
    assert '<i class="void"' in first and '<i class="back"' not in first and page.count('<i class="void"') == 3
    assert '<span><i class="void"></i>review that could not be used</span>' in page
    out = drive(monkeypatch, tmp_path / "drive", site, "/", r"""
    const find = () => all(".proj").find(s => flat(s.querySelector("h2")) === "paper-planes");
    find().querySelectorAll("button.stack")[0].click(); out.sheet = sheet();
    out.chips = all("#m-text-b .chips .run").map(c => c.className + ":" + c.title);
""")
    assert "no review could be used" in out["sheet"]["body"]
    assert "run warn:review round 1: the model backend failed" in out["chips"]


@in_a_browser
def test_a_runner_that_died_is_seen_on_the_landing_page_though_nothing_else_changed(site, demo, monkeypatch,
                                                                                  tmp_path):
    working(demo, model(1, "bash", cost=0.4))
    out = drive(monkeypatch, tmp_path / "drive", site, "/", r"""
    const live = () => all("button.stack i.live").length, lit = () => all("li.col.lit").length;
    await until(() => live() === 1);
    out.before = [live(), lit()];
    let dead = false;
    tamper(u => !dead ? null : /\/api\/projects$/.test(u) ? {edit: r => { r.projects.forEach(p => { if (p.status === "running") { p.status = "stopped"; p.now = null; p.going = 0; } }); return r; }}
      : one.test(u) ? {edit: p => { if (p.status === "running") { p.status = "stopped"; p.agents = []; p.stones.forEach(s => { if (s.status === "running") { s.status = "stopped"; s.now = null; } }); } return p; }} : null);
    await sleep(2500);
    dead = true;
    const mark = asked.length;
    await sleep(12000);
    out.after = [live(), lit()];
    out.details = asked.slice(mark).filter(u => one.test(u)).length;
""")
    assert out["before"] == [1, 1]
    assert out["details"] >= 1, "its status changed, so it is read again"
    assert out["after"] == [0, 0], "the bay of a build nobody works on is not lit and has no crate going"


@in_a_browser
def test_every_build_of_a_long_list_is_read_and_one_slow_answer_holds_nothing_up(site, demo, monkeypatch,
                                                                               tmp_path):
    for n in range(44):
        copy_of(demo, TIDE, f"tide-extra-{n:02d}")
    out = drive(monkeypatch, tmp_path / "drive", site, "/", r"""
    const find = () => all(".proj").find(s => flat(s.querySelector("h2")) === "tide-table");
    out.read = await until(() => find() && find().querySelectorAll("ol.cols > li").length === 45 && !find().querySelector("li.none"), 30000);
    const cols = find().querySelector("ol.cols");
    out.towers = find().querySelectorAll("button.stack").length;
    out.scroll = [Math.round(cols.scrollLeft + cols.clientWidth), cols.scrollWidth, cols.clientWidth];
    tamper(u => /\/api\/projects$/.test(u) ? {edit: r => { r.projects.forEach(p => { if (p.id === "tide-extra-00") p.updated += asked.length; }); return r; }}
      : /tide-extra-00$/.test(u) ? {hang: true} : null);
    const mark = asked.length;
    await sleep(30000);
    out.looks = asked.slice(mark).filter(u => /\/api\/projects$/.test(u)).length;
    out.hung = asked.slice(mark).filter(u => /tide-extra-00$/.test(u)).length;
""", budget=150000)
    assert out["read"] is True and out["towers"] == 45, "the builds after the fortieth are read too"
    assert out["scroll"][1] > out["scroll"][2] and out["scroll"][0] >= out["scroll"][1] - 2, "the newest bay is in view"
    assert out["looks"] >= 3, "the list is asked for again while one answer about a build never comes"
    assert 1 <= out["hung"] <= 3, "and that build is not asked about over and over meanwhile"


@in_a_browser
def test_a_tower_of_many_cheap_runs_beside_a_dear_one_hides_none_of_them(site, demo, monkeypatch, tmp_path):
    out = drive(monkeypatch, tmp_path / "drive", site, "/", r"""
    tamper(u => /\/api\/projects$/.test(u) ? {edit: r => { r.projects.forEach(p => { p.updated += 1; }); return r; }}
      : one.test(u) ? {edit: p => {
          if (p.stones.length > 1) {
            const e = p.stones[1].runs[0];
            p.stones[0].runs[0].cost = 1000;
            const many = k => Array.from({length: k}, (x, n) => Object.assign({}, e, {n: n + 1, name: "attempt-" + (n + 1), cost: 0.2}));
            p.stones[1].runs = many(5); p.stones[2].runs = many(30); p.stones[3].runs = many(45);
          }
          return p; }} : null);
    const find = () => all(".proj").find(s => flat(s.querySelector("h2")) === "paper-planes");
    await until(() => find().querySelectorAll("button.stack")[3].children.length === 45, 30000);
    await sleep(1500);  // the towers have dropped into place
    out.towers = [...find().querySelectorAll("button.stack")].slice(0, 4).map(b => ({h: b.getBoundingClientRect().height, cls: b.className,
      top: b.getBoundingClientRect().top, room: b.closest("ol.cols").getBoundingClientRect().top, crates: [...b.children].map(i => i.getBoundingClientRect().height),
      first: b.lastElementChild.getBoundingClientRect().top}));
""")
    tall, short, high, dense = out["towers"]
    assert tall["h"] > 150 and len(short["crates"]) == 5
    assert min(short["crates"]) >= 8, "no crate is squeezed below its least height"
    assert sum(short["crates"]) + 2 * 4 <= short["h"] + 0.5, "and all five fit inside their tower"
    assert len(high["crates"]) == 30 and min(high["crates"]) >= 8 and sum(high["crates"]) + 2 * 29 <= high["h"] + 0.5
    assert high["h"] > 250 and high["top"] >= high["room"] and high["first"] >= high["room"], \
        "a tower taller than the shelf was makes the shelf taller: its top crate is not cut off"
    assert "dense" in dense["cls"] and "dense" not in high["cls"] and len(dense["crates"]) == 45
    assert min(dense["crates"]) >= 3 and sum(dense["crates"]) + 2 * 44 <= dense["h"] + 0.5
    assert dense["top"] >= dense["room"] and dense["h"] < 300, "a very tall one is drawn in thin bands"


@in_a_browser
def test_a_log_that_is_gone_is_said_once_and_a_cleared_link_stops_the_replay(site, demo, monkeypatch, tmp_path):
    out = drive(monkeypatch, tmp_path / "drive", site, f"/p/{PLANES}", r"""
    const asks = () => asked.filter(u => /01-skeleton\/attempt-1/.test(u)).length;
    tamper(u => /runs\/01-skeleton\/attempt-1/.test(u) ? {status: 404} : null);
    f.contentWindow.location.hash = "#replay:01-skeleton/attempt-1";
    await until(() => d().documentElement.dataset.mode === "replay" && /log is gone/.test(flat(q("#feed"))));
    await sleep(600);
    out.gone = {feed: flat(q("#feed")), asks: asks(), cards: flat(q("#cards"))};
    out.moved = await until(() => /review round 1/.test(flat(q("#say"))), 30000);
    out.asks = asks();
    f.contentWindow.location.hash = "";
    out.stopped = await until(() => d().documentElement.dataset.mode !== "replay", 5000);
    out.cleared = snap(); await sleep(5000); out.still = snap();
""")
    assert "This run's log is gone" in out["gone"]["feed"] and "Its log is gone." in out["gone"]["cards"]
    assert out["gone"]["asks"] <= 2 and out["moved"] is True and out["asks"] <= 3, "it is not asked for in a loop"
    assert out["stopped"] is True and out["cleared"]["mode"] == "rest" and out["cleared"]["pill"] != "replay"
    assert apart_from(out["still"], "facts") == apart_from(out["cleared"], "facts"), "nothing goes on playing"
    picked = drive(monkeypatch, tmp_path / "drive", site, f"/p/{PLANES}", r"""
    const asks = () => asked.filter(u => /01-skeleton\/attempt-1/.test(u)).length;
    tamper(u => /runs\/01-skeleton\/attempt-1/.test(u) ? {status: 404} : null);
    f.contentWindow.location.hash = "#run:01-skeleton/attempt-1";
    await until(() => /log is gone/.test(flat(q("#feed"))));
    const mark = asked.length;
    await sleep(26000);
    out.looks = asked.slice(mark).filter(u => one.test(u)).length; out.asks = asks(); out.feed = flat(q("#feed"));
""", budget=90000)
    assert picked["looks"] >= 2 and "This run's log is gone" in picked["feed"]
    assert picked["asks"] == 1, "a picked run whose log is gone is not asked for again with every look at the build"


@in_a_browser
def test_the_page_holds_only_so_many_runs_and_so_many_turns(site, demo, monkeypatch, tmp_path):
    out = drive(monkeypatch, tmp_path / "drive", site, f"/p/{PLANES}", r"""
    tamper(u => one.test(u) ? {edit: p => {
        const s = p.stones[0];
        p.stones = Array.from({length: 14}, (x, i) => Object.assign({}, s, {id: "s" + i, index: i + 1, runs: [Object.assign({}, s.runs[0], {stage: "s" + i})]}));
        return p; }}
      : /\/runs\/s\d+\//.test(u) ? {url: u.replace(/\/runs\/s\d+\//, "/runs/01-skeleton/")} : null);
    await sleep(9000);
    await until(() => all(".stn").length >= 14);
    const reads = n => asked.filter(u => u.includes("/runs/s" + n + "/")).length;
    const open = async i => {
      all(".stn")[i].querySelector("button.run").click();
      await until(() => all("#feed li.turn").length >= 3 && f.contentWindow.location.hash === "#run:s" + i + "/attempt-1");
      await sleep(300);
    };
    await open(0); out.once = reads(0);
    for (let i = 1; i < 13; i++) await open(i);
    await open(11); out.near = reads(11);
    await open(0); out.far = reads(0);
""", budget=120000)
    assert out["once"] == 1 and out["near"] == 1, "a run read a moment ago is still held"
    assert out["far"] == 2, "the run read longest ago was let go of, and is read again when asked for"
    one = drive(monkeypatch, tmp_path / "drive", site, f"/p/{PLANES}", r"""
    tamper(u => one.test(u) ? {edit: p => {
        const s = p.stones[0];
        s.runs = Array.from({length: 16}, (x, i) => Object.assign({}, s.runs[0], {n: i + 1, name: "attempt-" + (i + 1)}));
        return p; }}
      : /\/runs\/01-skeleton\/attempt-\d+\?/.test(u) ? {url: u.replace(/attempt-\d+\?/, "attempt-1?")} : null);
    await sleep(9000);
    const pills = () => all(".stn")[0].querySelectorAll("button.run");
    await until(() => pills().length === 16);
    const reads = n => asked.filter(u => u.includes("/runs/01-skeleton/attempt-" + n + "?")).length;
    const open = async n => {
      pills()[n - 1].click();
      await until(() => all("#feed li.turn").length >= 3 && f.contentWindow.location.hash === "#run:01-skeleton/attempt-" + n);
      await sleep(300);
    };
    await open(1); out.once = reads(1);
    for (let n = 2; n <= 15; n++) await open(n);
    await open(14); out.near = reads(14);
    await open(1); out.far = reads(1);
""", budget=120000)
    assert one["once"] == 1 and one["near"] == 1
    assert one["far"] == 2, "the runs of one milestone are let go of too: no more than a dozen are ever held"
    many = drive(monkeypatch, tmp_path / "drive", site, f"/p/{PLANES}", r"""
    tamper(u => /runs\/01-skeleton\/attempt-1/.test(u) ? {edit: r => {
        const t = r.turns[0];
        r.turns = Array.from({length: 6000}, (x, i) => Object.assign({}, t, {turn: i + 1})); r.last_turn = 6000;
        return r; }} : null);
    f.contentWindow.location.hash = "#replay:01-skeleton/attempt-1";
    await until(() => d().documentElement.dataset.mode === "replay" && q("#deck input[type=range]") && Number(q("#deck input[type=range]").max) > 1);
    button("#deck", /Pause/).click();
    out.max = q("#deck input[type=range]").max;
    seek("max"); out.rows = all("#feed li.turn").length; out.last = flat(all("#feed li.turn .n").slice(-1)[0]);
""", budget=120000)
    assert many["max"] == "5000", "no more turns are held than the server itself would send"
    assert many["rows"] <= 250 and many["last"].startswith("turn 6000")


@in_a_browser
def test_the_keyboard_stays_where_it_was_and_a_pause_holds_the_floor_still(site, demo, monkeypatch, tmp_path):
    out = drive(monkeypatch, tmp_path / "drive", site, f"/p/{PLANES}#replay:02-flights/attempt-1", r"""
    await until(() => d().documentElement.dataset.mode === "replay" && all("#feed li.turn").length >= 1);
    const play = () => q('#deck [data-act="play"]'), held = () => q("#floor").classList.contains("held");
    out.rolling = held();
    play().focus(); play().click();
    out.paused = {focus: focus(), held: held(), walking: all(".worker.walk").length, prints: all("#floor .print").length};
    const moving = () => all("#floor *").filter(e => f.contentWindow.getComputedStyle(e).animationName !== "none");
    out.moving = moving().length; out.running = moving().filter(e => f.contentWindow.getComputedStyle(e).animationPlayState !== "paused").length;
    out.still = f.contentWindow.matchMedia("(prefers-reduced-motion: reduce)").matches;  // ordinary motion is forced below
    const max = Number(q("#deck input[type=range]").max), been = new Set();
    out.walks = 0; out.steps = 0;
    for (let n = 1; n <= max; n++) { seek(n); been.add(where("builder")); out.walks += all(".worker.walk").length; out.steps += all("#floor .print").length; }
    out.been = been.size;
    const speed = () => button("#deck", /Speed/);
    speed().focus(); speed().click(); out.speed = focus();
    play().focus(); play().click(); out.playing = {focus: focus(), held: held()};
    button("#deck", /Leave/).click();
    const pill = () => all(".stn")[0].querySelector("button.run");
    pill().focus(); pill().click();
    out.pill = {focus: focus(), current: d().activeElement.getAttribute("aria-current"), steps: all('.stn .node[aria-current="step"]').length,
      runs: all('button.run[aria-current="true"]').length};
    const card = q('#cards .card[data-k="files"]');
    card.focus(); card.click();
    const by = q("#m-text").getAttribute("aria-labelledby");
    out.dialog = {open: q("#m-text").open, by: by, title: flat(d().getElementById(by))};
    all(".stn")[1].querySelector("button.run").click();
    out.rebuilt = !d().contains(card);
    q("#m-text [data-close]").click();
    out.back = focus();  // at once: the browser's own "close" comes with the next frame, which a slow machine draws late
    const again = q('#cards .card[data-k="files"]');
    again.focus(); again.click();
    all(".stn")[0].querySelector("button.run").click();
    q("#m-text").close();  // as Escape closes it: the page hears of it from the browser alone
    out.lost = !d().contains(again) && focus() !== "k:files";
    q("#m-text").dispatchEvent(new Event("close"));
    out.escaped = focus();
    const plan = () => q('#cards .card[data-k="plan"]');
    plan().focus(); plan().click();
    q("#m-text").dispatchEvent(new Event("close"));  // the close of the opening before, come late
    const was = sheet().eye;
    all(".stn")[1].querySelector("button.run").click();
    out.late = {open: sheet().open, follows: sheet().eye !== was};
    q("#m-text [data-close]").click();
    out.late.back = focus();
""", flags=("--force-prefers-no-reduced-motion",))
    assert out["rolling"] is False and out["still"] is False
    assert out["paused"] == {"focus": "d:play", "held": True, "walking": 0, "prints": 0}
    assert out["moving"] >= 1 and out["running"] == 0, "what moves on the floor is held still, not only marked as held"
    assert out["been"] >= 3 and out["walks"] == 0 and out["steps"] == 0, "a paused replay moved by hand walks nobody anywhere"
    assert out["speed"] == "d:speed" and out["playing"] == {"focus": "d:play", "held": False}
    assert out["pill"] == {"focus": "r:01-skeleton/attempt-1", "current": "true", "steps": 1, "runs": 1}
    assert out["dialog"]["open"] and out["dialog"]["by"] == "m-text-t", "the dialog is named by its title"
    assert re.fullmatch(r"\d+ files? touched", out["dialog"]["title"])
    assert out["rebuilt"] is True and out["back"] == "k:files", "the card it was opened from has the keyboard again"
    assert out["lost"] is True and out["escaped"] == "k:files", "and again when the browser closes it"
    assert out["late"] == {"open": True, "follows": True, "back": "k:plan"}, "a close come late is not the open one's"


@in_a_browser
def test_closing_words_read_in_full_are_not_written_over_by_the_card_closed_before(site, demo, monkeypatch, tmp_path):
    result = demo / PLANES / "01-skeleton" / "attempt-1" / "result.json"
    result.write_text(json.dumps({**json.loads(result.read_text()), "final_text": "The skeleton stands. " * 40}))
    out = drive(monkeypatch, tmp_path / "drive", site, f"/p/{PLANES}#run:01-skeleton/attempt-1", """
    await until(() => button("#feed", /Read it all/));
    q('#cards .card[data-k="files"]').click();
    q("#m-text [data-close]").click();
    button("#feed", /Read it all/).click();
    q("#m-text").dispatchEvent(new Event("close"));  // the card's close, come late
    out.read = sheet();
    all(".stn")[1].querySelector("button.run").click();
    out.still = sheet();
""")
    assert out["read"]["open"] and out["read"]["title"] == "What it said at the end"
    assert "The skeleton stands. The skeleton stands." in out["read"]["body"]
    assert out["still"] == out["read"], "what is being read is not replaced by the card closed before it"


@in_a_browser
def test_a_machine_that_asks_for_no_motion_gets_a_floor_that_does_not_move(site, demo, monkeypatch, tmp_path):
    out = drive(monkeypatch, tmp_path / "drive", site, f"/p/{PLANES}#replay:02-flights/attempt-1", r"""
    const css = (e, pseudo) => f.contentWindow.getComputedStyle(e, pseudo);
    const lively = s => s.animationName !== "none" || s.transitionDuration.split(",").some(x => parseFloat(x) > 0);
    out.started = await until(() => d().documentElement.dataset.mode === "replay" && all("#feed li.turn").length >= 2);
    out.still = f.contentWindow.matchMedia("(prefers-reduced-motion: reduce)").matches;
    out.held = q("#floor").classList.contains("held");
    out.moving = all("#floor, #floor *").filter(e => [null, "::before", "::after"].some(p => lively(css(e, p)))).length;
    out.marks = all("#floor *").length;
    out.went_on = await until(() => all("#feed li.turn").length >= 4, 60000);
    out.at = where("builder");
""", flags=("--force-prefers-reduced-motion",))
    assert out["started"] is True and out["still"] is True and out["held"] is False
    assert out["went_on"] is True and out["at"], "the replay plays on, and the builder is shown where it works"
    assert out["marks"] > 20 and out["moving"] == 0, "nothing on the floor is animated or slides, the marks drawn beside things included"


@in_a_browser
def test_a_run_still_being_read_is_not_said_to_have_done_nothing(site, demo, monkeypatch, tmp_path):
    out = drive(monkeypatch, tmp_path / "drive", site, f"/p/{PLANES}", r"""
    tamper(u => /runs\/01-skeleton\/attempt-1/.test(u) ? {hang: true} : null);
    all(".stn")[0].querySelector("button.run").click();
    const card = k => flat(q('#cards .card[data-k="' + k + '"]'));
    out.cards = {plan: card("plan"), files: card("files")}; out.feed = flat(q("#feed"));
    q('#cards .card[data-k="check"]').click(); out.check = sheet(); q("#m-text [data-close]").click();
    q('#cards .card[data-k="plan"]').click(); out.plan = sheet(); q("#m-text [data-close]").click();
    q('#cards .card[data-k="files"]').click(); out.files = sheet();
""")
    assert "Reading the run…" in out["cards"]["plan"] and "has not written a plan" not in out["cards"]["plan"]
    assert "Reading the run…" in out["cards"]["files"] and "None yet" not in out["cards"]["files"]
    assert "Reading the run." in out["feed"]
    assert "Reading what it said…" in out["check"]["body"] and "It left no output" not in out["check"]["body"]
    assert "Reading the run…" in out["plan"]["body"] and "Reading the run…" in out["files"]["body"]


@in_a_browser
def test_a_faster_replay_really_is_faster(site, demo, monkeypatch, tmp_path):
    out = drive(monkeypatch, tmp_path / "drive", site, f"/p/{PLANES}#replay:01-skeleton/attempt-1", r"""
    await until(() => d().documentElement.dataset.mode === "replay" && Number((q("#deck input[type=range]") || {}).max) > 1);
    button("#deck", /Pause/).click();
    const run = async () => {
      let n = 0;
      seek(0); button("#deck", /Play/).click();
      await until(() => { n++; return /the done-check/.test(flat(q("#say"))); }, 120000);
      button("#deck", /Pause/).click();
      return n;
    };
    out.slow = await run();
    for (let i = 0; i < 3; i++) button("#deck", /Speed/).click();
    out.speed = flat(button("#deck", /Speed/));
    out.fast = await run();
""", budget=200000)
    assert out["speed"] == "8×" and out["fast"] >= 1
    assert out["slow"] >= 4 * out["fast"], "eight times the speed takes a fraction of the time"


HOSTILE = '"><img src=x onerror=zq9()>'


@in_a_browser
def test_nothing_a_build_wrote_becomes_markup_a_style_or_a_link(site, demo, monkeypatch, tmp_path):
    path = demo / PLANES / "state.json"
    state = json.loads(path.read_text())
    rec = state["milestones"]["skeleton"]
    rec["summary"] = f"# Done {HOSTILE}\n- [a link](javascript:zq9())\n```\n<script>zq9()</script>\n```"
    rec["reviews"][0].update(blocking=[{"where": "javascript:zq9()", "problem": f"**bold** {HOSTILE}",
                                        "evidence": "x;background:url(zq9)"}])
    path.write_text(json.dumps(state))
    run = working(demo, model(1, "update_plan", "read_file", "bash"))
    message(run, 1, 1, ("update_plan", {"plan": [{"content": HOSTILE, "status": "in_progress",
                                                  "activeForm": f"zq9 {HOSTILE}"}]}),
            ("read_file", {"path": f"javascript:zq9()//{HOSTILE}"}),
            ("bash", {"command": f"x;background:url(zq9) {HOSTILE}"}))
    out = drive(monkeypatch, tmp_path / "drive", site, f"/p/{PLANES}", r"""
    const bad = () => {
      const found = [];
      for (const e of all("*")) {
        if (/^(IMG|IFRAME|OBJECT|EMBED|FORM)$/.test(e.tagName)) found.push(e.tagName);
        for (const a of e.attributes) {
          if (/^on/.test(a.name)) found.push(e.tagName + " " + a.name);
          if (/zq9/.test(a.value) && !/^(title|aria-label)$/.test(a.name)) found.push(e.tagName + " " + a.name + "=" + a.value.slice(0, 40));
        }
      }
      const scripts = all("script").map(s => s.getAttribute("src"));
      if (scripts.join(",") !== "/theme.js,/app.js") found.push("scripts: " + scripts);
      return found;
    };
    out.bad = []; out.text = "";
    const look = () => { out.bad.push(...bad()); out.text += " " + flat(q("#m-text-b")); q("#m-text [data-close]").click(); };
    await until(() => all("#feed .call").length >= 3);
    out.text += flat(q("#feed")) + flat(q("#cards")) + flat(q("#floor"));
    out.bad.push(...bad());
    for (const k of ["plan", "files", "run"]) { q('#cards .card[data-k="' + k + '"]').click(); look(); }
    all(".stn .node")[0].click();
    await until(() => /sent back/.test(flat(q('#cards .card[data-k="review"]'))));
    for (const k of ["review", "you", "check"]) { q('#cards .card[data-k="' + k + '"]').click(); look(); }
    for (const k of ["save", "task", "build"]) { q('#line .stg[data-k="' + k + '"]').click(); look(); }
    q("#foryou").click(); look();
    out.bad.push(...bad());
    out.seen = (out.text.match(/zq9/g) || []).length;
""")
    assert out["bad"] == [], "what a build wrote is on the page as text only"
    assert out["seen"] >= 8, "and it is all there to read"


@in_a_browser
def test_the_page_says_what_it_last_saw_and_reads_a_run_written_anew_from_its_start(site, demo, monkeypatch, tmp_path):
    working(demo, model(1, "bash"), result(1, "bash"), model(2, "bash"))
    out = drive(monkeypatch, tmp_path / "drive", site, f"/p/{PLANES}", r"""
    const run = /\/runs\/03-booking\/attempt-1\?/, mine = from => asked.slice(from).filter(u => run.test(u));
    let n = -1;
    tamper(u => run.test(u) && n >= 0 ? {edit: r => { if (!n++) r.gen = "written anew"; return r; }} : null);
    await until(() => mine(0).length >= 3);
    out.first = mine(0).filter((u, i) => i || !/\?after=0$/.test(u)).slice(0, 2);  // the first read of all may come late
    await until(() => !asked.busy);
    const mark = asked.length;
    n = 0;
    await until(() => mine(mark).length >= 2);
    out.next = mine(mark).slice(0, 2).map(u => u.split("?")[1]);
""")
    assert len(out["first"]) == 2 and all(re.search(r"\?after=\d+&rev=\d+$", u) for u in out["first"]), out["first"]
    assert out["next"][1] == "after=0", "a run written over is read again from its first turn, with nothing assumed"


# ---------------------------------------------------------------- what a fifth review found in the page

@in_a_browser
def test_a_run_whose_cost_is_not_known_is_never_said_to_have_cost_nothing(site, demo, monkeypatch, tmp_path):
    spent = spent_on(demo, PLANES)
    working(demo, model(1, "bash", cost=0.4))
    out = drive(monkeypatch, tmp_path / "drive", site, f"/p/{PLANES}", r"""
    tamper(u => /runs\/01-skeleton\/attempt-1/.test(u) ? {edit: r => { Object.assign(r.totals, {cost: null, cost_unknown: true, cost_known: 0}); return r; }}
      : /runs\/01-skeleton\/review/.test(u) ? {edit: r => { Object.assign(r.totals, {cost: null, cost_unknown: true, cost_known: 0.3}); return r; }}
      : one.test(u) ? {edit: p => { if (p.agents.length) p.agents[0].cost_unknown = true; return p; }} : null);
    await until(() => /\+/.test(flat(q("#facts"))), 8000);
    out.facts = flat(q("#facts"));
    const pills = () => all(".stn")[0].querySelectorAll("button.run");
    const look = async () => {
      await until(() => q("#feed li.fin") && /Finished|Ended/.test(flat(q("#feed li.fin"))));
      const seen = {fin: flat(q("#feed li.fin b")), nums: flat(q(".nums")), card: flat(q('#cards .card[data-k="run"]'))};
      q('#cards .card[data-k="run"]').click(); seen.sheet = sheet().body; q("#m-text [data-close]").click();
      return seen;
    };
    pills()[0].click(); out.none = await look();
    pills()[1].click(); out.some = await look();
""")
    assert f"spent {money(spent + 0.4)}+" in out["facts"], "an agent at work whose calls have no price makes the sum a partial one"
    for where in ("fin", "nums", "card", "sheet"):
        assert "cost unknown" in out["none"][where], (where, out["none"][where])
        assert "at least $0.30" in out["some"][where], (where, out["some"][where])
        assert "$0.00" not in out["none"][where] + out["some"][where] and "n/a" not in out["none"][where]


@in_a_browser
def test_a_replay_tells_what_the_build_now_says_of_its_runs(site, demo, monkeypatch, tmp_path):
    out = drive(monkeypatch, tmp_path / "drive", site, f"/p/{PLANES}", r"""
    let late = false;
    tamper(u => one.test(u) ? {edit: p => {
      const e = p.stones[1].runs[0];
      Object.assign(e, late ? {verdict: "check exit 9 seen late", cost: 7.5} : {verdict: "the done-check is running", cost: 1.25});
      return p; }} : null);
    await sleep(9000);
    f.contentWindow.location.hash = "#replay:02-flights/attempt-1";
    await until(() => d().documentElement.dataset.mode === "replay" && all("#feed li.turn").length >= 1);
    button("#deck", /Pause/).click();
    button("#deck", /The next run/).click();
    const seen = () => ({check: flat(q('#line .stg[data-k="check"] small')), facts: flat(q("#facts")), deck: flat(q("#deck"))});
    out.before = seen();
    late = true;
    await until(() => /seen late/.test(seen().check), 20000);
    out.after = seen();
""", budget=90000)
    so_far = lambda seen: float(re.search(r"spent so far \$([\d.]+)", seen["facts"]).group(1))  # noqa: E731
    assert "the done-check is running" in out["before"]["check"]
    assert "check exit 9 seen late" in out["after"]["check"], "the verdict that came since is the one the replay tells"
    assert round(so_far(out["after"]) - so_far(out["before"]), 2) == 6.25, "and so is what the run is now said to have cost"
    assert out["after"]["deck"] == out["before"]["deck"] and "Run 4 of 5" in out["after"]["deck"], "it stays where it was"


@in_a_browser
def test_an_open_files_dialog_follows_the_call_the_worker_is_at(site, demo, monkeypatch, tmp_path):
    out = drive(monkeypatch, tmp_path / "drive", site, f"/p/{PLANES}", r"""
    tamper(u => /runs\/02-flights\/attempt-1/.test(u) ? {edit: r => { (r.turns || []).forEach(t => { if (t.turn === 3) t.calls = [
      {name: "read_file", brief: "a.txt", place: "shelf", seconds: 0.1}, {name: "write_file", brief: "a.txt", place: "desk", seconds: 0.1}]; }); return r; }} : null);
    f.contentWindow.location.hash = "#replay:02-flights/attempt-1";
    await until(() => d().documentElement.dataset.mode === "replay" && all("#feed li.turn").length >= 1);
    const play = () => q('#deck [data-act="play"]'), shown = () => all("#feed li.turn").slice(-1)[0];
    const third = n => all("#feed li.turn").length === 3 && shown().querySelectorAll(".call").length === n;
    play().click(); seek(2); play().click();
    out.first = await until(() => third(1), 20000);
    play().click();
    q('#cards .card[data-k="files"]').click(); out.before = sheet();
    play().click();
    out.second = await until(() => third(2), 20000);
    play().click();
    out.after = sheet();
""", budget=90000)
    assert out["first"] is True and out["second"] is True
    assert out["before"]["open"] and "a.txt" in out["before"]["body"] and "written" not in out["before"]["body"].split("a.txt")[-1]
    assert "1 written, 1 read" in out["after"]["body"].split("a.txt")[-1], "the same file, written a call later, is told in the open dialog"


@in_a_browser
def test_the_card_of_a_build_at_work_keeps_the_keyboard_when_it_is_drawn_again(site, demo, monkeypatch, tmp_path):
    working(demo, model(1, "bash", cost=0.4))
    out = drive(monkeypatch, tmp_path / "drive", site, "/", r"""
    await until(() => q("a.livecard"));
    const card = q("a.livecard");
    card.focus(); out.before = focus(); out.was = flat(card.querySelector(".txt"));
    tamper(u => /\/api\/projects$/.test(u) ? {edit: r => { r.projects.forEach(p => { if (p.now) p.now.doing = {state: "tool", what: "read_file", place: "shelf", brief: "a.txt"}; }); return r; }} : null);
    out.redrawn = await until(() => q("a.livecard") !== card && /reading/.test(flat(q("a.livecard .txt"))), 15000);
    out.after = focus(); out.now = flat(q("a.livecard .txt"));
""")
    assert out["before"] == f"live:{PLANES}" and out["redrawn"] is True and out["now"] != out["was"]
    assert out["after"] == f"live:{PLANES}", "the card was built again, and the keyboard is on the new one"


@in_a_browser
def test_a_run_that_has_started_and_written_nothing_yet_is_not_taken_for_a_missing_one(site, demo, monkeypatch, tmp_path):
    out = drive(monkeypatch, tmp_path / "drive", site, f"/p/{PLANES}", r"""
    const asks = () => asked.filter(u => /01-skeleton\/attempt-1/.test(u)).length;
    tamper(u => /runs\/01-skeleton\/attempt-1/.test(u) ? {edit: r => Object.assign(r, {turns: [], last_turn: 0, end: null, settled: false, moments: [], plan: []})} : null);
    f.contentWindow.location.hash = "#run:01-skeleton/attempt-1";
    await until(() => /first turn is on its way/.test(flat(q("#feed"))));
    await sleep(26000);
    out.asks = asks(); out.feed = flat(q("#feed")); out.cards = flat(q("#cards"));
""", budget=90000)
    assert "first turn is on its way" in out["feed"] and "log is gone" not in out["feed"] + out["cards"]
    assert out["asks"] >= 3, "an empty answer that is not settled is asked for again, like any run still going"


@in_a_browser
def test_a_long_command_wraps_under_itself_and_its_sign_stays_on_its_first_line(site, demo, monkeypatch, tmp_path):
    long = " ".join(["python -m pytest -q -p no:cacheprovider --ignore=tests/test_replay_changed.py"] * 4)
    run = working(demo, model(1, "bash"), result(1, "bash"))
    message(run, 1, 1, ("bash", {"command": long}))
    out = drive(monkeypatch, tmp_path / "drive", site, f"/p/{PLANES}", r"""
    await until(() => all("#feed .call").some(c => flat(c.querySelector(".a")).length > 150), 20000);
    const row = all("#feed .call").find(c => flat(c.querySelector(".a")).length > 150);
    const box = el => el.getBoundingClientRect(), line = parseFloat(getComputedStyle(row).lineHeight);
    const sign = box(row.querySelector("svg")), verb = box(row.querySelector(".v")), text = box(row.querySelector(".a"));
    out.lines = Math.round(text.height / line);
    out.sign = [sign.top, sign.bottom]; out.verb = [verb.top, verb.bottom];
    out.width = sign.width;
""")
    assert out["lines"] == 2, "a long command takes two lines and no more"
    assert out["verb"][0] - 1 <= out["sign"][0] and out["sign"][1] <= out["verb"][1] + 1, (
        "the sign sits beside the word it belongs to, on the first line")
    assert out["width"] == 14



@in_a_browser
def test_a_question_from_the_build_opens_on_the_page_and_the_answer_reaches_it(site, demo, monkeypatch,
                                                                                tmp_path):
    folder = demo / PLANES
    beat(folder, asking={"id": "ab12cd34ef", "kind": "approve",
                         "text": "The agent asks to run bash:\ncurl example.test"})
    out = drive(monkeypatch, tmp_path / "drive", site, f"/p/{PLANES}", """
    await until(() => q("#m-text") && q("#m-text").open);
    out.title = d().title;
    out.dialog = flat(q("#m-text"));
    out.bar = flat(q(".map .asking"));
    button("#m-text", /Approve/).click();
    await until(() => !q("#m-text").open);
    out.after = d().title;
    out.hidden = q(".map .asking").hidden;
    """)
    assert out["title"].startswith("\u25cf Waiting for you \u00b7 ")
    assert "May the agent run this?" in out["dialog"] and "curl example.test" in out["dialog"]
    assert "Approve" in out["dialog"] and "Deny" in out["dialog"]
    assert "waits for your yes" in out["bar"]
    assert json.loads((folder / "answer-ab12cd34ef.json").read_text()) == {"id": "ab12cd34ef",
                                                                           "yes": True}
    assert not out["after"].startswith("\u25cf") and out["hidden"] is True
    (folder / "answer-ab12cd34ef.json").unlink()
    beat(folder, asking={"id": "ff00ee11", "kind": "checkpoint", "text": "checkpoint after [1] wings"})
    page = dom(site + "/")
    assert "waits for your answer" in text_of(page) and f'href="/p/{PLANES}"' in page


@in_a_browser
def test_project_options_are_scoped_to_the_next_message(site, monkeypatch, tmp_path):
    out = drive(monkeypatch, tmp_path / "drive", site, "/workspace", r"""
    q("#options-button").click();
    out.task = q("#project-controls").hidden && q("#project-controls").disabled;
    q("#mode").value = "project"; q("#mode").dispatchEvent(new Event("change"));
    out.project = !q("#project-controls").hidden && !q("#project-controls").disabled;
    q("#plan-file").value = "plans/next.toml";
    q("#visual-review").click(); q("#clear-brief").click(); q("#review-rounds").value = 3;
    q("#learn-from").selectedIndex = 1;
    const source = q("#learn-from").value;
    q("#options-form").requestSubmit();
    await until(() => !q("#options-dialog").open);
    const saved = JSON.parse(f.contentWindow.localStorage.getItem("lintel.workspace.options"));
    out.private = !saved.visual_review && !saved.clear_brief && !saved.review_rounds && !saved.learn_from;
    q("#options-button").click();
    out.applied = q("#visual-review").checked && q("#clear-brief").checked && q("#review-rounds").value === "3"
      && !!source && q("#learn-from").value === source;
""")
    assert out == {"task": True, "project": True, "private": True, "applied": True}


@in_a_browser
def test_add_project_opens_planner_after_filter_rerenders(site, monkeypatch, tmp_path):
    out = drive(monkeypatch, tmp_path / "drive", site, "/workspace", r"""
    q('[popovertarget="folder-filter"]').click();
    await until(() => q("#folder-filter").matches(":popover-open"));
    const search = q("#folder-filter input");
    Object.getOwnPropertyDescriptor(f.contentWindow.HTMLInputElement.prototype, "value").set.call(search, "missing");
    search.dispatchEvent(new f.contentWindow.Event("input", {bubbles: true}));
    out.filtered = await until(() => flat(q("#folder-filter")).includes("No matching projects"));
    q("#add-project").click();
    out.open = await until(() => q("#project-guide").open && q("#guide-progress").value === 1);
    out.closed = !q("#folder-filter").matches(":popover-open");
    if (out.open) {
      q("#guide-body .guide-choice").click();
      out.answered = await until(() => q("#guide-progress").value === 2);
      q("#project-guide").close();
      q("#welcome-plan").click();
      out.resume = await until(() => q("#project-guide").open && q("#guide-body .guide-row"));
    }
""")
    assert out == {"filtered": True, "open": True, "closed": True, "answered": True, "resume": True}


@in_a_browser
def test_project_types_toggle_then_continue_and_reopen(site, monkeypatch, tmp_path):
    out = drive(monkeypatch, tmp_path / "drive", site, "/workspace", r"""
    const step = n => until(() => q("#guide-progress").value === n && !q("#project-guide").hasAttribute("aria-busy"));
    const choice = name => button("#guide-body", new RegExp(name));
    const next = () => button("#guide-actions", /Continue/);
    q("#welcome-plan").click();
    await step(1);
    choice("Start a new project").click();
    await step(2);
    choice("Guided").click();
    await step(3);
    q("#guide-body textarea").value = "A booking API";
    next().click();
    await step(4);
    choice("API").click();
    out.empty = next().disabled;
    choice("Web app").click();
    choice("API").click();
    const pressed = () => all('#guide-body [aria-pressed=true]').map(flat);
    out.types = pressed();
    out.still = q("#guide-progress").value;
    next().click();
    await step(5);
    button("#guide-actions", /Back/).click();
    await step(4);
    out.saved = pressed();
""")
    assert out == {"empty": True, "types": ["Web app", "API"], "still": 4,
                   "saved": ["Web app", "API"]}


@in_a_browser
def test_laptop_workspace_follows_the_recorded_project_and_stops(site, demo, monkeypatch, tmp_path):
    working(demo, model(1, "bash", "read_file"),
            {"type": "tool_start", "name": "bash", "call_id": "a", "arguments": {"command": "pytest -q"}},
            {"type": "tool_start", "name": "read_file", "call_id": "b", "arguments": {"path": "app.py"}})
    out = drive(monkeypatch, tmp_path / "drive", site, "/workspace", r"""
    f.height = 720;
    const active = () => all(".station.active").map(b => b.dataset.place);
    await until(() => active().length === 2);
    const meter = q('#project-shortcuts a[data-state="running"] progress');
    out.meter = !!meter && meter.max > 0 && meter.value < meter.max && meter.hasAttribute("aria-label");
    out.links = [q("#logs-link").search, q('[data-nav="logs"]').search];
    out.live = [active(), flat(q("#parallel")), flat(q("#activity-detail")), flat(q("#milestone-count"))];
    out.fit = ["#send", "#activity-detail"].every(s => q(s).getBoundingClientRect().bottom <= 720)
      && q("#scene").getBoundingClientRect().left > q("#composer").getBoundingClientRect().left;
    q(".station[data-place=bench]").click();
    out.calls = flat(q("#station-list"));
    q("#station-dialog [data-close]").click();
    q("#options-button").click();
    q("#mode").value = "project"; q("#mode").dispatchEvent(new Event("change"));
    const save = q("#options-dialog .primary");
    out.save = save.getBoundingClientRect().bottom <= 720 && save.getBoundingClientRect().top > 0;
    q("#options-dialog [data-close]").click();
    let stage = "review";
    tamper(u => !one.test(u) || stage === "back" ? null : stage === "offline" ? {status:503} : {edit: p => {
      let a = p.agents[0];
      a.role = "reviewer"; a.phase = "in review";
      a.turns = [{turn:1, calls:[{name:"bash", place:"bench", seconds:0.05, exit:1}]}];
      a.active_calls = [{what:"read_file", place:"shelf", brief:"review.py", call_id:"r"}];
      if (stage === "stop") { p.status = "stopped"; p.agents = []; }
      return p;
    }});
    await until(() => q("#worker .r-reviewer"));
    f.width = 1100;
    await sleep(100);
    out.review = [active(), q("#worker").dataset.at, !!q("#worker .mood-read"), flat(q("#activity-detail"))];
    out.quickFailure = flat(q("#tool-trail .error"));
    q(".station[data-place=shelf]").click();
    stage = "stop";
    await until(() => flat(q("#run-status")) === "stopped");
    out.end = [active(), !!q("#worker .mood-sleep"), flat(q("#parallel")), flat(q("#run-status"))];
    out.cleared = !flat(q("#station-list")).includes("Active");
    q("#station-dialog [data-close]").click();
    stage = "offline";
    await until(() => flat(q("#run-status")) === "Offline");
    out.offline = [flat(q("#run-status")), active()];
    stage = "back";
    await until(() => active().length === 2);
    out.back = active();
""")
    assert out["meter"]
    assert out["links"] == ["?project=" + PLANES] * 2
    assert out["live"] == [["shelf", "bench"], "2 tools", "pytest -q", "2 / 5 milestones passed"]
    assert out["fit"] and out["save"] and out["calls"] == "Active · pytest -q"
    assert out["review"] == [["shelf"], "shelf", True, "review.py"]
    assert out["end"] == [[], True, "", "stopped"]
    assert out["quickFailure"] == "× Tests" and out["cleared"]
    assert out["offline"] == ["Offline", []]
    assert out["back"] == ["shelf", "bench"]


@in_a_browser
def test_log_page_is_standalone_and_links_to_project_events(site, monkeypatch, tmp_path):
    out = drive(monkeypatch, tmp_path / "drive", site, "/logs", r"""
    f.width = 390; await sleep(100);
    out.standalone = !q(".working-area").offsetWidth && !!q("#log-empty").offsetWidth && !q("#more-logs").offsetWidth;
    q("#browse-work").click();
    out.logs = all("#project-shortcuts a").map(a => a.getAttribute("href"));
""")
    assert out["standalone"]
    assert sorted(out["logs"]) == sorted(["/logs?project=" + PLANES, "/logs?project=" + TIDE])


@in_a_browser
def test_workspace_quick_switch_uses_the_keyboard_and_respects_the_current_view(site, monkeypatch, tmp_path):
    out = drive(monkeypatch, tmp_path / "drive", site, "/workspace", r"""
    const press = (key, metaKey = false) => d().activeElement.dispatchEvent(new KeyboardEvent("keydown", {key, metaKey, bubbles:true}));
    press("k", true);
    out.focus = d().activeElement.id;
    const search = q("#switch-query");
    search.value = "paper"; search.dispatchEvent(new Event("input"));
    press("ArrowDown");
    out.selection = [all("#switch-results button").length, flat(d().activeElement)];
    press("ArrowUp"); press("Escape");
    out.closed = !q("#switch-dialog").open;
""")
    assert out["focus"] == "switch-query" and out["closed"]
    assert out["selection"][0] == 1 and "Paper planes" in out["selection"][1]


@in_a_browser
def test_parallel_stations_match_started_tools(monkeypatch, tmp_path, site, demo):
    working(demo, model(1, "bash", "bash", "read_file"),
            dict(type="tool_start", turn=1, index=1, call_id="tests", name="bash",
                 arguments={"command": "pytest -q"}),
            dict(type="tool_start", turn=1, index=2, call_id="read", name="read_file",
                 arguments={"path": "booking.py"}))
    seen = drive(monkeypatch, tmp_path, site, f"/p/{PLANES}", """
        await until(() => all(".call.going").length === 2);
        out.active = all(".spot.on").map(el => el.dataset.p).sort();
        out.tests = flat(q(".p-bench .plate b"));
        out.terminal = flat(q(".p-terminal .plate b"));
        out.focus = flat(q(".focusInfo"));
        out.running = all(".call.going").length;
    """)
    assert seen["active"] == ["bench", "shelf"] and seen["running"] == 2
    assert seen["terminal"] == "0" and seen["tests"] == "1"
    assert "pytest -q" in seen["focus"] and "booking.py" in seen["focus"]


@in_a_browser
def test_build_index_search_and_filter(monkeypatch, tmp_path, site, demo):
    working(demo, model(1, "bash"))
    seen = drive(monkeypatch, tmp_path, site, "/", """
        button(".filters", /Running/).click();
        out.paths = all(".resultRow").map(a => a.pathname);
        const search = q(".indexTools input");
        search.value = "tide";
        search.dispatchEvent(new Event("input"));
        out.empty = !q(".noHits").hidden;
        button(".filters", /All/).click();
        out.other = all(".resultRow").map(a => a.pathname);
        out.action = flat(q(".resultRow .openBuild"));
        f.width = 390;
        await until(() => q(".resultRow .reason").clientWidth < 390);
        const reason = q(".resultRow .reason");
        out.fits = reason.scrollWidth <= reason.clientWidth && reason.scrollHeight <= reason.clientHeight
          && q(".resultRow").getBoundingClientRect().right <= 390;
    """)
    assert seen == {"paths": [f"/p/{PLANES}"], "empty": True, "other": [f"/p/{TIDE}"],
                    "action": "Inspect failure", "fits": True}


@in_a_browser
def test_log_filter_keeps_the_open_record_and_real_repeats(monkeypatch, tmp_path, site, demo):
    event = dict(type="tool_start", name="bash", arguments={"command": "pytest -q"})
    working(demo, model(1, "bash", "bash"), dict(event, id="one"), dict(event, id="one"),
            dict(event, id="two"))
    seen = drive(monkeypatch, tmp_path, site, f"/logs?project={PLANES}", """
        await until(() => q('[data-event-id="two"]'));
        const first = q('[data-event-id="one"]');
        first.open = true;
        const search = q("#log-filter");
        search.value = "pytest"; search.dispatchEvent(new Event("input"));
        out.ids = all("#full-log .event").map(n => n.dataset.eventId);
        out.kept = first.isConnected && first.open;
        await until(() => first.querySelector("pre"));
        out.command = JSON.parse(first.querySelector("pre").textContent).arguments.command;
    """)
    assert seen == {"ids": ["one", "two"], "kept": True, "command": "pytest -q"}


@in_a_browser
def test_parallel_command_survives_folder_error_and_retry(site, monkeypatch, tmp_path):
    out = drive(monkeypatch, tmp_path / "drive", site, "/workspace", r"""
    q("#jump").click();
    button("#switch-results", /Start parallel builds/).click();
    await until(() => q("#new-dialog").open);
    const path = VALID_PATH;
    q("#new-path").value = path + "/no-such-folder";
    q("#new-form").requestSubmit();
    out.visible = await until(() => q("#new-dialog").open && q("#new-error").offsetHeight > 0 &&
      flat(q("#new-error")).includes("existing workspace"));
    q("#new-path").value = path;
    q("#new-form").requestSubmit();
    q("#new-form").requestSubmit();
    out.ready = await until(() => q("#options-dialog").open && q("#parallel-tools").open);
    out.project = q("#mode").value;
    out.clear = q("#new-error").hidden;
""".replace("VALID_PATH", json.dumps(str(tmp_path))))
    assert out == {"visible": True, "ready": True, "project": "project", "clear": True}

def test_live_reload_opt_in(demo, monkeypatch):
    import urllib.request

    monkeypatch.setenv("LINTEL_LIVE_RELOAD", "1")
    with serving(demo) as url:
        for page in ("/", "/workspace", "/logs"):
            with urllib.request.urlopen(url + page, timeout=5) as response:
                assert b'/_dev/live.js' in response.read()
        with urllib.request.urlopen(url + "/_dev/live.js", timeout=5) as response:
            assert b'/_dev/assets' in response.read()
        with urllib.request.urlopen(url + "/_dev/assets", timeout=5) as response:
            assert {"app.js", "app.css", "workspace.html"} <= set(json.load(response))


@in_a_browser
def test_enter_opens_typed_parent_instead_of_known_child(site, monkeypatch, tmp_path, demo):
    from lintel_harness.watch.studio import Studio

    parent = tmp_path / "parent"
    child = parent / "child"
    child.mkdir(parents=True)
    studio = Studio(demo)
    try:
        studio.create({"workspace": str(child)})
    finally:
        studio.close()
    out = drive(monkeypatch, tmp_path / "drive", site, "/workspace", r"""
    q("#new-session").click();
    const search = q(".palette-search input");
    await until(() => d().activeElement === search && flat(q("#palette-list")).includes("child"));
    Object.getOwnPropertyDescriptor(f.contentWindow.HTMLInputElement.prototype, "value").set.call(search, PARENT);
    search.dispatchEvent(new f.contentWindow.Event("input", {bubbles:true}));
    out.priority = await until(() => flat(q("#palette-list [aria-selected=true]")).includes("Use this folder"));
    search.dispatchEvent(new f.contentWindow.KeyboardEvent("keydown", {key:"Enter", bubbles:true}));
    out.opened = await until(() => !q("#new-dialog").open && q("#new-path").value === PARENT);
""".replace("PARENT", json.dumps(str(parent))))
    assert out == {"priority": True, "opened": True}


@in_a_browser
def test_planner_reopens_with_saved_execution(site, monkeypatch, tmp_path, demo):
    from lintel_harness.planner import Planner
    from lintel_harness.watch.studio import Studio
    from test_guided import complete

    monkeypatch.setenv("LINTEL_PROVIDER", "scripted")
    monkeypatch.setenv("LINTEL_EXECUTION", "docker")
    studio = Studio(demo)
    try:
        complete(Planner(studio), kind=["Website", "API"], idea="Review my booking app")
    finally:
        studio.close()
    out = drive(monkeypatch, tmp_path / "drive", site, "/workspace", r"""
    const select = () => q(".guide-summary select");
    const idle = () => !q("#project-guide").hasAttribute("aria-busy");
    async function resume() {
      q("#welcome-plan").click();
      await until(() => idle() && button("#guide-body", /Review my booking app/));
      button("#guide-body", /Review my booking app/).click();
      await until(() => idle() && select());
      return select().value;
    }
    out.before = await resume();
    select().value = "local";
    select().dispatchEvent(new f.contentWindow.Event("change", {bubbles:true}));
    await until(idle);
    out.errorMessage = flat(q("#guide-error"));
    button("#guide-actions", /Save & close/).click();
    await until(() => idle() && !q("#project-guide").open);
    out.after = await resume();
""")
    assert out == {"before": "docker", "after": "local", "errorMessage": ""}


@in_a_browser
def test_resume_visible_in_builds_and_workspace_after_later_chat(site, demo, monkeypatch, tmp_path):
    from lintel_harness.watch.studio import Studio
    from test_project import SOLO
    from test_workspace import request

    studio = Studio(demo)
    sid = studio.create({"workspace": str(tmp_path)})["id"]
    (tmp_path / "plan.toml").write_text('name = "Test"\n' + SOLO)
    monkeypatch.setattr(Studio, "start", lambda self, sid: None)
    state = studio.submit(sid, request("Build example", mode="project", plan="plan.toml"))
    source = state["messages"][0]
    source["status"] = "paused"
    studio.command(state, source)
    state.update(status="completed", current="f" * 32, queue=[])
    state["messages"].append({"role": "user", "status": "completed", "id": state["current"],
                              "text": "Later task", "time": time.time(), "attachments": []})
    studio.save(state)
    pid = source["project_id"]
    shutil.copytree(demo / PLANES, demo / pid)
    for route in ("/", "/p/" + pid, "/workspace?session=" + sid):
        out = drive(monkeypatch, tmp_path / "drive", site, route, r"""
        const resume = () => button(".run-control", /Resume project/);
        out.shown = await until(() => resume()?.getBoundingClientRect().height > 0);
        if (location && f.contentWindow.location.pathname === "/workspace" && out.shown) {
          tamper(() => null);
          resume().click();
          out.post = await until(() => asked.some(url => url.endsWith("/resume")));
          await sleep(1000);
          out.errorText = flat(q(".run-control [role=alert]"));
        }
        """)
        assert out["shown"], route
    assert out["post"] and not out["errorText"]
    saved = studio.session(sid)
    assert len(saved["queue"]) == 1 and saved["messages"][-1]["continuation"] == source["id"]
