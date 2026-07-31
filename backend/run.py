#!/usr/bin/env python3
"""One-command launcher for the Research Agent.

Usage:
    .venv/Scripts/python.exe run.py                  # Windows
    .venv/bin/python run.py                         # Linux/macOS

Or use the provided wrapper:
    run.bat                                          # Windows
    ./run.sh                                         # Linux/macOS

By default the script reads `.env` in the project root and serves the SaaS
API (`backend/api`, `uvicorn app.main:app`) on `127.0.0.1:8001` (overridable
via `API_HOST`/`API_PORT` in `.env`). You can also override them on the CLI:

    python run.py --env-file .env.local --host 0.0.0.0 --port 8080

Prerequisites:
- Copy `.env.example` to `.env` and fill in your credentials.
- This script starts the Docker backing services (postgres, milvus, redis)
  with `docker compose` before launching the server. Milvus is the only
  supported vector database, so Docker is always required unless
  `--no-docker` is passed or the script runs inside a container.
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent
PROJECT_ROOT = BACKEND_DIR.parent
sys.path.insert(0, str(BACKEND_DIR))

COMPOSE_FILE = PROJECT_ROOT / "docker-compose.yml"


def _default_env_file() -> Path:
    """Use the standard `.env` file at the project root."""
    return PROJECT_ROOT / ".env"


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Research Agent one-command launcher")
    parser.add_argument(
        "--env-file",
        type=Path,
        default=_default_env_file(),
        help="Path to the env file to use (default: .env)",
    )
    parser.add_argument(
        "--no-docker",
        action="store_true",
        help="Skip starting Docker Compose (use when running inside a container)",
    )
    parser.add_argument(
        "--host",
        type=str,
        default=os.environ.get("API_HOST", "127.0.0.1"),
        help="Host to bind the SaaS API server to (default: API_HOST env var, else 127.0.0.1)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=int(os.environ.get("API_PORT", "8001")),
        help="Port to bind the SaaS API server to (default: API_PORT env var, else 8001)",
    )
    return parser.parse_args()


def _is_running_in_docker() -> bool:
    """Best-effort detection of whether we are inside a container."""
    return Path("/.dockerenv").exists() or "docker" in Path("/proc/1/cgroup").read_text(
        encoding="utf-8", errors="ignore"
    ).lower()

def _run(cmd: list[str], **kwargs) -> None:
    print(f"$ {' '.join(cmd)}")
    subprocess.run(cmd, check=True, **kwargs)


def _wait_for_postgres(uri: str, timeout: int = 60) -> bool:
    try:
        import psycopg
    except ImportError:
        print("psycopg not installed; cannot check PostgreSQL readiness")
        return True

    start = time.time()
    while time.time() - start < timeout:
        try:
            conn = psycopg.connect(uri, autocommit=True)
            conn.close()
            return True
        except Exception:  # noqa: BLE001
            time.sleep(2)
    return False


def _wait_for_milvus(uri: str, timeout: int = 120) -> bool:
    try:
        from pymilvus import MilvusClient
    except ImportError:
        print("pymilvus not installed; cannot check Milvus readiness")
        return True

    start = time.time()
    while time.time() - start < timeout:
        try:
            client = MilvusClient(uri=uri)
            client.close()
            return True
        except Exception:  # noqa: BLE001
            time.sleep(2)
    return False


def _wait_for_redis(url: str, timeout: int = 60) -> bool:
    try:
        import redis
    except ImportError:
        print("redis not installed; cannot check Redis readiness")
        return True

    start = time.time()
    while time.time() - start < timeout:
        try:
            r = redis.from_url(url)
            r.ping()
            return True
        except Exception:  # noqa: BLE001
            time.sleep(2)
    return False


def main() -> None:
    args = _parse_args()
    env_file = args.env_file.resolve()

    if not env_file.exists():
        print(f"ERROR: env file not found: {env_file}", file=sys.stderr)
        sys.exit(1)

    # Tell pydantic-settings which env file to load.
    os.environ["ENV_FILE"] = str(env_file)

    # Import after ENV_FILE is set so config loads the correct file.
    from src.config import get_settings
    from src.logging_config import configure_logging
    from src.retrieval.prebuilt import prebuilt_exists

    configure_logging()
    settings = get_settings()

    # Milvus is the only vector backend, so Docker is always required.
    skip_docker = args.no_docker or _is_running_in_docker()
    if COMPOSE_FILE.exists() and not skip_docker:
        print(f"Starting Docker backing services using env file: {env_file}")
        # Only start infrastructure services; the API itself runs on the host
        # when invoked through run.py. Use `docker compose up -d` to run the
        # whole SaaS platform (api, worker, web, nginx) inside containers.
        compose_cmd = [
            "docker",
            "compose",
            "-f",
            str(COMPOSE_FILE),
            "--env-file",
            str(env_file),
            "up",
            "-d",
            "postgres",
            "redis",
            "etcd",
            "minio",
            "milvus",
        ]
        _run(compose_cmd)

        if settings.checkpointer_backend == "postgres":
            print("Waiting for PostgreSQL...")
            if not _wait_for_postgres(settings.postgres_uri):
                print("ERROR: PostgreSQL did not become ready", file=sys.stderr)
                sys.exit(1)
            print("PostgreSQL ready")

        print("Waiting for Milvus...")
        if not _wait_for_milvus(settings.milvus_uri):
            print("ERROR: Milvus did not become ready", file=sys.stderr)
            sys.exit(1)
        print("Milvus ready")

        if settings.redis_url:
            print("Waiting for Redis...")
            if not _wait_for_redis(settings.redis_url):
                print("ERROR: Redis did not become ready", file=sys.stderr)
                sys.exit(1)
            print("Redis ready")
    else:
        if skip_docker:
            reason = "Running inside a container or --no-docker passed; skipping compose"
        else:
            reason = f"Compose file not found: {COMPOSE_FILE}"
        print(f"{reason}; skipping docker compose.")

    materials_dir = BACKEND_DIR / "materials"
    if not prebuilt_exists("materials"):
        print(f"Prebuilding materials index (one-time) from {materials_dir}...")
        _run(
            [sys.executable, "-m", "src.cli.main", "setup", "-d", "materials"],
            cwd=str(BACKEND_DIR),
        )
    else:
        print("Prebuilt materials index already exists, skipping setup.")

    print(f"Starting server on http://{args.host}:{args.port}")
    _run(
        [
            sys.executable,
            "-m",
            "src.cli.main",
            "serve",
            "--host",
            str(args.host),
            "--port",
            str(args.port),
        ]
    )


if __name__ == "__main__":
    main()
