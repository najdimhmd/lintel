import hashlib
import json
import os
import sys

exp = json.load(open("tests_hidden/expected.json"))
for path, digest in exp["moved"].items():
    if not os.path.isfile(path):
        sys.exit("missing " + path)
    if hashlib.sha256(open(path, "rb").read()).hexdigest() != digest:
        sys.exit("content changed: " + path)
left = sorted("inbox/" + n for n in os.listdir("inbox"))
if left != exp["remaining"]:
    sys.exit("inbox should contain exactly %r, has %r" % (exp["remaining"], left))
if open("moved.txt").read().strip() != str(len(exp["moved"])):
    sys.exit("moved.txt should be %d" % len(exp["moved"]))
print("ok")
