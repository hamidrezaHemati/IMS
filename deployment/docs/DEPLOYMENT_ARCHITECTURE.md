# IMS Multi-Instance Docker Deployment Architecture

This document describes the production deployment architecture implemented for the **Inventory Management System (IMS)** on a single Ubuntu 22.04 LTS VPS (`1 vCPU`, `1 GB RAM`, `25 GB Disk`), supporting **Afra** (`ims.ultrasonic.ir`) today and additional independent company instances in the future from the same codebase.

---

## 1. Overall Architecture & Design Goals

The architecture follows a **shared reverse-proxy + isolated per-company stack** model:

1. **Multi-company independence on one VPS**: Each company runs as an independent Docker Compose project (`ims-afra`, and future `ims-<company>`) with its own application container, dedicated PostgreSQL container, dedicated persistent volumes, and isolated private bridge network.
2. **Single shared codebase, zero source duplication**: Every company image is built from the root `Dockerfile` and shared `ims/` Python/Flask/ES6 codebase, injecting company-specific branding from `deployment/branding/<profile>/` and instance `.env` files.
3. **Decoupled central reverse proxy**: A standalone Compose project (`ims-proxy` in `deployment/nginx/docker-compose.yml`) terminates HTTPS on ports `80`/`443` and routes traffic by `Host` header over a shared external Docker network (`ims_proxy`).
4. **Zero cross-company blast radius**: Stopping, restarting, updating, backing up, or restoring Afra never interrupts Nginx or any future company instance, and no company's application container can reach another company's PostgreSQL container.
5. **Lightweight footprint for 1 GB RAM**: Uses `nginx:1.27-alpine` (1 worker), `postgres:16-alpine` (`shared_buffers=64MB`, `max_connections=25`), `python:3.12-slim-bookworm` with Gunicorn `gthread` (`1 worker x 4 threads`), and on-demand (zero-idle-RAM) Certbot execution.

### High-Level System Topology

```mermaid
flowchart TB
    Internet["Public Internet (HTTPS 443 / HTTP 80)"]

    subgraph VPS["Ubuntu 22.04 LTS VPS (1 vCPU / 1 GB RAM / 25 GB Disk)"]
        UFW["UFW Firewall (Allows 22, 80, 443 Only)"]

        subgraph ProxyProject["Compose Project: ims-proxy (deployment/nginx/docker-compose.yml)"]
            Nginx["nginx:1.27-alpine (Ports 80 & 443)"]
            Certbot["certbot/certbot (On-Demand Profile)"]
            VolCerts[("Volume: ims-proxy_letsencrypt_etc")]
            VolWebroot[("Volume: ims-proxy_certbot_webroot")]
        end

        ProxyNet{{"External Bridge Network: ims_proxy"}}

        subgraph AfraProject["Compose Project: ims-afra (Active Instance)"]
            AfraApp["ims-afra:1.0.0 (Gunicorn 1x4, Alias: ims-afra-app)"]
            AfraInternal{{"Internal Bridge: ims-afra_internal (internal: true)"}}
            AfraDB["postgres:16-alpine (DB: ims_afra)"]
            VolAfraDB[("Volume: ims-afra_postgres_data")]
            VolAfraApp[("Volume: ims-afra_app_data (/var/lib/ims)")]
        end

        subgraph FutureProject["Compose Project: ims-<company> (Future Instance Blueprint)"]
            FutureApp["ims-<company>:1.0.0 (Alias: ims-<company>-app)"]
            FutureInternal{{"Internal Bridge: ims-<company>_internal (internal: true)"}}
            FutureDB["postgres:16-alpine (DB: ims_<company>)"]
            VolFutureDB[("Volume: ims-<company>_postgres_data")]
            VolFutureApp[("Volume: ims-<company>_app_data")]
        end
    end

    Internet --> UFW --> Nginx
    Certbot -.-> VolCerts
    Certbot -.-> VolWebroot
    VolCerts --> Nginx
    VolWebroot --> Nginx

    Nginx -->|"Host: ims.ultrasonic.ir -> http://ims-afra-app:8000"| ProxyNet
    ProxyNet --> AfraApp
    AfraApp --> AfraInternal --> AfraDB
    AfraDB --- VolAfraDB
    AfraApp --- VolAfraApp

    ProxyNet -.->|"Future Host -> http://ims-<company>-app:8000"| FutureApp
    FutureApp -.-> FutureInternal -.-> FutureDB
    FutureDB -.- VolFutureDB
    FutureApp -.- VolFutureApp
```

