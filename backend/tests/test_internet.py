"""Internet research tests: search client parsing, page crawling, the
internet_search node, and a full graph run with web sources.

All network access is faked (httpx MockTransport for the clients, simple
doubles for the node/graph tests).  The LLM is the ScriptedLLM test double,
exactly as in the existing e2e suite.
"""
from __future__ import annotations

import json

import httpx
import pytest
from langgraph.types import Command

from src.graph.builder import build_graph
from src.nodes.internet_search import internet_search
from src.retrieval import internet
from src.retrieval.internet import (
    FetchedPage,
    SearchResult,
    SearXNGClient,
    TavilyClient,
    WebPageFetcher,
)
from src.state.models import DocKind, GraphState
from src.storage.checkpointer import open_checkpointer
from tests.conftest import DEFAULT_SCRIPT, ScriptedLLM

QUESTION = "Does Business include SAML SSO and what availability is offered?"

WEB_TEXT = (
    "According to the vendor's public documentation, the Business edition "
    "includes SAML SSO and targets a monthly availability of 99.9 percent. "
    "The page also notes that Business customers get SAML SSO provisioning "
    "through the admin console and that availability is measured monthly."
)

WEB_HTML = f"""<!DOCTYPE html>
<html>
<head><title>Vendor Docs — Business Edition</title></head>
<body>
<article>
<h1>Business Edition Overview</h1>
<p>{WEB_TEXT}</p>
</article>
</body>
</html>
"""


def _mock_client(handler) -> httpx.Client:
    return httpx.Client(transport=httpx.MockTransport(handler))


# ---------------------------------------------------------------------------
# Search client parsing
# ---------------------------------------------------------------------------
def test_tavily_parses_results():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url == "https://api.tavily.com/search"
        payload = json.loads(request.content)
        assert payload["api_key"] == "tvly-test"
        assert payload["max_results"] == 5
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "title": "Page One",
                        "url": "https://a.example/1",
                        "content": "snippet one",
                        "published_date": "2026-01-15",
                    },
                    {
                        "title": "Page Two",
                        "url": "https://b.example/2",
                        "content": "snippet two",
                    },
                    {"title": "no url", "content": "skipped"},
                ]
            },
        )

    client = TavilyClient(api_key="tvly-test", client=_mock_client(handler))
    results = client.search("anything", 5)
    assert [r.url for r in results] == ["https://a.example/1", "https://b.example/2"]
    assert results[0].title == "Page One"
    assert results[0].snippet == "snippet one"
    assert results[0].published_date == "2026-01-15"
    assert results[1].published_date is None


def test_tavily_http_error_returns_empty():
    client = TavilyClient(
        api_key="tvly-test",
        client=_mock_client(lambda request: httpx.Response(429, json={})),
    )
    assert client.search("anything", 5) == []


def test_searxng_parses_results():
    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/search"
        assert request.url.params["format"] == "json"
        assert request.url.params["q"] == "availability"
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "title": "Hit",
                        "url": "https://c.example/x",
                        "content": "a hit",
                        "publishedDate": "2026-02-01",
                    }
                ]
            },
        )

    client = SearXNGClient("http://searx.local/", client=_mock_client(handler))
    results = client.search("availability", 5)
    assert len(results) == 1
    assert results[0].url == "https://c.example/x"
    assert results[0].published_date == "2026-02-01"


def test_searxng_bad_json_returns_empty():
    client = SearXNGClient(
        "http://searx.local",
        client=_mock_client(
            lambda request: httpx.Response(200, content=b"<html>not json</html>")
        ),
    )
    assert client.search("anything", 5) == []


def test_factory_prefers_tavily_then_searxng(test_settings):
    s = test_settings.model_copy(
        update={"tavily_api_key": "k", "searxng_base_url": "http://sx"}
    )
    assert isinstance(internet.build_internet_client(s), TavilyClient)
    s = test_settings.model_copy(
        update={"tavily_api_key": None, "searxng_base_url": "http://sx"}
    )
    assert isinstance(internet.build_internet_client(s), SearXNGClient)
    s = test_settings.model_copy(
        update={"tavily_api_key": None, "searxng_base_url": None}
    )
    assert internet.build_internet_client(s) is None


