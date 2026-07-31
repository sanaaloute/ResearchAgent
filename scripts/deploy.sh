#!/usr/bin/env bash
# ===========================================================================
# deploy.sh — first-time production deployment of the Deep Research platform.
#
# Usage:
#   bash scripts/deploy.sh [--yes]
#
# What it does:
#   1. Checks docker + the compose plugin.
#   2. Bootstraps .env from .env.example and stops so you can fill in
#      secrets — unless --yes is given. Only .env is used.
#   3. Builds the api/worker/web images.
#   4. Starts the infrastructure tier (postgres, redis, milvus, minio,
#      ollama) plus the one-shot init jobs (bucket creation, model pull).
#   5. Runs database migrations (alembic) via the `migrate` profile.
#   6. Starts the application tier and waits for /ready through nginx.
#
# Re-running is safe: every step is idempotent. For code updates on an
# already-deployed host use scripts/upgrade.sh instead.
# ===========================================================================
set -euo pipefail

cd "$(dirname "$0")/.."

COMPOSE=(docker compose -f docker-compose.yml)
ASSUME_YES=0
for arg in "$@"; do
  case "$arg" in
    --yes|-y) ASSUME_YES=1 ;;
    --help|-h)
      sed -n '2,20p' "$0"; exit 0 ;;
    *) echo "Unknown argument: $arg (try --help)" >&2; exit 2 ;;
  esac
done

log()  { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33mWARN:\033[0m %s\n' "$*" >&2; }
die()  { printf '\033[1;31mERROR:\033[0m %s\n' "$*" >&2; exit 1; }

# --- 1. prerequisites -------------------------------------------------------
command -v docker >/dev/null 2>&1 || die "docker is not installed or not in PATH."
docker compose version >/dev/null 2>&1 || die "the docker compose plugin is missing (docker compose version failed)."
docker info >/dev/null 2>&1 || die "the docker daemon is not reachable (is it running?)."

# --- 2. environment file ----------------------------------------------------
if [[ ! -f .env ]]; then
  cp .env.example .env
  log "Created .env from .env.example."
  if [[ "$ASSUME_YES" -ne 1 ]]; then
    cat <<'EOF'

.env was just created. Edit it now and set at least:
  - API_JWT_SECRET            (python -c "import secrets; print(secrets.token_urlsafe(48))")
  - LLM_API_KEY / EMBEDDING_API_KEY          (platform fallback models)
  - API_LLM_CATALOG_JSON      (your purchased provider keys + tier-gated models)
  - API_PADDLE_*              (billing, or leave empty to use internal plan flow)
Then re-run: bash scripts/deploy.sh
EOF
    exit 0
  fi
  warn "Continuing with freshly generated .env because --yes was given; secrets are NOT set."
fi

# --- 2b. preflight: host ports must be free ----------------------------------
# Effective value for a compose-interpolated var: shell env beats .env beats default.
_env_val() { grep -E "^$1=" .env 2>/dev/null | tail -1 | cut -d= -f2- | tr -d '\r'; }
_effective() { local v="${!1:-}"; [[ -n "$v" ]] || v="$(_env_val "$1")"; echo "${v:-$2}"; }

check_port() {  # check_port <env-var> <default> <service>
  local var="$1" port
  port="$(_effective "$1" "$2")"
  # Skip when one of this project's own containers already publishes it (re-deploy).
  # Use `docker port` per container: `docker ps` port strings collapse ranges
  # (e.g. minio shows 9000-9001->9000-9001), which string-greps would miss.
  local name binding
  for name in $(docker ps --format '{{.Names}}' 2>/dev/null | grep '^research-'); do
    while IFS= read -r binding; do
      # binding looks like: 9000/tcp -> 0.0.0.0:9000
      if [[ "${binding##*:}" == "$port" ]]; then
        return 0
      fi
    done < <(docker port "$name" 2>/dev/null)
  done
  if command -v ss >/dev/null 2>&1 && ss -tlnH "sport = :${port}" 2>/dev/null | grep -q .; then
    die "host port ${port} ($3) is already in use. Set ${var} to a free port in .env (or stop the process using it) and re-run."
  fi
}

command -v ss >/dev/null 2>&1 || warn "'ss' not found; skipping the port preflight (docker will report any conflict)."
check_port NGINX_HOST_PORT 80 nginx
check_port API_HOST_PORT 8001 api
check_port WEB_HOST_PORT 3000 web
check_port POSTGRES_HOST_PORT 5432 postgres
check_port REDIS_HOST_PORT 6379 redis
check_port MILVUS_HOST_PORT 19530 milvus
check_port MILVUS_METRICS_HOST_PORT 9091 milvus-metrics
check_port MINIO_API_HOST_PORT 9000 minio-api
check_port MINIO_HOST_PORT 9001 minio-console
check_port OLLAMA_HOST_PORT 11434 ollama

# --- 3. build images --------------------------------------------------------
log "Building images (api, workers, web)…"
"${COMPOSE[@]}" build

# --- 4. infrastructure tier -------------------------------------------------
log "Starting infrastructure (postgres, redis, milvus, minio, ollama)…"
"${COMPOSE[@]}" up -d --remove-orphans postgres redis etcd minio milvus ollama

log "Running one-shot init jobs (minio bucket, ollama model pull)…"
"${COMPOSE[@]}" up -d minio-init ollama-pull || warn "init jobs reported a failure; check: ${COMPOSE[*]} logs minio-init ollama-pull"

# --- 5. database migrations -------------------------------------------------
log "Running database migrations (alembic upgrade head)…"
"${COMPOSE[@]}" --profile migrate run --rm migrate

# --- 6. application tier ----------------------------------------------------
log "Starting application tier (api, workers, web, nginx)…"
"${COMPOSE[@]}" up -d --remove-orphans

log "Waiting for the API to become ready (via nginx, up to 180s)…"
deadline=$(( $(date +%s) + 180 ))
until curl -fsS http://localhost/ready >/dev/null 2>&1; do
  if (( $(date +%s) > deadline )); then
    warn "API did not become ready in time. Inspect: ${COMPOSE[*]} ps && ${COMPOSE[*]} logs api"
    exit 1
  fi
  sleep 3
done

log "Deployment complete."
"${COMPOSE[@]}" ps
cat <<'EOF'

The platform is up:
  - Web app + API:   http://localhost/        (nginx, port 80)
  - Health/readiness: http://localhost/health  http://localhost/ready
Next steps:
  - Register the first user via the web app (it becomes org owner).
  - Configure HTTPS: drop certs into infra/nginx/certs and uncomment the
    443 block in infra/nginx/nginx.conf, then: bash scripts/upgrade.sh --no-git
EOF
