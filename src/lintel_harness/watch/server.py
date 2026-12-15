"""Local web server for the build monitor and interactive Workspace."""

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
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

from ..config import shipped
from . import data
from .chat import format_message
from . import catalog
from .studio import Studio, local_url

STATIC = Path(__file__).resolve().parent / "static"
KIT = shipped("kit")
PAGES = {f"/{name}": STATIC / name
         for name in ("app.js", "room.css", "buddy.css", "app.css", "settings.css",
                      "theme.js", "workspace.css", "lintel.svg")}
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


CSP = ("default-src 'self'; img-src 'self' data: blob:; style-src 'self' 'unsafe-inline'; "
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
                 answers: bool = False,
                 studio: Studio | None = None, demo: Path | None = None
                 ) -> type[BaseHTTPRequestHandler]:
    def source(pid: str) -> Path:
        if demo and pid in {"tide-table-demo0002", "paper-planes-demo0001"}:
            return demo
        return base

    busy = threading.BoundedSemaphore(BUSY)
    live_reload = answers and os.getenv("LINTEL_LIVE_RELOAD") == "1"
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
            if parts[:2] == ["api", "workspace"] and studio is not None:
                self._workspace_post(parts)
                return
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
            if data.answer(source(parts[2]), parts[2], said["id"], said["yes"]):
                self._send(200, b'{"ok":true}', "application/json")
            else:
                self._send(409, b'{"error":"that question is no longer asked"}',
                           "application/json")

        def _workspace_post(self, parts: list[str]) -> None:
            size = _whole(self.headers.get("Content-Length") or "")
            if size is None or size > 24_000_000:
                self._send(413, b'{"error":"message exceeds 24 MB"}', "application/json")
                return
            try:
                body = json.loads(self.rfile.read(size))
                if not isinstance(body, dict):
                    raise ValueError("expected a JSON object")
                if len(parts) == 2:
                    result = studio.create(body)
                elif parts == ["api", "workspace", "worktrees"]:
                    from ..worktrees import manage

                    result = manage(body)
                elif parts == ["api", "workspace", "recover"]:
                    from ..recovery import recover

                    result = recover(body)
                elif parts == ["api", "workspace", "models"]:
                    result = catalog.discover(body)
                elif parts == ["api", "workspace", "folders"]:
                    paths = body.get("paths")
                    if (not isinstance(paths, list) or len(paths) > 500
                            or not all(isinstance(p, str) and p for p in paths)):
                        raise ValueError("Expected up to 500 folder names.")
                    result = {}
                    for name in paths:
                        folder = Path(name).expanduser()
                        result[name] = {"exists": folder.is_dir(),
                                        "worktree": (folder / ".git").is_file()}
                elif parts == ["api", "workspace", "draft-check"]:
                    from ..project import redact

                    text = body.get("text")
                    if not isinstance(text, str) or len(text) > 100_000:
                        raise ValueError("Expected a draft of at most 100,000 characters.")
                    if body.get("target"):
                        root = Path(studio.session(body["target"])["workspace"]).resolve()
                        refs = re.findall(r"(?:^|\s)@`([^`]+)`|(?:^|\s)@([^\s`]+)", text)
                        missing = []
                        for quoted, plain in refs:
                            name = quoted or plain
                            path = (root / name).resolve()
                            if not path.is_relative_to(root) or not path.is_file():
                                missing.append(name)
                        result = {"missing": missing, "checked": len(refs)}
                    else:
                        clean = re.sub(r"(?i)\b(password|token|api[_-]?key|secret)\s*[:=]\s*\S+",
                                       r"\1=[hidden]", redact(text))
                        result = {"text": re.sub(r"(?<!\w)/(?:Users|home|private|tmp)/\S+",
                                                 "[local path]", clean)}
                elif parts == ["api", "workspace", "wizard"]:
                    from ..planner import Planner

                    result = Planner(studio).request(body)
                elif len(parts) == 4 and parts[3] == "retry-final":
                    result = studio.retry_final(parts[2], body)
                elif len(parts) == 4 and parts[3] == "feedback":
                    result = studio.feedback(parts[2], body)
                elif len(parts) == 4 and parts[3] == "answer":
                    result = studio.answer(parts[2], body)
                elif len(parts) == 4 and parts[3] == "queue":
                    result = studio.manage_queue(parts[2], body)
                elif len(parts) == 4 and parts[3] == "messages":
                    result = studio.submit(parts[2], body)
                elif len(parts) == 4 and parts[3] == "update":
                    result = studio.update(parts[2], body)
                elif len(parts) == 4 and parts[3] == "memory":
                    result = {"memory": studio.memory(parts[2], body)}
                elif len(parts) == 4 and parts[3] == "parallel":
                    result = studio.parallel(parts[2], body)
                elif len(parts) == 4 and parts[3] == "setup-preview":
                    from ..project import ProjectError
                    from ..worktree_setup import inspect_base

                    try:
                        result = inspect_base(Path(studio.session(parts[2])["workspace"]),
                                              body.get("oid"), 2)
                    except ProjectError as exc:
                        raise ValueError("Cannot estimate checkout. Refresh branches.") from exc
                elif len(parts) == 4 and parts[3] == "branches":
                    from ..branches import catalog as branch_catalog

                    if "create" in body:
                        with studio.lock:
                            session = studio.session(parts[2])
                            if session["status"] not in {"idle", "completed", "failed", "stopped"}:
                                raise ValueError("Stop active work before creating a branch.")
                            studio.available(session)
                            result = branch_catalog(session["workspace"], body)
                    else:
                        result = branch_catalog(studio.session(parts[2])["workspace"], body)
                elif len(parts) == 4 and parts[3] == "ship":
                    result = studio.ship(parts[2], body)
                elif len(parts) == 4 and parts[3] == "delete":
                    result = studio.remove(parts[2])
                elif len(parts) == 4 and parts[3] == "stop":
                    result = studio.cancel(parts[2])
                elif len(parts) == 4 and parts[3] == "pause":
                    result = studio.pause(parts[2], body)
                elif len(parts) == 4 and parts[3] == "resume":
                    result = studio.resume(parts[2], body)
                elif len(parts) == 4 and parts[3] == "app-preview":
                    result = studio.preview_action(parts[2], body)
                elif len(parts) == 4 and parts[3] == "preview":
                    url = local_url(str(body.get("url", "")))
                    if urlsplit(url).port == self.server.server_port:
                        raise ValueError("choose the app's port, not the workspace server's port")
                    with studio.lock:
                        result = studio.session(parts[2])
                        active = studio.preview_status(parts[2], result.get("current"))
                        if active["state"] in ("starting", "ready", "reconnecting", "stopping"):
                            raise ValueError("Stop the Docker preview before opening another URL.")
                        result["preview"] = url
                        studio.save(result)
                else:
                    self._json(None)
                    return
                self._json(result)
            except (ValueError, OSError, TypeError) as error:
                self._send(400, json.dumps({"error": str(error)}).encode(), "application/json")

        def _workspace_get(self, parts: list[str], query: dict) -> None:
            if not answers or studio is None:
                self._send(403, b'{"error":"workspace control is local only"}', "application/json")
                return
            try:
                if len(parts) == 2:
                    from ..runtime import defaults

                    self._json({"sessions": studio.listing(), "token": token,
                                "skills": studio.skills(), "runtime": defaults(),
                                "configuration": catalog.configuration()})
                elif parts == ["api", "workspace", "search"]:
                    terms = query.get("q", [""])[0][:300].split()[:16]
                    self._json({s["id"]: s.get("hits", []) for s in studio.listing(terms)})
                elif parts == ["api", "workspace", "deliveries"]:
                    from ..delivery_ops import folders, report

                    deliveries = []
                    for folder in folders()[:30]:
                        try:
                            state = json.loads((folder / "progress.json").read_text())
                            deliveries.append(report(folder, state))
                        except (OSError, ValueError, KeyError, TypeError):
                            continue
                    self._json({"deliveries": deliveries})
                elif len(parts) == 3:
                    session = studio.session(parts[2])
                    session["control"] = studio.control(session)
                    session["memory"] = studio.memory(parts[2])
                    if session["messages"] and session["messages"][-1].get("delivery"):
                        last = session["messages"][-1]
                        if last["delivery"].get("preview_command"):
                            preview = studio.preview_status(parts[2], last["run"])
                            last["delivery"]["preview"] = preview
                            if preview["state"] == "ready":
                                session["preview"] = preview["url"]
                        original = next((m for m in session["messages"]
                                         if m["id"] == last.get("run")), None)
                        if original and original.get("options"):
                            options = studio.feedback_options(original)
                            access = {"auto": "Full access", "interactive": "Ask first",
                                      "deny": "Restricted"}
                            last["delivery"]["runtime"] = (options["execution"].title() + " · "
                                                           + access[options["approval"]])
                    if status := studio.runtime_status(session):
                        session["runtime_status"] = status
                    if question := studio.question(session):
                        from .studio import approval_stamp

                        session["asking"] = {**question, "stamp": approval_stamp(question)}
                    if query.get("format") == ["markdown"]:
                        for message in session["messages"]:
                            text = message.get("text", "")
                            if 0 < len(text) <= 50_000:
                                message["formatted"] = format_message(text)
                    self._json(session)
                elif len(parts) == 4 and parts[3] == "spend":
                    from .spend import ledger

                    self._json(ledger(studio, parts[2]))
                elif len(parts) == 4 and parts[3] == "thread-preview":
                    self._json(studio.thread_preview(parts[2], query.get("masked") == ["1"]))
                elif len(parts) == 4 and parts[3] == "changes":
                    self._json(studio.changes(parts[2], query.get("file", [None])[0]))
                elif len(parts) == 5 and parts[3] == "events":
                    self._json(studio.events(parts[2], parts[4],
                                            _whole(query.get("after", [""])[0]) or 0))
                elif len(parts) == 5 and parts[3] == "stream":
                    self._stream(parts[2], parts[4], query)
                elif len(parts) == 5 and parts[3] == "console":
                    self._json({"text": studio.console(parts[2], parts[4])})
                elif len(parts) == 5 and parts[3] == "download":
                    self._download(studio.event_file(parts[2], parts[4]))
                elif len(parts) == 5 and parts[3] == "attachments":
                    state = studio.session(parts[2])
                    asset = next((a for m in state["messages"] for a in m.get("attachments", [])
                                  if a["file"] == parts[4]), None)
                    path = studio.folder(parts[2]) / "attachments" / parts[4]
                    content = _read(path) if asset else None
                    if content is None:
                        self._json(None)
                    else:
                        self._send(200, content, asset["type"])
                else:
                    self._json(None)
            except (ValueError, OSError) as error:
                self._send(400, json.dumps({"error": str(error)}).encode(), "application/json")

        def _download(self, path: Path | int) -> None:
            fd = path if isinstance(path, int) else os.open(
                path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd, "rb") as stream:
                info = os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode):
                    raise ValueError("event log is not a regular file")
                self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson")
                self.send_header("Content-Disposition", 'attachment; filename="events.jsonl"')
                self.send_header("Content-Length", str(info.st_size))
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.end_headers()
                remaining = info.st_size
                while remaining:
                    chunk = stream.read(min(65536, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)

        def _stream(self, sid: str, key: str, query: dict) -> None:
            after = (_whole(self.headers.get("Last-Event-ID") or "")
                     or _whole(query.get("after", [""])[0]) or 0)
            first = studio.events(sid, key, after)
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Accel-Buffering", "no")
            self.end_headers()
            until = time.monotonic() + 25
            while time.monotonic() < until:
                value = first if first is not None else studio.events(sid, key, after)
                first = None
                after = value["offset"]
                running = (value["status"] in ("queued", "running", "pausing", "stopping")
                           or value.get("more"))
                name = "activity" if running else "finish"
                packet = f"id: {after}\nevent: {name}\ndata: {json.dumps(value)}\n\n"
                self.wfile.write(packet.encode())
                self.wfile.flush()
                if name == "finish":
                    break
                time.sleep(0.25)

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

        def _page(self, name: str, policy: str = CSP) -> None:
            body = _read(STATIC / name) or b""
            if live_reload:
                body = body.replace(b"</body>", b'<script src="/_dev/live.js"></script></body>')
            self._send(200, body, "text/html; charset=utf-8", policy)

        def _route(self) -> None:
            url = urlsplit(self.path)
            path, query = unquote(url.path), parse_qs(url.query)
            parts = [p for p in path.split("/") if p]
            if live_reload and path == "/_dev/live.js":
                self._file(STATIC / "live.js")
            elif live_reload and path == "/_dev/assets":
                files = [*PAGES.values(), STATIC / "index.html", STATIC / "workspace.html"]
                self._json({p.name: str(p.stat().st_mtime_ns) for p in files if p.is_file()})
            elif parts[:2] == ["api", "workspace"]:
                self._workspace_get(parts, query)
            elif path in ("/workspace", "/logs"):
                policy = CSP + ("; frame-src 'self' http://localhost:* http://127.0.0.1:* "
                                "https://localhost:* https://127.0.0.1:*")
                self._page("workspace.html", policy)
            elif parts[:2] == ["api", "projects"]:
                if len(parts) == 2:
                    listing = data.listing(base)
                    if demo:
                        listing["projects"].extend(data.projects(demo))
                    if answers and studio:
                        for item in listing["projects"]:
                            if control := studio.project_control(item["id"]):
                                item["control"] = control
                    self._json({"root": str(base), **listing,
                                "token": token if answers else None})
                elif len(parts) == 3:
                    one = data.project(source(parts[2]), parts[2])
                    if (one is not None and answers and studio
                            and (control := studio.project_control(parts[2]))):
                        one["control"] = control
                    if one is not None and one.get("asking"):
                        one["token"] = token if answers else None  # the page may answer it
                    self._json(one)
                elif len(parts) == 6 and parts[3] == "runs":
                    after, rev = (query.get(k, [""])[0] for k in ("after", "rev"))
                    self._json(data.run(source(parts[2]), parts[2], parts[4], parts[5],
                                        _whole(after) or 0, _whole(rev)))
                elif len(parts) == 6 and parts[3] == "events":
                    self._json(data.raw_events(source(parts[2]), parts[2], parts[4], parts[5],
                                              _whole(query.get("after", [""])[0]) or 0,
                                              query.get("generation", [""])[0]))
                elif len(parts) == 6 and parts[3] == "download":
                    fd = data.event_fd(source(parts[2]), parts[2], parts[4], parts[5])
                    if fd is None:
                        self._json(None)
                    else:
                        self._download(fd)
                else:
                    self._json(None)
            elif path in PAGES:
                self._file(PAGES[path])
            elif m := KIT_FILE.match(path):
                self._file(KIT / m.group(1))
            elif dev and path == "/_audit.html":
                self._file(KIT / "audit.html", audit=True)
            elif path == "/" or (len(parts) == 2 and parts[0] == "p" and data.SAFE.match(parts[1])):
                self._page("index.html")
            else:
                self._send(404, b"not found", "text/plain; charset=utf-8")

    return Handler


class WatchServer(ThreadingHTTPServer):
    # Chrome can open six connections before the first request is accepted.
    # Buffer bursts from multiple tabs independently of the active handler limit.
    request_queue_size = max(ThreadingHTTPServer.request_queue_size, 2 * BUSY)


def serve(base: Path, host: str = "127.0.0.1", port: int = 8787, dev: bool = False,
          allowed: tuple[str, ...] = (), *, studio: Studio | None = None,
          demo: Path | None = None) -> ThreadingHTTPServer:
    """A server ready to run; `port` 0 picks a free one."""
    names = tuple(a.strip().lower() for a in allowed if a.strip())
    studio = studio or Studio(base)
    handler = make_handler(base, dev=dev, allowed=names, answers=_loopback(host), studio=studio,
                           demo=demo)
    server = WatchServer((host, port), handler)
    server.daemon_threads = True
    close = server.server_close

    def finish() -> None:
        studio.close()
        close()

    server.server_close = finish
    return server
