
import os
import secrets
import sys
import click
import sqlite3
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from authlib.integrations.flask_client import OAuth
from dotenv import load_dotenv
from flask import Flask, current_app, flash, g, render_template, request, session
from sqlalchemy import event
from sqlalchemy.engine import Engine

# When launched with ``python app.py``, route modules that import ``app.oauth``
# must resolve this running module rather than import a second copy as ``app``.
if __name__ == "__main__":
    sys.modules.setdefault("app", sys.modules[__name__])

# Load the project-local .env before Config is imported, independent of the
# directory from which Flask is started.
PROJECT_ENV_FILE = Path(__file__).resolve().with_name(".env")


def _load_project_environment(env_file=PROJECT_ENV_FILE):
    for key in (
        "GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "GEMINI_API_KEY", "GEMINI_MODEL",
        "AI_TIMEOUT_SECONDS", "AI_REQUESTS_PER_MINUTE", "ADMIN_EMAILS",
        "AUTH_EMAIL_BACKEND", "AUTH_PUBLIC_BASE_URL", "SMTP_HOST", "SMTP_USERNAME", "SMTP_PASSWORD",
        "SMTP_FROM_ADDRESS", "SMTP_PORT", "SMTP_USE_TLS", "SMTP_USE_SSL",
        "SMTP_TIMEOUT_SECONDS",
    ):
        if not os.environ.get(key, "").strip():
            os.environ.pop(key, None)
    load_dotenv(dotenv_path=env_file, override=False)


if os.getenv("EDUBRIDGE_SKIP_DOTENV") != "1":
    _load_project_environment()

from config import Config
from extensions import db

oauth = OAuth()


@event.listens_for(Engine, "connect")
def enable_sqlite_foreign_keys(connection, _record):
    if connection.__class__.__module__ == "sqlite3":
        cursor = connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()


