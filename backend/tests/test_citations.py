"""Deterministic citation verification tests."""
from __future__ import annotations

from src.documents import load_documents
from src.retrieval.chunking import chunk_document
from src.state.models import Citation, Claim, ClaimType
from src.verification.citations import CitationVerifier


def _verifier(docs_dir):
    docs, failures = load_documents([str(docs_dir)])
    assert not failures
    chunks = [c for d in docs for c in chunk_document(d)]
    return CitationVerifier(docs, chunks), docs


def test_exact_substring_verified(docs_dir):
    verifier, _ = _verifier(docs_dir)
    citation = Citation(
        source_id="DOC-A",
        file="a-product.md",
        location="",
        excerpt="Business edition targets monthly availability 99.9% as a goal.",
    )
    fixed, issues = verifier.verify_citation(citation)
    assert fixed.verified is True
    assert fixed.location.endswith("1. Availability")
    assert issues == []


def test_whitespace_normalization_allowed(docs_dir):
    verifier, _ = _verifier(docs_dir)
    # same text, different whitespace/newlines — must still verify
    excerpt = "Business edition targets\n   monthly availability\t\t99.9%   as a goal."
    citation = Citation(
        source_id="DOC-A", file="a-product.md", location="", excerpt=excerpt
    )
    fixed, _ = verifier.verify_citation(citation)
    assert fixed.verified is True


def test_fabricated_excerpt_rejected(docs_dir):
    verifier, _ = _verifier(docs_dir)
    citation = Citation(
        source_id="DOC-A",
        file="a-product.md",
        location="",
        excerpt="Business edition guarantees monthly availability 99.99%.",
    )
    fixed, issues = verifier.verify_citation(citation)
    assert fixed.verified is False
    assert any("NOT an exact substring" in i for i in issues)


def test_unknown_source_rejected(docs_dir):
    verifier, _ = _verifier(docs_dir)
    citation = Citation(
        source_id="DOC-ZZZ", file="nope.md", location="", excerpt="anything"
    )
    fixed, issues = verifier.verify_citation(citation)
    assert fixed.verified is False
    assert any("unknown source_id" in i for i in issues)


def test_wrong_location_corrected(docs_dir):
    verifier, _ = _verifier(docs_dir)
    citation = Citation(
        source_id="DOC-B",
        file="b-commercial.md",
        location="9. Nonexistent Section",
        excerpt="Business monthly availability commitment is 99.5%.",
    )
    fixed, issues = verifier.verify_citation(citation)
    assert fixed.verified is True
    assert fixed.location.endswith("3. Service Levels")
    assert any("corrected" in i for i in issues)


def test_verify_claims_marks_each_citation(docs_dir):
    verifier, _ = _verifier(docs_dir)
    claim = Claim(
        claim_id="t1",
        type=ClaimType.CONFLICT,
        statement="x",
        citations=[
            Citation(source_id="DOC-A", file="a-product.md",
                     excerpt="Business includes SAML SSO by default in this spec."),
            Citation(source_id="DOC-A", file="a-product.md",
                     excerpt="fabricated sentence not in document"),
        ],
    )
    claims, issues = verifier.verify_claims([claim])
    assert claims[0].citations[0].verified is True
    assert claims[0].citations[1].verified is False
    assert issues
