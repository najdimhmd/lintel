from __future__ import annotations

import argparse
import base64
import os
import select
import shutil
import uuid
import sys
import threading
import time
import webbrowser
from pathlib import Path

from . import guided, onboard
from .onboard import NAME, Choice, Quit
from .planner import Planner
from .watch import data, server
from .watch.studio import Studio


def pick(t, title, values, default=""):
    options = list(values)
    choices = [Choice(k, values[k] if isinstance(values, dict) else k) for k in options]
    return options[t.pick(title, choices, options.index(default) if default in options else 0)]


def ask(t, q, old):
    default = old if old is not None else q["default"]
    if q.get("multiple"):
        selected = default.split(", ") if default else []
        t.say("  " + q["hint"])
        while True:
            choices = {c: ("✓ " if c in selected else "  ") + c for c in q["choices"]}
            if selected:
                choices[":next"] = f"Continue · {len(selected)} selected · First: {selected[0]}"
            choices.update({":back": "Back", ":save": "Save and exit"})
            answer = pick(t, q["title"], choices, ":next")
            if answer == ":next":
                return ", ".join(selected)
            if answer in (":back", ":save"):
                return answer
            if answer in selected:
                selected.remove(answer)
            else:
                selected.append(answer)
    if q["choices"]:
        choices = {c: c for c in q["choices"]}
        if q["custom"]:
            if old and old not in choices:
                choices[old] = "Keep current answer"
            choices[":type"] = "Write my own"
        if q["optional"]:
            choices[":skip"] = "Skip for now"
        if q["key"] in ("stack", "research", "level") and old is None:
            choices[":defaults"] = "Use recommended settings and review"
        choices.update({":back": "Back", ":save": "Save and exit"})
        t.say("  " + q["hint"])
        if old and old not in q["choices"]:
            t.say("  Current · " + old)
        if q["key"] == "budget" and not default:
            choices = {":save": "Save and exit", **choices}
        recommended = default or (":skip" if q["optional"] else ":type")
        answer = pick(t, q["title"], choices, recommended)
        if answer != ":type":
            return answer
    else:
        t.say("  " + q["hint"])
    if default:
        t.say(f"  Enter to keep · {default}")
    return t.ask(q["title"]) or default


def change(planner, draft, action, **values):
    return planner.request(dict(action=action, id=draft["id"], rev=draft["rev"], **values))


def review(t, d):
    a, e = d["answers"], d["engine"]
    t.say("\n  " + d["plan"]["name"] + " · " + a["folder"])
    t.say("  " + d["branch"] + " · " + e["provider"] + " / " + e["model"])
    t.say("  " + d["policy"])
    if d.get("folder_issue"):
        t.say("  " + d["folder_issue"])
    if d.get("planning"):
        t.say("  " + d["planning"])
    t.say("\n" + d["plan"]["goal"])
    if d.get("removed"):
        t.say("\n  No longer in scope after edits")
        for text in d["removed"].values():
            t.say("    • " + text)
    if d.get("status"):
        t.say("  Build · " + d["status"])
    if d["files"]:
        t.say("  References · " + ", ".join(d["files"]))
    for stage in d["plan"]["milestones"]:
        t.say("\n  " + stage["title"])
        t.say("    " + stage["task"])
        for criterion in stage["criteria"]:
            t.say("    • " + criterion)
    t.say("\n  Check after each milestone and at completion · " + d["plan"]["final"][0])
    t.say("  Starts on a dedicated branch. New projects get an empty first commit.")
    t.say("  Cost and duration are unknown. A call can exceed the budget.")
    t.say("  Commands run in " + d.get("execution", e["execution"]) +
          ". Builds edit project files and commit on this branch.")
    if not e["ready"]:
        t.say(f"  Choose Set up a provider or run {NAME} setup. Your draft is saved.")


