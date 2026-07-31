# SaaS API backend (FastAPI) + Celery worker image.
# Includes the research core (src/) and tesseract for OCR ingestion.
FROM python:3.13-slim AS base

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_RETRIES=10 \
    PIP_TIMEOUT=60

RUN set -eux; \
    for i in $(seq 1 5); do \
        apt-get update -o Acquire::Retries=3 && break; \
        echo "apt-get update attempt $i failed, retrying in 10s..."; \
        sleep 10; \
    done; \
    apt-get install -y --no-install-recommends -o Acquire::Retries=3 \
        tesseract-ocr curl pkg-config xmlsec1 libxmlsec1-dev; \
    rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY backend/requirements.lock ./requirements.lock
RUN pip install -r requirements.lock

COPY backend/src/ ./src/
COPY backend/api/ ./api/
RUN test -d api/alembic || (echo "ERROR: api/alembic directory is missing after COPY" && exit 1)

ENV PYTHONPATH=/app:/app/api

EXPOSE 8000

# Default: serve the API with WEB_CONCURRENCY uvicorn workers (default 2).
# Migrations run separately via the compose `migrate` service so multiple
# api/worker replicas never race `alembic upgrade head`.
# The worker services override this command entirely.
CMD uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers ${WEB_CONCURRENCY:-2}
