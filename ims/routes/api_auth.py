"""Authentication, roles, audit log, and internal user management API endpoints."""

import math
from flask import Blueprint, current_app, g, jsonify, make_response, request, session
import psycopg2
from ims.auth import (
    admin_required,
    authenticate_user,
    get_current_user,
    get_role_label_fa,
    is_user_admin,
    login_required,
    prepare_password,
    privileged_ops_required,
    verify_password,
)
from ims.db import AppError, get_db, translate_pg_error
from ims.jalali import format_jalali_datetime
from ims.security import (
    get_client_ip,
    get_csrf_token,
    log_security_event,
    rotate_csrf_token,
)
from ims.utils import clean_text, parse_optional_int

bp = Blueprint("api_auth", __name__, url_prefix="/api")


def _public_user_dict(user: dict) -> dict:
    return {
        "id": user["id"],
        "role_id": user["role_id"],
        "role_name": user["role_name"],
        "role_label_fa": user.get("role_label_fa") or get_role_label_fa(user),
        "is_admin": bool(user["is_admin"]),
        "can_manage_users": bool(user.get("can_manage_users", user["is_admin"])),
        "can_view_all_transactions": bool(user.get("can_view_all_transactions", user["is_admin"])),
        "own_transactions_only": bool(user.get("own_transactions_only", not user["is_admin"])),
        "can_export_excel": bool(user.get("can_export_excel", user["is_admin"])),
        "can_import_excel": bool(user.get("can_import_excel", user["is_admin"])),
        "can_manage_categories": bool(user.get("can_manage_categories", user["is_admin"])),
        "is_active": bool(user.get("is_active", True)),
        "first_name": user["first_name"],
        "last_name": user["last_name"],
        "user_name": user["user_name"],
        "created_at": user["created_at"],
    }


@bp.post("/auth/login")
def login():
    data = request.get_json(silent=True) or {}
    username = (data.get("user_name") or "").strip()
    password = data.get("password") or ""

    limiter = current_app.extensions.get("login_limiter")
    client_ip = get_client_ip()
    if limiter:
        retry_after = limiter.check_allowed(client_ip, username)
        if retry_after > 0:
            log_security_event(
                "LOGIN_RATE_LIMITED",
                user_name=username or None,
                success=False,
                details=f"Retry after {retry_after}s",
            )
            resp = make_response(
                jsonify({
                    "error": f"Too many failed login attempts. Try again in {retry_after} seconds.",
                    "code": "rate_limited",
                }),
                429,
            )
            resp.headers["Retry-After"] = str(retry_after)
            return resp

    try:
        user = authenticate_user(username, password)
    except AppError as exc:
        if limiter and exc.status_code in (401, 403):
            limiter.record_failure(client_ip, username)
        event_name = (
            "LOGIN_BLOCKED_INACTIVE"
            if exc.code == "account_disabled"
            else "LOGIN_FAILED"
        )
        log_security_event(
            event_name,
            user_name=username or None,
            success=False,
            details=exc.message,
        )
        raise

    if limiter:
        limiter.reset(client_ip, username)

    session.clear()
    session["user_id"] = user["id"]
    session["token_version"] = user["token_version"]
    session.permanent = True
    csrf_token = rotate_csrf_token()
    g.current_user = user

    log_security_event(
        "LOGIN_SUCCESS",
        user_id=user["id"],
        user_name=user["user_name"],
        success=True,
    )
    return jsonify({
        "user": _public_user_dict(user),
        "csrf_token": csrf_token,
    })


@bp.post("/auth/logout")
def logout():
    user = get_current_user()
    if user:
        log_security_event(
            "LOGOUT",
            user_id=user["id"],
            user_name=user["user_name"],
            success=True,
        )
    session.clear()
    g.current_user = None
    return jsonify({"ok": True})


@bp.get("/auth/me")
@login_required
def me():
    return jsonify({
        "user": _public_user_dict(get_current_user()),
        "csrf_token": get_csrf_token(),
    })


@bp.get("/roles")
@login_required
def list_roles():
    db = get_db()
    with db.cursor() as cur:
        cur.execute(
            """
            SELECT id, name, description
              FROM role
             ORDER BY id ASC;
            """
        )
        roles = []
        for r in cur.fetchall():
            item = dict(r)
            item["label_fa"] = get_role_label_fa(item["name"])
            roles.append(item)
    return jsonify({"roles": roles})


