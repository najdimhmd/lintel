from __future__ import annotations

import http.server
import os
import shutil
import socket
import subprocess
import threading
import time
from pathlib import Path
from typing import ClassVar

import pytest
from conftest import LocalShellEnvironment, make_ctx

from lintel_harness.config import Approval, HarnessConfig
from lintel_harness.environments import LocalEnvironment
from lintel_harness.tools import build_tools, web
from lintel_harness.tools.base import run_tool

TOOLS = {t.name: t for t in build_tools(HarnessConfig())}


def call(ctx, name: str, **args):
    return run_tool(TOOLS[name], name, args, None, None, ctx, list(TOOLS))


def script(path: Path, body: str) -> None:
    path.write_text(f"#!/bin/sh\n{body}\n")
    path.chmod(0o755)


# F4: in deny mode nothing that writes may run, so check the filesystem, not the classifier

ESCAPES = [
    'cat "$(touch {m})"', 'cat "`touch {m}`"', 'cat "$(echo "$(touch {m})")"',
    'ls "$[$(touch {m})]"', "sh -c 'cat \"$(touch {m})\"'", "./cat {m}", "cat=touch; $cat {m}",
    "PATH=.:$PATH cat {m}", "cat a.txt 1<>{m}", "rg --pre ./pre x a.txt",
    "GIT_EXTERNAL_DIFF=./ext git diff",
]


@pytest.mark.parametrize("cmd", ESCAPES)
def test_f4_deny_mode_never_runs_hidden_writes(ws: Path, cmd: str):
    marker = ws.parent / "marker"
    (ws / "a.txt").write_text("a\n")
    script(ws / "cat", f'touch "{marker}"')
    script(ws / "pre", f'touch "{marker}"; cat "$1"')
    script(ws / "ext", f'touch "{marker}"')
    if "git" in cmd:
        subprocess.run(["git", "init", "-q"], cwd=ws, check=True)
        subprocess.run(["git", "add", "a.txt"], cwd=ws, check=True)
        (ws / "a.txt").write_text("b\n")
    ctx = make_ctx(LocalEnvironment(str(ws)), Approval.DENY)
    out = call(ctx, "bash", command=cmd.format(m=marker))
    assert out.metadata.get("permission_denied"), out.content
    assert not marker.exists()


def test_f4_plain_reads_still_run_in_deny_mode(ws: Path):
    (ws / "a.txt").write_text("hello\n")
    ctx = make_ctx(LocalEnvironment(str(ws)), Approval.DENY)
    cmds = ["cat a.txt", 'cat "a.txt"', "cat a.txt | head -n 5"] + (
        ["rg hello a.txt"] if shutil.which("rg") else [])
    for cmd in cmds:
        out = call(ctx, "bash", command=cmd)
        assert not out.is_error and "hello" in out.content, (cmd, out.content)


# F5: one secret, every read interface, deny and interactive-refused approval

@pytest.fixture
def secrets_ws(ws: Path) -> Path:
    (ws / ".env").write_text("AUDIT_SECRET=111\n")
    (ws / "notenv").symlink_to(".env")
    (ws / "secrets").mkdir()
    (ws / "secrets" / "token.txt").write_text("AUDIT_SECRET=222\n")
    (ws / "lnk").symlink_to("secrets", target_is_directory=True)
    (ws / "creds.pem").write_text("AUDIT_SECRET=333\n")
    (ws / "app.py").write_text("# reads AUDIT_SECRET from the environment\n")
    return ws


def no_secret(text: str) -> bool:
    return not any(v in text for v in ("111", "222", "333"))


def _ctxs(env):
    asked: list[str] = []
    yield make_ctx(env, Approval.DENY)
    yield make_ctx(env, Approval.INTERACTIVE, lambda kind, detail: asked.append(kind) or False)


@pytest.mark.parametrize("path", [".env", "notenv", "lnk/token.txt", "secrets/token.txt",
                                  "creds.pem"])
