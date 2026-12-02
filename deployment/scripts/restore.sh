#!/usr/bin/env bash
# Restore a PostgreSQL dump (and optional persistent files archive) for one IMS instance.
# Usage: ./deployment/scripts/restore.sh <instance_or_env_file> <db_dump.sql.gz|db_dump.sql> [files_archive.tar.gz] [--yes-i-am-sure]
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=_common.sh
source "${SCRIPT_DIR}/_common.sh"

INSTANCE_ARG="${1:-}"
DB_BACKUP_FILE="${2:-}"
FILES_ARCHIVE=""
SKIP_CONFIRM="false"

shift 2 || true
while [[ $# -gt 0 ]]; do
    case "$1" in
        --yes-i-am-sure)
            SKIP_CONFIRM="true"
            shift
            ;;
        *)
            FILES_ARCHIVE="$1"
            shift
            ;;
    esac
done

if [[ -z "${INSTANCE_ARG}" ]] || [[ -z "${DB_BACKUP_FILE}" ]]; then
    echo "Usage: $0 <instance_or_env_file> <db_dump.sql.gz|db_dump.sql> [files_archive.tar.gz]" >&2
    exit 1
fi

if [[ ! -f "${DB_BACKUP_FILE}" ]]; then
    echo "ERROR: Database backup file not found: ${DB_BACKUP_FILE}" >&2
    exit 1
fi

if [[ -n "${FILES_ARCHIVE}" ]] && [[ ! -f "${FILES_ARCHIVE}" ]]; then
    echo "ERROR: Application files archive not found: ${FILES_ARCHIVE}" >&2
    exit 1
fi

load_and_validate_instance "${INSTANCE_ARG}"
ensure_proxy_network

if [[ "${SKIP_CONFIRM}" != "true" ]]; then
    echo "WARNING: This will overwrite database '${POSTGRES_DB}' in instance '${COMPOSE_PROJECT_NAME}'."
    echo "Other IMS company instances will NOT be affected."
    read -r -p "Type 'RESTORE ${COMPOSE_PROJECT_NAME}' to proceed: " confirm_text
    if [[ "${confirm_text}" != "RESTORE ${COMPOSE_PROJECT_NAME}" ]]; then
        echo "Restore cancelled."
        exit 1
    fi
fi

echo "[ims-restore] Ensuring PostgreSQL is running and stopping app container for '${COMPOSE_PROJECT_NAME}'..."
compose_cmd up -d db
compose_cmd stop app

echo "[ims-restore] Restoring database '${POSTGRES_DB}' from ${DB_BACKUP_FILE}..."
if [[ "${DB_BACKUP_FILE}" == *.gz ]]; then
    gzip -t "${DB_BACKUP_FILE}"
    gzip -dc "${DB_BACKUP_FILE}" | compose_cmd exec -T db \
        psql -v ON_ERROR_STOP=1 -U "${POSTGRES_USER}" -d "${POSTGRES_DB}" >/dev/null
else
    compose_cmd exec -T db \
        psql -v ON_ERROR_STOP=1 -U "${POSTGRES_USER}" -d "${POSTGRES_DB}" < "${DB_BACKUP_FILE}" >/dev/null
fi

if [[ -n "${FILES_ARCHIVE}" ]]; then
    echo "[ims-restore] Restoring persistent application files from ${FILES_ARCHIVE}..."
    gzip -t "${FILES_ARCHIVE}"
    compose_cmd run --rm --no-deps --entrypoint tar app \
        -xzf - -C /var/lib/ims < "${FILES_ARCHIVE}"
fi

echo "[ims-restore] Starting application container for '${COMPOSE_PROJECT_NAME}'..."
compose_cmd up -d app
compose_cmd ps
echo "[ims-restore] Restore completed successfully for '${COMPOSE_PROJECT_NAME}'."
