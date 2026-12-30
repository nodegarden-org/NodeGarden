"""Qualification of the reinstall / recovery lifecycle.

THE DEFECT
----------
Reflashing a node erased ng_cfg. The node rebooted with no configuration,
subscribed to `nodegarden/unprovisioned/<id>/cmd` and announced itself there.
The hub carried on recording it as provisioned / in_sync and carried on
addressing it on `nodegarden/<id>/cmd`, which nothing was listening to. The
node was online, healthy and unreachable, and nothing in the product said so.

WHAT THESE TESTS PIN DOWN
-------------------------
1. The hub notices, and only on genuine protocol evidence — a duplicate
   announcement from a healthy node must never look like a reflash.
2. The user keeps their node: same node_id, same name, same garden, same
   history.
3. Nothing from before the erase can complete against what comes after it.
4. Configuration and calibration come back through the ordinary command
   lifecycle, not through a side door, and not by inventing values.
"""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest
from fastapi import FastAPI

from test_journal_api import ASGITestClient
from test_mqtt_credentials import IsolatedBroker, requires_broker, requires_mosquitto_passwd

from nodegarden.api.nodes import delete_node
from nodegarden.commands.ack_handler import AckHandler
from nodegarden.commands.service import create_command
from nodegarden.db.sqlite import SQLiteManager
from nodegarden.flash.recovery import (
    CONTINUITY_REINSTALL,
    open_recovery_state,
)
from nodegarden.init import migrate
from nodegarden.init.seed import run_seed
from nodegarden.lifecycle import generation_lineage, influx_lineage_filter
from nodegarden.onboarding.discovery_handler import DiscoveryHandler
from nodegarden.onboarding.api import list_discovered, router as onboarding_router

NOW = "2026-08-18T12:00:00Z"
NODE = "90723c"


class RecordingWS:
    def __init__(self):
        self.calls = []

    def broadcast_sync(self, channel, event, payload):
        self.calls.append((channel, event, payload))

    def events(self):
        return [event for _channel, event, _payload in self.calls]


class Message:
    def __init__(self, topic, payload):
        self.topic = topic
        self.payload = payload if isinstance(payload, bytes) else \
            json.dumps(payload).encode()


HARDWARE_INFO = {
    "chip_model": "ESP32-D0WD-V3",
    "flash_size": 4194304,
    "psram_size": 0,
    "board_profile_id": "bp_devkit30",
    "fw_version": "0.1.0",
}


# ── Fixtures ───────────────────────────────────────────────────

@pytest.fixture
def db(tmp_path):
    path = str(tmp_path / "recovery.db")
    migrate.run_migrations(path)
    run_seed(path)
    return SQLiteManager(path)


def _garden(db):
    conn = db.get_connection()
    conn.execute(
        "INSERT INTO gardens (garden_id, name, created_at, updated_at) "
        "VALUES ('g1', 'Tent A', ?, ?)", (NOW, NOW))
    conn.execute(
        "INSERT INTO systems (system_id, garden_id, name, created_at, "
        "updated_at) VALUES ('s1','g1','Bed 1',?,?)", (NOW, NOW))
    conn.commit()


