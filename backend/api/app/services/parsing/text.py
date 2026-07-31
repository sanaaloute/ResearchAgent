"""Plain-text parsing (UTF-8, tolerant of encoding errors)."""
from __future__ import annotations

from pathlib import Path

from .base import ParsedDocument


class TextParser:
    """Read a .txt file as UTF-8 text."""

    def parse(self, path: Path) -> ParsedDocument:
        return ParsedDocument(text_markdown=_read_text(path).strip())


def _read_text(path: Path) -> str:
    raw = path.read_bytes()
    for encoding in ("utf-8", "utf-8-sig"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")
