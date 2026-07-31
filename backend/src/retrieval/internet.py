"""Internet research tools: web search clients and a page crawler.

Two search providers are supported, selected purely by configuration:
  * Tavily  — POST https://api.tavily.com/search (API key required)
  * SearXNG — GET {base_url}/search?format=json  (self-hosted, keyless)

The ``WebPageFetcher`` downloads a page (timeout, size cap, at most one
retry) and extracts clean text with trafilatura.

Failure policy: every network/parse error is logged and surfaced as an
empty result or ``None`` — nothing in this module ever raises into the
graph.
"""
from __future__ import annotations

import os
from typing import Protocol

import httpx
import trafilatura
from pydantic import BaseModel

from ..config import Settings
from ..logging_config import get_logger

log = get_logger("retrieval.internet")

TAVILY_SEARCH_URL = os.environ.get("TAVILY_SEARCH_URL", "https://api.tavily.com/search")
DEFAULT_MAX_BYTES = 1_000_000  # downloaded pages larger than this are truncated
MAX_ATTEMPTS = 2               # one initial try + at most one retry


class SearchResult(BaseModel):
    """One hit returned by a search provider."""

    title: str = ""
    url: str
    snippet: str = ""
    published_date: str | None = None


class FetchedPage(BaseModel):
    """Clean text extracted from a crawled web page."""

    url: str
    title: str = ""
    text: str
    published_date: str | None = None


class InternetSearchClient(Protocol):
    """Search provider interface used by the internet_search node."""

    def search(self, query: str, max_results: int) -> list[SearchResult]:
        """Return up to ``max_results`` hits; empty list on any failure."""
        ...


class TavilyClient:
    """Tavily search API (https://api.tavily.com/search)."""

    def __init__(
        self,
        api_key: str,
        timeout_seconds: int = 20,
        client: httpx.Client | None = None,
    ) -> None:
        self._api_key = api_key
        self._timeout = timeout_seconds
        self._client = client  # optional injected transport (tests)

    def search(self, query: str, max_results: int) -> list[SearchResult]:
        payload = {
            "api_key": self._api_key,
            "query": query,
            "max_results": max_results,
        }
        try:
            if self._client is not None:
                resp = self._client.post(TAVILY_SEARCH_URL, json=payload)
            else:
                with httpx.Client(timeout=self._timeout) as http:
                    resp = http.post(TAVILY_SEARCH_URL, json=payload)
            resp.raise_for_status()
            data = resp.json()
        except Exception as exc:  # network, HTTP status, JSON — all contained
            log.error("internet.tavily_failed", error=str(exc))
            return []
        results: list[SearchResult] = []
        for item in data.get("results", [])[:max_results]:
            url = str(item.get("url") or "").strip()
            if not url:
                continue
            results.append(
                SearchResult(
                    title=str(item.get("title") or ""),
                    url=url,
                    snippet=str(item.get("content") or ""),
                    published_date=item.get("published_date") or None,
                )
            )
        log.info("internet.tavily_ok", results=len(results))
        return results


class SearXNGClient:
    """SearXNG metasearch API (GET {base_url}/search?format=json)."""

    def __init__(
        self,
        base_url: str,
        timeout_seconds: int = 20,
        client: httpx.Client | None = None,
    ) -> None:
        self._search_url = base_url.rstrip("/") + "/search"
        self._timeout = timeout_seconds
        self._client = client  # optional injected transport (tests)

    def search(self, query: str, max_results: int) -> list[SearchResult]:
        params = {"q": query, "format": "json"}
        try:
            if self._client is not None:
                resp = self._client.get(self._search_url, params=params)
            else:
                with httpx.Client(timeout=self._timeout) as http:
                    resp = http.get(self._search_url, params=params)
            resp.raise_for_status()
            data = resp.json()
        except Exception as exc:  # network, HTTP status, JSON — all contained
            log.error("internet.searxng_failed", error=str(exc))
            return []
        results: list[SearchResult] = []
        for item in data.get("results", [])[:max_results]:
            url = str(item.get("url") or "").strip()
            if not url:
                continue
            results.append(
                SearchResult(
                    title=str(item.get("title") or ""),
                    url=url,
                    snippet=str(item.get("content") or ""),
                    published_date=item.get("publishedDate") or None,
                )
            )
        log.info("internet.searxng_ok", results=len(results))
        return results


def build_internet_client(settings: Settings) -> InternetSearchClient | None:
    """Pick a search provider: Tavily when a key is set, else SearXNG, else None."""
    if settings.tavily_api_key:
        return TavilyClient(
            settings.tavily_api_key,
            timeout_seconds=settings.internet_timeout_seconds,
        )
    if settings.searxng_base_url:
        return SearXNGClient(
            settings.searxng_base_url,
            timeout_seconds=settings.internet_timeout_seconds,
        )
    return None


class WebPageFetcher:
    """Download a URL and extract clean article text with trafilatura.

    At most one retry is attempted; oversized downloads are truncated at
    ``max_bytes``.  Returns ``None`` (never raises) when the page cannot be
    fetched or no text can be extracted.
    """

    def __init__(
        self,
        timeout_seconds: int = 20,
        max_bytes: int = DEFAULT_MAX_BYTES,
        client: httpx.Client | None = None,
    ) -> None:
        self._timeout = timeout_seconds
        self._max_bytes = max_bytes
        self._client = client  # optional injected transport (tests)

    def _download(self, url: str) -> str | None:
        for attempt in range(1, MAX_ATTEMPTS + 1):
            try:
                if self._client is not None:
                    resp = self._client.get(url)
                else:
                    with httpx.Client(
                        timeout=self._timeout, follow_redirects=True
                    ) as http:
                        resp = http.get(url)
                resp.raise_for_status()
                content = resp.content[: self._max_bytes]
                if len(resp.content) > self._max_bytes:
                    log.warning(
                        "internet.page_truncated", url=url, bytes=len(resp.content)
                    )
                return content.decode(resp.encoding or "utf-8", errors="replace")
            except Exception as exc:  # httpx errors, decode errors
                log.warning(
                    "internet.fetch_failed", url=url, attempt=attempt, error=str(exc)
                )
        return None

    def fetch(self, url: str) -> FetchedPage | None:
        html = self._download(url)
        if html is None:
            return None
        try:
            text = trafilatura.extract(
                html, include_comments=False, include_tables=False
            )
        except Exception as exc:  # extractor failure is contained too
            log.error("internet.extract_failed", url=url, error=str(exc))
            return None
        if not text or not text.strip():
            log.warning("internet.extract_empty", url=url)
            return None

        title = ""
        published_date: str | None = None
        try:
            meta = trafilatura.extract_metadata(html)
            if meta is not None:
                title = meta.title or ""
                published_date = meta.date or None
        except Exception:  # metadata is best-effort only
            pass
        return FetchedPage(
            url=url, title=title, text=text.strip(), published_date=published_date
        )
