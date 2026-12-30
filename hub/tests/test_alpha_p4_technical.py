"""P4.3d public projections. PYTHONPATH=. python tests/test_alpha_p4_technical.py --write"""
import hashlib
import json
import sys
import tempfile
from dataclasses import asdict
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import Mock, patch

import pytest
from fastapi import FastAPI, HTTPException, Request

from nodegarden.api.commands import list_commands
from nodegarden.api.data import get_battery_history, get_diagnostics_history
from nodegarden.api.nodes import delete_node, MediaPurgeFailed
from nodegarden.calibration.api import list_calibrations
from nodegarden.onboarding.api import list_node_events, list_revisions
from nodegarden.runtime.schedule import derive_expected_contact_schedule

sys.path.insert(0, str(Path(__file__).parent))
import test_alpha_p4_configuration_fixtures as cfg
from test_node_history_realtime_a4 import FakeInflux, influx_points

FILE = cfg.MANAGE / "technical-hub.json"
SOURCE = json.loads(cfg.SEEDS.read_text())
NOW = datetime.fromisoformat(SOURCE["generated_at"])


def ago(minutes):
    return (NOW - timedelta(minutes=minutes)).isoformat().replace("+00:00", "Z")


def series(nid, db, battery):
    load = get_battery_history if battery else get_diagnostics_history
    rows = []
    for index, value in enumerate([0, 1, 3, 2, 4]):
        point = dict(voltage=3.9-value*.05, percent=80-value, usb_present=False) if battery else dict(
            heap_free=141000-value*1250, rssi=-57+value, wifi_reconnects=index+1,
            mqtt_reconnects=2, i2c_resets=3 if index < 2 else 0, watchdog_resets=0)
        rows.append(dict(time=ago(400-60*index), **point))
    buckets = []
    for row in rows:
        bucket = dict(row, time=row["time"][:13]+":00:00Z")
        for key in (["voltage", "percent"] if battery else ["heap_free", "rssi"]):
            value = bucket.pop(key)
            bucket.update({stat+"_"+key: value for stat in ("mean", "min", "max")})
        buckets.append(bucket)
    results = {}
    for period in ["24h", "7d", "30d"]:
        for res in ["auto", "raw", "1h"]:
            raw = res == "raw" or (res == "auto" and period == "24h")
            with patch("nodegarden.api.history._utcnow", return_value=NOW):
                result = load(nid, period, None, None, res, db,
                              FakeInflux(influx_points(rows if raw else buckets)))
            if not isinstance(result, dict):
                results[period+res] = json.loads(result.body)["errors"][0]["message"]
                continue
            assert result["source"] == ("raw" if raw else "downsampled")
            results[period+res] = result
    return results


