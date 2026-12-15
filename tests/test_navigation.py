import pytest

from test_watch import PLANES, demo, in_a_browser, site  # noqa: F401
from test_watch_page import drive


@in_a_browser
def test_prompt_formatting_and_composition(monkeypatch, tmp_path, site):  # noqa: F811
    result = drive(monkeypatch, tmp_path / "editor", site, "/workspace", r"""
      const win=f.contentWindow,p=q("#prompt");
      const paste=text=>{
        const data=new win.DataTransfer(); data.setData("text/plain",text);
        p.dispatchEvent(new win.ClipboardEvent("paste",{clipboardData:data,cancelable:true}));
      };
      p.focus();p.value="  ";paste("if ok:\n  run()");
      out.code=p.value;
      button("#prompt-tools",/Undo/).click();
      out.undo=p.value;
      p.select();paste("src/main.ts");
      button("#prompt-tools",/main.ts/).click();
      out.removed=p.value;
      paste("run\u200bnow");
      button("#prompt-tools",/Reveal/).click();
      out.visible=p.value;
      p.value="{{one}} then ${two}";p.setSelectionRange(0,0);
      const key=key=>p.dispatchEvent(new KeyboardEvent("keydown",{key,cancelable:true,bubbles:true}));
      key("Tab");key("Tab");
      out.token=p.value.slice(p.selectionStart,p.selectionEnd);
      out.sent=false;
      q("#composer").addEventListener("submit",e=>{e.preventDefault();e.stopImmediatePropagation();out.sent=true;},true);
      p.dispatchEvent(new win.CompositionEvent("compositionstart"));
      key("Enter");
      p.dispatchEvent(new win.CompositionEvent("compositionend"));
    """)
    assert result == dict(code="  if ok:\n    run()", undo="  if ok:\n  run()", removed="",
                          visible="run[U+200B]now", token="${two}", sent=False)


@in_a_browser
def test_attachment_order_and_duplicate_content(monkeypatch, tmp_path, site):  # noqa: F811
    result = drive(monkeypatch, tmp_path / "files", site, "/workspace", """
      const win=f.contentWindow, files=new win.DataTransfer();
      for(const [name,text] of [["a","first"],["b","second"],["c","first"]])
        files.items.add(new win.File([text],name+".txt",{type:"text/plain"}));
      q("#files").files=files.files;
      q("#files").dispatchEvent(new Event("change"));
      await until(()=>flat(q("#notice")).includes("Already attached"));
      const rows=()=>all("#attachment-list .attachment");
      out.count=rows().length;
      rows()[0].dispatchEvent(new KeyboardEvent("keydown",{key:"ArrowRight",altKey:true,bubbles:true}));
      out.order=rows().map(row=>flat(row.querySelector("span")));
    """)
    assert result == {"count": 2, "order": ["b.txt", "a.txt"]}


@in_a_browser
def test_stash_append_and_recover(monkeypatch, tmp_path, site):  # noqa: F811
    result = drive(monkeypatch, tmp_path / "stash", site, "/workspace", """
      const panel='dialog[data-key=drafts]';
      const input=(field,text)=>{field.value=text;field.dispatchEvent(new Event("input",{bubbles:true}));};
      const open=async()=>{
        q("#jump").click();
        button("#switch-results",/Draft library/).click();
        await until(()=>q(panel).open);
      };
      input(q("#prompt"),"First");
      await open();
      input(q(panel+" input"),"Design");
      button(panel,/Stash draft/).click();
      await until(()=>flat(q(panel)).includes("Design"));
      out.empty=q("#prompt").value;
      button(panel,/Discard/).click();
      await until(()=>button(panel,/Recover/));
      button(panel,/Recover/).click();
      await until(()=>button(panel,/Restore/));
      button(panel,/Close/).click();
      input(q("#prompt"),"Keep this");
      await open();
      button(panel,/Append/).click();
      await until(()=>!q(panel).open);
      out.text=q("#prompt").value;
    """)
    assert result == {"empty": "", "text": "Keep this\n\nFirst"}


