"""Config lifecycle under chaos: repeated attempts, races, and hostile ACKs.

The apply path is a distributed operation. A user presses a button, a revision
is written, a command is queued, a node answers over MQTT — and every one of
those steps can be repeated, delayed, duplicated, or answered by the wrong
party. What must never happen is the hub reporting an outcome that did not
occur for the attempt the user is looking at.

The failures being defended against are all ones that would look like success:

  a second command created while the first is still in flight
  a rejected revision leaving the previously applied one looking rejected
  an ACK for a superseded command completing the current attempt
  a late ACK resurrecting an attempt that already expired
  an ACK from a previous node generation landing on the new one

Every ACK here goes through the REAL AckHandler against a real migrated
database, because the invariants under test are database invariants and a
mocked handler would only be asserting the mock.
"""

import json

import pytest
from fastapi import FastAPI

from nodegarden.api.deps import get_db
from nodegarden.api.errors import install_error_handlers
from nodegarden.commands.ack_handler import AckHandler
from nodegarden.db.sqlite import SQLiteManager
from nodegarden.init.migrate import run_migrations
from nodegarden.init.seed import run_seed
from nodegarden.onboarding.api import router as onboarding_router
from nodegarden.recipes.catalog import recipe_by_id
from nodegarden.wiring.api import router as wiring_router
from test_journal_api import ASGITestClient

CREATED = "2026-08-17T09:00:00Z"
SOIL = "soil_capacitive_v12_compatible"
BME280 = "air_bme280_compatible"
FLOAT = "level_float_switch_2wire"
DS18B20 = "water_temp_ds18b20_3wire"

DISCOVERED = {
    "board_profile_id": "bp_devkit30",
    "discovered": {"i2c": ["bme280"], "onewire": {"ds18b20": []}},
}


def visual(instance_key, recipe_id):
    recipe = recipe_by_id(recipe_id)
    return {
        "instance_key": instance_key,
        "recipe_id": recipe_id,
        "recipe_version": recipe["recipe_version"],
        "match_provenance": {
            "match_method": "visual_match",
            "visual_profile": recipe["identification"]["visual_profile"],
        },
    }


@pytest.fixture
def db(tmp_path):
    path = str(tmp_path / "chaos.db")
    run_migrations(path)
    run_seed(path)
    manager = SQLiteManager(path)
    conn = manager.get_connection()
    conn.execute(
        """INSERT INTO nodes (node_id, name, board_profile_id,
           board_identity_source, provisioning_state, has_camera, has_microsd,
           psram_size, discovered_hardware_json, discovered_at, created_at,
           updated_at, registration_generation, generation_required)
           VALUES ('n1', 'Node', 'bp_devkit30', 'reported', 'discovered',
                   0, 0, 0, ?, ?, ?, ?, 'g-1', 1)""",
        (json.dumps(DISCOVERED), CREATED, CREATED, CREATED),
    )
    conn.execute(
        """INSERT INTO node_config_state (node_id, sync_status, created_at,
           updated_at, generation_id)
           VALUES ('n1', 'unknown', ?, ?, 'g-1')""",
        (CREATED, CREATED),
    )
    conn.commit()
    return manager


@pytest.fixture
def client(db):
    app = install_error_handlers(FastAPI())
    app.include_router(wiring_router)
    app.include_router(onboarding_router)
    app.dependency_overrides[get_db] = lambda: db
    with ASGITestClient(app) as test_client:
        yield test_client


@pytest.fixture
def acks(db):
    return AckHandler(db)


# ── Driving the lifecycle ──────────────────────────────────────


class Message:
    """The shape the MQTT client hands the handler."""

    def __init__(self, topic, payload):
        self.topic = topic
        self.payload = json.dumps(payload).encode()


def send_ack(acks, payload, node_id="n1"):
    acks.handle_message(None, None,
                        Message(f"nodegarden/{node_id}/status", payload))


