"""`standard_pinout` is gone, and the WiringPlanner is the only pin authority.

`standard_pinout` predated SensorRecipe and predated the planner: a device→pin
table hanging off the board profile, rendered by onboarding's old Standard
checklist. Through the planner pass it survived as a derived, drift-tested
projection because that screen still existed. It does not any more, so the
module, the column and the API field are removed together — exactly as the
module's own removal note required.

This file is the proof that removal was complete AND safe. Complete: no code
path can reach a second device→pin table. Safe: the things that legitimately
depended on the column still work — board profiles serialize, migrations
upgrade an existing install, and config revisions written when the checklist
was real remain readable, because the pins a user's hardware is actually
running are history and were never this table's to give.
"""

import io
import json
import sqlite3
import tokenize
from pathlib import Path

import pytest

from nodegarden.boards.catalog import BOARD_PROFILES
from nodegarden.db.sqlite import SQLiteManager
from nodegarden.init.migrate import run_migrations
from nodegarden.init.seed import run_seed
from nodegarden.onboarding.api import get_board_profile
from nodegarden.wiring import planner

HUB_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = HUB_ROOT.parent
ALL_IDS = [entry["board_profile_id"] for entry in BOARD_PROFILES]


@pytest.fixture
def db(tmp_path):
    path = str(tmp_path / "pinout.db")
    run_migrations(path)
    run_seed(path)
    return SQLiteManager(path)


# ── The authority is gone, not merely unused ───────────────────


def test_the_legacy_projection_module_no_longer_exists():
    """Bypassing it would leave a second answer one import away."""
    assert not (HUB_ROOT / "nodegarden/wiring/legacy_pinout.py").exists()
    with pytest.raises(ImportError):
        __import__("nodegarden.wiring.legacy_pinout")


def test_the_column_is_dropped(db):
    columns = {
        row["name"] for row in
        db.get_connection().execute("PRAGMA table_info(board_profiles)")
    }
    assert "standard_pinout_json" not in columns
    # The rest of board truth is untouched.
    assert {"pin_map_json", "preferred_resources_json",
            "standard_planning_json"} <= columns


def test_no_hub_source_names_the_retired_table():
    offenders = [
        path.relative_to(HUB_ROOT)
        for path in (HUB_ROOT / "nodegarden").rglob("*.py")
        if "standard_pinout" in path.read_text(encoding="utf-8")
    ]
    assert not offenders, offenders


def test_the_planner_never_read_it_and_still_does_not():
    text = Path(planner.__file__).read_text(encoding="utf-8")
    assert "standard_pinout" not in text
    assert "legacy_pinout" not in text


def test_board_truth_does_not_know_what_a_ph_probe_is():
    """A BoardProfile answers what the board exposes and nothing else. Sensor
    identity inside the pin table is the layering that produced four
    disagreeing pin maps."""
    from nodegarden.boards import catalog as board_catalog

    text = Path(board_catalog.__file__).read_text(encoding="utf-8")
    executable = " ".join(
        token.string
        for token in tokenize.generate_tokens(io.StringIO(text).readline)
        if token.type not in (tokenize.COMMENT, tokenize.STRING)
    )
    for device_type in ("analog_ph", "analog_ec", "ds18b20", "bme280"):
        assert device_type not in executable
    assert not hasattr(board_catalog, "legacy_standard_pinout")


# ── Removal did not break what legitimately used the column ────


@pytest.mark.parametrize("board_profile_id", ALL_IDS)
def test_every_board_profile_still_seeds_and_serializes(board_profile_id, db):
    body = get_board_profile(board_profile_id, db)

    assert "standard_pinout" not in body
    assert body["board_profile_id"] == board_profile_id
    assert body["pin_map"], "the canonical pin map is still served"
    assert body["standard_planning"] is not None
    assert body["preferred_resources"] is not None


def test_the_frontend_fixture_dropped_the_field_too():
    """The offline contract script runs against this snapshot. A fixture that
    still carried the field would let a frontend consumer come back."""
    fixture = json.loads(
        (REPO_ROOT / "frontend/src/api/__fixtures__/"
         "board-profile-devkit30.json").read_text(encoding="utf-8"))
    assert "standard_pinout" not in fixture


