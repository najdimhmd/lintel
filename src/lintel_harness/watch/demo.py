"""A made-up build that plays forever through every stage a real one can pass."""

from __future__ import annotations

import contextlib
import json
import os
import random
import shutil
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from .data import ALIVE

BUILDER = ("claude-sonnet-5-5", "AnthropicProvider(claude-sonnet-5-5)")
REVIEWER = ("claude-opus-5-5", "ClaudeCodeProvider(claude-opus-5-5 via claude -p, subscription)")
LOCAL = ("llama-3.3-70b", "OpenAIProvider(llama-3.3-70b at http://localhost:8080/v1)")
TOOLS = ["read_file", "write_file", "edit_file", "list_files", "glob_files", "grep_text",
         "web_fetch", "bash", "update_plan", "recall_event"]
CONFIG = {"tier": "T4", "context_window": 200000, "planning": True, "action_space": "full",
          "max_steps": 300, "soft_threshold": 0.6, "hard_threshold": 0.85, "approval": "auto"}
STONES = [
    ("skeleton", "The app starts and shows a page", "Create the package, one page and its test."),
    ("flights", "Search for a flight", "Search by day and airport; show the cheapest first."),
    ("booking", "Book a seat", "Hold a seat for ten minutes, then confirm or release it."),
    ("payments", "Pay for a booking", "Take a payment once, even when the button is hit twice."),
    ("polish", "Works on a phone", "Every page passes the layout audit at phone widths."),
]
PLAN = ["Read the spec and the tests", "Write the failing test", "Build it", "Run the whole suite",
        "Write the notes"]
TIDY = ("context", {"action": "elide", "observations": 6})
BUILD: list[tuple[Any, ...]] = [
    ("Reading what this milestone asks for.",
     [("read_file", {"path": "docs/spec/{id}.md"}), ("read_file", {"path": "tests/test_{id}.py"})]),
    ("Looking at how the neighbours do it.",
     [("grep_text", {"query": "def (hold|release|confirm)", "path": "app"}),
      ("list_files", {"path": "app"})]),
    ("Writing the test first.", [("write_file", {"path": "app_tests/test_{id}_rules.py"})]),
    ("It fails for the right reason. Building it now.",
     [("bash", {"command": "pytest -q app_tests/test_{id}_rules.py"}, 1)]),
    ("", [("edit_file", {"path": "app/{id}.py"}), ("edit_file", {"path": "app/routes.py"})]),
    ("Two tests still fail: the hold is not released on time.",
     [("bash", {"command": "pytest -q tests/test_{id}.py"}, 1)], TIDY),
    ("The clock was read twice. Reading it once per request.",
     [("edit_file", {"path": "app/{id}.py"})]),
    ("Everything passes. Running the whole suite to be sure.",
     [("bash", {"command": "pytest -q"}, 0)]),
    ("Leaving a note for whoever builds next.", [("edit_file", {"path": "docs/NOTES.md"})]),
]
LOOP = [
    ("Trying the same command again.", [("bash", {"command": "pytest -q tests/test_{id}.py"}, 1)]),
    ("And once more.", [("bash", {"command": "pytest -q tests/test_{id}.py"}, 1)],
     ("stuck", {"kind": "reminder", "tool": "bash"})),
]
FIX = [
    ("Reading what was sent back.", [("read_file", {"path": "app/{id}.py"})]),
    ("One transaction around the check and the write.", [("edit_file", {"path": "app/{id}.py"})]),
    ("The suite passes with the fix.", [("bash", {"command": "pytest -q"}, 0)]),
]
REVIEW = [
    ("Reading the diff against the spec.",
     [("bash", {"command": "git diff --stat HEAD"}, 0), ("read_file", {"path": "app/{id}.py"})]),
    ("Checking the edge the tests do not cover.",
     [("read_file", {"path": "tests/test_{id}.py"}),
      ("grep_text", {"query": "timedelta|utcnow", "path": "app"})]),
    ("Trying it by hand.", [("bash", {"command": "python -m app.try_{id} --twice"}, 0)]),
]
FINDING = {"where": "app/{id}.py:41",
           "problem": "Two requests in the same second can both take the last seat: the check "
                      "and the write are not in one transaction.",
           "evidence": "Ran the try script twice at once."}
