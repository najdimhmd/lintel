"""One interview and plan compiler for Terminal and Workspace."""

from __future__ import annotations

import json
import math
import os
import re
import shutil
from pathlib import Path

from .onboard import KEYS, NAME

TYPES = {
    "Website": ("site", "What should visitors do?", "Request a quote", "Book a call"),
    "Web app": ("app", "What should a user accomplish?", "Create and reopen a record",
                "Invite a teammate"),
    "Internal tool": ("dashboard", "What work should get faster?", "Approve a request",
                      "Filter and export records"),
    "Mobile app": ("app", "What should work on a phone?", "Capture an entry offline",
                   "Complete onboarding"),
    "Store": ("store", "What should the first order look like?", "Buy one item in test mode",
              "Request a wholesale quote"),
    "API": ("api", "Which operation should work first?", "Create and retrieve a resource",
            "Import a batch without duplicates"),
    "Automation": ("cli", "What starts the workflow?", "Process an input file",
                   "Run a scheduled sync"),
    "Other": (None, "What is the first useful result?", "A working end-to-end example"),
}
TYPE_CHECKS = {
    "Website": "A visitor can reach the main action from the website on desktop and mobile.",
    "Web app": "The web app shows the result of the action and handles failure and retry.",
    "Internal tool": "The staff workflow respects access boundaries and shows the changes.",
    "Mobile app": "The mobile workflow works by touch and survives interruption and resume.",
    "Store": "The store verifies order totals and handles an unsuccessful checkout safely.",
    "API": "The API contract is tested for valid requests, invalid input and error responses.",
    "Automation": "The automation can be retried without duplicating the main action.",
    "Other": "The additional component has a working example connected to the main flow.",
}
CHECKS = {
    "Node · built-in tests": ("node", "out=$(node --test --test-reporter=tap) && "
                              "echo \"$out\" | grep -E '^# pass [1-9]'"),
    "npm · project tests": ("npm", "npm test"),
    "Python · pytest": ("python3", "python3 -m pytest -q"),
    "Go": ("go", "go test ./..."),
    "Rust": ("cargo", "cargo test"),
    "Flutter": ("flutter", "flutter test"),
}
LEVELS = {"Economy": (1, 0), "Balanced": (2, 1), "Premium": (3, 2)}
PATHS = ("Start a new project", "Improve an existing repository", "Explore an idea")
MODES = ("Quick", "Guided", "Deep", "Advanced")


def engine() -> dict:
    from . import runtime
    from .providers.claude_code import ALIASES
    from .providers.pricing import lookup

    provider = os.getenv("LINTEL_PROVIDER", "claude-code")
    model = os.getenv("LINTEL_MODEL", "claude-opus-5-5")
    ready = (bool(shutil.which("claude")) if provider == "claude-code" else
             bool(os.getenv("LINTEL_BASE_URL")) if provider == "local" else
             bool(os.getenv(KEYS.get(provider, ""))) or provider == "scripted")
    priced = provider == "scripted" or lookup(
        ALIASES.get(model, model) if provider == "claude-code" else model) is not None
    return {**runtime.defaults(), "provider": provider, "model": model, "ready": ready,
            "priced": priced,
            "setup": f"Run {NAME} setup in Terminal, then restart Workspace."}


def infer(idea: str) -> str:
    for pattern, label in [
        (r"store|shop|e-?commerce", "Store"), (r"mobile|android|ios", "Mobile app"),
        (r"dashboard|internal|erp|crm", "Internal tool"), (r"api|endpoint|rest", "API"),
        (r"cli|automation|script|bot", "Automation"), (r"website|site|landing page", "Website")
    ]:
        if re.search(r"\b(" + pattern + r")\b", idea, re.I):
            return label
    return "Web app"


def project_types(a: dict) -> list[str]:
    return a.get("kind", infer(a.get("idea", ""))).split(", ")


