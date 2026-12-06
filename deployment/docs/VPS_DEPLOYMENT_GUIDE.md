# IMS Fresh Ubuntu 22.04 LTS VPS Deployment Guide

This step-by-step operational guide walks through deploying the **Inventory Management System (IMS)** on a brand-new **Ubuntu 22.04 LTS** VPS (`1 vCPU`, `1 GB RAM`, `25 GB Disk`) for the first company instance (**Afra** at `https://ims.ultrasonic.ir`), managing day-to-day updates and backups, and adding a second company instance in the future.

Every section is labeled so you always know its scope:
- **`[ONCE PER VPS]`** — Run once when preparing a new Ubuntu server.
- **`[ONCE FOR SHARED PROXY]`** — Run once to set up the central Nginx + SSL proxy.
- **`[PER COMPANY INSTANCE]`** — Run once for Afra (and repeated for each future company).
- **`[ROUTINE OPERATIONS]`** — Run whenever updating, viewing logs, or backing up.

> **Convention for values you must replace**: Any value written in angle brackets such as `<VPS_PUBLIC_IP>` or `<YOUR_ADMIN_EMAIL>` must be replaced with your real value before running the command.

---

## 1. Prerequisites & Required DNS Records `[PER COMPANY INSTANCE]`

Before requesting an HTTPS certificate from Let's Encrypt, configure the DNS record for Afra in the `ultrasonic.ir` DNS panel (e.g., Cloudflare, ArvanCloud, or your domain registrar):

| Type | Name / Host | Target / Value | Proxy / Cloud Status | TTL |
| :--- | :--- | :--- | :--- | :--- |
| `A` | `ims` (creates `ims.ultrasonic.ir`) | `<VPS_PUBLIC_IP>` | **DNS Only (Grey Cloud / Direct)** | `300` (5 min) or Auto |

> **Important**:
> 1. If using Cloudflare or ArvanCloud CDN, keep the record set to **DNS Only (unproxied / grey cloud)** so Let's Encrypt HTTP-01 validation reaches port `80` on your VPS directly and large `50 MB` CAD/Excel uploads are not blocked by CDN upload caps.
> 2. **Why `http://<VPS_PUBLIC_IP>` does not open the app**: Application port `8000` is never exposed publicly, session cookies require HTTPS (`IMS_COOKIE_SECURE=true`), and central Nginx routes multiple companies strictly by domain name (`Host` / TLS `SNI`), intentionally dropping direct IP requests (`444` / `ssl_reject_handshake`). If DNS is not ready yet, you can still test Nginx locally using `--self-signed` in Section 11.1.

Verify from your local computer (or from the VPS) that DNS resolves to `<VPS_PUBLIC_IP>`:

```bash
dig +short ims.ultrasonic.ir
```

---

## 2. Connect & Prepare the Fresh VPS `[ONCE PER VPS]`

### 2.1 Connect via SSH and Set Timezone

Connect to your Ubuntu 22.04 VPS as your `sudo`-enabled user (typically `ubuntu` or `root`):

```bash
ssh <SSH_USER>@<VPS_PUBLIC_IP>
```

Set the server timezone to `Asia/Tehran` so system cron logs align with IMS Jalali timestamps:

```bash
sudo timedatectl set-timezone Asia/Tehran
timedatectl
```

### 2.2 Add a Conservative 2 GB Swapfile (Low-Memory Safety Buffer)

Because the VPS has **1 GB RAM**, creating a `2 GB` swapfile prevents the Linux Out-Of-Memory (OOM) killer from terminating processes during `docker build` spikes or simultaneous large Excel uploads.

> **Note**: Disk swap is a safety cushion against memory spikes — it is **not** a substitute for physical RAM. Setting `vm.swappiness=10` tells Linux to keep active application memory in real RAM whenever possible.

Check if swap already exists:

```bash
swapon --show
```

If the output is empty, create and persist a `2 GB` swapfile:

```bash
sudo fallocate -l 2G /swapfile
sudo chmod 600 /swapfile
sudo mkswap /swapfile
sudo swapon /swapfile
echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
echo 'vm.swappiness=10' | sudo tee /etc/sysctl.d/99-ims-swap.conf
sudo sysctl --system
free -h
```

---

## 3. Update Ubuntu 22.04 Packages `[ONCE PER VPS]`

