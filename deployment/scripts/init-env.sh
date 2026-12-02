#!/usr/bin/env bash
# Generate a production instance .env file with secure random secrets.
# Usage: ./deployment/scripts/init-env.sh <instance_name> [--force]
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"

INSTANCE="${1:-}"
FORCE="${2:-}"

if [[ -z "${INSTANCE}" ]] || [[ ! "${INSTANCE}" =~ ^[a-z0-9][a-z0-9_-]*$ ]]; then
    echo "Usage: $0 <instance_name> [--force]" >&2
    echo "Example: $0 afra" >&2
    exit 1
fi

INSTANCES_DIR="${REPO_ROOT}/deployment/instances"
TARGET_ENV="${INSTANCES_DIR}/${INSTANCE}.env"
TEMPLATE_ENV="${INSTANCES_DIR}/${INSTANCE}.env.example"

if [[ ! -f "${TEMPLATE_ENV}" ]]; then
    TEMPLATE_ENV="${REPO_ROOT}/.env.example"
fi

if [[ -f "${TARGET_ENV}" ]] && [[ "${FORCE}" != "--force" ]]; then
    echo "ERROR: ${TARGET_ENV} already exists. Refusing to overwrite existing secrets." >&2
    echo "Pass --force only if you intentionally want to regenerate it." >&2
    exit 1
fi

gen_hex() {
    local bytes="$1"
    if command -v openssl >/dev/null 2>&1; then
        openssl rand -hex "${bytes}"
    else
        python3 -c "import secrets; print(secrets.token_hex(${bytes}))"
    fi
}

gen_alnum_pw() {
    python3 - <<'PY'
import secrets
import string

alphabet = string.ascii_letters + string.digits
while True:
    pw = "".join(secrets.choice(alphabet) for _ in range(24))
    if any(c.islower() for c in pw) and any(c.isupper() for c in pw) and any(c.isdigit() for c in pw):
        print(pw)
        break
PY
}

DB_PW="$(gen_alnum_pw)"
SECRET_KEY="$(gen_hex 32)"
ADMIN_PW="Ims@$(gen_alnum_pw)"

umask 077
cp "${TEMPLATE_ENV}" "${TARGET_ENV}"

python3 - "${TARGET_ENV}" "${INSTANCE}" "${DB_PW}" "${SECRET_KEY}" "${ADMIN_PW}" <<'PY'
from pathlib import Path
import re
import sys

env_path = Path(sys.argv[1])
instance = sys.argv[2]
db_pw = sys.argv[3]
secret_key = sys.argv[4]
admin_pw = sys.argv[5]

text = env_path.read_text(encoding="utf-8")

replacements = {
    "POSTGRES_PASSWORD": db_pw,
    "IMS_SECRET_KEY": secret_key,
    "IMS_ADMIN_PASSWORD": admin_pw,
}
if "COMPOSE_PROJECT_NAME=ims-company" in text:
    replacements.update({
        "COMPOSE_PROJECT_NAME": f"ims-{instance}",
        "IMS_IMAGE_NAME": f"ims-{instance}",
        "IMS_UPSTREAM_ALIAS": f"ims-{instance}-app",
        "IMS_COMPANY_KEY": instance,
        "POSTGRES_DB": f"ims_{instance.replace('-', '_')}",
        "POSTGRES_USER": f"ims_{instance.replace('-', '_')}_user",
        "IMS_COOKIE_NAME": f"ims_{instance.replace('-', '_')}_session",
    })

for key, val in replacements.items():
    text = re.sub(rf"^{key}=.*$", f"{key}={val}", text, flags=re.MULTILINE)

env_path.write_text(text, encoding="utf-8")
PY

chmod 600 "${TARGET_ENV}"

echo "=================================================================="
echo "Created production environment file: ${TARGET_ENV} (mode 0600)"
echo "------------------------------------------------------------------"
echo "Initial IMS 'admin' username : admin"
echo "Initial IMS 'admin' password : ${ADMIN_PW}"
echo "------------------------------------------------------------------"
echo "IMPORTANT: Record the initial admin password securely now and"
echo "change it immediately after logging into the web interface."
echo "=================================================================="
