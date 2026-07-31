"""DOCX parsing via python-docx, preserving heading structure as markdown."""
from __future__ import annotations

import re
from pathlib import Path

from docx import Document as DocxDocument

from .base import ParseError, ParsedDocument

_HEADING_STYLE = re.compile(r"^Heading (\d)$", re.IGNORECASE)


class DocxParser:
    """Convert a .docx into markdown-ish text.

    ``Heading N`` paragraph styles become ATX headings, list items become
    bullets, and tables become markdown tables.
    """

    def parse(self, path: Path) -> ParsedDocument:
        try:
            doc = DocxDocument(str(path))
        except Exception as exc:
            raise ParseError(f"cannot read DOCX {path.name!r}: {exc}") from exc

        lines: list[str] = []
        for block in _iter_blocks(doc):
            kind = block[0]
            if kind == "paragraph":
                para = block[1]
                text = para.text.strip()
                if not text:
                    continue
                style = (para.style.name or "") if para.style is not None else ""
                heading = _HEADING_STYLE.match(style)
                if heading:
                    level = min(int(heading.group(1)), 6)
                    lines.append(f"{'#' * level} {text}")
                elif style.lower().startswith("list"):
                    lines.append(f"- {text}")
                else:
                    lines.append(text)
            else:  # table
                lines.append(_table_to_markdown(block[1]))

        return ParsedDocument(text_markdown="\n\n".join(lines).strip())


def _iter_blocks(doc: DocxDocument):
    """Yield ("paragraph", Paragraph) / ("table", Table) in document order."""
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    body = doc.element.body
    for child in body.iterchildren():
        if child.tag.endswith("}p"):
            yield ("paragraph", Paragraph(child, doc))
        elif child.tag.endswith("}tbl"):
            yield ("table", Table(child, doc))


def _table_to_markdown(table) -> str:
    rows = [
        [cell.text.strip().replace("|", "\\|") for cell in row.cells]
        for row in table.rows
    ]
    if not rows:
        return ""
    width = max(len(row) for row in rows)
    rows = [row + [""] * (width - len(row)) for row in rows]
    lines = ["| " + " | ".join(rows[0]) + " |"]
    lines.append("|" + " --- |" * width)
    for row in rows[1:]:
        lines.append("| " + " | ".join(row) + " |")
    return "\n".join(lines)
