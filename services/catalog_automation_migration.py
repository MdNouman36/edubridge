"""Additive SQLite migration for official-source scholarship automation."""

from extensions import db


AUTOMATION_TABLE_NAMES = (
    "catalog_sync_runs",
    "scholarship_source_records",
    "scholarship_change_proposals",
)


def migrate_catalog_automation_schema(engine):
    """Create only the new automation tables and their indexes, preserving rows."""
    if engine.dialect.name != "sqlite":
        raise RuntimeError("Scholarship source automation currently supports SQLite only.")

    from models import CatalogSyncRun, ScholarshipChangeProposal, ScholarshipSourceRecord

    with engine.connect() as connection:
        existing = {
            row[0]
            for row in connection.exec_driver_sql(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
    if "scholarships" not in existing:
        raise RuntimeError(
            "Cannot migrate scholarship automation: scholarships table was not found."
        )

    db.metadata.create_all(
        engine,
        tables=[
            CatalogSyncRun.__table__,
            ScholarshipSourceRecord.__table__,
            ScholarshipChangeProposal.__table__,
        ],
    )

    with engine.begin() as connection:
        proposal_columns = {
            row[1]
            for row in connection.exec_driver_sql(
                "PRAGMA table_info(scholarship_change_proposals)"
            ).fetchall()
        }
        if "duplicate_proposal_ids" not in proposal_columns:
            connection.exec_driver_sql(
                "ALTER TABLE scholarship_change_proposals "
                "ADD COLUMN duplicate_proposal_ids JSON NOT NULL DEFAULT '[]'"
            )

    with engine.connect() as connection:
        tables = {
            row[0]
            for row in connection.exec_driver_sql(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        missing = set(AUTOMATION_TABLE_NAMES) - tables
        if missing:
            raise RuntimeError(
                "Scholarship automation migration did not create every required table."
            )

    return True
