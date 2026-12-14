"""What the watch page shows, read from the folders `lintel project` writes. It writes nothing."""

from __future__ import annotations

import bisect
import contextlib
import datetime
import hashlib
import itertools
import json
import math
import os
import re
import stat
import threading
import time
import tomllib
from collections import OrderedDict
from pathlib import Path
from typing import Any

SAFE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*\Z")  # $ would let a last newline through
ALIVE = "alive.json"  # the file a run in progress keeps fresh (see Project._beating)
ANSWER = "answer-{}.json"  # an answer to the build's question (see Project.ask_person)
QID = re.compile(r"^[0-9a-f]{8,32}\Z")
ASK_KINDS = ("approve", "checkpoint")
BEAT_STALE_S = 12  # a run that has not said so for this long is not working
LEGACY_STALE_S = 5 * 60  # a run by a harness that wrote no such file: judged by its log moving
BRIEF = 240
RECENT = 4  # how many of a working agent's latest turns ride along with the project view
MOMENTS = 40  # how many of a run's latest moments the page is given
KEEP = 24  # runs kept whole in memory; an ended run is otherwise remembered by a few numbers
HEAD = 4096  # the first bytes of a log, kept to notice that the file was started again
LAST = 256  # and the last bytes read, to notice one written over where it had been read
PER_READ = 16_000_000  # of a log, taken in at a time; the rest waits for the next look
ROUNDS = 4  # such reads per look
LINE = 4_000_000  # no line of a log is longer; one that is goes by unread
MAX_TURNS = 5000  # of one run, kept; the oldest go first
NAMES = 100_000  # of one folder, listed
MSG_FILES = 400  # of a run's message files, taken in at one look
MSG_BYTES = 32_000_000  # and of their bytes
GAP = 16  # message numbers missing in a row before the files are taken to end there
HOLES = 256  # message files that are there and could not be taken in, looked at again
GAPS = 1024  # stretches of message numbers passed over, where a late file is still taken
TICK_NS = 2_000_000_000  # a folder changed this lately may change again at the same time
AHEAD = 2000  # turns whose details came before their line in the log, held until it does
LIGHTS = 200  # runs read for a line in a list that have not ended yet
MAX_TEXT = 4_000_000  # of one message file or plan; a longer one is not shown
MAX_STATE = 64_000_000
MAX_STONES = 400  # milestones of one build the page is told of
MAX_PASSES = 200  # of one milestone's attempts, and of its reviews: the latest
ROAD = "roadmap.toml"  # beside a plan: the phases and plans of a whole series, in order
MAX_ROAD = 1_000_000  # bytes of one road
MAX_PHASES = 40
ROAD_LEGS = 200  # plans of every road together, all phases
ROAD_BYTES = 16_000_000  # read for the roads in one look; the rest is read on later looks
TEMP = re.compile(r"^/(?:private/)?(?:tmp|var/folders)/")  # a build in a scratch folder
MAX_STEPS = 40  # things done by hand in one phase
DUE = re.compile(r"^\d{4}-\d{2}-\d{2}\Z", re.ASCII)
PLAN_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*\.(?:toml|json)\Z")
MAX_ROADS = 32  # roads on the first page: those with the newest builds
BUSY = ("running", "waiting", "yours", "failed", "stopped")  # where a road stands, if anywhere
UNCHECKED = "not checked yet"  # what the runner writes for an attempt until its check ends
SETTLE_S = 5  # a file that cannot be read yet may still be on its way for this long
TESTS = re.compile(
    r"(^|[\s/;&|(])(pytest|py\.test|tox|nox|jest|vitest|mocha|rspec|phpunit|ctest)\b"
    r"|\b(go|cargo|npm|pnpm|yarn|bun|dotnet|mix|gradle|mvn|make|just)\s+(run\s+)?test"
    r"|\bunittest\b")
PLACES = {"read_file": "shelf", "list_files": "shelf", "glob_files": "shelf", "grep_text": "shelf",
          "recall_event": "shelf", "edit_file": "desk", "write_file": "desk",
          "update_plan": "board", "web_fetch": "window", "web_search": "window"}
COSTED = ("model_call", "summary_call", "summary_failed", "model_call_failed")
_lock = threading.RLock()  # the tables below; a file is read under its run's own lock
_runs: OrderedDict[str, _Run] = OrderedDict()
_lights: OrderedDict[str, _Run] = OrderedDict()
_sums: dict[str, tuple[tuple[int, int, int], dict[str, Any]]] = {}


def root() -> Path:
    home = Path(os.environ.get("XDG_STATE_HOME", "~/.local/state")).expanduser()
    return home / "lintel" / "projects"


def _fd(path: Path, top: Path, folder: bool = False) -> int | None:
    """Open a plain file (or a folder) under `top`, following no link below `top`; else None."""
    try:
        names = path.relative_to(top).parts
        if any(n in ("", ".", "..") for n in names):
            return None
        at = os.open(top, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    except (OSError, ValueError):
        return None
    try:
        for i, name in enumerate(names):
            kind = os.O_DIRECTORY if folder or i < len(names) - 1 else 0
            step = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK | kind,
                           dir_fd=at)  # never waits: a pipe may sit where a file should be
            os.close(at)
            at = step
        if folder or stat.S_ISREG(os.fstat(at).st_mode):
            return at
    except OSError:
        pass
    os.close(at)
    return None


def _stat(path: Path, top: Path, folder: bool = False) -> os.stat_result | None:
    fd = _fd(path, top, folder)
    if fd is None:
        return None
    try:
        return os.fstat(fd)
    except OSError:
        return None
    finally:
        os.close(fd)


def _names(path: Path, top: Path) -> list[str]:
    """What a folder under `top` holds, by name."""
    fd = _fd(path, top, folder=True)
    if fd is None:
        return []
    try:
        with os.scandir(fd) as found:
            return [e.name for e in itertools.islice(found, NAMES)]
    except OSError:
        return []
    finally:
        os.close(fd)


def _text(path: Path, top: Path, tail: int = MAX_TEXT) -> str | None:
    fd = _fd(path, top)
    if fd is None:
        return None
    with os.fdopen(fd, "rb") as fh:
        try:
            fh.seek(max(0, os.fstat(fd).st_size - tail))
            return fh.read(tail).decode("utf-8", errors="replace")
        except OSError:
            return None


def _loads(text: str | bytes) -> Any:
    """JSON as a file holds it, or nothing when it is not JSON."""
    try:
        return json.loads(text)
    except (ValueError, RecursionError):
        return None


def _json(path: Path, top: Path, tail: int = MAX_TEXT) -> Any:
    text = _text(path, top, tail)
    return None if text is None else _loads(text)


