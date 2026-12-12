
"""Explicit, data-preserving SQLite migration for Authentication V2."""

from pathlib import Path
import re
import sqlite3


AUTH_V2_COLUMNS = {
    "password_hash": "VARCHAR(512)",
    "email_verified_at": "DATETIME",
    "auth_version": "INTEGER NOT NULL DEFAULT 1",
}
AUTH_V2_TABLES = ("authentication_tokens", "auth_rate_limit_buckets")
TOKEN_COLUMNS = {
    "id", "user_id", "purpose", "token_hash",
    "created_at", "expires_at", "used_at",
}
RATE_LIMIT_COLUMNS = {
    "id", "action", "key_hash", "window_start", "count",
}


def _tables(connection):
    return {
        row[0]
        for row in connection.execute(
            "SELECT name FROM sqlite_master "
            "WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        )
    }


def _columns(connection, table):
    escaped = table.replace('"', '""')
    return {
        row[1]
        for row in connection.execute(
            f'PRAGMA table_info("{escaped}")'
        )
    }


def _unique_indexes(connection, table):
    escaped_table = table.replace('"', '""')
    indexes = connection.execute(
        f'PRAGMA index_list("{escaped_table}")'
    ).fetchall()

    unique_columns = []
    for index in indexes:
        if not index[2]:
            continue

        escaped_index = index[1].replace('"', '""')
        unique_columns.append(tuple(
            row[2]
            for row in connection.execute(
                f'PRAGMA index_info("{escaped_index}")'
            )
        ))

    return unique_columns


def _auth_tables_ready(connection):
    tables = _tables(connection)

    if not set(AUTH_V2_TABLES).issubset(tables):
        return False

    if not TOKEN_COLUMNS.issubset(
        _columns(connection, "authentication_tokens")
    ):
        return False

    if not RATE_LIMIT_COLUMNS.issubset(
        _columns(connection, "auth_rate_limit_buckets")
    ):
        return False

    if ("token_hash",) not in _unique_indexes(
        connection, "authentication_tokens"
    ):
        return False

    if ("action", "key_hash", "window_start") not in _unique_indexes(
        connection, "auth_rate_limit_buckets"
    ):
        return False

    token_foreign_keys = connection.execute(
        'PRAGMA foreign_key_list("authentication_tokens")'
    ).fetchall()

    if not any(
        row[2] == "users"
        and row[3] == "user_id"
        and row[4] == "id"
        and row[6].upper() == "CASCADE"
        for row in token_foreign_keys
    ):
        return False

    return True


def auth_v2_schema_ready(connection):
    """Return whether a SQLite connection has the complete V2 auth schema."""
    tables = _tables(connection)

    if "users" not in tables:
        return False

    columns = {
        row[1]: row
        for row in connection.execute("PRAGMA table_info(users)")
    }

    if "google_sub" not in columns:
        return False

    if not set(AUTH_V2_COLUMNS).issubset(columns):
        return False

    if columns["google_sub"][3] != 0:
        return False

    if not _auth_tables_ready(connection):
        return False

    normalized_index = connection.execute(
        "SELECT sql FROM sqlite_master "
        "WHERE type='index' AND name='uq_users_email_normalized'"
    ).fetchone()
    if (
        not normalized_index
        or "UNIQUE" not in normalized_index[0].upper()
        or "LOWER(TRIM(EMAIL))" not in normalized_index[0].upper().replace('"', '')
    ):
        return False

    return True


def _dependent_table_counts(connection):
    counts = {}

    for table in _tables(connection):
        if table == "users":
            continue

        escaped = table.replace('"', '""')
        foreign_keys = connection.execute(
            f'PRAGMA foreign_key_list("{escaped}")'
        ).fetchall()

        if any(row[2] == "users" for row in foreign_keys):
            counts[table] = connection.execute(
                f'SELECT count(*) FROM "{escaped}"'
            ).fetchone()[0]

    return counts


def _create_auth_tables(connection):
    connection.execute(
        """CREATE TABLE IF NOT EXISTS authentication_tokens (
            id INTEGER PRIMARY KEY,
            user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            purpose VARCHAR(24) NOT NULL
                CHECK (purpose IN ('email_verification', 'password_reset')),
            token_hash VARCHAR(64) NOT NULL UNIQUE,
            created_at DATETIME NOT NULL,
            expires_at DATETIME NOT NULL,
            used_at DATETIME
        )"""
    )

    connection.execute(
        "CREATE INDEX IF NOT EXISTS ix_authentication_token_user_purpose "
        "ON authentication_tokens(user_id, purpose)"
    )

    connection.execute(
        "CREATE INDEX IF NOT EXISTS ix_authentication_tokens_token_hash "
        "ON authentication_tokens(token_hash)"
    )

    connection.execute(
        """CREATE TABLE IF NOT EXISTS auth_rate_limit_buckets (
            id INTEGER PRIMARY KEY,
            action VARCHAR(32) NOT NULL,
            key_hash VARCHAR(64) NOT NULL,
            window_start DATETIME NOT NULL,
            count INTEGER NOT NULL DEFAULT 0 CHECK (count >= 0),
            CONSTRAINT uq_auth_rate_bucket_window
                UNIQUE (action, key_hash, window_start)
        )"""
    )

    connection.execute(
        "CREATE INDEX IF NOT EXISTS ix_auth_rate_bucket_window "
        "ON auth_rate_limit_buckets(window_start)"
    )


def _rebuild_users_table(connection, old_columns):
    table_sql_row = connection.execute(
        "SELECT sql FROM sqlite_master "
        "WHERE type='table' AND name='users'"
    ).fetchone()

    if not table_sql_row or not table_sql_row[0]:
        raise RuntimeError(
            "Cannot migrate Authentication V2: users table definition is missing."
        )

    duplicate_groups = connection.execute(
        "SELECT lower(trim(email)), count(*) FROM users "
        "GROUP BY lower(trim(email)) HAVING count(*) > 1 LIMIT 1"
    ).fetchone()

    if duplicate_groups:
        raise RuntimeError(
            "Cannot add normalized email uniqueness: "
            "duplicate email accounts need manual review."
        )

    original_sql = table_sql_row[0]

    new_sql = re.sub(
        r"(?i)^CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?"
        r"(?:\"|`|\[)?users(?:\"|`|\])?\s*\(",
        "CREATE TABLE users_auth_v2 (",
        original_sql,
        count=1,
    )

    if new_sql == original_sql:
        raise RuntimeError(
            "Cannot migrate Authentication V2: users table SQL is not recognized."
        )

    new_sql = re.sub(
        r"(?i)(\bgoogle_sub\b\s+VARCHAR(?:\s*\(\s*\d+\s*\))?)"
        r"\s+NOT\s+NULL",
        r"\1",
        new_sql,
        count=1,
    )

    missing_columns = {
        name: declaration
        for name, declaration in AUTH_V2_COLUMNS.items()
        if name not in old_columns
    }

    if missing_columns:
        primary_key = re.search(
            r"(?im)^\s*PRIMARY\s+KEY\s*\(",
            new_sql,
        )

        additions = "".join(
            f"    {name} {declaration},\n"
            for name, declaration in missing_columns.items()
        )

        if primary_key:
            new_sql = (
                new_sql[:primary_key.start()]
                + additions
                + new_sql[primary_key.start():]
            )
        else:
            closing = new_sql.rfind(")")

            if closing < 0:
                raise RuntimeError(
                    "Cannot migrate Authentication V2: malformed users table SQL."
                )

            new_sql = (
                new_sql[:closing]
                + ",\n"
                + additions.rstrip(",\n")
                + new_sql[closing:]
            )

    saved_indexes = [
        row[0]
        for row in connection.execute(
            "SELECT sql FROM sqlite_master "
            "WHERE type='index' AND tbl_name='users' "
            "AND sql IS NOT NULL ORDER BY name"
        )
    ]

    saved_triggers = [
        row[0]
        for row in connection.execute(
            "SELECT sql FROM sqlite_master "
            "WHERE type='trigger' AND tbl_name='users' "
            "AND sql IS NOT NULL ORDER BY name"
        )
    ]

    prior_tables = _tables(connection)
    users_before = connection.execute(
        "SELECT id FROM users ORDER BY id"
    ).fetchall()
    dependent_counts_before = _dependent_table_counts(connection)

    connection.execute(new_sql)

    new_names = [
        row[1]
        for row in connection.execute(
            "PRAGMA table_info(users_auth_v2)"
        )
    ]

    select_values = []

    for name in new_names:
        if name in old_columns:
            select_values.append(f'"{name}"')
        elif name == "auth_version":
            select_values.append("1")
        else:
            select_values.append("NULL")

    quoted_names = ", ".join(
        f'"{name}"' for name in new_names
    )

    connection.execute(
        f"INSERT INTO users_auth_v2 ({quoted_names}) "
        f"SELECT {', '.join(select_values)} FROM users"
    )

    connection.execute("DROP TABLE users")
    connection.execute(
        "ALTER TABLE users_auth_v2 RENAME TO users"
    )

    for statement in saved_indexes + saved_triggers:
        connection.execute(statement)

    users_after = connection.execute(
        "SELECT id FROM users ORDER BY id"
    ).fetchall()

    if users_before != users_after:
        raise RuntimeError(
            "Authentication V2 migration changed user IDs or account rows."
        )

    dependent_counts_after = _dependent_table_counts(connection)

    if dependent_counts_before != dependent_counts_after:
        raise RuntimeError(
            "Authentication V2 migration changed user-dependent record counts."
        )

    if _tables(connection) != prior_tables:
        raise RuntimeError(
            "Authentication V2 migration unexpectedly changed database tables."
        )


def migrate_auth_v2_database(database_path):
    """Apply an idempotent, data-preserving migration to an explicit SQLite file."""
    path = Path(database_path).expanduser().resolve()

    if not path.is_file():
        raise RuntimeError(
            "Authentication V2 migration requires an existing SQLite database file."
        )

    connection = sqlite3.connect(path, timeout=30)
    connection.row_factory = sqlite3.Row

    try:
        if connection.execute(
            "PRAGMA quick_check"
        ).fetchone()[0] != "ok":
            raise RuntimeError(
                "Authentication V2 migration refused an invalid SQLite database."
            )

        foreign_key_violations = connection.execute(
            "PRAGMA foreign_key_check"
        ).fetchall()

        if foreign_key_violations:
            raise RuntimeError(
                "Authentication V2 migration refused a database "
                "with foreign-key violations."
            )

        tables = _tables(connection)

        if "users" not in tables:
            raise RuntimeError(
                "Cannot migrate Authentication V2: users table was not found."
            )

        auth_tables_present = set(AUTH_V2_TABLES) & tables

        if auth_tables_present and not _auth_tables_ready(connection):
            partial = sorted(auth_tables_present)[0]
            raise RuntimeError(
                f"Cannot safely reuse an incomplete {partial} table; "
                "manual review is required before migration."
            )

        old_columns = {
            row[1]: row
            for row in connection.execute(
                "PRAGMA table_info(users)"
            )
        }

        if "google_sub" not in old_columns:
            raise RuntimeError(
                "Cannot migrate Authentication V2: "
                "Google subject column was not found."
            )

        duplicates = connection.execute(
            "SELECT 1 FROM users "
            "GROUP BY lower(trim(email)) HAVING count(*) > 1 LIMIT 1"
        ).fetchone()

        if duplicates:
            raise RuntimeError(
                "Cannot migrate Authentication V2: "
                "normalized duplicate emails need manual review."
            )

        connection.execute("PRAGMA foreign_keys=OFF")
        connection.execute("PRAGMA legacy_alter_table=ON")
        connection.execute("BEGIN IMMEDIATE")

        if old_columns["google_sub"][3] != 0:
            _rebuild_users_table(connection, old_columns)
        else:
            for name, declaration in AUTH_V2_COLUMNS.items():
                if name not in old_columns:
                    connection.execute(
                        f'ALTER TABLE users ADD COLUMN "{name}" {declaration}'
                    )

        _create_auth_tables(connection)

        connection.execute(
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_users_email_normalized "
            "ON users(lower(trim(email)))"
        )

        violations = connection.execute(
            "PRAGMA foreign_key_check"
        ).fetchall()

        if violations:
            raise RuntimeError(
                "Authentication V2 migration produced "
                f"{len(violations)} foreign-key violation(s)."
            )

        # Validate the complete schema and database before committing.
        # If either check fails, the exception handler can roll back.
        if not auth_v2_schema_ready(connection):
            raise RuntimeError(
                "Authentication V2 migration did not produce a complete schema."
            )

        if connection.execute(
            "PRAGMA quick_check"
        ).fetchone()[0] != "ok":
            raise RuntimeError(
                "Authentication V2 migration failed its SQLite integrity check."
            )

        connection.commit()

        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA legacy_alter_table=OFF")

        return True

    except Exception:
        connection.rollback()

        try:
            connection.execute("PRAGMA foreign_keys=ON")
            connection.execute("PRAGMA legacy_alter_table=OFF")
        except sqlite3.Error:
            pass

        raise

    finally:
        connection.close()
