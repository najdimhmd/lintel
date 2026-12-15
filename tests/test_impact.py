from lintel_harness.impact import impact
from test_project import SOLO, DONE, Scripts, git, plan, project, repo, say, verdict, write  # noqa: F401


def test_review_gets_importers_and_tests(tmp_path, repo):  # noqa: F811
    pkg = repo / "src" / "shop"
    pkg.mkdir(parents=True)
    (pkg / "orders.py").write_text("from . import inventory\n")
    (repo / "test_checkout.py").write_text("import shop.orders as api\n")
    (repo / "test_inventory.py").write_text("from shop.inventory import available\n")
    git(repo, "add", "src/shop/orders.py", "test_checkout.py", "test_inventory.py")
    git(repo, "commit", "-qm", "test: add consumers")
    s = Scripts(write("src/shop/inventory.py", "available = True\n"), [say(verdict())])
    assert project(tmp_path, plan(tmp_path, SOLO.replace("a.txt", "src/shop/inventory.py")), repo, s, reviewer=True).run() == DONE
    assert "importers: src/shop/orders.py" in s.tasks[1]
    assert "candidate tests: test_inventory.py, test_checkout.py" in s.tasks[1]


def test_impact_uses_snapshot_and_does_not_follow_symlinks(tmp_path, repo):  # noqa: F811
    outside = tmp_path / "outside.py"
    outside.write_text("import inventory")
    (repo / "test_leak.py").symlink_to(outside)
    (repo / "inventory.py").write_text("pass")
    (repo / "bad.py").write_text("broken !")
    git(repo, "add", "test_leak.py", "inventory.py", "bad.py")
    tree = git(repo, "write-tree").strip()
    (repo / "bad.py").write_text("import inventory")
    hints = impact(repo, "HEAD", tree)
    assert "Partial scan" in hints and "none found, check for a gap" in hints
    assert "inventory.py | importers: none found" in hints and "test_leak" not in hints
    assert not impact(repo, tree, tree)
