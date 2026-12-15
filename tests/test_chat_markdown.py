from lintel_harness.watch.studio import Studio
from test_watch import demo, in_a_browser, site  # noqa: F401
from test_watch_page import drive


@in_a_browser
def test_chat_formats_messages_without_loading_html_or_links(monkeypatch, tmp_path, site, demo):  # noqa: F811
    studio = Studio(demo)
    chat = studio.create({"workspace": str(tmp_path)})
    chat["messages"] = [
        {"role": "user", "text": "**Please** check", "id": "first", "time": 1,
         "status": "completed"},
        {"role": "assistant", "text": (
            "## Result\n\n1. *Ready*\n2. Run `pytest`\n\n"
            "| Name | Status |\n| --- | --- |\n| API | passing |\n\n"
            "> **Note**\n\n```py\nprint('<b>')\n```\n\n"
            "<img src=/test> ![alt](https://example.com/img) [docs](https://example.com)"),
         "id": "answer", "time": 2, "status": "completed"},
    ]
    studio.save(chat)
    out = drive(monkeypatch, tmp_path / "drive", site, "/workspace", """
        out.user = flat(q(".user strong:not(.message-meta strong)"));
        out.content = ["h2", "ol em", "li code", "td", "blockquote strong", "pre code"]
          .map(s => flat(q(".assistant .message-text " + s)));
        out.elements = all(".message-text :is(img, a, b)").length;
        out.literal = flat(q(".assistant")).includes("<img src=/test>");
        f.width = 390; await sleep(100);
        out.fits = d().documentElement.scrollWidth <= 390;
    """)
    assert out == {"user": "Please", "content": ["Result", "Ready", "pytest", "API", "Note",
                                                 "print('<b>')"],
                   "elements": 0, "literal": True, "fits": True}


def test_nested_lists_breaks_and_links_keep_text():
    from lintel_harness.watch.chat import format_message

    result = format_message("3. See [docs](https://example.com)\n   - ~~old~~\n\n---\n\na  \nb")
    assert ("open", "ol", 3) in result and ("open", "ul", None) in result
    assert ("text", " (https://example.com)") in result
    assert ("open", "s", None) in result and ("break",) in result and ("rule",) in result
    assert format_message("") is None


def test_diagram_requires_a_complete_matching_fence():
    from lintel_harness.watch.chat import format_message

    source = "````mermaid\nflowchart LR\nA --> B\n"
    assert format_message(source)[0][0] == "block"
    assert format_message(source + "```")[0][0] == "block"
    assert format_message(source + "````")[0] == ("mermaid", "flowchart LR\nA --> B\n")