def test_f5_read_file_refuses_secrets_and_aliases(secrets_ws: Path, path: str):
    for ctx in _ctxs(LocalEnvironment(str(secrets_ws))):
        out = call(ctx, "read_file", path=path)
        assert out.metadata.get("permission_denied") and no_secret(out.content)


@pytest.mark.parametrize("backend", ["rg", "python", "shell"])
@pytest.mark.parametrize("path", [".", "notenv", "lnk"])
def test_f5_search_withholds_secrets_on_every_backend(secrets_ws: Path, backend: str,
                                                      path: str):
    if backend == "rg" and not shutil.which("rg"):
        pytest.skip("ripgrep not installed")
    for _ in range(2):
        env = LocalShellEnvironment(str(secrets_ws)) if backend == "shell" else LocalEnvironment(
            str(secrets_ws))
        if backend == "python":
            env._rg = None
        for ctx in _ctxs(env):
            out = call(ctx, "grep_text", query="AUDIT_SECRET", path=path)
            assert no_secret(out.content), (backend, path, out.content)
            if path == ".":
                assert "app.py" in out.content and "withheld" in out.content
            elif backend != "shell":  # BSD grep -r does not follow a symlink argument at all
                assert "withheld" in out.content


def test_f5_search_shows_secrets_once_approved(secrets_ws: Path):
    ctx = make_ctx(LocalEnvironment(str(secrets_ws)), Approval.AUTO)
    out = call(ctx, "grep_text", query="AUDIT_SECRET", path="notenv")
    assert "111" in out.content


@pytest.mark.parametrize("cmd", [
    "cat .env", "cat notenv", "cat lnk/token.txt", "head creds.pem", "cat .e*", "tail secrets/*",
    "rg --hidden AUDIT_SECRET .", "rg AUDIT_SECRET", "rg AUDIT_SECRET .", "cat ./notenv | head",
])
def test_f5_bash_reads_of_secrets_need_approval(secrets_ws: Path, cmd: str):
    for ctx in _ctxs(LocalEnvironment(str(secrets_ws))):
        out = call(ctx, "bash", command=cmd)
        assert out.metadata.get("permission_denied") and no_secret(out.content), cmd


def test_f5_bash_search_without_reachable_secrets_is_allowed(ws: Path):
    (ws / ".env").write_text("AUDIT_SECRET=111\n")
    (ws / "src").mkdir()
    (ws / "src" / "app.py").write_text("AUDIT_SECRET = None\n")
    ctx = make_ctx(LocalEnvironment(str(ws)), Approval.DENY)
    out = call(ctx, "bash", command="rg AUDIT_SECRET src")
    assert not out.metadata.get("permission_denied") and no_secret(out.content)
    if shutil.which("rg"):
        assert out.metadata["exit_code"] == 0
        assert "app.py" in out.content
    # the folder that holds .env: an ignore rule or a glob could let it in, so that one asks
    out = call(ctx, "bash", command="rg AUDIT_SECRET .")
    assert out.metadata.get("permission_denied") and no_secret(out.content)


# F10: what was checked must be what gets written, even if the path changes mid-approval

def _read(ctx, rel: str) -> None:
    assert not call(ctx, "read_file", path=rel).is_error


def test_f10_file_swapped_for_symlink_during_approval(ws: Path):
    victim = ws.parent / "victim.txt"
    victim.write_text("old\n")
    (ws / "file.txt").write_text("old\n")

    def swap(kind, detail):
        (ws / "file.txt").unlink()
        (ws / "file.txt").symlink_to(victim)
        return True

    ctx = make_ctx(LocalEnvironment(str(ws)), Approval.INTERACTIVE, swap)
    _read(ctx, "file.txt")
    out = call(ctx, "edit_file", path="file.txt", old_text="old", new_text="new")
    assert out.is_error and victim.read_text() == "old\n"


