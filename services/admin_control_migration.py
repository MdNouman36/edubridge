"""Additive SQLite schema update for the Admin Control Center."""

from datetime import datetime, timezone
from pathlib import Path

from services.admin_health import read_backup_status


def require_verified_backup_if_needed(engine, manifest_path):
    """Require a verified backup before adding control-center schema to a data file."""
    if engine.dialect.name != "sqlite":
        return True
    database = engine.url.database
    if not database or database == ":memory:":
        return True
    database_path = Path(database)
    if not database_path.is_file() or database_path.stat().st_size == 0:
        return True

    with engine.connect() as connection:
        tables = {
            row[0] for row in connection.exec_driver_sql(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        user_columns = {
            row[1] for row in connection.exec_driver_sql("PRAGMA table_info(users)").fetchall()
        } if "users" in tables else set()
        user_column_info = {
            row[1]: row for row in connection.exec_driver_sql("PRAGMA table_info(users)").fetchall()
        } if "users" in tables else {}
        audit_columns = {
            row[1] for row in connection.exec_driver_sql("PRAGMA table_info(admin_audit_events)").fetchall()
        } if "admin_audit_events" in tables else set()
        proposal_columns = {
            row[1] for row in connection.exec_driver_sql(
                "PRAGMA table_info(scholarship_change_proposals)"
            ).fetchall()
        } if "scholarship_change_proposals" in tables else set()
        token_columns = {
            row[1] for row in connection.exec_driver_sql(
                "PRAGMA table_info(authentication_tokens)"
            ).fetchall()
        } if "authentication_tokens" in tables else set()
        rate_limit_columns = {
            row[1] for row in connection.exec_driver_sql(
                "PRAGMA table_info(auth_rate_limit_buckets)"
            ).fetchall()
        } if "auth_rate_limit_buckets" in tables else set()
        index_names = {
            row[0] for row in connection.exec_driver_sql(
                "SELECT name FROM sqlite_master WHERE type='index'"
            ).fetchall()
        }
        normalized_index = connection.exec_driver_sql(
            "SELECT sql FROM sqlite_master WHERE type='index' AND name='uq_users_email_normalized'"
        ).scalar_one_or_none()
    auth_v2_pending = (
        "password_hash" not in user_columns
        or "email_verified_at" not in user_columns
        or "auth_version" not in user_columns
        or not user_column_info.get("google_sub")
        or bool(user_column_info["google_sub"][3])
        or "authentication_tokens" not in tables
        or not {"id", "user_id", "purpose", "token_hash", "created_at", "expires_at", "used_at"}.issubset(token_columns)
        or "auth_rate_limit_buckets" not in tables
        or not {"id", "action", "key_hash", "window_start", "count"}.issubset(rate_limit_columns)
        or "uq_users_email_normalized" not in index_names
        or not normalized_index
        or "UNIQUE" not in normalized_index.upper()
        or "LOWER(TRIM(EMAIL))" not in normalized_index.upper().replace('"', '')
    )
    schema_pending = (
        "is_suspended" not in user_columns
        or "admin_audit_events" not in tables
        or "actor_email" not in audit_columns
        or "catalog_sync_state" not in tables
        or "scholarship_source_records" not in tables
        or "catalog_sync_runs" not in tables
        or "scholarship_change_proposals" not in tables
        or "duplicate_proposal_ids" not in proposal_columns
        or auth_v2_pending
    )
    if schema_pending:
        backup = read_backup_status(manifest_path)
        try:
            backup_at = datetime.fromisoformat(backup["created_at"]).astimezone(timezone.utc).timestamp()
            data_file_mtime = database_path.stat().st_mtime
            wal_path = Path(str(database_path) + "-wal")
            if wal_path.is_file():
                data_file_mtime = max(data_file_mtime, wal_path.stat().st_mtime)
        except (KeyError, TypeError, ValueError, OSError):
            backup_at = 0
            data_file_mtime = float("inf")
        if backup.get("status") != "verified" or backup_at < data_file_mtime:
            raise RuntimeError(
                "Admin, scholarship automation, and Authentication V2 schema changes require a verified backup newer than the database. "
                "Run .venv/bin/python scripts/backup_sqlite.py, verify its checks, then restart EduBridge."
            )
    return True


def migrate_admin_control_schema(engine):
    """Add account suspension without rebuilding or deleting existing rows."""
    if engine.dialect.name != "sqlite":
        raise RuntimeError("The admin control migration currently supports SQLite only.")

    with engine.begin() as connection:
        columns = {
            row[1]
            for row in connection.exec_driver_sql("PRAGMA table_info(users)").fetchall()
        }
        if not columns:
            raise RuntimeError("Cannot migrate admin controls: users table was not found.")
        if "is_suspended" not in columns:
            connection.exec_driver_sql(
                "ALTER TABLE users ADD COLUMN is_suspended BOOLEAN NOT NULL DEFAULT 0"
            )
        audit_columns = {
            row[1]
            for row in connection.exec_driver_sql("PRAGMA table_info(admin_audit_events)").fetchall()
        }
        if audit_columns and "actor_email" not in audit_columns:
            connection.exec_driver_sql(
                "ALTER TABLE admin_audit_events ADD COLUMN actor_email VARCHAR(320) NOT NULL DEFAULT ''"
            )

    return True
