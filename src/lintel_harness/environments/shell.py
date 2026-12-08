"""Environment whose filesystem is reached only through a POSIX shell (containers, Harbor)."""

from __future__ import annotations

import base64
import posixpath
import re
import shlex
import uuid
from abc import abstractmethod

from .base import IGNORED_DIRS, Entry, Environment, ExecResult, Stat, is_ignored

_CHUNK = 96_000

_REALPATH = r"""p=$1; rest=""
while [ ! -e "$p" ] && [ ! -L "$p" ] && [ "$p" != "/" ]; do
  rest="/$(basename "$p")$rest"; p=$(dirname "$p")
done
if [ -d "$p" ]; then r=$(cd -P -- "$p" && pwd -P)
else d=$(cd -P -- "$(dirname "$p")" && pwd -P); r="$d/$(basename "$p")"
  if [ -L "$p" ]; then t=$(readlink -f "$p" 2>/dev/null) && [ -n "$t" ] && r=$t; fi
fi
printf '%s%s' "${r%/}" "$rest"
"""

# one shell: resolve, check it is inside, enter its folder, read a regular file that is no link
_READ = r"""root=$(cd -P -- "$1" && pwd -P) || exit 97
p=$(sh -c "$3" _ "$2") || exit 97
case "$p" in "${root%/}"/*) ;; *) echo "$2 resolves outside the workspace" >&2; exit 97;; esac
d=$(dirname "$p"); n=$(basename "$p")
cd -P -- "$d" && [ "$(pwd -P)" = "$d" ] && [ -f "./$n" ] && [ ! -L "./$n" ] || {
  echo "$2 is not a regular file" >&2; exit 97; }
if [ "$4" -ge 0 ]; then head -c "$4" "./$n" | base64; else base64 < "./$n"; fi
"""

# enter the folder, check where that landed, and only then search it as "."
_SEARCH_IN = r"""fail() { echo "$1" >&3; echo "__rc=97" >&3; exit 97; }
root=$(cd -P -- "$1" 2>/dev/null && pwd -P) && cd -P -- "$2" 2>/dev/null || fail "cannot open $2"
case "$(pwd -P)/" in "${root%/}"/*) ;; *) fail "$2 resolves outside the workspace";; esac
"""

_ERE_ESCAPES = {"\\d": "[0-9]", "\\D": "[^0-9]", "\\w": "[[:alnum:]_]", "\\W": "[^[:alnum:]_]",
                "\\s": "[[:space:]]", "\\S": "[^[:space:]]"}


def ere(pattern: str) -> str:
    """Translate common Perl escapes (outside bracket expressions) for grep -E."""
    out, i, in_class = [], 0, False
    while i < len(pattern):
        two = pattern[i:i + 2]
        if two.startswith("\\") and len(two) == 2:
            out.append(two if in_class else _ERE_ESCAPES.get(two, two))
            i += 2
            continue
        ch = pattern[i]
        # GNU grep takes a Perl group and finds nothing, where BSD grep refuses it
        if ch == "(" and not in_class and pattern[i + 1:i + 2] == "?":
            raise ValueError("this search has no (?...) groups or lookarounds; write the pattern "
                             "without them")
        if ch == "[" and not in_class:
            in_class = True
        elif ch == "]" and in_class:
            in_class = False
        out.append(ch)
        i += 1
    return "".join(out)


_PRUNE = " -o ".join(f"-name {shlex.quote(d)}" for d in IGNORED_DIRS)