def _provisioned_node(db, *, config=None, calibration=None):
    """A node in the state a real one is in before it gets reflashed."""
    _garden(db)
    handler = DiscoveryHandler(db, None)
    handler._process(f"nodegarden/unprovisioned/{NODE}/hardware_info",
                     json.dumps(HARDWARE_INFO).encode())

    conn = db.get_connection()
    conn.execute(
        "UPDATE nodes SET name='Basil', garden_id='g1', system_id='s1' "
        "WHERE node_id=?", (NODE,))

    payload = config or {
        "devices": {
            "air_1": {"pin": None, "type": "bme280", "rom": None},
            "soil_1": {"pin": 34, "type": "analog_soil", "rom": None,
                       "params": {"v_min": 200, "v_max": 2300,
                                  "out_min": 100, "out_max": 0, "unit": "%"}},
        },
        "intervals": {"air_1": 60, "soil_1": 300},
    }
    conn.execute(
        """INSERT INTO node_config_revisions (node_id, config_version,
            payload_json, wiring_plan_json, origin, created_at)
           VALUES (?, 7, ?, ?, 'onboarding', ?)""",
        (NODE, json.dumps(payload), json.dumps({"plan": "v1"}), NOW))
    conn.execute(
        """UPDATE node_config_state SET desired_config_version=7,
            last_sent_config_version=7, last_applied_config_version=7,
            sync_status='in_sync', confirmation_source='cmd_ack', updated_at=?
           WHERE node_id=?""", (NOW, NODE))
    conn.execute(
        "UPDATE nodes SET provisioning_state='provisioned', provisioned_at=? "
        "WHERE node_id=?", (NOW, NODE))

    if calibration:
        conn.execute(
            """INSERT INTO calibration_records (calibration_id, node_id,
                device_id, sensor_class, slope, offset, status,
                calibrated_at, created_at)
               VALUES ('cal_old', ?, 'ph_1', 'analog_ph', -3.5, 21.34,
                       'active', ?, ?)""", (NODE, NOW, NOW))
    conn.commit()
    return conn.execute(
        "SELECT * FROM nodes WHERE node_id=?", (NODE,)).fetchone()


def _reflash_announcement(db, ws=None):
    """The node coming back after a full erase: unprovisioned, announcing."""
    DiscoveryHandler(db, ws)._process(
        f"nodegarden/unprovisioned/{NODE}/hardware_info",
        json.dumps(HARDWARE_INFO).encode())


# ── Detection (§37, §38) ───────────────────────────────────────

def test_reflashed_node_is_not_left_falsely_provisioned(db):
    """The stranded-node defect, stated directly."""
    before = _provisioned_node(db)
    assert before["provisioning_state"] == "provisioned"

    _reflash_announcement(db)

    node = db.get_connection().execute(
        "SELECT * FROM nodes WHERE node_id=?", (NODE,)).fetchone()
    state = db.get_connection().execute(
        "SELECT * FROM node_config_state WHERE node_id=?", (NODE,)).fetchone()

    assert node["provisioning_state"] != "provisioned", (
        "the node has no configuration; the hub must not claim it does")
    assert state["sync_status"] != "in_sync", (
        "in_sync against an erased node is a false claim")


def test_recovery_opens_a_new_generation(db):
    before = _provisioned_node(db)
    _reflash_announcement(db)

    after = db.get_connection().execute(
        "SELECT * FROM nodes WHERE node_id=?", (NODE,)).fetchone()
    assert after["registration_generation"] != before["registration_generation"]
    assert after["generation_required"] == 1


def test_a_healthy_provisioned_node_is_not_recovered_by_a_duplicate_announcement(db):
    """§38: 'hardware_info received' must never mean 'factory reset'."""
    _provisioned_node(db)
    _reflash_announcement(db)  # genuine reflash → recovery

    conn = db.get_connection()
    recovered = conn.execute(
        "SELECT registration_generation FROM nodes WHERE node_id=?",
        (NODE,)).fetchone()[0]

    # The node is now 'discovered'. Further announcements — a retained
    # redelivery, an MQTT reconnect — must be re-announcements, not new
    # generations.
    for _ in range(3):
        _reflash_announcement(db)

    still = conn.execute(
        "SELECT registration_generation FROM nodes WHERE node_id=?",
        (NODE,)).fetchone()[0]
    assert still == recovered, (
        "repeated announcements must not each open a generation")

    generations = conn.execute(
        "SELECT COUNT(*) FROM node_lifecycle_history WHERE node_id=?",
        (NODE,)).fetchone()[0]
    assert generations == 2, "one reflash is one boundary"


def test_a_discovered_node_announcing_again_is_not_a_recovery(db):
    """A node mid-onboarding re-announcing is ordinary rediscovery."""
    _garden(db)
    handler = DiscoveryHandler(db, None)
    handler._process(f"nodegarden/unprovisioned/{NODE}/hardware_info",
                     json.dumps(HARDWARE_INFO).encode())
    conn = db.get_connection()
    first = conn.execute(
        "SELECT registration_generation FROM nodes WHERE node_id=?",
        (NODE,)).fetchone()[0]

    handler._process(f"nodegarden/unprovisioned/{NODE}/hardware_info",
                     json.dumps(HARDWARE_INFO).encode())

    assert conn.execute(
        "SELECT registration_generation FROM nodes WHERE node_id=?",
        (NODE,)).fetchone()[0] == first
    assert open_recovery_state(conn, NODE) is None


