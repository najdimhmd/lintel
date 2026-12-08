// Theme switch, modals and data tables. Load it once, at the end of the page.
(function () {
  var root = document.documentElement;
  function scrolled() { root.classList.toggle("scrolled", window.scrollY > 24); }  // a clear top bar over the headline turns to glass once it scrolls
  window.addEventListener("scroll", scrolled, {passive: true});
  scrolled();
  if ("serviceWorker" in navigator) navigator.serviceWorker.register("/sw.js").catch(function () {});
  var install = null;
  function installable(on) {
    document.querySelectorAll("[data-install]").forEach(function (b) { b.hidden = !on; });
  }
  window.addEventListener("beforeinstallprompt", function (e) { e.preventDefault(); install = e; installable(true); });
  window.addEventListener("appinstalled", function () { install = null; installable(false); });
  document.addEventListener("click", function (e) {
    if (e.target.closest("[data-install]") && install) {
      install.prompt();
      install.userChoice.then(function () { install = null; installable(false); });
      return;
    }
    if (e.target.closest("[data-theme-toggle]")) {
      var dark = root.dataset.theme ? root.dataset.theme === "dark" : matchMedia("(prefers-color-scheme: dark)").matches;
      var next = dark ? "light" : "dark";
      root.dataset.theme = next;
      document.cookie = "theme=" + next + ";path=/;max-age=31536000;samesite=lax" + (location.protocol === "https:" ? ";secure" : "");
      return;
    }
    var open = e.target.closest("[data-open]");
    if (open) {
      var d = document.getElementById(open.dataset.open);
      if (d && d.showModal) d.showModal();
      return;
    }
    var close = e.target.closest("[data-close]");
    if (close && close.closest("dialog")) { close.closest("dialog").close(); return; }
    if (e.target.matches && e.target.matches("dialog.modal")) { e.target.close(); return; }
    var seg = e.target.closest("[data-filter]");
    if (seg) {
      var wrap = seg.closest("[data-table]");
      wrap.querySelectorAll("[data-filter]").forEach(function (b) { b.setAttribute("aria-pressed", String(b === seg)); });
      wrap._tag = seg.dataset.filter; wrap._page = 0;
      table(wrap);
      return;
    }
    var th = e.target.closest("th[data-sort]");
    if (th) sort(th);
  });
  document.addEventListener("input", function (e) {
    if (!e.target.matches("[data-search]")) return;
    var wrap = e.target.closest("[data-table]");
    wrap._page = 0;
    table(wrap);
  });
  function sort(th) {
    var wrap = th.closest("[data-table]"), body = wrap.querySelector("tbody"), at = th.cellIndex;
    var up = th.getAttribute("aria-sort") !== "ascending";
    th.parentNode.querySelectorAll("th").forEach(function (h) { h.removeAttribute("aria-sort"); });
    th.setAttribute("aria-sort", up ? "ascending" : "descending");
    var key = function (r) { var c = r.cells[at]; return c.dataset.v !== undefined ? c.dataset.v : c.textContent.trim(); };
    Array.prototype.slice.call(body.rows).sort(function (a, b) {
      var x = key(a), y = key(b), nx = parseFloat(x), ny = parseFloat(y);
      var d = !isNaN(nx) && !isNaN(ny) ? nx - ny : String(x).localeCompare(String(y));
      return up ? d : -d;
    }).forEach(function (r) { body.append(r); });
    table(wrap);
  }
  // search, one filter and numbered pages over the rows already on the page
  function table(wrap) {
    var body = wrap.querySelector("tbody"), q = wrap.querySelector("[data-search]"), pager = wrap.querySelector("[data-pager]");
    var none = wrap.querySelector("[data-none]"), count = wrap.querySelector("[data-count]"), per = +wrap.dataset.per || 10;
    var term = (q && q.value || "").trim().toLowerCase(), tag = wrap._tag || "";
    var rows = Array.prototype.slice.call(body.rows);
    var live = rows.filter(function (r) {
      return (!term || r.textContent.toLowerCase().indexOf(term) >= 0) && (!tag || (" " + (r.dataset.tags || "") + " ").indexOf(" " + tag + " ") >= 0);
    });
    var pages = Math.max(1, Math.ceil(live.length / per)), page = Math.min(wrap._page || 0, pages - 1);
    wrap._page = page;
    rows.forEach(function (r) { r.hidden = true; });
    live.slice(page * per, (page + 1) * per).forEach(function (r) { r.hidden = false; });
    if (none) none.hidden = live.length > 0 || wrap.dataset.loading === "1";
    if (count) count.textContent = live.length;
    pager.replaceChildren();
    if (pages < 2) return;
    var rtl = root.dir === "rtl";
    function add(label, to, current) {
      var b = document.createElement("button");
      b.type = "button"; b.textContent = label;
      if (current) b.setAttribute("aria-current", "page");
      if (to < 0 || to >= pages) b.disabled = true;
      else b.addEventListener("click", function () { wrap._page = to; table(wrap); });
      pager.append(b);
    }
    add(rtl ? "›" : "‹", page - 1);
    for (var i = 0; i < pages; i++) {
      if (i === 0 || i === pages - 1 || Math.abs(i - page) <= 1) add(String(i + 1), i, i === page);
      else if (i === 1 || i === pages - 2) { var gap = document.createElement("span"); gap.textContent = "…"; pager.append(gap); }
    }
    add(rtl ? "‹" : "›", page + 1);
  }
  window.kitTable = table;
  document.querySelectorAll("[data-table]").forEach(table);
  var q = new URLSearchParams(location.search).get("q");  // a link can open the page's table already searched
  var box = q && document.querySelector("[data-search]");
  if (box) { box.value = q.slice(0, 80); box.dispatchEvent(new Event("input", {bubbles: true})); }
  var want = new URLSearchParams(location.search).get("open") || "";  // a link can open one of the page's modals
  var dlg = /^m-[a-z0-9-]+$/.test(want) && document.getElementById(want);
  if (dlg && dlg.showModal && !dlg.open) dlg.showModal();
})();