@in_a_browser
def test_background_failure_inbox(monkeypatch, tmp_path, site, demo):  # noqa: F811
    from lintel_harness.watch.studio import Studio

    studio = Studio(demo)
    home = studio.create({"workspace": str(tmp_path), "title": "Home"})
    failed = studio.create({"workspace": str(tmp_path), "title": "Broken"})
    failed.update(status="failed", messages=[dict(id="e"*32, role="assistant",
                                                  status="failed", text="Failure")])
    studio.save(failed)
    result = drive(monkeypatch, tmp_path / "alerts", site, "/workspace?session="+home["id"], """
      const win = f.contentWindow;
      const list = await (await win.fetch("/api/workspace")).json();
      const worker = list.sessions.find(s=>s.title==="Broken");
      const send = status=>win.dispatchEvent(new win.CustomEvent("lintel-sessions",
        {detail:[{...worker,status,updated:Date.now()/1000}]}));
      send("running");
      send("failed");
      out.announced = await until(()=>flat(q("#background-failure")).includes("Broken"));
      q("#jump").click();
      button("#switch-results", /Notification center/).click();
      out.url = q(".alert-inbox a").getAttribute("href");
      button(".alert-inbox", /Acknowledge/).click();
      out.empty = await until(()=>flat(q(".alert-inbox")).includes("No missed"));
    """)
    assert result == dict(announced=True, empty=True,
                          url="/workspace?session="+failed["id"]+"&turn="+"e"*32)


@in_a_browser
def test_private_keyboard_thread_preview(monkeypatch, tmp_path, site, demo):  # noqa: F811
    from lintel_harness.watch.studio import Studio, write_json

    studio = Studio(demo)
    row = studio.create({"workspace": str(tmp_path), "title": "Worker"})
    row["status"] = "detached"
    studio.save(row)
    write_json(studio.folder(row["id"]) / "question.json",
               dict(id="1"*32, text="Sensitive detail", kind="approve", whole=True))
    home = studio.create({"workspace": str(tmp_path), "title": "Home"})
    result = drive(monkeypatch, tmp_path / "hover", site, "/workspace?session="+home["id"], """
      q("#jump").click();
      button("#switch-results", /Hide thread snippets/).click();
      const target = button("#sessions", /^Worker/);
      target.focus();
      out.masked = await until(() => flat(q("#thread-preview")).includes("snippet hidden"));
      out.visible = flat(q("#thread-preview")).includes("Sensitive detail");
      target.dispatchEvent(new KeyboardEvent("keydown",{key:"Escape",bubbles:true}));
      out.gone = await until(() => !q("#thread-preview"));
    """)
    assert result == dict(masked=True, visible=False, gone=True)


@in_a_browser
def test_closed_views_cap_private_and_deleted(monkeypatch, tmp_path, site, demo):  # noqa: F811
    from lintel_harness.watch.studio import Studio

    studio = Studio(demo)
    row = studio.create({"workspace": str(tmp_path), "title": "Live"})
    result = drive(monkeypatch, tmp_path / "closed", site, "/workspace?session="+row["id"], """
      const key = "lintel.closed-views.v1", win = f.contentWindow;
      const stored = () => JSON.parse(win.localStorage.getItem(key));
      win.localStorage.setItem(key, JSON.stringify(Array.from({length:35}, (_,i) =>
        ({key:"removed"+i,sid:i.toString(16).padStart(32,"0"),view:"preview"}))));
      q("[data-view=preview]").click();
      await until(() => !q("#preview-panel").hidden);
      q("#toggle-panel").click();
      await until(() => stored()[0].key !== "removed0");
      out.cap = stored().length;
      win.localStorage.setItem(key,JSON.stringify([stored()[1],stored()[0]]));
      d().dispatchEvent(new KeyboardEvent("keydown",{key:"Y",ctrlKey:true,shiftKey:true}));
      out.reopened = await until(() => q("#toggle-panel").getAttribute("aria-expanded")==="true");
      q("#private-preview").click();
      q("#toggle-panel").click();
      await until(() => q("#toggle-panel").getAttribute("aria-expanded")==="false");
      q("#jump").click();
      button("#switch-results", /Recently closed/).click();
      out.empty = await until(() => flat(q("#closed-list")) === "No recently closed views.");
    """)
    assert result == dict(cap=30, reopened=True, empty=True)


