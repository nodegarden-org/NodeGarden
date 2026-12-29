"""Board identity: flash-time declaration -> NVS -> hardware_info -> nodes.

The hub cannot detect which carrier board an ESP32 is soldered to. chip_model,
flash_size and psram_size describe the silicon; a bare DevKit and a FireBeetle
report the same ones while wiring their I2C pins differently. Board identity is
therefore a declaration made at flash time and reported back by the node, and
the hub's only honest options are "the node told me" or "I do not know".

These tests use the real seeded board_profiles rather than a hardcoded copy, so
a profile renamed in the seed fails here instead of drifting silently.
"""

import json
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from nodegarden.api.nodes import PatchNodeRequest, delete_node, patch_node
from nodegarden.db.sqlite import SQLiteManager
from nodegarden.init.migrate import run_migrations
from nodegarden.init.seed import run_seed
from nodegarden.node_detail.service import build_node_snapshot
from nodegarden.onboarding.api import ConfigBody, list_discovered, validate_config
from nodegarden.onboarding.discovery_handler import DiscoveryHandler

NOW = "2026-08-16T12:00:00Z"


def remove_node(db, node_id="hw1"):
    """End the active registration through the production removal path."""
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace()))
    delete_node(node_id, request, db)


@pytest.fixture
def db(tmp_path):
    path = str(tmp_path / "identity.db")
    run_migrations(path)
    run_seed(path)
    return SQLiteManager(path)


def seeded_board_ids(db):
    return [
        row["board_profile_id"]
        for row in db.get_connection().execute(
            "SELECT board_profile_id FROM board_profiles ORDER BY board_profile_id"
        ).fetchall()
    ]


def announce(db, node_id="hw1", **payload):
    """Publish a hardware_info exactly as an unprovisioned node does."""
    body = {"chip_model": "ESP32-D0WDQ6", "flash_size": 4194304, "psram_size": 0}
    body.update(payload)
    DiscoveryHandler(db)._process(
        f"nodegarden/unprovisioned/{node_id}/hardware_info",
        json.dumps(body).encode(),
    )


def node(db, node_id="hw1"):
    return db.get_connection().execute(
        "SELECT * FROM nodes WHERE node_id = ?", (node_id,)
    ).fetchone()


# ── Reported identity is stored verbatim ───────────────────────


def test_every_seeded_board_survives_discovery_unchanged(db):
    """The id the hub can flash is the id it must be able to read back."""
    for board_id in seeded_board_ids(db):
        node_id = f"n_{board_id}"
        announce(db, node_id, board_profile_id=board_id)

        row = node(db, node_id)
        assert row["board_profile_id"] == board_id, (
            f"node reported {board_id}, hub stored {row['board_profile_id']}"
        )
        assert row["board_identity_source"] == "reported"


def test_firebeetle_is_not_collapsed_into_the_devkit_default(db):
    announce(db, board_profile_id="bp_firebeetle")

    row = node(db)
    assert row["board_profile_id"] == "bp_firebeetle"
    assert row["board_identity_source"] == "reported"


def test_devkit38_is_not_collapsed_into_devkit30(db):
    """Both are bare DevKits with identical silicon — only the report separates them."""
    announce(db, board_profile_id="bp_devkit38")

    row = node(db)
    assert row["board_profile_id"] == "bp_devkit38"
    assert row["board_identity_source"] == "reported"


def test_esp32cam_identity_does_not_depend_on_the_camera_module_field(db):
    """The old fallback inferred bp_esp32cam from camera_module.

    Production firmware never published that field, so the inference resolved
    real camera boards to bp_devkit30. Identity now comes from the declaration
    alone, and a payload without camera_module must still be an ESP32-CAM.
    """
    announce(db, board_profile_id="bp_esp32cam")

    row = node(db)
    assert "camera_module" not in json.loads(row["discovered_hardware_json"])
    assert row["board_profile_id"] == "bp_esp32cam"
    assert row["board_identity_source"] == "reported"


def test_camera_module_alone_does_not_make_a_node_an_esp32cam(db):
    """camera_module reports attached hardware; it is not an identity claim."""
    announce(db, camera_module=True, microsd=True)

    row = node(db)
    assert row["board_profile_id"] is None
    assert row["board_identity_source"] == "unknown"
    # The capability facts keep their own, separate meaning.
    assert row["has_camera"] == 1
    assert row["has_microsd"] == 1


# ── Missing and invalid declarations ───────────────────────────


def test_missing_board_id_is_unknown_not_a_devkit_guess(db):
    """Legacy firmware predates the field. Silence is not evidence of a DevKit."""
    announce(db)

    row = node(db)
    assert row["board_profile_id"] is None, (
        "discovery guessed a board from a payload that never named one"
    )
    assert row["board_identity_source"] == "unknown"


