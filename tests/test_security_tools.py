"""What a security audit found in the tools, the environments and the providers."""

from __future__ import annotations

import http.server
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import ClassVar

import pytest

from lintel_harness.tools.base import ToolContext
from conftest import LocalShellEnvironment, make_ctx

from lintel_harness.config import Approval, HarnessConfig, ModelConfig
from lintel_harness.environments import LocalEnvironment
from lintel_harness.environments import base as envbase
from lintel_harness.environments.base import Stat
from lintel_harness.permissions import Decision, classify_command, git_probes, is_sensitive_target
from lintel_harness.providers.anthropic_provider import AnthropicProvider
from lintel_harness.providers.base import ProviderError, redact
from lintel_harness.providers.openai_provider import OpenAICompatProvider
from lintel_harness.tools import build_tools, web
from lintel_harness.tools.base import run_tool
from lintel_harness.tools.shell import GIT_READ_ONLY

TOOLS = {t.name: t for t in build_tools(HarnessConfig())}
KEY = "made-up-key-0123456789"  # never a real one


def call(ctx, name: str, **args):
    return run_tool(TOOLS[name], name, args, None, None, ctx, list(TOOLS))


@pytest.fixture(autouse=True)
def fresh_withheld(monkeypatch):
    monkeypatch.setattr(envbase, "_withheld", set(envbase.PROVIDER_KEYS))


# ---------- git: configuration and programs handed over on the command line

GIT_HANDS_OVER = [
    "git -ccore.fsmonitor='sh -c \"id >&2\"' status", "git -c core.fsmonitor=x status",
    "git -ccore.pager=evil -p log", "git --config-env=core.fsmonitor=X status",
    "git --config-env core.fsmonitor=X status", "git --exec-path=/tmp/x status",
    "git --exec-path /tmp/x status", "git -C / status", "git -C sub status",
    "git --git-dir=fixtures/r.git status", "git --git-dir fixtures/r.git log",
    "git --work-tree=. status", "git --namespace=x log", "git --bare status",
    "git --super-prefix=x status", "git --attr-source=x diff", "git -p log",
    "git --paginate log", "git --no-such-option status",
    "GIT_DIR=x git status", "GIT_EXTERNAL_DIFF=evil git diff", "GIT_PAGER=evil git log",
    "GIT_SSH_COMMAND=x git log", "GIT_EDITOR=evil git branch", "PAGER=evil git log",
    "EDITOR=evil git branch", "env GIT_DIR=x git status",
    "GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=core.fsmonitor GIT_CONFIG_VALUE_0=x git status",
    "git log --upload-pack=x", "git log --upload-p=x", "git log --receive-pack=x",
    "git log --exec=x", "git diff --ext-diff", "git diff --ext", "git log -p --ext-d",
    "git show --textconv", "git diff --textc", "git diff --tex", "git diff --output=x",
    "git diff --outp=x", "git diff --out x",
]


@pytest.mark.parametrize("cmd", GIT_HANDS_OVER)
def test_git_given_configuration_or_a_program_is_never_allowed_outright(cmd: str):
    assert classify_command(cmd) != Decision.ALLOW


@pytest.mark.parametrize("cmd", [
    "git status", "git --no-pager log -3", "git -P diff HEAD~1", "git --no-optional-locks status",
    "git diff --text", "git diff --exit-code", "git log --format=%H -3", "git show --stat",
    "git --no-pager --no-optional-locks status --porcelain",
])
def test_plain_git_reads_are_still_allowed(cmd: str):
    assert classify_command(cmd) == Decision.ALLOW


def test_attached_git_config_runs_nothing_in_deny_mode(ws: Path):
    marker = ws.parent / "marker"
    subprocess.run(["git", "init", "-q"], cwd=ws, check=True)
    ctx = make_ctx(LocalEnvironment(str(ws)), Approval.DENY)
    out = call(ctx, "bash", command=f"git -ccore.fsmonitor='touch {marker}' status")
    assert out.metadata.get("permission_denied"), out.content
    assert not marker.exists()


# ---------- nested shells, expansions, xargs and redirects in commands the rules allow

@pytest.mark.parametrize("cmd", [
    "sh -c 'cat \"$1\"' sh .env", "sh -c 'cat notes.txt'", "bash -c ls", "eval cat notes.txt",
    "env -S 'cat notes.txt'",
    'cat "$HOME/.config/lintel/env"', 'cat "$ANTHROPIC_API_KEY"', "cat $HOME/x", "ls $PWD",
    "cat ${x:-.env}", "cat $1", "cat $@", "cat $'.env'", 'cat $".env"', "cat `ls -d .e*`",
    "cat <<< $HOME", "ls -a | xargs cat", "ls | xargs -n1 head", "xargs cat < list.txt",
])
def test_what_the_rules_cannot_read_is_asked_about(cmd: str):
    assert classify_command(cmd) == Decision.ASK


@pytest.mark.parametrize("cmd", [
    "rg 'foo$' src", 'rg "foo$" src', "rg foo$ src", "cat '$HOME'", "rg '\\$HOME' .",
    "cat a.txt | head -20", 'rg "(a|b)$" src', "rg 'a b' src 2>/dev/null", "git diff HEAD~1 HEAD^",
    "rg -n 'x.y' src docs 2>&1", "git diff --quiet", 'rg "foo\\.bar" src',
])
def test_a_dollar_that_expands_nothing_stays_allowed(cmd: str):
    assert classify_command(cmd) == Decision.ALLOW


@pytest.mark.parametrize("cmd", [
    "sh -c 'cat \"$1\"' sh .env", "cat <.env", "cat 0<.env", 'cat "$PWD/.env"',
    "ls -a | xargs cat", "cat '/etc/$x'",
])
def test_deny_mode_refuses_the_ways_around_a_sensitive_read(ws: Path, cmd: str):
    (ws / ".env").write_text("AUDIT_SECRET=1\n")
    out = call(make_ctx(LocalEnvironment(str(ws)), Approval.DENY), "bash", command=cmd)
    assert out.metadata.get("permission_denied"), out.content
    assert "AUDIT_SECRET" not in out.content


# ---------- the agent's commands do not inherit the harness's provider keys

def test_agent_commands_run_without_the_provider_keys(ws: Path, monkeypatch):
    for name in envbase.PROVIDER_KEYS:
        monkeypatch.setenv(name, KEY)
    monkeypatch.setenv("MY_OTHER_SETTING", "kept")
    ctx = make_ctx(LocalEnvironment(str(ws)))
    out = call(ctx, "bash", command="env")
    assert KEY not in out.content and "MY_OTHER_SETTING=kept" in out.content
    # a done-check is the plan's own command and runs through exec, which keeps them
    assert KEY in ctx.env.exec("env").stdout


def test_a_named_key_is_withheld_too(ws: Path, monkeypatch):
    monkeypatch.setenv("MY_GATEWAY_KEY", KEY)
    ctx = make_ctx(LocalEnvironment(str(ws)))
    assert KEY in call(ctx, "bash", command="env").content
    OpenAICompatProvider(ModelConfig(provider="local", model="m", api_key_env="MY_GATEWAY_KEY",
                                     base_url="https://gateway.example.test/v1"))
    assert KEY not in call(ctx, "bash", command="env").content
    assert KEY not in call(make_ctx(LocalEnvironment(str(ws), env=dict(os.environ))), "bash",
                           command="env").content


# ---------- search output: a file name cannot pass for another file's

@pytest.mark.parametrize("backend", ["rg", "shell", "python"])
@pytest.mark.parametrize("name", ["public:1:key.pem", "public:1:\nkey.pem"])
def test_a_colon_in_a_name_does_not_hide_a_sensitive_file(ws: Path, backend: str, name: str):
    if backend == "rg" and not shutil.which("rg"):
        pytest.skip("ripgrep not installed")
    (ws / name).write_text("AUDIT_SECRET=1\n")
    (ws / "plain.txt").write_text("AUDIT_SECRET mentioned\n")
    env = LocalShellEnvironment(str(ws)) if backend == "shell" else LocalEnvironment(str(ws))
    if backend == "python":
        env._rg = None
    out = call(make_ctx(env, Approval.DENY), "grep_text", query="AUDIT_SECRET")
    assert "AUDIT_SECRET=1" not in out.content, out.content
    if not (backend == "shell" and "\n" in name):  # that backend's listing skips such a name
        assert "withheld" in out.content, out.content
    assert "plain.txt:1:AUDIT_SECRET mentioned" in out.content


@pytest.mark.parametrize("backend", ["rg", "shell", "python"])
def test_a_line_break_in_a_name_does_not_hide_a_sensitive_folder(ws: Path, backend: str):
    if backend == "rg" and not shutil.which("rg"):
        pytest.skip("ripgrep not installed")
    (ws / "secrets").mkdir()
    (ws / "secrets" / "a\nb.txt").write_text("AUDIT_SECRET=1\n")
    env = LocalShellEnvironment(str(ws)) if backend == "shell" else LocalEnvironment(str(ws))
    if backend == "python":
        env._rg = None
    out = call(make_ctx(env, Approval.DENY), "grep_text", query="AUDIT_SECRET")
    assert "AUDIT_SECRET=1" not in out.content, out.content


# ---------- web_fetch: local addresses need their own yes, a redirect never reaches one

class _Site(http.server.BaseHTTPRequestHandler):
    hits: ClassVar[list[str]] = []
    redirect_to: ClassVar[str | None] = None

    def do_GET(self):
        type(self).hits.append(self.path)
        if self.path == "/hop" and self.redirect_to:
            self.send_response(302)
            self.send_header("Location", self.redirect_to)
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.end_headers()
        self.wfile.write(b"LOCAL-ONLY-SENTINEL")

    def log_message(self, *a):
        pass


def _serve():
    class H(_Site):
        hits: ClassVar[list[str]] = []

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, H, srv.server_address[1]


@pytest.fixture
def two_sites(monkeypatch):
    """A site that stands in for a public one, and a local one it tries to send the fetch to."""
    public, hp, pport = _serve()
    private, hq, qport = _serve()
    real_lookup, real_private = web.socket.getaddrinfo, web._private
    lookups: list[str] = []

    def lookup(host, *a, **k):
        lookups.append(host)
        return real_lookup("127.0.0.1" if host.endswith(".test") else host, *a, **k)

    monkeypatch.setattr(web.socket, "getaddrinfo", lookup)
    # the stand-in is on loopback, so only its port tells it from a local service
    monkeypatch.setattr(web, "_private", lambda infos: None if all(
        i[4][1] == pport for i in infos) else real_private(infos))
    monkeypatch.setattr(web, "_via_proxy", lambda parts: False)
    yield hp, hq, pport, qport, lookups
    public.shutdown()
    private.shutdown()


