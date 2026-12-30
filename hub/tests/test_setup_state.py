import json
import shutil
import sqlite3
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path

from fastapi import FastAPI

import nodegarden.api.setup_state as setup_state_api
from nodegarden.api.deps import get_db
from nodegarden.api.gardens import router as gardens_router
from nodegarden.api.setup_state import router
from nodegarden.db.sqlite import SQLiteManager
from nodegarden.init import migrate
from nodegarden.settings.api import router as settings_router
from test_journal_api import ASGITestClient


MIGRATIONS = Path(__file__).resolve().parents[1] / "nodegarden" / "init" / "migrations"


def _manager(tmp_path: Path) -> SQLiteManager:
    path = tmp_path / "setup-state.db"
    migrate.run_migrations(str(path))
    return SQLiteManager(str(path))


def _request(
    db,
    method: str,
    path: str,
    *,
    json_body=None,
):
    app = FastAPI()
    app.include_router(router)
    app.include_router(settings_router)
    app.include_router(gardens_router)
    app.dependency_overrides[get_db] = lambda: db
    with ASGITestClient(app) as client:
        return client.request(method, path, json=json_body)


def _insert_garden(conn, garden_id: str = "g1") -> None:
    now = "2026-08-03T08:00:00Z"
    conn.execute(
        "INSERT INTO gardens (garden_id, name, display_order, created_at, updated_at) "
        "VALUES (?, 'Greenhouse', 0, ?, ?)",
        (garden_id, now, now),
    )


def _insert_provisioned_node(conn, garden_id: str = "g1") -> None:
    now = "2026-08-03T08:00:00Z"
    _insert_garden(conn, garden_id)
    conn.execute(
        """
        INSERT INTO nodes (
            node_id, name, garden_id, provisioning_state, provisioned_at,
            discovered_at, created_at, updated_at
        ) VALUES ('n1', 'Reservoir Node', ?, 'provisioned', ?, ?, ?, ?)
        """,
        (garden_id, now, now, now, now),
    )


def test_migrations_have_unique_contiguous_versions():
    migrations = migrate._discover_migrations()
    versions = [version for version, _path in migrations]
    assert versions == list(range(1, len(versions) + 1)), (
        "migration versions must be contiguous from 1")
    assert len(versions) == len(set(versions))
    assert migrations[20][1].name == "021_object_images.sql"
    assert migrations[21][1].name == "022_calibration_commands.sql"
    assert migrations[22][1].name == "023_onboarding_requests.sql"
    assert migrations[23][1].name == "024_journal_history.sql"
    assert migrations[24][1].name == "025_notification_delivery.sql"
    assert migrations[25][1].name == "026_threshold_evidence.sql"
    assert migrations[-1][1].name == "027_discovery_boots.sql"


def test_setup_state_initial_shape_and_nullability(tmp_path):
    db = _manager(tmp_path)
    response = _request(db, "GET", "/api/setup-state")
    assert response.status_code == 200
    assert response.json() == {
        "first_run_completed_at": None,
        "has_gardens": False,
        "has_provisioned_nodes": False,
        "show_first_run": True,
    }
    db.close()


def test_complete_uses_hub_time_and_is_idempotent(tmp_path, monkeypatch):
    db = _manager(tmp_path)
    times = iter(["2026-08-03T09:10:11Z", "2026-08-03T10:11:12Z"])
    monkeypatch.setattr(setup_state_api, "_now_iso", lambda: next(times))
    first = _request(db, "POST", "/api/setup-state/complete")
    second = _request(db, "POST", "/api/setup-state/complete")

    assert first.status_code == 200
    assert second.status_code == 200
    assert first.json()["first_run_completed_at"] == "2026-08-03T09:10:11Z"
    assert second.json()["first_run_completed_at"] == "2026-08-03T09:10:11Z"
    assert second.json()["show_first_run"] is False
    db.close()


def test_setup_timestamp_uses_canonical_utc_format():
    value = setup_state_api._now_iso()
    parsed = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
    assert parsed.tzinfo is None
    assert value.endswith("Z")


def test_generic_settings_patch_cannot_manufacture_completion_time(tmp_path):
    db = _manager(tmp_path)
    response = _request(
        db,
        "PATCH",
        "/api/settings/first_run_completed_at",
        json_body={"value": "2099-01-01T00:00:00Z"},
    )
    assert response.status_code == 405
    assert _request(db, "GET", "/api/setup-state").json()[
        "first_run_completed_at"
    ] is None
    db.close()


def test_completion_persists_when_database_manager_restarts(tmp_path, monkeypatch):
    path = tmp_path / "restart.db"
    migrate.run_migrations(str(path))
    first_db = SQLiteManager(str(path))
    monkeypatch.setattr(
        setup_state_api, "_now_iso", lambda: "2026-08-03T11:12:13Z"
    )
    assert _request(
        first_db, "POST", "/api/setup-state/complete"
    ).status_code == 200
    first_db.close()

    restarted_db = SQLiteManager(str(path))
    payload = _request(restarted_db, "GET", "/api/setup-state").json()
    assert payload["first_run_completed_at"] == "2026-08-03T11:12:13Z"
    assert payload["show_first_run"] is False
    restarted_db.close()


def test_existing_garden_skips_first_run_without_completion(tmp_path):
    db = _manager(tmp_path)
    _insert_garden(db.get_connection())
    payload = _request(db, "GET", "/api/setup-state").json()
    assert payload["first_run_completed_at"] is None
    assert payload["has_gardens"] is True
    assert payload["show_first_run"] is False
    db.close()


