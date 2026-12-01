ARG BASE_IMAGE=python:3.12-slim-bookworm
FROM ${BASE_IMAGE}

# Build-time company branding profile and optional overrides
ARG BRAND_PROFILE=afra
ARG IMS_COMPANY_KEY=""
ARG IMS_COMPANY_NAME=""
ARG IMS_BRAND_TITLE=""
ARG IMS_BRAND_SUBTITLE=""
ARG IMS_BRAND_PRIMARY_COLOR=""
ARG IMS_BRAND_SECONDARY_COLOR=""
ARG PIP_INDEX_URL=""
ARG PIP_TRUSTED_HOST=""

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# Create unprivileged system user and persistent runtime directories
RUN groupadd --gid 10001 ims \
    && useradd --uid 10001 --gid 10001 --no-create-home --shell /usr/sbin/nologin ims \
    && mkdir -p /app/branding/active /var/lib/ims/uploads /var/lib/ims/item_files /var/lib/ims/logs \
    && chown -R ims:ims /var/lib/ims \
    && chmod 0750 /var/lib/ims

# Install production Python dependencies using prebuilt wheels
COPY requirements.txt /app/requirements.txt
RUN set -eu; \
    set -- --no-cache-dir --retries 5 --timeout 60 -r /app/requirements.txt; \
    if [ -n "${PIP_INDEX_URL}" ]; then set -- --index-url "${PIP_INDEX_URL}" "$@"; fi; \
    if [ -n "${PIP_TRUSTED_HOST}" ]; then set -- --trusted-host "${PIP_TRUSTED_HOST}" "$@"; fi; \
    pip install "$@"

# Copy shared application source code
COPY ims/ /app/ims/
COPY database_init.py run.py wsgi.py gunicorn.conf.py docker-entrypoint.sh /app/

# Copy selected company branding assets into the image
COPY deployment/branding/${BRAND_PROFILE}/ /app/branding/active/

# Ensure clean LF line endings on entrypoint and read-only code ownership
RUN sed -i 's/\r$//' /app/docker-entrypoint.sh \
    && chmod 0755 /app/docker-entrypoint.sh \
    && chown -R root:root /app \
    && chmod -R a+rX /app

ENV IMS_HOST="0.0.0.0" \
    IMS_PORT="8000" \
    IMS_INSTANCE_DIR="/var/lib/ims" \
    IMS_BRAND_DIR="/app/branding/active" \
    IMS_LOG_TO_STDOUT="true" \
    IMS_TRUSTED_PROXIES="1" \
    IMS_COOKIE_SAMESITE="Lax" \
    IMS_COMPANY_KEY="${IMS_COMPANY_KEY}" \
    IMS_COMPANY_NAME="${IMS_COMPANY_NAME}" \
    IMS_BRAND_TITLE="${IMS_BRAND_TITLE}" \
    IMS_BRAND_SUBTITLE="${IMS_BRAND_SUBTITLE}" \
    IMS_BRAND_PRIMARY_COLOR="${IMS_BRAND_PRIMARY_COLOR}" \
    IMS_BRAND_SECONDARY_COLOR="${IMS_BRAND_SECONDARY_COLOR}"

USER ims

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=25s --retries=3 \
    CMD python -c "import os, sys, urllib.request; port = os.environ.get('IMS_PORT', '8000'); r = urllib.request.urlopen(f'http://127.0.0.1:{port}/api/health', timeout=4); sys.exit(0 if r.status == 200 else 1)"

ENTRYPOINT ["/app/docker-entrypoint.sh"]
CMD ["gunicorn", "-c", "/app/gunicorn.conf.py", "wsgi:app"]