def _n(value: Any) -> float | int | None:
    """A number a file gave, or nothing: the page does sums with it, and cannot read NaN."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if isinstance(value, int):  # one too large to be a float is not asked whether it is finite
        return value if abs(value) < 10**15 else None
    return value if math.isfinite(value) and abs(value) < 1e15 else None


def _i(value: Any) -> int:
    return int(_n(value) or 0)


def _s(value: Any, limit: int = 300) -> str:
    """Words a file gave, or none: a list or a table is not words."""
    return value[:limit] if isinstance(value, str) else ""


def _dicts(value: Any) -> list[dict[str, Any]]:
    return [x for x in value if isinstance(x, dict)] if isinstance(value, list) else []


def vendor(model: str, provider: str) -> dict[str, str]:
    """Who makes the model and how it is reached, in words for a label."""
    m, p = (model or "").lower(), provider or ""
    known = (("Claude", r"claude"), ("OpenAI", r"^(gpt|o\d|chatgpt)|codex"), ("Gemini", r"gemini"),
             ("Mistral", r"mistral|codestral"), ("Llama", r"llama"), ("Nemotron", r"nemotron"))
    maker = next((name for name, rx in known if re.search(rx, m.split("/")[-1])),
                 (model or "model").split("/")[-1].split("-")[0].capitalize())
    if p.startswith("ClaudeCodeProvider"):
        via = "Claude Code, subscription"
    elif p.startswith("AnthropicProvider"):
        via = "Anthropic API"
    elif p.startswith("OpenAIProvider"):
        via = ("OpenRouter" if "openrouter" in p.lower()
               else "local server" if re.search(r"localhost|127\.0\.0\.1|\[::1\]", p)
               else "OpenAI-compatible API")
    elif p.startswith("ScriptedProvider"):
        via = "scripted"
    else:
        via = p.split("(")[0]
    return {"maker": maker, "via": via}


def brief(name: str, args: Any) -> str:
    """One line saying what a tool call is doing."""
    if not isinstance(args, dict):
        return ""
    if name == "update_plan":
        return f"{len(_dicts(args.get('plan')))} steps"
    if name == "bash":
        text = str(args.get("command", ""))
    elif name == "grep_text":
        text = f"{args.get('query', '')}  in {args.get('path', '.')}"
    else:
        text = next((str(args[k]) for k in ("path", "pattern", "url", "event_id", "id")
                     if args.get(k)),
                    next((str(v) for v in args.values() if isinstance(v, str)), ""))
    text = " ".join(text.split())
    return text if len(text) <= BRIEF else text[: BRIEF - 1] + "…"


def place(name: str, args: Any = None) -> str:
    """Where in the workshop a tool call happens: the page walks the agent there."""
    if name == "bash":
        command = str(args.get("command", "")) if isinstance(args, dict) else ""
        return "bench" if TESTS.search(command) else "terminal"
    return PLACES.get(name, "desk")


class _Tail:
    """A file that only grows, read a little further each time; it notices a fresh start."""

    def __init__(self, path: Path, top: Path):
        self.path, self.top = path, top
        self.offset, self.ident, self.stamp, self.head, self.last = 0, None, (0, 0), b"", b""
        self.skip = self.more = False  # inside a line too long to keep; more waits to be read

    def read(self) -> tuple[bool, list[bytes]]:
        """Whether the file was started again, and whole lines added since (some, if many)."""
        fd = _fd(self.path, self.top)
        if fd is None:
            return False, []
        with os.fdopen(fd, "rb") as fh:
            try:
                st = os.fstat(fd)
                ident, stamp = (st.st_dev, st.st_ino), (st.st_size, st.st_mtime_ns)
                head = fh.read(HEAD)
                fh.seek(self.offset - len(self.last))
                again = self.ident is not None and (
                    ident != self.ident or st.st_size < self.offset
                    or head[: len(self.head)] != self.head
                    or fh.read(len(self.last)) != self.last
                    or (stamp[0] == self.stamp[0] and stamp != self.stamp))  # written over
                if again:
                    self.offset, self.head, self.last, self.skip = 0, b"", b"", False
                self.ident, self.stamp = ident, stamp
                if len(head) > len(self.head):
                    self.head = head
                fh.seek(self.offset)
                chunk = fh.read(PER_READ)
            except OSError:
                return False, []
        self.more = len(chunk) == PER_READ
        whole = chunk.rfind(b"\n") + 1  # a line still being written waits for the next read
        if not whole:
            if len(chunk) >= LINE:  # no line is this long: let it go by
                self.offset, self.skip, self.last = self.offset + len(chunk), True, chunk[-LAST:]
            return again, []
        lines = chunk[:whole].splitlines()
        if self.skip:  # the end of the line that was let go by
            lines, self.skip = lines[1:], False
        self.offset += whole
        self.last = chunk[max(0, whole - LAST):whole]
        return again, [x for x in lines if len(x) <= LINE]


class _Run:
    """One agent run, read a little further each time it is asked for."""

    def __init__(self, path: Path, top: Path, light: bool = False):
        self.path, self.top = path, top
        self.light = light  # only the log: enough for a run's line in a list
        self.gen = 0  # how many times the folder's log was started again
        self.rev = time.time_ns() // 1000  # goes up as details change a turn; never seen before
        self.lock = threading.RLock()  # one reader at a time; never held while taking _lock
        self._clear()

    def _clear(self) -> None:
        self.events = _Tail(self.path / "events.jsonl", self.top)
        self.whole = _Tail(self.path / "turns.jsonl", self.top)
        self.msg_at, self.listed = 1, 0  # the next message file to take in; the folder as listed
        self.holes: dict[int, Any] = {}  # message files asked again: (as it was, turn awaited)
        self.gaps: list[tuple[int, int]] = []  # numbers passed over with no file, first to last
        self.more = False  # the last look left details unread: the run is not all told yet
        self.ahead: dict[int, dict[str, Any]] = {}  # details of turns the log has not reached
        self.late: list[bytes] = []  # whole turns read and not taken in: too far ahead of the log
        self.start: dict[str, Any] = {}
        self.end: dict[str, Any] | None = None
        self.turns: dict[int, dict[str, Any]] = {}
        self.plan: list[dict[str, str]] = []
        self.plan_turn = 0
        self.cost, self.t, self.prompt, self.errors, self.tools = 0.0, 0.0, 0, 0, 0
        self.unpriced = False  # a model call that carried no cost: the sum is then a lower bound
        self.moments: list[dict[str, Any]] = []
        self.moment_count = 0
        self.active_calls: dict[str, dict[str, Any]] = {}
        self.precise_activity = False
        self.seen_events: set[str] = set()

    def read(self) -> None:
        for _ in range(ROUNDS):
            again, lines = self.events.read()
            if again:  # the folder holds another run now: forget the old one
                tail, gen = self.events, self.gen
                self._clear()
                self.events, self.gen = tail, gen + 1
            for line in lines:
                event = _loads(line)
                if isinstance(event, dict):
                    self._event(event)
            if not self.events.more:
                break
        if not self.light:
            self._details()  # every time: a file that was late, or copied in, still counts

    def _details(self) -> None:
        """What each tool was given: from message files (T2, T4), else from the whole turns."""
        if _stat(self.path / "events", self.top, folder=True) is not None:
            return self._messages()
        for _ in range(ROUNDS):
            self.late = self._take(self.late)
            if self.late:
                break  # far ahead of the log: the rest waits, unread, until the log catches up
            again, lines = self.whole.read()
            if again:  # written anew: every turn in it is told again
                self.plan, self.plan_turn = [], 0
                self.ahead.clear()
            self.late = self._take(lines)
            if self.late or not self.whole.more:
                break
        self.more = self.whole.more and not self.late  # what waits for the log is not unread

    def _take(self, lines: list[bytes]) -> list[bytes]:
        """Take in whole turns until too many wait for the log; gives back the lines not taken."""
        for i, line in enumerate(lines):
            if len(self.ahead) >= AHEAD:
                return lines[i:]
            turn = _loads(line)
            if isinstance(turn, dict):
                self._whole_turn(turn)
        return []

    def _turn(self, n: Any) -> dict[str, Any]:
        n = _i(n)
        turn = self.turns.setdefault(n, {"turn": n, "calls": [], "known": False})
        if len(self.turns) > MAX_TURNS * 1.1:  # a log with no end keeps only its latest turns
            for old in sorted(self.turns)[:len(self.turns) - MAX_TURNS]:
                del self.turns[old]
        return turn

    def _event(self, e: dict[str, Any]) -> None:
        identity = e.get("id")
        if isinstance(identity, str):
            if identity in self.seen_events:
                return
            self.seen_events.add(identity)
        kind = e.get("type")
        self.t = max(self.t, _n(e.get("t")) or 0.0)
        if kind in COSTED:
            self.cost += _n(e.get("cost_usd")) or 0.0
            if kind in ("model_call", "summary_call") and _n(e.get("cost_usd")) is None:
                self.unpriced = True
        if self.light and kind not in ("run_start", "run_end"):
            return  # a line in a list shows no turns
        if kind == "run_start":
            self.precise_activity = e.get("tool_events") is True
            cfg = e.get("config") if isinstance(e.get("config"), dict) else {}
            model, provider = _s(e.get("model")), _s(e.get("provider"))
            tools = e.get("tools") if isinstance(e.get("tools"), list) else []
            planning = cfg.get("planning")
            self.start = {
                "model": model, "provider": provider,
                "pricing": e.get("pricing") if isinstance(e.get("pricing"), dict) else {},
                "window": _n(cfg.get("context_window")), "tier": _s(cfg.get("tier"), 12),
                "planning": planning if isinstance(planning, bool) else None,
                "max_steps": _n(cfg.get("max_steps")),
                "tools": "bash only" if cfg.get("action_space") == "bash" else "full tools",
                "tool_names": [x[:40] for x in tools if isinstance(x, str)][:40],
                "approval": _s(cfg.get("approval"), 40), "soft": _n(cfg.get("soft_threshold")),
                "hard": _n(cfg.get("hard_threshold")), **vendor(model, provider),
            }
        elif kind == "model_call":
            turn = self._turn(e.get("turn"))
            calls = e.get("tool_calls") if isinstance(e.get("tool_calls"), list) else []
            names = [c[:80] if isinstance(c, str) else _s(c.get("name"), 80)
                     if isinstance(c, dict) else "" for c in calls[:200]]
            turn.update(t=_n(e.get("t")) or 0.0, text=_s(e.get("text"), 1200),
                        cost=_n(e.get("cost_usd")), stop=_s(e.get("stop_reason"), 40), known=True)
            if [c["name"] for c in turn["calls"]] != names:
                turn["calls"] = [{"name": n, "brief": "", "place": place(n)} for n in names]
            if self.ahead:  # its details were read first: they are its own now
                said = self.ahead.pop(turn["turn"], None)
                for old in [k for k in self.ahead if k < turn["turn"]]:
                    del self.ahead[old]
                if said:
                    self._said(turn, said)
            self.prompt = _i(e.get("prompt_tokens")) or self.prompt
        elif kind == "tool_start":
            self.precise_activity = True
            key = _s(e.get("call_id"))
            name = _s(e.get("name"))
            args = e.get("arguments")
            at, n = e.get("index"), _i(e.get("turn"))
            if not n:
                n = max(self.turns, default=0)
            turn = self.turns.get(n)
            calls = turn["calls"] if turn else []
            if type(at) is not int:
                at = next((i for i, c in enumerate(calls) if c["name"] == name
                           and "started" not in c and "seconds" not in c), -1)
            detail, station = brief(name, args), place(name, args)
            if turn and 0 <= at < len(calls) and calls[at]["name"] == name:
                call = calls[at]
                if not detail:
                    detail, station = call["brief"], call["place"]
                call.update(started=True, brief=detail, place=station)
                self.rev += 1
                turn["rev"] = self.rev
            self.active_calls[key] = {"state": "tool", "what": name, "brief": detail,
                                      "place": station, "call_id": key, "turn": n, "index": at}
        elif kind == "tool_result":
            start = self.active_calls.pop(_s(e.get("call_id")), None) or {}
            self.tools += 1
            self.errors += bool(e.get("is_error"))
            turn = self._turn(e.get("turn", start.get("turn")))
            calls = turn["calls"]
            at = e.get("index", start.get("index"))
            exact = (type(at) is int and 0 <= at < len(calls)
                     and calls[at]["name"] == e.get("name") and "seconds" not in calls[at])
            for call in [calls[at]] if exact else calls:
                if call["name"] == e.get("name") and "seconds" not in call:
                    self.rev += 1
                    turn["rev"] = self.rev
                    call.update(seconds=_n(e.get("seconds")) or 0.0, error=bool(e.get("is_error")))
                    if _n(e.get("exit_code")) is not None:
                        call["exit"] = _i(e.get("exit_code"))
                    if e.get("timed_out"):
                        call["timed_out"] = True
                    if e.get("permission_denied"):
                        call["denied"] = True
                    break
        elif kind == "context":
            if e.get("action") == "overflow":
                self._moment(e, "overflow", "Its memory was full; older work was folded away.")
            elif e.get("action") not in (None, "after_turn"):
                n = _i(e.get("observations"))
                self._moment(e, "tidy", f"Tidied its memory: {n} old results folded away."
                             if n else "Tidied its memory.")
        elif kind == "summary_call":
            self._moment(e, "summary", "Wrote itself a summary of the work so far.")
        elif kind == "summary_failed":
            self._moment(e, "trouble", "Could not write its summary; carrying on.")
        elif kind == "stuck":
            self._moment(e, "stuck", f"Going in circles with {_s(e.get('tool'), 40) or 'a tool'}; "
                         "the harness told it to try something else.")
        elif kind == "limit":
            self._moment(e, "limit", _s(e.get("detail")) or _s(e.get("reason")) or "A limit.")
        elif kind == "model_call_failed":
            self._moment(e, "trouble", "The model did not answer; asking again.")
        elif kind == "internal_error":
            self._moment(e, "trouble", _s(e.get("error")) or "Something broke in the harness.")
        elif kind == "run_end":
            self.active_calls.clear()
            cost = _n(e.get("cost_usd"))
            self.end = {"stop_reason": _s(e.get("stop_reason"), 40), "turns": _n(e.get("turns")),
                        "cost": cost, "error": _s(e.get("error"), 400) or None}
            if cost is not None:  # the run's own total is the one to show
                self.cost = float(cost)
            self.unpriced = cost is None

    def _moment(self, e: dict[str, Any], kind: str, text: str) -> None:
        """Something that happened to the agent, apart from its tool calls."""
        self.moment_count += 1
        self.moments.append({"seq": self.moment_count, "t": _n(e.get("t")) or 0.0, "kind": kind,
                             "text": text[:300]})
        del self.moments[:-MOMENTS]

    def _given(self, calls: Any, n: int) -> list[tuple[Any, ...] | None]:
        """What a turn's calls were given, as (name, brief, place, plan); also the latest plan."""
        out: list[tuple[Any, ...] | None] = []
        for c in (calls if isinstance(calls, list) else [])[:200]:
            if not isinstance(c, dict):
                out.append(None)
                continue
            name, args = _s(c.get("name"), 80), c.get("arguments")
            wrote = None  # the plan this call wrote, for a page that shows the plan as it stood
            if (name == "update_plan" and isinstance(args, dict)
                    and isinstance(args.get("plan"), list)):
                wrote = [{"content": _s(s.get("content")), "status": _s(s.get("status"), 20),
                          "active": _s(s.get("activeForm"), 200)}
                         for s in _dicts(args["plan"])][:60]
                if n >= self.plan_turn:  # kept though its turn may not be
                    self.plan_turn, self.plan = n, wrote
            out.append((name, brief(name, args), place(name, args), wrote))
        return out

    def _said(self, turn: dict[str, Any], said: dict[str, Any]) -> None:
        """Give a turn the log knows of what its details said: the log's line names calls only."""
        def told() -> tuple[Any, ...]:
            return (turn.get("text"), [(c["name"], c["brief"], c["place"], "plan" in c)
                                       for c in turn["calls"]])

        was = told()
        if not turn["calls"]:
            turn["calls"] = [{"name": g[0], "brief": g[1], "place": g[2]}
                             for g in said["given"] if g]
        for i, g in enumerate(said["given"]):
            if g and i < len(turn["calls"]) and turn["calls"][i]["name"] == g[0]:
                if not turn["calls"][i].get("started") or not turn["calls"][i]["brief"]:
                    turn["calls"][i].update(brief=g[1], place=g[2])
                if g[3] is not None:
                    turn["calls"][i]["plan"] = g[3]
        if not turn.get("text"):
            turn["text"] = said.get("text", "")
        if was != told():
            self.rev += 1  # a page that holds this turn already is sent it again
            turn["rev"] = self.rev

    def _whole_turn(self, rec: dict[str, Any]) -> None:
        """A finished turn as the harness keeps it, in every context tier."""
        n = _i(rec.get("turn"))
        said = {"given": self._given(rec.get("tool_calls"), n), "text": _s(rec.get("text"), 1200)}
        if n in self.turns:
            self._said(self.turns[n], said)
        elif n > max(self.turns, default=0):  # never a turn of its own: the log decides those
            self.ahead[n] = said

    def _message(self, at: int, n: int) -> tuple[str, int, Any]:
        """Take in message file `n` of the folder open at `at`: took, wait, ahead or none."""
        try:
            fd = os.open(f"{n}.json", os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC,
                         dir_fd=at)
        except OSError:
            return "none", 0, None
        try:
            st = os.fstat(fd)
            sig, was = (st.st_size, st.st_mtime_ns), self.holes.get(n)
            if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_TEXT:
                return "wait", 0, (sig, None)
            if was and was[0] == sig and (was[1] is None or was[1] > max(self.turns, default=0)):
                return "wait", 0, was  # as it was when it could not be taken in: not read again
            raw = os.read(fd, MAX_TEXT)
        except OSError:
            return "none", 0, None
        finally:
            os.close(fd)
        msg = _loads(raw)
        if not isinstance(msg, dict):
            return "wait", len(raw), (sig, None)  # half written, or no message: asked again
        if msg.get("kind") == "assistant":
            turn = _i(msg.get("turn"))
            if turn > max(self.turns, default=0):
                return "ahead", len(raw), (sig, turn)  # the log has not reached its turn yet
            given = self._given(msg.get("tool_calls"), turn)
            if self.turns.get(turn, {}).get("known"):
                self._said(self.turns[turn], {"given": given})
        return "took", len(raw), sig

    def _gap_of(self, n: int) -> int | None:
        """Which stretch of numbers passed over holds `n`."""
        i = bisect.bisect_right(self.gaps, (n, math.inf)) - 1
        return i if i >= 0 and n <= self.gaps[i][1] else None

    def _fill(self, n: int) -> None:
        """Number `n` is no longer one that was passed over."""
        i = self._gap_of(n)
        if i is not None:
            lo, hi = self.gaps[i]
            self.gaps[i:i + 1] = [g for g in ((lo, n - 1), (n + 1, hi)) if g[0] <= g[1]]

    def _messages(self) -> None:
        """A working turn's tool arguments, from the numbered message files of tiers T2 and T4."""
        at = _fd(self.path / "events", self.top, folder=True)
        if at is None:
            self.more = False
            return
        behind, more = self.events.more, False
        files = size = miss = 0  # one look reads so many files and bytes, whatever they are for
        try:
            for n in list(self.holes):  # asked again within half of that, the longest wait first
                if files >= MSG_FILES // 2 or size >= MSG_BYTES // 2:
                    more = True
                    break
                state, took, why = self._message(at, n)
                files, size = files + bool(took), size + took
                del self.holes[n]
                if state == "none":
                    bisect.insort(self.gaps, (n, n))  # gone again: it may yet come back
                elif state != "took":
                    self.holes[n] = why  # after the others: the next look begins with them
            n = first_miss = self.msg_at
            while files < MSG_FILES and size < MSG_BYTES and miss <= GAP:
                state, took, why = self._message(at, n)
                if state == "none":
                    first_miss = n if not miss else first_miss
                    miss += 1
                else:
                    if miss:
                        self.gaps.append((first_miss, n - 1))  # missing before one that is there
                    miss = 0
                    if state == "ahead" and behind:
                        break  # the log is being caught up with: this one waits where it is
                    files, size = files + 1, size + took
                    if state != "took":
                        self.holes[n] = why  # as it is now, and the turn it waits for
                n += 1
            self.msg_at = first_miss if miss else n
            more = more or miss <= GAP  # stopped short of the end: the next look goes on
            stamp = os.fstat(at).st_mtime_ns
            if miss > GAP and stamp != self.listed:  # at the end and a name is new: listed, once
                self.listed = stamp if time.time_ns() - stamp > TICK_NS else 0
                found = sorted(int(d) for name in self._listed(at) if name.endswith(".json")
                               and (d := name[:-5]).isascii() and d.isdigit() and len(d) < 12)
                for n in [x for x in found if x < self.msg_at and self._gap_of(x) is not None]:
                    if files >= MSG_FILES or size >= MSG_BYTES:
                        more, self.listed = True, 0  # the rest of the late ones at the next look
                        break
                    state, took, why = self._message(at, n)
                    if state == "none":
                        continue
                    files, size = files + 1, size + took
                    self._fill(n)
                    if state != "took":
                        self.holes[n] = why
                later = next((x for x in found if x >= self.msg_at), None)
                if later is not None:  # the numbers jump: what lies between may still come
                    if later > self.msg_at:
                        self.gaps.append((self.msg_at, later - 1))
                    self.msg_at, more = later, True
            while len(self.holes) > HOLES:
                del self.holes[min(self.holes)]
            del self.gaps[:-GAPS]
            self.more = more
        finally:
            os.close(at)

    @staticmethod
    def _listed(at: int) -> list[str]:
        try:
            with os.scandir(at) as found:
                return [e.name for e in itertools.islice(found, NAMES)]
        except OSError:
            return []

    def summary(self) -> dict[str, Any]:
        return {"seconds": round(self.t, 1), "cost": round(self.cost, 4),
                "ended": self.end is not None,
                **{k: self.start.get(k, "") for k in ("model", "maker", "via")}}

    def view(self, after: int = 0, rev: int | None = None) -> dict[str, Any]:
        """What the page is told: the turns from `after` on, and those changed since `rev`."""
        shown = [k for k in sorted(self.turns) if self.turns[k]["known"]]
        last = self.turns[shown[-1]] if shown else None
        if self.end:
            doing = {"state": "done", "what": self.end["stop_reason"] or "finished"}
        elif self.active_calls:
            doing = next(iter(self.active_calls.values()))
        elif not self.precise_activity and last and any("seconds" not in c for c in last["calls"]):
            call = next(c for c in last["calls"] if "seconds" not in c)
            doing = {"state": "tool", "what": call["name"], "brief": call["brief"],
                     "place": call["place"]}
        else:
            doing = {"state": "thinking", "what": "waiting for the model"}
        active = next((s for s in self.plan if s["status"] == "in_progress"), None)
        places: dict[str, int] = {}
        for k in shown:
            for c in self.turns[k]["calls"]:
                if not self.precise_activity or c.get("started") or "seconds" in c:
                    places[c["place"]] = places.get(c["place"], 0) + 1
        return {
            "start": dict(self.start), "end": dict(self.end) if self.end else None,
            "plan": list(self.plan), "doing": doing,
            "active_calls": list(self.active_calls.values()), "tool_events": self.precise_activity,
            "step": (active or {}).get("active") or (active or {}).get("content") or "",
            "totals": {"cost": None if self.unpriced else round(self.cost, 4),
                       "cost_known": round(self.cost, 4), "cost_unknown": self.unpriced,
                       "seconds": round(self.t, 1),
                       "turns": len(shown), "tools": self.tools, "errors": self.errors,
                       "prompt_tokens": self.prompt, "window": self.start.get("window"),
                       "places": places},
            "turns": [{**self.turns[k], "precise": self.precise_activity,
                       "calls": [dict(c) for c in self.turns[k]["calls"]]}
                      for k in shown
                      if k >= after or (rev is not None and self.turns[k].get("rev", 0) > rev)],
            "last_turn": shown[-1] if shown else 0,
            "moments": list(self.moments), "gen": self.gen, "rev": self.rev,
        }


