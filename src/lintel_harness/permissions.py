from __future__ import annotations

import fnmatch
import os
import posixpath
import re
import shlex
from typing import NamedTuple
import sys
import threading
from collections.abc import Callable
from enum import Enum

from .config import Approval
from .terminal import open_terminal
from .workspace import PermissionDenied

ALLOWED_COMMANDS = {"ls", "pwd", "rg", "cat", "head", "tail", "wc"}
ALLOWED_GIT = {"status", "diff", "log", "branch", "show"}
LS_LONG = {"--all", "--almost-all", "--human-readable", "--size", "--reverse", "--classify"}
SHELLS = {"sh", "bash", "zsh", "dash", "ksh"}
SENSITIVE_PATTERNS = (".env", ".env.*", "*.pem", "*.key", "id_rsa*", "id_ed25519*", "*.p12",
                      "credentials*", ".netrc", ".npmrc", ".pypirc")
SENSITIVE_DIRS = {"secrets", "secret", ".ssh", ".aws", ".gnupg"}
# names a glob argument is tested against: `cat .e*` or `head *` could read one of these
SENSITIVE_SAMPLES = (".env", ".env.local", "server.pem", "server.key", "id_rsa", "id_rsa.pub",
                     "id_ed25519", "cert.p12", "credentials", "credentials.json", ".netrc",
                     ".npmrc", ".pypirc")
CONTENT_READERS = {"cat", "head", "tail", "rg", "wc"}
# assignments that cannot redirect what a command executes
SAFE_ENV = {"LANG", "LANGUAGE", "TZ", "NO_COLOR", "TERM", "COLUMNS", "LINES"}
RG_WIDENING = ("--hidden", "--no-ignore", "--follow", "--no-config", "--unrestricted",
               "--hostname-bin", "--pre", "--search-zip", "--debug", "--trace")
# debug and trace print lines of the ignore files ripgrep opens by itself, wherever they link to
RG_WIDENING_NAMES = {"hidden", "follow", "no-config", "unrestricted", "hostname-bin", "pre",
                     "search-zip", "debug", "trace"}


class Decision(str, Enum):
    ALLOW = "allow"
    ASK = "ask"
    DENY = "deny"


ApprovalCallback = Callable[[str, str], bool]


def is_sensitive(rel: str) -> bool:
    rel = rel.casefold()  # .ENV opens .env where the disk takes no notice of case
    parts = rel.split("/")
    if any(p in SENSITIVE_DIRS for p in parts[:-1]):
        return True
    name = posixpath.basename(rel)
    return any(fnmatch.fnmatchcase(name, pat) for pat in SENSITIVE_PATTERNS)


def is_sensitive_target(rel: str) -> bool:
    """is_sensitive, plus a path that is itself a sensitive directory (`secrets`, `~/.ssh`)."""
    return is_sensitive(rel) or any(p in SENSITIVE_DIRS for p in rel.casefold().split("/"))


def is_sensitive_file(workspace, abs_path: str, rel: str) -> bool:
    """The one read policy: a path is sensitive by its own name or by the target it resolves to."""
    if is_sensitive_target(rel):
        return True
    canon = workspace.canonical_rel(abs_path)
    return canon is not None and is_sensitive_target(canon)


def _braces(word: str, limit: int = 64) -> list[str]:
    m = re.search(r"\{([^{}]*,[^{}]*)\}", word)
    if not m:
        return [word]
    out: list[str] = []
    for alt in m.group(1).split(","):
        out += _braces(word[:m.start()] + alt + word[m.end():], limit)
        if len(out) >= limit:
            break
    return out[:limit]


def could_be_sensitive(word: str) -> bool:
    """A literal or glob path argument that names, or could expand to, a sensitive file."""
    for w in _braces(word):
        for cand in {w, w.rsplit(":", 1)[-1]}:  # git show REV:path
            if not cand:
                continue
            if is_sensitive_target(cand):
                return True
            if any(c in cand for c in "*?["):
                parts = cand.split("/")
                if any(fnmatch.fnmatch(d, p) for p in parts[:-1] for d in SENSITIVE_DIRS):
                    return True
                if any(fnmatch.fnmatch(x, parts[-1]) for x in SENSITIVE_SAMPLES + tuple(
                        SENSITIVE_DIRS)):
                    return True
    return False


def _opaque_expansion(command: str) -> bool:
    """$(...), $[...] or backticks inside double quotes, or ANSI-C strings with escapes."""
    quote, i = None, 0
    while i < len(command):
        ch = command[i]
        if quote == "'":
            if ch == "'":
                quote = None
        elif quote == "$'":
            if ch == "\\":
                return True
            if ch == "'":
                quote = None
        elif quote == '"':
            if ch == "\\":
                i += 1
            elif ch == '"':
                quote = None
            elif ch == "`" or (ch == "$" and command[i + 1:i + 2] in ("(", "[")):
                return True
        elif ch == "\\":
            i += 1
        elif ch == "$" and command[i + 1:i + 2] == "'":
            quote = "$'"
            i += 1
        elif ch in "'\"":
            quote = ch
        i += 1
    return False


def _expands(command: str) -> bool:
    """A $name, ${...}, $(...), backtick, $'...' or $"..." the shell would work out itself."""
    quote, i = None, 0
    while i < len(command):
        ch, nxt = command[i], command[i + 1:i + 2]
        if quote == "'":
            quote = None if ch == "'" else quote
        elif ch == "\\":
            i += 1
        elif ch == "`" or (ch == "$" and nxt and (nxt.isalnum() or nxt in "_{([@*#?!$-")):
            return True
        elif ch == "$" and nxt in ("'", '"') and quote is None:
            return True  # $'.env' and $".env" spell a name the rules never see
        elif ch == '"':
            quote = None if quote == '"' else '"'
        elif ch == "'" and quote is None:
            quote = "'"
        i += 1
    return False