def config_body(devices, fingerprint=None):
    body = {
        "power_policy": "wired", "devices": {}, "intervals": {},
        "wiring_request": {"devices": devices},
    }
    if fingerprint is not None:
        body["expected_plan_fingerprint"] = fingerprint
    return body


def preview(client, devices):
    response = client.post("/api/nodes/n1/wiring-plan",
                           json={"devices": devices})
    assert response.status_code == 200, response.text
    return response.json()


def apply(client, devices, fingerprint=None):
    """Preview then apply, the way the wizard does."""
    if fingerprint is None:
        fingerprint = preview(client, devices)["plan_fingerprint"]
    return client.post("/api/nodes/n1/config",
                       json=config_body(devices, fingerprint))


def mark_sent(db, command_id):
    """Advance a queued command the way the delivery loop would."""
    conn = db.get_connection()
    conn.execute(
        "UPDATE node_commands SET delivery_status='sent', last_sent_at=?, "
        "delivery_attempts=delivery_attempts+1 WHERE command_id=?",
        (CREATED, command_id),
    )
    conn.commit()


def command_rows(db, node_id="n1"):
    return db.get_connection().execute(
        "SELECT * FROM node_commands WHERE node_id=? ORDER BY created_at, "
        "command_id", (node_id,),
    ).fetchall()


def active_commands(db, node_id="n1"):
    return db.get_connection().execute(
        "SELECT * FROM node_commands WHERE node_id=? AND cmd_type='config' "
        "AND delivery_status IN ('pending','sent')", (node_id,),
    ).fetchall()


def config_state(db, node_id="n1"):
    return db.get_connection().execute(
        "SELECT * FROM node_config_state WHERE node_id=?", (node_id,),
    ).fetchone()


def start_attempt(client, db, devices):
    """Push a config and get it to the state a node would answer from."""
    response = apply(client, devices)
    assert response.status_code == 201, response.text
    body = response.json()
    command_id = body["command"]["command_id"]
    mark_sent(db, command_id)
    return command_id, body["desired_version"]


def expire(db, command_id):
    conn = db.get_connection()
    conn.execute(
        "UPDATE node_commands SET delivery_status='expired', terminal_at=?, "
        "failure_reason='ack_timeout', ack_deadline_at=NULL, "
        "next_attempt_at=NULL WHERE command_id=?", (CREATED, command_id))
    conn.commit()


# ═══════════════════════════════════════════════════════════════
# 1. Double submission
# ═══════════════════════════════════════════════════════════════


def test_ten_rapid_applies_create_exactly_one_command(client, db):
    """The frontend disables the button; the hub is what makes that true."""
    devices = [visual("soil", SOIL), visual("air", BME280)]
    fingerprint = preview(client, devices)["plan_fingerprint"]

    statuses = [apply(client, devices, fingerprint).status_code
                for _ in range(10)]
    assert statuses[0] == 201
    # Identical config, so the hub answers "this is already what you asked
    # for" rather than creating a second revision or a second command.
    assert all(status in (200, 201, 409) for status in statuses)
    assert statuses.count(201) == 1

    assert len(active_commands(db)) == 1
    assert len(command_rows(db)) == 1
    assert db.get_connection().execute(
        "SELECT COUNT(*) FROM node_config_revisions").fetchone()[0] == 1


def test_a_different_config_while_one_is_in_flight_is_refused(client, db):
    """Not merged, not queued behind it — refused, so the user is told."""
    start_attempt(client, db, [visual("soil", SOIL)])
    response = apply(client, [visual("soil", SOIL), visual("level", FLOAT)])
    assert response.status_code == 409
    assert response.json()["detail"]["error"] == "config_pending"
    assert len(active_commands(db)) == 1


def test_a_refused_second_push_creates_no_revision(client, db):
    start_attempt(client, db, [visual("soil", SOIL)])
    before = db.get_connection().execute(
        "SELECT COUNT(*) FROM node_config_revisions").fetchone()[0]
    apply(client, [visual("soil", SOIL), visual("level", FLOAT)])
    after = db.get_connection().execute(
        "SELECT COUNT(*) FROM node_config_revisions").fetchone()[0]
    assert before == after


