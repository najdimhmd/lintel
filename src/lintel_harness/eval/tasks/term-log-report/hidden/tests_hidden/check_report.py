import collections
import glob
import json
import re
import sys

LINE = re.compile(r'^(\S+) \S+ \S+ \[[^\]]+\] "(\S+) (\S+) [^"]*" (\d{3}) (\d+|-)$')
total, status, paths, ips = 0, collections.Counter(), collections.Counter(), set()
for name in sorted(glob.glob("logs/*.log")):
    for line in open(name, encoding="utf-8"):
        m = LINE.match(line.rstrip("\n"))
        if not m:
            continue
        total += 1
        ips.add(m.group(1))
        paths[m.group(3)] += 1
        status[m.group(4)] += 1
top = [p for p, _ in sorted(paths.items(), key=lambda kv: (-kv[1], kv[0]))[:3]]
want = {"total_requests": total, "status_counts": dict(status), "top_paths": top,
        "unique_ips": len(ips)}
try:
    got = json.load(open("report.json"))
except Exception as e:
    sys.exit("report.json missing or invalid: %s" % e)
got["status_counts"] = {str(k): v for k, v in got.get("status_counts", {}).items()}
for key in want:
    if got.get(key) != want[key]:
        sys.exit("mismatch in %s: got %r want %r" % (key, got.get(key), want[key]))
print("ok")