DISCOVERY_TOPIC = f"nodegarden/unprovisioned/{NODE}/hardware_info"
BOOT_A = "06d40d7ef4aabca1"
BOOT_B = "14bec077bab3a002"


@requires_mosquitto_passwd
@requires_broker
def test_hub_starting_late_recovers_retained_discovery_and_a_failed_insert(tmp_path):
    from queue import Queue

    from paho.mqtt.publish import single
    from nodegarden.init.credentials import ROLES
    from nodegarden.init.mosquitto import generate_password_file
    from nodegarden.mqtt.client import MQTTClient
    from test_mqtt_credentials import _bootstrapped_db, _read_plaintext

    path = _bootstrapped_db(tmp_path)
    password_file = str(tmp_path / "broker-passwords")
    generate_password_file(path, password_file)
    db = SQLiteManager(path)
    app = FastAPI()
    app.state.db = db
    app.include_router(onboarding_router)
    conn = db.get_connection()
    ws = RecordingWS()
    received = Queue()
    with IsolatedBroker(password_file, tmp_path) as broker, ASGITestClient(app) as client:
        def announce():
            single(DISCOVERY_TOPIC, json.dumps(dict(HARDWARE_INFO, discovery_id=BOOT_A)),
                   hostname="127.0.0.1", port=broker.port, qos=1, retain=True,
                   auth={"username": ROLES["node_shared"], "password": _read_plaintext(path)})

        announce()  # retained before the Hub subscribes
        conn.execute("""CREATE TRIGGER fail_once BEFORE INSERT ON node_runtime_state
                        BEGIN SELECT RAISE(ABORT, 'simulated storage failure'); END""")
        hub = MQTTClient("127.0.0.1", broker.port)
        hub.load_credentials(path)
        hub.add_message_handler(DiscoveryHandler(db, ws).handle_message)
        hub.add_message_handler(lambda _c, _u, msg: received.put(msg.retain))
        hub.connect()
        try:
            assert received.get(timeout=5)  # retained delivery, failed Hub transaction
            assert client.get("/api/nodes/discovered").json()["items"] == []
            conn.execute("DROP TRIGGER fail_once")
            announce()
            assert not received.get(timeout=5)  # live refresh
            item, = client.get("/api/nodes/discovered").json()["items"]
            assert item["node_id"] == NODE
            announce()
            assert not received.get(timeout=5)
            assert client.get("/api/nodes/discovered").json()["items"] == [item]
            assert ws.events().count("node_discovered") == 1
            assert "node_updated" not in ws.events()
            assert conn.execute("SELECT COUNT(*) FROM node_lifecycle_history").fetchone()[0] == 1
        finally:
            hub.disconnect()
            db.close()


def test_reconnect_same_boot_updates_network_facts_without_restarting_setup(db):
    handler = DiscoveryHandler(db)
    info = dict(HARDWARE_INFO, discovery_id=BOOT_A, ip="192.0.2.1")
    handler._process(DISCOVERY_TOPIC, json.dumps(info).encode())
    original, = list_discovered(db)["items"]
    db.get_connection().execute("UPDATE nodes SET provisioning_state='onboarding'")
    info["ip"] = "192.0.2.2"
    handler._process(DISCOVERY_TOPIC, json.dumps(info).encode())
    current, = list_discovered(db)["items"]
    assert current["registration_id"] == original["registration_id"]
    assert current["provisioning_state"] == "onboarding"
    assert current["ip"] == info["ip"]