@pytest.mark.parametrize(
    "reported",
    [
        "bp_from_a_newer_hub",   # board this hub build does not ship
        "esp32_devkit_38pin",    # hub-side profile_key, not the firmware id
        "",                      # unprovisioned NVS
        "   ",
    ],
)
def test_unrecognised_board_id_is_recorded_as_unknown(db, reported):
    announce(db, board_profile_id=reported)

    row = node(db)
    assert row is not None, "discovery dropped the node instead of recording it"
    assert row["board_profile_id"] is None, "an unknown id was silently mapped"
    assert row["board_identity_source"] == "unknown"


def test_unrecognised_board_id_keeps_the_node_onboardable(db):
    """The node still has to be reachable — a bad id is a labelling problem."""
    announce(db, board_profile_id="bp_from_a_newer_hub")

    row = node(db)
    assert row["provisioning_state"] == "discovered"
    assert row["chip_model"] == "ESP32-D0WDQ6"
    conn = db.get_connection()
    assert conn.execute(
        "SELECT 1 FROM node_runtime_state WHERE node_id = 'hw1'"
    ).fetchone(), "runtime state was not created"


def test_non_string_board_id_does_not_crash_discovery(db):
    announce(db, board_profile_id={"id": "bp_devkit30"})

    row = node(db)
    assert row is not None
    assert row["board_profile_id"] is None
    assert row["board_identity_source"] == "unknown"


def test_unrecognised_board_id_is_logged_as_a_mismatch(db, caplog):
    with caplog.at_level("WARNING"):
        announce(db, board_profile_id="bp_from_a_newer_hub")

    assert "bp_from_a_newer_hub" in caplog.text
    assert "hw1" in caplog.text


# ── Re-discovery: legacy identity can be upgraded ──────────────


def test_reflashed_legacy_node_upgrades_unknown_to_reported(db):
    """A node first seen on old firmware, then reflashed and re-announcing."""
    announce(db)
    assert node(db)["board_identity_source"] == "unknown"
    first_generation = node(db)["registration_generation"]

    announce(db, board_profile_id="bp_firebeetle")

    row = node(db)
    assert row["board_profile_id"] == "bp_firebeetle"
    assert row["board_identity_source"] == "reported"
    assert row["registration_generation"] == first_generation, (
        "re-announcement within a generation must not reset the node"
    )


def test_a_later_silent_payload_does_not_erase_a_reported_identity(db):
    """Downgraded firmware, or a truncated payload, is not a retraction."""
    announce(db, board_profile_id="bp_devkit38")
    announce(db)

    row = node(db)
    assert row["board_profile_id"] == "bp_devkit38"
    assert row["board_identity_source"] == "reported"


def test_a_later_invalid_payload_does_not_erase_a_reported_identity(db):
    announce(db, board_profile_id="bp_esp32cam")
    announce(db, board_profile_id="bp_garbage")

    row = node(db)
    assert row["board_profile_id"] == "bp_esp32cam"
    assert row["board_identity_source"] == "reported"


def test_a_reported_identity_can_be_corrected_by_a_reflash(db):
    """Reflashing to the right profile is how a wrong declaration is fixed."""
    announce(db, board_profile_id="bp_devkit30")
    announce(db, board_profile_id="bp_devkit38")

    row = node(db)
    assert row["board_profile_id"] == "bp_devkit38"
    assert row["board_identity_source"] == "reported"


def test_reassociation_takes_identity_from_the_new_payload_alone(db):
    """A new generation is a new node as far as identity is concerned."""
    announce(db, board_profile_id="bp_esp32cam")
    remove_node(db)

    announce(db, board_profile_id="bp_firebeetle")

    row = node(db)
    assert row["board_profile_id"] == "bp_firebeetle"
    assert row["board_identity_source"] == "reported"
    conn = db.get_connection()
    history = conn.execute(
        "SELECT board_profile_id FROM node_lifecycle_history "
        "WHERE node_id = 'hw1' ORDER BY generation_number"
    ).fetchall()
    assert history[-1]["board_profile_id"] == "bp_firebeetle"


def test_reassociation_without_a_declaration_does_not_inherit_the_old_board(db):
    announce(db, board_profile_id="bp_esp32cam")
    remove_node(db)

    announce(db)

    row = node(db)
    assert row["board_profile_id"] is None
    assert row["board_identity_source"] == "unknown"


# ── Migration semantics ────────────────────────────────────────