@bp.get("/users")
@privileged_ops_required
def list_users():
    current_user = get_current_user()
    is_admin = is_user_admin(current_user)
    db = get_db()
    with db.cursor() as cur:
        if is_admin:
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
                    u.created_at,
                    COUNT(t.id)::INT AS transaction_count
                FROM app_user u
                LEFT JOIN role r ON r.id = u.role_id
                LEFT JOIN inventory_transaction t ON t.user_id = u.id
                GROUP BY u.id, r.name
                ORDER BY u.id ASC;
                """
            )
            users = []
            for r in cur.fetchall():
                u = dict(r)
                u["role_label_fa"] = get_role_label_fa(u.get("role_name"))
                u["is_active"] = bool(u["is_active"])
                u["created_at_jalali"] = format_jalali_datetime(u.get("created_at"))
                users.append(u)
        else:
            cur.execute(
                """
                SELECT id, first_name, last_name, user_name
                  FROM app_user
                 ORDER BY id ASC;
                """
            )
            users = [dict(r) for r in cur.fetchall()]
    return jsonify({"users": users})


@bp.post("/users")
@admin_required
def create_user():
    actor = get_current_user()
    data = request.get_json(silent=True) or {}
    first_name = clean_text(data.get("first_name"), max_len=100)
    last_name = clean_text(data.get("last_name"), max_len=100)
    user_name = clean_text(data.get("user_name"), max_len=80)
    password = data.get("password") or ""
    req_role_id = parse_optional_int(data.get("role_id"), "role_id")
    req_role_name = clean_text(data.get("role_name"), max_len=50)

    if not first_name or not last_name or not user_name or not password:
        raise AppError("First name, last name, username, and password are required.")
    if " " in user_name:
        raise AppError("Username cannot contain spaces.")

    stored_pw = prepare_password(password)
    db = get_db()
    try:
        with db.transaction() as cur:
            if req_role_id is not None:
                cur.execute("SELECT id, name FROM role WHERE id = %s;", (req_role_id,))
            elif req_role_name:
                cur.execute("SELECT id, name FROM role WHERE LOWER(name) = LOWER(%s);", (req_role_name,))
            else:
                cur.execute("SELECT id, name FROM role WHERE name = 'employee';")

            role_row = cur.fetchone()
            if not role_row:
                raise AppError("Selected role does not exist.", status_code=404)

            cur.execute(
                """
                INSERT INTO app_user (role_id, first_name, last_name, user_name, password_hash, is_active, token_version)
                VALUES (%s, %s, %s, %s, %s, TRUE, 1)
                RETURNING id, role_id, first_name, last_name, user_name, is_active, created_at;
                """,
                (role_row["id"], first_name, last_name, user_name, stored_pw),
            )
            user = dict(cur.fetchone())

            cur.execute(
                """
                INSERT INTO user_role_assignment (user_id, role_id)
                VALUES (%s, %s)
                ON CONFLICT (user_id, role_id) DO NOTHING;
                """,
                (user["id"], role_row["id"]),
            )
    except psycopg2.Error as exc:
        raise translate_pg_error(exc) from exc

    user["role_name"] = role_row["name"]
    user["is_active"] = bool(user["is_active"])
    user["transaction_count"] = 0
    user["created_at_jalali"] = format_jalali_datetime(user.get("created_at"))
    log_security_event(
        "USER_CREATED",
        user_id=actor["id"],
        user_name=actor["user_name"],
        success=True,
        details=f"Created user @{user['user_name']} with role {user['role_name']}",
    )
    return jsonify({"user": user}), 201


@bp.put("/users/me/password")
@login_required
def change_my_password():
    current_user = get_current_user()
    data = request.get_json(silent=True) or {}
    current_password = data.get("current_password") or ""
    new_password = data.get("new_password") or ""

    if not current_password or not new_password:
        raise AppError("Current password and new password are required.")

    new_hash = prepare_password(new_password)
    db = get_db()
    with db.transaction() as cur:
        cur.execute(
            "SELECT password_hash FROM app_user WHERE id = %s;",
            (current_user["id"],),
        )
        row = cur.fetchone()
        if not row or not verify_password(row["password_hash"], current_password):
            log_security_event(
                "PASSWORD_CHANGE_FAILED",
                user_id=current_user["id"],
                user_name=current_user["user_name"],
                success=False,
                details="Incorrect current password",
            )
            raise AppError("Current password is incorrect.", status_code=400)

        cur.execute(
            """
            UPDATE app_user
               SET password_hash = %s,
                   token_version = token_version + 1
             WHERE id = %s
            RETURNING token_version;
            """,
            (new_hash, current_user["id"]),
        )
        new_ver = cur.fetchone()["token_version"]

    session["token_version"] = new_ver
    new_csrf = rotate_csrf_token()
    log_security_event(
        "PASSWORD_CHANGED",
        user_id=current_user["id"],
        user_name=current_user["user_name"],
        success=True,
    )
    return jsonify({"ok": True, "csrf_token": new_csrf})


@bp.patch("/users/<int:user_id>/status")
@admin_required
def update_user_status(user_id: int):
    actor = get_current_user()
    if int(actor["id"]) == int(user_id):
        raise AppError("You cannot deactivate your own account.")

    data = request.get_json(silent=True) or {}
    if "is_active" not in data or not isinstance(data.get("is_active"), bool):
        raise AppError("is_active boolean field is required.")
    target_active = data["is_active"]

    db = get_db()
    with db.transaction() as cur:
        cur.execute(
            """
            UPDATE app_user
               SET is_active = %s,
                   token_version = token_version + 1
             WHERE id = %s
            RETURNING id, role_id, first_name, last_name, user_name, is_active, created_at;
            """,
            (target_active, user_id),
        )
        row = cur.fetchone()
        if not row:
            raise AppError("User not found.", status_code=404)

    user = dict(row)
    user["is_active"] = bool(user["is_active"])
    user["created_at_jalali"] = format_jalali_datetime(user.get("created_at"))
    log_security_event(
        "USER_REACTIVATED" if target_active else "USER_DEACTIVATED",
        user_id=actor["id"],
        user_name=actor["user_name"],
        success=True,
        details=f"Target user @{user['user_name']} (id={user['id']}) is_active={target_active}",
    )
    return jsonify({"user": user})


@bp.patch("/users/<int:user_id>/role")
@admin_required
def update_user_role(user_id: int):
    actor = get_current_user()
    data = request.get_json(silent=True) or {}
    req_role_id = parse_optional_int(data.get("role_id"), "role_id")
    req_role_name = clean_text(data.get("role_name"), max_len=50)

    if req_role_id is None and not req_role_name:
        raise AppError("role_id or role_name is required.")

    db = get_db()
    with db.transaction() as cur:
        if req_role_id is not None:
            cur.execute("SELECT id, name FROM role WHERE id = %s;", (req_role_id,))
        else:
            cur.execute("SELECT id, name FROM role WHERE LOWER(name) = LOWER(%s);", (req_role_name,))
        role_row = cur.fetchone()
        if not role_row:
            raise AppError("Selected role does not exist.", status_code=404)

        if int(actor["id"]) == int(user_id) and str(role_row["name"]).lower() != "admin":
            raise AppError("You cannot remove the admin role from your own account.")

        cur.execute(
            """
            UPDATE app_user
               SET role_id = %s,
                   token_version = token_version + 1
             WHERE id = %s
            RETURNING id, role_id, first_name, last_name, user_name, is_active, created_at;
            """,
            (role_row["id"], user_id),
        )
        row = cur.fetchone()
        if not row:
            raise AppError("User not found.", status_code=404)

        cur.execute("DELETE FROM user_role_assignment WHERE user_id = %s;", (user_id,))
        cur.execute(
            """
            INSERT INTO user_role_assignment (user_id, role_id)
            VALUES (%s, %s)
            ON CONFLICT (user_id, role_id) DO NOTHING;
            """,
            (user_id, role_row["id"]),
        )

    user = dict(row)
    user["role_name"] = role_row["name"]
    user["role_label_fa"] = get_role_label_fa(role_row["name"])
    user["is_active"] = bool(user["is_active"])
    user["created_at_jalali"] = format_jalali_datetime(user.get("created_at"))
    log_security_event(
        "USER_ROLE_CHANGED",
        user_id=actor["id"],
        user_name=actor["user_name"],
        success=True,
        details=f"Target user @{user['user_name']} (id={user['id']}) role={role_row['name']}",
    )
    return jsonify({"user": user})


@bp.post("/users/<int:user_id>/reset-password")
@admin_required
def admin_reset_password(user_id: int):
    actor = get_current_user()
    data = request.get_json(silent=True) or {}
    new_password = data.get("new_password") or ""
    if not new_password:
        raise AppError("new_password is required.")

    new_hash = prepare_password(new_password)
    db = get_db()
    with db.transaction() as cur:
        cur.execute(
            """
            UPDATE app_user
               SET password_hash = %s,
                   token_version = token_version + 1
             WHERE id = %s
            RETURNING id, user_name;
            """,
            (new_hash, user_id),
        )
        row = cur.fetchone()
        if not row:
            raise AppError("User not found.", status_code=404)

    log_security_event(
        "ADMIN_PASSWORD_RESET",
        user_id=actor["id"],
        user_name=actor["user_name"],
        success=True,
        details=f"Reset password for @{row['user_name']} (id={row['id']})",
    )
    return jsonify({"ok": True})


@bp.get("/audit-logs")
@admin_required
def list_audit_logs():
    page = max(1, parse_optional_int(request.args.get("page"), "page") or 1)
    page_size = parse_optional_int(request.args.get("page_size"), "page_size") or 50
    page_size = max(1, min(page_size, 200))
    offset = (page - 1) * page_size

    clauses = []
    params = []
    event_type = clean_text(request.args.get("event_type"), max_len=50)
    if event_type:
        clauses.append("event_type = %s")
        params.append(event_type.upper())
    user_name = clean_text(request.args.get("user_name"), max_len=80)
    if user_name:
        clauses.append("COALESCE(user_name, '') ILIKE %s")
        params.append(f"%{user_name}%")

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    db = get_db()
    with db.cursor() as cur:
        cur.execute(f"SELECT COUNT(*)::INT AS total FROM security_audit_log {where_sql};", tuple(params))
        total = cur.fetchone()["total"]

        cur.execute(
            f"""
            SELECT id, event_type, user_id, user_name, ip_address, user_agent,
                   success, details, created_at, created_at_jalali
              FROM security_audit_log
            {where_sql}
             ORDER BY created_at DESC, id DESC
             LIMIT %s OFFSET %s;
            """,
            tuple(params + [page_size, offset]),
        )
        logs = [dict(r) for r in cur.fetchall()]

    return jsonify({
        "logs": logs,
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": max(1, math.ceil(total / page_size)),
    })
