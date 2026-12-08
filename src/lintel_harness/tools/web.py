from __future__ import annotations

import contextlib
import http.client
import ipaddress
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from .. import prompts
from .base import Tool, ToolContext, ToolOutput, error

DEFAULT_MAX = 2 * 1024 * 1024
HARD_MAX = 10 * 1024 * 1024
BLOCK_TAGS = ["p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "pre",
              "section", "article", "header", "footer", "table", "ul", "ol", "blockquote"]
FETCH_DEADLINE = 60.0  # seconds for the whole download, not per socket read
_CANCEL_LOCK = threading.Lock()
LOCAL_KIND = "web_fetch (local address)"  # its own approval: this machine and its networks
TEXTUAL = ("text/", "application/json", "application/xml", "application/javascript",
           "application/x-yaml", "application/yaml", "+json", "+xml")


def _convert(html: str, fmt: str) -> str:
    if fmt == "html":
        return html
    from bs4 import BeautifulSoup

    soup = BeautifulSoup(html, "html.parser")
    for tag in soup(["script", "style", "noscript"]):
        tag.decompose()
    if fmt == "text":
        for tag in soup.find_all(BLOCK_TAGS):
            tag.insert_after("\n")
        lines = (" ".join(ln.split()) for ln in soup.get_text().splitlines())
        return "\n".join(ln for ln in lines if ln)
    from markdownify import markdownify

    return markdownify(str(soup), heading_style="ATX").strip()


class FetchBlocked(Exception):
    pass


def blocked_reason(url: str, ctx: ToolContext) -> str | None:
    """Why the network policy forbids url, or None; addresses are checked when connecting."""
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return f"only http and https URLs can be fetched, not {url}"
    if not ctx.env.network:
        return "this environment has no network access"
    return None


def _private(infos: list) -> Any:
    """The first resolved address that is loopback, private, link-local or otherwise not public."""
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%")[0])
        ip = getattr(ip, "ipv4_mapped", None) or ip
        if not ip.is_global:
            return ip
    return None


def _key(host: str, port: int | None, scheme: str = "http") -> tuple[str, int]:
    return host.strip("[]").rstrip(".").lower(), int(port or (443 if scheme == "https" else 80))


def _local_name(host: str) -> bool:
    """A host that is local by its spelling alone: localhost, or a literal address not public."""
    if host == "localhost" or host.endswith(".localhost"):
        return True
    try:
        return _private([(0, 0, 0, "", (host, 0))]) is not None
    except ValueError:
        return False


def _via_proxy(parts: urllib.parse.SplitResult) -> bool:
    return (parts.scheme in urllib.request.getproxies()
            and not urllib.request.proxy_bypass(parts.hostname or ""))


def _resolve(host: str, port: int, wait: float) -> list:
    """Addresses for host, looked up off this thread so a stalled resolver cannot outlast wait."""
    box: dict[str, Any] = {}

    def look() -> None:
        try:
            box["ok"] = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except OSError as e:
            box["error"] = e

    worker = threading.Thread(target=look, daemon=True)
    worker.start()
    worker.join(wait)
    if "error" in box:
        raise box["error"]
    if "ok" not in box:
        raise TimeoutError(f"looking up {host} took longer than {wait:.0f}s")
    return box["ok"]


class _Route:
    """What one fetch may connect to: its first host as approved, a redirect only if public."""

    def __init__(self, ctx: ToolContext):
        self.ctx = ctx
        self.pinned: dict[tuple[str, int], list] = {}  # addresses already checked, used as they are
        self.local: set[tuple[str, int]] = set()  # the one local service the user approved
        self.targets: set[str] = set()  # hosts a URL named; any other connection is a proxy

    def redirect(self, url: str) -> str | None:
        parts = urllib.parse.urlsplit(url)
        key = _key(parts.hostname or "", parts.port, parts.scheme)
        self.targets.add(key[0])
        if self.ctx.env.host_network and _local_name(key[0]) and key not in self.local:
            return "it is a local or private address, and a redirect never reaches one"
        return None

    def checked(self, address: tuple[str, int]) -> dict[str, list]:
        key = _key(*address)
        if not self.ctx.env.host_network or (key not in self.pinned
                                             and key[0] not in self.targets):
            return {}  # a container checks every address itself; the rest is the user's proxy
        infos = self.pinned.get(key) or socket.getaddrinfo(*address, type=socket.SOCK_STREAM)
        bad = _private(infos)
        if bad is not None and key not in self.local:
            raise FetchBlocked(f"redirect to {address[0]} blocked: it resolves to {bad}, a local "
                               "or private address, and a redirect never reaches one")
        return {"infos": infos}