def _glued_redirect(command: str) -> bool:
    """A < or > stuck to the end of a word (`cat -<.env`, `head -n1<f`): the rules read one word."""
    quote, word, i = None, "", 0
    while i < len(command):
        ch = command[i]
        if quote == '"' and ch == "\\":
            i += 1  # inside double quotes a backslash still guards the next character
        elif quote:
            quote = None if ch == quote else quote
            word += "q"
        elif ch == "\\":
            i += 1
            word += "q"
        elif ch in "'\"":
            quote = ch
            word += "q"
        elif ch in " \t\n;|&()":
            word = ""
        elif ch in "<>":
            if word and not word.isdigit() and word[-1] not in "<>":
                return True
            word += ch
        else:
            word += ch
        i += 1
    return False


def _split_segments(command: str) -> list[str] | None:
    """Split on unquoted ; & | ( ) ` and newlines; None on unbalanced quotes.

    Splitting on parentheses and backticks exposes the commands inside $(...), <(...), >(...),
    subshells and case arms, so each is classified on its own.
    """
    segments, buf, quote, i = [], [], None, 0
    while i < len(command):
        ch = command[i]
        if quote:
            buf.append(ch)
            if ch == "\\" and quote == '"' and i + 1 < len(command):
                buf.append(command[i + 1])
                i += 1
            elif ch == quote:
                quote = None
        elif ch == "\\" and i + 1 < len(command):
            buf.append(ch + command[i + 1])
            i += 1
        elif ch in "'\"":
            quote = ch
            buf.append(ch)
        elif ch == "&" and ((buf and buf[-1] == ">") or command[i + 1:i + 2] == ">"):
            buf.append(ch)
        elif ch in ";&|\n()`":
            segments.append("".join(buf))
            buf = []
        else:
            buf.append(ch)
        i += 1
    if quote:
        return None
    segments.append("".join(buf))
    segments = [s.strip(" \t") for s in segments]  # only what the shell drops too
    return [s for s in segments if s]


def _name(word: str) -> str:
    # $'rm' parses to "$rm"; treat the expansion as the command it spells
    return posixpath.basename(word.lstrip("$"))


def _long(arg: str, full: str, min_len: int = 3) -> bool:
    """True when arg is `full` or an unambiguous GNU-style prefix of it."""
    opt = arg.split("=", 1)[0]
    return len(opt) >= min_len and full.startswith(opt)


def _skip_opts(argv: list[str], with_value: set[str]) -> list[str]:
    i = 0
    while i < len(argv) and argv[i].startswith("-") and argv[i] != "-":
        if argv[i] == "--":
            return argv[i + 1:]
        i += 2 if argv[i] in with_value else 1
    return argv[i:]


KEYWORDS = {"!", "{", "}", "if", "then", "else", "elif", "do", "while", "until", "builtin",
            "nohup", "command", "time"}
SYNTAX = {"!", "{", "}", "if", "then", "else", "elif", "fi", "do", "done", "while", "until", "for",
          "in", "case", "esac", "function", "select", "time", "[["}  # words only the shell reads
WRAPPER_VALUES = {
    "exec": {"-a"},
    "nice": {"-n", "--adjustment"},
    "timeout": {"-s", "-k", "--signal", "--kill-after"},
    "stdbuf": {"-i", "-o", "-e", "--input", "--output", "--error"},
    "env": {"-u", "-C", "--unset", "--chdir"},
}
WRAPPER_FLAGS = {"exec": {"-c", "-l"}, "nice": set(), "stdbuf": set(),
                 "timeout": {"--foreground", "--preserve-status", "-v", "--verbose"}}


def _wrapper_opts(argv: list[str], values: set[str], flags: set[str]) -> tuple[list[str], bool]:
    """(what follows a wrapper's options, whether one of them is not known exactly)."""
    i, odd = 0, False
    while i < len(argv) and argv[i].startswith("-") and argv[i] != "-":
        a = argv[i]
        if a == "--":
            return argv[i + 1:], odd
        if a in values:
            i += 2
            continue
        joined = (a.split("=", 1)[0] in values if a.startswith("--") else a[:2] in values)
        odd |= not joined and a not in flags  # shortened or clustered: its value is anyone's guess
        i += 1
    return argv[i:], odd
XARGS_VALUES = {"-n", "-I", "-P", "-d", "-L", "-l", "-s", "-E", "-e", "-a", "--max-args",
                "--replace", "--max-procs", "--delimiter", "--max-lines", "--max-chars",
                "--eof", "--arg-file"}
GIT_RISKY_FLAGS = ("--output", "--ext-diff", "--textconv", "--exec", "--upload-pack",
                   "--receive-pack")
GIT_REAL_PREFIXES = {"--text"}  # an option of its own, not short for --textconv
GIT_SAFE_GLOBALS = {"--no-pager", "-P", "--no-optional-locks", "--literal-pathspecs",
                    "--no-replace-objects"}
GIT_GLOBAL_VALUES = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--config-env",
                     "--super-prefix", "--attr-source"}
# what git status, diff, log and show may be given unasked: these options and plain names only
GIT_FLAGS = {"-a", "--text", "-p", "--patch", "-s", "--no-patch", "--stat", "--shortstat",
             "--numstat", "--summary",
             "--name-only", "--name-status", "--oneline", "--graph", "--decorate", "--no-decorate",
             "--all", "--cached", "--staged", "--color", "--no-color", "--no-ext-diff",
             "--no-textconv", "-q", "--quiet", "--short", "-b", "--branch", "--porcelain", "--long",
             "--abbrev-commit", "--no-abbrev", "--reverse", "--first-parent", "--merges",
             "--no-merges", "--no-renames", "-w", "--ignore-all-space", "--word-diff", "--raw",
             "--exit-code", "--left-right", "--date-order", "--topo-order", "--show-stash",
             "--compact-summary", "--minimal", "--patience", "--histogram"}
GIT_VALUES = {"--format", "--pretty", "--date", "--since", "--until", "--after", "--before",
              "--author", "--committer", "--grep", "--max-count", "--skip", "--unified",
              "--abbrev", "--diff-filter", "--stat", "--color", "--word-diff", "--decorate",
              "--diff-algorithm", "--untracked-files", "--porcelain"}
