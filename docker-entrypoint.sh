#!/bin/sh
set -eu

echo "[ims-entrypoint] Validating environment configuration..."

for var_name in IMS_DB_HOST IMS_DB_NAME IMS_DB_USER IMS_DB_PASSWORD IMS_SECRET_KEY; do
    eval "val=\${$var_name:-}"
    if [ -z "$val" ]; then
        echo "[ims-entrypoint] ERROR: Required environment variable $var_name is empty or unset." >&2
        exit 1
    fi
    case "$val" in
        CHANGE_ME*)
            echo "[ims-entrypoint] ERROR: $var_name still contains a placeholder value ($val). Generate real production secrets before starting." >&2
            exit 1
            ;;
    esac
done

if [ -n "${IMS_ADMIN_PASSWORD:-}" ]; then
    case "${IMS_ADMIN_PASSWORD}" in
        CHANGE_ME*)
            echo "[ims-entrypoint] ERROR: IMS_ADMIN_PASSWORD still contains a placeholder value. Set a strong password in the instance .env file." >&2
            exit 1
            ;;
    esac
fi

INSTANCE_DIR="${IMS_INSTANCE_DIR:-/var/lib/ims}"
mkdir -p "${INSTANCE_DIR}/uploads" "${INSTANCE_DIR}/item_files" "${INSTANCE_DIR}/logs"

echo "[ims-entrypoint] Waiting for PostgreSQL at ${IMS_DB_HOST}:${IMS_DB_PORT:-5432}..."
python - <<'PY'
import os
import sys
import time
import psycopg2

host = os.environ["IMS_DB_HOST"]
port = int(os.environ.get("IMS_DB_PORT", "5432"))
user = os.environ["IMS_DB_USER"]
password = os.environ["IMS_DB_PASSWORD"]
dbname = os.environ["IMS_DB_NAME"]
maint_db = os.environ.get("IMS_DB_MAINTENANCE_NAME", "postgres")

last_err = None
for attempt in range(1, 31):
    for candidate_db in (dbname, maint_db):
        try:
            conn = psycopg2.connect(
                host=host,
                port=port,
                user=user,
                password=password,
                dbname=candidate_db,
                connect_timeout=5,
            )
            conn.close()
            print(f"[ims-entrypoint] PostgreSQL is accepting connections (attempt {attempt}).")
            sys.exit(0)
        except psycopg2.OperationalError as exc:
            last_err = exc
    time.sleep(2)

print(f"[ims-entrypoint] ERROR: PostgreSQL did not become ready in time: {last_err}", file=sys.stderr)
sys.exit(1)
PY

echo "[ims-entrypoint] Running idempotent database schema & seed check..."
python /app/database_init.py

echo "[ims-entrypoint] Starting application server: $*"
exec "$@"
