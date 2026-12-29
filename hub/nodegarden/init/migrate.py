"""
SQLite migration runner.

Maintains a schema_version table. Each migration file runs inside
a single transaction together with its version record insert.
Idempotent: re-running skips already-applied versions.

Transaction safety: SQLite's executescript() auto-commits, so we
split SQL into individual statements and execute them manually
within an explicit transaction. The migration DDL + version insert
either both commit or both roll back.
"""

import logging
import sqlite3
from pathlib import Path

log = logging.getLogger(__name__)

MIGRATIONS_DIR = Path(__file__).parent / "migrations"


def _split_sql(sql: str) -> list[str]:
    """Split a SQL file into individual statements.

    ``sqlite3.complete_statement`` understands quoted semicolons and compound
    ``CREATE TRIGGER ... BEGIN ... END`` bodies.  A plain semicolon split did
    not, which prevented lifecycle triggers from being migrated atomically.
    """
    statements: list[str] = []
    pending = ""
    for line in sql.splitlines(keepends=True):
        pending += line
        if sqlite3.complete_statement(pending):
            statement = pending.strip()
            if statement:
                statements.append(statement)
            pending = ""
    if pending.strip():
        raise ValueError("Migration contains an incomplete SQL statement")
    return statements


def _ensure_schema_version_table(conn: sqlite3.Connection) -> None:
    """Create the schema_version table if it doesn't exist.

    Runs as a standalone auto-committed statement before any
    migration transaction starts.
    """
    conn.execute("""
        CREATE TABLE IF NOT EXISTS schema_version (
            version     INTEGER PRIMARY KEY,
            applied_at  TEXT NOT NULL
        ) STRICT
    """)


def _applied_versions(conn: sqlite3.Connection) -> set[int]:
    rows = conn.execute(
        "SELECT version FROM schema_version"
    ).fetchall()
    return {row[0] for row in rows}


def _discover_migrations() -> list[tuple[int, Path]]:
    """Find migration SQL files, return sorted (version, path) pairs.

    Naming: NNN_description.sql — NNN is the version number.
    """
    migrations = []
    for sql_file in sorted(MIGRATIONS_DIR.glob("*.sql")):
        try:
            version = int(sql_file.name.split("_", 1)[0])
        except (ValueError, IndexError):
            log.warning("Skipping non-migration file: %s", sql_file.name)
            continue
        migrations.append((version, sql_file))
    return migrations


def _integrity_check(conn: sqlite3.Connection, db_path: str) -> None:
    """Run PRAGMA quick_check on an existing database.

    Skipped for new databases (size 0). Raises RuntimeError on failure.
    """
    db_file = Path(db_path)
    if not db_file.exists() or db_file.stat().st_size == 0:
        return
    result = conn.execute("PRAGMA quick_check").fetchone()
    if result[0] != "ok":
        raise RuntimeError(
            f"SQLite integrity check failed: {result[0]}. "
            "Database may be corrupt — restore from backup."
        )
    log.info("SQLite integrity check passed")


def run_migrations(db_path: str) -> None:
    """Run all pending migrations against the database at db_path.

    Each migration + its schema_version insert run in one IMMEDIATE
    transaction. If power is lost mid-transaction, SQLite's journal
    ensures a clean rollback — the version is not recorded, so the
    next startup retries cleanly.

    Raises on any failure (init container should exit with code 1).
    """
    # Ensure parent directory exists
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)

    # Manual transaction control (isolation_level=None = autocommit mode)
    conn = sqlite3.connect(db_path, isolation_level=None)

    # Connection-level pragmas (must be outside transactions)
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA foreign_keys = ON")

    _integrity_check(conn, db_path)
    _ensure_schema_version_table(conn)

    applied = _applied_versions(conn)
    # A later migration can distinguish an upgrade from tables just created
    # during this same run. Migration timestamps cannot prove that boundary.
    conn.create_function("previous_schema_version", 0, lambda: max(applied, default=0))
    migrations = _discover_migrations()

    if not migrations:
        conn.close()
        raise RuntimeError(f"No migration files found in {MIGRATIONS_DIR}")

    pending = [(v, p) for v, p in migrations if v not in applied]

    if not pending:
        highest = max(applied) if applied else 0
        log.info("Schema up to date (version %d)", highest)
        conn.close()
        return

    for version, sql_path in pending:
        log.info("Applying migration %03d: %s", version, sql_path.name)
        statements = _split_sql(sql_path.read_text(encoding="utf-8"))

        conn.execute("BEGIN IMMEDIATE")
        try:
            for stmt in statements:
                conn.execute(stmt)

            conn.execute(
                "INSERT INTO schema_version (version, applied_at) "
                "VALUES (?, datetime('now'))",
                (version,),
            )
            conn.execute("COMMIT")
        except Exception:
            conn.execute("ROLLBACK")
            raise

        log.info("Migration %03d applied successfully", version)

    final_version = max(v for v, _ in migrations)
    log.info("Schema at version %d", final_version)
    conn.close()
