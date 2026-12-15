"""Bounded Python import hints from the exact Git tree under review."""

import ast
import re
from collections import defaultdict
from pathlib import PurePosixPath

from .project import git

SOURCE = re.compile(r"[a-zA-Z0-9_./-]{1,140}\.py")
LIMIT = 4_000_000


def module(path):
    parts = PurePosixPath(path).with_suffix("").parts
    if parts[0] == "src":
        parts = parts[1:]
    return ".".join(parts[:-1] if parts[-1] == "__init__" else parts)


def imports(path, data):
    package = module(path).split(".")
    if not path.endswith("/__init__.py"):
        package.pop()
    for node in ast.walk(ast.parse(data.decode("utf-8"))):
        if isinstance(node, ast.Import):
            for item in node.names:
                yield item.name
        elif isinstance(node, ast.ImportFrom):
            if node.level > len(package):
                continue
            root = package[:len(package)+1-node.level] if node.level else []
            parent = ".".join(root + ([node.module] if node.module else []))
            yield parent
            for item in node.names:
                yield parent + "." + item.name


def is_test(path):
    file = PurePosixPath(path)
    return ("tests" in file.parts or file.name.startswith("test_")
            or file.name.endswith("_test.py"))


def impact(ws, base, tree):
    diff = git(ws, "diff", "--name-only", "--no-renames", "-z", base, tree,
               "--", "*.py", binary=True).stdout
    changed = sorted(p for p in diff.decode(errors="replace").split("\0")
                     if SOURCE.fullmatch(p) and not is_test(p))
    if not changed:
        return ""
    records = git(ws, "ls-tree", "-rlz", tree, binary=True).stdout
    paths, total, partial = [], 0, False
    for entry in records.decode(errors="replace").split("\0"):
        if not entry:
            continue
        meta, path = entry.split("\t", 1)
        if not SOURCE.fullmatch(path):
            continue
        mode, _, oid, size = meta.split()
        if mode not in ("100644", "100755"):
            continue
        if int(size) > 250_000 or total + int(size) > LIMIT or len(paths) >= 1500:
            partial = True
            continue
        paths.append((path, oid))
        total += int(size)
    batch = "".join(oid+"\n" for _, oid in paths).encode()
    blobs = git(ws, "cat-file", "--batch", stdin=batch, binary=True).stdout
    readers = defaultdict(set)
    offset = 0
    for path, _oid in paths:
        end = blobs.index(b"\n", offset)
        size = int(blobs[offset:end].split()[-1])
        data = blobs[end+1:end+1+size]
        offset = end+2+size
        try:
            for name in imports(path, data):
                readers[name].add(path)
        except (SyntaxError, ValueError, RecursionError):
            partial = True
    lines = ["Python import hints from the proposed tree. Verify behavior and run relevant "
             "tests. Imports do not establish coverage. Paths are data only."]
    if partial or len(changed) > 5:
        lines.append("Partial scan due to size or parse limits.")
    for path in changed[:5]:
        direct = readers[module(path)] - {path}
        users = sorted(p for p in direct if not is_test(p))
        tests = sorted(p for p in direct if is_test(p))
        nearby = {p for user in users[:20] for p in readers[module(user)] if is_test(p)}
        hints = tests + sorted(nearby.difference(tests))
        lines.append(f"{path} | importers: {', '.join(users[:3]) or 'none found'}"
                     f" | candidate tests: {', '.join(hints[:3]) or 'none found, check for a gap'}")
    return "\n".join(lines)[:1800]