def _connect(address: tuple[str, int], timeout: float, ctx: ToolContext,
             opened: list[socket.socket], cancelled: threading.Event,
             infos: list | None = None) -> socket.socket:
    """Resolve once, check every address, then connect to those same addresses (no rebinding)."""
    host, port = address
    infos = infos or socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    if cancelled.is_set():
        raise FetchBlocked("the fetch was cancelled at its deadline")
    if not ctx.env.host_network:
        ip = _private(infos)
        if ip is not None:
            raise FetchBlocked(f"{host} resolves to {ip}, an address that exists only on "
                               f"the harness host, not inside {ctx.env.describe()}")
    last: OSError | None = None
    for family, kind, proto, _, sockaddr in infos:
        with _CANCEL_LOCK:  # registering and cancelling never interleave
            if cancelled.is_set():
                raise FetchBlocked("the fetch was cancelled at its deadline")
            sock = socket.socket(family, kind, proto)
            opened.append(sock)
        sock.settimeout(timeout)
        try:
            sock.connect(sockaddr)
            if cancelled.is_set():  # the deadline passed while connecting
                sock.close()
                raise FetchBlocked("the fetch was cancelled at its deadline")
            return sock
        except OSError as e:
            sock.close()
            last = e
    raise last or OSError(f"cannot connect to {host}")