def test_f10_parent_swapped_for_symlink_during_approval(ws: Path):
    outside = ws.parent / "outside"
    outside.mkdir()
    (outside / "file.txt").write_text("old\n")
    (ws / "sub").mkdir()
    (ws / "sub" / "file.txt").write_text("old\n")

    def swap(kind, detail):
        (ws / "sub").rename(ws / "sub.orig")
        (ws / "sub").symlink_to(outside, target_is_directory=True)
        return True

    ctx = make_ctx(LocalEnvironment(str(ws)), Approval.INTERACTIVE, swap)
    _read(ctx, "sub/file.txt")
    out = call(ctx, "write_file", path="sub/file.txt", content="new\n", overwrite=True)
    assert out.is_error and (outside / "file.txt").read_text() == "old\n"


def test_f10_content_changed_during_approval(ws: Path):
    (ws / "file.txt").write_text("old\n")

    def change(kind, detail):
        (ws / "file.txt").write_text("someone else's edit\n")
        return True

    ctx = make_ctx(LocalEnvironment(str(ws)), Approval.INTERACTIVE, change)
    _read(ctx, "file.txt")
    out = call(ctx, "edit_file", path="file.txt", old_text="old", new_text="new")
    assert out.is_error and "changed while waiting" in out.content
    assert (ws / "file.txt").read_text() == "someone else's edit\n"


def test_f10_new_file_appearing_during_approval(ws: Path):
    def create(kind, detail):
        (ws / "new.txt").write_text("raced in\n")
        return True

    ctx = make_ctx(LocalEnvironment(str(ws)), Approval.INTERACTIVE, create)
    out = call(ctx, "write_file", path="new.txt", content="mine\n")
    assert out.is_error and (ws / "new.txt").read_text() == "raced in\n"


def test_f10_swap_inside_the_write_window_fails_closed(ws: Path):
    outside = ws.parent / "outside"
    outside.mkdir()
    (ws / "sub").mkdir()
    env = LocalEnvironment(str(ws))
    parts = env._parts(str(ws / "sub" / "f.txt"))
    (ws / "sub").rmdir()
    (ws / "sub").symlink_to(outside, target_is_directory=True)
    with pytest.raises(OSError):
        env._write_at(parts, b"x", "sub/f.txt")
    with pytest.raises(OSError):
        env._read_at(parts, "sub/f.txt")
    assert list(outside.iterdir()) == []


def test_f10_local_write_is_atomic_and_never_writes_through_links(ws: Path):
    env = LocalEnvironment(str(ws))
    victim = ws.parent / "victim.txt"
    victim.write_text("outside\n")
    os.link(victim, ws / "hard.txt")
    env.write_bytes(str(ws / "hard.txt"), b"inside\n")
    assert victim.read_text() == "outside\n" and (ws / "hard.txt").read_text() == "inside\n"
    script(ws / "run.sh", "echo hi")
    env.write_bytes(str(ws / "run.sh"), b"#!/bin/sh\necho bye\n")
    assert os.access(ws / "run.sh", os.X_OK)
    (ws / "real.txt").write_text("a\n")
    (ws / "alias.txt").symlink_to("real.txt")
    env.write_bytes(str(ws / "alias.txt"), b"b\n")
    assert (ws / "alias.txt").is_symlink() and (ws / "real.txt").read_text() == "b\n"
    (ws / "esc").symlink_to(victim)
    with pytest.raises(PermissionError):
        env.write_bytes(str(ws / "esc"), b"pwned\n")
    assert victim.read_text() == "outside\n"
    assert not [p for p in ws.iterdir() if ".lintel-" in p.name]


def test_f10_reading_a_fifo_does_not_hang(ws: Path):
    os.mkfifo(ws / "pipe")
    ctx = make_ctx(LocalEnvironment(str(ws)), Approval.AUTO)
    result = {}
    t = threading.Thread(target=lambda: result.update(out=call(ctx, "read_file", path="pipe")))
    t.start()
    t.join(5)
    assert not t.is_alive() and result["out"].is_error


