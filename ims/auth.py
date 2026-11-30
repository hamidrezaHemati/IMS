"""Session-based authentication and role-based access helpers."""

from functools import wraps
import hashlib
import re
from flask import g, jsonify, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash
from ims.db import AppError, get_db
from ims.security import sanitize_next_url

HASH_METHOD = "scrypt" if hasattr(hashlib, "scrypt") else "pbkdf2:sha256:600000"
_LETTER_RE = re.compile(r"[A-Za-z]")
_DIGIT_RE = re.compile(r"[0-9]")


def validate_password_strength(password: str | None) -> str:
    """Enforce minimum password policy (8-128 chars, at least 1 letter and 1 digit)."""
    if not isinstance(password, str) or len(password) < 8:
        raise AppError("Password must be at least 8 characters long.")
    if len(password) > 128:
        raise AppError("Password must not exceed 128 characters.")
    if not _LETTER_RE.search(password) or not _DIGIT_RE.search(password):
        raise AppError("Password must contain at least one letter and one digit.")
    return password


def prepare_password(raw_password: str) -> str:
    """Validate password complexity and return a salted cryptographic hash."""
    validate_password_strength(raw_password)
    return generate_password_hash(raw_password, method=HASH_METHOD)


def verify_password(stored_value: str | None, provided_password: str | None) -> bool:
    """Verify a password against its cryptographic hash in constant time."""
    if not stored_value or provided_password is None:
        return False
    if not (stored_value.startswith("scrypt:") or stored_value.startswith("pbkdf2:")):
        return False
    return check_password_hash(stored_value, provided_password)


def is_user_admin(user: dict | None) -> bool:
    """Return True if the given user holds the admin role."""
    if not user:
        return False
    return bool(user.get("is_admin")) or (str(user.get("role_name") or "").lower() == "admin")


def authenticate_user(user_name: str, password: str) -> dict:
    """Validate credentials against app_user and return public user fields with role."""
    clean_username = (user_name or "").strip()
    if not clean_username or not password:
        raise AppError("Username and password are required.", status_code=400)

    db = get_db()
    with db.cursor() as cur:
        cur.execute(
            """
            SELECT
                u.id,
                u.role_id,
                r.name AS role_name,
                u.first_name,
                u.last_name,
                u.user_name,
                u.password_hash,
                u.is_active,
                u.token_version,
                u.created_at,
                (
                    LOWER(COALESCE(r.name, '')) = 'admin'
                    OR EXISTS (
                        SELECT 1
                          FROM user_role_assignment ura
                          JOIN role ar ON ar.id = ura.role_id
                         WHERE ura.user_id = u.id
                           AND LOWER(ar.name) = 'admin'
                    )
                ) AS is_admin
              FROM app_user u
              LEFT JOIN role r ON r.id = u.role_id
             WHERE u.user_name = %s;
            """,
            (clean_username,),
        )
        row = cur.fetchone()

    if not row or not verify_password(row["password_hash"], password):
        raise AppError("Invalid username or password.", status_code=401, code="invalid_credentials")

    if not row["is_active"]:
        raise AppError("This account has been deactivated.", status_code=403, code="account_disabled")

    return {
        "id": row["id"],
        "role_id": row["role_id"],
        "role_name": row["role_name"],
        "is_admin": bool(row["is_admin"]),
        "is_active": bool(row["is_active"]),
        "token_version": int(row["token_version"]),
        "first_name": row["first_name"],
        "last_name": row["last_name"],
        "user_name": row["user_name"],
        "created_at": row["created_at"],
    }


def get_current_user() -> dict | None:
    """Fetch the currently signed-in active user, validating token_version against session."""
    if hasattr(g, "current_user"):
        return g.current_user

    user_id = session.get("user_id")
    if not user_id:
        g.current_user = None
        return None

    db = get_db()
    with db.cursor() as cur:
        cur.execute(
            """
            SELECT
                u.id,
                u.role_id,
                r.name AS role_name,
                u.first_name,
                u.last_name,
                u.user_name,
                u.is_active,
                u.token_version,
                u.created_at,
                (
                    LOWER(COALESCE(r.name, '')) = 'admin'
                    OR EXISTS (
                        SELECT 1
                          FROM user_role_assignment ura
                          JOIN role ar ON ar.id = ura.role_id
                         WHERE ura.user_id = u.id
                           AND LOWER(ar.name) = 'admin'
                    )
                ) AS is_admin
              FROM app_user u
              LEFT JOIN role r ON r.id = u.role_id
             WHERE u.id = %s;
            """,
            (user_id,),
        )
        user = cur.fetchone()

    session_token_ver = session.get("token_version")
    if (
        not user
        or not user["is_active"]
        or session_token_ver is None
        or int(session_token_ver) != int(user["token_version"])
    ):
        session.clear()
        g.current_user = None
        return None

    result = dict(user)
    result["is_admin"] = bool(result["is_admin"])
    result["is_active"] = bool(result["is_active"])
    g.current_user = result
    return g.current_user


def login_required(view):
    """Require an authenticated user for API endpoints and page routes."""
    @wraps(view)
    def wrapped(*args, **kwargs):
        user = get_current_user()
        if user is None:
            if request.path.startswith("/api/"):
                return jsonify({
                    "error": "Authentication required.",
                    "code": "unauthorized",
                }), 401
            safe_next = sanitize_next_url(request.full_path.rstrip("?"))
            return redirect(url_for("pages.login", next=safe_next))
        return view(*args, **kwargs)

    return wrapped


def admin_required(view):
    """Require an authenticated admin user for API endpoints and page routes."""
    @wraps(view)
    def wrapped(*args, **kwargs):
        user = get_current_user()
        if user is None:
            if request.path.startswith("/api/"):
                return jsonify({
                    "error": "Authentication required.",
                    "code": "unauthorized",
                }), 401
            safe_next = sanitize_next_url(request.full_path.rstrip("?"))
            return redirect(url_for("pages.login", next=safe_next))

        if not is_user_admin(user):
            if request.path.startswith("/api/"):
                return jsonify({
                    "error": "Admin access is required for this action.",
                    "code": "forbidden",
                }), 403
            return render_template("403.html", active_page=""), 403

        return view(*args, **kwargs)

    return wrapped