@in_a_browser
def test_command_discovery(monkeypatch, tmp_path, site):  # noqa: F811
    result = drive(monkeypatch, tmp_path / "palette", site, "/workspace", """
      q("#jump").click();
      const search = text => {
        q("#switch-query").value = text;
        q("#switch-query").dispatchEvent(new Event("input"));
      };
      out.reason = flat(button("#switch-results", /Link a conversation/)).includes("Start another");
      search("01-skeleton");
      const first = q("#switch-results button");
      first.focus();
      out.branch = flat(q("#switch-target"));
      out.status = flat(q("#switch-count"));
      out.match = flat(q("#switch-results h3"));
      search("code/paper");
      out.path = flat(q("#switch-results mark"));
      search("ship");
      out.alias = flat(q("#switch-results button"));
    """)
    assert result["reason"] and "project/paper-planes" in result["branch"]
    assert result["match"] == "Exact matches" and result["status"] == "1 result"
    assert result["path"] == "code/paper" and "Deliver from a brief" in result["alias"]


@in_a_browser
def test_turn_reference_preserves_caret_and_selects_one_turn(monkeypatch, tmp_path,
                                                           site, demo):  # noqa: F811
    from lintel_harness.watch.studio import Studio

    studio = Studio(demo)
    source = studio.create({"workspace": str(tmp_path), "title": "Source"})
    source["messages"] = [dict(id=str(i)*32, role="user", text=text, status="completed")
                          for i, text in enumerate(["First", "Second"], 1)]
    studio.save(source)
    dest = studio.create({"workspace": str(tmp_path), "title": "Draft"})
    result = drive(monkeypatch, tmp_path / "ref", site, "/workspace?session=" + dest["id"], """
      const p = q("#prompt");
      p.value = "Before After";
      p.setSelectionRange(7,7);
      q("#jump").click();
      button("#switch-results", /Link a conversation/).click();
      await until(() => flat(q("dialog.thread-reference pre")) === "Second");
      const turn = all("dialog.thread-reference select")[1];
      turn.selectedIndex = 0;
      turn.dispatchEvent(new Event("change", {bubbles:true}));
      out.preview = await until(() => flat(q("dialog.thread-reference pre")) === "First");
      button("dialog.thread-reference", /Open beside/).click();
      await until(() => q("aside.thread-reference"));
      button("aside.thread-reference", /Insert excerpt/).click();
      out.text = p.value;
    """)
    assert result == {"preview": True, "text": "Before [[thread:" + source["id"] +
                      "#" + "1"*32 + "]]\n> First\nAfter"}


@in_a_browser
def test_project_pins_and_worktree_labels(monkeypatch, tmp_path, site, demo):  # noqa: F811
    import subprocess

    from lintel_harness.watch.studio import Studio

    root = tmp_path / "main" / "store"
    linked = tmp_path / "second" / "store"
    root.mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(root)], check=True)
    subprocess.run(["git", "-C", str(root), "-c", "user.name=Test", "-c", "user.email=t@t",
                    "commit", "--allow-empty", "-qm", "base"], check=True)
    subprocess.run(["git", "-C", str(root), "worktree", "add", "--detach", str(linked)], check=True)
    studio = Studio(demo)
    row = studio.create({"workspace": str(linked), "title": "Review"})
    row["status"] = "detached"
    studio.save(row)
    studio.create({"workspace": str(root), "title": "Home"})
    result = drive(monkeypatch, tmp_path / "pins", site, "/workspace", """
      q("#open-settings").click();
      await until(() => button("#settings", /^Projects/));
      button("#settings", /^Projects/).click();
      out.labels = await until(() => flat(q(".project-list")).includes("second/store · Worktree"));
      for (const name of ["main/store","second/store"]) {
        q(`[aria-label="Pin ${name}"]`).click();
        await until(() => q(`[aria-label="Unpin ${name}"]`));
      }
      q("#settings-close").click();
      const pins = () => all(".project-pins button").slice(1);
      out.count = flat(pins()[1]).includes("1 running");
      pins()[1].dispatchEvent(new KeyboardEvent("keydown",{key:"ArrowUp",altKey:true,bubbles:true}));
      out.moved = await until(() => flat(pins()[0]).includes("second/store"));
      button(".project-pins", /Pins only/).click();
      out.compact = await until(() => q("#sessions").hidden);
      button(".project-pins", /Show all/).click();
      out.restored = await until(() => !q("#sessions").hidden);
    """)
    assert result == dict(labels=True, count=True, moved=True, compact=True, restored=True)