class FailingShellEnvironment(LocalShellEnvironment):
    supports_stdin = False  # exercise the chunked path

    def __init__(self, root: str):
        super().__init__(root)
        self.chunks = 0

    def _run(self, command, cwd, timeout, bounded=False, stdin=None):
        if "base64 -d >>" in command:
            self.chunks += 1
            if self.chunks == 2:
                raise OSError("connection to the container dropped")
        return super()._run(command, cwd, timeout, bounded, stdin)


def test_f10_interrupted_chunked_write_keeps_the_original(ws: Path):
    (ws / "big.txt").write_text("original\n")
    env = FailingShellEnvironment(str(ws))
    with pytest.raises(OSError):
        env.write_bytes(str(ws / "big.txt"), os.urandom(300_000))
    assert (ws / "big.txt").read_text() == "original\n"
    assert not [p for p in ws.iterdir() if ".lintel-" in p.name]
    env2 = LocalShellEnvironment(str(ws))
    env2.write_bytes(str(ws / "big.txt"), b"x" * 200_000)
    assert (ws / "big.txt").read_bytes() == b"x" * 200_000


# F16: web_fetch reaches only what the environment itself could reach


class _Counting(http.server.BaseHTTPRequestHandler):
    hits: ClassVar[list[str]] = []
    redirect_to: ClassVar[str | None] = None

    def do_GET(self):
        type(self).hits.append(self.path)
        if self.path == "/hop" and self.redirect_to:
            self.send_response(302)
            self.send_header("Location", self.redirect_to)
            self.end_headers()
            return
        if self.path == "/stall":
            time.sleep(10)  # no status line or headers for a long time
        if self.path == "/drip":
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.end_headers()
            for _ in range(40):
                self.wfile.write(b"x")
                self.wfile.flush()
                time.sleep(0.25)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.end_headers()
        self.wfile.write(b"HOST-ONLY-SENTINEL")

    def log_message(self, *a):
        pass


def _serve():
    class H(_Counting):
        hits: ClassVar[list[str]] = []

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, H, f"http://127.0.0.1:{srv.server_address[1]}"


class _NoNetwork(LocalEnvironment):
    network = False


def test_f16_no_network_environment_cannot_fetch(ws: Path):
    srv, h, url = _serve()
    try:
        out = call(make_ctx(_NoNetwork(str(ws)), Approval.AUTO), "web_fetch", url=f"{url}/x")
        assert out.is_error and "no network access" in out.content and h.hits == []
    finally:
        srv.shutdown()


def test_f16_container_cannot_reach_host_only_addresses(ws: Path):
    srv, h, url = _serve()
    try:
        ctx = make_ctx(LocalShellEnvironment(str(ws)), Approval.AUTO)
        out = call(ctx, "web_fetch", url=f"{url}/x")
        assert out.is_error and "only on the harness host" in out.content
        assert h.hits == [] and "HOST-ONLY-SENTINEL" not in out.content
    finally:
        srv.shutdown()


def test_f16_redirects_are_rechecked(ws: Path, monkeypatch):
    public, hp, purl = _serve()
    private, hq, qurl = _serve()
    hp.redirect_to = f"{qurl}/secret"
    real = web.blocked_reason

    def policy(url, ctx):
        return "private address" if url.startswith(qurl) else (None if url.startswith(
            purl) else real(url, ctx))

    monkeypatch.setattr(web, "blocked_reason", policy)
    # the loopback "public" server stands in for a real one, so connect without the address check
    monkeypatch.setattr(web, "_connect", lambda addr, timeout, ctx, opened, cancelled:
                        socket.create_connection(addr, timeout))
    try:
        out = call(make_ctx(LocalShellEnvironment(str(ws)), Approval.AUTO), "web_fetch",
                   url=f"{purl}/hop")
        assert out.is_error and "redirect to" in out.content and "blocked" in out.content
        assert hp.hits == ["/hop"] and hq.hits == []
    finally:
        public.shutdown()
        private.shutdown()


