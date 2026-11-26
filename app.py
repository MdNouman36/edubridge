import os
import secrets
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from authlib.integrations.flask_client import OAuth
from dotenv import load_dotenv
from flask import Flask, g, render_template, request
from sqlalchemy import event
from sqlalchemy.engine import Engine

# Load the project-local .env before Config is imported, independent of the
# directory from which Flask is started. Flask's reloader can inherit empty
# variables from an earlier process; discard only those empty values so the
# project file can supply them. Non-empty environment values still take priority.
PROJECT_ENV_FILE = Path(__file__).resolve().with_name(".env")


def _load_project_environment(env_file=PROJECT_ENV_FILE):
    for key in (
        "GOOGLE_CLIENT_ID", "GOOGLE_CLIENT_SECRET", "GEMINI_API_KEY", "GEMINI_MODEL",
        "AI_TIMEOUT_SECONDS", "AI_REQUESTS_PER_MINUTE",
    ):
        if not os.environ.get(key, "").strip():
            os.environ.pop(key, None)
    load_dotenv(dotenv_path=env_file, override=False)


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
    from routes.main import main_bp
    from routes.student_workflow import student_workflow_bp
    from routes.workspace import workspace_bp

    app.register_blueprint(main_bp)
    app.register_blueprint(auth_bp)
    app.register_blueprint(student_workflow_bp)
    app.register_blueprint(assistant_bp)
    app.register_blueprint(workspace_bp)

    @app.before_request
    def load_signed_in_user():
        from flask import session
        from models import User

        user_id = session.get("user_id")
        g.current_user = db.session.get(User, user_id) if user_id else None
        if user_id and g.current_user is None:
            session.clear()

    @app.after_request
    def set_response_security_headers(response):
        response.headers.setdefault("X-Content-Type-Options", "nosniff")
        response.headers.setdefault("X-Frame-Options", "DENY")
        response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
        response.headers.setdefault("X-Permitted-Cross-Domain-Policies", "none")
        response.headers.setdefault(
            "Permissions-Policy",
            "camera=(), microphone=(), geolocation=()",
        )
        if getattr(g, "current_user", None) is not None and request.endpoint != "static":
            response.headers["Cache-Control"] = "private, no-store"
            response.vary.add("Cookie")
        return response

    @app.context_processor
    def inject_navigation_state():
        from flask import session

        if "csrf_token" not in session:
            session["csrf_token"] = secrets.token_urlsafe(32)
        return {
            "current_user": getattr(g, "current_user", None),
            "current_year": datetime.now(ZoneInfo("Asia/Kolkata")).year,
            "csrf_token": lambda: session["csrf_token"],
        }

    @app.errorhandler(404)
    def not_found(_error):
        return render_template("errors/404.html"), 404

    @app.errorhandler(500)
    def server_error(_error):
        db.session.rollback()
        return render_template("errors/500.html"), 500

    with app.app_context():
        db.create_all()
        from services.application_migration import migrate_application_tracker_schema
        migrate_application_tracker_schema(db.engine)
        from services.privacy_migration import migrate_privacy_consent_schema
        migrate_privacy_consent_schema(db.engine)
        from services.scholarship_service import sync_catalog
        sync_catalog()

    return app


app = create_app()


if __name__ == "__main__":
    app.run(debug=os.getenv("FLASK_DEBUG", "false").lower() == "true")
