"""Migrations 012 and 013: board planning eligibility, and the durable plan.

A migration that only works on a fresh database is a migration that works
until someone upgrades. Both paths are exercised here — build at the previous
version and step forward, and build from scratch — because the install that
matters most is the one that already has config revisions in it.
"""

import json
import sqlite3

import pytest

from nodegarden.boards.catalog import BOARD_PROFILES
from nodegarden.init import migrate
from nodegarden.init.migrate import run_migrations
from nodegarden.init.seed import run_seed

CREATED = "2026-08-17T09:00:00Z"

LEGACY_CONFIG = {
    "power_policy": "wired", "sbm_enabled": False,
    "power_io": None, "battery_curve": None,
    "devices": {"ph_1": {"type": "analog_ph", "pin": 34, "rom": None}},
    "intervals": {"ph_1": 30}, "camera": None,
}


def migrate_to(path, version):
    """Apply migrations up to and including ``version``."""
    all_migrations = migrate._discover_migrations()
    wanted = [entry for entry in all_migrations if entry[0] <= version]
    original = migrate._discover_migrations
    migrate._discover_migrations = lambda: wanted
    try:
        run_migrations(path)
    finally:
        migrate._discover_migrations = original


def columns(conn, table):
    return {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}


@pytest.fixture
def upgraded(tmp_path):
    """A database built at the pre-planner schema, then stepped forward.

    The row inserted before the upgrade is the point: an existing revision has
    to survive gaining a nullable sibling column, and has to stay valid with
    that column empty.
    """
    path = str(tmp_path / "upgrade.db")
    migrate_to(path, 11)

    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute(
        """INSERT INTO nodes (node_id, board_profile_id, provisioning_state,
           discovered_at, created_at, updated_at)
           VALUES ('legacy', 'bp_devkit30', 'discovered', ?, ?, ?)""",
        (CREATED,) * 3,
    )
    conn.execute(
        """INSERT INTO node_config_revisions (node_id, config_version,
           payload_json, origin, created_at)
           VALUES ('legacy', 1, ?, 'onboarding', ?)""",
        (json.dumps(LEGACY_CONFIG), CREATED),
    )
    conn.commit()
    conn.close()

    run_migrations(path)
    run_seed(path)
    return path


def open_db(path):
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    return conn


# ── Fresh database ─────────────────────────────────────────────


def test_a_fresh_database_carries_both_new_columns(tmp_path):
    path = str(tmp_path / "fresh.db")
    run_migrations(path)
    run_seed(path)
    conn = open_db(path)

    assert "wiring_plan_json" in columns(conn, "node_config_revisions")
    assert "standard_planning_json" in columns(conn, "board_profiles")


def test_every_seeded_board_states_its_planning_eligibility(tmp_path):
    path = str(tmp_path / "fresh.db")
    run_migrations(path)
    run_seed(path)
    conn = open_db(path)

    rows = conn.execute(
        "SELECT board_profile_id, standard_planning_json FROM board_profiles"
    ).fetchall()
    assert len(rows) == len(BOARD_PROFILES)
    for row in rows:
        eligibility = json.loads(row["standard_planning_json"])
        assert isinstance(eligibility["enabled"], bool)
        # A board excluded from planning must say why, or the refusal it
        # produces would have nothing to show the user.
        if not eligibility["enabled"]:
            assert eligibility["reason"]


def test_the_esp32cam_is_the_board_marked_unplannable(tmp_path):
    path = str(tmp_path / "fresh.db")
    run_migrations(path)
    run_seed(path)
    conn = open_db(path)

    excluded = {
        row["board_profile_id"]
        for row in conn.execute(
            "SELECT board_profile_id, standard_planning_json FROM board_profiles")
        if not json.loads(row["standard_planning_json"])["enabled"]
    }
    assert excluded == {"bp_esp32cam"}


# ── Existing database ──────────────────────────────────────────


def test_an_existing_revision_survives_the_upgrade_with_a_null_plan(upgraded):
    conn = open_db(upgraded)
    row = conn.execute(
        "SELECT payload_json, wiring_plan_json FROM node_config_revisions "
        "WHERE node_id='legacy' AND config_version=1").fetchone()

    assert row["wiring_plan_json"] is None
    assert json.loads(row["payload_json"]) == LEGACY_CONFIG


def test_an_upgraded_install_picks_up_planning_eligibility(upgraded):
    """Board profiles are reference data, rewritten by the seed on every
    startup, so an install that booted before this pass gains the fact."""
    conn = open_db(upgraded)
    row = conn.execute(
        "SELECT standard_planning_json FROM board_profiles "
        "WHERE board_profile_id='bp_esp32cam'").fetchone()
    assert json.loads(row["standard_planning_json"])["enabled"] is False


def test_a_plan_written_after_the_upgrade_reads_back_losslessly(upgraded):
    conn = open_db(upgraded)
    plan = {
        "plan_schema_version": 1, "planner_version": 1,
        "node_id": "legacy",
        "devices": [{"device_id": "soil_1", "recipe_id": "soil_x",
                     "match_provenance": {"match_method": "visual_match"}}],
        "config_devices": {"soil_1": {"type": "analog_soil", "pin": 34}},
        # Non-ASCII survives the round trip: the 4.7 kΩ resistor's description
        # carries an ohm sign, and it is the one part a user must not misread.
        "note": "4.7 kΩ resistor",
    }
    conn.execute(
        """INSERT INTO node_config_revisions (node_id, config_version,
           payload_json, wiring_plan_json, origin, created_at)
           VALUES ('legacy', 2, ?, ?, 'user_edit', ?)""",
        (json.dumps(LEGACY_CONFIG), json.dumps(plan), CREATED),
    )
    conn.commit()

    row = conn.execute(
        "SELECT wiring_plan_json FROM node_config_revisions "
        "WHERE node_id='legacy' AND config_version=2").fetchone()
    assert json.loads(row["wiring_plan_json"]) == plan


def test_null_and_populated_plans_coexist_on_one_node(upgraded):
    conn = open_db(upgraded)
    conn.execute(
        """INSERT INTO node_config_revisions (node_id, config_version,
           payload_json, wiring_plan_json, origin, created_at)
           VALUES ('legacy', 3, ?, '{}', 'user_edit', ?)""",
        (json.dumps(LEGACY_CONFIG), CREATED),
    )
    conn.commit()

    rows = conn.execute(
        "SELECT config_version, wiring_plan_json FROM node_config_revisions "
        "WHERE node_id='legacy' ORDER BY config_version").fetchall()
    assert [row["wiring_plan_json"] for row in rows] == [None, "{}"]


# ── Idempotency ────────────────────────────────────────────────


def test_running_the_migrations_again_is_a_no_op(upgraded):
    conn = open_db(upgraded)
    before = conn.execute(
        "SELECT version FROM schema_version ORDER BY version").fetchall()
    conn.close()

    run_migrations(upgraded)
    run_seed(upgraded)

    conn = open_db(upgraded)
    after = conn.execute(
        "SELECT version FROM schema_version ORDER BY version").fetchall()
    assert [row["version"] for row in after] == [row["version"] for row in before]
    assert 12 in [row["version"] for row in after]
    assert 13 in [row["version"] for row in after]
