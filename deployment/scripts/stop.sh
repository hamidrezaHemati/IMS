#!/usr/bin/env bash
# Stop a single IMS instance cleanly without deleting containers or volumes.
# Usage: ./deployment/scripts/stop.sh <instance_or_env_file>
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=_common.sh
source "${SCRIPT_DIR}/_common.sh"

load_and_validate_instance "${1:-}"

echo "[ims] Stopping instance '${COMPOSE_PROJECT_NAME}' (persistent volumes are preserved)..."
compose_cmd stop
compose_cmd ps -a
