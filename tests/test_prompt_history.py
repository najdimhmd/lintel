from lintel_harness.watch.studio import Studio
from test_watch import demo, in_a_browser, site  # noqa: F401
from test_watch_page import drive


@in_a_browser
def test_prompt_history(monkeypatch, tmp_path, site, demo):  # noqa: F811
    studio = Studio(demo)
    chat = studio.create({"workspace": str(tmp_path), "title": "Release checklist"})
    chat["messages"] = [
        {"role": "user", "text": "Check tests", "id": "first", "time": 1, "status": "completed"},
        {"role": "assistant", "text": "Ready\nAll good", "id": "answer", "time": 2,
         "status": "completed"},
    ]
    studio.save(chat)
    seen = drive(monkeypatch, tmp_path / "drive", site, "/workspace", r"""
        const field = q("#prompt"); field.focus();
        const key = key => field.dispatchEvent(new KeyboardEvent("keydown", {key}));
        key("ArrowUp");
        const text = field.value;
        key("ArrowDown");
        const restored = field.value;
        field.value = "draft";
        key("ArrowUp");
        out.ok = text === "Check tests" && !restored && field.value === "draft";
    """)
    assert seen == {"ok": True}


@in_a_browser
def test_enter_sends_once_but_newlines_and_composition_do_not(monkeypatch, tmp_path, site):  # noqa: F811
    seen = drive(monkeypatch, tmp_path / "keys", site, "/workspace", """
        const field = q("#prompt");
        const sent = [];
        q("#composer").onsubmit = e => { e.preventDefault(); sent.push(field.value); };
        function enter(options) {
          return field.dispatchEvent(new KeyboardEvent("keydown", {
            key:"Enter", cancelable:true, bubbles:true, ...options
          }));
        }
        enter();
        field.value = "hello";
        out.line = enter({shiftKey:true});
        out.ime = enter({isComposing:true});
        enter({repeat:true});
        out.send = enter();
        enter({ctrlKey:true});
        enter({metaKey:true});
        out.sent = sent;
    """)
    assert seen == {"line": True, "ime": True, "send": False, "sent": ["hello"] * 3}
