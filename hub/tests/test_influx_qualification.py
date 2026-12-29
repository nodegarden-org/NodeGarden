"""Regression test for qualified downsampled InfluxDB reads.

Run on an isolated Compose network with preloaded downsampled demo_air_aux
measurements for START through END. The SQLite fixture supplies no time series.

    PYTHONPATH=/app python /app/tests/test_influx_qualification.py
"""

import os

from nodegarden.api.data import get_sensor_history
from nodegarden.db.influxdb import InfluxDBClient


DEMO_NODE_ID = "demo_air_aux"
START = "2026-07-20T00:00:00Z"
END = "2026-07-27T00:00:00Z"
EXPECTED_POINT_FIELDS = {
    "time",
    "mean_value",
    "min_value",
    "max_value",
    "sample_count",
    "mean_raw",
}


def main() -> None:
    influxdb = InfluxDBClient(
        os.environ.get("INFLUXDB_URL", "http://influxdb:8086"),
        os.environ.get("INFLUXDB_DB", "nodegarden"),
    )
    result = get_sensor_history(
        node_id=DEMO_NODE_ID,
        start=START,
        end=END,
        measurement_id=None,
        resolution="auto",
        influxdb=influxdb,
    )

    assert result["source"] == "downsampled", result
    assert result["resolution"] == "15m", result
    assert result["series"], "7-day demo query returned no series"

    point_count = 0
    for series in result["series"]:
        assert series["node_id"] == DEMO_NODE_ID, series
        assert series["measurement_id"], series
        assert series["unit"], series
        assert series["points"], series
        for point in series["points"]:
            missing = EXPECTED_POINT_FIELDS - point.keys()
            assert not missing, f"downsampled point missing {sorted(missing)}: {point}"
            point_count += 1

    print(
        f"PASS: {len(result['series'])} downsampled series, "
        f"{point_count} points, fields={sorted(EXPECTED_POINT_FIELDS)}"
    )


if __name__ == "__main__":
    main()
