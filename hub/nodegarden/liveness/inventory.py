"""Expected-measurement inventory built from applied config and live inputs.

This module is the shared I/O boundary for consumers that need both the
latest stored sensor rows and the complete set of measurements a node is
currently expected to publish. It deliberately delegates measurement-id
derivation and state calculation to the existing canonical helpers.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Mapping

from ..analog.interpretation import (
    READY,
    derive_interpretation_state,
    has_scaling_params,
)
from ..db.influxdb import quote_influxql_string_literal
from ..node_detail.applied_revision import AppliedRevisionIdentity
from ..onboarding.config_validator import derive_measurement_metadata
from .calculation import calculate_liveness
from .service import (
    load_latest_sensor_errors,
    load_liveness_settings,
    load_node_contexts,
)
from ..lifecycle import influx_generation_filter


class TelemetryUnavailableError(RuntimeError):
    """Raised when latest readings are unavailable for assessment.

    ``node_coverage`` and ``expected_counts`` are populated by the batched
    inventory boundary when its SQLite expectations were readable before the
    telemetry query failed.  Fleet uses those facts to degrade only affected
    operational Nodes.
    """

    def __init__(
        self,
        message: str,
        *,
        node_coverage: list[dict] | None = None,
        expected_counts: Mapping[str, int] | None = None,
    ):
        super().__init__(message)
        self.node_coverage = list(node_coverage or [])
        self.expected_counts = dict(expected_counts or {})


def _latest_time(current: str | None, candidate: str | None) -> str | None:
    if current is None:
        return candidate
    if candidate is None:
        return current
    try:
        current_dt = datetime.fromisoformat(current.replace("Z", "+00:00"))
        candidate_dt = datetime.fromisoformat(candidate.replace("Z", "+00:00"))
    except (AttributeError, ValueError):
        return max(current, candidate)
    return candidate if candidate_dt > current_dt else current


def query_latest_sensor_readings(
    influxdb, node_ids: list[str], registrations: dict[str, object] | None = None
) -> list[dict]:
    """Return existing Influx LAST rows for the supplied provisioned nodes."""
    if not node_ids:
        return []

    node_filter = " OR ".join(
        (
            f'("node_id" = {quote_influxql_string_literal(node_id)} AND '
            f'{influx_generation_filter(registrations[node_id])})'
        )
        if registrations and node_id in registrations
        else f'"node_id" = {quote_influxql_string_literal(node_id)}'
        for node_id in node_ids
    )
    # LAST() anchors on "uncalibrated", not "value". Uninterpreted analog
    # points (uncalibrated pH/EC, unscaled soil) deliberately carry NO value
    # field, so LAST("value") would silently skip past them and report a
    # months-old semantic reading — or nothing at all — as "latest".
    # "uncalibrated" is written on every sensor_data point, so it selects the
    # genuinely newest point and the remaining columns come from that same
    # point (value included, null when absent).
    query = (
        f'SELECT LAST("uncalibrated") AS "uncalibrated", '
        f'"value", "unit", "raw", "unscaled", "runtime_mode", "receipt_time" '
        f'FROM {influxdb.measurement_ref("sensor_data")} '
        f'WHERE ({node_filter}) '
        f'GROUP BY "node_id", "measurement_id", "unit"'
    )
    result = influxdb.query(query)
    if result is None:
        raise TelemetryUnavailableError("Telemetry storage is unavailable")

    if not isinstance(result, Mapping):
        raise TelemetryUnavailableError(
            "Telemetry storage returned an invalid query response"
        )
    if result.get("error"):
        raise TelemetryUnavailableError(
            f"Telemetry query failed: {result['error']}"
        )

    # {"results": [{}]} is a valid empty statement. An incomplete reply
    # must never be mistaken for proof that a first reading is overdue.
    statements = result.get("results")
    if not isinstance(statements, list) or not statements:
        raise TelemetryUnavailableError(
            "Telemetry storage returned invalid query results"
        )
    items = []
    for statement in statements:
        if (
            not isinstance(statement, Mapping)
            or statement.get("partial")
            or not isinstance(statement.get("series", []), list)
        ):
            raise TelemetryUnavailableError("Incomplete telemetry query")
        if statement.get("error"):
            raise TelemetryUnavailableError(
                f"Telemetry query failed: {statement['error']}"
            )
        for series in statement.get("series", []):
            if not isinstance(series, Mapping) or series.get("partial"):
                raise TelemetryUnavailableError("Incomplete telemetry series")
            tags = series.get("tags", {})
            columns = series.get("columns", [])
            values = series.get("values")
            if (not isinstance(tags, Mapping)
                    or not all(isinstance(tags.get(k), str) and tags[k]
                               for k in ("node_id", "measurement_id"))
                    or not isinstance(columns, list) or "time" not in columns
                    or not isinstance(values, list) or not values):
                raise TelemetryUnavailableError("Incomplete telemetry series")
            for row in values:
                if not isinstance(row, list) or len(row) != len(columns):
                    raise TelemetryUnavailableError("Incomplete telemetry point")
                point = dict(zip(columns, row))
                items.append({
                    "node_id": tags.get("node_id"),
                    "measurement_id": tags.get("measurement_id"),
                    "unit": tags.get("unit"),
                    "value": point.get("value"),
                    "raw": point.get("raw"),
                    "uncalibrated": bool(point.get("uncalibrated", False)),
                    "unscaled": bool(point.get("unscaled", False)),
                    "runtime_mode": point.get("runtime_mode"),
                    "unconfirmed_time": point.get("receipt_time") is not False,
                    "time": point.get("time"),
                })
    return items


def _expected_outputs(node_id: str, config: Mapping) -> list[dict] | None:
    """An invalid output identity leaves coverage unknown, never partial."""
    devices = config.get("devices", {})
    if not isinstance(devices, Mapping):
        return None
    outputs = []
    seen = set()
    for device_id in sorted(devices):
        device = devices[device_id]
        if not isinstance(device, Mapping) or not isinstance(device.get("type"), str):
            return None
        metadata = derive_measurement_metadata(
            device_id, device["type"], device.get("params")
        )
        if not metadata:
            return None
        scaled = has_scaling_params(device.get("params"))
        for output in metadata:
            if output["measurement_id"] in seen:
                return None
            seen.add(output["measurement_id"])
            outputs.append({
                "node_id": node_id,
                "device_id": device_id,
                "device_type": device["type"],
                "scaling_params_present": scaled,
                **output,
            })
    return outputs


def load_applied_measurement_expectations(
    conn,
    node_ids: list[str],
) -> dict:
    """Load expected measurement IDs from the actually Applied Config.

    This is the SQLite-only boundary shared by the full liveness inventory and
    consumers such as Rule Impact Preview that must not touch telemetry.
    """
    scoped_node_ids = list(dict.fromkeys(node_ids))
    contexts = load_node_contexts(conn, scoped_node_ids)
    expected_measurements: list[dict] = []
    node_coverage: list[dict] = []

    for current_node_id in scoped_node_ids:
        context = contexts.get(current_node_id)
        if context is None:
            node_coverage.append({
                "node_id": current_node_id,
                "applied_revision_status": "unknown",
                "applied_version": None,
                "applied_revision_present": None,
                "applied_config_loaded": False,
            })
            continue

        identity = AppliedRevisionIdentity.from_config_state(
            context.get("config_state")
        )

        if context["applied_config_loaded"]:
            outputs = _expected_outputs(current_node_id, context["applied_config"])
            if outputs is None:
                context["applied_config"] = None
                context["applied_config_loaded"] = False
            else:
                expected_measurements.extend(outputs)

        node_coverage.append({
            "node_id": current_node_id,
            "applied_revision_status": identity.status,
            "applied_version": identity.version,
            "applied_revision_present": identity.revision_present,
            "applied_config_loaded": context["applied_config_loaded"],
        })

    return {
        "contexts": contexts,
        "expected_measurements": expected_measurements,
        "node_coverage": node_coverage,
    }


def load_active_calibration_devices(conn, node_ids: list[str]) -> dict[str, set[str]]:
    """Device ids with an ACTIVE calibration record, per node.

    ``pending_apply`` deliberately does not count: a candidate the node has not
    acknowledged is not yet interpreting anything.
    """
    if not node_ids:
        return {}
    placeholders = ",".join("?" for _ in node_ids)
    rows = conn.execute(
        f"""
        SELECT c.node_id, c.device_id
        FROM calibration_records c
        JOIN calibration_record_lifecycles l
          ON l.calibration_id = c.calibration_id
        JOIN nodes n
          ON n.node_id = c.node_id AND n.removed_at IS NULL
        WHERE c.status = 'active'
          AND l.generation_id = n.registration_generation
          AND c.node_id IN ({placeholders})
        """,
        node_ids,
    ).fetchall()
    by_node: dict[str, set[str]] = {}
    for row in rows:
        by_node.setdefault(row["node_id"], set()).add(row["device_id"])
    return by_node


def build_expected_measurement_inventory(
    conn,
    influxdb,
    calibration_sessions=None,
    *,
    node_ids: list[str] | None = None,
    now: datetime | None = None,
) -> dict:
    """Build the complete applied-config measurement inventory.

    The returned ``items`` include expected measurements that have never had
    a successful Influx point. ``latest_readings`` remains the existing-row
    projection used by GET /api/data/sensors/latest. ``node_coverage`` retains
    every scoped node, including nodes whose Applied Config cannot be loaded.
    """
    if node_ids is None:
        node_ids = [
            row["node_id"]
            for row in conn.execute(
                "SELECT node_id FROM nodes "
                "WHERE provisioning_state = 'provisioned' AND removed_at IS NULL "
                "ORDER BY node_id"
            ).fetchall()
        ]
    else:
        node_ids = list(dict.fromkeys(node_ids))

    registrations = {
        row["node_id"]: row
        for row in conn.execute(
            f"SELECT node_id, registration_generation, generation_required "
            f"FROM nodes WHERE removed_at IS NULL AND node_id IN "
            f"({','.join('?' for _ in node_ids)})",
            node_ids,
        ).fetchall()
    } if node_ids else {}
    node_ids = [node_id for node_id in node_ids if node_id in registrations]

    applied = load_applied_measurement_expectations(conn, node_ids)
    contexts = applied["contexts"]
    for node_id, context in contexts.items():
        generation = context["node_state"]["registration_generation"]
        if generation != registrations[node_id]["registration_generation"]:
            raise TelemetryUnavailableError(
                "Registration changed while loading inventory"
            )
    expected_by_node: dict[str, list[dict]] = {}
    for expected in applied["expected_measurements"]:
        expected_by_node.setdefault(expected["node_id"], []).append(expected)

    try:
        latest_readings = query_latest_sensor_readings(
            influxdb, node_ids, registrations
        )
    except TelemetryUnavailableError as exc:
        expected_counts: dict[str, int] = {}
        for expected in applied["expected_measurements"]:
            node_id = expected["node_id"]
            expected_counts[node_id] = expected_counts.get(node_id, 0) + 1
        raise TelemetryUnavailableError(
            str(exc),
            node_coverage=applied["node_coverage"],
            expected_counts=expected_counts,
        ) from exc
    error_facts_by_node = load_latest_sensor_errors(conn, node_ids)
    errors_by_node = {
        node_id: {
            measurement_id: fact["occurred_at"]
            for measurement_id, fact in by_measurement.items()
        }
        for node_id, by_measurement in error_facts_by_node.items()
    }
    settings = load_liveness_settings(conn)

    reading_times: dict[str, dict[str, str]] = {}
    latest_by_key: dict[tuple[str, str], dict] = {}
    for reading in latest_readings:
        # Timestamp provenance is internal to assessment. Keep the public
        # /sensors/latest projection unchanged, including for legacy points.
        unconfirmed_time = reading.pop("unconfirmed_time")
        current_node_id = reading.get("node_id")
        measurement_id = reading.get("measurement_id")
        if not isinstance(current_node_id, str) or not isinstance(measurement_id, str):
            continue
        by_measurement = reading_times.setdefault(current_node_id, {})
        previous = by_measurement.get(measurement_id)
        by_measurement[measurement_id] = _latest_time(
            previous, reading.get("time")
        )
        if by_measurement[measurement_id] == reading.get("time") or previous is None:
            latest_by_key[(current_node_id, measurement_id)] = (
                dict(reading, unconfirmed_time=True) if unconfirmed_time else reading
            )

    active_calibrations = load_active_calibration_devices(conn, node_ids)

    evaluated_at = now or datetime.now(timezone.utc)
    inventory_items: list[dict] = []
    node_coverage: list[dict] = applied["node_coverage"]
    states_by_node: dict[str, dict[str, str]] = {}
    active_sessions = {}

    for current_node_id in node_ids:
        context = contexts.get(current_node_id)
        if context is None:
            states_by_node[current_node_id] = {}
            continue

        session = (
            calibration_sessions.get(current_node_id)
            if calibration_sessions is not None
            else None
        )
        if session and getattr(session, "generation_id", None) in (
            None, context["node_state"]["registration_generation"]
        ):
            active_sessions[current_node_id] = session
        else:
            session = None
        calculation = calculate_liveness(
            node_state=context["node_state"],
            applied_config=context["applied_config"],
            now=evaluated_at,
            settings=settings,
            latest_measurement_times=reading_times.get(current_node_id, {}),
            latest_error_times=errors_by_node.get(current_node_id, {}),
            calibrating_device_ids=([session.device_id] if session else ()),
        )
        states = calculation["measurement_states"]
        thresholds = calculation["measurement_thresholds_seconds"]
        states_by_node[current_node_id] = states

        calibrated_devices = active_calibrations.get(current_node_id, set())
        for expected in expected_by_node.get(current_node_id, []):
            measurement_id = expected["measurement_id"]
            last_reported_at = reading_times.get(current_node_id, {}).get(
                measurement_id
            )
            latest = latest_by_key.get((current_node_id, measurement_id)) or {}
            interpretation = derive_interpretation_state(
                expected["device_type"],
                scaling_params_present=bool(
                    expected.get("scaling_params_present")
                ),
                has_active_calibration=expected["device_id"] in calibrated_devices,
                reported_uncalibrated=bool(latest.get("uncalibrated", False)),
                reported_unscaled=bool(latest.get("unscaled", False)),
            )
            inventory_items.append({
                **expected,
                "state": states.get(measurement_id, "unknown"),
                "evaluated_at": evaluated_at,
                "has_reported": last_reported_at is not None,
                "last_reported_at": last_reported_at,
                "threshold_seconds": thresholds.get(measurement_id),
                "first_reading": calculation["first_readings"].get(measurement_id),
                "latest": latest or None,
                "interpretation": interpretation,
                "semantically_assessable": interpretation == READY,
                "latest_error": error_facts_by_node.get(
                    current_node_id, {}
                ).get(measurement_id),
            })

    return {
        "items": inventory_items,
        "node_coverage": node_coverage,
        "latest_readings": latest_readings,
        "states_by_node": states_by_node,
        "contexts": contexts,
        "calibration_sessions": active_sessions,
    }
