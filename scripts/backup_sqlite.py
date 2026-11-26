"""Create and verify a SQLite backup using Flask's configured database."""

import os
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app import app, db

PROJECT_ROOT = Path(__file__).resolve().parents[1]
BACKUP_DIR = PROJECT_ROOT / "backups"
RETENTION_DAYS = 30


def main():
    with app.app_context():
        database = Path(db.engine.url.database).resolve()

    if not database.is_file():
        raise SystemExit(f"Database not found: {database}")

    BACKUP_DIR.mkdir(mode=0o700, parents=True, exist_ok=True)
    os.chmod(BACKUP_DIR, 0o700)

    timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    destination = BACKUP_DIR / f"edubridge_{timestamp}.sqlite3"

    try:
        with sqlite3.connect(database) as source:
            with sqlite3.connect(destination) as target:
                source.backup(target)

        os.chmod(destination, 0o600)

        with sqlite3.connect(destination) as check:
            integrity = check.execute("PRAGMA quick_check").fetchone()[0]
            foreign_key_errors = check.execute(
                "PRAGMA foreign_key_check"
            ).fetchall()

        if integrity != "ok" or foreign_key_errors:
            raise RuntimeError(
                f"Verification failed: {integrity}; "
                f"foreign key errors: {len(foreign_key_errors)}"
            )

        cutoff = datetime.now(timezone.utc) - timedelta(days=RETENTION_DAYS)
        for old_backup in BACKUP_DIR.glob("edubridge_*.sqlite3"):
            if old_backup == destination:
                continue
            modified = datetime.fromtimestamp(
                old_backup.stat().st_mtime, timezone.utc
            )
            if modified < cutoff:
                old_backup.unlink()

        print(f"Source database: {database}")
        print(f"Backup created: {destination}")
        print("Integrity check: OK")
        print("Foreign key check: OK")
        print(f"Retention policy: {RETENTION_DAYS} days")

    except Exception:
        destination.unlink(missing_ok=True)
        raise


if __name__ == "__main__":
    main()