def sample(db, n):
    cfg.seed_node(db, n)
    conn = db.get_connection()
    nid = n["nodeId"]
    age = n["lastSeenMinutes"]
    missing = nid == "71E4C9"
    fields = dict(fw_version=n["fw"], fw_build_hash=n["fwBuild"],
                  last_rssi=n["rssi"], power_policy=n["power"],
                  runtime_mode=None if missing else "continuous",
                  ip=None if missing else "192.0.2.18", battery_percent=n["battery"],
                  battery_voltage=3.81 if n["battery"] is not None else None,
                  usb_present=None if missing else n["power"] == "wired",
                  diag_heap_free=125600, diag_heap_min=None if missing else 81120,
                  diag_wifi_reconnects=7, diag_mqtt_reconnects=None if missing else 4,
                  diag_i2c_resets=0, diag_watchdog_resets=None if missing else 0)
    phase = "sleeping" if nid == "2B9D55" else None if missing else "awake"
    changes = {"last_seen_at": ago(age), "sleep_phase": phase,
               "offline_since": ago(age) if n["connectivity"] == "offline" else None}
    for i, (key, value) in enumerate(fields.items()):
        changes[key] = value
        changes[key+"_observed_at"] = ago(age+i) if value is not None else None
    conn.execute("UPDATE node_runtime_state SET "+",".join(k+"=?" for k in changes)
                 +" WHERE node_id=?", (*changes.values(), nid))
    snapshot = cfg.get_node(nid, db)
    actions = cfg.evaluate_node_actions(conn, cfg.build_node_snapshot(conn, nid), None)
    schedule = derive_expected_contact_schedule(power_policy=snapshot["power_policy"],
        runtime_mode=snapshot["runtime_mode"], sleep_phase=phase, periodic_scheduler_supported=False)
    # The P3 fixture installation numbers registrations. SQLite uses opaque
    # random generation IDs. Bind only this initial active generation to 1.
    generation = conn.execute("SELECT registration_generation FROM nodes WHERE node_id=? AND removed_at IS NULL", (nid,)).fetchone()[0]
    assert generation
    # Verify the additive production identity before comparing every frozen
    # P4 field. Its random per-installation value maps to generation 1 here.
    registration_id = snapshot.pop("registration_id")
    assert registration_id == hashlib.sha256(generation.encode()).hexdigest()
    return dict(snapshot=snapshot, schedule=asdict(schedule), generation=1,
                actions={key: getattr(actions, key).model_dump() for key in
                         ("enter_on_demand_mode", "enter_sleep_mode", "remove_from_hub", "view_history")})


def exercise(db):
    nid = "90723C"
    conn = db.get_connection()
    conn.execute("""INSERT INTO node_events
        (event_id,node_id,category,severity,event_code,message,occurred_at,created_at)
        VALUES ('evt1',?,'connectivity','info','online','Online',?,?)""", (nid, ago(90), ago(90)))
    events = list_node_events(nid, None, None, None, 50, None, None, db)
    results = dict(diagnostics=series(nid, db, False), battery=series("2B9D55", db, True),
                   events=events, revisions=list_revisions(nid, db),
                   commands=list_commands(nid, None, None, None, 50, None, None, db),
                   calibrations=list_calibrations(nid, None, None, db))
    app = FastAPI()
    app.state.calibration_sessions = Mock()
    request = Request({"type": "http", "app": app})
    with patch("nodegarden.api.nodes.purge_node_camera_media", side_effect=MediaPurgeFailed("media_removal_cancelled")):
        with pytest.raises(HTTPException) as error:
            delete_node("C4A012", request, db)
        assert error.value.status_code == 500
        results["storage"] = error.value.detail
        assert cfg.get_node("C4A012", db)["node_id"] == "C4A012"
    with patch("nodegarden.api.nodes.purge_node_camera_media") as purge:
        retired = conn.execute(
            "SELECT registration_generation FROM nodes WHERE node_id=? AND removed_at IS NULL",
            ("71E4C9",),
        ).fetchone()[0]
        assert retired
        assert delete_node("71E4C9", request, db) is None
        purge.assert_called_once()
        app.state.calibration_sessions.destroy.assert_called_once_with("71E4C9", generation_id=retired)
        assert cfg.get_node("71E4C9", db).status_code == 404
        with pytest.raises(HTTPException) as gone:
            delete_node("71E4C9", request, db)
        assert gone.value.status_code == 404
    return results


def generate():
    records = {}
    for seed in SOURCE["seeds"]:
        with tempfile.TemporaryDirectory() as tmp:
            db = cfg._database(Path(tmp), seed, SOURCE["generated_at"])
            records[seed["id"]] = {n["nodeId"]: sample(db, n) for n in seed["nodes"]
                                   if n["provisioning"] == "provisioned"}
            if seed["id"] == "household":
                resources = exercise(db)
            db.close()
    return dict(records=records, **resources)


def test_technical_projections():
    assert json.loads(FILE.read_text()) == generate()


if __name__ == "__main__" and sys.argv[1:] == ["--write"]:
    FILE.write_text(json.dumps(generate(), separators=(",", ":")) + "\n")
