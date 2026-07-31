# High availability & horizontal scaling runbook

How to scale each tier of the Deep Research platform and what still needs
attention before calling the setup highly available.

## TL;DR

| Tier | Scaling mechanism | HA-ready? |
|------|-------------------|-----------|
| `api` (FastAPI) | Stateless — compose `--scale` or k8s replicas | Yes, except local storage (see below) |
| `worker-ingestion` / `worker-research` (Celery) | Stateless — replicas x `--concurrency` | Yes, except local storage |
| `web` (Next.js) | Stateless — replicas | Yes |
| Postgres | Managed service or Patroni/CloudNativePG | External dependency |
| Redis | Managed service or Sentinel | External dependency |
| Milvus | Cluster mode (helm) or Zilliz Cloud | External dependency |
| Object/file storage | `API_STORAGE_BACKEND=s3` | Local disk today — see below |

## 1. Stateless tier (api / workers / web)

### Docker Compose

The compose services have no `container_name` pins, so:

```bash
docker compose up -d --scale api=3 --scale worker-research=3 --scale worker-ingestion=2 --scale web=2
```

`infra/nginx/nginx.conf` uses Docker's embedded DNS (`resolver 127.0.0.11`)
with variable-based `proxy_pass`, so nginx re-resolves `api` / `web` at
request time and round-robins across all replicas — no nginx reload or config
edit needed when scaling. Tradeoffs (documented in the config header):
DNS round-robin only (no least-connections) and no upstream keepalive pooling.

Per-container concurrency knobs:

- `WEB_CONCURRENCY` — uvicorn workers per `api` container.
- `CELERY_INGESTION_CONCURRENCY` / `CELERY_RESEARCH_CONCURRENCY` — Celery
  worker processes per container.

Rough capacity: api throughput ≈ replicas × `WEB_CONCURRENCY`; research-run
throughput ≈ `worker-research` replicas × `CELERY_RESEARCH_CONCURRENCY`.

### Kubernetes

Baseline manifests live in `infra/k8s/` (see its README): Deployments for
`api` (3 replicas), `worker-ingestion` (2), `worker-research` (3), `web` (2),
ClusterIP Services, an nginx Ingress with SSE-friendly annotations, and a
migrate Job. All rollouts use `maxUnavailable: 0` so capacity never dips
during upgrades. Queue-depth autoscaling (KEDA) is documented as an option in
the worker manifests.

**Migrations**: always run the migrate Job (compose: `--profile migrate up
migrate`; k8s: `migrate-job.yaml`) with the new image *before* rolling the
api/worker Deployments. Migrations are deliberately not in any container's
startup command so N replicas never race them.

## 2. Stateful tier

Do not run these as single containers (or raw StatefulSets) in production:

- **Postgres**: use a managed service (Cloud SQL / RDS / Azure Database for
  PostgreSQL) or in-cluster HA with [CloudNativePG](https://cloudnative-pg.io/)
  or [Patroni](https://github.com/zalando/patroni). Point `POSTGRES_URI` at
  the primary endpoint. Alembic migrations are the only schema writer and run
  single-instance via the migrate Job.
- **Redis**: managed (ElastiCache / MemoryStore) or Sentinel (e.g. Bitnami
  chart with `sentinel.enabled=true`). Redis carries the Celery broker, rate
  limiting, and SSE pub/sub — losing it mid-run means lost task messages; use
  persistence (AOF) at minimum, Sentinel/replication for real HA.
- **Milvus**: cluster mode via the official
  [milvus-helm chart](https://github.com/zilliztech/milvus-helm)
  (`cluster.enabled=true`, backed by etcd + S3/MinIO), or
  [Zilliz Cloud](https://zilliz.com/cloud). Standalone Milvus (as in
  `docker-compose.yml`) is a single point of failure.
- **Embeddings (Ollama)**: the compose default is a single local Ollama
  container. For HA, front it with a load balancer across N GPU nodes or use
  a managed embeddings endpoint (`EMBEDDING_BASE_URL`).

## 3. Remaining single-host coupling: local filesystem storage

The default `API_STORAGE_BACKEND=local` writes uploads, outputs, and workspace
indexes to container-local/bind-mounted paths (`API_UPLOAD_DIR`,
`backend/outputs`, `API_INDEX_DIR`). With more than one api/worker replica —
or any pod reschedule in k8s — a file written by replica A is invisible to
replica B. **This is the main thing standing between the current stack and
true horizontal scaling.**

Fix: use the S3/MinIO storage backend (being implemented in parallel) by
setting `API_STORAGE_BACKEND=s3` plus its bucket/endpoint settings, so all
replicas share object storage. Until then, horizontal scaling of api/workers
is only safe with a shared POSIX mount (e.g. NFS/EFS/ReadWriteMany PVC)
standing in for object storage.

## 4. Backups

- **Postgres**: scheduled `pg_dump` (or managed-service snapshots/PITR).
  Example: `pg_dump "$POSTGRES_URI" | gzip > backup-$(date +%F).sql.gz`.
  Test restores regularly.
- **Milvus**: use managed snapshots (Zilliz) or back up the underlying object
  storage (MinIO/S3 bucket) plus etcd metadata — see the Milvus backup tool
  (`milvus-backup`). A re-embed-from-source restore is possible but slow;
  prefer snapshots.
- **Object storage**: once on S3/MinIO, enable bucket versioning and/or
  cross-region replication. With `API_STORAGE_BACKEND=local`, back up
  `backend/uploads`, `backend/outputs`, and `.data/ws_indexes` directly.
- **Redis**: ephemeral by design (broker/rate-limit/SSE); AOF persistence
  covers restart blips, no backups needed.

## 5. Observability

Already exposed by the api:

- `GET /health` — liveness (process up).
- `GET /ready` — readiness; checks DB/Redis/Milvus connectivity, returns 503
  with per-dependency status until everything is reachable. Used by the k8s
  readiness probe.
- `GET /metrics` — Prometheus metrics (via prometheus-fastapi-instrumentator).

Suggested alerts:

- `/ready` returning 503 for > 2 min (dependency outage or broken deploy).
- HTTP 5xx rate on `/api/` above baseline.
- Celery queue depth growing (research/ingestion backlog) — scrape via
  Redis exporter or Celery events; scale workers when sustained.
- Celery worker heartbeat loss (`celery inspect ping` empty while tasks are
  queued).
- Disk usage on Postgres and (while `local` storage is in use) the uploads
  volume.
- Postgres connections near `max_connections` (each api/worker replica opens
  a pool — sizing must account for replicas × pool size).

## 6. Failure-mode cheat sheet

| Failure | Impact | Behavior |
|---------|--------|----------|
| One api replica dies | None | DNS RR / Service routes around it; SSE clients of that replica must reconnect |
| One worker dies | Reduced throughput | Celery redelivers unacked tasks to surviving workers |
| nginx dies | Full outage | Single instance in compose — restart it; in k8s the ingress controller is replicated |
| Redis down | Tasks stop, SSE stops, rate limiting fails | `/ready` goes 503; restore Redis, no data loss expected |
| Postgres down | Everything fails | `/ready` 503; restore/failover, migrations unaffected |
| Milvus down | Retrieval/chat/research fail | `/ready` 503 |
