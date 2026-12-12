"""Explicit Authentication V2 SQLite migration; never loads project .env."""

import argparse
from pathlib import Path
import sqlite3
import sys

from sqlalchemy import URL, create_engine

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))

from services.admin_control_migration import require_verified_backup_if_needed
from services.auth_v2_migration import migrate_auth_v2_database


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", required=True, help="Exact SQLite database file to migrate")
    parser.add_argument("--backup-manifest", required=True, help="Verified backup manifest for that database")
    args = parser.parse_args()

    database = Path(args.database).expanduser().resolve()
    manifest = Path(args.backup_manifest).expanduser().resolve()
    if not database.is_file():
        parser.error("database file does not exist")
    if not manifest.is_file():
        parser.error("verified backup manifest does not exist")

    engine = create_engine(URL.create("sqlite", database=str(database)))
    try:
        require_verified_backup_if_needed(engine, manifest)
    finally:
        engine.dispose()

    migrate_auth_v2_database(database)
    with sqlite3.connect(f"file:{database}?mode=ro", uri=True) as check:
        print("Authentication V2 migration: complete")
        print("SQLite quick_check:", check.execute("PRAGMA quick_check").fetchone()[0])
        print("Foreign-key violations:", len(check.execute("PRAGMA foreign_key_check").fetchall()))
        for table in ("users", "student_profiles", "assistant_conversations", "assistant_request_events", "scholarship_change_proposals"):
            present = check.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
                (table,),
            ).fetchone()
            if present:
                print(f"{table} rows:", check.execute(f'SELECT count(*) FROM "{table}"').fetchone()[0])


if __name__ == "__main__":
    main()
