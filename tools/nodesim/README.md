# NodeGarden node simulator

`nodesim` is a real-time MQTT peer for the NodeGarden hub. It follows the node
contract for discovery, provisioning, config acknowledgements, measurement
payloads and the core command protocol. It never reads the hub database and it
never calls the hub API. Telemetry therefore travels through the same MQTT
router, ingestion pipeline and storage writers as telemetry from hardware.

The tool uses JSON scenarios. JSON needs no parser dependency, maps directly to
the config object sent by the hub and remains easy for tests to generate. Its
only runtime dependency is `paho-mqtt`.

## Install and run

Run the simulator from a NodeGarden source checkout; it imports the hub's
`derive_measurement_ids()` and config validator rather than maintaining copies.

```bash
python3 -m venv .venv-nodesim
. .venv-nodesim/bin/activate
python -m pip install -e tools/nodesim
```

The production broker requires the shared node credential. Keep the password
out of committed scenarios:

```bash
export NODESIM_MQTT_USERNAME=nodegarden_nodes
export NODESIM_MQTT_PASSWORD='the node_shared password from this installation'
nodesim tools/nodesim/scenarios/garden.json --mqtt-host 127.0.0.1
```

`--mqtt-host`, `--mqtt-port` and `--mqtt-username` override scenario values.
The password has deliberately no command-line flag, because command arguments
are visible in process listings. `NODESIM_MQTT_PASSWORD` overrides the scenario
password.

The included scenarios are:

- `smoke.json`: one pre-provisioned wired node and two devices. It is useful
  with an existing hub record or an MQTT subscriber for a quick publishing
  check. A hub correctly ignores its telemetry if that node ID is unknown.
- `garden.json`: four discovery-first nodes, two garden annotations, several
  systems, mixed wired/battery/backup policies, single- and multi-output
  devices.
- `trouble.json`: config rejection, automatic silence and directed pH drift.

`garden` and `system` are scenario annotations shown by `status`; they are not
sent to the hub. The firmware contract makes those hub-owned fields, while the
simulator is intentionally forbidden from using HTTP or shared database state.
Assign discovered nodes to the corresponding gardens and systems in the UI.

Stop the process with `Ctrl-C`.

## Scenario format

One process runs every entry in `nodes`. A representative file is:

```json
{
  "broker": {
    "host": "127.0.0.1",
    "port": 1883,
    "username": "nodegarden_nodes"
  },
  "control": {"host": "127.0.0.1", "port": 8765},
  "tick_seconds": 0.25,
  "seed": 42,
  "nodes": [
    {
      "node_id": "dd1e3f",
      "board_profile": "esp32-devkit-v1",
      "garden": "Greenhouse",
      "system": "NFT North",
      "power_policy": "wired",
      "devices": {
        "water_temp_1": {"type": "ds18b20", "pin": 4},
        "bme280_1": {"type": "bme280", "bus": "i2c"}
      },
      "intervals": {"water_temp_1": 5, "bme280_1": 10},
      "values": {
        "water_temp_1": {"start": 21.4, "min": 15, "max": 30},
        "air_temp_1": {"start": 23.2, "step": 0.08}
      }
    }
  ]
}
```

Per-node fields:

- `node_id`: six lowercase hexadecimal characters, or `"auto"`. Auto IDs are
  generated as the last three bytes of a plausible MAC representation.
- `board_profile`: the intended hub profile. It is metadata; the simulator has
  no database access with which to load a profile. The shared validator uses
  its contract-defined fallback pin checks.
- `power_policy`: `wired`, `battery` or `backup`. Battery/backup configurations
  must include valid `power_io`; their device intervals must satisfy the shared
  validator's 300-second minimum.
- `devices` and `intervals`: the canonical hub config maps. Multi-output IDs are
  derived by the shared hub helper.
- `values`: optional settings by measurement ID: `start`, `min`, `max`, `step`
  and `unit`. `drift_per_read` plus `drift_target` creates directed drift.
- `provisioned`: optional, default `false`. A discovery-first node publishes
  retained hardware info and reads nothing until the hub sends a valid config.
  A pre-provisioned node assumes its ID/config already exists in the hub.
- `hardware`: optional overrides for discovery facts such as `chip_model`,
  `psram_size`, `flash_size`, `camera_module` and `microsd`.
- `reject_config`: optional rejection reason for every incoming config.
- `silence_after`: optional seconds after normal operation starts.
- `garden` and `system`: optional human-readable annotations only.

