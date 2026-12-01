#!/usr/bin/env bash
# Shared helper library for instance-scoped IMS management scripts.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
COMPOSE_FILE="${REPO_ROOT}/docker-compose.yml"

resolve_env_file() {
    local target="${1:-}"
    if [[ -z "${target}" ]]; then
        echo "ERROR: Instance name or path to .env file is required." >&2
        echo "Example: $0 afra   OR   $0 deployment/instances/afra.env" >&2
        exit 1
    fi

    if [[ -f "${target}" ]]; then
        ENV_FILE="$(cd "$(dirname "${target}")" && pwd)/$(basename "${target}")"
    elif [[ -f "${REPO_ROOT}/deployment/instances/${target}.env" ]]; then
        ENV_FILE="${REPO_ROOT}/deployment/instances/${target}.env"
    else
        echo "ERROR: Environment file not found for '${target}'." >&2
        echo "Expected '${REPO_ROOT}/deployment/instances/${target}.env' or an explicit file path." >&2
        exit 1
    fi
}

read_env_var() {
    local key="$1"
    local default_val="${2:-}"
    local raw_line
    raw_line="$(grep -E "^[[:space:]]*${key}=" "${ENV_FILE}" | tail -n 1 || true)"
    if [[ -z "${raw_line}" ]]; then
        printf '%s' "${default_val}"
        return 0
    fi
    local val="${raw_line#*=}"
    val="${val#"${val%%[![:space:]]*}"}"
    val="${val%"${val##*[![:space:]]}"}"
    if [[ "${val}" =~ ^\"(.*)\"$ ]]; then
        val="${BASH_REMATCH[1]}"
    elif [[ "${val}" =~ ^\'(.*)\'$ ]]; then
        val="${BASH_REMATCH[1]}"
    fi
    printf '%s' "${val}"
}

load_and_validate_instance() {
    local target="${1:-}"
    resolve_env_file "${target}"

    COMPOSE_PROJECT_NAME="$(read_env_var COMPOSE_PROJECT_NAME "")"
    IMS_IMAGE_NAME="$(read_env_var IMS_IMAGE_NAME "")"
    IMS_IMAGE_TAG="$(read_env_var IMS_IMAGE_TAG "1.0.0")"
    IMS_PROXY_NETWORK="$(read_env_var IMS_PROXY_NETWORK "ims_proxy")"
    IMS_UPSTREAM_ALIAS="$(read_env_var IMS_UPSTREAM_ALIAS "")"
    IMS_DOMAIN="$(read_env_var IMS_DOMAIN "")"
    POSTGRES_DB="$(read_env_var POSTGRES_DB "")"
    POSTGRES_USER="$(read_env_var POSTGRES_USER "")"
    POSTGRES_PASSWORD="$(read_env_var POSTGRES_PASSWORD "")"
    IMS_SECRET_KEY="$(read_env_var IMS_SECRET_KEY "")"
    IMS_ADMIN_PASSWORD="$(read_env_var IMS_ADMIN_PASSWORD "")"

    if [[ -z "${COMPOSE_PROJECT_NAME}" ]] || [[ ! "${COMPOSE_PROJECT_NAME}" =~ ^[a-z0-9][a-z0-9_-]*$ ]]; then
        echo "ERROR: Invalid or missing COMPOSE_PROJECT_NAME in ${ENV_FILE}." >&2
        echo "Use lowercase letters, numbers, hyphens, or underscores (e.g., ims-afra)." >&2
        exit 1
    fi

    if [[ "${COMPOSE_PROJECT_NAME}" == "ims-proxy" ]]; then
        echo "ERROR: COMPOSE_PROJECT_NAME cannot be 'ims-proxy' (reserved for central Nginx)." >&2
        exit 1
    fi

    local required_vars=(
        IMS_IMAGE_NAME
        IMS_UPSTREAM_ALIAS
        POSTGRES_DB
        POSTGRES_USER
        POSTGRES_PASSWORD
        IMS_SECRET_KEY
        IMS_ADMIN_PASSWORD
    )
    for var_name in "${required_vars[@]}"; do
        local val="${!var_name}"
        if [[ -z "${val}" ]]; then
            echo "ERROR: Required setting '${var_name}' is empty in ${ENV_FILE}." >&2
            exit 1
        fi
        if [[ "${val}" == CHANGE_ME* ]]; then
            echo "ERROR: '${var_name}' in ${ENV_FILE} still has placeholder '${val}'." >&2
            echo "Generate real secrets first (e.g. ./deployment/scripts/init-env.sh afra)." >&2
            exit 1
        fi
    done
}

ensure_proxy_network() {
    if ! docker network inspect "${IMS_PROXY_NETWORK}" >/dev/null 2>&1; then
        echo "[ims] Creating shared external Docker network '${IMS_PROXY_NETWORK}'..."
        docker network create "${IMS_PROXY_NETWORK}" >/dev/null
    fi
}

compose_cmd() {
    docker compose \
        -f "${COMPOSE_FILE}" \
        -p "${COMPOSE_PROJECT_NAME}" \
        --env-file "${ENV_FILE}" \
        "$@"
}
