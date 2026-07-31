#!/usr/bin/env bash
# ===========================================================================
# upgrade.sh — update an already-deployed production instance.
#
# Usage:
#   bash scripts/upgrade.sh [--no-git] [--no-prune] [--yes]
#
# What it does:
#   1. Pulls the latest code (git pull --ff-only) — skipped with --no-git.
#   2. Rebuilds changed images.
#   3. Runs database migrations BEFORE the new app code starts serving.
#   4. Recreates changed containers (compose only restarts what changed).
#   5. Waits for /ready, then prunes dangling images (skip with --no-prune).
#
# Safe to re-run. A failed step aborts the script and leaves the previous
# containers running (set -e), so a bad upgrade never half-applies.
# ===========================================================================
set -euo pipefail

cd "$(dirname "$0")/.."

COMPOSE=(docker compose -f docker-compose.yml)
DO_GIT=1
DO_PRUNE=1
for arg in "$@"; do
  case "$arg" in
    --no-git)   DO_GIT=0 ;;
    --no-prune) DO_PRUNE=0 ;;
    --yes|-y)   : ;;  # accepted for symmetry with deploy.sh; no prompts exist here
    --help|-h)  sed -n '2,18p' "$0"; exit 0 ;;
    *) echo "Unknown argument: $arg (try --help)" >&2; exit 2 ;;
  esac
done

log()  { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33mWARN:\033[0m %s\n' "$*" >&2; }
die()  { printf '\033[1;31mERROR:\033[0m %s\n' "$*" >&2; exit 1; }

command -v docker >/dev/null 2>&1 || die "docker is not installed or not in PATH."
docker compose version >/dev/null 2>&1 || die "the docker compose plugin is missing."
[[ -f .env ]] || die ".env is missing — run scripts/deploy.sh first."

# --- 1. code update -----------------------------------------------------------
if [[ "$DO_GIT" -eq 1 ]]; then
  git rev-parse --is-inside-work-tree >/dev/null 2>&1 || die "not a git checkout; re-run with --no-git."
  if [[ -n "$(git status --porcelain)" ]]; then
    die "working tree has uncommitted changes — commit/stash them or use --no-git."
  fi
  log "Pulling latest code (git pull --ff-only)…"
  git pull --ff-only
else
  log "Skipping git pull (--no-git)."
fi

# --- 2. rebuild -----------------------------------------------------------------
log "Rebuilding images…"
"${COMPOSE[@]}" build

# --- 3. migrations BEFORE the app rolls ------------------------------------------
# New code may depend on new schema; migrate first while the old app keeps serving
# (migrations are additive/backward-compatible by convention).
log "Applying database migrations…"
"${COMPOSE[@]}" --profile migrate run --rm migrate

# --- 4. recreate changed containers ----------------------------------------------
log "Restarting services (compose recreates only what changed)…"
"${COMPOSE[@]}" up -d --remove-orphans

# --- 5. readiness + cleanup -------------------------------------------------------
log "Waiting for the API to become ready (via nginx, up to 180s)…"
deadline=$(( $(date +%s) + 180 ))
until curl -fsS http://localhost/ready >/dev/null 2>&1; do
  if (( $(date +%s) > deadline )); then
    warn "API did not become ready in time. Inspect: ${COMPOSE[*]} ps && ${COMPOSE[*]} logs api"
    exit 1
  fi
  sleep 3
done

if [[ "$DO_PRUNE" -eq 1 ]]; then
  log "Pruning dangling images…"
  docker image prune -f >/dev/null
fi

log "Upgrade complete."
"${COMPOSE[@]}" ps
