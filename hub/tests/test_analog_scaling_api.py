"""Analog-scaling HTTP API: capture, apply, status and reset.

The endpoint turns two live raw readings into config params and pushes a
revision, so its guards are what stop a wrong scale reaching hardware:
freshness on capture, an in_sync gate on apply, and pairing by raw ordering
rather than by anchor label.

Ported from the pre-pytest standalone scripts for Step 5/5b and the
post-test-report fixes.
"""

import json
import time
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import FastAPI

from nodegarden.analog_scaling.api import router as analog_scaling_router
from nodegarden.analog_scaling.session import AnalogScalingManager
from nodegarden.db.sqlite import SQLiteManager
from nodegarden.init.migrate import run_migrations
from nodegarden.init.seed import run_seed
from test_journal_api import ASGITestClient


CREATED = "2026-06-21T12:00:00Z"

SOIL_PARAMS = {"v_min": 1000, "v_max": 3000,
               "out_min": 0, "out_max": 100, "unit": "%"}
GENERIC_PARAMS = {"v_min": 500, "v_max": 2500,
                  "out_min": 0, "out_max": 10, "unit": "ppm"}


class FakeInflux:
    """Serves one LAST(raw) point whose age the test controls."""

    def __init__(self, raw=3100, age_seconds=5):
        self.raw = raw
        self.age_seconds = age_seconds

    @staticmethod
    def measurement_ref(name):
        return f'"nodegarden"."rp_raw"."{name}"'

    def query(self, _query):
        stamp = datetime.now(timezone.utc) - timedelta(seconds=self.age_seconds)
        return {"results": [{"series": [{
            "columns": ["time", "raw", "value"],
            "values": [[stamp.strftime("%Y-%m-%dT%H:%M:%SZ"), self.raw, 42.0]],
        }]}]}


def make_db(tmp_path):
    path = str(tmp_path / "nodegarden.db")
    run_migrations(path)
    run_seed(path)
    db = SQLiteManager(path)
    conn = db.get_connection()
    conn.execute(
        "INSERT INTO gardens VALUES ('g1', 'Garden', NULL, 0, ?, ?)",
        (CREATED, CREATED),
    )
    conn.execute(
        """INSERT INTO nodes (node_id, name, garden_id, board_profile_id,
           provisioning_state, has_camera, psram_size,
           discovered_at, created_at, updated_at)
           VALUES ('n1', 'Node', 'g1', 'bp_devkit30', 'provisioned', 0, 0,
                   ?, ?, ?)""",
        (CREATED, CREATED, CREATED),
    )
    conn.execute(
        """INSERT INTO node_runtime_state (node_id, connectivity_status,
           created_at, updated_at) VALUES ('n1', 'online', ?, ?)""",
        (CREATED, CREATED),
    )

    version = int(time.time())
    config = {
        "power_policy": "wired", "sbm_enabled": False,
        "power_io": None, "battery_curve": None,
        "devices": {
            "soil_1": {"type": "analog_soil", "pin": 34,
                       "params": dict(SOIL_PARAMS)},
            "gen_1": {"type": "generic_analog", "pin": 35,
                      "params": dict(GENERIC_PARAMS)},
        },
        "intervals": {"soil_1": 30, "gen_1": 30},
        "camera": None,
    }
    conn.execute(
        """INSERT INTO node_config_revisions (node_id, config_version,
           payload_json, origin, created_at) VALUES ('n1', ?, ?, 'onboarding', ?)""",
        (version, json.dumps(config), CREATED),
    )
    conn.execute(
        """INSERT INTO node_config_state (node_id, desired_config_version,
           last_applied_config_version, sync_status, confirmation_source,
           created_at, updated_at)
           VALUES ('n1', ?, ?, 'in_sync', 'cmd_ack', ?, ?)""",
        (version, version, CREATED, CREATED),
    )
    return db


