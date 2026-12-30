### InfluxDB 1.8 Measurement Design

InfluxDB holds time series. SQLite stores runtime state, events and
metadata. An alert can retain a numeric reading independently of the
corresponding point in InfluxDB.

```
InfluxDB:  sensor readings (value, raw)
           diagnostics trends (heap, resets, rssi)
           battery tracking (voltage, percent, usb_present)
           calibration stream (raw ADC during calibration)

SQLite:    error events (sensor read failures, no numeric value)
           camera notifications (event + metadata)
           runtime state (ip, fw_version, power_policy, runtime_mode,
                          last_seen, connectivity status)
```

Note: A single payload may write to multiple destinations. A normal
measurement writes to `sensor_data`, `node_diagnostics`, possibly
`node_battery`, and updates SQLite `node_runtime_state` — all in one
ingestion pass. See the Ingestion Flow Summary at the end of this
document for the full routing logic.


#### Database & Retention Policies

```
Database: nodegarden

Retention Policies:
  rp_raw          — Duration: 90d   — Default: true  — Replication: 1
  rp_downsampled  — Duration: 365d  — Default: false — Replication: 1
```

[Bootstrap](../hub/nodegarden/init/influxdb_bootstrap.py) creates these
policies for raw samples and continuous-query aggregates. Existing policies
can differ. The Hub does not reconcile them at runtime. The two sensor
retention keys in SQLite are readable, but PATCH returns 405. The separate
[media settings](api_endpoints.md#settings) govern snapshots and timelapses.


#### Measurements

##### sensor_data

The core time series. Every sensor reading from every node lands here.

```
Measurement: sensor_data
Retention:   rp_raw

Tags (indexed, string):
  node_id          — "dd1e3f"
  registration_generation — server-issued active lifecycle identity
  measurement_id   — "ph_1", "ec_1", "air_temp_1", "humidity_1", etc.
  unit             — optional when no unit can be reported
  power_policy     — "wired", "battery", "backup"

Fields (not indexed):
  value            — float   — present only for an interpreted reading
  raw              — integer — ADC raw (0-4095), ADC-based devices only
  uncalibrated     — boolean — true for an uncalibrated probe
  unscaled         — boolean — true for an analog device awaiting scaling
  receipt_time     — boolean — true when the Hub used arrival time
  runtime_mode     — string  — "continuous", "sleep_cycle", "on_demand",
                                "conservation", "safe_mode"
```

**Ingestion rules:**

- New points in `sensor_data`, `node_diagnostics`, `node_battery` and
  `calibration_stream` carry `registration_generation`. A5 continuous queries
  preserve it on 15-minute/1-hour aggregates.

- An ordinary measurement can contain `raw` without `value`. The
  [writer](../hub/nodegarden/ingestion/influx_writer.py) omits absent
  values and emits both interpretation flags. An unscaled device can
  lack a unit. Raw counts must never stand in for pH or another physical
  quantity. Errors go to SQLite `node_events`.
- A raw-only sample can update freshness without contributing a numeric
  value to a threshold check or a `mean(value)` aggregate.
- `runtime_mode` is stored as a field (not a tag) because it changes
  during operation (e.g. backup node loses USB → conservation mode).
  Storing it as a tag would create new series on every mode transition.
  As a field, it provides context on each data point without
  cardinality cost.
- `power_policy` is stored as a tag because it changes only on config
  push (effectively never). Three possible values, no cardinality
  impact. Enables `GROUP BY power_policy` for cross-node analysis.
- The [processor](../hub/nodegarden/ingestion/processor.py) uses the
  absolute sample timestamp when it is no later than arrival at the Hub.
  Sensor readings with a missing, relative or future timestamp use Hub
  receipt time and set `receipt_time` to true. They can show a breach,
  but cannot establish recovery. A fast device clock may keep an alert
  open until a normal reading with a valid timestamp arrives. This policy
  applies to incoming sensor readings. Existing points are unchanged.
  Buffered samples can arrive after newer readings. The Hub keeps
  [cooldown evidence](sqlite_files.md#cooldown-evidence) independently.
  See the [critical alert restriction](frontend/LIVING_ASSESSMENT.md).

**Tag cardinality estimate:** `node_id` (5–20 typical) × `measurement_id`
(3–6 per node) × `unit` (1:1 with measurement_id) × `power_policy`
(1 per node, effectively). Total series count for a 10-node garden:
~50. Well within InfluxDB's comfort zone.

#### Lifecycle generation and legacy compatibility

Removal does not delete Influx series. Current evidence uses the active
generation, with untagged points allowed for a compatible legacy registration.
[History](../hub/nodegarden/lifecycle.py) can follow prior generations
across a reinstall of the same logical node. Reassociation starts a new
lineage, even with the same node ID. Prior samples remain subject to
retention and cannot establish current liveness.

Generation-aware A5 continuous queries run
alongside legacy-only aggregates. On upgrade the three A1/A4 continuous-query
definitions are replaced in place (aggregate data is not deleted): legacy CQs
accept only missing-generation points, while A5 CQs accept only tagged points.
This prevents tagged G2 data from manufacturing untagged legacy aggregates.


##### node_diagnostics

Node health trends. Piggybacked on every payload that carries a
`diagnostics` object — normal measurements, error payloads, and bare
status messages. Only calibration stream payloads lack `diagnostics`
and therefore don't produce writes here.

```
Measurement: node_diagnostics
Retention:   rp_raw

Tags (indexed, string):
  node_id          — "dd1e3f"
  registration_generation — server-issued active lifecycle identity

Fields (not indexed):
  rssi               — integer — WiFi signal strength (dBm)
  heap_free          — integer — bytes
  heap_min           — integer — bytes (all-time low since boot)
  i2c_resets         — integer — cumulative since boot
  wifi_reconnects    — integer — cumulative since boot
  mqtt_reconnects    — integer — cumulative since boot
  watchdog_resets    — integer — cumulative since boot
```

**Ingestion rules:**

- Written whenever the `diagnostics` object is present in the payload.
  This includes normal measurement payloads, error payloads, and bare
  status messages — the node is alive in all three cases, and
  diagnostics trends are valid context. Calibration stream payloads
  do not include `diagnostics` and are the only exception.
- Bare status payloads from zero-device nodes include a reduced
  `diagnostics` object without `i2c_resets` (no I2C bus in use).
  InfluxDB handles this natively: absent fields are simply not stored
  for that point. Queries must tolerate missing `i2c_resets` on bare
  status points.
- No application-level deduplication — if a node publishes 5
  measurements in one cycle (same `ts`), all 5 writes hit InfluxDB.
  InfluxDB's native behavior handles this: same timestamp + same tags
  = overwrite. Last write wins, and since all diagnostics fields are
  identical within a cycle, the result is correct.
- `rssi` lives here (not in `sensor_data`) because it is node
  infrastructure, not a sensor reading. It has no `unit`, no
  `measurement_id`, and belongs conceptually with diagnostics.


##### node_battery

Battery state tracking for battery-policy and backup-policy nodes.

```
Measurement: node_battery
Retention:   rp_raw

Tags (indexed, string):
  node_id          — "dd1e3f"
  registration_generation — server-issued active lifecycle identity

Fields (not indexed):
  voltage          — float   — raw ADC reading from voltage divider
  percent          — integer — calculated from hub-pushed battery curve
  usb_present      — boolean — USB power currently detected
```

**Ingestion rules:**

- Written when `battery` object OR `usb_present` field is present in
  the payload. These appear independently — a node may have
  `battery_adc_pin` configured without `usb_detect_pin` (battery-only
  node), or vice versa (backup-policy node with USB detect but no
  battery ADC).
- Field population depends on what's in the payload:
  - `battery` present → write `voltage` + `percent`
  - `usb_present` present → write `usb_present`
  - Both present → write all three fields in one point
- Same dedup approach as diagnostics: write on every payload, let
  InfluxDB overwrite identical timestamps.

**Use cases:** Battery drain curves over days, USB power loss events
(sudden `usb_present` drop from true → false), conservation mode
trigger analysis, battery replacement planning.


##### calibration_stream

Temporary high-frequency data during calibration sessions (~1
reading/second).

```
Measurement: calibration_stream
Retention:   rp_raw

Tags (indexed, string):
  node_id          — "dd1e3f"
  registration_generation — server-issued active lifecycle identity
  measurement_id   — "ph_1" or "ec_1"

Fields (not indexed):
  raw              — integer — ADC raw (0-4095)
```

**Ingestion rules:**

- Only payloads with `"calibrating": true`. These have no `value` or
  `unit`, only `raw`. They go exclusively here, never into
  `sensor_data`.
- A typical calibration session produces ~600 points (10 minutes at
  1/second). Storage impact is negligible.

**Why a separate measurement:** Completely different query pattern
(short bursts, live monitoring in the calibration UI) and prevents
calibration noise from polluting `sensor_data` graphs. Keeping
historical calibration stream data enables post-hoc review — if a
calibration produces questionable results, the raw stability data
can be inspected after the fact.


#### Continuous Queries (Downsampling)

Continuous queries run automatically on the configured interval and
write aggregated data into `rp_downsampled`. They survive InfluxDB
restarts.

##### CQ 1 — Sensor data: 15-minute aggregates

```sql
CREATE CONTINUOUS QUERY cq_sensor_15m ON nodegarden
BEGIN
  SELECT
    mean(value)  AS mean_value,
    min(value)   AS min_value,
    max(value)   AS max_value,
    count(value) AS sample_count,
    mean(raw)    AS mean_raw
  INTO nodegarden.rp_downsampled.sensor_data_15m
  FROM nodegarden.rp_raw.sensor_data
  GROUP BY time(15m), node_id, measurement_id, unit, power_policy
END
```

- `mean/min/max` — see drift (mean), catch spikes (min/max).
- `count` — data quality check: expected samples per window vs actual.
- `mean_raw` — enables retroactive recalibration from aggregated data.
- `runtime_mode` (field) is not carried into the aggregate. For
  runtime context, query `rp_raw`.

##### CQ 2 — Diagnostics: 1-hour aggregates

```sql
CREATE CONTINUOUS QUERY cq_diagnostics_1h_a4 ON nodegarden
BEGIN
  SELECT
    mean(rssi)              AS mean_rssi,
    min(rssi)               AS min_rssi,
    max(rssi)               AS max_rssi,
    mean(heap_free)         AS mean_heap_free,
    min(heap_free)          AS min_heap_free,
    max(heap_free)          AS max_heap_free,
    mean(heap_min)          AS mean_heap_min,
    min(heap_min)           AS min_heap_min,
    max(heap_min)           AS max_heap_min,
    last(i2c_resets)        AS i2c_resets,
    last(wifi_reconnects)   AS wifi_reconnects,
    last(mqtt_reconnects)   AS mqtt_reconnects,
    last(watchdog_resets)   AS watchdog_resets
  INTO nodegarden.rp_downsampled.node_diagnostics_1h
  FROM nodegarden.rp_raw.node_diagnostics
  GROUP BY time(1h), node_id
END
```

- Cumulative counters (resets, reconnects): `last()` gives the current
  count at the end of the window.
- Diagnostics gauges retain `mean/min/max` for each hour. Cumulative counters
  remain `last()` and are never averaged or converted to deltas.

##### CQ 3 — Battery: 1-hour aggregates

```sql
CREATE CONTINUOUS QUERY cq_battery_1h_a4 ON nodegarden
BEGIN
  SELECT
    mean(voltage)        AS mean_voltage,
    min(voltage)         AS min_voltage,
    max(voltage)         AS max_voltage,
    mean(percent)        AS mean_percent,
    min(percent)         AS min_percent,
    max(percent)         AS max_percent,
    last(usb_present)    AS usb_present
  INTO nodegarden.rp_downsampled.node_battery_1h
  FROM nodegarden.rp_raw.node_battery
  GROUP BY time(1h), node_id
END
```

- Voltage and percent both retain `mean/min/max`.
- `last(usb_present)` — USB state at end of window.

##### A4 upgrade boundary

The A4 CQs use versioned names and continue writing the established
`node_diagnostics_1h` and `node_battery_1h` measurements. On an upgraded Hub,
the legacy CQs may remain installed; their legacy fields are harmless and the
A4 query layer reads only the canonical A4 fields. No backfill is attempted.
Buckets written before A4 therefore expose missing new gauge aggregates as
null (or remain absent), rather than reconstructing values that were never
stored. Fresh and repeated bootstrap are idempotent because InfluxDB's
`already exists` response is accepted.

Raw data is retained for 90 days and 1h data for 365 days by the current
bootstrap. Requests may span either retention boundary; the API returns the
available subset and preserves gaps without `fill(previous)` or `fill(0)`.

**No CQ for `calibration_stream`** — short-lived debugging data,
downsampling serves no purpose.


#### Storage Estimates

Assumptions: 1 node, 5 measurements (ph, ec, water_temp, air_temp,
humidity), 30-second reading interval.

```
Measurement          Points/day    ~Bytes/point    ~MB/day
─────────────────────────────────────────────────────────────
sensor_data          14,400             80           1.1
node_diagnostics      2,880            100           0.3
node_battery          2,880             60           0.2
─────────────────────────────────────────────────────────────
Total per node                                      1.6
```

Over the 90-day default retention: ~144 MB per node in `rp_raw`.
Downsampled data is negligible (~2 MB per node per year).

**Typical garden (3–5 nodes):** 430–720 MB in `rp_raw`. A Raspberry
Pi 4 with a 32 GB SD card handles this comfortably. The hub setup
documentation should recommend 64 GB+ for gardens with cameras
(image storage is the real disk consumer, not InfluxDB).

```
Nodes    Sensor data/90d    With cameras (images)    Recommended SD
─────────────────────────────────────────────────────────────────────
1–3        150–430 MB         1.5–4.5 GB              32 GB
4–8        430–1.2 GB         4.5–12 GB               64 GB
8–15       1.2–2.2 GB         12–24 GB               128 GB
```


#### Ingestion Flow Summary

The [processor](../hub/nodegarden/ingestion/processor.py) classifies
accepted sensor traffic as follows. The diagram groups destinations by
purpose. Runtime facts are updated before the time-series write. A failed
write can leave a gap even when a WebSocket event or a SQLite alert exists.
See [write failures](HUB_FAILURE_HANDLING.md#measurement-write-failures).

**Step 1 — Classify payload (mutually exclusive):**

```
Has "error" field?        → ERROR payload
Has "calibrating": true?  → CALIBRATION STREAM
Has "value" or "raw"?     → MEASUREMENT payload
None of the above?        → BARE STATUS (zero-device node)
```

**Step 2 — Route to primary destination:**

```
ERROR              → SQLite node_events
CALIBRATION        → InfluxDB calibration_stream
MEASUREMENT        → InfluxDB sensor_data
BARE STATUS        → (no primary InfluxDB write)
```

**Step 3 — Write secondary data (applies to ERROR, MEASUREMENT, and
BARE STATUS — not CALIBRATION):**

```
If "diagnostics" object in payload    → InfluxDB node_diagnostics
If "battery" or "usb_present" present → InfluxDB node_battery
```

**Runtime state (independent of the primary write)**

```
SQLite node_runtime_state update
  (last_seen, ip, fw_version, runtime_mode, power_policy, rssi)
```

Use the runtime timestamps for device contact. Check the individual
channel's sample time separately.

**Visual:**

```
MQTT payload arrives at hub
       │
       ▼
┌───────────────────────────────────────────┐
│  Classify (mutually exclusive):           │
│                                           │
│  error? ──YES─→ ERROR                     │
│  calibrating? ──YES─→ CALIBRATION         │
│  value or raw? → MEASUREMENT              │
│  else ──→ BARE STATUS                     │
└──────────────────┬────────────────────────┘
                   │
       ┌───────────┼────────────┬──────────────┐
       │           │            │              │
       ▼           ▼            ▼              ▼
    ERROR     CALIBRATION   MEASUREMENT   BARE STATUS
       │           │            │              │
       ▼           ▼            ▼              │
    SQLite    InfluxDB      InfluxDB           │
    node_     calibra-      sensor_data        │
    events    tion_                            │
              stream                           │
       │           │            │              │
       │        (skip step 3)   │              │
       │           │            │              │
       ├───────────┼────────────┼──────────────┤
       │                        │              │
       ▼                        ▼              ▼
    Secondary writes (only for ERROR, MEASUREMENT, BARE STATUS):
       │
       ├─ If "diagnostics" in payload → InfluxDB node_diagnostics
       │
       └─ If "battery" or "usb_present" → InfluxDB node_battery
       │
       ▼
    Always:
    SQLite node_runtime_state update
    (last_seen, ip, fw_version, runtime_mode, power_policy, rssi,
    battery_voltage, battery_percent, usb_present,
    diag_i2c_resets, diag_heap_free, diag_heap_min,
    diag_wifi_reconnects, diag_mqtt_reconnects, diag_watchdog_resets)
```

**Examples:**

| Payload type | Primary write | Secondary writes |
|---|---|---|
| Normal pH reading (wired) | `sensor_data` | `node_diagnostics` |
| Normal pH reading (battery) | `sensor_data` | `node_diagnostics`, `node_battery` |
| Water temp read failure | `node_events` | `node_diagnostics` |
| pH calibration stream point | `calibration_stream` | (none) |
| Bare status (zero-device node) | (none) | `node_diagnostics` |
| Bare status (battery, zero-device) | (none) | `node_diagnostics`, `node_battery` |

In every case, SQLite `node_runtime_state` is updated in step 4.
