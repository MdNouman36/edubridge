"""Read-only platform health checks and explicitly requested provider tests."""

import json
from pathlib import Path

from flask import current_app
from google import genai
from google.genai import types
from sqlalchemy import text

from extensions import db
from models import CatalogSyncState


def _backup_manifest_path():
    return Path(current_app.root_path) / "backups" / "backup_manifest.json"


def read_backup_status(manifest_path=None):
    path = Path(manifest_path) if manifest_path else _backup_manifest_path()
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
        filename = manifest.get("file")
        if not isinstance(filename, str) or Path(filename).name != filename:
            raise ValueError("invalid backup file entry")
        backup_path = (path.parent / filename).resolve()
        if backup_path.parent != path.parent.resolve() or not backup_path.is_file():
            raise ValueError("backup file is not available")
        expected_size = int(manifest.get("bytes", -1))
        if expected_size <= 0 or backup_path.stat().st_size != expected_size:
            raise ValueError("backup size does not match the verified manifest")
        if manifest.get("quick_check") != "ok" or manifest.get("foreign_key_errors") != 0:
            raise ValueError("backup verification is incomplete")
        return {
            "status": "verified",
            "created_at": manifest.get("created_at_utc"),
            "bytes": expected_size,
            "file_available": True,
        }
    except FileNotFoundError:
        return {"status": "not_recorded", "created_at": None, "bytes": None, "file_available": False}
    except (OSError, ValueError, TypeError, json.JSONDecodeError):
        return {"status": "unavailable", "created_at": None, "bytes": None, "file_available": False}


def collect_system_health():
    database = {"connected": False, "integrity": "not_run", "size_bytes": None}
    try:
        db.session.execute(text("SELECT 1")).scalar_one()
        database["connected"] = True
        if db.engine.dialect.name == "sqlite":
            db_path = db.engine.url.database
            if db_path and db_path != ":memory:":
                path = Path(db_path)
                if path.is_file():
                    database["size_bytes"] = path.stat().st_size
    except Exception as error:
        current_app.logger.error("Admin health database check failed (exception=%s).", type(error).__name__)
        db.session.rollback()

    try:
        sync = db.session.get(CatalogSyncState, 1)
    except Exception as error:
        current_app.logger.error("Admin catalog status read failed (exception=%s).", type(error).__name__)
        db.session.rollback()
        sync = None
    catalog = {
        "status": sync.last_status if sync else "not_recorded",
        "last_attempt_at": sync.last_attempt_at if sync else None,
        "last_success_at": sync.last_success_at if sync else None,
        "record_count": sync.record_count if sync else None,
        "error_code": sync.error_code if sync and sync.last_status == "failure" else None,
    }
    config = current_app.config
    return {
        "database": database,
        "backup": read_backup_status(),
        "catalog": catalog,
        "oauth": {
            "configured": bool(config.get("GOOGLE_CLIENT_ID") and config.get("GOOGLE_CLIENT_SECRET")),
        },
        "gemini": {
            "configured": bool(str(config.get("GEMINI_API_KEY") or "").strip()),
            "model": str(config.get("GEMINI_MODEL") or "").strip() or "Not configured",
            "availability": "not_tested",
        },
        "error_monitoring": "not_configured",
    }


def run_sqlite_integrity_check():
    if db.engine.dialect.name != "sqlite":
        return {"status": "unsupported", "foreign_key_errors": None}
    with db.engine.connect() as connection:
        integrity = connection.exec_driver_sql("PRAGMA quick_check").scalar_one()
        foreign_keys = connection.exec_driver_sql("PRAGMA foreign_key_check").fetchall()
    return {
        "status": "ok" if integrity == "ok" and not foreign_keys else "failed",
        "foreign_key_errors": len(foreign_keys),
    }


def test_gemini_connection(config):
    """Make one small live request with no student context; call only on explicit POST."""
    api_key = str(config.get("GEMINI_API_KEY") or "").strip()
    model = str(config.get("GEMINI_MODEL") or "").strip()
    if not api_key or not model:
        return {"status": "not_configured"}
    try:
        timeout_seconds = max(5, min(int(config.get("AI_TIMEOUT_SECONDS", 30)), 60))
    except (TypeError, ValueError):
        timeout_seconds = 30
    client = None
    try:
        client = genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(
                timeout=timeout_seconds * 1000,
                retry_options=types.HttpRetryOptions(attempts=1),
            ),
        )
        response = client.models.generate_content(
            model=model,
            contents="Respond with OK.",
            config=types.GenerateContentConfig(max_output_tokens=8),
        )
        if not getattr(response, "text", None):
            return {"status": "failed", "error_code": "EmptyResponse"}
        return {"status": "available"}
    except Exception as error:
        current_app.logger.warning("Admin Gemini health test failed (exception=%s).", type(error).__name__)
        return {"status": "failed", "error_code": type(error).__name__[:80]}
    finally:
        if client is not None:
            close = getattr(client, "close", None)
            if callable(close):
                try:
                    close()
                except Exception as error:
                    current_app.logger.warning(
                        "Gemini health-test client cleanup failed (exception=%s).",
                        type(error).__name__,
                    )
