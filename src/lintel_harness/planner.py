"""Local saved interviews and the explicit transition from review to a build."""

from __future__ import annotations

import base64
import fcntl
import json
import os
import shutil
import time
import uuid
from pathlib import Path

from . import guided, revisions
from .media import MAX_ATTACHMENT, MAX_ATTACHMENTS, TEXT_SUFFIXES, image_type
from .project import ProjectError, git, load_plan, preflight
from .watch.studio import ACTIVE, KEY, Studio, read_json, write_json


def check_existing(path: Path) -> None:
    if not path.is_dir() or not (path / ".git").exists():
        raise ValueError("Choose the root of an existing Git repository.")
    status = git(path, "status", "--porcelain", "--untracked-files=normal",
                 env={"GIT_OPTIONAL_LOCKS": "0"})
    if status.stdout.strip():
        raise ValueError("Uncommitted work found. Choose a clean copy or commit or stash "
                         "your changes before starting.")


def prepare(path: Path, existing: bool, branch: str) -> None:
    if path.resolve() != path:
        raise ValueError("The folder changed since review. Choose it again.")
    if not existing:
        if path.exists() and (not path.is_dir() or any(path.iterdir())):
            raise ValueError("Choose an empty folder or switch to improving an existing repo.")
        parent = next(p for p in (path, *path.parents) if p.exists())
        if git(parent, "rev-parse", "--git-dir", check=False).returncode == 0:
            raise ValueError("Choose a folder outside the current repository.")
        for key in ("user.email", "user.name"):
            if not git(parent, "config", key, check=False).stdout.strip():
                raise ValueError(f"Set git config --global {key} before starting.")
        path.mkdir(parents=True, exist_ok=True)
        git(path, "init", "-b", branch)
        git(path, "commit", "--allow-empty", "--no-gpg-sign", "-m", "chore: start project")
    else:
        check_existing(path)
        preflight(path, allow_main=True, dirty_ok=False)
        git(path, "switch", "-c", branch)


def files(items: list) -> list[dict]:
    if not isinstance(items, list) or len(items) > MAX_ATTACHMENTS:
        raise ValueError("Choose up to four files.")
    size = 0
    result = []
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("data"), str):
            raise ValueError("Invalid reference file.")
        name = Path(str(item.get("name", ""))).name
        raw = base64.b64decode(item["data"], validate=True)
        if not name or len(name) > 200 or not name.isprintable() or len(raw) > MAX_ATTACHMENT:
            raise ValueError("Choose a file under 4 MB with a short name.")
        if not image_type(raw):
            if Path(name).suffix.lower() not in TEXT_SUFFIXES:
                raise ValueError("Use PNG, JPEG, GIF, WebP or UTF-8 text.")
            size += len(raw.decode("utf-8"))
            if size > 16_000:
                raise ValueError("Keep text references under 16,000 characters combined.")
        result.append({"name": name, "data": item["data"]})
    return result


