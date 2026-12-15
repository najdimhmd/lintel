"""Prepare isolated task checkouts before any builders run."""

import hashlib
import json
import re
import shutil
import tarfile
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .parallel import _home
from .proc import run_bounded
from .project import ProjectError, _git_dirs, _git_fingerprint, _head, git, redact

LOCKS = {"package-lock.json", "pnpm-lock.yaml", "yarn.lock", "bun.lock", "uv.lock",
         "poetry.lock", "Cargo.lock", "go.sum", "requirements.txt", "Gemfile.lock"}


SETUP_INPUTS = {"package.json", "pyproject.toml", "setup.py", "setup.cfg", "Makefile",
                "Cargo.toml", "go.mod", "Gemfile", ".npmrc", ".python-version", ".nvmrc"}


def recipe(raw):
    if not isinstance(raw, dict):
        raise ValueError("Invalid setup recipe.")
    config = {}
    for key in ("install", "tools", "artifact"):
        value = raw.get(key, "")
        if not isinstance(value, str) or len(value) > 4000 or "\0" in value:
            raise ValueError("Invalid setup field: "+key)
        config[key] = value.strip()
    if config["artifact"] and not re.fullmatch(r"(?!\.git$)[\w.-]+", config["artifact"]):
        raise ValueError("Use a single ignored directory name for setup artifacts.")
    if config["artifact"] in (".", "..") or config["artifact"].lower() == ".git":
        raise ValueError("Invalid artifact directory.")
    for key, default, low, high in (("jobs", 1, 1, 8), ("retries", 0, 0, 3)):
        value = raw.get(key, default)
        if type(value) is not int or not low <= value <= high:
            raise ValueError(f"Setup {key} must be {low}–{high}.")
        config[key] = value
    config["submodules"] = raw.get("submodules") is True
    for line in config["tools"].splitlines():
        if not re.fullmatch(r"[a-zA-Z][\w.-]*(?:>=|==)\d+(?:\.\d+){0,3}", line):
            raise ValueError("Use one requirement per line, e.g. node>=20 or python3==3.12.")
    return config