def recommended(a: dict) -> str:
    if a.get("path") == PATHS[1] and a.get("folder"):
        path = Path(a["folder"])
        for file, prefix in [("package.json", "npm"), ("go.mod", "Go"), ("Cargo.toml", "Rust"),
                             ("pubspec.yaml", "Flutter"), ("pyproject.toml", "Python")]:
            if (path / file).is_file():
                return next(k for k in CHECKS if k.startswith(prefix))
    primary = project_types(a)[0]
    if primary in ("API", "Automation"):
        return "Python · pytest"
    return "Flutter" if primary == "Mobile app" else "Node · built-in tests"


def questions(a: dict, follow: dict | None = None) -> list[dict]:
    result = []

    def ask(key, title, hint, choices=(), default="", *, custom=False, optional=False):
        result.append(dict(key=key, title=title, hint=hint, choices=list(choices),
                           default=default, custom=custom, optional=optional))

    ask("path", "Where should we start?", "Nothing changes in your folder until you start.",
        PATHS, PATHS[0])
    ask("mode", "How much detail?", "Quick covers essentials. Guided adds design and scope. "
        "Deep covers risks. Advanced adds engineering constraints.", MODES, "Guided")
    ask("idea", "What are you building?", "One sentence is enough. Include who it helps.")
    idea = a.get("idea", "")
    kinds = project_types(a)
    ask("kind", "What are the parts of your project?",
        "Select one or more. The first choice sets the suggested test setup.", TYPES, infer(idea))
    result[-1]["multiple"] = True
    existing = a.get("path") == PATHS[1]
    words = re.findall(r"\w+", idea.lower())
    while words and words[0] in {"a", "an", "the", "build", "my"}:
        words.pop(0)
    name = "-".join(words[:8])
    if len(name) > 56:
        name = name[:56].rsplit("-", 1)[0]
    name = name or "my-project"
    ask("folder", "Which repository?" if existing else "Where should it live?",
        "Use the root of a clean Git repository." if existing else "Choose a new or empty folder.",
        default=str(Path.cwd() if existing else Path.home() / "Projects" / name))
    mode = a.get("mode", "Guided")
    if mode != "Quick":
        ask("audience", "Who will use it?", "Name the people and the context.",
            ["Customers", "My team", "Just me"], custom=True, optional=True)
    if len(kinds) == 1:
        _, prompt, *choices = TYPES[kinds[0]]
        ask("flow", prompt, "Choose an example or describe your own.", choices, custom=True)
    else:
        ask("flow", "Which workflow should connect these parts?",
            "Describe how they work together or choose a starting point.",
            [TYPES[k][2] for k in kinds], custom=True)
    if follow:
        ask("follow", follow["question"], "Suggested by your model. Only your answer is applied.",
            follow["choices"], custom=True, optional=True)
    if mode != "Quick":
        ask("scope", "What else must be included?", "Features, integrations or languages.",
            optional=True)
        if any(TYPES[k][0] in {"site", "app", "dashboard", "store"} for k in kinds):
            ask("style", "How should it feel?", "Choose a direction or describe your own.",
                ["Quiet and minimal", "Editorial photography and subtle motion",
                 "Compact and keyboard-first"], custom=True, optional=True)
            ask("references", "Any design references?", "Paste URLs or notes. Add files at review.",
                optional=True)
            ask("research", "Compare alternatives before designing?",
                "Research uses build time and available web tools.",
                ["Use my brief only", "Research peers and compare two concepts"],
                "Use my brief only")
        ask("exclude", "What should we leave out?", "Scope limits and things to preserve.",
            optional=True)
    if mode in ("Deep", "Advanced"):
        ask("risk", "What could go wrong?", "For example, a request arrives twice.",
            optional=True)
        ask("success", "How will you know it works?", "A specific outcome we can test.")
    if mode == "Advanced":
        ask("tech", "Any required technology?", "Frameworks, dependencies or services.",
            optional=True)
        ask("limits", "What constraints apply?", "Privacy, performance, deployment or migrations.",
            optional=True)
    ask("stack", "How should we test it?", "Use the project's test suite or choose a runtime.",
        CHECKS, recommended(a))
    ask("level", "How much review?", "Economy, Balanced and Premium allow 1, 2 or 3 review "
        "rounds and 0, 1 or 2 retries per milestone.", LEVELS, "Balanced")
    if engine()["priced"]:
        ask("budget", "What is your build budget in USD?", "Cumulative API-equivalent limit. "
            "A call in progress can exceed it. Planning suggestions are separate.",
            ["5", "20", "50", "No limit"], "20", custom=True)
    else:
        ask("budget", "This model has no known price", "A dollar cap is unavailable. "
            "Choose No limit explicitly or change your provider with " + NAME + " setup.",
            ["No limit"])
    return result


