"""
InfluxDB HTTP client.

Stateless per-request design (from HUB_FAILURE_HANDLING.md):
no persistent connection, no reconnect logic. Each write/read
is an independent HTTP request. Failures are logged and surfaced
to the caller — no retry queue for writes in Phase 1.
"""

import json
import logging
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

log = logging.getLogger(__name__)


RAW_RETENTION_POLICY = "rp_raw"
DOWNSAMPLED_RETENTION_POLICY = "rp_downsampled"

# Single source of truth for where every NodeGarden measurement lives.
# The bootstrap imports these policy constants when it creates the schema.
MEASUREMENT_RETENTION_POLICIES = {
    "sensor_data": RAW_RETENTION_POLICY,
    "node_diagnostics": RAW_RETENTION_POLICY,
    "node_battery": RAW_RETENTION_POLICY,
    "calibration_stream": RAW_RETENTION_POLICY,
    "sensor_data_15m": DOWNSAMPLED_RETENTION_POLICY,
    "node_diagnostics_1h": DOWNSAMPLED_RETENTION_POLICY,
    "node_battery_1h": DOWNSAMPLED_RETENTION_POLICY,
}


def quote_influxql_string_literal(value: object) -> str:
    """Return one safely quoted InfluxQL string literal.

    InfluxQL identifiers use different quoting rules and must not pass through
    this helper.  Runtime values embedded in predicates must always use it.
    """
    escaped = str(value).replace("\\", "\\\\").replace("'", "\\'")
    return f"'{escaped}'"


class InfluxDBClient:
    """Minimal InfluxDB 1.8 HTTP client.

    Uses stdlib urllib — no external HTTP library required.
    Thread-safe: each call is an independent HTTP request.
    """

    def __init__(self, url: str, database: str):
        self._url = url.rstrip("/")
        self._database = database
        write_params = urlencode({
            "db": self._database,
            "rp": RAW_RETENTION_POLICY,
        })
        self._write_url = f"{self._url}/write?{write_params}"

    def measurement_ref(self, measurement: str) -> str:
        """Return a fully-qualified InfluxQL measurement reference."""
        try:
            retention_policy = MEASUREMENT_RETENTION_POLICIES[measurement]
        except KeyError as exc:
            raise ValueError(f"Unknown InfluxDB measurement: {measurement}") from exc

        identifiers = (self._database, retention_policy, measurement)
        quoted = []
        for value in identifiers:
            escaped = value.replace('"', '\\"')
            quoted.append(f'"{escaped}"')
        return ".".join(quoted)

    def write_points(self, line_protocol: str) -> bool:
        """Write data points in InfluxDB line protocol format.

        Returns True on success, False on failure. Never raises —
        write failures are logged and dropped (Phase 1 decision).

        Example line_protocol:
            sensor_data,node_id=dd1e3f,measurement_id=ph_1 value=6.8 1713370200000000000
        """
        try:
            req = Request(
                self._write_url,
                data=line_protocol.encode("utf-8"),
                method="POST",
            )
            with urlopen(req, timeout=5) as resp:
                if resp.status == 204:
                    return True
                body = resp.read().decode("utf-8", errors="replace")
                log.warning(
                    "InfluxDB write returned %d: %s",
                    resp.status, body[:200],
                )
                return False
        except (HTTPError, URLError, OSError) as e:
            log.warning("InfluxDB write failed: %s", e)
            return False

    def query(self, influxql: str) -> dict | None:
        """Execute an InfluxQL query.

        Returns the parsed JSON response or None on failure.
        Raises nothing — callers handle None as "unavailable".
        """
        try:
            params = urlencode({"db": self._database, "q": influxql})
            req = Request(
                f"{self._url}/query?{params}",
                method="GET",
            )
            with urlopen(req, timeout=10) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except (HTTPError, URLError, OSError, json.JSONDecodeError) as e:
            log.warning("InfluxDB query failed: %s", e)
            return None

    def check_health(self) -> bool:
        """Ping InfluxDB. Returns True if reachable."""
        try:
            req = Request(f"{self._url}/ping", method="GET")
            with urlopen(req, timeout=3) as resp:
                return resp.status == 204
        except (HTTPError, URLError, OSError):
            return False
