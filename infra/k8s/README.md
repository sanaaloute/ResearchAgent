# Kubernetes manifests (baseline)

Plain-YAML production baseline for the Deep Research platform. No Helm, no
kustomize, no operators — deliberately minimal. See `docs/ha.md` for the
broader HA story.

## What is / is not included

Included: `api`, `worker-ingestion`, `worker-research`, `web` Deployments +
Services, an nginx-class Ingress, and a one-off Alembic migrate Job.

**Not included on purpose: Postgres, Redis, and Milvus StatefulSets.** Running
stateful datastores on raw StatefulSets is not HA. In production use managed
services or operators:

- **Postgres**: a managed service (Cloud SQL / RDS / Azure Database for
  PostgreSQL), or in-cluster HA via
  [CloudNativePG](https://cloudnative-pg.io/) or
  [Patroni](https://github.com/zalando/patroni) (e.g. the Zalando
  postgres-operator).
- **Redis**: a managed service (ElastiCache / MemoryStore / Azure Cache), or
  Redis Sentinel — e.g. the
  [Bitnami Redis chart](https://github.com/bitnami/charts/tree/main/bitnami/redis)
  with `sentinel.enabled=true`.
- **Milvus**: cluster mode via the official
  [milvus-helm chart](https://github.com/zilliztech/milvus-helm)
  (`cluster.enabled=true`), or [Zilliz Cloud](https://zilliz.com/cloud).

Point the app at them via the ConfigMap/Secret below (`POSTGRES_URI`,
`REDIS_URL`, `MILVUS_URI`).

## Prerequisites

- A Kubernetes cluster with the
  [ingress-nginx controller](https://kubernetes.github.io/ingress-nginx/deploy/)
  installed.
- Optional: [cert-manager](https://cert-manager.io/) for TLS (uncomment the
  annotated lines in `ingress.yaml`).
- Reachable Postgres, Redis, and Milvus (managed or operator-run, see above).

## Build and push images

The manifests reference `registry.example.com/deepresearch/api:IMAGE_TAG` and
`registry.example.com/deepresearch/web:IMAGE_TAG`. Replace the registry and
substitute `IMAGE_TAG` (e.g. a git SHA) before applying:

```bash
REGISTRY=registry.example.com/deepresearch
IMAGE_TAG=$(git rev-parse --short HEAD)

docker build -t $REGISTRY/api:$IMAGE_TAG -f backend/api/Dockerfile .
docker build -t $REGISTRY/web:$IMAGE_TAG \
  --build-arg BACKEND_URL=http://api.deepresearch.svc.cluster.local:8000 \
  -f frontend/Dockerfile .
docker push $REGISTRY/api:$IMAGE_TAG && docker push $REGISTRY/web:$IMAGE_TAG

# Substitute registry + tag in the manifests (or use sed/yq/envsubst):
find infra/k8s -name '*.yaml' -exec sed -i \
  -e "s|registry.example.com/deepresearch|$REGISTRY|g" \
  -e "s|IMAGE_TAG|$IMAGE_TAG|g" {} +
```

## Configuration: ConfigMap and Secret

Both are referenced via `envFrom` by every Deployment. Adjust values to your
environment (see `.env.example` for the full variable list).

```bash
kubectl create namespace deepresearch   # or: kubectl apply -f infra/k8s/namespace.yaml

# Non-secret config:
kubectl -n deepresearch create configmap deepresearch-config \
  --from-literal=MILVUS_URI=http://milvus.milvus.svc.cluster.local:19530 \
  --from-literal=EMBEDDING_BASE_URL=https://your-embedding-endpoint/v1 \
  --from-literal=EMBEDDING_MODEL=nomic-embed-text \
  --from-literal=API_CORS_ORIGINS='["https://deepresearch.example.com"]' \
  --from-literal=API_STORAGE_BACKEND=s3

# Secrets (never commit these):
kubectl -n deepresearch create secret generic deepresearch-secrets \
  --from-literal=POSTGRES_URI='postgresql://user:pass@your-pg-host:5432/research?sslmode=require' \
  --from-literal=REDIS_URL='redis://:pass@your-redis-host:6379/0' \
  --from-literal=API_CELERY_BROKER_URL='redis://:pass@your-redis-host:6379/1' \
  --from-literal=API_CELERY_RESULT_BACKEND='redis://:pass@your-redis-host:6379/2' \
  --from-literal=API_JWT_SECRET='<openssl rand -hex 32>' \
  --from-literal=API_SECRET_ENCRYPTION_KEY='<fernet key>' \
  --from-literal=EMBEDDING_API_KEY='...' \
  --from-literal=LLM_API_KEY='...'
```

Note: the compose stack sets `POSTGRES_URI`/`REDIS_URL` as plain environment
variables; here they live in the Secret because they embed credentials.

## Deploy (order matters)

```bash
kubectl apply -f infra/k8s/namespace.yaml
# create deepresearch-config + deepresearch-secrets (see above)

# 1. Migrate the database first — never let api replicas race migrations.
kubectl apply -f infra/k8s/migrate-job.yaml
kubectl -n deepresearch wait --for=condition=complete job/migrate --timeout=300s

# 2. Stateless tier.
kubectl apply -f infra/k8s/api-deployment.yaml -f infra/k8s/api-service.yaml
kubectl apply -f infra/k8s/worker-ingestion-deployment.yaml \
              -f infra/k8s/worker-research-deployment.yaml
kubectl apply -f infra/k8s/web-deployment.yaml -f infra/k8s/web-service.yaml

# 3. Edge. Edit the host + uncomment TLS in ingress.yaml first.
kubectl apply -f infra/k8s/ingress.yaml
```

For upgrades: bump `IMAGE_TAG`, re-run the migrate Job with the new image
(delete the old Job first: `kubectl -n deepresearch delete job migrate`),
then `kubectl apply` the Deployments (rolling update, `maxUnavailable: 0`).

## Scaling guidance

- `api`: `kubectl -n deepresearch scale deploy/api --replicas=5`. Tune
  `WEB_CONCURRENCY` (uvicorn workers per pod) vs replica count; readiness via
  `/ready` keeps unready pods out of the Service.
- `worker-ingestion` / `worker-research`: scale replicas and/or
  `--concurrency`. For queue-depth autoscaling use
  [KEDA](https://keda.sh) with a Redis scaler (see the comment in the worker
  manifests).
- `web`: usually 2 replicas is enough; scale for CDN-less traffic spikes.
- SSE connections are long-lived: during rollouts, `maxUnavailable: 0` plus
  the ingress `proxy-read-timeout: "3600"` annotation keeps event streams
  alive. Clients are expected to reconnect if a pod is drained mid-run.