NOTES = [
    "The page title is written twice; a later change could update one and not the other.",
    "Two airports share a code in the sample data, so the cheapest flight can be the wrong city.",
    "The ten-minute limit is written in two places; a later change could miss one of them.",
    "A refund has no test yet. It is outside this milestone, so it is left for you.",
    "The date picker is tight at 320 pixels wide; it passes the audit, with two pixels to spare.",
]
# the whole road this build is one plan of: what came before it, and what is still to come
ROAD = """title = "Paper planes"
goal = "A booking site for paper-plane flights, from the first sketch to the first real booking"
due = {end}

[[phase]]
title = "Ground work"
steps = [{{title = "Pick the stack", done = true}}, {{title = "Sketch the pages", done = true}}]

[[phase]]
title = "Booking"
plans = [{{file = "plan.toml", title = "Seats, holds and bookings"}},
         {{title = "Payments and refunds", milestones = 3}}]

[[phase]]
title = "Launch"
due = {end}
steps = [{{title = "A friend books a flight", due = {soon}}},
         {{title = "The first real booking", due = {end}}}]
"""
# what happens to which milestone, by its place in the plan
FAILS_CHECK, SENT_BACK, LOOPS, NAPS, CHECKPOINT = {1}, {2}, {3}, {4}, {4}


