"""Refuse a built archive holding a file git does not track: scripts/check_dist.py dist/"""
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

MADE = {"PKG-INFO"}  # written by the build itself


def main(folder: str) -> int:
    tracked = set(subprocess.run(["git", "ls-files"], capture_output=True, text=True,
                                 check=True).stdout.split("\n"))
    bad: list[str] = []
    found = 0
    for path in sorted(Path(folder).iterdir()):
        if path.name.endswith(".tar.gz"):
            with tarfile.open(path) as tar:
                names = [m.name.split("/", 1)[1] for m in tar.getmembers()
                         if m.isfile() and "/" in m.name]
            bad += [f"{path.name}: {n}" for n in names if n not in tracked | MADE]
        elif path.suffix == ".whl":
            with zipfile.ZipFile(path) as z:
                names = [n for n in z.namelist() if not n.endswith("/") and ".dist-info/" not in n]
            # a wheel renames folders, so a file is known by its tail under src/ or the repository
            tails = {t.removeprefix("src/") for t in tracked}
            bad += [f"{path.name}: {n}" for n in names
                    if n not in tails and n.split("/", 1)[-1] not in tails]
        else:
            continue
        found += 1
    for line in bad:
        print(line, file=sys.stderr)
    if not found:
        print(f"no archive in {folder}", file=sys.stderr)
        return 2
    print(f"{found} archives, {len(bad)} files git does not track")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1] if len(sys.argv) > 1 else "dist"))