Update the APT package index, apply security upgrades, and install baseline tools (`ca-certificates`, `curl`, `gnupg`, `git`, `ufw`, `cron`). The `-o DPkg::Lock::Timeout=180` flag waits automatically if Ubuntu's first-boot `unattended-upgrades` task is temporarily holding the dpkg lock:

```bash
sudo apt-get -o DPkg::Lock::Timeout=180 update
sudo apt-get -o DPkg::Lock::Timeout=180 upgrade -y
sudo apt-get -o DPkg::Lock::Timeout=180 install -y ca-certificates curl gnupg git ufw cron dnsutils
```

If `apt-get upgrade` upgraded the Linux kernel (`/var/run/reboot-required` exists), reboot once before continuing:

```bash
if [ -f /var/run/reboot-required ]; then sudo reboot; fi
```

---

## 4. Install Docker Engine & Docker Compose Plugin `[ONCE PER VPS]`

### Option A: Official Docker APT Repository (International Datacenters)

Install Docker Engine and the official Docker Compose v2 plugin from Docker's Ubuntu 22.04 (`jammy`) APT repository:

```bash
sudo install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg | sudo gpg --dearmor -o /etc/apt/keyrings/docker.gpg
sudo chmod a+r /etc/apt/keyrings/docker.gpg

echo \
  "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] https://download.docker.com/linux/ubuntu \
  $(. /etc/os-release && echo "$VERSION_CODENAME") stable" | \
  sudo tee /etc/apt/sources.list.d/docker.list > /dev/null

sudo apt-get -o DPkg::Lock::Timeout=180 update
sudo apt-get -o DPkg::Lock::Timeout=180 install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin
```

### Option B: Canonical Ubuntu Archive Packages (If `download.docker.com` Returns `403`)

In datacenters where `download.docker.com` returns HTTP `403`, remove any failed `docker.list` entry and install Canonical's official Ubuntu 22.04 `docker.io`, `docker-compose-v2`, and `docker-buildx` packages directly from Ubuntu's `jammy-updates` mirror:

```bash
sudo rm -f /etc/apt/sources.list.d/docker.list /etc/apt/keyrings/docker.gpg
sudo apt-get -o DPkg::Lock::Timeout=180 update
sudo apt-get -o DPkg::Lock::Timeout=180 install -y docker.io docker-compose-v2 docker-buildx
```

### Configure Daemon Log Rotation, Layer Concurrency & Optional Mirror

Configure `/etc/docker/daemon.json` with log rotation (`10m x 3` to protect the `25 GB` disk) and `"max-concurrent-downloads": 1` (low-memory friendly).

**Standard international datacenter:**
```bash
sudo mkdir -p /etc/docker
cat <<'EOF' | sudo tee /etc/docker/daemon.json
{
  "max-concurrent-downloads": 1,
  "log-driver": "json-file",
  "log-opts": {
    "max-size": "10m",
    "max-file": "3"
  }
}
EOF
```

**Datacenter using a regional registry mirror (e.g. `<YOUR_REGISTRY_MIRROR>`):**
Keep both the mirror entries, `"features": {"containerd-snapshotter": false}` (avoids the Docker `29.1.x` containerd-snapshotter `HEAD registry-1.docker.io` bug `moby/moby#53933`), and `log-opts` inside the same JSON object:
```bash
sudo mkdir -p /etc/docker
cat <<'EOF' | sudo tee /etc/docker/daemon.json
{
  "features": {
    "containerd-snapshotter": false
  },
  "max-concurrent-downloads": 1,
  "registry-mirrors": ["<YOUR_REGISTRY_MIRROR>"],
  "log-driver": "json-file",
  "log-opts": {
    "max-size": "10m",
    "max-file": "3"
  }
}
EOF
```

Restart Docker and grant your SSH user (`ubuntu`) access to the Docker CLI:

```bash
sudo systemctl enable --now docker
sudo systemctl restart docker
sudo usermod -aG docker "$USER"
newgrp docker
```

Verify Docker Engine, storage driver (`overlay2`), configured mirrors (if any), and Docker Compose v2:

```bash
docker --version
docker compose version
docker info | grep -E "Storage Driver|Registry Mirrors" -A 2
```
*(Note: `newgrp docker` activates the `docker` group in your current terminal immediately; logging out and back into SSH makes it permanent for all future sessions.)*

