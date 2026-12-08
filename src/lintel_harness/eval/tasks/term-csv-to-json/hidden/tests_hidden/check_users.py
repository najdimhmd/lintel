import csv
import json
import sys

seen, out = set(), []
with open("data/users.csv", newline="", encoding="utf-8") as f:
    for row in csv.DictReader(f):
        email = row["email"].strip().lower()
        if email in seen:
            continue
        seen.add(email)
        d = row["signup_date"].strip()
        if "/" in d:
            dd, mm, yy = d.split("/")
            d = "%s-%s-%s" % (yy, mm, dd)
        tags = sorted({t.strip() for t in row["tags"].split(";") if t.strip()})
        out.append({"id": int(row["id"]), "name": row["name"].strip(), "email": email,
                    "signup": d, "tags": tags})
out.sort(key=lambda r: r["id"])
try:
    got = json.load(open("data/users.json"))
except Exception as e:
    sys.exit("data/users.json missing or invalid: %s" % e)
if got != out:
    for a, b in zip(got, out):
        if a != b:
            sys.exit("first difference: got %r want %r" % (a, b))
    sys.exit("length differs: got %d want %d" % (len(got), len(out)))
print("ok")