# ---------------------------------------------------------------------------
# Web page crawler
# ---------------------------------------------------------------------------
def test_fetcher_extracts_clean_text():
    fetcher = WebPageFetcher(
        client=_mock_client(
            lambda request: httpx.Response(200, content=WEB_HTML.encode("utf-8"))
        )
    )
    page = fetcher.fetch("https://vendor.example/business")
    assert page is not None
    assert "SAML SSO" in page.text
    assert "<article>" not in page.text, "markup stripped by trafilatura"


def test_fetcher_retries_once_then_gives_up():
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(503)

    fetcher = WebPageFetcher(client=_mock_client(handler))
    assert fetcher.fetch("https://down.example/") is None
    assert calls["n"] == 2, "one initial attempt + exactly one retry"


def test_fetcher_returns_none_when_no_text_extracted():
    fetcher = WebPageFetcher(
        client=_mock_client(
            lambda request: httpx.Response(200, content=b"<html><body></body></html>")
        )
    )
    assert fetcher.fetch("https://empty.example/") is None


# ---------------------------------------------------------------------------
# Node doubles
# ---------------------------------------------------------------------------
class _FakeSearchClient:
    def __init__(self, results=None, error: Exception | None = None):
        self._results = results if results is not None else [
            SearchResult(
                title="Vendor Docs",
                url="https://vendor.example/business",
                snippet="Business includes SAML SSO",
                published_date="2026-03-01",
            )
        ]
        self._error = error

    def search(self, query: str, max_results: int):
        if self._error is not None:
            raise self._error
        return self._results


class _FakeFetcher:
    _UNSET = object()

    def __init__(self, page=_UNSET):
        self._page = (
            FetchedPage(
                url="https://vendor.example/business",
                title="",
                text=WEB_TEXT,
                published_date=None,
            )
            if page is self._UNSET
            else page
        )

    def fetch(self, url: str):
        return self._page


def _node_settings(test_settings, **overrides):
    base = {"internet_search_enabled": True, "tavily_api_key": "k"}
    base.update(overrides)
    return test_settings.model_copy(update=base)


def _node_config(settings):
    return {"configurable": {"settings": settings}}


def _state_with_docs(docs_dir, **kw):
    from src.documents import load_documents as _load

    documents, _ = _load([str(docs_dir)])
    return GraphState(
        question=QUESTION, documents=documents, thread_id="node-test", **kw
    )


def test_node_appends_web_documents(monkeypatch, test_settings, docs_dir):
    monkeypatch.setattr(
        internet, "build_internet_client", lambda settings: _FakeSearchClient()
    )
    monkeypatch.setattr(internet, "WebPageFetcher", lambda **kw: _FakeFetcher())
    settings = _node_settings(test_settings)

    updates = internet_search(
        _state_with_docs(docs_dir, use_internet=True), _node_config(settings)
    )
    web_docs = [d for d in updates["documents"] if d.source_id.startswith("web-")]
    assert len(web_docs) == 1
    doc = web_docs[0]
    assert doc.doc_kind is DocKind.WEB_PAGE
    assert doc.file == "https://vendor.example/business"
    assert doc.title == "Vendor Docs", "falls back to the search result title"
    assert doc.published_date == "2026-03-01", "date from search metadata"
    assert WEB_TEXT.split(".")[0] in doc.normalized_text
    assert any("internet sources included" in l for l in updates["limitations"])
    assert "error" not in updates


def test_node_noop_when_disabled(test_settings, docs_dir):
    state = _state_with_docs(docs_dir)  # use_internet defaults to False
    updates = internet_search(state, _node_config(test_settings))
    assert "documents" not in updates
    assert not updates["limitations"]
    assert updates["trace"][0].node == "internet_search"


def test_node_records_limitation_when_unconfigured(test_settings, docs_dir):
    settings = _node_settings(
        test_settings,
        internet_search_enabled=True,
        tavily_api_key=None,
        searxng_base_url=None,
    )
    updates = internet_search(
        _state_with_docs(docs_dir, use_internet=True), _node_config(settings)
    )
    assert "documents" not in updates
    assert any("no provider is configured" in l for l in updates["limitations"])


def test_node_records_limitation_when_feature_flag_off(test_settings, docs_dir):
    settings = _node_settings(test_settings, internet_search_enabled=False)
    updates = internet_search(
        _state_with_docs(docs_dir, use_internet=True), _node_config(settings)
    )
    assert "documents" not in updates
    assert any("internet_search_enabled is false" in l for l in updates["limitations"])


