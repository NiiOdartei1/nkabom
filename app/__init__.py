import os
from importlib import import_module

from flask import Flask, jsonify, redirect, request, url_for
from flask_login import current_user
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from werkzeug.middleware.proxy_fix import ProxyFix

from app.config import CONFIG_BY_NAME, PROJECT_ROOT, normalize_database_uri
from app.extensions import csrf, db, login_manager, migrate


def create_app(config=None):
    app = Flask(__name__)

    if isinstance(config, dict):
        config_values = dict(config)
        config_name = config_values.pop("ENV", os.environ.get("FLASK_ENV", "development"))
        config_class = _configuration_class(config_name)
        app.config.from_object(config_class)
        app.config.update(config_values)
    else:
        config_name = os.environ.get("FLASK_ENV", "development")
        config_class = _configuration_class(config_name)
        app.config.from_object(config_class)
        if config:
            app.config.from_object(config)

    app.config.setdefault("ENV", config_name)
    if app.config.get("SQLALCHEMY_DATABASE_URI"):
        app.config["SQLALCHEMY_DATABASE_URI"] = normalize_database_uri(
            app.config["SQLALCHEMY_DATABASE_URI"]
        )

    if config_name == "development":
        config_class.validate(app.config)
    elif config_name == "production":
        config_class.validate(app.config)
        app.wsgi_app = ProxyFix(
            app.wsgi_app,
            x_for=1,
            x_proto=1,
            x_host=1,
            x_port=1,
        )

    db.init_app(app)
    migrate.init_app(app, db, directory=str(PROJECT_ROOT / "migrations"))
    login_manager.init_app(app)
    csrf.init_app(app)

    from app.admin.cli import admin_cli

    app.cli.add_command(admin_cli)

    login_manager.login_view = "auth.login"
    login_manager.session_protection = "strong"

    @login_manager.unauthorized_handler
    def handle_unauthorized():
        if request.path.startswith("/api/"):
            return jsonify(
                error={"code": "AUTHENTICATION_REQUIRED", "message": "Sign in to continue."}
            ), 401
        return redirect(url_for("auth.login", next=request.full_path))

    @login_manager.user_loader
    def load_user(user_id):
        from app.models.identity import Administrator, User

        try:
            if user_id.startswith("admin:"):
                _, raw_id, raw_auth_version = user_id.split(":", 2)
                administrator = db.session.get(Administrator, int(raw_id))
                auth_version = int(raw_auth_version)
                if (
                    administrator is None
                    or administrator.auth_version != auth_version
                    or not administrator.is_active
                ):
                    return None
                return administrator
            user_pk, auth_version = (int(part) for part in user_id.split(":", 1))
        except (AttributeError, TypeError, ValueError):
            return None
        user = db.session.get(User, user_pk)
        if (
            user is None
            or user.auth_version != auth_version
            or not user.is_active
        ):
            return None
        from app.auth.services import user_session_is_allowed

        if not user_session_is_allowed(user):
            return None
        return user

    @login_manager.request_loader
    def load_user_from_request(req):
        auth_header = req.headers.get("Authorization", "")
        if auth_header and auth_header.lower().startswith("bearer "):
            token = auth_header.split()[1].strip()
            from app.auth.services import AuthError
            from app.mobile_auth.services import verify_access_token

            try:
                user, session = verify_access_token(token)
                req.mobile_session = session
                req.is_bearer_authenticated = True
                return user
            except AuthError:
                return None
        return None

    @app.before_request
    def bypass_csrf_for_bearer_requests():
        # Exempt API requests authenticated via Bearer token (no web cookies present) from CSRF checks
        auth_header = request.headers.get("Authorization", "")
        if auth_header and auth_header.lower().startswith("bearer ") and "session" not in request.cookies:
            # Set Flask-WTF CSRF valid flag if present
            setattr(request, "csrf_valid", True)

    @app.before_request
    def isolate_administrator_sessions():
        from app.models.identity import Administrator

        if not current_user.is_authenticated or not isinstance(
            current_user._get_current_object(), Administrator
        ):
            return None

        path = request.path
        allowed = (
            path == "/admin"
            or path.startswith("/admin/")
            or path == "/health"
            or path == "/favicon.ico"
            or path.startswith("/api/v1/admin/")
            or path.startswith("/api/v1/feed/moderation/")
        )
        if allowed:
            return None
        if path.startswith("/api/"):
            return jsonify(
                error={
                    "code": "ADMIN_SESSION_NOT_ALLOWED",
                    "message": "Use the administrator portal for this account.",
                }
            ), 403
        return redirect(url_for("admin.dashboard"))

    if app.config.get("EMAIL_PROVIDER") is not None:
        app.extensions["email_provider"] = app.config["EMAIL_PROVIDER"]
    if app.config.get("MEDIA_STORAGE") is not None:
        app.extensions["media_storage"] = app.config["MEDIA_STORAGE"]

    @app.after_request
    def add_deployment_security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
        response.headers.setdefault(
            "Referrer-Policy",
            "strict-origin-when-cross-origin",
        )
        if app.config.get("ENV") == "production":
            response.headers.setdefault(
                "Strict-Transport-Security",
                "max-age=31536000; includeSubDomains",
            )
        return response

    import_module("app.models")
    from app.database import register_database_cli

    register_database_cli(app)

    register_blueprints(app)
    register_routes(app)

    @app.context_processor
    def inject_navigation_counts():
        from app.models.identity import Administrator

        if not current_user.is_authenticated or isinstance(
            current_user._get_current_object(), Administrator
        ):
            return {"nav_unread_notifications": 0}
        from app.services.notification_service import unread_notification_count

        return {"nav_unread_notifications": unread_notification_count(current_user)}

    return app


def _configuration_class(config_name):
    if not isinstance(config_name, str) or config_name not in CONFIG_BY_NAME:
        options = ", ".join(sorted(CONFIG_BY_NAME))
        raise RuntimeError(
            f"Unknown application environment {config_name!r}. Choose one of: {options}."
        )
    return CONFIG_BY_NAME[config_name]


def register_blueprints(app):
    from app.mobile_auth import mobile_auth_bp
    from app.public import public_bp

    app.register_blueprint(public_bp)
    app.register_blueprint(mobile_auth_bp)
    csrf.exempt(mobile_auth_bp)

    blueprint_modules = (
        ("app.auth", "auth_bp"),
        ("app.profiles", "profiles_bp"),
        ("app.feed", "feed_bp"),
        ("app.network", "network_bp"),
        ("app.companies", "companies_bp"),
        ("app.jobs", "jobs_bp"),
        ("app.applications", "applications_bp"),
        ("app.messaging", "messaging_bp"),
        ("app.notifications", "notifications_bp"),
        ("app.recommendations", "recommendations_bp"),
        ("app.search", "search_bp"),
        ("app.admin", "admin_bp"),
    )

    for module_name, attribute_name in blueprint_modules:
        module = import_module(module_name)
        blueprint = getattr(module, attribute_name, None)
        if blueprint is not None:
            app.register_blueprint(blueprint)


def register_routes(app):
    @app.get("/health")
    def health():
        try:
            db.session.execute(text("SELECT 1"))
            db.session.rollback()
            return jsonify(status="ok", database="connected"), 200
        except SQLAlchemyError as error:
            app.logger.error(
                "Database health check failed (%s).",
                type(error).__name__,
            )
            db.session.rollback()
            return jsonify(status="degraded", database="unavailable"), 503