# ═══════════════════════════════════════════════════════════════
# 2. The plan changing underfoot
# ═══════════════════════════════════════════════════════════════


def test_applying_a_fingerprint_the_user_never_saw_is_refused(client, db):
    """The wiring the user reviewed is the wiring that gets stored, or nothing
    does."""
    devices = [visual("soil", SOIL)]
    response = client.post("/api/nodes/n1/config",
                           json=config_body(devices, "0" * 64))
    assert response.status_code == 409
    assert response.json()["detail"]["error"] == "wiring_plan_changed"
    assert len(command_rows(db)) == 0
    assert db.get_connection().execute(
        "SELECT COUNT(*) FROM node_config_revisions").fetchone()[0] == 0


def test_a_plan_that_moves_between_review_and_apply_is_refused_then_accepted(
    client, db,
):
    """The whole point of the fingerprint, exercised as the user meets it."""
    devices = [visual("soil", SOIL)]
    stale = preview(client, devices)["plan_fingerprint"]

    # The node's board identity is corrected while the user is on Review.
    conn = db.get_connection()
    conn.execute("UPDATE nodes SET board_profile_id='bp_firebeetle' "
                 "WHERE node_id='n1'")
    conn.commit()

    refused = client.post("/api/nodes/n1/config",
                          json=config_body(devices, stale))
    assert refused.status_code == 409
    assert refused.json()["detail"]["error"] == "wiring_plan_changed"
    assert len(command_rows(db)) == 0

    # The user reviews the new plan and applies that.
    fresh = preview(client, devices)["plan_fingerprint"]
    assert fresh != stale
    accepted = client.post("/api/nodes/n1/config",
                           json=config_body(devices, fresh))
    assert accepted.status_code == 201
    assert len(command_rows(db)) == 1


@pytest.mark.parametrize("run", range(5))
def test_the_plan_changed_race_is_refused_every_time(client, db, run):
    """Repeated, because a guard that holds once may be holding by accident."""
    devices = [visual("soil", SOIL), visual("probe", DS18B20)]
    stale = preview(client, devices)["plan_fingerprint"]
    conn = db.get_connection()
    conn.execute("UPDATE nodes SET board_profile_id=? WHERE node_id='n1'",
                 ("bp_firebeetle" if run % 2 else "bp_devkit38",))
    conn.commit()
    response = client.post("/api/nodes/n1/config",
                           json=config_body(devices, stale))
    assert response.status_code == 409
    assert len(command_rows(db)) == 0


# ═══════════════════════════════════════════════════════════════
# 3. Hostile and duplicate ACKs
# ═══════════════════════════════════════════════════════════════


def test_the_same_applied_ack_repeated_is_idempotent(client, db, acks):
    command_id, version = start_attempt(client, db, [visual("soil", SOIL)])
    ack = {"cmd": "config", "status": "applied", "command_id": command_id,
           "config_version": version, "node_generation": "g-1"}

    for _ in range(20):
        send_ack(acks, ack)

    rows = [row for row in command_rows(db) if row["command_id"] == command_id]
    assert len(rows) == 1
    assert rows[0]["delivery_status"] == "completed"
    assert rows[0]["ack_status"] == "applied"
    state = config_state(db)
    assert state["last_applied_config_version"] == version
    assert state["sync_status"] == "in_sync"
    # One revision, one command, whatever the broker redelivered.
    assert db.get_connection().execute(
        "SELECT COUNT(*) FROM node_config_revisions").fetchone()[0] == 1


def test_an_ack_for_the_wrong_command_id_completes_nothing(client, db, acks):
    command_id, version = start_attempt(client, db, [visual("soil", SOIL)])
    for wrong in ("not-a-command", "", None, 42, command_id + "x"):
        send_ack(acks, {"cmd": "config", "status": "applied",
                        "command_id": wrong, "config_version": version,
                        "node_generation": "g-1"})
    row = command_rows(db)[0]
    assert row["delivery_status"] == "sent"
    assert row["ack_status"] is None
    assert config_state(db)["last_applied_config_version"] is None