class Demo:
    def __init__(self, root: Path, pause: float = 1.0):
        self.root, self.pause = root, pause
        self.dir = root / "paper-planes-demo0001"
        self.rng = random.Random(7)
        self.stop = threading.Event()
        self.state: dict[str, Any] = {}
        self.waiting: dict[str, Any] | None = None
        self.threads: list[threading.Thread] = []
        self.resting = False  # a real run ends at a checkpoint; so does its heartbeat

    def _save(self) -> None:
        tmp = self.dir / "state.json.tmp"
        tmp.write_text(json.dumps(self.state, indent=1))
        tmp.replace(self.dir / "state.json")
        self.pulse()

    def pulse(self) -> None:
        """What a real run writes every two seconds while it lives."""
        if self.resting:
            return
        tmp = self.dir / (ALIVE + ".tmp")
        with contextlib.suppress(OSError):  # the folder is taken away when the page is closed
            tmp.write_text(json.dumps({"pid": os.getpid(), "t": time.time(),
                                       "waiting": self.waiting}))
            tmp.replace(self.dir / ALIVE)

    def _wait(self, low: float, high: float) -> None:
        self.stop.wait(self.pause * self.rng.uniform(low, high))

    def _run(self, run_dir: Path, who: tuple[str, str], script: list[tuple[Any, ...]], mid: str,
             live: bool) -> dict[str, Any]:
        """Write one agent run, slowly when `live`, and return its record for the state file."""
        (run_dir / "events").mkdir(parents=True, exist_ok=True)
        t, cost, prompt = 0.0, 0.0, 9000
        plan = [{"content": p, "status": "pending", "activeForm": p} for p in PLAN]

        def event(**e: Any) -> None:
            with open(run_dir / "events.jsonl", "a") as fh:
                fh.write(json.dumps({"t": round(t, 2), **e}) + "\n")

        event(type="run_start", model=who[0], provider=who[1], config=CONFIG, tools=TOOLS)
        steps = [("Laying out a plan.", [("update_plan", {"plan": plan})]), *script]
        for turn, (text, tools, *after) in enumerate(steps, 1):
            if self.stop.is_set():
                break
            if live:
                self._wait(2.0, 4.0)
            t += self.rng.uniform(4, 30)
            step = min(len(plan) - 1, (turn - 1) * len(plan) // len(steps))
            for i, p in enumerate(plan):
                p["status"] = "completed" if i < step else "in_progress" if i == step else "pending"
            calls = [(c[0], {k: v.format(id=mid) if isinstance(v, str) else v
                             for k, v in c[1].items()}, c[2] if len(c) > 2 else None)
                     for c in tools]
            if turn > 1 and turn % 3 == 0:
                calls.insert(0, ("update_plan", {"plan": [dict(p) for p in plan]}, None))
            prompt += self.rng.randint(4000, 14000)
            price = round(self.rng.uniform(0.02, 0.19), 4)
            cost += price
            (run_dir / "events" / f"{turn}.json").write_text(json.dumps({
                "id": turn, "kind": "assistant", "turn": turn, "text": text,
                "tool_calls": [{"name": name, "arguments": args} for name, args, _ in calls]}))
            event(type="model_call", turn=turn, prompt_tokens=prompt, cost_usd=price,
                  stop_reason="tool_use", text=text, tool_calls=[name for name, _, _ in calls])
            for name, _, code in calls:
                took = self.rng.uniform(1.5, 6) if name == "bash" else self.rng.uniform(0.01, 0.2)
                if live:
                    self._wait(1.0, 3.2 if name == "bash" else 1.4)
                t += took
                event(type="tool_result", turn=turn, name=name, is_error=False,
                      seconds=round(took, 3), **({} if code is None else {"exit_code": code}))
            for kind, fields in after:
                if kind == "context":
                    prompt = int(prompt * 0.62)
                event(type=kind, **fields)
        event(type="run_end", stop_reason="completed", turns=len(steps), cost_usd=round(cost, 4),
              error=None)
        (run_dir / "result.json").write_text(json.dumps({
            "final_text": "Done: the check passes and the notes are up to date.", "duration_s": t}))
        return {"run_dir": str(run_dir), "stop_reason": "completed", "turns": len(steps),
                "cost_usd": round(cost, 4), "time": datetime.now().isoformat(timespec="seconds")}

    def _agent(self, rec: dict[str, Any], stage: Path, name: str, who: tuple[str, str],
               script: list[tuple[Any, ...]], mid: str, live: bool) -> dict[str, Any]:
        attempt = "review" if name.startswith("review") else len(rec["attempts"]) + 1
        rec["running"] = {"attempt": attempt, "run_dir": str(stage / name)}
        self._save()
        out = self._run(stage / name, who, script, mid, live)
        self.state["spent_usd"] = round(self.state["spent_usd"] + out["cost_usd"], 4)
        return out

    def _stone(self, i: int, live: bool) -> None:
        mid = STONES[i][0]
        stage = self.dir / f"{i + 1:02d}-{mid}"
        shutil.rmtree(stage, ignore_errors=True)  # the story is told again from here
        rec = self.state["milestones"][mid] = {"status": "running", "attempts": [], "reviews": [],
                                               "base": "0" * 40}
        if live and i in NAPS:
            self._nap()
        scripts = [BUILD[:6] + LOOP + BUILD[6:] if i in LOOPS else BUILD]
        while scripts and not self.stop.is_set():
            n = len(rec["attempts"]) + 1
            out = self._agent(rec, stage, f"attempt-{n}", BUILDER, scripts.pop(0), mid, live)
            if self.stop.is_set():
                return
            if live:
                self._wait(3.5, 5.0)  # the done-check runs while the record still says running
            passed = not (i in FAILS_CHECK and n == 1)
            verdict = "check exit 0" if passed else "check exit 1"
            tail = "41 passed in 3.2s\n" if passed else "1 failed, 40 passed in 3.4s\n"
            (stage / f"attempt-{n}" / "check.txt").write_text(f"$ pytest -q\n{verdict}\n\n{tail}")
            rec["attempts"].append({**out, "passed": passed, "verdict": verdict})
            rec.pop("running", None)
            self._save()
            if not passed:
                scripts.append(FIX)
                continue
            r = len(rec["reviews"]) + 1
            out = self._agent(rec, stage, "review" if r == 1 else f"review-r{r}", REVIEWER,
                              REVIEW, mid, live)
            if self.stop.is_set():
                return
            sent = i in SENT_BACK and r == 1
            note = {"where": "app/{id}.py:12", "problem": NOTES[i], "evidence": "Read it."}
            found = {k: v.format(id=mid) for k, v in (FINDING if sent else note).items()}
            rec["reviews"].append({**out, "blocking": [found] if sent else [],
                                   "later": [] if sent else [found]})
            rec["review_findings"] = [found] if sent else None
            rec.pop("running", None)
            self._save()
            if sent:
                scripts.append(FIX)
        if live:
            self._wait(1.0, 1.5)
        rec.update(status="passed", commit=f"{self.rng.getrandbits(28):07x}", review_findings=None,
                   summary="Built, reviewed and saved.")
        self._save()

    def _nap(self) -> None:
        """A run that reached the usage limit sleeps, and says until when."""
        self.waiting = {"until": time.time() + 14 * self.pause, "why": "usage limit reached",
                        "wait": 1, "of": 3}
        self.pulse()
        self.stop.wait(14 * self.pause)
        self.waiting = None
        self.pulse()

    def build(self) -> None:
        """The finished part of the story, written at once."""
        self.dir.mkdir(parents=True, exist_ok=True)
        plan = self.dir / "plan.toml"
        plan.write_text('name = "paper-planes"\nprotect = ["tests/**"]\n' + "".join(
            f'\n[[milestone]]\nid = "{mid}"\ntitle = "{title}"\ntask = "{task}"\n'
            f'done = "pytest -q"\nretries = 1\n{"checkpoint = true" if i in CHECKPOINT else ""}\n'
            for i, (mid, title, task) in enumerate(STONES)))
        (self.dir / "roadmap.toml").write_text(ROAD.format(
            soon=time.strftime("%Y-%m-%d", time.localtime(time.time() + 9 * 86400)),
            end=time.strftime("%Y-%m-%d", time.localtime(time.time() + 40 * 86400))))
        self.state = {"plan": str(plan), "name": "paper-planes", "workspace": "~/code/paper-planes",
                      "spent_usd": 0.0, "cost_unknown": False, "dirty_from": None,
                      "milestones": {}, "branch": "project/paper-planes"}
        for i in range(2):
            self._stone(i, live=False)
        other = self.root / "tide-table-demo0002"
        (other / "01-reader").mkdir(parents=True, exist_ok=True)
        done = self._run(other / "01-reader" / "attempt-1", LOCAL, BUILD[:4], "reader", live=False)
        (other / "01-reader" / "attempt-1" / "check.txt").write_text(
            "$ pytest -q\ncheck exit 1\n\n1 failed in 0.4s\n")
        (other / "state.json").write_text(json.dumps({
            "plan": "", "name": "tide-table", "workspace": "~/code/tide-table",
            "spent_usd": done["cost_usd"],
            "branch": "project/tides",
            "milestones": {"reader": {
                "status": "failed", "stopped_because": "failed after 2 attempts",
                "attempts": [{**done, "passed": False, "verdict": "check exit 1"}],
                "last_words": "The test expects high tide at 06:12, but the table it reads from "
                              "says 06:21. I think the test has the digits swapped."}}}))

    def play(self) -> None:
        """The live part: the remaining milestones in turn, then the story starts again."""
        while not self.stop.is_set():
            for i in range(2, len(STONES)):
                self._stone(i, live=True)
                self._wait(3, 4)
            self.resting = True  # the last milestone is a checkpoint: the run ends and waits
            (self.dir / ALIVE).unlink(missing_ok=True)
            self._wait(10, 12)
            self.resting = False
            for mid, _, _ in STONES[2:]:
                self.state["milestones"].pop(mid, None)
            self._save()

    def _heart(self) -> None:
        while not self.stop.wait(2):
            self.pulse()

    def start(self) -> None:
        self.build()
        self.threads = [threading.Thread(target=f, daemon=True) for f in (self._heart, self.play)]
        for thread in self.threads:
            thread.start()

    def close(self) -> None:
        """Stop writing, and wait until nothing more will be written."""
        self.stop.set()
        for thread in self.threads:
            if thread.ident is not None:  # one that never started cannot be waited for
                thread.join(timeout=10)