# options that choose commits to walk: a diff, a show or a status given one picks trees by itself
GIT_WALKING = {"--all", "--first-parent", "--merges", "--no-merges", "--reverse", "--graph",
               "--date-order", "--topo-order", "--left-right", "--max-count", "--skip", "--since",
               "--until", "--after", "--before", "--author", "--committer", "--grep"}
_FORMAT_RUNS = re.compile(r"%[-+ ]?[G(]")  # git drops one of - + or a space before the letter
_GIT_COUNT = re.compile(r"-(?:[nU]?[0-9]+)\Z")
_GIT_NAME = re.compile(r"[A-Za-z0-9_@][A-Za-z0-9_./@^~+-]*(?::[A-Za-z0-9_.][A-Za-z0-9_./+-]*)?\Z")


def _git_plain(rest: list[str]) -> bool:
    """Options from the list, counts, and names with no pathspec sign, glob or leading colon."""
    i, names = 0, False
    while i < len(rest):
        a = rest[i]
        if names or not a.startswith("-"):
            # REV^@, REV^! and REV^-n stand for several commits: which ones is git's to say
            if not _GIT_NAME.match(a) or (not names and re.search(r"\^[@!-]", a)):
                return False
        elif a == "--":
            names = True
        elif a == "-n" and rest[i + 1:i + 2] and rest[i + 1].isascii() and rest[i + 1].isdigit():
            i += 1
        elif a.startswith(("--format=", "--pretty=")) and _FORMAT_RUNS.search(a):
            return False  # a signature is checked by a program, and %(describe) runs one
        elif not (a in GIT_FLAGS or _GIT_COUNT.match(a)
                  or ("=" in a and a.split("=", 1)[0] in GIT_VALUES)):
            return False
        i += 1
    return True


_REF_KEY = ("(?:refname|objectname|committerdate|authordate|creatordate|authorname|subject"
            "|upstream|HEAD)")
_BRANCH_SORT = re.compile(rf"--sort=-?(?:version:|v:)?{_REF_KEY}\Z")
_REF_ATOM = re.compile(rf"%\({_REF_KEY}(?::[a-z0-9=,-]+)?\)")


def _branch_value(arg: str) -> bool:
    """--sort or --format on git branch with keys that only read the branches themselves."""
    if arg.startswith("--format="):
        return "%(" not in _REF_ATOM.sub("", arg)
    return bool(_BRANCH_SORT.match(arg))


BRANCH_WRITE_FLAGS = {"-d", "-D", "-m", "-M", "-c", "-C", "-f", "-u", "--delete", "--move",
                      "--copy", "--force", "--set-upstream-to", "--unset-upstream",
                      "--edit-description", "--track", "--no-track", "--create-reflog"}
BRANCH_LIST_FLAGS = {"-a", "--all", "-r", "--remotes", "-v", "-vv", "--verbose", "-l", "--list",
                     "--show-current", "--contains", "--no-contains", "--merged", "--no-merged",
                     "--points-at", "--color", "--no-color", "--column", "--no-column",
                     "-i", "--ignore-case", "--omit-empty"}


_VARIABLE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*\Z")  # the shell's names, not every script's


def _assignment(word: str) -> str | None:
    name = word.split("=", 1)[0]
    return name if "=" in word and _VARIABLE.match(name) else None


def _safe_assignment(name: str) -> bool:
    return name in SAFE_ENV or name.startswith("LC_")


def _unwrap(argv: list[str], depth: int) -> tuple[list[str], Decision | None, bool]:
    """Strip assignments, keywords and wrappers; the flag says an assignment rules out ALLOW."""
    capped = wrapped = False
    while argv:
        word = argv[0]
        var = _assignment(word)
        if wrapped and (var or word in SYNTAX):
            return [], Decision.ASK, capped  # after a wrapper this is a program's name, not syntax
        if var:
            capped |= not _safe_assignment(var)
            argv = argv[1:]
            continue
        name = _name(word)
        if ("/" in word or "$" in word) and (name in KEYWORDS or name in WRAPPER_VALUES
                                             or name == "xargs"):
            capped = True  # /somewhere/env is whatever program lives there, not the wrapper
        if name in KEYWORDS:
            argv = argv[1:]
            if name in ("command", "time", "nohup", "builtin"):
                wrapped = True
                if name == "command" and argv and argv[0] in ("-v", "-V"):
                    return [], Decision.ALLOW, capped
                capped |= bool(argv) and argv[0].startswith("-")  # its option may take a value
                argv = _skip_opts(argv, set())
            continue
        if name == "env":
            rest, assigned, wrapped = argv[1:], False, True
            while rest and (rest[0].startswith("-") or ("=" in rest[0]
                                                        and not rest[0].startswith("="))):
                opt = rest[0]
                if assigned and opt.startswith("-"):
                    return [], Decision.ASK, capped  # after an assignment env runs it as a program
                if opt in ("-S", "--split-string") or opt.startswith(("-S", "--split-string=")):
                    script = (rest[1] if opt in ("-S", "--split-string") and len(rest) > 1
                              else opt.split("=", 1)[-1] if "=" in opt else opt[2:])
                    return [], _never_allow(classify_command(script, depth + 1)), capped
                if opt.startswith("-") and not opt.startswith("--") and "S" in opt[1:]:
                    script = opt[opt.index("S") + 1:] or " ".join(rest[1:2])
                    return [], _never_allow(classify_command(script, depth + 1)), capped
                if opt in ("-u", "--unset"):
                    rest = rest[2:]
                elif opt in ("-i", "-", "--ignore-environment") or opt.startswith("--unset=") or (
                        opt.startswith("-u") and not opt.startswith("--")):
                    rest = rest[1:]
                elif opt.startswith("-"):  # -C, and any option shortened or joined to another
                    return [], Decision.ASK, capped
                else:
                    var, assigned = _assignment(opt), True
                    capped |= not (var and _safe_assignment(var))
                    rest = rest[1:]
            if not rest:  # env with no command prints every variable, keys included
                return [], Decision.ASK, capped
            argv = rest
            continue
        if name in ("exec", "nice", "timeout", "stdbuf"):
            rest, odd = _wrapper_opts(argv[1:], WRAPPER_VALUES[name], WRAPPER_FLAGS[name])
            capped |= odd
            wrapped = True
            if name == "timeout" and rest:
                rest = rest[1:]  # the duration
            argv = rest
            continue
        if name == "xargs":
            rest = _skip_opts(argv[1:], XARGS_VALUES)
            return rest, (None if rest else Decision.ASK), True  # its arguments are unseen
        break
    return argv, None, capped