---

## 5. Configure the UFW Firewall `[ONCE PER VPS]`

Expose **only** SSH (`22/tcp`), HTTP (`80/tcp`), and HTTPS (`443/tcp`). PostgreSQL and Gunicorn never bind host ports and remain unreachable from the internet.

> **Critical**: Always allow `OpenSSH` (or your custom SSH port if changed) **before** running `ufw enable` so you do not lock yourself out of SSH!

```bash
sudo ufw default deny incoming
sudo ufw default allow outgoing
sudo ufw allow OpenSSH
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
sudo ufw enable
sudo ufw status verbose
```

---

## 6. Create Host Directories & Obtain IMS Source Code `[ONCE PER VPS]`

Create `/opt/ims` and `/var/backups/ims` owned by your current login user (`$USER`) so Git pulls, on-demand backups, and off-server `rsync` transfers all work without permission conflicts:

```bash
sudo mkdir -p /opt/ims /var/backups/ims
sudo chown -R "$USER:$USER" /opt/ims /var/backups/ims
chmod 700 /var/backups/ims
```

### Option A: Clone from Git Repository (Recommended)

Replace `<GIT_REPO_URL>` with your Git repository URL (for example `https://github.com/hamidrezaHemati/IMS.git`). Setting `core.fileMode false` ensures `chmod +x` never blocks future `git pull` updates:

```bash
git clone --branch main <GIT_REPO_URL> /opt/ims
cd /opt/ims
git config core.fileMode false
chmod +x docker-entrypoint.sh deployment/scripts/*.sh
```

### Option B: Transfer Directly from Your Development Machine (Without Git Server)

If transferring from your workstation via `scp`/tarball, run from your workstation:

```bash
# Run on your local machine from inside the IMS folder:
tar --exclude='.git' --exclude='instance' --exclude='.venv' --exclude='venv' --exclude='__pycache__' -czf ims-release.tar.gz .
scp ims-release.tar.gz <SSH_USER>@<VPS_PUBLIC_IP>:/tmp/
```

Then unpack on the VPS:

```bash
tar -xzf /tmp/ims-release.tar.gz -C /opt/ims
rm -f /tmp/ims-release.tar.gz
cd /opt/ims
sed -i 's/\r$//' docker-entrypoint.sh deployment/scripts/*.sh
chmod +x docker-entrypoint.sh deployment/scripts/*.sh
```

---

## 7. Create the Shared Docker Proxy Network `[ONCE FOR SHARED PROXY]`

Create the external bridge network `ims_proxy` once. Central Nginx and all company `app` containers communicate over this network:

```bash
docker network inspect ims_proxy >/dev/null 2>&1 || docker network create ims_proxy
docker network ls | grep ims_proxy
```

---

## 8. Create Afra Production Environment & Secrets `[PER COMPANY INSTANCE]`

Make sure you are in `/opt/ims`:

```bash
cd /opt/ims
```

### Recommended Automated Method (`init-env.sh`)

Run `init-env.sh` to copy `deployment/instances/afra.env.example` to `deployment/instances/afra.env` (which is gitignored), generate cryptographically random values for `POSTGRES_PASSWORD`, `IMS_SECRET_KEY`, and `IMS_ADMIN_PASSWORD`, and lock permissions to `0600`:

```bash
./deployment/scripts/init-env.sh afra
```

**Important**: Copy and save the printed `Initial IMS 'admin' password` in your password manager!

Inspect `deployment/instances/afra.env` permissions and non-secret settings (avoid printing raw secrets in shared logs):

```bash
ls -la deployment/instances/afra.env
grep -E '^(COMPOSE_PROJECT_NAME|IMS_DOMAIN|IMS_UPSTREAM_ALIAS|BRAND_PROFILE)=' deployment/instances/afra.env
```

### Alternative Manual Secret Generation (Reference)

If you ever prefer editing `deployment/instances/afra.env` manually instead of `init-env.sh`:

```bash
cp deployment/instances/afra.env.example deployment/instances/afra.env
chmod 600 deployment/instances/afra.env
openssl rand -hex 24   # Use for POSTGRES_PASSWORD
openssl rand -hex 32   # Use for IMS_SECRET_KEY
openssl rand -base64 18 # Prefix with e.g. 'Afra@2026_' for IMS_ADMIN_PASSWORD
nano deployment/instances/afra.env
```