def set_sync_status(db, status):
    """Force a sync_status, honouring the table's CHECK constraints."""
    conn = db.get_connection()
    desired = conn.execute(
        "SELECT desired_config_version FROM node_config_state WHERE node_id='n1'"
    ).fetchone()["desired_config_version"]
    if status == "in_sync":
        conn.execute(
            """UPDATE node_config_state SET sync_status='in_sync',
               last_applied_config_version=?, confirmation_source='cmd_ack'
               WHERE node_id='n1'""", (desired,))
    elif status == "rejected":
        conn.execute(
            """UPDATE node_config_state SET sync_status='rejected',
               last_rejected_config_version=? WHERE node_id='n1'""", (desired,))
    else:
        conn.execute(
            "UPDATE node_config_state SET sync_status=? WHERE node_id='n1'",
            (status,))


def build_app(db, influx):
    app = FastAPI()
    app.state.db = db
    app.state.influxdb = influx
    app.state.analog_scaling = AnalogScalingManager()
    app.include_router(analog_scaling_router)
    return app


@pytest.fixture
def stack(tmp_path):
    db = make_db(tmp_path)
    influx = FakeInflux()
    app = build_app(db, influx)
    with ASGITestClient(app) as client:
        yield client, db, influx


def capture(client, point, raw, influx, device="soil_1", age=1):
    influx.raw = raw
    influx.age_seconds = age
    return client.post(
        f"/api/nodes/n1/devices/{device}/analog-scaling/capture",
        json={"point": point},
    )


def applied_params(db, device="soil_1"):
    conn = db.get_connection()
    version = conn.execute(
        "SELECT desired_config_version FROM node_config_state WHERE node_id='n1'"
    ).fetchone()["desired_config_version"]
    payload = conn.execute(
        """SELECT payload_json FROM node_config_revisions
           WHERE node_id='n1' AND config_version=?""", (version,)
    ).fetchone()["payload_json"]
    return json.loads(payload)["devices"][device]["params"]


# ── status ─────────────────────────────────────────────────────

def test_status_reports_an_empty_session_as_not_ready(stack):
    client, _db, _influx = stack
    body = client.get("/api/nodes/n1/devices/soil_1/analog-scaling").json()
    assert body["device_type"] == "analog_soil"
    assert body["anchors"] == {"dry": None, "wet": None}
    assert body["captured"] == {"dry": False, "wet": False}
    assert body["ready_to_apply"] is False


def test_status_for_a_device_absent_from_config_is_rejected(stack):
    client, _db, _influx = stack
    response = client.get("/api/nodes/n1/devices/nope_1/analog-scaling")
    assert response.status_code == 409
    assert response.json()["detail"]["error"] == "device_not_configured"


def test_status_exposes_the_captured_anchor_not_just_a_boolean(stack):
    # The status shape must carry raw and timing per anchor, so the UI can
    # show what was captured rather than only that something was.
    client, _db, influx = stack
    capture(client, "dry", 3200, influx)

    body = client.get("/api/nodes/n1/devices/soil_1/analog-scaling").json()
    assert body["captured"] == {"dry": True, "wet": False}
    assert body["anchors"]["dry"]["raw"] == 3200
    assert body["anchors"]["dry"]["reading_time"]
    assert body["anchors"]["dry"]["captured_at"]
    assert body["anchors"]["wet"] is None
    assert body["ready_to_apply"] is False


# ── capture ────────────────────────────────────────────────────

def test_capturing_both_anchors_makes_the_session_ready(stack):
    client, _db, influx = stack
    assert capture(client, "dry", 3200, influx).status_code == 201
    assert capture(client, "wet", 1200, influx).status_code == 201

    body = client.get("/api/nodes/n1/devices/soil_1/analog-scaling").json()
    assert body["ready_to_apply"] is True


def test_capture_returns_the_raw_value_and_its_age(stack):
    client, _db, influx = stack
    body = capture(client, "dry", 2870, influx, age=3).json()
    assert body["point"] == "dry"
    assert body["raw"] == 2870
    assert body["age_seconds"] <= 5


def test_capture_of_a_stale_reading_is_refused(stack):
    # An anchor taken from an old reading silently produces a wrong scale.
    client, _db, influx = stack
    response = capture(client, "dry", 3200, influx, age=600)
    assert response.status_code == 409
    detail = response.json()["detail"]
    assert detail["error"] == "stale_reading"
    assert detail["max_age_seconds"] == 60
    assert detail["age_seconds"] > 60