def _target(word: str) -> str:
    """A word without a redirect in front of it: `<.env` and `2>out` name `.env` and `out`."""
    return re.sub(r"^\d*[<>]+[&|]?", "", word)


RG_SHORT_VALUES = set("ABCEMTdefgjmrt")  # ripgrep's one-letter options that take a value
RG_SHORT_FLAGS = set(".0FHILNPSUVabchilnopqsuvwxz")
RG_LONG_VALUES = frozenset([
    "after-context", "before-context", "color", "colors", "context", "context-separator",
    "dfa-size-limit", "encoding", "engine", "field-context-separator", "field-match-separator",
    "file", "generate", "glob", "hostname-bin", "hyperlink-format", "iglob", "ignore-file",
    "max-columns", "max-count", "max-depth", "max-filesize", "path-separator", "pre",
    "pre-glob", "regex-size-limit", "regexp", "replace", "sort", "sortr", "threads", "type",
    "type-add", "type-clear", "type-not",
])
RG_LONG_FLAGS = frozenset([
    "auto-hybrid-regex", "binary", "block-buffered", "byte-offset", "case-sensitive", "column",
    "count", "count-matches", "crlf", "debug", "files", "files-with-matches",
    "files-without-match", "fixed-strings", "follow", "glob-case-insensitive", "heading",
    "help", "hidden", "ignore-case", "ignore-file-case-insensitive", "include-zero",
    "invert-match", "json", "line-buffered", "line-number", "line-regexp",
    "max-columns-preview", "mmap", "multiline", "multiline-dotall", "null", "null-data",
    "one-file-system", "only-matching", "passthru", "pcre2", "pcre2-version", "pretty", "quiet",
    "search-zip", "smart-case", "sort-files", "stats", "stop-on-nonmatch", "text", "trace",
    "trim", "type-list", "unrestricted", "version", "vimgrep", "with-filename", "word-regexp",
])
_REDIRECT = re.compile(r"^\d*[<>]")


class _Rg(NamedTuple):
    opened: list[str]  # files an option names
    paths: list[str]  # where it searches; none means the folder it runs in
    shorts: set[str]
    names: list[str]
    unsure: bool


def _rg_parse(args: list[str], unsure: bool) -> _Rg:
    """A ripgrep command line read by ripgrep's own rules."""
    pos: list[str] = []
    opened: list[str] = []
    shorts: set[str] = set()
    names: list[str] = []
    no_pattern, i = False, 0  # no_pattern: it came with -e or -f, or the mode takes none
    while i < len(args):
        a = args[i]
        i += 1
        if a == "--":
            pos += args[i:]
            break
        if a.startswith("--"):
            name, eq, value = a[2:].partition("=")
            names.append(name)
            if name in RG_LONG_VALUES:
                if not eq and i < len(args):
                    value = args[i]  # the next word is its value, whatever it looks like
                    i += not unsure
                opened += [value] if name in ("file", "ignore-file") else []
                no_pattern = no_pattern or name in ("regexp", "file")
            elif name == "files":
                no_pattern = True
            elif name not in RG_LONG_FLAGS and not name.startswith("no-"):
                unsure = True  # an option this table does not know may or may not take a value
        elif a.startswith("-") and len(a) > 1:
            for k, c in enumerate(a[1:], 1):
                shorts.add(c)
                if c in RG_SHORT_VALUES:
                    value = a[k + 1:].removeprefix("=")  # one = may join a letter and its value
                    if not a[k + 1:] and i < len(args):
                        value = args[i]
                        i += not unsure
                    opened += [value] if c == "f" else []
                    no_pattern = no_pattern or c in "ef"
                    break
                if c not in RG_SHORT_FLAGS:
                    unsure = True
                    break
        else:
            pos.append(a)
    pos = pos if no_pattern else pos[1:]  # with no option for it, the first one is the pattern
    return _Rg(opened, pos, shorts, names, unsure)


def _trailing(args: list[str]) -> tuple[list[str], list[str], bool]:
    """(the words before the redirects that end the line, those redirects, one elsewhere?)."""
    end = len(args)
    while end and _REDIRECT.match(args[end - 1]) and _target(args[end - 1]):
        end -= 1  # redirects at the end, each one word, cannot shift what an option takes
    return args[:end], args[end:], any(_REDIRECT.match(a) for a in args[:end])


def _path_args(cmd: str, args: list[str]) -> list[str]:
    """Words that may name files a content-reading command will print; never fewer than it opens."""
    # quotes are gone by now, so `<x` may be a redirect or a word: it is looked at as both
    args, tail, unsure = _trailing(args)
    here: list[str] = []
    if cmd == "rg":
        rg = _rg_parse(args, unsure)
        unsure = rg.unsure
        here = [] if rg.paths and not unsure else ["."]  # with no path it searches where it runs
        pos = rg.opened + rg.paths
    elif cmd == "wc":  # a list of names can come from an option: every word and value is looked at
        pos = [w for a in args for w in dict.fromkeys((a, a.split("=", 1)[-1]))]
    else:  # after the first operand some systems read every word as a file, options too
        first = next((k for k, a in enumerate(args) if not a.startswith("-") or a in ("-", "--")),
                     len(args))
        pos = args[first:]
    if unsure:
        pos = list(args)  # nothing is guessed: every word is looked at
    return [w for a in pos + tail for w in dict.fromkeys((a, _target(a))) if w] + here


