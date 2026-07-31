"""Tests for app.services.parsing: one fixture file per supported format."""
from __future__ import annotations

import io
import shutil
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from app.services.parsing import (
    ParseError,
    ParseUnsupported,
    extension_allowed,
    parse_document,
    verify_bytes,
)


# ---------------------------------------------------------------------------
# In-code fixture builders
# ---------------------------------------------------------------------------
def make_pdf_bytes(text: str = "Hello PDF world") -> bytes:
    """A minimal but fully valid one-page PDF with an extractable text layer."""
    stream = f"BT /F1 24 Tf 72 720 Td ({text}) Tj ET".encode()
    objects = [
        b"<</Type/Catalog/Pages 2 0 R>>",
        b"<</Type/Pages/Kids[3 0 R]/Count 1>>",
        b"<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]"
        b"/Resources<</Font<</F1 4 0 R>>>>/Contents 5 0 R>>",
        b"<</Type/Font/Subtype/Type1/BaseFont/Helvetica>>",
        b"<</Length " + str(len(stream)).encode() + b">>\nstream\n" + stream + b"\nendstream",
    ]
    out = io.BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = [0]
    for i, body in enumerate(objects, start=1):
        offsets.append(out.tell())
        out.write(f"{i} 0 obj\n".encode() + body + b"\nendobj\n")
    xref_pos = out.tell()
    out.write(f"xref\n0 {len(objects) + 1}\n".encode())
    out.write(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        out.write(f"{off:010d} 00000 n \n".encode())
    out.write(
        f"trailer\n<</Size {len(objects) + 1}/Root 1 0 R>>\nstartxref\n{xref_pos}\n%%EOF".encode()
    )
    return out.getvalue()


def make_docx_bytes() -> bytes:
    from docx import Document as DocxDocument
    from docx.shared import Pt  # noqa: F401  (ensures full docx feature set)

    doc = DocxDocument()
    doc.add_heading("Quarterly Report", level=1)
    doc.add_paragraph("Revenue grew steadily across all regions.")
    doc.add_heading("Details", level=2)
    doc.add_paragraph("Enterprise deals drove the increase.")
    out = io.BytesIO()
    doc.save(out)
    return out.getvalue()


def make_xlsx_bytes() -> bytes:
    from openpyxl import Workbook

    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Revenue"
    sheet.append(["Region", "Q1", "Q2"])
    sheet.append(["EMEA", 10, 12])
    sheet.append(["AMER", 8, 9])
    out = io.BytesIO()
    workbook.save(out)
    return out.getvalue()


def make_png_bytes() -> bytes:
    image = Image.new("RGB", (200, 60), color="white")
    ImageDraw.Draw(image).text((10, 20), "hello", fill="black")
    out = io.BytesIO()
    image.save(out, format="PNG")
    return out.getvalue()


CSV_TEXT = "name,role\nAda,engineer\nGrace,scientist\n"
HTML_TEXT = (
    "<html><head><title>t</title><script>alert(1)</script></head>"
    "<body><article><h1>Launch Notes</h1><p>The rocket launched on time.</p></article></body></html>"
)
MD_TEXT = "# Alpha\n\nFirst paragraph.\n\n## Beta\n\nSecond paragraph.\n"
TXT_TEXT = "plain text body with several words\n"


def _write(tmp_path: Path, name: str, data: bytes | str) -> Path:
    path = tmp_path / name
    if isinstance(data, str):
        path.write_text(data, encoding="utf-8")
    else:
        path.write_bytes(data)
    return path


# ---------------------------------------------------------------------------
# Per-format parsing
# ---------------------------------------------------------------------------
def test_parse_pdf(tmp_path: Path) -> None:
    path = _write(tmp_path, "report.pdf", make_pdf_bytes())
    parsed = parse_document(path, "application/pdf", "report.pdf")
    assert "Hello PDF world" in parsed.text_markdown
    assert parsed.page_count == 1


def test_parse_docx(tmp_path: Path) -> None:
    path = _write(tmp_path, "report.docx", make_docx_bytes())
    parsed = parse_document(path, "application/vnd.openxmlformats-officedocument.wordprocessingml.document", "report.docx")
    assert "# Quarterly Report" in parsed.text_markdown
    assert "## Details" in parsed.text_markdown
    assert "Revenue grew steadily" in parsed.text_markdown


def test_parse_markdown(tmp_path: Path) -> None:
    path = _write(tmp_path, "notes.md", MD_TEXT)
    parsed = parse_document(path, "text/markdown", "notes.md")
    assert parsed.text_markdown.startswith("# Alpha")
    assert "## Beta" in parsed.text_markdown


def test_parse_text(tmp_path: Path) -> None:
    path = _write(tmp_path, "notes.txt", TXT_TEXT)
    parsed = parse_document(path, "text/plain", "notes.txt")
    assert "plain text body" in parsed.text_markdown


def test_parse_csv_to_markdown_table(tmp_path: Path) -> None:
    path = _write(tmp_path, "people.csv", CSV_TEXT)
    parsed = parse_document(path, "text/csv", "people.csv")
    assert "| name | role |" in parsed.text_markdown
    assert "| Ada | engineer |" in parsed.text_markdown
    assert "| --- | --- |" in parsed.text_markdown


def test_parse_xlsx_to_sheet_tables(tmp_path: Path) -> None:
    path = _write(tmp_path, "book.xlsx", make_xlsx_bytes())
    parsed = parse_document(path, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "book.xlsx")
    assert "## Sheet: Revenue" in parsed.text_markdown
    assert "| Region | Q1 | Q2 |" in parsed.text_markdown
    assert "| EMEA | 10 | 12 |" in parsed.text_markdown


def test_parse_html_sanitized_and_extracted(tmp_path: Path) -> None:
    path = _write(tmp_path, "page.html", HTML_TEXT)
    parsed = parse_document(path, "text/html", "page.html")
    assert "Launch Notes" in parsed.text_markdown
    assert "rocket launched" in parsed.text_markdown
    assert "alert" not in parsed.text_markdown  # script stripped by bleach


# ---------------------------------------------------------------------------
# Images / OCR
# ---------------------------------------------------------------------------
@pytest.mark.skipif(shutil.which("tesseract") is None, reason="tesseract binary not installed")
def test_parse_image_ocr(tmp_path: Path) -> None:
    path = _write(tmp_path, "hello.png", make_png_bytes())
    parsed = parse_document(path, "image/png", "hello.png")
    assert isinstance(parsed.text_markdown, str)


@pytest.mark.skipif(shutil.which("tesseract") is not None, reason="tesseract is installed here")
def test_parse_image_without_tesseract_raises_unsupported(tmp_path: Path) -> None:
    path = _write(tmp_path, "hello.png", make_png_bytes())
    with pytest.raises(ParseUnsupported, match="tesseract"):
        parse_document(path, "image/png", "hello.png")


# ---------------------------------------------------------------------------
# Dispatch & magic-byte verification
# ---------------------------------------------------------------------------
def test_extension_allowlist() -> None:
    assert extension_allowed("a.PDF")
    assert extension_allowed("b.md")
    assert not extension_allowed("c.exe")
    assert not extension_allowed("no_extension")


def test_magic_mismatch_rejected(tmp_path: Path) -> None:
    # PNG bytes masquerading as a PDF must be rejected.
    path = _write(tmp_path, "fake.pdf", make_png_bytes())
    with pytest.raises(ParseError, match="looks like"):
        parse_document(path, "application/pdf", "fake.pdf")


def test_magic_missing_signature_rejected(tmp_path: Path) -> None:
    path = _write(tmp_path, "fake.pdf", b"not a real pdf at all")
    with pytest.raises(ParseError, match="no recognizable"):
        parse_document(path, "application/pdf", "fake.pdf")


def test_verify_bytes_text_formats_pass() -> None:
    verify_bytes(MD_TEXT.encode(), "notes.md")
    verify_bytes(CSV_TEXT.encode(), "people.csv")
    with pytest.raises(ParseError):
        verify_bytes(make_png_bytes(), "fake.pdf")


def test_unsupported_extension_rejected(tmp_path: Path) -> None:
    path = _write(tmp_path, "evil.exe", b"MZ\x90\x00")
    with pytest.raises(ParseUnsupported):
        parse_document(path, "application/octet-stream", "evil.exe")