def test_capture_rejects_an_unknown_anchor_name(stack):
    client, _db, _influx = stack
    response = client.post(
        "/api/nodes/n1/devices/soil_1/analog-scaling/capture",
        json={"point": "damp"},
    )
    assert response.status_code == 422


# ── apply: the in_sync gate ────────────────────────────────────

@pytest.mark.parametrize(
    "status", ["pending_delivery", "pending_ack", "rejected", "unknown"],
)
def test_apply_is_refused_until_the_node_config_has_converged(stack, status):
    # Raw values came from the config the node is actually running. Patching
    # a desired config that has not converged would compute anchors against a
    # base the node never had.
    client, db, influx = stack
    capture(client, "dry", 3200, influx)
    capture(client, "wet", 1200, influx)
    set_sync_status(db, status)

    response = client.post(
        "/api/nodes/n1/devices/soil_1/analog-scaling/apply", json={})
    assert response.status_code == 409
    detail = response.json()["detail"]
    assert detail["error"] == "config_not_in_sync"
    assert detail["sync_status"] == status


def test_apply_succeeds_when_config_is_in_sync(stack):
    client, _db, influx = stack
    capture(client, "dry", 3200, influx)
    capture(client, "wet", 1200, influx)

    response = client.post(
        "/api/nodes/n1/devices/soil_1/analog-scaling/apply", json={})
    assert response.status_code == 200, response.text
    assert response.json()["applied"] is True


# ── apply: anchor pairing ──────────────────────────────────────

def test_anchors_pair_by_raw_ordering_when_dry_reads_higher(stack):
    # Capacitive soil sensor: dry has the higher raw, so the output range
    # comes out inverted. v_min must still be the lower raw.
    client, _db, influx = stack
    capture(client, "dry", 3200, influx)
    capture(client, "wet", 1200, influx)

    params = client.post(
        "/api/nodes/n1/devices/soil_1/analog-scaling/apply", json={},
    ).json()["params"]
    assert params["v_min"] == 1200 and params["out_min"] == 100
    assert params["v_max"] == 3200 and params["out_max"] == 0


def test_anchors_pair_by_raw_ordering_when_dry_reads_lower(stack):
    client, _db, influx = stack
    capture(client, "dry", 1200, influx)
    capture(client, "wet", 3200, influx)

    params = client.post(
        "/api/nodes/n1/devices/soil_1/analog-scaling/apply", json={},
    ).json()["params"]
    assert params["v_min"] == 1200 and params["out_min"] == 0
    assert params["v_max"] == 3200 and params["out_max"] == 100


def test_identical_anchor_readings_cannot_produce_a_scale(stack):
    client, _db, influx = stack
    capture(client, "dry", 2000, influx)
    capture(client, "wet", 2000, influx)

    response = client.post(
        "/api/nodes/n1/devices/soil_1/analog-scaling/apply", json={})
    assert response.status_code == 422
    assert response.json()["detail"]["error"] == "raw_equality"


def test_apply_with_only_one_anchor_is_incomplete(stack):
    client, _db, influx = stack
    capture(client, "dry", 3200, influx)

    response = client.post(
        "/api/nodes/n1/devices/soil_1/analog-scaling/apply", json={})
    assert response.status_code == 409
    assert response.json()["detail"]["error"] == "incomplete"


# ── apply: presets vs required params ──────────────────────────

def test_analog_soil_presets_the_output_range_and_unit(stack):
    client, _db, influx = stack
    capture(client, "dry", 3200, influx)
    capture(client, "wet", 1200, influx)

    params = client.post(
        "/api/nodes/n1/devices/soil_1/analog-scaling/apply", json={},
    ).json()["params"]
    assert sorted([params["out_min"], params["out_max"]]) == [0, 100]
    assert params["unit"] == "%"


def test_generic_analog_requires_explicit_outputs_and_unit(stack):
    client, _db, influx = stack
    capture(client, "dry", 3200, influx, device="gen_1")
    capture(client, "wet", 1200, influx, device="gen_1")

    response = client.post(
        "/api/nodes/n1/devices/gen_1/analog-scaling/apply", json={})
    assert response.status_code == 422
    assert response.json()["detail"]["error"] == "params_required"