---

## 9. Build the Afra IMS Docker Image `[PER COMPANY INSTANCE]`

### Method A: Build Directly on the VPS (Default)

Because `Dockerfile` uses `python:3.12-slim-bookworm` with precompiled binary wheels and a tiny `.dockerignore`-filtered build context, building a single instance sequentially works reliably on the 1 GB RAM VPS (especially with the 2 GB swapfile active).

> **Low-Memory Rule**: Always build **one instance at a time** — never run two `build.sh` commands in parallel on this VPS.

```bash
cd /opt/ims
./deployment/scripts/build.sh afra
```

*(Equivalent underlying command: `docker compose -f docker-compose.yml -p ims-afra --env-file deployment/instances/afra.env build app`)*

### Method B: Build Off-VPS and Transfer Image (Optional Zero-RAM-Spike Alternative)

If the VPS is ever under heavy load and you prefer building on a workstation with Docker installed:

```bash
# 1) On build machine (from repo root):
docker build --build-arg BRAND_PROFILE=afra -t ims-afra:1.0.0 .
docker save ims-afra:1.0.0 | gzip -9 > ims-afra-1.0.0.tar.gz
scp ims-afra-1.0.0.tar.gz <SSH_USER>@<VPS_PUBLIC_IP>:/tmp/

# 2) On the VPS:
gunzip -c /tmp/ims-afra-1.0.0.tar.gz | docker load
rm -f /tmp/ims-afra-1.0.0.tar.gz
```

---

## 10. Start the Afra Application & Database `[PER COMPANY INSTANCE]`

Start the isolated `ims-afra` stack (`ims-afra-db-1` + `ims-afra-app-1`). On first boot (and idempotently on upgrades), `docker-entrypoint.sh` automatically waits for PostgreSQL and runs `database_init.py` to create/migrate all 21 tables (including built-in and hybrid dynamic JSONB specification tables), triggers, the 4 system roles (`admin`, `warehouse_manager`, `accountant`, `employee`), and the initial `admin` account:

```bash
cd /opt/ims
./deployment/scripts/start.sh afra
```

Wait ~15–20 seconds and verify both containers report `(healthy)`:

```bash
docker compose -f docker-compose.yml -p ims-afra --env-file deployment/instances/afra.env ps
```

Check the initialization logs to confirm `"Database initialization completed successfully."` and Gunicorn startup:

```bash
./deployment/scripts/logs.sh afra app
```
*(Press `Ctrl+C` to exit log streaming. Note that at this stage only `ims-afra-db-1` and `ims-afra-app-1` are running internally — central Nginx is started in Section 11 next.)*

---

## 11. Start Central Nginx & Obtain SSL Certificate `[ONCE FOR SHARED PROXY]` + `[PER COMPANY INSTANCE]`

### 11.1 Issue Let's Encrypt SSL Certificate & Start Central Nginx

Make sure the `A` record for `ims.ultrasonic.ir` already points to `<VPS_PUBLIC_IP>` (Section 1). Then run `issue-ssl.sh`, replacing `<YOUR_ADMIN_EMAIL>` with a real email address for Let's Encrypt expiry notifications:

```bash
cd /opt/ims
./deployment/scripts/issue-ssl.sh ims.ultrasonic.ir <YOUR_ADMIN_EMAIL>
```

What this single command does automatically:
1. Creates a temporary bootstrap certificate so `ims-proxy-nginx-1` can start cleanly on ports `80` and `443` with `ims-afra.conf` loaded.
2. Starts the central `nginx` container (`deployment/nginx/docker-compose.yml`).
3. Requests a real 4096-bit RSA Let's Encrypt certificate via HTTP-01 webroot (`/.well-known/acme-challenge/`).
4. Validates `nginx -t` and reloads Nginx (`nginx -s reload`) with zero downtime.

