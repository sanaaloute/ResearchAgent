"""Parser protocol and shared types for document parsing."""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol, runtime_checkable


class ParseError(RuntimeError):
    """A document could not be parsed (corrupt, encrypted, wrong type...)."""


class ParseUnsupported(ParseError):
    """The format is recognized but cannot be parsed in this environment
    (e.g. the tesseract binary is missing for OCR)."""


@dataclass
class ParsedDocument:
    """Result of parsing one uploaded document."""

    text_markdown: str
    page_count: int | None = None
    warnings: list[str] = field(default_factory=list)


@runtime_checkable
class Parser(Protocol):
    """One parser per supported file format."""

    def parse(self, path: Path) -> ParsedDocument:
        """Parse the file at ``path`` into markdown-ish text."""
        ...
