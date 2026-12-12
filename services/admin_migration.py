"""Additive SQLite migration for admin-managed scholarship overrides."""


def migrate_admin_scholarship_schema(engine):
    """Add override/source-key columns without rebuilding or deleting records."""
    if engine.dialect.name != "sqlite":
        raise RuntimeError("The admin scholarship migration currently supports SQLite only.")

    with engine.begin() as connection:
        columns = {
            row[1]
            for row in connection.exec_driver_sql(
                "PRAGMA table_info(scholarships)"
            ).fetchall()
        }
        if not columns:
            raise RuntimeError("Cannot migrate admin scholarships: scholarships table was not found.")

        if "admin_managed" not in columns:
            connection.exec_driver_sql(
                "ALTER TABLE scholarships ADD COLUMN admin_managed BOOLEAN NOT NULL DEFAULT 0"
            )
        if "catalog_source_key" not in columns:
            connection.exec_driver_sql(
                "ALTER TABLE scholarships ADD COLUMN catalog_source_key VARCHAR(600)"
            )
        connection.exec_driver_sql(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_scholarship_catalog_source_key "
            "ON scholarships (catalog_source_key)"
        )

    return True


def rollback_admin_scholarship_schema(engine):
    """Remove the additive columns only when no admin override data would be lost."""
    if engine.dialect.name != "sqlite":
        raise RuntimeError("The admin scholarship migration currently supports SQLite only.")

    with engine.begin() as connection:
        columns = {
            row[1]
            for row in connection.exec_driver_sql(
                "PRAGMA table_info(scholarships)"
            ).fetchall()
        }
        if "admin_managed" in columns:
            overrides = connection.exec_driver_sql(
                "SELECT COUNT(*) FROM scholarships WHERE admin_managed = 1"
            ).scalar_one()
            if overrides:
                raise RuntimeError(
                    "Cannot roll back admin scholarship fields while admin-managed records exist. "
                    "Reconcile or export those records first."
                )

        sqlite_version = tuple(int(part) for part in connection.exec_driver_sql(
            "SELECT sqlite_version()"
        ).scalar_one().split("."))
        if sqlite_version < (3, 35, 0):
            raise RuntimeError("SQLite 3.35 or newer is required to safely roll back admin scholarship fields.")

        connection.exec_driver_sql("DROP INDEX IF EXISTS uq_scholarship_catalog_source_key")
        if "catalog_source_key" in columns:
            connection.exec_driver_sql(
                "ALTER TABLE scholarships DROP COLUMN catalog_source_key"
            )
        if "admin_managed" in columns:
            connection.exec_driver_sql(
                "ALTER TABLE scholarships DROP COLUMN admin_managed"
            )

    return True
