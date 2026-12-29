"""
InfluxDB bootstrap.

Creates the nodegarden database, retention policies, and continuous
queries. All operations are idempotent — safe to run on every boot.
Includes a retry loop because the InfluxDB query engine may need
a few seconds after the health check passes.
"""

import json
import logging
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from ..db.influxdb import (
    DOWNSAMPLED_RETENTION_POLICY,
    MEASUREMENT_RETENTION_POLICIES,
    RAW_RETENTION_POLICY,
)

log = logging.getLogger(__name__)

MAX_RETRIES = 10
RETRY_DELAY = 3  # seconds


def _influx_query(url: str, query: str) -> dict:
    """Execute an InfluxDB query via the HTTP API.

    Uses urllib (stdlib) — no external dependencies required.
    """
    req = Request(
        f"{url}/query",
        data=f"q={query}".encode("utf-8"),
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )

    with urlopen(req, timeout=10) as resp:
        body = json.loads(resp.read().decode("utf-8"))

    # InfluxDB returns 200 even for some errors — check the body
    if "results" in body:
        for result in body["results"]:
            if "error" in result:
                # "already exists" errors are expected (idempotent)
                if "already exists" in result["error"]:
                    return body
                raise RuntimeError(
                    f"InfluxDB query error: {result['error']}"
                )
    return body


def _influx_query_with_retry(url: str, query: str) -> dict:
    """Execute a query with retry loop for startup readiness."""
    last_error = None
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            return _influx_query(url, query)
        except (HTTPError, URLError, ConnectionError, OSError) as e:
            last_error = e
            log.warning(
                "InfluxDB not ready (attempt %d/%d): %s",
                attempt, MAX_RETRIES, e,
            )
            if attempt < MAX_RETRIES:
                time.sleep(RETRY_DELAY)

    raise RuntimeError(
        f"InfluxDB not reachable after {MAX_RETRIES} attempts: "
        f"{last_error}"
    )


def _continuous_query_definitions(response: dict, db_name: str) -> dict[str, str]:
    """Extract installed CQ names and definitions from SHOW output."""
    definitions: dict[str, str] = {}
    for result in response.get("results", []):
        for series in result.get("series", []):
            if series.get("name") != db_name:
                continue
            columns = series.get("columns", [])
            try:
                name_index = columns.index("name")
                query_index = columns.index("query")
            except ValueError:
                continue
            for values in series.get("values", []):
                if len(values) > max(name_index, query_index):
                    definitions[values[name_index]] = values[query_index]
    return definitions


