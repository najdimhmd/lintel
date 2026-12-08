import hashlib
import json
import sys

exp = json.load(open("tests_hidden/expected.json"))
for path, digest in exp["hashes"].items():
    if hashlib.sha256(open(path, "rb").read()).hexdigest() != digest:
        sys.exit("modified a file that should not change: " + path)
path = "services/%s/config.yaml" % exp["target"]
lines = open(path).read().splitlines()
if lines != exp["target_lines"]:
    sys.exit("target config not fixed as expected")
if open("answer.txt").read().strip() != exp["target"]:
    sys.exit("answer.txt should name " + exp["target"])
print("ok")
