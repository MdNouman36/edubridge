"""Data-preserving SQLite migration for AI privacy consent."""

def migrate_privacy_consent_schema(engine):
    if engine.dialect.name != "sqlite":
        raise RuntimeError("The privacy consent migration currently supports SQLite only.")

    with engine.begin() as connection:
        columns = {
            row[1]
            for row in connection.exec_driver_sql(
                "PRAGMA table_info(users)"
            ).fetchall()
        }

        if not columns:
            raise RuntimeError("Cannot migrate privacy consent: users table was not found.")

        if "ai_data_consent_at" not in columns:
            connection.exec_driver_sql(
                "ALTER TABLE users ADD COLUMN ai_data_consent_at DATETIME"
            )

        if "ai_data_consent_version" not in columns:
            connection.exec_driver_sql(
                "ALTER TABLE users ADD COLUMN ai_data_consent_version VARCHAR(32)"
            )

    return True