def _rg_widens(args: list[str], short: set[str], longs: list[str]) -> bool:
    """Whether ripgrep is told to read what it would skip, or to run a program."""
    args, _, unsure = _trailing(args)
    rg = _rg_parse(args, unsure)
    if rg.unsure:  # every letter after a dash and every long word counts, as before
        return bool({"u", "L", ".", "z"} & short) or any(
            a.startswith(RG_WIDENING) or _long(a, "--hidden", 4) or _long(a, "--follow", 4)
            for a in longs)
    return bool({"u", "L", ".", "z"} & rg.shorts) or any(
        n in RG_WIDENING_NAMES or (n.startswith("no-ignore") and n != "no-ignore-messages")
        for n in rg.names)


def _rg_unsure(args: list[str]) -> bool:
    """An option the table does not hold: which word is its value cannot be told."""
    return _rg_parse(_trailing(args)[0], False).unsure


def _never_allow(d: Decision) -> Decision:
    """A script inside a script: denied if it must be, asked about otherwise."""
    return Decision.ASK if d == Decision.ALLOW else d


def _classify_argv(argv: list[str], depth: int) -> Decision:
    argv, early, capped = _unwrap(argv, depth)
    if early is not None:
        return Decision.ASK if capped and early == Decision.ALLOW else early
    if not argv:
        return Decision.ASK if capped else Decision.ALLOW
    d = _classify_core(argv, depth)
    # a path or expansion as the command name can run anything, whatever its basename says
    if d == Decision.ALLOW and (capped or "/" in argv[0] or "$" in argv[0]):
        return Decision.ASK
    return d


def _classify_core(argv: list[str], depth: int) -> Decision:
    cmd, args = _name(argv[0]), argv[1:]
    if cmd in {"mkfs", "wipefs", "shred", "shutdown", "reboot", "poweroff", "halt",
               "fdisk", "parted", "diskutil", "mount", "umount"} or cmd.startswith("mkfs."):
        return Decision.DENY
    if cmd == "dd" and any(a.startswith("of=/dev/") for a in args):
        return Decision.DENY
    if cmd == "find" and "-delete" in args:
        return Decision.DENY
    if cmd in ("sudo", "doas", "su", "pkexec"):
        return Decision.DENY
    if cmd == "eval":
        return _never_allow(classify_command(" ".join(args), depth + 1))
    if cmd in SHELLS:
        i = 0
        while i < len(args) and args[i].startswith("-") and args[i] != "--":
            if args[i] in ("-o", "+o", "-O", "+O"):
                i += 2
                continue
            if not args[i].startswith("--") and "c" in args[i][1:]:
                rest = [a for a in args[i + 1:] if not a.startswith("-")]
                return (_never_allow(classify_command(rest[0], depth + 1)) if rest
                        else Decision.ASK)
            i += 1
        return Decision.ASK
    short = {c for a in args if a.startswith("-") and not a.startswith("--") for c in a[1:]}
    longs = [a for a in args if a.startswith("--") and a != "--"]
    if cmd == "rm":
        recursive = bool({"r", "R"} & short) or any(_long(a, "--recursive") for a in longs)
        force = "f" in short or any(_long(a, "--force") for a in longs)
        critical = {"/", "~", "$HOME", "${HOME}", os.path.expanduser("~"), "/root",
                    "/home", "/Users", "/workspace", ".", "..", "*"}
        for target in args:
            path = posixpath.normpath(target.removesuffix("/*"))
            if path in critical or target == "/*":
                return Decision.DENY
        return Decision.DENY if recursive and force else Decision.ASK
    if cmd in ("chmod", "chown", "chgrp") and ("R" in short or any(
            _long(a, "--recursive", 4) for a in longs)):
        return Decision.DENY
    if cmd == "git":
        return _classify_git(args)
    if cmd == "rg" and (_rg_widens(args, short, longs) or _rg_unsure(args)):
        return Decision.ASK
    if cmd == "wc" and any(a.startswith("--f") for a in longs):
        return Decision.ASK  # a file of names: what they name is not looked at
    if cmd == "ls" and ({"R", "L", "H"} & short or any(a not in LS_LONG for a in longs)):
        return Decision.ASK  # it would go into folders, or through links, nobody looked at
    if cmd in CONTENT_READERS and any(could_be_sensitive(a) for a in _path_args(cmd, args)):
        return Decision.ASK
    if cmd in ALLOWED_COMMANDS:
        return Decision.ALLOW
    return Decision.ASK


def _git_risky(arg: str) -> bool:
    """An option that names a program or a file to write, also shortened as git allows."""
    if not arg.startswith("--"):
        return False
    opt = arg.split("=", 1)[0]
    if opt.startswith(GIT_RISKY_FLAGS):
        return True
    return (len(opt) >= 4 and opt not in GIT_REAL_PREFIXES
            and any(f.startswith(opt) for f in GIT_RISKY_FLAGS))


def runs(command: str, program: str) -> bool:
    """Whether any part of a command is this program, which takes settings from where it runs."""
    for words in _commands(command):
        argv, _, _ = _unwrap(words, 0)
        if argv and _name(argv[0]) == program:
            return True
    return False


_GIT_PATCH = re.compile(r"(?:-p|--patch|-U[0-9]+|--unified=.*|--word-diff(?:=.*)?)\Z")
GIT_NO_PATCH = {"--stat", "--shortstat", "--numstat", "--summary", "--name-only", "--name-status",
                "--compact-summary", "--raw", "-s", "--no-patch", "-q", "--quiet"}
# options that only shape what git prints: every other one may choose commits or files, and is kept
GIT_SHAPING = GIT_NO_PATCH | {
    "-p", "--patch", "--word-diff", "--exit-code", "--oneline", "--decorate", "--no-decorate",
    "--color", "--left-right", "--abbrev-commit", "--no-abbrev", "-v", "--verbose"}
GIT_SHAPING_VALUES = {"--format", "--pretty", "--date", "--unified", "--abbrev", "--stat",
                      "--color", "--word-diff", "--decorate", "--diff-algorithm"}


