"""Celery application for the document-ingestion worker.

Broker/backend come from settings (defaulting to ``redis_url``).  Setting
``CELERY_TASK_ALWAYS_EAGER=true`` runs tasks inline (``delay()`` executes in
the caller), which is what tests and local dev use.
"""
from __future__ import annotations

import os

from celery import Celery

from app.config import get_settings


def _env_flag(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes", "on"}


def create_celery_app() -> Celery:
    settings = get_settings()
    app = Celery(
        "deepresearch",
        broker=settings.broker_url,
        backend=settings.result_backend,
        include=["app.worker.tasks", "app.worker.research_tasks"],
    )
    app.conf.update(
        task_default_queue="ingestion",
        task_routes={
            "app.worker.tasks.*": {"queue": "ingestion"},
            "app.worker.research_tasks.*": {"queue": "research"},
        },
        task_track_started=True,
        task_acks_late=True,
        worker_prefetch_multiplier=1,
        task_always_eager=_env_flag("CELERY_TASK_ALWAYS_EAGER"),
        task_store_eager_result=True,
        result_expires=3600,
    )
    return app


celery_app = create_celery_app()
