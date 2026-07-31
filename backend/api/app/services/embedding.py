"""Platform-managed embeddings via an OpenAI-compatible ``/embeddings`` endpoint.

Configured through settings (``embedding_base_url``, ``embedding_model``,
``embedding_api_key``).  Requests are batched; a failed batch is retried once
before :class:`EmbeddingError` is raised with a clear message.
"""
from __future__ import annotations

import httpx
import structlog

from src.config import Settings, get_settings

logger = structlog.get_logger(__name__)

_BATCH_SIZE = 32
_TIMEOUT_SECONDS = 60.0
_MAX_ATTEMPTS = 2  # one initial attempt + one retry


class EmbeddingError(RuntimeError):
    """The embedding endpoint is not configured or failed."""


def _endpoint(settings: Settings) -> str:
    base = settings.embedding_base_url.rstrip("/")
    if not base or not settings.embedding_model:
        raise EmbeddingError(
            "embedding endpoint not configured "
            "(EMBEDDING_BASE_URL / EMBEDDING_MODEL are empty)"
        )
    return f"{base}/embeddings"


def _embed_batch(settings: Settings, texts: list[str]) -> list[list[float]]:
    url = _endpoint(settings)
    headers = {"Content-Type": "application/json"}
    if settings.embedding_api_key:
        headers["Authorization"] = f"Bearer {settings.embedding_api_key}"
    payload = {"model": settings.embedding_model, "input": texts}

    last_error: Exception | None = None
    for attempt in range(1, _MAX_ATTEMPTS + 1):
        try:
            response = httpx.post(url, json=payload, headers=headers, timeout=_TIMEOUT_SECONDS)
            response.raise_for_status()
            data = response.json()
            items = sorted(data["data"], key=lambda item: item["index"])
            vectors = [list(item["embedding"]) for item in items]
            if len(vectors) != len(texts):
                raise EmbeddingError(
                    f"embedding endpoint returned {len(vectors)} vectors "
                    f"for {len(texts)} inputs"
                )
            return vectors
        except EmbeddingError:
            raise
        except Exception as exc:  # network/HTTP/JSON errors: retry once
            last_error = exc
            logger.warning(
                "embedding_batch_failed",
                attempt=attempt,
                error=str(exc),
                batch_size=len(texts),
            )
    raise EmbeddingError(
        f"embedding request failed after {_MAX_ATTEMPTS} attempts: {last_error}"
    ) from last_error


def embed_texts(texts: list[str], *, settings: Settings | None = None) -> list[list[float]]:
    """Embed a list of texts, batching requests to the endpoint."""
    if not texts:
        return []
    cfg = settings or get_settings()
    vectors: list[list[float]] = []
    for offset in range(0, len(texts), _BATCH_SIZE):
        batch = texts[offset : offset + _BATCH_SIZE]
        vectors.extend(_embed_batch(cfg, batch))
    return vectors


def embed_query(query: str, *, settings: Settings | None = None) -> list[float]:
    """Embed a single query string."""
    return embed_texts([query], settings=settings)[0]