def _secret_pathspecs() -> list[str]:
    """The secret names as git reads them anywhere in a tree, in any case of letters."""
    # from the top of the tree wherever the command runs; a folder's name may be a file's too
    return [f":(top,glob,icase)**/{pat}" for pat in (
        *SENSITIVE_PATTERNS, *(x for d in sorted(SENSITIVE_DIRS) for x in (d, f"{d}/**")))]


def _commit_or_none(git: str, word: str) -> str:
    return (f"{{ ! {git} rev-parse -q --verify {shlex.quote(word + '^{object}')} >/dev/null || "
            f"{git} rev-parse -q --verify {shlex.quote(word + '^{commit}')} >/dev/null; }}")


def git_probes(command: str) -> list[tuple[str, bool]]:
    """Questions put to git before it prints files it picks itself, and whether any answer asks."""
    out: list[tuple[str, bool]] = []
    q = shlex.quote
    for words in _commands(command):
        k = 1
        while k < len(words) and words[k] in GIT_SAFE_GLOBALS:
            k += 1
        globals_, rest = words[1:k], words[k:]
        if words[:1] != ["git"] or rest[:1] not in (["diff"], ["show"], ["log"]):
            continue
        sub, rest = rest[0], rest[1:]
        quiet = not any(_GIT_PATCH.match(a) for a in rest) and (
            sub == "log" or any(a.split("=", 1)[0] in GIT_NO_PATCH for a in rest))
        cut = rest.index("--") if "--" in rest else len(rest)
        words_ = [a for i, a in enumerate(rest[:cut])
                  if not a.startswith("-") and rest[i - 1:i] != ["-n"]]
        named = [a for a in words_ if ":" not in a]  # REV:path is a file named as written
        git = " ".join(["git", *globals_])
        ends = [e for a in named for e in re.split(r"\.\.\.?", a) if e]
        # a word is a commit or nothing git holds: a tree or one file's bytes has no path to look at
        blobs = [_commit_or_none(git, e) for e in ends]
        # REV:path is looked at by its path, so REV is a commit: under a tree the path starts lower
        blobs += [f"{git} rev-parse -q --verify {q(a.split(':', 1)[0] + '^{commit}')} >/dev/null"
                  for a in words_ if ":" in a]
        if sub == "diff" and not quiet and len(words_) > 2:
            out.append(("false", True))  # several trees at once: a rename shows under one name only
            continue
        if sub == "diff":
            if not quiet:  # two trees side by side: the same question, for names, both of a rename
                keep = [a for i, a in enumerate(rest) if i >= cut or not a.startswith("-") or not (
                    a in GIT_SHAPING or re.match(r"-U[0-9]+\Z", a)
                    or ("=" in a and a.split("=", 1)[0] in GIT_SHAPING_VALUES))]
                ask = " ".join([git, "diff", "--name-status", "-z", *map(q, keep)])
                out.append((" && ".join([*blobs, ask]), False))
            continue
        if sub == "show" and "--all" in rest:
            out.append(("false", True))  # every ref, and a ref may stand for a file's bytes
            continue
        if sub == "show":  # REV:path is a file or a folder, unless it is a submodule's commit
            blobs += [f'case "$({git} cat-file -t {q(a)} 2>/dev/null)" in blob|tree|"") ;; '
                      "*) false;; esac" for a in words_ if ":" in a]
        if sub == "show" and not words_:
            blobs = [_commit_or_none(git, "HEAD")]  # what it shows then
        steps = blobs if sub == "show" else []
        if not quiet and (sub == "log" or named or not words_):
            # which commits a walk prints is not guessed: has any commit at all held a secret?
            # a word is a commit, or a path that is there; what git would expand otherwise is asked
            loop = (f"for r in {' '.join(map(q, ends))}; do if {git} rev-parse -q --verify "
                    '"$r^{commit}" >/dev/null; then set -- "$@" "$r"; '
                    'elif [ ! -e "$r" ]; then exit 3; fi; done; ') if ends else ""
            plain = " ".join(["git", *(g for g in globals_ if g != "--literal-pathspecs")])
            steps = [*steps, f"{{ set --; {loop}GIT_LITERAL_PATHSPECS=0 {plain} log --all "
                             f'--full-history -1 --format=%H "$@" -- '
                             f"{' '.join(map(q, _secret_pathspecs()))}; }}"]
        if steps:
            out.append((" && ".join(steps), True))
    return out


def _classify_git(args: list[str]) -> Decision:
    i, risky_global = 0, False
    while i < len(args) and args[i].startswith("-"):
        a = args[i]
        if a not in GIT_SAFE_GLOBALS:
            # -c, -ckey=value, --config-env, --exec-path, -C, --git-dir: config or programs to run
            risky_global = True
        i += 2 if a in GIT_GLOBAL_VALUES else 1
    if i >= len(args):
        return Decision.ASK
    sub, rest = args[i], args[i + 1:]
    if sub in ("show", "diff", "log") and any(could_be_sensitive(a) for a in rest
                                              if not a.startswith("-")):
        return Decision.ASK
    if sub == "push":
        return Decision.DENY
    if sub == "reset" and any(_long(a, "--hard", 4) for a in rest):
        return Decision.DENY
    if risky_global or sub not in ALLOWED_GIT:
        return Decision.ASK
    if any(_git_risky(a) for a in rest):
        return Decision.ASK
    if sub == "branch":
        flags = [a.split("=", 1)[0] for a in rest if a.startswith("-")]
        if any(f in BRANCH_WRITE_FLAGS for f in flags):
            return Decision.ASK
        positional = [a for a in rest if not a.startswith("-")]
        if positional and rest[0] not in ("-l", "--list"):
            return Decision.ASK  # `git branch NAME` creates a branch; --list said first is a list
        if any(not _branch_value(a) if a.startswith(("--sort", "--format"))
               else a.split("=", 1)[0] not in BRANCH_LIST_FLAGS
               for a in rest if a.startswith("-")):
            return Decision.ASK
    return Decision.ALLOW