def create_app(test_config=None):
    # Vercel's deployment directory is read-only.
    # Use its writable temporary directory for Flask instance files.
    if os.getenv("VERCEL") == "1" or os.getenv("VERCEL_ENV"):
        app = Flask(
            __name__,
            instance_relative_config=True,
            instance_path="/tmp/edubridge-instance",
        )
    else:
        app = Flask(__name__, instance_relative_config=True)

    app.config.from_object(Config)

    if test_config:
        app.config.update(test_config)

    if app.config.get("APP_ENV") == "production":
        if not app.config.get("SECRET_KEY"):
            raise RuntimeError(
                "SECRET_KEY must be configured in production."
            )

        if not app.config.get("SESSION_COOKIE_SECURE"):
            raise RuntimeError(
                "COOKIE_SECURE must be true in production."
            )

    os.makedirs(app.instance_path, exist_ok=True)

    db.init_app(app)
    oauth.init_app(app)

    oauth.register(
        name="google",
        client_id=app.config.get("GOOGLE_CLIENT_ID"),
        client_secret=app.config.get("GOOGLE_CLIENT_SECRET"),
        server_metadata_url="https://accounts.google.com/.well-known/openid-configuration",
        client_kwargs={"scope": "openid email profile"},
    )

    from routes.auth import auth_bp
    from routes.assistant import assistant_bp
    from routes.admin import admin_bp
    from routes.main import main_bp
    from routes.student_workflow import student_workflow_bp
    from routes.workspace import workspace_bp

    app.register_blueprint(main_bp)
    app.register_blueprint(auth_bp)
    app.register_blueprint(student_workflow_bp)
    app.register_blueprint(assistant_bp)
    app.register_blueprint(workspace_bp)
    app.register_blueprint(admin_bp)

    source_options = (
        "all",
        "nsp",
        "karnataka_ssp_postmatric",
        "karnataka_ssp_prematric",
    )

    def run_catalog_command(source, dry_run):
        from services.catalog_automation import run_catalog_sync
        from services.catalog_connectors import SOURCE_REGISTRY

        source_ids = tuple(SOURCE_REGISTRY) if source == "all" else (source,)
        failed = False

        for source_id in source_ids:
            result = run_catalog_sync(source_id, dry_run=dry_run)

            click.echo(
                f"{source_id} ({'dry-run' if dry_run else 'sync'}): "
                f"{result['status']}; "
                f"discovered={result.get('discovered_count', 0)}; "
                f"new={result.get('new_count', 0)}; "
                f"changed={result.get('changed_count', 0)}; "
                f"unchanged={result.get('unchanged_count', 0)}; "
                f"invalid={result.get('invalid_count', 0)}; "
                f"duplicates={result.get('duplicate_count', 0)}; "
                f"proposals={result.get('proposal_count', 0)}"
            )

            failed = failed or result["status"] != "success"

        if failed:
            raise click.ClickException(
                "One or more official scholarship sources could not be synchronized."
            )

    @app.cli.command("catalog-sync-dry-run")
    @click.option(
        "--source",
        type=click.Choice(source_options),
        default="all",
        show_default=True,
    )
    def catalog_sync_dry_run(source):
        """Fetch registered official sources and preview changes without proposals."""
        run_catalog_command(source, dry_run=True)

    @app.cli.command("catalog-sync")
    @click.option(
        "--source",
        type=click.Choice(source_options),
        default="all",
        show_default=True,
    )
    def catalog_sync(source):
        """Fetch registered official sources and queue changes for admin review."""
        run_catalog_command(source, dry_run=False)

    @app.before_request
    def load_signed_in_user():
        from models import User

        user_id = session.get("user_id")
        g.current_user = db.session.get(User, user_id) if user_id else None

        if user_id and g.current_user is None:
            session.clear()
            g.current_user = None

        elif g.current_user is not None:
            session_version = session.get("auth_version")

            if session_version is None and current_app.testing:
                # Existing unit tests create authenticated sessions directly.
                session["auth_version"] = g.current_user.auth_version
                session_version = g.current_user.auth_version

            if session_version != g.current_user.auth_version:
                session.clear()
                g.current_user = None
                flash(
                    "Your session has expired. Please sign in again.",
                    "info",
                )

            elif g.current_user.is_suspended:
                session.clear()
                g.current_user = None
                flash(
                    "This EduBridge account is suspended. "
                    "Contact your college administrator for help.",
                    "error",
                )

    @app.after_request
    def set_response_security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault(
            "Referrer-Policy",
            "strict-origin-when-cross-origin",
        )
        response.headers.setdefault(
            "X-Permitted-Cross-Domain-Policies",
            "none",
        )
        response.headers.setdefault(
            "Permissions-Policy",
            "camera=(), microphone=(), geolocation=()",
        )

        if (
            getattr(g, "current_user", None) is not None
            and request.endpoint != "static"
        ):
            response.headers["Cache-Control"] = "private, no-store"
            response.vary.add("Cookie")

        return response

    @app.context_processor
    def inject_navigation_state():
        from flask import session
        from services.admin_auth import is_admin_user

        if "csrf_token" not in session:
            session["csrf_token"] = secrets.token_urlsafe(32)

        return {
            "current_user": getattr(g, "current_user", None),
            "is_admin": is_admin_user(
                getattr(g, "current_user", None),
                current_app.config.get("ADMIN_EMAILS", ()),
            ),
            "current_year": datetime.now(
                ZoneInfo("Asia/Kolkata")
            ).year,
            "csrf_token": lambda: session["csrf_token"],
        }

    @app.errorhandler(404)
    def not_found(_error):
        return render_template("errors/404.html"), 404

    @app.errorhandler(403)
    def forbidden(_error):
        return render_template("errors/403.html"), 403

    @app.errorhandler(500)
    def server_error(_error):
        db.session.rollback()
        return render_template("errors/500.html"), 500

    with app.app_context():
        from services.admin_control_migration import (
            migrate_admin_control_schema,
            require_verified_backup_if_needed,
        )

        require_verified_backup_if_needed(
            db.engine,
            Path(app.root_path) / "backups" / "backup_manifest.json",
        )

        database_path = db.engine.url.database

        if (
            db.engine.dialect.name == "sqlite"
            and database_path not in (None, ":memory:")
        ):
            persistent_path = Path(database_path).expanduser().resolve()

            if persistent_path.is_file() and persistent_path.stat().st_size:
                from services.auth_v2_migration import auth_v2_schema_ready

                with sqlite3.connect(
                    f"file:{persistent_path}?mode=ro",
                    uri=True,
                ) as check:
                    users_table = check.execute(
                        "SELECT 1 FROM sqlite_master "
                        "WHERE type='table' AND name='users'"
                    ).fetchone()

                    if users_table and not auth_v2_schema_ready(check):
                        raise RuntimeError(
                            "Authentication V2 schema is pending. "
                            "Back up the configured SQLite database, then run "
                            "scripts/migrate_auth_v2.py with explicit "
                            "--database and --backup-manifest paths."
                        )

        db.create_all()

        from services.catalog_automation_migration import (
            migrate_catalog_automation_schema,
        )
        migrate_catalog_automation_schema(db.engine)

        from services.application_migration import (
            migrate_application_tracker_schema,
        )
        migrate_application_tracker_schema(db.engine)

        from services.privacy_migration import (
            migrate_privacy_consent_schema,
        )
        migrate_privacy_consent_schema(db.engine)

        from services.admin_migration import (
            migrate_admin_scholarship_schema,
        )
        migrate_admin_scholarship_schema(db.engine)

        migrate_admin_control_schema(db.engine)

        if os.getenv(
            "EDUBRIDGE_SYNC_CATALOG_ON_STARTUP",
            "true",
        ).lower() == "true":
            from services.scholarship_service import sync_catalog
            sync_catalog()

    return app


class LazyFlaskApplication:
    """WSGI-callable application that avoids database work on test imports."""

    def __init__(self, factory):
        self._factory = factory
        self._application = None

    def _get_application(self):
        if self._application is None:
            self._application = self._factory()
        return self._application

    def __call__(self, environ, start_response):
        return self._get_application()(environ, start_response)

    def __getattr__(self, name):
        return getattr(self._get_application(), name)


# Flask CLI discovers create_app(); WSGI servers can call this object directly.
# Importing helpers such as create_app in tests does not initialize a database.
app = LazyFlaskApplication(create_app)


if __name__ == "__main__":
    configured_base_url = os.getenv(
        "AUTH_PUBLIC_BASE_URL",
        "",
    ).strip()

    try:
        run_port = int(
            os.getenv("PORT")
            or urlsplit(configured_base_url).port
            or 5000
        )
    except ValueError:
        run_port = 5000

    create_app().run(
        host=os.getenv("FLASK_RUN_HOST", "127.0.0.1"),
        port=run_port,
        debug=os.getenv("FLASK_DEBUG", "false").lower() == "true",
    )
