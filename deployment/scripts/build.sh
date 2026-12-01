#!/usr/bin/env bash
# Build the Docker image for a single IMS company instance sequentially.
# Pre-pulls the base image via `docker pull` (so `/etc/docker/daemon.json`
# registry-mirrors and max-concurrent-downloads are honored even under
# Docker 28/29 BuildKit) and pins its local digest for the build step.
# Usage: ./deployment/scripts/build.sh <instance_or_env_file> [--no-cache]
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=_common.sh
source "${SCRIPT_DIR}/_common.sh"

INSTANCE_ARG="${1:-}"
shift || true

load_and_validate_instance "${INSTANCE_ARG}"

BASE_IMG="$(read_env_var IMS_BASE_IMAGE "python:3.12-slim-bookworm")"
if ! docker image inspect "${BASE_IMG}" >/dev/null 2>&1; then
    echo "[ims] Pulling base image '${BASE_IMG}' via Docker daemon..."
    docker pull "${BASE_IMG}"
fi

PINNED_DIGEST="$(docker image inspect --format '{{if .RepoDigests}}{{index .RepoDigests 0}}{{end}}' "${BASE_IMG}" 2>/dev/null || true)"
if [[ -n "${PINNED_DIGEST}" ]]; then
    export IMS_BASE_IMAGE="${PINNED_DIGEST}"
fi

if ! docker buildx version >/dev/null 2>&1; then
    export COMPOSE_BAKE=false
fi
echo "[ims] Building image ${IMS_IMAGE_NAME}:${IMS_IMAGE_TAG} for project '${COMPOSE_PROJECT_NAME}'..."
compose_cmd build "$@" app
echo "[ims] Build finished: ${IMS_IMAGE_NAME}:${IMS_IMAGE_TAG}"
