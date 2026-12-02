# IMS Instance Environment Files

Each company deployment uses its own `.env` file in this directory paired with the shared root `docker-compose.yml`.

## Files

- `afra.env.example` — Pre-configured template for the **Afra** instance (`ims.ultrasonic.ir`, Compose project `ims-afra`, upstream alias `ims-afra-app`).
- `*.env` — Actual production environment files containing real secrets (ignored by Git via `.gitignore`).

## Creating Production `afra.env`

On the VPS, run `./deployment/scripts/init-env.sh afra` (or copy `afra.env.example` to `afra.env` manually, populate random values for `POSTGRES_PASSWORD`, `IMS_SECRET_KEY`, and `IMS_ADMIN_PASSWORD`, and enforce `chmod 600 deployment/instances/afra.env`).

## Isolation Guarantees

Every instance file must define **unique** values for:
1. `COMPOSE_PROJECT_NAME` (e.g., `ims-afra`) — isolates containers, `ims-afra_internal` private network, `ims-afra_postgres_data` DB volume, and `ims-afra_app_data` file volume.
2. `IMS_IMAGE_NAME` (e.g., `ims-afra`) — isolates the built Docker image with baked company branding.
3. `IMS_UPSTREAM_ALIAS` (e.g., `ims-afra-app`) — gives central Nginx a unique DNS hostname on the shared `ims_proxy` network.
4. `IMS_COOKIE_NAME` (e.g., `ims_afra_session`) and `IMS_SECRET_KEY` — isolates cryptographic session signing.
5. `POSTGRES_DB`, `POSTGRES_USER`, and `POSTGRES_PASSWORD` — isolates database credentials inside that instance's private PostgreSQL container.
