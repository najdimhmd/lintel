"""`lintel setup`: a short welcome that asks what does the thinking and shows the way in."""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import time
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TextIO

NAME = "lintel"
CLAUDE = "claude-opus-5-5"
LOCAL = "http://localhost:30000/v1"
PORT = 8787
KEYS = {"anthropic": "ANTHROPIC_API_KEY", "openai": "OPENAI_API_KEY",
        "openrouter": "OPENROUTER_API_KEY"}
TOOLS = {"git": "git", "claude": "claude", "docker": "docker", "rg": "ripgrep"}
SERVER_KEY = "LINTEL_SERVER_KEY"
KEY_RULE = "8 characters or more, no spaces, quotes or hidden characters; paste it again"
ALIAS = {"claude": "claude-code", "subscription": "claude-code", "openai-compat": "local"}
HINT = {"openrouter": "like nvidia/nemotron-3-super-120b-a12b", "openai": "its model id",
        "local": "the name your server gives it"}
TAGLINE = "agents that build your software, milestone by milestone, while you watch"
HEAD = f"# {NAME} settings: KEY=value lines, read by every {NAME} command; no agent sees them"


def parse_env(text: str) -> list[tuple[str, str]]:
    """The settings file's KEY=value lines, in order; the first of a name is the one that counts."""
    out = []
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.removeprefix("export ").split("=", 1)
        out.append((key.strip(), value.strip().strip("'\"")))
    return out


def _name_of(line: str) -> str | None:
    s = line.strip()
    if not s or s.startswith("#") or "=" not in s:
        return None
    return s.removeprefix("export ").split("=", 1)[0].strip()