def test_generic_analog_maps_its_given_outputs_by_raw_ordering(stack):
    client, _db, influx = stack
    capture(client, "dry", 3200, influx, device="gen_1")
    capture(client, "wet", 1200, influx, device="gen_1")

    params = client.post(
        "/api/nodes/n1/devices/gen_1/analog-scaling/apply",
        json={"out_dry": 0, "out_wet": 500, "unit": "ppm"},
    ).json()["params"]
    # dry read higher, so the dry output travels to out_max.
    assert params["v_min"] == 1200 and params["out_min"] == 500
    assert params["v_max"] == 3200 and params["out_max"] == 0
    assert params["unit"] == "ppm"


def test_legacy_out_min_out_max_request_keys_are_not_accepted(stack):
    # out_min/out_max are the raw-sorted results, not per-anchor targets.
    # Sending them must not be mistaken for out_dry/out_wet.
    client, _db, influx = stack
    capture(client, "dry", 3200, influx, device="gen_1")
    capture(client, "wet", 1200, influx, device="gen_1")

    response = client.post(
        "/api/nodes/n1/devices/gen_1/analog-scaling/apply",
        json={"out_min": 0, "out_max": 500, "unit": "ppm"},
    )
    assert response.status_code == 422
    assert response.json()["detail"]["error"] == "params_required"


# ── apply: effect on config ────────────────────────────────────

def test_apply_writes_the_params_into_a_new_config_revision(stack):
    client, db, influx = stack
    conn = db.get_connection()
    before = conn.execute(
        "SELECT COUNT(*) c FROM node_config_revisions WHERE node_id='n1'"
    ).fetchone()["c"]

    capture(client, "dry", 3200, influx)
    capture(client, "wet", 1200, influx)
    client.post("/api/nodes/n1/devices/soil_1/analog-scaling/apply", json={})

    after = conn.execute(
        "SELECT COUNT(*) c FROM node_config_revisions WHERE node_id='n1'"
    ).fetchone()["c"]
    assert after == before + 1
    assert applied_params(db)["v_min"] == 1200


def test_apply_leaves_other_devices_untouched(stack):
    client, db, influx = stack
    capture(client, "dry", 3200, influx)
    capture(client, "wet", 1200, influx)
    client.post("/api/nodes/n1/devices/soil_1/analog-scaling/apply", json={})

    assert applied_params(db, "gen_1") == GENERIC_PARAMS


def test_apply_pushes_through_the_normal_config_path(stack):
    # The response embeds the config-push result as an object, and the node
    # is left awaiting delivery like any other config change.
    client, db, influx = stack
    capture(client, "dry", 3200, influx)
    capture(client, "wet", 1200, influx)

    push = client.post(
        "/api/nodes/n1/devices/soil_1/analog-scaling/apply", json={},
    ).json()["config_push"]
    assert isinstance(push, dict)
    assert push["sync_status"] == "pending_delivery"

    command = db.get_connection().execute(
        """SELECT COUNT(*) c FROM node_commands
           WHERE node_id='n1' AND cmd_type='config'"""
    ).fetchone()["c"]
    assert command == 1


def test_apply_consumes_the_anchors(stack):
    client, _db, influx = stack
    capture(client, "dry", 3200, influx)
    capture(client, "wet", 1200, influx)
    client.post("/api/nodes/n1/devices/soil_1/analog-scaling/apply", json={})

    body = client.get("/api/nodes/n1/devices/soil_1/analog-scaling").json()
    assert body["captured"] == {"dry": False, "wet": False}


# ── reset ──────────────────────────────────────────────────────

def test_reset_discards_the_session_without_applying(stack):
    client, db, influx = stack
    conn = db.get_connection()
    before = conn.execute(
        "SELECT COUNT(*) c FROM node_config_revisions WHERE node_id='n1'"
    ).fetchone()["c"]
    capture(client, "dry", 3200, influx)

    assert client.delete(
        "/api/nodes/n1/devices/soil_1/analog-scaling").status_code == 204

    body = client.get("/api/nodes/n1/devices/soil_1/analog-scaling").json()
    assert body["captured"] == {"dry": False, "wet": False}
    after = conn.execute(
        "SELECT COUNT(*) c FROM node_config_revisions WHERE node_id='n1'"
    ).fetchone()["c"]
    assert after == before
