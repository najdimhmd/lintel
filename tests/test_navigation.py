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
        const bar = q(".app-header"), picker = q(".theme-control");
        out.fit = true;
        for (const width of [1512, 820, 390, 320]) {
          f.width = width; await sleep(150);
          out.fit &&= bar.scrollWidth <= bar.clientWidth && bar.offsetHeight <= 56;
        }
        picker.querySelector("summary").click();
        q("[data-theme-choice=system]").click();
        out.preference = d().documentElement.dataset.preference;
        out.closed = !picker.open;
        out.system = d().documentElement.dataset.theme ===
          (f.contentWindow.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
        q(".nav-search").click();
        if (q("#switch-query")) {
          out.search = q("#switch-dialog").open && d().activeElement.id === "switch-query";
        } else {
          const input = q("#m-text input");
          await until(() => q(".nav-matches a"));
          input.value = "paper"; input.dispatchEvent(new Event("input"));
          out.search = all(".nav-matches a").length === 1 && flat(q(".nav-matches")).includes("Paper");
        }
    """)
    assert seen == dict(active=section, fit=True, preference="system", closed=True, system=True,
                        search=True)
