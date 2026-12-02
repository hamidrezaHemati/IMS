"""Gunicorn production configuration tuned for low-memory (1 vCPU / 1 GB RAM) VPS."""

import os

host = os.environ.get("IMS_HOST", "0.0.0.0")
port = int(os.environ.get("IMS_PORT", "8000"))
bind = f"{host}:{port}"

# Single process with gthread keeps RSS low on 1 GB RAM VPS while sharing
# in-process LoginRateLimiter state and ThreadedConnectionPool safely.
worker_class = os.environ.get("GUNICORN_WORKER_CLASS", "gthread")
workers = max(1, int(os.environ.get("GUNICORN_WORKERS", "1")))
threads = max(1, int(os.environ.get("GUNICORN_THREADS", "4")))

# Allow large multi-sheet openpyxl Excel imports/exports to finish cleanly.
timeout = max(30, int(os.environ.get("GUNICORN_TIMEOUT", "120")))
graceful_timeout = 30
keepalive = 5

# Recycle worker periodically to prevent long-term memory fragmentation.
max_requests = int(os.environ.get("GUNICORN_MAX_REQUESTS", "1000"))
max_requests_jitter = int(os.environ.get("GUNICORN_MAX_REQUESTS_JITTER", "100"))

# Stream access and error logs directly to container stdout/stderr.
accesslog = "-"
errorlog = "-"
loglevel = os.environ.get("GUNICORN_LOG_LEVEL", "info")
capture_output = True
