#!/usr/bin/env bash
# Start PostgreSQL and application containers for a single IMS instance.
# Usage: ./deployment/scripts/start.sh <instance_or_env_file>
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=_common.sh
source "${SCRIPT_DIR}/_common.sh"

load_and_validate_instance "${1:-}"
ensure_proxy_network

echo "[ims] Starting instance '${COMPOSE_PROJECT_NAME}'..."
compose_cmd up -d
compose_cmd ps