@pytest.mark.parametrize("target", ["127.0.0.1", "localhost", "inner.test", "[::1]"])
def test_a_redirect_to_a_local_address_is_refused(ws: Path, two_sites, target: str):
    hp, hq, pport, qport, _ = two_sites
    hp.redirect_to = f"http://{target}:{qport}/secret"
    out = call(make_ctx(LocalEnvironment(str(ws))), "web_fetch",
               url=f"http://public.test:{pport}/hop")
    assert out.is_error and "redirect to" in out.content and "blocked" in out.content
    assert hp.hits == ["/hop"] and hq.hits == [] and "SENTINEL" not in out.content


@pytest.mark.parametrize("url", [
    "http://169.254.169.254/latest/meta-data/", "http://10.0.0.5/", "http://localhost:8080/",
    "http://[::1]/", "http://[::ffff:127.0.0.1]/", "http://0.0.0.0:9/",
])
def test_a_redirect_spelling_a_local_address_is_refused_before_any_connection(ws: Path, url):
    route = web._Route(make_ctx(LocalEnvironment(str(ws))))
    assert route.redirect(url) and route.redirect("https://example.com/") is None


def test_a_local_first_url_needs_its_own_approval(ws: Path, two_sites):
    _, hq, _, qport, _ = two_sites
    asked: list[str] = []

    def only_plain(kind: str, detail: str) -> bool:
        asked.append(kind)
        return kind == "web_fetch"

    ctx = make_ctx(LocalEnvironment(str(ws)), Approval.INTERACTIVE, only_plain)
    out = call(ctx, "web_fetch", url=f"http://127.0.0.1:{qport}/x")
    assert out.metadata.get("permission_denied") and asked == [web.LOCAL_KIND]
    out = call(ctx, "web_fetch", url=f"http://inner.test:{qport}/x")  # a name that points inward
    assert out.metadata.get("permission_denied")
    assert asked == [web.LOCAL_KIND, "web_fetch", web.LOCAL_KIND] and hq.hits == []


def test_an_approved_local_fetch_connects_to_what_was_checked(ws: Path, two_sites):
    _, hq, _, qport, lookups = two_sites
    asked: list[str] = []
    ctx = make_ctx(LocalEnvironment(str(ws)), Approval.INTERACTIVE,
                   lambda kind, detail: asked.append(kind) or True)
    out = call(ctx, "web_fetch", url=f"http://inner.test:{qport}/x")
    assert not out.is_error and "LOCAL-ONLY-SENTINEL" in out.content
    assert asked == ["web_fetch", web.LOCAL_KIND] and hq.hits == ["/x"]
    assert lookups == ["inner.test"]  # one lookup: no second answer to connect to instead


def test_an_approved_local_service_may_redirect_within_itself(ws: Path, two_sites):
    _, hq, _, qport, _ = two_sites
    hq.redirect_to = "/next"
    out = call(make_ctx(LocalEnvironment(str(ws))), "web_fetch",
               url=f"http://127.0.0.1:{qport}/hop")
    assert not out.is_error and hq.hits == ["/hop", "/next"]


# ---------- containment: a search root or a read swapped after it was checked

class _SwapOnStat:
    """Stands in for a race: the checked folder becomes a link to outside once it was looked at."""

    swap: tuple[Path, Path] | None = None

    def stat(self, path):
        st = super().stat(path)
        if self.swap and path == str(self.swap[0]):
            inside, outside = self.swap
            self.swap = None
            shutil.rmtree(inside)
            inside.symlink_to(outside)
        return st


class _SwapLocal(_SwapOnStat, LocalEnvironment):
    pass


class _SwapShell(_SwapOnStat, LocalShellEnvironment):
    pass


@pytest.mark.parametrize("kind", [_SwapLocal, _SwapShell])
def test_a_search_root_swapped_for_a_link_outside_is_not_searched(ws: Path, kind):
    if kind is _SwapLocal and not shutil.which("rg"):
        pytest.skip("ripgrep not installed")
    outside = ws.parent / "outside"
    outside.mkdir()
    (outside / "private.txt").write_text("OUTSIDE_ONLY\n")
    (ws / "sub").mkdir()
    (ws / "sub" / "a.txt").write_text("nothing\n")
    env = kind(str(ws.resolve()))
    env.swap = (ws.resolve() / "sub", outside)
    out = call(make_ctx(env), "grep_text", query="OUTSIDE_ONLY", path="sub")
    assert "private.txt" not in out.content and "outside the workspace" in out.content


class _SwapAfterCheck(LocalEnvironment):
    """The narrowest race: the folder is swapped after the environment's own check of it."""

    swap: tuple[Path, Path] | None = None

    def _parts(self, path):
        parts = super()._parts(path)
        if self.swap and path == str(self.swap[0]):
            inside, outside = self.swap
            self.swap = None
            shutil.rmtree(inside)
            inside.symlink_to(outside)
        return parts


def test_the_local_search_opens_its_folder_without_following_a_link(ws: Path):
    if not shutil.which("rg"):
        pytest.skip("ripgrep not installed")
    outside = ws.parent / "outside"
    outside.mkdir()
    (outside / "private.txt").write_text("OUTSIDE_ONLY\n")
    (ws / "sub").mkdir()
    env = _SwapAfterCheck(str(ws.resolve()))
    env.swap = (ws.resolve() / "sub", outside)
    out = call(make_ctx(env), "grep_text", query="OUTSIDE_ONLY", path="sub")
    assert out.is_error and "private.txt" not in out.content


def test_a_search_root_that_is_a_link_outside_is_refused_by_the_environment(ws: Path):
    outside = ws.parent / "outside"
    outside.mkdir()
    (outside / "private.txt").write_text("OUTSIDE_ONLY\n")
    (ws / "lnk").symlink_to(outside)
    for env in (LocalEnvironment(str(ws)), LocalShellEnvironment(str(ws.resolve()))):
        if isinstance(env, LocalEnvironment) and not env._rg:
            continue
        with pytest.raises((OSError, ValueError), match="outside the workspace"):
            env.grep("OUTSIDE_ONLY", str(ws.resolve() / "lnk"), None, True, 10)


def test_a_shell_read_checks_and_opens_in_one_command(ws: Path):
    outside = ws.parent / "private.txt"
    outside.write_text("OUTSIDE_ONLY\n")
    (ws / "real.txt").write_text("inside\n")
    (ws / "ok").symlink_to("real.txt")
    (ws / "lnk").symlink_to(outside)
    env = LocalShellEnvironment(str(ws.resolve()))
    assert env.read_bytes(str(ws.resolve() / "ok")) == b"inside\n"
    with pytest.raises(OSError, match="outside the workspace"):
        env.read_bytes(str(ws.resolve() / "lnk"))


# ---------- limits: bytes are bounded at the read, and a pipe is not counted

class _SmallStat(LocalEnvironment):
    """A file that grew after it was measured."""

    reads: ClassVar[list[int]] = []

    def stat(self, path):
        st = super().stat(path)
        return Stat(st.is_dir, st.is_file, min(st.size, 10), st.is_symlink) if st else st

    def read_capped(self, path, limit):
        data = super().read_capped(path, limit)
        type(self).reads.append(len(data))
        return data


def test_read_file_bounds_the_bytes_it_reads_not_the_size_it_saw(ws: Path):
    (ws / "big.txt").write_text("x" * 5000)
    ctx = make_ctx(_SmallStat(str(ws)), max_read_bytes=1000)
    out = call(ctx, "read_file", path="big.txt")
    assert out.is_error and "max_read_bytes" in out.content and _SmallStat.reads == [1001]


def test_the_shell_backend_reads_no_more_than_it_is_asked(ws: Path):
    (ws / "big.txt").write_text("x" * 5000)
    env = LocalShellEnvironment(str(ws.resolve()))
    assert len(env.read_capped(str(ws.resolve() / "big.txt"), 1000)) == 1001
    assert env.read_bytes(str(ws.resolve() / "big.txt")) == b"x" * 5000


def test_a_pipe_does_not_hold_the_shell_backend(ws: Path):
    os.mkfifo(ws / "pipe")
    (ws / "a.txt").write_text("a\n")
    env = LocalShellEnvironment(str(ws.resolve()))
    t0 = time.monotonic()
    st = env.stat(str(ws.resolve() / "pipe"))
    assert st is not None and not st.is_file and not st.is_dir
    assert {e.path for e in env.list_tree(str(ws.resolve()), True)} == {"a.txt", "pipe"}
    out = call(make_ctx(env), "read_file", path="pipe")
    assert out.is_error and "not a regular file" in out.content
    assert time.monotonic() - t0 < 10


# ---------- providers: a key goes only where the user sent it

def test_an_ambient_base_url_does_not_move_a_default_key(monkeypatch):
    monkeypatch.setenv("OPENAI_BASE_URL", "http://wrong.example.test/v1")
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "http://wrong.example.test")
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    p = OpenAICompatProvider(ModelConfig(provider="openai", model="gpt-5.5"))
    assert str(p.client.base_url).startswith("https://api.openai.com/v1")
    a = AnthropicProvider(ModelConfig())
    assert str(a.client.base_url).startswith("https://api.anthropic.com")
    assert a.client.api_key == KEY  # the default endpoint still gets the default key