---

## 2. Docker Architecture & Role of Each Container

| Compose Project | Service | Image | Exposed Host Ports | Runtime User | Role |
| :--- | :--- | :--- | :--- | :--- | :--- |
| `ims-proxy` | `nginx` | `nginx:1.27-alpine` | `80:80`, `443:443` | `nginx` (master drops privs for worker) | Terminates TLS 1.2/1.3, redirects HTTP to HTTPS, serves ACME HTTP-01 challenges, enforces `55m` upload body limit, and proxies requests by hostname over `ims_proxy`. |
| `ims-proxy` | `certbot` | `certbot/certbot:latest` | None | Ephemeral CLI | Enabled under `profiles: ["certbot"]` so it runs **only** during certificate issuance or scheduled cron renewal, consuming `0 MB` RAM at rest. |
| `ims-afra` | `app` | `ims-afra:1.0.0` (built from root `Dockerfile`) | None (internal `:8000` only) | `ims` (`10001:10001`) | Runs idempotent schema/seed check via `database_init.py`, then serves Flask UI, static ES6/CSS assets, `/brand/*` assets, Excel import/export, and REST APIs via Gunicorn. |
| `ims-afra` | `db` | `postgres:16-alpine` | None (internal `:5432` only) | `postgres` (`70:70`) | Dedicated 21-table relational store (9 built-in spec tables + hybrid dynamic JSONB specifications, 4-role RBAC, stock/WAC valuation triggers, Jalali timestamp triggers, and `security_audit_log`) for Afra only. |

No Redis, Celery, Node.js runtime, or heavyweight monitoring daemons are introduced because IMS's frontend uses native browser ES6 modules + Jinja2 templates and `LoginRateLimiter` + `ThreadedConnectionPool` operate safely inside the single multi-threaded Gunicorn process.

---

## 3. Role of `Dockerfile`, `docker-entrypoint.sh`, and `gunicorn.conf.py`

