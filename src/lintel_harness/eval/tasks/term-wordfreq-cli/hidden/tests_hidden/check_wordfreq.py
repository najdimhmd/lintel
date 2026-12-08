import collections
import re
import subprocess
import sys


def expected(text, n=10, ignore=False):
    words = re.findall(r"[A-Za-z0-9']+", text)
    if ignore:
        words = [w.lower() for w in words]
    c = collections.Counter(words)
    top = sorted(c.items(), key=lambda kv: (-kv[1], kv[0]))[:n]
    return "".join("%d\t%s\n" % (v, k) for k, v in top)


def run(args, stdin=None):
    return subprocess.run([sys.executable, "wordfreq.py"] + args, input=stdin,
                          capture_output=True, text=True, timeout=30)


sample = open("sample.txt").read()
checks = [
    (run(["-n", "3", "sample.txt"]).stdout, expected(sample, 3)),
    (run(["sample.txt"]).stdout, expected(sample)),
    (run(["--ignore-case", "-n", "5"], "B b a A a c").stdout,
     expected("B b a A a c", 5, True)),
    (run(["-n", "2", "-"], "x y y z z z").stdout, expected("x y y z z z", 2)),
]
for i, (got, want) in enumerate(checks, 1):
    if got != want:
        sys.exit("check %d: got %r want %r" % (i, got, want))
r = run(["does-not-exist.txt"])
if r.returncode != 2 or not r.stderr.strip():
    sys.exit("missing file should exit 2 with a stderr message (got %d)" % r.returncode)
print("ok")
