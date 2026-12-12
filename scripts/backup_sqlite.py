"""Create and verify a SQLite backup without starting or migrating the app."""

import json
import os
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from dotenv import load_dotenv
from sqlalchemy.engine import make_url


PROJECT_ROOT = Path(__file__).resolve().parents[1]
INSTANCE_DIR = PROJECT_ROOT / "instance"
BACKUP_DIR = PROJECT_ROOT / "backups"
MANIFEST_PATH = BACKUP_DIR / "backup_manifest.json"
RETENTION_DAYS = 30


def configured_database_path():
    load_dotenv(dotenv_path=PROJECT_ROOT / ".env", override=False)
    uri = os.environ.get("DATABASE_URL") or "sqlite:///edubridge.sqlite3"
    url = make_url(uri)
    if url.drivername.split("+", 1)[0] != "sqlite":
        raise RuntimeError("The backup utility supports the configured SQLite database only.")
    if not url.database or url.database == ":memory:":
        raise RuntimeError("The configured database is not a persistent SQLite file.")
    path = Path(url.database)
    return (path if path.is_absolute() else INSTANCE_DIR / path).resolve()


def _write_manifest(payload):
    temporary = MANIFEST_PATH.with_suffix(".json.tmp")
    temporary.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    os.chmod(temporary, 0o600)
    temporary.replace(MANIFEST_PATH)
    os.chmod(MANIFEST_PATH, 0o600)


def main():
    database = configured_database_path()
    if not database.is_file():
        raise SystemExit(f"Database file not found: {database}")

    BACKUP_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(BACKUP_DIR, 0o700)
    created_at = datetime.now(timezone.utc)
    timestamp = created_at.strftime("%Y%m%dT%H%M%SZ")
    destination = BACKUP_DIR / f"edubridge_{timestamp}.sqlite3"

    try:
        with sqlite3.connect(database, timeout=30) as source:
            with sqlite3.connect(destination, timeout=30) as target:
                source.backup(target)
        os.chmod(destination, 0o600)

        with sqlite3.connect(destination, timeout=30) as check:
            integrity = check.execute("PRAGMA quick_check").fetchone()[0]
            foreign_key_errors = check.execute("PRAGMA foreign_key_check").fetchall()
        if integrity != "ok" or foreign_key_errors:
            raise RuntimeError(
                f"Verification failed: {integrity}; foreign key errors: {len(foreign_key_errors)}"
            )

        cutoff = created_at - timedelta(days=RETENTION_DAYS)
        for old_backup in BACKUP_DIR.glob("edubridge_*.sqlite3"):
            if old_backup == destination:
                continue
            modified = datetime.fromtimestamp(old_backup.stat().st_mtime, timezone.utc)
            if modified < cutoff:
                old_backup.unlink()

        _write_manifest({
            "created_at_utc": created_at.isoformat(),
            "file": destination.name,
            "bytes": destination.stat().st_size,
            "quick_check": integrity,
            "foreign_key_errors": len(foreign_key_errors),
        })
    except Exception:
        destination.unlink(missing_ok=True)
        raise

    print(f"Source database: {database}")
    print(f"Backup created and verified: {destination}")
    print("Integrity check: OK")
    print("Foreign key check: OK")
    print(f"Retention policy: {RETENTION_DAYS} days")


if __name__ == "__main__":
    main()