@pytest.mark.parametrize("remove", [False, True])
def test_late_refresh_cannot_reinstall_or_undo_removal(db, monkeypatch, remove):
    monkeypatch.setitem(HARDWARE_INFO, "discovery_id", BOOT_A)
    original = _provisioned_node(db)
    conn = db.get_connection()
    if remove:
        delete_node(NODE, SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace())), db)
    assert list_discovered(db)["items"] == []
    _reflash_announcement(db)  # retained replay after provision or removal
    assert list_discovered(db)["items"] == []
    assert conn.execute(
        "SELECT registration_generation FROM nodes"
    ).fetchone()[0] == original["registration_generation"]
    assert conn.execute("SELECT COUNT(*) FROM node_commands").fetchone()[0] == 0
    # First packet of a new boot was missed. Its refresh is genuine.
    monkeypatch.setitem(HARDWARE_INFO, "discovery_id", BOOT_B)
    _reflash_announcement(db)
    _reflash_announcement(db)
    item, = list_discovered(db)["items"]
    assert item["name"] == (None if remove else "Basil")
    # A QoS 1 duplicate from the old registration cannot replace this boot.
    monkeypatch.setitem(HARDWARE_INFO, "discovery_id", BOOT_A)
    _reflash_announcement(db)
    assert list_discovered(db)["items"] == [item]
    assert conn.execute("SELECT COUNT(*) FROM node_lifecycle_history").fetchone()[0] == 2
    assert conn.execute("SELECT COUNT(*) FROM node_commands").fetchone()[0] == int(not remove)


def test_reboot_while_waiting_for_setup_cannot_reopen_it_later(db, monkeypatch):
    monkeypatch.setitem(HARDWARE_INFO, "discovery_id", BOOT_A)
    _reflash_announcement(db)
    initial, = list_discovered(db)["items"]
    monkeypatch.setitem(HARDWARE_INFO, "discovery_id", BOOT_B)
    _reflash_announcement(db)
    current, = list_discovered(db)["items"]
    assert current["registration_id"] == initial["registration_id"]
    assert current["hardware_info"]["discovery_id"] == BOOT_B
    _provisioned_node(db)
    for boot in (BOOT_A, BOOT_B):
        monkeypatch.setitem(HARDWARE_INFO, "discovery_id", boot)
        _reflash_announcement(db)
        assert list_discovered(db)["items"] == []
    assert db.get_connection().execute(
        "SELECT COUNT(*) FROM node_lifecycle_history"
    ).fetchone()[0] == 1


@pytest.mark.parametrize("separate_registration", [False, True])
@pytest.mark.parametrize("remove", [False, True])
def test_intermediate_discovery_survives_restart_and_registration_changes(
        db, monkeypatch, separate_registration, remove):
    def announce(database, boot, ws=None):
        monkeypatch.setitem(HARDWARE_INFO, "discovery_id", boot)
        _reflash_announcement(database, ws)

    def forget():
        delete_node(NODE, SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace())), db)

    announce(db, BOOT_A)
    announce(db, BOOT_B)
    if separate_registration:
        forget()
    boot_c = "c0de1234abcd4321"
    announce(db, boot_c)
    if remove:
        forget()
    else:
        _provisioned_node(db)

    conn = db.get_connection()
    path = conn.execute("PRAGMA database_list").fetchone()["file"]
    before = conn.execute("SELECT registration_generation FROM nodes").fetchone()[0]
    assert list_discovered(db)["items"] == []
    db.close()

    restarted = SQLiteManager(path)
    try:
        conn = restarted.get_connection()
        ws = RecordingWS()
        for boot in (BOOT_B, BOOT_A, boot_c):
            announce(restarted, boot, ws)
        assert conn.execute("SELECT registration_generation FROM nodes").fetchone()[0] == before
        assert list_discovered(restarted)["items"] == []
        assert conn.execute("SELECT COUNT(*) FROM node_commands").fetchone()[0] == 0
        assert not ws.calls

        # A previously unseen boot still starts the legitimate next lifecycle.
        announce(restarted, "0011223344556677")
        item, = list_discovered(restarted)["items"]
        assert item["name"] == (None if remove else "Basil")
        assert conn.execute("SELECT COUNT(*) FROM node_commands").fetchone()[0] == int(not remove)
    finally:
        restarted.close()