@in_a_browser
def test_group_search_and_archive_guard(monkeypatch, tmp_path, site, demo):  # noqa: F811
    from lintel_harness.watch.studio import Studio, write_json

    studio = Studio(demo)
    for i, title in enumerate(("First", "Second"), 1):
        row = studio.create({"workspace": str(tmp_path), "title": title})
        row["delivery_id"] = "ship-test"
        row["messages"] = [dict(id=str(i)*32, role="user", text="magnifier" if i == 1 else "other",
                                result={"cost_usd": i / 10})]
        if i == 1:
            row["status"] = "detached"
            write_json(studio.folder(row["id"]) / "question.json",
                       dict(id="b"*32, kind="approve", whole=True, text="Ready?"))
        studio.save(row)
    studio.create({"workspace": str(tmp_path), "title": "Start"})
    result = drive(monkeypatch, tmp_path / "groups", site, "/workspace", """
      const query = q(".chat-groups input[type=search]");
      const setter = Object.getOwnPropertyDescriptor(f.contentWindow.HTMLInputElement.prototype,"value").set;
      setter.call(query, "ship-test magnifier");
      query.dispatchEvent(new Event("input", {bubbles:true}));
      out.match = await until(() => all(".group-row").length === 1 && flat(q(".group-row")).includes("First"));
      button(".group-tools", /Archive/).click();
      out.blocked = await until(() => flat(q(".chat-groups [role=alert]")).includes("Stop active"));
      button(".chat-group", /ship-test/).click();
      out.collapsed = await until(() => !q(".group-row"));
      out.total = flat(q(".chat-group")).includes("$0.30");
      out.alert = flat(q(".chat-group")).includes("1 awaiting approval");
    """)
    assert result == dict(match=True, blocked=True, collapsed=True, total=True, alert=True)


@in_a_browser
def test_saved_view_recovery_and_export(monkeypatch, tmp_path, site):  # noqa: F811
    result = drive(monkeypatch, tmp_path / "views", site, "/", """
      await until(() => all(".buildIndex .resultRow").length === 2);
      const win = f.contentWindow;
      win.localStorage.setItem("lintel.build-views.v1", JSON.stringify({
        startup:"Old project", views:[{name:"Old project",root:"/private/deleted",
          query:"/private/code",mode:"All",batch:"",hours:24,exclude:"docs"}]
      }));
      await new Promise(resolve => {
        f.addEventListener("load",resolve,{once:true});
        win.location.reload();
      });
      out.missing = await until(() => flat(q(".buildIndex")).includes("Repository unavailable"));
      q(".build-views summary").click();
      const portable = decodeURIComponent(q(".build-views a").href.split(",")[1]);
      out.safe = !portable.includes("/private") && JSON.parse(portable).hours === 24;
      button(".build-views", /Clear filters/).click();
      out.restored = await until(() => all(".buildIndex .resultRow").length === 2);
      d().dispatchEvent(new KeyboardEvent("keydown", {key:"1",code:"Digit1",altKey:true,bubbles:true}));
      out.key = await until(() => flat(q(".build-views summary")).includes("Old project"));
      button(".build-views", /Delete view/).click();
      out.deleted = await until(() => JSON.parse(win.localStorage.getItem("lintel.build-views.v1")).views.length === 0);
    """)
    assert result == dict(missing=True, safe=True, restored=True, key=True, deleted=True)


