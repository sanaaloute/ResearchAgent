"""Document loading & metadata parsing tests."""
from __future__ import annotations

import pytest

from src.documents import DocumentLoadError, load_documents
from src.state.models import DocKind


def test_metadata_parsed(docs_dir):
    docs, failures = load_documents([str(docs_dir)])
    assert not failures
    by_id = {d.source_id: d for d in docs}
    a = by_id["DOC-A"]
    assert a.doc_kind is DocKind.PRODUCT_SPEC
    assert a.published_date == "2026-03-15"
    assert a.title == "Product Capability Spec"
    b = by_id["DOC-B"]
    assert b.doc_kind is DocKind.COMMERCIAL_TERMS
    assert b.effective_date == "2026-06-01"
    assert b.sections  # section spans computed


def test_simulated_failure_is_partial(docs_dir):
    docs, failures = load_documents([str(docs_dir)], simulate_failure_for="DOC-A")
    assert len(docs) == 1
    assert len(failures) == 1
    assert failures[0].source_id == "DOC-A"
    assert "simulated read failure" in failures[0].error


def test_missing_directory_raises(tmp_path):
    with pytest.raises(DocumentLoadError):
        load_documents([str(tmp_path / "nope")])
