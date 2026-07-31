"""Lightweight run registry shared by the CLI and the SaaS API.

Tracks run metadata (thread_id, question, documents, status, timestamps) in a
JSON file so users can list and resume prior runs. The canonical state is
still the persistent LangGraph checkpointer; this registry is only a
convenience index.
"""
from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .config import PROJECT_ROOT, get_settings
from .storage.cache import ReportCache

REGISTRY_PATH = PROJECT_ROOT / ".data" / "run_registry.json"
_registry_lock = threading.Lock()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _ensure_dir() -> None:
    REGISTRY_PATH.parent.mkdir(parents=True, exist_ok=True)


def _load() -> dict[str, dict[str, Any]]:
    _ensure_dir()
    if not REGISTRY_PATH.exists():
        return {}
    try:
        with REGISTRY_PATH.open("r", encoding="utf-8") as f:
            data = json.load(f)
            if isinstance(data, dict):
                return data
    except (json.JSONDecodeError, OSError):
        pass
    return {}


def _save(data: dict[str, dict[str, Any]]) -> None:
    _ensure_dir()
    with REGISTRY_PATH.open("w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def record_run(
    thread_id: str,
    question: str,
    documents: list[str],
    status: str = "running",
) -> None:
    """Record or update metadata for a run."""
    with _registry_lock:
        registry = _load()
        entry = registry.get(thread_id, {})
        entry.update({
            "thread_id": thread_id,
            "question": question,
            "documents": documents,
            "status": status,
            "updated_at": _now(),
        })
        if "created_at" not in entry:
            entry["created_at"] = _now()
        registry[thread_id] = entry
        _save(registry)


def update_status(thread_id: str, status: str) -> None:
    """Update the status of an existing run entry."""
    with _registry_lock:
        registry = _load()
        if thread_id in registry:
            registry[thread_id]["status"] = status
            registry[thread_id]["updated_at"] = _now()
            _save(registry)


def list_runs(limit: int = 100) -> list[dict[str, Any]]:
    """Return recent runs ordered by most recent update."""
    with _registry_lock:
        registry = _load()
    runs = list(registry.values())
    runs.sort(key=lambda x: x.get("updated_at", ""), reverse=True)
    return runs[:limit]


def clear_all_runs() -> None:
    """Remove every entry from the run registry and clear the report cache.

    This clears the convenience index in ``.data/run_registry.json`` and
    drops all Redis cached reports. Persisted LangGraph checkpoints and saved
    outputs under ``outputs/`` are intentionally left untouched.
    """
    with _registry_lock:
        _ensure_dir()
        _save({})
    try:
        ReportCache(get_settings()).clear_all()
    except Exception:  # noqa: BLE001 - cache clear is best-effort
        pass