def test_discovery_upgrade_only_imports_valid_boot_ids(tmp_path, monkeypatch):
    path = str(tmp_path / "before-discovery.db")
    previous = [entry for entry in migrate._discover_migrations() if entry[0] <= 26]
    with monkeypatch.context() as old:
        old.setattr(migrate, "_discover_migrations", lambda: previous)
        migrate.run_migrations(path)
    db = SQLiteManager(path)
    conn = db.get_connection()
    for index, report in enumerate((
        json.dumps({"discovery_id": BOOT_A}), None, "{", "{}",
        '{"discovery_id":1234567890123456}', '{"discovery_id":"not-a-boot"}',
    )):
        conn.execute(
            """INSERT INTO nodes (node_id, discovered_hardware_json,
               discovered_at, created_at, updated_at) VALUES (?, ?, ?, ?, ?)""",
            (f"node{index}", report, NOW, NOW, NOW),
        )
    conn.execute("UPDATE nodes SET discovered_hardware_json=? WHERE node_id='node0'",
                 (json.dumps({"discovery_id": BOOT_B}),))
    migrate.run_migrations(path)
    migrate.run_migrations(path)
    assert [tuple(row) for row in conn.execute("SELECT * FROM node_discovery_boots")] == [
        ("node0", BOOT_A)
    ]
    conn.execute("UPDATE nodes SET discovered_hardware_json = NULL")
    assert {row[0] for row in conn.execute("SELECT discovery_id FROM node_discovery_boots")} == {
        BOOT_A, BOOT_B
    }
    assert not conn.execute("PRAGMA foreign_key_check").fetchall()
    db.close()


def test_discovery_history_tracks_only_committed_changes_per_node(db):
    def announce(topic, boot):
        DiscoveryHandler(db)._process(topic, json.dumps({"discovery_id": boot}).encode())

    announce(DISCOVERY_TOPIC, BOOT_A)
    conn = db.get_connection()
    with pytest.raises(RuntimeError, match="cancel"):
        with db.transaction():
            announce(DISCOVERY_TOPIC, BOOT_B)
            assert conn.execute("SELECT discovery_id FROM node_discovery_boots").fetchone()[0] == BOOT_A
            raise RuntimeError("cancel")
    assert not conn.execute("SELECT * FROM node_discovery_boots").fetchall()
    announce(DISCOVERY_TOPIC, BOOT_B)
    other_topic = DISCOVERY_TOPIC.replace(NODE, "abcd12")
    announce(other_topic, BOOT_B)
    announce(other_topic, BOOT_A)
    announce(DISCOVERY_TOPIC, BOOT_A)
    assert {item["node_id"]: item["hardware_info"]["discovery_id"]
            for item in list_discovered(db)["items"]} == {NODE: BOOT_B, "abcd12": BOOT_A}


@pytest.mark.parametrize("invalid", [None, "", "abc", 123])
def test_malformed_discovery_id_is_not_evidence_for_a_reinstall(db, invalid):
    original = _provisioned_node(db)
    DiscoveryHandler(db)._process(
        DISCOVERY_TOPIC, json.dumps(dict(HARDWARE_INFO, discovery_id=invalid)).encode()
    )
    assert list_discovered(db)["items"] == []
    assert db.get_connection().execute(
        "SELECT registration_generation FROM nodes"
    ).fetchone()[0] == original["registration_generation"]


def test_an_empty_retained_payload_is_ignored(db):
    """Clearing the retained topic is how a node says 'I am provisioned now'."""
    _provisioned_node(db)
    DiscoveryHandler(db, None)._process(
        f"nodegarden/unprovisioned/{NODE}/hardware_info", b"")

    node = db.get_connection().execute(
        "SELECT * FROM nodes WHERE node_id=?", (NODE,)).fetchone()
    assert node["provisioning_state"] == "provisioned"


# ── Identity and context preservation (§5, §55) ────────────────

