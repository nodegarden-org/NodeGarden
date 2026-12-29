"""Active upgrade coverage for migration 008 Alert Episode semantics."""

import shutil
import sqlite3

import pytest

from nodegarden.init import migrate


MIGRATIONS = migrate.MIGRATIONS_DIR
NOW = "2026-08-10T10:00:00Z"


def test_alert_lifecycle_migration_preserves_and_reconciles_history(
    tmp_path, monkeypatch
):
    migration_dir = tmp_path / "migrations"
    migration_dir.mkdir()
    db_path = tmp_path / "existing.db"
    for source in sorted(MIGRATIONS.glob("00[1-7]_*.sql")):
        shutil.copy(source, migration_dir)
    monkeypatch.setattr(migrate, "MIGRATIONS_DIR", migration_dir)
    migrate.run_migrations(str(db_path))

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute(
        "INSERT INTO gardens VALUES ('g1', 'Garden', NULL, 0, ?, ?)",
        (NOW, NOW),
    )
    conn.execute(
        """
        INSERT INTO nodes (
            node_id, name, garden_id, provisioning_state,
            discovered_at, created_at, updated_at
        ) VALUES ('n1', 'Node', 'g1', 'provisioned', ?, ?, ?)
        """,
        (NOW, NOW, NOW),
    )
    generation = conn.execute(
        "SELECT registration_generation FROM nodes WHERE node_id='n1'"
    ).fetchone()[0]
    conn.execute(
        """
        INSERT INTO alert_rules (
            alert_rule_id, name, measurement_id, severity, operator,
            threshold_value, scope_type, enabled, notify, created_at, updated_at
        ) VALUES ('r1', 'EC high', 'ec_1', 'warning', 'gt', 10,
                  'global', 1, 1, ?, ?)
        """,
        (NOW, NOW),
    )

    common = """
        INSERT INTO alert_events (
            alert_event_id, alert_rule_id, node_id, measurement_id,
            alert_type, severity, title, lifecycle_status,
            resolution_source, triggered_at, last_triggered_at,
            resolved_at, created_at, generation_id
        ) VALUES (?, 'r1', 'n1', 'ec_1', 'threshold_breach', 'warning',
                  ?, ?, ?, ?, ?, ?, ?, ?)
    """
    conn.execute(
        common,
        (
            "old_auto", "auto", "resolved", "auto", NOW, NOW, NOW, NOW,
            generation,
        ),
    )
    conn.execute(
        common,
        (
            "old_user", "user", "resolved", "user", NOW, NOW, NOW, NOW,
            generation,
        ),
    )
    for event_id, triggered_at in (
        ("open_first", "2026-08-10T10:01:00Z"),
        ("open_duplicate", "2026-08-10T10:02:00Z"),
    ):
        conn.execute(
            common,
            (
                event_id,
                event_id,
                "open",
                None,
                triggered_at,
                triggered_at,
                None,
                triggered_at,
                generation,
            ),
        )
    conn.commit()
    conn.close()

    shutil.copy(MIGRATIONS / "008_alert_lifecycle.sql", migration_dir)
    migrate.run_migrations(str(db_path))
    migrate.run_migrations(str(db_path))

    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    rows = {
        row["alert_event_id"]: row
        for row in conn.execute(
            "SELECT * FROM alert_events ORDER BY alert_event_id"
        ).fetchall()
    }
    assert len(rows) == 4
    assert rows["old_auto"]["closure_reason"] == "measurement_recovered"
    assert rows["old_auto"]["rule_name_snapshot"] == "EC high"
    assert rows["old_user"]["closure_reason"] == "manual"
    assert rows["open_first"]["lifecycle_status"] == "open"
    assert rows["open_first"]["closure_reason"] is None
    assert rows["open_duplicate"]["lifecycle_status"] == "resolved"
    assert rows["open_duplicate"]["closure_reason"] == "legacy_duplicate"
    assert [
        tuple(row)
        for row in conn.execute(
            "SELECT version FROM schema_version ORDER BY version"
        ).fetchall()
    ] == [(number,) for number in range(1, 9)]
    index_sql = conn.execute(
        "SELECT sql FROM sqlite_master WHERE name='idx_alert_events_one_open'"
    ).fetchone()[0]
    assert "COALESCE(generation_id, '')" in index_sql

    with pytest.raises(sqlite3.IntegrityError, match="idx_alert_events_one_open"):
        conn.execute(
            """
            INSERT INTO alert_events (
                alert_event_id, alert_rule_id, node_id, measurement_id,
                alert_type, severity, title, lifecycle_status,
                triggered_at, last_triggered_at, created_at, generation_id
            ) VALUES ('new_duplicate', 'r1', 'n1', 'ec_1',
                      'threshold_breach', 'warning', 'duplicate', 'open',
                      ?, ?, ?, ?)
            """,
            (NOW, NOW, NOW, generation),
        )
    conn.close()