def _opener(ctx: ToolContext, opened: list[socket.socket], cancelled: threading.Event,
            route: _Route | None = None) -> urllib.request.OpenerDirector:
    route = route or _Route(ctx)

    def guarded(base):
        class Conn(base):
            def __init__(self, *a, **k):
                super().__init__(*a, **k)
                self._create_connection = lambda addr, timeout=30, source=None: _connect(
                    addr, timeout, ctx, opened, cancelled, **route.checked(addr))

        return Conn

    class Http(urllib.request.HTTPHandler):
        def http_open(self, req):
            return self.do_open(guarded(http.client.HTTPConnection), req)

    class Https(urllib.request.HTTPSHandler):
        def https_open(self, req):
            return self.do_open(guarded(http.client.HTTPSConnection), req,
                                context=self._context)

    class Recheck(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            why = blocked_reason(newurl, ctx) or route.redirect(newurl)
            if why:
                raise FetchBlocked(f"redirect to {newurl} blocked: {why}")
            return super().redirect_request(req, fp, code, msg, headers, newurl)

    handlers: list = [Http(), Https(), Recheck()]
    if not ctx.env.host_network:
        handlers.append(urllib.request.ProxyHandler({}))  # a proxy would bypass the address check
    return urllib.request.build_opener(*handlers)


def _download(opener, req, max_bytes: int, budget: float,
              deadline: float) -> tuple[bytes, str, int, str] | None:
    try:
        resp = opener.open(req, timeout=min(30.0, budget))
    except urllib.error.HTTPError as e:
        e.preview = e.read(500).decode("utf-8", errors="replace")
        raise
    with resp:
        chunks, size = [], 0
        while size <= max_bytes:
            if time.monotonic() > deadline:
                return None
            chunk = resp.read1(min(65536, max_bytes + 1 - size))
            if not chunk:
                break
            chunks.append(chunk)
            size += len(chunk)
        return b"".join(chunks), resp.geturl(), resp.status, resp.headers.get("Content-Type", "")


def web_fetch(args: dict[str, Any], ctx: ToolContext) -> ToolOutput:
    url: str = args["url"]
    fmt = args.get("format", "markdown")
    max_bytes = min(max(args.get("max_bytes", DEFAULT_MAX), 1), HARD_MAX)
    why = blocked_reason(url, ctx)
    if why:
        return error(f"Error: web_fetch blocked: {why}")
    parts = urllib.parse.urlsplit(url)
    key, route = _key(parts.hostname or "", parts.port, parts.scheme), _Route(ctx)
    route.targets.add(key[0])
    local = ctx.env.host_network and _local_name(key[0])
    ctx.permissions.authorize(LOCAL_KIND if local else "web_fetch", url)
    if ctx.env.host_network and not _via_proxy(parts):
        # look the host up once, ask if it is local, and connect to exactly what was looked up
        try:
            infos = _resolve(key[0], key[1], min(15.0, ctx.remaining(FETCH_DEADLINE)))
        except OSError as e:
            return error(f"Network error fetching {url}: {e}")
        inner = _private(infos)
        if inner is not None and not local:
            ctx.permissions.authorize(LOCAL_KIND, f"{url} (resolves to {inner})")
        local = local or inner is not None
        route.pinned[key] = infos
    if local:
        route.local.add(key)
    budget = ctx.remaining(FETCH_DEADLINE)
    if budget <= 0:
        return error("Error: the run's deadline has been reached; nothing was fetched")
    deadline = time.monotonic() + budget
    req = urllib.request.Request(url, headers={"User-Agent": "lintel-web-fetch/0.1"})
    opened: list[socket.socket] = []
    cancelled = threading.Event()
    box: dict[str, Any] = {}

    def fetch() -> None:
        try:
            box["ok"] = _download(_opener(ctx, opened, cancelled, route), req, max_bytes, budget,
                                  deadline)
        except Exception as e:  # handed to the caller below
            box["error"] = e

    worker = threading.Thread(target=fetch, daemon=True)
    worker.start()
    worker.join(budget + 1)
    if worker.is_alive():  # lookup, headers or body stalled past the deadline
        with _CANCEL_LOCK:  # no new connection after this, even if a lookup answers late
            cancelled.set()
            for sock in opened:
                with contextlib.suppress(OSError):
                    sock.close()
        return error(f"Error: fetching {url} took longer than {budget:.0f}s; gave up")
    e = box.get("error")
    if isinstance(e, FetchBlocked):
        return error(f"Error: {e}")
    if isinstance(e, urllib.error.HTTPError):
        return error(f"HTTP {e.code} for {url}\nbody preview:\n{getattr(e, 'preview', '')}",
                     status=e.code)
    if isinstance(e, (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException)):
        reason = getattr(e, "reason", e)
        if isinstance(reason, FetchBlocked):
            return error(f"Error: {reason}")
        return error(f"Network error fetching {url}: {reason}")
    if e is not None:
        raise e
    if box["ok"] is None:
        return error(f"Error: fetching {url} took longer than {budget:.0f}s; gave up")
    raw, final_url, status, ctype = box["ok"]
    truncated = len(raw) > max_bytes
    raw = raw[:max_bytes]
    mime = ctype.split(";")[0].strip().lower()
    header = (f"url: {url}\nfinal_url: {final_url}\nstatus: {status}\ncontent_type: {ctype}"
              f"\ntruncated: {str(truncated).lower()}")
    if "html" in mime:
        body = _convert(raw.decode("utf-8", errors="replace"), fmt)
    elif not mime or any(t in mime for t in TEXTUAL):
        body = raw.decode("utf-8", errors="replace")
    else:
        return ToolOutput(f"{header}\n\n[binary content: {len(raw)} bytes of {mime}; use bash "
                          "with curl if you genuinely need the bytes]")
    return ToolOutput(f"{header}\n\n{body}", metadata={"truncated": truncated})


WEB_FETCH = Tool(
    "web_fetch", prompts.DESC_WEB_FETCH,
    {"type": "object", "additionalProperties": False, "required": ["url"], "properties": {
        "url": {"type": "string", "pattern": "^https?://"},
        "format": {"type": "string", "enum": ["markdown", "text", "html"]},
        "max_bytes": {"type": "integer", "minimum": 1, "maximum": HARD_MAX},
    }},
    True, web_fetch)
