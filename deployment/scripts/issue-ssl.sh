#!/usr/bin/env bash
# Manage SSL certificates for the shared central Nginx reverse proxy (`ims-proxy`).
#
# Modes:
#   1) Issue Let's Encrypt cert (bootstraps Nginx automatically if first run):
#        ./deployment/scripts/issue-ssl.sh <domain> <email> [--staging]
#   2) Issue temporary self-signed cert (for pre-DNS testing):
#        ./deployment/scripts/issue-ssl.sh --self-signed <domain>
#   3) Renew all due Let's Encrypt certs and reload Nginx gracefully:
#        ./deployment/scripts/issue-ssl.sh --renew
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
NGINX_COMPOSE="${REPO_ROOT}/deployment/nginx/docker-compose.yml"
PROXY_NETWORK="${IMS_PROXY_NETWORK:-ims_proxy}"

nginx_compose() {
    docker compose -f "${NGINX_COMPOSE}" "$@"
}

ensure_network() {
    if ! docker network inspect "${PROXY_NETWORK}" >/dev/null 2>&1; then
        echo "[ims-ssl] Creating shared external network '${PROXY_NETWORK}'..."
        docker network create "${PROXY_NETWORK}" >/dev/null
    fi
    for proxy_img in "nginx:1.27-alpine" "certbot/certbot:latest"; do
        if ! docker image inspect "${proxy_img}" >/dev/null 2>&1; then
            echo "[ims-ssl] Pulling '${proxy_img}' via Docker daemon..."
            docker pull "${proxy_img}"
        fi
    done
}

generate_self_signed_cert() {
    local domain="$1"
    echo "[ims-ssl] Generating bootstrap self-signed certificate for '${domain}'..."
    nginx_compose --profile certbot run --rm --entrypoint python3 certbot - "${domain}" <<'PY'
from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

domain = sys.argv[1]
live_dir = Path("/etc/letsencrypt/live") / domain
live_dir.mkdir(parents=True, exist_ok=True)

key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
subject = issuer = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, domain)])
now = datetime.now(timezone.utc)
cert = (
    x509.CertificateBuilder()
    .subject_name(subject)
    .issuer_name(issuer)
    .public_key(key.public_key())
    .serial_number(x509.random_serial_number())
    .not_valid_before(now - timedelta(minutes=5))
    .not_valid_after(now + timedelta(days=30))
    .add_extension(x509.SubjectAlternativeName([x509.DNSName(domain)]), critical=False)
    .sign(key, hashes.SHA256())
)

(live_dir / "privkey.pem").write_bytes(
    key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.TraditionalOpenSSL,
        encryption_algorithm=serialization.NoEncryption(),
    )
)
(live_dir / "fullchain.pem").write_bytes(cert.public_bytes(serialization.Encoding.PEM))
(live_dir / ".ims_bootstrap_selfsigned").write_text("bootstrap\n", encoding="utf-8")
PY
}

has_any_cert() {
    local domain="$1"
    nginx_compose --profile certbot run --rm --entrypoint sh certbot \
        -c "test -f '/etc/letsencrypt/live/${domain}/fullchain.pem' && test -f '/etc/letsencrypt/live/${domain}/privkey.pem'" \
        >/dev/null 2>&1
}

is_bootstrap_cert() {
    local domain="$1"
    nginx_compose --profile certbot run --rm --entrypoint sh certbot \
        -c "test -f '/etc/letsencrypt/live/${domain}/.ims_bootstrap_selfsigned'" \
        >/dev/null 2>&1
}

remove_bootstrap_cert() {
    local domain="$1"
    nginx_compose --profile certbot run --rm --entrypoint sh certbot \
        -c "rm -rf '/etc/letsencrypt/live/${domain}'"
}

MODE="${1:-}"

if [[ "${MODE}" == "--renew" ]]; then
    ensure_network
    echo "[ims-ssl] Checking Let's Encrypt certificate renewals..."
    nginx_compose --profile certbot run --rm certbot renew --webroot -w /var/www/certbot
    nginx_compose exec -T nginx nginx -t
    nginx_compose exec -T nginx nginx -s reload
    echo "[ims-ssl] Renewal check and Nginx reload complete."
    exit 0
fi

if [[ "${MODE}" == "--self-signed" ]]; then
    DOMAIN="${2:-}"
    if [[ -z "${DOMAIN}" ]] || [[ ! "${DOMAIN}" =~ ^[A-Za-z0-9.-]+$ ]]; then
        echo "Usage: $0 --self-signed <domain>" >&2
        exit 1
    fi
    ensure_network
    generate_self_signed_cert "${DOMAIN}"
    nginx_compose up -d nginx
    nginx_compose exec -T nginx nginx -t
    nginx_compose exec -T nginx nginx -s reload
    echo "[ims-ssl] Self-signed certificate active for '${DOMAIN}'."
    exit 0
fi

DOMAIN="${1:-}"
EMAIL="${2:-}"
STAGING_FLAG="${3:-}"

if [[ -z "${DOMAIN}" ]] || [[ -z "${EMAIL}" ]] || [[ ! "${DOMAIN}" =~ ^[A-Za-z0-9.-]+$ ]]; then
    echo "Usage:" >&2
    echo "  $0 <domain> <email> [--staging]" >&2
    echo "  $0 --self-signed <domain>" >&2
    echo "  $0 --renew" >&2
    exit 1
fi

STAGING_ARG=""
if [[ "${STAGING_FLAG}" == "--staging" ]]; then
    STAGING_ARG="--staging"
fi

ensure_network

# Step 1: Ensure Nginx can start with its SSL vhost before ACME challenge runs
if ! has_any_cert "${DOMAIN}"; then
    generate_self_signed_cert "${DOMAIN}"
fi

echo "[ims-ssl] Starting/verifying central Nginx container..."
nginx_compose up -d nginx
nginx_compose exec -T nginx nginx -t
nginx_compose exec -T nginx nginx -s reload

# Step 2: Replace temporary bootstrap directory with real Let's Encrypt certificate
HAD_BOOTSTRAP="false"
if is_bootstrap_cert "${DOMAIN}"; then
    HAD_BOOTSTRAP="true"
    remove_bootstrap_cert "${DOMAIN}"
fi

echo "[ims-ssl] Requesting Let's Encrypt certificate for '${DOMAIN}'..."
if ! nginx_compose --profile certbot run --rm certbot certonly \
    --webroot -w /var/www/certbot \
    -d "${DOMAIN}" \
    --email "${EMAIL}" \
    --rsa-key-size 4096 \
    --agree-tos \
    --no-eff-email \
    --non-interactive \
    ${STAGING_ARG}; then
    echo "[ims-ssl] ERROR: Let's Encrypt issuance failed (verify DNS A record and port 80 firewall)." >&2
    if [[ "${HAD_BOOTSTRAP}" == "true" ]] && ! has_any_cert "${DOMAIN}"; then
        echo "[ims-ssl] Restoring temporary bootstrap certificate so Nginx stays operational..." >&2
        generate_self_signed_cert "${DOMAIN}"
    fi
    exit 1
fi

echo "[ims-ssl] Reloading Nginx with the new Let's Encrypt certificate..."
nginx_compose exec -T nginx nginx -t
nginx_compose exec -T nginx nginx -s reload
echo "[ims-ssl] HTTPS certificate successfully installed for https://${DOMAIN}"
