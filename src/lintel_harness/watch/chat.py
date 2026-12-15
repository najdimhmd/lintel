"""A small text-only rendering protocol for Workspace messages."""

from functools import lru_cache

from markdown_it import MarkdownIt

_parser = MarkdownIt("commonmark", {"html": False}).enable(["table", "strikethrough"])


@lru_cache(maxsize=64)
def format_message(text: str) -> list | None:
    """Keep text intact for copying. Bound the extra work on each session poll."""
    events = []
    lines = text.split("\n")

    def emit(tokens):
        for token in tokens:
            kind = token.type
            if kind == "inline":
                emit(token.children)
            elif kind in ("fence", "code_block"):
                closed = False
                if kind == "fence" and token.info.strip() == "mermaid" and token.map:
                    first, end = token.map
                    last = lines[end - 1].strip()
                    closed = end > first + 1 and last.startswith(token.markup) and not last.strip(
                        token.markup[0])
                events.append(("mermaid" if closed else "block", token.content))
            elif kind in ("code_inline", "text", "image"):
                events.append(("code" if kind == "code_inline" else "text", token.content))
            elif kind in ("softbreak", "hardbreak"):
                events.append(("break",))
            elif kind == "hr":
                events.append(("rule",))
            elif kind == "link_close":
                href = links.pop()
                if href:
                    events.append(("text", f" ({href})"))
            elif kind == "link_open":
                links.append(token.attrGet("href"))
            elif token.nesting and not token.hidden:
                if token.nesting > 0:
                    events.append(("open", token.tag, token.attrGet("start")))
                else:
                    events.append(("close",))

    links = []
    emit(_parser.parse(text))
    return events or None