def _run(path: Path, top: Path) -> _Run:
    """The run at `path`, read up to now. Use what it holds under its own lock."""
    key = str(path)
    with _lock:
        got = _runs.get(key)
        if got is None:
            got = _runs[key] = _Run(path, top)
            while len(_runs) > KEEP:
                _runs.popitem(last=False)
        _runs.move_to_end(key)
    with got.lock:  # a slow file holds up its own run, not every page
        got.read()
    return got


def _sum(path: Path, top: Path) -> dict[str, Any]:
    """A run's few numbers for a list. An ended run is read once, then only looked at."""
    key = str(path)
    st = _stat(path / "events.jsonl", top)
    if st is None:
        return {"seconds": 0.0, "cost": 0.0, "ended": False, "model": "", "maker": "", "via": ""}
    sig = (st.st_ino, st.st_size, st.st_mtime_ns)
    with _lock:
        if key in _sums and _sums[key][0] == sig:
            return _sums[key][1]
        run = _runs.get(key) or _lights.get(key)
        if run is None:  # kept until it ends, so a long log is read on, not from its start
            run = _lights[key] = _Run(path, top, light=True)
            while len(_lights) > LIGHTS:
                _lights.popitem(last=False)
        elif key in _lights:
            _lights.move_to_end(key)
    with run.lock:
        run.read()
        out = run.summary()
    if out["ended"] and not run.events.more:
        with _lock:
            if len(_sums) > 5000:
                _sums.clear()
            _sums[key] = (sig, out)
            _lights.pop(key, None)
    return out


