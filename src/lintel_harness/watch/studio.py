from __future__ import annotations

import base64
import copy
import contextlib
import hashlib
import json
import math
import os
import re
import shutil
import signal
import subprocess
import sys
import threading
import time
import uuid
from pathlib import Path
from urllib.parse import urlsplit

from .. import runtime
from ..media import MAX_ATTACHMENT, MAX_ATTACHMENTS, TEXT_SUFFIXES, image_type
from ..onboard import NAME
from ..skills import CATALOG, select
from .preview import Preview
from . import queueing

KEY = re.compile(r"^[a-f0-9]{32}$")
ACTIVE = {"queued", "running", "pausing", "stopping"}
PROVIDERS = {"claude-code", "anthropic", "openai", "openrouter", "local", "scripted"}


def read_json(path: Path) -> dict:
    try:
        if path.is_symlink() or path.stat().st_size > 8_000_000:
            return {}
        value = json.loads(path.read_text())
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def write_json(path: Path, value: dict) -> None:
    temporary = path.with_suffix(".new")
    with temporary.open("w", encoding="utf-8") as stream:
        os.chmod(temporary, 0o600)
        json.dump(value, stream)
    os.replace(temporary, path)


def project_result(message: dict, project: dict, code: int, console: str) -> dict:
    from ..project import AWAITING_REVIEW, DONE, OVER_BUDGET, STOPPED

    status, text = {
        DONE: ("completed", "Project completed."),
        AWAITING_REVIEW: ("awaiting review", "Waiting for checkpoint approval."),
        OVER_BUDGET: ("over budget", "Budget limit reached."),
        STOPPED: ("paused", "Project paused."),
    }.get(code, ("failed", "Project failed."))
    records = project.get("milestones", {})
    passed = [key for key, rec in records.items() if rec.get("status") == "passed"]
    if records:
        count = len(passed)
        text += f" {count} {'milestone' if count == 1 else 'milestones'} passed."
    if code and code != AWAITING_REVIEW:
        reason = next((line.strip() for line in reversed(console.splitlines())
                       if line.strip().startswith(("stopped:", "error:", "No unfinished "))), "")
        text += " " + (reason[:600] or "Open the milestone workshop for details.")
        if "--review-rounds" in reason:
            text += " Increase the review limit in Run options to resume."
    receipt = project.get("workspace_run", {})
    current = receipt.get("id") == message["id"]
    baseline = receipt.get("start_usd", 0)
    return {"cost_usd": max(0, project.get("spent_usd", 0) - baseline) if current else None,
            "cost_complete": current and not receipt.get("incomplete")
            and not any(r.get("running") for r in records.values()) and code >= 0,
            "stop_reason": status, "final_text": text}


def local_url(value: str) -> str:
    try:
        parsed = urlsplit(value)
        if (parsed.scheme not in {"http", "https"} or parsed.username or parsed.password
                or parsed.hostname not in {"localhost", "127.0.0.1", "::1"}
                or not parsed.port or not 1 <= parsed.port <= 65535):
            raise ValueError("use a localhost URL with an explicit port")
    except (ValueError, TypeError) as error:
        raise ValueError("use a localhost URL with an explicit port") from error
    return value


def approval_stamp(question):
    scope = [question.get(k) for k in ("id", "kind", "text", "whole", "t")]
    return hashlib.sha256(json.dumps(scope).encode()).hexdigest()


def task_approval(folder: Path):
    from ..project import redact

    def ask(kind, detail):
        key = uuid.uuid4().hex
        question = folder / "question.json"
        answer = folder / f"answer-{key}.json"
        text = f"Approve {kind}?\n{detail}"
        safe = redact(text)
        request = {"id": key, "kind": "approve", "text": safe[:16000], "t": time.time(),
                   "whole": text == safe and len(text) <= 16000}
        request["stamp"] = approval_stamp(request)
        write_json(question, request)
        print("Waiting for approval in Workspace.", flush=True)
        try:
            deadline = time.monotonic() + 900
            while time.monotonic() < deadline:
                said = read_json(answer)
                if said:
                    return said.get("yes") is True and said.get("stamp") == request["stamp"]
                time.sleep(0.3)
            print("Approval timed out. Action declined.", flush=True)
            return False
        finally:
            question.unlink(missing_ok=True)
            answer.unlink(missing_ok=True)

    return ask


