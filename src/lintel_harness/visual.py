"""Compare the before/after PNGs produced by a project's preview command."""
import json
import os
import subprocess


def capture(tree, command, target, site=None):
    target.mkdir()
    if site:
        try:
            from playwright.sync_api import Error, sync_playwright
        except ImportError as exc:
            raise ValueError("install the visual extra and Playwright Chromium") from exc
        source = (tree / site).resolve()
        if not source.is_relative_to(tree.resolve()) or not source.is_file():
            raise ValueError("choose an existing HTML file inside the repository")
        try:
            with sync_playwright() as pw:
                browser = pw.chromium.launch(channel=os.getenv("LINTEL_CHROME_CHANNEL"))
                for width in (390, 1440):
                    page = browser.new_page(viewport={"width": width, "height": 900},
                                            reduced_motion="reduce")
                    page.goto(source.as_uri(), wait_until="networkidle")
                    page.evaluate("document.fonts.ready")
                    page.screenshot(path=target / f"{width}.png", animations="disabled",
                                    full_page=True)
                    page.close()
                browser.close()
        except Error as exc:
            raise ValueError(f"browser capture failed: {exc}") from exc
        return
    result = subprocess.run(["/bin/sh", "-c", command], cwd=tree, timeout=300,
                            stdin=subprocess.DEVNULL, env={**os.environ,
                            "LINTEL_PREVIEW_DIR": str(target)})
    if result.returncode:
        raise ValueError(f"preview failed in {tree}")


def compare(folder, tolerance):
    try:
        from PIL import Image, ImageChops
    except ImportError as exc:
        raise ValueError("install the visual extra to compare previews") from exc
    if not 0 <= tolerance <= 1:
        raise ValueError("tolerance must be between 0 and 1")
    before, after = folder / "before", folder / "after"
    names = {p.name for d in (before, after) for p in d.glob("*.png")}
    if not names:
        raise ValueError("preview must write PNG files to $LINTEL_PREVIEW_DIR")
    report = {}
    diff = folder / "diff"
    diff.mkdir(exist_ok=True)
    for name in sorted(names):
        paths = [before / name, after / name]
        if any(p.is_symlink() or not p.is_file() for p in paths):
            report[name] = {"passed": False, "reason": "missing or unsafe image"}
            continue
        with Image.open(paths[0]) as a, Image.open(paths[1]) as b:
            if a.size != b.size:
                report[name] = {"passed": False, "reason": "viewport size changed"}
                continue
            delta = ImageChops.difference(a.convert("RGBA"), b.convert("RGBA"))
            r, g, blue, alpha = delta.split()
            mask = ImageChops.lighter(ImageChops.lighter(r, g), ImageChops.lighter(blue, alpha))
            mask = mask.point(lambda x: 255 if x > 12 else 0)
            changed = mask.histogram()[255] / (a.width * a.height)
            overlay = b.convert("RGB").convert("L").convert("RGB")
            overlay.paste("#ef2455", mask=mask)
            overlay.save(diff / name)
            report[name] = {"changed_fraction": changed, "passed": changed <= tolerance}
    (folder / "visual.json").write_text(json.dumps(report, indent=2))
    return all(row["passed"] for row in report.values())
