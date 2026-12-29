"""
Sensor Data — /api/data

Read-only queries against InfluxDB. Abstracts away retention
policies and continuous queries.
"""

import json
import logging
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse

from .deps import get_calibration_sessions, get_db, get_influxdb
from ..db.influxdb import InfluxDBClient, quote_influxql_string_literal
from ..db.sqlite import SQLiteManager
from ..liveness.inventory import (
    TelemetryUnavailableError,
    build_expected_measurement_inventory,
)
from ..lifecycle import influx_lineage_filter
from ..node_detail.service import _registration_id
from .history import (
    _format_utc,
    parse_history_window,
    query_battery_history,
    query_diagnostics_history,
)

router = APIRouter(prefix="/api/data", tags=["data"])
log = logging.getLogger(__name__)

# Auto-resolution thresholds
_SENSOR_RAW_MAX_HOURS = 24
_RAW_POINT_LIMIT = 10_000
# 365 days at 96 buckets/day, plus room for the last retained shard.
_BUCKET_LIMIT = 36_000


def _parse_influx_results(result: dict) -> list[dict]:
    """Parse InfluxDB query response into flat point dicts."""
    points = []
    if not result or "results" not in result:
        return points

    for r in result["results"]:
        for series in r.get("series", []):
            columns = series["columns"]
            tags = series.get("tags", {})
            for row in series.get("values", []):
                point = dict(zip(columns, row))
                point.update(tags)
                points.append(point)
    return points


def _influx_unavailable():
    raise HTTPException(
        503,
        detail={
            "error": "telemetry_unavailable",
            "message": "Telemetry storage is temporarily unavailable. "
            "Hub state and commands are still operational.",
        },
    )


# ── Latest readings ────────────────────────────────────────────

@router.get("/sensors/latest")
def get_latest_readings(
    node_id: str | None = Query(None),
    garden_id: str | None = Query(None),
    system_id: str | None = Query(None),
    db: SQLiteManager = Depends(get_db),
    influxdb: InfluxDBClient = Depends(get_influxdb),
    calibration_sessions=Depends(get_calibration_sessions),
):
    """Latest reading per measurement for the traffic light dashboard.

    Scope: exactly one of node_id, garden_id, system_id, or none
    (all provisioned nodes). Multiple scope filters → 422.
    """
    # Validate scope
    filters = [f for f in [node_id, garden_id, system_id] if f is not None]
    if len(filters) > 1:
        raise HTTPException(
            422, detail="Specify at most one scope filter "
            "(node_id, garden_id, or system_id)"
        )

    # Resolve node_ids from SQLite for garden/system scope
    conn = db.get_connection()

    if garden_id:
        node_ids = [
            r[0] for r in conn.execute(
                "SELECT node_id FROM nodes "
                "WHERE garden_id = ? AND provisioning_state = 'provisioned' "
                "AND removed_at IS NULL",
                (garden_id,),
            ).fetchall()
        ]
    elif system_id:
        node_ids = [
            r[0] for r in conn.execute(
                "SELECT node_id FROM nodes "
                "WHERE system_id = ? AND provisioning_state = 'provisioned' "
                "AND removed_at IS NULL",
                (system_id,),
            ).fetchall()
        ]
    elif node_id:
        if conn.execute(
            "SELECT 1 FROM nodes WHERE node_id = ? AND removed_at IS NULL",
            (node_id,),
        ).fetchone() is None:
            raise HTTPException(404, detail={"error": "node_not_found", "message": "Node not found."})
        node_ids = [node_id]
    else:
        node_ids = [
            r[0] for r in conn.execute(
                "SELECT node_id FROM nodes "
                "WHERE provisioning_state = 'provisioned' AND removed_at IS NULL"
            ).fetchall()
        ]

    if not node_ids:
        return {"items": []}

    try:
        inventory = build_expected_measurement_inventory(
            conn,
            influxdb,
            calibration_sessions,
            node_ids=node_ids,
        )
    except TelemetryUnavailableError:
        _influx_unavailable()

    items = inventory["latest_readings"]
    states_by_node = inventory["states_by_node"]

    for item in items:
        item["state"] = states_by_node.get(item["node_id"], {}).get(
            item["measurement_id"], "unknown"
        )

    return {"items": items}