def interview(t, planner, d):
    t.say("  Saved locally after each answer · :back · :skip · :save")
    field = None
    while True:
        try:
            step = field or d["next"]
            if step:
                questions = d["questions"]
                index = next(i for i, q in enumerate(questions) if q["key"] == step)
                q = questions[index]
                t.say(f"\n  {index + 1} of {len(questions)}")
                value = ask(t, q, d["answers"].get(step))
                if value == ":defaults":
                    d = change(planner, d, "defaults")
                    field = None
                    continue
                if value == ":back":
                    field = None if not d["next"] else questions[max(index - 1, 0)]["key"]
                    continue
                if value == ":save":
                    return
                if value == ":skip" and not q["optional"]:
                    t.say("  This one needs an answer.")
                    continue
                op = "budget" if d.get("session") else "answer"
                d = change(planner, d, op, key=step, value="" if value == ":skip" else value)
                t.done(q["title"], d["answers"][step] or "Skipped")
                field = None
                continue
            review(t, d)
            actions = {"save": "Save and exit"}
            if d.get("status") == "completed":
                actions["feedback"] = "View result and request changes"
            if not d.get("session"):
                actions["edit"] = "Change an answer"
                actions["files"] = "Replace reference files"
                if not d.get("follow") and d["engine"]["ready"]:
                    actions["suggest"] = "Ask my model one question about this brief (may cost)"
            if d.get("can_resume"):
                actions["budget"] = "Change cumulative budget"
            if (d["answers"]["path"] != guided.PATHS[2] and d["engine"]["ready"]
                    and d.get("can_resume", True)):
                actions["start"] = "Continue build" if d.get("session") else "Approve and build"
            elif not d["engine"]["ready"]:
                actions["setup"] = "Set up a provider"
            action = pick(t, "What next?", actions)
            if action == "save":
                return
            if action == "feedback":
                return d["session"]
            if action == "budget":
                field = "budget"
            elif action == "edit":
                t.say("  Changing direction clears questions that no longer apply.")
                field = pick(t, "Edit", {q["key"]: q["title"] for q in d["questions"]})
            elif action == "setup":
                from . import cli

                code, _ = onboard.run(cli.ENV_FILE, from_file=cli.FROM_FILE)
                if not code:
                    cli.FROM_FILE[:] = cli.load_env_file(cli.ENV_FILE)
                    d = planner.request(dict(action="get", id=d["id"]))
            elif action == "start":
                from . import runtime

                target = pick(t, "Run this build in", {
                    "docker": "Docker · isolated tools, shared project folder",
                    "local": "Local · directly on this computer"},
                    d.get("execution", d["engine"]["execution"]))
                if not d.get("session") and target != d.get("execution", d["engine"]["execution"]):
                    d = change(planner, d, "execution", value=target)
                if target == "docker":
                    target = runtime.ready_choice(t, pick)
                    if target == "save":
                        return
                    if target == "retry":
                        continue
                t.say("  " + target.title() + " · " + runtime.approval(target) + " approval")
                return change(planner, d, "start", engine=d["engine"], execution=target,
                              allow_build=True)["session"]
            elif action == "suggest":
                t.say("  Asking about your answers. Files and folder stay local.")
                d = change(planner, d, action)
            elif action == "files":
                items = []
                for _ in range(4):
                    name = t.ask("File path", "Enter to finish, no files clears this list")
                    if not name:
                        break
                    path = Path(name).expanduser()
                    if not path.is_file() or path.stat().st_size > 4_000_000:
                        raise ValueError("Choose a file under 4 MB.")
                    items.append(dict(name=path.name,
                                      data=base64.b64encode(path.read_bytes()).decode()))
                d = change(planner, d, action, files=items)
        except (ValueError, OSError) as exc:
            t.say(f"  {exc}")
            if "Reopen" in str(exc):
                return