def _beat(folder: Path) -> dict[str, Any] | None:
    """What a run in progress last said about itself, when it said it just now."""
    fd = _fd(folder / ALIVE, folder.parent)
    if fd is None:
        return None
    with os.fdopen(fd, "rb") as fh:
        try:
            if time.time() - os.fstat(fd).st_mtime > BEAT_STALE_S:
                return None
            said = _loads(fh.read(65536))
        except OSError:
            return None
    if not isinstance(said, dict):
        return None
    wrote = _n(said.get("t"))  # a copy of a build is a new file that still says the old time
    return said if wrote is None or abs(time.time() - wrote) <= BEAT_STALE_S else None


def _asking(beat: dict[str, Any] | None) -> dict[str, Any] | None:
    """The question a run in progress puts to the person, when it asks one."""
    q = beat.get("asking") if beat else None
    if not isinstance(q, dict) or not QID.match(str(q.get("id"))) or q.get("kind") not in ASK_KINDS:
        return None
    return {"id": q["id"], "kind": q["kind"], "text": _s(q.get("text"), 17000),
            "whole": q.get("whole") is not False}


def answer(base: Path, pid: str, qid: str, yes: bool) -> bool:
    """Leave the person's answer for the run, only while it asks exactly this question."""
    got = _state(base, pid)
    if got is None or not QID.match(qid or ""):
        return False
    folder = got[0]
    q = _asking(_beat(folder))
    if not q or q["id"] != qid or (yes and not q["whole"]):  # a yes only to what was seen whole
        return False
    at = _fd(folder, base, folder=True)  # the folder itself, reached through no link
    if at is None:
        return False
    tmp = f".answer.{os.getpid()}.{threading.get_ident()}.tmp"
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC,
                     0o600, dir_fd=at)
        with os.fdopen(fd, "wb") as fh:
            fh.write(json.dumps({"id": qid, "yes": bool(yes)}).encode())
        os.link(tmp, ANSWER.format(qid), src_dir_fd=at, dst_dir_fd=at,
                follow_symlinks=False)  # whole, and never over an answer given first
        return True
    except OSError:
        return False
    finally:
        with contextlib.suppress(OSError):
            os.unlink(tmp, dir_fd=at)
        os.close(at)


def _legacy_alive(state: dict[str, Any], folder: Path) -> bool:
    """A run by a harness that kept no such file: working while its log still moves."""
    if _stat(folder / ALIVE, folder.parent) is not None:
        return False
    newest = 0.0
    for rec in state["milestones"].values():
        running = rec.get("running") if isinstance(rec, dict) else None
        key = _key(_s(running.get("run_dir"), 4000)) if isinstance(running, dict) else None
        if key:
            st = _stat(folder / key["stage"] / key["name"] / "events.jsonl", folder.parent)
            newest = max(newest, st.st_mtime if st else 0.0)
    return bool(newest) and time.time() - newest < LEGACY_STALE_S