@in_a_browser
def test_snooze_choices_and_bulk_wake(monkeypatch, tmp_path, site, demo):  # noqa: F811
    from lintel_harness.watch.studio import Studio

    studio = Studio(demo)
    for title in ["Today", "Later", "Custom"]:
        studio.create({"workspace": str(tmp_path), "title": title})
    result = drive(monkeypatch, tmp_path / "snooze", site, "/workspace", """
      const open = async name => {
        q(`[aria-label="Options for ${name}"]`).click();
        await until(() => button("#thread-menu", /Snooze/));
        button("#thread-menu", /Snooze/).click();
        await until(() => q(".wake-time input"));
      };
      await open("Later");
      button("#thread-menu", /Next business/).click();
      await until(() => q(".reminders summary"));
      q(".reminders summary").click();
      await open("Today");
      button("#thread-menu", /Tomorrow/).click();
      await until(() => flat(q(".reminders summary")).includes("(2)"));
      await open("Custom");
      out.zone = !!flat(q(".wake-time small"));
      const field = q(".wake-time input");
      const setter = Object.getOwnPropertyDescriptor(f.contentWindow.HTMLInputElement.prototype,"value").set;
      setter.call(field, "2099-05-15T10:00");
      field.dispatchEvent(new Event("input", {bubbles:true}));
      await until(() => !button("#thread-menu", /Set reminder/).hasAttribute("aria-disabled"));
      button("#thread-menu", /Set reminder/).click();
      await until(() => flat(q(".reminders summary")).includes("(3)"));
      out.last = flat(all(".reminders>div").at(-1)).includes("Custom");
      button(".reminders", /Unsnooze all/).click();
      out.back = await until(() => !q(".reminders") && !!button("#sessions", /^Today/));
    """)
    assert result == dict(zone=True, last=True, back=True)
    assert not any(s.get("snoozed_until") for s in studio.listing())


@in_a_browser
def test_due_digest_and_urgent_wakes(monkeypatch, tmp_path, site, demo):  # noqa: F811
    import time

    from lintel_harness.watch.studio import Studio, write_json

    studio = Studio(demo)
    for title in ["Failed", "Budget", "Overdue one", "Overdue two"]:
        row = studio.create({"workspace": str(tmp_path), "title": title})
        studio.update(row["id"], {"snoozed_until": int(time.time()) + 1000})
        folder = studio.folder(row["id"])
        if title.startswith("Overdue"):
            write_json(folder / "reminder.json", {"until": int(time.time()) - 20})
        else:
            row["status"] = "failed" if title == "Failed" else "detached"
            studio.save(row)
            if title == "Budget":
                write_json(folder / "question.json", dict(id="a"*32, kind="approve",
                           whole=True, text="Increase budget?"))
    studio.create({"workspace": str(tmp_path), "title": "Home"})
    result = drive(monkeypatch, tmp_path / "digest", site, "/workspace", """
      out.digest = flat(q(".reminders summary"));
      out.awake = !!button("#sessions", /Budget.*Approval needed/) && !!button("#sessions", /^Failed/);
      q(".reminders summary").click();
      button(".reminders", /Dismiss all/).click();
      out.clear = await until(() => !q(".reminders"));
    """)
    assert result == dict(digest="Reminders due (2)", awake=True, clear=True)
    assert not list(studio.root.glob("*/reminder.json"))