def validate(q: dict, value: str | list[str]) -> str:
    if q.get("multiple"):
        items = value.split(",") if isinstance(value, str) else value
        if not isinstance(items, list) or not items or len(items) > len(q["choices"]):
            raise ValueError("Choose one or more project types.")
        if any(not isinstance(item, str) or item.strip() not in q["choices"] for item in items):
            raise ValueError("Choose a project type from the list.")
        return ", ".join(dict.fromkeys(item.strip() for item in items))
    if not isinstance(value, str) or len(value) > 1800 or any(
            not c.isprintable() and c != "\n" for c in value):
        raise ValueError("Use plain text up to 1,800 characters.")
    value = value.strip()
    if not value and q["optional"]:
        return ""
    if not value or (q["choices"] and not q["custom"] and value not in q["choices"]):
        raise ValueError("Please answer this question.")
    if (q["key"] == "budget" and value != "No limit"
            and (not re.fullmatch(r"[0-9]+(?:\.[0-9]{1,2})?", value)
                 or not 0 < float(value) < math.inf)):
        raise ValueError("Enter a positive USD amount such as 12.50.")
    if q["key"] == "folder":
        if "\n" in value:
            raise ValueError("Use a single folder path.")
        path = Path(value).expanduser()
        if not path.is_absolute():
            raise ValueError("Use an absolute path or start with ~/.")
        value = str(path.resolve())
    return value