def test_no_frontend_source_expects_the_removed_field():
    frontend = REPO_ROOT / "frontend/src"
    if not frontend.exists():
        pytest.skip("frontend not present")
    offenders = [
        path.relative_to(frontend)
        for path in frontend.rglob("*.ts*")
        if "standard_pinout" in path.read_text(encoding="utf-8")
    ]
    assert not offenders, offenders


def test_the_frontend_legacy_maps_are_retired_with_the_old_editor():
    """Measurement-first onboarding consumes recipes, never a local map."""
    frontend = REPO_ROOT / "frontend" / "src"
    if not frontend.exists():
        pytest.skip("frontend not present")
    offenders = [
        path for path in frontend.rglob("*.ts*")
        if "TYPE_BASENAME" in path.read_text(encoding="utf-8")
    ]
    assert not offenders


def test_no_frontend_module_reads_the_boards_pin_facts():
    """`pin_map` and `preferred_resources` may be DECLARED — they are fields
    the board-profile endpoint really sends, and the type mirrors the hub.

    Reading one is different. The moment a component consumes a pin capability
    or a preference list, the frontend is deciding something electrical, and
    the planner has stopped being the only authority. The declaration lives in
    the API type module; nothing else may mention them.
    """
    frontend = REPO_ROOT / "frontend" / "src"
    if not frontend.exists():
        pytest.skip("frontend not present")
    declaration = frontend / "api" / "boardProfiles.ts"
    offenders = [
        path.relative_to(frontend)
        for path in frontend.rglob("*.ts*")
        if path != declaration
        and any(field in path.read_text(encoding="utf-8")
                for field in ("pin_map", "preferred_resources"))
    ]
    assert not offenders, offenders


# ── An existing install upgrades without losing anything ───────


def test_an_install_created_before_the_drop_upgrades(tmp_path):
    """Migration 014 runs against a database that already has the column."""
    path = str(tmp_path / "upgrade.db")
    run_migrations(path)
    run_seed(path)

    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    columns = {r["name"] for r in conn.execute("PRAGMA table_info(board_profiles)")}
    assert "standard_pinout_json" not in columns
    assert conn.execute("SELECT COUNT(*) FROM board_profiles").fetchone()[0] \
        == len(BOARD_PROFILES)

    # Re-running is a no-op rather than an error.
    run_migrations(path)
    run_seed(path)
    assert conn.execute("SELECT COUNT(*) FROM board_profiles").fetchone()[0] \
        == len(BOARD_PROFILES)


def test_a_config_revision_from_the_checklist_era_still_reads(db):
    """The pins a node is physically running were never this table's to give.

    They live on the revision that was applied, and dropping a table of
    suggestions does not reach them.
    """
    conn = db.get_connection()
    now = "2026-01-01T00:00:00Z"
    conn.execute(
        """INSERT INTO gardens (garden_id, name, created_at, updated_at)
           VALUES ('g_legacy', 'Legacy', ?, ?)""",
        (now, now),
    )
    conn.execute(
        """INSERT INTO nodes (node_id, garden_id, provisioning_state,
           discovered_at, created_at, updated_at, registration_generation)
           VALUES ('legacy', 'g_legacy', 'provisioned', ?, ?, ?, 'g1')""",
        (now, now, now),
    )
    legacy_body = {
        "power_policy": "wired",
        "devices": {"ph_1": {"pin": 34, "type": "analog_ph"}},
        "intervals": {"ph_1": 300},
    }
    conn.execute(
        """INSERT INTO node_config_revisions (node_id, config_version,
           payload_json, wiring_plan_json, origin, created_at)
           VALUES ('legacy', 1, ?, NULL, 'user_edit', ?)""",
        (json.dumps(legacy_body), now),
    )
    conn.commit()

    row = conn.execute(
        "SELECT payload_json FROM node_config_revisions "
        "WHERE node_id='legacy' AND config_version=1").fetchone()
    assert json.loads(row["payload_json"]) == legacy_body


def test_the_docs_no_longer_present_it_as_a_live_field():
    """Generated board truth and the endpoint reference must not describe a
    field the API stopped serving."""
    generated = REPO_ROOT / "docs/dev"
    for path in REPO_ROOT.glob("docs/**/*.md"):
        if "GENERATED" not in path.read_text(encoding="utf-8")[:400]:
            continue
        assert "standard_pinout" not in path.read_text(encoding="utf-8"), path
    assert generated.exists()
