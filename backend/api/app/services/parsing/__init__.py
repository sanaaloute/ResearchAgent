"""Format-dispatching document parser.

``parse_document`` selects a parser from the file extension and cross-checks
the declared type against the detected magic bytes (``filetype``).  A
mismatch between the declared extension/content-type and the detected binary
signature is rejected with :class:`ParseError`.
"""
from __future__ import annotations

from pathlib import Path

import filetype
import structlog

from .base import ParseError, ParseUnsupported, ParsedDocument, Parser
from .csv import CsvParser
from .docx import DocxParser
from .html import HtmlParser
from .image import ImageParser
from .markdown import MarkdownParser
from .pdf import PdfParser
from .text import TextParser
from .xlsx import XlsxParser

logger = structlog.get_logger(__name__)

__all__ = [
    "ParseError",
    "ParseUnsupported",
    "ParsedDocument",
    "Parser",
    "SUPPORTED_EXTENSIONS",
    "extension_allowed",
    "parse_document",
    "verify_bytes",
    "verify_magic_bytes",
]

# Text-like formats carry no reliable magic bytes: filetype detects nothing,
# so detection is skipped for them.  Binary formats map to the set of
# acceptable detected filetype extensions.
_FORMATS: dict[str, tuple[Parser, frozenset[str] | None]] = {
    "pdf": (PdfParser(), frozenset({"pdf"})),
    "docx": (DocxParser(), frozenset({"docx", "zip"})),
    "md": (MarkdownParser(), None),
    "txt": (TextParser(), None),
    "csv": (CsvParser(), None),
    "xlsx": (XlsxParser(), frozenset({"xlsx", "zip"})),
    "html": (HtmlParser(), None),
    "png": (ImageParser(), frozenset({"png"})),
    "jpg": (ImageParser(), frozenset({"jpg"})),
    "jpeg": (ImageParser(), frozenset({"jpg", "jpeg"})),
    "tiff": (ImageParser(), frozenset({"tif", "tiff"})),
    "bmp": (ImageParser(), frozenset({"bmp"})),
    "webp": (ImageParser(), frozenset({"webp"})),
}

SUPPORTED_EXTENSIONS: tuple[str, ...] = tuple(_FORMATS)


def extension_allowed(filename: str) -> bool:
    """Whether the filename's extension is in the ingestion allowlist."""
    return Path(filename).suffix.lower().lstrip(".") in _FORMATS


def _check_detected(detected_extension: str | None, extension: str, label: str) -> None:
    expected = _FORMATS[extension][1]
    if expected is None:
        return  # text-like format: no reliable signature to check
    if detected_extension is None:
        raise ParseError(
            f"{label} declares .{extension} but has no recognizable "
            f"{extension} signature (corrupt or mislabeled file)"
        )
    if detected_extension not in expected:
        raise ParseError(
            f"{label} declares .{extension} but its content looks "
            f"like .{detected_extension}"
        )


def verify_magic_bytes(path: Path, extension: str) -> None:
    """Reject files whose detected binary type contradicts the extension."""
    detected = filetype.guess(str(path))
    _check_detected(detected.extension if detected else None, extension, f"file {path.name!r}")


def verify_bytes(data: bytes, filename: str) -> None:
    """Magic-byte sniffing for in-memory upload bytes.

    Text-like formats (md/txt/csv/html) carry no signature and always pass;
    binary formats must detect as the declared type.
    """
    extension = Path(filename).suffix.lower().lstrip(".")
    if extension not in _FORMATS:
        raise ParseUnsupported(f"unsupported file type .{extension or '(none)'}")
    detected = filetype.guess(data)
    _check_detected(detected.extension if detected else None, extension, f"file {filename!r}")


def parse_document(path: str | Path, content_type: str, filename: str) -> ParsedDocument:
    """Parse ``path`` dispatching on extension, verified by magic bytes.

    ``content_type`` is informational (logged); the extension plus the binary
    signature are authoritative.  Raises :class:`ParseError` on any failure.
    """
    file_path = Path(path)
    extension = Path(filename).suffix.lower().lstrip(".")
    parser_entry = _FORMATS.get(extension)
    if parser_entry is None:
        raise ParseUnsupported(
            f"unsupported file type .{extension or '(none)'} for {filename!r}; "
            f"supported: {', '.join(SUPPORTED_EXTENSIONS)}"
        )
    parser, _ = parser_entry
    verify_magic_bytes(file_path, extension)
    logger.info(
        "parsing_document",
        filename=filename,
        extension=extension,
        content_type=content_type,
    )
    parsed = parser.parse(file_path)
    for warning in parsed.warnings:
        logger.warning("parse_warning", filename=filename, warning=warning)
    return parsed