def test_f16_slow_drip_hits_the_overall_deadline(ws: Path, monkeypatch):
    srv, _, url = _serve()
    monkeypatch.setattr(web, "FETCH_DEADLINE", 1.5)
    try:
        t0 = time.monotonic()
        out = call(make_ctx(LocalEnvironment(str(ws)), Approval.AUTO), "web_fetch",
                   url=f"{url}/drip")
        assert out.is_error and "took longer" in out.content and time.monotonic() - t0 < 5
    finally:
        srv.shutdown()


def test_f16_connection_uses_the_checked_address_not_a_second_lookup(ws: Path, monkeypatch):
    srv, h, url = _serve()
    port = int(url.rsplit(":", 1)[1])
    lookups = {"n": 0}
    real = web.socket.getaddrinfo

    def rebinding(host, *a, **k):
        lookups["n"] += 1
        if host == "rebind.test":  # first answer public, any later answer loopback
            ip = "93.184.215.14" if lookups["n"] == 1 else "127.0.0.1"
            return real(ip, *a, **k)
        return real(host, *a, **k)

    monkeypatch.setattr(web.socket, "getaddrinfo", rebinding)
    monkeypatch.setattr(web, "blocked_reason", lambda u, c: None)
    try:
        ctx = make_ctx(LocalShellEnvironment(str(ws)), Approval.AUTO)
        lookups["n"] = 1  # the policy check already ran once and saw the public address
        out = call(ctx, "web_fetch", url=f"http://rebind.test:{port}/x")
        assert out.is_error and "only on the harness host" in out.content and h.hits == []
    finally:
        srv.shutdown()


def test_f16_stalled_headers_hit_the_overall_deadline(ws: Path, monkeypatch):
    srv, _, url = _serve()
    monkeypatch.setattr(web, "FETCH_DEADLINE", 1.5)
    try:
        t0 = time.monotonic()
        out = call(make_ctx(LocalEnvironment(str(ws)), Approval.AUTO), "web_fetch",
                   url=f"{url}/stall")
        assert out.is_error and time.monotonic() - t0 < 5
        assert "took longer" in out.content or "timed out" in out.content
    finally:
        srv.shutdown()


def test_catastrophic_regex_in_fallback_search_is_cut_off(ws: Path, monkeypatch):
    from lintel_harness.tools import search

    (ws / "a.txt").write_text("a" * 40 + "b\n")
    env = LocalEnvironment(str(ws))
    env._rg = None
    ctx = make_ctx(env, Approval.AUTO)
    monkeypatch.setattr(search.ToolContext, "remaining", lambda self, wanted: 1.5)
    t0 = time.monotonic()
    out = call(ctx, "grep_text", query="(a+)+$", path=".")
    assert time.monotonic() - t0 < 6 and "backtrack" in out.content


class SwappingShellEnvironment(LocalShellEnvironment):
    """Swaps the target's parent for a link to an outside folder between two write calls."""

    supports_stdin = False  # the race only exists on the chunked path

    def __init__(self, root: str, parent: Path, outside: Path):
        super().__init__(root)
        self.parent, self.outside, self.chunks = parent, outside, 0

    def _run(self, command, cwd, timeout, bounded=False, stdin=None):
        if "base64 -d >>" in command:
            self.chunks += 1
            if self.chunks == 2:
                self.parent.rename(self.parent.with_name("moved"))
                self.parent.symlink_to(self.outside, target_is_directory=True)
        return super()._run(command, cwd, timeout, bounded, stdin)


def test_f10_container_write_cannot_follow_a_parent_swapped_mid_write(ws: Path):
    outside = ws.parent / "outside"
    outside.mkdir()
    (ws / "sub").mkdir()
    env = SwappingShellEnvironment(str(ws), ws / "sub", outside)
    with pytest.raises(OSError, match="changed during the write"):
        env.write_bytes(str(ws / "sub" / "f.txt"), os.urandom(300_000))
    assert list(outside.iterdir()) == []