# ── Sensor history ─────────────────────────────────────────────

def _history_registrations(conn, node_ids):
    # node_id is required by generation_lineage to walk confirmed reinstalls.
    # The public registration key stays on the active registration.
    placeholders = ",".join("?" for _ in node_ids)
    rows = conn.execute(
        "SELECT n.node_id, n.registration_generation, n.generation_required, "
        "c.last_applied_config_version FROM nodes n "
        "LEFT JOIN node_config_state c ON c.node_id = n.node_id "
        "AND c.generation_id = n.registration_generation "
        f"WHERE n.removed_at IS NULL AND n.node_id IN ({placeholders})",
        node_ids,
    )
    return {row["node_id"]: row for row in rows}


def _sensor_series(influxdb, predicate, start, end, *, mode):
    """One bounded Influx read. Overflow is never returned as a partial series."""
    measurement = "sensor_data"
    group = '"node_id", "measurement_id", "unit"'
    limit = _BUCKET_LIMIT
    if mode == "raw":
        fields = '"value", "raw", "uncalibrated", "unscaled", "runtime_mode"'
        limit = _RAW_POINT_LIMIT
    elif mode == "stored":
        measurement = "sensor_data_15m"
        fields = '"mean_value", "min_value", "max_value", "sample_count", "mean_raw"'
    else:
        # Same aggregates as cq_sensor_15m_a5. Never send the original
        # samples to the hub or synthesize entries for empty intervals.
        fields = (
            'mean("value") AS "mean_value", min("value") AS "min_value", '
            'max("value") AS "max_value", count("value") AS "sample_count", '
            'mean("raw") AS "mean_raw"'
        )
        group = f"time(15m), {group} fill(none)"

    result = influxdb.query(
        f"SELECT {fields} FROM {influxdb.measurement_ref(measurement)} "
        f"WHERE {predicate} AND time >= '{_format_utc(start)}' "
        f"AND time < '{_format_utc(end)}' GROUP BY {group} "
        f"ORDER BY time ASC LIMIT {limit + 1}"
    )
    # InfluxDB can return errors in a 200 response.
    if (not isinstance(result, dict) or result.get("error") or result.get("partial")
            or not isinstance(result.get("results"), list) or not result["results"]):
        _influx_unavailable()

    series = {}
    for statement in result["results"]:
        if (not isinstance(statement, dict) or statement.get("error")
                or statement.get("partial") or not isinstance(statement.get("series", []), list)):
            _influx_unavailable()
        for item in statement.get("series", []):
            tags = item.get("tags", {})
            columns = item.get("columns", [])
            if (item.get("partial") or not tags.get("node_id") or not tags.get("measurement_id")
                    or "time" not in columns or not isinstance(item.get("values"), list)):
                _influx_unavailable()
            key = (tags["node_id"], tags["measurement_id"], tags.get("unit") or None)
            points = series.setdefault(key, [])
            if len(points) + len(item["values"]) > limit:
                return None
            for row in item["values"]:
                if not isinstance(row, list) or len(row) != len(columns):
                    _influx_unavailable()
                points.append(dict(zip(columns, row)))
    return series