def test_node_records_limitation_when_no_results(monkeypatch, test_settings, docs_dir):
    monkeypatch.setattr(
        internet, "build_internet_client",
        lambda settings: _FakeSearchClient(results=[]),
    )
    updates = internet_search(
        _state_with_docs(docs_dir, use_internet=True),
        _node_config(_node_settings(test_settings)),
    )
    assert "documents" not in updates
    assert any("no results" in l for l in updates["limitations"])


def test_node_search_failure_does_not_kill_run(monkeypatch, test_settings, docs_dir):
    monkeypatch.setattr(
        internet, "build_internet_client",
        lambda settings: _FakeSearchClient(error=RuntimeError("boom")),
    )
    updates = internet_search(
        _state_with_docs(docs_dir, use_internet=True),
        _node_config(_node_settings(test_settings)),
    )
    assert "documents" not in updates
    assert "error" not in updates, "node failures never set the run-level error"
    assert any("internet search failed" in l for l in updates["limitations"])


def test_node_crawl_failure_does_not_kill_run(monkeypatch, test_settings, docs_dir):
    monkeypatch.setattr(
        internet, "build_internet_client", lambda settings: _FakeSearchClient()
    )
    monkeypatch.setattr(
        internet, "WebPageFetcher", lambda **kw: _FakeFetcher(page=None)
    )
    updates = internet_search(
        _state_with_docs(docs_dir, use_internet=True),
        _node_config(_node_settings(test_settings)),
    )
    assert "documents" not in updates
    assert "error" not in updates
    assert any("no page could be fetched" in l for l in updates["limitations"])


# ---------------------------------------------------------------------------
# Full graph e2e with internet research
# ---------------------------------------------------------------------------
def _e2e_config(settings, llm, thread_id):
    return {"configurable": {"thread_id": thread_id, "settings": settings, "llm": llm}}


def _web_evidence_id(user: str) -> str | None:
    """Find the [E#] id whose pool line references the web-1 source."""
    for line in user.splitlines():
        if line.startswith("[E") and "source_id=web-1" in line:
            return line.split("]")[0][1:]
    return None


def test_graph_e2e_with_internet(monkeypatch, test_settings, docs_dir):
    monkeypatch.setattr(
        internet, "build_internet_client", lambda settings: _FakeSearchClient()
    )
    monkeypatch.setattr(internet, "WebPageFetcher", lambda **kw: _FakeFetcher())
    settings = _node_settings(test_settings)

    def research_script(user: str):
        eid = _web_evidence_id(user)
        if eid:
            return {
                "claims": [
                    {
                        "type": "fact",
                        "statement": "Vendor web docs state Business includes "
                        "SAML SSO and targets 99.9 percent availability.",
                        "evidence_ids": [eid],
                    }
                ],
                "limitations": [],
            }
        return DEFAULT_SCRIPT["research"]

    def draft_script(user: str):
        eid = _web_evidence_id(user)
        if eid:
            return {
                "claims": [
                    {
                        "type": "fact",
                        "statement": "Public vendor documentation says Business "
                        "includes SAML SSO with 99.9 percent availability.",
                        "evidence_ids": [eid],
                    }
                ],
                "limitations": [],
                "summary": "Web evidence was incorporated alongside the corpus.",
            }
        return DEFAULT_SCRIPT["draft"]

    llm = ScriptedLLM({"research": research_script, "draft": draft_script})
    with open_checkpointer(settings) as cp:
        graph = build_graph(cp)
        config = _e2e_config(settings, llm, "e2e-internet")
        graph.invoke(
            GraphState(
                question=QUESTION,
                documents_input=[str(docs_dir)],
                thread_id="e2e-internet",
                use_internet=True,
            ),
            config,
        )

        assert graph.get_state(config).next == ("human_review",)
        state = GraphState.model_validate(dict(graph.get_state(config).values))
        web_docs = [d for d in state.documents if d.source_id == "web-1"]
        assert web_docs, "web document joined the corpus"
        assert any(c.source_id == "web-1" for c in state.chunks), (
            "web document was chunked and indexed with uploaded files"
        )
        web_citations = [
            c
            for claim in state.report_claims
            for c in claim.citations
            if c.source_id == "web-1"
        ]
        assert web_citations, "draft cites the web source"
        assert all(c.verified for c in web_citations), (
            "web citations passed the deterministic citation verifier"
        )
        assert all(
            c.verified for claim in state.report_claims for c in claim.citations
        )

        graph.invoke(Command(resume={"action": "approve"}), config)
        final = GraphState.model_validate(dict(graph.get_state(config).values))
        assert final.status == "completed"