### `Dockerfile`
- **Base image**: `ARG BASE_IMAGE=python:3.12-slim-bookworm` (`FROM ${BASE_IMAGE}`) — provides prebuilt binary `manylinux` wheels for `Flask`, `gunicorn`, `psycopg2-binary`, `PyYAML`, and `openpyxl`, avoiding `gcc` compilation spikes on a 1 GB RAM VPS. Also supports optional `PIP_INDEX_URL`/`PIP_TRUSTED_HOST` build args and automatic `pip` retries (`--retries 5 --timeout 60`).
- **Mirror-compatible BuildKit resolution**: `build.sh` and `update.sh` pre-pull the base image via `docker pull` (so `dockerd`'s `/etc/docker/daemon.json` `registry-mirrors` and `max-concurrent-downloads: 1` settings are always honored) and pin its local `@sha256` digest via `IMS_BASE_IMAGE`, preventing Docker 28/29 BuildKit from sending direct tag-check HEAD requests to `registry-1.docker.io`.
- **Unprivileged execution**: Creates system user/group `ims` (`UID 10001`, `GID 10001`, shell `/usr/sbin/nologin`). Application source under `/app` is owned by `root:root` (`a+rX`, read-only to `ims`), while `/var/lib/ims` (`uploads`, `item_files`, `logs`) is owned by `ims:ims` (`0750`).
- **Build-time company branding**: Accepts `ARG BRAND_PROFILE=afra` (plus optional `IMS_COMPANY_*` / `IMS_BRAND_*` build args) and copies `deployment/branding/${BRAND_PROFILE}/` into `/app/branding/active/`.
- **Container health check**: Queries `http://127.0.0.1:8000/api/health` every `30s` using Python's standard `urllib.request` (no `curl` package bloat). `/api/health` executes `SELECT 1;` against PostgreSQL and returns HTTP `200` (`{"status": "ok"}`) or HTTP `503` if the database pool cannot reach PostgreSQL.
- **`.dockerignore`**: Excludes `.git/`, virtual environments, `instance/`, `db_config.yaml` (local dev credentials), `tests/`, `docs/`, `data/`, backups, and non-branding deployment subfolders to keep the build context tiny and clean.

### `docker-entrypoint.sh`
1. Verifies that critical secrets (`IMS_DB_HOST`, `IMS_DB_NAME`, `IMS_DB_USER`, `IMS_DB_PASSWORD`, `IMS_SECRET_KEY`, and `IMS_ADMIN_PASSWORD`) are present and **do not** start with `CHANGE_ME`.
2. Ensures runtime subdirectories (`/var/lib/ims/uploads`, `/var/lib/ims/item_files`, `/var/lib/ims/logs`) exist inside the mounted `app_data` volume.
3. Polls PostgreSQL readiness (up to 60 seconds) to handle full-VPS reboot races gracefully.
4. Executes `python /app/database_init.py` idempotently (`CREATE TABLE IF NOT EXISTS`, `CREATE OR REPLACE FUNCTION`, `ON CONFLICT DO NOTHING`).
5. `exec`s Gunicorn (`gunicorn -c /app/gunicorn.conf.py wsgi:app`) as PID 1 so `SIGTERM` triggers graceful shutdown.

### `gunicorn.conf.py` & `wsgi.py`
- Binds `0.0.0.0:8000` inside the container.
- Defaults to `worker_class = "gthread"`, `workers = 1`, `threads = 4`, `timeout = 120` (for large Excel imports/exports), `max_requests = 1000` (`jitter = 100`), and streams access/error logs directly to `stdout`/`stderr` (`-`).

---

## 4. Role of Docker Compose

Two separate Compose definitions enforce clean lifecycle separation:

1. **Root `docker-compose.yml` (Reusable Company Instance Template)**:
   - Parameterized entirely via environment variables (`--env-file deployment/instances/<company>.env` and `-p ims-<company>`).
   - Contains **no** hardcoded `container_name`, domain, password, or Afra identifier.
   - Defines `db`, `app`, private network `internal` (`internal: true`), external network attachment `ims_proxy` (with per-instance DNS alias `${IMS_UPSTREAM_ALIAS}`), and persistent volumes `postgres_data` and `app_data`.
2. **`deployment/nginx/docker-compose.yml` (Shared Central Proxy)**:
   - Fixed Compose project `name: ims-proxy`.
   - Manages `nginx` (`80:80`, `443:443`) and on-demand `certbot` (`profiles: ["certbot"]`), sharing `letsencrypt_etc` and `certbot_webroot` volumes.

---

## 5. Multi-Instance Isolation Model

Each company instance is isolated across **six independent boundaries**:

| Isolation Layer | Mechanism | Afra Example | Future Company Example |
| :--- | :--- | :--- | :--- |
| **Compose Namespace** | `-p ${COMPOSE_PROJECT_NAME}` | `ims-afra` | `ims-<company>` |
| **Application Image** | `${IMS_IMAGE_NAME}:${IMS_IMAGE_TAG}` | `ims-afra:1.0.0` | `ims-<company>:1.0.0` |
| **Proxy DNS Alias** | `networks.ims_proxy.aliases` | `ims-afra-app` | `ims-<company>-app` |
| **Private DB Network** | `<project>_internal` (`internal: true`) | `ims-afra_internal` | `ims-<company>_internal` |
| **Persistent Volumes** | `<project>_postgres_data`, `<project>_app_data` | `ims-afra_postgres_data`, `ims-afra_app_data` | `ims-<company>_postgres_data`, `ims-<company>_app_data` |
| **Auth & Session Crypto** | Unique `IMS_SECRET_KEY`, `IMS_COOKIE_NAME`, DB user/pass | `ims_afra_session`, `ims_afra_user` | `ims_<company>_session`, `ims_<company>_user` |

Because `container_name` is intentionally omitted in `docker-compose.yml`, Docker Compose prefixes containers with `${COMPOSE_PROJECT_NAME}` (`ims-afra-app-1`, `ims-afra-db-1`), allowing multiple instances to run side-by-side without naming collisions.

---

## 6. PostgreSQL Containers & Persistent Volumes

Each IMS company instance creates two named Docker volumes managed by Docker Engine under `/var/lib/docker/volumes/`:

1. **`<project>_postgres_data` -> `/var/lib/postgresql/data` (in `db`)**:
   - Stores the entire PostgreSQL cluster for that company (`ims_afra` tables, indexes, triggers, audit log rows, and WAL).
   - Survives `stop.sh`, `restart.sh`, `update.sh`, `docker compose down` (without `-v`), container recreation, and VPS reboots.
2. **`<project>_app_data` -> `/var/lib/ims` (in `app`)**:
   - `item_files/`: Persistent PDF drawings and STEP 3D CAD attachments uploaded for `custom_part` items.
   - `logs/`: Rotating `security.log` (`5 MB x 5` backups max = `25 MB` cap).
   - `uploads/`: Temporary `.xlsx` staging files (automatically purged after 1 hour by `ims.utils.purge_old_uploads`).

---

## 7. Docker Networks & Traffic Flow

### Network Isolation & Request Sequence

```mermaid
sequenceDiagram
    autonumber
    actor User as Browser Client
    participant Nginx as Central Nginx (ims-proxy)
    participant DNS as Docker DNS (127.0.0.11 on ims_proxy)
    participant App as Afra App (ims-afra-app:8000)
    participant DB as Afra PostgreSQL (db:5432 on ims-afra_internal)

    User->>Nginx: HTTPS Request (SNI & Host: ims.ultrasonic.ir)
    Nginx->>DNS: Resolve ims-afra-app (TTL 10s)
    DNS-->>Nginx: Container IP on ims_proxy
    Nginx->>App: HTTP Proxy (:8000) + X-Forwarded-{For,Proto,Host}
    Note over App: ProxyFix unwraps HTTPS scheme & client IP<br/>CSRF + Session + RBAC validated
    App->>DB: SQL over private ims-afra_internal (:5432)
    DB-->>App: Rows / Trigger-validated commit
    App-->>Nginx: HTML / JSON / XLSX response + Security Headers
    Nginx-->>User: TLS 1.2/1.3 Encrypted Response
```

### Strict Network Separation Rules
1. **`ims_proxy` (External Bridge)**: Shared only by `ims-proxy-nginx-1` and each company's `app` container (`ims-afra-app`, etc.). **No PostgreSQL container is ever attached to `ims_proxy`.**
2. **`<project>_internal` (Internal Bridge, `internal: true`)**: Created automatically per Compose project (`ims-afra_internal`). Contains **only** that company's `app` and `db` containers. Marking it `internal: true` blocks outbound internet routing from `db` and isolates `ims-afra-db-1` completely from `ims_proxy` and from any future `ims-<company>_internal` bridge.

---

## 8. Shared Central Nginx Architecture & Domain Routing

- **`deployment/nginx/nginx.conf`**:
  - Runs `worker_processes 1;` and `worker_connections 512;` to match 1 vCPU.
  - Configures Docker's embedded DNS server: `resolver 127.0.0.11 valid=10s ipv6=off;`.
  - Defines hardened catch-all `default_server` blocks:
    - Port `80`: Responds `200 "ok\n"` on `127.0.0.1/nginx-health` (for container healthcheck), serves `/.well-known/acme-challenge/` for ACME HTTP-01 validation, and drops unrecognized `Host` headers with `444`.
    - Port `443`: Uses `ssl_reject_handshake on;` so direct IP scans or unknown SNI hostnames are rejected during the TLS handshake without leaking Afra's certificate.
- **Dynamic Upstream Resolution (`sites/ims-afra.conf`)**:
  ```nginx
  set $ims_upstream http://ims-afra-app:8000;
  include /etc/nginx/snippets/proxy-params.conf;
  proxy_pass $ims_upstream;
  ```
  Storing the upstream URL in `$ims_upstream` instructs Nginx to resolve `ims-afra-app` dynamically via `127.0.0.11` rather than only at startup. Consequently:
  1. Nginx starts and reloads cleanly even if an individual IMS instance is stopped for maintenance.
  2. Recreating `ims-afra-app-1` during `./deployment/scripts/update.sh afra` (which assigns a new container IP) is picked up automatically within seconds without reloading Nginx.
- **Flask `ProxyFix` Integration (`snippets/proxy-params.conf`)**:
  Forwards `X-Forwarded-For`, `X-Forwarded-Proto`, and `X-Forwarded-Host`, matching `IMS_TRUSTED_PROXIES=1` (`ProxyFix(x_for=1, x_proto=1, x_host=1, x_prefix=1)`) in `ims/__init__.py`. This ensures accurate client IP rate-limiting/auditing, HTTPS `Origin`/`Referer` CSRF verification, `Secure` session cookies, and `Strict-Transport-Security` headers.

---

## 9. SSL Certificate Lifecycle (Let's Encrypt)

SSL management is automated by `deployment/scripts/issue-ssl.sh` using the `certbot` profile in `deployment/nginx/docker-compose.yml`:

1. **First-Boot Bootstrap**: On a fresh VPS where `/etc/letsencrypt/live/ims.ultrasonic.ir/fullchain.pem` does not yet exist, `issue-ssl.sh` first generates a temporary 30-day bootstrap certificate inside `letsencrypt_etc` (marked with `.ims_bootstrap_selfsigned`) so `nginx` starts cleanly with `ims-afra.conf` active.
2. **ACME HTTP-01 Issuance**: While `nginx` serves port `80` (`/.well-known/acme-challenge/` from `certbot_webroot`), `issue-ssl.sh` removes the temporary bootstrap folder, runs `certbot certonly --webroot -w /var/www/certbot -d ims.ultrasonic.ir`, validates `nginx -t`, and runs `nginx -s reload`. (If ACME validation fails due to unpropagated DNS, the script automatically restores a bootstrap cert so Nginx never breaks.)
3. **Zero-Downtime Renewal**: A lightweight host cron job runs `./deployment/scripts/issue-ssl.sh --renew` twice daily, renewing any certificate within 30 days of expiry and gracefully reloading Nginx without rebuilding or restarting any IMS container.

---

## 10. Multi-Company Branding & Configuration System

Branding is separated from application logic across build-time assets and runtime configuration:

```mermaid
flowchart LR
    BrandDir["deployment/branding/<profile>/<br/>(brand.yaml + logo.jpg/png/svg)"] -->|"Docker Build: ARG BRAND_PROFILE"| ImageBrand["/app/branding/active/<br/>Inside Company Image"]
    EnvFile["deployment/instances/<company>.env<br/>(IMS_BRAND_* / IMS_COMPANY_*)"] -->|"Runtime Env Overrides"| Loader["ims/branding.py<br/>load_brand_config()"]
    ImageBrand --> Loader
    Loader --> ThemeCSS["GET /brand/theme.css<br/>(:root CSS Variables & Derived Shades)"]
    Loader --> LogoRoute["GET /brand/logo<br/>(Company Logo & Favicon)"]
    Loader --> Templates["Jinja2 Context (brand.*)<br/>base.html & login.html"]
```

- **Supported Branding Settings**:
  - `company_key`, `company_name`
  - `app_title`, `page_title_suffix`, `sidebar_subtitle`
  - `login_title`, `login_subtitle`, `logo_alt`
  - `logo_file` (`.svg`, `.png`, `.jpg`, `.jpeg`, `.webp`, `.ico`)
  - `primary_color` (`#RRGGBB`) and `secondary_color` (`#RRGGBB`) — `ims/branding.py` strictly validates 6-digit hex codes (preventing CSS injection) and automatically computes hover, dark, soft tint, border, ink, and focus-ring CSS variables.

---

## 11. Afra Instance Configuration (`ims-afra`)

- **Domain**: `ims.ultrasonic.ir` (`deployment/nginx/sites/ims-afra.conf`)
- **Compose Project**: `ims-afra`
- **Image**: `ims-afra:1.0.0` (built with `BRAND_PROFILE=afra`)
- **Proxy Alias**: `ims-afra-app` on `ims_proxy`
- **Branding Profile**: `deployment/branding/afra/` (`brand.yaml` + Afra `logo.jpg`, primary `#14B45A`, secondary `#FFC846`, title `سامانه مدیریت انبار افرا`)
- **Database**: `POSTGRES_DB=ims_afra`, `POSTGRES_USER=ims_afra_user`, isolated on `ims-afra_internal` and persisted in `ims-afra_postgres_data`
- **Env Template**: `deployment/instances/afra.env.example` -> copied on VPS to gitignored `deployment/instances/afra.env` (`chmod 600`)

---

## 12. Adding Future Companies Without Disrupting Existing Instances

Adding a new company (for example, `<company>` on `ims.<domain>`) requires **zero changes** to `ims/`, `Dockerfile`, `docker-compose.yml`, `nginx.conf`, or `ims-afra.conf`:

1. Create `deployment/branding/<company>/brand.yaml` + `logo.<ext>` (from `deployment/branding/company-template/`).
2. Create `deployment/instances/<company>.env` (`chmod 600`) with unique `COMPOSE_PROJECT_NAME=ims-<company>`, `IMS_IMAGE_NAME=ims-<company>`, `IMS_UPSTREAM_ALIAS=ims-<company>-app`, `BRAND_PROFILE=<company>`, and fresh secrets via `./deployment/scripts/init-env.sh <company>`.
3. Build and start sequentially: `./deployment/scripts/build.sh <company>` and `./deployment/scripts/start.sh <company>`.
4. Copy `deployment/nginx/sites/ims-company.conf.template` to `deployment/nginx/sites/ims-<company>.conf`, set `server_name` and `ims-<company>-app`, and run `./deployment/scripts/issue-ssl.sh <domain> <email>`.

---

## 13. Complete File Responsibility Matrix

| File Path | Architectural Role |
| :--- | :--- |
| `Dockerfile` | Builds lean `python:3.12-slim-bookworm` production image, bakes `BRAND_PROFILE`, configures `UID 10001` (`ims`), and defines `/api/health` check. |
| `docker-entrypoint.sh` | Rejects placeholder secrets, waits for PostgreSQL, runs idempotent `database_init.py`, and `exec`s Gunicorn. |
| `.dockerignore` | Strips local dev config (`db_config.yaml`), `.env`, `instance/`, tests, docs, and sample datasets from image build context. |
| `.gitattributes` | Enforces Unix `LF` line endings on `*.sh`, `Dockerfile`, `*.yml`, and `*.conf` across Windows/Linux checkouts. |
| `wsgi.py` / `gunicorn.conf.py` | WSGI application entrypoint and low-memory `1x4` `gthread` Gunicorn configuration streaming logs to `stdout`/`stderr`. |
| `ims/branding.py` | Loads `brand.yaml` + `IMS_BRAND_*` env overrides, derives color shades, and renders `/brand/theme.css`. |
| `docker-compose.yml` | Reusable per-company stack (`db` + `app` + `internal` network + `ims_proxy` alias + `postgres_data` & `app_data` volumes). |
| `.env.example` | Generic placeholder template for new company instances. |
| `deployment/instances/afra.env.example` | Pre-filled non-secret configuration template for Afra (`ims-afra`). |
| `deployment/branding/afra/*` | Afra trademark logo and `brand.yaml` color/title profile. |
| `deployment/branding/company-template/*` | Starter branding profile and vector placeholder logo for future companies. |
| `deployment/nginx/docker-compose.yml` | Independent `ims-proxy` Compose project for central Nginx and on-demand Certbot. |
| `deployment/nginx/nginx.conf` | Main Nginx configuration (`127.0.0.11` DNS, `55m` body cap, `ssl_reject_handshake`, catch-all `444`). |
| `deployment/nginx/snippets/*.conf` | Shared TLS 1.2/1.3 cipher settings and `ProxyFix`-compatible reverse proxy headers. |
| `deployment/nginx/sites/ims-afra.conf` | Active HTTP->HTTPS and TLS reverse proxy vhost for `ims.ultrasonic.ir`. |
| `deployment/nginx/sites/ims-company.conf.template` | Inactive `.template` vhost blueprint for future company domains. |
| `deployment/scripts/*.sh` | Instance-scoped lifecycle (`init-env`, `build`, `start`, `stop`, `restart`, `update`, `logs`), SSL (`issue-ssl`), and DR (`backup`, `restore`) automation. |

---

## 14. Security Architecture Summary

1. **Zero Public App/DB Ports**: Neither Gunicorn (`8000`) nor PostgreSQL (`5432`) publishes host ports; UFW exposes only `22/tcp`, `80/tcp`, and `443/tcp`.
2. **Cross-Tenant Network Isolation**: Each `db` container sits solely on `<project>_internal` (`internal: true`). Even if one company's app container were compromised, it has no network route to another company's database.
3. **Least-Privilege Containers**: `app` runs as non-root `ims` (`10001:10001`), `/app` code is owned by `root:root` (read-only), `no-new-privileges:true` is enabled on all services, and the Docker socket is **never** mounted.
4. **Secret Hygiene**: `.gitignore` blocks `deployment/instances/*.env` and backup dumps; `init-env.sh` enforces `chmod 600`; `docker-entrypoint.sh` and `_common.sh` refuse to start with `CHANGE_ME*` placeholders.
5. **Application-Layer Hardening**: Preserves `scrypt`/`pbkdf2` password hashing, `LoginRateLimiter`, strict CSRF validation (`Origin`/`Referer` + `X-CSRF-Token`), `Secure` + `HttpOnly` + `SameSite=Lax` cookies, `token_version` session revocation, file magic-byte checks, Excel formula sanitization, CSP/HSTS headers, and `security_audit_log`.

---

## 15. Resource Engineering for 1 vCPU / 1 GB RAM / 25 GB Disk

### Steady-State RAM Budget (`1024 MB` Total)

| Component | Tuning Applied | Typical RSS |
| :--- | :--- | :--- |
| Ubuntu 22.04 OS + `sshd` + `dockerd`/`containerd` | Minimal headless server | ~230 MB |
| Central Nginx (`ims-proxy`) | `worker_processes 1; worker_connections 512;` | ~12 MB |
| Certbot (`ims-proxy`) | `profiles: ["certbot"]` (runs via cron only) | `0 MB` idle |
| Afra PostgreSQL (`ims-afra-db-1`) | `postgres:16-alpine`, `shared_buffers=64MB`, `work_mem=4MB`, `max_connections=25` | ~60–85 MB |
| Afra IMS App (`ims-afra-app-1`) | `1 worker x 4 gthread`, `DB_POOL_MAX=8`, `max_requests=1000` | ~65–95 MB (~135 MB peak Excel) |
| **Total (OS + Nginx + Afra)** | | **~370–425 MB** |
| **Estimated Total After Adding 2nd Instance** | | **~500–605 MB** |

### Disk & Build Precautions
- **Log Rotation**: Every Compose service sets `json-file` limits (`max-size: 10m`, `max-file: 3` -> max `30 MB` per container), and internal `security.log` rotates at `5 MB x 5` (`25 MB` max).
- **Swap Safety Net**: A `2 GB` swapfile (`vm.swappiness=10`) is configured during VPS setup purely as an OOM-killer buffer during `docker build` or large `.xlsx` imports (never treated as substitute RAM).
- **Sequential Builds**: Images are built one instance at a time (`./deployment/scripts/build.sh afra`), with `docker image prune -f` cleaning dangling layers during updates, plus documented off-VPS image build/transfer instructions if memory headroom ever becomes tight.

---

## 16. Persistence, Backup & Disaster Recovery Architecture

- **Non-Destructive Lifecycle**: `stop.sh`, `restart.sh`, and `update.sh` never invoke `docker compose down -v` or volume deletion commands.
- **Consistent Per-Instance Backups (`deployment/scripts/backup.sh`)**:
  1. Streams a clean logical dump (`pg_dump --clean --if-exists --no-owner --no-privileges`) compressed with `gzip -9` and verifies archive integrity + SQL header.
  2. Archives persistent `/var/lib/ims/item_files` (CAD PDFs/STEPs) and `/var/lib/ims/logs` from `<project>_app_data`.
  3. Writes `.sha256` checksums under `0700`-protected `deployment/backups/<project>/` and supports `--keep-days N` local retention pruning.
  4. Backups are designed to be copied off-VPS (`scp` / `rsync` / S3-compatible object storage) so hardware failure on the VPS never causes data loss.
- **Isolated Restore (`deployment/scripts/restore.sh`)**: Requires typing `RESTORE <COMPOSE_PROJECT_NAME>`, stops only that company's `app` container to release DB locks, restores SQL with `ON_ERROR_STOP=1` (and optional `item_files` tar), and restarts `app` while all other companies remain online.