def _key(run_dir: str) -> dict[str, str] | None:
    """A run's address under its project: only the last two names of the recorded path."""
    parts = Path(run_dir).parts if run_dir else ()
    if len(parts) < 2 or not (SAFE.match(parts[-1]) and SAFE.match(parts[-2])):
        return None
    return {"stage": parts[-2], "name": parts[-1]}


def _plain(path: Path, most: int | None = None, home: int | None = None) -> str | None:
    """A plain file's words, never waited on and never through a link at its own name."""
    most = MAX_TEXT if most is None else most
    try:  # with `home`, a name in that open folder: a folder swapped meanwhile is not followed
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW | os.O_CLOEXEC, dir_fd=home)
    except (OSError, ValueError):  # a name with no bytes, or a nul in it, is not a file
        return None
    try:  # a folder can be opened and cannot be read: its kind is asked first
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > most:
            return None
        held = bytearray()  # one byte past the most it may be: one that grew is not shown
        while len(held) <= most and (chunk := os.read(fd, min(1 << 20, most + 1 - len(held)))):
            held += chunk
        return None if len(held) > most else held.decode("utf-8", errors="replace")
    except OSError:
        return None
    finally:
        os.close(fd)


_kept: OrderedDict[str, tuple[tuple[int, int, int], list[dict[str, Any]]]] = OrderedDict()


def _plan_kept(path: Path, home: int | None = None,
               budget: dict[str, int] | None = None) -> list[dict[str, Any]] | None:
    """A plan a road names, read again only when it changed: the list is asked for often.

    None when this look has read all it may; the plan is read on a later look."""
    try:
        st = os.stat(path.name if home is not None else path, dir_fd=home, follow_symlinks=False)
    except (OSError, ValueError):
        return []
    key = (st.st_dev, st.st_ino, st.st_mtime_ns, st.st_ctime_ns, st.st_size)
    with _lock:
        held = _kept.get(str(path))
        if held is not None and held[0] == key and time.time_ns() - st.st_mtime_ns > TICK_NS:
            _kept.move_to_end(str(path))
            return held[1]
    if budget is not None:  # one plan is read whatever its size, so every look reads on
        if budget["bytes"] <= 0:
            return None
        budget["bytes"] -= st.st_size
    stones = _plan_at(path, home)
    with _lock:
        _kept[str(path)] = (key, stones)
        while len(_kept) > ROAD_LEGS * 2:
            _kept.popitem(last=False)
    return stones


def _plan(state: dict[str, Any]) -> list[dict[str, Any]]:
    """The plan's milestones in order; parsed here so no task file a plan names is opened."""
    stones = _plan_at(Path(_s(state.get("plan"), 4000)))
    feedback = state.get("feedback")
    if stones and isinstance(feedback, list):
        base = stones[-1]
        for i, text in enumerate(feedback[:200], 1):
            stones.append({**base, "id": f"feedback-{i}", "title": f"Feedback pass {i}",
                           "task": _s(text, 2000), "task_file": ""})
    return stones


def _plan_at(path: Path, home: int | None = None) -> list[dict[str, Any]]:
    if path.suffix not in (".toml", ".json"):
        return []
    # the one path a state file gives that is opened, and plans a road names
    text = _plain(Path(path.name), None, home) if home is not None else _plain(path)
    if text is None:
        return []
    try:
        raw = _loads(text) if path.suffix == ".json" else tomllib.loads(text)
    except (ValueError, RecursionError):
        return []
    if not isinstance(raw, dict):
        return []
    stones = raw.get("milestone") or raw.get("milestones")
    out, protect = [], raw.get("protect") if isinstance(raw.get("protect"), list) else []
    for m in stones if isinstance(stones, list) else []:
        if not isinstance(m, dict) or not SAFE.match(_s(m.get("id"))):
            return []
        own = m.get("protect") if isinstance(m.get("protect"), list) else []
        retries = m.get("retries", 1)
        out.append({
            "id": m["id"], "title": _s(m.get("title")), "task": _s(m.get("task"), 2000),
            "task_file": Path(_s(m.get("task_file"), 4000)).name[:120],
            "done": _s(m.get("done"), 600),
            "checkpoint": bool(m.get("checkpoint", False)) or bool(m.get("preview")),
            "tries": (retries if type(retries) is int and 0 <= retries < 100 else 1) + 1,
            "protected": len(protect) + len(own),
            "review": bool(raw.get("review", True)) if m.get("review") is None
            else bool(m.get("review")),
            "removed": False,
        })
    return out[:MAX_STONES]


def _blank(mid: str, removed: bool = False) -> dict[str, Any]:
    return {"id": mid, "title": "", "task": "", "task_file": "", "done": "", "checkpoint": False,
            "tries": 0, "protected": 0, "review": True, "removed": removed}


def _gate(state: dict[str, Any]) -> str | None:
    """What the final gate found, or None for a build that never reached one."""
    gate = state.get("final")
    if not isinstance(gate, dict):
        return None
    passed = gate.get("passed")
    if passed is False and gate.get("no_space"):
        return "stopped"  # the disk filled up: the work was not judged
    return "passed" if passed is True else "failed" if passed is False else "checking"


def _summary(folder: Path, state: dict[str, Any]) -> dict[str, Any]:
    recs = {k: v for k, v in state["milestones"].items() if isinstance(v, dict)}
    planned = _plan(state)
    order = planned or [_blank(mid) for mid in recs]
    mine = [recs.get(m["id"]) or {} for m in order]  # one taken out of the plan is not counted
    beat = _beat(folder)
    waiting = beat.get("waiting") if beat and isinstance(beat.get("waiting"), dict) else None
    live = (beat is not None and not waiting) or (beat is None and _legacy_alive(state, folder))
    passed = sum(r.get("status") == "passed" for r in mine)
    gate = _gate(state)  # the whole, checked after the last milestone: passed, failed, checking
    yours = next((m["id"] for m, r in zip(order, mine, strict=True)
                  if r.get("status") == "passed" and m["checkpoint"] and not r.get("reviewed")),
                 None)
    status = ("running" if live else "waiting" if waiting
              else "failed" if gate == "failed"  # nothing is yours to approve while it fails
              else "yours" if yours
              else "done" if order and passed >= len(order) and gate in (None, "passed")
              else "failed" if gate == "failed" or any(r.get("status") == "failed" for r in mine)
              else "stopped" if any(mine)  # begun, not finished, and nobody is on it
              else "idle")
    st = _stat(folder / "state.json", folder.parent)
    updated = st.st_mtime if st else 0.0
    return {
        "id": folder.name, "name": _s(state.get("name")) or folder.name,
        "workspace": _s(state.get("workspace"), 600), "branch": _s(state.get("branch")),
        "spent": round(_n(state.get("spent_usd")) or 0.0, 2),
        "cost_unknown": bool(state.get("cost_unknown")),
        "milestones": len(order), "passed": passed, "status": status,
        "done_ids": [m["id"] for m, r in zip(order, mine, strict=True)
                     if r.get("status") == "passed"],
        "at_review": yours,
        "gate": gate,
        "running": next((m["id"] for m, r in zip(order, mine, strict=True) if r.get("running")),
                        None) if live else None,
        "waiting": {"until": _n(waiting.get("until")) or 0, "why": _s(waiting.get("why"), 200),
                    "wait": _i(waiting.get("wait")), "of": _i(waiting.get("of"))}
        if waiting else None,
        "asking": _asking(beat),
        "updated": updated,
    }


def _state(base: Path, pid: str) -> tuple[Path, dict[str, Any]] | None:
    """A project's folder and state, when the folder really is one inside `base`."""
    if not SAFE.match(pid or ""):
        return None
    folder = base / pid
    state = _json(folder / "state.json", base, MAX_STATE)
    if not isinstance(state, dict) or not isinstance(state.get("milestones"), dict):
        return None
    stones = state["milestones"]
    if len(stones) > MAX_STONES:  # a state file is not trusted to be a sensible size
        stones = state["milestones"] = dict(list(stones.items())[:MAX_STONES])
    for rec in stones.values():
        for key in ("attempts", "reviews"):
            if isinstance(rec, dict) and isinstance(rec.get(key), list):
                del rec[key][:-MAX_PASSES]
    return folder, state


def projects(base: Path) -> list[dict[str, Any]]:
    return listing(base)["projects"]


