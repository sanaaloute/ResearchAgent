"""XLSX parsing via openpyxl: one markdown table per worksheet."""
from __future__ import annotations

from pathlib import Path
from typing import Any

from openpyxl import load_workbook

from .base import ParseError, ParsedDocument
from .csv import _clean_cell

_MAX_ROWS_PER_SHEET = 1000


class XlsxParser:
    """Convert every worksheet into a ``## Sheet: <name>`` markdown table."""

    def parse(self, path: Path) -> ParsedDocument:
        try:
            workbook = load_workbook(str(path), read_only=True, data_only=True)
        except Exception as exc:
            raise ParseError(f"cannot read XLSX {path.name!r}: {exc}") from exc

        warnings: list[str] = []
        sections: list[str] = []
        for sheet in workbook.worksheets:
            rows: list[list[str]] = []
            truncated = False
            for index, row in enumerate(sheet.iter_rows(values_only=True)):
                if index >= _MAX_ROWS_PER_SHEET:
                    truncated = True
                    break
                cells = [_format_cell(value) for value in row]
                if any(cells):
                    rows.append(cells)
            if truncated:
                warnings.append(
                    f"sheet {sheet.title!r} truncated at {_MAX_ROWS_PER_SHEET} rows"
                )
            if not rows:
                continue
            width = max(len(row) for row in rows)
            rows = [row + [""] * (width - len(row)) for row in rows]
            lines = [f"## Sheet: {sheet.title}"]
            lines.append("| " + " | ".join(rows[0]) + " |")
            lines.append("|" + " --- |" * width)
            for row in rows[1:]:
                lines.append("| " + " | ".join(row) + " |")
            sections.append("\n".join(lines))
        workbook.close()
        if not sections:
            warnings.append("workbook contains no non-empty sheets")
        return ParsedDocument(
            text_markdown="\n\n".join(sections).strip(), warnings=warnings
        )


def _format_cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return _clean_cell(str(value))
