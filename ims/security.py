"""Application security controls: rate limiting, CSRF, audit logging, headers, and URL safety."""

from collections import deque
import hmac
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import secrets
import sys
import threading
import time
from urllib.parse import urlsplit
from flask import current_app, has_request_context, jsonify, request, session
from ims.db import get_db

_SECURITY_LOGGER_NAME = "ims.security"


def configure_security_file_logger(
    log_dir: str | Path,
    *,
    log_to_stdout: bool = False,
) -> logging.Logger:
    """Attach a rotating file logger (and optional stdout stream) for security audit events."""
    logger = logging.getLogger(_SECURITY_LOGGER_NAME)
    logger.setLevel(logging.INFO)
    logger.propagate = False

    target_path = (Path(log_dir) / "security.log").resolve()
    target_path.parent.mkdir(parents=True, exist_ok=True)

    has_target_file = False
    has_stdout_stream = False
    for handler in list(logger.handlers):
        if isinstance(handler, RotatingFileHandler):
            if Path(handler.baseFilename).resolve() == target_path:
                has_target_file = True
                continue
            logger.removeHandler(handler)
            handler.close()
        elif isinstance(handler, logging.StreamHandler):
            if log_to_stdout and getattr(handler, "stream", None) is sys.stdout:
                has_stdout_stream = True
                continue
            logger.removeHandler(handler)

    formatter = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    if not has_target_file:
        file_handler = RotatingFileHandler(
            target_path,
            maxBytes=5 * 1024 * 1024,
            backupCount=5,
            encoding="utf-8",
        )
        file_handler.setFormatter(formatter)
        logger.addHandler(file_handler)

    if log_to_stdout and not has_stdout_stream:
        stream_handler = logging.StreamHandler(sys.stdout)
        stream_handler.setFormatter(formatter)
        logger.addHandler(stream_handler)

    return logger


def get_client_ip() -> str:
    """Return best-effort client IP address truncated safely for DB logging."""
    if not has_request_context():
        return "system"
    return (request.remote_addr or "unknown")[:64]


def log_security_event(
    event_type: str,
    *,
    user_id: int | None = None,
    user_name: str | None = None,
    success: bool = True,
    details: str | None = None,
) -> None:
    """Persist an immutable security audit event to PostgreSQL and rotating log file."""
    ip_addr = get_client_ip()
    ua = (request.headers.get("User-Agent") or "")[:255] if has_request_context() else None

    logger = logging.getLogger(_SECURITY_LOGGER_NAME)
    logger.info(
        "event=%s success=%s user_id=%s user_name=%s ip=%s details=%s",
        event_type,
        success,
        user_id,
        user_name,
        ip_addr,
        details or "",
    )

    try:
        db = get_db()
        with db.transaction() as cur:
            cur.execute(
                """
                INSERT INTO security_audit_log (
                    event_type, user_id, user_name, ip_address, user_agent, success, details
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s);
                """,
                (
                    event_type[:50],
                    user_id,
                    user_name[:80] if user_name else None,
                    ip_addr,
                    ua or None,
                    bool(success),
                    details,
                ),
            )
    except Exception:
        logger.exception("Failed to write security audit row for event %s", event_type)