@in_a_browser
@pytest.mark.parametrize("dirty", [True, False])
def test_approval_auto_navigation(monkeypatch, tmp_path, site, demo, dirty):  # noqa: F811
    from lintel_harness.watch.studio import Studio, write_json

    studio = Studio(demo)
    for n, title in enumerate(["First", "Muted", "Last"], 1):
        row = studio.create({"workspace": str(tmp_path), "title": title})
        row["status"] = "detached"
        studio.save(row)
        write_json(studio.folder(row["id"]) / "question.json",
                   dict(id=str(n) * 32, t=n, text=title, kind="approve", whole=True))
    failed = studio.create({"workspace": str(tmp_path), "title": "Shipping error"})
    failed.update(status="failed", messages=[dict(role="user", shipping={"check": "true"})])
    studio.save(failed)
    start = studio.create({"workspace": str(tmp_path), "title": "Finished"})
    start["status"] = "completed"
    studio.save(start)
    result = drive(monkeypatch, tmp_path / "auto", site, "/workspace?session=" + start["id"],
                   "const dirty = " + str(dirty).lower() + ";" + """
      const at = title => until(() => flat(q(".runtime-sheet[open] pre")) === title);
      q("#jump").click();
      const list = flat(q("#switch-results"));
      out.priority = list.indexOf("Shipping error") < list.indexOf("Finished");
      button("#switch-results", /^Muted/).click();
      await at("Muted");
      const toggles = all(".runtime-sheet input");
      toggles.slice(0,2).forEach(t => t.click());
      button(".runtime-sheet", /Previous .*First/).click();
      await at("First");
      if (dirty) {
        q("#prompt").value = "Still editing";
        q("#prompt").dispatchEvent(new Event("input"));
      }
      button(".runtime-sheet", /Decline/).click();
      if (dirty) {
        await until(() => !q(".runtime-sheet[open]"));
        await sleep(500);
        out.ok = q("#prompt").value === "Still editing" && flat(q("#title")) === "First";
      } else {
        out.skip = await at("Last");
        out.count = !!button(".runtime-sheet", /Next .*1 more/);
        button(".runtime-sheet", /Undo navigation/).click();
        out.ok = await until(() => flat(q("#title")) === "First" && !q(".runtime-sheet[open]"));
      }
    """)
    assert result["priority"] and result["ok"]
    if not dirty:
        assert result["skip"] and result["count"]
    assert len(list(studio.root.glob("*/answer-*.json"))) == 1


@in_a_browser
@pytest.mark.parametrize("width", [390, 1024])
def test_review_queue(monkeypatch, tmp_path, site, demo, width):  # noqa: F811
    from lintel_harness.watch.studio import Studio, write_json

    studio = Studio(demo)
    other = tmp_path / "other"
    other.mkdir()
    for n, title in enumerate(["Alpha", "Beta", "Gamma"], 1):
        row = studio.create({"workspace": str(other if n == 1 else tmp_path), "title": title})
        row["status"] = "detached"
        studio.save(row)
        write_json(studio.folder(row["id"]) / "question.json",
                   dict(id=str(n) * 32, t=n, text=title, kind="approve", whole=True))
    start = studio.create({"workspace": str(tmp_path), "title": "Start"})
    result = drive(monkeypatch, tmp_path / "review", site, "/workspace?session=" + start["id"],
                   f"f.width={width};" + """
      q("#jump").click();
      const find = text => all("#switch-results button").find(b => flat(b).includes(text));
      out.local = !!find("Project approval (2) · Beta");
      find("Oldest approval (3) · Alpha").click();
      const at = async title => until(() => flat(q(".runtime-sheet[open] pre")) === title);
      out.first = await at("Alpha");
      out.overflow = d().documentElement.scrollWidth - d().documentElement.clientWidth;
      button(".runtime-sheet", /Next .*Beta/).click();
      out.next = await at("Beta");
      const local = all(".review-options input").at(-1);
      local.click();
      out.scoped = !button(".runtime-sheet", /Previous .*Alpha/) &&
        !!button(".runtime-sheet", /Next .*Gamma/);
      local.click();
      button(".runtime-sheet", /Previous .*Alpha/).click();
      out.back = await at("Alpha");
      button(".runtime-sheet", /Decline/).click();
      out.closed = await until(() => !q(".runtime-sheet[open]"));
    """)
    assert result == dict(local=True, first=True, overflow=0, next=True, back=True, closed=True,
                          scoped=True)
    assert len(list(studio.root.glob("*/answer-*.json"))) == 1


