import pytest

from test_watch import PLANES, demo, in_a_browser, site  # noqa: F401
from test_watch_page import drive


@in_a_browser
@pytest.mark.parametrize("path,section", [
    ("/workspace", "workspace"), ("/logs", "logs"), ("/", "builds"), (f"/p/{PLANES}", "builds")
])
def test_header_on_each_surface(monkeypatch, tmp_path, site, path, section):  # noqa: F811
    seen = drive(monkeypatch, tmp_path / "drive", site, path, """
        out.active = q(".app-nav [aria-current=page]").dataset.nav;
        const bar = q(".app-header"), picker = q("#settings");
        out.fit = true;
        for (const width of [1512, 820, 390, 320]) {
          f.width = width; await sleep(150);
          out.fit &&= bar.scrollWidth <= bar.clientWidth && bar.offsetHeight <= 56;
        }
        q("#open-settings").click();
        out.fit &&= picker.open && picker.scrollWidth <= picker.clientWidth;
        q("[data-theme-choice=system]").click();
        out.preference = d().documentElement.dataset.preference;
        q("#settings-close").click();
        out.closed = !picker.open;
        out.system = d().documentElement.dataset.theme ===
          (f.contentWindow.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
        q(".nav-search").click();
        if (q("#switch-query")) {
          out.search = q("#switch-dialog").open && d().activeElement.id === "switch-query";
        } else {
          const input = q('[aria-label="Search builds"]');
          await until(() => q(".nav-matches a"));
          input.value = "paper"; input.dispatchEvent(new Event("input", {bubbles:true}));
          await until(() => all(".nav-matches a").length === 1);
          out.search = all(".nav-matches a").length === 1 && flat(q(".nav-matches")).includes("Paper");
        }
    """)
    assert seen == dict(active=section, fit=True, preference="system", closed=True, system=True,
                        search=True)


@in_a_browser
def test_device_settings(monkeypatch, tmp_path, site):  # noqa: F811
    seen = drive(monkeypatch, tmp_path / "drive", site, "/workspace", """
        out.footer = !q(".sidebar footer,.local-dot") && !!q("#connection");
        const input = (el, value) => { el.value = value; el.dispatchEvent(new Event("input", {bubbles:true})); };
        q("#prompt").value = "keep my draft";
        q("#open-settings").click();
        q("[data-theme-choice=dark]").click();
        q('.pick[aria-label="Graphite dark"]').click();
        const bg = () => d().documentElement.style.getPropertyValue("--bg");
        out.dark = bg().includes("0.19168");
        q("[data-theme-choice=light]").click();
        await sleep(50);
        out.light = !bg() && q('.light.pick[aria-pressed=true]').ariaLabel === "Lintel light";
        q('.pick[aria-label="Patina light"]').click();
        await sleep(50);
        out.square = all(".pick").every(b => {
          const css = f.contentWindow.getComputedStyle(b);
          return b.offsetHeight === b.offsetWidth && css.borderWidth === "0px" &&
            css.boxShadow === "none" && css.outlineStyle === "none";
        });
        input(q(".settings-search input"), "Enter to send");
        await until(() => q("[data-pref=enter]"));
        q("[data-pref=enter]").click();
        q("#settings-close").click();
        out.draft = q("#prompt").value;
        const e = new KeyboardEvent("keydown", {key:"Enter", cancelable:true});
        out.newline = q("#prompt").dispatchEvent(e);
        await new Promise(resolve => { f.onload = resolve; f.src = "/logs"; });
        q("#open-settings").click();
        out.saved = q(".dark.pick[aria-pressed=true]").ariaLabel === "Graphite dark" &&
          q(".light.pick[aria-pressed=true]").ariaLabel === "Patina light" &&
          !f.contentWindow.Lintel.values.enter;
        q('[aria-label="Duplicate Amethyst"]').click();
        await sleep(50);
        q("#theme-editor input").value = "Violet";
        q("#theme-editor button[type=submit]").click();
        await sleep(50);
        out.created = q(".light.pick[aria-pressed=true]").ariaLabel;
        out.safe = !f.contentWindow.Lintel.valid({name:"bad",dark:"url(x)",light:"#ffffff"});
        f.contentWindow.confirm = () => true;
        q('[aria-label="Restore device defaults"]').click();
        await sleep(50);
        out.reset = !bg() && f.contentWindow.Lintel.values.enter &&
          !!q('.pick[aria-label="Violet light"]');
    """)
    assert seen == dict(footer=True, dark=True, light=True, draft="keep my draft",
                        newline=True, saved=True, created="Violet light", square=True, safe=True, reset=True)