def save(path: Path, values: dict[str, str | None]) -> Path:
    """Set (or, for None, remove) names in the settings file; every other line stays as it was."""
    for k, v in values.items():
        if v is not None and (not v or any(not ch.isprintable() for ch in v)):
            raise ValueError(f"{k}: not a value the settings file can hold")
    real = Path(os.path.realpath(path))
    try:
        old = real.read_text().splitlines()
    except FileNotFoundError:
        old = [HEAD]
    out, left = [], dict(values)
    for line in old:
        k = _name_of(line)
        if k not in values:
            out.append(line)
        elif k in left:  # a later copy of the same name never counted, so it goes
            v = left.pop(k)
            if v is not None:
                out.append(f"{k}={v}")
    out += [f"{k}={v}" for k, v in left.items() if v is not None]
    real.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = real.with_name(f".{real.name}.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)  # keys: this account only
    try:
        with os.fdopen(fd, "w") as f:
            f.write("\n".join(out) + "\n")
        os.replace(tmp, real)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    return real


@dataclass(frozen=True)
class Choice:
    value: str
    label: str
    hint: str = ""


class Quit(Exception):
    """Left before the end: nothing is saved."""


def _rgb(r: int, g: int, b: int, true: bool) -> str:
    if true:
        return f"38;2;{r};{g};{b}"
    return f"38;5;{16 + 36 * round(r / 51) + 6 * round(g / 51) + round(b / 51)}"


INDIGO, TEAL, RED = (124, 108, 242), (46, 196, 182), (239, 68, 68)
HAT, FACE = (250, 204, 21), (249, 115, 22)


class Plain:
    """Line by line: for a pipe, a file, or a terminal that cannot move its cursor."""

    def __init__(self, inp: TextIO, out: TextIO, secret: Callable[[str], str] | None = None):
        self.inp, self.out, self._secret = inp, out, secret

    def paint(self, colour: tuple[int, int, int] | str, text: str) -> str:
        return text

    def say(self, text: str = "") -> None:
        self.out.write(text + "\n")
        self.out.flush()

    def _read(self, prompt: str, secret: bool = False) -> str:
        if secret and self._secret:
            return self._secret(prompt)
        self.out.write(prompt)
        self.out.flush()
        got = self.inp.readline()
        if not got:
            raise Quit
        return got.rstrip("\r\n")

    def banner(self, hello: str) -> None:
        self.say(f"{NAME} · {TAGLINE}")
        self.say(hello)

    def tools(self, found: dict[str, bool]) -> None:
        self.say("  " + "  ".join(("found " if ok else "no ") + n for n, ok in found.items()))

    def pick(self, title: str, choices: list[Choice], at: int) -> int:
        self.say(f"  {title}")
        for i, c in enumerate(choices, 1):
            self.say(f"    {i}. {c.label}" + (f"  ({c.hint})" if c.hint else ""))
        while True:
            got = self._read(f"    1-{len(choices)}, Enter for {at + 1}: ").strip()
            if not got:
                return at
            if got.isdigit() and 1 <= int(got) <= len(choices):
                return int(got) - 1

    def ask(self, title: str, hint: str = "", secret: bool = False, error: str = "") -> str:
        self.say(f"  {title}" + (f"  ({error or hint})" if error or hint else ""))
        return self._read("    > ", secret).strip()

    def done(self, title: str, answer: str) -> None:
        self.say(f"  ✓ {title}: {answer}")

    def yes(self, question: str) -> bool:
        return self._read(f"  {question} [y/N] ").strip().lower() in ("y", "yes")


def split_keys(data: bytes) -> list[str]:
    """What one read from the keyboard holds: several keys can arrive together."""
    out, i = [], 0
    while i < len(data):
        if data[i:i + 2] in (b"\x1b[", b"\x1bO"):
            j = i + 2
            while j < len(data) and 0x30 <= data[j] <= 0x3F:  # a sequence's numbers
                j += 1
            seq, i = data[i:j + 1], j + 1
        else:
            seq, i = data[i:i + 1], i + 1
        if seq in (b"\x04", b"\x1b"):
            out.append("quit")
        elif seq in (b"\r", b"\n", b" "):
            out.append("enter")
        elif seq in (b"\x1b[A", b"\x1bOA", b"k"):
            out.append("up")
        elif seq in (b"\x1b[B", b"\x1bOB", b"j"):
            out.append("down")
        elif len(seq) == 1 and 32 < seq[0] < 127:
            out.append(seq.decode().lower())
    return out


class Fancy(Plain):
    """A terminal: colour, a list moved with the arrow keys, each answer folded to one line."""

    def __init__(self, inp: TextIO, out: TextIO, secret: Callable[[str], str] | None = None,
                 colour: bool = True, true: bool = False, keys: Iterable[str] | None = None,
                 pause: Callable[[float], None] = time.sleep):
        super().__init__(inp, out, secret)
        self.colour, self.true, self.pause = colour, true, pause
        self._keys = iter(keys) if keys is not None else None

    def paint(self, colour: tuple[int, int, int] | str, text: str) -> str:
        if not self.colour:
            return text
        code = colour if isinstance(colour, str) else _rgb(*colour, self.true)
        return f"\x1b[{code}m{text}\x1b[0m"

    def keys(self) -> Iterator[str]:
        if self._keys is not None:
            yield from self._keys
            return
        import termios
        import tty
        fd = self.inp.fileno()
        old = termios.tcgetattr(fd)
        tty.setcbreak(fd)  # keys one at a time, unechoed; Ctrl-C still interrupts
        try:
            while True:
                got = os.read(fd, 64)
                yield from split_keys(got) if got else ["quit"]
        finally:
            termios.tcsetattr(fd, termios.TCSADRAIN, old)

    def _grad(self, text: str) -> str:
        if not self.colour:
            return text
        n = max(1, len(text) - 1)
        mix = lambda i: tuple(round(a + (b - a) * i / n) for a, b in zip(INDIGO, TEAL, strict=True))  # noqa: E731
        return "".join(self.paint(f"1;{_rgb(*mix(i), self.true)}", ch) for i, ch in enumerate(text))

    def banner(self, hello: str) -> None:
        self.say()
        from . import __version__

        name = f"{self._grad(' '.join(NAME))}  {self.paint('2', __version__)}"
        self.say(f"   {self.paint(HAT, '▗▟█▙▖')}   {name}")
        self.say(f"   {self.paint(FACE, '(◕ᴗ◕)')}   {self.paint('2', TAGLINE)}")
        self.say()
        self.out.write("  ")
        for ch in hello:
            self.out.write(ch)
            self.out.flush()
            self.pause(0.012)
        self.say()

    def tools(self, found: dict[str, bool]) -> None:
        self.say("  " + "  ".join(self.paint(TEAL, "✓ " + n) if ok else self.paint("2", "· " + n)
                                  for n, ok in found.items()))
        self.say()

    def _title(self, title: str, note: str = "", bad: bool = False) -> str:
        tail = f"  {self.paint(RED if bad else '2', note)}" if note else ""
        return f"  {self.paint(INDIGO, '◆')} {self.paint('1', title)}{tail}"

    def pick(self, title: str, choices: list[Choice], at: int) -> int:
        width = max(len(c.label) for c in choices) + 3

        def rows() -> None:
            for i, c in enumerate(choices):
                on = i == at
                mark = self.paint(INDIGO, "❯") if on else " "
                label = self.paint("1", c.label) if on else c.label
                pad = " " * (width - len(c.label))
                self.say(f"\x1b[2K    {mark} {label}{pad}{self.paint('2', c.hint)}")

        self.out.write("\x1b[?25l")
        self.say(self._title(title, "↑ ↓ and Enter"))
        keys = self.keys()
        try:
            rows()
            for k in keys:
                if k == "enter":
                    break
                if k == "quit":
                    raise Quit
                if k in ("up", "down"):
                    at = (at + (1 if k == "down" else -1)) % len(choices)
                elif k.isdigit() and 1 <= int(k) <= len(choices):
                    at = int(k) - 1
                else:
                    continue
                self.out.write(f"\x1b[{len(choices)}F")
                rows()
            else:
                raise Quit
            self.out.write(f"\x1b[{len(choices) + 1}F\x1b[J")
        finally:
            keys.close()
            self.out.write("\x1b[?25h")
            self.out.flush()
        return at

    def ask(self, title: str, hint: str = "", secret: bool = False, error: str = "") -> str:
        self.say(self._title(title, error or hint, bad=bool(error)))
        got = self._read(f"    {self.paint(INDIGO, '›')} ", secret).strip()
        self.out.write("\x1b[2F\x1b[J")
        return got

    def done(self, title: str, answer: str) -> None:
        self.say(f"  {self.paint(TEAL, '✓')} {self.paint('2', title.ljust(20))} {answer}")

    def yes(self, question: str) -> bool:
        self.say()
        hint = self.paint("2", "Enter or y · n to skip")
        self.out.write(f"  {self.paint('1', question)}  {hint}")
        self.out.flush()
        keys = self.keys()
        try:
            for k in keys:
                if k in ("enter", "y"):
                    self.say()
                    return True
                if k in ("n", "quit"):
                    self.say()
                    return False
            self.say()
            return False
        finally:
            keys.close()


def terminal(inp: TextIO, out: TextIO, env: Mapping[str, str]) -> Plain:
    def tty(f: TextIO) -> bool:
        try:
            return f.isatty()
        except (AttributeError, ValueError):
            return False

    import getpass

    secret = (lambda p: getpass.getpass(p)) if tty(inp) else None  # a key typed is never echoed
    try:
        import termios  # noqa: F401
    except ImportError:
        return Plain(inp, out, secret)
    if not (tty(inp) and tty(out)) or env.get("TERM") == "dumb":
        return Plain(inp, out, secret)
    return Fancy(inp, out, secret=secret, colour=not env.get("NO_COLOR"),
                 true=env.get("COLORTERM") in ("truecolor", "24bit"))


def first_name() -> str:
    try:
        got = subprocess.run(["git", "config", "--get", "user.name"], capture_output=True,
                             text=True, timeout=3).stdout
    except (OSError, subprocess.SubprocessError):
        return ""
    word = (got.split() or [""])[0]
    return "".join(ch for ch in word if ch.isprintable())[:40]


def short(p: Path | str) -> str:
    home = str(Path.home())
    s = str(p)
    return "~" + s[len(home):] if s == home or s.startswith(home + os.sep) else s


def _safe_for_key(url: str) -> bool:
    import urllib.parse

    try:
        parts = urllib.parse.urlsplit(url)
    except ValueError:
        return False
    host = (parts.hostname or "").lower()
    near = host in ("localhost", "127.0.0.1", "::1") or host.endswith(".localhost")
    return parts.scheme == "https" or (parts.scheme == "http" and near)


def _shown(url: str) -> str:
    """An address as it may be shown: a name and password written into it are hidden."""
    head, sep, rest = url.partition("://")
    host, slash, path = rest.partition("/")
    return f"{head}{sep}•••@{host.rpartition('@')[2]}{slash}{path}" if "@" in host else url


def _plain_word(s: str, most: int = 300) -> bool:
    """A value the settings file gives back as written: no spaces, hidden marks, end quotes."""
    return (bool(s) and len(s) <= most and s[0] not in "'\"" and s[-1] not in "'\""
            and all(ch.isprintable() and not ch.isspace() for ch in s))


def _key_word(s: str) -> bool:
    return _plain_word(s, 16_000) and len(s) >= 8  # the providers refuse a shorter key


def _url_ok(s: str) -> bool:
    import urllib.parse

    try:
        parts = urllib.parse.urlsplit(s)
        parts.port  # noqa: B018  # a bad port raises here, not later in a command
    except ValueError:
        return False
    return _plain_word(s) and parts.scheme in ("http", "https") and bool(parts.hostname)


def run(path: Path, inp: TextIO | None = None, out: TextIO | None = None,
        env: Mapping[str, str] | None = None,
        which: Callable[[str], str | None] = shutil.which, term: Plain | None = None,
        name: str | None = None, from_file: Iterable[str] = ()) -> tuple[int, bool]:
    """Ask, save, show the way in. Returns the exit code and whether to open the demo now."""
    env = os.environ if env is None else env
    t = term or terminal(inp or sys.stdin, out or sys.stdout, env)
    try:
        have = dict(reversed(parse_env(path.read_text())))
    except FileNotFoundError:
        have = {}
    except (OSError, UnicodeDecodeError) as e:
        t.say(f"cannot read {short(path)}: {e}")
        return 1, False
    filed_names = set(from_file)
    now = lambda k: env[k] if k in env else have.get(k, "")  # noqa: E731  # as the loader does
    who = first_name() if name is None else name
    found = {shown: bool(which(cmd)) for cmd, shown in TOOLS.items()}
    try:
        t.banner(f"Welcome{', ' + who if who else ''}. A few questions and you're building.")
        t.tools(found)
        if not found["git"]:
            t.say(f"  {t.paint(RED, 'git is needed for builds: install it first')}")
        key_found = lambda p: bool(now(KEYS[p]))  # noqa: E731
        choices = [
            Choice("claude-code", "Claude subscription",
                   "claude found" if found["claude"] else "needs Claude Code installed"),
            Choice("anthropic", "Anthropic API",
                   "key found" if key_found("anthropic") else "an API key"),
            Choice("openrouter", "OpenRouter",
                   "key found" if key_found("openrouter") else "many models, one key"),
            Choice("openai", "OpenAI", "key found" if key_found("openai") else "an API key"),
            Choice("local", "Your own server", "any OpenAI-compatible endpoint"),
        ]
        values = [c.value for c in choices]
        named = ALIAS.get(now("LINTEL_PROVIDER").lower(), now("LINTEL_PROVIDER").lower())
        filed = have.get("LINTEL_PROVIDER", "").lower()
        filed = ALIAS.get(filed, filed) or "claude-code"  # whose address and key name are filed
        was = named or "claude-code"  # what runs when nothing is set
        keyed = (i for i, c in enumerate(choices) if c.value in KEYS and key_found(c.value))
        at = values.index(named) if named in values else 0 if found["claude"] else next(keyed, 0)
        c = choices[t.pick("Who does the thinking?", choices, at)]
        prov = c.value
        t.done("Thinking", c.label)

        family = lambda p: "claude" if p in ("claude-code", "anthropic") else p  # noqa: E731
        model_now = now("LINTEL_MODEL")
        carry = was == prov or (family(was) == family(prov) and model_now.startswith("claude-"))
        default = model_now if carry else ""  # `opus` names a model to the claude command only
        default = default or (CLAUDE if family(prov) == "claude" else "")
        error, model = "", ""
        while not model:
            got = t.ask("Which model?", f"Enter for {default}" if default else HINT[prov],
                        error=error) or default
            model, error = (got, "") if _plain_word(got) else ("", "a model id, with no spaces")
        t.done("Model", model)

        url = None
        if prov == "local":
            default = now("LINTEL_BASE_URL") if was == "local" else ""
            default, error = default or LOCAL, ""
            if _shown(default) != default:
                error = "the saved address holds a password: give it without, the key comes next"
            while url is None:
                got = t.ask("Where does it answer?", f"Enter for {_shown(default)}",
                            error=error) or default
                ok = _url_ok(got)
                if ok and _shown(got) != got:
                    url, error = None, "no name or password in it: the key comes next, hidden"
                else:
                    url, error = (got, "") if ok else (None, "an http:// or https:// address")
            t.done("Server", _shown(url))

        key, var = None, KEYS.get(prov)
        if prov == "local":
            names = (SERVER_KEY, *(f"{SERVER_KEY}_{n}" for n in range(2, 100)))
            var = next(n for n in names if n not in env or n in filed_names)  # not the shell's
            same = filed == "local" and have.get("LINTEL_BASE_URL") == url
            named_key = have.get("LINTEL_API_KEY_ENV", "") if same else ""
            reuse = bool(named_key and now(named_key))  # only to the address it came with
            if reuse:
                var = named_key
                t.done("Server key", f"found in {named_key}")
            else:
                error = ""
                while True:
                    got = t.ask("A key for it?", "hidden as you paste · Enter if it needs none",
                                secret=True, error=error)
                    if got and not _key_word(got):
                        error = KEY_RULE
                    elif got and not _safe_for_key(url or ""):
                        error = "a key goes over https, or plain http to this machine only"
                    else:
                        break
                key = got or None
                t.done("Server key", "saved" if key else "none")
        elif var and key_found(prov):
            t.done(var, "found")
        elif var:
            error = ""
            while True:
                got = t.ask(f"Your {var}", "hidden as you paste · Enter to skip", secret=True,
                            error=error)
                if not got or _key_word(got):
                    break
                error = KEY_RULE
            key = got or None
            t.done(var, "saved" if key else f"skipped · add it later with {NAME} setup")

        rules_now, rules, error = now("LINTEL_RULES"), "", ""
        hint = ("Enter keeps them · none clears" if rules_now or have.get("LINTEL_RULES")
                else "a file every builder follows · Enter to skip")
        rules_put: str | None = "keep"
        while True:
            got = t.ask("House rules?", hint, error=error)
            if not got or got.lower() == "none":
                rules, rules_put = (rules_now, "keep") if not got else ("", None)
                break
            parts = [Path(p.strip()).expanduser() for p in got.split(";") if p.strip()]
            missing = next((p for p in parts if not p.is_file()), None)
            if missing is None and parts:
                rules = rules_put = ";".join(str(p.resolve()) for p in parts)
                break
            error = f"no file at {missing}" if missing else "a file's path"
        t.done("House rules", "; ".join(short(p) for p in rules.split(";")) if rules else "none")
        from . import runtime
        from .plan_cli import pick

        target = pick(t, "Where should builds run?", {
            "docker": "Docker · one container per project, project files shared",
            "local": "Local · directly on this computer"}, now("LINTEL_EXECUTION"))
        if target == "docker" and runtime.ready_choice(t, pick) == "local":
            target = "local"
        t.done("Build environment", target.title())
        same = target == now("LINTEL_EXECUTION")
        access = pick(t, "Tool access for " + target.title(), {
            "ask": "Ask before installs and guarded commands",
            "full": "Full access · automatic installs and commands, critical blocks stay on"},
            now("LINTEL_ACCESS") if same else "ask")
        t.done("Access", access.title())
    except (Quit, EOFError):
        t.say()
        t.say(t.paint("2", "  Nothing saved."))
        return 1, False
    except KeyboardInterrupt:
        t.say()
        t.say(t.paint("2", "  Nothing saved."))
        return 130, False

    put: dict[str, str | None] = {"LINTEL_PROVIDER": prov, "LINTEL_MODEL": model}
    put.update(LINTEL_EXECUTION=target, LINTEL_ACCESS=access)
    gone: list[tuple[str, str]] = []
    if prov == "local":
        put["LINTEL_BASE_URL"] = url
        if key:
            put["LINTEL_API_KEY_ENV"] = var
        elif "LINTEL_API_KEY_ENV" in have and not reuse:
            put["LINTEL_API_KEY_ENV"] = None
    else:
        for k in ("LINTEL_BASE_URL", "LINTEL_API_KEY_ENV"):
            if k in have and filed != prov:
                put[k] = None  # an address or key name set for another provider would go with it
                gone.append((k, "it was set for " + filed))
        old = have.get("LINTEL_BASE_URL", "")
        if "LINTEL_BASE_URL" not in put and old and _shown(old) != old:
            put["LINTEL_BASE_URL"] = None  # every command refuses it
            gone.append(("LINTEL_BASE_URL", "it held a name or password"))
    if (rules_put is None and "LINTEL_RULES" in have) or rules_put not in (None, "keep"):
        put["LINTEL_RULES"] = rules_put
    if key and var:
        put[var] = key
    try:
        where = save(path, put)
    except (OSError, ValueError) as e:
        t.say(f"  could not save {short(path)}: {e}")
        return 1, False
    shell = [k for k, v in put.items() if k in env and k not in filed_names and env[k] != v]

    who = f", {who}" if who else ""
    t.say()
    done = t.paint("1", "You're set" + who + ".")
    t.say(f"  {t.paint(TEAL, '✦')} {done}  "
          f"{t.paint('2', 'Saved to ' + short(where))}")
    for k, why in gone:
        t.say(f"  {t.paint('2', '·')} {k} {t.paint('2', 'taken out: ' + why)}")
    for k in shell:
        t.say(f"  {t.paint(RED, '!')} {k} is also set in your shell, which wins over the file")
    t.say()
    lines = [(f"{NAME} plan", "start a guided project"),
             (f"{NAME} watch --demo --open", "a made-up build, no model needed"),
             (f"{NAME} watch --open", f"your builds, usually at http://127.0.0.1:{PORT}"),
             (f"{NAME} project plan.toml -w .", "build a repository from a plan"),
             (f"{NAME} setup", "change any of this")]
    width = max(len(c) for c, _ in lines) + 3
    for cmd, what in lines:
        t.say(f"    {t.paint(INDIGO, cmd)}{' ' * (width - len(cmd))}{t.paint('2', what)}")
    try:
        return 0, t.yes("Open the demo now?")
    except (Quit, EOFError, KeyboardInterrupt):
        t.say()
        return 0, False