def _writes_file(segment: str) -> bool:
    try:
        lex = shlex.shlex(segment, posix=True, punctuation_chars=True)
        tokens = list(lex)
    except ValueError:
        return True
    for i, tok in enumerate(tokens):
        if tok in (">", ">>", ">|", "&>", ">&", "&>>", "<>"):
            target = tokens[i + 1] if i + 1 < len(tokens) else ""
            if target == "/dev/null":
                continue
            # only >&N or >&- duplicates a descriptor; `> 2` writes a file named 2
            if tok == ">&" and (target.isdigit() or target == "-"):
                continue
            return True
    return False


def _words(segment: str) -> list[str]:
    """A command's words as the shell splits them: only an unquoted # at a word's start comments."""
    quote, i, start = None, 0, True
    while i < len(segment):
        ch = segment[i]
        if quote:
            if ch == "\\" and quote == '"':
                i += 1
            elif ch == quote:
                quote = None
        elif ch == "\\":
            i += 1
        elif ch in "'\"":
            quote = ch
        elif ch == "#" and start:
            segment = segment[:i]
            break
        start = ch.isspace()
        i += 1
    return shlex.split(segment, comments=False)


class _Lexed(NamedTuple):
    words: list[str]
    glob: bool  # an unquoted * or ?: the shell may make several words of that one


_BARE = frozenset("_-./+,:=@%")
_AFTER_DOLLAR = ('"', " ", "\t", "|", ")")  # after these a $ in double quotes is itself
# one plain digit at most: a longer number, another script's digit or &> is read differently
_QUIET = re.compile(r"(?:[0-9]?>>?[ \t]*/dev/null|[0-9]?>&[0-9])(?=[ \t]|$)")


def _printable(text: str) -> bool:
    return all((ch >= " " and ch != "\x7f") or ch == "\t" for ch in text)


def _lex(segment: str) -> _Lexed | None:
    """A command's words, when every character is one the shell and these rules read alike."""
    words: list[str] = []
    cur: list[str] = []
    started, glob, i, n = False, False, 0, len(segment)
    while i < n:
        ch = segment[i]
        quiet = None if started else _QUIET.match(segment, i)
        if ch in " \t":
            if started:
                words.append("".join(cur))
                cur, started = [], False
        elif quiet:
            i = quiet.end() - 1  # output thrown away, or one stream joined to another
        elif ch == "'":
            j = segment.find("'", i + 1)
            if j < 0 or not _printable(segment[i + 1:j]):
                return None
            cur.append(segment[i + 1:j])
            started, i = True, j
        elif ch == '"':
            j = i + 1
            while j < n and segment[j] != '"':
                c = segment[j]
                # inside these quotes the shell still reads $, a backtick and some backslashes
                if c == "`" or not _printable(c) or (
                        c == "$" and segment[j + 1:j + 2] not in _AFTER_DOLLAR) or (
                        c == "\\" and segment[j + 1:j + 2] in ("$", "`", '"', "\\", "")):
                    return None
                j += 1
            if j >= n:
                return None
            cur.append(segment[i + 1:j])
            started, i = True, j
        elif ch.isalnum() or ch in _BARE or (ch in "~^" and "".join(cur)[-1:].isalnum()):
            cur.append(ch)
            started = True
        elif ch == "$" and segment[i + 1:i + 2] in ("", " ", "\t"):
            cur.append(ch)  # the end of a pattern, not a name to look up
            started = True
        elif ch in "*?":
            cur.append(ch)
            started = glob = True
        elif ch == "!" and not started and segment[i + 1:i + 2] in (" ", "\t"):
            words.append(ch)
        else:
            return None  # a backslash, #, $, <, a bracket, a brace, a control character, ...
        i += 1
    if started:
        words.append("".join(cur))
    return _Lexed(words, glob)


def _pieces(command: str) -> list[str] | None:
    """The line cut at | || && ; and line ends outside quotes; None where a cut is not plain."""
    out, start, quote, i, n = [], 0, None, 0, len(command)
    while i < n:
        ch = command[i]
        if quote:
            if ch == "\\" and quote == '"':
                i += 1
            elif ch == quote:
                quote = None
        elif ch in "'\"":
            quote = ch
        elif ch == "\\":
            return None
        elif ch in ";\n|" or command.startswith("&&", i):
            out.append(command[start:i])
            i += 2 if command.startswith(("&&", "||"), i) else 1
            start = i
            continue
        i += 1
    if quote:
        return None
    return [p.strip(" \t") for p in [*out, command[start:]]]


def _exact(command: str) -> list[_Lexed] | None:
    """Every command of a line as the shell reads it; None when any character is read otherwise."""
    pieces = _pieces(command)
    lexed = [_lex(p) for p in pieces or [] if p]
    return None if pieces is None or None in lexed else lexed


def _plain(words: list[str]) -> bool:
    """A listed command named as it is, or `command -v` asking where one lives."""
    if words[:1] == ["command"] and words[1:2] in (["-v"], ["-V"]):
        return not any(w.startswith("-") for w in words[2:])
    if words[:1] == ["git"]:  # an option off the list, or a name git reads as more than a name
        rest = [w for w in words[1:] if w not in GIT_SAFE_GLOBALS]
        if rest[:1] != ["log"] and any(
                a == "-n" or a.split("=", 1)[0] in GIT_WALKING or re.match(r"-n?[0-9]+\Z", a)
                for a in rest[1:] if a.startswith("-")):
            return False  # which commits to walk is a question for log alone
        cut = rest.index("--") if "--" in rest else len(rest)
        if rest[:1] == ["log"] and any(":" in a for a in rest[1:cut] if not a.startswith("-")):
            return False  # REV:path is no commit to walk from, unless it is a submodule's
        return rest[:1] == ["branch"] or _git_plain(rest[1:])
    return bool(words) and words[0] in ALLOWED_COMMANDS