class Planner:
    def __init__(self, studio: Studio):
        self.studio = studio
        self.root = studio.base.parent / (studio.base.name + "-plans")

    def check_resume(self, state: dict, plan: Path) -> float | None:
        key = plan.parent.name
        if (not KEY.fullmatch(key) or plan != self.root.resolve() / key / "plan.json"
                or plan.resolve() != plan):
            raise ValueError("Reopen the saved plan before resuming.")
        draft = read_json(plan.parent / "draft.json")
        if (draft.get("session") != state["id"] or draft.get("id") != key
                or draft.get("answers", {}).get("folder") != state["workspace"]):
            raise ValueError("This plan no longer matches the conversation.")
        ws = Path(state["workspace"])
        view = self.view(draft)
        if ws.resolve() != ws or read_json(plan) != view.get("plan"):
            raise ValueError("Plan or folder changed. Check it before retrying.")
        if git(ws, "branch", "--show-current").stdout.strip() != view["branch"]:
            raise ValueError("Switch back to " + view["branch"] + " before continuing.")
        limit = draft["answers"]["budget"]
        return None if limit == "No limit" else float(limit)

    def listing(self) -> list[dict]:
        rows = []
        for path in self.root.glob("*/draft.json"):
            if path.parent.is_symlink() or not KEY.fullmatch(path.parent.name):
                continue
            d = read_json(path)
            if d.get("id") != path.parent.name or not d.get("answers"):
                continue
            a = d["answers"]
            rows.append({"id": d["id"], "name": a.get("idea", "Untitled draft")[:90],
                         "updated": d["updated"], "session": d.get("session", ""),
                         "folder": a.get("folder", "")})
        return sorted(rows, key=lambda row: row["updated"], reverse=True)

    def request(self, body: dict) -> dict:
        action = body.get("action")
        if action == "runtime":
            from .runtime import probe

            return probe()
        if action == "list":
            return {"drafts": self.listing(), "engine": guided.engine()}
        key = uuid.uuid4().hex if action == "new" else body.get("id")
        if not isinstance(key, str) or not KEY.fullmatch(key):
            raise ValueError("Choose a saved project.")
        folder = self.root / key
        if action == "new":
            folder.mkdir(mode=0o700, parents=True)
        if folder.is_symlink() or not folder.is_dir():
            raise ValueError("Draft not found.")
        with (folder / "lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            path = folder / "draft.json"
            d = ({"id": key, "answers": {}, "rev": 0, "files": []} if action == "new"
                 else read_json(path))
            if not d:
                raise ValueError("Draft not found.")
            if action == "get":
                return self.view(d)
            if action != "new" and body.get("rev") != d["rev"]:
                raise ValueError("This plan changed. Reopen it to see the latest answers.")
            if d.get("session") and action not in {"start", "budget"}:
                raise ValueError("A started plan is read-only. Continue its build instead.")
            try:
                if action == "start":
                    self.start(folder, d, body)
                elif action == "budget" and d.get("session"):
                    state = self.studio.session(d["session"])
                    if state["status"] in ACTIVE | {"detached", "completed"} or state["queue"]:
                        raise ValueError("Only stopped builds can change their remaining budget.")
                    self.answer(d, {"key": "budget", "value": body.get("value")})
                elif action == "revise":
                    if self.view(d)["next"]:
                        raise ValueError("Complete the interview first.")
                    revisions.revise(d, body, guided.compile_plan(d["answers"], d.get("follow")))
                elif action == "execution":
                    from . import runtime

                    d["execution"] = runtime.execution(body.get("value", ""))
                elif action == "defaults":
                    a = d["answers"]
                    if not a.get("flow") or d.get("follow"):
                        raise ValueError("Choose your first workflow before using defaults.")
                    for q in guided.questions(a):
                        if q["key"] not in a and (q["optional"] or q["default"]):
                            self.answer(d, {"key": q["key"], "value": q["default"]})
                elif action == "files":
                    attached = files(body.get("files"))
                    write_json(folder / "references.json", {"files": attached})
                    d["files"] = [item["name"] for item in attached]
                elif action == "suggest":
                    if not d["answers"].get("flow") or d.get("follow"):
                        raise ValueError("Answer the main flow first. One suggestion per brief.")
                    d["follow"] = guided.suggest(d["answers"])
                    cost = d["follow"]["cost"]
                    d["planning_cost"] = d.get("planning_cost", 0) + (cost or 0)
                    d["unpriced"] = d.get("unpriced", False) or cost is None
                elif action == "answer":
                    self.answer(d, body)
                elif action != "new":
                    raise ValueError("Unknown project action.")
            except ProjectError as exc:
                raise ValueError(str(exc)) from exc
            if action in {"answer", "defaults", "suggest"} and d.get("stages"):
                d["regenerate"] = True
                d.pop("approved", None)
            if d.get("regenerate") and all(q["key"] in d["answers"] for q in
                                           guided.questions(d["answers"], d.get("follow"))):
                d["previous_stages"] = d["stages"]
                revisions.regenerate(d, guided.compile_plan(d["answers"], d.get("follow")))
                d.pop("regenerate")
            d.update(rev=d["rev"] + 1, updated=time.time())
            if d.get("stages"):
                self.view(d)
            write_json(path, d)
            return self.view(d)

    @staticmethod
    def answer(d: dict, body: dict) -> None:
        a = d["answers"]
        key = body.get("key")
        fields = guided.questions(a, d.get("follow"))
        q = next((q for q in fields if q["key"] == key), None)
        if not q:
            raise ValueError("Choose a question in this interview.")
        value = guided.validate(q, body.get("value"))
        if key in a and a[key] == value:
            return
        old = dict(a)
        a[key] = value
        d.setdefault("removed", {}).pop(key, None)
        if d.get("follow") and key not in ("budget", "level", "folder", "follow"):
            d.pop("follow")
            a.pop("follow", None)
        visible = {q["key"] for q in guided.questions(a, d.get("follow"))}
        for field in list(a):
            if field not in visible:
                a.pop(field)
        if key == "path":
            a.pop("folder", None)
        changed_type = key == "kind" and guided.project_types(old)[0] != guided.project_types(a)[0]
        removed = set(guided.project_types(old)) - set(guided.project_types(a))
        if changed_type or any(a.get("flow") in guided.TYPES[k][2:] for k in removed):
            a.pop("flow", None)
        if key in ("path", "folder") or changed_type:
            a.pop("stack", None)
        for q in fields:
            field = q["key"]
            if field not in a and old.get(field):
                d["removed"][field] = q["title"] + " " + old[field]

    def view(self, d: dict) -> dict:
        a = d["answers"]
        fields = guided.questions(a, d.get("follow"))
        missing = next((f["key"] for f in fields if f["key"] not in a), None)
        info = guided.engine()
        result = {**d, "questions": fields, "next": missing, "engine": info,
                  "branch": "feat/project-" + d["id"][:10]}
        if "planning_cost" in d:
            result["planning"] = ("Planning suggestions · "
                                  + ("unpriced" if d.get("unpriced") else
                                     f"${d['planning_cost']:.4f} API equivalent"))
        if d.get("session"):
            state = self.studio.session(d["session"])
            result["status"] = state["status"]
            result["can_resume"] = (state["status"] not in ACTIVE | {"detached", "completed"}
                                    and not state["queue"])
        if not missing:
            if not d.get("session") and a["path"] == guided.PATHS[1]:
                try:
                    check_existing(Path(a["folder"]))
                except (OSError, ProjectError, ValueError) as exc:
                    result["folder_issue"] = str(exc)
            result.update(revisions.present(d, guided.compile_plan(a, d.get("follow"))))
            rounds, retries = guided.LEVELS[a["level"]]
            review = "1 review" if rounds == 1 else f"{rounds} reviews"
            retry = "1 retry" if retries == 1 else f"{retries} retries"
            result["policy"] = (f"{a['level']} · up to {review} · {retry} · "
                                + ("No spending limit" if a["budget"] == "No limit" else
                                   "$" + a["budget"] + " cumulative build limit"))
        return result

    def start(self, folder: Path, d: dict, body: dict) -> None:
        view = self.view(d)
        a, engine = d["answers"], view["engine"]
        if view["next"] or a["path"] == guided.PATHS[2]:
            raise ValueError("Complete a new or existing project plan before starting.")
        if body.get("allow_build") is not True:
            raise ValueError("Confirm permission to edit files and run local commands.")
        if not engine["ready"] or body.get("engine") != engine:
            raise ValueError("Check the provider and reopen this plan. " + engine["setup"])
        if not engine["priced"] and a["budget"] != "No limit":
            raise ValueError("This model cannot enforce the budget. Check your provider or limit.")
        from . import runtime

        target = runtime.execution(body.get("execution", d.get("execution")))
        runtime.require(target)
        if target == "local" and not shutil.which(guided.CHECKS[a["stack"]][0]):
            raise ValueError("Install the selected test runtime or change your test choice.")
        ws = Path(a["folder"])
        plan_path = folder.resolve() / "plan.json"
        if (plan_path.is_relative_to(ws) or ws.is_relative_to(self.root.resolve())
                or ws.is_relative_to(self.studio.base.resolve())
                or ws.is_relative_to(self.studio.root.resolve())):
            raise ValueError("Choose a workspace separate from plan storage.")
        studio = self.studio
        options = studio.options(dict(mode="project", plan=str(plan_path), execution=target,
                                      approval=runtime.approval(target),
                                      provider=engine["provider"], model=engine["model"],
                                      base_url=os.getenv("LINTEL_BASE_URL", "")
                                      if engine["provider"] == "local" else "",
                                      review_rounds=guided.LEVELS[a["level"]][0],
                                      budget=None if a["budget"] == "No limit"
                                      else float(a["budget"])))
        if target == "docker":
            binary = guided.CHECKS[a["stack"]][0]
            options["image"] = runtime.IMAGES.get(binary, runtime.IMAGE)
        with studio.lock:
            sid = d.get("session")
            attachments = []
            if sid:
                state = studio.session(sid)
                if state["status"] in ACTIVE | {"detached", "completed"} or state["queue"]:
                    raise ValueError("Open the existing session to see its progress.")
                if read_json(plan_path) != view["plan"] or str(ws.resolve()) != str(ws):
                    raise ValueError("Plan or folder changed. Check it before retrying.")
                if git(ws, "branch", "--show-current").stdout.strip() != view["branch"]:
                    raise ValueError("Switch back to " + view["branch"] + " before continuing.")
            else:
                studio.available({"id": "", "workspace": str(ws)})
                if d["files"]:
                    refs = json.loads((folder / "references.json").read_text())
                    attachments = files(refs["files"])
                write_json(plan_path, view["plan"])
                load_plan(plan_path)
                prepare(ws, a["path"] == guided.PATHS[1], view["branch"])
                sid = studio.create({"workspace": str(ws), "title": view["plan"]["name"]})["id"]
            studio.submit(sid, {"request_id": uuid.uuid4().hex, "prompt": a["idea"],
                                "attachments": attachments, "options": options}, guided=plan_path)
            d["session"], d["execution"] = sid, target