@in_a_browser
def test_delivery_command_requires_explicit_local_consent(monkeypatch, tmp_path,
                                                         site, demo):  # noqa: F811
    from lintel_harness.watch.studio import Studio

    Studio(demo).create({"workspace": str(tmp_path)})
    result = drive(monkeypatch, tmp_path / "command", site, "/workspace", """
      f.width = 390;
      q("#jump").click();
      const search = q("#switch-query");
      search.value = "Deliver from"; search.dispatchEvent(new Event("input"));
      search.dispatchEvent(new KeyboardEvent("keydown", {key:"Enter", bubbles:true}));
      out.open = q("#ship-dialog").open;
      q("#ship-brief").value = "Add search";
      q("#ship-check").value = "pnpm test";
      q("#ship-cost").value = "2";
      out.blocked = !q("#ship-form").checkValidity();
      q("#ship-confirm").click();
      out.ready = q("#ship-form").checkValidity();
      out.fits = q("#ship-start").getBoundingClientRect().bottom <=
                 q("#ship-dialog").getBoundingClientRect().bottom;
    """)
    assert result == {"open": True, "blocked": True, "ready": True, "fits": True}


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
        out.footer = !q(".sidebar footer,.side-tools,.local-dot,#connection,.offline-warning");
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


@in_a_browser
def test_workspace_action_layout_and_dialogs(monkeypatch, tmp_path, site):  # noqa: F811
    seen = drive(monkeypatch, tmp_path / "drive", site, "/workspace", """
        out.overflow = [];
        for (const width of [1440, 1100, 768, 390, 320]) {
          f.width = width;
          await sleep(150);
          for (const el of all(".side-actions button,#new-session,#welcome-new,#access-mode,#welcome-plan,.composer-tools button:not([hidden]),.tabs a,.tabs button")) {
            const rect = el.getBoundingClientRect();
            if (!rect.width || rect.left < 0 || rect.right > width || el.scrollWidth > el.clientWidth + 1)
              out.overflow.push([width, el.id || el.dataset.view, rect.left, rect.right]);
          }
        }
        out.dialogs = [];
        for (const selector of ["#welcome-new", "#new-session", "#options-button"]) {
          q(selector).click();
          out.dialogs.push(q("dialog[open]").id);
          q("dialog[open] [data-close]").click();
        }
        const prompt = q("#prompt"), send = q("#send");
        out.idle = q("#stop").hidden && send.type === "submit" && send.disabled;
        prompt.value = "Test draft";
        prompt.dispatchEvent(new Event("input", {bubbles:true}));
        out.active = !send.disabled;
        q("#access-mode").click();
        out.access = q("#options-dialog").open && prompt.value === "Test draft";
    """)
    assert seen == dict(overflow=[], dialogs=["new-dialog", "new-dialog", "options-dialog"],
                        idle=True, active=True, access=True)


@in_a_browser
def test_workspace_inspector_keeps_draft_and_reports_outages(monkeypatch, tmp_path, site):  # noqa: F811
    seen = drive(monkeypatch, tmp_path / "drive", site, "/workspace", """
        q("#prompt").value = "draft";
        const pane = q("#inspector");
        out.views = [];
        for (const view of ["preview", "changes", "workspace"]) {
          q('[data-view="' + view + '"]').click();
          out.views.push(pane.querySelector(':scope > div:not([hidden])').id);
        }
        q("#toggle-panel").click();
        out.collapsed = await until(() => !pane.offsetWidth);
        q("#toggle-panel").click();
        out.reopened = await until(() => pane.offsetWidth > 0);
        out.draft = q("#prompt").value;
        let down = true;
        tamper(url => down && url === "/api/workspace" ? {status:503} : null);
        out.warned = await until(() => q(".offline-warning"));
        down = false;
        out.recovered = await until(() => !q(".offline-warning") && !q("#connection"));
    """)
    assert seen == dict(views=["preview-panel", "changes-panel", "workshop-panel"],
                        collapsed=True, reopened=True, draft="draft", warned=True, recovered=True)


