"""Journal 7A migration checks (standalone, no pytest dependency)."""

import shutil
import sqlite3
import tempfile
from pathlib import Path

from nodegarden.init import migrate


ROOT = Path(__file__).resolve().parents[1]
SOURCE_MIGRATIONS = ROOT / "nodegarden" / "init" / "migrations"


def expect_integrity_error(conn, sql, params):
    try:
        conn.execute(sql, params)
    except sqlite3.IntegrityError:
        return
    raise AssertionError("expected SQLite constraint failure")


def main():
    with tempfile.TemporaryDirectory(prefix="nodegarden-journal-migration-") as tmp:
        base = Path(tmp)
        migrations = base / "migrations"
        migrations.mkdir()
        db_path = base / "journal.db"

        original_dir = migrate.MIGRATIONS_DIR
        try:
            # Explicit 001-only database.
            shutil.copy(SOURCE_MIGRATIONS / "001_initial.sql", migrations)
            migrate.MIGRATIONS_DIR = migrations
            migrate.run_migrations(str(db_path))
            conn = sqlite3.connect(db_path)
            assert conn.execute(
                "SELECT version FROM schema_version ORDER BY version"
            ).fetchall() == [(1,)]
            assert conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' "
                "AND name='journal_entries'"
            ).fetchone() is None
            existing_at = "2020-01-01T00:00:00Z"
            conn.execute(
                "INSERT INTO gardens VALUES "
                "('g_existing', 'Existing Garden', NULL, 0, ?, ?)",
                (existing_at, existing_at),
            )
            conn.execute(
                "INSERT INTO systems VALUES "
                "('s_existing', 'g_existing', 'Existing System', ?, ?)",
                (existing_at, existing_at),
            )
            conn.execute(
                """
                INSERT INTO nodes (
                    node_id, name, garden_id, system_id, provisioning_state,
                    discovered_at, created_at, updated_at
                ) VALUES (
                    'n_existing', 'Existing Node', 'g_existing', 's_existing',
                    'provisioned', ?, ?, ?
                )
                """,
                (existing_at, existing_at, existing_at),
            )
            conn.commit()
            conn.close()

            # Upgrade the same database to 002.
            shutil.copy(SOURCE_MIGRATIONS / "002_journal_entries.sql", migrations)
            migrate.run_migrations(str(db_path))
            migrate.run_migrations(str(db_path))  # idempotent rerun

            conn = sqlite3.connect(db_path)
            conn.execute("PRAGMA foreign_keys = ON")
            versions = conn.execute(
                "SELECT version FROM schema_version ORDER BY version"
            ).fetchall()
            assert versions == [(1,), (2,)], versions
            assert conn.execute(
                "SELECT name FROM gardens WHERE garden_id='g_existing'"
            ).fetchone() == ("Existing Garden",)
            assert conn.execute(
                "SELECT name, garden_id FROM systems WHERE system_id='s_existing'"
            ).fetchone() == ("Existing System", "g_existing")
            assert conn.execute(
                "SELECT name, garden_id, system_id FROM nodes "
                "WHERE node_id='n_existing'"
            ).fetchone() == ("Existing Node", "g_existing", "s_existing")

            table_sql = conn.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' "
                "AND name='journal_entries'"
            ).fetchone()[0]
            assert table_sql.rstrip().endswith("STRICT")
            assert conn.execute(
                "PRAGMA foreign_key_list(journal_entries)"
            ).fetchall() == []

            indexes = {
                row[0] for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='index' "
                    "AND tbl_name='journal_entries'"
                ).fetchall()
            }
            required = {
                "idx_journal_entries_effective_date",
                "idx_journal_entries_garden_snapshot",
                "idx_journal_entries_system_snapshot",
                "idx_journal_entries_node_snapshot",
                "idx_journal_entries_list_order",
            }
            assert required <= indexes, indexes

            insert = """
                INSERT INTO journal_entries (
                    entry_id, client_request_id, request_fingerprint,
                    subtype, title, body, effective_date, effective_at,
                    time_precision, timezone, scope_type, scope_id_snapshot,
                    revision, created_at, updated_at
                ) VALUES (?, ?, 'fp', ?, ?, ?, '2020-01-01', ?, ?,
                          'Europe/Berlin', ?, ?, ?, '2020-01-01T00:00:00Z',
                          '2020-01-01T00:00:00Z')
            """
            expect_integrity_error(
                conn, insert,
                ("je_bad_subtype", "req_bad_subtype", "invalid", "Title", None,
                 None, "date", "global", None, 1),
            )
            expect_integrity_error(
                conn, insert,
                ("je_blank", "req_blank", "note", "   ", None,
                 None, "date", "global", None, 1),
            )
            expect_integrity_error(
                conn, insert,
                ("je_body", "req_body", "note", "Title", "x" * 20001,
                 None, "date", "global", None, 1),
            )
            expect_integrity_error(
                conn, insert,
                ("je_time", "req_time", "note", "Title", None,
                 None, "datetime", "global", None, 1),
            )
            expect_integrity_error(
                conn, insert,
                ("je_scope", "req_scope", "note", "Title", None,
                 None, "date", "garden", None, 1),
            )
            expect_integrity_error(
                conn, insert,
                ("je_revision", "req_revision", "note", "Title", None,
                 None, "date", "global", None, 0),
            )
            expect_integrity_error(
                conn, insert,
                ("je_strict", "req_strict", "note", "Title", None,
                 None, "date", "global", None, "wrong"),
            )
            conn.execute(
                insert,
                ("je_survivor", "req_survivor", "note", "Survivor", "Body",
                 None, "date", "garden", "g_existing", 3),
            )
            conn.commit()
            conn.close()

            # Upgrade to the full migration set: 009 rebuilds journal_entries
            # to admit the expectation subtype.
            for sql_file in sorted(SOURCE_MIGRATIONS.glob("*.sql")):
                shutil.copy(sql_file, migrations)
            migrate.run_migrations(str(db_path))
            migrate.run_migrations(str(db_path))  # idempotent rerun

            conn = sqlite3.connect(db_path)
            conn.execute("PRAGMA foreign_keys = ON")
            assert 9 in {
                row[0] for row in conn.execute("SELECT version FROM schema_version")
            }

            # The rebuild preserves rows, column values and the STRICT table.
            survivor = conn.execute(
                "SELECT subtype, title, body, scope_type, scope_id_snapshot, "
                "revision FROM journal_entries WHERE entry_id='je_survivor'"
            ).fetchone()
            assert survivor == ("note", "Survivor", "Body", "garden", "g_existing", 3)
            rebuilt_sql = conn.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' "
                "AND name='journal_entries'"
            ).fetchone()[0]
            assert rebuilt_sql.rstrip().endswith("STRICT")
            assert conn.execute(
                "PRAGMA foreign_key_list(journal_entries)"
            ).fetchall() == []
            rebuilt_indexes = {
                row[0] for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='index' "
                    "AND tbl_name='journal_entries'"
                ).fetchall()
            }
            assert required <= rebuilt_indexes, rebuilt_indexes
            assert "node_generation_snapshot" in {
                row[1] for row in conn.execute(
                    "PRAGMA table_info(journal_entries)"
                ).fetchall()
            }

            # Expectation is now valid; an unknown subtype still is not.
            conn.execute(
                insert,
                ("je_expect", "req_expect", "expectation", "Expected harvest",
                 None, None, "date", "global", None, 1),
            )
            expect_integrity_error(
                conn, insert,
                ("je_still_bad", "req_still_bad", "reminder", "Title", None,
                 None, "date", "global", None, 1),
            )
            expect_integrity_error(
                conn, insert,
                ("je_dup_request", "req_survivor", "note", "Title", None,
                 None, "date", "global", None, 1),
            )
            conn.close()
        finally:
            migrate.MIGRATIONS_DIR = original_dir

    print("Journal migration tests: PASS")


if __name__ == "__main__":
    main()