def _quarter(dt):
    return dt.replace(minute=dt.minute // 15 * 15, second=0, microsecond=0)


def _merge_stored(a, b):
    """A reinstall or power-policy change can split a CQ interval in two."""
    rows = [p for p in (a, b) if p["sample_count"]]
    count = sum(p["sample_count"] for p in rows)
    # A CQ counts semantic samples only. It does not store the raw ADC count,
    # so two raw averages cannot be combined with a defensible weight.
    return {
        "time": a["time"],
        "sample_count": count or None,
        "mean_value": (
            sum(p["mean_value"] * p["sample_count"] for p in rows) / count
            if count else None
        ),
        "min_value": min((p["min_value"] for p in rows), default=None),
        "max_value": max((p["max_value"] for p in rows), default=None),
        "mean_raw": None,
    }


def _sensor_buckets(influxdb, predicate, start, end, *, stored_only=False):
    # A CQ timestamp identifies the START of a 15-minute interval. Its
    # extrema are only valid for a query covering that entire interval.
    complete_end = _quarter(end)
    stored = _sensor_series(
        influxdb, predicate, start, complete_end, mode="stored"
    ) if start + timedelta(minutes=15) <= complete_end else {}
    if stored is None:
        raise HTTPException(422, detail="Too many 15-minute intervals")
    # The raw policy retains 90 days. Allow an extra shard, but never
    # group raw intervals all the way back to the Unix epoch for "All".
    lower = _quarter(min(end, datetime.now(timezone.utc)) - timedelta(days=100))
    grouped = {} if stored_only else _sensor_series(
        influxdb, predicate, max(start, lower), end, mode="grouped"
    )
    if grouped is None:
        raise HTTPException(422, detail="Too many 15-minute intervals")

    for key in dict.fromkeys((*stored, *grouped)):
        buckets = {}
        for point in stored.get(key, []):
            t = datetime.fromisoformat(point["time"])
            buckets[t] = _merge_stored(buckets[t], point) if t in buckets else point
            buckets[t]["from_raw"] = False
        for point in grouped.get(key, []):
            # Influx rounds the first timestamp down even for a partial
            # interval. Clip the label to the range used for its samples.
            t = datetime.fromisoformat(point["time"])
            if t < start:
                t = start
                point["time"] = _format_utc(start)
            # Prefer a complete stored bucket. Raw samples can recover
            # delayed deliveries or an ADC mean after a split interval.
            previous = buckets.get(t)
            if (previous is None
                    or (point["sample_count"] or 0) > (previous["sample_count"] or 0)
                    or (point["sample_count"] == previous["sample_count"]
                        and previous["mean_raw"] is None and point["mean_raw"] is not None)):
                point["from_raw"] = True
                buckets[t] = point
        if len(buckets) > _BUCKET_LIMIT:
            raise HTTPException(422, detail="Too many 15-minute intervals")
        stored[key] = [buckets[t] for t in sorted(buckets)]
    return stored


@router.get("/sensors")
def get_sensor_history(
    node_id: str = Query(..., description="Required, comma-separated"),
    start: str = Query(...),
    end: str = Query(...),
    measurement_id: str | None = Query(None),
    resolution: str = Query("auto"),
    db: SQLiteManager = Depends(get_db),
    influxdb: InfluxDBClient = Depends(get_influxdb),
):
    """Sensor history in [start, end). Resolution: auto, raw, or 15m."""
    try:
        start_dt = datetime.fromisoformat(start.replace("Z", "+00:00"))
        end_dt = datetime.fromisoformat(end.replace("Z", "+00:00"))
    except ValueError:
        raise HTTPException(422, detail="Invalid date format")

    if not start_dt.tzinfo or not end_dt.tzinfo or start_dt >= end_dt:
        raise HTTPException(422, detail="Specify ordered timestamps with timezone")
    if resolution not in ("auto", "raw", "15m"):
        raise HTTPException(422, detail="resolution must be auto, raw, or 15m")
    start_dt = start_dt.astimezone(timezone.utc)
    end_dt = end_dt.astimezone(timezone.utc)

    node_ids = list(dict.fromkeys(n.strip() for n in node_id.split(",") if n.strip()))
    if not node_ids:
        raise HTTPException(422, detail="node_id is required")
    conn = db.get_connection()
    registrations = _history_registrations(conn, node_ids)
    if len(registrations) != len(node_ids):
        raise HTTPException(404, detail={"error": "node_not_found", "message": "Node not found."})

    quote = quote_influxql_string_literal
    predicate = "(" + " OR ".join(
        f'("node_id" = {quote(nid)} AND {influx_lineage_filter(conn, row)})'
        for nid, row in registrations.items()
    ) + ")"
    if measurement_id:
        predicate += " AND (" + " OR ".join(
            f'"measurement_id" = {quote(mid.strip())}' for mid in measurement_id.split(",")
        ) + ")"

    series = None
    if resolution == "raw" or (
        resolution == "auto" and end_dt - start_dt <= timedelta(hours=_SENSOR_RAW_MAX_HOURS)
    ):
        series = _sensor_series(influxdb, predicate, start_dt, end_dt, mode="raw")
        if series is None and resolution == "raw":
            raise HTTPException(422, detail={
                "error": "raw_exceeds_limit",
                "message": "Too many raw samples. Use resolution=auto or resolution=15m.",
                "max_points_per_series": _RAW_POINT_LIMIT,
            })

    raw = series is not None
    if not raw:
        series = _sensor_buckets(influxdb, predicate, start_dt, end_dt)
    elif (resolution == "auto" and not any(series.values())
          and start_dt < datetime.now(timezone.utc) - timedelta(days=90)):
        # A short custom range can outlive rp_raw. Only a complete stored
        # quarter can supply evidence after the raw read returned empty.
        retained = _sensor_buckets(influxdb, predicate, start_dt, end_dt, stored_only=True)
        if any(retained.values()):
            series = retained
            raw = False
    # Avoid both an open SQLite transaction during I/O and returning old
    # rows under a replaced registration or a new applied revision.
    if _history_registrations(conn, node_ids) != registrations:
        raise HTTPException(409, detail={
            "error": "history_context_changed",
            "message": "Node registration or applied configuration changed.",
        })
    return {
        "source": "raw" if raw else "downsampled",
        "resolution": "raw" if raw else "15m",
        "series": [
            {
                "node_id": nid,
                "measurement_id": mid,
                "unit": unit,
                "registration_id": _registration_id(registrations[nid]["registration_generation"]),
                "applied_version": registrations[nid]["last_applied_config_version"],
                "points": points,
            }
            for (nid, mid, unit), points in series.items() if points
        ],
    }


# ── Node technical history ────────────────────────────────────

def _require_node(db: SQLiteManager, node_id: str):
    row = db.get_connection().execute(
        "SELECT registration_generation, generation_required FROM nodes "
        "WHERE node_id = ? AND removed_at IS NULL", (node_id,)
    ).fetchone()
    if row is None:
        raise HTTPException(
            404,
            detail={
                "error": "node_not_found",
                "message": "Node not found.",
            },
        )
    return row


def _history_response(node_id: str, window, points: list[dict]) -> dict:
    return {
        "node_id": node_id,
        "range": {"start": window.start_iso, "end": window.end_iso},
        "source": "raw" if window.uses_raw else "downsampled",
        "resolution": window.resolution,
        "points": points,
    }


def _history_error_response(exc: HTTPException) -> JSONResponse:
    detail = exc.detail if isinstance(exc.detail, dict) else {
        "error": "history_request_failed",
        "message": str(exc.detail),
    }
    code = detail.get("error")
    if code in ("invalid_range", "invalid_time_range", "invalid_resolution"):
        field = "resolution" if code == "invalid_resolution" else "range"
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "errors": [{
                    "field": field,
                    "code": code,
                    "message": detail.get("message", "Invalid query."),
                }]
            },
        )
    return JSONResponse(status_code=exc.status_code, content=detail)