@in_a_browser
def test_composer_model_picker(monkeypatch, tmp_path, site):  # noqa: F811
    from lintel_harness.watch import catalog

    monkeypatch.delenv("LINTEL_EXECUTION")
    monkeypatch.delenv("LINTEL_ACCESS")
    monkeypatch.setattr(catalog, "configuration", lambda: {
        "provider": "claude-code", "enabled": ["claude-code"], "model": "test-model"})
    monkeypatch.setattr(catalog, "discover", lambda body: {
        "models": {"test-model": [], "claude-sonnet-5-5": ["medium"]}})
    seen = drive(monkeypatch, tmp_path / "drive", site, "/workspace", """
        const picker = q("#model-picker"), open = () => picker.matches(":popover-open");
        const trigger = q("#model-trigger");
        q("#prompt").value = "keep me";
        trigger.click();
        out.focus = await until(() => open() && d().activeElement === q(".picker-search input"));
        out.filtered = await until(() => all(".pick-model").length === 2 &&
            !q('.provider-rail [aria-label="OpenAI API"]') && flat(q(".pick-model")).includes("test-model"));
        const search = q(".picker-search input");
        const setter = Object.getOwnPropertyDescriptor(f.contentWindow.HTMLInputElement.prototype, "value").set;
        setter.call(search, "sonnet 5.5");
        search.dispatchEvent(new Event("input", {bubbles:true}));
        out.match = await until(() => all(".pick-model").length === 1);
        q(".pick-model").click();
        await until(() => flat(trigger).includes("Sonnet"));
        button(".reasoning", /Medium/).click();
        q(".star-model").click();
        await until(() => flat(trigger).includes("Medium"));
        q('.provider-rail [aria-label="Favorites"]').click();
        out.star = await until(() => q('.star-model[aria-pressed=true]'));
        out.draft = q("#prompt").value;
        out.stillOpen = open();
        search.dispatchEvent(new KeyboardEvent("keydown", {key:"Escape",bubbles:true}));
        out.closed = !open();
        f.width = 320;
        await sleep(100);
        trigger.click();
        await until(() => open() && d().activeElement === search);
        const bounds = picker.getBoundingClientRect();
        out.fits = bounds.left >= 0 && bounds.right <= 320 && bounds.top >= 0;
        await new Promise(resolve => { f.onload = resolve; f.src = "/workspace"; });
        out.saved = await until(() => flat(q("#model-trigger")).includes("Sonnet 5.5Medium"));
        out.access = flat(q("#access-mode"));
        out.runtime = flat(q(".compose-context>span"));
        q("#model-trigger").click();
        await until(() => q("#model-picker").matches(":popover-open"));
        q('[aria-label="Manage providers"]').click();
        await until(() => q(".connections [role=switch]"));
        q(".connections [role=switch]").click();
        q("#settings-close").click();
        q("#model-trigger").click();
        out.hidden = await until(() => !q(".pick-model") &&
          !q('.provider-rail [aria-label="Claude subscription"]'));
    """)
    assert seen == dict(hidden=True, focus=True, filtered=True, match=True, star=True, draft="keep me",
                        stillOpen=True, closed=True, fits=True, saved=True, access="Ask first", runtime="Docker")


@in_a_browser
def test_workspace_folders(monkeypatch, tmp_path, site):  # noqa: F811
    import json

    folders = [tmp_path / "alpha", tmp_path / "beta"]
    for folder in folders:
        folder.mkdir()
    seen = drive(monkeypatch, tmp_path / "drive", site, "/workspace", """
        const paths = PATHS;
        for (const path of [paths[0],paths[0],paths[1]]) {
          q("#new-session").click();
          q("#new-path").value = path;
          q("#new-form").requestSubmit();
          await until(() => !q("#new-dialog").open);
        }
        out.grouped = await until(() => all(".group-toggle").length === 2 &&
          all(".thread-link").length === 3);
        q('[aria-label="Filter projects"]').click();
        await until(() => d().activeElement === q("#folder-filter input"));
        const input = q("#folder-filter input");
        Object.getOwnPropertyDescriptor(f.contentWindow.HTMLInputElement.prototype,
          "value").set.call(input, "alpha");
        input.dispatchEvent(new Event("input",{bubbles:true}));
        await until(() => all("#folder-filter button[title]").length === 1);
        q("#folder-filter button[title]").click();
        out.filtered = await until(() => all(".thread-link").length === 2);
        q(".group-toggle").click();
        out.collapsed = await until(() => !q(".thread-link"));
        q("#new-session").click();
        out.folder = q("#new-path").value === paths[0];
    """.replace("PATHS", json.dumps(list(map(str, folders)))))
    assert seen == dict(grouped=True, filtered=True, collapsed=True, folder=True)