def test_an_ack_naming_the_wrong_config_version_still_binds_to_its_command(
    client, db, acks,
):
    """The command id is the correlation. The version in the payload is the
    node repeating itself, and the hub records the version the COMMAND carried
    rather than the one the message claimed."""
    command_id, version = start_attempt(client, db, [visual("soil", SOIL)])
    send_ack(acks, {"cmd": "config", "status": "applied",
                    "command_id": command_id, "config_version": version + 999,
                    "node_generation": "g-1"})
    assert config_state(db)["last_applied_config_version"] == version


def test_an_ack_from_another_generation_is_ignored(client, db, acks):
    """This is what keeps a reassociated node from being finished by the
    previous registration's node."""
    command_id, version = start_attempt(client, db, [visual("soil", SOIL)])
    for generation in ("g-0", "g-2", "", None, 7):
        send_ack(acks, {"cmd": "config", "status": "applied",
                        "command_id": command_id, "config_version": version,
                        "node_generation": generation})
    row = command_rows(db)[0]
    assert row["delivery_status"] == "sent"
    assert config_state(db)["last_applied_config_version"] is None


def test_an_ack_with_no_generation_is_ignored_when_one_is_required(
    client, db, acks,
):
    command_id, version = start_attempt(client, db, [visual("soil", SOIL)])
    send_ack(acks, {"cmd": "config", "status": "applied",
                    "command_id": command_id, "config_version": version})
    assert command_rows(db)[0]["delivery_status"] == "sent"


@pytest.mark.parametrize("status", ["", "ok", "success", "APPLIED", None, 1,
                                    "done", "failed"])
def test_an_unknown_ack_status_changes_nothing(client, db, acks, status):
    command_id, version = start_attempt(client, db, [visual("soil", SOIL)])
    send_ack(acks, {"cmd": "config", "status": status,
                    "command_id": command_id, "config_version": version,
                    "node_generation": "g-1"})
    assert command_rows(db)[0]["delivery_status"] == "sent"


@pytest.mark.parametrize("payload", [
    b"", b"not json", b"[]", b"null", b'{"cmd": "config"}',
    b'{"status": "applied"}', b'"a string"', b"\xff\xfe",
])
def test_a_malformed_status_message_is_survived(db, acks, payload):
    """The handler runs inside the MQTT callback: an exception here would take
    out message processing for every node."""
    message = Message("nodegarden/n1/status", {})
    message.payload = payload
    acks.handle_message(None, None, message)


def test_a_late_ack_never_resurrects_an_expired_attempt(client, db, acks):
    """The high-value distributed-systems edge case: the node answers after the
    hub has already given up."""
    command_id, version = start_attempt(client, db, [visual("soil", SOIL)])
    expire(db, command_id)

    for status in ("applied", "rejected", "applied"):
        send_ack(acks, {"cmd": "config", "status": status,
                        "command_id": command_id, "config_version": version,
                        "node_generation": "g-1"})

    row = command_rows(db)[0]
    assert row["delivery_status"] == "expired", "an expired command was revived"
    assert row["ack_status"] is None
    state = config_state(db)
    assert state["last_applied_config_version"] is None
    assert state["sync_status"] != "in_sync"


def test_a_late_ack_never_rewrites_a_rejection(client, db, acks):
    command_id, version = start_attempt(client, db, [visual("soil", SOIL)])
    send_ack(acks, {"cmd": "config", "status": "rejected",
                    "command_id": command_id, "config_version": version,
                    "node_generation": "g-1", "reason": "bad_pin"})
    assert config_state(db)["sync_status"] == "rejected"

    # The node changes its mind. History does not.
    for _ in range(5):
        send_ack(acks, {"cmd": "config", "status": "applied",
                        "command_id": command_id, "config_version": version,
                        "node_generation": "g-1"})
    row = command_rows(db)[0]
    assert row["ack_status"] == "rejected"
    assert row["delivery_status"] == "failed"
    state = config_state(db)
    assert state["last_applied_config_version"] is None
    assert state["last_rejected_config_version"] == version
    assert state["sync_status"] == "rejected"


