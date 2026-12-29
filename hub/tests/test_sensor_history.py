"""P6.3 GET contract. Migrated SQLite and actual loopback HTTP, scripted Influx."""
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from urllib.parse import urlencode

import pytest
from fastapi import FastAPI

from nodegarden.api.data import router
from nodegarden.db.influxdb import InfluxDBClient
from test_journal_api import ASGITestClient
from test_node_lifecycle_integrity_a5 import add_node, database


START = "2026-07-23T22:12:49Z"
END = "2026-07-30T22:12:49Z"
DAY = "2026-07-24T22:12:49Z"
EMPTY = {"results": [{"statement_id": 0}]}
BUCKET = ["time", "mean_value", "min_value", "max_value", "sample_count", "mean_raw"]
RAW = ["time", "value", "raw", "uncalibrated", "unscaled", "runtime_mode"]


def response(*rows, columns=BUCKET, unit="µS/cm"):
    return {"results": [{"series": [{
        "tags": {"node_id": "n1", "measurement_id": "ec", "unit": unit},
        "columns": columns,
        "values": list(rows),
    }]}]}


@pytest.fixture
def db(tmp_path):
    manager = database(tmp_path)
    add_node(manager, "n1")
    yield manager
    manager.close()


@pytest.fixture
def http(db):
    app = FastAPI()
    app.include_router(router)
    app.state.db = db
    influx = app.state.influxdb = InfluxDBClient("unused", "db")
    queries = []

    def request(*results, **params):
        pending = iter(results)

        def query(sql):
            queries.append(sql)
            result = next(pending)
            return result() if callable(result) else result

        influx.query = query
        args = {"node_id": "n1", "measurement_id": "ec", "start": START, "end": END}
        return client.get("/api/data/sensors?" + urlencode({**args, **params}))

    with ASGITestClient(app) as client:
        yield request, queries


def test_day_boundary_and_current_registration_after_reinstall(db, http):
    get, queries = http
    conn = db.get_connection()
    old = conn.execute("SELECT registration_generation FROM nodes").fetchone()[0]
    for n, gen, reason in [(2, "second", "reassociation"), (3, "third", "reinstall")]:
        conn.execute(
            "INSERT INTO node_lifecycle_history (generation_id,node_id,generation_number,"
            "continuity,discovered_at,created_at) VALUES (?,'n1',?,?,?,?)",
            (gen, n, reason, START, START),
        )
    conn.execute("UPDATE nodes SET registration_generation='third', generation_required=1")
    conn.execute("UPDATE node_config_state SET generation_id='third'")
    raw = response([START, 0, None, False, False, "continuous"], columns=RAW)
    body = get(raw, end=DAY).json()
    assert body["source"] == body["resolution"] == "raw"
    series, = body["series"]
    assert series["points"][0]["value"] == 0
    assert series["registration_id"] == sha256(b"third").hexdigest()
    assert series["applied_version"] == 1
    assert "third" not in str(body)
    assert get(EMPTY, EMPTY, end="2026-07-24T22:12:49.001Z").json()["resolution"] == "15m"
    assert len(queries) == 3
    for query in queries:
        assert "'second'" in query and "'third'" in query and old not in query
        assert '"registration_generation" = \'\'' not in query
        assert 'GROUP BY' in query and '"node_id", "measurement_id", "unit"' in query
    conn.execute("UPDATE nodes SET removed_at=?", (END,))
    assert get().status_code == 404


@pytest.mark.parametrize("change", [
    "UPDATE nodes SET registration_generation='replacement'",
    "UPDATE node_config_state SET last_applied_config_version=NULL, "
    "confirmation_source=NULL, sync_status='unknown'",
])
def test_registration_or_applied_change_during_read_fails_closed(db, http, change):
    get, _ = http

    def replaced():
        db.get_connection().execute(change)
        return response([START, 123, None, False, False, "continuous"], columns=RAW)

    result = get(replaced, end=DAY)
    assert result.status_code == 409
    assert result.json()["detail"]["error"] == "history_context_changed"