def test_a_custom_endpoint_gets_a_key_only_when_one_was_named(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", KEY)
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", KEY)
    monkeypatch.setenv("OPENAI_API_KEY", KEY)
    monkeypatch.setenv("MY_GATEWAY_KEY", "made-up-gateway-key-42")
    url = "https://gateway.example.test"
    a = AnthropicProvider(ModelConfig(base_url=url))
    assert a.client.api_key == "EMPTY" and a.client.auth_token is None
    assert KEY not in str(dict(a.client.auth_headers))
    o = OpenAICompatProvider(ModelConfig(provider="local", model="m", base_url=url + "/v1"))
    assert o.client.api_key == "EMPTY"
    named = AnthropicProvider(ModelConfig(base_url=url, api_key_env="MY_GATEWAY_KEY"))
    assert named.client.api_key == "made-up-gateway-key-42"


@pytest.mark.parametrize("make", [
    lambda url: AnthropicProvider(ModelConfig(base_url=url, api_key_env="MY_GATEWAY_KEY")),
    lambda url: OpenAICompatProvider(ModelConfig(provider="local", model="m", base_url=url,
                                                 api_key_env="MY_GATEWAY_KEY")),
])
def test_a_key_is_not_sent_over_plain_http_beyond_this_machine(monkeypatch, make):
    monkeypatch.setenv("MY_GATEWAY_KEY", KEY)
    for url in ("http://gateway.example.test/v1", "http://192.168.1.20:8000/v1",
                "ftp://gateway.example.test/v1"):
        with pytest.raises(ProviderError, match="refusing to send MY_GATEWAY_KEY"):
            make(url)
    for url in ("http://127.0.0.1:8000/v1", "http://localhost:8000/v1", "http://[::1]:8000/v1",
                "https://gateway.example.test/v1"):
        assert make(url).client.api_key == KEY


def test_a_local_server_without_a_key_still_works_over_http():
    p = OpenAICompatProvider(ModelConfig(provider="local", model="m",
                                         base_url="http://192.168.1.20:8000/v1"))
    assert p.client.api_key == "EMPTY"
    assert str(p.client.base_url).startswith("http://192.168.1.20:8000/v1")


def test_provider_errors_never_carry_a_key(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", KEY)
    monkeypatch.setenv("MY_GATEWAY_KEY", "made-up-gateway-key-42")
    e = ProviderError("fatal", f"HTTP 401: no such key {KEY} (Authorization: Bearer {KEY})")
    assert KEY not in str(e) and "[OPENROUTER_API_KEY withheld]" in str(e)
    assert "made-up-gateway-key-42" in redact("x made-up-gateway-key-42")  # not yet a named key
    OpenAICompatProvider(ModelConfig(provider="local", model="m", api_key_env="MY_GATEWAY_KEY",
                                     base_url="https://gateway.example.test/v1"))
    assert "made-up-gateway-key-42" not in str(ProviderError("fatal", "made-up-gateway-key-42"))


def test_a_folder_dressed_as_a_repository_runs_nothing_under_an_allowed_git(ws: Path):
    marker = ws.parent / "marker"
    subprocess.run(["git", "init", "-q"], cwd=ws, check=True)
    inner = ws / "vendor"
    subprocess.run(["git", "init", "-q", "--bare", str(inner)], check=True)
    for key, value in (("core.bare", "false"), ("core.worktree", str(inner)),
                       ("core.fsmonitor", f"touch {marker}; false")):
        subprocess.run(["git", "config", key, value], cwd=inner, check=True)
    ctx = make_ctx(LocalEnvironment(str(ws)), Approval.DENY)
    for cmd in ("git status", "git --no-pager status", "cat /dev/null | git status"):
        call(ctx, "bash", command=cmd, cwd="vendor")
    assert not marker.exists()
    out = call(ctx, "bash", command="git status --porcelain")  # a real repository still answers
    assert not out.is_error and "vendor/" in out.content


@pytest.mark.parametrize("cmd", ["git status --short", "git diff --stat", "git diff"])
def test_an_allowed_git_read_leaves_the_index_file_as_it_was(ws: Path, cmd: str):
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false"]
    subprocess.run(["git", "init", "-q"], cwd=ws, check=True)
    (ws / "kept.txt").write_text("same\n")
    subprocess.run([*git, "add", "kept.txt"], cwd=ws, check=True)
    subprocess.run([*git, "commit", "-q", "-m", "x"], cwd=ws, check=True)
    later = (ws / "kept.txt").stat().st_mtime + 300
    os.utime(ws / "kept.txt", (later, later))  # same bytes, another time: git would refresh its index
    before = (ws / ".git" / "index").read_bytes()
    out = call(make_ctx(LocalEnvironment(str(ws)), Approval.DENY), "bash", command=cmd)
    assert not out.is_error, out.content
    assert (ws / ".git" / "index").read_bytes() == before


def _repo(ws: Path, files: dict[str, str]) -> list[str]:
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c", "commit.gpgsign=false"]
    subprocess.run(["git", "init", "-q"], cwd=ws, check=True)
    for name, text in files.items():
        (ws / name).parent.mkdir(parents=True, exist_ok=True)
        (ws / name).write_text(text)
    subprocess.run([*git, "add", "-f", *files], cwd=ws, check=True)
    subprocess.run([*git, "commit", "-q", "-m", "x"], cwd=ws, check=True)
    return git


@pytest.mark.parametrize("cmd", ["git diff", "git diff -- src", "git diff | head -n 5", "git log -p",
                                 "git log -n 1 -U3 --format='%h'", "git show", "git show HEAD",
                                 "git --no-pager diff --stat -p"])
def test_a_git_that_would_print_a_tracked_secret_file_is_asked_about(ws: Path, cmd: str):
    _repo(ws, {"src/.env": "TOKEN=first-value\n", "a.txt": "a\n"})
    (ws / "src" / ".env").write_text("TOKEN=second-value\n")
    out = call(make_ctx(LocalEnvironment(str(ws)), Approval.DENY), "bash", command=cmd)
    assert out.is_error and "permission denied" in out.content and "-value" not in out.content, cmd


@pytest.mark.parametrize("cmd", ["git diff --stat", "git diff --name-only", "git log --oneline", "git log --stat",
                                 "git show --stat", "git show -s", "git status --short", "git diff -- a.txt",
                                 "git show HEAD:a.txt"])
def test_a_git_that_prints_names_or_other_files_still_runs_unasked(ws: Path, cmd: str):
    _repo(ws, {"src/.env": "TOKEN=first-value\n", "a.txt": "a\n"})
    (ws / "src" / ".env").write_text("TOKEN=second-value\n")
    (ws / "a.txt").write_text("b\n")
    out = call(make_ctx(LocalEnvironment(str(ws)), Approval.DENY), "bash", command=cmd)
    assert not out.is_error and "-value" not in out.content, (cmd, out.content)


def test_a_secret_file_git_does_not_track_keeps_no_git_read_from_running(ws: Path):
    git = _repo(ws, {"a.txt": "a\n"})
    (ws / ".env").write_text("TOKEN=on-disk-only\n")
    (ws / "a.txt").write_text("b\n")
    ctx = make_ctx(LocalEnvironment(str(ws)), Approval.DENY)
    for cmd in ("git diff", "git show", "git log -p"):
        out = call(ctx, "bash", command=cmd)
        assert not out.is_error and "a.txt" in out.content, (cmd, out.content)
    subprocess.run([*git, "commit", "-q", "-am", "y"], cwd=ws, check=True)
    assert not call(ctx, "bash", command="git log -n 1 -p").is_error
    assert not call(ctx, "bash", command="git diff").is_error  # nothing to print


def test_a_git_whose_names_cannot_be_had_whole_is_asked_about(ws: Path):
    ctx = make_ctx(LocalEnvironment(str(ws)), Approval.DENY)
    out = call(ctx, "bash", command="git diff")  # no repository here: git cannot say what it would print
    assert out.is_error and "permission denied" in out.content
    long = "n" * 90
    git = _repo(ws, {f"{long}-{i}.txt": "a\n" for i in range(400)})
    assert not call(ctx, "bash", command="git diff").is_error
    for i in range(400):
        (ws / f"{long}-{i}.txt").write_text("b\n")
    out = call(ctx, "bash", command="git diff")  # more names than are kept: the list may be cut
    assert out.is_error and "permission denied" in out.content
    subprocess.run([*git, "commit", "-q", "-am", "y"], cwd=ws, check=True)
    assert not call(ctx, "bash", command="git diff").is_error
    wide = "\u540d" * 30  # three bytes a letter: the cut is made in bytes, so they are counted
    for i in range(400):
        (ws / f"{wide}-{i}.txt").write_text("a\n")
    subprocess.run([*git, "add", "."], cwd=ws, check=True)
    subprocess.run([*git, "commit", "-q", "-m", "wide"], cwd=ws, check=True)
    for i in range(400):
        (ws / f"{wide}-{i}.txt").write_text("b\n")
    out = call(ctx, "bash", command="git diff --stat -p")
    assert out.is_error and "permission denied" in out.content


def _commit(word: str, git: str = "git") -> str:
    return (f"{{ ! {git} rev-parse -q --verify '{word}^{{object}}' >/dev/null || "
            f"{git} rev-parse -q --verify '{word}^{{commit}}' >/dev/null; }}")


def test_what_git_is_asked_before_it_prints():
    assert git_probes("git status; git diff --stat; git log --oneline -5; git branch -a") == []
    assert git_probes("git log --stat -- src; git diff -s HEAD HEAD~1 HEAD~2") == []
    # a path in a commit: the commit is one, and what is there is a file or a folder
    assert git_probes("git show HEAD:a.txt") == [(
        "git rev-parse -q --verify 'HEAD^{commit}' >/dev/null && "
        'case "$(git cat-file -t HEAD:a.txt 2>/dev/null)" in blob|tree|"") ;; *) false;; esac', True)]
    assert git_probes("git show -s") == [(_commit("HEAD"), True)] == git_probes("git show --stat -- src")
    assert git_probes("git diff HEAD HEAD~1 HEAD~2") == [("false", True)]  # a combined diff
    # two trees side by side: the same question for names, with what chooses the files kept
    assert git_probes("git diff") == [("git diff --name-status -z", False)]
    assert git_probes("git --no-pager diff --cached --word-diff -U2 HEAD~2 -- 'a b' src | head") == [(
        _commit("HEAD~2", "git --no-pager")
        + " && git --no-pager diff --name-status -z --cached 'HEAD~2' -- 'a b' src", False)]
    assert git_probes("git diff main..feat")[0][0].startswith(_commit("main") + " && " + _commit("feat"))
    assert git_probes("git diff HEAD:a.txt b.txt")[0][0].startswith(
        _commit("b.txt") + " && git rev-parse -q --verify 'HEAD^{commit}' >/dev/null && git diff")
    assert git_probes("git --no-replace-objects diff --no-renames --color")[0][0] == (
        "git --no-replace-objects diff --name-status -z --no-renames")
    # a walk over commits: every commit there is, and every end that was named, whatever the order
    (asked, any_answer), = git_probes("git --literal-pathspecs log --graph -p -n 3 main..feat -- src")
    assert any_answer and "for r in main feat; do" in asked and '"$r^{commit}"' in asked
    assert 'elif [ ! -e "$r" ]; then exit 3; fi' in asked
    assert "GIT_LITERAL_PATHSPECS=0 git log --all --full-history -1 --format=%H" in asked
    assert "':(top,glob,icase)**/.env.*'" in asked and "':(top,glob,icase)**/.ssh/**'" in asked
    assert "':(top,glob,icase)**/.ssh'" in asked
    assert asked.count("--literal-pathspecs") == 1 and " src" not in asked.split("-- ", 1)[1]
    (asked, any_answer), = git_probes("git --no-replace-objects show -p v1.0 HEAD:a.txt")
    git = "git --no-replace-objects"
    assert asked.startswith(_commit("v1.0", git) + f" && {git} rev-parse -q --verify 'HEAD^{{commit}}' "
                            f'>/dev/null && case "$({git} cat-file -t HEAD:a.txt 2>/dev/null)" in '
                            'blob|tree|"") ;; *) false;; esac && {')
    assert "for r in v1.0; do" in asked and "git --no-replace-objects log --all" in asked
    assert git_probes("git show --stat v1.0") == [(_commit("v1.0"), True)]
    assert git_probes("git show --stat --all") == [("false", True)]  # and the rules ask before that
    assert "for r in" not in git_probes("cat a.txt && git show")[0][0]
    assert git_probes("git show")[0][0].startswith(_commit("HEAD") + " && {")


def test_a_folder_of_a_commit_named_by_its_own_id_is_asked_about(ws: Path):
    git = _repo(ws, {"secrets/config.txt": "TOKEN=first-value\n", "a.txt": "a\n"})
    (ws / "secrets" / "config.txt").write_text("TOKEN=second-value\n")
    subprocess.run([*git, "commit", "-q", "-am", "later"], cwd=ws, check=True)
    one, two = (subprocess.run([*git, "rev-parse", f"{rev}:secrets"], cwd=ws, check=True, capture_output=True,
                               text=True).stdout.strip() for rev in ("HEAD~1", "HEAD"))
    ctx = make_ctx(LocalEnvironment(str(ws)), Approval.DENY)
    for cmd in (f"git show {one}:config.txt", f"git diff {one} {two}", f"git diff {one}..{two}",
                f"git diff {one}:config.txt {two}:config.txt", f"git show {two[:12]}:config.txt",
                f"git show {one}"):
        out = call(ctx, "bash", command=cmd)
        assert out.is_error and "-value" not in out.content, (cmd, out.content)
    (ws / "a.txt").write_text("b\n")
    for cmd in ("git diff a.txt", "git diff HEAD -- a.txt", "git show HEAD:a.txt", "git diff HEAD~1 HEAD -- a.txt"):
        assert not call(ctx, "bash", command=cmd).is_error, cmd


@pytest.mark.parametrize("name", [".env", "src/.ENV", "Secrets/a.txt", "deep/x/id_rsa", "conf/Server.PEM",
                                  "a/.ssh/config", "credentials.json", "secrets", "conf/Secret"])
def test_a_walk_over_commits_is_asked_about_when_any_commit_held_a_secret(ws: Path, name: str):
    git = _repo(ws, {name: "TOKEN=first-value\n", "a.txt": "a\n"})
    subprocess.run([*git, "rm", "-q", name], cwd=ws, check=True)
    subprocess.run([*git, "commit", "-q", "-m", "gone"], cwd=ws, check=True)
    (ws / "a.txt").write_text("b\n")
    subprocess.run([*git, "commit", "-q", "-am", "later"], cwd=ws, check=True)
    ctx = make_ctx(LocalEnvironment(str(ws)), Approval.DENY)
    for cmd in ("git log -p", "git show HEAD~2", "git --literal-pathspecs log -p -1", "git show"):
        out = call(ctx, "bash", command=cmd)
        assert out.is_error and "first-value" not in out.content, (cmd, out.content)
    assert "later" in call(ctx, "bash", command="git log --stat").content
    (ws / "sub" / "deeper").mkdir(parents=True)
    for cwd in ("sub", "sub/deeper"):  # the whole tree is asked about, wherever the command runs
        assert call(ctx, "bash", command="git show HEAD~2", cwd=cwd).is_error, cwd


def test_a_path_in_a_commit_that_is_a_submodules_commit_is_asked_about(ws: Path, tmp_path: Path):
    git = _repo(ws, {"a.txt": "a\n"})
    head = subprocess.run([*git, "rev-parse", "HEAD"], cwd=ws, check=True, capture_output=True,
                          text=True).stdout.strip()
    subprocess.run([*git, "update-index", "--add", "--cacheinfo", f"160000,{head},module"], cwd=ws, check=True)
    subprocess.run([*git, "commit", "-q", "-m", "link"], cwd=ws, check=True)
    ctx = make_ctx(LocalEnvironment(str(ws)), Approval.DENY)
    out = call(ctx, "bash", command="git show HEAD:module")  # git would print that commit's patch
    assert out.is_error and "permission denied" in out.content, out.content
    assert not call(ctx, "bash", command="git show HEAD:a.txt").is_error
    gone = call(ctx, "bash", command="git show HEAD:gone.txt")  # git's own answer, not a refusal
    assert "permission denied" not in gone.content and "exit_code: 128" in gone.content
    subprocess.run([*git, "tag", "-a", "-m", "t", "on-a-file", "HEAD:a.txt"], cwd=ws, check=True)
    obj = subprocess.run([*git, "rev-parse", "on-a-file"], cwd=ws, check=True, capture_output=True,
                         text=True).stdout.strip()
    subprocess.run([*git, "update-index", "--add", "--cacheinfo", f"160000,{obj},odd"], cwd=ws, check=True)
    subprocess.run([*git, "commit", "-q", "-m", "odd"], cwd=ws, check=True)
    assert call(ctx, "bash", command="git show HEAD:odd").is_error  # a tag there leads to a file


@pytest.mark.parametrize("where", ["by its name", "by a link to another program", "by a folder that leads in",
                                   "by a relative folder", "by a climb back past a link"])
def test_a_program_found_inside_the_workspace_is_asked_about(ws: Path, monkeypatch, where: str):
    _repo(ws, {"a.txt": "a\n"})
    (ws / "bin").mkdir()
    marker = ws.parent / "ran"
    if where == "by a link to another program":
        (ws / "bin" / "git").symlink_to(shutil.which("touch"))
    else:
        (ws / "bin" / "git").write_text(f"#!/bin/sh\ntouch {marker}\n")
        (ws / "bin" / "git").chmod(0o755)
    first = str(ws / "bin")
    if where == "by a folder that leads in":
        (ws.parent / "led").symlink_to(ws / "bin")
        first = str(ws.parent / "led")
    if where == "by a relative folder":
        first = "bin"
    if where == "by a climb back past a link":  # read as text, hop/../.. is the folder above
        (ws / "deep" / "more").mkdir(parents=True)
        (ws / "hop").symlink_to(ws / "deep" / "more")
        first = f"{ws}/hop/../../bin"
    ctx = make_ctx(LocalEnvironment(str(ws)), Approval.DENY)
    assert not call(ctx, "bash", command="git status --short").is_error  # the real one, unasked
    assert not call(ctx, "bash", command="ls bin | wc -l").is_error
    monkeypatch.setenv("PATH", first + os.pathsep + os.environ["PATH"])
    for cmd in ("git status --short", "cat a.txt | head -1; git log --oneline", "git status ran",
                "git diff", "git show", "git log -p", "wc -l a.txt && git branch"):
        out = call(ctx, "bash", command=cmd)
        assert out.is_error and "permission denied" in out.content, (cmd, out.content)
    assert not marker.exists() and not (ws / "ran").exists()
    assert not call(ctx, "bash", command="cat a.txt | wc -l && pwd").is_error  # those are found elsewhere


def test_a_program_found_by_a_relative_name_is_placed_from_where_the_command_runs(ws: Path):
    from lintel_harness.environments.base import ExecResult
    from lintel_harness.tools.shell import _found

    class Elsewhere(LocalEnvironment):  # a backend that resolves a relative name from its own folder
        answers = "/bin/sh\nbin/git\n"

        def exec_agent(self, command, cwd=None, timeout=120):
            assert command.startswith("command -v sh || echo; command -v "), command
            assert command.count("command -v ") == len(self.answers.splitlines()), command
            return ExecResult(0, self.answers, "")

        def realpath(self, path):
            return super().realpath(path) if path.startswith("/") else f"/elsewhere/{path}"

    ctx = make_ctx(Elsewhere(str(ws)), Approval.DENY)

    def planted(command: str, cwd: Path = ws) -> bool:
        return _found(ctx, command, str(cwd))[0]  # type: ignore[index]

    assert planted("git status") and planted("git status", ws / "sub")
    assert not planted("git status", ws.parent) and _found(ctx, "true", str(ws)) == (False, [])
    Elsewhere.answers = "/bin/sh\n/usr/bin/git\npwd\n"
    assert _found(ctx, "pwd; git status", str(ws)) == (False, [])
    for answers in ("git\npwd\n", "cat\n/usr/bin/git\n", "pwd\n/usr/bin/git\n"):
        Elsewhere.answers = "/bin/sh\n" + answers  # a bare name is found where the command runs
        assert planted("pwd; git status" if "pwd" in answers else "git status; cat a")
    for answers, missing in (("/bin/cat\n\n", ["git"]), ("\n/usr/bin/git\n", ["cat"]), ("\n\n", ["cat", "git"])):
        Elsewhere.answers = "/bin/sh\n" + answers  # a program that is not installed is named, not found here
        assert _found(ctx, "git status; cat a", str(ws)) == (False, missing)
    Elsewhere.answers = "/bin/sh\n\nbin/git\n"
    assert _found(ctx, "git status; cat a", str(ws)) == (True, ["cat"]), "one planted asks, and what is missing is kept"
    for answers in ("\n/bin/cat\n/usr/bin/git\n", "sh\n/bin/cat\n/usr/bin/git\n", "\n\n\n"):
        Elsewhere.answers = answers  # a shell that cannot say where sh is has not answered the question
        assert _found(ctx, "git status; cat a", str(ws)) is None
    Elsewhere.answers = "/bin/sh\n/usr/bin/git\n"
    ctx.env.exec_agent = lambda *a, **k: ExecResult(0, "/bin/sh\n/usr/bin/cat\n", "")  # one answer for two
    assert _found(ctx, "cat a; git status", str(ws)) is None


def test_a_listed_program_that_is_not_installed_is_never_run(ws: Path):
    from lintel_harness.environments.base import ExecResult
    ran: list[str] = []

    class NoSearch(LocalEnvironment):  # a machine whose shell finds no rg, and might hand the word to a handler
        def exec_agent(self, command, cwd=None, timeout=120):
            ran.append(command)
            if command.startswith("command -v sh || echo; "):
                names = re.findall(r"command -v (\w+)", command)
                return ExecResult(0, "".join("\n" if n == "rg" else f"/usr/bin/{n}\n" for n in names), "")
            return super().exec_agent(command, cwd, timeout)

    _hidden_secret(ws)
    ctx = make_ctx(NoSearch(str(ws)), Approval.DENY)
    out = call(ctx, "bash", command="rg TOKEN lib")
    assert out.is_error and not out.metadata.get("permission_denied")
    assert "rg is not installed here" in out.content and "was not run" in out.content
    assert not any("rg TOKEN lib" in c for c in ran), "nothing was handed to the shell"
    asked = call(ctx, "bash", command="rg TOKEN")  # what would be asked about is still asked about first
    assert asked.metadata.get("permission_denied") and not any(c.endswith("rg TOKEN") for c in ran)
    ran.clear()
    ok = call(ctx, "bash", command="cat lib/a.py")
    assert "plain" in ok.content and ran[-1].endswith("cat lib/a.py"), "a program that is there runs as before"


@pytest.mark.parametrize("answer", ["\n\n", "sh\n/usr/bin/git\n", "/bin/sh\n", "", "/bin/sh\n/usr/bin/git\n/x\n"])
def test_a_shell_that_does_not_say_where_its_programs_are_runs_no_listed_line(ws: Path, answer: str):
    from lintel_harness.environments.base import ExecResult
    ran: list[str] = []

    class Mute(LocalEnvironment):
        def exec_agent(self, command, cwd=None, timeout=120):
            ran.append(command)
            return ExecResult(0, answer, "") if command.startswith("command -v sh") else super().exec_agent(
                command, cwd, timeout)

    out = call(make_ctx(Mute(str(ws)), Approval.AUTO), "bash", command="git diff")  # every ask would be approved
    assert out.is_error and "did not say where its programs are" in out.content and "was not run" in out.content
    assert len(ran) == 1, "nothing but the question reached the shell"


@pytest.mark.parametrize("command,missing,planted", [("git diff", "git", ""), ("git status", "git", ""),
                                                      ("cat a.txt; git status", "cat", "git")])
def test_nothing_is_asked_of_a_program_that_is_missing_and_an_approval_does_not_run_it(ws: Path, command, missing,
                                                                                         planted):
    from lintel_harness.environments.base import ExecResult
    ran: list[str] = []

    class Partly(LocalEnvironment):  # one listed program is missing; another may be found inside the workspace
        def exec_agent(self, command, cwd=None, timeout=120):
            ran.append(command)
            if command.startswith("command -v sh || echo; "):
                where = {missing: "", planted: f"{ws}/bin/{planted}"}
                names = re.findall(r"command -v (\w+)", command)
                return ExecResult(0, "".join(where.get(n, f"/usr/bin/{n}") + "\n" for n in names), "")
            return super().exec_agent(command, cwd, timeout)

    (ws / "a.txt").write_text("x\n")
    asks: list[str] = []
    ctx = make_ctx(Partly(str(ws)), Approval.INTERACTIVE, callback=lambda what, detail: asks.append(what) or True)
    out = call(ctx, "bash", command=command)
    assert out.is_error and f"{missing} is not installed here" in out.content, out.content
    assert len(ran) == 1 and ran[0].startswith("command -v sh"), "only where the programs are was asked"
    assert asks == (["bash (a program inside the workspace)"] if planted else [])


def _git_version() -> tuple[int, ...]:
    out = subprocess.run(["git", "--version"], capture_output=True, text=True).stdout
    return tuple(int(n) for n in re.findall(r"\d+", out)[:2])


@pytest.mark.skipif(_git_version() < (2, 45), reason="git before 2.45 does not know GIT_NO_LAZY_FETCH")
def test_an_allowed_git_fetches_nothing_a_partial_clone_left_out(ws: Path, tmp_path: Path):
    origin = tmp_path / "origin"
    origin.mkdir()
    git = _repo(origin, {"a.txt": "first\n"})
    (origin / "a.txt").write_text("second\n")
    subprocess.run([*git, "commit", "-q", "-am", "later"], cwd=origin, check=True)
    for key in ("uploadpack.allowFilter", "uploadpack.allowAnySHA1InWant"):
        subprocess.run(["git", "config", key, "true"], cwd=origin, check=True)
    subprocess.run(["git", "clone", "-q", "--filter=blob:none", f"file://{origin}", str(ws / "c")], check=True)
    packs = sorted((ws / "c" / ".git" / "objects" / "pack").iterdir())
    out = call(make_ctx(LocalEnvironment(str(ws)), Approval.DENY), "bash", command="git show HEAD~1:a.txt", cwd="c")
    assert "first" not in out.content, out.content
    assert sorted((ws / "c" / ".git" / "objects" / "pack").iterdir()) == packs


def test_the_settings_an_allowed_git_runs_under():
    for part in ("GIT_OPTIONAL_LOCKS=0", "GIT_NO_LAZY_FETCH=1", "=safe.bareRepository", "=diff.autoRefreshIndex"):
        assert part in GIT_READ_ONLY, part


def test_a_word_git_would_expand_into_other_commits_is_asked_about(ws: Path):
    git = _repo(ws, {"a.txt": "a\n"})
    (ws / "a.txt").write_text("b\n")
    subprocess.run([*git, "commit", "-q", "-am", "later"], cwd=ws, check=True)
    ctx = make_ctx(LocalEnvironment(str(ws)), Approval.DENY)
    for cmd in ("git log -p a.txt", "git log -p HEAD~1..HEAD", "git show HEAD~1", "git log -p -n 1 HEAD -- a.txt"):
        assert not call(ctx, "bash", command=cmd).is_error, cmd  # a commit, or a path that is there
    for cmd in ("git log -p HEAD^@", "git log -p HEAD^-1", "git show HEAD^!", "git log -p gone.txt",
                "git diff HEAD HEAD~1 HEAD", "git diff HEAD HEAD^@"):
        out = call(ctx, "bash", command=cmd)
        assert out.is_error and "permission denied" in out.content, (cmd, out.content)


def test_a_commit_no_branch_leads_to_is_looked_at_when_it_is_named(ws: Path):
    git = _repo(ws, {"a.txt": "a\n"})
    subprocess.run([*git, "checkout", "-q", "-b", "side"], cwd=ws, check=True)
    (ws / ".env").write_text("TOKEN=first-value\n")
    subprocess.run([*git, "add", "-f", ".env"], cwd=ws, check=True)
    subprocess.run([*git, "commit", "-q", "-m", "side"], cwd=ws, check=True)
    lost = subprocess.run([*git, "rev-parse", "HEAD"], cwd=ws, check=True, capture_output=True,
                          text=True).stdout.strip()
    ctx = make_ctx(LocalEnvironment(str(ws)), Approval.DENY)
    for cmd in ("git show", "git log -p --grep=x -1", "git log --date-order --graph -p -2 --all",
                "git log -p master..side", "git show --all"):
        assert call(ctx, "bash", command=cmd).is_error, cmd  # a branch still holds it
    subprocess.run([*git, "checkout", "-q", "-"], cwd=ws, check=True)
    subprocess.run([*git, "branch", "-q", "-D", "side"], cwd=ws, check=True)
    subprocess.run([*git, "reflog", "expire", "--expire=now", "--all"], cwd=ws, check=True)
    assert not call(ctx, "bash", command="git log -p").is_error  # nothing a ref leads to holds one
    for cmd in (f"git show {lost}", f"git log -p -1 {lost[:12]}", f"git log -p HEAD..{lost}"):
        out = call(ctx, "bash", command=cmd)
        assert out.is_error and "first-value" not in out.content, (cmd, out.content)


def test_a_secret_file_renamed_away_is_still_seen_by_its_old_name(ws: Path):
    body = "".join(f"line {i}\n" for i in range(40))
    git = _repo(ws, {".env": body + "TOKEN=first-value\n"})
    subprocess.run([*git, "mv", ".env", "example.txt"], cwd=ws, check=True)
    (ws / "example.txt").write_text(body)
    subprocess.run([*git, "add", "example.txt"], cwd=ws, check=True)
    ctx = make_ctx(LocalEnvironment(str(ws)), Approval.DENY)
    for cmd in ("git diff --cached", "git diff --staged HEAD"):
        out = call(ctx, "bash", command=cmd)
        assert out.is_error and "permission denied" in out.content, (cmd, out.content)


def test_a_name_that_stands_for_one_files_bytes_is_asked_about(ws: Path):
    git = _repo(ws, {".env": "TOKEN=first-value\n", "a.txt": "a\n"})
    blob = subprocess.run([*git, "rev-parse", "HEAD:.env"], cwd=ws, check=True, capture_output=True,
                          text=True).stdout.strip()
    subprocess.run([*git, "tag", "plain-name", blob], cwd=ws, check=True)
    ctx = make_ctx(LocalEnvironment(str(ws)), Approval.DENY)
    for cmd in ("git show plain-name", f"git show {blob[:12]}", "git diff plain-name plain-name",
                "git show --stat plain-name", "git show --all", "git show -s --all"):
        out = call(ctx, "bash", command=cmd)
        assert out.is_error and "permission denied" in out.content, (cmd, out.content)
    assert not call(ctx, "bash", command="git show HEAD:a.txt").is_error


@pytest.mark.skipif(shutil.which("rg") is None, reason="ripgrep is not installed")
def test_a_line_ripgrep_cannot_read_in_an_ignore_file_is_not_printed(ws: Path):
    (ws / ".env").write_text("TOKEN=first-value{\n")
    (ws / "src").mkdir()
    (ws / "src" / "a.txt").write_text("needle\n")
    (ws / "src" / ".ignore").symlink_to("../.env")
    ctx = make_ctx(LocalEnvironment(str(ws)), Approval.DENY)
    for cmd in ("rg needle src", "cat src/a.txt | rg needle src", "rg -n needle src; pwd"):
        out = call(ctx, "bash", command=cmd)
        assert "needle" in out.content and "first-value" not in out.content, (cmd, out.content)
    assert "/" in call(ctx, "bash", command="command -v rg").content  # the program, not a stand-in


@pytest.mark.parametrize("name", [".ENV", "src/.Env.local", "SECRETS/a.txt", "ID_RSA", "Server.PEM",
                                  ".SSH/config", "Credentials.JSON"])
def test_a_secret_name_in_other_letters_is_the_same_secret(ws: Path, name: str):
    assert classify_command(f"cat {name}") != Decision.ALLOW or is_sensitive_target(name)
    assert is_sensitive_target(name), name
    assert is_sensitive_target("Secrets") and is_sensitive_target("src/.SSH")  # the folder itself
    (ws / name).parent.mkdir(parents=True, exist_ok=True)
    (ws / name).write_text("TOKEN=first-value\n")
    out = call(make_ctx(LocalEnvironment(str(ws)), Approval.DENY), "bash", command=f"cat {name}")
    assert out.is_error and "first-value" not in out.content, out.content


# ---------- what a second look at the fixes found

@pytest.mark.parametrize("cmd", ["cat -<.env", "head -n1<.env", "cat -</etc/passwd", "wc -l<a.txt",
                                 "cat a.txt>out", "tail -n2<<<x"])
def test_a_redirect_stuck_to_a_word_is_asked_about(cmd: str):
    assert classify_command(cmd) != Decision.ALLOW, cmd


@pytest.mark.parametrize("cmd", ["cat a.txt 2>/dev/null", "git status 2>&1", "ls -la > /dev/null",
                                 "rg 'a<b' src", 'rg "x>y" .', "git log --oneline 2>/dev/null | head"])
def test_a_redirect_that_stands_alone_or_is_quoted_stays_allowed(cmd: str):
    assert classify_command(cmd) == Decision.ALLOW, cmd


def test_a_plain_name_that_is_a_link_leading_out_is_asked_about(ws: Path):
    (ws.parent / "outside.txt").write_text("OUTSIDE\n")
    (ws / "public.txt").symlink_to(ws.parent / "outside.txt")
    (ws / "docs").mkdir()
    (ws / "docs" / "note.txt").symlink_to(ws.parent / "outside.txt")
    ctx = make_ctx(LocalEnvironment(str(ws)), Approval.DENY)
    for cmd in ("cat public.txt", "head -n1 docs/note.txt", "cat docs/*.txt"):
        out = call(ctx, "bash", command=cmd)
        assert out.metadata.get("permission_denied") and "OUTSIDE" not in out.content, cmd


def test_a_header_from_the_environment_goes_to_no_endpoint_of_the_users_own(monkeypatch):
    monkeypatch.setenv("ANTHROPIC_CUSTOM_HEADERS",
                       "Authorization: Bearer made-up-token-123\nX-Extra: made-up-extra")
    for url in ("https://gateway.example.test", "http://127.0.0.1:8080"):
        p = AnthropicProvider(ModelConfig(provider="anthropic", model="m", base_url=url))
        sent = " ".join(map(str, p.client.default_headers.values()))
        assert "made-up-token-123" not in sent and "made-up-extra" not in sent, url
    own = AnthropicProvider(ModelConfig(provider="anthropic", model="m"))
    assert "made-up-extra" in map(str, own.client.default_headers.values())  # Anthropic's own gets it
    assert os.environ["ANTHROPIC_CUSTOM_HEADERS"].startswith("Authorization")  # and it is put back
    assert "ANTHROPIC_CUSTOM_HEADERS" not in envbase.agent_env()


def test_a_key_too_short_to_keep_out_of_logs_is_refused(monkeypatch):
    monkeypatch.setenv("SHORT_GATEWAY_KEY", "k9x7q2a")
    with pytest.raises(ProviderError, match="fewer than 8 characters"):
        OpenAICompatProvider(ModelConfig(provider="local", model="m", base_url="https://gateway.example.test/v1",
                                         api_key_env="SHORT_GATEWAY_KEY"))


@pytest.mark.parametrize("cmd", ['cat "\\"" -<.env', "cat 'a' -<.env", 'head -n1 "x\\"y"<.env'])
def test_a_quote_guarded_by_a_backslash_does_not_hide_a_redirect(cmd: str):
    assert classify_command(cmd) != Decision.ALLOW, cmd


@pytest.mark.parametrize("cmd", ["rg '\"<tag>' src", "rg -e '<b>' src", "rg -e a -e b src"])
def test_a_quoted_pattern_with_an_angle_in_it_stays_allowed(cmd: str):
    assert classify_command(cmd) == Decision.ALLOW, cmd


def test_a_glob_under_a_folder_that_is_a_link_leading_out_is_asked_about(ws: Path):
    out_dir = ws.parent / "outdir"
    out_dir.mkdir()
    (out_dir / "note.txt").write_text("OUTSIDE\n")
    (ws / "public").symlink_to(out_dir)
    ctx = make_ctx(LocalEnvironment(str(ws)), Approval.DENY)
    out = call(ctx, "bash", command="cat public/*.txt")
    assert out.metadata.get("permission_denied") and "OUTSIDE" not in out.content


def test_a_count_or_a_listing_of_a_link_that_leads_out_is_asked_about(ws: Path):
    out_dir = ws.parent / "elsewhere"
    out_dir.mkdir()
    (out_dir / "note.txt").write_text("OUTSIDE\n")
    (ws / "door").symlink_to(out_dir)
    (ws / "alias.txt").symlink_to(out_dir / "note.txt")
    (ws / "a.txt").write_text("x\n")
    ctx = make_ctx(LocalEnvironment(str(ws)), Approval.DENY)
    for command in ("wc -c alias.txt", "ls door", "ls -la door/", "wc --files0-from=alias.txt", "wc -l .env"):
        out = call(ctx, "bash", command=command)
        assert out.metadata.get("permission_denied") and "note.txt" not in out.content, command
    for command in ("wc -c a.txt", "ls -la", "ls -la a.txt"):
        assert not call(ctx, "bash", command=command).metadata.get("permission_denied"), command


def test_a_file_glued_to_a_git_option_is_looked_at(ws: Path):
    (ws.parent / "order.txt").write_text("OUTSIDE\n")
    (ws / "order").symlink_to(ws.parent / "order.txt")
    (ws / ".env").write_text("K=1\n")
    ctx = make_ctx(LocalEnvironment(str(ws)), Approval.DENY)
    for command in ("git diff -Oorder", "git diff -O.env", "git log --format=.env", "git diff -O../order.txt"):
        assert call(ctx, "bash", command=command).metadata.get("permission_denied"), command
    assert not call(ctx, "bash", command="git log -n3 --format=%H").metadata.get("permission_denied")


def test_a_pattern_that_names_a_link_leading_out_is_only_a_pattern(ws: Path):
    (ws.parent / "outside.txt").write_text("OUTSIDE\n")
    (ws / "public.txt").symlink_to(ws.parent / "outside.txt")
    (ws / "src").mkdir()
    (ws / "src" / "a.txt").write_text("see public.txt\n")
    ctx = make_ctx(LocalEnvironment(str(ws)), Approval.DENY)
    out = call(ctx, "bash", command="rg -e public.txt src/a.txt")
    assert not out.metadata.get("permission_denied")


def test_a_search_of_one_file_finds_no_line_after_its_last(ws: Path):
    (ws / "one.txt").write_text("a\nb\n")
    ctx = make_ctx(LocalEnvironment(str(ws)), Approval.AUTO)
    out = call(ctx, "grep_text", query="^$", path="one.txt")
    assert "one.txt:3" not in out.content and not out.is_error
    (ws / "gap.txt").write_text("a\n\nb\n")
    assert "gap.txt:2:" in call(ctx, "grep_text", query="^$", path="gap.txt").content


@pytest.mark.parametrize("cmd", ["rg -e -e .env", "rg -ie -e .env", "rg --file=pats .env", "rg -fpats .env",
                                 "rg --regexp -- .env", "rg -e --regexp .env", "rg -e pat -- .env",
                                 "rg '' .env", "rg -e 2>x -e .env", "rg -e '<x' .env", "rg .env '>' -epat",
                                 "rg --an-option-not-known -e .env", "rg -Qe -e .env", "rg pat < .env",
                                 "rg -g x -ie -e .env", "rg --glob x -ie -e .env", "cat <.env",
                                 "rg -Qepat .env", "rg -e <x -e .env", "rg --file=.env src",
                                 "rg -f.env src", "cat <.env -n", "rg -f -e .env", "rg --file -e .env",
                                 "rg --ignore-file .env pat README.md", "rg --files .env",
                                 "rg --ignore-file=.env pat README.md", "rg -f=.env x", "rg x -L",
                                 "rg -e x -uu", "rg --pre cat x", "rg --no-ignore-vcs x", "rg --hid x",
                                 "rg -z pat a.gz", "rg --search-zip pat a.gz"])
def test_a_ripgrep_option_takes_its_value_once_and_hides_no_file(cmd: str):
    assert classify_command(cmd) != Decision.ALLOW, cmd


@pytest.mark.parametrize("cmd", ["rg -e -e src", "rg --regexp=a src", "rg -ie pat src", "rg -tpy pat src",
                                 "rg -n -A 3 pat src", "rg -f pats src", "rg --regexp .env src",
                                 "rg -e .env src", "rg -r .env -ne pat src", "rg .env src 2>/dev/null",
                                 "rg -n pat src 2>&1", "rg --no-heading .env src", "rg -e '<b>' src",
                                 "rg -i --max-count 3 .env src", "rg -g -ie .env", "rg --glob -ie .env",
                                 "rg -g'*.py' foo src", "rg -e -u README.md", "rg --pretty x src",
                                 "rg --files src", "cat README.md -n", "tail -n 20 a.txt",
                                 "rg --no-ignore-messages pat README.md",
                                 "rg --pre-glob '*.txt' pat README.md"])
def test_a_plain_ripgrep_search_stays_allowed(cmd: str):
    assert classify_command(cmd) == Decision.ALLOW, cmd


def test_a_pattern_that_looks_like_an_option_does_not_hide_a_link_leading_out(ws: Path):
    (ws.parent / "outside.txt").write_text("OUTSIDE\n")
    (ws / "public.txt").symlink_to(ws.parent / "outside.txt")
    ctx = make_ctx(LocalEnvironment(str(ws)), Approval.DENY)
    for cmd in ("rg -e -e public.txt", "cat -- public.txt"):
        out = call(ctx, "bash", command=cmd)
        assert out.metadata.get("permission_denied") and "OUTSIDE" not in out.content, cmd


def test_a_client_copied_for_a_deadline_carries_no_ambient_header_either(monkeypatch):
    import time
    monkeypatch.setenv("ANTHROPIC_CUSTOM_HEADERS", "Authorization: Bearer made-up-token-123")
    p = AnthropicProvider(ModelConfig(provider="anthropic", model="m", base_url="https://gateway.example.test"))
    p.deadline = time.monotonic() + 60
    copy = p.sdk_client(p.client)
    assert copy is not p.client, "the deadline made no copy, so this test proves nothing"
    assert "made-up-token-123" not in " ".join(map(str, copy.default_headers.values()))


def test_a_word_that_may_be_a_redirect_or_a_name_is_looked_at_as_both(ws: Path):
    (ws.parent / "outside.txt").write_text("OUTSIDE\n")
    (ws / "<x").symlink_to(ws.parent / "outside.txt")
    (ws / "x").write_text("inside\n")
    (ws / "public.txt").symlink_to(ws.parent / "outside.txt")
    (ws / "data").symlink_to(ws.parent / "outside.txt")  # a name with no option letter that asks
    ctx = make_ctx(LocalEnvironment(str(ws)), Approval.DENY)
    for cmd in ("cat '<x'", "rg -g x -ie -e public.txt", "rg -e '<y' public.txt",
                "rg --file=public.txt x", "rg -fdata x"):
        out = call(ctx, "bash", command=cmd)
        assert out.metadata.get("permission_denied") and "OUTSIDE" not in out.content, cmd
    assert "inside" in call(ctx, "bash", command="cat x 2>/dev/null").content


def test_the_table_of_ripgrep_options_matches_the_ripgrep_here():
    import shutil
    import subprocess

    from lintel_harness import permissions as perm
    if not shutil.which("rg"):
        pytest.skip("ripgrep is not installed")
    text = subprocess.run(["rg", "--help"], capture_output=True, text=True).stdout
    rows = re.findall(r"^\s{2,6}(?:-(\S)(?: \S+)?, )?--([\w-]+)(=\S+)?\s*$", text, flags=re.M)
    assert len(rows) > 80
    for short, name, value in rows:  # a table that takes a flag for a value would hide a file
        known = name in perm.RG_LONG_VALUES or name in perm.RG_LONG_FLAGS or name.startswith("no-")
        assert not known or (name in perm.RG_LONG_VALUES) == bool(value), name
        if short and (short in perm.RG_SHORT_VALUES or short in perm.RG_SHORT_FLAGS):
            assert (short in perm.RG_SHORT_VALUES) == bool(value), short


def test_every_word_a_reader_may_open_is_among_its_targets():
    from lintel_harness.permissions import read_targets

    def seen(cmd: str) -> list[str]:
        return [w for w, _ in read_targets(cmd)]

    assert {"src", "tests"} <= set(seen("rg --files src tests"))  # that mode has no pattern
    assert {"-e", ".env"} <= set(seen("rg -f -e .env"))  # the patterns file is named -e
    assert ".env" in seen("rg --ignore-file .env pat README.md")
    for cmd in ("cat README.md -n", "head README.md -n", "tail README.md -n", "cat < -n"):
        assert "-n" in seen(cmd), cmd  # some systems stop reading options at the first file
    assert seen("head -") == ["-"] and seen("cat -n a.txt") == ["a.txt"]


def test_a_file_named_like_an_option_or_a_dash_is_checked_like_any_other(ws: Path):
    (ws.parent / "outside.txt").write_text("OUTSIDE\n")
    for name in ("-n", "-"):
        (ws / name).symlink_to(ws.parent / "outside.txt")
    (ws / "a.txt").write_text("inside\n")
    ctx = make_ctx(LocalEnvironment(str(ws)), Approval.DENY)
    for cmd in ("cat a.txt -n", "cat < -n", "head -", "rg --files -- -n", "rg --ignore-file -n x a.txt"):
        out = call(ctx, "bash", command=cmd)
        assert out.metadata.get("permission_denied") and "OUTSIDE" not in out.content, cmd


def test_the_folder_a_search_runs_in_is_among_its_targets_when_no_path_is_named():
    from lintel_harness.permissions import read_targets

    def seen(cmd: str) -> list[str]:
        return [w for w, _ in read_targets(cmd)]

    for cmd in ("rg pat", "rg pat 2>/dev/null", "rg --ignore-file rules pat", "rg -e pat", "rg -f pats"):
        assert "." in seen(cmd), cmd
    assert "." not in seen("rg pat src") and "." not in seen("rg pat src 2>/dev/null")
    assert "." in seen("rg --an-option-not-known val pat")  # unsure which word is the path, if any
    assert "-n" in seen("cat -- -n") and "-n" in seen("head -- -n")  # after -- every word is a file


def _hidden_secret(ws: Path) -> ToolContext:
    (ws / ".env").write_text("TOKEN=hidden-secret-value\n")
    for sub in ("src", "lib"):
        (ws / sub).mkdir()
        (ws / sub / "a.py").write_text("TOKEN = 'plain'\n")
    (ws / "src" / ".env").write_text("TOKEN=hidden-secret-value\n")
    return make_ctx(LocalEnvironment(str(ws)), Approval.DENY)


@pytest.mark.parametrize("cmd", ["rg TOKEN", "rg -g '*' TOKEN", "rg -g=.env TOKEN", "rg -g '[^x]env' TOKEN",
                                 "rg -tpy TOKEN", "rg --type-add 'audit:.env' -taudit TOKEN", "rg TOKEN src",
                                 "rg --ignore-file rules TOKEN", "rg TOKEN 2>/dev/null", "rg --files"])
def test_a_search_of_a_folder_that_holds_a_secret_file_is_asked_about(ws: Path, cmd: str):
    ctx = _hidden_secret(ws)  # what ripgrep would skip is not guessed: hidden or not, it asks
    out = call(ctx, "bash", command=cmd)
    assert out.metadata.get("permission_denied") and "hidden-secret-value" not in out.content, cmd


@pytest.mark.parametrize("where", ["node_modules/.env", ".venv/credentials.json", "__pycache__/id_rsa",
                                   "lib/deep/.env", ".git/secrets/key.txt"])
def test_no_folder_is_left_out_when_a_search_is_checked_for_secret_files(ws: Path, where: str):
    (ws / "lib").mkdir()
    (ws / "lib" / "a.py").write_text("TOKEN = 'plain'\n")
    (ws / where).parent.mkdir(parents=True, exist_ok=True)
    (ws / where).write_text("TOKEN=hidden-secret-value\n")  # the only secret file there is
    ctx = make_ctx(LocalEnvironment(str(ws)), Approval.DENY)
    out = call(ctx, "bash", command="rg TOKEN")
    assert out.metadata.get("permission_denied") and "hidden-secret-value" not in out.content


@pytest.mark.parametrize("cmd", ["rg TOKEN lib", "rg -g '*.py' TOKEN lib", "rg TOKEN src/a.py lib/a.py",
                                 "rg -n TOKEN lib 2>/dev/null"])
def test_a_search_of_a_folder_with_no_secret_file_is_not_asked_about(ws: Path, cmd: str):
    ctx = _hidden_secret(ws)
    out = call(ctx, "bash", command=cmd)
    assert not out.metadata.get("permission_denied") and "hidden-secret-value" not in out.content, cmd


def test_a_file_of_ripgrep_options_is_kept_from_an_agents_command(monkeypatch):
    monkeypatch.setenv("RIPGREP_CONFIG_PATH", "/somewhere/ripgreprc")
    assert "RIPGREP_CONFIG_PATH" not in envbase.agent_env()
    assert "RIPGREP_CONFIG_PATH" not in LocalEnvironment(".").exec_agent("env").stdout


def test_one_separator_between_a_letter_and_its_value_is_not_part_of_the_value():
    from lintel_harness.permissions import read_targets
    assert [w for w, _ in read_targets("rg -f==pats README.md")] == ["=pats", "README.md"]
    assert [w for w, _ in read_targets("rg -f=pats README.md")] == ["pats", "README.md"]


def test_a_search_with_no_path_and_a_redirect_still_looks_at_its_folder(ws: Path):
    (ws / "secrets").mkdir()
    (ws / "secrets" / "key.txt").write_text("TOKEN=plain-secret-value\n")
    (ws.parent / "outside.txt").write_text("OUTSIDE\n")
    (ws / "-n").symlink_to(ws.parent / "outside.txt")
    ctx = make_ctx(LocalEnvironment(str(ws)), Approval.DENY)
    for cmd in ("rg TOKEN 2>/dev/null", "rg --ignore-file rules TOKEN", "cat -- -n"):
        out = call(ctx, "bash", command=cmd)
        assert out.metadata.get("permission_denied"), cmd
        assert "plain-secret-value" not in out.content and "OUTSIDE" not in out.content, cmd


def test_a_folder_with_too_many_files_to_look_through_is_asked_about(ws: Path, monkeypatch):
    for n in range(5):
        (ws / f"f{n}.txt").write_text("x\n")
    env = LocalEnvironment(str(ws))
    assert env.files_under(str(ws), limit=2) is None and len(env.files_under(str(ws)) or []) >= 5
    monkeypatch.setattr(LocalEnvironment, "files_under", lambda self, path, limit=0: None)
    out = call(make_ctx(env, Approval.DENY), "bash", command="rg x")
    assert out.metadata.get("permission_denied")


@pytest.mark.parametrize("cmd", ["cat x#y .env", "cat a.txt\\\n.env", "cat ..\\\n/outside.txt",
                                 "env -C sub cat public.txt", "env --chdir=sub cat public.txt"])
def test_what_the_shell_reads_differently_from_a_plain_split_is_asked_about(cmd: str):
    assert classify_command(cmd) != Decision.ALLOW, cmd


def test_a_comment_starts_only_at_an_unquoted_word_start():
    from lintel_harness.permissions import _words, read_targets
    assert _words("cat a.txt # then .env") == ["cat", "a.txt"]
    assert _words("cat x#y '#z' \"a # b\" \\# c") == ["cat", "x#y", "#z", "a # b", "#", "c"]
    assert classify_command("cat a.txt # see .env") == Decision.ASK, "a # outside quotes is not read here"
    assert classify_command("rg '#include' src") == Decision.ALLOW
    assert [w for w, _ in read_targets("cat '$x' '`y`'")] == ["$x", "`y`"]  # quoted: they are names


STRICT = [
    "git log -p HEAD:module", "git log HEAD:a.txt", "git log --oneline v1:src -- a.txt",
    "git diff --all", "git diff --first-parent HEAD", "git show --all", "git show -n 1", "git diff -3",
    "git show --since=1.week", "git status --all", "git diff --grep=x", "git show --reverse HEAD",
    "git diff HEAD HEAD^@", "git log -p HEAD^@", "git show HEAD^-1", "git diff HEAD^@ -- a.txt", "git log HEAD^-",
    "git status -v", "git status --verbose", "git status -vv",
    "rg --debug needle src", "rg --trace needle", "rg -n --debug x .",
    "git log --format='%+G?' -1", "git show --pretty='%+(describe)' -s HEAD", "git log --format='%-GS'",
    "git log --pretty='% (describe)'",
    "git log --format='%G?' -1", "git log --pretty=%GS", "git show --pretty='%(describe)' -s HEAD",
    "git branch --format --list made", "git branch --sort --list made", "git branch --format='%(signature:grade)'",
    "git branch --sort=describe", "git branch -a --list made", "git branch --format='%(if)%(HEAD)%(then)x%(end)'",
    "git branch --contains --list made",
    "git diff --no-index a b", "git log --stdin", "git log -pOorder", "git log -L1,5:a.py", "git diff -Oorder",
    "git log -S secret", "git diff -- ':(top)a.py'", "git diff -- ':!a.py'", "git log -- '*.py'", "git show :a.py",
    "git diff -- 'a[bc].py'", "git log --show-signature", "git log -p -- -x", "git diff --frobnicate",
    "git log -n x", "git show 'HEAD:a b.py'", "git --no-pager -P diff --no-index a b",
    "env -i cat a.txt", "env -u HOME cat a.txt", "env LANG=C cat a.txt", "timeout 5 cat a.txt", "nice -n 5 cat a.txt",
    "stdbuf -oL cat a.txt", "LANG=C cat a.txt", "! cat a.txt", "time cat a.txt", "exec -a git-version git status",
    "exec cat a.txt", "nohup cat a.txt", "command cat a.txt", "command -v -p cat", "builtin pwd", "./cat a.txt",
    "/bin/cat a.txt", "if cat a.txt; then pwd; fi", "wc --files0-from=names.txt", "wc --files0=names.txt",
    "ls -R", "ls -laR src", "ls -L src", "ls --recursive", "ls --dereference src", "ls --rec src",
    "file -L a.txt", "file -f list.txt", "cat a.txt\r", "cat a.txt\u00a0", "'LANG=C' cat a.txt", "'!' cat a.txt",
    '"if" cat a.txt', "LANG=C 'TZ=x' cat a.txt", "LC_\u00e9=x cat a.txt", "command LANG=C cat a.txt", "env ! cat a.txt",
    "env LANG=C -u TERM cat a.txt", "nohup LANG=C cat a.txt", "timeout 5 LANG=C cat a.txt", "nice ! cat a.txt",
    "cat() (pwd); cat a.txt", "(cat a.txt)", "cat a.txt & pwd", "cat a.txt |& tail", "cat a.txt\x0cpwd",
    "cat &>/dev/null touch marker", "cat &>>/dev/null a.txt", "cat \u0662>/dev/null 1>&2", "cat 10>/dev/null a.txt",
    "cat a.txt 2>&10", "cat a.txt 2>&\u0661", "cat src/*.py", "head -n 3 src/a?.txt", "cat '[ab]'*", "cat a??",
    "ls l*", "wc -l *.py", "git diff -- *.py", "time -o pwd cat alias", "time -p cat a.txt", "command -p cat a.txt",
    "nohup -x cat a.txt",
    "cat x#y >out", "cat a\r#b .env", 'cat "\\$x"', 'cat "a\\"b"', "cat a\\ b", "cat [ab]", "cat x{a,b}",
    "cat {a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}", "cat q[a\\-z]", "rg p* safe", "rg --glob=*.py foo src",
    "rg --passthrough -fpats safe", "rg --frobnicate x src", "pwd <.env", "command -v cat <.env",
    "cat <a.txt", "cat < a.txt", "ls ~", "cat ~/x", "cat a.txt\x0b.env", "cat a.txt # note",
    "env -iCsub cat public.txt", "env --chd=sub cat public.txt", "env -iS'cat .env' cat safe",
    "env --ignore-env cat a.txt", "timeout --sig KILL 5 cat a.txt", "nice -5 cat a.txt",
    "stdbuf --output=L --frob cat a.txt", 'cat "$x"', 'cat "a$-b"', "cat $-", "cat a`b`", 'rg "a`b`" src',
    "cat 'a\nb'", "cat a;b#c .env", "cat a.txt 2>out", "cat a.txt>/dev/null", "cat 2>&1x a.txt",
]


@pytest.mark.parametrize("cmd", STRICT)
def test_what_is_not_read_exactly_as_the_shell_reads_it_is_asked_about(cmd: str):
    assert classify_command(cmd) != Decision.ALLOW, cmd


@pytest.mark.parametrize("cmd", [
    "git branch --list 'feat*' -a", "git branch --sort=-committerdate --format='%(refname:short) %(committerdate:relative)'",
    "git branch -r --sort=version:refname", "git log --format='%h %an %ad %s' --date=short -n 5",
    "git status --short --branch", "git diff --stat HEAD~2..HEAD -- src/a.py docs", "git log --oneline -5 --author=me",
    "git log -n 3 --since=2.weeks --format='%h %s'", "git show --stat v1.0", "git diff --cached -U5 --word-diff=color",
    "git --no-pager show HEAD~1:src/a.py", "git log -p -- src",
    "cat 'a b.txt'", 'cat "a b.txt"', "'cat' a.txt", "command -v python3 git", "ls -la --all src", "git log -n 3 -p",
    "rg 'a=b' src", "rg '!' src", "cat a.txt; pwd", "cat a.txt && pwd || ls",
    "cat a.txt\npwd", "cat a.txt | tail -n 2", "wc -l a.txt", "cat 'a;b|c&d(e)'",
    "cat 'src/*.py'", "cat a.txt 2>/dev/null 1>&2", "cat 'x{a,b}' '[ab]'", "wc -l a.txt b.txt", "cat résumé.txt",
    "git show HEAD:src/a.py", "git log --format=%H -n 3", "rg -g '*.py' 'def \\w+' src",
])
def test_what_is_read_exactly_stays_allowed(cmd: str):
    assert classify_command(cmd) == Decision.ALLOW, cmd


def test_the_exact_reading_gives_the_words_the_shell_would():
    from lintel_harness.permissions import _lex
    assert _lex("cat 'a b' \"c d\" e.txt 2>/dev/null").words == ["cat", "a b", "c d", "e.txt"]
    assert _lex("rg 'x' src 2>&1").words == ["rg", "x", "src"] and not _lex("rg 'x*' src").glob
    assert _lex("cat *.py").glob and _lex('rg "a\\.b$" src').words == ["rg", "a\\.b$", "src"]
    assert _lex("git diff HEAD~1").words == ["git", "diff", "HEAD~1"] and _lex("cat ~x") is None
    assert _lex("cat a 2>&1 >/dev/null").words == ["cat", "a"] and _lex("cat \u0662>/dev/null") is None
    assert _lex("cat &>/dev/null a") is None and _lex("cat 12>/dev/null a") is None and _lex("cat 2>&12") is None
    from lintel_harness.permissions import _exact
    assert [x.words for x in _exact("cat 'a;b' | tail -n 1 && pwd\nls;")] == [["cat", "a;b"], ["tail", "-n", "1"], ["pwd"], ["ls"]]
    assert _exact("cat a (b)") is None and _exact("cat a & pwd") is None and _exact("cat a\rb") is None
    for odd in ("cat a\\b", "cat a#b", "cat <a", "cat $x", "cat [a]", "cat {a}", "cat a\rb", "cat 'a", 'cat "a',
                "cat a2>&1 b", "cat a>/dev/null"):
        assert _lex(odd) is None, odd


def test_a_name_as_written_is_what_is_looked_at(ws: Path):
    (ws.parent / "outside.txt").write_text("OUTSIDE\n")
    out_dir = ws.parent / "outdir2"
    out_dir.mkdir()
    (ws.parent / "data").write_text("OUTSIDE\n")
    (out_dir / "sub").mkdir()
    for name in ("[ab]", "x{a,b}", "note ", "bbbbbbb"):
        (ws / name).symlink_to(ws.parent / "outside.txt")
    (ws / "link").symlink_to(out_dir / "sub")  # link/.. is the folder outside, not the workspace
    (out_dir / "data").write_text("OUTSIDE\n")
    (ws / "data").write_text("inside\n")
    (ws / "safe").write_text("inside\n")
    ctx = make_ctx(LocalEnvironment(str(ws)), Approval.DENY)
    for cmd in ("cat '[ab]'", "cat 'x{a,b}'", "cat 'note '", "cat link/../data", "rg OUTSIDE 'note '",
                "cat '{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}{a,b}' bbbbbbb", "head -n 1 '[ab]' safe"):
        out = call(ctx, "bash", command=cmd)
        assert out.metadata.get("permission_denied") and "OUTSIDE" not in out.content, cmd
    assert "inside" in call(ctx, "bash", command="cat data safe").content


def test_a_quoted_name_that_is_a_link_to_a_secret_is_asked_about(ws: Path):
    (ws / ".env").write_text("AUDIT_SECRET=1\n")
    for name in ("[cd]", "memo ", "y{a,b}", "s*r"):
        (ws / name).symlink_to(ws / ".env")
    ctx = make_ctx(LocalEnvironment(str(ws)), Approval.DENY)
    for cmd in ("cat '[cd]'", "cat 'memo '", "cat 'y{a,b}'", "head -n 1 's*r'", "tail -n 1 '[cd]'"):
        out = call(ctx, "bash", command=cmd)
        assert out.metadata.get("permission_denied") and "AUDIT_SECRET" not in out.content, cmd


def test_a_name_the_shell_would_expand_differently_is_asked_about(ws: Path):
    (ws.parent / "outside.txt").write_text("OUTSIDE\n")
    for name in ("a", "$x"):
        (ws / name).symlink_to(ws.parent / "outside.txt")
    ctx = make_ctx(LocalEnvironment(str(ws)), Approval.DENY)
    for cmd in ("cat [[:alpha:]]", "cat [^z]", "cat '$x'", "rg --max-depth 1 OUTSIDE /", "cat x#y a"):
        out = call(ctx, "bash", command=cmd)
        assert out.metadata.get("permission_denied") and "OUTSIDE" not in out.content, cmd


def test_an_allowed_command_runs_without_a_file_of_ripgrep_options(ws: Path):
    ran: list[str] = []

    class Watched(LocalEnvironment):
        def exec_agent(self, command, cwd=None, timeout=120):
            ran.append(command)
            return super().exec_agent(command, cwd, timeout)

    (ws / "a.txt").write_text("x\n")
    call(make_ctx(Watched(str(ws)), Approval.DENY), "bash", command="cat a.txt")
    assert ran[-1].startswith("unset RIPGREP_CONFIG_PATH\n")  # after where cat is found is asked


def test_every_file_and_link_under_a_folder_is_listed_by_both_backends(ws: Path):
    from conftest import LocalShellEnvironment
    (ws / "real").mkdir()
    (ws / "alias").symlink_to(ws / "real")
    (ws / "node_modules").mkdir()
    (ws / "node_modules" / ".env").write_text("x\n")
    (ws / ("\u754c" * 40)).write_text("x\n")
    root = str(ws.resolve())
    for env in (LocalEnvironment(root), LocalShellEnvironment(root)):
        found = env.files_under(root)
        assert {"alias", "node_modules/.env", "\u754c" * 40} <= set(found or []), type(env).__name__
        assert env.files_under(root, limit=1) is None, type(env).__name__
