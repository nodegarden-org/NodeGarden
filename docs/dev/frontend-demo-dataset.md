# Demo data for development

For a read-only tour, choose [Explore NodeGarden](../user-guide/getting-started.md).
It loads built-in examples without importing data into the Hub.

## Hub tests

The [liveness fixture](../../hub/tests/demo_liveness_fixture.py) defines
17 synthetic node profiles. The [tests](../../hub/tests/test_demo_liveness_seed.py)
validate their configurations and check how the Hub determines connectivity.
Pytest supplies a temporary directory for the SQLite database.

Activate the [Hub test environment](local-stack.md#start-with-a-focused-test)
and run the tests from the repository root.

```bash
cd hub
python -m pytest tests/test_demo_liveness_seed.py -q
```

## Safety

Keep fixtures in the temporary test database. The fixture has no command
for populating an installation and creates no firmware, media or time series.

The separate [InfluxDB qualification](../../hub/tests/test_influx_qualification.py)
requires an isolated InfluxDB instance with preloaded measurements for
`demo_air_aux` covering 20–27 July 2026 UTC. The SQLite tests do not
supply those measurements.
