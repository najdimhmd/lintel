"""The watch page's local web server: read-only JSON routes, static files, and one answer route."""

from __future__ import annotations

import base64
import hashlib
import hmac
import ipaddress
import json
import mimetypes
import os
import re
import secrets
import stat
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from ..config import shipped
from . import data

STATIC = Path(__file__).resolve().parent / "static"
KIT = shipped("kit")
PAGES = {f"/{name}": STATIC / name
         for name in ("ui.js", "room.js", "room.css", "buddy.css", "theme.js")}
KIT_FILE = re.compile(
    r"^/kit/((?:fonts/)?[A-Za-z0-9][A-Za-z0-9._-]*\.(?:css|js|svg|woff2|woff|ttf))$")
LOCAL = ("127.0.0.1", "localhost", "[::1]")


def named(host: str, allowed: tuple[str, ...]) -> bool:
    """Whether a Host may be answered: an address, or a name of ours (a site can aim its own)."""
    name = host.strip().lower()
    if name.startswith("["):  # [an IPv6 address], with or without :port
        name = name[: name.find("]") + 1]
    elif name.count(":") == 1:
        name = name.split(":")[0]
    if name in LOCAL or name in allowed:
        return True
    try:
        ipaddress.ip_address(name.strip("[]"))
    except ValueError:
        return False
    return True


CSP = ("default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
       "frame-ancestors 'self'; base-uri 'none'; form-action 'none'; object-src 'none'")
MAX_FILE = 8_000_000  # of one page file or kit file; none of ours is near it
BUSY = 16  # requests answered at once; a page asks for two or three


def audit_csp(page: bytes) -> str:
    """The policy for the audit page: its own inline scripts by their hash, and no other."""
    hashes = " ".join("'sha256-" + base64.b64encode(hashlib.sha256(m).digest()).decode() + "'"
                      for m in re.findall(rb"<script>(.*?)</script>", page, re.S))
    return CSP.replace("default-src 'self'", f"default-src 'self'; script-src 'self' {hashes}")