def inspect_base(root, oid, copies):
    if not isinstance(oid, str) or not re.fullmatch("[a-f0-9]{40}(?:[a-f0-9]{24})?", oid):
        raise ValueError("Select a base commit.")
    output = git(root, "ls-tree", "-rlz", oid).stdout
    size, modules, locks, inputs = 0, [], [], []
    for entry in output.split("\0"):
        if not entry:
            continue
        meta, name = entry.split("\t", 1)
        mode, _, digest, length = meta.split()
        if mode == "160000":
            modules.append(name)
            inputs.append((name, digest))
        else:
            size += max(1, (int(length)+4095)//4096)*4096
            if Path(name).name in LOCKS:
                locks.append((name, digest))
            elif (Path(name).name in SETUP_INPUTS or name.endswith((".sh", ".bash"))
                  or name.startswith(("scripts/", "setup/")) or mode == "100755"):
                inputs.append((name, mode, digest))
    home = _home()
    while not home.exists():
        home = home.parent
    return dict(bytes=size*copies, copies=copies, free=shutil.disk_usage(home).free,
                modules=modules, lock=hashlib.sha256(json.dumps(locks+inputs).encode()).hexdigest()
                if locks else "")


def _run(tree, args, timeout):
    result = run_bounded(args, cwd=tree, timeout=timeout, reap=True)
    if result.timed_out or result.returncode:
        raise ValueError("Setup timed out" if result.timed_out else
                         "Setup failed: "+redact((result.stderr or result.stdout)[-500:]))
    return result.stdout + result.stderr


def _versions(tree, requirements):
    versions = []
    for line in requirements.splitlines():
        name, op, wanted = re.split("(>=|==)", line)
        match = re.search(r"\d+(?:\.\d+){0,3}", _run(tree, [name, "--version"], 10))
        expected = list(map(int, wanted.split(".")))
        actual = list(map(int, match[0].split("."))) if match else []
        if not actual or (actual+[0]*4)[:len(expected)] < expected or (
                op == "==" and actual[:len(expected)] != expected):
            raise ValueError(f"Requires {line}; found {match[0] if match else 'unknown'}.")
        versions.append((name, match[0]))
    return versions


def model_seconds(folder):
    elapsed = 0.0
    for path in folder.glob("*/*/events.jsonl"):
        if path.is_symlink() or not path.resolve().is_relative_to(folder.resolve()):
            continue
        start = None
        with path.open() as stream:
            for line in stream:
                try:
                    event = json.loads(line)
                except ValueError:
                    continue
                if event.get("type") == "model_start":
                    start = event.get("t")
                elif start is not None and event.get("type") in ("model_call", "model_call_failed"):
                    elapsed += max(0, event.get("t", start)-start)
                    start = None
    return round(elapsed, 3)


def _modules(tree):
    # Supply URLs for this invocation, rather than writing them to the shared Git config.
    config = git(tree, "config", "--file", ".gitmodules", "--get-regexp",
                 r"^submodule\..*\.url$").stdout
    args = ["git", "-c", "core.hooksPath=/dev/null", "-c", "submodule.active=."]
    for line in config.splitlines():
        key, url = line.split(" ", 1)
        if not re.fullmatch(r"submodule\.[\w./-]+\.url", key):
            raise ValueError("Invalid submodule name.")
        if url.startswith("."):
            raise ValueError("Use an absolute submodule URL for worktree setup.")
        args += ["-c", key+"="+url]
    _run(tree, [*args, "submodule", "update", "--init", "--recursive", "--checkout"], 600)


def _artifact(tree, config, cache, emit):
    name = config["artifact"]
    path = tree / name
    if name and (path.is_symlink() or path.exists() or git(
            tree, "check-ignore", "-q", "--", name+"/", check=False).returncode):
        raise ValueError("Setup artifacts require an absent, Git-ignored directory.")
    if cache and cache.is_file() and not cache.is_symlink():
        emit("Reusing cached dependencies")
        with tarfile.open(cache, "r") as archive:
            for member in archive:
                if Path(member.name).parts[:1] != (name,) or ".." in Path(member.name).parts:
                    raise ValueError("Unexpected cache contents.")
                archive.extract(member, tree, filter="data")
        return
    if config["install"]:
        for attempt in range(config["retries"]+1):
            emit(f"Installing dependencies · attempt {attempt+1}")
            try:
                _run(tree, ["/bin/sh", "-c", config["install"]], 1200)
                break
            except ValueError:
                if attempt == config["retries"]:
                    raise
    if name and (not path.is_dir() or path.is_symlink()):
        raise ValueError("Setup did not produce the requested artifact directory.")


def prepare(folder, root, jobs, config, info):
    lock = threading.Lock()
    cache_dir = _home() / "setup-cache"
    shared = config["artifact"] and info["lock"]
    if shared:
        cache_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
    repository = str(_git_dirs(root)[1])

    def setup(job):
        _, tree, label, _ = job
        started = time.monotonic()

        def emit(stage, status="running"):
            row = dict(task=label, stage=stage, status=status, time=time.time(),
                       seconds=round(time.monotonic()-started, 3))
            with lock, (folder / "setup.jsonl").open("a") as log:
                print(json.dumps(row), file=log)
                print(f"{label}: {stage}", flush=True)

        try:
            emit("Checking tools")
            head, fingerprint = _head(tree), _git_fingerprint(tree)
            versions = _versions(tree, config["tools"])
            if info["modules"]:
                if config["submodules"]:
                    emit("Initializing submodules")
                    _modules(tree)
                else:
                    emit("Missing submodules: "+", ".join(info["modules"]))
            signature = [repository, info["lock"], versions, config["install"],
                         config["artifact"], config["submodules"]]
            digest = hashlib.sha256(json.dumps(signature).encode()).hexdigest()
            cache = cache_dir / (digest+".tar") if shared else None
            _artifact(tree, config, cache, emit)
            if (_head(tree) != head or _git_fingerprint(tree) != fingerprint
                    or git(tree, "status", "--porcelain").stdout):
                raise ValueError("Setup changed Git configuration or left non-ignored edits.")
            if cache and not cache.exists():
                emit("Saving read-only dependency cache")
                with tempfile.TemporaryDirectory(dir=cache_dir) as temp:
                    artifact = Path(temp) / "dependencies.tar"
                    with tarfile.open(artifact, "w") as archive:
                        archive.add(tree / config["artifact"], arcname=config["artifact"])
                    artifact.chmod(0o444)
                    with lock:
                        if not cache.exists():
                            artifact.replace(cache)
            emit("Ready for builder", "ready")
        except (OSError, ValueError, ProjectError, tarfile.TarError) as exc:
            emit(redact(str(exc)), "failed")
            raise ValueError(f"{label}: {exc}") from exc

    with ThreadPoolExecutor(max_workers=config["jobs"]) as pool:
        list(pool.map(setup, jobs))