def _strict(command: str, depth: int) -> Decision:
    exact = _exact(command)
    if exact is None:
        return Decision.ASK  # not read exactly, so never run unasked
    worst = Decision.ALLOW
    for lexed in exact:
        d = _classify_argv(list(lexed.words), depth)
        # a glob's matches are not known here, and behind a wrapper, an assignment or a keyword
        # the program and its words are the wrapper's business: only a plain command runs unasked
        if d == Decision.ALLOW and (lexed.glob or not _plain(lexed.words)):
            d = Decision.ASK
        worst = max(worst, d, key=_RANK.get)
    return worst


def _commands(command: str) -> list[list[str]]:
    """The words of each command: exact where the line is plain, the loose reading otherwise."""
    exact = _exact(command)
    if exact is not None:
        return [lexed.words for lexed in exact]
    out = []
    for seg in _split_segments(command) or []:
        try:
            out.append(_words(seg))
        except ValueError:
            continue
    return out


_RANK = {Decision.ALLOW: 0, Decision.ASK: 1, Decision.DENY: 2}


def classify_command(command: str, depth: int = 0) -> Decision:
    if re.search(r":\s*\(\s*\)\s*\{\s*:\s*\|\s*:", command):
        return Decision.DENY
    if depth > 6 or "\\\n" in command:  # a line carried on by a backslash is not read here: ask
        return Decision.ASK
    segments = _split_segments(command)
    if segments is None:
        return Decision.ASK
    decisions = []
    for seg in segments:
        try:
            argv = _words(seg)
        except ValueError:
            decisions.append(Decision.ASK)
            continue
        d = _classify_argv(argv, depth)  # the loose reading still finds what is never run
        if d == Decision.ALLOW and _writes_file(seg):
            d = Decision.ASK
        decisions.append(d)
    decisions.append(_strict(command, depth))
    if Decision.DENY in decisions:
        return Decision.DENY
    if (all(d == Decision.ALLOW for d in decisions) and not _opaque_expansion(command)
            and not _expands(command) and not _glued_redirect(command)):
        return Decision.ALLOW
    return Decision.ASK


def read_targets(command: str) -> list[tuple[str, bool]]:
    """(path or glob, searched recursively) for content readers, for a filesystem-aware check."""
    out: list[tuple[str, bool]] = []
    for seg in _commands(command):
        argv, _, _ = _unwrap(seg, 0)
        if not argv:
            continue
        cmd, args = _name(argv[0]), argv[1:]
        if cmd == "git":  # a name after a colon, an option's value after = or glued to its letter
            words = [w for a in args for w in (
                [a.split("=", 1)[-1], a[2:]] if a.startswith("-") else [a.rsplit(":", 1)[-1]])]
        elif cmd in CONTENT_READERS:
            words = _path_args(cmd, args)
        elif cmd == "ls":
            words = [a for a in args if a != "--"]  # a name may be a link that leads out
        else:
            continue
        for w in words:
            if w:  # the word as written too: inside quotes a brace or a $ is part of a name
                out += [(b, cmd == "rg") for b in dict.fromkeys([*_braces(w), w])]
    return out


def far_paths(command: str) -> list[str]:
    """Words that name a place by an absolute, home or parent path: maybe outside the workspace."""
    out: list[str] = []
    for words in _commands(command):
        for w in words:
            # the word, an option's value (--git-dir=/x) and a redirect's target (<~/f, 2>/f)
            for part in {w, w.split("=", 1)[-1], w.lstrip("0123456789<>&|")}:
                for b in dict.fromkeys([*_braces(part), part]):
                    if b.startswith(("/", "~")) or ".." in b.split("/"):
                        out.append(b)
    return out


def installs(command: str) -> bool:
    return bool(re.search(
        r"\b(?:apt(?:-get)?|apk|yum|dnf|brew|pip[0-9.]*|npm|pnpm|yarn|bun|uv|go|cargo|"
        r"poetry|gem|composer|rustup|conda|dotnet)\b[^;&|\n]*?\b"
        r"(?:install|add|i|ci|sync|update|upgrade|get|download|restore|fetch)\b|"
        r"\b(?:npx|curl|wget|pipx|yarn|uvx)\b", command))


def tty_approval(kind: str, detail: str) -> bool:
    tty = open_terminal()
    try:
        if tty is None:
            raise OSError("no terminal")
        with tty:
            tty.write(f"\n[harness] approve {kind}?\n{detail}\n[y/N] ")
            return tty.readline().strip().lower() in ("y", "yes")
    except OSError:
        print(f"[harness] no terminal to approve {kind}; denying", file=sys.stderr)
        return False


class PermissionManager:
    def __init__(self, approval: Approval, callback: ApprovalCallback | None = None):
        self.approval = Approval(approval)
        self.callback = callback or tty_approval
        self.log: list[dict] = []
        self._lock = threading.Lock()

    def ask(self, kind: str, detail: str) -> bool:
        return self._ask(kind, detail)

    def _ask(self, kind: str, detail: str) -> bool:
        with self._lock:
            if self.approval == Approval.AUTO:
                ok = True
            elif self.approval == Approval.DENY:
                ok = False
            else:
                ok = bool(self.callback(kind, detail))
            self.log.append({"kind": kind, "detail": detail[:500], "approved": ok})
            return ok

    def authorize(self, kind: str, detail: str) -> None:
        if not self._ask(kind, detail):
            raise PermissionDenied(f"permission denied by the user: {kind}")

    def authorize_bash(self, command: str, cwd: str = "") -> Decision:
        decision = classify_command(command)
        if decision == Decision.DENY:
            self.log.append({"kind": "bash", "detail": command[:500], "approved": False,
                             "rule": "deny-list"})
            raise PermissionDenied(
                "permission denied: destructive command blocked by the permission layer "
                "(rm -rf, sudo, git push, git reset --hard, chmod -R, chown -R are never approved)")
        if decision == Decision.ASK:
            detail = f"Working directory: {cwd}\n{command}" if cwd else command
            self.authorize("install dependencies" if installs(command) else "bash", detail)
        return decision


def default_callback() -> ApprovalCallback:
    return tty_approval if os.isatty(0) else (lambda kind, detail: False)
