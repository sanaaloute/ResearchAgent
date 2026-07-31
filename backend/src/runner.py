"""High-level run/resume service shared by the CLI and the HTTP API."""
from __future__ import annotations

import time
from collections.abc import Callable
from typing import Any

from langgraph.types import Command

from .config import Settings, apply_langsmith_env, get_settings
from .graph.builder import build_graph
from .llm import LLMClient
from .logging_config import configure_logging, get_logger
from .reporting.export import build_result
from .retrieval.engine import build_prebuilt_hybrid_index, get_registry
from .retrieval.prebuilt import load_prebuilt_index, prebuilt_exists
from .state.models import GraphState
from .storage.cache import ReportCache
from .storage.checkpointer import open_checkpointer

log = get_logger("runner")


def _prebuilt_name_for(documents: list[str]) -> str | None:
    """Return the prebuilt index name for a document input, if applicable."""
    # Currently only the built-in materials folder is prebuilt.
    if len(documents) == 1 and documents[0].strip().lower() in ("materials", "./materials"):
        return "materials"
    return None


def _config(
    settings: Settings, llm: LLMClient, thread_id: str, snapshot_store: Any = None
) -> dict:
    return {
        "configurable": {
            "thread_id": thread_id,
            "settings": settings,
            "llm": llm,
            "snapshot_store": snapshot_store,
        }
    }


def _snapshot_payload(graph, config: dict) -> dict[str, Any]:
    snap = graph.get_state(config)
    values = dict(snap.values)
    state = GraphState.model_validate(values)
    result = build_result(state).copy()
    # Expose the rendered Markdown report to the API/UI without altering the
    # persisted report.json schema (report.md is the canonical artifact).
    result["markdown"] = state.report_markdown
    payload: dict[str, Any] = {
        "thread_id": config["configurable"]["thread_id"],
        "next": list(snap.next),
        "status": state.status,
        "state": result,
    }
    interrupts = [
        task.interrupts[0].value
        for task in snap.tasks
        if task.interrupts
    ]
    if interrupts:
        payload["interrupt"] = interrupts[0]
        # Human-review interrupts are checkpointed with the state's old status
        # (usually "running"). Expose a stable status so the UI shows the
        # review card even after a page refresh or registry fallback.
        payload["status"] = "waiting_review"
    return payload


def _cache_payload(
    cache: ReportCache,
    question: str,
    documents: list[str],
    thread_id: str,
    payload: dict[str, Any],
    workspace_id: str | None = None,
    model: str | None = None,
) -> None:
    """Write a terminal payload to Redis for recurrent questions."""
    if payload.get("status") not in ("completed", "partial"):
        return
    cached = payload.get("state", {}).copy()
    cached["thread_id"] = thread_id
    cache.set(question, documents, cached, workspace_id, model)


def _invoke_with_events(
    graph: Any,
    input: Any,
    config: dict,
    on_event: Callable[[dict], None] | None,
) -> None:
    """Drive the graph to its next halt (interrupt or terminal).

    With no callback this is a plain ``graph.invoke``. Otherwise the graph is
    streamed in ``debug`` mode — same checkpoint/interrupt semantics as
    ``invoke`` — and node task lifecycle events are reported as
    ``{"node": <name>, "status": "started"|"finished", "ts": ...}`` dicts.
    """
    if on_event is None:
        graph.invoke(input, config)
        return
    # Expose the callback to nodes (draft_report streams report_token events
    # through it).  config["configurable"] already carries non-serializable
    # per-run objects (settings, llm), so a callable is safe here.
    config = {
        **config,
        "configurable": {**config.get("configurable", {}), "on_event": on_event},
    }
    seen_started: set[str] = set()
    seen_finished: set[str] = set()
    for chunk in graph.stream(input, config, stream_mode="debug"):
        if not isinstance(chunk, dict):
            continue
        kind = chunk.get("type")
        if kind not in ("task", "task_result"):
            continue
        task = chunk.get("payload") or {}
        name = str(task.get("name") or "")
        task_id = str(task.get("id") or "")
        if not name or name.startswith("__"):
            continue
        if kind == "task" and task_id not in seen_started:
            seen_started.add(task_id)
            on_event({"node": name, "status": "started", "ts": time.time()})
        elif kind == "task_result" and task_id not in seen_finished:
            seen_finished.add(task_id)
            on_event({"node": name, "status": "finished", "ts": time.time()})