def test_unassigned_provisioned_node_skips_first_run_without_completion(tmp_path):
    db = _manager(tmp_path)
    _insert_provisioned_node(db.get_connection())
    payload = _request(db, "GET", "/api/setup-state").json()
    assert payload["first_run_completed_at"] is None
    assert payload["has_provisioned_nodes"] is True
    assert payload["show_first_run"] is False
    db.close()


def test_discovered_and_onboarding_nodes_do_not_skip_first_run(tmp_path):
    db = _manager(tmp_path)
    conn = db.get_connection()
    now = "2026-08-03T08:00:00Z"
    for node_id, state in (
        ("n_discovered", "discovered"),
        ("n_onboarding", "onboarding"),
    ):
        conn.execute(
            """
            INSERT INTO nodes (
                node_id, name, provisioning_state,
                discovered_at, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (node_id, node_id, state, now, now, now),
        )

    payload = _request(db, "GET", "/api/setup-state").json()

    assert payload["has_gardens"] is False
    assert payload["has_provisioned_nodes"] is False
    assert payload["show_first_run"] is True
    db.close()


def test_deleted_topology_does_not_skip_first_run(tmp_path):
    db = _manager(tmp_path)
    conn = db.get_connection()
    _insert_provisioned_node(conn)
    conn.execute("DELETE FROM nodes WHERE node_id = 'n1'")
    conn.execute("DELETE FROM gardens WHERE garden_id = 'g1'")

    payload = _request(db, "GET", "/api/setup-state").json()

    assert payload["has_gardens"] is False
    assert payload["has_provisioned_nodes"] is False
    assert payload["show_first_run"] is True
    db.close()


def test_garden_structure_excludes_discovered_and_onboarding_nodes(tmp_path):
    db = _manager(tmp_path)
    conn = db.get_connection()
    _insert_garden(conn)
    now = "2026-08-03T08:00:00Z"
    for node_id, state in (("n_discovered", "discovered"), ("n_onboarding", "onboarding")):
        conn.execute(
            """
            INSERT INTO nodes (
                node_id, name, garden_id, provisioning_state,
                discovered_at, created_at, updated_at
            ) VALUES (?, ?, 'g1', ?, ?, ?, ?)
            """,
            (node_id, node_id, state, now, now, now),
        )

    payload = _request(db, "GET", "/api/gardens").json()

    assert payload["items"][0]["node_count"] == 0
    assert payload["items"][0]["unassigned_node_count"] == 0
    db.close()


def test_completion_write_failure_is_not_reported_as_success():
    class FailingWriteDatabase:
        @contextmanager
        def transaction(self):
            raise sqlite3.OperationalError("write failed")
            yield  # pragma: no cover

    response = _request(
        FailingWriteDatabase(), "POST", "/api/setup-state/complete"
    )

    assert response.status_code == 500


def test_migration_adds_nullable_setting_to_existing_database(tmp_path, monkeypatch):
    migration_dir = tmp_path / "migrations"
    migration_dir.mkdir()
    db_path = tmp_path / "existing.db"
    for name in ("001_initial.sql", "002_journal_entries.sql"):
        shutil.copy(MIGRATIONS / name, migration_dir)

    original_dir = migrate.MIGRATIONS_DIR
    monkeypatch.setattr(migrate, "MIGRATIONS_DIR", migration_dir)
    migrate.run_migrations(str(db_path))
    conn = sqlite3.connect(db_path)
    _insert_garden(conn, "existing")
    conn.commit()
    conn.close()

    shutil.copy(MIGRATIONS / "003_overview_first_run.sql", migration_dir)
    migrate.run_migrations(str(db_path))
    migrate.run_migrations(str(db_path))

    conn = sqlite3.connect(db_path)
    versions = conn.execute(
        "SELECT version FROM schema_version ORDER BY version"
    ).fetchall()
    row = conn.execute(
        "SELECT value_json, description FROM hub_settings "
        "WHERE setting_key = 'first_run_completed_at'"
    ).fetchone()
    assert versions == [(1,), (2,), (3,)]
    assert json.loads(row[0]) is None
    assert row[1]
    assert conn.execute(
        "SELECT name FROM gardens WHERE garden_id = 'existing'"
    ).fetchone() == ("Greenhouse",)
    conn.close()
    monkeypatch.setattr(migrate, "MIGRATIONS_DIR", original_dir)


def test_migration_preserves_existing_first_run_fact(tmp_path, monkeypatch):
    migration_dir = tmp_path / "migrations"
    migration_dir.mkdir()
    db_path = tmp_path / "existing-fact.db"
    for name in ("001_initial.sql", "002_journal_entries.sql"):
        shutil.copy(MIGRATIONS / name, migration_dir)

    original_dir = migrate.MIGRATIONS_DIR
    monkeypatch.setattr(migrate, "MIGRATIONS_DIR", migration_dir)
    migrate.run_migrations(str(db_path))
    preserved = "2026-07-01T12:34:56Z"
    conn = sqlite3.connect(db_path)
    conn.execute(
        """
        INSERT INTO hub_settings (
            setting_key, value_json, description, created_at, updated_at
        ) VALUES ('first_run_completed_at', ?, 'Existing fact', ?, ?)
        """,
        (json.dumps(preserved), preserved, preserved),
    )
    conn.commit()
    conn.close()

    shutil.copy(MIGRATIONS / "003_overview_first_run.sql", migration_dir)
    migrate.run_migrations(str(db_path))
    migrate.run_migrations(str(db_path))

    conn = sqlite3.connect(db_path)
    row = conn.execute(
        "SELECT value_json, description FROM hub_settings "
        "WHERE setting_key = 'first_run_completed_at'"
    ).fetchone()
    assert json.loads(row[0]) == preserved
    assert row[1] == "Existing fact"
    conn.close()
    monkeypatch.setattr(migrate, "MIGRATIONS_DIR", original_dir)