def listing(base: Path) -> dict[str, Any]:
    """Every build, and the roads their plans lie on."""
    names = [name for name in _names(base, base) if SAFE.match(name)]
    out = []
    plans: dict[str, dict[str, Any]] = {}
    for name in names:  # who is on a working build and where, for its line in the list
        got = _state(base, name)
        if got is None:
            continue
        p = _summary(*got)
        out.append(p)
        at = _where(got[1])
        if at is not None and _rank(p) > _rank(plans.get(str(at))):
            plans[str(at)] = p  # a plan built twice: the copy in a real folder, then the newest
        # from the same read of the state: what is spent and what is still going then agree
        agents = _project(base, got, place=False)["agents"] if p["status"] == "running" else None
        p["now"] = {k: agents[0][k] for k in ("role", "phase", "index", "doing", "title")} | {
            "maker": agents[0]["start"].get("maker", "")} if agents else None
        # what the runs still going have cost so far: the state file counts a run only when it ends
        p["going"] = round(sum(_n(a["totals"].get("cost_known")) or 0.0 for a in agents or []
                               if not a["counted"]), 2)
        p["cost_unknown"] = p["cost_unknown"] or any(
            a["totals"].get("cost_unknown") for a in agents or [] if not a["counted"])
    near: dict[str, dict[str, dict[str, Any]]] = {}
    for k, p in plans.items():
        near.setdefault(str(Path(k).parent), {})[k] = p
    budget = {"legs": ROAD_LEGS, "bytes": ROAD_BYTES}
    near = {f: b for f, b in near.items() if _has_road(Path(f))}  # before the cap: only roads count
    newest = sorted(near, key=lambda f: -max(p["updated"] for p in near[f].values()))[:MAX_ROADS]
    roads = [r for f in sorted(newest) if (r := _road(Path(f), near[f], budget)) is not None]
    for p in out:
        p.pop("done_ids", None)  # for the road's own dialogs only
        p.pop("at_review", None)
        p.pop("gate", None)
    return {"projects": sorted(out, key=lambda p: (p["status"] not in ("running", "waiting"),
                                                   -p["updated"])), "roads": roads}


def _has_road(folder: Path) -> bool:
    try:
        return stat.S_ISREG(os.stat(folder / ROAD, follow_symlinks=False).st_mode)
    except (OSError, ValueError):
        return False


def _rank(p: dict[str, Any] | None) -> tuple[bool, bool, float]:
    if p is None:
        return False, False, -1.0
    return not TEMP.match(p["workspace"]), p["status"] == "running", p["updated"]


def _where(state: dict[str, Any]) -> Path | None:
    """Where a build's plan file is, said one way, or None for a plan with no whole path."""
    raw = _s(state.get("plan"), 4000)
    try:
        raw.encode()
    except UnicodeEncodeError:  # half a character: no file has that name
        return None
    return Path(os.path.normpath(raw)) if raw.startswith("/") and "\0" not in raw else None


def _due(value: Any) -> str:
    """A day as YYYY-MM-DD, or nothing for one that is not a real day."""
    text = value.isoformat()[:10] if hasattr(value, "isoformat") else _s(value, 40)
    try:
        return text if DUE.match(text) and datetime.date.fromisoformat(text) else ""
    except ValueError:
        return ""


def _file_of(item: Any) -> tuple[str, bool]:
    """The plan file a road's item names, and whether it is one in the road's own folder."""
    file = _s(item.get("file"), 4000) if isinstance(item, dict) else _s(item, 4000)
    return file[:200], not file or (len(file) <= 200 and bool(PLAN_NAME.match(file)))


def _road_id(folder: Path) -> str:
    name = re.sub(r"[^A-Za-z0-9._-]", "-", folder.name).strip("-.")[:48] or "road"
    return f"{name}-{hashlib.sha1(str(folder).encode()).hexdigest()[:8]}"


def _leg(folder: Path, home: int, item: Any, plans: dict[str, dict[str, Any]],
         seen: set[str], named: set[str], budget: dict[str, int]) -> dict[str, Any] | None:
    """One plan on a road: built, written and not started, or only named with a guess."""
    if not isinstance(item, (str, dict)):
        return None
    item = {"file": item} if isinstance(item, str) else item
    (file, fits), guess = _file_of(item), item.get("milestones")
    guess = guess if type(guess) is int and 0 <= guess <= MAX_STONES else 0
    leg: dict[str, Any] = {"title": _s(item.get("title"), 120), "file": file, "build": None,
                           "status": "planned", "milestones": guess, "passed": 0,
                           "about": True, "spent": 0.0, "now": None, "stones": []}
    if not fits:
        leg["file"], leg["bad"] = "", "not a plan file in the road's own folder"
        return leg
    if not file:
        return leg
    at = str(folder / file)
    if at in named:  # counted at its first place only; the road says it was named again
        return None
    named.add(at)
    stones = _plan_kept(Path(at), home, budget)
    if stones is None:
        leg["bad"], stones = "too much to read at once; it is read on a later look", []
    build = plans.get(at)
    done = set(build.get("done_ids") or ()) if build is not None else set()
    going = (build.get("running") or build.get("at_review")) if build is not None else None
    leg["stones"] = [{"id": m["id"], "title": m["title"], "done": m["id"] in done,
                      "now": m["id"] == going} for m in stones]
    if build is not None:
        seen.add(at)
        leg.update(build=build["id"], status=build["status"], milestones=build["milestones"],
                   passed=build["passed"], about=False, now=build.get("now"),
                   gate=build.get("gate"), waiting=build.get("waiting"),
                   spent=round(build["spent"] + (build.get("going") or 0.0), 2),
                   cost_unknown=build["cost_unknown"], updated=build["updated"])
    elif stones:
        leg.update(status="ready", milestones=len(stones), about=False)
    leg["title"] = leg["title"] or Path(file).stem
    return leg


_roads: OrderedDict[str, tuple[tuple[int, ...], Any]] = OrderedDict()
LATER = object()  # a road this look had no reading left for


def _road_raw(folder: Path, home: int, budget: dict[str, int]) -> Any:
    """The road file as read, or its error's words, kept while it is unchanged; None for none."""
    try:
        st = os.stat(ROAD, dir_fd=home, follow_symlinks=False)
    except (OSError, ValueError):
        return None
    key = (st.st_dev, st.st_ino, st.st_mtime_ns, st.st_ctime_ns, st.st_size)
    with _lock:
        held = _roads.get(str(folder))
        if held is not None and held[0] == key and time.time_ns() - st.st_mtime_ns > TICK_NS:
            _roads.move_to_end(str(folder))
            return held[1]
    if budget["bytes"] <= 0:
        return LATER
    text = _plain(Path(ROAD), MAX_ROAD, home)
    if text is None:
        return None
    budget["bytes"] -= max(st.st_size, len(text.encode()))
    try:
        raw: Any = tomllib.loads(text)
    except (ValueError, RecursionError) as e:
        raw = f"{ROAD} could not be read: {str(e)[:200]}"
    with _lock:
        _roads[str(folder)] = (key, raw)
        while len(_roads) > 64:
            _roads.popitem(last=False)
    return raw


def _road(folder: Path, plans: dict[str, dict[str, Any]],
          budget: dict[str, int]) -> dict[str, Any] | None:
    """The phases and plans of a series of builds, as a road file beside their plans lays out."""
    try:  # the road and its plans are read from this one folder, held open
        home = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    except (OSError, ValueError):
        return None
    try:
        return _road_in(folder, home, plans, budget)
    finally:
        os.close(home)


def _road_in(folder: Path, home: int, plans: dict[str, dict[str, Any]],
             budget: dict[str, int]) -> dict[str, Any] | None:
    raw = _road_raw(folder, home, budget)
    if raw is None or raw is LATER:
        return None
    homes = [p["workspace"] for p in plans.values() if p["workspace"]]
    road: dict[str, Any] = {"id": _road_id(folder), "folder": str(folder),
                            "workspace": max(set(homes), key=homes.count) if homes else "",
                            "title": folder.name, "goal": "", "phases": [], "others": [],
                            "twice": []}
    if isinstance(raw, str):
        road["broken"] = raw
        return road
    road["title"] = _s(raw.get("title"), 120) or folder.name
    road["goal"] = _s(raw.get("goal"), 400)
    road["due"] = _due(raw.get("due"))
    phases = _dicts(raw.get("phase"))
    many = sum(isinstance(i, (str, dict)) for ph in phases
               for i in (ph.get("plans") if isinstance(ph.get("plans"), list) else []))
    steps = max((len(_dicts(ph.get("steps"))) for ph in phases), default=0)
    # a road cut short would look finished where it was cut
    if len(phases) > MAX_PHASES or steps > MAX_STEPS:
        road["broken"] = (f"{ROAD} has more than the page shows: at most {MAX_PHASES} phases"
                          f" and {MAX_STEPS} steps in one")
        return road
    if many > budget["legs"]:
        road["broken"] = (f"{ROAD} names {many} plans; the page shows at most {ROAD_LEGS}"
                          " across every road")
        return road
    budget["legs"] -= many
    seen: set[str] = set()
    named: set[str] = set()
    for n, ph in enumerate(phases, 1):
        items = ph.get("plans") if isinstance(ph.get("plans"), list) else []
        legs = []
        for item in items:
            leg = _leg(folder, home, item, plans, seen, named, budget)
            if leg is not None:
                legs.append(leg)
            elif isinstance(item, (str, dict)) and (name := _file_of(item)[0]) not in road["twice"]:
                road["twice"].append(name)
        steps = [{"title": _s(s.get("title"), 200) or "a step", "done": s.get("done") is True,
                  "due": _due(s.get("due"))} for s in _dicts(ph.get("steps"))]
        road["phases"].append({"title": _s(ph.get("title"), 120) or f"Phase {n}",
                               "due": _due(ph.get("due")), "legs": legs, "steps": steps})
    road["others"] = [{"id": p["id"], "name": p["name"]} for k, p in sorted(plans.items())
                      if k not in seen]
    road.update(_tally(road["phases"]))
    extra = [p for k, p in plans.items() if k not in seen and p["status"] == "running"
             and road["workspace"] and p["workspace"] == road["workspace"]]
    if extra and road["status"] != "running":
        active = max(extra, key=lambda p: p["updated"])
        road["active_extra"] = {"id": active["id"], "name": active["name"]}
        road["status"] = "running"
    return road


