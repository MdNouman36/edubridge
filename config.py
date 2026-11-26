import os
import secrets
import warnings
from datetime import timedelta


class Config:
    SECRET_KEY = os.getenv("SECRET_KEY")
    if not SECRET_KEY:
        # A fresh local-only key keeps the public pages usable before setup.
        # Add SECRET_KEY to .env for sessions that should survive restarts.
        SECRET_KEY = secrets.token_hex(32)
        warnings.warn(
            "SECRET_KEY is not set. A temporary key was generated; configure .env "
            "before using authenticated sessions.",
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

    GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip() or None
    GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip()
    try:
        AI_TIMEOUT_SECONDS = min(60, max(5, int(os.getenv("AI_TIMEOUT_SECONDS", "30"))))
    except ValueError:
        AI_TIMEOUT_SECONDS = 30
    try:
        AI_REQUESTS_PER_MINUTE = min(30, max(1, int(os.getenv("AI_REQUESTS_PER_MINUTE", "8"))))
    except ValueError:
        AI_REQUESTS_PER_MINUTE = 8
