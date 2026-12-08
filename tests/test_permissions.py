import pytest

from lintel_harness.config import Approval
from lintel_harness.permissions import Decision, PermissionManager, classify_command, is_sensitive
from lintel_harness.workspace import PermissionDenied


@pytest.mark.parametrize("cmd", [
    "ls -la", "pwd", "git status", "git diff HEAD~1", "git log --oneline -5", "cat a.py | head -20",
    "git diff 2>&1 | tail", "rg foo src", "wc -l a.py", "git --no-pager log -3", "wc -c x.bin",
    "ls 2>/dev/null", "git branch", "git branch -a -v", "git branch --list 'feat*'",
    "git branch --show-current", "command -v python3", "git log --format=%H -3",
])
def test_allowlisted(cmd):
    assert classify_command(cmd) == Decision.ALLOW


@pytest.mark.parametrize("cmd", [
    "rm -rf /", "rm -fr build", "rm -r -f build", "rm --recursive --force x", "rm -Rf x",
    "sudo ls", "git push origin main", "git -C repo push", "git reset --hard HEAD",
    "chmod -R 777 .", "chown -R me .", "bash -c 'rm -rf /'", "sh -c \"sudo reboot\"",
    "echo $(rm -rf /)", "ls; sudo whoami", "find . | xargs rm -rf", "cd x && git push",
    "FOO=1 sudo env", "/usr/bin/sudo ls", "echo `rm -rf ~`", "nohup rm -rf /tmp/x",
    # bypasses found in review
    "(rm -rf x)", "(sudo id)", "(git push)", "if true; then rm -rf x; fi",
    "for f in a; do rm -rf $f; done", "bash -lc 'rm -rf x'", "bash -ec \"git push\"",
    "timeout 5 rm -rf x", "timeout -s KILL 5 rm -rf x", "nice -n 5 rm -rf x", "eval 'rm -rf x'",
    "eval rm -rf x", "$'rm' -rf x", "rm --rec --force x", "rm --recursive --f x",
    "git reset --har HEAD", "ls <(rm -rf victim)", "cat >(sudo tee x)", "env -i rm -rf x",
    "env -S 'rm -rf x'", "stdbuf -oL rm -rf x", "exec rm -rf x", "! rm -rf x", "{ rm -rf x; }",
    "case a in a) rm -rf x;; esac", "command rm -rf x", "find . -print0 | xargs -0 -n 1 rm -rf",
    "chmod --recursive 777 .", "x=$(sudo id)",
])
def test_denylisted(cmd):
    assert classify_command(cmd) == Decision.DENY


@pytest.mark.parametrize("cmd", [
    "python3 x.py", "ls > out.txt", "rm file.txt", "git checkout main", "echo 'unbalanced",
    "pytest -q", "cat a >> b", "make", "git reset HEAD~1",
    # allow-list entries that can run code or write must not be auto-allowed
    "git -c diff.external=./evil.sh diff", "git --exec-path=. status", "rg --pre ./x foo",
    "rg --pre=./x foo", "git diff --output=../x", "git branch -D main", "git branch newname",
    "git log --ext-diff -p", "bash script.sh", "ls && python3 x.py", "$CMD -x",
])
def test_needs_approval(cmd):
    assert classify_command(cmd) == Decision.ASK


def test_modes():
    calls = []

    def cb(kind, detail):
        calls.append(kind)
        return kind == "bash"

    PermissionManager(Approval.AUTO).authorize_bash("python3 x.py")
    with pytest.raises(PermissionDenied):
        PermissionManager(Approval.DENY).authorize_bash("python3 x.py")
    PermissionManager(Approval.DENY).authorize_bash("ls")  # allow-list never asks
    with pytest.raises(PermissionDenied):
        PermissionManager(Approval.AUTO).authorize_bash("rm -rf /")  # deny-list beats auto
    pm = PermissionManager(Approval.INTERACTIVE, cb)
    pm.authorize_bash("python3 x.py")
    with pytest.raises(PermissionDenied):
        pm.authorize("write_file", "a.py")
    assert calls == ["bash", "write_file"]
    assert [e["approved"] for e in pm.log] == [True, False]


@pytest.mark.parametrize("path,sensitive", [
    (".env", True), ("app/.env.local", True), ("secrets/db.txt", True), ("id_rsa", True),
    ("certs/server.pem", True), ("src/env.py", False), ("README.md", False),
    ("docs/secretary.md", False),
])
def test_sensitive_paths(path, sensitive):
    assert is_sensitive(path) is sensitive
