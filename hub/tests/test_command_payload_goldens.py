"""Golden MQTT payloads and ack outcomes for the existing commands.

OTA integration (H3-B2) touches the delivery engine, the ack handler,
startup reconciliation and ingestion. This file pins what those paths do for
every non-OTA command a node implements today — the exact published payload
and the exact recorded ack outcome — so any change to them is a visible
diff, not an accident. It deliberately uses only the generic command API, so
it also runs against the pre-H3-B2 versions of those modules.
"""

from __future__ import annotations

import json

import pytest

from nodegarden.commands.ack_handler import AckHandler
from nodegarden.commands.delivery import DeliveryEngine
from nodegarden.commands.service import create_command
from nodegarden.db.sqlite import SQLiteManager
from nodegarden.init.migrate import run_migrations
from nodegarden.init.seed import run_seed

NOW = "2026-10-30T10:00:00Z"
CONFIG_BODY = {
    "devices": {"soil_1": {"pin": 34, "type": "analog_soil", "rom": None}},
    "intervals": {"soil_1": 300},
}


class MQTT:
    is_connected = True

    def __init__(self):
        self.messages = []

    def publish(self, topic, payload, qos=1):
        self.messages.append((topic, json.loads(payload), qos))


@pytest.fixture
def db(tmp_path):
    path = str(tmp_path / "golden.db")
    run_migrations(path)
    run_seed(path)
    manager = SQLiteManager(path)
    conn = manager.get_connection()
    conn.execute("INSERT INTO gardens VALUES ('g1','Garden',NULL,0,?,?)",
                 (NOW, NOW))
    conn.execute(
        """INSERT INTO nodes (node_id, name, garden_id, board_profile_id,
               provisioning_state, provisioned_at, discovered_at, created_at,
               updated_at)
           VALUES ('n1', 'Node', 'g1', 'bp_devkit30', 'provisioned', ?, ?, ?,
                   ?)""", (NOW, NOW, NOW, NOW))
    conn.execute(
        """INSERT INTO node_runtime_state (node_id, last_seen_at,
               connectivity_status, power_policy, created_at, updated_at)
           VALUES ('n1', ?, 'online', 'wired', ?, ?)""", (NOW, NOW, NOW))
    conn.execute(
        """INSERT INTO node_config_revisions (node_id, config_version,
               payload_json, origin, created_at)
           VALUES ('n1', 5, ?, 'onboarding', ?)""",
        (json.dumps(CONFIG_BODY), NOW))
    conn.execute(
        """INSERT INTO node_config_state (node_id, desired_config_version,
               sync_status, created_at, updated_at)
           VALUES ('n1', 5, 'pending_delivery', ?, ?)""", (NOW, NOW))
    return manager


def _commands(db):
    conn = db.get_connection()
    return {
        "config": create_command(conn, "n1", "config", config_version=5,
                                 restart_expected=True)["command_id"],
        "calibrate": create_command(conn, "n1", "calibrate",
                                    payload={"device": "ph_1"})["command_id"],
        "calibrate_abort": create_command(
            conn, "n1", "calibrate_abort",
            payload={"device": "ph_1"})["command_id"],
        "camera_capture": create_command(
            conn, "n1", "camera_capture",
            payload={"resolution": "svga"})["command_id"],
    }


def test_published_payloads_are_unchanged(db):
    ids = _commands(db)
    generation = db.get_connection().execute(
        "SELECT registration_generation FROM nodes").fetchone()[0]
    mqtt = MQTT()
    DeliveryEngine(db, mqtt)._deliver_pending()

    assert [m[1]["cmd"] for m in mqtt.messages] == [
        "camera_capture", "calibrate", "calibrate_abort", "config"]
    assert {m[0] for m in mqtt.messages} == {"nodegarden/n1/cmd"}
    assert {m[2] for m in mqtt.messages} == {1}
    published = {m[1]["cmd"]: m[1] for m in mqtt.messages}
    assert published == {
        "config": {"cmd": "config", "config_version": 5,
                   "ntp_sync_interval": 21600, **CONFIG_BODY,
                   "node_generation": generation,
                   "command_id": ids["config"]},
        "calibrate": {"device": "ph_1", "cmd": "calibrate",
                      "node_generation": generation,
                      "command_id": ids["calibrate"]},
        "calibrate_abort": {"device": "ph_1", "cmd": "calibrate_abort",
                            "node_generation": generation,
                            "command_id": ids["calibrate_abort"]},
        "camera_capture": {"resolution": "svga", "cmd": "camera_capture",
                           "node_generation": generation,
                           "command_id": ids["camera_capture"]},
    }
    rows = {r["command_id"]: r for r in db.get_connection().execute(
        "SELECT * FROM node_commands")}
    assert {r["delivery_status"] for r in rows.values()} == {"sent"}


def _ack(db, generation, cmd, status, command_id, **extra):
    AckHandler(db)._process("nodegarden/n1/status", json.dumps({
        "cmd": cmd, "status": status, "command_id": command_id,
        "node_generation": generation, **extra}).encode())


def test_ack_outcomes_are_unchanged_including_terminal_started(db):
    ids = _commands(db)
    conn = db.get_connection()
    generation = conn.execute(
        "SELECT registration_generation FROM nodes").fetchone()[0]
    DeliveryEngine(db, MQTT())._deliver_pending()

    _ack(db, generation, "calibrate", "started", ids["calibrate"])
    _ack(db, generation, "calibrate", "applied", ids["calibrate"])  # late
    _ack(db, generation, "config", "applied", ids["config"],
         config_version=5)
    _ack(db, generation, "camera_capture", "captured", ids["camera_capture"],
         capture_id="cap_1")
    _ack(db, generation, "calibrate_abort", "rejected",
         ids["calibrate_abort"], reason="no_session")

    rows = {r["command_id"]: r for r in conn.execute(
        "SELECT * FROM node_commands")}
    outcome = {kind: (rows[cid]["delivery_status"], rows[cid]["ack_status"],
                      rows[cid]["ack_reason"],
                      rows[cid]["terminal_at"] is not None)
               for kind, cid in ids.items()}
    assert outcome == {
        "calibrate": ("completed", "started", None, True),
        "config": ("completed", "applied", None, True),
        "camera_capture": ("completed", "captured", None, True),
        "calibrate_abort": ("failed", "rejected", "no_session", True),
    }
    state = conn.execute(
        "SELECT sync_status, last_applied_config_version "
        "FROM node_config_state WHERE node_id = 'n1'").fetchone()
    assert tuple(state) == ("in_sync", 5)
