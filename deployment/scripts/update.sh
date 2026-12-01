#!/usr/bin/env bash
# Rebuild and roll out an application update for a single IMS instance safely.
# Never deletes PostgreSQL or application volumes, and does not interrupt Nginx
# or other company instances.
# Usage: ./deployment/scripts/update.sh <instance_or_env_file>
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=_common.sh
source "${SCRIPT_DIR}/_common.sh"

load_and_validate_instance "${1:-}"
ensure_proxy_network

echo "[ims] Rebuilding application image '${IMS_IMAGE_NAME}:${IMS_IMAGE_TAG}' for '${COMPOSE_PROJECT_NAME}'..."
compose_cmd build app

echo "[ims] Recreating application container for '${COMPOSE_PROJECT_NAME}' (database volume preserved)..."
compose_cmd up -d --no-deps app

echo "[ims] Pruning dangling unnamed build layers..."
docker image prune -f >/dev/null 2>&1 || true

compose_cmd ps
