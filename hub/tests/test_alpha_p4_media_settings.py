"""P4.5b reference projections from the real Settings routes. No media files."""
import json
import os
from pathlib import Path

from test_settings_api import (  # noqa: F401
    client, db, insert_node, insert_snapshot, insert_timelapse, stored,
)

FIXTURE = (Path(__file__).resolve().parents[2] /
           "frontend/reference/manage/fixtures/media-hub.json")
ROOT = "/api/settings"
KEYS = ("snapshot_retention_days", "timelapse_retention_days",
        "timelapse_fps", "timelapse_resolution")


def test_media_reference(client, db, monkeypatch):
    monkeypatch.setattr("nodegarden.settings.api._now", lambda: "2026-12-17T12:00:00Z")

    def get(path):
        response = client.get(ROOT + path)
        assert response.status_code == 200
        return response.json()

    def read():
        return {item["setting_key"]: item["value"] for item in get("")["items"]
                if item["setting_key"] in KEYS}

    def patch(key, value):
        body = {"value": value}
        if key.endswith("_days"):
            body["expected_value"] = read()[key]
        result = client.patch(f"{ROOT}/{key}", json=body)
        assert result.status_code == 200
        assert result.json()["value"] == read()[key] == value
        return result.json()

    empty = get("/media-storage")
    insert_node(db, "cam1", generation="current")
    insert_node(db, "cam2", generation="second")
    insert_snapshot(db, "earlier", "cam1", size=200000, generation="previous")
    insert_snapshot(db, "missing", "cam2", status="fetch_failed")
    # Generate the remainder of the logical aggregate in a single test DB query.
    db.get_connection().execute("""
        WITH RECURSIVE ids(i) AS (SELECT 1 UNION ALL SELECT i+1 FROM ids WHERE i<6999)
        INSERT INTO camera_snapshots (snapshot_id, node_id, trigger_type,
            fetch_status, file_path, file_size, stored_at, captured_at, generation_id, created_at)
        SELECT 'current-'||i, node_id, trigger_type, fetch_status, file_path, file_size,
               stored_at, captured_at, 'current', created_at
        FROM ids, camera_snapshots WHERE snapshot_id='earlier'
    """)
    for i in range(8):
        insert_timelapse(db, f"video-{i}", "cam2", size=10000000, generation="second")
    typical = get("/media-storage")
    assert typical["total_media_bytes"] == 1480000000
    defaults = read()
    warnings = {}
    for key, value in zip(KEYS, (45, 400, 7, "1920x1080")):
        if key.endswith("_days"):
            warning = patch(key, 30)["warning"]
            warnings[key] = warning.replace(str(defaults[key]), "{old}").replace("30", "{new}")
            assert "warning" not in patch(key, defaults[key])
        patch(key, value)
    custom = read()
    assert get("/media-storage") == typical
    db.get_connection().execute(
        """UPDATE hub_settings SET value_json='"3840x2160"'
           WHERE setting_key='timelapse_resolution'"""
    )
    legacy = get("/timelapse_resolution")
    assert legacy["unsupported_value"] and stored(db, KEYS[-1]) == legacy["value"]
    expected = dict(empty=empty, typical=typical, defaults=defaults, custom=custom,
                    legacy=legacy, warnings=warnings)
    if os.environ.get("NG_UPDATE_P45B_FIXTURE") == "1":
        FIXTURE.write_text(json.dumps(expected, indent=2, sort_keys=True) + "\n")
    assert json.loads(FIXTURE.read_text()) == expected