class LoginRateLimiter:
    """Thread-safe sliding-window login failure limiter keyed by client IP and username."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._failures: dict[str, deque[float]] = {}
        self._lockouts: dict[str, float] = {}

    def _keys(self, ip: str, username: str | None) -> tuple[str, str | None]:
        ip_key = f"ip:{ip or 'unknown'}"
        clean_user = (username or "").strip().lower()
        user_key = f"ip_user:{ip or 'unknown'}:{clean_user}" if clean_user else None
        return ip_key, user_key

    def _prune(self, key: str, now: float, window_sec: int) -> deque[float]:
        dq = self._failures.setdefault(key, deque())
        cutoff = now - window_sec
        while dq and dq[0] < cutoff:
            dq.popleft()
        return dq

    def check_allowed(self, ip: str, username: str | None) -> int:
        """Return 0 if login attempt is allowed, or retry_after seconds (> 0) if locked."""
        if not current_app.config.get("LOGIN_RATE_LIMIT_ENABLED", True):
            return 0
        window_sec = int(current_app.config.get("LOGIN_RATE_LIMIT_WINDOW_SECONDS", 300))
        ip_key, user_key = self._keys(ip, username)
        now = time.monotonic()

        with self._lock:
            for key in (user_key, ip_key):
                if not key:
                    continue
                locked_until = self._lockouts.get(key)
                if locked_until and now < locked_until:
                    return max(1, int(locked_until - now) + 1)
                if locked_until and now >= locked_until:
                    self._lockouts.pop(key, None)
                self._prune(key, now, window_sec)
        return 0

    def record_failure(self, ip: str, username: str | None) -> int:
        """Record a failed login attempt and return lockout seconds if threshold reached."""
        if not current_app.config.get("LOGIN_RATE_LIMIT_ENABLED", True):
            return 0
        max_attempts = max(1, int(current_app.config.get("LOGIN_RATE_LIMIT_MAX_ATTEMPTS", 5)))
        window_sec = int(current_app.config.get("LOGIN_RATE_LIMIT_WINDOW_SECONDS", 300))
        lockout_sec = int(current_app.config.get("LOGIN_RATE_LIMIT_LOCKOUT_SECONDS", 900))
        ip_key, user_key = self._keys(ip, username)
        now = time.monotonic()

        retry_after = 0
        with self._lock:
            if user_key:
                dq_user = self._prune(user_key, now, window_sec)
                dq_user.append(now)
                if len(dq_user) >= max_attempts:
                    self._lockouts[user_key] = now + lockout_sec
                    retry_after = lockout_sec

            dq_ip = self._prune(ip_key, now, window_sec)
            dq_ip.append(now)
            if len(dq_ip) >= max_attempts * 3:
                self._lockouts[ip_key] = now + lockout_sec
                retry_after = max(retry_after, lockout_sec)
        return retry_after

    def reset(self, ip: str, username: str | None) -> None:
        """Clear username+IP failure counters after a successful login."""
        ip_key, user_key = self._keys(ip, username)
        with self._lock:
            if user_key:
                self._failures.pop(user_key, None)
                self._lockouts.pop(user_key, None)
            self._lockouts.pop(ip_key, None)


def get_csrf_token() -> str:
    """Return the active session CSRF token, generating one if absent."""
    token = session.get("csrf_token")
    if not token or not isinstance(token, str):
        token = secrets.token_urlsafe(32)
        session["csrf_token"] = token
    return token


def rotate_csrf_token() -> str:
    """Issue a fresh CSRF token into the current session."""
    token = secrets.token_urlsafe(32)
    session["csrf_token"] = token
    return token


def _is_same_origin(candidate_url: str | None) -> bool:
    if not candidate_url:
        return True
    try:
        parsed = urlsplit(candidate_url)
        host = urlsplit(request.host_url)
    except ValueError:
        return False
    if not parsed.scheme or not parsed.netloc:
        return False
    return parsed.scheme.lower() == host.scheme.lower() and parsed.netloc.lower() == host.netloc.lower()


def enforce_csrf_protection():
    """Validate Origin/Referer and X-CSRF-Token on state-changing requests."""
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return None
    if not current_app.config.get("CSRF_ENABLED", True):
        return None

    origin = request.headers.get("Origin")
    referer = request.headers.get("Referer")

    if request.path == "/api/auth/login":
        if origin and not _is_same_origin(origin):
            log_security_event("CSRF_REJECTED", success=False, details="Cross-origin login attempt")
            return jsonify({"error": "Cross-origin request blocked.", "code": "csrf_error"}), 403
        return None

    if session.get("user_id") or request.path == "/api/auth/logout":
        if origin and not _is_same_origin(origin):
            log_security_event(
                "CSRF_REJECTED",
                user_id=session.get("user_id"),
                success=False,
                details=f"Origin mismatch on {request.method} {request.path}",
            )
            return jsonify({"error": "Invalid request origin.", "code": "csrf_error"}), 403
        if not origin and referer and not _is_same_origin(referer):
            log_security_event(
                "CSRF_REJECTED",
                user_id=session.get("user_id"),
                success=False,
                details=f"Referer mismatch on {request.method} {request.path}",
            )
            return jsonify({"error": "Invalid request referer.", "code": "csrf_error"}), 403

        submitted = (
            request.headers.get("X-CSRF-Token")
            or request.form.get("csrf_token")
            or ""
        )
        expected = session.get("csrf_token") or ""
        if not submitted or not expected or not hmac.compare_digest(submitted, expected):
            log_security_event(
                "CSRF_REJECTED",
                user_id=session.get("user_id"),
                success=False,
                details=f"Missing/invalid CSRF token on {request.method} {request.path}",
            )
            return jsonify({"error": "Invalid or missing CSRF token.", "code": "csrf_error"}), 403

    return None


def sanitize_next_url(raw_url: str | None, default: str = "/") -> str:
    """Allow only safe relative application paths for post-login redirects."""
    if not raw_url or not isinstance(raw_url, str):
        return default
    cleaned = raw_url.strip()
    if not cleaned or any(ch in cleaned for ch in ("\r", "\n", "\x00", "\\")):
        return default
    if not cleaned.startswith("/") or cleaned.startswith("//"):
        return default
    parsed = urlsplit(cleaned)
    if parsed.scheme or parsed.netloc:
        return default
    return cleaned


def apply_security_headers(response):
    """Attach HTTP security headers and strict CSP to outgoing responses."""
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    response.headers.setdefault("Permissions-Policy", "geolocation=(), microphone=(), camera=()")

    is_inline_pdf = (
        request.path.startswith("/api/items/")
        and request.path.endswith("/files/pdf")
        and "attachment" not in (response.headers.get("Content-Disposition") or "").lower()
    )
    if is_inline_pdf:
        response.headers["Content-Security-Policy"] = "sandbox"
    else:
        response.headers.setdefault(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; "
            "img-src 'self' data: blob:; font-src 'self'; frame-ancestors 'none'; "
            "base-uri 'self'; form-action 'self'",
        )

    if request.is_secure or current_app.config.get("SESSION_COOKIE_SECURE"):
        response.headers.setdefault(
            "Strict-Transport-Security",
            "max-age=31536000; includeSubDomains",
        )

    if request.path.startswith("/api/") or (
        not request.path.startswith("/static/") and session.get("user_id")
    ):
        response.headers.setdefault("Cache-Control", "no-store")

    return response