def test_short_custom_window_after_raw_expiry(http):
    get, queries = http
    today = datetime.now(timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
    old = today - timedelta(days=120)
    args = {
        "start": (old + timedelta(minutes=2)).isoformat(),
        "end": (old + timedelta(days=1, minutes=2)).isoformat(),
    }
    t = (old + timedelta(minutes=15)).isoformat()
    retained = get(EMPTY, response([t, 5, 4, 6, 3, None]), **args).json()
    assert retained["resolution"] == "15m" and retained["source"] == "downsampled"
    point, = retained["series"][0]["points"]
    assert point["time"] == t and point["from_raw"] is False
    assert len(queries) == 2 and '"sensor_data_15m"' in queries[-1]
    assert f"time >= '{old:%Y-%m-%d}T00:02:00Z'" in queries[-1]
    assert f"time < '{old + timedelta(days=1):%Y-%m-%d}T00:00:00Z'" in queries[-1]
    assert get(EMPTY, EMPTY, **args).json()["resolution"] == "raw"
    assert get(EMPTY, resolution="raw", **args).json()["series"] == []
    assert get(EMPTY, start=(today - timedelta(days=1)).isoformat(),
               end=today.isoformat()).json()["resolution"] == "raw"
    assert len(queries) == 6  # No grouped raw retry or extra lookup for a recent day.


def test_missing_and_partial_aggregates_stay_in_window(http):
    get, queries = http
    t = "2026-07-24T00:00:00Z"
    grouped = response(
        ["2026-07-23T22:00:00Z", 0, 0, 0, 1, None],
        [t, 3, 0, 6, 2, None],
        ["2026-07-30T22:00:00Z", 5, 5, 5, 1, None],
    )
    body = get(EMPTY, grouped).json()
    assert body["source"] == "downsampled" and body["resolution"] == "15m"
    points = body["series"][0]["points"]
    assert [p["time"] for p in points] == [START, t, "2026-07-30T22:00:00Z"]
    assert all(p["from_raw"] for p in points)
    assert '"rp_downsampled"."sensor_data_15m"' in queries[0]
    assert "time < '2026-07-30T22:00:00Z'" in queries[0]
    assert '"rp_raw"."sensor_data"' in queries[1]
    assert 'GROUP BY time(15m)' in queries[1] and 'fill(none)' in queries[1]
    assert 'mean("value")' in queries[1] and 'count("value")' in queries[1]
    assert f"time >= '{START}' AND time < '{END}'" in queries[1]
    stored = response(["2026-07-24T00:00:00.000Z", 3, 0, 6, 2, None])
    mixed = get(stored, grouped).json()["series"][0]["points"]
    assert len(mixed) == 3 and not mixed[1]["from_raw"]
    assert mixed[1]["sample_count"] == 2
    # Late raw deliveries can prove a CQ interval incomplete.
    late = get(response([t, 0, 0, 0, 1, None]), grouped).json()
    assert late["series"][0]["points"] == points


def test_stored_quarter_split_by_reinstall_handles_expired_raw(http):
    get, _ = http
    t = "2026-07-24T00:00:00Z"
    stored = response([t, 1, 0, 2, 3, 100], [t, 9, 9, 9, 1, 150])
    bucket, = get(stored, EMPTY).json()["series"][0]["points"]
    assert bucket == {**dict(zip(BUCKET, [t, 3, 0, 9, 4, None])), "from_raw": False}


def test_batched_quarter_preserves_nodes_and_handles_partial_edges(db, http):
    get, queries = http
    db.get_connection().execute(
        "INSERT INTO nodes (node_id,name,discovered_at,created_at,updated_at) "
        "VALUES ('n2','second',?,?,?)", (DAY, DAY, DAY),
    )
    series = response(["2026-07-23T22:00:00Z", 1, 1, 1, 1, None])
    second = response(["2026-07-23T22:00:00Z", 9, 9, 9, 1, None])["results"][0]["series"][0]
    second["tags"]["node_id"] = "n2"
    series["results"][0]["series"].append(second)
    r = get(series, node_id="n1,n2", end="2026-07-23T22:14:00Z", resolution="15m")
    assert len(queries) == 1 and "time(15m)" in queries[0]
    a, b = r.json()["series"]
    assert a["registration_id"] != b["registration_id"]
    assert a["applied_version"] == 1 and b["applied_version"] is None
    assert [s["points"][0]["mean_value"] for s in (a, b)] == [1, 9]


def test_technical_only_and_different_unit_are_separate_series(http):
    get, _ = http
    t = "2026-07-24T00:00:00Z"
    stored = response([t, 0, 0, 0, 1, None])
    grouped = response([t, None, None, None, None, 1024], unit="")
    series = {s["unit"]: s["points"] for s in get(stored, grouped).json()["series"]}
    assert series["µS/cm"][0]["mean_value"] == 0
    assert series[None][0]["mean_value"] is None and series[None][0]["mean_raw"] == 1024


def test_limits_no_partial_success_no_raw_download_for_all(http):
    get, queries = http
    overflow = response(*([[START, 1, None, False, False, "continuous"]] * 10001), columns=RAW)
    rejected = get(overflow, resolution="raw")
    assert rejected.status_code == 422
    assert rejected.json()["detail"]["error"] == "raw_exceeds_limit"
    assert queries[0].endswith("LIMIT 10001")
    assert get(overflow, EMPTY, EMPTY, end=DAY).json()["resolution"] == "15m"
    assert get(EMPTY, EMPTY, start="1970-01-01T00:00:00Z").status_code == 200
    assert "1970-" not in queries[-1]
    assert "fill(none)" in queries[-1] and queries[-1].endswith("LIMIT 36001")
    too_many = response(*([[START, 1, 1, 1, 1, None]] * 36001))
    assert get(too_many, EMPTY).status_code == 422


def test_empty_invalid_and_failed_reads_are_distinct(http):
    get, queries = http
    assert get(EMPTY, EMPTY).json() == {"resolution": "15m", "source": "downsampled", "series": []}
    assert get(start=END).status_code == 422
    assert get(node_id=" , ").status_code == 422
    assert get(start="2026-07-24").status_code == 422
    assert get(resolution="invalid").status_code == 422
    assert len(queries) == 2
    for failure in [None, {"error": "down"}, {"results": [{"error": "down"}]},
                    {"results": [{"partial": True}]}]:
        assert get(failure).status_code == 503
        assert get(EMPTY, failure).status_code == 503