# ═══════════════════════════════════════════════════════════════
# 4. Reassociation
# ═══════════════════════════════════════════════════════════════


def reassociate(db, generation, number=2):
    """Re-register the same hardware as a new node.

    A generation is a row in ``node_lifecycle_history``, not just a string on
    ``nodes`` — the revision-lifecycle trigger writes against it, and the
    foreign key is what stops a revision from being attributed to a generation
    that never existed. Faking it with an UPDATE alone raises, which is the
    schema doing its job.
    """
    conn = db.get_connection()
    conn.execute(
        """INSERT INTO node_lifecycle_history (generation_id, node_id,
           generation_number, node_name, board_profile_id, discovered_at,
           created_at)
           VALUES (?, 'n1', ?, 'Node', 'bp_devkit30', ?, ?)""",
        (generation, number, CREATED, CREATED),
    )
    conn.execute(
        "UPDATE nodes SET registration_generation=?, generation_required=1 "
        "WHERE node_id='n1'", (generation,))
    conn.execute(
        "UPDATE node_config_state SET generation_id=? WHERE node_id='n1'",
        (generation,))
    conn.commit()


def test_a_previous_generations_ack_cannot_finish_the_new_one(
    client, db, acks,
):
    old_command, old_version = start_attempt(client, db, [visual("soil", SOIL)])
    reassociate(db, "g-2")

    # The old node finally answers, long after it stopped being this node.
    send_ack(acks, {"cmd": "config", "status": "applied",
                    "command_id": old_command, "config_version": old_version,
                    "node_generation": "g-1"})
    assert config_state(db)["last_applied_config_version"] is None

    # And it cannot be laundered by claiming the new generation either: the
    # command itself belongs to the old one.
    send_ack(acks, {"cmd": "config", "status": "applied",
                    "command_id": old_command, "config_version": old_version,
                    "node_generation": "g-2"})
    assert config_state(db)["last_applied_config_version"] is None


def test_the_new_generation_completes_on_its_own_command(client, db, acks):
    start_attempt(client, db, [visual("soil", SOIL)])
    reassociate(db, "g-2")
    # Release the previous generation's command so a new push is allowed.
    expire(db, command_rows(db)[0]["command_id"])

    new_command, new_version = start_attempt(
        client, db, [visual("soil", SOIL), visual("level", FLOAT)])
    send_ack(acks, {"cmd": "config", "status": "applied",
                    "command_id": new_command, "config_version": new_version,
                    "node_generation": "g-2"})
    state = config_state(db)
    assert state["last_applied_config_version"] == new_version
    assert state["sync_status"] == "in_sync"


# ═══════════════════════════════════════════════════════════════
# 5. Fifty attempts of mixed outcomes
# ═══════════════════════════════════════════════════════════════


OUTCOMES = ["applied", "rejected", "expired", "applied", "delayed_applied",
            "rejected", "applied", "expired", "applied", "rejected"]