> **Testing before DNS is ready?** Run `./deployment/scripts/issue-ssl.sh --self-signed ims.ultrasonic.ir` to start Nginx with a temporary self-signed certificate and verify routing locally on the VPS with:
> ```bash
> curl -k -H "Host: ims.ultrasonic.ir" https://127.0.0.1/api/health
> ```
> Once your DNS `A` record propagates (`dig +short ims.ultrasonic.ir` prints `<VPS_PUBLIC_IP>`), run `./deployment/scripts/issue-ssl.sh ims.ultrasonic.ir <YOUR_ADMIN_EMAIL>` to automatically replace the self-signed certificate with a real Let's Encrypt certificate.

### 11.2 Enable Automatic SSL Certificate Renewal `[ONCE FOR SHARED PROXY]`

Let's Encrypt certificates expire every 90 days. Create `/etc/cron.d/ims-certbot` to check renewals twice daily and reload Nginx gracefully:

```bash
cat <<'EOF' | sudo tee /etc/cron.d/ims-certbot
SHELL=/bin/bash
PATH=/usr/local/sbin:/usr/local/bin:/sbin:/bin:/usr/sbin:/usr/bin

17 3,15 * * * root /opt/ims/deployment/scripts/issue-ssl.sh --renew >> /var/log/ims-certbot.log 2>&1
EOF
sudo chmod 644 /etc/cron.d/ims-certbot
```

---

## 12. Verify HTTPS & Application Functionality `[PER COMPANY INSTANCE]`

1. **Verify HTTP -> HTTPS Redirect**:
   ```bash
   curl -I http://ims.ultrasonic.ir/login
   ```
   Expected: `HTTP/1.1 301 Moved Permanently` with `Location: https://ims.ultrasonic.ir/login`.

2. **Verify HTTPS Health Check & Security Headers**:
   ```bash
   curl -fsS -i https://ims.ultrasonic.ir/api/health
   ```
   Expected: `HTTP/2 200`, `Strict-Transport-Security`, `Content-Security-Policy`, `X-Frame-Options: DENY`, and body `{"status":"ok"}`.

3. **Verify Afra Branding & Login in Browser**:
   - Open `https://ims.ultrasonic.ir` in your browser.
   - Confirm the valid HTTPS padlock, Afra logo, green/gold theme (`#14B45A` / `#FFC846`), and title **«ورود به سامانه مدیریت انبار افرا»**.
   - Log in with username `admin` and the `IMS_ADMIN_PASSWORD` generated in Section 8.
   - Immediately open **تنظیمات (Settings)** in the right sidebar and change `admin`'s password to your personal strong administrator password.

---

## 13. Routine Operations `[ROUTINE OPERATIONS]`

All commands below run from `/opt/ims` and affect **only** the `afra` instance (`ims-afra`):

### 13.1 Check Container Health & Logs

```bash
# View status of all containers on the VPS (ims-proxy + ims-afra)
docker ps

# Stream Afra app and DB logs (Ctrl+C to exit)
./deployment/scripts/logs.sh afra

# Stream only Afra application logs
./deployment/scripts/logs.sh afra app

# View central Nginx proxy logs
docker compose -f deployment/nginx/docker-compose.yml logs -f --tail=100 nginx
```

### 13.2 Restart, Stop, and Start Afra

```bash
# Restart Afra (Nginx and other companies stay online)
./deployment/scripts/restart.sh afra

# Stop Afra temporarily (database and uploaded CAD files remain intact)
./deployment/scripts/stop.sh afra

# Start Afra again
./deployment/scripts/start.sh afra
```

### 13.3 Update Source Code & Rebuild Afra Safely

When new code is pushed to `main`, update Afra without touching `ims-afra_postgres_data`, `ims-afra_app_data`, or central Nginx:

```bash
cd /opt/ims

# 1) Always take a fresh backup before updating
./deployment/scripts/backup.sh afra /var/backups/ims --keep-days 14

# 2) Pull latest code (ensure fileMode is ignored so chmod +x never blocks git pull)
git config core.fileMode false
git pull origin main
chmod +x docker-entrypoint.sh deployment/scripts/*.sh

# 3) Rebuild ims-afra image and recreate only ims-afra-app-1
./deployment/scripts/update.sh afra
```

---

## 14. Database & File Backup and Restore `[ROUTINE OPERATIONS]`

### 14.1 Run an On-Demand Backup

```bash
cd /opt/ims
./deployment/scripts/backup.sh afra /var/backups/ims --keep-days 14
ls -lh /var/backups/ims/ims-afra/
```

