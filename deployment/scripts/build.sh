#!/usr/bin/env bash
# Build the Docker image for a single IMS company instance sequentially.
# Usage: ./deployment/scripts/build.sh <instance_or_env_file> [--no-cache]
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=_common.sh
source "${SCRIPT_DIR}/_common.sh"

INSTANCE_ARG="${1:-}"
shift || true

load_and_validate_instance "${INSTANCE_ARG}"

echo "[ims] Building image ${IMS_IMAGE_NAME}:${IMS_IMAGE_TAG} for project '${COMPOSE_PROJECT_NAME}'..."
compose_cmd build "$@" app
echo "[ims] Build finished: ${IMS_IMAGE_NAME}:${IMS_IMAGE_TAG}"
