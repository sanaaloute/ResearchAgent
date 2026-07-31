"""CSV parsing into a markdown table."""
from __future__ import annotations

import csv
import io
from pathlib import Path

from .base import ParseError, ParsedDocument
from .text import _read_text

_MAX_CELL = 500


def _clean_cell(value: str | None) -> str:
    text = (value or "").replace("\n", " ").replace("|", "\\|").strip()
    if len(text) > _MAX_CELL:
        text = text[:_MAX_CELL] + "…"
    return text


class CsvParser:
    """Convert a CSV file into a markdown table."""

    def parse(self, path: Path) -> ParsedDocument:
        text = _read_text(path)
        try:
            dialect = csv.Sniffer().sniff(text[:4096], delimiters=",;\t|")
        except csv.Error:
            dialect = csv.excel
        try:
            rows = list(csv.reader(io.StringIO(text), dialect))
        except csv.Error as exc:
            raise ParseError(f"cannot parse CSV {path.name!r}: {exc}") from exc
        rows = [[_clean_cell(cell) for cell in row] for row in rows if row]
        if not rows:
            return ParsedDocument(text_markdown="", warnings=["empty CSV file"])
        width = max(len(row) for row in rows)
        rows = [row + [""] * (width - len(row)) for row in rows]
        lines = ["| " + " | ".join(rows[0]) + " |"]
        lines.append("|" + " --- |" * width)
        for row in rows[1:]:
            lines.append("| " + " | ".join(row) + " |")
        return ParsedDocument(text_markdown="\n".join(lines))