Each run creates three files in `/var/backups/ims/ims-afra/`:
- `ims-afra_db_<TIMESTAMP>.sql.gz` — Verified PostgreSQL dump.
- `ims-afra_files_<TIMESTAMP>.tar.gz` — Custom-part PDF/STEP files and security logs.
- `ims-afra_<TIMESTAMP>.sha256` — SHA-256 integrity checksums.

### 14.2 Schedule Automated Nightly Backups + Off-VPS Copy

Schedule nightly local backups at `02:30` Tehran time running as your deployment user (`$USER`, retaining 14 days locally to protect the 25 GB disk):

```bash
sudo tee /etc/cron.d/ims-backups > /dev/null <<EOF
SHELL=/bin/bash
PATH=/usr/local/sbin:/usr/local/bin:/sbin:/bin:/usr/sbin:/usr/bin

30 2 * * * $USER /opt/ims/deployment/scripts/backup.sh afra /var/backups/ims --keep-days 14 >> /var/backups/ims/backup.log 2>&1
EOF
sudo chmod 644 /etc/cron.d/ims-backups
```

**Copy backups off the VPS** (run from your secure office backup machine or NAS):

```bash
rsync -avz <SSH_USER>@<VPS_PUBLIC_IP>:/var/backups/ims/ims-afra/ ./afra-ims-backups/
```

### 14.3 Restore a Backup

To restore a specific database dump (and optional CAD files archive) into Afra without affecting any other company:

```bash
cd /opt/ims
./deployment/scripts/restore.sh afra \
  /var/backups/ims/ims-afra/<BACKUP_DB_FILE>.sql.gz \
  /var/backups/ims/ims-afra/<BACKUP_FILES_ARCHIVE>.tar.gz
```

You will be prompted to type `RESTORE ims-afra` to confirm before any data is overwritten.

---

## 15. Monitoring Disk & Memory Usage `[ROUTINE OPERATIONS]`

Run these commands periodically on the `1 GB RAM / 25 GB Disk` VPS:

```bash
# Check RAM and swap utilization
free -h

# Check disk space across partitions
df -h /

# Check live CPU and RAM usage per container
docker stats --no-stream

# Check Docker images, containers, and volume disk consumption
docker system df -v
```

To reclaim unused old Docker build caches safely (never use `--volumes`!):

```bash
docker builder prune -f
docker image prune -f
```

---

## 16. Adding a Second Company in the Future

When you are ready to deploy a second independent IMS instance on this same VPS (for example, company key `<COMPANY_KEY>` such as `yara`, domain `<NEW_DOMAIN>` such as `ims.yarasystem.ir`) **without interrupting Afra**:

1. **Configure DNS**: Create an `A` record for `<NEW_DOMAIN>` pointing to `<VPS_PUBLIC_IP>` (DNS Only) and verify with `dig +short <NEW_DOMAIN>`.

2. **Create Company Branding Profile**:
   ```bash
   cd /opt/ims
   mkdir -p deployment/branding/<COMPANY_KEY>
   cp deployment/branding/company-template/brand.yaml.example deployment/branding/<COMPANY_KEY>/brand.yaml
   ```
   Upload that company's logo (e.g. `logo.png` or `logo.svg`) into `deployment/branding/<COMPANY_KEY>/` and edit `deployment/branding/<COMPANY_KEY>/brand.yaml` with its `company_name`, `app_title`, `logo_file`, `primary_color`, and `secondary_color`.

3. **Create Isolated Instance Environment & Secrets**:
   ```bash
   ./deployment/scripts/init-env.sh <COMPANY_KEY>
   nano deployment/instances/<COMPANY_KEY>.env
   ```
   Verify in `deployment/instances/<COMPANY_KEY>.env` that:
   - `COMPOSE_PROJECT_NAME=ims-<COMPANY_KEY>`
   - `IMS_IMAGE_NAME=ims-<COMPANY_KEY>`
   - `IMS_UPSTREAM_ALIAS=ims-<COMPANY_KEY>-app`
   - `IMS_DOMAIN=<NEW_DOMAIN>`
   - `BRAND_PROFILE=<COMPANY_KEY>`
   - `IMS_BRAND_TITLE`, `IMS_BRAND_PRIMARY_COLOR`, `IMS_BRAND_SECONDARY_COLOR` match the new company.

