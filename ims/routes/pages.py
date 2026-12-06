"""HTML page routes for the Inventory Management System."""

from pathlib import Path
from flask import Blueprint, current_app, make_response, redirect, render_template, send_file, url_for
from ims.auth import admin_required, get_current_user, login_required, privileged_ops_required
from ims.branding import render_brand_css

bp = Blueprint("pages", __name__)


@bp.get("/brand/theme.css")
def brand_theme_css():
    css_body = render_brand_css(current_app.config.get("BRANDING") or {})
    resp = make_response(css_body)
    resp.headers["Content-Type"] = "text/css; charset=utf-8"
    resp.headers["Cache-Control"] = "public, max-age=300"
    return resp


@bp.get("/brand/logo")
def brand_logo():
    brand = current_app.config.get("BRANDING") or {}
    custom_path = brand.get("logo_path")
    if custom_path and Path(custom_path).is_file():
        return send_file(
            custom_path,
            mimetype=brand.get("logo_mimetype", "image/jpeg"),
            max_age=3600,
        )
    default_logo = Path(current_app.static_folder) / "img" / "logo.jpg"
    return send_file(default_logo, mimetype="image/jpeg", max_age=3600)


@bp.get("/login")
def login():
    if get_current_user() is not None:
        return redirect(url_for("pages.dashboard"))
    return render_template("login.html", active_page="login")


@bp.get("/")
@login_required
def dashboard():
    return render_template("dashboard.html", active_page="dashboard")


@bp.get("/inventory")
@login_required
def inventory():
    return render_template("inventory.html", active_page="inventory")


@bp.get("/transactions/new")
@login_required
def new_transaction():
    return render_template("new_transaction.html", active_page="new_transaction")


@bp.get("/bom")
@login_required
def bom():
    return render_template("bom.html", active_page="bom")


@bp.get("/transactions")
@login_required
def transactions():
    return render_template("transactions.html", active_page="transactions")


@bp.get("/reports")
@login_required
def reports():
    return render_template("reports.html", active_page="reports")


@bp.get("/excel")
@privileged_ops_required
def excel():
    return render_template("excel.html", active_page="excel")


@bp.get("/users")
@admin_required
def users():
    return render_template("users.html", active_page="users")


@bp.get("/spec-templates")
@admin_required
def spec_templates():
    return render_template("spec_templates.html", active_page="spec_templates")


@bp.get("/settings")
@login_required
def settings():
    return render_template("settings.html", active_page="settings")
