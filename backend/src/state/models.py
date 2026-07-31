"""Pydantic state models for the research graph.

Everything that flows through the graph is a Pydantic model so that the
checkpointed state stays typed and self-documenting.  The top-level
``GraphState`` is used directly as the LangGraph state schema; fields that
are written by parallel branches use reducer functions (``Annotated``).
"""
from __future__ import annotations

import operator
from datetime import datetime, timezone
from enum import Enum
from typing import Annotated, Literal, Optional

from pydantic import BaseModel, Field


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def merge_unique(existing: list[str], new: list[str]) -> list[str]:
    """Reducer: append-only list that keeps first occurrence order, no dupes."""
    return list(dict.fromkeys([*existing, *new]))


# ---------------------------------------------------------------------------
# Documents & chunks
# ---------------------------------------------------------------------------
class DocKind(str, Enum):
    """Nature of a source document, parsed from its header metadata."""

    PRODUCT_SPEC = "product_spec"          # 产品能力说明
    TECH_WHITEPAPER = "tech_whitepaper"    # 技术白皮书
    INDEPENDENT_TEST = "independent_test"  # 独立实验室评测
    COMMERCIAL_TERMS = "commercial_terms"  # 商业条款
    WEB_PAGE = "web_page"                  # internet search result, crawled
    UNKNOWN = "unknown"


_DOC_KIND_BY_HEADER = {
    "产品能力说明": DocKind.PRODUCT_SPEC,
    "技术白皮书": DocKind.TECH_WHITEPAPER,
    "独立实验室评测": DocKind.INDEPENDENT_TEST,
    "商业条款摘要": DocKind.COMMERCIAL_TERMS,
    "商业条款": DocKind.COMMERCIAL_TERMS,
}


def doc_kind_from_header(raw: str) -> DocKind:
    return _DOC_KIND_BY_HEADER.get(raw.strip(), DocKind.UNKNOWN)


class SectionSpan(BaseModel):
    """A heading-delimited section of a document (used for citation location)."""

    heading_path: str
    start: int  # char offset into Document.normalized_text
    end: int


class Document(BaseModel):
    source_id: str
    file: str
    path: str
    title: str = ""
    doc_version: str = ""
    published_date: str = ""
    effective_date: str = ""
    doc_kind: DocKind = DocKind.UNKNOWN
    doc_kind_raw: str = ""
    raw_text: str
    normalized_text: str
    sections: list[SectionSpan] = []


class SourceFailure(BaseModel):
    """A document that could not be read/parsed (partial-failure record)."""

    source_id: str
    file: str
    error: str


class Chunk(BaseModel):
    chunk_id: str
    source_id: str
    file: str
    heading_path: str
    text: str          # normalized text of the chunk
    start: int         # offset into Document.normalized_text
    end: int


# ---------------------------------------------------------------------------
# Planning / research
# ---------------------------------------------------------------------------
class SubTask(BaseModel):
    task_id: str
    question: str
    rationale: str = ""


class ClaimType(str, Enum):
    FACT = "fact"
    INFERENCE = "inference"
    CONFLICT = "conflict"
    INSUFFICIENT = "insufficient_evidence"


class Citation(BaseModel):
    source_id: str
    file: str
    location: str = ""      # heading path inside the source document
    excerpt: str            # must be an exact contiguous substring (mod whitespace)
    verified: bool = False


class Claim(BaseModel):
    claim_id: str
    type: ClaimType
    statement: str
    citations: list[Citation] = []
    task_id: str = ""       # originating research subtask ("" for derived claims)


class BranchResult(BaseModel):
    """Outcome of one parallel research branch."""

    task_id: str
    question: str
    status: Literal["done", "failed"] = "done"
    claims: list[Claim] = []
    limitations: list[str] = []
    evidence_chunk_ids: list[str] = []   # retrieved snippet ids (for drafting)
    error: Optional[str] = None


# ---------------------------------------------------------------------------
# Review / final report
# ---------------------------------------------------------------------------
class HumanFeedback(BaseModel):
    action: Literal["approve", "reject"]
    feedback: str = ""


class TraceEntry(BaseModel):
    node: str
    started_at: datetime = Field(default_factory=utcnow)
    ended_at: Optional[datetime] = None
    status: Literal["ok", "error"] = "ok"
    detail: str = ""
    error: Optional[str] = None


FinalStatus = Literal["completed", "partial", "failed", "waiting_review", "running"]


# ---------------------------------------------------------------------------
# Top-level graph state
# ---------------------------------------------------------------------------
class GraphState(BaseModel):
    """LangGraph state schema (checkpointed after every super-step)."""

    # Inputs
    question: str = ""
    documents_input: list[str] = []   # directory or list of markdown files
    thread_id: str = ""
    use_internet: bool = False        # opt-in: extend the corpus with web sources
    index_namespace: str = ""         # retrieval-index namespace (default: thread_id)

    # load_documents / chunk_documents / build_index
    documents: list[Document] = []
    failed_sources: Annotated[list[SourceFailure], operator.add] = []
    chunks: list[Chunk] = []
    index_ready: bool = False
    use_prebuilt_index: bool = False
    prebuilt_index_name: str = ""

    # planner / parallel research (fan-out via Send)
    subtasks: list[SubTask] = []
    branch_results: Annotated[list[BranchResult], operator.add] = []

    # merge / conflict detection
    merged_claims: list[Claim] = []

    # citation + quality verification
    citation_issues: list[str] = []
    quality_issues: list[str] = []
    revision_count: int = 0           # automatic revisions (hard limit: 1)
    human_revision_count: int = 0     # human-requested revisions

    # draft / review
    report_claims: list[Claim] = []
    report_markdown: str = ""
    human_feedback: Optional[HumanFeedback] = None

    # bookkeeping
    status: FinalStatus = "running"
    limitations: Annotated[list[str], merge_unique] = []
    error: Optional[str] = None
    trace: Annotated[list[TraceEntry], operator.add] = []


class ResearchInput(BaseModel):
    """Payload carried by each ``Send`` into a research branch."""

    subtask: SubTask
    question: str
    chunks: list[Chunk]
    documents: list[Document]
    thread_id: str = ""
    index_namespace: str = ""
