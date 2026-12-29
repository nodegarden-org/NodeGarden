"""Shared diagnostics and battery history query semantics."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException

from ..db.influxdb import InfluxDBClient



RAW_POINT_LIMIT = 10_000
AUTO_RAW_MAX_HOURS = 24

_RANGE_DURATIONS = {
    "1h": timedelta(hours=1),
    "6h": timedelta(hours=6),
    "12h": timedelta(hours=12),
    "24h": timedelta(hours=24),
    "7d": timedelta(days=7),
    "30d": timedelta(days=30),
    "90d": timedelta(days=90),
}

_DIAGNOSTICS_RAW_FIELDS = (
    "rssi",
    "heap_free",
    "heap_min",
    "i2c_resets",
    "wifi_reconnects",
    "mqtt_reconnects",
    "watchdog_resets",
)
_DIAGNOSTICS_GAUGES = ("rssi", "heap_free", "heap_min")
_DIAGNOSTICS_COUNTERS = (
    "i2c_resets",
    "wifi_reconnects",
    "mqtt_reconnects",
    "watchdog_resets",
)


def _error(code: str, message: str, *, status_code: int = 422) -> None:
    raise HTTPException(
        status_code,
        detail={"error": code, "message": message},
    )


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _format_utc(value: datetime) -> str:
    value = value.astimezone(timezone.utc)
    if value.microsecond:
        return value.isoformat(timespec="microseconds").replace("+00:00", "Z")
    return value.isoformat(timespec="seconds").replace("+00:00", "Z")


def _parse_utc(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except (AttributeError, TypeError, ValueError):
        _error("invalid_time_range", "start and end must be valid UTC timestamps")
    if parsed.tzinfo is None or parsed.utcoffset() != timedelta(0):
        _error("invalid_time_range", "start and end must be UTC timestamps")
    return parsed.astimezone(timezone.utc)


@dataclass(frozen=True)
class HistoryWindow:
    start: datetime
    end: datetime
    resolution: str

    @property
    def start_iso(self) -> str:
        return _format_utc(self.start)

    @property
    def end_iso(self) -> str:
        return _format_utc(self.end)

    @property
    def uses_raw(self) -> bool:
        return self.resolution == "raw"


def parse_history_window(
    *,
    range_name: str | None,
    start: str | None,
    end: str | None,
    resolution: str,
    now: datetime | None = None,
) -> HistoryWindow:
    """Validate the shared range/resolution wire and select one source."""
    if resolution not in ("auto", "raw", "1h"):
        _error("invalid_resolution", "resolution must be auto, raw, or 1h")

    if range_name is not None and (start is not None or end is not None):
        _error("invalid_range", "range cannot be combined with start or end")

    if range_name is None:
        if start is None and end is None:
            _error("invalid_range", "range or start/end is required")
        if start is None or end is None:
            _error("invalid_time_range", "start and end must be provided together")
        start_dt = _parse_utc(start)
        end_dt = _parse_utc(end)
    else:
        duration = _RANGE_DURATIONS.get(range_name)
        if duration is None:
            _error(
                "invalid_range",
                "range must be one of 1h, 6h, 12h, 24h, 7d, 30d, or 90d",
            )
        end_dt = (now or _utcnow()).astimezone(timezone.utc)
        start_dt = end_dt - duration

    if start_dt >= end_dt:
        _error("invalid_time_range", "start must be before end")

    selected = resolution
    if selected == "auto":
        hours = (end_dt - start_dt).total_seconds() / 3600
        selected = "raw" if hours <= AUTO_RAW_MAX_HOURS else "1h"

    return HistoryWindow(start=start_dt, end=end_dt, resolution=selected)


def _escape_influx_string(value: str) -> str:
    return value.replace("\\", "\\\\").replace("'", "\\'")


def _parse_influx_points(result: dict | None) -> list[dict]:
    if result is None:
        _error(
            "telemetry_unavailable",
            "Telemetry storage is temporarily unavailable.",
            status_code=503,
        )
    if result.get("error"):
        _error(
            "telemetry_unavailable",
            "Telemetry storage is temporarily unavailable.",
            status_code=503,
        )
    points: list[dict] = []
    for query_result in result.get("results", []):
        if query_result.get("error"):
            _error(
                "telemetry_unavailable",
                "Telemetry storage is temporarily unavailable.",
                status_code=503,
            )
        for series in query_result.get("series", []):
            columns = series.get("columns", [])
            for values in series.get("values", []):
                points.append(dict(zip(columns, values)))
    return points


def _gauge(point: dict, field: str) -> dict | None:
    aggregate = {
        "mean": point.get(f"mean_{field}"),
        "min": point.get(f"min_{field}"),
        "max": point.get(f"max_{field}"),
    }
    return aggregate if any(value is not None for value in aggregate.values()) else None


def _history_query(
    influxdb: InfluxDBClient,
    *,
    measurement: str,
    fields: tuple[str, ...],
    node_id: str,
    window: HistoryWindow,
    generation_filter: str | None = None,
) -> list[dict]:
    selected_fields = ", ".join(f'"{field}"' for field in fields)
    node_literal = _escape_influx_string(node_id)
    query = (
        f"SELECT {selected_fields} "
        f"FROM {influxdb.measurement_ref(measurement)} "
        f"WHERE \"node_id\" = '{node_literal}' "
        + (
            f"AND {generation_filter} "
            if generation_filter else ""
        ) +
        f"AND time >= '{window.start_iso}' AND time < '{window.end_iso}' "
        "ORDER BY time ASC"
    )
    if window.uses_raw:
        query += f" LIMIT {RAW_POINT_LIMIT + 1}"

    try:
        result = influxdb.query(query)
    except Exception:
        result = None
    points = _parse_influx_points(result)
    if window.uses_raw and len(points) > RAW_POINT_LIMIT:
        raise HTTPException(
            422,
            detail={
                "error": "raw_exceeds_limit",
                "message": (
                    f"Raw history exceeds the maximum of {RAW_POINT_LIMIT} points. "
                    "Use resolution=auto or resolution=1h."
                ),
                "max_points": RAW_POINT_LIMIT,
            },
        )
    return points


def query_diagnostics_history(
    influxdb: InfluxDBClient,
    node_id: str,
    window: HistoryWindow,
    generation_filter: str | None = None,
) -> list[dict]:
    if window.uses_raw:
        stored = _history_query(
            influxdb,
            measurement="node_diagnostics",
            fields=_DIAGNOSTICS_RAW_FIELDS,
            node_id=node_id,
            window=window,
            generation_filter=generation_filter,
        )
        return [
            {
                "timestamp": point.get("time"),
                **{field: point.get(field) for field in _DIAGNOSTICS_RAW_FIELDS},
            }
            for point in stored
        ]

    aggregate_fields = tuple(
        f"{aggregate}_{field}"
        for field in _DIAGNOSTICS_GAUGES
        for aggregate in ("mean", "min", "max")
    ) + _DIAGNOSTICS_COUNTERS
    stored = _history_query(
        influxdb,
        measurement="node_diagnostics_1h",
        fields=aggregate_fields,
        node_id=node_id,
        window=window,
        generation_filter=generation_filter,
    )
    return [
        {
            "timestamp": point.get("time"),
            **{field: _gauge(point, field) for field in _DIAGNOSTICS_GAUGES},
            **{field: point.get(field) for field in _DIAGNOSTICS_COUNTERS},
        }
        for point in stored
    ]


def query_battery_history(
    influxdb: InfluxDBClient,
    node_id: str,
    window: HistoryWindow,
    generation_filter: str | None = None,
) -> list[dict]:
    if window.uses_raw:
        stored = _history_query(
            influxdb,
            measurement="node_battery",
            fields=("voltage", "percent", "usb_present"),
            node_id=node_id,
            window=window,
            generation_filter=generation_filter,
        )
        return [
            {
                "timestamp": point.get("time"),
                "battery_voltage": point.get("voltage"),
                "battery_percent": point.get("percent"),
                "usb_present": point.get("usb_present"),
            }
            for point in stored
        ]

    fields = (
        "mean_voltage", "min_voltage", "max_voltage",
        "mean_percent", "min_percent", "max_percent", "usb_present",
    )
    stored = _history_query(
        influxdb,
        measurement="node_battery_1h",
        fields=fields,
        node_id=node_id,
        window=window,
        generation_filter=generation_filter,
    )
    return [
        {
            "timestamp": point.get("time"),
            "battery_voltage": _gauge(point, "voltage"),
            "battery_percent": _gauge(point, "percent"),
            "usb_present": point.get("usb_present"),
        }
        for point in stored
    ]
