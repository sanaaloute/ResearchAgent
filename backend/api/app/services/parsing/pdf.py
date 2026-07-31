"""PDF parsing via pypdf."""
from __future__ import annotations

from pathlib import Path

from pypdf import PdfReader

from .base import ParseError, ParsedDocument


class PdfParser:
    """Extract per-page text from a PDF into markdown-ish plain text."""

    def parse(self, path: Path) -> ParsedDocument:
        try:
            reader = PdfReader(str(path))
        except Exception as exc:
            raise ParseError(f"cannot read PDF {path.name!r}: {exc}") from exc
        if reader.is_encrypted:
            try:
                reader.decrypt("")
            except Exception as exc:
                raise ParseError(f"PDF {path.name!r} is encrypted") from exc
        warnings: list[str] = []
        pages: list[str] = []
        for index, page in enumerate(reader.pages):
            try:
                text = page.extract_text() or ""
            except Exception as exc:  # one bad page must not kill the document
                warnings.append(f"page {index + 1}: text extraction failed ({exc})")
                text = ""
            pages.append(text.strip())
        if not any(pages):
            warnings.append("no extractable text layer; the PDF may be scanned images")
        return ParsedDocument(
            text_markdown="\n\n".join(pages).strip(),
            page_count=len(reader.pages),
            warnings=warnings,
        )