Values use a bounded slow random walk rather than independent white noise.
Every scheduler pass takes one timestamp. Devices due in that pass share it,
and a BME280/BMP280 is read once before its output channels are published on
separate QoS-1 topics.

## Discovery, config and commands

Discovery is the default. A node publishes retained hardware info, subscribes
to its unprovisioned command topic and remains idle. After a valid initial
config it publishes the applied ack, clears retained hardware info with an
empty retained message, switches command topics and reads every device
immediately.

The core accepts and acknowledges `config`, `find`, `on_demand` and `sleep`.
Because this simulator has no deep-sleep cycle, `on_demand` and `sleep` are
protocol acknowledgements and do not change its timer-driven execution.
`calibrate`, `calibrate_save`, `calibrate_abort`, `ota` and `image_ack` are
rejected with `not_supported_by_simulator`; unknown commands are rejected with
`unknown_command`.

A live config is validated with the shared hub validator. On success, its ack
contains `"restart": true`; the simulator disconnects MQTT, pauses, reconnects,
re-subscribes and immediately reads all devices. Changed intervals and added or
removed devices take effect through that rebuilt runtime path.

## Runtime control

The simulator listens on a loopback JSON-lines TCP socket (default port 8765).
This is dependency-free, usable from scripts and does not pretend to be a hub
HTTP API. The installed `nodesim-control` client sends one request per command:

```bash
nodesim-control status
nodesim-control status dd1e3f
nodesim-control silence dd1e3f
nodesim-control resume dd1e3f
nodesim-control error dd1e3f water_temp_1 --reason read_failed
nodesim-control drift dd1e3f water_temp_1 42
nodesim-control restart dd1e3f
```

Use `--host` and `--port` before the subcommand for a non-default control
address. `silence` stops scheduled measurement publishing but leaves MQTT
connected. `resume` performs an immediate read. `error` publishes a
contract-shaped sensor error without `value`, `unit` or `raw`. `drift` forces
the next value. `restart` uses the same complete restart path as live config.

Raw clients can send the equivalent newline-terminated JSON:

```json
{"action":"silence","node_id":"dd1e3f"}
```

## Worked lifecycle

Start `garden.json`, then open the onboarding UI. Select `a10b11`, assign it to
the Greenhouse/NFT North location, and push the two-device wired config shown in
the scenario. The simulator acknowledges it and begins publishing
`water_temp_1`, `air_temp_1`, `humidity_1` and `pressure_1`.

Now run:

```bash
nodesim-control silence a10b11
nodesim-control status a10b11
```

The hub eventually derives `online → stale → offline`. Then run:

```bash
nodesim-control resume a10b11
```

The immediate measurement is proof of life; the hub returns the node to
`online` and clears `offline_since`.

## Tests

Unit and protocol tests:

```bash
cd tools/nodesim
PYTHONPATH=. pytest -q
```

The live lifecycle test is opt-in. It requires the complete current stack with
MQTT exposed, InfluxDB healthy and the API reachable. It temporarily sets the
public liveness settings to their smallest valid values, restores them in a
`finally` block, and deletes its node and garden. Do not run it concurrently
with a production hub.

For the repository's local Compose stack, the active shared password can be
loaded without writing it to disk:

```bash
export NODESIM_MQTT_PASSWORD="$(docker compose exec -T fastapi python -c \
  'import sqlite3; c=sqlite3.connect("/data/sqlite/nodegarden.db"); print(c.execute("SELECT secret_blob FROM hub_secrets WHERE secret_key=? AND status=? ORDER BY created_at DESC LIMIT 1", ("mqtt:node_shared:password", "active")).fetchone()[0])')"
export NODESIM_E2E=1
export NODESIM_API_URL=http://127.0.0.1:8080
cd tools/nodesim
PYTHONPATH=. pytest -q tests/test_e2e_live.py -s
```

The test asserts on hub API state: discovery, `in_sync`, an `ok` latest
reading, one persisted connectivity event for each silent transition, and
online recovery with `offline_since` cleared. It exercises MQTT, ingestion,
SQLite, InfluxDB and the API rather than inspecting simulator state.

## Deliberate limitations

This core does **not** simulate camera operation, calibration, deep sleep/RTC
buffering, battery wake cycles, OTA or Safe Mode. It performs no historical
backfill. `power_policy: "battery"` only changes the reported field and lets the
hub exercise its 2× liveness mode factor; publishing still runs on an ordinary
process timer.

Most importantly, the simulator implements the written contract. The ESP32
firmware is early alpha and does not yet implement all of that contract. A hub
that passes against this simulator can still fail against a physical node.
This tool reduces hardware testing; it does not replace it.