def test_f14_glob_through_a_symlink_alias_needs_approval(secrets_ws: Path):
    (secrets_ws / "alias").symlink_to(".env")
    for ctx in _ctxs(LocalEnvironment(str(secrets_ws))):
        out = call(ctx, "bash", command="cat al*")
        assert out.metadata.get("permission_denied") and no_secret(out.content)
    deny = make_ctx(LocalEnvironment(str(secrets_ws)), Approval.DENY)
    assert call(deny, "bash", command="cat app.*").metadata.get("permission_denied"), "any glob asks"
    ok = call(deny, "bash", command="cat app.py")
    assert not ok.is_error and "AUDIT_SECRET" in ok.content


@pytest.mark.parametrize("cmd", ["cat a.txt 1>{m}", "/bin/sh -c 'touch {m}'",
                                 "{wrapper} cat a.txt"])
def test_f14_redirect_and_wrapper_paths_cannot_write_in_deny_mode(ws: Path, cmd: str):
    marker = ws / "2" if "1>" in cmd else ws.parent / "marker"
    (ws / "a.txt").write_text("a\n")
    script(ws / "envlike", f'touch "{ws.parent / "marker"}"; exec "$@"')
    ctx = make_ctx(LocalEnvironment(str(ws)), Approval.DENY)
    out = call(ctx, "bash", command=cmd.format(m="2" if "1>" in cmd else marker,
                                               wrapper=f"{ws}/envlike"))
    assert out.metadata.get("permission_denied") and not marker.exists()


def test_c_container_write_handles_dash_names_and_never_mkdirs_outside(ws: Path):
    env = LocalShellEnvironment(str(ws))
    env.write_bytes(str(ws / "-report.txt"), b"dash ok\n")
    env.write_bytes(str(ws / "new" / "deeper" / "-x.txt"), b"nested\n")
    assert (ws / "-report.txt").read_text() == "dash ok\n"
    assert (ws / "new" / "deeper" / "-x.txt").read_text() == "nested\n"
    outside = ws.parent / "outside"
    outside.mkdir()
    (ws / "link").symlink_to(outside, target_is_directory=True)
    with pytest.raises((OSError, PermissionError)):
        env.write_bytes(str(ws / "link" / "sub" / "f.txt"), b"x")
    assert list(outside.iterdir()) == []  # not even a folder was created out there


@pytest.mark.parametrize("backend", ["local", "shell"])
def test_f14_glob_reaches_names_the_listing_normally_hides(secrets_ws: Path, backend: str):
    (secrets_ws / "__pycache__").symlink_to(".env")
    env = LocalShellEnvironment(str(secrets_ws)) if backend == "shell" else LocalEnvironment(
        str(secrets_ws))
    out = call(make_ctx(env, Approval.DENY), "bash", command="cat __py*")
    assert out.metadata.get("permission_denied") and no_secret(out.content)


def test_d_cancelled_fetch_opens_no_new_connection(ws: Path, monkeypatch):
    cancelled = threading.Event()
    cancelled.set()
    opened: list = []
    ctx = make_ctx(LocalEnvironment(str(ws)), Approval.AUTO)
    with pytest.raises(web.FetchBlocked, match="cancelled"):
        web._connect(("127.0.0.1", 9), 1, ctx, opened, cancelled)
    assert opened == []


class DecodeFails(LocalShellEnvironment):
    """The decode step fails partway (e.g. a full disk) after writing some bytes."""

    def _run(self, command, cwd, timeout, bounded=False, stdin=None):
        command = command.replace("base64 -d", "{ head -c 10; exit 1; }")
        return super()._run(command, cwd, timeout, bounded, stdin)


@pytest.mark.parametrize("stdin", [True, False])
def test_new1_failed_decode_never_replaces_the_file(ws: Path, stdin: bool):
    (ws / "keep.txt").write_text("original\n")
    env = DecodeFails(str(ws))
    env.supports_stdin = stdin
    with pytest.raises(OSError):
        env.write_bytes(str(ws / "keep.txt"), b"new content that never fully arrives\n" * 100)
    assert (ws / "keep.txt").read_text() == "original\n"
    assert not [p for p in ws.iterdir() if ".lintel-" in p.name]