def test_fifty_mixed_config_attempts_never_corrupt_the_current_state(
    client, db, acks,
):
    """The sequence torture. At every phase the state must describe the
    attempt that just finished, and no earlier one.

    An old success leaking into a later failure is the specific bug: the user
    is looking at a node that has just been rejected, and the screen says the
    configuration was applied.
    """
    # Enough distinct configs that no two consecutive attempts are identical —
    # an identical body is answered idempotently rather than as a new attempt.
    variants = [
        [visual("soil", SOIL)],
        [visual("soil", SOIL), visual("level", FLOAT)],
        [visual("soil", SOIL), visual("probe", DS18B20)],
        [visual("air", BME280), visual("soil", SOIL)],
        [visual("level", FLOAT)],
    ]

    applied_version = None
    rejected_version = None

    for attempt in range(50):
        devices = variants[attempt % len(variants)]
        outcome = OUTCOMES[attempt % len(OUTCOMES)]

        assert active_commands(db) == [], (
            f"attempt {attempt}: a previous command is still active")
        command_id, version = start_attempt(client, db, devices)

        if outcome == "expired":
            expire(db, command_id)
            # A late answer arrives after the hub gave up.
            send_ack(acks, {"cmd": "config", "status": "applied",
                            "command_id": command_id,
                            "config_version": version,
                            "node_generation": "g-1"})
        else:
            status = "rejected" if outcome == "rejected" else "applied"
            send_ack(acks, {"cmd": "config", "status": status,
                            "command_id": command_id,
                            "config_version": version,
                            "node_generation": "g-1",
                            **({"reason": "bad_pin"} if status == "rejected"
                               else {})})
            if outcome == "delayed_applied":
                # QoS redelivery, twice more.
                for _ in range(2):
                    send_ack(acks, {"cmd": "config", "status": "applied",
                                    "command_id": command_id,
                                    "config_version": version,
                                    "node_generation": "g-1"})
            if status == "applied":
                applied_version = version
            else:
                rejected_version = version

        state = config_state(db)
        assert state["desired_config_version"] == version
        assert state["last_applied_config_version"] == applied_version, (
            f"attempt {attempt} ({outcome}): applied version leaked")
        assert state["last_rejected_config_version"] == rejected_version, (
            f"attempt {attempt} ({outcome}): rejected version leaked")

        if outcome == "expired":
            row = next(r for r in command_rows(db)
                       if r["command_id"] == command_id)
            assert row["delivery_status"] == "expired"
            assert row["ack_status"] is None

    # Every attempt is still on record, exactly once.
    rows = command_rows(db)
    assert len(rows) == 50
    assert len({row["command_id"] for row in rows}) == 50
    assert db.get_connection().execute(
        "SELECT COUNT(*) FROM node_config_revisions").fetchone()[0] == 50
    assert active_commands(db) == []


def test_every_revision_keeps_the_wiring_plan_it_was_created_with(client, db,
                                                                  acks):
    """A rejected revision keeps its plan historically; the applied one stays
    current. Neither is recomputed."""
    seen = {}
    for index, devices in enumerate((
        [visual("soil", SOIL)],
        [visual("soil", SOIL), visual("level", FLOAT)],
        [visual("air", BME280), visual("probe", DS18B20)],
    )):
        command_id, version = start_attempt(client, db, devices)
        send_ack(acks, {"cmd": "config", "status":
                        "rejected" if index == 1 else "applied",
                        "command_id": command_id, "config_version": version,
                        "node_generation": "g-1",
                        **({"reason": "nope"} if index == 1 else {})})
        seen[version] = len(devices)

    rows = db.get_connection().execute(
        "SELECT config_version, wiring_plan_json FROM node_config_revisions "
        "WHERE node_id='n1' ORDER BY config_version").fetchall()
    assert len(rows) == 3
    for row in rows:
        plan = json.loads(row["wiring_plan_json"])
        assert len(plan["devices"]) == seen[row["config_version"]], (
            "a stored plan no longer describes the revision it was made for")


# ═══════════════════════════════════════════════════════════════
# 6. Restart reconstruction
# ═══════════════════════════════════════════════════════════════


def reopen(db):
    """Everything the hub keeps in memory, gone."""
    path = db._db_path
    db.close()
    return SQLiteManager(path)


@pytest.mark.parametrize("phase", ["pending", "sent", "applied", "rejected",
                                   "expired"])
