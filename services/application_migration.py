"""Small, data-preserving SQLite migration for the application tracker."""

from models import APPLICATION_STATUSES


LEGACY_STATUS_MAP = {
    "interested": "Not Started",
    "preparing documents": "Preparing Documents",
    "applied": "Submitted",
    "under review": "Under Review",
    "awarded": "Approved",
    "rejected": "Rejected",
}
STATUS_BY_NORMALIZED_NAME = {status.casefold(): status for status in APPLICATION_STATUSES}
STATUS_BY_NORMALIZED_NAME.update(LEGACY_STATUS_MAP)


def migrate_application_tracker_schema(engine):
    """Rebuild the legacy applications table atomically when its schema is old.

    ``create_all`` creates the current table for fresh databases but does not
    update an existing SQLite table. This migration preserves IDs, ownership,
    scholarship links, notes and timestamps while translating old status names.
    """
    if engine.dialect.name != "sqlite":
        raise RuntimeError("The EduBridge application tracker migration currently supports SQLite only.")

    raw = engine.raw_connection()
    cursor = raw.cursor()
    try:
        cursor.execute("PRAGMA foreign_keys=OFF")
        exists = cursor.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='scholarship_applications'"
        ).fetchone()
        if exists is None:
            return False

        schema_sql = exists[0] or ""
        columns = {
            row[1] for row in cursor.execute("PRAGMA table_info(scholarship_applications)").fetchall()
        }
        needed_columns = {"submission_date", "deadline", "application_reference"}
        has_new_status_check = all(status.casefold() in schema_sql.casefold() for status in APPLICATION_STATUSES)
        if needed_columns.issubset(columns) and has_new_status_check:
            return False

        required_columns = {"id", "user_id", "scholarship_id", "status", "notes", "created_at", "updated_at"}
        if not required_columns.issubset(columns):
            missing = ", ".join(sorted(required_columns - columns))
            raise RuntimeError(f"Cannot safely migrate scholarship_applications; required columns are missing: {missing}")

        optional_selects = [
            field if field in columns else f"NULL AS {field}"
            for field in ("submission_date", "deadline", "application_reference")
        ]
        select_fields = [
            "id", "user_id", "scholarship_id", "status", "notes", *optional_selects,
            "created_at", "updated_at",
        ]
        rows = cursor.execute(
            f"SELECT {', '.join(select_fields)} FROM scholarship_applications ORDER BY id"
        ).fetchall()

        status_sql = ", ".join("'" + status.replace("'", "''") + "'" for status in APPLICATION_STATUSES)
        cursor.execute("BEGIN IMMEDIATE")
        cursor.execute(
            f"""CREATE TABLE scholarship_applications_stage3 (
                id INTEGER NOT NULL PRIMARY KEY,
                user_id INTEGER NOT NULL,
                scholarship_id INTEGER NOT NULL,
                status VARCHAR(40) NOT NULL DEFAULT 'Not Started',
                notes TEXT,
                submission_date DATE,
                deadline DATE,
                application_reference VARCHAR(160),
                created_at DATETIME NOT NULL,
                updated_at DATETIME NOT NULL,
                CONSTRAINT uq_application_user_scholarship UNIQUE (user_id, scholarship_id),
                CONSTRAINT ck_application_status CHECK (status IN ({status_sql})),
                FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE,
                FOREIGN KEY(scholarship_id) REFERENCES scholarships (id) ON DELETE CASCADE
            )"""
        )

        insert_sql = """INSERT INTO scholarship_applications_stage3
            (id, user_id, scholarship_id, status, notes, submission_date, deadline,
             application_reference, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"""
        for row in rows:
            old_status = str(row[3] or "").strip()
            normalized = old_status.casefold()
            new_status = STATUS_BY_NORMALIZED_NAME.get(normalized)
            if new_status is None:
                raise RuntimeError(
                    "Cannot safely migrate an application with an unrecognized status. "
                    "No existing records were changed."
                )
            cursor.execute(insert_sql, (*row[:3], new_status, *row[4:]))

        cursor.execute("DROP TABLE scholarship_applications")
        cursor.execute("ALTER TABLE scholarship_applications_stage3 RENAME TO scholarship_applications")
        violations = cursor.execute("PRAGMA foreign_key_check(scholarship_applications)").fetchall()
        if violations:
            raise RuntimeError("Application tracker migration would violate foreign keys; no changes were committed.")
        raw.commit()
        return True
    except Exception:
        raw.rollback()
        raise
    finally:
        try:
            cursor.execute("PRAGMA foreign_keys=ON")
        finally:
            cursor.close()
            raw.close()