def _tally(phases: list[dict[str, Any]]) -> dict[str, Any]:
    """How far along a road is, and where on it the work stands."""
    legs = [(i, leg) for i, ph in enumerate(phases) for leg in ph["legs"]]
    busy = [(BUSY.index(leg["status"]), n) for n, (_, leg) in enumerate(legs)
            if leg["status"] in BUSY]
    here = min(busy)[1] if busy else None  # a build at work before one left stopped earlier
    if here is None:
        here = next((n for n, (_, leg) in enumerate(legs) if leg["status"] != "done"), None)
    phase = legs[here][0] if here is not None else next(
        (i for i, ph in enumerate(phases) if not all(s["done"] for s in ph["steps"])), None)
    built = sum(leg["status"] == "done" for _, leg in legs)
    started = built or any(leg["passed"] or leg["spent"] for _, leg in legs)
    started = started or any(s["done"] for ph in phases for s in ph["steps"])
    status = (legs[here][1]["status"] if busy else "done" if phase is None
              else "partial" if started else "idle")
    return {"plans": len(legs), "built": built, "status": status,
            "milestones": sum(leg["milestones"] for _, leg in legs),
            "passed": sum(leg["passed"] for _, leg in legs),
            "about": any(leg["about"] for _, leg in legs),
            "unsized": sum(leg["status"] == "planned" and not leg["milestones"] for _, leg in legs),
            "vague": any(leg.get("cost_unknown") for _, leg in legs),
            "spent": round(sum(leg["spent"] for _, leg in legs), 2),
            "steps": sum(len(ph["steps"]) for ph in phases),
            "steps_done": sum(s["done"] for ph in phases for s in ph["steps"]),
            "here": here, "phase": phase}


def _place(state: dict[str, Any]) -> dict[str, Any] | None:
    """Where one build's plan lies on its road, read from the road file alone."""
    at = _where(state)
    if at is None:
        return None
    text = _plain(at.parent / ROAD, MAX_ROAD)
    try:
        raw = tomllib.loads(text) if text is not None else None
    except (ValueError, RecursionError):
        raw = None
    if not isinstance(raw, dict):
        return None
    phases = _dicts(raw.get("phase"))
    n = total = many = 0
    named: set[str] = set()
    for i, ph in enumerate(phases):
        items = ph.get("plans") if isinstance(ph.get("plans"), list) else []
        for item in items:
            if not isinstance(item, (str, dict)):
                continue
            many += 1
            name, fits = _file_of(item)
            if fits and name:
                if name in named:
                    continue  # the road counts a plan named again at its first place only
                named.add(name)
            total += 1
            if fits and name == at.name and not n:
                n, where = total, (i, ph)
    steps = max((len(_dicts(ph.get("steps"))) for ph in phases), default=0)
    # a road too long for the page is not drawn
    if not n or many > ROAD_LEGS or len(phases) > MAX_PHASES or steps > MAX_STEPS:
        return None
    i, ph = where
    return {"id": _road_id(at.parent), "title": _s(raw.get("title"), 120) or at.parent.name,
            "leg": n, "legs": total, "phase": i + 1, "phases": len(phases),
            "phase_title": _s(ph.get("title"), 120) or f"Phase {i + 1}"}


def _direction(rec: dict) -> dict:
    from ..director import LESSONS, STRATEGIES
    from ..skills import CATALOG

    strategy = _s(rec.get("strategy"))
    if strategy not in STRATEGIES:
        return {}
    skills, checks = rec.get("skills"), rec.get("checks")
    return {"strategy": strategy,
            "skills": [k for k in skills[:10] if _s(k) in CATALOG]
            if isinstance(skills, list) else [],
            "checks": [LESSONS[k].check for k in checks[:3] if _s(k) in LESSONS]
            if isinstance(checks, list) else []}


def _entry(folder: Path, rec: dict[str, Any], kind: str, n: int) -> dict[str, Any] | None:
    key = _key(_s(rec.get("run_dir"), 4000))
    if key is None:
        return None
    seen = _sum(folder / key["stage"] / key["name"], folder.parent)
    out = {**key, **_direction(rec), "kind": kind, "n": n, "stop": _s(rec.get("stop_reason"), 40),
           "turns": _n(rec.get("turns")), "cost": _n(rec.get("cost_usd")),
           "time": _s(rec.get("time"), 40), "seconds": seen["seconds"],
           "model": seen["model"], "maker": seen["maker"], "via": seen["via"]}
    if kind == "build":
        passed = rec.get("passed")
        out.update(passed=passed if isinstance(passed, bool) else None,
                   verdict=_s(rec.get("verdict")), cut_short=_s(rec.get("cut_short"), 40) or None)
    else:
        failed = rec.get("unusable") or rec.get("skipped")
        if not failed and not isinstance(rec.get("blocking"), list):
            failed = "it was cut short"  # a review that said what it found always has the list
        if checks := _dicts(rec.get("criteria")):
            out["criteria"] = [{k: _s(item.get(k), 500) for k in
                                ("criterion", "command", "observed")} for item in checks[:50]]
        visual = rec.get("visual")
        if isinstance(visual, dict):
            out["visual"] = [{"file": _s(k, 255), "observation": _s(v, 1000)}
                             for k, v in list(visual.items())[:4]]
        out.update(blocking=[_finding(f) for f in _dicts(rec.get("blocking"))],
                   later=[_finding(f) for f in _dicts(rec.get("later"))],
                   unusable=(_s(failed) or "this review could not be used") if failed else None)
    return out


def _finding(f: dict[str, Any]) -> dict[str, str]:
    """One thing a reviewer found, as words."""
    return {"where": _s(f.get("where"), 400), "problem": _s(f.get("problem"), 4000),
            "evidence": _s(f.get("evidence"), 4000)}


def _stage(status: str, now: dict[str, Any] | None, rec: dict[str, Any], m: dict[str, Any],
           builds: list[dict[str, Any]], reviews: list[dict[str, Any]]) -> str:
    """Where on the line a milestone stands: task, build, check, review, save or you."""
    if now:
        return {"checking": "check", "in review": "review"}.get(now["phase"], "build")
    if status == "passed":
        return "you" if m.get("checkpoint") and not rec.get("reviewed") else "save"
    if not builds:
        return "task"
    if reviews and (reviews[-1].get("time") or "") >= (builds[-1].get("time") or ""):
        return "review" if reviews[-1]["blocking"] or reviews[-1]["unusable"] else "save"
    if builds[-1].get("passed") is None:
        return "build"
    if not builds[-1]["passed"]:
        return "check"
    return "review" if m.get("review") else "save"


def project(base: Path, pid: str) -> dict[str, Any] | None:
    got = _state(base, pid)
    return None if got is None else _project(base, got)


