// The control room: every build on one screen, and one build's whole run on one board. It reads three JSON routes and changes nothing.
export function startRoom() {
  "use strict";
  // a table keyed by names that come from a build: it has no inherited entries, so "constructor" is just a name
  function dict(from) { var d = Object.create(null); Object.keys(from || {}).forEach(function (k) { d[k] = from[k]; }); return d; }
  var W = window.HW, $ = W.$, h = W.h, add = W.add, fill = W.fill, icon = W.icon, money = W.money, span = W.span, ago = W.ago, count = W.count;
  var root = document.documentElement, main = $("room");
  var PID = (location.pathname.match(/^\/p\/([^/]+)$/) || [])[1] || null;
  if (PID && $("standalone-logs")) $("standalone-logs").href = "/logs?project=" + encodeURIComponent(PID);
  var READS = ["read_file", "list_files", "glob_files", "grep_text", "recall_event", "web_fetch"];
  var PLACE = dict({shelf: "file", board: "list", desk: "edit", terminal: "term", bench: "check", window: "globe"});
  var STAGES = [["task", "Task", "task"], ["build", "Build", "build"], ["check", "Check", "check"], ["review", "Review", "eye"], ["save", "Save", "save"], ["you", "You", "you"]];
  var KIND = dict({note: ["dim", "note"], "no review": ["warn", "no review"], unreviewed: ["warn", "not reviewed"], failed: ["bad", "failed"], stopped: ["warn", "stopped"],
    checkpoint: ["warn", "your turn"], warning: ["warn", "warning"], final: ["bad", "final gate"]});
  var LAMP = dict({running: "live", done: "ok", passed: "ok", failed: "bad", stopped: "warn", waiting: "warn", yours: "warn"});
  var SPEEDS = [1, 2, 4, 8], CAP = 250, KEEP = 5000, SLACK = 500, HELD = 12, ROUND = 40, PATIENCE = 20000;
  var SPOTS = [["shelf", "Files", "file"], ["board", "Plan", "list"], ["desk", "Desk", "edit"], ["terminal", "Terminal", "term"], ["bench", "Tests", "check"], ["window", "Web", "globe"]];

  function verb(c) {
    switch (c.name) {
      case "read_file": return "Reading";
      case "grep_text": return "Searching for";
      case "list_files": case "glob_files": return "Looking around";
      case "recall_event": return "Looking back at an old result";
      case "edit_file": return "Editing";
      case "write_file": return "Writing";
      case "update_plan": return "Updating its plan";
      case "web_fetch": return "Reading a web page";
      case "bash": return c.place === "bench" ? "Running the tests" : "Running";
      default: return "Using " + c.name;
    }
  }
  function outcome(c) {
    if (c.denied) return ["err", "not allowed"];
    if (c.timed_out) return ["err", "timed out"];
    var took = Number(c.seconds) >= 1 ? " · " + span(c.seconds) : "";
    if (c.exit !== undefined && c.exit !== null) return [c.exit === 0 ? "ok" : "err", "exit " + c.exit + took];
    return [c.error ? "err" : "ok", (c.error ? "failed" : "done") + took];
  }
  function moodOf(doing, role) {
    if (!doing) return "sleep";
    if (doing.state === "done") return doing.what === "completed" ? "done" : "sad";
    if (doing.state === "thinking") return role === "reviewer" ? "look" : "think";
    if (READS.indexOf(doing.what) >= 0) return role === "reviewer" ? "look" : "read";
    if (doing.what === "edit_file" || doing.what === "write_file" || doing.what === "update_plan") return "write";
    return "type";
  }
  function doingText(d, phase) {
    if (phase === "checking") return "waiting for the done-check";
    if (!d || d.state !== "tool") return "planning the next action";
    return verb({name: d.what, place: d.place}).toLowerCase();
  }
  function short(path) { return String(path || "").replace(/^\/(?:Users|home)\/[^/]+\//, "~/"); }
  function tail(path) { var parts = String(path || "").split("/").filter(Boolean); return parts[parts.length - 1] || ""; }
  function keyOf(e) { return e.stage + "/" + e.name; }
  // words an agent wrote, with its **bold** and `code` drawn as such; only ever built from text
  function inline(s) {
    var out = [], re = /\*\*([^*\n]+)\*\*|`([^`\n]+)`/g, at = 0, m;
    while ((m = re.exec(s))) { if (m.index > at) out.push(s.slice(at, m.index)); out.push(m[1] ? h("b", m[1]) : h("code", m[2])); at = re.lastIndex; }
    if (at < s.length) out.push(s.slice(at));
    return out;
  }
  function rich(text) {
    var out = [], para = [], list = null, code = null;
    function flush() { if (para.length) out.push(h("p", inline(para.join(" ")))); para = []; }
    String(text || "").split("\n").forEach(function (raw) {
      var line = raw.replace(/\s+$/, ""), m;
      if (code) { if (/^\s*```/.test(line)) { out.push(h("pre", code.join("\n"))); code = null; } else code.push(raw); return; }
      if (/^\s*```/.test(line)) { flush(); list = null; code = []; return; }
      if (!line.trim()) { flush(); list = null; return; }
      if ((m = /^\s*#{1,6}\s+(.*)$/.exec(line))) { flush(); list = null; out.push(h("h4", inline(m[1].replace(/\*\*/g, "")))); return; }
      if ((m = /^\s*(?:[-*•]|(\d+)[.)])\s+(.*)$/.exec(line))) {
        flush();
        var kind = m[1] ? "ol" : "ul";
        if (!list || list.kind !== kind) { list = {kind: kind, el: h(kind)}; if (m[1]) list.el.setAttribute("start", m[1]); out.push(list.el); }
        list.last = h("li", inline(m[2])); add(list.el, list.last);
        return;
      }
      if (list && /^\s/.test(raw)) { add(list.last, " ", inline(line.trim())); return; }
      list = null; para.push(line.trim());
    });
    if (code) out.push(h("pre", code.join("\n")));
    flush();
    return out;
  }
  function fact(label, value) { return h("span.fact", label + " ", h("b", value)); }
  // one question to the server; an answer that never comes is given up on, so nothing waits for it for ever
  function ask(url) {
    var stop = typeof AbortController === "function" ? new AbortController() : null, t = stop ? setTimeout(function () { stop.abort(); }, PATIENCE) : null;
    return fetch(url, {cache: "no-store", signal: stop ? stop.signal : undefined}).then(function (r) { return r.status === 404 ? {gone: true} : r.ok ? r.json() : null; })
      .catch(function () { return null; }).then(function (r) { clearTimeout(t); return r; });
  }
  // a drawing that breaks is written on the page and never stops what comes after it
  function safely(fn) {
    try { fn(); } catch (e) { root.dataset.error = (root.dataset.error ? root.dataset.error + " | " : "") + "draw: " + String(e && e.message || e); }
  }
  // a part built again keeps the keyboard where it was: the control with the same mark gets the focus back
  function marked(box, id) {
    return Array.prototype.filter.call(box.querySelectorAll("[data-f]"), function (el) { return el.getAttribute("data-f") === id; })[0] || null;
  }
  function keep(box, build) {
    var a = document.activeElement, id = a && a !== document.body && box.contains(a) ? a.getAttribute("data-f") : null;
    build();
    var again = id === null ? null : marked(box, id);
    if (again && document.activeElement !== again) again.focus({preventScroll: true});
  }
  // what something cost, said honestly: a sum that misses a part ends in a plus, and one that is not known is not $0.00
  function cash(v, vague, none) { return !vague ? money(v || 0) : v ? money(v) + "+" : none || "cost not known"; }
  // what one run cost: a sum its log could not give is never $0.00
  function runCash(t) {
    if (!t) return "n/a";
    if (!t.cost_unknown && t.cost !== null && t.cost !== undefined) return money(t.cost);
    var known = t.cost_known !== null && t.cost_known !== undefined ? t.cost_known : t.cost || 0;
    return known ? "at least " + money(known) : "cost unknown";
  }
  // a build's sum misses a part when its state says so, or when the agent at work has calls with no price
  function vagueOf(p) {
    return !!p.cost_unknown || !!(p.now && p.now.cost_unknown) || (p.agents || []).some(function (a) { return a.cost_unknown || !!(a.totals && a.totals.cost_unknown); });
  }
  // a part of the page is built again only when what it shows has changed
  function once(el, sig, build) { if (el.sig === sig) return false; el.sig = sig; build(); return true; }
  function lost(yes) { $("lost").hidden = !yes; }

  var FROM = null;
  function opened() { var a = document.activeElement; FROM = a && a.getAttribute ? a.getAttribute("data-f") : null; }
  function back() {
    if ($("m-text").open) return;  // a close that comes late, after it was opened again, is not this opening's
    var el = FROM && marked(document, FROM);
    FROM = null;
    if (el && document.activeElement !== el) el.focus({preventScroll: true});
  }
  $("m-text").addEventListener("shut", back);  // at once when the page closes it, not when the browser says so
  $("m-text").addEventListener("close", back);  // and when the browser does, on Escape

  // ---------------------------------------------------------------- every build
  var HOME = {metric: "cost", phases: dict(), all: dict(), moved: dict(), roads: null, road: [], jumped: false, sel: dict(), det: dict(), at: dict(), asked: dict(), cols: dict(), later: dict(), open: false, band: null, body: null, list: [], left: 0, due: null};
  var METRIC = dict({cost: ["Cost", "Where the money went"], time: ["Time", "Where the time went"], runs: ["Runs", "How many runs each milestone took"]});
  var TEMP = /^\/(?:private\/)?(?:tmp|var\/folders)\//, IDLE = 600, RANK = ["running", "waiting", "yours", "failed", "stopped"];
  function isTemp(p) { return TEMP.test(p.workspace || ""); }
  function nowText(n) {
    var role = n.role === "reviewer" ? "reviewer" : "builder";
    var title = n.title ? n.title + " · " : "";
    return title + role + " on milestone " + n.index + " · " + doingText(n.doing, n.phase);
  }
  function estimatedCost(p) {
    var value = spentOf(p), incomplete = vagueOf(p);
    var amount = incomplete && !value ? "Unavailable" : money(value || 0);
    return h("span.cost-estimate", {title: "Recorded API-equivalent estimate, not a subscription invoice. Missing usage is excluded."},
      "Est. API-equivalent cost: " + amount + (incomplete && value ? " · incomplete" : ""));
  }
  function beads(p) {
    var box = h("span.beads", {"aria-hidden": "true"});
    for (var i = 0; i < Math.min(p.milestones, 24); i++) {
      add(box, h("i" + (i < p.passed ? ".on" : i > p.passed ? "" : p.status === "running" ? ".at" : p.status === "failed" ? ".no" : "")));
    }
    return box;
  }
  function restText(p) {
    if (p.waiting) return "asleep until " + W.clock(p.waiting.until) + " · " + (p.waiting.why || "waiting");
    return (p.branch || "no branch") + " · " + ago(p.updated);
  }
  function planRow(p) {
    return h("a.plan", {href: "/p/" + p.id, "data-id": p.id, "data-f": "p:" + p.id}, h("span.lamp" + (LAMP[p.status] ? "." + LAMP[p.status] : "")), h("span.nm", W.readableName(p.name)),
      h("span.end", W.statusPill(p.status), h("span", p.passed + " of " + p.milestones + " · " + cash(spentOf(p), vagueOf(p)))),
      h("span.sub", beads(p), h("span.txt", p.now ? nowText(p.now) : restText(p))));
  }
  function grouped(list) {
    var by = dict(), keys = [];
    list.forEach(function (p) { var k = p.workspace || p.name; if (!by[k]) { by[k] = []; keys.push(k); } by[k].push(p); });
    return keys.map(function (k) { return {key: k, builds: by[k]}; });
  }
  function shortName(p, g) { var t = tail(g.key); return t && p.name.indexOf(t + "-") === 0 ? p.name.slice(t.length + 1) : p.name; }
  // what a build has cost: what its state file counts, and what the runs still going have cost so far
  function spentOf(p) {
    var g = p.going;
    if (g === undefined) { g = 0; (p.agents || []).forEach(function (a) { if (!a.counted) g += a.totals && a.totals.cost || 0; }); }
    return (p.spent || 0) + (g || 0);
  }
  function worth(e) { return HOME.metric === "runs" ? 1 : HOME.metric === "time" ? e.seconds || 0 : e.cost || 0; }
  function said(v) { return HOME.metric === "runs" ? count(v, "run") : HOME.metric === "time" ? span(v) : money(v); }
  function toneOf(e) { return e.checking ? "live" : e.kind === "build" ? (e.passed === true ? "ok" : e.passed === false ? "bad" : "warn") : e.unusable ? "void" : e.blocking.length ? "back" : "rev"; }
  // the agent on a milestone right now, if any: its run is not in the milestone's list until it ends
  function goingOn(b, s) { return s.status === "running" && b.agents ? b.agents.filter(function (a) { return a.milestone === s.id && !a.counted; })[0] || null : null; }
  function worthNow(a) { return !a ? 0 : HOME.metric === "runs" ? 1 : HOME.metric === "time" ? a.totals.seconds || 0 : a.totals.cost || 0; }
  function runWords(e) {
    return e.kind === "build" ? "builder pass " + e.n + ": " + (e.checking ? "the done-check is running" : e.verdict || e.cut_short || e.stop || "no verdict")
      : "review round " + e.n + ": " + (e.unusable || (e.blocking.length ? e.blocking.length + " sent back" : "nothing to fix"));
  }
  function day(ts) {
    var d = new Date(ts * 1000), now = new Date(), same = d.toDateString() === now.toDateString();
    return (same ? "today " : d.getDate() + " " + ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"][d.getMonth()] + " ") + W.clock(ts);
  }

  // a milestone said in full, for the dialog: what it was, how many runs it took, what it cost, and two ways into it
  function unsure(e) { return e.cost === null || e.cost === undefined; }
  function tallyOf(s) {
    var n = {builds: 0, reviews: 0, used: 0, back: 0, cost: 0, secs: 0, vague: false};
    s.runs.forEach(function (e) {
      n.cost += e.cost || 0; n.secs += e.seconds || 0; n.vague = n.vague || unsure(e);
      if (e.kind === "review") { n.reviews++; n.back += e.blocking.length; if (!e.unusable) n.used++; } else n.builds++;
    });
    return n;
  }
  function openStone(g, b, s) {
    var n = tallyOf(s), first = s.runs[0], last = s.runs[s.runs.length - 1];
    opened();
    W.show(shortName(b, g) + " · milestone " + s.index + " of " + b.stones.length, s.title || s.id,
      h("div.chips", W.statusPill(s.stage === "you" ? "yours" : s.status), s.runs.map(function (e) {
        return h("span.run." + (toneOf(e) === "rev" ? "ok" : toneOf(e) === "back" || toneOf(e) === "void" ? "warn" : toneOf(e)), {title: runWords(e)}, (e.kind === "build" ? "B" : "R") + e.n); })),
      h("dl.kv", h("dt", "cost"), h("dd", cash(n.cost, n.vague || vagueOf(b))), h("dt", "agent time"), h("dd", span(n.secs)),
        h("dt", "runs"), h("dd", count(n.builds, "builder pass", "builder passes") + ", " + count(n.reviews, "review")),
        h("dt", "sent back"), h("dd", n.back ? count(n.back, "finding") + " by the reviewer" : !s.review ? "not reviewed" : n.used ? "nothing" : n.reviews ? "no review could be used" : "not reviewed yet"),
        s.commit ? [h("dt", "saved as"), h("dd.mono", s.commit)] : null),
      s.summary || s.because ? h("div.prose", rich(s.summary || s.because)) : null,
      h("div.acts", h("a.btn.go", {href: "/p/" + b.id + (last ? "#run:" + keyOf(last) : "")}, icon("eye"), "Open it"),
        first ? h("a.btn", {href: "/p/" + b.id + "#replay:" + keyOf(first)}, icon("play"), "Replay it") : null));
  }
  // pointing at a bar or a block lights every mark of that milestone and says it in one line; a click opens it
  function choose(g, key) {
    var cut = key.lastIndexOf("/"), b = HOME.det[key.slice(0, cut)], s = b && b.stones[Number(key.slice(cut + 1))];
    if (!s || HOME.sel[g.key] === key) return s ? [b, s] : null;
    HOME.sel[g.key] = key;
    Object.keys(g.marks).forEach(function (k) { g.marks[k].forEach(function (el) { el.classList.toggle("sel", k === key); if (k === key) el.setAttribute("aria-current", "true"); else el.removeAttribute("aria-current"); }); });
    var n = tallyOf(s), a = goingOn(b, s);
    fill(g.readout, h("span.lamp" + (LAMP[s.status] ? "." + LAMP[s.status] : "")), h("b", shortName(b, g) + " · " + (s.title || s.id)),
      h("span", (a ? (a.role === "reviewer" ? "review round " + (a.round || 1) : "builder pass " + (a.attempt || 1)) + " going · " : "") + count(s.runs.length, "run") + (a ? " ended" : "") + " · "
        + cash(n.cost + (a ? a.totals.cost || 0 : 0), n.vague || vagueOf(b)) + (a ? " so far" : "") + " · " + span(n.secs + (a ? a.totals.seconds || 0 : 0)) + (n.back ? " · " + n.back + " sent back" : "")), h("em", "click for the whole story"));
    return [b, s];
  }
  function mark(g, key, el) {
    (g.marks[key] || (g.marks[key] = [])).push(el);
    ["mouseenter", "focus"].forEach(function (ev) { el.addEventListener(ev, function () { choose(g, key); }); });
    el.addEventListener("click", function () { var got = choose(g, key); if (got) openStone(g, got[0], got[1]); });
    return el;
  }
  // every run on one line of time; idle time between runs is drawn short, so a night between two plans does not flatten the work
  function timeline(g, builds) {
    var all = [], spans = [], total = 0;
    builds.forEach(function (p, lane) {
      var b = HOME.det[p.id];
      (b ? b.stones : []).forEach(function (s, si) {
        s.runs.forEach(function (e) { var z = Date.parse(e.time) / 1000; if (isFinite(z)) all.push({a: z - (e.seconds || 0), z: z, lane: lane, key: p.id + "/" + si, e: e, s: s}); });
      });
    });
    if (!all.length) return null;
    all.sort(function (x, y) { return x.a - y.a; });
    all.forEach(function (r) {
      var last = spans[spans.length - 1];
      if (last && r.a <= last.z) { last.z = Math.max(last.z, r.z); return; }
      spans.push({a: r.a, z: r.z, x: last ? last.x + (last.z - last.a) + Math.min(r.a - last.z, IDLE) : 0});
    });
    var end = spans[spans.length - 1];
    total = Math.max(1, end.x + (end.z - end.a));
    function pos(t) { for (var i = spans.length - 1; i >= 0; i--) if (t >= spans[i].a) return spans[i].x + Math.min(t, spans[i].z) - spans[i].a; return 0; }
    var lanes = builds.map(function (p) { return h("li.lane", h("span.lab", shortName(p, g)), h("span.rail")); });
    all.forEach(function (r) {
      var el = mark(g, r.key, h("button.blk." + toneOf(r.e), {type: "button", "data-f": "b:" + r.key + ":" + r.e.name, title: (r.s.title || r.s.id) + " · " + runWords(r.e) + " · " + span(r.e.seconds || 0),
        "aria-label": (r.s.title || r.s.id) + ", " + runWords(r.e)}));
      el.style.left = (100 * pos(r.a) / total).toFixed(2) + "%";
      el.style.width = Math.max(0.5, 100 * (r.z - r.a) / total).toFixed(2) + "%";
      add(lanes[r.lane].lastChild, el);
    });
    return h("div.when", h("div.chead", h("h3", "When each run happened"), h("span.ymax", day(all[0].a) + " to " + day(end.z) + (spans.length > 1 ? " · idle time drawn short" : ""))), h("ol.lanes", lanes));
  }
  function projPanel(g) {
    var builds = g.builds.slice().sort(function (a, b) { return (a.updated || 0) - (b.updated || 0); });
    var done = 0, total = 0, cost = 0, secs = 0, back = 0, max = 0, unknown = false, state = "", first = "", cols = h("ol.cols");
    g.marks = dict(); g.readout = h("p.readout", {"aria-live": "polite"});
    builds.forEach(function (p) {
      var b = HOME.det[p.id];
      done += p.passed; total += p.milestones; cost += spentOf(p); unknown = unknown || vagueOf(p) || !!b && vagueOf(b);
      if (RANK.indexOf(p.status) >= 0 && (!state || RANK.indexOf(p.status) < RANK.indexOf(state))) state = p.status;
      (b ? b.stones : []).forEach(function (s) {
        var v = 0; secs += s.seconds || 0;
        s.runs.forEach(function (e) { v += worth(e); if (e.kind === "review") back += e.blocking.length; });
        max = Math.max(max, v + worthNow(goingOn(b, s)));
      });
    });
    builds.forEach(function (p) {
      var b = HOME.det[p.id], bars = h("ol.bars");
      (b ? b.stones : []).forEach(function (s, si) {
        var v = 0, live = s.status === "running", key = p.id + "/" + si, going = worthNow(goingOn(b, s));
        s.runs.forEach(function (e) { v += worth(e); });
        v += going;
        var words = HOME.metric === "cost" ? cash(v, vagueOf(b) || s.runs.some(unsure)) : said(v), crates = s.runs.map(function (e) { var i = h("i." + toneOf(e)); i.style.flexGrow = String(Math.max(worth(e), max / 100, 0.01)); return i; });
        if (live && !s.runs.some(function (e) { return e.checking; })) { var now = h("i.live"); now.style.flexGrow = String(Math.max(going, max / 100, 0.01)); crates.push(now); }
        var dense = crates.length > 30, per = dense ? 5 : 10;  // a very tall tower is drawn in thin bands, and its shelf grows to hold it
        var bar = mark(g, key, h("button.stack" + (crates.length ? "" : ".pending") + (dense ? ".dense" : ""), {type: "button", "data-f": "s:" + key, title: (s.title || s.id) + " · " + words,
          "aria-label": "Milestone " + s.index + ", " + (s.title || s.id) + ": " + s.status + ", " + words}, crates));
        // every crate keeps its least height (8px, a thin band 3px, the live one 14px) and the 2px between two: none is squeezed out of sight
        bar.style.height = Math.max(12, crates.length * per - 2 + (bar.querySelector("i.live") ? 16 - per : 0), Math.round(180 * (max ? v / max : 0))) + "px";
        add(bars, h("li", bar));
        if (live || !first && (s.status === "failed" || s.status === "stopped")) first = key;
      });
      if (!b) add(bars, h("li.none", "reading"));
      add(cols, h("li.col" + (p.status === "running" ? ".lit" : ""), bars, h("a.cap", {href: "/p/" + p.id, "data-id": p.id, "data-f": "c:" + p.id}, h("span.lamp" + (LAMP[p.status] ? "." + LAMP[p.status] : "")), h("span.nm", shortName(p, g)),
        h("small", p.passed + "/" + p.milestones + " · " + cash(spentOf(p), vagueOf(p) || !!b && vagueOf(b), "n/a") + " · " + ago(p.updated)))));
    });
    // who keeps this store room: the agent at work, or the last one that was
    var newest = builds[builds.length - 1], now = null, maker = "", stuck = null;
    builds.forEach(function (p) {
      if (p.status === "running" && p.now) now = p.now;
      (HOME.det[p.id] ? HOME.det[p.id].stones : []).forEach(function (s) { s.runs.forEach(function (e) { if (e.kind === "build" && e.maker) maker = e.maker; }); });
    });
    if (newest && (newest.status === "failed" || newest.status === "stopped")) stuck = newest;
    var mood = now ? moodOf(now.doing, now.role) : stuck ? "sad" : total && done === total ? "done" : "sleep";
    var word = now ? "On milestone " + now.index : state === "running" ? "Getting ready" : state === "waiting" ? "Asleep until the limit lifts" : state === "yours" ? "Waiting for you" : stuck ? shortName(stuck, g) + " " + (stuck.status === "failed" ? "failed" : "stopped")
      : total && done === total ? "All " + total + " shelved" : total ? done + " of " + total + " shelved" : "";
    var keeper = h("div.keeper", {"aria-hidden": "true", "data-audit-skip": true}, word ? h("span.says", word) : null, h("span.duo", now ? W.art("trolley") : null, W.buddy(now ? now.maker : maker, now ? now.role : "builder", mood)));
    for (var i = builds.length - 1; i >= 0 && !first; i--) {
      var b = HOME.det[builds[i].id], n = b ? b.stones.length : 0;
      while (n-- > 0 && !first) if (b.stones[n].runs.length) first = builds[i].id + "/" + n;
      if (b && b.stones.length && !first && !i) first = builds[i].id + "/0";
    }
    var seg = h("div.seg", {role: "group", "aria-label": "What the bars measure"}, Object.keys(METRIC).map(function (m) {
      return h("button", {type: "button", "aria-pressed": HOME.metric === m ? "true" : "false", "data-m": m, "data-f": "m:" + g.key + ":" + m, on: {click: function () { HOME.metric = m; HOME.body.sig = null; drawHome(HOME.list); }}}, METRIC[m][0]); }));
    var panel = h("section.proj", h("header", h("h2", tail(g.key) || g.builds[0].name), g.key.indexOf("/") >= 0 ? h("span.where", short(g.key)) : null,
        W.statusPill(state || (total && done === total ? "done" : done ? "partial" : "idle"))),
      h("div.board", h("div.chart",
        h("div.store", h("div.top", h("div.stats", [[count(builds.length, "build").split(" ")[0], builds.length === 1 ? "build" : "builds"], [done + "/" + total, "milestones done"], [cash(cost, unknown, "n/a"), "spent"],
          [span(secs), "agent time"], [String(back), "sent back by review"]].map(function (x) { return h("span.stat", h("b", x[0]), h("span", x[1])); })),
          h("div.chead", h("h3", METRIC[HOME.metric][1]), max ? h("span.ymax", "tallest " + said(max)) : null, seg)), h("div.shelves", cols, keeper)),
        h("p.legend", [["ok", "pass that passed"], ["bad", "pass that failed its check"], ["warn", "pass cut short"], ["rev", "review"], ["back", "review that sent work back"], ["void", "review that could not be used"]].map(function (x) {
          return h("span", h("i." + x[0]), x[1]); })), g.readout, h("details.later", {open: HOME.later[g.key] ? "" : null, on: {toggle: function (e) { HOME.later[g.key] = e.target.open; }}}, h("summary", {"data-f": "l:" + g.key}, "When each run happened"), timeline(g, builds)))));
    g.cols = cols;
    var want = HOME.sel[g.key];
    HOME.sel[g.key] = null;
    if (want && g.marks[want]) choose(g, want); else if (first) choose(g, first); else fill(g.readout, "Nothing has been built here yet.");
    return panel;
  }
  function pips(n) {
    var at = !n ? 0 : n.phase === "checking" ? 2 : n.phase === "in review" ? 3 : 1;
    return h("span.pips", {"aria-hidden": "true"}, ["task", "build", "check", "review", "save"].map(function (k, i) {
      return h("i" + (i < at ? ".on" : i === at ? ".at" : ""), W.art("m-" + k), i === at && n ? h("u.pk", String(n.index)) : null, h("em", k)); }));
  }
  function nowBand(list) {
    var busy = list.filter(function (p) { return p.status === "running" || p.status === "waiting" || p.status === "yours"; });
    if (busy.length) return busy.map(function (p) {
      var n = p.now;
      return h("a.livecard" + (p.status === "running" ? "" : ".warn"), {href: "/p/" + p.id, "data-id": p.id, "data-f": "live:" + p.id}, n ? W.buddy(n.maker, n.role, moodOf(n.doing, n.role)) : W.buddy("", "builder", p.status === "running" ? "think" : "sleep"),
        h("b", {title: "Build: " + p.name}, W.projectName(p)), h("span.txt", n ? nowText(n) : p.waiting ? restText(p) : p.status === "yours" ? "built and saved · it waits for your review" : "getting the next milestone ready"),
        h("span.foot", beads(p), h("span", p.passed + " of " + p.milestones + " complete"), p.status === "running" ? W.pill("live", "In progress") : W.statusPill(p.status), estimatedCost(p)),
        p.status === "running" ? pips(n) : null, h("span.go", p.status === "running" ? "Watch it work" : "Open it", icon("next")));
    });
    var last = list.filter(function (p) { return !isTemp(p); })[0] || list[0];
    return h("div.quiet", W.buddy("", "builder", "sleep"), h("span", h("b", "Nothing is building right now."), last ? " Last change: " + last.name + ", " + ago(last.updated) + "." : ""),
      last && last.passed ? h("a.btn.go", {href: "/p/" + last.id + "#replay", "data-f": "q:replay"}, icon("play"), "Replay it") : null, last ? h("a.btn", {href: "/p/" + last.id, "data-f": "q:open"}, icon("eye"), "Open it") : null);
  }
  // ---------------------------------------------------------------- the road: every phase and plan of a series of builds, start to end
  var MON = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
  function dateText(d) { var m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(d || ""); return m ? Number(m[3]) + " " + MON[Number(m[2]) - 1] + " " + m[1] : ""; }
  function daysTo(d) {
    var m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(d || ""), now = new Date();
    return m ? Math.round((Date.UTC(+m[1], +m[2] - 1, +m[3]) - Date.UTC(now.getFullYear(), now.getMonth(), now.getDate())) / 864e5) : null;
  }
  function whenText(d) {
    var n = daysTo(d);
    return n === null ? "" : n > 1 ? "in " + n + " days" : n === 1 ? "tomorrow" : n === 0 ? "today" : n === -1 ? "a day late" : -n + " days late";
  }
  function legsOf(r) { var out = []; r.phases.forEach(function (ph, pi) { ph.legs.forEach(function (l) { out.push({l: l, pi: pi}); }); }); return out; }
  function legTone(l) { return l.status === "planned" ? "plan" : l.status === "ready" || l.status === "idle" ? "ready" : LAMP[l.status] || "dim"; }
  // a plan and a phase are known by name, so a road with one added before them keeps the keyboard where it was
  function legKey(l) { return l.file || "t:" + l.title; }
  function uniq(names) { var seen = Object.create(null); return names.map(function (n) { seen[n] = (seen[n] || 0) + 1; return JSON.stringify([n, seen[n]]); }); }
  function keys(r) {
    if (!r.keys) r.keys = {phase: uniq(r.phases.map(function (ph) { return ph.title; })), leg: uniq(legsOf(r).map(function (x) { return legKey(x.l); }))};
    return r.keys;
  }
  function legSize(l) {
    return l.status === "planned" ? (l.milestones ? "about " + count(l.milestones, "milestone") : "size not known yet")
      : l.status === "ready" || l.status === "idle" ? count(l.milestones, "milestone") + ", none built yet"
      : l.passed + " of " + count(l.milestones, "milestone") + " · " + cash(l.spent, l.cost_unknown);
  }
  function roadState(r) {
    var state = "";
    legsOf(r).forEach(function (x) { if (RANK.indexOf(x.l.status) >= 0 && (!state || RANK.indexOf(x.l.status) < RANK.indexOf(state))) state = x.l.status; });
    return r.status || state || (r.here === null && r.steps_done === r.steps ? "done" : r.passed || r.steps_done ? "partial" : "idle");
  }
  // where a phase stands: done, the one at work, one left with steps not done, or ahead
  function phaseTone(r, ph, pi) {
    var legs = ph.legs.every(function (l) { return l.status === "done"; }), steps = ph.steps.every(function (s) { return s.done; });
    if (legs && steps) return "ok";
    if (pi === r.phase) return "now";
    if (r.phase === null || pi < r.phase) return "open";
    return ph.due && daysTo(ph.due) < 0 ? "late" : "later";
  }
  // what the road says in three cards: the plan at work, the one after it, the next date due
  function roadCards(r) {
    var all = legsOf(r), here = r.here === null ? null : all[r.here], next = null, due = null;
    all.forEach(function (x, i) { if (!next && i !== r.here && x.l.status !== "done") next = x; });
    function soon(title, d, what) { if (d && (!due || d < due.due)) due = {title: title, due: d, what: what}; }
    r.phases.forEach(function (ph, pi) {
      ph.steps.forEach(function (s) { if (!s.done) soon(s.title, s.due, ""); });
      if (phaseTone(r, ph, pi) !== "ok") soon(ph.title, ph.due, "the end of the phase");
    });
    if (r.here !== null || r.steps_done < r.steps) soon(r.title, r.due, "the end of the road");
    var l = here && here.l, n = l && l.now;
    var now = !l ? (r.steps_done < r.steps ? "Every plan is built; steps by hand are left." : "Every plan is built and every step is done.")
      : l.status === "running" ? (n ? (n.role === "reviewer" ? "the reviewer" : "the builder") + " is on milestone " + n.index + " of " + l.milestones + ", " + doingText(n.doing, n.phase) : "getting the next milestone ready")
      : l.status === "waiting" ? "asleep until " + W.clock(l.waiting && l.waiting.until) + ", " + (l.waiting && l.waiting.why || "waiting")
      : l.status === "yours" ? "built and saved; it waits for your review" : l.status === "failed" ? (l.gate === "failed" ? "every milestone passed; the final check over the whole failed" : "stopped on a failed milestone") : l.status === "stopped" ? "stopped before the end"
      : l.status === "ready" || l.status === "idle" ? "written, not started" : "not written yet";
    function card(kind, ic, label, main, sub) { return h("div.r-card.r-" + kind, h("span.r-ic", icon(ic)), h("span.r-tx", h("small", label), main, h("span.r-sub", sub))); }
    return h("div.r-cards", {"aria-live": "polite"},
      r.active_extra ? card("now", "live", "Now", h("a.r-leg", {href: "/p/" + r.active_extra.id}, r.active_extra.name), "Working outside the listed plans") :
      card("now", "live", "Now", l && l.build ? h("a.r-leg", {href: "/p/" + l.build, "data-f": "rn:" + r.id}, l.title) : h("b", l ? l.title : r.title), now),
      r.active_extra && l ? card("next", "next", "Next on the road", h("b", l.title), legSize(l)) :
      next ? card("next", "next", "Next", h("b", next.l.title), legSize(next.l)) : card("next", "next", "Next", h("b", "Nothing after it"), "the last plan on the road"),
      due ? card("due" + (daysTo(due.due) < 0 ? ".t-late" : ""), "bell", "Due", h("b", due.title), dateText(due.due) + ", " + whenText(due.due) + (due.what ? " · " + due.what : ""))
        : card("due", "bell", "Due", h("b", "Nothing dated"), "nothing left has a date"));
  }
  function openLeg(r, x, i) {
    var l = x.l, ph = r.phases[x.pi], box = document.getElementById("m-text");
    if (!box || !box.open) opened();  // one opened from a phase's dialog gives the keyboard back to the phase's sign
    W.show(r.title + " · phase " + (x.pi + 1) + " of " + r.phases.length + " · plan " + (i + 1) + " of " + r.plans, l.title,
      h("div.chips", W.statusPill(l.status), l.about ? W.pill("dim", "size guessed") : null),
      h("dl.kv", h("dt", "phase"), h("dd", ph.title), h("dt", "milestones"), h("dd", legSize(l)),
        l.file ? [h("dt", "plan file"), h("dd.mono", l.file)] : null, l.bad ? [h("dt", "plan file"), h("dd", l.bad)] : null,
        l.updated ? [h("dt", "last change"), h("dd", ago(l.updated))] : null),
      l.stones.length ? h("ol.stones", l.stones.map(function (s, si) {
        var tone = s.done ? "ok" : s.now ? "live" : "";
        return h("li" + (tone ? ".t-" + tone : ""), h("span.lamp" + (tone ? "." + tone : "")), h("span", s.title || s.id)); }))
        : h("p", l.status === "planned" ? "Its plan is not written yet; its size is a guess." : "Its plan names no milestones."),
      l.build ? h("div.acts", h("a.btn.go", {href: "/p/" + l.build}, icon("eye"), "Open it")) : null);
  }
  function phaseBits(ph) {
    var done = 0, total = 0, built = 0, sd = 0, unsized = 0;
    ph.legs.forEach(function (l) { done += l.passed; total += l.milestones; if (l.status === "done") built++; if (l.status === "planned" && !l.milestones) unsized++; });
    ph.steps.forEach(function (s) { if (s.done) sd++; });
    return {done: done, total: total, sd: sd, pct: unsized ? null : total ? Math.round(100 * done / total) : ph.steps.length ? Math.round(100 * sd / ph.steps.length) : 0,
      words: [ph.legs.length ? built + " of " + count(ph.legs.length, "plan") + " built" : null, total ? done + " of " + (ph.legs.some(function (l) { return l.about; }) ? "about " : "") + total + " milestones" : null,
        unsized ? count(unsized, "plan") + " not sized yet" : null,
        ph.steps.length ? sd + " of " + count(ph.steps.length, "step") + " done" : null].filter(Boolean).join(" · ") || "nothing listed yet"};
  }
  // one phase's plans and steps as rows: a plan opens its own story
  function phaseRows(r, pi, from) {
    var all = legsOf(r), ph = r.phases[pi], k = from;
    return ph.legs.map(function (l) {
      var at = k++;
      return h("li", h("button.r-legrow.t-" + legTone(l) + (at === r.here ? ".r-here" : ""), {type: "button", "data-f": "rl:" + r.id + ":" + keys(r).leg[at], on: {click: function () { openLeg(r, all[at], at); }}},
        h("span.lamp" + (LAMP[l.status] ? "." + LAMP[l.status] : "")), h("span.r-nm", l.title), h("span.r-sz", legSize(l)), at === r.here ? h("span.r-pin", "you are here") : W.statusPill(l.status)));
    }).concat(ph.steps.map(function (s) {
      return h("li.r-steprow" + (s.done ? ".t-ok" : s.due && daysTo(s.due) < 0 ? ".t-late" : ""), icon(s.done ? "ok" : "ring"), h("span.r-nm", s.title),
        s.due ? h("span.r-sz", dateText(s.due) + (s.done ? "" : ", " + whenText(s.due))) : h("span.r-sz", s.done ? "done" : "by hand"));
    }));
  }
  function firstLeg(r, pi) { var n = 0; for (var i = 0; i < pi; i++) n += r.phases[i].legs.length; return n; }
  function openPhase(r, pi) {
    var ph = r.phases[pi], b = phaseBits(ph);
    opened();
    W.show(r.title + " · phase " + (pi + 1) + " of " + r.phases.length, ph.title,
      h("div.chips", W.pill(phaseTone(r, ph, pi) === "ok" ? "ok" : phaseTone(r, ph, pi) === "now" ? "live" : "dim", phaseTone(r, ph, pi) === "ok" ? "done" : phaseTone(r, ph, pi) === "now" ? "the work is here" : "ahead"),
        ph.due ? W.pill("dim", "due " + dateText(ph.due)) : null),
      h("p", b.words), b.pct === null ? null : h("span.r-meter", {"aria-hidden": "true"}, h("i", {style: "width:" + Math.round(b.pct) + "%"})),
      h("ol.r-rows", phaseRows(r, pi, firstLeg(r, pi))));
  }

  // the road drawn: a lane from the start to the finish gate, a stone on its middle line for each milestone, a sign for each phase, the worker where the work stands
  var SH = 290;
  function roadY(x) { return 182 + 15 * Math.sin(x / 120) + 6 * Math.sin(x / 43 + 1); }
  function sv(tag, attrs, kids) {
    var el = document.createElementNS(W.SVG, tag);
    Object.keys(attrs || {}).forEach(function (k) { el.setAttribute(k, attrs[k]); });
    (kids || []).forEach(function (c) { if (c) el.appendChild(c); });
    return el;
  }
  function named(el, words) { var t = sv("title"); t.textContent = words; el.appendChild(t); return el; }
  function lane(a, z, f) { var d = "", x; for (x = a; x < z; x += 8) d += (d ? "L" : "M") + x.toFixed(1) + " " + f(x).toFixed(1); return d + "L" + z.toFixed(1) + " " + f(z).toFixed(1); }
  function pct(v, of) { return (100 * v / of).toFixed(3) + "%"; }
  // where everything stands on the road, left to right: the phases by their size, each plan's milestones evenly in its stretch
  var LAND = 1100;  // a short road is spread to this width, not drawn larger
  function landOf(r) {
    var x = 84, all = [], here = null, flags = [];
    var sizes = r.phases.map(function (ph, pi) {
      var units = ph.steps.length * 1.3;
      ph.legs.forEach(function (l) { units += Math.max(1, l.milestones); });
      return {units: units, w: Math.max(pi === r.phase ? 170 : 84, 9 * Math.max(units, 2))};  // room for the signs two apart, which share a side
    });
    var natural = sizes.reduce(function (s, z) { return s + z.w; }, 0), spread = Math.max(1, (LAND - 180) / Math.max(natural, 1));
    var phases = r.phases.map(function (ph, pi) {
      var units = sizes[pi].units;
      var w = sizes[pi].w * spread, a = x, at = a + 10, per = (w - 20) / Math.max(units, 1);
      ph.legs.forEach(function (l) {
        var m = Math.max(1, l.milestones), k = all.length, stones = [], st = l.milestones && l.stones && l.stones.length === l.milestones ? l.stones : null, cur = -1, i;
        if (st) { for (i = 0; i < m && cur < 0; i++) if (st[i].now) cur = i; for (i = 0; i < m && cur < 0; i++) if (!st[i].done) cur = i; } else cur = l.passed;
        for (i = 0; i < m; i++) {
          var sx = at + (i + 0.5) * per, done = st ? st[i].done : i < l.passed;
          var tone = done ? "ok" : l.status === "planned" ? "plan" : l.status === "ready" || l.status === "idle" ? "ready"
            : i === cur ? (l.status === "running" ? "live" : l.status === "failed" ? "bad" : l.status === "done" ? "ok" : "warn") : "todo";
          stones.push({x: sx, tone: tone});
          if (k === r.here && i === (cur < 0 ? m - 1 : Math.min(cur, m - 1))) here = sx;
        }
        all.push({l: l, pi: pi, a: at, z: at + m * per, stones: stones});
        at += m * per;
      });
      ph.steps.forEach(function (s, si) {
        var fx = at + (0.5 + si) * per * 1.3;
        flags.push({x: fx, s: s});
        if (here === null && r.here === null && r.phase === pi && !s.done && !flags.some(function (f) { return f.mine; })) { here = fx; flags[flags.length - 1].mine = true; }
      });
      x += w;
      return {ph: ph, pi: pi, a: a, w: w, mid: a + w / 2};
    });
    var W = x + 96;
    return {W: W, phases: phases, legs: all, flags: flags, here: here === null ? (r.phase === null ? W - 58 : phases[r.phase].mid) : here};
  }
  // a seeded walk, so the same road always has its trees and clouds in the same places
  function seeded(n) { var s = n % 2147483647 || 1; return function () { s = s * 16807 % 2147483647; return (s - 1) / 2147483646; }; }
  function scenery(r, L) {
    var g = sv("g", {"class": "r-scenery"}), rnd = seeded(L.W * 7 + r.phases.length * 131), sky = "r-sky-" + r.id;
    g.appendChild(sv("defs", {}, [sv("linearGradient", {id: sky, x1: "0", y1: "0", x2: "0", y2: "1"}, [sv("stop", {offset: "0", "class": "r-sky1"}), sv("stop", {offset: "1", "class": "r-sky2"})])]));
    g.appendChild(sv("rect", {x: 0, y: 0, width: L.W, height: SH, fill: "url(#" + sky + ")"}));
    for (var i = 0; i < Math.round(L.W / 40); i++) g.appendChild(sv("circle", {"class": "r-star moon", cx: (rnd() * L.W).toFixed(0), cy: (8 + rnd() * 80).toFixed(0), r: (0.6 + rnd() * 1.2).toFixed(1)}));
    g.appendChild(sv("circle", {"class": "r-moon moon", cx: L.W - 150, cy: 42, r: 15}));
    g.appendChild(sv("g", {"class": "r-sun sun"}, [sv("circle", {cx: L.W - 150, cy: 44, r: 17}), sv("path", {d: "M" + (L.W - 150) + " 14v-8M" + (L.W - 150) + " 74v8M" + (L.W - 180) + " 44h-8M" + (L.W - 120) + " 44h8"})]));
    for (i = 0; i < Math.max(3, Math.round(L.W / 260)); i++) {
      var cx = 60 + rnd() * (L.W - 120), cy = 26 + rnd() * 46, s = 0.7 + rnd() * 0.6;
      g.appendChild(sv("g", {"class": "r-cloud c" + (i % 3), transform: "translate(" + cx.toFixed(0) + " " + cy.toFixed(0) + ") scale(" + s.toFixed(2) + ")"}, [
        sv("ellipse", {cx: 0, cy: 6, rx: 30, ry: 10}), sv("ellipse", {cx: -12, cy: 0, rx: 14, ry: 11}), sv("ellipse", {cx: 9, cy: -3, rx: 17, ry: 14})]));
    }
    function hill(base, a1, p1, a2, p2) { return function (x) { return base + a1 * Math.sin(x / p1 + 2) + a2 * Math.sin(x / p2); }; }
    var far = hill(124, 16, 170, 7, 61), near = hill(152, 12, 110, 5, 37);
    g.appendChild(sv("path", {"class": "r-hill2", d: lane(0, L.W, far) + "L" + L.W + " " + SH + "L0 " + SH + "Z"}));
    g.appendChild(sv("path", {"class": "r-hill1", d: lane(0, L.W, near) + "L" + L.W + " " + SH + "L0 " + SH + "Z"}));
    for (var tx = 30 + rnd() * 60; tx < L.W - 40; tx += 70 + rnd() * 110) {
      if (L.phases.some(function (p) { return Math.abs(p.mid - tx) < 70; }) || Math.abs(L.here - tx) < 50 || tx < 80 || tx > L.W - 100) continue;
      var ty = near(tx) + 4, big = 0.8 + rnd() * 0.5;
      g.appendChild(sv("g", {"class": "r-tree", transform: "translate(" + tx.toFixed(0) + " " + ty.toFixed(0) + ") scale(" + big.toFixed(2) + ")"}, [
        sv("rect", {"class": "r-trunk", x: -2.5, y: -12, width: 5, height: 14, rx: 2}), sv("circle", {cx: 0, cy: -20, r: 11}), sv("circle", {cx: -7, cy: -14, r: 7}), sv("circle", {cx: 7, cy: -14, r: 7})]));
    }
    var house = sv("g", {"class": "r-house", transform: "translate(40 " + (roadY(40) - 8).toFixed(0) + ")"}, [
      sv("rect", {x: -18, y: -28, width: 36, height: 28, rx: 3}), sv("path", {"class": "r-roof", d: "M-23 -26 0 -46 23 -26Z"}), sv("rect", {"class": "r-door", x: -5, y: -15, width: 10, height: 15, rx: 2}),
      sv("rect", {"class": "r-win", x: 8, y: -22, width: 7, height: 7, rx: 1.5})]);
    g.appendChild(house);
    var gx = L.W - 58, gy = roadY(gx), gate = sv("g", {"class": "r-gate", transform: "translate(" + gx.toFixed(0) + " " + gy.toFixed(0) + ")"}, [
      sv("rect", {"class": "r-post", x: -24, y: -62, width: 6, height: 74, rx: 3}), sv("rect", {"class": "r-post", x: 18, y: -62, width: 6, height: 74, rx: 3})]);
    for (var ci = 0; ci < 8; ci++) gate.appendChild(sv("rect", {"class": ci % 2 ? "r-chk" : "r-chk2", x: -18 + ci * 4.5, y: -60, width: 4.5, height: 7}));
    for (ci = 0; ci < 8; ci++) gate.appendChild(sv("rect", {"class": ci % 2 ? "r-chk2" : "r-chk", x: -18 + ci * 4.5, y: -53, width: 4.5, height: 7}));
    gate.appendChild(sv("path", {"class": "r-pennant", d: "M24 -62 46 -55 24 -48Z"}));
    g.appendChild(gate);
    return g;
  }
  function roadScene(r) {
    var L = landOf(r), svg = sv("svg", {"class": "r-svg", viewBox: "0 0 " + L.W + " " + SH, "aria-hidden": "true", focusable: "false"});
    svg.style.minWidth = Math.round(L.W * 0.82) + "px";
    svg.appendChild(scenery(r, L));
    var d = lane(14, L.W - 30, roadY);
    svg.appendChild(sv("path", {"class": "r-edge", d: d}));
    svg.appendChild(sv("path", {"class": "r-way", d: d}));
    L.phases.forEach(function (p, n) { if (n) svg.appendChild(sv("rect", {"class": "r-mark", x: (p.a - 2).toFixed(1), y: (roadY(p.a) - 20).toFixed(1), width: 4, height: 9, rx: 2})); });
    L.legs.forEach(function (g) {
      var done = 0;  // paved from its start up to the first milestone not built
      while (done < g.stones.length && g.stones[done].tone === "ok") done++;
      if (done) svg.appendChild(sv("path", {"class": "r-paved", d: lane(g.a + 2, g.a + (g.z - g.a) * done / g.stones.length - 2, roadY)}));
    });
    L.legs.forEach(function (g) {
      var grp = named(sv("g", {"class": "r-plan"}), g.l.title + ": " + legSize(g.l));
      g.stones.forEach(function (s) { grp.appendChild(sv("circle", {"class": "r-peb t-" + s.tone, cx: s.x.toFixed(1), cy: roadY(s.x).toFixed(1), r: s.tone === "live" ? 6 : 4.2})); });
      svg.appendChild(grp);
    });
    L.flags.forEach(function (f) {
      var late = !f.s.done && f.s.due && daysTo(f.s.due) < 0;
      svg.appendChild(named(sv("rect", {"class": "r-dia" + (f.s.done ? " t-ok" : late ? " t-late" : ""), x: -5, y: -5, width: 10, height: 10, rx: 2,
        transform: "translate(" + f.x.toFixed(1) + " " + roadY(f.x).toFixed(1) + ") rotate(45)"}), f.s.title + (f.s.done ? " · done" : f.s.due ? " · due " + dateText(f.s.due) : "")));
    });
    var cur = r.phase === null ? -1 : r.phase;
    var signs = L.phases.map(function (p) {
      var tone = phaseTone(r, p.ph, p.pi), down = cur < 0 ? p.pi % 2 === 0 : Math.abs(p.pi - cur) % 2 === 0, el = h("button.r-sign.t-" + tone + (down ? ".r-down" : ".r-up"), {type: "button", "data-f": "rs:" + r.id + ":" + keys(r).phase[p.pi],
        title: (p.pi + 1) + ". " + p.ph.title + " · " + phaseBits(p.ph).words, "aria-label": "Phase " + (p.pi + 1) + ", " + p.ph.title + ": " + phaseBits(p.ph).words, on: {click: function () { openPhase(r, p.pi); }}},
        h("span.r-plank", h("b", tone === "ok" ? icon("ok") : String(p.pi + 1)), h("em", p.ph.title)));
      el.style.left = pct(p.mid, L.W); el.style.top = pct(roadY(p.mid), SH);
      return el;
    });
    var l = r.here === null ? null : legsOf(r)[r.here].l, n = l && l.now, end = r.here === null && r.phase === null;
    var mood = end ? "done" : !l ? "think" : l.status === "running" ? (n ? moodOf(n.doing, n.role) : "think") : l.status === "failed" ? "sad" : l.status === "yours" ? "look" : "sleep";
    var words = end ? "We made it!" : !l ? "Steps by hand now" : l.status === "running" ? (n ? "Milestone " + n.index + " of " + l.milestones : "Getting ready")
      : l.status === "waiting" ? "Asleep till " + W.clock(l.waiting && l.waiting.until) : l.status === "yours" ? "Your turn" : l.status === "failed" ? "Stuck here" : l.status === "stopped" ? "Paused here" : "Up next";
    if (r.active_extra) { mood = "think"; words = "Working off road"; }
    var walker = h("span.r-walker" + (r.active_extra || l && l.status === "running" ? ".r-busy" : ""), {"aria-hidden": "true", "data-audit-skip": true}, h("span.r-bubble", words), W.buddy(n ? n.maker : "", n ? n.role : "builder", mood));
    walker.style.left = pct(L.here, L.W); walker.style.top = pct(roadY(L.here), SH);
    var ends = [h("span.r-endlab", {"aria-hidden": "true"}, "Start"), h("span.r-endlab", {"aria-hidden": "true"}, r.due ? "Live " + dateText(r.due) : "The end")];
    ends[0].style.left = pct(40, L.W); ends[1].style.left = pct(L.W - 58, L.W);
    var land = h("div.r-land", svg, h("div.r-over", ends, signs, walker));
    land.here = L.here / L.W;
    return land;
  }
  function roadPanel(r) {
    if (r.broken) return h("section.road", {id: "road-" + r.id}, h("header", h("h2", r.title)), h("p.warnline", r.broken));
    var at = r.phase === null ? r.phases.length : r.phase, share = r.milestones ? Math.round(100 * r.passed / r.milestones) : 0, i = 0;
    var phases = h("ol.r-phases", r.phases.map(function (ph, pi) {
      var tone = phaseTone(r, ph, pi), b = phaseBits(ph), key = r.id + ":" + keys(r).phase[pi], from = i;
      i += ph.legs.length;
      var open = key in HOME.phases ? HOME.phases[key] : tone === "now";
      return h("li.r-phase.t-" + tone, h("details", {open: open ? "" : null, on: {toggle: function (e) { HOME.phases[key] = e.target.open; }}},
        h("summary", {"data-f": "rp:" + key}, h("span.r-badge", tone === "ok" ? icon("ok") : String(pi + 1)), h("span.r-ttl", h("b", ph.title), h("small", b.words)),
          ph.due ? h("span.r-due", dateText(ph.due)) : null, b.pct === null ? null : h("span.r-bar", {"aria-hidden": "true"}, h("i", {style: "width:" + Math.round(b.pct) + "%"}))),
        h("ol.r-rows", phaseRows(r, pi, from))));
    }));
    var figs = [["flag", (at < r.phases.length ? at + 1 : r.phases.length) + " / " + r.phases.length, "phase · " + (r.phases[at] ? r.phases[at].title : "all done")],
      r.unsized ? ["box", r.passed + " / ?", "milestones done · " + count(r.unsized, "plan") + " not sized yet"] : ["box", r.passed + " / " + (r.about ? "~" : "") + r.milestones, "milestones done · " + share + "%"], ["task", r.built + " / " + r.plans, "plans built"],
      r.due ? ["bell", String(Math.max(0, daysTo(r.due))), "days to " + dateText(r.due)] : ["save", cash(r.spent, r.vague, "n/a"), "spent so far"]];
    var land = roadScene(r), scroll = h("div.r-scroll", {"data-id": r.id}, land);
    scroll.addEventListener("scroll", function () { if (!scroll.quiet) HOME.moved[r.id] = scroll.scrollLeft; });
    scroll.land = land;
    return h("section.road", {id: "road-" + r.id, "aria-label": "The whole road of " + r.title},
      h("header", h("span.r-eyebrow", icon("flag"), "The whole road"), h("h2", r.title), W.statusPill(roadState(r)), h("span.r-spent", cash(r.spent, r.vague, "n/a") + " spent"), r.goal ? h("p.r-goal", r.goal) : null),
      h("div.r-figs", figs.map(function (x, n) { return h("div.r-fig." + ["r-f0", "r-f1", "r-f2", "r-f3"][n], h("span.r-ic", icon(x[0])), h("b", x[1]), h("span", x[2]), n === 1 && !r.unsized ? h("span.r-meter", {"aria-hidden": "true"}, h("i", {style: "width:" + Math.round(share) + "%"})) : null); })),
      scroll, h("p.r-hint", {"aria-hidden": "true"}, "Slide along the road to see every phase"),
      roadCards(r),
      h("details.r-all", {open: HOME.all[r.id] ? "" : null, on: {toggle: function (e) { HOME.all[r.id] = e.target.open; }}},
        h("summary", {"data-f": "ra:" + r.id}, icon("list"), h("span", "Every phase and plan, in order"), h("small", count(r.phases.length, "phase") + " · " + count(r.plans, "plan") + " · " + count(r.steps, "step") + " by hand"), icon("down")),
        phases),
      r.twice && r.twice.length ? h("p.warnline", "Named more than once on the road, counted at the first place: " + r.twice.join(", ")) : null,
      r.others.length ? h("p.warnline", "Built from this folder but not on the road: ", r.others.map(function (o, n) { return [n ? ", " : "", h("a", {href: "/p/" + o.id}, o.name)]; })) : null);
  }
  // the road in view starts where the work stands, unless the reader moved it
  function aim() {
    Array.prototype.forEach.call(HOME.roads.querySelectorAll(".r-scroll"), function (s) {
      var id = s.getAttribute("data-id"), room = s.scrollWidth - s.clientWidth;
      if (room <= 0) return;
      s.quiet = true;
      s.scrollLeft = id in HOME.moved ? Math.min(HOME.moved[id], room) : Math.max(0, Math.min(room, s.land.here * s.scrollWidth - s.clientWidth / 2));
      s.quiet = false;
    });
  }
  function drawRoads(roads) {
    var sig = JSON.stringify([roads, Math.floor(Date.now() / 36e5)]);
    once(HOME.roads, sig, function () { keep(HOME.roads, function () { fill(HOME.roads, roads.map(roadPanel)); }); aim(); });
    if (!HOME.jumped && roads.length && /^#road-/.test(location.hash)) {
      HOME.jumped = true;
      var el = document.getElementById(location.hash.slice(1));
      if (el) el.scrollIntoView({block: "start"});
    }
  }
  function priority(p) {
    if (p.asking || p.status === "yours") return 0;
    if (p.status === "failed") return 1;
    if (p.status === "running") return 2;
    if (p.status === "waiting") return 3;
    return 4;
  }
  function buildReason(p) {
    var b = HOME.det[p.id], n = p.now;
    if (p.asking) return "A question needs your answer";
    if (n) return n.doing && n.doing.brief || nowText(n);
    if (p.status === "running") return "Preparing the next step";
    if (p.status === "waiting") return restText(p);
    if (b && b.status === p.status) {
      var issue = b.needs.find(function (x) { return x.kind === "failed" || x.kind === "final" || x.kind === "checkpoint" || x.kind === "stopped"; });
      if (issue) return issue.text || issue.where || "Check the last run";
    }
    return restText(p);
  }
  function buildIndex() {
    var input = h("input", {type: "search", placeholder: "Find a build or folder", "aria-label": "Find a build or folder"});
    var filters = h("div.filters", {role:"group", "aria-label":"Filter builds"});
    var rows = h("div.results"), empty = h("p.noHits", "No matching builds.");
    var mode = "All", choices = {All:function () {return true;}, Attention:function (p) {return priority(p) < 2;},
      Running:function (p) {return p.status === "running";}, Paused:function (p) {return p.status === "stopped" || p.status === "waiting";}};
    var buttons = Object.keys(choices).map(function (key) {
      var button = h("button", {type:"button", on:{click:function () { mode = key; update(); }}}, key, h("b"));
      add(filters, button); return button;
    });
    function update() {
      var query = input.value.trim().toLowerCase();
      var found = HOME.list.filter(function (p) { return [p.name, p.workspace, p.branch, p.id].join(" ").toLowerCase().indexOf(query) >= 0; });
      Object.keys(choices).forEach(function (key, i) {
        buttons[i].setAttribute("aria-pressed", String(mode === key));
        fill(buttons[i].lastChild, String(found.filter(choices[key]).length));
      });
      var list = found.filter(choices[mode]).sort(function (a,b) { return priority(a) - priority(b); });
      empty.hidden = !!list.length;
      var items = list.map(function (p) { return [p.id, p.name, p.status, !!p.asking, p.passed, p.milestones, buildReason(p).slice(0,300), cash(spentOf(p),vagueOf(p))]; });
      once(rows, JSON.stringify(items), function () { keep(rows, function () {
        fill(rows, list.map(function (p,i) {
          var msg = items[i][6];
          var action = p.asking ? "Answer question" : p.status === "yours" ? "Review build" :
            p.status === "failed" ? "Inspect failure" : "";
          return h("a.resultRow", {"data-attention":action ? p.status : "", href:"/p/" + p.id, "data-f":"result:" + p.id, title:p.workspace + " · " + p.branch},
            p.asking ? W.pill("warn", "question") : W.statusPill(p.status), h("b", W.readableName(p.name)),
            h("span.reason", {title:msg}, msg),
            h("span.count", p.passed + " / " + p.milestones + " passed"), h("span.cost", items[i][7]),
            h("span.openBuild", action, icon("disclose")));
        }));
      }); });
    }
    input.addEventListener("input", update);
    input.addEventListener("keydown", function (e) { if (e.key === "Enter" && rows.firstChild) rows.firstChild.click(); });
    document.addEventListener("keydown", function (e) {
      if (e.key !== "/" || e.metaKey || e.ctrlKey || e.altKey || $("m-text").open || /INPUT|TEXTAREA|SELECT/.test(e.target.tagName)) return;
      e.preventDefault(); input.focus(); input.select();
    });
    HOME.updateIndex = update;
    return h("section.buildIndex", {"aria-label":"Build overview"}, h("div.indexTools", filters, input), rows, empty);
  }
  function drawHome(list) {
    list = list.slice().sort(function (a, b) { return (b.updated || 0) - (a.updated || 0); });
    HOME.list = list;
    var working = list.filter(function (p) { return p.status === "running"; }).length, spent = 0, vague = false;
    list.forEach(function (p) { spent += spentOf(p); vague = vague || vagueOf(p); });
    once($("here"), "home", function () { fill($("here"), h("h1", "Builds")); });
    fill($("facts"), fact("builds", list.length), fact("working", working), fact("spent", cash(spent, vague, "n/a")));
    if (!HOME.body) {
      HOME.band = h("section.nowband", {"aria-label": "Working now"}); HOME.body = h("div.projects"); HOME.roads = h("div.roads");
      main.className = "home"; fill(main, h("div.wall", buildIndex(), HOME.band, HOME.roads, HOME.body));
    }
    HOME.updateIndex();
    once(HOME.band, JSON.stringify(list.map(function (p) { return [p.id, p.status, p.passed, p.now && nowText(p.now), p.now && moodOf(p.now.doing, p.now.role), p.status === "running" ? Math.round(spentOf(p) * 10) : restText(p), vagueOf(p)]; })),
      function () { keep(HOME.band, function () { fill(HOME.band, nowBand(list)); }); });
    var sig = JSON.stringify([HOME.metric, list.map(function (p) {
      var b = HOME.det[p.id];
      return [p.id, p.name, p.status, p.passed, p.milestones, Math.round(spentOf(p) * 10), vagueOf(p) || !!b && vagueOf(b), ago(p.updated), p.now && [p.now.index, moodOf(p.now.doing, p.now.role)], b && b.stones.map(function (s) {
        return [s.status, s.stage, s.title, s.commit, s.runs.map(function (e) { return [e.name, e.passed, e.verdict, e.cost, Math.round(e.seconds || 0), e.unusable, e.kind === "review" && e.blocking.length]; })]; }),
        b && b.agents.map(function (a) { return [a.milestone, a.role, Math.round((a.totals.cost || 0) * 10), Math.round((a.totals.seconds || 0) / 10)]; })];
    })]);
    once(HOME.body, sig, function () {
      var real = list.filter(function (p) { return !isTemp(p); }), temp = list.filter(isTemp), groups = grouped(real);
      groups.sort(function (x, y) { return Number(y.builds.some(function (p) { return RANK.indexOf(p.status) >= 0 && RANK.indexOf(p.status) < 3; })) - Number(x.builds.some(function (p) { return RANK.indexOf(p.status) >= 0 && RANK.indexOf(p.status) < 3; })); });
      var was = dict(), held = HOME.cols;
      Object.keys(held).forEach(function (k) { was[k] = [held[k].scrollLeft, held[k].scrollWidth - held[k].clientWidth]; });
      HOME.body.classList.toggle("first", !HOME.drawn); HOME.drawn = true;
      keep(HOME.body, function () {
        fill(HOME.body, groups.map(projPanel), temp.length ? h("details.rest", {open: HOME.open ? "" : null, on: {toggle: function (e) { HOME.open = e.target.open; }}},
          h("summary", {"data-f": "rest"}, count(temp.length, "build") + " in temporary folders"), h("section.group", temp.map(planRow))) : null,
          list.length ? null : h("p.empty", "No builds here yet. Start one with: lintel project plan.toml -w REPO"));
      });
      // the newest bay is in view, unless the reader had moved the shelves themselves
      HOME.cols = dict();
      groups.forEach(function (g) { HOME.cols[g.key] = g.cols; var w = was[g.key]; g.cols.scrollLeft = w && w[0] < w[1] - 4 ? w[0] : g.cols.scrollWidth; });
    });
  }
  function stamp(p) { return p.updated + "|" + p.status + "|" + p.passed + "|" + p.milestones; }
  // what was asked has come: draw once for the answers of one moment, then ask for the builds still unread
  function landed() {
    if (HOME.due) return;
    HOME.due = setTimeout(function () {
      HOME.due = null;
      safely(function () { drawHome(HOME.list); });
      if (!HOME.left) details(HOME.list, false);
      if (!HOME.left) root.dataset.ready = "home";
    }, 30);
  }
  // a build is asked about when it is at work, was never read, or has changed since it was (its status too: a runner that died changes nothing else)
  function details(list, round) {
    var want = list.filter(function (p) {
      return !isTemp(p) && !HOME.asked[p.id] && (HOME.at[p.id] !== stamp(p) || (round && (p.status === "running" || !HOME.det[p.id])));
    });
    want.sort(function (x, y) { return Number(y.status === "running") - Number(x.status === "running") || Number(!!HOME.det[x.id]) - Number(!!HOME.det[y.id]); });
    want.slice(0, ROUND).forEach(function (p) {
      var at = stamp(p);
      HOME.asked[p.id] = true; HOME.left++;
      ask("/api/projects/" + p.id).then(function (b) {
        delete HOME.asked[p.id]; HOME.left--;
        HOME.at[p.id] = at;  // asked at this state, whatever came back: a build that cannot be read waits for the next round
        if (b && !b.gone) HOME.det[p.id] = b;
        landed();
      });
    });
  }
  function home() {
    ask("/api/projects").then(function (r) {
      lost(!r);
      if (!r || !r.projects) { setTimeout(home, 8000); return; }
      var busy = r.projects.some(function (p) { return p.status === "running"; });
      HOME.road = r.roads || [];
      TOKEN = r.token || null;
      safely(function () { drawHome(r.projects); });
      safely(function () { waits(r.projects); });
      safely(function () { drawRoads(HOME.road); });
      details(HOME.list, true);
      if (!HOME.left) root.dataset.ready = "home";
      setTimeout(home, busy ? 2000 : 8000);  // the next look never waits for a slow answer about one build
    });
  }

  // ---------------------------------------------------------------- a question from a build
  // asked in its terminal and here at once; the first answer counts
  var TOKEN = null, ANSWERED = dict(), ASKED = null, WAITS = null;
  function waits(list) {
    var them = list.filter(function (p) { return p.asking && !ANSWERED[p.asking.id]; });
    document.title = (them.length ? "● Waiting for you · " : "") + "Builds · Lintel";
    if (!WAITS) { WAITS = h("div.asking", {hidden: true}); HOME.band.parentNode.insertBefore(WAITS, HOME.band.parentNode.firstChild); }
    once(WAITS, JSON.stringify(them.map(function (p) { return p.id; })), function () {
      fill(WAITS, them.map(function (p) { return h("a.ask", {href: "/p/" + encodeURIComponent(p.id), "data-f": "ask:" + p.id}, icon("bell"), h("span", p.name + " waits for your answer"), h("b", "Answer")); }));
    });
    WAITS.hidden = !them.length;
    them.forEach(function (p) { if (ASKED !== p.asking.id) { ASKED = p.asking.id; tell(p, p.asking); } });
  }
  function asked(p) {
    var q = p.asking && !ANSWERED[p.asking.id] ? p.asking : null;
    document.title = (q ? "● Waiting for you · " : "") + p.name + " · Lintel";
    once(E.ask, q ? q.id : "", function () {
      fill(E.ask, q ? h("button.ask", {type: "button", "data-f": "ask", on: {click: function () { question(q); }}}, icon("bell"),
        h("span", q.kind === "checkpoint" ? "A checkpoint waits for your answer" : "The agent waits for your yes"), h("b", "Answer")) : null);
    });
    E.ask.hidden = !q;
    if (!q || ASKED === q.id) return;
    ASKED = q.id;
    tell(p, q);
    question(q);
  }
  function tell(p, q) {
    if (typeof Notification !== "function" || Notification.permission !== "granted" || document.hasFocus()) return;
    try { new Notification(p.name + " waits for you", {body: q.text.slice(-180), tag: q.id}); } catch (e) { /* some browsers notify from a worker only */ }
  }
  function question(q) {
    var check = q.kind === "checkpoint", note = h("p.note", {"aria-live": "polite"});
    function send(yes) {
      fill(note, "Sending…");
      fetch("/api/projects/" + encodeURIComponent(PID) + "/answer", {method: "POST", cache: "no-store",
        headers: {"Content-Type": "application/json", "X-Watch-Token": TOKEN || ""}, body: JSON.stringify({id: q.id, yes: yes})})
        .then(function (r) {
          if (r.ok) { ANSWERED[q.id] = true; $("m-text").close(); if (P) asked(P); build(); return; }
          fill(note, r.status === 409 ? "It no longer waits for this answer: it was answered already, here or in the terminal, or the run moved on." : "It could not be sent. Answer in the terminal where the build runs.");
        })
        .catch(function () { fill(note, "It could not be sent. Answer in the terminal where the build runs."); });
    }
    E.open = null; opened();
    W.show(check ? "Checkpoint" : "Your build asks", check ? "Continue to the next milestone?" : "May the agent run this?", h("pre.asked", q.text),
      q.whole === false ? h("p", "This is not shown here in full (it is too long, or parts that look like secrets are hidden), so a yes is taken only in the terminal where the build runs.") : null,
      TOKEN ? h("div.acts", q.whole === false ? null : h("button.tool.go", {type: "button", "data-f": "ask:yes", on: {click: function () { send(true); }}}, check ? "Continue" : "Approve"),
        h("button.tool", {type: "button", "data-f": "ask:no", on: {click: function () { send(false); }}}, check ? "Stop here" : "Deny"))
        : h("p", "Answer in the terminal where the build runs: this page takes answers only on the computer it runs on."),
      note,
      typeof Notification === "function" && Notification.permission === "default"
        ? h("button.more", {type: "button", on: {click: function (e) { var b = e.currentTarget; Notification.requestPermission(); b.remove(); }}}, "Tell me with a notification next time") : null);
  }

  // ---------------------------------------------------------------- one build
  var P = null, LIST = [], E = null, F = {key: null, n: 0, els: dict()}, runs = dict(), sel = null, rp = null, timer = null, was = null, hashed = null;

  function heldRun(key) {
    return runs[key] || (runs[key] = {key: key, turns: dict(), list: [], last: 0, gen: null, rev: null, view: null, at: 0, busy: null, gone: false, tried: 0, cut: 0});
  }
  function take(key, r) {
    var s = heldRun(key);
    var again = s.gen !== null && r.gen !== s.gen;
    if (again) { s.turns = dict(); s.last = 0; s.rev = null; }
    s.gen = r.gen;
    if (again) return true;  // written over: what came with this answer starts too late, ask from the start
    (r.turns || []).forEach(function (t) { s.turns[t.turn] = t; });
    s.last = r.last_turn || s.last;
    s.rev = typeof r.rev === "number" ? r.rev : null;
    var order = Object.keys(s.turns).map(Number).sort(function (a, b) { return a - b; });
    // no more turns are kept than the server itself would send: the oldest go, a whole slack of them at a time
    if (order.length > KEEP + SLACK) { order.splice(0, order.length - KEEP).forEach(function (n) { delete s.turns[n]; }); s.cut++; }
    s.list = order.map(function (n) { return s.turns[n]; });
    r.turns = null;  // they are held once, in the list
    s.view = r; s.gone = false; s.tried = 0; s.at = Date.now();
    return again;
  }
  // a run's turns are asked for from the last one already held, so a turn that learnt its results is taken again
  function load(key) {
    var s = heldRun(key);
    if (s.busy) return s.busy;
    s.busy = ask("/api/projects/" + PID + "/runs/" + key + "?after=" + s.last + (s.rev === null ? "" : "&rev=" + s.rev)).then(function (r) {
      s.busy = null;
      if (r && r.gone) { s.gone = true; s.at = Date.now(); }  // its log is not there: said so, not asked for in a loop
      else if (!r) s.tried = Date.now();
      else if (take(key, r)) return load(key);  // written over: read it again from its start
      prune();
      return s;
    });
    return s.busy;
  }
  // only a few runs are kept in the page: the one in view stays, its milestone's go last, the ones read longest ago go first
  function prune() {
    var keys = Object.keys(runs);
    if (keys.length <= HELD || !P) return;
    var cur = cursor(P), near = dict(), s = P.stones[cur.si];
    (s ? s.runs : []).forEach(function (e) { near[keyOf(e)] = 1; });
    keys.filter(function (k) { return k !== cur.key && !runs[k].busy; }).sort(function (x, y) { return (near[x] || 0) - (near[y] || 0) || runs[x].at - runs[y].at; })
      .slice(0, keys.length - HELD).forEach(function (k) { delete runs[k]; });
  }
  function seqOf(p) {
    var out = [];
    p.stones.forEach(function (s, si) { s.runs.forEach(function (e, ri) { out.push({si: si, ri: ri, key: keyOf(e), e: e}); }); });
    return out;
  }
  function pickStone(p) {
    var i, st = p.stones;
    for (i = 0; i < st.length; i++) if (st[i].status === "failed" || st[i].status === "stopped" || st[i].status === "running" || st[i].stage === "you") return i;
    for (i = st.length - 1; i >= 0; i--) if (st[i].runs.length) return i;
    return 0;
  }
  // where the board looks: a replay's place, the run someone picked, the agent at work, or where the build came to rest
  function cursor(p) {
    var a = p.agents[0], live = a ? {mode: "live", si: a.index - 1, key: a.stage + "/" + a.name, agent: a} : null;
    if (rp) { var x = rp.seq[rp.i]; return {mode: "replay", si: x.si, key: x.key, e: x.e, t: rp.t, c: rp.c, beat: rp.beat}; }
    if (sel && sel.gate && (p.final || p.status !== "done")) return {mode: "rest", si: -1, gate: true, key: null, e: null, picked: true};
    if (sel && p.stones[sel.si]) {
      var s = p.stones[sel.si], e = null;
      if (live && live.si === sel.si && (!sel.key || sel.key === live.key)) return live;
      s.runs.forEach(function (r) { if (keyOf(r) === sel.key) e = r; });
      e = e || s.runs[s.runs.length - 1] || null;
      return {mode: "rest", si: sel.si, key: e ? keyOf(e) : null, e: e, picked: true};
    }
    if (live) return live;
    var g = p.final && p.final.state, whole = p.stones.length && p.stones.every(function (s) { return s.status === "passed"; });
    if (whole && (g === "failed" || g === "checking" || g === "stopped")) return {mode: "rest", si: -1, gate: true, key: null, e: null};
    var si = pickStone(p), last = p.stones[si] && p.stones[si].runs[p.stones[si].runs.length - 1];
    return {mode: "rest", si: si, key: last ? keyOf(last) : null, e: last || null};
  }
  function statusAt(p, cur, si) {
    if (cur.mode !== "replay") return p.stones[si].status;
    if (si < cur.si) return p.stones[si].status === "pending" ? "pending" : "passed";
    if (si > cur.si) return "pending";
    return cur.beat === "saved" ? "passed" : "running";
  }
  function roleOf(cur) { return cur.agent ? cur.agent.role : cur.e && cur.e.kind === "review" ? "reviewer" : "builder"; }
  function passOf(cur) {
    if (cur.agent) return cur.agent.role === "reviewer" ? "review round " + cur.agent.round : "builder pass " + cur.agent.attempt;
    return cur.e ? (cur.e.kind === "review" ? "review round " : "builder pass ") + cur.e.n : "";
  }
  function nameOf(cur) { return W.nameOf(PID + "/" + cur.key); }

  // -------- the sentence: what is happening, said once
  function sentence(p, cur) {
    var n = p.stones.length, s = p.stones[cur.si], gate = p.final && p.final.state, st = runs[cur.key];
    if (cur.mode === "replay") {
      if (rp.done) return [gate === "failed" ? "bad" : "ok", "The replay has reached the end of the build." + (!gate ? "" : gate === "passed" ? " The finished work then passed the final gate."
        : gate === "failed" ? " The finished work then failed the final gate." : " The final gate did not finish.")];
      var turns = st && st.list.length || 0;
      return ["", "Replaying milestone " + (cur.si + 1) + " of " + n + ": " + passOf(cur) + (cur.beat ? ", " + (cur.beat === "check" ? "the done-check" : cur.beat === "found" ? "what the review found" : "saved") : ", turn " + Math.min(cur.t, turns) + " of " + turns) + "."];
    }
    if (p.status === "running") {
      if (gate === "checking" && !p.agents.length) return ["live", "Checking the finished work as a whole. The final gate is running."];
      var a = p.agents[0];
      if (!a) return ["live", "Working on milestone " + (pickStone(p) + 1) + " of " + n + "."];
      return ["live", W.nameOf(PID + "/" + a.stage + "/" + a.name) + " the " + a.role + " is " + doingText(a.doing, a.phase) + " · milestone " + a.index + " of " + n + ", " + (a.role === "reviewer" ? "review round " + a.round : "pass " + a.attempt + " of " + a.tries) + "."];
    }
    if (p.status === "waiting") return ["warn", "Asleep until " + W.clock(p.waiting.until) + ": " + (p.waiting.why || "waiting") + (p.waiting.of ? " (wait " + p.waiting.wait + " of " + p.waiting.of + ")" : "") + ". It starts again by itself."];
    if (gate === "failed") return ["bad", "Every milestone passed on its own, but the finished work failed the final gate."];
    if (gate === "stopped") return ["warn", "The disk filled up while the final gate was checking, so it judged nothing. Free some space and run the same command again."];
    if (p.status === "yours") { var y = p.stones[pickStone(p)]; return ["warn", "Milestone " + y.index + " (" + y.id + ") is built and saved. It waits for your review before the next one starts."]; }
    if (p.status === "done") return ["ok", "All " + count(n, "milestone") + " are done" + (gate === "passed" ? " and the finished work passed the final gate."
      : ". This build had no final gate, so the finished work was not checked again as a whole.")];
    if (gate === "checking") return ["warn", "Every milestone is done. The final gate has not finished."];
    if (p.status === "failed") { var f = p.stones[pickStone(p)]; return ["bad", "Failed at milestone " + f.index + " of " + n + (f.because ? ": " + f.because : ".")]; }
    if (p.status === "stopped") { var o = p.stones[pickStone(p)]; return ["warn", "Stopped at milestone " + o.index + " of " + n + ". Nobody is working on it." + (o.because ? " " + o.because : "")]; }
    return ["", n ? "Not started yet." : "This build has no milestones."];
  }
  function drawBar(p, cur) {
    once($("here"), JSON.stringify([p.name, p.status, !!rp, LIST.map(function (x) { return [x.id, x.status, x.name]; })]), function () {
      var open = E.menu && E.menu.open, mine = [], rest = [];
      LIST.forEach(function (x) { ((x.workspace || x.name) === (p.workspace || p.name) ? mine : rest).push(x); });
      function item(x) { return h("a", {href: "/p/" + x.id, "aria-current": x.id === p.id ? "page" : null}, h("span.lamp" + (LAMP[x.status] ? "." + LAMP[x.status] : "")), h("span.nm", W.readableName(x.name)), h("span.sub", x.passed + "/" + x.milestones)); }
      E.menu = h("details.switch", h("summary", h("h1", {title: "Build: " + p.name}, W.projectName(p)), icon("down")),
        h("div.menu", h("p.cap", tail(p.workspace) || "this build"), mine.length ? mine.map(item) : item(p), rest.length ? h("p.cap", "Other builds") : null, rest.slice(0, 30).map(item),
          h("a", {href: "/"}, icon("home"), h("span.nm", "All builds"))));
      E.menu.open = !!open;
      fill($("here"), E.menu, rp ? W.pill("live", "replay") : W.statusPill(p.status));
    });
    var done = 0, cost = spentOf(p), secs = 0;
    p.stones.forEach(function (s, si) { secs += s.seconds || 0; if (statusAt(p, cur, si) === "passed") done++; });
    if (p.agents[0] && !p.agents[0].counted) secs += p.agents[0].totals.seconds || 0;  // one whose check runs is in its milestone's time already
    if (cur.mode === "replay") {
      cost = 0; secs = 0;
      rp.seq.slice(0, rp.i).forEach(function (x) { cost += x.e.cost || 0; secs += x.e.seconds || 0; });
      var seen = ((runs[cur.key] || {}).list || []).slice(0, cur.t), sofar = 0;
      seen.forEach(function (t) { sofar += t.cost || 0; });
      cost += cur.beat && !unsure(cur.e) ? cur.e.cost : sofar;  // its summaries and retries are in its record, not in its turns
      secs += cur.beat ? cur.e.seconds || 0 : seen.length ? seen[seen.length - 1].t || 0 : 0;
    }
    fill($("facts"), fact("milestones", done + "/" + p.stones.length), fact(cur.mode === "replay" ? "spent so far" : "spent", cash(cost, vagueOf(p), "n/a")),
      fact("time", span(secs)), p.status === "running" || cur.mode === "replay" ? null : fact("last change", ago(p.updated)));
    var b = $("foryou");
    b.hidden = !p.needs.length;
    once(b, String(p.needs.length), function () { fill(b, icon("bell"), count(p.needs.length, "thing") + " for you"); b.className = "tool" + (p.needs.some(function (x) { return x.kind !== "note"; }) ? " hot" : ""); });
  }

  // -------- the track: every milestone, and under each one every pass of a builder and a reviewer
  function runPill(e, cur, at) {
    var build = e.kind === "build", key = keyOf(e);
    var tone = e.checking ? "live" : build ? (e.passed === true ? "ok" : e.passed === false ? "bad" : "warn") : (e.unusable ? "warn" : e.blocking.length ? "warn" : "ok");
    var said = build ? "Builder pass " + e.n + ": " + (e.checking ? "the done-check is running" : e.verdict || e.cut_short || e.stop || "no verdict") : "Review round " + e.n + ": " + (e.unusable || (e.blocking.length ? e.blocking.length + " sent back" : "nothing to fix"));
    var cls = "run." + tone + (cur.key === key ? ".on" : "") + (at === "later" ? ".todo" : "");
    return h("button." + cls, {type: "button", "data-f": "r:" + key, "aria-current": cur.key === key ? "true" : null, title: said, "aria-label": said, on: {click: function () { pick(e.si, key); }}}, (build ? "B" : "R") + e.n);
  }
  function drawTrack(p, cur) {
    var sig = JSON.stringify([p.stones.map(function (s) { return [s.id, s.status, s.runs.map(function (e) { return [e.name, e.passed, e.unusable, e.kind === "review" && e.blocking.length]; }), s.now && s.now.name]; }),
      p.final && [p.final.state, p.final.checks.length], p.status, cur.si, cur.key, cur.mode, cur.beat === "saved", !!cur.gate, !!(rp && rp.done)]);
    if (!once(E.track, sig, function () { keep(E.track, function () {
      fill(E.track); E.at = null;
      var order = rp ? rp.seq.map(function (x) { return x.key; }) : [];
      p.stones.forEach(function (s, si) {
        var st = statusAt(p, cur, si), prev = si ? statusAt(p, cur, si - 1) : "";
        var cls = "stn." + st + (s.stage === "you" && cur.mode !== "replay" ? ".yours" : "") + (si === cur.si ? ".sel" : "") + (prev === "passed" && st !== "passed" ? ".reached" : "");
        var box = h("span.runs");
        s.runs.forEach(function (e) {
          e.si = si;
          add(box, runPill(e, cur, cur.mode === "replay" && order.indexOf(keyOf(e)) > rp.i ? "later" : ""));
        });
        if (s.now && cur.mode !== "replay" && !s.runs.some(function (e) { return e.name === s.now.name; })) {
          var k = s.now.stage + "/" + s.now.name;
          add(box, h("button.run.live" + (cur.key === k ? ".on" : ""), {type: "button", "data-f": "r:" + k, "aria-current": cur.key === k ? "true" : null, title: "Working now", "aria-label": "The " + s.now.role + " at work now", on: {click: function () { pick(si, k); }}}, s.now.role === "reviewer" ? "R" : "B"));
        }
        var li = h("li." + cls, h("button.node", {type: "button", "data-f": "n:" + si, "aria-current": si === cur.si ? "step" : null, title: s.title || s.id, "aria-label": "Milestone " + s.index + ", " + (s.title || s.id) + ": " + st, on: {click: function () { pick(si, null); }}},
          st === "passed" ? icon("ok") : st === "failed" ? icon("no") : String(s.index)), h("span.id", s.id), box);
        if (si === cur.si) E.at = li;
        add(E.track, li);
      });
      // a replay shows the gate as it was while the build went on: not run; its result is told when the replay has reached the end
      var g = p.final && p.final.state, told = cur.mode === "replay" && !rp.done ? null : g;
      var gs = told === "passed" ? "passed" : told === "failed" ? "failed" : told === "checking" && p.status === "running" ? "running" : told === "checking" || told === "stopped" ? "stopped" : "pending";
      var all = p.stones.length && p.stones.every(function (s, si) { return statusAt(p, cur, si) === "passed"; });
      var gate = h("li.stn.gate." + gs + (cur.gate ? ".sel" : "") + (all && gs !== "passed" ? ".reached" : ""), h("button.node", {type: "button", "data-f": "n:gate", "aria-current": cur.gate ? "step" : null, title: "The final gate", "aria-label": "The final gate: " + (gs === "pending" ? "not run" : gs), on: {click: function () { pickGate(); }}}, icon("flag")),
        h("span.id", "final gate"), h("span.runs", h("span.run" + (told === "passed" ? ".ok" : told === "failed" ? ".bad" : ".todo"), !told ? "not yet" : told === "checking" ? (gs === "running" ? "…" : "stopped") : told === "stopped" ? "disk full" : told === "passed" ? count(p.final.checks.length, "check")
          : p.final.checks.filter(function (c) { return c.passed; }).length + "/" + p.final.checks.length)));
      if (cur.gate) E.at = gate;
      if (g || p.status !== "done") add(E.track, gate);
    }); })) return;
    if (E.at) { var t = E.track.parentNode; t.scrollLeft = Math.max(0, E.at.offsetLeft - (t.clientWidth - E.at.offsetWidth) / 2); }
  }

  // -------- the floor: the steps of the milestone in hand, the places of the workshop, and the workers who walk between them
  function reviewNote(s, upto) {
    var rs = s.runs.filter(function (e) { return e.kind === "review"; }).slice(0, upto === undefined ? 99 : upto), last = rs[rs.length - 1];
    if (!s.review) return "switched off";
    if (!last) return "not yet";
    if (last.unusable) return "no review";
    if (last.blocking.length) return last.blocking.length + " sent back";
    var notes = 0; rs.forEach(function (e) { notes += e.later.length; });
    return notes ? count(notes, "note") + " for you" : rs.length > 1 ? "clean after " + count(rs.length, "round") : "nothing to fix";
  }
  // the milestone as it stood at the cursor: a replay's place, or an earlier run picked from the track; nothing when it is shown as it is now
  function asThen(p, cur) {
    var s = cur.gate ? null : p.stones[cur.si];
    if (!s) return null;
    if (cur.mode === "replay") {
      var mine = rp.seq.slice(0, rp.i + 1).filter(function (x) { return x.si === cur.si; }).map(function (x) { return x.e; });
      return {mine: mine, ended: mine.slice(0, cur.beat ? mine.length : mine.length - 1), beat: cur.beat, busy: !cur.beat};
    }
    var at = cur.mode === "rest" && cur.e ? s.runs.indexOf(cur.e) : -1;
    if (at < 0 || at === s.runs.length - 1) return null;
    return {mine: s.runs.slice(0, at + 1), ended: s.runs.slice(0, at + 1), beat: cur.e.kind === "build" ? "check" : "found", busy: false};
  }
  function isBuild(e) { return e.kind === "build"; }
  function stagesOf(p, cur) {
    var s = p.stones[cur.si];
    if (cur.gate) {
      var checks = p.final ? p.final.checks : [];
      var going = !!p.final && p.final.state === "checking", alive = going && p.status === "running";
      if (!checks.length) return [{k: "g0", label: "Final gate", ic: "flag", state: alive ? "here busy" : going ? "here warn" : "todo", note: alive ? "running" : going ? "stopped before it finished" : p.final ? "ran no checks" : "has not run"}];
      return checks.slice(0, 6).map(function (c, i) { return {k: "g" + i, label: c.what, ic: c.passed ? "ok" : "no", state: c.passed ? "done" : "bad", note: c.verdict || (c.passed ? "passed" : "failed")}; });
    }
    if (!s) return [];
    var here = s.stage, bad = "", busy = cur.mode === "live", nb = s.runs.filter(isBuild).length, nr, then = asThen(p, cur);
    var check = s.check || "not run", chk = s.check_passed, rev = reviewNote(s), commit = s.commit, st = s.status;
    if (then) {
      var eb = then.ended.filter(isBuild), lastB = eb[eb.length - 1];
      nb = then.mine.filter(isBuild).length; nr = then.ended.length - eb.length;
      here = then.beat === "saved" ? "save" : then.beat === "check" ? "check" : cur.e.kind === "review" ? "review" : "build";
      busy = then.busy; st = then.beat === "saved" ? "passed" : "running";
      check = lastB ? lastB.verdict || "no verdict" : "not run"; chk = lastB ? lastB.passed : null;
      rev = reviewNote(s, nr); commit = then.beat === "saved" ? s.commit : "";
    }
    if (here === "check" && chk === false) bad = "check";
    if (st === "failed" && !then) bad = here;
    var at = ["task", "build", "check", "review", "save", "you"].indexOf(here), whole = st === "passed" && here !== "you";
    var notes = {task: s.task_file || (s.task ? s.task.slice(0, 60) : "no task text"),
      build: busy && here === "build" && cur.agent ? "pass " + cur.agent.attempt + " of " + cur.agent.tries : nb ? count(nb, "pass", "passes") : "not started",
      check: here === "check" && busy && cur.mode === "live" ? "running now" : check, review: here === "review" && busy ? "reading the work" : rev,
      save: commit || "not saved", you: here === "you" ? "waiting for you" : st === "passed" ? "approved" : "after it is saved"};
    return STAGES.filter(function (x) { return x[0] !== "you" || s.checkpoint; }).map(function (x, i) {
      var state = whole || i < at ? "done" : i > at ? "todo" : bad === x[0] ? "bad" : st === "stopped" && !then ? "here warn" : st === "pending" ? "todo" : "here" + (busy ? " busy" : "");
      if (x[0] === "review" && rev === "no review" && state === "done") state = "done warn";
      return {k: x[0], label: x[1], ic: x[2], state: state, note: notes[x[0]]};
    });
  }
  // the last thing a run did at the cursor: where it happened, what to say of it, how the worker looks doing it
  function gist(name, brief) { return !brief || name === "update_plan" ? "" : name === "bash" ? " " + String(brief).slice(0, 30) : " " + tail(brief); }
  function ran(turn, call) { return !turn.precise || call.started || call.seconds !== undefined; }
  function stops(key, t) {
    var st = runs[key], turn = st && st.list[Math.min(t, st.list.length) - 1], out = [];
    (turn ? turn.calls : []).forEach(function (c, i) {
      if (!ran(turn, c)) return;
      var k = PLACE[c.place] ? c.place : "desk", last = out[out.length - 1];
      if (last && last.place === k) last.i = i; else out.push({place: k, i: i});
    });
    return out;
  }
  // in a replay the last turn shown has only got as far as the call its worker is at
  function bound(cur) {
    if (cur.mode !== "replay" || cur.beat) return Infinity;
    var ss = stops(cur.key, cur.t);
    return ss.length ? ss[Math.min(cur.c || 0, ss.length - 1)].i : Infinity;
  }
  function upTo(t, n) { var o = dict(t); o.calls = t.calls.slice(0, n + 1); return o; }
  // the last place a run had been at before the turn at the cursor: where its worker still stands while it thinks
  function lastPlace(key, t) {
    var st = runs[key], list = st ? st.list : [];
    for (var i = Math.min(t, list.length) - 2; i >= 0; i--) {
      var turn = list[i];
      for (var j = turn.calls.length - 1; j >= 0; j--) {
        var call = turn.calls[j];
        if (ran(turn, call)) return PLACE[call.place] ? call.place : "desk";
      }
    }
    return "";
  }
  // the plan as it stood at the cursor: what the last update_plan call at or before it wrote down
  function planAt(cur) {
    var st = runs[cur.key], view = st && st.view, a = cur.agent, list = st ? st.list : a ? a.turns : [], now = (view ? view.plan : a ? a.plan : []) || [];
    if (cur.mode !== "replay") return {plan: now, exact: true};
    var upto = Math.min(cur.t, list.length), reach = bound(cur), last = null, later = false;
    list.forEach(function (t, n) { t.calls.forEach(function (c, i) {
      if (c.name !== "update_plan" || !ran(t, c)) return;
      if (n < upto - 1 || n === upto - 1 && i <= reach) last = c; else later = true;
    }); });
    if (!last) return {plan: [], exact: true};  // before its first plan there was none
    if (Array.isArray(last.plan)) return {exact: true, plan: last.plan.map(function (x) { return {content: String(x.content || ""), status: String(x.status || ""), active: String(x.active || x.activeForm || "")}; })};
    return {plan: now, exact: !later};  // no plan was written after this one, so the one held is this one
  }
  var MACHINE = dict({task: 1, build: 1, check: 1, review: 1, save: 1}), AHEAD = dict({task: 1, build: 1, check: 0, review: 1, save: -1});
  function lastCall(cur) {
    var role = roleOf(cur), c = null;
    if (cur.mode === "live") { var d = cur.agent.doing; if (d && d.state === "tool") c = {name: d.what, place: d.place, brief: d.brief}; }
    else {
      var st = runs[cur.key], t = st && st.list[Math.min(cur.t, st.list.length) - 1], ss = stops(cur.key, cur.t), stop = ss[Math.min(cur.c || 0, ss.length - 1)];
      c = stop ? t.calls[stop.i] : null;
    }
    if (!c) return {place: "", says: "Thinking", mood: role === "reviewer" ? "look" : "think"};
    return {place: PLACE[c.place] ? c.place : "desk", says: verb(c) + gist(c.name, c.brief), mood: moodOf({state: "tool", what: c.name}, role)};
  }
  // who is on the floor: the builder always, the reviewer once the milestone has had one; each at a step or at a place of the workshop
  function cast(p, cur, list) {
    var s = p.stones[cur.si];
    if (cur.gate || !s) return [];
    var here = list.length && list[list.length - 1].state.indexOf("done") === 0 ? list[list.length - 1].k : "task";
    list.forEach(function (x) { if (/here|bad/.test(x.state)) here = x.k; });
    var then = asThen(p, cur), before = then ? then.ended : s.runs;
    function maker(kind) { var m = ""; s.runs.forEach(function (e) { if (e.kind === kind && e.maker) m = e.maker; }); return m; }
    var role = roleOf(cur), mine = cur.agent ? cur.agent.start.maker : cur.e ? cur.e.maker : "";
    var b = {role: "builder", maker: role === "builder" && mine || maker("build"), step: here, mood: "sleep"};
    var r = {role: "reviewer", maker: role === "reviewer" && mine || maker("review"), step: "review", mood: "sleep"};
    var busy = cur.mode === "live" ? cur.agent.phase !== "checking" : cur.mode === "replay" && !cur.beat, me = role === "reviewer" ? r : b;
    if (busy) {
      var act = lastCall(cur);
      if (act.place && cur.mode === "live") E.kept = {key: cur.key, place: act.place};
      me.busy = true; me.place = act.place || (cur.mode !== "live" ? lastPlace(cur.key, cur.t) : E.kept && E.kept.key === cur.key ? E.kept.place : ""); me.step = role === "reviewer" ? "review" : "build"; me.says = act.says; me.mood = act.mood;
      if (role === "reviewer") b.step = "build";
    } else if (cur.mode === "live") { b.step = "check"; b.mood = "think"; b.busy = true; b.says = "Waiting for the done-check"; }
    else if (then && then.beat === "check") { b.step = "check"; b.busy = true; b.mood = cur.e.passed ? "done" : "sad"; b.says = cur.e.verdict || cur.e.cut_short || "no verdict"; }
    else if (then && then.beat === "found") {
      r.busy = true; r.mood = cur.e.unusable || cur.e.blocking.length ? "look" : "done"; b.step = "build";
      r.says = cur.e.unusable ? "No review" : cur.e.blocking.length ? cur.e.blocking.length + " sent back" : "Nothing to fix";
    } else if (then) { b.step = "save"; b.mood = "done"; b.busy = true; b.says = "Saved"; r.mood = "done"; }
    else {
      b.mood = s.status === "passed" ? "done" : s.status === "failed" ? "sad" : "sleep"; b.busy = s.status === "passed" || s.status === "failed";
      r.mood = s.status === "passed" ? "done" : "sleep";
    }
    var both = s.review && (role === "reviewer" || before.some(function (e) { return e.kind === "review"; }));
    if (both && !r.place && !b.place && r.step === b.step) r.shift = 34;
    return both ? [b, r] : [b];
  }
  function face(p, cur) {
    var role = roleOf(cur), who = cur.key ? cast(p, cur, stagesOf(p, cur)).filter(function (w) { return w.role === role; })[0] : null;
    return who ? {role: role, maker: who.maker, mood: who.mood} : null;
  }
  // a few footprints between where a worker stood and where it is going; each removes itself when it has faded
  function trail(x0, y0, x1, y1, size) {
    E.feet.forEach(function (f) { f.remove(); });
    E.feet = [];
    var n = Math.max(3, Math.min(12, Math.round(Math.hypot(x1 - x0, y1 - y0) / 34)));
    for (var i = 1; i <= n; i++) {
      var f = h("i.print", {"aria-hidden": "true", "data-audit-skip": true});
      f.style.left = Math.round(x0 + (x1 - x0) * i / (n + 1) + size / 2 + (i % 2 ? -5 : 5)) + "px"; f.style.top = Math.round(y0 + (y1 - y0) * i / (n + 1) + size - 7) + "px"; f.style.animationDelay = (i * 0.09).toFixed(2) + "s";
      f.addEventListener("animationend", function (e) { e.target.remove(); });
      E.feet.push(f); E.floor.appendChild(f);
    }
  }
  function walkTo(el, w, jump) {
    var spot = w.place && E.spot[w.place], target = spot ? spot.piece : E.stage[w.step] ? E.stage[w.step].firstChild : null;
    if (!target) { el.hidden = true; el.at = null; return; }
    var fresh = el.hidden || !el.at;
    el.hidden = false;
    var f = E.floor.getBoundingClientRect(), r = target.getBoundingClientRect(), where = w.place || w.step, size = el.offsetWidth || 78, wide = f.width > 700, x, y;
    if (spot) { x = r.left - f.left + r.width / 2 - size / 2; y = r.bottom - f.top - size + (wide ? 30 : 16); }
    else if (wide && MACHINE[w.step]) { x = r.left - f.left - size * 0.8 + (w.shift || 0); y = r.bottom - f.top - size + 2; }
    else { x = r.left - f.left + r.width / 2 - size / 2 + (w.shift || 0); y = r.top - f.top - size + 8; }
    x = Math.round(Math.max(2, Math.min(f.width - size - 2, x))); y = Math.round(y);
    var moved = !fresh && (x !== el.x || y !== el.y) && el.at !== where;
    if (fresh && !jump && E.walked) { el.classList.add("still"); el.style.transform = "translate(" + Math.round(f.width + 12) + "px," + y + "px)"; el.x = f.width + 12; el.y = y; void el.offsetWidth; moved = true; }
    if (jump || fresh && !moved) { el.classList.add("still"); el.classList.remove("walk"); }
    else if (moved) {
      var secs = Math.max(0.5, Math.min(2.2, Math.hypot(x - el.x, y - el.y) / 230));
      el.style.transitionDuration = secs.toFixed(2) + "s";
      el.classList.remove("still", "land"); el.classList.toggle("left", x < el.x); el.classList.add("walk");
      fill(el.carry, el.at && PLACE[el.at] && el.at !== "terminal" && el.at !== "bench" ? icon(PLACE[el.at]) : null);
      trail(el.x, el.y, x, y, size);
      clearTimeout(el.timer); el.timer = setTimeout(el.arrive, secs * 1000 + 120);
    }
    el.style.transform = "translate(" + x + "px," + y + "px)";
    if (el.classList.contains("still")) { void el.offsetWidth; el.classList.remove("still"); }
    el.classList.toggle("beside", !!w.place); el.classList.toggle("flip", x > f.width * 0.62);
    el.at = where; el.x = x; el.y = y; el.dataset.at = where;
  }
  function drawFloor(p, cur) {
    var list = stagesOf(p, cur), st = runs[cur.key], turns = st ? st.list.slice(0, cur.mode === "replay" ? Math.min(cur.t, st.list.length) : st.list.length) : [];
    once(E.line, JSON.stringify([list, cur.si, !!cur.gate]), function () { keep(E.line, function () {
      fill(E.line); E.stage = dict();
      E.line.style.setProperty("--n", String(Math.max(1, list.length)));
      list.forEach(function (x) {
        var el = h("button.stg", {type: "button", "data-k": x.k, "data-f": "g:" + x.k, on: {click: function () { about(x.k); }}}, MACHINE[x.k] ? W.art("m-" + x.k) : h("span.dot", icon(x.ic)), h("b", x.label), h("small", x.note));
        el.className = "stg " + x.state;
        E.stage[x.k] = el; add(E.line, el);
      });
    }); });
    var precise = cur.mode === "live" && cur.agent.tool_events;
    var people = cast(p, cur, list), tally = dict(), active = "", jump = E.jump || E.floorOf !== PID;
    var upto = bound(cur), cmd = null, test = "";
    turns.forEach(function (t, n) { t.calls.forEach(function (c, i) {
      var k = PLACE[c.place] ? c.place : "desk";
      if (!ran(t, c)) return;
      if (n < turns.length - 1 || i <= upto) {
        tally[k] = (tally[k] || 0) + 1;
        if (k === "terminal") cmd = c;
        if (k === "bench") test = c.seconds === undefined ? "" : outcome(c)[0] === "ok" ? "pass" : "fail";
      }
    }); });
    var tty = E.spot.terminal.tty, out = cmd && cmd.seconds !== undefined ? outcome(cmd) : null;
    once(tty, JSON.stringify([cmd && cmd.brief, out]), function () { fill(tty, cmd ? [h("span", "$ " + (String(cmd.brief || "").length > 30 ? String(cmd.brief).slice(0, 29) + "…" : String(cmd.brief || ""))), out ? h("i." + out[0], out[1]) : h("i.cur")] : h("i.cur")); });
    E.spot.bench.classList.toggle("pass", test === "pass"); E.spot.bench.classList.toggle("fail", test === "fail");
    var pa = planAt(cur), plan = pa.exact ? pa.plan : [], rows = E.spot.board.querySelectorAll(".row"), from = Math.max(0, Math.min(plan.length - rows.length, plan.filter(function (x) { return x.status === "completed"; }).length - 2));
    Array.prototype.forEach.call(rows, function (r, i) {
      var x = plan[from + i];
      r.setAttribute("class", "row" + (!plan.length ? "" : !x ? " none" : x.status === "completed" ? " done" : x.status === "in_progress" ? " doing" : ""));
    });
    people.forEach(function (w) { if (w.busy && w.place) active = w.place; });
    var working = precise ? cur.agent.active_calls.map(function (c) {return c.place;}) : [active];
    SPOTS.forEach(function (x) {
      var el = E.spot[x[0]], n = String(tally[x[0]] || 0);
      if (once(el.n, n, function () { fill(el.n, n); }) && n !== "0" && !jump) { el.n.classList.remove("tick"); void el.n.offsetWidth; el.n.classList.add("tick"); }
      el.classList.toggle("on", working.indexOf(x[0]) >= 0); el.classList.toggle("used", n !== "0");
    });
    E.spots.classList.toggle("quiet", !!cur.gate || !cur.key);
    var s = cur.gate ? null : p.stones[cur.si], at = list.length && list[list.length - 1].state.indexOf("done") === 0 ? list[list.length - 1].k : "task", moving = false;
    list.forEach(function (x) { if (/here|bad/.test(x.state)) at = x.k; if (/busy/.test(x.state)) moving = true; });
    E.floor.classList.toggle("rolling", moving && (cur.mode !== "replay" || rp.playing)); E.floor.classList.toggle("gated", !!cur.gate);
    E.floor.classList.toggle("held", cur.mode === "replay" && !rp.playing && !rp.done);  // a paused replay holds everything that moves
    once(E.sign, JSON.stringify([cur.gate, s && s.index, s && s.title]), function () { fill(E.sign, cur.gate ? h("b", "Final gate") : s ? [h("b", "Milestone " + s.index), " ", s.title || s.id] : ""); });
    var mach = s && E.stage[at] && MACHINE[at] ? E.stage[at].firstChild : null;
    E.parcel.hidden = !mach;
    if (mach) {
      var fr = E.parcel.parentNode.getBoundingClientRect(), mr = mach.getBoundingClientRect(), pw = E.parcel.offsetWidth, saved = at === "save" && /done/.test(E.stage.save.className);
      var px = mr.left - fr.left + mr.width / 2 - pw / 2 + (saved ? 0 : AHEAD[at] * (mr.width / 2 + pw / 2 + 5)), py = mr.bottom - fr.top - E.parcel.offsetHeight - 1;
      fill(E.parcel.firstChild, String(s.index));
      E.parcel.classList.toggle("still", jump); E.parcel.classList.toggle("in", saved);
      E.parcel.classList.toggle("ok", /done/.test((E.stage.check || {}).className || "")); E.parcel.classList.toggle("bad", /bad/.test((E.stage.check || {}).className || ""));
      E.parcel.style.transform = "translate(" + Math.round(px) + "px," + Math.round(py) + "px)";
    }
    ["builder", "reviewer"].forEach(function (role) {
      var w = people.filter(function (x) { return x.role === role; })[0], el = E.worker[role];
      if (!w) { el.hidden = true; el.at = null; return; }
      once(el.body, JSON.stringify([w.maker, w.mood]), function () { fill(el.body, W.buddy(w.maker, role, w.mood)); });
      once(el.says, w.says || "", function () { fill(el.says, w.says || ""); el.says.hidden = !w.says; });
      el.classList.toggle("idle", !w.busy);
      walkTo(el, w, jump);
    });
    E.jump = false; E.floorOf = PID; E.walked = true;
  }

  // -------- the feed: what the agent thought and did, turn by turn
  function callEl(c, going) {
    var o = c.seconds === undefined ? (going ? ["going", "now"] : ["", ""]) : outcome(c), place = PLACE[c.place] ? c.place : "desk";
    var el = h("div.call", icon(PLACE[place]), h("span.v", verb(c)), h("span.a", c.name === "update_plan" ? "" : c.brief || ""), h("span.o", o[1]));
    el.className = "call p-" + place + (o[0] ? " " + o[0] : "");
    return el;
  }
  function memo(m) { return h("p.memo", m.text); }
  function turnEl(t, before, after, going) {
    return h("li.turn", {"data-n": t.turn}, h("span.n", "turn " + t.turn + (t.cost ? " · " + money(t.cost) : "")), before.map(memo),
      t.text ? h("p.txt", inline(t.text)) : null, t.calls.map(function (c) { return callEl(c, going && ran(t, c)); }), after.map(memo));
  }
  function drawFeed(p, cur) {
    var st = runs[cur.key], list = st ? st.list : [], upto = cur.mode === "replay" ? Math.min(cur.t, list.length) : list.length, box = E.feedBox;
    var pinned = F.key !== cur.key || F.mode !== cur.mode || (cur.mode === "replay" && upto < F.n) || box.scrollHeight - box.scrollTop - box.clientHeight < 80;  // scrolled up to read, it stays there
    if (F.key !== cur.key || upto < F.n || (st && (st.gen !== F.gen || st.cut !== F.cut))) { fill(E.feed); F = {key: cur.key, n: 0, gen: st ? st.gen : null, cut: st ? st.cut : 0, els: dict(), fresh: null}; if (cur.mode === "rest") box.scrollTop = 0; }
    var first = Math.max(0, upto - CAP), from = st && st.view && F.rev !== st.view.rev ? first : Math.max(first, F.n - 1), memos = st && st.view ? st.view.moments : [], grew = F.n > 0 || cur.mode === "replay", reach = bound(cur);
    for (var i = from; i < upto; i++) {
      var t = i === upto - 1 && reach !== Infinity ? upTo(list[i], reach) : list[i], next = list[i + 1] ? list[i + 1].t : Infinity;
      var el = turnEl(t, i ? [] : memos.filter(function (m) { return m.t < t.t; }), memos.filter(function (m) { return m.t >= t.t && m.t < next; }),
        cur.mode === "live" && i === list.length - 1), old = F.els[t.turn];
      if (old && old.parentNode === E.feed) { E.feed.replaceChild(el, old); if (F.fresh === old) { el.classList.add("fresh"); F.fresh = el; } }
      else {
        if (E.fin && E.fin.parentNode === E.feed) E.feed.insertBefore(el, E.fin); else E.feed.appendChild(el);
        if (grew) { if (F.fresh) F.fresh.classList.remove("fresh"); el.classList.add("fresh"); F.fresh = el; }
      }
      F.els[t.turn] = el;
    }
    F.n = upto; F.mode = cur.mode; F.rev = st && st.view ? st.view.rev : null;
    while (E.feed.querySelectorAll("li.turn").length > CAP) { var gone = E.feed.querySelector("li.turn"); delete F.els[gone.getAttribute("data-n")]; gone.remove(); }
    // the last card: why there is nothing, or how the run ended
    var end = st && st.view && st.view.end, fin = null;
    if (!cur.key) fin = h("li.fin", cur.gate ? "The final gate has no agent: the harness runs its checks itself. What they said is in the Final gate card." : "Nothing has run for this milestone yet.");
    else if (st && st.gone && !st.view) fin = h("li.fin", "This run's log is gone, so there is nothing to show of it.");
    else if (!st || !st.view) fin = h("li.fin", "Reading the run.");
    else if (!list.length && !end) fin = h("li.fin", "The agent has started. Its first turn is on its way.");
    else if (end && (cur.mode !== "replay" || cur.beat)) {
      var good = end.stop_reason === "completed", words = st.view.final || "";
      fin = h("li.fin." + (good ? "ok" : "bad"), h("b", (good ? "Finished" : "Ended: " + (end.stop_reason || "stopped")) + " · " + count(st.view.totals.turns, "turn") + " · " + runCash(st.view.totals) + " · " + span(st.view.totals.seconds)),
        end.error ? h("span", end.error + " ") : null, words ? h("span", words.slice(0, 320) + (words.length > 320 ? "… " : " ")) : null,
        words.length > 320 ? h("button.more", {type: "button", on: {click: function () { E.open = null; opened(); W.show(passOf(cur), "What it said at the end", h("div.prose", rich(words))); }}}, "Read it all") : null);
    }
    var sig = fin ? fin.className + fin.textContent : "";
    if (E.finSig !== sig || (fin && (!E.fin || E.fin.parentNode !== E.feed))) { if (E.fin) E.fin.remove(); E.fin = fin; E.finSig = sig; if (fin) E.feed.appendChild(fin); }
    if (pinned && cur.mode !== "rest") box.scrollTop = box.scrollHeight;
    // who it is, and how full its memory is
    var a = cur.agent, view = st && st.view, tot = view ? view.totals : a ? a.totals : null, start = view ? view.start : a ? a.start : {};
    var tok = face(p, cur);
    once(E.who, JSON.stringify([cur.key, cur.mode, tok, start.model]), function () {
      fill(E.who, tok ? W.buddy(tok.maker, tok.role, tok.mood, true) : null, h("b", cur.key ? nameOf(cur) + " · " + passOf(cur) : cur.gate ? "The final gate" : "Nobody yet"),
        start.maker ? W.makerBadge(start.maker, start.model) : null);
    });
    var shownCost = 0;
    list.slice(0, upto).forEach(function (t) { shownCost += t.cost || 0; });
    fill(E.nums, cur.key ? h("span", "turn " + (upto ? list[upto - 1].turn : 0) + (cur.mode === "replay" ? " of " + (list.length ? list[list.length - 1].turn : 0) : "")) : null,
      tot ? h("span", cur.mode !== "replay" ? runCash(tot) : money(cur.beat && cur.e && !unsure(cur.e) ? cur.e.cost : shownCost)) : null);
    var fullness = tot && tot.window ? Math.min(1, (tot.prompt_tokens || 0) / tot.window) : 0;
    E.gauge.hidden = !tot || !tot.window || cur.mode === "replay";
    E.gauge.className = "gauge" + (start.hard && fullness >= start.hard ? " hard" : start.soft && fullness >= start.soft ? " soft" : "");
    E.gauge.title = "Memory in use: " + W.thousands(tot ? tot.prompt_tokens : 0) + " of " + W.thousands(tot ? tot.window : 0) + " tokens";
    E.gauge.firstChild.style.width = Math.round(fullness * 100) + "%";
  }

  // -------- the deck: play the build again from its logs
  function drawDeck(p, cur) {
    var seq = seqOf(p), total = 0;
    seq.forEach(function (x) { total += x.e.turns || 0; });
    once(E.deck, JSON.stringify([!!rp, rp && rp.playing, rp && rp.speed, rp && rp.done, seq.length, total, cur.mode, !!sel, !!(cur.picked && cur.key)]), function () {
      keep(E.acts, function () {
        fill(E.acts, !rp && seq.length ? h("button.tool", {type: "button", "data-act": "replay", "data-f": "d:replay", title: count(seq.length, "run") + ", " + count(total, "turn") + " to play",
            on: {click: function () { replay(cur.picked && cur.key ? cur.key : null); }}}, icon("play"), cur.picked && cur.key ? "Replay from this run" : "Replay") : null,
          !rp && sel && p.agents.length ? h("button.tool", {type: "button", "data-f": "d:live", on: {click: function () { sel = null; setHash(""); E.feedBox.scrollTop = E.feedBox.scrollHeight; draw(); }}}, icon("live"), "Back to live") : null);
      });
      E.deck.hidden = !rp;
      if (!rp) { fill(E.deck); return; }
      keep(E.deck, function () {
      E.range = h("input", {type: "range", min: "0", max: "1", step: "1", value: "0", "data-f": "d:range", "aria-label": "Turn within this run", on: {input: function () { seek(rp.i, Number(E.range.value)); }}});
      E.atText = h("span.at");
      fill(E.deck, h("button.tool", {type: "button", "data-f": "d:prev", "aria-label": "The run before", on: {click: function () { seek(rp.i - 1, 0); }}}, icon("prev")),
        h("button.tool.go", {type: "button", "data-act": "play", "data-f": "d:play", "aria-label": rp.playing ? "Pause" : "Play", on: {click: function () { toggle(); }}}, icon(rp.playing ? "pause" : "play"), rp.playing ? "Pause" : rp.done ? "Play again" : "Play"),
        h("button.tool", {type: "button", "data-f": "d:next", "aria-label": "The next run", on: {click: function () { seek(rp.i + 1, 0); }}}, icon("next")),
        h("button.tool", {type: "button", "data-f": "d:speed", "aria-label": "Speed", on: {click: function () { rp.speed = SPEEDS[(SPEEDS.indexOf(rp.speed) + 1) % SPEEDS.length]; draw(); }}}, rp.speed + "×"),
        E.range, h("button.tool", {type: "button", "data-f": "d:leave", on: {click: function () { leave(); }}}, icon("stop"), "Leave"), E.atText);
      });
    });
    if (rp && E.range) {
      var st = runs[cur.key], n = st ? st.list.length : 0;
      E.range.max = String(n); E.range.value = String(Math.min(cur.t, n));
      fill(E.atText, "Run " + (rp.i + 1) + " of " + rp.seq.length + " · milestone " + (cur.si + 1) + ", " + passOf(cur) + " · turn " + Math.min(cur.t, n) + " of " + n);
    }
  }

  // -------- the cards: plan, files, check, review, what waits for the owner; each says one line and opens the rest in a dialog
  function info(p, cur) {
    var s = cur.gate ? null : p.stones[cur.si], st = runs[cur.key], view = st && st.view, a = cur.agent, list = st ? st.list : a ? a.turns : [];
    var pa = planAt(cur), reach = bound(cur);
    var I = {s: s, plan: pa.plan, left: !pa.exact, reach: reach, start: view ? view.start : a ? a.start : null, tot: view ? view.totals : a ? a.totals : null,
      upto: cur.mode === "replay" ? Math.min(cur.t, list.length) : list.length, files: dict(), names: [], builds: [], reviews: [], needs: [], shown: null, text: null, running: false, many: false,
      loading: !!cur.key && !a && !(st && (st.view || st.gone)), gone: !!(st && st.gone && !st.view), wait: false};
    list.slice(0, I.upto).forEach(function (t, n) {
      t.calls.forEach(function (c, i) {
        if (!ran(t, c)) return;
        if (n === I.upto - 1 && i > reach) return;  // the worker has not got to this call yet
        var w = c.name === "edit_file" || c.name === "write_file";
        if (!w && c.name !== "read_file" || !c.brief) return;
        if (!I.files[c.brief]) { I.files[c.brief] = {w: 0, r: 0}; I.names.push(c.brief); }
        I.files[c.brief][w ? "w" : "r"]++;
      });
    });
    I.names.sort(function (x, y) { return I.files[y].w - I.files[x].w || I.files[y].r - I.files[x].r; });
    if (!s) { I.needs = p.needs.filter(function (n) { return n.kind === "final"; }); return I; }
    I.builds = s.runs.filter(function (e) { return e.kind === "build"; }); I.reviews = s.runs.filter(function (e) { return e.kind === "review"; });
    I.many = I.builds.length > 1;
    if (cur.mode === "replay") {
      var mine = rp.seq.slice(0, rp.i + 1).filter(function (x) { return x.si === cur.si; }), ended = mine.slice(0, cur.beat ? mine.length : mine.length - 1).map(function (x) { return x.e; });
      I.builds = ended.filter(function (e) { return e.kind === "build"; }); I.reviews = ended.filter(function (e) { return e.kind === "review"; });
    } else {
      // a run picked from the track is shown with the milestone as it stood when that run ended, not as later passes left it
      var at = cur.e ? s.runs.indexOf(cur.e) : -1, then = at >= 0 ? s.runs.slice(0, at + 1) : s.runs;
      I.builds = then.filter(function (e) { return e.kind === "build"; }); I.reviews = then.filter(function (e) { return e.kind === "review"; });
      I.needs = p.needs.filter(function (n) { return n.milestone === s.id; });
    }
    I.shown = I.builds[I.builds.length - 1] || null;
    I.running = cur.mode === "live" && cur.agent.phase === "checking" || !!(I.shown && I.shown.checking && cur.mode !== "replay");
    var held = I.shown && runs[keyOf(I.shown)];
    I.text = held && held.view ? held.view.check : null;
    I.wait = !!I.shown && !(held && (held.view || held.gone));
    if (I.shown && !held) load(keyOf(I.shown)).then(draw);
    return I;
  }
  function cardsOf(p, cur, I) {
    var s = I.s, out = [], f = p.final;
    function mine() {
      var hot = I.needs.some(function (n) { return n.kind !== "note"; });
      return {k: "you", title: "For you", ic: "bell", big: String(I.needs.length), sub: I.needs.length ? I.needs[0].text : "Nothing here waits for you.", tone: hot ? "warn" : ""};
    }
    if (cur.gate) {
      var alive = !!f && f.state === "checking" && p.status === "running";  // a gate nobody is running has stopped
      return [{k: "gate", title: "Final gate", ic: "flag", big: !f ? "not yet" : f.state === "checking" ? (alive ? "running" : "stopped") : f.state, tone: !f ? "" : f.state === "passed" ? "ok" : f.state === "failed" ? "bad" : alive ? "live" : "warn",
        sub: f ? count(f.checks.length, "check") + " on commit " + (f.commit || "?") : "It runs after the last milestone."}, mine()];
    }
    if (!s) return out;
    var done = I.plan.filter(function (x) { return x.status === "completed"; }).length, doing = I.plan.filter(function (x) { return x.status === "in_progress"; })[0], again = cur.mode === "replay";
    out.push({k: "plan", title: "Its plan", ic: "list", big: I.loading ? "…" : !I.plan.length ? "none" : I.left ? count(I.plan.length, "step") : done + " of " + I.plan.length, bar: I.plan.length && !I.left ? done / I.plan.length : undefined,
      sub: I.loading ? "Reading the run…" : I.gone ? "Its log is gone." : !I.plan.length ? (!cur.key ? "No run yet." : again ? "It has not written a plan yet." : "It has not written a plan.")
        : I.left ? "As the run left it: " + done + " of " + I.plan.length + " done." : doing ? doing.active || doing.content : done === I.plan.length ? "Every step is done." : (I.plan[done] || I.plan[0]).content});
    out.push({k: "files", title: "Files touched", ic: "file", big: I.loading ? "…" : String(I.names.length), sub: I.loading ? "Reading the run…" : I.gone ? "Its log is gone." : I.names.length ? I.names.slice(0, 3).map(tail).join(", ") : "None yet."});
    var sh = I.shown, last = I.reviews[I.reviews.length - 1];
    out.push({k: "check", title: "Done-check" + (sh && I.many ? " · pass " + sh.n : ""), ic: "check", big: I.running ? "running" : sh ? sh.verdict || sh.cut_short || "no verdict" : "not run",
      tone: I.running ? "live" : !sh ? "" : sh.passed === true ? "ok" : sh.passed === false ? "bad" : "warn", sub: s.done ? "$ " + s.done : I.text && I.text.startsWith("$ ") ? I.text.split("\n")[0] : "This milestone has no done-check."});
    out.push({k: "review", title: "Review", ic: "eye", big: s.review ? reviewNote({review: true, runs: I.reviews}) : "switched off", tone: !last ? "" : last.unusable || last.blocking.length ? "warn" : "ok",
      sub: !s.review ? "This milestone is not reviewed." : !last ? "A second agent reads the work once the check passes." : last.unusable || (last.blocking[0] ? last.blocking[0].problem : count(I.reviews.length, "round") + " of review")});
    if (cur.mode !== "replay") out.push(mine());
    if (I.start && I.start.model) out.push({k: "run", title: "This run", ic: "live", big: I.start.maker || "model", sub: I.start.model + (I.tot ? " · " + count(I.tot.turns, "turn") + " · " + runCash(I.tot) : "")});
    return out;
  }
  function finding(kind, tone, where, text, more) {
    return h("article.finding", h("p.k", W.pill(tone, kind), where ? h("code", where) : null), h("div.prose", rich(text || "Nothing was written down.")),
      more ? h("details", h("summary", "What shows it"), h("div.prose", rich(more))) : null);
  }
  function sheetOf(k, p, cur, I) {
    var s = I.s, f = p.final, where = s ? "milestone " + s.index + " · " + (s.title || s.id) : p.name;
    if (!s && k !== "gate" && k !== "you") return null;  // a milestone's card, and no milestone in hand: the gate has taken over
    if (k === "plan") return [where, "The agent's plan" + (I.left ? ", as the run left it" : cur.mode === "replay" ? ", as it stood then" : ""), I.plan.length ? h("ol.todo", I.plan.map(function (x) {
      return h("li." + (x.status === "completed" || x.status === "in_progress" ? x.status : "pending"), icon(x.status === "completed" ? "ok" : x.status === "in_progress" ? "ring" : "dot"), h("span", x.status === "in_progress" ? x.active || x.content : x.content)); }))
      : h("p.none", I.loading ? "Reading the run…" : I.gone ? "Its log is gone." : !cur.key ? "No run to show a plan for." : cur.mode === "replay" ? "It has not written a plan yet at this point of the run." : "It has not written a plan.")];
    if (k === "files") {
      var most = 1;
      I.names.forEach(function (n) { most = Math.max(most, I.files[n].w + I.files[n].r); });
      return [where, count(I.names.length, "file") + " touched", I.names.length ? h("ul.files", I.names.slice(0, 80).map(function (n) {
        var x = I.files[n], cut = n.lastIndexOf("/");
        return h("li", h("span.nm", cut >= 0 ? h("i", n.slice(0, cut + 1)) : null, n.slice(cut + 1)), h("span.ct", (x.w ? x.w + " written" : "") + (x.w && x.r ? ", " : "") + (x.r ? x.r + " read" : "")),
          h("span.bar2", h("i", {style: "width:" + Math.round(100 * x.w / most) + "%"}), h("u", {style: "width:" + Math.round(100 * x.r / most) + "%"})));
      })) : h("p.none", I.loading ? "Reading the run…" : I.gone ? "Its log is gone." : "None yet.")];
    }
    if (k === "check") {
      var sh = I.shown;
      return [where, "Done-check" + (sh ? " · pass " + sh.n : ""), sh ? h("p", W.pill(sh.passed === true ? "ok" : sh.passed === false ? "bad" : "warn", sh.verdict || sh.cut_short || "no verdict")) : I.running ? h("p", W.pill("live", "running")) : null,
        I.text && I.text.indexOf("$ ") === 0 ? null : s.done ? h("p.cmd", "$ " + s.done) : h("p.none", "This milestone has no done-check written here."),
        I.text ? h("pre", I.text) : h("p.none", I.running ? "The harness is running it now." : I.wait ? "Reading what it said…" : sh ? "It left no output." : "It runs when the builder says it is done.")];
    }
    if (k === "review") return [where, "Review: " + (s.review ? reviewNote({review: true, runs: I.reviews}) : "switched off"), I.reviews.length ? I.reviews.map(function (e) {
      return [h("h3", "Round " + e.n), e.unusable ? finding("no review", "warn", "", e.unusable, "") : null,
        (e.criteria || []).map(function (x) { return finding("check ran", "ok", x.criterion, x.observed, x.command); }),
        (e.visual || []).map(function (x) { return finding("screen", "info", x.file, x.observation, ""); }),
        e.blocking.map(function (x) { return finding("sent back", "warn", x.where, x.problem, x.evidence); }),
        e.later.map(function (x) { return finding("note", "dim", x.where, x.problem, x.evidence); }),
        !e.unusable && !e.blocking.length && !e.later.length ? h("p.none", "It found nothing.") : null];
    }) : h("p.none", s.review ? "A second agent reads the work once the check passes." : "This milestone is not reviewed.")];
    if (k === "you") return [where, count(I.needs.length, "thing") + " for you", I.needs.length ? I.needs.map(function (n) {
      var x = KIND[n.kind] || ["dim", n.kind];
      return n.kind === "final" ? [h("p", W.pill(x[0], x[1])), h("pre", n.text)] : finding(x[1], x[0], n.where, n.text, "");
    }) : h("p.none", "Nothing here waits for you.")];
    if (k === "gate") return [p.name, "The final gate", !f ? h("p.none", "It has not run. It checks the finished work as a whole after the last milestone: every done-check again, then the plan's own final checks.")
      : f.checks.length ? f.checks.map(function (c) { return finding(c.passed ? "passed" : "failed", c.passed ? "ok" : "bad", c.what, c.verdict || (c.passed ? "passed" : "failed"), ""); })
        : h("p.none", f.state !== "checking" ? "It ran no checks." : p.status === "running" ? "Running now." : "It stopped before it finished."),
      f && f.state === "passed" ? h("p.none", "The whole passed its " + count(f.checks.length, "final check") + " on commit " + (f.commit || "?") + ".") : null,
      I.needs.map(function (n) { return [h("h3", "What it said"), h("div.prose", rich(n.text))]; })];
    var st = I.start || {}, t = I.tot || {}, direction = cur.agent || cur.e || {};
    return [where, nameOf(cur) + " · " + passOf(cur), h("dl.kv", h("dt", "model"), h("dd", (st.model || "unknown") + (st.via ? " · " + st.via : "")),
      direction.strategy ? [h("dt", "strategy"), h("dd", direction.strategy)] : null,
      direction.skills && direction.skills.length ? [h("dt", "skills"), h("dd", direction.skills.join(" · "))] : null,
      direction.checks && direction.checks.length ? [h("dt", "prior lessons"), h("dd", direction.checks.join(" "))] : null,
      h("dt", "memory"), h("dd", "context tier " + (st.tier || "?") + ", " + W.thousands(st.window) + " tokens" + (t.prompt_tokens ? ", " + W.thousands(t.prompt_tokens) + " in use" : "")),
      h("dt", "tools"), h("dd", (st.tools || "") + (st.planning ? ", planning on" : "")), h("dt", "approval"), h("dd", st.approval || "ask"),
      h("dt", "so far"), h("dd", count(t.turns || 0, "turn") + " · " + count(t.tools || 0, "tool call") + " · " + runCash(I.tot) + " · " + span(t.seconds || 0)),
      t.errors ? [h("dt", "errors"), h("dd", count(t.errors, "tool call") + " failed")] : null)];
  }
  function sigOf(k, p, cur, I) {
    return JSON.stringify([k, cur.key, cur.si, I.upto, I.reach, I.plan, I.left, I.names.map(function (n) { return [n, I.files[n].w, I.files[n].r]; }), I.text, I.shown && [I.shown.name, I.shown.verdict], I.reviews.length, I.builds.length, I.needs.length, p.final, p.status, I.loading, I.gone, I.wait, I.running]);
  }
  function openCard(k) {
    var cur = cursor(P), I = info(P, cur), parts = sheetOf(k, P, cur, I);
    if (!parts) return;
    opened();
    W.show.apply(null, parts);
    E.open = k; E.openSig = sigOf(k, P, cur, I);
  }
  function focusPanel(p, cur, I) {
    var s = I.s, a = cur.agent, sh = I.shown, latest = I.reviews[I.reviews.length - 1];
    var label = "Milestone", title = s ? s.title || s.id : "Final gate", lines = [], tone = "", target = "plan";
    if (cur.mode === "replay") {
      label = "Replay"; lines.push(passOf(cur), "Turn " + cur.t);
    } else if (cur.gate) {
      label = "Whole build"; target = "gate";
      (p.final ? p.final.checks : []).forEach(function (c) { if (!c.passed) lines.push(c.what + " · " + c.verdict); });
      if (!lines.length) lines.push(p.final ? p.final.state : "Not checked yet");
    } else if (a) {
      label = [a.role, a.strategy || a.phase].join(" / "); tone = "live"; target = a.phase === "checking" ? "check" : "run";
      if (a.phase === "checking") lines.push(s.done || "Running the milestone check");
      else (a.active_calls || []).forEach(function (c) { lines.push(c.what + (c.brief ? " · " + c.brief : "")); });
      if (!lines.length) lines.push(a.step || doingText(a.doing, a.phase));
      if (latest && latest.blocking.length && a.role === "builder") lines.push("Fix requested · " + latest.blocking[0].problem);
      else if (a.checks && a.checks.length) lines.push(a.checks[0]);
    } else if (latest && latest === cur.e && (latest.blocking.length || latest.unusable)) {
      label = "Review needs work"; target = "review"; tone = "warn";
      lines.push(latest.unusable || latest.blocking[0].problem);
    } else if (sh && sh === cur.e && sh.passed === false) {
      label = "Check failed"; target = "check"; tone = "bad";
      var problem = !cur.picked && I.needs.find(function (n) { return n.kind === "failed"; });
      lines.push(problem && problem.text || I.text || s.done || sh.cut_short || sh.verdict);
    } else if (s) {
      label = cur.picked ? "Selected run" : s.stage === "you" ? "Review requested" : s.status;
      target = s.stage === "you" ? "you" : latest ? "review" : sh ? "check" : "plan";
      lines.push(cur.picked ? cur.e && runWords(cur.e) : s.because || s.summary || s.task);
    }
    var details = lines.filter(Boolean).map(function (text) {return text.slice(0,400);});
    once(E.focus, JSON.stringify([label, title, details, tone, target]), function () {
      keep(E.focus, function () {
        fill(E.focus, h("button.focusInfo", {type:"button", "data-f":"focus-info", "data-tone":tone, on:{click:function () { openCard(target); }}},
          h("small", label, icon("disclose")), h("strong", title), details.map(function (line) {return h("span",line);})));
      });
    });
  }
  function drawCards(p, cur) {
    var I = info(p, cur), list = cardsOf(p, cur, I);
    focusPanel(p, cur, I);
    once(E.cards, JSON.stringify(list), function () { keep(E.cards, function () {
      fill(E.cards, list.map(function (c) {
        return h("button.card" + (c.tone ? "." + c.tone : ""), {type: "button", "data-k": c.k, "data-f": "k:" + c.k, on: {click: function () { openCard(c.k); }}}, h("span.ic", icon(c.ic)), h("span.ttl", c.title), h("b", c.big), h("small", c.sub),
          c.bar === undefined ? null : h("span.meter", h("i", {style: "width:" + Math.round(100 * c.bar) + "%"})));
      }));
    }); });
    // a card left open goes on showing what is true now
    if (!E.open || !$("m-text").open) { E.open = null; return; }
    var parts = sheetOf(E.open, p, cur, I), sig = parts && sigOf(E.open, p, cur, I);
    if (!parts) { E.open = null; return; }  // what it showed is no longer in hand: it is left as it was
    if (E.openSig === sig) return;
    E.openSig = sig;
    var body = $("m-text-b"), at = body.scrollTop;
    fill($("m-text-e"), parts[0]); fill($("m-text-t"), parts[1]); fill(body, parts.slice(2));
    body.scrollTop = at;
  }
  // a step of the floor, opened: the task as written, each pass, the commit
  function about(k) {
    var cur = cursor(P), s = P.stones[cur.si], then = s ? asThen(P, cur) : null;
    if (cur.gate) { openCard("gate"); return; }
    if (!s) return;
    if (k === "check" || k === "review") { openCard(k); return; }
    var saved = !then || then.beat === "saved", passes = (then ? then.mine : s.runs).filter(isBuild);
    E.open = null; opened();
    if (k === "task") W.show("milestone " + s.index + " of " + P.stones.length, s.title || s.id, h("h3", "The task"), h("div.prose", rich(s.task || (s.task_file ? "Written in " + s.task_file : "No task text was kept."))),
      h("h3", "Done when"), h("pre", s.done ? "$ " + s.done : "No done-check."), h("p", count(s.protected, "protected path") + " · a failed check is tried again, up to " + count(Math.max(0, s.tries - 1), "time") + (s.checkpoint ? " · it waits for you when it is saved" : "")));
    else if (k === "save") W.show("milestone " + s.index, saved && s.commit ? "Saved as " + s.commit : then ? "Not saved yet at this point" : "Not saved yet",
      h("div.prose", rich(saved && s.summary || "The builder's closing summary appears here once the milestone is committed.")));
    else if (k === "build") W.show("milestone " + s.index, then ? "Every pass of a builder up to this point" : "Every pass of a builder", passes.map(function (e) {
      if (then && then.ended.indexOf(e) < 0) return h("p", h("b", "Pass " + e.n + " · "), "at work at this point · " + (e.model || "model unknown"));  // how it ended is not told yet
      return h("p", h("b", "Pass " + e.n + " · "), (e.checking ? "the done-check is running" : e.verdict || e.cut_short || e.stop || "no verdict") + " · " + count(e.turns || 0, "turn") + " · " + (unsure(e) ? "cost not known" : money(e.cost)) + " · " + span(e.seconds) + " · " + (e.model || "model unknown")); }),
      passes.length ? null : h("p", "No builder has run yet."));
    else W.show("milestone " + s.index, "Your checkpoint", h("p", s.stage === "you" ? "This milestone is saved and waits for you. Look at the work, then run the same command again with --yes to go on." : "The plan stops here for you once the milestone is saved."));
  }
  function everything() {
    var groups = dict(), order = [];
    E.open = null; opened();
    P.needs.forEach(function (n) { if (!groups[n.milestone]) { groups[n.milestone] = []; order.push(n.milestone); } groups[n.milestone].push(n); });
    W.show(P.name, count(P.needs.length, "thing") + " for you", order.map(function (m) {
      return [h("h3", m), groups[m].map(function (n) { var x = KIND[n.kind] || ["dim", n.kind]; return n.kind === "final" ? [h("p", W.pill(x[0], x[1])), h("pre", n.text)] : finding(x[1], x[0], n.where, n.text, ""); })];
    }));
  }

  // -------- choosing what to look at
  function setHash(v) { hashed = v; try { history.replaceState(null, "", location.pathname + v); } catch (e) { /* a file page has no history to write */ } }
  function pick(si, key) { halt(); rp = null; sel = {si: si, key: key}; E.jump = true; setHash(key ? "#run:" + key : ""); draw(); shown(); }
  function pickGate() { halt(); rp = null; sel = {gate: true}; E.jump = true; setHash(""); draw(); }
  function shown() {
    var cur = cursor(P);
    if (!cur.key) return;
    var st = runs[cur.key], settled = st && st.view && st.view.settled;
    if (st && st.gone && !st.view && (cur.mode !== "live" || Date.now() - st.at < 8000)) return;  // its log is gone: asked for once, a live run's again only after a while
    if (cur.mode === "live" || !st || !st.view || (!settled && Date.now() - st.at > 4000)) load(cur.key).then(draw);
  }

  // -------- the replay: one place in the build, moved by one timer, drawn like everything else
  function halt() { if (rp && rp.timer) clearTimeout(rp.timer); if (rp) rp.timer = null; }
  function replay(fromKey) {
    var seq = seqOf(P), i = 0;
    if (!seq.length) return;
    seq.forEach(function (x, n) { if (x.key === fromKey) i = n; });
    halt();
    rp = {seq: seq, i: i, t: 0, c: 0, beat: null, playing: true, speed: rp ? rp.speed : 1, timer: null, done: false};
    sel = null; setHash(fromKey ? "#replay:" + fromKey : "#replay"); E.jump = true;
    draw(); wind();
  }
  function leave() { halt(); rp = null; E.jump = true; setHash(""); draw(); shown(); }
  function toggle() {
    if (!rp) return;
    if (rp.done) { rp.i = 0; rp.t = 0; rp.c = 0; rp.beat = null; rp.done = false; rp.playing = true; E.jump = true; }
    else rp.playing = !rp.playing;
    if (!rp.playing) { E.jump = true; E.feet.forEach(function (f) { f.remove(); }); E.feet = []; }  // paused: nobody is left walking
    halt(); draw(); if (rp.playing) wind();
  }
  function seek(i, t) {
    if (!rp) return;
    halt();
    if (!rp.playing || rp.i !== Math.max(0, Math.min(rp.seq.length - 1, i))) E.jump = true;  // paused, or another run: nobody walks there
    rp.i = Math.max(0, Math.min(rp.seq.length - 1, i)); rp.t = Math.max(0, t); rp.c = 99; rp.beat = null; rp.done = false;
    draw(); if (rp.playing) wind();
  }
  function wind() {
    if (!rp || !rp.playing) return;
    var x = rp.seq[rp.i], st = runs[x.key];
    if (st && !st.view && !st.gone && st.tried) {  // the server did not answer: wait a little, then ask once more
      halt();
      rp.timer = setTimeout(function () { if (rp) rp.timer = null; st.tried = 0; wind(); }, 2000);
      return;
    }
    if (!st || (!st.view && !st.gone)) { load(x.key).then(function () { draw(); wind(); }); return; }
    halt();
    rp.timer = setTimeout(step, (rp.beat ? 1500 : rp.t === 0 ? 500 : 850) / rp.speed);
  }
  function step() {
    if (!rp) return;
    rp.timer = null;
    var x = rp.seq[rp.i], n = runs[x.key] ? runs[x.key].list.length : 0, s = P.stones[x.si], lastOfStone = !rp.seq[rp.i + 1] || rp.seq[rp.i + 1].si !== x.si;
    if (!rp.beat && rp.t >= 1 && rp.c < stops(x.key, rp.t).length - 1) rp.c++;
    else if (!rp.beat && rp.t < n) { rp.t++; rp.c = 0; }
    else if (!rp.beat) rp.beat = x.e.kind === "build" ? "check" : "found";
    else if (rp.beat !== "saved" && lastOfStone && s.status === "passed") rp.beat = "saved";
    else if (rp.i < rp.seq.length - 1) { rp.i++; rp.t = 0; rp.c = 0; rp.beat = null; }
    else { rp.playing = false; rp.done = true; }
    draw(); wind();
  }
  function fromHash() {
    var m = location.hash.match(/^#(run|replay)(?::([\w.-]+\/[\w.-]+))?$/);
    if (location.hash === hashed) return;
    hashed = location.hash;
    if (!m) {  // the link was cleared: a replay or a picked run it named is let go of
      if (rp || sel) { halt(); rp = null; sel = null; E.jump = true; draw(); shown(); }
      return;
    }
    var found = null;
    P.stones.forEach(function (s, si) {
      s.runs.forEach(function (e) { if (keyOf(e) === m[2]) found = {si: si, key: m[2]}; });
      if (s.now && s.now.stage + "/" + s.now.name === m[2]) found = {si: si, key: m[2]};
    });
    if (m[1] === "replay") { if (!m[2] || found) replay(found ? found.key : null); hashed = location.hash; }
    else if (found) { halt(); rp = null; sel = found; draw(); shown(); }
  }

  function skeleton() {
    E = {spot: dict(), stage: dict(), worker: dict(), feet: [], open: null, openSig: null, kept: null, jump: true, walked: false, floorOf: null};
    E.lamp = h("span.lamp"); E.say = h("p", {id: "say"}); E.track = h("ol"); E.line = h("div.line", {id: "line"});
    E.spots = h("ol.spots", {"aria-label": "The places an agent works at, and how often it has been to each"}, SPOTS.map(function (x) {
      var tty = x[0] === "terminal" ? h("span.tty", {"aria-hidden": "true", "data-audit-skip": true}) : null;
      var el = h("li.spot.p-" + x[0], {"data-p": x[0]}, h("span.plate", icon(x[2]), h("span", x[1]), h("b", "0")), h("span.piece", W.art(x[0]), tty));
      el.n = el.firstChild.lastChild; el.piece = el.lastChild; el.tty = tty; E.spot[x[0]] = el;
      return el;
    }));
    E.sign = h("p.sign"); E.parcel = h("span.parcel", {"aria-hidden": "true", "data-audit-skip": true, hidden: true}, h("b"));
    ["builder", "reviewer"].forEach(function (role) {
      var el = h("span.worker." + role, {"aria-hidden": "true", "data-audit-skip": true, hidden: true}, h("span.says", {hidden: true}), h("span.carry"), h("span.body"));
      el.says = el.firstChild; el.carry = el.children[1]; el.body = el.lastChild;
      el.arrive = function () { clearTimeout(el.timer); if (el.classList.contains("walk")) { el.classList.remove("walk"); el.classList.add("land"); } };
      el.addEventListener("transitionend", function (e) { if (e.target === el) el.arrive(); });
      el.addEventListener("animationend", function (e) { if (e.animationName === "land") el.classList.remove("land"); });
      E.worker[role] = el;
    });
    E.floor = h("div.floor", {id: "floor"}, h("div.rear", E.sign, E.spots), h("div.ground", E.line, E.parcel), E.worker.builder, E.worker.reviewer);
    E.feed = h("ol.feed", {id: "feed"}); E.feedBox = h("div.scroll", E.feed); E.nums = h("span.nums"); E.gauge = h("span.gauge", h("i")); E.deck = h("footer.deck", {id: "deck", hidden: true}); E.acts = h("span.acts", {id: "acts"});
    E.who = h("button.who", {type: "button", "data-f": "who", "aria-label": "About this run", on: {click: function () { if (cursor(P).key) openCard("run"); }}});
    E.focus = h("div.focusPanel");
    E.cards = h("div.cards", {id: "cards"});
    main.className = "room";
    E.crumb = h("div.crumbs", {hidden: true}); E.ask = h("div.asking", {hidden: true});
    fill(main, h("section.map", E.crumb, E.ask, h("div.say", E.lamp, E.say), h("div.track", {tabindex: "0", role: "group", "aria-label": "The milestones of this build"}, E.track), E.floor),
      h("section.lower", h("article.pane", h("header.phead", E.who, E.gauge, E.nums, E.acts), E.feedBox, E.deck), h("aside.side", {"aria-label": "The milestone in hand"}, E.focus, E.cards)));
    $("foryou").addEventListener("click", function () { if (P) everything(); });
    $("m-text").addEventListener("close", function () { if (!$("m-text").open) E.open = null; });
    document.addEventListener("keydown", function (e) {
      if (!rp || $("m-text").open || /^(INPUT|TEXTAREA|SELECT|BUTTON|SUMMARY|A)$/.test(e.target.tagName)) return;
      if (e.key === " ") { e.preventDefault(); toggle(); }
      else if (e.key === "ArrowRight") { rp.playing = false; seek(rp.i, rp.t + 1); }
      else if (e.key === "ArrowLeft") { rp.playing = false; seek(rp.i, rp.t - 1); }
      else if (e.key === "Escape") leave();
    });
    window.addEventListener("hashchange", function () { if (P) fromHash(); });
    window.addEventListener("resize", function () { if (P) { E.jump = true; drawFloor(P, cursor(P)); } });
  }
  function draw() { safely(paint); }
  // where this plan lies on its road, when a road file beside it lays one out
  function drawCrumb(p) {
    var r = p.road;
    once(E.crumb, JSON.stringify(r || null), function () {
      E.crumb.hidden = !r;
      if (!r) return;
      fill(E.crumb, h("a.crumb", {href: "/#road-" + r.id, "data-f": "crumb"}, icon("flag"), h("b", r.title), h("span", "phase " + r.phase + " of " + r.phases + ": " + r.phase_title), h("span", "· plan " + r.leg + " of " + r.legs), h("span", "· see the whole road")));
    });
  }
  function paint() {
    if (!P || !E) return;
    if (rp && !rp.seq[rp.i]) { halt(); rp = null; }
    var cur = cursor(P), said = sentence(P, cur);
    root.dataset.mode = cur.mode;
    E.lamp.className = "lamp" + (said[0] ? " " + said[0] : "");
    fill(E.say, said[1]);
    drawCrumb(P); drawBar(P, cur); drawTrack(P, cur); drawFloor(P, cur); drawFeed(P, cur); drawDeck(P, cur); drawCards(P, cur);
  }
  function build() {
    ask("/api/projects/" + PID).then(function (p) {
      lost(!p);
      if (p && p.gone) {
        once($("here"), "gone", function () { fill($("here"), h("h1", "Not found")); });
        main.className = "home"; fill(main, h("p.empty", "There is no build with this name here. ", h("a.more", {href: "/"}, "All builds")));
        root.dataset.ready = "project";
        return;
      }
      if (p) {
        if (!E) skeleton();
        if (rp) {  // its runs are read anew: a verdict or a cost that came since is the one it tells
          var at = rp.seq[rp.i], fresh = seqOf(p);
          rp.seq = fresh;
          if (at) fresh.some(function (x, n) { if (x.key === at.key) rp.i = n; return x.key === at.key; });
        }
        P = p; document.title = W.projectName(p) + " · Lintel";
        if (p.asking) TOKEN = p.token || null;
        safely(function () { asked(p); });
        if (was === "running" && p.status === "done") W.confetti();
        was = p.status;
        safely(fromHash); draw(); safely(shown);
        root.dataset.ready = "project";
      }
      var busy = p && (p.status === "running" || p.status === "waiting");
      if (timer) clearTimeout(timer);
      timer = setTimeout(build, busy && !document.hidden ? 1000 : 8000);
    });
  }
  function builds() {
    ask("/api/projects").then(function (r) { if (r) TOKEN = r.token || null; if (r && r.projects) { LIST = r.projects; draw(); } setTimeout(builds, 20000); });
  }

  if (PID) { build(); builds(); } else home();
}