class ShellEnvironment(Environment):
    """Implements file operations on top of `_run`, a raw shell executor."""

    host_network = False  # containers have their own localhost and private network
    supports_stdin = False  # backends whose _run accepts stdin= get single-call file writes

    def __init__(self, root: str):
        self.root = root
        self._commands: dict[str, bool] = {}
        self._gnu_stat: bool | None = None
        self._grep_null: bool | None = None

    @abstractmethod
    def _run(self, command: str, cwd: str | None, timeout: int,
             bounded: bool = False) -> ExecResult:
        """bounded caps captured output; only agent commands use it, file transfers never do."""

    def exec(self, command: str, cwd: str | None = None, timeout: int = 120) -> ExecResult:
        if self.has_command("timeout"):
            wrapped = f"timeout -k 5 {max(1, int(timeout))} /bin/sh -c {shlex.quote(command)}"
            r = self._run(wrapped, cwd or self.root, timeout + 30, bounded=True)
            if r.exit_code in (124, 137) and not r.timed_out:
                r.timed_out = True
                self._after_timeout(r)  # timeout(1) kills its child, not detached descendants
            return r
        return self._run(command, cwd or self.root, timeout, bounded=True)

    def _after_timeout(self, r: ExecResult) -> None:
        """Hook for backends that can kill everything a timed-out command left behind."""

    def _check(self, command: str, timeout: int = 60, stdin: bytes | None = None) -> ExecResult:
        r = self._run(command, self.root, timeout, stdin=stdin) if stdin is not None else \
            self._run(command, self.root, timeout)
        if r.exit_code != 0:
            raise OSError(r.stderr.strip() or f"command failed ({r.exit_code})")
        return r

    def has_command(self, name: str) -> bool:
        if name not in self._commands:
            r = self._run(f"command -v {shlex.quote(name)} >/dev/null 2>&1", self.root, 15)
            self._commands[name] = r.exit_code == 0
        return self._commands[name]

    def read_bytes(self, path: str) -> bytes:
        return self._read(path, -1)

    def read_capped(self, path: str, limit: int) -> bytes:
        return self._read(path, limit + 1)

    def _read(self, path: str, most: int) -> bytes:
        args = " ".join(shlex.quote(a) for a in (self.root, path, _REALPATH, str(most)))
        r = self._check(f"sh -c {shlex.quote(_READ)} _ {args}")
        return base64.b64decode("".join(r.stdout.split()))

    def write_bytes(self, path: str, data: bytes) -> None:
        """Temp file in the target's folder, renamed over it; a failure leaves the target intact."""
        real = self.realpath(path)
        root = self.realpath(self.root).rstrip("/")
        if not real.startswith(root + "/"):
            raise PermissionError(f"{path} resolves outside the workspace")
        rel_dir = posixpath.relpath(posixpath.dirname(real), root)
        name = posixpath.basename(real)
        tmp = f".{name}.lintel-{uuid.uuid4().hex[:8]}"
        qn, qt = shlex.quote("./" + name), shlex.quote("./" + tmp)
        # walk down from the root one checked folder at a time; no step can leave the workspace
        qr = shlex.quote(root)
        steps, cur = [f'cd -P -- {qr} && [ "$(pwd -P)" = {qr} ]'], root
        for part in ([] if rel_dir == "." else rel_dir.split("/")):
            cur, qp = f"{cur}/{part}", shlex.quote("./" + part)
            steps.append(f'{{ [ -d {qp} ] || mkdir {qp}; }} && cd -P -- {qp} && '
                         f'[ "$(pwd -P)" = {shlex.quote(cur)} ]')
        enter = (" && ".join(steps) + " || { echo 'the target directory changed during the "
                 "write' >&2; exit 97; }; ")
        # only after the content arrived intact: keep the old mode (best effort), then rename
        keep_mode = (f"{{ if [ -f {qn} ] && [ ! -L {qt} ]; then m=$(stat -L -c %a {qn} 2>/dev/null"
                     f" || stat -L -f %Lp {qn} 2>/dev/null); [ -n \"$m\" ] && chmod \"$m\" {qt}"
                     f" || true; fi; }} && [ ! -L {qt} ] && mv -f {qt} {qn}")
        enc = base64.b64encode(data)
        try:
            if self.supports_stdin:  # one shell, one open: nothing to swap between calls
                self._check(enter + f"(set -C; base64 -d > {qt}) && " + keep_mode, stdin=enc)
                return
            ours = (f"[ -f {qt} ] && [ ! -L {qt} ] || "
                    "{ echo 'the temporary file was replaced during the write' >&2; exit 98; }; ")
            self._check(enter + f"(set -C; : > {qt})")
            text = enc.decode()
            for i in range(0, len(text), _CHUNK):
                self._check(enter + ours + f"printf '%s' {shlex.quote(text[i:i + _CHUNK])} | "
                            f"base64 -d >> {qt}")
            self._check(enter + ours.rstrip("; ") + " && " + keep_mode)
        except OSError:
            self._run(enter + f"rm -f {qt}", self.root, 30)
            raise

    def stat(self, path: str) -> Stat | None:
        q = shlex.quote(path)
        r = self._run(
            f'if [ -L {q} ]; then l=1; else l=0; fi; '
            f'if [ -d {q} ]; then echo "d $l 0"; elif [ -f {q} ]; then echo "f $l $(wc -c < {q})"; '
            # a pipe or a device is there but is no file: counting its bytes would never end
            f'elif [ -e {q} ]; then echo "o $l 0"; '
            f'elif [ "$l" = 1 ]; then echo "b 1 0"; else echo n; fi',
            self.root, 30)
        parts = r.stdout.split()
        if not parts or parts[0] == "n":
            return None
        kind, link, size = parts[0], parts[1] == "1", int(parts[2])
        return Stat(is_dir=kind == "d", is_file=kind == "f", size=size, is_symlink=link)

    def realpath(self, path: str) -> str:
        r = self._check(f"sh -c {shlex.quote(_REALPATH)} _ {shlex.quote(path)}")
        return r.stdout or "/"

    def files_under(self, path: str, limit: int = 200_000) -> list[str] | None:
        find = "find . -mindepth 1 ! -type d"  # counted first, so nothing is cut mid-name
        r = self._check(f'cd -- {shlex.quote(path)} && if [ "$({find} | head -n {limit + 1} '
                        f'| wc -l)" -gt {limit} ]; then printf "\\001"; else {find} -print0; fi')
        if r.stdout.startswith("\x01"):
            return None
        return [n[2:] for n in r.stdout.split("\0") if n.startswith("./")]

    def list_tree(self, path: str, recursive: bool) -> list[Entry]:
        q = shlex.quote(path)
        depth = "" if recursive else "-maxdepth 1"
        if self._gnu_stat is None:
            self._gnu_stat = self._run("stat -c %s / >/dev/null 2>&1", self.root, 15).exit_code == 0
        sizes = ("-exec stat -c 'f %s %n' {} +" if self._gnu_stat else
                 "-exec sh -c 'for f; do if [ -f \"$f\" ]; then n=$(($(wc -c < \"$f\"))); "
                 "else n=0; fi; printf \"f %s %s\\n\" \"$n\" \"$f\"; done' _ {} +")
        cmd = (f"cd {q} && find . -mindepth 1 {depth} \\( {_PRUNE} \\) -prune -o -type d -print"
               f" | sed 's/^/d /'; cd {q} && find . -mindepth 1 {depth} \\( {_PRUNE} \\) -prune"
               f" -o ! -type d {sizes}")
        r = self._run(cmd, self.root, 120)
        out = []
        for line in r.stdout.splitlines():
            if line.startswith("d "):
                rel = line[2:]
                is_dir, size = True, 0
            elif line.startswith("f "):
                _, size_s, rel = line.split(" ", 2)
                is_dir, size = False, int(size_s)
            else:
                continue
            rel = rel[2:] if rel.startswith("./") else rel
            if rel and not is_ignored(rel):
                out.append(Entry(rel, is_dir, size))
        return out

    def grep(self, query: str, path: str, include: str | None, case_sensitive: bool,
             max_matches: int) -> list[str] | None:
        st = self.stat(path)
        if st is None or not st.is_dir:
            return None  # a single file is read by the harness itself, through one checked read
        if self.has_command("rg"):
            args = ["rg", "--line-number", "--with-filename", "--no-heading", "--color", "never",
                    "--null", "--max-filesize", "10M", "--hidden", "--sort", "path"]
            for d in IGNORED_DIRS:
                args += ["--glob", f"!{d}"]
            if include:
                args += ["--glob", include]
            args += ["--regexp", query if case_sensitive else f"(?i){query}", "--", "."]
        else:
            if self._grep_null is None:
                # this grep must end a file name with NUL and this sort must split on it
                probe = ("printf 'b\\n' | grep --null -H b - >/dev/null 2>&1 && "
                         "printf 'a\\00010:\\na\\0002:\\n' | LC_ALL=C sort -t '\\0' -k1,1 -k2,2n "
                         "2>/dev/null | head -n 1 | tr -d '\\000' | grep -q '^a2:'")
                self._grep_null = self._run(probe, self.root, 15).exit_code == 0
            if not self._grep_null:
                return None
            args = ["grep", "-rnHIE", "--null"]
            if not case_sensitive:
                args.append("-i")
            for d in IGNORED_DIRS:
                args.append(f"--exclude-dir={d}")
            if include:
                args.append(f"--include={include}")
            args += ["-e", ere(query), "--", "."]
        inner = " ".join(shlex.quote(a) for a in args)
        # grep walks in directory order, so sort before truncating to keep results reproducible
        order = "" if args[0] == "rg" else " | LC_ALL=C sort -t '\\0' -k1,1 -k2,2n"
        # keep the search tool's own exit status, which `| head` would otherwise hide
        script = shlex.quote(_SEARCH_IN + inner + ' 2>&3; echo "__rc=$?" >&3')
        cmd = (f"{{ sh -c {script} _ {shlex.quote(self.root)} {shlex.quote(path)}; }} 3>&2{order}"
               f" | head -n {int(max_matches)}")
        r = self._run(cmd, self.root, 120)
        m = re.search(r"__rc=(\d+)", r.stderr)
        rc = int(m.group(1)) if m else r.exit_code
        if rc not in (0, 1, 141) and not r.stdout:
            err = re.sub(r"__rc=\d+\n?", "", r.stderr).strip()
            raise ValueError(err or f"search failed (exit {rc})")
        base = path.rstrip("/")
        return [f"{base}/{ln[2:]}" if ln.startswith("./") else ln
                for ln in r.stdout.split("\n") if ln][:max_matches]