def bootstrap_influxdb(influxdb_url: str, db_name: str) -> None:
    """Create database, retention policies, and continuous queries.

    All operations use CREATE ... IF NOT EXISTS or equivalent
    idempotent semantics. Safe to run on every stack start.
    """
    log.info("Bootstrapping InfluxDB at %s (database: %s)", influxdb_url, db_name)

    # ── Step 1: Create database ────────────────────────────────
    _influx_query_with_retry(
        influxdb_url,
        f"CREATE DATABASE \"{db_name}\"",
    )
    log.info("Database '%s' ready", db_name)

    # ── Step 2: Retention policies ─────────────────────────────
    #
    # rp_raw: 90 days, default. User-configurable via hub UI.
    # rp_downsampled: 365 days. Holds CQ aggregates.
    #
    # CREATE RETENTION POLICY ... IF NOT EXISTS is not supported
    # in InfluxDB 1.8. We use CREATE and handle "already exists".

    for rp_query in [
        (
            f'CREATE RETENTION POLICY "{RAW_RETENTION_POLICY}" ON "{db_name}" '
            f"DURATION 90d REPLICATION 1 DEFAULT"
        ),
        (
            f'CREATE RETENTION POLICY "{DOWNSAMPLED_RETENTION_POLICY}" ON "{db_name}" '
            f"DURATION 365d REPLICATION 1"
        ),
    ]:
        _influx_query(influxdb_url, rp_query)

    log.info("Retention policies ready (rp_raw=90d, rp_downsampled=365d)")

    # ── Step 3: Continuous queries ─────────────────────────────
    #
    # CQ definitions from influxdb_measurement_design.md.
    # CREATE CONTINUOUS QUERY fails if it already exists — we
    # catch and log the "already exists" error as expected.

    sensor_raw_rp = MEASUREMENT_RETENTION_POLICIES["sensor_data"]
    sensor_15m_rp = MEASUREMENT_RETENTION_POLICIES["sensor_data_15m"]
    diagnostics_raw_rp = MEASUREMENT_RETENTION_POLICIES["node_diagnostics"]
    diagnostics_1h_rp = MEASUREMENT_RETENTION_POLICIES["node_diagnostics_1h"]
    battery_raw_rp = MEASUREMENT_RETENTION_POLICIES["node_battery"]
    battery_1h_rp = MEASUREMENT_RETENTION_POLICIES["node_battery_1h"]

    # A1/A4 definitions grouped every point only by node_id. Once A5 starts
    # tagging points, those definitions would manufacture untagged G2
    # aggregates and blur historical attribution. Replace definitions only;
    # already-written aggregate evidence is deliberately retained as legacy.
    installed_cqs = _continuous_query_definitions(
        _influx_query(influxdb_url, "SHOW CONTINUOUS QUERIES"), db_name
    )
    for obsolete_name in (
        "cq_sensor_15m", "cq_diagnostics_1h_a4", "cq_battery_1h_a4"
    ):
        definition = installed_cqs.get(obsolete_name, "")
        if definition and "registration_generation" not in definition:
            _influx_query(
                influxdb_url,
                f'DROP CONTINUOUS QUERY "{obsolete_name}" ON "{db_name}"',
            )

    continuous_queries = [
        # Recreate the original names for genuinely untagged legacy history.
        (
            "cq_sensor_15m",
            f"""
            CREATE CONTINUOUS QUERY "cq_sensor_15m" ON "{db_name}"
            BEGIN
                SELECT
                    mean("value") AS "mean_value",
                    min("value")  AS "min_value",
                    max("value")  AS "max_value",
                    count("value") AS "sample_count",
                    mean("raw")   AS "mean_raw"
                INTO "{db_name}"."{sensor_15m_rp}"."sensor_data_15m"
                FROM "{db_name}"."{sensor_raw_rp}"."sensor_data"
                WHERE "registration_generation" = ''
                GROUP BY time(15m), "node_id", "measurement_id", "unit",
                         "power_policy"
            END
            """,
        ),
        (
            "cq_diagnostics_1h_a4",
            f"""
            CREATE CONTINUOUS QUERY "cq_diagnostics_1h_a4" ON "{db_name}"
            BEGIN
                SELECT
                    mean("rssi") AS "mean_rssi", min("rssi") AS "min_rssi",
                    max("rssi") AS "max_rssi",
                    mean("heap_free") AS "mean_heap_free",
                    min("heap_free") AS "min_heap_free",
                    max("heap_free") AS "max_heap_free",
                    mean("heap_min") AS "mean_heap_min",
                    min("heap_min") AS "min_heap_min",
                    max("heap_min") AS "max_heap_min",
                    last("i2c_resets") AS "i2c_resets",
                    last("wifi_reconnects") AS "wifi_reconnects",
                    last("mqtt_reconnects") AS "mqtt_reconnects",
                    last("watchdog_resets") AS "watchdog_resets"
                INTO "{db_name}"."{diagnostics_1h_rp}"."node_diagnostics_1h"
                FROM "{db_name}"."{diagnostics_raw_rp}"."node_diagnostics"
                WHERE "registration_generation" = ''
                GROUP BY time(1h), "node_id"
            END
            """,
        ),
        (
            "cq_battery_1h_a4",
            f"""
            CREATE CONTINUOUS QUERY "cq_battery_1h_a4" ON "{db_name}"
            BEGIN
                SELECT
                    mean("voltage") AS "mean_voltage",
                    min("voltage") AS "min_voltage",
                    max("voltage") AS "max_voltage",
                    mean("percent") AS "mean_percent",
                    min("percent") AS "min_percent",
                    max("percent") AS "max_percent",
                    last("usb_present") AS "usb_present"
                INTO "{db_name}"."{battery_1h_rp}"."node_battery_1h"
                FROM "{db_name}"."{battery_raw_rp}"."node_battery"
                WHERE "registration_generation" = ''
                GROUP BY time(1h), "node_id"
            END
            """,
        ),
        # CQ 1 — Sensor data: 15-minute aggregates
        (
            "cq_sensor_15m_a5",
            f"""
            CREATE CONTINUOUS QUERY "cq_sensor_15m_a5" ON "{db_name}"
            BEGIN
                SELECT
                    mean("value") AS "mean_value",
                    min("value")  AS "min_value",
                    max("value")  AS "max_value",
                    count("value") AS "sample_count",
                    mean("raw")   AS "mean_raw"
                INTO "{db_name}"."{sensor_15m_rp}"."sensor_data_15m"
                FROM "{db_name}"."{sensor_raw_rp}"."sensor_data"
                WHERE "registration_generation" != ''
                GROUP BY time(15m), "node_id", "measurement_id", "unit",
                         "power_policy", "registration_generation"
            END
            """,
        ),
        # CQ 2 — Diagnostics: A4 1-hour aggregates.  The versioned CQ name is
        # intentional: upgrades keep already-written legacy buckets and begin
        # writing the richer gauge fields without pretending to backfill them.
        (
            "cq_diagnostics_1h_a5",
            f"""
            CREATE CONTINUOUS QUERY "cq_diagnostics_1h_a5" ON "{db_name}"
            BEGIN
                SELECT
                    mean("rssi")             AS "mean_rssi",
                    min("rssi")              AS "min_rssi",
                    max("rssi")              AS "max_rssi",
                    mean("heap_free")        AS "mean_heap_free",
                    min("heap_free")         AS "min_heap_free",
                    max("heap_free")         AS "max_heap_free",
                    mean("heap_min")         AS "mean_heap_min",
                    min("heap_min")          AS "min_heap_min",
                    max("heap_min")          AS "max_heap_min",
                    last("i2c_resets")       AS "i2c_resets",
                    last("wifi_reconnects")  AS "wifi_reconnects",
                    last("mqtt_reconnects")  AS "mqtt_reconnects",
                    last("watchdog_resets")   AS "watchdog_resets"
                INTO "{db_name}"."{diagnostics_1h_rp}"."node_diagnostics_1h"
                FROM "{db_name}"."{diagnostics_raw_rp}"."node_diagnostics"
                WHERE "registration_generation" != ''
                GROUP BY time(1h), "node_id", "registration_generation"
            END
            """,
        ),
        # CQ 3 — Battery: A4 1-hour aggregates (same forward-only rule).
        (
            "cq_battery_1h_a5",
            f"""
            CREATE CONTINUOUS QUERY "cq_battery_1h_a5" ON "{db_name}"
            BEGIN
                SELECT
                    mean("voltage")       AS "mean_voltage",
                    min("voltage")        AS "min_voltage",
                    max("voltage")        AS "max_voltage",
                    mean("percent")       AS "mean_percent",
                    min("percent")        AS "min_percent",
                    max("percent")        AS "max_percent",
                    last("usb_present")   AS "usb_present"
                INTO "{db_name}"."{battery_1h_rp}"."node_battery_1h"
                FROM "{db_name}"."{battery_raw_rp}"."node_battery"
                WHERE "registration_generation" != ''
                GROUP BY time(1h), "node_id", "registration_generation"
            END
            """,
        ),
    ]

    for cq_name, cq_query in continuous_queries:
        _influx_query(influxdb_url, cq_query)
        log.info("Continuous query '%s' ready", cq_name)

    log.info("InfluxDB bootstrap complete")