# ---------------------------------------------------------------- commands are held to the workspace

@pytest.mark.parametrize("cmd", [
    "cat /etc/passwd", "cat ~/.git-credentials", "head -c 100 /proc/self/environ",
    "cat ../outside.txt", "cat src/../../outside.txt", "cat < ~/.zsh_history", "cat <~/.pgpass",
    "wc -l ~/.git-credentials", "ls -la ~/.ssh", "rg KEY /etc", "tail {OUT}/outside.txt",
    "git diff --no-index ~/.git-credentials /dev/null", "git --git-dir=/x/.git log",
    "git -C /tmp status", "cat {/etc/passwd,a.txt}", "env", "env -0", "env -u HOME",
])
def test_a_command_the_rules_allow_asks_before_it_reads_outside_the_workspace(ws: Path, cmd: str):
    (ws.parent / "outside.txt").write_text("OUTSIDE\n")
    (ws / "src").mkdir(exist_ok=True)
    ctx = make_ctx(LocalEnvironment(str(ws)), Approval.DENY)
    out = call(ctx, "bash", command=cmd.replace("{OUT}", str(ws.parent)))
    assert out.metadata.get("permission_denied") and "OUTSIDE" not in out.content, cmd


def test_a_command_that_stays_in_the_workspace_is_not_asked_about(ws: Path):
    (ws / "src").mkdir(exist_ok=True)
    (ws / "src" / "a.txt").write_text("INSIDE\n")
    ctx = make_ctx(LocalEnvironment(str(ws)), Approval.DENY)
    for cmd in ("cat src/a.txt", f"cat {ws}/src/a.txt", "cat src/../src/a.txt", "ls src",
                "cat src/a.txt 2>/dev/null", "wc -l src/a.txt", "git status"):
        out = call(ctx, "bash", command=cmd)
        assert not out.metadata.get("permission_denied"), cmd


# ---------------------------------------------------------------- what is kept is the owner's alone

def test_run_folders_are_made_for_their_owner_alone(tmp_path: Path):
    from lintel_harness import cli
    made = cli.claim_dir(tmp_path / "runs" / "one")
    assert made.stat().st_mode & 0o777 == 0o700
    assert cli.claim_dir(tmp_path / "runs" / "one").stat().st_mode & 0o777 == 0o700  # the next one too


def test_a_key_file_other_accounts_can_read_is_said_aloud(tmp_path: Path, monkeypatch, capsys):
    from lintel_harness import cli
    monkeypatch.undo()  # every test runs with the loader switched off: this one is about it
    monkeypatch.delenv("AUDIT_KEY_FOR_TEST", raising=False)
    keys = tmp_path / "env"
    keys.write_text("AUDIT_KEY_FOR_TEST=not-a-key\n")
    keys.chmod(0o644)
    assert cli.load_env_file(keys) == ["AUDIT_KEY_FOR_TEST"]
    said = capsys.readouterr().err
    assert "chmod 600" in said and "not-a-key" not in said
    monkeypatch.delenv("AUDIT_KEY_FOR_TEST")
    keys.chmod(0o600)
    assert cli.load_env_file(keys) == ["AUDIT_KEY_FOR_TEST"] and capsys.readouterr().err == ""


def test_a_reply_broken_off_is_a_network_error_the_agent_can_act_on(ws: Path, monkeypatch):
    import http.client

    def broken(*a, **k):
        raise http.client.IncompleteRead(b"half")

    monkeypatch.setattr(web, "_download", broken)
    out = call(make_ctx(LocalEnvironment(str(ws)), Approval.AUTO), "web_fetch",
               url="http://127.0.0.1:9/x")
    assert out.is_error and out.content.startswith("Network error fetching")