def start_run(
    question: str,
    documents: list[str],
    thread_id: str,
    settings: Settings | None = None,
    use_internet: bool = False,
    llm: LLMClient | None = None,
    workspace_id: str | None = None,
    namespace: str | None = None,
    on_event: Callable[[dict], None] | None = None,
    snapshot_store: Any = None,
) -> dict[str, Any]:
    """Start a fresh run; executes until human_review interrupt or terminal.

    ``use_internet`` opts the run into internet research: the internet_search
    node extends the corpus with crawled web pages before chunking.
    ``llm`` allows callers (e.g. the SaaS worker) to inject a per-user client;
    when omitted a client is built from ``settings``.
    ``workspace_id`` scopes the report cache to a tenant (None for CLI runs).
    ``namespace`` overrides the retrieval-index namespace so repeat runs over
    an unchanged corpus reuse the in-process index; defaults to ``thread_id``.
    ``on_event`` receives node lifecycle events while the graph runs.
    ``snapshot_store`` enables cross-worker index snapshots (see
    ``src.retrieval.snapshot``); None keeps the single-process behavior.
    """
    # Local import avoids a circular dependency with callers of the registry.
    from . import registry

    settings = settings or get_settings()
    configure_logging()
    apply_langsmith_env(settings)

    llm = llm or LLMClient(settings)
    model = getattr(llm, "model_name", None) or settings.llm_model
    cache = ReportCache(settings)
    cached = cache.get(question, documents, workspace_id, model)
    if cached is not None:
        log.info("runner.cache_hit", thread_id=thread_id)
        return {
            "thread_id": thread_id,
            "next": [],
            "status": cached.get("status", "completed"),
            "state": cached,
            "cache_hit": True,
        }

    registry.record_run(thread_id, question, documents, status="running")
    index_namespace = namespace or thread_id
    try:
        with open_checkpointer(settings) as checkpointer:
            graph = build_graph(checkpointer)
            config = _config(settings, llm, thread_id, snapshot_store)

            prebuilt_name = _prebuilt_name_for(documents)
            # A prebuilt corpus ships fixed chunks that web documents could
            # never join, so internet research forces a live (re)load instead.
            if prebuilt_name and not use_internet and prebuilt_exists(prebuilt_name):
                log.info(
                    "runner.prebuilt_load",
                    thread_id=thread_id,
                    name=prebuilt_name,
                )
                prebuilt = load_prebuilt_index(prebuilt_name)
                index = build_prebuilt_hybrid_index(
                    prebuilt.chunks, prebuilt.vectors, settings
                )
                get_registry().put(index_namespace, index)
                initial = GraphState(
                    question=question,
                    documents_input=documents,
                    thread_id=thread_id,
                    use_internet=use_internet,
                    index_namespace=index_namespace,
                    documents=prebuilt.documents,
                    chunks=prebuilt.chunks,
                    use_prebuilt_index=True,
                    prebuilt_index_name=prebuilt_name,
                )
            else:
                initial = GraphState(
                    question=question,
                    documents_input=documents,
                    thread_id=thread_id,
                    use_internet=use_internet,
                    index_namespace=index_namespace,
                )
            log.info("runner.start", thread_id=thread_id)
            _invoke_with_events(graph, initial, config, on_event)
            payload = _snapshot_payload(graph, config)
            _cache_payload(
                cache, question, documents, thread_id, payload, workspace_id, model
            )
            registry.update_status(thread_id, payload.get("status", "unknown"))
            return payload
    except Exception:
        registry.update_status(thread_id, "failed")
        raise


def resume_run(
    thread_id: str,
    action: str,
    feedback: str = "",
    settings: Settings | None = None,
    llm: LLMClient | None = None,
    workspace_id: str | None = None,
    on_event: Callable[[dict], None] | None = None,
) -> dict[str, Any]:
    """Resume an interrupted run (approve / reject+feedback)."""
    from . import registry

    settings = settings or get_settings()
    configure_logging()
    apply_langsmith_env(settings)

    llm = llm or LLMClient(settings)
    with open_checkpointer(settings) as checkpointer:
        graph = build_graph(checkpointer)
        config = _config(settings, llm, thread_id)
        snap = graph.get_state(config)
        if not snap.next:
            raise RuntimeError(
                f"thread {thread_id!r} has no pending step (already finished or unknown)"
            )
        # Capture the question/document set that originated this thread so we can
        # cache the final report once it reaches a terminal state.
        values = dict(snap.values)
        prior_state = GraphState.model_validate(values)
        question = prior_state.question
        documents = prior_state.documents_input

        registry.record_run(thread_id, question, documents, status="resuming")
        log.info("runner.resume", thread_id=thread_id, action=action)
        _invoke_with_events(
            graph,
            Command(resume={"action": action, "feedback": feedback}),
            config,
            on_event,
        )
        payload = _snapshot_payload(graph, config)
        _cache_payload(
            ReportCache(settings), question, documents, thread_id, payload,
            workspace_id, getattr(llm, "model_name", None) or settings.llm_model,
        )
        registry.update_status(thread_id, payload.get("status", "unknown"))
        return payload


def get_run(thread_id: str, settings: Settings | None = None) -> dict[str, Any]:
    from . import registry

    settings = settings or get_settings()
    configure_logging()
    apply_langsmith_env(settings)
    llm = LLMClient(settings)
    with open_checkpointer(settings) as checkpointer:
        graph = build_graph(checkpointer)
        config = _config(settings, llm, thread_id)
        payload = _snapshot_payload(graph, config)
        if not payload["state"]["question"] and not payload["next"]:
            raise RuntimeError(f"unknown thread_id: {thread_id!r}")
        # Keep the registry in sync if this thread exists in the checkpointer
        # but was created before the registry existed.
        registry.update_status(thread_id, payload.get("status", "unknown"))
        return payload
