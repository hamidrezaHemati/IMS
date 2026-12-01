#!/usr/bin/env bash
# View logs for a single IMS instance.
# Usage: ./deployment/scripts/logs.sh <instance_or_env_file> [app|db]
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=_common.sh
source "${SCRIPT_DIR}/_common.sh"

INSTANCE_ARG="${1:-}"
shift || true

load_and_validate_instance "${INSTANCE_ARG}"
compose_cmd logs -f --tail=150 "$@"