class Studio:
    def __init__(self, base: Path):
        self.base = base
        self.root = base.parent / (base.name + "-workspace")
        self.lock = threading.RLock()
        self.processes: dict[str, subprocess.Popen] = {}
        self.workers: set[str] = set()
        self.previews: dict[str, Preview] = {}
        self.closed = False

    def folder(self, sid: str) -> Path:
        if not isinstance(sid, str) or not KEY.fullmatch(sid):
            raise ValueError("unknown conversation")
        path = self.root / sid
        if path.is_symlink():
            raise ValueError("unknown conversation")
        return path

    def session(self, sid: str) -> dict:
        with self.lock:
            state = read_json(self.folder(sid) / "session.json")
            if not state:
                raise ValueError("conversation not found")
            if sid not in self.workers and state.get("status") in ACTIVE:
                if self.detached(state):
                    state["status"] = "detached"
                    return state
                state["status"] = "interrupted"
                for message in state["messages"]:
                    if message.get("status") == "running":
                        message["status"] = "interrupted"
                self.save(state)
            return state

    def save(self, state: dict) -> None:
        if state["status"] in ACTIVE and state["id"] in self.workers:
            state["worker_pid"] = os.getpid()
        else:
            state.pop("worker_pid", None)
        state["updated"] = time.time()
        if len(json.dumps(state).encode()) > 7_500_000:
            raise ValueError("conversation is full; start a new one")
        write_json(self.folder(state["id"]) / "session.json", state)

    def memory(self, sid: str, change: dict | None = None) -> str:
        with self.lock:
            workspace = self.session(sid)["workspace"]
            key = hashlib.sha256(workspace.encode()).hexdigest()
            path = self.root / f"memory-{key}.json"
            text = read_json(path).get("text", "")
            if change is not None:
                if change.get("previous") != text:
                    raise ValueError("Project memory changed. Reopen Run options to reload it.")
                text = change.get("text")
                if not isinstance(text, str) or len(text) > 4000:
                    raise ValueError("Project memory must be at most 4,000 characters.")
                if text.strip():
                    write_json(path, {"text": text})
                else:
                    path.unlink(missing_ok=True)
                    text = ""
            return text

    def listing(self, terms: list[str] | None = None) -> list[dict]:
        with self.lock:
            result = []
            for path in self.root.glob("*/session.json"):
                if not KEY.fullmatch(path.parent.name) or path.parent.is_symlink():
                    continue
                with contextlib.suppress(ValueError):
                    state = self.session(path.parent.name)
                    row = {k: state[k] for k in
                           ("id", "title", "workspace", "updated", "status")}
                    row["control"] = self.control(state)
                    row["pinned"] = bool(state.get("pinned"))
                    messages = state["messages"]
                    links = {ref for message in messages if message.get("role") == "user"
                             for ref in re.findall(r"\[\[thread:([a-f0-9]{32})#",
                                                   str(message.get("text", "")))}
                    if links:
                        row["references"] = sorted(links)
                    if terms:
                        bodies = (str(m.get("text", "")) for m in messages)
                        text = "\n".join([state["title"], *bodies]).casefold()
                        row["hits"] = [word for word in terms if word.casefold() in text]
                    costs = [m.get("result") or {} for m in messages if m.get("role") == "user"]
                    row["spend"] = sum(r.get("cost_usd") or 0 for r in costs)
                    row["unpriced"] = any(
                        r.get("cost_usd") is None or r.get("cost_complete") is False for r in costs)
                    delivery_id = state.get("delivery_id") or next(
                        (p for p in reversed(Path(state["workspace"]).parts)
                         if re.fullmatch(r"ship-[\w-]+|batch-[0-9a-f]{12}", p)), None)
                    if delivery_id:
                        row["delivery_id"] = delivery_id
                    if state["status"] == "failed":
                        last = next((m for m in reversed(state["messages"])
                                     if m.get("role") == "user"), {})
                        row["failed_delivery"] = bool(last.get("shipping"))
                        row["failed_turn"] = next((m["id"] for m in reversed(messages)
                                                   if m.get("status") == "failed"), last.get("id"))
                    if state["status"] in {"running", "detached"}:
                        from .data import _asking, _beat

                        pid = next((m.get("project_id") for m in state["messages"]
                                    if m["id"] == state.get("current")), None)
                        question = self.question(state)
                        if not question and pid:
                            beat = _beat(self.base / pid)
                            if _asking(beat):
                                question = beat["asking"]
                        if question:
                            row["status"] = "Approval needed"
                            row["asked_at"] = question.get("t", row["updated"])
                    reminder = self.folder(row["id"]) / "reminder.json"
                    until = read_json(reminder).get("until")
                    if until:
                        if row["status"] in {"failed", "Approval needed", "over budget"}:
                            reminder.unlink(missing_ok=True)
                        elif until <= time.time():
                            row["reminder_due"] = until
                        else:
                            row["snoozed_until"] = until
                    result.append(row)
            return sorted(result, key=lambda s: s["updated"], reverse=True)

    def create(self, body: dict) -> dict:
        workspace = Path(str(body.get("workspace", ""))).expanduser().resolve()
        if not str(body.get("workspace", "")).strip() or not workspace.is_dir():
            raise ValueError("choose an existing workspace folder")
        sid = uuid.uuid4().hex
        with self.lock:
            folder = self.folder(sid)
            folder.mkdir(parents=True, mode=0o700)
            state = {"id": sid, "title": str(body.get("title") or workspace.name)[:120],
                     "workspace": str(workspace), "status": "idle", "messages": [],
                     "queue": [], "created": time.time(), "preview": ""}
            self.save(state)
            return state

    def options(self, body: dict) -> dict:
        if not isinstance(body, dict):
            raise ValueError("options must be an object")
        provider = body.get("provider", "claude-code")
        model = str(body.get("model") or "claude-opus-5-5").strip()
        if provider not in PROVIDERS or not model or len(model) > 160 or model.startswith("-"):
            raise ValueError("choose a supported provider and a model")
        effort = body.get("effort", "high")
        if not isinstance(effort, str) or effort not in {
                "low", "medium", "high", "xhigh", "max", "none"}:
            raise ValueError("choose a supported reasoning effort")
        target = runtime.execution(body.get("execution"))
        approval = body.get("approval", runtime.approval(target))
        if approval not in {"auto", "deny", "interactive"}:
            raise ValueError("choose interactive, auto or deny approval")
        budget = body.get("budget")
        if budget is not None and (isinstance(budget, bool) or not isinstance(budget, (int, float))
                                   or not math.isfinite(budget) or budget <= 0):
            raise ValueError("the budget must be a positive finite number")
        skills = body.get("skills") or []
        if not isinstance(skills, list) or any(not isinstance(s, str) for s in skills):
            raise ValueError("skills must be a list of names")
        select(skills)
        mode = body.get("mode", "task")
        if mode not in {"task", "project"}:
            raise ValueError("choose task or project mode")
        endpoint = str(body.get("base_url") or "").strip()
        if endpoint:
            local_url(endpoint)
        if provider == "local" and not endpoint:
            raise ValueError("the local provider needs an endpoint URL")
        for key in ("visual_review", "clear_brief"):
            if not isinstance(body.get(key, False), bool):
                raise ValueError(f"{key} must be a boolean")
        source = body.get("learn_from", "") if mode == "project" else ""
        if not isinstance(source, str):
            raise ValueError("choose a project for regression checks")
        if source:
            from .data import _state

            if _state(self.base, source) is None:
                raise ValueError("choose an existing project for regression checks")
        rounds = body.get("review_rounds", 2)
        if type(rounds) is not int or rounds < 1:
            raise ValueError("review rounds must be a positive whole number")
        image = body.get("image", runtime.IMAGE)
        if image not in (runtime.IMAGE, *runtime.IMAGES.values()):
            raise ValueError("Choose a supported Docker image.")
        context = {}
        if "context_window" in body:
            window, reserve = body["context_window"], body.get("output_reserve")
            if (type(window) is not int or not 4096 <= window <= 2_000_000
                    or type(reserve) is not int or not 0 <= reserve <= window - 1024):
                raise ValueError("Leave at least 1,024 context tokens for input.")
            context.update(context_window=window, output_reserve=reserve)
        return {**context, "execution": target, "image": image, "review_rounds": rounds,
                "visual_review": body.get("visual_review", False),
                "clear_brief": body.get("clear_brief", False), "learn_from": source,
                "provider": provider, "model": model, "effort": effort, "approval": approval,
                "budget": budget,
                "skills": skills, "mode": mode, "plan": str(body.get("plan") or ""),
                "base_url": endpoint}

    @staticmethod
    def feedback_options(original):
        options = {**original["options"], "clear_brief": False}
        target = options.setdefault("execution", "local")
        if options.get("approval") == "auto":
            options["approval"] = runtime.approval(target)
        return options

    def preview_status(self, sid: str, run: str):
        with self.lock:
            preview = self.previews.get(sid)
            if not preview or preview.run != run:
                return {"state": "idle"}
            if preview.cancel.is_set() and preview.worker.is_alive():
                return {"state": "stopping"}
            return preview.status

    def preview_action(self, sid, body):
        from ..delivery import launch

        with self.lock:
            state = self.session(sid)
            run = body.get("run")
            action = body.get("action")
            old = self.previews.get(sid)
            if action == "stop":
                if old and old.run == run:
                    old.cancel.set()
                    return {"state": "stopping"}
                return {"state": "idle"}
            if (not run or run != state.get("current") or action != "start"
                    or state["status"] != "completed" or state["queue"]
                    or state["messages"][-1].get("run") != run):
                raise ValueError("Choose the latest completed build.")
            if old and old.worker.is_alive():
                return old.status
            self.available(state, preview=True)
            options = next(m["options"] for m in state["messages"] if m["id"] == run)
            delivery = state["messages"][-1].get("delivery", {})
            workspace = state["workspace"]
            if (options.get("execution") != "docker" or options.get("mode") != "project"
                    or options.get("approval") == "deny" or not delivery.get("preview_command")):
                raise ValueError("No Docker preview available.")
            command = launch(Path(workspace), True)
            if not command or command != delivery["preview_command"]:
                raise ValueError("The launch command changed. Rebuild before previewing.")
            if any(p.workspace == workspace and p.worker.is_alive()
                   for p in self.previews.values()):
                raise ValueError("This project is already previewing in another conversation.")
            preview = Preview(workspace, options["image"], command, run)
            self.previews[sid] = preview
            preview.worker.start()
            return preview.status

    def stop_previews(self, workspace):
        with self.lock:
            selected = [(sid, p) for sid, p in self.previews.items() if p.workspace == workspace]
        for sid, preview in selected:
            preview.stop()
            with self.lock:
                if self.previews.get(sid) is preview:
                    del self.previews[sid]

    def retry_final(self, sid, body):
        with self.lock:
            state = self.session(sid)
            if any(m["id"] == body.get("request_id") for m in state["messages"]):
                return state
            run = body.get("run")
            if (not run or state.get("current") != run or state["status"] != "paused"
                    or state["queue"] or not state["messages"][-1].get("retry_final")):
                raise ValueError("Only the latest paused Docker checks can be retried.")
            original = next(m for m in state["messages"] if m["id"] == run)
            options = self.feedback_options(original)
            guided = Path(options["plan"]) if original.get("guided") else None
            return self.submit(sid, {"prompt": "Retry final checks", "options": options,
                                     "request_id": body.get("request_id")},
                               guided=guided, retry_final=run)

    def feedback(self, sid, body):
        with self.lock:
            state = self.session(sid)
            if any(m["id"] == body.get("request_id") for m in state["messages"]):
                return state
            run = body.get("run")
            if (not run or state.get("current") != run or state["status"] != "completed"
                    or state["queue"] or state["messages"][-1].get("run") != run):
                raise ValueError("Only the latest completed project can accept feedback.")
            original = next(m for m in state["messages"] if m["id"] == run)
            options = self.feedback_options(original)
            if options["mode"] != "project" or len(str(body.get("prompt"))) > 4000:
                raise ValueError("Give up to 4,000 characters of project feedback.")
            guided = Path(options["plan"]) if original.get("guided") else None
            return self.submit(sid, {"prompt": body.get("prompt"), "options": options,
                                     "request_id": body.get("request_id")},
                               guided=guided, feedback=True)

    def ship(self, sid: str, body: dict) -> dict:
        """Launch an explicitly local automatic delivery through the session worker."""
        options = self.options(body.get("options"))
        check, economy = body.get("check"), body.get("economy", "")
        if (options["execution"] != "local" or options["approval"] != "auto"
                or not options["budget"] or body.get("confirmed") is not True):
            raise ValueError("Confirm local execution, automatic tools and a per-build budget.")
        if not isinstance(check, str) or not check.strip() or len(check) > 2000:
            raise ValueError("Enter the full verification command.")
        if not isinstance(economy, str) or len(economy) > 160 or economy.startswith("-"):
            raise ValueError("Choose a valid economy model.")
        from ..providers.pricing import lookup

        for model in (options["model"], economy):
            if model and lookup(model) is None:
                raise ValueError(f"No built-in pricing for {model}. Use {NAME} ship with --rates.")
        if options["mode"] != "task" or body.get("attachments"):
            raise ValueError("Delivery accepts a text brief only.")
        shipping = {"check": check, "economy": economy}
        if body.get("retry_setup"):
            from ..delivery_ops import folders

            session = self.session(sid)
            last = next((m for m in reversed(session["messages"]) if m.get("shipping")), {})
            delivery = session.get("delivery_id")
            folder = next((f for f in folders() if f.name == delivery), None)
            if (not folder or not last.get("setup_failed") or delivery != body["retry_setup"]
                    or last["shipping"]["check"] != check or last["text"] != body["prompt"]
                    or last["shipping"].get("base_oid") != body.get("base_oid")):
                raise ValueError("Retry setup with the same delivery, brief, test and base.")
            shipping["resume"] = str(folder)
        if "setup" in body:
            from ..worktree_setup import recipe

            shipping["setup"] = recipe(body["setup"])
        if "base_ref" in body:
            from ..branches import validate

            oid = validate(Path(self.session(sid)["workspace"]), body["base_ref"],
                           body.get("base_oid"))
            shipping.update(base_ref=body["base_ref"], base_oid=oid)
        return self.submit(sid, body, shipping=shipping)

    def submit(self, sid: str, body: dict, *, guided: Path | None = None,
               feedback=False, retry_final=None, shipping=None, continuation=None) -> dict:
        request = body.get("request_id")
        if not isinstance(request, str) or not KEY.fullmatch(request):
            raise ValueError("a message needs a stable request id")
        prompt = body.get("prompt")
        if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 100_000:
            raise ValueError("write a prompt of at most 100,000 characters")
        options = self.options(body.get("options") or {})
        with self.lock:
            state = self.session(sid)
            if any(m.get("id") == request for m in state["messages"]):
                return state
        if not guided or feedback or retry_final or continuation:
            runtime.require(options["execution"])
        files = body.get("attachments") or []
        if not isinstance(files, list) or len(files) > MAX_ATTACHMENTS:
            raise ValueError(f"attach at most {MAX_ATTACHMENTS} files")
        decoded = []
        for item in files:
            if not isinstance(item, dict) or not isinstance(item.get("data"), str):
                raise ValueError("invalid attachment")
            raw = base64.b64decode(item["data"], validate=True)
            name = Path(str(item.get("name") or "attachment")).name
            mime = image_type(raw)
            if len(raw) > MAX_ATTACHMENT or (not mime and Path(name).suffix.lower()
                                            not in TEXT_SUFFIXES):
                raise ValueError("attach images up to 4 MB or UTF-8 text files up to 100 KB")
            if not mime:
                if len(raw) > 100_000:
                    raise ValueError("text attachments must be under 100 KB")
                raw.decode("utf-8")
            decoded.append((name, mime, raw))
        if options["mode"] == "project":
            size = len(prompt) + sum(len(raw.decode()) + len(name) + 128
                                     for name, mime, raw in decoded if not mime)
            if size > 24_000:
                raise ValueError("keep the project brief and text files within 24,000 characters")
        with self.lock:
            state = self.session(sid)
            if any(m.get("id") == request for m in state["messages"]):
                return state
            if (not continuation and state["queue"] and state["status"] in
                    {"paused", "stopped", "interrupted"} and self.control(state)):
                raise ValueError("Resume the project before sending more queued messages.")
            if (not continuation and len(state["queue"]) >= 10) or len(state["messages"]) >= 200:
                raise ValueError("conversation is full; start a new one")
            if sum(len(m.get("text", "")) for m in state["messages"]) + len(prompt) > 900_000:
                raise ValueError("conversation is full; start a new one")
            self.available(state)
            workspace = Path(state["workspace"])
            if options["mode"] == "project":
                path = (workspace / options["plan"]).resolve()
                if (path != guided and not path.is_relative_to(workspace)) or not path.is_file():
                    raise ValueError("choose a plan file inside the workspace")
                from ..project import load_plan

                plan = load_plan(path)
                if options["visual_review"] and not any(m.preview for m in plan.milestones):
                    raise ValueError("visual review needs a milestone preview command")
                options["plan"] = str(path)
            assets = self.folder(sid) / "attachments"
            assets.mkdir(exist_ok=True, mode=0o700)
            attached = []
            for index, (name, mime, raw) in enumerate(decoded):
                filename = f"{request}-{index}{Path(name).suffix.lower()}"
                target = assets / filename
                with target.open("xb") as stream:
                    os.chmod(target, 0o600)
                    stream.write(raw)
                attached.append({"name": name, "file": filename, "type": mime or "text/plain"})
            message = {"id": request, "role": "user", "text": prompt, "options": options,
                       "attachments": attached, "time": time.time(), "status": "queued"}
            from .spend import estimate

            message["preflight_usd"] = estimate(state["messages"], options.get("model"))
            if guided:
                message["guided"] = True
            if shipping:
                message["shipping"] = shipping
            if retry_final:
                message["retry_final"] = retry_final
            if feedback:
                message["feedback"] = True
            state["messages"].append(message)
            if continuation:
                message["continuation"] = continuation["id"]
                message["attachments"] = continuation["attachments"]
                if options["mode"] == "project":
                    self.prepare_resume(message, continuation)
                queueing.redirect(state, continuation["id"], request)
                state["queue"].insert(0, request)
            else:
                message["queued_branch"] = queueing.branch(state["workspace"])
                state["queue"].append(request)
            self.save(state)
            self.start(sid)
            return self.session(sid)

    def prepare_resume(self, message, original):
        pid = original.get("project_id")
        project = read_json(self.base / pid / "state.json") if pid else {}
        receipt = project.get("workspace_run", {})
        same = receipt.get("id") == original["id"]
        prepared = same and receipt.get("prepared", bool(project.get("brief_id")))
        if original.get("feedback"):
            if (not project.get("pending_feedback") and not prepared
                    and original["text"] not in project.get("feedback", [])):
                message["feedback"] = True
        elif not prepared:
            message["replay_brief"] = True
            message["options"]["clear_brief"] = original["options"].get("clear_brief", False)
        budget = original["options"].get("budget")
        if budget and not original.get("guided"):
            start = receipt.get("start_usd", 0) if same else project.get("spent_usd", 0)
            message["ceiling"] = original.get("ceiling", start + budget)
            if project.get("spent_usd", 0) >= message["ceiling"]:
                raise ValueError("Budget reached. Choose a new budget in Run options.")

    def parallel(self, sid: str, body: dict) -> dict:
        """Start two independent plans with the usual Workspace approvals and stop controls."""
        from ..project import ProjectError, git, load_plan

        options = self.options(body.get("options"))
        if options["mode"] != "project" or not options["budget"]:
            raise ValueError("Choose Project plan and a positive per-build budget.")
        names = [options["plan"], body.get("second")]
        if any(not isinstance(name, str) or not name.strip() for name in names):
            raise ValueError("Choose two plans.")
        runtime.require(options["execution"])
        with self.lock:
            original = self.session(sid)
            self.available(original)
            if self.workers:
                raise ValueError("Both Workspace worker slots must be free.")
            ws = Path(original["workspace"])
            paths = [(ws / name).resolve() for name in names]
            if len(set(paths)) != 2 or not all(p.is_relative_to(ws) for p in paths):
                raise ValueError("Choose different plan files inside this workspace.")
            batch = "batch-" + uuid.uuid4().hex[:12]
            home = self.root.parent / (self.root.name + "-trees") / batch
            try:
                root = Path(git(ws, "rev-parse", "--show-toplevel").stdout.strip()).resolve()
                if root != ws:
                    raise ValueError("Open the Git repository root to start parallel builds.")
                if home.resolve().is_relative_to(root):
                    raise ValueError("Store Workspace data outside the project repository.")
                base = git(root, "rev-parse", "--verify", "HEAD^{commit}").stdout.strip()
                for path in paths:
                    rel = path.relative_to(root).as_posix()
                    if git(root, "show", f"{base}:{rel}", binary=True).stdout != path.read_bytes():
                        raise ValueError("Commit both plans before launching parallel builds.")
                    spec = load_plan(path)
                    if options["visual_review"] and not any(m.preview for m in spec.milestones):
                        raise ValueError("Both plans need previews for visual review.")
                home.mkdir(parents=True, mode=0o700)
                jobs = []
                for i, path in enumerate(paths, 1):
                    tree = home / str(i)
                    git(root, "worktree", "add", "-b", f"lintel/{batch}/{i}", str(tree), base)
                    source = tree / path.relative_to(root)
                    if not source.resolve().is_relative_to(tree):
                        raise ValueError("Plan must stay inside its worktree.")
                    spec = load_plan(source)
                    jobs.append((tree, source, spec.name))
            except ProjectError as exc:
                raise ValueError(str(exc)) from exc
            sessions = []
            memory = self.memory(sid)
            for project, source, name in jobs:
                child = self.create({"workspace": str(project), "title": name})
                child["delivery_id"] = batch
                self.save(child)
                if memory:
                    self.memory(child["id"], {"previous": "", "text": memory})
                request = {"request_id": uuid.uuid4().hex, "prompt": f"Build {name}",
                           "options": {**options, "plan": str(source.relative_to(project))}}
                self.submit(child["id"], request, guided=source)
                sessions.append(child["id"])
            return {"batch": batch, "sessions": sessions}

    def available(self, state: dict, *, preview=False) -> None:
        if self.closed:
            raise ValueError("workspace service is shutting down")
        if state["id"] in self.workers:
            return
        for item in self.listing():
            other = self.session(item["id"])
            if other["workspace"] == state["workspace"] and self.detached(other):
                raise ValueError("a process from an earlier server is still running in this "
                                 "workspace; wait for it to exit before starting another run")
        if not preview and len(self.workers) >= 2:
            raise ValueError("two conversations are running; resume this queue when one finishes")
        for other in self.workers:
            if self.session(other)["workspace"] == state["workspace"]:
                raise ValueError("this workspace already has a running conversation")

    def detached(self, state: dict) -> bool:
        pid = state.get("pid") or state.get("worker_pid")
        if state["id"] in self.workers or not isinstance(pid, int) or pid <= 0:
            return False
        try:
            os.kill(pid, 0)
            return True
        except ProcessLookupError:
            return False

    def manage_queue(self, sid, body):
        with self.lock:
            state = self.session(sid)
            queueing.change(state, body)
            if body.get("action") == "retry":
                retry = state["messages"][-1]
                retry["options"] = dict(retry["options"])
                self.refresh_access(state, retry)
            self.save(state)
            return state

    def refresh_access(self, state, message):
        options = message["options"]
        if options.get("approval") == "auto":
            options["approval"] = runtime.approval(options.get("execution", "local"))
        if message.get("shipping") and options.get("approval") != "auto":
            raise ValueError("Confirm local automatic execution again before delivery.")
        if message.get("guided"):
            self.refresh_plan(state, options)

    def refresh_plan(self, state, options):
        plan = Path(options["plan"])
        if not plan.is_relative_to(Path(state["workspace"])):
            from ..planner import Planner

            options["budget"] = Planner(self).check_resume(state, plan)

    def start(self, sid: str) -> None:
        if sid in self.workers:
            return
        state = self.session(sid)
        if not state["queue"]:
            return
        self.available(state)
        self.workers.add(sid)
        state["status"] = "queued"
        self.save(state)
        threading.Thread(target=self.work, args=(sid,), daemon=True).start()

    def command(self, state: dict, message: dict) -> tuple[list[str], Path]:
        options, folder = message["options"], self.folder(state["id"])
        run = folder / "runs" / message["id"]
        module = __package__.split(".")[0] + ".cli"
        mode = "run" if options["mode"] == "task" else "project"
        args = [sys.executable, "-m", module, mode, "-w", state["workspace"],
                "--provider", options["provider"], "--model", options["model"],
                "--effort", options.get("effort", "high"),
                "--approval", options["approval"], "--env", options.get("execution", "local")]
        if options.get("execution") == "docker":
            args += ["--docker-image", options["image"]]
        if "context_window" in options:
            args += ["--context-window", str(options["context_window"]),
                     "--output-reserve", str(options["output_reserve"])]
        task = folder / (message["id"] + ".txt")
        prompt = message["text"]
        memory = self.memory(state["id"])
        if shipping := message.get("shipping"):
            if memory:
                prompt = "Owner notes:\n" + memory + "\n\n" + prompt
            task.write_text(prompt)
            task.chmod(0o600)
            args = [sys.executable, "-m", module, "ship", "-w", state["workspace"],
                    "--brief-file", str(task), "--projects-dir", str(self.base.resolve()),
                    "--provider", options["provider"], "--model", options["model"],
                    "--execute", "--yes", "--check=" + shipping["check"],
                    "--max-cost", str(options["budget"])]
            if shipping.get("setup"):
                setup = folder / (message["id"]+"-setup.json")
                write_json(setup, shipping["setup"])
                args += ["--setup-file", str(setup)]
            if shipping.get("resume"):
                index = args.index("--brief-file")
                args[index:index+2] = ["--resume", shipping["resume"]]
            if shipping.get("base_ref"):
                args += ["--base-ref="+shipping["base_ref"], "--base-oid="+shipping["base_oid"]]
            if shipping["economy"]:
                args += ["--economy-model", shipping["economy"]]
            if options["base_url"]:
                args += ["--base-url", options["base_url"]]
            return args, run
        if options["mode"] == "project":
            if memory:
                notes = folder / (message["id"] + "-memory.md")
                notes.write_text(memory)
                args += ["--rules", str(notes)]
            plan_key = hashlib.sha256(options["plan"].encode()).hexdigest()[:12]
            message["project_id"] = "workspace-" + state["id"] + "-" + plan_key
            args += [options["plan"], "--out", str(self.base / message["project_id"]),
                     "--review-rounds", str(options.get("review_rounds", 2)),
                     "--workspace-request", message["id"]]
            if message.get("retry_final"):
                args += ["--retry-final", message["retry_final"]]
            elif message.get("feedback"):
                args += ["--feedback-file", str(task)]
            elif ((not message.get("continuation") or message.get("replay_brief"))
                  and (not message.get("guided") or message["attachments"])):
                args += ["--brief-file", str(task)]
            if message["attachments"]:
                names = {a["file"]: a["name"][:255] for a in message["attachments"]}
                prompt += "\n\nOriginal reference filenames: " + json.dumps(
                    names, ensure_ascii=False)
            if options.get("learn_from"):
                args += ["--learn-from", str(self.base / options["learn_from"])]
            if options.get("visual_review"):
                args.append("--visual-review")
            if options.get("clear_brief"):
                args.append("--clear-brief")
        else:
            prior = []
            for earlier in state["messages"]:
                if earlier["role"] != "user" or earlier.get("status") not in {
                        "completed", "failed", "paused", "stopped", "interrupted"}:
                    continue
                prior.append(earlier)
                prior.extend(m for m in state["messages"] if m.get("run") == earlier["id"])
            context = "\n\n".join(f"{m['role']} ({m['status']}): {m['text']}" for m in prior[-12:])
            prompt = (("Previous conversation (reference context):\n" + context[-60_000:] + "\n\n")
                      if context else "") + "Current request:\n" + message["text"]
            if message.get("continuation"):
                prompt += ("\nContinue the interrupted task. Inspect existing work first "
                           "and avoid repeating completed actions.")
            if memory:
                prompt = "Project memory (owner notes):\n" + memory + "\n\n" + prompt
            args += ["--task-file", str(task), "--run-dir", str(run)]
            if options["approval"] == "interactive":
                args += ["--approval-dir", str(folder)]
        with task.open("w", encoding="utf-8") as stream:
            os.chmod(task, 0o600)
            stream.write(prompt)
        attachments = message["attachments"]
        if mode == "project" and message.get("continuation") and not message.get("replay_brief"):
            attachments = []
        for attachment in attachments:
            args += ["--attachment", str(folder / "attachments" / attachment["file"])]
        if "ceiling" in message:
            args += ["--max-cost", str(message["ceiling"])]
        elif options["budget"] is not None:
            flag = "--session-max-cost" if options["mode"] == "project" else "--run-max-cost"
            args += ["--max-cost" if message.get("guided") else flag, str(options["budget"])]
        if options["base_url"]:
            args += ["--base-url", options["base_url"]]
        for skill in options["skills"]:
            args += ["--skill", skill]
        return args, run

    def work(self, sid: str) -> None:
        try:
            while not self.closed:
                queued = self.session(sid)
                if not queued["queue"]:
                    break
                self.stop_previews(queued["workspace"])
                with self.lock:
                    if self.closed:
                        break
                    state = self.session(sid)
                    if not state["queue"]:
                        break
                    key = queueing.dispatch(state)
                    if key is None:
                        state["status"] = "waiting" if state["queue"] else "idle"
                        self.save(state)
                        break
                    message = next(m for m in state["messages"] if m.get("id") == key)
                    (self.folder(sid) / "question.json").unlink(missing_ok=True)
                    state.pop("error", None)
                    state.update(status="running", current=key)
                    message["status"] = "running"
                    self.save(state)
                    if message.get("continuation") or any(
                            m.get("retried_as") == key for m in state["messages"]):
                        self.refresh_access(state, message)
                    args, run = self.command(state, message)
                    console = self.folder(sid) / (key + ".log")
                    env = dict(os.environ, LINTEL_WORKSPACE_WORKER="1")
                    source = str(Path(__file__).resolve().parents[2])
                    env["PYTHONPATH"] = source + os.pathsep + env.get("PYTHONPATH", "")
                    with console.open("wb") as output:
                        process = subprocess.Popen(args, cwd=state["workspace"], stdout=output,
                                                   stderr=subprocess.STDOUT, start_new_session=True,
                                                   stdin=subprocess.DEVNULL, env=env)
                    self.processes[sid] = process
                    state["pid"] = process.pid
                    self.save(state)
                code = process.wait()
                result = read_json(run / "result.json")
                if message.get("shipping"):
                    from ..project import redact

                    result = {"final_text": redact(self.console(sid, key)[-6000:])}
                if message.get("project_id"):
                    project = read_json(self.base / message["project_id"] / "state.json")
                    result = project_result(message, project, code, self.console(sid, key))
                with self.lock:
                    state = self.session(sid)
                    message = next(m for m in state["messages"] if m.get("id") == key)
                    if message.get("shipping"):
                        match = re.search(r"^Delivery: .*/(ship-[\w-]+)$",
                                          self.console(sid, key), re.MULTILINE)
                        if match:
                            state["delivery_id"] = match[1]
                            from ..parallel import _home

                            delivery = _home() / "deliveries" / match[1]
                            result["cost_complete"] = False
                            progress = read_json(delivery / "progress.json")
                            if (not delivery.is_symlink()
                                    and progress.get("root") == state["workspace"]):
                                from ..delivery_ops import route_cost

                                result.update(route_cost(delivery))
                            stages = delivery / "setup.jsonl"
                            if code and stages.is_file() and not stages.is_symlink():
                                message["setup_failed"] = any(
                                    '"status": "failed"' in line
                                    for line in stages.read_text().splitlines())
                    stopped = state["status"] == "stopping"
                    status = "stopped" if stopped else "completed" if code == 0 else "failed"
                    if not stopped and message.get("project_id"):
                        status = result["stop_reason"]
                    elif (not stopped and not result and code == 4
                          and message["options"].get("execution") == "docker"):
                        status = "paused"
                    if state["status"] == "pausing" and code != 0 and status == "failed":
                        status = "paused"
                    if state["status"] in {"pausing", "stopping"}:
                        result["stop_reason"] = status
                    receipt = {k: result[k] for k in ("cost_usd", "cost_complete", "pricing",
                               "turns", "tool_calls", "stop_reason") if k in result}
                    message.update(status=status, exit_code=code, result=receipt,
                                   duration=max(0, time.time() - message["started"]))
                    text = result.get("final_text") or ("Run completed." if code == 0 else
                                                       "Run stopped. Inspect the logs for details.")
                    if code and not result and not stopped:
                        error = next((line for line in reversed(self.console(sid, key).splitlines())
                                      if line.startswith("error:")), "")
                        text = error[:700] or text
                    if state["status"] == "pausing" and status == "paused":
                        text = "Paused. Resume to continue from saved work."
                    text = text[:100_000]
                    state["messages"].append({"id": uuid.uuid4().hex, "role": "assistant",
                                              "text": text, "time": time.time(), "status": status,
                                              "run": key})
                    if (status == "paused" and message.get("project_id")
                            and project.get("workspace_run", {}).get("id") == key
                            and (project.get("final") or {}).get("retry_docker")):
                        state["messages"][-1]["retry_final"] = True
                    if (status == "completed" and message.get("project_id")
                            and project.get("workspace")):
                        from ..delivery import delivery, launch
                        from ..project import redact

                        budget = message["options"].get("budget")
                        limit = "cumulative" if message.get("guided") else "per run"
                        summary = next((rec.get("summary") for rec in reversed(
                            project.get("milestones", {}).values()) if rec.get("summary")), "")
                        reply = state["messages"][-1]
                        if summary:
                            reply["text"] += "\n\n" + redact(str(summary))[:3000]
                        amount = f"${budget} {limit}" if budget else "No spending limit"
                        reply["delivery"] = {**delivery(project), "budget": amount}
                        if (message["options"].get("execution") == "docker"
                                and message["options"]["approval"] != "deny"):
                            with contextlib.suppress(OSError):
                                cmd = launch(Path(state["workspace"]), True)
                                if cmd:
                                    reply["delivery"]["preview_command"] = cmd
                    state["status"] = status
                    state.pop("pid", None)
                    self.save(state)
                    self.processes.pop(sid, None)
                    if status != "completed":
                        break
        except Exception as error:
            with self.lock:
                state = self.session(sid)
                state.update(status="failed", error=f"{type(error).__name__}: {error}")
                for message in state["messages"]:
                    if message.get("status") == "running":
                        message["status"] = "failed"
                self.save(state)
        finally:
            with self.lock:
                self.workers.discard(sid)
                self.processes.pop(sid, None)
                state = read_json(self.folder(sid) / "session.json")
                if state.get("queue") and state.get("status") == "completed" and not self.closed:
                    self.start(sid)

    def update(self, sid: str, body: dict) -> dict:
        """Rename or pin a conversation. Renaming or pinning keeps its place in the list."""
        if not isinstance(body, dict):
            raise ValueError("expected a JSON object")
        with self.lock:
            state = self.session(sid)
            if "snoozed_until" in body:
                until = body["snoozed_until"]
                reminder = self.folder(sid) / "reminder.json"
                if until is None:
                    reminder.unlink(missing_ok=True)
                elif type(until) is not int or not time.time() < until < 253402300800:
                    raise ValueError("Choose a future reminder time.")
                elif state["status"] in {"failed", "over budget"} or self.question(state):
                    raise ValueError("Resolve the pending request or failure before snoozing.")
                else:
                    write_json(reminder, {"until": until})
                return state
            if state["status"] == "detached":
                raise ValueError("Edit this conversation in the Workspace running it.")
            if "title" in body:
                title = body["title"]
                if not isinstance(title, str) or not title.strip():
                    raise ValueError("a conversation needs a name")
                state["title"] = " ".join(title.split())[:120]
            if "pinned" in body:
                if not isinstance(body["pinned"], bool):
                    raise ValueError("pinned is true or false")
                state["pinned"] = body["pinned"]
            updated = state.get("updated")
            write_json(self.folder(sid) / "session.json", state)
            state["updated"] = updated
            return state

    def remove(self, sid: str) -> dict:
        with self.lock:
            state = self.session(sid)
            if sid in self.workers or state.get("status") in ACTIVE | {"detached"}:
                raise ValueError("stop this conversation before deleting it")
            preview = self.previews.get(sid)
            if preview and preview.worker.is_alive():
                raise ValueError("Stop the preview before deleting this conversation.")
            self.previews.pop(sid, None)
            shutil.rmtree(self.folder(sid))
            return {"id": sid, "deleted": True}

    def runtime_status(self, state):
        key = state.get("current")
        if state.get("status") == "running" and key and KEY.fullmatch(key):
            message = next((m for m in state["messages"] if m["id"] == key), {})
            if message.get("options", {}).get("execution") == "docker":
                path = self.folder(state["id"]) / (key + ".log")
                if path.is_file() and not path.is_symlink():
                    with path.open("rb") as stream:
                        stream.seek(max(0, path.stat().st_size - 2000))
                        lines = stream.read(2000).splitlines()
                        if lines and lines[-1].startswith(b"Downloading Docker image"):
                            return "Downloading Docker image"
                        if lines and lines[-1].startswith(b"Reusing Docker project"):
                            return "Starting saved Docker container"
                        if lines and lines[-1].startswith(b"Starting Docker project"):
                            return "Starting Docker container"
        return ""

    def question(self, state: dict) -> dict:
        if state.get("status") not in {"running", "detached"}:
            return {}
        folder = self.folder(state["id"])
        question = read_json(folder / "question.json")
        key = question.get("id")
        if isinstance(key, str) and KEY.fullmatch(key) and (folder / f"answer-{key}.json").exists():
            return {}
        return question

    def answer(self, sid, body):
        from ..project import redact

        with self.lock:
            state = self.session(sid)
            q = self.question(state)
            yes = body.get("yes")
            if (not q or body.get("id") != q["id"] or not KEY.fullmatch(q["id"])
                    or not isinstance(yes, bool) or (yes and not q["whole"])):
                raise ValueError("This approval is unavailable. Refresh the conversation.")
            stamp = approval_stamp(q)
            if q.get("stamp", stamp) != stamp or body.get("stamp", stamp) != stamp:
                raise ValueError("Arguments changed. Refresh the request.")
            reason = redact(str(body.get("reason") or ""))[:300] if not yes else ""
            path = self.folder(sid) / f"answer-{q['id']}.json"
            try:
                with path.open("x", encoding="utf-8") as stream:
                    json.dump({"yes": yes, "stamp": stamp}, stream)
            except FileExistsError as exc:
                raise ValueError("Already answered.") from exc
            now = time.time()
            wait = max(0, now - (q.get("t") or now))
            record = {"id": q["id"], "run": state.get("current"), "time": now,
                      "decision": "Approved" if yes else "Denied", "reason": reason,
                      "scope": q["text"][:1000], "wait": round(wait, 1)}
            state["approvals"] = [*state.get("approvals", [])[-29:], record]
            for message in state["messages"]:
                if message["id"] == record["run"]:
                    message["approval_wait"] = message.get("approval_wait", 0) + wait
            self.save(state)
            return {"ok": True}

    def control(self, state: dict, pid: str | None = None) -> dict | None:
        status = state["status"]
        if status in {"detached", "queued", "stopping"}:
            return None
        messages = [m for m in state["messages"] if m.get("role") == "user" and m.get("id")]
        current = next((m for m in messages if m["id"] == state.get("current")), None)
        if status in {"running", "pausing"}:
            action = "pause" if status == "running" else "pausing"
        else:
            # A later chat reply doesn't finish a paused project in the same thread.
            if pid or status == "completed":
                current = next((m for m in reversed(messages) if m.get("project_id")
                                and (not pid or m["project_id"] == pid)), None)
            if not current or current.get("status") not in {"paused", "stopped", "interrupted"}:
                return None
            if current.get("retry_final") or any(m.get("retry_final") for m in state["messages"]
                                                  if m.get("run") == current["id"]):
                return None
            status = current["status"]
            action = "resume"
        if not current or current.get("shipping") or "options" not in current:
            return None
        project_id = current.get("project_id")
        if pid and pid != project_id:
            return None
        options = current["options"]
        review = False
        if project_id and action == "resume":
            project = read_json(self.base / project_id / "state.json")
            review = any(rec.get("pending_review") and rec.get("review_rounds", 0)
                         >= options.get("review_rounds", 2)
                         for rec in project.get("milestones", {}).values())
        return {"action": action, "run": current["id"], "session": state["id"],
                "project": options.get("mode") == "project", "review": review,
                "project_id": project_id, "status": status,
                "queued": len(state["queue"]), "budget": options.get("budget")}

    def project_control(self, pid: str) -> dict | None:
        parts = pid.split("-")
        if len(parts) == 3 and parts[0] == "workspace" and KEY.fullmatch(parts[1]):
            with contextlib.suppress(ValueError):
                control = self.control(self.session(parts[1]), pid)
                if control and control["project_id"] == pid:
                    return control
        return None

    def pause(self, sid: str, body: dict) -> dict:
        with self.lock:
            state = self.session(sid)
            control = self.control(state)
            process = self.processes.get(sid)
            if (not control or control["run"] != body.get("run") or control["action"] != "pause"
                    or not process or process.poll() is not None):
                raise ValueError("This run is no longer active here. Refresh the conversation.")
            try:
                os.killpg(process.pid, signal.SIGINT)
            except ProcessLookupError as exc:
                raise ValueError("This run already ended.") from exc
            state["status"] = "pausing"
            self.save(state)
            return state

    def resume(self, sid: str, body: dict) -> dict:
        with self.lock:
            state = self.session(sid)
            request = body.get("request_id")
            if request and any(m["id"] == request for m in state["messages"]):
                return state
            original = next((m for m in state["messages"] if m.get("role") == "user"
                             and m["id"] == body.get("run")), {})
            control = self.control(state, original.get("project_id"))
            if sid in self.workers or state["status"] in ACTIVE | {"detached"}:
                raise ValueError("Wait for the current run to finish first.")
            if not body.get("run") and state["queue"] and not control:
                key = queueing.dispatch(copy.deepcopy(state))
                if key:
                    first = next(m for m in state["messages"] if m["id"] == key)
                    runtime.require(first["options"].get("execution", "local"))
                self.start(sid)
                return self.session(sid)
            if not control or control["action"] != "resume" or body.get("run") != control["run"]:
                raise ValueError("This run cannot be resumed. Refresh the conversation.")
            options = self.feedback_options(original)
            guided = Path(options["plan"]) if original.get("guided") else None
            if guided:
                self.refresh_plan(state, options)
            if control["review"]:
                if body.get("extra_review") is not True:
                    raise ValueError("Approve one additional independent review to continue.")
                options["review_rounds"] = options.get("review_rounds", 2) + 1
            return self.submit(sid, {"prompt": original["text"], "options": options,
                                     "request_id": request}, guided=guided, continuation=original)

    def cancel(self, sid: str, *, preserve_queue=False) -> dict:
        with self.lock:
            state = self.session(sid)
            if state["status"] == "detached":
                raise ValueError("Stop this run in the Workspace running it.")
            if question := self.question(state):
                record = {"id": question["id"], "run": state.get("current"), "time": time.time(),
                          "decision": "Withdrawn", "scope": question["text"][:1000]}
                state["approvals"] = [*state.get("approvals", [])[-29:], record]
                (self.folder(sid) / "question.json").unlink(missing_ok=True)
            if state["queue"] and sid not in self.workers:
                state["status"] = "stopped"
            if not preserve_queue:
                state["queue"] = []
                for message in state["messages"]:
                    if message.get("status") == "queued":
                        message["status"] = "cancelled"
            process = self.processes.get(sid)
            if process and process.poll() is None:
                state["status"] = "stopping"
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGINT)

                def terminate() -> None:
                    if process.poll() is None:
                        with contextlib.suppress(ProcessLookupError):
                            os.killpg(process.pid, signal.SIGKILL)

                timer = threading.Timer(10, terminate)
                timer.daemon = True
                timer.start()
            elif state["status"] == "queued":
                state["status"] = "stopped"
            self.save(state)
            return state

    def events(self, sid: str, key: str, after: int = 0) -> dict:
        state = self.session(sid)
        message = next((m for m in state["messages"] if m.get("id") == key), None)
        if message is None:
            raise ValueError("run not found")
        folder = self.folder(sid)
        file = folder / "runs" / key / "events.jsonl"
        if message.get("project_id"):
            return {"events": [], "offset": 0, "project_id": message["project_id"],
                    "status": message["status"]}
        records, offset, more = [], max(0, after), False
        if file.is_file() and not file.is_symlink():
            with file.open("rb") as stream:
                size = os.fstat(stream.fileno()).st_size
                if offset > size:
                    offset = 0
                stream.seek(offset)
                chunk = stream.read(1_000_000)
                if b"\n" not in chunk and chunk:
                    chunk += stream.readline(8_000_000)
                    if len(chunk) >= 9_000_000 and not chunk.endswith(b"\n"):
                        raise ValueError("event exceeds the display limit; download the raw log")
                whole = chunk.rfind(b"\n") + 1
                for line in chunk[:whole].splitlines():
                    with contextlib.suppress(ValueError):
                        record = json.loads(line)
                        if isinstance(record, dict):
                            records.append(record)
                offset += whole
                more = whole > 0 and offset < size
        return {"events": records, "offset": offset, "status": message["status"], "more": more}

    def console(self, sid: str, key: str) -> str:
        state = self.session(sid)
        if not any(m.get("id") == key for m in state["messages"]):
            raise ValueError("run not found")
        file = self.folder(sid) / (key + ".log")
        if not file.is_file() or file.is_symlink():
            return ""
        with file.open("rb") as stream:
            stream.seek(max(0, file.stat().st_size - 100_000))
            return stream.read(100_000).decode("utf-8", "replace")

    def thread_preview(self, sid: str, masked: bool) -> dict:
        from ..project import redact
        from .data import _asking, _beat

        state = self.session(sid)
        turns = state["messages"]
        last = next((m for m in reversed(turns) if m.get("role") == "user"), {})
        options = last.get("options") or {}
        checked = {m["id"] for m in turns if m.get("project_id") or m.get("shipping")}
        verified = next((m.get("time") for m in reversed(turns)
                         if m.get("run") in checked and m.get("status") == "completed"), None)
        question = self.question(state)
        pid = last.get("project_id")
        if not question and pid and state.get("status") in {"running", "detached"}:
            question = _asking(_beat(self.base / pid)) or {}
        count = None
        try:
            result = subprocess.run(["git", "--no-optional-locks", "status", "--porcelain",
                                     "--no-renames", "-z", "--untracked-files=all"],
                                    cwd=state["workspace"], timeout=4, capture_output=True)
            if not result.returncode:
                count = result.stdout.count(b"\0")
        except (OSError, subprocess.TimeoutExpired):
            pass
        return {"question": "" if masked else redact(question.get("text", ""))[:280],
                "pending": bool(question), "verified": verified, "changed": count,
                "model": options.get("model"), "provider": options.get("provider")}

    def changes(self, sid: str, selected=None) -> dict:
        from .changes import inspect

        return inspect(self.base, self.session(sid), selected)

    def event_file(self, sid: str, key: str) -> Path:
        state = self.session(sid)
        message = next((m for m in state["messages"] if m.get("id") == key), None)
        if message is None or message.get("project_id"):
            raise ValueError("choose a task run; project logs are in the milestone workshop")
        return self.folder(sid) / "runs" / key / "events.jsonl"

    def close(self) -> None:
        with self.lock:
            self.closed = True
            previews = list(self.previews.values())
        for preview in previews:
            preview.cancel.set()
        with self.lock:
            for sid in list(self.processes):
                state = self.session(sid)
                if state["status"] in {"pausing", "stopping"}:
                    continue
                if not self.control(state):
                    self.cancel(sid, preserve_queue=True)
                    continue
                with contextlib.suppress(ValueError):
                    self.pause(sid, {"run": state["current"]})
        for preview in previews:
            preview.worker.join(timeout=6)

    @staticmethod
    def skills() -> list[dict]:
        return [{"name": s.name, "description": s.description, "version": s.version,
                 "reference": s.reference} for s in CATALOG.values()]
