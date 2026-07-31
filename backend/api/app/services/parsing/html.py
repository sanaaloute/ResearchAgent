"""HTML parsing: trafilatura extraction + bleach sanitization."""
from __future__ import annotations

import re
from pathlib import Path

import bleach
import trafilatura

from .base import ParseError, ParsedDocument
from .text import _read_text

# Tags allowed to survive sanitization before text extraction.
_ALLOWED_TAGS = [
    "a", "abbr", "article", "b", "blockquote", "br", "code", "dd", "div", "dl",
    "dt", "em", "h1", "h2", "h3", "h4", "h5", "h6", "hr", "i", "li", "ol",
    "p", "pre", "section", "span", "strong", "table", "tbody", "td", "th",
    "thead", "tr", "ul",
]
_ALLOWED_ATTRIBUTES = {"a": ["href", "title"]}

_UNWANTED_BLOCKS = re.compile(
    r"<(script|style|head|noscript|template)[^>]*>.*?</\1\s*>",
    re.IGNORECASE | re.DOTALL,
)


def _strip_unwanted(html: str) -> str:
    """Drop script/style/head blocks entirely (tags and contents)."""
    return _UNWANTED_BLOCKS.sub(" ", html)


class HtmlParser:
    """Extract the main content of an HTML document as markdown-ish text.

    Script/style/head blocks are removed, the remainder is sanitized with
    bleach, then trafilatura extracts the main content.
    """

    def parse(self, path: Path) -> ParsedDocument:
        raw = _strip_unwanted(_read_text(path))
        sanitized = bleach.clean(
            raw, tags=_ALLOWED_TAGS, attributes=_ALLOWED_ATTRIBUTES, strip=True
        )
        extracted = trafilatura.extract(
            sanitized,
            output_format="markdown",
            include_links=False,
            include_images=False,
            include_tables=True,
        )
        warnings: list[str] = []
        if not extracted:
            # Fallback: strip all remaining tags to plain text.
            fallback = bleach.clean(sanitized, tags=[], strip=True).strip()
            if not fallback:
                raise ParseError(f"no extractable content in HTML {path.name!r}")
            extracted = fallback
            warnings.append("trafilatura found no main content; used stripped text")
        return ParsedDocument(text_markdown=extracted.strip(), warnings=warnings)
