from __future__ import annotations

import base64
from pathlib import Path

MAX_ATTACHMENT = 4_000_000
MAX_ATTACHMENTS = 4
TEXT_SUFFIXES = {".txt", ".md", ".json", ".csv", ".log", ".py", ".js", ".ts",
                 ".toml", ".yaml", ".yml"}


def image_type(content: bytes) -> str | None:
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if content.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if content.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if content.startswith(b"RIFF") and content[8:12] == b"WEBP":
        return "image/webp"
    return None


def load_attachments(task: str, paths: list[str] | tuple[str, ...]) -> tuple[str, list[dict]]:
    if len(paths) > MAX_ATTACHMENTS:
        raise ValueError(f"attach at most {MAX_ATTACHMENTS} files per message")
    images = []
    for name in paths:
        path = Path(name)
        if not path.is_file() or path.stat().st_size > MAX_ATTACHMENT:
            raise ValueError(f"attachment must be a regular file under {MAX_ATTACHMENT} bytes")
        with path.open("rb") as stream:
            raw = stream.read(MAX_ATTACHMENT + 1)
        if len(raw) > MAX_ATTACHMENT:
            raise ValueError("attachment grew past its size limit")
        mime = image_type(raw)
        if mime:
            images.append({"name": path.name, "media_type": mime,
                           "data": base64.b64encode(raw).decode("ascii")})
        elif path.suffix.lower() in TEXT_SUFFIXES:
            if len(raw) > 100_000:
                raise ValueError("text attachments must be under 100 KB")
            text = raw.decode("utf-8")
            task += f"\n\nAttached reference file: {path.name}\n<attachment>\n{text}\n</attachment>"
        else:
            raise ValueError("supported attachments: PNG, JPEG, GIF, WebP and UTF-8 text files")
    return task, images


def image_blocks(images: list[dict]) -> list[dict]:
    return [{"type": "image", "source": {"type": "base64", "media_type": a["media_type"],
                                           "data": a["data"]}} for a in images]