def _project(base: Path, got: tuple[Path, dict[str, Any]], place: bool = True) -> dict[str, Any]:
    folder, state = got
    out = _summary(folder, state)
    live = out["status"] == "running"
    recs = {k: v for k, v in state["milestones"].items() if isinstance(v, dict)}
    busy = any(isinstance(r.get("running"), dict) for r in recs.values())  # an agent is at work
    order = _plan(state) or [_blank(mid) for mid in recs]
    known = {m["id"] for m in order}
    order += [_blank(mid, removed=True) for mid in recs if mid not in known]
    stones: list[dict[str, Any]] = []
    needs: list[dict[str, Any]] = []
    agents: list[dict[str, Any]] = []
    for i, m in enumerate(order):
        rec = recs.get(m["id"]) or {}
        runs = [e for n, r in enumerate(_dicts(rec.get("attempts")), 1)
                if (e := _entry(folder, r, "build", n))]
        runs += [e for n, r in enumerate(_dicts(rec.get("reviews")), 1)
                 if (e := _entry(folder, r, "review", n))]
        runs.sort(key=lambda e: e["time"])
        builds = [e for e in runs if e["kind"] == "build"]
        reviews = [e for e in runs if e["kind"] == "review"]
        status, now = rec.get("status"), None
        status = status if status in ("passed", "failed", "stopped", "running") else "pending"
        running = rec.get("running") if isinstance(rec.get("running"), dict) else None
        checking = None  # the runner drops its marker when the builder ends, then runs the check
        if (live and not busy and status == "running" and builds
                and all(r["time"] <= builds[-1]["time"] for r in reviews)  # nothing came after it
                and builds[-1]["passed"] is False and builds[-1]["verdict"] == UNCHECKED):
            checking = builds[-1]
            checking.update(passed=None, verdict="the done-check is running", checking=True)
        if (running or checking) and live:
            status = "running"
            key = ({k: checking[k] for k in ("stage", "name")} if checking
                   else _key(_s(running.get("run_dir"), 4000)))
            role = "reviewer" if running and running.get("attempt") == "review" else "builder"
            phase = ("checking" if checking else "in review" if role == "reviewer"
                     else "fixing" if rec.get("review_findings") or builds else "building")
            if key:
                path = folder / key["stage"] / key["name"]
                got_run = _run(path, base)
                with got_run.lock:
                    view = got_run.view(after=max(1, max(got_run.turns, default=0) - RECENT + 1))
                # the builder has ended and its done-check has not said anything yet
                if role == "builder" and view["end"] and _check(path, base) is None:
                    phase = "checking"
                now = {**key, "role": role, "phase": phase}
                source = running or _dicts(rec.get("attempts"))[-1]
                agents.append({**now, **_direction(source), "milestone": m["id"],
                               "title": m["title"], "task": m["task"],
                               "index": i + 1, "counted": bool(checking),  # its cost is in spent
                               "cost_unknown": view["totals"]["cost_unknown"],
                               "attempt": len(builds) + (role == "builder" and not checking),
                               "tries": m["tries"], "round": len(reviews) + (role == "reviewer"),
                               **{k: view[k] for k in ("start", "end", "plan", "doing", "step",
                                                       "totals", "turns", "last_turn",
                                                       "moments", "active_calls", "tool_events")}})
        elif status == "running" and not live:
            status = "stopped"  # the record says running, but no process is
        for r in reviews:
            needs += [{"milestone": m["id"], "kind": "note", "where": f["where"],
                       "text": f["problem"]} for f in r["later"]]
            if r["unusable"]:
                needs.append({"milestone": m["id"], "kind": "no review", "where": "",
                              "text": r["unusable"]})
        if rec.get("fix_unreviewed"):
            needs.append({"milestone": m["id"], "kind": "unreviewed", "where": "",
                          "text": f"The fix for the last review's {_i(rec['fix_unreviewed'])} "
                                  "finding(s) was checked by the done-check only."})
        because = _s(rec.get("stopped_because"), 600)
        if status == "failed":
            needs.append({"milestone": m["id"], "kind": "failed", "where": because,
                          "text": _s(rec.get("last_words"), 4000)
                          or _s(rec.get("last_failure"), 4000)})
        elif status == "stopped" and because:
            needs.append({"milestone": m["id"], "kind": "stopped", "where": "", "text": because})
        yours = (status == "passed" and m["checkpoint"] and not rec.get("reviewed")
                 and _gate(state) != "failed")  # nothing is asked of anyone while the gate fails
        if yours:
            needs.append({"milestone": m["id"], "kind": "checkpoint", "where": "",
                          "text": "Waiting for your review of this milestone before the next one "
                                  "starts."})
        if rec.get("warning"):
            needs.append({"milestone": m["id"], "kind": "warning", "where": "",
                          "text": _s(rec["warning"], 600) or "the harness left a warning"})
        stage = _stage(status, now, rec, m, builds, reviews)
        stones.append({
            **m, "index": i + 1, "status": status, "now": now, "runs": runs,
            "stage": "save" if stage == "you" and not yours else stage,
            "tried": len(builds) + bool(now and now["role"] == "builder" and not checking),
            "check": builds[-1]["verdict"] if builds else "",
            "check_passed": builds[-1]["passed"] if builds else None,
            "found": len(reviews[-1]["blocking"]) if reviews else 0,
            "left": sum(len(e["later"]) for e in reviews), "rounds": len(reviews),
            "because": because[:300] if status != "passed" else "",
            "commit": _s(rec.get("commit"), 7), "summary": _s(rec.get("summary"), 4000),
            "cost": round(sum(e["cost"] or 0 for e in runs), 3),
            "seconds": round(sum(e["seconds"] for e in runs), 1),
            "sent_back": sum(1 for e in reviews if e["blocking"]),
        })
    final = None
    if _gate(state):
        gate = state["final"]
        checks = [{"what": _s(c.get("what"), 80), "passed": c.get("passed") is True,
                   "verdict": _s(c.get("verdict"), 200)} for c in _dicts(gate.get("checks"))][:200]
        final = {"state": _gate(state), "commit": _s(gate.get("commit"), 7), "checks": checks}
        failed = [c["what"] for c in checks if not c["passed"]]
        if final["state"] == "stopped":
            needs.insert(0, {"milestone": "the finished work", "kind": "final",
                             "where": ", ".join(failed)[:300],
                             "text": "The disk filled up while the final gate was checking the "
                                     "finished work, so it judged nothing. Free some space and "
                                     "run the same command again."})
        if final["state"] == "failed":
            output = _text(folder / "final" / "check.txt", base, tail=6000) or ""
            needs.insert(0, {"milestone": "the finished work", "kind": "final",
                             "where": ", ".join(failed)[:300],
                             "text": "Every milestone passed on its own, but the finished work "
                                     "failed the final gate.\n\n" + output})
    out.update(stones=stones, needs=needs, agents=agents, final=final,
               road=_place(state) if place else None)
    return out


def run(base: Path, pid: str, stage: str, name: str, after: int = 0,
        rev: int | None = None) -> dict[str, Any] | None:
    got = _state(base, pid)
    if got is None or not (SAFE.match(stage or "") and SAFE.match(name or "")):
        return None
    folder = got[0]
    path = folder / stage / name
    if _stat(path / "events.jsonl", base) is None and not _named(got[1], stage, name):
        return None  # no log, and no runner about to write one
    got_run = _run(path, base)
    with got_run.lock:
        out = got_run.view(after, rev)
        unread = got_run.events.more or got_run.more
    result = _json(path / "result.json", base)
    out["final"] = _s(result.get("final_text"), 6000) if isinstance(result, dict) else ""
    # the run has written its last file and all of it has been read: nothing more will be told
    out["settled"] = isinstance(result, dict) and not unread
    check = _check(path, base)
    if check is not None:
        out["check"] = check
    return out


def event_fd(base: Path, pid: str, stage: str, name: str) -> int | None:
    if _state(base, pid) is None or not all(SAFE.fullmatch(p) for p in (stage, name)):
        return None
    return _fd(base / pid / stage / name / "events.jsonl", base)


def raw_events(base: Path, pid: str, stage: str, name: str, after: int = 0,
               generation: str = "") -> dict[str, Any] | None:
    fd = event_fd(base, pid, stage, name)
    if fd is None:
        return None
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        current = f"{info.st_dev}:{info.st_ino}"
        reset = (generation and generation != current) or after > info.st_size
        offset = 0 if reset else max(0, after)
        stream.seek(offset)
        chunk = stream.read(1_000_000)
        if chunk and b"\n" not in chunk:
            chunk += stream.readline(LINE)
        whole = chunk.rfind(b"\n") + 1
        events = [e for line in chunk[:whole].splitlines()
                  if isinstance(e := _loads(line), dict)]
        return {"events": events, "offset": offset + whole, "generation": current,
                "reset": bool(reset), "more": whole > 0 and offset + whole < info.st_size}


def _named(state: dict[str, Any], stage: str, name: str) -> bool:
    """Whether the runner says this run is going: it says so a moment before the log exists."""
    for rec in state["milestones"].values():
        going = rec.get("running") if isinstance(rec, dict) else None
        if isinstance(going, dict) and _key(_s(going.get("run_dir"), 4000)) == {"stage": stage,
                                                                                 "name": name}:
            return True
    return False


def _check(run: Path, top: Path) -> str | None:
    """What a run's done-check said, once it has said it: an empty file is still being written."""
    text = _text(run / "check.txt", top, tail=4000)
    if text is None or text.strip():
        return text
    st = _stat(run / "check.txt", top)
    return text if st is not None and time.time() - st.st_mtime >= SETTLE_S else None
