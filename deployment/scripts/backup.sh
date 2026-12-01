#!/usr/bin/env bash
# Create a verified PostgreSQL + persistent files backup for a single IMS instance.
# Usage: ./deployment/scripts/backup.sh <instance_or_env_file> [backup_root_dir] [--keep-days N]
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=_common.sh
source "${SCRIPT_DIR}/_common.sh"

INSTANCE_ARG="${1:-}"
shift || true

BACKUP_ROOT="${REPO_ROOT}/deployment/backups"
KEEP_DAYS=0

while [[ $# -gt 0 ]]; do
    case "$1" in
        --keep-days)
            KEEP_DAYS="${2:-0}"
            shift 2
            ;;
        *)
            BACKUP_ROOT="$1"
            shift
            ;;
    esac
done

load_and_validate_instance "${INSTANCE_ARG}"

TIMESTAMP="$(date -u +%Y%m%dT%H%M%SZ)"
INSTANCE_BACKUP_DIR="${BACKUP_ROOT}/${COMPOSE_PROJECT_NAME}"

umask 077
mkdir -p "${INSTANCE_BACKUP_DIR}"
chmod 700 "${INSTANCE_BACKUP_DIR}"

DB_DUMP_FILE="${INSTANCE_BACKUP_DIR}/${COMPOSE_PROJECT_NAME}_db_${TIMESTAMP}.sql.gz"
APP_FILES_ARCHIVE="${INSTANCE_BACKUP_DIR}/${COMPOSE_PROJECT_NAME}_files_${TIMESTAMP}.tar.gz"
CHECKSUM_FILE="${INSTANCE_BACKUP_DIR}/${COMPOSE_PROJECT_NAME}_${TIMESTAMP}.sha256"

echo "[ims-backup] Backing up PostgreSQL database '${POSTGRES_DB}' (${COMPOSE_PROJECT_NAME})..."
compose_cmd exec -T db \
    pg_dump --clean --if-exists --no-owner --no-privileges \
    -U "${POSTGRES_USER}" -d "${POSTGRES_DB}" \
    | gzip -9 > "${DB_DUMP_FILE}"

gzip -t "${DB_DUMP_FILE}"
if ! gzip -dc "${DB_DUMP_FILE}" | head -n 30 | grep -q "PostgreSQL database dump"; then
    echo "ERROR: Database backup validation failed for ${DB_DUMP_FILE}." >&2
    rm -f "${DB_DUMP_FILE}"
    exit 1
fi

echo "[ims-backup] Archiving persistent application files (custom_part CAD files & security logs)..."
compose_cmd run --rm --no-deps --entrypoint tar app \
    -czf - -C /var/lib/ims item_files logs > "${APP_FILES_ARCHIVE}"
gzip -t "${APP_FILES_ARCHIVE}"

(
    cd "${INSTANCE_BACKUP_DIR}"
    sha256sum "$(basename "${DB_DUMP_FILE}")" "$(basename "${APP_FILES_ARCHIVE}")" > "$(basename "${CHECKSUM_FILE}")"
)

if [[ "${KEEP_DAYS}" =~ ^[0-9]+$ ]] && [[ "${KEEP_DAYS}" -gt 0 ]]; then
    echo "[ims-backup] Pruning backups older than ${KEEP_DAYS} days in ${INSTANCE_BACKUP_DIR}..."
    find "${INSTANCE_BACKUP_DIR}" -maxdepth 1 -type f \( -name "*.gz" -o -name "*.sha256" \) -mtime "+${KEEP_DAYS}" -delete
fi

echo "=================================================================="
echo "Backup completed successfully for '${COMPOSE_PROJECT_NAME}':"
echo "  Database dump : ${DB_DUMP_FILE}"
echo "  App files     : ${APP_FILES_ARCHIVE}"
echo "  SHA-256 sums  : ${CHECKSUM_FILE}"
echo "IMPORTANT: Copy these files off-server to external storage."
echo "=================================================================="
