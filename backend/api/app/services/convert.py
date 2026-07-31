"""Deterministic document/report conversion: no LLM involved.

Supported pipelines:
  markdown -> html   (markdown lib, embedded stylesheet)
  markdown -> docx   (python-docx, headings/lists/tables best-effort)
  markdown -> pdf    (pandoc if the binary exists, else weasyprint if installed)
  csv/xlsx -> markdown (via the parsing services)
  html -> markdown   (trafilatura)
Anything unavailable raises :class:`ConversionUnsupported` with a clear
message; routers translate that to HTTP 422.
"""
from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path

import structlog

logger = structlog.get_logger(__name__)

HTML_STYLESHEET = """
body { font-family: -apple-system, 'Segoe UI', Roboto, sans-serif; max-width: 860px;
       margin: 2rem auto; padding: 0 1rem; line-height: 1.65; color: #1a1a2e; }
h1, h2, h3 { line-height: 1.25; } code { background: #f1f5f9; padding: 0.1em 0.35em;
border-radius: 4px; } pre { background: #f1f5f9; padding: 1rem; border-radius: 8px;
overflow-x: auto; } blockquote { border-left: 3px solid #6366f1; margin-left: 0;
padding-left: 1rem; color: #475569; } table { border-collapse: collapse; width: 100%; }
th, td { border: 1px solid #e2e8f0; padding: 0.4rem 0.6rem; text-align: left; }
"""


class ConversionUnsupported(RuntimeError):
    """The requested conversion needs a tool that is not installed."""


def markdown_to_html(markdown_text: str, title: str = "Document") -> str:
    import markdown

    body = markdown.markdown(
        markdown_text, extensions=["extra", "tables", "fenced_code", "toc"]
    )
    return (
        "<!DOCTYPE html>\n<html><head><meta charset='utf-8'>"
        f"<title>{title}</title><style>{HTML_STYLESHEET}</style>"
        f"</head><body>{body}</body></html>"
    )


def markdown_to_docx(markdown_text: str, title: str = "Document") -> bytes:
    """Best-effort markdown → DOCX (headings, paragraphs, bullets, tables)."""
    import io

    from docx import Document as DocxDocument

    doc = DocxDocument()
    doc.add_heading(title, level=0)
    lines = markdown_text.splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        stripped = line.strip()
        if not stripped:
            i += 1
            continue
        if stripped.startswith("#"):
            level = min(len(stripped) - len(stripped.lstrip("#")), 4)
            doc.add_heading(stripped.lstrip("#").strip(), level=level)
        elif stripped.startswith(("- ", "* ")):
            doc.add_paragraph(stripped[2:].strip(), style="List Bullet")
        elif stripped.startswith("> "):
            doc.add_paragraph(stripped[2:].strip(), style="Intense Quote")
        elif stripped.startswith("|") and i + 1 < len(lines) and set(lines[i + 1].strip()) <= set("|-: "):
            # Pipe table: header row, separator, then data rows.
            headers = [c.strip() for c in stripped.strip("|").split("|")]
            rows: list[list[str]] = []
            i += 2
            while i < len(lines) and lines[i].strip().startswith("|"):
                rows.append([c.strip() for c in lines[i].strip().strip("|").split("|")])
                i += 1
            table = doc.add_table(rows=1 + len(rows), cols=len(headers))
            table.style = "Table Grid"
            for col, header in enumerate(headers):
                table.rows[0].cells[col].text = header
            for r, row in enumerate(rows, start=1):
                for col in range(min(len(headers), len(row))):
                    table.rows[r].cells[col].text = row[col]
            continue
        else:
            doc.add_paragraph(stripped)
        i += 1
    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


def markdown_to_pdf(markdown_text: str, title: str = "Document") -> bytes:
    """Markdown → PDF via pandoc (preferred) or weasyprint."""
    pandoc = shutil.which("pandoc")
    if pandoc:
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "input.md"
            out = Path(tmp) / "output.pdf"
            src.write_text(markdown_text, encoding="utf-8")
            subprocess.run(  # noqa: S603 — fixed args, no shell
                [pandoc, str(src), "-o", str(out), "--metadata", f"title={title}"],
                check=True,
                capture_output=True,
                timeout=120,
            )
            return out.read_bytes()
    try:
        import weasyprint  # type: ignore
    except ImportError as exc:
        raise ConversionUnsupported(
            "PDF export requires pandoc or weasyprint; neither is installed"
        ) from exc
    html = markdown_to_html(markdown_text, title)
    return weasyprint.HTML(string=html).write_pdf()


def convert_markdown(markdown_text: str, target_format: str, title: str) -> tuple[bytes, str, str]:
    """Convert markdown to ``target_format``; returns ``(data, extension, content_type)``."""
    if target_format == "markdown":
        return markdown_text.encode("utf-8"), ".md", "text/markdown; charset=utf-8"
    if target_format == "html":
        return (
            markdown_to_html(markdown_text, title).encode("utf-8"),
            ".html",
            "text/html; charset=utf-8",
        )
    if target_format == "docx":
        return (
            markdown_to_docx(markdown_text, title),
            ".docx",
            "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )
    if target_format == "pdf":
        return markdown_to_pdf(markdown_text, title), ".pdf", "application/pdf"
    raise ConversionUnsupported(f"unsupported target format: {target_format!r}")
