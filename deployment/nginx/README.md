# Central Nginx Reverse Proxy (`ims-proxy`)

This directory defines the shared reverse proxy and ACME SSL infrastructure (`ims-proxy` Compose project). It runs independently from all IMS application instances (`ims-afra`, future `ims-<company>`).

## Key Files

- `docker-compose.yml` — Starts `nginx:1.27-alpine` on public ports `80` and `443` connected to external network `ims_proxy`, plus an on-demand `certbot/certbot` profile sharing `letsencrypt_etc` and `certbot_webroot` volumes.
- `nginx.conf` — Single-worker main configuration with Docker internal DNS (`127.0.0.11`), gzip compression, `55m` upload cap, and strict catch-all `default_server` blocks (`444` on unknown HTTP host, `ssl_reject_handshake on` on unknown HTTPS SNI).
- `snippets/ssl-params.conf` — Modern TLS 1.2/1.3 cipher suite and session cache settings.
- `snippets/proxy-params.conf` — Reverse-proxy headers (`X-Forwarded-For`, `X-Forwarded-Proto`, `X-Forwarded-Host`) aligned with Flask's `ProxyFix(x_for=1, x_proto=1, x_host=1, x_prefix=1)`.
- `sites/ims-afra.conf` — Active routing for `ims.ultrasonic.ir` -> `http://ims-afra-app:8000`.
- `sites/ims-company.conf.template` — Template for future company domains (kept with `.template` extension so `*.conf` ignores it until copied).

## Common Commands

From the repository root:

```bash
# Bootstrap initial certificate + start Nginx + request Let's Encrypt cert
./deployment/scripts/issue-ssl.sh ims.ultrasonic.ir admin@ultrasonic.ir

# Validate Nginx configuration syntax without downtime
docker compose -f deployment/nginx/docker-compose.yml exec nginx nginx -t

# Reload Nginx gracefully after adding a new site or renewing certificates
docker compose -f deployment/nginx/docker-compose.yml exec nginx nginx -s reload
```
