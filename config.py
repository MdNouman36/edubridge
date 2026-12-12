import os
import secrets
import warnings
from datetime import timedelta


class Config:
    APP_ENV = os.getenv("APP_ENV", "development").strip().lower()

    SECRET_KEY = os.getenv("SECRET_KEY")

    if not SECRET_KEY and APP_ENV != "production":
        # Temporary key for local development only.
        SECRET_KEY = secrets.token_hex(32)
        warnings.warn(
            "SECRET_KEY is not set. A temporary key was generated; "
            "configure .env before using authenticated sessions.",
            stacklevel=2,
        )

    SQLALCHEMY_DATABASE_URI = os.getenv("DATABASE_URL") or "sqlite:///edubridge.sqlite3"
    SQLALCHEMY_TRACK_MODIFICATIONS = False
    PERMANENT_SESSION_LIFETIME = timedelta(days=7)
    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = os.getenv("COOKIE_SECURE", "false").lower() == "true"

    GOOGLE_CLIENT_ID = os.getenv("GOOGLE_CLIENT_ID", "").strip() or None
    GOOGLE_CLIENT_SECRET = os.getenv("GOOGLE_CLIENT_SECRET", "").strip() or None

    # Admin access is granted only to authenticated accounts whose verified
    # Google email is listed here. An empty allowlist intentionally grants none.
    ADMIN_EMAILS = tuple(
        email.strip().casefold()
        for email in os.getenv("ADMIN_EMAILS", "").split(",")
        if email.strip()
    )

    GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip() or None
    GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip()

    AUTH_EMAIL_BACKEND = os.getenv(
        "AUTH_EMAIL_BACKEND",
        "smtp",
    ).strip().lower()
    AUTH_PUBLIC_BASE_URL = (
        os.getenv("AUTH_PUBLIC_BASE_URL", "").strip().rstrip("/")
        or ("http://127.0.0.1:5001" if APP_ENV != "production" else None)
    )
    RESEND_API_KEY = os.getenv("RESEND_API_KEY", "").strip() or None
    RESEND_FROM_ADDRESS = os.getenv("RESEND_FROM_ADDRESS", "").strip() or None
    SMTP_HOST = os.getenv("SMTP_HOST", "smtp.gmail.com").strip() or None
    try:
        SMTP_PORT = min(65535, max(1, int(os.getenv("SMTP_PORT", "587"))))
    except ValueError:
        SMTP_PORT = 587
    SMTP_USERNAME = os.getenv("SMTP_USERNAME", "").strip() or None
    SMTP_PASSWORD = os.getenv("SMTP_PASSWORD", "") or None
    SMTP_FROM_ADDRESS = os.getenv("SMTP_FROM_ADDRESS", "").strip() or None
    SMTP_USE_TLS = os.getenv("SMTP_USE_TLS", "true").strip().lower() == "true"
    SMTP_USE_SSL = os.getenv("SMTP_USE_SSL", "false").strip().lower() == "true"
    USE_LOCAL_EMAIL_CAPTURE = os.getenv("EDUBRIDGE_USE_LOCAL_EMAIL_CAPTURE", "").strip().lower() in {"1", "true", "yes"}
    if USE_LOCAL_EMAIL_CAPTURE and AUTH_EMAIL_BACKEND == "smtp":
        if APP_ENV not in {"development", "testing"}:
            raise RuntimeError("Local email capture is available only in development or testing.")
        # Use the normal SMTP adapter against a loopback-only capture server.
        # This override is opt-in and does not require changing the project .env.
        AUTH_EMAIL_BACKEND = "smtp"
        SMTP_HOST = "127.0.0.1"
        SMTP_PORT = 1025
        SMTP_USERNAME = None
        SMTP_PASSWORD = None
        SMTP_FROM_ADDRESS = "edubridge@localhost"
        SMTP_USE_TLS = False
        SMTP_USE_SSL = False
    try:
        SMTP_TIMEOUT_SECONDS = min(30, max(3, int(os.getenv("SMTP_TIMEOUT_SECONDS", "20"))))
    except ValueError:
        SMTP_TIMEOUT_SECONDS = 20
    try:
        AUTH_EMAIL_TIMEOUT_SECONDS = min(
            30,
            max(3, int(os.getenv("AUTH_EMAIL_TIMEOUT_SECONDS", str(SMTP_TIMEOUT_SECONDS)))),
        )
    except ValueError:
        AUTH_EMAIL_TIMEOUT_SECONDS = SMTP_TIMEOUT_SECONDS

    AUTH_VERIFICATION_TOKEN_MINUTES = 60 * 24
    AUTH_RESET_TOKEN_MINUTES = 30
    AUTH_LOGIN_WINDOW_SECONDS = 900
    AUTH_LOGIN_ACCOUNT_LIMIT = 10
    AUTH_LOGIN_IP_LIMIT = 60
    AUTH_REGISTER_WINDOW_SECONDS = 3600
    AUTH_REGISTER_EMAIL_LIMIT = 4
    AUTH_REGISTER_IP_LIMIT = 10
    AUTH_RESET_WINDOW_SECONDS = 3600
    AUTH_RESET_ACCOUNT_LIMIT = 4
    AUTH_RESET_IP_LIMIT = 12
    AUTH_VERIFY_WINDOW_SECONDS = 3600
    AUTH_VERIFY_ACCOUNT_LIMIT = 5
    AUTH_VERIFY_IP_LIMIT = 20
    try:
        AI_TIMEOUT_SECONDS = min(60, max(5, int(os.getenv("AI_TIMEOUT_SECONDS", "30"))))
    except ValueError:
        AI_TIMEOUT_SECONDS = 30
    try:
        AI_REQUESTS_PER_MINUTE = min(30, max(1, int(os.getenv("AI_REQUESTS_PER_MINUTE", "8"))))
    except ValueError:
        AI_REQUESTS_PER_MINUTE = 8
