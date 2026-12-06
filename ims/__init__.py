"""Flask application factory for the Inventory Management System (IMS)."""

from datetime import date, datetime
from decimal import Decimal
from flask import Flask, jsonify, request
from flask.json.provider import DefaultJSONProvider
from werkzeug.exceptions import HTTPException
from werkzeug.middleware.proxy_fix import ProxyFix
from ims.auth import get_current_user
from ims.config import build_flask_config
from ims.db import AppError, Database
from ims.security import (
    LoginRateLimiter,
    apply_security_headers,
    configure_security_file_logger,
    enforce_csrf_protection,
    get_csrf_token,
)


class ImsJsonProvider(DefaultJSONProvider):
    """Serialize Decimal and datetime cleanly for API JSON responses."""

    @staticmethod
    def default(obj):
        if isinstance(obj, Decimal):
            return float(obj)
        if isinstance(obj, (datetime, date)):
            return obj.isoformat()
        return DefaultJSONProvider.default(obj)


def create_app(test_config: dict | None = None) -> Flask:
    """Create and configure the IMS Flask application."""
    app = Flask(
        __name__,
        template_folder="templates",
        static_folder="static",
    )
    app.json = ImsJsonProvider(app)

    cfg = build_flask_config(test_config)
    app.config.update(cfg)

    proxy_count = int(app.config.get("TRUSTED_PROXY_COUNT", 0))
    if proxy_count > 0:
        app.wsgi_app = ProxyFix(
            app.wsgi_app,
            x_for=proxy_count,
            x_proto=proxy_count,
            x_host=proxy_count,
            x_prefix=proxy_count,
        )

    db = Database(
        app.config["DB_CONFIG"],
        minconn=int(app.config.get("DB_POOL_MIN", 2)),
        maxconn=int(app.config.get("DB_POOL_MAX", 20)),
    )
    app.extensions["db"] = db
    app.extensions["login_limiter"] = LoginRateLimiter()
    configure_security_file_logger(
        app.config["LOG_DIR"],
        log_to_stdout=bool(app.config.get("LOG_TO_STDOUT", False)),
    )

    @app.context_processor
    def inject_globals():
        return {
            "current_user": get_current_user(),
            "csrf_token": get_csrf_token(),
            "brand": app.config["BRANDING"],
        }

    @app.get("/api/health")
    def health_check():
        try:
            with db.cursor() as cur:
                cur.execute("SELECT 1;")
                cur.fetchone()
        except Exception:
            return jsonify({"status": "unavailable", "code": "db_unreachable"}), 503
        return jsonify({"status": "ok"}), 200

    app.before_request(enforce_csrf_protection)
    app.after_request(apply_security_headers)

    @app.errorhandler(AppError)
    def handle_app_error(exc: AppError):
        payload = {"error": exc.message, "code": exc.code}
        if exc.details is not None:
            payload["details"] = exc.details
        return jsonify(payload), exc.status_code

    @app.errorhandler(HTTPException)
    def handle_http_exception(exc: HTTPException):
        if request.path.startswith("/api/"):
            return jsonify({"error": exc.description, "code": exc.name.lower().replace(" ", "_")}), exc.code
        return exc

    @app.errorhandler(Exception)
    def handle_unexpected_error(exc: Exception):
        app.logger.exception("Unhandled error during request %s", request.path)
        if request.path.startswith("/api/"):
            return jsonify({
                "error": "An unexpected internal server error occurred.",
                "code": "internal_error",
            }), 500
        return "Internal Server Error", 500

    from ims.routes import (
        api_auth,
        api_bom,
        api_categories,
        api_dashboard,
        api_export,
        api_import,
        api_items,
        api_spec_templates,
        api_transactions,
        pages,
    )

    app.register_blueprint(pages.bp)
    app.register_blueprint(api_auth.bp)
    app.register_blueprint(api_categories.bp)
    app.register_blueprint(api_items.bp)
    app.register_blueprint(api_transactions.bp)
    app.register_blueprint(api_dashboard.bp)
    app.register_blueprint(api_import.bp)
    app.register_blueprint(api_bom.bp)
    app.register_blueprint(api_export.bp)
    app.register_blueprint(api_spec_templates.bp)

    return app