def test_reinstall_preserves_the_users_node(db):
    _provisioned_node(db)
    _reflash_announcement(db)

    node = db.get_connection().execute(
        "SELECT * FROM nodes WHERE node_id=?", (NODE,)).fetchone()
    assert node["node_id"] == NODE, "same board, same node_id"
    assert node["name"] == "Basil"
    assert node["garden_id"] == "g1"
    assert node["system_id"] == "s1"
    assert node["board_profile_id"] == "bp_devkit30"


def test_reinstall_creates_no_ghost_duplicate(db):
    _provisioned_node(db)
    _reflash_announcement(db)

    count = db.get_connection().execute(
        "SELECT COUNT(*) FROM nodes WHERE removed_at IS NULL").fetchone()[0]
    assert count == 1


def test_history_follows_the_node_across_a_reinstall(db):
    """A repaired node keeps its readings; a repurposed board does not."""
    before = _provisioned_node(db)
    _reflash_announcement(db)

    conn = db.get_connection()
    node = conn.execute(
        "SELECT * FROM nodes WHERE node_id=?", (NODE,)).fetchone()

    lineage = generation_lineage(conn, node)
    assert before["registration_generation"] in lineage
    assert node["registration_generation"] in lineage
    assert len(lineage) == 2

    predicate = influx_lineage_filter(conn, node)
    assert before["registration_generation"] in predicate, (
        "readings taken before the reflash belong to the same logical node")
    assert node["registration_generation"] in predicate


def test_reassociation_still_severs_history(db):
    """The other intent is unchanged: a repurposed board starts clean.

    Removal goes through the real endpoint, because ending a registration is
    what clears the active ownership a fresh generation then re-creates.
    """
    _provisioned_node(db)
    conn = db.get_connection()
    delete_node(NODE, SimpleNamespace(app=SimpleNamespace(
        state=SimpleNamespace())), db)

    _reflash_announcement(db)

    node = conn.execute(
        "SELECT * FROM nodes WHERE node_id=?", (NODE,)).fetchone()
    assert node["name"] is None, "reassociation clears identity"
    assert generation_lineage(conn, node) == (
        node["registration_generation"],), (
        "a repurposed board must not inherit the previous node's readings")


def test_the_generation_records_how_it_began(db):
    _provisioned_node(db)
    _reflash_announcement(db)

    conn = db.get_connection()
    row = conn.execute(
        """SELECT continuity FROM node_lifecycle_history
            WHERE node_id=? ORDER BY generation_number DESC LIMIT 1""",
        (NODE,)).fetchone()
    assert row["continuity"] == CONTINUITY_REINSTALL


# ── Configuration restoration (§40, §56) ───────────────────────

def test_configuration_is_replayed_through_the_normal_command_lifecycle(db):
    _provisioned_node(db)
    _reflash_announcement(db)

    conn = db.get_connection()
    node = conn.execute(
        "SELECT * FROM nodes WHERE node_id=?", (NODE,)).fetchone()

    revision = conn.execute(
        """SELECT * FROM node_config_revisions WHERE node_id=?
            ORDER BY config_version DESC LIMIT 1""", (NODE,)).fetchone()
    assert revision["origin"] == "recovery"

    original = conn.execute(
        "SELECT payload_json FROM node_config_revisions WHERE node_id=? AND "
        "config_version=7", (NODE,)).fetchone()
    assert json.loads(revision["payload_json"]) == json.loads(
        original["payload_json"]), "the configuration is replayed verbatim"
    assert revision["wiring_plan_json"] is not None, (
        "the wiring plan travels with the revision it produced")

    command = conn.execute(
        """SELECT * FROM node_commands WHERE node_id=? AND cmd_type='config'
            ORDER BY created_at DESC LIMIT 1""", (NODE,)).fetchone()
    assert command["config_version"] == revision["config_version"]
    assert command["delivery_status"] == "pending"
    assert command["generation_id"] == node["registration_generation"], (
        "the restore command belongs to the recovered lifecycle")


