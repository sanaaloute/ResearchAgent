"""Application factory for the Deep Research SaaS API.

Wires structured logging, CORS, security headers, rate limiting, exception
handlers, ops endpoints (``/health``, ``/ready``, ``/metrics``) and mounts all
domain routers under ``/api/v1``. Adding a new router is a one-line change to
:data:`ROUTERS`.
"""
from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import structlog
from fastapi import Depends, FastAPI, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from prometheus_fastapi_instrumentator import Instrumentator
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware
from slowapi.extension import _rate_limit_exceeded_handler
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import get_settings
from app.core.usage import QuotaExceeded
from app.db.seed import seed_plans
from app.db.session import async_session_factory, engine, get_db
from app.rate_limit import limiter
from app.routers import admin, api_keys, auth, billing, capabilities, chat, documents, folders, orgs, reports, research, saml
from app.routers import settings as settings_router
from app.routers import workspaces

logger = structlog.get_logger(__name__)

API_PREFIX = "/api/v1"

# Mount table: (router, prefix under /api/v1). One line per domain router.
ROUTERS: list[tuple] = [
    (auth.router, "/auth"),
    (saml.router, "/auth"),  # /auth/saml/... enterprise SSO endpoints
    (orgs.router, "/orgs"),
    (workspaces.router, "/workspaces"),
    (api_keys.router, "/api-keys"),
    (billing.router, "/billing"),
    (admin.router, "/admin"),
    (settings_router.router, "/settings"),
    (documents.router, ""),  # routes carry their own /workspaces/... and /documents/... paths
    (folders.router, ""),  # routes carry their own /workspaces/... and /folders/... paths
    (research.router, ""),
    (chat.router, ""),
    (capabilities.router, ""),
    (reports.router, ""),
]


def _configure_logging(log_level: str) -> None:
    logging.basicConfig(level=log_level.upper(), format="%(message)s")
    structlog.configure(
        processors=[
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso"),
            structlog.processors.StackInfoRenderer(),
            structlog.processors.format_exc_info,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(
            getattr(logging, log_level.upper(), logging.INFO)
        ),
        cache_logger_on_first_use=True,
    )


@asynccontextmanager
async def _lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Startup: seed billing plans; shutdown: dispose the engine pool."""
    try:
        async with async_session_factory() as session:
            await seed_plans(session)
            await session.commit()
    except Exception as exc:  # DB may be unavailable; /ready reports it
        logger.warning("seed_plans_failed", error=str(exc))
    yield
    try:
        await engine.dispose()
    except Exception as exc:  # pragma: no cover - defensive
        logger.warning("engine_dispose_failed", error=str(exc))


def create_app() -> FastAPI:
    """Build and configure the FastAPI application."""
    settings = get_settings()
    _configure_logging(settings.log_level)

    app = FastAPI(
        title="Deep Research SaaS API",
        version="1.0.0",
        description="Multi-tenant deep-research backend: auth, orgs, workspaces, billing.",
        lifespan=_lifespan,
    )

    # --- Middleware -----------------------------------------------------------
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.add_middleware(SlowAPIMiddleware)

    @app.middleware("http")
    async def security_headers(request: Request, call_next):  # type: ignore[no-untyped-def]
        response = await call_next(request)
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        return response

    # --- Rate limiting ----------------------------------------------------------
    app.state.limiter = limiter
    app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)  # type: ignore[arg-type]

    # --- Exception handlers -----------------------------------------------------
    @app.exception_handler(QuotaExceeded)
    async def quota_exceeded_handler(request: Request, exc: QuotaExceeded) -> JSONResponse:
        return JSONResponse(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            content={
                "detail": str(exc),
                "quota": {"kind": exc.kind, "used": exc.used, "limit": exc.limit},
            },
        )

    @app.exception_handler(RequestValidationError)
    async def validation_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content={"detail": jsonable_encoder(exc.errors())},
        )

    @app.exception_handler(Exception)
    async def unhandled_exception_handler(request: Request, exc: Exception) -> JSONResponse:
        logger.error("unhandled_exception", path=request.url.path, error=str(exc))
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"detail": "internal server error"},
        )

    # --- Ops endpoints ----------------------------------------------------------
    @app.get("/health", include_in_schema=False)
    async def health() -> dict[str, str]:
        """Liveness probe: the process is up."""
        return {"status": "ok"}

    @app.get("/ready", include_in_schema=False)
    async def ready(db: AsyncSession = Depends(get_db)) -> JSONResponse:
        """Readiness probe: postgres and redis must answer within short timeouts."""
        checks: dict[str, str] = {}
        try:
            await db.execute(text("SELECT 1"))
            checks["postgres"] = "ok"
        except Exception as exc:
            checks["postgres"] = f"error: {exc}"
        try:
            import redis.asyncio as aioredis

            client = aioredis.from_url(settings.redis_url, socket_connect_timeout=1.0)
            try:
                await client.ping()
            finally:
                await client.aclose()
            checks["redis"] = "ok"
        except Exception as exc:
            checks["redis"] = f"error: {exc}"
        try:
            import asyncio

            from pymilvus import MilvusClient

            def _ping_milvus() -> None:
                client = MilvusClient(uri=settings.milvus_uri, timeout=2.0)
                try:
                    client.list_collections()
                finally:
                    client.close()

            await asyncio.to_thread(_ping_milvus)
            checks["milvus"] = "ok"
        except Exception as exc:
            checks["milvus"] = f"error: {exc}"
        healthy = all(value == "ok" for value in checks.values())
        return JSONResponse(
            status_code=status.HTTP_200_OK if healthy else status.HTTP_503_SERVICE_UNAVAILABLE,
            content={"status": "ready" if healthy else "not_ready", "checks": checks},
        )

    Instrumentator().instrument(app).expose(app, endpoint="/metrics", include_in_schema=False)

    # --- Domain routers -----------------------------------------------------------
    for router, prefix in ROUTERS:
        app.include_router(router, prefix=f"{API_PREFIX}{prefix}")

    return app


app = create_app()
