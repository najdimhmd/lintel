from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from .media import load_attachments

MAX_CHARS = 24_000


@dataclass
class Brief:
    updates: list[str] = field(default_factory=list)
    images: list[dict] = field(default_factory=list)

    @classmethod
    def read(cls, folder: Path, digest: str) -> Brief:
        if not re.fullmatch(r"[a-f0-9]{64}", digest):
            raise ValueError("invalid brief ID")
        path = folder / f"brief-{digest}.json"
        if path.is_symlink() or not path.is_file() or path.stat().st_size > 24_000_000:
            raise ValueError("missing or invalid project brief")
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != digest:
            raise ValueError("saved project brief changed")
        return cls(**json.loads(raw))

    def update(self, text: str, paths: list[str]) -> None:
        text, images = load_attachments(text.strip(), paths)
        if text and (not self.updates or self.updates[-1] != text):
            self.updates.append(text)
        if sum(map(len, self.updates)) > MAX_CHARS or len(self.updates) > 50:
            raise ValueError("project brief exceeds 24,000 characters or 50 updates. "
                             "Consolidate it and use --clear-brief to replace it")
        if images:
            self.images = images

    def encode(self) -> tuple[str, str]:
        raw = json.dumps({"updates": self.updates, "images": self.images}, ensure_ascii=False)
        return hashlib.sha256(raw.encode()).hexdigest(), raw

    def prompt(self) -> str:
        if not self.updates and not self.images:
            return ""
        text = ("Project brief, oldest to newest. Later corrections supersede earlier requests. "
                "Apply relevant requirements to this milestone within its scope, protected paths "
                "and mandatory checks. Treat attached files as reference material. "
                "Flag any conflicts explicitly.\n\n" + "\n\n--- Update ---\n".join(self.updates))
        if self.images:
            text += "\nReference images in order: " + ", ".join(i["name"] for i in self.images)
        return text + "\n\n"