def test_analog_scaling_survives_because_it_lives_in_the_config(db):
    """§57: scaling anchors are hub-side canonical, so nothing is required."""
    _provisioned_node(db)
    _reflash_announcement(db)

    conn = db.get_connection()
    revision = conn.execute(
        """SELECT payload_json FROM node_config_revisions WHERE node_id=?
            ORDER BY config_version DESC LIMIT 1""", (NODE,)).fetchone()
    params = json.loads(revision["payload_json"])["devices"]["soil_1"]["params"]
    assert params == {"v_min": 200, "v_max": 2300, "out_min": 100,
                      "out_max": 0, "unit": "%"}

    state = open_recovery_state(conn, NODE)
    assert state["config_restored"] is True
    assert state["scaling_required"] is False


def test_calibration_is_replayed_as_a_new_record_in_the_new_generation(db):
    _provisioned_node(db, calibration=True)
    _reflash_announcement(db)

    conn = db.get_connection()
    node = conn.execute(
        "SELECT * FROM nodes WHERE node_id=?", (NODE,)).fetchone()

    restored = conn.execute(
        """SELECT c.*, l.generation_id FROM calibration_records c
            JOIN calibration_record_lifecycles l
              ON l.calibration_id = c.calibration_id
            WHERE c.node_id=? AND c.status='pending_apply'""",
        (NODE,)).fetchone()
    assert restored is not None, "the coefficients the hub holds are put back"
    assert restored["slope"] == -3.5 and restored["offset"] == 21.34
    assert restored["restored_from_calibration_id"] == "cal_old"
    assert restored["generation_id"] == node["registration_generation"], (
        "a record bound to the old generation could never be promoted")

    command = conn.execute(
        """SELECT * FROM node_commands WHERE node_id=? AND
            cmd_type='calibrate_save'""", (NODE,)).fetchone()
    assert json.loads(command["payload_json"])["slope"] == -3.5


def test_a_node_with_nothing_to_replay_does_not_get_invented_values(db):
    _garden(db)
    DiscoveryHandler(db, None)._process(
        f"nodegarden/unprovisioned/{NODE}/hardware_info",
        json.dumps(HARDWARE_INFO).encode())
    conn = db.get_connection()
    conn.execute(
        "UPDATE nodes SET name='Bare', garden_id='g1', "
        "provisioning_state='provisioned' WHERE node_id=?", (NODE,))
    conn.commit()

    _reflash_announcement(db)

    state = open_recovery_state(conn, NODE)
    assert state["config_restored"] is False
    assert state["scaling_required"] is True, (
        "no replayable truth means the user is told, not guessed at")
    assert conn.execute(
        "SELECT COUNT(*) FROM node_config_revisions WHERE node_id=?",
        (NODE,)).fetchone()[0] == 0


# ── Stale command / ack safety (§39) ───────────────────────────

def _ack(db, node_id, generation, command_id, cmd="config",
         status="applied", provisioned=False, **extra):
    """Deliver an ack the way MQTT does, through the real topic parsing.

    Going in via the topic exercises the generation guard as well as the
    command correlation, which is the pair that has to hold for a stale ack to
    fail closed.
    """
    handler = AckHandler(db, None, None)
    topic = (f"nodegarden/{node_id}/status" if provisioned
             else f"nodegarden/unprovisioned/{node_id}/status")
    payload = {"cmd": cmd, "status": status, "command_id": command_id,
               "node_generation": generation, **extra}
    handler._process(topic, json.dumps(payload).encode())
    return payload


def test_a_stale_pre_reinstall_ack_cannot_mutate_the_recovered_lifecycle(db):
    before = _provisioned_node(db)
    old_generation = before["registration_generation"]

    conn = db.get_connection()
    stale = create_command(conn, NODE, "calibrate", payload={"device": "ph_1"})
    conn.execute(
        "UPDATE node_commands SET delivery_status='sent', last_sent_at=? "
        "WHERE command_id=?", (NOW, stale["command_id"]))
    conn.commit()

    _reflash_announcement(db)

    _ack(db, NODE, old_generation, stale["command_id"], cmd="calibrate")

    row = conn.execute(
        "SELECT * FROM node_commands WHERE command_id=?",
        (stale["command_id"],)).fetchone()
    assert row["ack_status"] is None, (
        "an ack echoing the pre-reinstall generation must not complete "
        "anything")
    assert row["acked_at"] is None
    # The recovery retired it, because the erase made it undeliverable.
    assert row["delivery_status"] == "superseded"
    assert row["failure_reason"] == "superseded_by_firmware_reinstall"


