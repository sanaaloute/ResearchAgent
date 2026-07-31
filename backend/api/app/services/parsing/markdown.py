"""Markdown parsing: the file already is markdown, just read it."""
from __future__ import annotations

from pathlib import Path

from .base import ParsedDocument
from .text import _read_text


class MarkdownParser:
    """Read a .md file verbatim (UTF-8)."""

    def parse(self, path: Path) -> ParsedDocument:
        return ParsedDocument(text_markdown=_read_text(path).strip())