def watch(studio, sid, auto):
    srv = server.serve(studio.base, port=0, studio=studio)
    url = f"http://127.0.0.1:{srv.server_port}/workspace?session={sid}"
    print(f"Live workspace · {url}\nCtrl-C stops the build.", flush=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        if auto:
            webbrowser.open(url)
        previous = shown = None
        while True:
            state = studio.session(sid)
            current = state["status"]
            if current == "running":
                pid = next((m.get("project_id") for m in state["messages"]
                            if m["id"] == state.get("current")), None)
                if pid and data._asking(data._beat(studio.base / pid)):
                    current = "Approval needed · " + url
                else:
                    current = studio.runtime_status(state) or current
            if current != previous:
                previous = current
                print(previous, flush=True)
            if sid not in studio.workers:
                last = state["messages"][-1]
                info = last.get("delivery")
                if last["id"] != shown:
                    shown = last["id"]
                    print(state.get("error") or last["text"])
                    if info:
                        print(info["title"] + "\n" + info["command"])
                if previous != "completed" or not info or not sys.stdin.isatty():
                    return 0 if previous == "completed" else 1
                print(f"Request changes ({info['budget']}) or press Enter to finish.", flush=True)
                while not select.select([sys.stdin], [], [], 0.5)[0]:
                    if studio.session(sid).get("current") != last["run"]:
                        break
                else:
                    text = sys.stdin.readline().strip()
                    if not text:
                        return 0
                    try:
                        studio.feedback(sid, dict(request_id=uuid.uuid4().hex,
                                                  prompt=text, run=last["run"]))
                    except ValueError as error:
                        print(error, flush=True)
            time.sleep(0.5)
    finally:
        srv.shutdown()
        srv.server_close()


def command(args):
    t = onboard.terminal(sys.stdin, sys.stdout, os.environ)
    studio = Studio(data.root())
    planner = Planner(studio)
    try:
        cmd = args.cmd or pick(t, "Welcome back", {
            "plan": "Plan a project", "continue": "Continue a build",
            "projects": "Your projects", "open": "Open Workspace", "doctor": "Check setup"})
        if cmd == "open":
            from .cli import cmd_watch

            return cmd_watch(argparse.Namespace(root=None, demo=False, host="127.0.0.1", port=0,
                                                dev=False, allow_host=[], workspace_view=True,
                                                open=True))
        if cmd == "doctor":
            from . import runtime

            info = guided.engine()
            t.say(f"  {info['execution']} · {info['approval']} approval")
            ready = True
            if info["execution"] == "docker":
                status = runtime.probe()
                ready = status["status"] == "ready"
                t.say("  " + status["message"] + " " + status.get("url", ""))
            for binary in ("git", "node", "python3"):
                t.say(f"  {binary} · {shutil.which(binary) or 'not found'}")
            t.say(f"  {info['provider']} / {info['model']} · "
                  + ("configured (connection untested)" if info["ready"] else info["setup"]))
            return 0 if ready and info["ready"] and shutil.which("git") else 1
        rows = planner.listing()
        if cmd in ("projects", "status"):
            builds = data.projects(studio.base)
            listed = set()
            for project in builds:
                row = next((r for r in rows if r["session"]
                            and project["id"].startswith("workspace-" + r["session"] + "-")), None)
                prefix = ""
                if row:
                    listed.add(row["id"])
                    prefix = row["id"][:8] + " · "
                t.say(f"  {prefix}{project['name']} · {project['status']} · "
                      f"{project['passed']}/{project['milestones']} · "
                      f"${project['spent'] + project['going']:.2f}"
                      + ("+" if project['cost_unknown'] else ""))
            for row in rows:
                if row["id"] in listed:
                    continue
                t.say(f"  {row['id'][:8]} · {row['name']} · "
                      + ("started" if row["session"] else "draft"))
            if not rows and not builds:
                t.say(f"  No projects yet. Try {NAME} plan.")
            return 0
        prefix = getattr(args, "id", None)
        choices = {"new": "Start a new plan"} if cmd == "plan" else {}
        for row in rows:
            if cmd == "continue" and not row["session"]:
                continue
            if cmd == "build" and row["session"]:
                continue
            choices[row["id"]] = ("Continue · " if row["session"] else "Draft · ") + (
                row["name"].replace("\n", " ")[:38] + " · " + row["id"][:8])
        if prefix:
            matches = [k for k in choices if k != "new" and k.startswith(prefix)]
            if len(matches) != 1:
                raise ValueError(f"Choose a unique ID from {NAME} projects.")
            key = matches[0]
        elif not choices:
            t.say(f"No matching guided projects. Start with {NAME} plan.")
            return 0
        else:
            key = next(iter(choices)) if len(choices) == 1 else pick(t, "Projects", choices)
        d = planner.request(dict(action="new" if key == "new" else "get", id=key))
        t.say(f"  Project {d['id'][:8]} · {NAME} plan {d['id'][:8]} to return")
        sid = interview(t, planner, d)
        if sid:
            return watch(studio, sid, not getattr(args, "no_open", False))
        return 0
    except (Quit, EOFError, KeyboardInterrupt):
        t.say("  Stopped. Submitted answers stay on this device.")
        return 0
    except (OSError, ValueError) as exc:
        t.say(f"  {exc}")
        return 1
    finally:
        studio.close()