def test_state_reconstructs_from_the_database_after_a_restart(
    client, db, acks, phase,
):
    """No frontend state, no in-memory session. The hub's answer after a
    restart is whatever the database says, and it has to be the same answer."""
    devices = [visual("soil", SOIL), visual("air", BME280)]
    response = apply(client, devices)
    assert response.status_code == 201
    command_id = response.json()["command"]["command_id"]
    version = response.json()["desired_version"]

    if phase != "pending":
        mark_sent(db, command_id)
    if phase == "applied":
        send_ack(acks, {"cmd": "config", "status": "applied",
                        "command_id": command_id, "config_version": version,
                        "node_generation": "g-1"})
    elif phase == "rejected":
        send_ack(acks, {"cmd": "config", "status": "rejected",
                        "command_id": command_id, "config_version": version,
                        "node_generation": "g-1", "reason": "bad_pin"})
    elif phase == "expired":
        expire(db, command_id)

    before = dict(config_state(db))
    before_commands = [dict(row) for row in command_rows(db)]
    before_plan = db.get_connection().execute(
        "SELECT wiring_plan_json FROM node_config_revisions "
        "WHERE node_id='n1' AND config_version=?", (version,)).fetchone()[0]

    restarted = reopen(db)
    try:
        assert dict(config_state(restarted)) == before
        assert [dict(row) for row in command_rows(restarted)] == before_commands
        after_plan = restarted.get_connection().execute(
            "SELECT wiring_plan_json FROM node_config_revisions "
            "WHERE node_id='n1' AND config_version=?", (version,)).fetchone()[0]
        assert after_plan == before_plan
        assert json.loads(after_plan)["devices"], "the stored plan survived empty"
    finally:
        restarted.close()


def test_a_historical_plan_stays_readable_after_later_revisions(client, db,
                                                                acks):
    command_id, first = start_attempt(client, db, [visual("soil", SOIL)])
    send_ack(acks, {"cmd": "config", "status": "applied",
                    "command_id": command_id, "config_version": first,
                    "node_generation": "g-1"})
    original = client.get(
        f"/api/nodes/n1/config/revisions/{first}").json()

    command_id, second = start_attempt(
        client, db, [visual("soil", SOIL), visual("level", FLOAT)])
    send_ack(acks, {"cmd": "config", "status": "applied",
                    "command_id": command_id, "config_version": second,
                    "node_generation": "g-1"})

    again = client.get(f"/api/nodes/n1/config/revisions/{first}").json()
    assert again == original, "a historical revision changed under a new one"


# ═══════════════════════════════════════════════════════════════
# 7. Fresh installs are repeatable
# ═══════════════════════════════════════════════════════════════


@pytest.mark.parametrize("run", range(4))
def test_a_fresh_stack_bootstraps_identically_every_time(tmp_path, run):
    """Migrations and seed on a clean database, repeatedly. Nothing here may
    depend on data an earlier install left behind."""
    path = str(tmp_path / f"fresh-{run}.db")
    run_migrations(path)
    run_seed(path)
    manager = SQLiteManager(path)
    try:
        conn = manager.get_connection()
        applied = [row[0] for row in conn.execute(
            "SELECT version FROM schema_version ORDER BY version")]
        assert applied == sorted(applied)
        assert len(applied) == len(set(applied))
        assert 14 in applied, "migration 014 did not apply to a clean database"

        # The retired pin authority must not come back with a fresh install.
        tables = {row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'")}
        assert "standard_pinout" not in tables

        # Board profiles are seeded and plannable without any stored pin map.
        boards = {row[0] for row in conn.execute(
            "SELECT board_profile_id FROM board_profiles")}
        assert {"bp_devkit30", "bp_devkit38", "bp_firebeetle",
                "bp_esp32cam"} <= boards
    finally:
        manager.close()


def test_migrations_are_idempotent_when_run_again(tmp_path):
    path = str(tmp_path / "twice.db")
    run_migrations(path)
    run_seed(path)
    manager = SQLiteManager(path)
    first = [tuple(row) for row in manager.get_connection().execute(
        "SELECT version FROM schema_version ORDER BY version")]
    manager.close()

    run_migrations(path)
    run_seed(path)
    manager = SQLiteManager(path)
    try:
        second = [tuple(row) for row in manager.get_connection().execute(
            "SELECT version FROM schema_version ORDER BY version")]
        assert first == second
    finally:
        manager.close()
