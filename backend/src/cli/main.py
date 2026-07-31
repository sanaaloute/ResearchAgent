"""Command-line interface.

Examples:
  python -m src.cli.main setup --docs materials
  python -m src.cli.main run --question "..." --docs materials --thread-id demo-1
  python -m src.cli.main resume --thread-id demo-1 --approve
  python -m src.cli.main resume --thread-id demo-1 --reject --feedback "补充…"
  python -m src.cli.main state --thread-id demo-1
  cd backend && python -m src.cli.main serve --port 8001   # SaaS API (backend/api)
"""
from __future__ import annotations

import json
import os
import sys
import uuid
from typing import Optional

import typer

from ..config import get_settings
from ..logging_config import configure_logging
from ..retrieval.prebuilt import build_prebuilt_index, save_prebuilt_index
from ..runner import get_run, resume_run, start_run

# Windows consoles default to cp1252: force UTF-8 for Chinese output.
for _stream in (sys.stdout, sys.stderr):
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

app = typer.Typer(help="Multi-document research agent (LangGraph)", no_args_is_help=True)


def _summarize(payload: dict) -> str:
    state = payload.get("state", {})
    status = state.get("status", payload.get("status", "unknown"))
    lines = [f"thread_id: {payload.get('thread_id', 'n/a')}",
             f"status:    {status}",
             f"next:      {payload.get('next', [])}",
             f"claims:    {len(state.get('claims', []))}",
             f"limitations: {len(state.get('limitations', []))}",
             f"trace nodes: {len(state.get('execution_trace', []))}",
             f"all citations verified: {all(
                 c.get('verified') for claim in state.get('claims', [])
                 for c in claim.get('citations', []))}",
             f"outputs:   report.json, report.md, run_trace.json"]
    if "interrupt" in payload:
        interrupt = payload["interrupt"]
        lines.append("\n-- paused for human review --")
        lines.append(f"claims: {interrupt.get('claims_count')}")
        for cs in interrupt.get("claims_summary", []):
            lines.append(f"  [{cs.get('type', '?')}] {cs.get('statement', '')[:100]}")
        lines.append(interrupt.get("instructions", ""))
    return "\n".join(lines)


@app.callback()
def main(verbose: bool = typer.Option(False, "--verbose", "-v", help="print full JSON")):
    """Global verbosity flag."""
    main.verbose = verbose  # type: ignore[attr-defined]


def _print(payload: dict) -> None:
    if getattr(main, "verbose", False):
        typer.echo(json.dumps(payload, ensure_ascii=False, indent=2, default=str))
    else:
        typer.echo(_summarize(payload))


@app.command()
def setup(
    docs: list[str] = typer.Option(..., "--docs", "-d",
                                   help="markdown dir or file (repeatable)"),
    name: str = typer.Option("materials", "--name", "-n", help="prebuilt index name"),
) -> None:
    """Pre-build a document index: load, chunk, and embed once for later runs.

    Only user queries are embedded during retrieval; document chunks are reused
    from this prebuilt index.
    """
    settings = get_settings()
    configure_logging()
    index = build_prebuilt_index(name, settings, docs)
    path = save_prebuilt_index(index)
    typer.echo(f"Prebuilt index '{name}' saved to {path}")
    typer.echo(
        f"  documents: {len(index.documents)}  "
        f"chunks: {len(index.chunks)}  "
        f"dim: {index.metadata['vector_dim']}"
    )


@app.command()
def run(
    question: str = typer.Option(..., "--question", "-q", help="research question"),
    docs: list[str] = typer.Option(..., "--docs", "-d",
                                   help="markdown dir or file (repeatable)"),
    thread_id: Optional[str] = typer.Option(None, "--thread-id", "-t"),
    use_internet: bool = typer.Option(False, "--internet",
                                      help="extend the corpus with web sources"),
) -> None:
    """Start a new research run (pauses at human review)."""
    tid = thread_id or f"run-{uuid.uuid4().hex[:8]}"
    payload = start_run(
        question=question, documents=docs, thread_id=tid, use_internet=use_internet
    )
    _print(payload)
    if payload.get("interrupt"):
        typer.echo(
            f"\nThread ID for resume: {tid}\n\n"
            f"Resume with:\n"
            f"  python -m src.cli.main resume --thread-id {tid} --approve\n"
            f"  python -m src.cli.main resume --thread-id {tid} --reject "
            f"--feedback \"<your feedback>\"",
            err=True,
        )


@app.command()
def resume(
    thread_id: str = typer.Option(..., "--thread-id", "-t"),
    approve: bool = typer.Option(False, "--approve", help="approve the draft"),
    reject: bool = typer.Option(False, "--reject", help="reject the draft"),
    feedback: str = typer.Option("", "--feedback", "-f", help="revision feedback"),
) -> None:
    """Resume a paused run with a human decision."""
    if approve == reject:
        raise typer.BadParameter("pass exactly one of --approve / --reject")
    action = "approve" if approve else "reject"
    _print(resume_run(thread_id=thread_id, action=action, feedback=feedback))


@app.command()
def state(thread_id: str = typer.Option(..., "--thread-id", "-t")) -> None:
    """Show the checkpointed state of a thread."""
    _print(get_run(thread_id))


@app.command()
def serve(
    host: str = os.environ.get("API_HOST", "127.0.0.1"),
    port: int = int(os.environ.get("API_PORT", "8001")),
) -> None:
    """Run the SaaS API server (``backend/api``, ``uvicorn app.main:app``).

    Defaults are read from ``API_HOST`` / ``API_PORT`` in `.env` so that
    the root env file remains the source of truth; CLI flags still override.
    Launches uvicorn as a subprocess with ``backend/api`` and ``backend/``
    on ``PYTHONPATH`` so the backend can import both the ``app``
    package and the research core (``src``).
    """
    import subprocess
    from pathlib import Path

    project_root = Path(__file__).resolve().parents[3]
    api_dir = project_root / "backend" / "api"
    env = os.environ.copy()
    pythonpath = os.pathsep.join([str(api_dir), str(project_root / "backend")])
    if env.get("PYTHONPATH"):
        pythonpath += os.pathsep + env["PYTHONPATH"]
    env["PYTHONPATH"] = pythonpath
    subprocess.run(
        [
            sys.executable,
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            host,
            "--port",
            str(port),
        ],
        cwd=str(api_dir),
        env=env,
        check=True,
    )


if __name__ == "__main__":
    app()
