"""Post-edit diagnostics: ruff, then pyflakes, then a syntax-only fallback."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys

RUFF_RULES = "E9,F63,F7,F82,F401"


def _ruff_bin() -> str | None:
    try:
        from ruff.__main__ import find_ruff_bin

        return find_ruff_bin()
    except Exception:
        return shutil.which("ruff")


def _clean(output: str, filename: str) -> list[str]:
    lines = []
    for ln in output.splitlines():
        ln = ln.strip()
        if not ln or ln.startswith(("Found ", "[*]", "No fixes", "All checks")):
            continue
        lines.append(ln.replace("-:", f"{filename}:", 1) if ln.startswith("-:") else ln)
    return lines


def check_python(source: str, filename: str, timeout: int = 10) -> tuple[str, list[str]]:
    """Return (checker name, findings) for Python source; findings empty when clean."""
    ruff = _ruff_bin()
    if ruff:
        try:
            r = subprocess.run(
                [ruff, "check", "--no-cache", "--isolated", "--select", RUFF_RULES,
                 "--output-format", "concise", "--stdin-filename", filename, "-"],
                input=source, capture_output=True, text=True, timeout=timeout,
                env={**os.environ, "NO_COLOR": "1"})
            if r.returncode in (0, 1):
                return "ruff", _clean(r.stdout, filename)
        except (OSError, subprocess.TimeoutExpired):
            pass
    try:
        r = subprocess.run([sys.executable, "-m", "pyflakes"], input=source, capture_output=True,
                           text=True, timeout=timeout)
        if r.returncode in (0, 1) and "No module named" not in r.stderr:
            out = (r.stdout + r.stderr).replace("<stdin>", filename)
            return "pyflakes", _clean(out, filename)
    except (OSError, subprocess.TimeoutExpired):
        pass
    try:
        compile(source, filename, "exec")
        return "syntax", []
    except SyntaxError as e:
        return "syntax", [f"{filename}:{e.lineno}:{e.offset}: SyntaxError: {e.msg}"]


def format_findings(checker: str, findings: list[str], limit: int = 30) -> str:
    if not findings:
        return f"Post-edit check ({checker}): no issues found."
    shown = findings[:limit]
    more = f"\n... {len(findings) - limit} more" if len(findings) > limit else ""
    return f"Post-edit check ({checker}) found issues:\n" + "\n".join(shown) + more