@router.get("/diagnostics")
def get_diagnostics_history(
    node_id: str = Query(...),
    range: str | None = Query(None),
    start: str | None = Query(None),
    end: str | None = Query(None),
    resolution: str = Query("auto"),
    db: SQLiteManager = Depends(get_db),
    influxdb: InfluxDBClient = Depends(get_influxdb),
):
    try:
        registration = _require_node(db, node_id)
        window = parse_history_window(
            range_name=range,
            start=start,
            end=end,
            resolution=resolution,
        )
        points = query_diagnostics_history(
            influxdb, node_id, window,
            influx_lineage_filter(db.get_connection(), registration),
        )
    except HTTPException as exc:
        return _history_error_response(exc)
    return _history_response(node_id, window, points)


@router.get("/battery")
def get_battery_history(
    node_id: str = Query(...),
    range: str | None = Query(None),
    start: str | None = Query(None),
    end: str | None = Query(None),
    resolution: str = Query("auto"),
    db: SQLiteManager = Depends(get_db),
    influxdb: InfluxDBClient = Depends(get_influxdb),
):
    try:
        registration = _require_node(db, node_id)
        window = parse_history_window(
            range_name=range,
            start=start,
            end=end,
            resolution=resolution,
        )
        points = query_battery_history(
            influxdb, node_id, window,
            influx_lineage_filter(db.get_connection(), registration),
        )
    except HTTPException as exc:
        return _history_error_response(exc)
    return _history_response(node_id, window, points)
