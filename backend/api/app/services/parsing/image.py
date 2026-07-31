"""Image parsing via OCR (pytesseract)."""
from __future__ import annotations

import shutil
from pathlib import Path

from PIL import Image

from .base import ParseError, ParseUnsupported, ParsedDocument

_TESSERACT_HINT = (
    "tesseract OCR binary not found on PATH; install Tesseract OCR "
    "(https://github.com/tesseract-ocr/tesseract) to enable image ingestion"
)


class ImageParser:
    """OCR an image (png/jpg/jpeg/tiff/bmp/webp) into plain text."""

    def parse(self, path: Path) -> ParsedDocument:
        if shutil.which("tesseract") is None:
            raise ParseUnsupported(_TESSERACT_HINT)
        import pytesseract

        try:
            with Image.open(path) as image:
                text = pytesseract.image_to_string(image)
        except pytesseract.TesseractNotFoundError as exc:
            raise ParseUnsupported(_TESSERACT_HINT) from exc
        except ParseUnsupported:
            raise
        except Exception as exc:
            raise ParseError(f"OCR failed for {path.name!r}: {exc}") from exc
        warnings: list[str] = []
        if not text.strip():
            warnings.append("OCR produced no text; the image may contain no text")
        return ParsedDocument(text_markdown=text.strip(), warnings=warnings)