def _read(path: Path) -> bytes | None:
    """A served file's bytes: a regular file, opened through no link, and not past its cap."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_FILE:
            return None
        return os.read(fd, MAX_FILE + 1)[:MAX_FILE] if st.st_size else b""
    except OSError:
        return None
    finally:
        os.close(fd)


def _loopback(host: str) -> bool:
    """Whether a listening address reaches this computer only."""
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host.strip("[]")).is_loopback
    except ValueError:
        return False


def _whole(text: str) -> int | None:
    """A count a page sent, or nothing: plain digits, and not more of them than a count has."""
    return int(text) if text.isascii() and text.isdigit() and len(text) < 19 else None


def make_handler(base: Path, dev: bool = False, allowed: tuple[str, ...] = (),
                 answers: bool = False) -> type[BaseHTTPRequestHandler]:
    busy = threading.BoundedSemaphore(BUSY)
    token = secrets.token_urlsafe(24)  # handed to the page itself; an answer must carry it

    class Handler(BaseHTTPRequestHandler):
        server_version = "lintel-watch"
        sys_version = ""  # which Python serves it is nobody's business

        def log_message(self, *args: object) -> None:  # a poll every two seconds is not news
            return

        def _send(self, code: int, body: bytes, kind: str, csp: str = CSP) -> None:
            self.send_response(code)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            self.send_header("Cross-Origin-Resource-Policy", "same-origin")
            self.send_header("Content-Security-Policy", csp)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def _json(self, value: object) -> None:
            if value is None:
                self._send(404, b'{"error":"not found"}', "application/json")
            else:
                self._send(200, json.dumps(value).encode(), "application/json")

        def _file(self, path: Path, audit: bool = False) -> None:
            body = _read(path)
            if body is None:
                self._send(404, b"not found", "text/plain; charset=utf-8")
                return
            kind = mimetypes.guess_type(path.name)[0] or "application/octet-stream"
            if kind.startswith("text/") or kind in ("application/javascript", "image/svg+xml"):
                kind += "; charset=utf-8"
            self._send(200, body, kind, audit_csp(body) if audit else CSP)

        def do_HEAD(self) -> None:
            self.do_GET()

        def do_GET(self) -> None:
            if not named(self.headers.get("Host") or "", allowed):
                self._send(403, b"this page does not answer to that name; see --allow-host",
                           "text/plain; charset=utf-8")
                return
            if self._foreign():  # another site's page asking: refused before any work is done
                self._send(403, b"this page answers only to itself", "text/plain; charset=utf-8")
                return
            if not busy.acquire(blocking=False):
                self._send(503, b"busy; ask again", "text/plain; charset=utf-8")
                return
            try:
                self._route()
            except (BrokenPipeError, ConnectionResetError):
                pass  # the browser went away
            except Exception as e:  # one bad file must not take the page down with it
                print(f"lintel watch: {self.path}: {type(e).__name__}: {e}", file=sys.stderr)
                self._send(500, b'{"error":"could not read this"}', "application/json")
            finally:
                busy.release()

        def do_POST(self) -> None:
            if not named(self.headers.get("Host") or "", allowed) or self._foreign():
                self._send(403, b'{"error":"refused"}', "application/json")
                return
            if not answers:
                self._send(403, b'{"error":"answers are taken on this computer only"}',
                           "application/json")
                return
            if not hmac.compare_digest((self.headers.get("X-Watch-Token") or "").encode(),
                                       token.encode()):
                self._send(403, b'{"error":"this page may not answer"}', "application/json")
                return
            parts = [p for p in unquote(urlsplit(self.path).path).split("/") if p]
            if len(parts) != 4 or parts[:2] != ["api", "projects"] or parts[3] != "answer":
                self._send(404, b'{"error":"not found"}', "application/json")
                return
            size = _whole(self.headers.get("Content-Length") or "")
            if size is None or size > 512:
                self._send(413, b'{"error":"too long"}', "application/json")
                return
            try:
                said = json.loads(self.rfile.read(size))
            except ValueError:
                said = None
            if (not isinstance(said, dict) or not isinstance(said.get("id"), str)
                    or not isinstance(said.get("yes"), bool)):
                self._send(400, b'{"error":"an answer is an id and yes"}', "application/json")
                return
            if data.answer(base, parts[2], said["id"], said["yes"]):
                self._send(200, b'{"ok":true}', "application/json")
            else:
                self._send(409, b'{"error":"that question is no longer asked"}',
                           "application/json")

        def _foreign(self) -> bool:
            """Whether a browser says another site is behind this request."""
            if (self.headers.get("Sec-Fetch-Site") or "").lower() == "cross-site":
                # a link followed from elsewhere may open the page; nothing else of theirs may ask
                return not (self.headers.get("Sec-Fetch-Mode") == "navigate"
                            and self.headers.get("Sec-Fetch-Dest") == "document"
                            and not self.path.startswith(("/api/", "/_audit")))
            origin = (self.headers.get("Origin") or "").lower()
            if not origin or origin == "null":
                return origin == "null"
            return urlsplit(origin).netloc != (self.headers.get("Host") or "").lower()

        def _route(self) -> None:
            url = urlsplit(self.path)
            path, query = unquote(url.path), parse_qs(url.query)
            parts = [p for p in path.split("/") if p]
            if parts[:2] == ["api", "projects"]:
                if len(parts) == 2:
                    self._json({"root": str(base), **data.listing(base),
                                "token": token if answers else None})
                elif len(parts) == 3:
                    one = data.project(base, parts[2])
                    if one is not None and one.get("asking"):
                        one["token"] = token if answers else None  # the page may answer it
                    self._json(one)
                elif len(parts) == 6 and parts[3] == "runs":
                    after, rev = (query.get(k, [""])[0] for k in ("after", "rev"))
                    self._json(data.run(base, parts[2], parts[4], parts[5], _whole(after) or 0,
                                        _whole(rev)))  # rev: the turns changed since are sent too
                else:
                    self._json(None)
            elif path in PAGES:
                self._file(PAGES[path])
            elif m := KIT_FILE.match(path):
                self._file(KIT / m.group(1))
            elif dev and path == "/_audit.html":
                self._file(KIT / "audit.html", audit=True)
            elif path == "/" or (len(parts) == 2 and parts[0] == "p" and data.SAFE.match(parts[1])):
                self._file(STATIC / "index.html")
            else:
                self._send(404, b"not found", "text/plain; charset=utf-8")

    return Handler


def serve(base: Path, host: str = "127.0.0.1", port: int = 8787, dev: bool = False,
          allowed: tuple[str, ...] = ()) -> ThreadingHTTPServer:
    """A server ready to run; `port` 0 picks a free one."""
    names = tuple(a.strip().lower() for a in allowed if a.strip())
    handler = make_handler(base, dev=dev, allowed=names, answers=_loopback(host))
    server = ThreadingHTTPServer((host, port), handler)
    server.daemon_threads = True
    return server