def test_existing_rows_are_untrusted_rather_than_destroyed(tmp_path):
    """Legacy installs keep their board value, but it stops being authoritative.

    Every pre-existing row was written by the guessing path, so none of them is
    evidence. Nulling them would break provisioned installs whose config already
    validated against that pin map; marking them 'unknown' keeps the data and
    removes the false authority.
    """
    path = str(tmp_path / "legacy.db")
    run_migrations(path)
    run_seed(path)
    legacy = SQLiteManager(path)
    conn = legacy.get_connection()
    conn.execute(
        "INSERT INTO gardens VALUES ('g1', 'Reservoir', NULL, 0, ?, ?)",
        (NOW, NOW),
    )
    conn.execute(
        """INSERT INTO nodes (node_id, name, garden_id, board_profile_id,
           provisioning_state, discovered_at, provisioned_at,
           created_at, updated_at)
           VALUES ('legacy', 'Old Node', 'g1', 'bp_devkit30', 'provisioned',
                   ?, ?, ?, ?)""",
        (NOW, NOW, NOW, NOW),
    )
    conn.commit()

    row = node(legacy, "legacy")
    assert row["board_profile_id"] == "bp_devkit30", "user data was rewritten"
    assert row["board_identity_source"] == "unknown", (
        "a legacy bp_devkit30 must not read as a trusted identity"
    )


# ── Manual selection (backend only; no picker UI in this pass) ─


def patch(db, node_id="hw1", **fields):
    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace()))
    return patch_node(node_id, PatchNodeRequest(**fields), request, db)


def test_manual_selection_resolves_an_unknown_legacy_board(db):
    """The Alpha fallback: firmware never said, so the user does."""
    announce(db)
    assert node(db)["board_identity_source"] == "unknown"

    result = patch(db, board_profile_id="bp_firebeetle")

    assert result["board_profile_id"] == "bp_firebeetle"
    assert result["board_identity_source"] == "manual"
    assert node(db)["board_profile_id"] == "bp_firebeetle"


def test_manual_selection_cannot_override_a_reported_board(db):
    """The node is authoritative about the board it was flashed with."""
    announce(db, board_profile_id="bp_esp32cam")

    with pytest.raises(HTTPException) as raised:
        patch(db, board_profile_id="bp_devkit30")

    assert raised.value.status_code == 409
    assert node(db)["board_profile_id"] == "bp_esp32cam"
    assert node(db)["board_identity_source"] == "reported"


def test_manual_selection_rejects_a_board_the_hub_does_not_know(db):
    announce(db)

    with pytest.raises(HTTPException) as raised:
        patch(db, board_profile_id="bp_not_a_board")

    assert raised.value.status_code == 422
    assert node(db)["board_identity_source"] == "unknown"


def test_confirming_a_legacy_value_upgrades_it_from_unknown_to_manual(db):
    """Same id, different standing: a guess the user has now vouched for."""
    announce(db)
    db.get_connection().execute(
        "UPDATE nodes SET board_profile_id = 'bp_devkit30' WHERE node_id = 'hw1'"
    )
    db.get_connection().commit()

    result = patch(db, board_profile_id="bp_devkit30")

    assert result["board_identity_source"] == "manual"


def test_unrelated_edits_do_not_touch_board_identity(db):
    announce(db)

    patch(db, name="Reservoir")

    assert node(db)["board_identity_source"] == "unknown"
    assert node(db)["board_profile_id"] is None


# ── API exposure for the future onboarding picker ──────────────


def test_discovery_listing_distinguishes_reported_from_unknown(db):
    announce(db, "reported_node", board_profile_id="bp_firebeetle")
    announce(db, "legacy_node")

    items = {i["node_id"]: i for i in list_discovered(db)["items"]}

    assert items["reported_node"]["board_identity_source"] == "reported"
    assert items["reported_node"]["board_profile_id"] == "bp_firebeetle"
    assert items["legacy_node"]["board_identity_source"] == "unknown"
    assert items["legacy_node"]["board_profile_id"] is None
    assert items["legacy_node"]["board_display_name"] is None


def test_unknown_board_falls_back_to_chip_level_pin_validation(db):
    """No board means no pin_map — validation degrades, it does not break.

    Before, an unknown board still carried bp_devkit30 and was validated
    against the wrong pin map. Validating against chip-level capability only
    is both honest and safer.
    """
    announce(db)

    result = validate_config(
        "hw1",
        ConfigBody(devices={"ph_1": {"type": "analog_ph", "pin": 34}},
                   intervals={"ph_1": 60}),
        db,
    )

    assert result["valid"] is True, result["errors"]


def test_node_detail_carries_board_identity_provenance(db):
    announce(db, board_profile_id="bp_devkit38")

    snapshot = build_node_snapshot(db.get_connection(), "hw1")

    assert snapshot.board_profile_id == "bp_devkit38"
    assert snapshot.board_identity_source == "reported"


def test_node_detail_reports_unknown_board_without_a_display_name(db):
    announce(db)

    snapshot = build_node_snapshot(db.get_connection(), "hw1")

    assert snapshot.board_profile_id is None
    assert snapshot.board_display_name is None
    assert snapshot.board_identity_source == "unknown"


def test_provenance_column_rejects_undefined_states(db):
    announce(db, board_profile_id="bp_devkit30")
    conn = db.get_connection()

    with pytest.raises(Exception):
        conn.execute(
            "UPDATE nodes SET board_identity_source = 'guessed' "
            "WHERE node_id = 'hw1'"
        )
