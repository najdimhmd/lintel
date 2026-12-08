"""Trusted verifier entry point: stdlib only, run with `python3 -I -B` outside the submission."""

import builtins
import json
import os
import runpy
import sys
import traceback
import unittest
import unittest.case
import unittest.loader
import unittest.result
import unittest.runner
import unittest.signals
import unittest.suite
import unittest.util

MARK = "LINTEL-VERDICT "
STARTED = "lintel verifier started"
_dumps = json.dumps  # bound before any submission code runs


def _fingerprint(v):
    # held objects, compared by identity: an in-place __code__ or default swap shows up too
    f = getattr(v, "__func__", v)
    cells = tuple(c.cell_contents for c in (getattr(f, "__closure__", None) or ())
                  if c.cell_contents is not None)
    return (v, f, getattr(f, "__code__", None), getattr(f, "__defaults__", None),
            getattr(f, "__kwdefaults__", None), *cells)


def _same(a, b):
    return a is not None and b is not None and len(a) == len(b) and all(
        a[i] is b[i] for i in range(len(a)))


class _Tally(unittest.runner.TextTestResult):
    """Counts successes itself, so a suppressed failure also loses its success."""

    passed = 0

    def addSuccess(self, test):
        type(self).passed += 1
        super().addSuccess(test)


_MODULES = (unittest.case, unittest.result, unittest.suite, unittest.loader, unittest.runner,
            unittest.util, unittest.signals)


def _surface():
    owners = []
    for mod in _MODULES:
        for v in vars(mod).values():
            if isinstance(v, type) and v.__module__ == mod.__name__:
                owners.append(v)
    owners.append(_Tally)
    surface = {f"{o.__module__}.{o.__name__}.{k}": _fingerprint(v)
               for o in owners for k, v in vars(o).items() if k != "passed"}
    for mod in _MODULES:  # module-level helpers such as unittest.case._addError
        for k, v in vars(mod).items():
            if callable(v) and not isinstance(v, type):
                surface[f"{mod.__name__}.{k}"] = _fingerprint(v)
    return surface


def run_unittest(start, top):
    before = _surface()
    suite = unittest.TestLoader().discover(start, top_level_dir=os.path.abspath(top))
    res = unittest.TextTestRunner(stream=sys.stderr, verbosity=2, resultclass=_Tally).run(suite)
    after = _surface()
    tampered = sorted(k for k in set(before) | set(after)
                      if not _same(before.get(k), after.get(k)))
    passed = _Tally.passed
    return {"tests_run": res.testsRun, "passed": passed, "failures": len(res.failures),
            "errors": len(res.errors), "skipped": len(res.skipped),
            "unexpected_successes": len(res.unexpectedSuccesses),
            "ok": res.wasSuccessful() and passed == res.testsRun, "tampered": tampered[:20]}


def run_script(path, args):
    sys.argv = [path, *args]
    sys.path.insert(0, os.path.dirname(os.path.abspath(path)))
    try:
        runpy.run_path(path, run_name="__main__")
    except SystemExit as e:
        if e.code not in (None, 0):
            if not isinstance(e.code, int):
                sys.stderr.write(f"{e.code}\n")
            return {"exit_code": e.code if isinstance(e.code, int) else 1, "ok": False}
    return {"exit_code": 0, "ok": True}


def main():
    sys.stderr.write(STARTED + "\n")
    sys.stderr.flush()
    nonce = sys.stdin.readline().strip()
    spec = json.loads(sys.argv[1])
    out, sys.stdout = sys.stdout, sys.stderr
    verdict = {"nonce": nonce}
    # everything used after submission code has run is held here, before it runs
    mark, dumps, write, flush = MARK, _dumps, out.write, out.flush
    own, base = globals(), vars(builtins)
    held = [(k, v, getattr(v, "__code__", None)) for k, v in own.items()]
    names = list(base.items())
    try:
        if "unittest" in spec:
            verdict.update(run_unittest(spec["unittest"], spec.get("top", ".")))
        elif "script" in spec:
            verdict.update(run_script(spec["script"], spec.get("args", [])))
        else:
            raise ValueError(f"unknown check spec {spec!r}")
    except BaseException:
        traceback.print_exc()
        verdict.update(ok=False, crashed=True)
    # operators and held names only: a swapped helper or builtin cannot answer for itself
    moved = ["verify_runner." + k for k, v, code in held
             if own.get(k, held) is not v or (code is not None and v.__code__ is not code)]
    moved += ["builtins." + k for k, v in names if base.get(k, names) is not v]
    if moved:
        verdict["tampered"] = moved[:20] + list(verdict.get("tampered") or [])[:20]
    write("\n" + mark + dumps(verdict) + "\n")
    flush()


if __name__ == "__main__":
    main()
