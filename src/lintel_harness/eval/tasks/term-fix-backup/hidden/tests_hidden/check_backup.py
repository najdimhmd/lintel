import os
import subprocess
import sys
import tarfile
import tempfile

root = tempfile.mkdtemp()
src = os.path.join(root, "work", "my project")
files = {"a.txt": "a", "b.tmp": "b", "sub/c.txt": "c", "cache/d.txt": "d",
         "sub/cache/e.txt": "e", "sub/f.tmp": "f"}
for rel, content in files.items():
    p = os.path.join(src, rel)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    open(p, "w").write(content)
dest = os.path.join(root, "work", "out dir")
r = subprocess.run(["/bin/sh", "backup.sh", src, dest], capture_output=True, text=True,
                   timeout=60)
if r.returncode != 0:
    sys.exit("backup.sh failed: %s %s" % (r.stdout, r.stderr))
archive = os.path.join(dest, "backup-my project.tar.gz")
if not os.path.isfile(archive):
    sys.exit("archive not found at " + archive)
with tarfile.open(archive) as t:
    # ._* entries are macOS AppleDouble metadata, not archived files
    got = sorted(m.name.rstrip("/") for m in t.getmembers()
                 if m.isfile() and not os.path.basename(m.name).startswith("._"))
want = ["my project/a.txt", "my project/sub/c.txt"]
if got != want:
    sys.exit("archive files %r, want %r" % (got, want))
print("ok")
