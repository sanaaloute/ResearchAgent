# Deep Research Platform

Evidence-based deep research over your own documents and the internet —
**LangGraph + FastAPI + Next.js + PostgreSQL + Milvus + Redis + Celery**.

[中文版本](README.zh.md)

This repository contains two things:

1. **The SaaS platform** (`backend/api/` + `frontend/`): a multi-tenant Deep Research product with
   workspaces, document ingestion (PDF/DOCX/MD/TXT/CSV/XLSX/HTML/images-OCR),
   hybrid retrieval, cited chat, deep-research runs with human approval,
   report export (MD/JSON/HTML/PDF/DOCX), RBAC, quotas, billing plans, audit
   logs, and a Next.js frontend.
2. **The research core** (`backend/src/`): the original LangGraph pipeline — hybrid
   retrieval, parallel research agents, deterministic citation verification,
   human-in-the-loop review — reused by the platform as its research engine,
   and still runnable standalone through the CLI (`backend/src/cli`).

## Repository layout

```
frontend/        Next.js 15 frontend (TypeScript, Tailwind, shadcn-style UI)
backend/
  api/           SaaS FastAPI backend (REST /api/v1, JWT+RBAC, Alembic, Celery)
  src/           LangGraph research core (graph, nodes, retrieval, verification)
  tests/         Research-core pytest suite
  api/tests/     SaaS API pytest suite
  scripts/       Build/validation helpers
infra/nginx/     Reverse proxy (HTTPS-ready)
docs/            API contract (docs/api-contract.md) and specs
```

## Run the platform with Docker (recommended)

```bash
cp .env.example .env
# Edit .env: set API_JWT_SECRET, LLM_* / API_LLM_CATALOG_JSON and
# EMBEDDING_* (see the .env comments for generation commands).

# Run migrations before the first start (and after upgrades):
docker compose --profile migrate up migrate

docker compose up -d
```

Services: PostgreSQL, Redis, Milvus (+etcd/minio), Ollama (embeddings),
`api` (FastAPI on :8001), `worker-ingestion` + `worker-research` (Celery),
`web` (Next.js on :3000), `nginx` (on :80). Open **http://localhost**.

Production deployment (restart policies included, only nginx publishes a
port — default 80, override with `NGINX_HOST_PORT` in .env). For a full
rollout or update on a server, use the wrapper scripts (they handle .env
bootstrap, image builds, migrations, startup order and readiness checks):

```bash
bash scripts/deploy.sh    # first-time deployment
bash scripts/upgrade.sh   # pull code, rebuild, migrate, rolling restart
```

For horizontal scaling (`--scale` + nginx DNS round-robin), Kubernetes
manifests (`infra/k8s/`), and the HA roadmap, see **[docs/ha.md](docs/ha.md)**.

## Run the platform without Docker

```bash
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r backend/requirements.txt -r backend/api/requirements.txt

# Backend (needs PostgreSQL + Redis reachable; sqlite works for dev:
#   API_DATABASE_URL=sqlite+aiosqlite:///./dev.db  CELERY_TASK_ALWAYS_EAGER=true)
cd backend/api
alembic upgrade head
uvicorn app.main:app --port 8001
# Worker (separate shell, from backend/api):
celery -A app.worker.celery_app:celery_app worker -Q ingestion,research,celery

# Frontend (separate shell)
cd frontend && npm install && npm run dev   # http://localhost:3000
```

## Research core (standalone)

The research core still runs without the platform via the CLI:

```bash
cd backend
python -m src.cli.main setup -d materials
python -m src.cli.main run -q "..." -d materials
python -m src.cli.main resume --thread-id <tid> --approve
```

`cd backend && python -m src.cli.main serve` (or the `cd backend && python run.py` one-command launcher)
starts the SaaS API (`backend/api`, `uvicorn app.main:app`) with `backend/api` and
`backend/` on `PYTHONPATH`.

## Configuration

Copy `.env.example` to `.env` and fill in at least:

| Variable | Purpose |
|----------|---------|
| `LLM_BASE_URL` / `LLM_API_KEY` / `LLM_MODEL` | Platform default LLM (OpenAI-compatible) |
| `LLM_PROVIDER` | `openai`, `ollama`, `openrouter`, `grok`, `anthropic`, `gemini`, `deepseek`, `groq`, `mistral`, `tokenfree`, `kimi` |
| `API_LLM_CATALOG_JSON` | Platform-managed LLM catalog (providers/models with plan tiers) offered to users in Settings |
| `EMBEDDING_BASE_URL` / `EMBEDDING_API_KEY` / `EMBEDDING_MODEL` | Platform-managed embeddings |
| `API_DATABASE_URL` | Async SQLAlchemy URL (asyncpg / aiosqlite) |
| `API_JWT_SECRET` | JWT signing secret |
| `API_REDIS_URL` | Redis (rate limiting, Celery, SSE pub/sub) |

End users pick an LLM provider/model in **Settings** from the platform-managed
catalog (gated by plan tier); credentials and the embedding model are
platform-managed. All other settings are documented in `.env.example`.

## Tests

```bash
cd backend && python -m pytest tests/ -q            # research core (70 tests)
cd backend/api && python -m pytest tests/ -q        # SaaS API (104 tests)
cd frontend && npm test && npm run build            # frontend
```

## Notes

- Do not commit API keys. Keep them in `.env` only.
- The default Docker setup uses a local Ollama container only for embeddings. LLM calls use the provider configured in `.env` (or the user's own key).
- For the research-core architecture, agent roles, and tool definitions, see `AGENTS.md`.
- The REST API surface is specified in `docs/api-contract.md`.
