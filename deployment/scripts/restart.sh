#!/usr/bin/env bash
# Restart a single IMS instance without interrupting Nginx or other instances.
# Usage: ./deployment/scripts/restart.sh <instance_or_env_file> [service]
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=_common.sh
source "${SCRIPT_DIR}/_common.sh"

INSTANCE_ARG="${1:-}"
shift || true

load_and_validate_instance "${INSTANCE_ARG}"

echo "[ims] Restarting '${COMPOSE_PROJECT_NAME}' $*"
compose_cmd restart "$@"
compose_cmd ps