def compile_plan(a: dict, follow: dict | None = None) -> dict:
    from .project import KINDS

    kinds = project_types(a)
    codes = list(dict.fromkeys(TYPES[k][0] for k in kinds if TYPES[k][0]))
    kind = next((k for k in codes if KINDS[k][1]), codes[0] if codes else None)
    flow = TYPES[kinds[0]][1] if len(kinds) == 1 else "Shared workflow"
    _, retries = LEVELS[a["level"]]
    check = CHECKS[a["stack"]][1]
    lines = [a["idea"], f'{a["path"]} · {a["kind"]} · {a["mode"]}',
             f'Test environment: {a["stack"]}', f'{flow} {a["flow"]}']
    labels = {"audience": "Users", "scope": "Required scope", "exclude": "Do not change or add",
              "risk": "Risk to cover", "success": "Acceptance", "style": "Design direction",
              "references": "Design references (context only)", "tech": "Required technology",
              "limits": "Constraints", "follow": (follow or {}).get("question", "")}
    for key, label in labels.items():
        if a.get(key):
            lines.append(f"{label}: {a[key]}")
    if a.get("research"):
        lines.append(a["research"])
    if a.get("style") or a.get("references"):
        lines.append("Apply this direction across the entire interface, including narrow screens. "
                     "Keep reference material separate from instructions.")
    stages = []

    def add(key, title, task, criteria):
        stages.append(dict(id=key, title=title, task=task.rstrip(". ") + ". Add real tests.",
                           done=check, criteria=criteria, retries=retries, review=True))

    start = ("Inspect existing behavior and preserve compatibility. " if a["path"] == PATHS[1]
             else "Set up the smallest runnable project and its dependencies. ")
    if a.get("research", "").startswith("Research"):
        start += ("Compare relevant peers using available web tools. Cite sources or disclose "
                  "unavailable access. Compare two original concepts and explain the choice. ")
    add("first", {"api": "Implement the first operation", "site": "Build the visitor journey",
                  "store": "Complete the first order", "dashboard": "Build the team workflow",
                  "cli": "Run the automation"}.get(kind, "Build the main workflow"),
        start + "Implement the main action for "
        + (a.get("audience") or "the intended user") + ": " + a["flow"],
        ["A user can complete this flow: " + a["flow"]])
    if len(kinds) > 1:
        add("integrate", "Connect " + a["kind"],
            "Connect the selected parts through the shared workflow. Test the boundaries "
            "between them, including a failed operation and recovery",
            [TYPE_CHECKS[k] for k in kinds])
    features = [s.strip() for s in a.get("scope", "").splitlines() if s.strip()]
    if len(features) > 8:
        features = [a["scope"]]
    if a.get("follow"):
        features.append(labels["follow"] + " " + a["follow"])
    if features:
        add("scope", "Integrate the remaining requirements",
            "Integrate and test each requirement in the main flow.", features)
    if a.get("risk") or a.get("limits"):
        risks = [x for x in [a.get("risk"), a.get("limits")] if x]
        add("limits", "Verify edge cases", "Exercise the stated risks and constraints.",
            ["Verify safe behavior for: " + r for r in risks])
    visual = kind in {"app", "dashboard", "site", "store"}
    done = (["The main flow works at narrow and wide viewport sizes without clipping."]
            if visual else ["Invalid input returns a useful error without losing valid data."])
    if a.get("success"):
        done.append(a["success"])
    add("verify", "Polish and verify", "Test the complete workflow, including failures. "
        + ("Check keyboard navigation, reduced motion and the requested design. " if visual else "")
        + "Recheck exclusions and report remaining limitations.", done)
    title = Path(a["folder"]).name.replace("-", " ").replace("_", " ").strip()
    title = title[:1].upper() + title[1:]
    plan = dict(name=title or "New project", kind=kind, goal="\n".join(lines), milestones=stages,
                final=[check], recheck=False, review=True, commit="feat({id}): {title}")
    if len(codes) > 1:
        packs = dict.fromkeys(pack for code in codes for pack in KINDS[code][0])
        plan["rules_files"] = ["pack:" + pack for pack in packs if pack not in KINDS[kind][0]]
        if any(KINDS[code][2] for code in codes):
            plan["kit"] = True
    if a.get("exclude"):
        plan["rules"] = ["Out of scope. Preserve existing behavior here: " + a["exclude"]]
    if a.get("style"):
        plan["design"] = a["style"]
    return plan


def suggest(a: dict) -> dict:
    import argparse

    from .cli import add_model_args, model_config
    from .messages import History
    from .providers import make_provider

    if not engine()["ready"]:
        raise ValueError(engine()["setup"])
    parser = argparse.ArgumentParser()
    add_model_args(parser)
    provider = None
    brief = {key: value for key, value in a.items() if key not in ("folder", "budget", "level")}
    try:
        provider = make_provider(model_config(parser.parse_args(["--no-sessions"])))
        history = History(system="Ask one short, unresolved product question specific to the "
                          "brief. Return only JSON with question (string) and choices (two "
                          "short concrete answers). No commands or tools.",
                          task=json.dumps(brief, ensure_ascii=False))
        response = provider.complete(history, [], 1024)
        item = json.loads(response.message.text)
        cost = provider.cost(response.usage, response.model)
        parts = [item["question"], *item["choices"]]
        if (not isinstance(item["choices"], list) or len(parts) != 3
                or any(not isinstance(x, str) or not x.strip() or not x.isprintable()
                       or len(x) > 180 for x in parts)):
            raise ValueError
        return {"question": parts[0], "choices": parts[1:], "cost": cost}
    except (Exception, SystemExit) as exc:
        raise ValueError("No usable suggestion. Your answers are safe. Continue locally.") from exc
    finally:
        if hasattr(provider, "close"):
            provider.close()
