"""Bind Advanced Settings to public reads, independent writes and real consumers."""
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

from nodegarden.calibration.session import SessionManager
from nodegarden.calibration.timeout import CalibrationTimeoutService
from nodegarden.liveness.calculation import OFFLINE_THRESHOLD_MULTIPLE, calculate_liveness
from test_settings_api import client, db  # noqa: F401

FIXTURE = (Path(__file__).resolve().parents[2] /
           "frontend/reference/manage/fixtures/advanced-hub.json")
ROOT = "/api/settings"
BOUNDS = {"multiplier": (1, 10), "offline_grace_seconds": (30, 600),
          "calibration_timeout_seconds": (60, 1800)}
NOW = datetime(2026, 12, 18, 12, tzinfo=timezone.utc)


def test_advanced_reference(client, db, monkeypatch):
    stamp = NOW.isoformat().replace("+00:00", "Z")
    monkeypatch.setattr("nodegarden.settings.api._now", lambda: stamp)

    def read():
        response = client.get(ROOT)
        assert response.status_code == 200
        return {item["setting_key"]: item["value"] for item in response.json()["items"]
                if item["setting_key"] in BOUNDS}

    def credentials():
        response = client.get(ROOT + "/broker")
        assert response.status_code == 200
        items = response.json()["items"]
        for item in items:
            assert set(item) == {"role", "status", "username", "created_at"}
            assert item["status"] == "active"
        return items

    empty = credentials()
    assert empty == []
    for role, user in [("hub_internal", "nodegarden_hub"), ("node_shared", "nodegarden_nodes")]:
        db.get_connection().execute(
            """INSERT INTO broker_credentials
               (broker_credential_id, role, username, password_hash, status, created_at, updated_at)
               VALUES (?,?,?,'','active',?,?)""", (role, role, user, stamp, stamp))
        if role == "hub_internal":
            partial = credentials()
            assert len(partial) == 1
    configured = credentials()
    assert len(configured) == 2

    defaults = read()
    assert set(defaults) == set(BOUNDS)
    for (key, (low, high)), custom_value in zip(BOUNDS.items(), (3, 75, 125)):
        before = read()
        for value in (low - 1, high + 1, True, low + 0.5, str(high)):
            assert client.patch(f"{ROOT}/{key}", json={"value": value}).status_code == 422
            assert read() == before
        for value in (low, high, custom_value):
            response = client.patch(f"{ROOT}/{key}", json={"value": value})
            assert response.status_code == 200 and response.json()["value"] == value
            assert read() == {**before, key: value}

    custom = read()
    assert CalibrationTimeoutService(db, SessionManager())._timeout_seconds() == 125
    assert OFFLINE_THRESHOLD_MULTIPLE == 3
    for policy, factor in [("wired", 1), ("battery", 2), ("backup", 2)]:
        for cadence in (30, 300):
            window = 3 * cadence * factor + 75
            for age, state in [(window, "online"), (window + 1, "stale"),
                               (3 * window - 1, "stale"), (3 * window, "offline")]:
                result = calculate_liveness(
                    node_state={"last_seen_at": NOW - timedelta(seconds=age)},
                    applied_config={"power_policy": policy,
                                    "devices": {"soil": {"type": "analog_soil"}},
                                    "intervals": {"soil": cadence}},
                    settings=custom, now=NOW)
                assert result["node_threshold_seconds"] == window
                assert result["connectivity_status"] == state

    db.get_connection().execute(
        "UPDATE hub_settings SET value_json='15' WHERE setting_key='offline_grace_seconds'")
    legacy = read()
    assert client.get(ROOT + "/offline_grace_seconds").json()["unsupported_value"]
    expected = dict(defaults=defaults, custom=custom, legacy=legacy,
                    configured=configured, partial=partial, empty=empty,
                    offline_multiple=OFFLINE_THRESHOLD_MULTIPLE)
    if os.environ.get("NG_UPDATE_P45D_FIXTURE") == "1":
        FIXTURE.write_text(json.dumps(expected, indent=2, sort_keys=True) + "\n")
    assert json.loads(FIXTURE.read_text()) == expected
