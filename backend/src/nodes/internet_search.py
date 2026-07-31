"""Agent node: Internet Search Agent — internet_search.

Tools: Internet Search Client, Web Page Crawler.
Runs between load_documents and chunk_documents when the run opted into
internet research (``state.use_internet``): it searches the web for the
research question, crawls the top hits, and appends them as ``web-N``
source documents so they are chunked, indexed and cited together with the
uploaded corpus.  Every failure is contained — the run continues with a
recorded limitation instead of failing.
"""
from __future__ import annotations

from langchain_core.runnables import RunnableConfig

from ..documents import load_web_documents
from ..logging_config import get_logger
from ..retrieval import internet
from ..state.models import GraphState
from .common import make_trace, now
from .runtime import get_settings_from

log = get_logger("node.internet_search")


def internet_search(state: GraphState, config: RunnableConfig) -> dict:
    started = now()

    def done(detail: str, limitations: list[str] | None = None) -> dict:
        return {
            "limitations": limitations or [],
            "trace": [make_trace("internet_search", started, detail=detail)],
        }

    if not state.use_internet:
        return done("internet research not requested")

    settings = get_settings_from(config)
    if state.use_prebuilt_index and state.chunks:
        # Prebuilt corpora ship fixed chunks; web documents would never be
        # chunked/indexed, so skip rather than silently dropping them.
        return done(
            "skipped: prebuilt index in use",
            ["internet research skipped: a prebuilt corpus is in use, so web "
             "documents could not be chunked and indexed"],
        )
    if not settings.internet_search_enabled:
        return done(
            "disabled by configuration",
            ["internet research was requested but internet_search_enabled is false"],
        )
    client = internet.build_internet_client(settings)
    if client is None:
        return done(
            "no search provider configured",
            ["internet research was requested but no provider is configured "
             "(set tavily_api_key or searxng_base_url)"],
        )

    try:
        results = client.search(state.question, settings.internet_max_results)
    except Exception as exc:  # defensive: clients should already contain errors
        log.error("internet_search.search_failed", error=str(exc))
        return done("search failed", [f"internet search failed: {exc}"])
    if not results:
        return done(
            "no results",
            ["internet search returned no results for the research question"],
        )

    fetcher = internet.WebPageFetcher(
        timeout_seconds=settings.internet_timeout_seconds
    )
    pages = []
    for result in results[: settings.internet_crawl_pages]:
        page = fetcher.fetch(result.url)
        if page is None:
            continue
        if not page.title:
            page.title = result.title
        if not page.published_date:
            page.published_date = result.published_date
        pages.append(page)
    if not pages:
        return done(
            "crawl produced no usable pages",
            ["internet search returned hits but no page could be fetched or extracted"],
        )

    web_docs = load_web_documents(pages)
    log.info("internet_search.ok", hits=len(results), pages=len(pages))
    return {
        "documents": [*state.documents, *web_docs],
        "limitations": [
            "internet sources included ("
            + ", ".join(d.source_id for d in web_docs)
            + "): unverified web content, ranks below uploaded documents in authority"
        ],
        "trace": [
            make_trace(
                "internet_search",
                started,
                detail=f"{len(results)} hit(s), {len(pages)} page(s) crawled",
            )
        ],
    }
