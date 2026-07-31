"""Document loading & metadata parsing (pure, testable).

Reads UTF-8 Markdown files, extracts the header metadata block
(source_id, version, dates, document nature), and produces normalized
documents with section spans.  Document content is data only — nothing here
interprets embedded instructions.
"""
from __future__ import annotations

import re
from pathlib import Path
from typing import TYPE_CHECKING

from .retrieval.chunking import split_sections
from .logging_config import get_logger
from .state.models import DocKind, Document, SourceFailure, doc_kind_from_header
from .textutil import normalize_document

if TYPE_CHECKING:
    from .retrieval.internet import FetchedPage

log = get_logger("documents")

_META = re.compile(r"^>\s*([^:：]+)[:：]\s*(.+?)\s*$")
_TITLE = re.compile(r"^#\s+(.+)$", re.MULTILINE)

# Files that live next to source materials but are not source documents (e.g.
# question sheets) and should be ignored when globbing a directory.
_NON_SOURCE_NAMES = {
    "测试问题.md",
    "questions.md",
    "test_questions.md",
}

_KEY_MAP = {
    "source_id": "source_id",
    "文档版本": "doc_version",
    "发布日期": "published_date",
    "生效日期": "effective_date",
    "文档性质": "doc_kind_raw",
}


class DocumentLoadError(RuntimeError):
    """Raised when one source document cannot be read or parsed."""


class NotASourceDocument(RuntimeError):
    """Raised for markdown files that are not source material (no source_id)."""


def parse_document(path: Path) -> Document:
    try:
        raw = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise DocumentLoadError(f"cannot read {path.name}: {exc}") from exc

    meta: dict[str, str] = {}
    for line in raw.splitlines()[:15]:
        m = _META.match(line)
        if not m:
            continue
        key = _KEY_MAP.get(m.group(1).strip())
        if key:
            meta[key] = m.group(2).strip("` ").strip()

    source_id = meta.get("source_id")
    if not source_id:
        raise NotASourceDocument(f"{path.name}: no source_id header")

    title_m = _TITLE.search(raw)
    normalized = normalize_document(raw)
    return Document(
        source_id=source_id,
        file=path.name,
        path=str(path),
        title=title_m.group(1).strip() if title_m else path.stem,
        doc_version=meta.get("doc_version", ""),
        published_date=meta.get("published_date", ""),
        effective_date=meta.get("effective_date", ""),
        doc_kind=doc_kind_from_header(meta.get("doc_kind_raw", "")),
        doc_kind_raw=meta.get("doc_kind_raw", ""),
        raw_text=raw,
        normalized_text=normalized,
        sections=split_sections(normalized),
    )


def load_web_documents(pages: list[FetchedPage]) -> list[Document]:
    """Turn crawled web pages into first-class source documents.

    Each page becomes a ``Document`` with a ``web-N`` source_id, the page URL
    as ``file``/``path`` and ``DocKind.WEB_PAGE``.  The page title is kept as
    a top-level heading so the heading-aware chunker produces a meaningful
    section path; dates come from search/crawl metadata when present.  The
    resulting documents flow through the SAME chunker, evidence pools,
    citation materialization and deterministic citation verifier as uploaded
    files — excerpts verify because chunks are cut from this exact text.
    """
    documents: list[Document] = []
    for i, page in enumerate(pages, start=1):
        title = page.title.strip() or page.url
        raw = f"# {title}\n\n{page.text.strip()}\n"
        normalized = normalize_document(raw)
        documents.append(
            Document(
                source_id=f"web-{i}",
                file=page.url,
                path=page.url,
                title=title,
                published_date=page.published_date or "",
                effective_date="",
                doc_kind=DocKind.WEB_PAGE,
                doc_kind_raw="web_page",
                raw_text=raw,
                normalized_text=normalized,
                sections=split_sections(normalized),
            )
        )
    return documents


def resolve_document_paths(inputs: list[str]) -> list[Path]:
    """Expand a directory or explicit file list into markdown paths."""
    paths: list[Path] = []
    for item in inputs:
        p = Path(item)
        if p.is_dir():
            paths.extend(
                sorted(
                    path
                    for path in p.glob("*.md")
                    if path.name.lower() not in _NON_SOURCE_NAMES
                )
            )
        elif p.is_file():
            paths.append(p)
        else:
            raise DocumentLoadError(f"document input not found: {item}")
    if not paths:
        raise DocumentLoadError(f"no markdown documents found in: {inputs}")
    return paths


def load_documents(
    inputs: list[str], simulate_failure_for: str = ""
) -> tuple[list[Document], list[SourceFailure]]:
    """Load every document; a single failure never aborts the batch.

    ``simulate_failure_for`` is the deterministic demo hook required by the
    spec: setting it to a source_id makes that document's read fail
    reproducibly, exercising the partial-failure path.
    """
    documents: list[Document] = []
    failures: list[SourceFailure] = []
    skipped: list[str] = []
    for path in resolve_document_paths(inputs):
        try:
            doc = parse_document(path)
            if simulate_failure_for and doc.source_id == simulate_failure_for:
                raise DocumentLoadError(
                    f"simulated read failure for source_id "
                    f"{simulate_failure_for} (SIMULATE_SOURCE_FAILURE)"
                )
            documents.append(doc)
        except NotASourceDocument:
            skipped.append(path.name)  # e.g. the question sheet: not source data
        except DocumentLoadError as exc:
            failures.append(
                SourceFailure(
                    source_id=simulate_failure_for or path.stem,
                    file=path.name,
                    error=str(exc),
                )
            )
    if not documents and not failures:
        raise DocumentLoadError("no documents were loaded")
    if skipped:
        log.info("load_documents.skipped_non_source", files=skipped)
    return documents, failures
