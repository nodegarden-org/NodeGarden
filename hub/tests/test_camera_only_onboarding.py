"""The camera-only node must be able to apply a config with zero sensors.

This is the defect Pass 2 recorded and did not fix: a genuine ESP32-CAM could
not be configured at all.  Two separate causes, and both are checked here
because either one alone still blocks the product.

  1. `nodes.has_camera` is derived from a `camera_module` field the firmware
     never publishes, so it is false for a real camera node — and config
     validation refused the camera object on exactly the one board Alpha
     supports.
  2. Zero measurements is a VALID configuration for such a node, and must stay
     invalid for every other node.
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest
from fastapi import FastAPI

ROOT = Path(__file__).resolve().parents[2]

from nodegarden.db.sqlite import SQLiteManager  # noqa: E402
from nodegarden.init.migrate import run_migrations  # noqa: E402
from nodegarden.init.seed import run_seed  # noqa: E402
from nodegarden.onboarding.api import router as onboarding_router  # noqa: E402
from nodegarden.onboarding.config_validator import normalize, validate  # noqa: E402
from nodegarden.onboarding.discovery_handler import DiscoveryHandler  # noqa: E402
from test_journal_api import ASGITestClient  # noqa: E402


CAM = "ca4e12"
DEVKIT = "de1234"
NOW = "2026-08-18T12:00:00Z"


def _camera_config(**overrides):
    camera = {
        "snapshot_interval": 900,
        "snapshot_resolution": "svga",
        "stream_resolution": "vga",
        "storage_mode": "hub",
    }
    camera.update(overrides)
    return {
        "power_policy": "wired",
        "devices": {},
        "intervals": {},
        "camera": camera,
    }


@pytest.fixture
def hub(tmp_path):
    db_path = str(tmp_path / "onboarding.db")
    run_migrations(db_path)
    run_seed(db_path)
    db = SQLiteManager(db_path)
    conn = db.get_connection()
    conn.execute(
        "INSERT INTO gardens VALUES ('g1', 'Garden', NULL, 0, ?, ?)", (NOW, NOW)
    )
    handler = DiscoveryHandler(db)

    # A REAL ESP32-CAM announcement: it reports its board and its camera runtime
    # state, and it does NOT report `camera_module` — because the firmware has
    # no such field.
    handler._process(
        f"nodegarden/unprovisioned/{CAM}/hardware_info",
        json.dumps({
            "board_profile_id": "bp_esp32cam",
            "chip_model": "ESP32",
            "psram_size": 4 * 1024 * 1024,
            "ip": "192.168.8.42",
            "camera": {
                "state": "ready",
                "sensor": "OV2640",
                "failure_code": None,
            },
        }).encode(),
    )
    handler._process(
        f"nodegarden/unprovisioned/{DEVKIT}/hardware_info",
        json.dumps({
            "board_profile_id": "bp_devkit30",
            "chip_model": "ESP32",
            "ip": "192.168.8.43",
            "camera": {"state": "not_supported", "sensor": None,
                       "failure_code": None},
        }).encode(),
    )
    return db


def _app(db):
    app = FastAPI()
    app.include_router(onboarding_router)
    from nodegarden.api import deps
    app.dependency_overrides[deps.get_db] = lambda: db
    return app


class TestDiscoveryTruth:
    def test_the_legacy_flag_is_false_for_a_real_camera_node(self, hub):
        # Recorded rather than fixed: this is exactly why nothing may branch on
        # it. The firmware publishes no `camera_module`, so the flag is false.
        row = hub.get_connection().execute(
            "SELECT has_camera FROM nodes WHERE node_id = ?", (CAM,)
        ).fetchone()
        assert bool(row["has_camera"]) is False

    def test_discovery_persists_the_runtime_camera_state(self, hub):
        row = hub.get_connection().execute(
            "SELECT camera_state, camera_sensor FROM node_runtime_state "
            "WHERE node_id = ?", (CAM,)
        ).fetchone()
        assert row["camera_state"] == "ready"
        assert row["camera_sensor"] == "OV2640"

    def test_the_discovered_payload_carries_all_three_truths(self, hub):
        with ASGITestClient(_app(hub)) as client:
            items = client.get("/api/nodes/discovered").json()["items"]
        camera_node = next(item for item in items if item["node_id"] == CAM)
        devkit = next(item for item in items if item["node_id"] == DEVKIT)

        # Design capability: the board profile, not the discovery flag.
        assert camera_node["camera_capable"] is True
        assert devkit["camera_capable"] is False
        # Runtime state: what the node actually reported.
        assert camera_node["camera_state"] == "ready"
        assert devkit["camera_state"] == "not_supported"
        # And the legacy flag disagrees with reality, which is the point.
        assert camera_node["has_camera"] is False


class TestCameraOnlyConfig:
    def test_a_camera_only_config_validates_for_a_real_camera_node(self, hub):
        with ASGITestClient(_app(hub)) as client:
            response = client.post(
                f"/api/nodes/{CAM}/config/validate", json=_camera_config()
            )
        assert response.status_code == 200
        body = response.json()
        assert body["valid"] is True, body["errors"]
        assert body["errors"] == []

    def test_a_camera_only_config_applies_and_creates_one_revision(self, hub):
        with ASGITestClient(_app(hub)) as client:
            response = client.post(f"/api/nodes/{CAM}/config", json=_camera_config())
        assert response.status_code in (200, 201), response.text

        revisions = hub.get_connection().execute(
            "SELECT payload_json FROM node_config_revisions WHERE node_id = ?",
            (CAM,),
        ).fetchall()
        assert len(revisions) == 1
        payload = json.loads(revisions[0]["payload_json"])

        # A camera-only config is devices={} plus a camera object. The camera is
        # NOT a device, not a measurement, and not a fake sensor.
        assert payload["devices"] == {}
        assert payload["intervals"] == {}
        assert payload["camera"]["snapshot_resolution"] == "svga"
        assert payload["camera"]["stream_resolution"] == "vga"
        assert payload["camera"]["storage_mode"] == "hub"

    def test_it_uses_the_ordinary_config_command_lifecycle(self, hub):
        with ASGITestClient(_app(hub)) as client:
            client.post(f"/api/nodes/{CAM}/config", json=_camera_config())

        commands = hub.get_connection().execute(
            "SELECT cmd_type, config_version FROM node_commands WHERE node_id = ?",
            (CAM,),
        ).fetchall()
        # No special camera provisioning command, no camera generation, no
        # camera-only lifecycle: the same `config` command every node uses.
        assert [row["cmd_type"] for row in commands] == ["config"]

        # And it points at the revision that was just written, rather than at
        # some camera-specific version of its own.
        revision = hub.get_connection().execute(
            "SELECT config_version FROM node_config_revisions WHERE node_id = ?",
            (CAM,),
        ).fetchone()
        assert commands[0]["config_version"] == revision["config_version"]

    def test_a_camera_config_is_still_refused_on_a_board_with_no_camera(self, hub):
        with ASGITestClient(_app(hub)) as client:
            response = client.post(
                f"/api/nodes/{DEVKIT}/config/validate", json=_camera_config()
            )
        body = response.json()
        assert body["valid"] is False
        assert any(
            error["field"] == "camera" and error["code"] == "not_available"
            for error in body["errors"]
        )

    def test_the_legacy_flag_still_permits_a_camera_where_it_is_true(self, hub):
        # Widening only: a node that could configure a camera before still can.
        hub.get_connection().execute(
            "UPDATE nodes SET has_camera = 1 WHERE node_id = ?", (DEVKIT,)
        )
        with ASGITestClient(_app(hub)) as client:
            response = client.post(
                f"/api/nodes/{DEVKIT}/config/validate", json=_camera_config()
            )
        assert response.json()["valid"] is True

    def test_zero_devices_is_valid_only_as_a_config_not_as_a_measurement(self, hub):
        # The hub has always accepted a sensor-free config; the block was in the
        # wizard. Stated here so the backend half stays proved.
        errors = validate(normalize(_camera_config()), True, 4 * 1024 * 1024)
        assert errors == []

    @pytest.mark.parametrize("resolution", ["vga", "svga"])
    def test_standard_snapshot_resolutions_validate(self, hub, resolution):
        errors = validate(
            normalize(_camera_config(snapshot_resolution=resolution)),
            True, 4 * 1024 * 1024,
        )
        assert errors == []

    def test_legacy_uxga_still_parses(self, hub):
        # Existing configs carry it. Refusing one the hub previously accepted
        # would break a correctly configured node.
        errors = validate(
            normalize(_camera_config(snapshot_resolution="uxga")),
            True, 4 * 1024 * 1024,
        )
        assert errors == []

    @pytest.mark.parametrize("mode", ["sd", "both"])
    def test_legacy_storage_modes_still_parse(self, hub, mode):
        # Preserved for compatibility. The product UI stops offering them; the
        # backend does not start rejecting them.
        errors = validate(
            normalize(_camera_config(storage_mode=mode)), True, 4 * 1024 * 1024
        )
        assert errors == []