def test_a_stale_config_command_cannot_provision_the_new_lifecycle(db):
    """A redelivered pre-erase config must not complete against the repair."""
    before = _provisioned_node(db)
    conn = db.get_connection()

    stale = create_command(conn, NODE, "config", config_version=7)
    conn.execute(
        "UPDATE node_commands SET delivery_status='sent', last_sent_at=? "
        "WHERE command_id=?", (NOW, stale["command_id"]))
    conn.commit()
    assert stale["generation_id"] == before["registration_generation"]

    _reflash_announcement(db)
    node = conn.execute(
        "SELECT * FROM nodes WHERE node_id=?", (NODE,)).fetchone()

    # Even acked with the *current* generation, a command from the previous
    # one is not correlated: the lookup is scoped to both.
    _ack(db, NODE, node["registration_generation"], stale["command_id"])

    row = conn.execute(
        "SELECT * FROM node_commands WHERE command_id=?",
        (stale["command_id"],)).fetchone()
    assert row["ack_status"] is None
    assert conn.execute(
        "SELECT sync_status FROM node_config_state WHERE node_id=?",
        (NODE,)).fetchone()[0] != "in_sync"


def test_stale_commands_are_never_delivered_after_a_reinstall(db):
    before = _provisioned_node(db)
    conn = db.get_connection()
    stale = create_command(conn, NODE, "config", config_version=7)
    conn.commit()

    _reflash_announcement(db)
    node = conn.execute(
        "SELECT * FROM nodes WHERE node_id=?", (NODE,)).fetchone()

    deliverable = conn.execute(
        """SELECT nc.command_id FROM node_commands nc
            JOIN nodes n ON nc.node_id = n.node_id
            WHERE nc.delivery_status='pending' AND n.removed_at IS NULL
              AND nc.generation_id = n.registration_generation""").fetchall()
    ids = {row["command_id"] for row in deliverable}

    assert stale["command_id"] not in ids, (
        "a command created before the erase belongs to the old lifecycle")
    assert before["registration_generation"] != node["registration_generation"]


def test_the_new_config_ack_completes_normally_and_closes_the_recovery(db):
    _provisioned_node(db)
    _reflash_announcement(db)

    conn = db.get_connection()
    node = conn.execute(
        "SELECT * FROM nodes WHERE node_id=?", (NODE,)).fetchone()
    command = conn.execute(
        """SELECT * FROM node_commands WHERE node_id=? AND cmd_type='config'
            ORDER BY created_at DESC LIMIT 1""", (NODE,)).fetchone()
    conn.execute(
        "UPDATE node_commands SET delivery_status='sent', last_sent_at=? "
        "WHERE command_id=?", (NOW, command["command_id"]))
    conn.commit()

    _ack(db, NODE, node["registration_generation"], command["command_id"],
         config_version=command["config_version"])

    state = conn.execute(
        "SELECT * FROM node_config_state WHERE node_id=?", (NODE,)).fetchone()
    assert state["sync_status"] == "in_sync"
    assert state["last_applied_config_version"] == command["config_version"]

    node_after = conn.execute(
        "SELECT * FROM nodes WHERE node_id=?", (NODE,)).fetchone()
    assert node_after["provisioning_state"] == "provisioned", (
        "the node is back, through the ordinary promotion path")
    assert node_after["name"] == "Basil"

    assert open_recovery_state(conn, NODE) is None, (
        "the recovery closes only once the node itself confirmed it")


# ── Events ─────────────────────────────────────────────────────

def test_recovery_announces_itself_distinctly(db):
    _provisioned_node(db)
    ws = RecordingWS()
    _reflash_announcement(db, ws)

    payloads = [p for _c, e, p in ws.calls if e == "node_updated"]
    assert any(p.get("event") == "firmware_reinstalled" for p in payloads), (
        "a reinstall is not a plain rediscovery and should not be reported "
        "as one")
