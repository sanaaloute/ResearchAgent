"""Shared fixtures: tiny document corpus, test settings, scripted LLM double.

The ``ScriptedLLM`` double exists ONLY in tests: it lets the graph routing be
exercised deterministically without network access.  The production workflow
always calls the real configured model (see src/llm.py).
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from src.config import Settings
from src.llm import LLMError

DOC_A = """# Product Capability Spec

> source_id: `DOC-A`
> 文档版本：v1.0
> 发布日期：2026-03-15
> 文档性质：产品能力说明

## 1. Availability

Business edition targets monthly availability 99.9% as a goal.

## 2. Identity

Business includes SAML SSO by default in this spec.

## 3. Deployment

No air-gapped deployment is offered.
"""

DOC_B = """# Commercial Terms

> source_id: `DOC-B`
> 文档版本：v2.0
> 生效日期：2026-06-01
> 文档性质：商业条款摘要

## 1. Precedence

For entitlements and formal SLA this document supersedes earlier product specs.

## 2. Entitlements

From the effective date, Business does not include SAML SSO in the base subscription.

## 3. Service Levels

Business monthly availability commitment is 99.5%.
"""


@pytest.fixture()
def docs_dir(tmp_path: Path) -> Path:
    d = tmp_path / "materials"
    d.mkdir()
    (d / "a-product.md").write_text(DOC_A, encoding="utf-8")
    (d / "b-commercial.md").write_text(DOC_B, encoding="utf-8")
    return d


@pytest.fixture()
def test_settings(tmp_path: Path) -> Settings:
    return Settings(
        checkpointer_backend="sqlite",
        sqlite_path=str(tmp_path / "checkpoints.sqlite3"),
        output_dir=str(tmp_path / "outputs"),
        reranker_backend="none",
        llm_base_url="http://127.0.0.1:9/v1",  # unreachable on purpose
        llm_api_key="test",
        llm_model="test-model",
        embedding_base_url="http://127.0.0.1:9/v1",
        embedding_api_key="test",
        embedding_model="test-embedding",
        postgres_uri="postgresql://test:test@localhost:5432/test",
        milvus_uri="http://localhost:19530",
        min_subtasks=2,
        max_subtasks=4,
        retrieval_top_k=4,
        rerank_top_k=3,
    )


class ScriptedLLM:
    """Deterministic LLM double driven by prompt inspection (tests only)."""

    def __init__(self, script: dict[str, Any] | None = None) -> None:
        self.script = script or {}
        self.calls: list[str] = []

    def _resolve(self, system: str, user: str) -> tuple[str, Any]:
        if "PLANNER" in system or "PLANNING AGENT" in system:
            key = "planner"
        elif "RESEARCH branch" in system or "RESEARCH AGENT branch" in system:
            key = "research"
        elif "CONFLICT ANALYST" in system:
            key = "conflict"
        elif "REPORT WRITER" in system or "REPORT WRITING AGENT" in system:
            key = "draft"
        elif "QUALITY REVIEWER" in system:
            key = "quality"
        else:  # pragma: no cover - defensive
            raise LLMError(f"unrecognized prompt: {system[:80]}")
        self.calls.append(key)
        payload = self.script.get(key)
        if callable(payload):
            payload = payload(user)
        if isinstance(payload, Exception):
            raise payload
        if payload is None:
            payload = DEFAULT_SCRIPT[key]
        return key, payload

    def invoke(self, system: str, user: str) -> str:  # pragma: no cover
        raise LLMError("ScriptedLLM only supports invoke_json")

    def invoke_json(self, system: str, user: str, model, retries: int = 1):
        _, payload = self._resolve(system, user)
        return model.model_validate(payload)

    def stream(self, system: str, user: str):
        """Yield the scripted payload as JSON text chunks (streaming path)."""
        _, payload = self._resolve(system, user)
        text = json.dumps(payload, ensure_ascii=False)
        # Split into a few chunks so token events exercise the accumulation.
        step = max(1, len(text) // 3)
        for i in range(0, len(text), step):
            yield text[i : i + step]


DEFAULT_SCRIPT: dict[str, Any] = {
    "planner": {
        "subtasks": [
            {"question": "What availability does Business offer?",
             "rationale": "availability part"},
            {"question": "Does Business include SAML SSO?",
             "rationale": "identity part"},
        ]
    },
    "research": {
        "claims": [
            {
                "type": "fact",
                "statement": "Business availability is documented in the corpus.",
                "evidence_ids": ["E1"],
            }
        ],
        "limitations": [],
    },
    "conflict": {"conflicts": []},
    "draft": {
        "claims": [
            {
                "type": "fact",
                "statement": "Business availability claims are grounded in evidence.",
                "evidence_ids": ["E1"],
            }
        ],
        "limitations": [],
        "summary": "Overall conclusion based on verified evidence.",
    },
    "quality": {"passed": True, "issues": []},
}


@pytest.fixture()
def scripted_llm() -> ScriptedLLM:
    return ScriptedLLM()


@pytest.fixture(autouse=True)
def _fake_milvus(monkeypatch):
    """Replace pymilvus.MilvusClient with an in-memory fake (tests only)."""
    from tests.fakes import FakeMilvusClient

    monkeypatch.setattr("pymilvus.MilvusClient", FakeMilvusClient)


@pytest.fixture(autouse=True)
def _no_network_embeddings(monkeypatch):
    """Force the vector path to fail so tests exercise BM25-only retrieval."""

    def _raise(settings, texts):
        from src.retrieval.vector import VectorStoreError

        raise VectorStoreError("embeddings disabled in tests")

    monkeypatch.setattr("src.retrieval.engine.embed_texts", _raise)
    monkeypatch.setattr("src.retrieval.engine.embed_query", _raise)