4. **Build & Start the New Instance (Afra Stays Online)**:
   ```bash
   ./deployment/scripts/build.sh <COMPANY_KEY>
   ./deployment/scripts/start.sh <COMPANY_KEY>
   ```
   Docker automatically creates a brand-new `ims-<COMPANY_KEY>_internal` private network, `ims-<COMPANY_KEY>_postgres_data` DB volume, and `ims-<COMPANY_KEY>_app_data` file volume.

5. **Add Nginx Site Configuration**:
   ```bash
   cp deployment/nginx/sites/ims-company.conf.template deployment/nginx/sites/ims-<COMPANY_KEY>.conf
   sed -i "s/<COMPANY_DOMAIN>/<NEW_DOMAIN>/g" deployment/nginx/sites/ims-<COMPANY_KEY>.conf
   sed -i "s/<UPSTREAM_ALIAS>/ims-<COMPANY_KEY>-app/g" deployment/nginx/sites/ims-<COMPANY_KEY>.conf
   ```

6. **Issue SSL Certificate & Reload Nginx Without Downtime**:
   ```bash
   ./deployment/scripts/issue-ssl.sh <NEW_DOMAIN> <YOUR_ADMIN_EMAIL>
   ```
   Certbot automatically includes `<NEW_DOMAIN>` in the existing `/etc/cron.d/ims-certbot` renewal schedule. Finally, add a nightly backup line for `<COMPANY_KEY>` in `/etc/cron.d/ims-backups`.

---

## 17. Troubleshooting Common Problems

| Symptom | Likely Cause | Diagnostic & Fix |
| :--- | :--- | :--- |
| **`502 Bad Gateway`** on `https://ims.ultrasonic.ir` | `ims-afra-app-1` is stopped, still initializing DB, or not on `ims_proxy`. | Run `docker ps -a` and `./deployment/scripts/logs.sh afra app`. If stopped, run `./deployment/scripts/start.sh afra`. |
| **`issue-ssl.sh` fails Let's Encrypt verification** | DNS `A` record not yet propagated, Cloudflare orange-cloud proxy intercepting ACME, or UFW blocking port `80`. | Check `dig +short ims.ultrasonic.ir` matches `<VPS_PUBLIC_IP>` and `sudo ufw status` allows `80/tcp`. Re-run `issue-ssl.sh` once resolved. |
| **`413 Request Entity Too Large`** when uploading `.step` or `.xlsx` | File exceeds `50 MB` Flask limit (`55 MB` Nginx limit), or an external CDN sits in front of the VPS. | Verify file is `<= 50 MB` and DNS is set to **DNS Only** (unproxied). |
| **`403 Invalid request origin / CSRF`** on login | `IMS_COOKIE_SECURE=true` accessed over plain HTTP, or missing `IMS_TRUSTED_PROXIES=1`. | Always access via `https://ims.ultrasonic.ir` and ensure `IMS_TRUSTED_PROXIES=1` in `afra.env`. |
| **Container exits immediately with `CHANGE_ME` error** | Placeholder secret left in `deployment/instances/afra.env`. | Edit `deployment/instances/afra.env` (or run `./deployment/scripts/init-env.sh afra --force` before first DB creation) to set real secrets. |
| **`403 Forbidden` or `failed to resolve reference` on image pull/build** | Datacenter blocks `download.docker.com` / `registry-1.docker.io`, or Docker `29.1.x` `containerd-snapshotter` ignores `daemon.json` mirror. | Install via Section 4 Option B (`docker.io docker-compose-v2 docker-buildx`) and ensure `/etc/docker/daemon.json` sets `"features": {"containerd-snapshotter": false}` alongside `"registry-mirrors"`, then `sudo systemctl restart docker`. |
| **`git pull` fails (`local changes to deployment/scripts/*.sh would be overwritten`)** | `chmod +x` changed executable file-mode bits tracked by Git on Linux. | Run `cd /opt/ims && git config core.fileMode false && git checkout -- . && git pull origin main && chmod +x docker-entrypoint.sh deployment/scripts/*.sh`. |
| **Slow `docker build` or memory pressure** | Swapfile missing or two builds run simultaneously. | Check `free -h` to confirm `/swapfile` is active (`Section 2.2`), stop concurrent builds, or use off-VPS build (`Section 9, Method B`). |
