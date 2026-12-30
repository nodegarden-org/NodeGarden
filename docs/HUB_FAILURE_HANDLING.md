# NodeGarden — Hub-Side Failure Handling

> Layer 2 document. Covers runtime failure modes, recovery
> strategies, and degraded-mode behavior for the hub stack.
>
> Companion to: ARCHITECTURE_HAPPY_PATH.md (Layer 1),
> HUB_CONTRACT_EXTRACTION.md, sqlite_files.md,
> influxdb_measurement_design.md, api_endpoints.md,
> DOCKER_COMPOSE.md, HOST_SERVICES.md
>
> Status: **Draft**

---

## Design Principles

The hub runs on a Raspberry Pi — a single-board computer in a grow
setup, not a high-availability cluster. Failure handling optimizes
for "comes back cleanly" rather than "never goes down." The same
frugalistic principle from Layer 1 applies: a small number of shared
mechanisms cover a large number of failure sources. Every recovery
path documented here maps to one of these mechanisms.

### Core Mechanisms

Six mechanisms cover all hub-side failure modes. Each category in
this document maps to one or more of them.

1. **Docker restart + health chain** — Container crashes are
   expected. Docker restarts the process, health checks confirm
   readiness, and the dependency chain ensures correct startup
   order. This handles process death, not application state.

2. **Idempotent init** — `nodegarden-init` runs on every stack
   start. Migrations, credential validation, password file
   generation, and InfluxDB setup either converge on the desired
   state or fail clearly before the runtime stack starts. Safe to
   run repeatedly — required because the init container is not
   restarted by Docker, it runs once and exits.

3. **Application-level reconnect with backoff** — When a dependency
   becomes temporarily unreachable (Mosquitto restarts, InfluxDB
   compacts), FastAPI reconnects autonomously. Compose only
   guarantees initial start order — runtime recovery is application
   logic.

4. **Disk-space monitoring + graduated shedding** — *(PLANNED /
   DEFERRED — not implemented.)* Proactive monitoring warns before
   the disk fills. When pressure rises, optional writes (snapshots,
   timelapse) are shed first. SQLite writes are protected as long as
   possible. Nothing in the hub measures free disk space today; see
   Category 3.

5. **Durable command intent** — SQLite records a command before MQTT
   publication. Check its outcome after a restart. External effects can
   precede the final database change, as in
   [registration removal](api_endpoints.md#registration-removal).

6. **Defensive parse + retry / skip / log** — Malformed input,
   unreachable nodes, and unexpected responses are handled at the
   application boundary. Parse failures are logged and skipped.
   Retriable operations are retried with backoff. Non-retriable
   failures are logged and surfaced to the user.

### Dependency Criticality

Not every dependency failure is equally severe. The hub degrades
in layers — a Mosquitto restart is not the same as a corrupt
SQLite database.

| Dependency | Failure impact | Severity |
|---|---|---|
| SQLite | Hub is effectively dead — no state, no commands, no config | Fatal |
| Mosquitto | Node communication degraded — nodes buffer, commands queue in SQLite | Degraded |
| InfluxDB | Gaps in telemetry and history. SQLite alerts can still be recorded. | Degraded |
| Nginx | UI unreachable — backend and data layer fully operational | Degraded |
| Avahi | mDNS discovery degraded — direct IP or stored hub address still works; worse if hub IP also changed | Minor |
| Chrony | Time quality degraded — absolute timestamps may drift; if Chrony still serves local time, nodes remain internally consistent | Minor |

SQLite is the single source of truth for hub state. Every other
dependency may become temporarily unavailable without corrupting
hub state. Some degraded modes may still lose non-critical runtime
data — especially telemetry or camera snapshots — unless a specific
buffering path exists.

### Durable vs. Ephemeral Operations

The table distinguishes the state retained by the Hub from work that
must be checked on the device. Losing progress information does not
make a retry safe.

| Operation | Durable? | Restart behavior |
|---|---|---|
| Config command | Yes | Command and config state persist in SQLite, pipeline resumes |
| OTA operation | Yes | Reconcile stored operation and session evidence. Check the [per-device outcome](api_endpoints.md#current-ota-behavior) before any action. |
| Calibration result (after save) | Yes | `pending_apply` remains in SQLite |
| Live calibration session (before save) | No | Session lost — node exits via own timeout, user restarts |
| WebSocket progress stream | No | Browser reconnects, UI refreshes from current state |
| Hub-direct flashing | No | Identify the board and reconcile the result before considering another erase. |
| Camera fetch | Partial | Startup removes owned partial files. A later capture cannot recover a missed frame. |
| Timelapse render in progress | No | Owned temp/final artifact discarded, job marked `failed` / `hub_restarted`, source leases released |

An accepted request can outlive a browser session. Reload the recorded
state before retrying. A lost progress stream leaves the result uncertain.

### Startup Reconciliation

[Startup reconciliation](../hub/nodegarden/startup.py) handles several
kinds of interrupted work.

1. **Sent commands.** Expire overdue non-OTA rows and legacy `image_ack`
   rows. Return remaining sent rows to pending with the same ID. Delivery
   skips expired rows. OTA expiry waits for the post-restart grace period
   so the Hub can reconcile evidence before deciding the outcome.
2. **Configuration.** For `pending_delivery` or `pending_ack` without
   an active command for the desired version, the Hub can create a
   replacement. An onboarding attempt bound to that generation and
   version keeps its original command, even on expiry. Recover the
   [recorded attempt](api_endpoints.md#guarded-configuration-requests)
   before making another change.

3. **Unconfirmed calibrations** — Any `calibration_records` row
   with `status = 'pending_apply'` where no active
   `calibrate_save` command exists remains in `pending_apply`. No
   automatic correction — the UI surfaces these as "unconfirmed"
   so the operator can decide: invalidate and recalibrate, or wait
   for the node to report.

4. **Orphaned media files** — Cleanup of partial writes left by an
   unclean shutdown during snapshot fetch or timelapse render:

   - Delete any `.tmp` or `.partial` files in the snapshot and
     timelapse storage directories. These are incomplete writes
     that never reached their final path via atomic rename.
   - Any `timelapse_assets` row with `render_status` of `pending` or `rendering`
     is set to `'failed'` with `failure_code = 'hub_restarted'`, its claimed
     file metadata is cleared, and its source leases are released. The render process is definitively dead
     after a restart — leaving the status as `'rendering'` would
     cause the UI to show an indefinitely stuck progress indicator.
     The operator can re-trigger the render.

These checks are idempotent — running them multiple times produces
the same result. They execute once at startup, before the MQTT
client connects and before the API accepts requests.

---

## Category 1 — Container Lifecycle

A container crashes and Docker restarts it. This category covers
what happens during the gap and what changes afterward. It does not
cover why the container crashed (storage pressure → Category 3,
power loss → Category 4) or what happens when a container is
running but cannot reach a dependency (Category 2).

All four long-running containers use `restart: unless-stopped`.
Docker restarts a crashed container automatically. Health checks
confirm readiness. The Compose dependency chain ensures downstream
services wait for upstream health before starting. This is already
defined in DOCKER_COMPOSE.md — this section documents only the
consequences and recovery behavior per container.

### FastAPI

The most impactful container crash. FastAPI owns all application
logic: MQTT ingestion, command delivery pipeline, calibration
orchestration, camera fetch, alert evaluation, and the HTTP API.

**What dies with the process:**

- MQTT client connection and all subscriptions
- All active WebSocket connections to browsers
- In-memory calibration sessions (live ADC stream, stability
  tracking, reference point state)
- In-progress camera fetches
- Delivery pipeline runtime state (retry timers, in-flight
  publishes)

**What survives (in SQLite):**

- All command records with their delivery and ack status
- Config revisions and sync state
- Calibration results in `pending_apply`
- Alert rules, alert events, node state
- Everything in the Durable column of the Durable vs. Ephemeral
  table

**Recovery after restart:**

1. Startup Reconciliation runs (see Design Principles) — orphaned
   commands are reset, stale config states are reconciled, and
   unconfirmed calibrations are surfaced.
2. MQTT client reconnects to Mosquitto (see Category 2 for
   reconnect behavior).
3. Delivery pipeline resumes — picks up `pending` commands from
   SQLite and begins delivery cycles.
4. HTTP API becomes available — Nginx health check detects this
   and resumes proxying.
5. WebSocket clients see a disconnection and reconnect. After
   reconnect, the browser refreshes current state via REST. No
   replay of missed WebSocket events — clients are designed to
   treat WebSocket as a live optimization over REST polling, not
   as a durable event stream.

**User-visible impact:**

- Dashboard briefly unavailable (Nginx returns 502 until FastAPI
  health check passes, typically 15–30 seconds).
- Active calibration wizard shows disconnection — user must restart
  the calibration session. The node exits calibration mode via its
  own timeout.
- Stored commands remain subject to expiry and reconciliation.
- Sensor data arriving during downtime: Mosquitto (still running)
  accepts and queues messages. FastAPI processes the backlog on
  reconnect, because the hub MQTT client uses a persistent session
  (clean_session=false, stable client id `nodegarden-hub`) and nodes
  publish with QoS 1 (defined in ARCHITECTURE_HAPPY_PATH.md).
  Mosquitto persists client session state (DOCKER_COMPOSE.md).
  A replayed sample with an absolute timestamp retains its time. For
  relative or absent timestamps the [processor](../hub/nodegarden/ingestion/processor.py)
  uses receipt time. Reconnect cannot fill a gap left by a failed write.

  The guarantee is **bounded**: NodeGarden uses a bounded persistent
  MQTT session for hub ingestion. QoS1 messages matching the hub's
  existing subscriptions are queued while the hub subscriber is
  offline and replayed after reconnect, within the configured broker
  queue limits (`max_queued_messages` / `max_queued_bytes` in
  DOCKER_COMPOSE.md). Past those bounds Mosquitto keeps the oldest
  queued messages and drops newly arriving ones.

  Three different mechanisms are easy to confuse, and only the second
  carries the backlog:

  | Mechanism | Holds | Survives | Used for |
  |---|---|---|---|
  | Retained message | The **latest** payload per topic | Broker restart (persistence file) | `hardware_info` discovery announcement |
  | Persistent-session queue | Matching QoS 1 messages up to the queue limits | Broker restart (persistence file) | Hub ingestion backlog while FastAPI is down |
  | Node RAM buffer | Up to 150 measurements on the node | Nothing — RAM only, lost on reboot | The node's own outage, before the broker is reachable |

  Retained messages are not a backlog: a second measurement on the
  same topic overwrites the first. Do not use them for that.

  Because QoS1 is at-least-once, a replayed measurement can arrive
  twice. An identical measurement, tag set and absolute timestamp
  address the same InfluxDB point. A [receipt timestamp](influxdb_measurement_design.md#sensor_data)
  can differ on replay. Ordinary command acknowledgements for an
  already terminal command are ignored.

### Mosquitto

The MQTT broker. Nodes connect here, FastAPI connects here.

**What dies with the process:**

- All active MQTT connections (nodes and FastAPI)
- Delivery state that has not reached the persistence file

**What survives (on disk):**

- Retained messages. In practice the only retained message is
  `hardware_info` during onboarding — losing it means the node
  re-publishes on its next connection, which happens automatically.
- Client session state and subscriptions for persistent MQTT
  sessions, plus that session's queued QoS1 backlog.

  Both are written to the persistence file on *clean* shutdown, which
  is what `docker compose stop`/`start` and a container restart do —
  verified physically: the hub reconnects with `session_present=true`
  and its backlog replays. Between those writes the file is saved
  every 60 seconds (`autosave_interval`, DOCKER_COMPOSE.md), so an
  abrupt failure — power loss, SIGKILL — can lose retained messages,
  session state and queued backlog from at most the last 60 seconds.
  That is a bounded window, not a lossless guarantee.

  If the persistence file is not writable, Mosquitto logs
  `Error saving in-memory database ... Permission denied` and keeps
  running — sessions then silently do not survive a restart. The data
  directory must be owned by the compose `PUID:PGID`.

**Recovery after restart:**

1. Docker restarts Mosquitto. Health check confirms the broker
   accepts connections (~10 seconds).
2. Wired nodes detect the TCP disconnect and enter Tier 1 WiFi/MQTT
   reconnect (see ARCHITECTURE_HAPPY_PATH.md Section C). Sensor
   readings are buffered in RAM during the gap.
3. Battery nodes are unaffected if asleep. If a battery node
   happens to wake during the outage, it buffers in RTC memory
   and delivers on the next successful connection.
4. FastAPI detects the lost MQTT connection and reconnects with
   backoff (see Category 2).
5. After all parties reconnect, nodes flush their buffers (oldest
   first, original timestamps preserved) and normal operation
   resumes.

**User-visible impact:**

- Some buffered readings can arrive later. Check the sample time
  and the limits of the node buffer before interpreting a gap.
- The Hub retains command records. Expiry and timeouts still apply
  while publication is blocked.
- Dashboard may show nodes as `stale` briefly until the first
  post-reconnect reading arrives.

### InfluxDB

Time-series database for sensor telemetry and calibration streams.

**What dies with the process:**

- In-flight writes from FastAPI
- Active compaction or continuous query execution

**What survives (on disk):**

- All committed time-series data. InfluxDB uses a write-ahead log
  (WAL) that is flushed to TSM files. The 60-second stop grace
  period in the Compose file gives InfluxDB time for a clean
  shutdown under normal circumstances. After an unclean crash,
  the WAL is replayed on startup — this is InfluxDB's standard
  recovery path.

**Recovery after restart:**

1. Docker restarts InfluxDB. Health check (`SHOW DATABASES`)
   confirms the query engine is ready (may take 15–60 seconds on
   a Pi with a large dataset due to WAL replay and TSM loading).
2. FastAPI detects the restored connection and resumes writes
   (see Category 2 for reconnect behavior).

**Data loss window:**

Points that never reach InfluxDB leave a gap. When only the response
is lost, the write outcome is uncertain. There is no Hub write spool.
See [measurement write failures](#measurement-write-failures).

This is an accepted trade-off. A spool mechanism adds complexity
(memory management, flush ordering, backpressure, OOM risk on a
Pi) that is not justified by the small data loss window. If
operational experience shows InfluxDB instability, a bounded
in-memory ring buffer can be added in a later phase.

**User-visible impact:**

- SQLite-backed dashboard state continues working — node metadata,
  command history, config sync, alert rules, and notification
  channels are unaffected.
- Time-series graphs are unavailable or stale until InfluxDB
  recovers. The missed interval appears as a gap in sensor graphs.
- A SQLite alert can open during the outage from a reading that
  never appears in the chart.

### Nginx

Reverse proxy and frontend SPA server.

**What dies with the process:**

- All active HTTP and WebSocket connections from browsers

**What survives:**

- Everything. Nginx has no state. The SPA and config are baked
  into the container image.

**Recovery after restart:**

1. Docker restarts Nginx. Health check passes within ~5 seconds.
2. Browsers see a brief connection error and can reload.

**User-visible impact:**

- Dashboard unreachable for ~5 seconds.
- No impact on nodes, sensor data, commands, or any backend
  operation. Nodes communicate via MQTT (port 1883), not through
  Nginx. Camera fetches go directly from FastAPI to node IPs.

### nodegarden-init

One-shot bootstrap container. Different failure model — this is
not a runtime crash but a startup failure.

**Failure behavior:**

`nodegarden-init` exits with code 1. Because `restart: "no"` is
set, Docker does not retry. Mosquitto and FastAPI have
`depends_on: nodegarden-init: condition: service_completed_successfully`,
so they never start. Nginx depends on FastAPI, so it also never
starts. InfluxDB may already be running (it starts first in the
boot chain and has no init dependency), but the usable hub runtime
is down.

**Typical failure causes:**

- SQLite migration fails (schema incompatibility after a version
  upgrade, corrupt database file)
- InfluxDB not ready despite health check (race condition on slow
  SD cards — the init container includes a retry loop for InfluxDB
  operations to mitigate this)
- Mosquitto password file not writable (file permissions, disk
  full)
- Credential validation fails (hub_secrets table corrupt or
  missing expected rows)

**Recovery:**

Operator intervention required. The init container logs the
specific failure cause. The operator fixes the issue (repair
permissions, restore database backup, check disk space) and
reruns `docker compose up -d`. Because all init operations are
idempotent (Core Mechanism 2), rerunning after a fix is always
safe.

**User-visible impact:**

- Hub is completely unavailable until the operator resolves the
  issue and restarts the stack.
- Nodes are unaffected in terms of data safety — they buffer
  readings locally and deliver when the hub returns. Extended
  outages may fill node buffers, causing oldest readings to be
  overwritten (see ARCHITECTURE_HAPPY_PATH.md Section C for
  buffer capacities).

---

**Decisions:**

1. **No InfluxDB write spool in Phase 1** — Data points arriving
   during InfluxDB downtime are logged and lost. Accepted
   trade-off: minimal data loss window (~15–60 seconds) does not
   justify spool complexity on a Pi. Revisit if operational
   experience shows frequent InfluxDB restarts.
2. **WebSocket clients are non-durable** — No event replay after
   reconnect. Browsers refresh state via REST after WebSocket
   reconnection. This keeps the WebSocket implementation simple
   and avoids server-side event buffering.
3. **Init failure halts the stack** — Intentional. A failed
   migration or corrupt credential state must not result in a
   partially running hub with inconsistent data. Operator fixes
   the root cause, reruns the stack.

---

## Category 2 — Inter-Service Connectivity

A container is running but cannot reach a dependency. This category
covers the behavior during the outage and the reconnection path.
It does not cover why the dependency is unreachable (container
crash → Category 1, disk issues → Category 3) — only how the
calling service behaves while the dependency is down and how it
recovers when it comes back.

### FastAPI ↔ Mosquitto

The MQTT client connection between FastAPI and the Mosquitto broker
is the primary channel for node communication. When this connection
breaks, no sensor data is ingested, no commands are delivered, and
no camera notifications are received.

**Reconnect strategy:**

FastAPI uses a stable MQTT client ID (`nodegarden-hub`) and a
persistent session (`clean_session=false`). Reconnect uses
exponential backoff: 1 second initial delay, 30 seconds maximum,
doubling on each failed attempt. The MQTT library handles reconnect
automatically — FastAPI does not need to tear down and rebuild the
client.

**Backlog recovery preconditions:**

When FastAPI reconnects with a persistent session, Mosquitto
delivers messages that arrived during the outage — but only if the
full delivery contract is satisfied:

- FastAPI uses a **stable client ID** (`nodegarden-hub`). A random
  client ID on every restart would make the persistent session
  useless — Mosquitto would not recognize the reconnecting client.
- FastAPI connects with **`clean_session=false`**. This tells
  Mosquitto to preserve subscriptions and queued messages across
  disconnects.
- Nodes publish with [QoS 1](MQTT_CONTRACT.md#2-qos). Only traffic
  covered by an existing subscription can be queued for the offline Hub.
  Backlog recovery is limited by broker capacity and persistence.

**Behavior during outage:**

- Sensor ingestion stops — no data written to InfluxDB, no
  `node_runtime_state` updates in SQLite.
- The [delivery worker](../hub/nodegarden/commands/delivery.py)
  checks timeouts even when it cannot publish commands.
- Camera notifications are not received — snapshot fetches are
  missed for the duration. Next notification after reconnect
  triggers a normal fetch.
- Delayed messages can update contact on receipt. Check measurement
  timestamps separately from the node's latest contact.
- REST API continues to function — all SQLite-backed endpoints
  (nodes, config, commands, alerts, settings) operate normally.
  Users can still create config pushes, queue commands, and
  browse node state. Delivery of those commands waits for MQTT
  reconnect.

**After reconnect:**

The Hub resubscribes and processes available messages. Expect possible
duplicates. Command delivery still checks eligibility and expiry.

### FastAPI ↔ InfluxDB

FastAPI connects to InfluxDB via HTTP for both writes (sensor
ingestion) and reads (graph data, history queries). When InfluxDB
is unreachable, both directions are affected differently.

**Reconnect strategy:**

InfluxDB is accessed via HTTP — there is no persistent connection
to manage. Each write or read is an independent HTTP request. When
InfluxDB is unreachable, individual requests fail. When InfluxDB
recovers, the next request succeeds. No explicit reconnect logic
needed — the HTTP client retries or fails per-request.

#### Measurement write failures

The [processor](../hub/nodegarden/ingestion/processor.py) updates SQLite
runtime facts before attempting a synchronous `sensor_data` write.
On write failure the Hub logs the error and continues without a retry
queue. It can still schedule `sensor_reading` over WebSocket and evaluate
an interpreted numeric value. The resulting alert episode can persist in
SQLite. A raw-only reading can generate an event with `value: null` and
does not trigger threshold evaluation.

#### Telemetry read failures

The [latest and historical measurement routes](../hub/nodegarden/api/data.py)
can return HTTP 503 with the following error detail.

```json
{
  "error": "telemetry_unavailable",
  "message": "Telemetry storage is temporarily unavailable. Hub state and commands are still operational."
}
```

SQLite-backed alert detail can remain accessible while history reads fail.

**Behavior during outage:**

- Latest and historical queries can return earlier data or no point for
  that sample once reads succeed again. A later aggregate cannot recover
  an absent input.
- Check the event time and channel against the stored series. An alert
  records an evaluation. It does not attest to a successful time-series write.

### FastAPI ↔ SQLite

SQLite is not a network service — it is a file on the local
filesystem. "Unreachable" in this context means writer contention
under concurrent access, not a network partition.

**Concurrency model:**

SQLite in WAL mode supports multiple concurrent readers and one
writer at a time. Additional writers wait for the current write
to complete. This is the expected model for FastAPI: the MQTT
ingestion loop writes `node_runtime_state` updates while API
request handlers write config revisions, command records, and
alert rules concurrently.

**Busy timeout:**

All SQLite connections set `PRAGMA busy_timeout = 5000` (5
seconds). This means a writer that encounters a locked database
retries internally for up to 5 seconds before returning
`SQLITE_BUSY`. Five seconds is long enough for normal write
contention on an SD card (individual writes typically complete in
<10ms) and short enough to surface genuine problems promptly.

If the timeout is exceeded, the operation returns an error:

- **MQTT ingestion path:** Log the error, drop the data point,
  continue processing. Same behavior as an InfluxDB write failure
  — the ingestion loop must never block.
- **API request path:** Return **503 Service Unavailable**:

```json
{
  "error": "sqlite_busy",
  "message": "Hub state database is busy. Retry shortly."
}
```

**Transaction discipline:**

SQLite transactions must not perform external I/O. No MQTT
publishes, no InfluxDB writes, no HTTP requests to nodes inside a
SQLite transaction. The reason: external calls with unpredictable
latency hold the SQLite writer lock open for the duration. A
Mosquitto restart during an in-transaction MQTT publish would hold
the lock for seconds, blocking all other writers.

This rule already exists implicitly in the API architecture — "API
writes intent, pipeline delivers" (api_endpoints.md) means MQTT
publishes happen after the SQLite transaction commits. The failure
handling document makes the rule explicit and provides the
rationale: SQLite lock duration must be bounded by local disk I/O,
not by network latency.

**Practical scope:**

SQLite contention is a non-issue in normal operation. The only
realistic scenario is heavy concurrent writes during burst recovery
(multiple nodes reconnecting simultaneously — see Category 5) or
during batch operations (OTA queued for many nodes). Even then,
individual SQLite writes are fast enough that the 5-second timeout
is never reached under healthy conditions.

### Remove-from-Hub lifecycle failures

[Removal](api_endpoints.md#registration-removal) stages camera files before
ending a registration. An interrupted attempt restores original names until
the registration transaction commits. After that commit recovery completes
deletion. The Hub checks outstanding operations at startup and before media
retention. Never infer the outcome from a transport error alone. Read the
registration and media status together. An interrupted snapshot fetch is
marked failed at startup so it cannot indefinitely prevent removal.

Calibration and Analog-Scaling memory cleanup happens after commit. Cleanup
exceptions are logged and do not pretend the committed active registration
still exists; generation checks on sessions, timeout callbacks and ingress
make any stale memory inert. `node_removed` emission is also post-commit. An
emission failure is logged, the REST/SQLite truth remains removed, and clients
recover through canonical REST reconciliation. Influx history keeps its
normal retention.

After the tombstone commits, normal status, sensor, runtime and camera ingress
must match the active generation. No active registration means fail closed.
Strict G2 registrations reject missing and mismatched generations; the single
upgraded legacy G1 accepts generation-less firmware traffic only until that G1
is removed. Unknown/uncorrelated Acks cannot update liveness or Runtime State.

### Nginx ↔ FastAPI

[nginx](../frontend/nginx.conf) proxies `/api/` and `/ws` to FastAPI.
WebSocket and live camera routes have long read timeouts. Uploads
and SHA-addressed OTA downloads use the general API proxy. An interrupted
response leaves the operation's outcome to be checked with the Hub.

**Behavior when FastAPI is down:**

- Nginx returns **502 Bad Gateway** for proxied requests.
- The React SPA itself continues to load (served from Nginx's
  baked-in static files). API calls from the SPA fail with 502.
- The SPA should handle 502 gracefully — display a "Hub is
  restarting" banner rather than broken UI elements.

**Behavior when FastAPI is slow:**

- Requests exceeding the route-specific timeout receive **504
  Gateway Timeout** from Nginx.
- This is distinct from FastAPI returning an error — 504 means
  FastAPI never responded at all within the timeout window.

---

**Decisions:**

4. **MQTT reconnect contract** — the Hub uses `nodegarden-hub`, a persistent
   session and exponential backoff (1–30 seconds). See the
   [broker limits](MQTT_CONTRACT.md#9-broker-limits).
5. **InfluxDB read failure → 503** — API endpoints backed by
   InfluxDB return 503 `telemetry_unavailable` when InfluxDB is
   unreachable. SQLite-backed endpoints remain operational. Write
   failures are logged and dropped (no spool, per Decision 1).
6. **SQLite busy_timeout = 5000ms** — Set on every connection via
   PRAGMA. After timeout: ingestion drops the point, API returns
   503 `sqlite_busy`. No external I/O inside SQLite transactions
   — lock duration must be bounded by local disk I/O only.
7. **Nginx proxy timeouts** — consult the [proxy configuration](../frontend/nginx.conf)
   for API, camera stream and WebSocket handling.

---

## Category 3 — Storage Pressure & Corruption

The hub runs on an SD card inside a Raspberry Pi. Storage is finite,
writes are constant, and the primary camera use case generates
gigabytes over a grow cycle. This category covers disk-space
monitoring, graduated shedding of optional writes, filesystem
corruption, and backup guidance.

It does not cover what happens after a container crashes due to a
full disk (Category 1) or how services behave when writes fail
(Category 2). The goal here is to prevent those situations through
proactive monitoring and graceful degradation.

### Disk Consumers

Storage use on the hub, ordered by typical size:

**Camera snapshots** are the largest continuous consumer. At UXGA
resolution and 15-minute intervals, a single camera produces ~12
MB/day, ~1.1 GB/month, ~3.2 GB per 90-day grow cycle. Three cameras
triple this. The InfluxDB measurement design document explicitly
recommends 64 GB+ SD cards for setups with cameras — image storage
is the real disk consumer, not time-series data.

**InfluxDB** is the second largest. ~1.6 MB/day per node in `rp_raw`,
~144 MB per node over 90 days. A typical 3–5 node garden uses
430–720 MB. Grows steadily until retention policy prunes old data.

**Timelapse videos** are generated assets — their size varies by
duration and resolution, but they are fully regenerable from
snapshots. The API treats them as deletable derived data: timelapse
delete removes both file and metadata, unlike snapshot pruning which
preserves metadata (see api_endpoints.md Camera & Media).

**Docker logs** are bounded by log rotation (`max-size: 10m`,
`max-file: 3` per container, defined in DOCKER_COMPOSE.md). Total
log footprint is capped regardless of runtime duration.

**SQLite** is small — metadata, config, commands, events, and
secrets together stay in the low single-digit MB range even after
months of operation.

**Mosquitto persistence** is small — retained messages and session
state, typically under 1 MB.

### Graduated Shedding

> **STATUS: PLANNED / DEFERRED — NOT IMPLEMENTED.**
>
> No part of this section exists in the running hub. Nothing calls
> `statvfs` or otherwise measures free space, no shedding level is
> computed or enforced, and no disk-pressure notification or banner is
> produced. Every threshold, action and hysteresis rule below is design
> intent for a future phase, retained because the design is sound — not
> a description of current behavior.
>
> What IS implemented for storage control is time-based media retention,
> not pressure-based shedding: the `RetentionPruner` deletes stored
> snapshots and completed timelapses older than their configured windows,
> once ~60s after startup and then every 24h. See the Hub Settings group
> in api_endpoints.md and docs/frontend/SETTINGS_CONTRACT.md.
>
> The Alpha Settings surface deliberately reports **logical media usage
> only** (`GET /api/settings/media-storage`) and exposes no disk free,
> capacity, percentage, days-to-full or pressure level, because no
> trustworthy implementation of those exists yet.

When disk pressure rises, the hub sheds optional writes in a fixed
order. Each level is cumulative — higher levels include all actions
from lower levels. Shedding is cascading: if a level has nothing to
shed (no timelapse assets exist, no snapshot fetches active), the
next level applies immediately. The hub does not wait at an
ineffective level.

| Level | Trigger | Actions |
|---|---|---|
| Warning | 80% used | Notify user (Telegram, dashboard banner). Display estimated days-to-full. No automatic shedding. |
| Pressure 1 | 85% used | Reject new timelapse render jobs. Clean failed and temporary render artifacts from the filesystem. |
| Pressure 2 | 90% used | Delete completed timelapse assets oldest-first. Timelapse records with `render_status = 'rendering'` are not touched — no cancel mechanism in Phase 1 (api_endpoints.md: delete during rendering → 409). |
| Pressure 3 | 95% used | Pause new snapshot fetches. Camera notifications are still processed and recorded in SQLite as `fetch_status = 'fetch_failed'` with `last_error = 'skipped: disk pressure'` — no schema change needed, and the timeline shows where gaps occurred. The HTTP fetch and filesystem write are skipped. Existing snapshots are not deleted. |
| Critical | 97% used | Drop InfluxDB writes (same behavior as InfluxDB unavailable — log and lose). All optional writes stopped. Persistent critical banner in UI. Only SQLite writes required to maintain hub state are attempted. |

Phase 1 uses disk-usage percentage as the enforcement trigger.
Estimated days-to-full is displayed to the user for planning
context but does not trigger shedding actions. Projection-based
triggers (e.g. "full in < 7 days") are a future enhancement.

**Hysteresis:** A shedding level remains active until disk usage
falls at least 3 percentage points below its trigger threshold.
Pressure 2 activates at 90% and deactivates at 87%. This prevents
oscillation when disk usage hovers near a threshold — without
hysteresis, a single timelapse deletion could briefly clear a level,
only for the next snapshot fetch to re-trigger it.

**Automatic deletion scope:** Only generated timelapse assets are
automatically deleted under disk pressure. Snapshots inside their
configured retention window are never silently deleted — snapshot
fetching is paused instead. This preserves user trust: the
retention window configured by the operator is respected. If the
operator wants to free space from snapshots, they shorten
`snapshot_retention_days` in hub settings, and the normal retention
pruning handles the rest.

### SQLite Integrity

SQLite is the hub's source of truth. Corruption — however unlikely
under WAL mode — must be detected early.

**Startup check:** Every FastAPI start runs `PRAGMA quick_check`
before accepting traffic. This validates the B-tree structure
without scanning every row — fast enough to run on every boot, even
on a slow SD card.

- If `quick_check` passes → normal startup continues.
- If `quick_check` fails → FastAPI does not start. The application
  logs the specific failure and instructs the operator to restore
  from backup or run a full integrity check. No automatic repair
  is attempted — a corrupt source of truth must not be silently
  patched.

**Full integrity check:** `PRAGMA integrity_check` scans every row
in every table. *(PLANNED / DEFERRED.)* It is **not** available as a
manual operator action: there is no `POST /api/diagnostics/sqlite-check`
endpoint, and no `/api/diagnostics` namespace exists in the hub. A
manual full check is an operator action against the database file
directly. On a Pi with a slow SD card, a full check can take several
seconds even on a small database.

The startup `PRAGMA quick_check` described above IS implemented. There
is no Maintenance section in the Alpha Settings surface — no
sqlite-check UI, no backup or restore UI, no log download, no manual
storage cleanup and no disk-pressure UI. Backup and restore remain
operator responsibility under this Phase-1 contract.

**WAL mode protection:** SQLite in WAL mode (`PRAGMA journal_mode =
WAL`) provides crash resilience for normal power-loss scenarios. The
WAL file is replayed automatically on the next open. WAL does not
protect against SD card bit-rot or hardware failure — that is what
backups are for.

### InfluxDB Recovery

InfluxDB uses its own write-ahead log (WAL) for crash recovery. On
unclean shutdown, the WAL is replayed at startup — this is
InfluxDB's standard recovery path and requires no hub-level
intervention.

The 60-second stop grace period in the Compose file
(`stop_grace_period: 60s`) gives InfluxDB time for a clean shutdown
under normal restart and update scenarios. After a hard power cut,
WAL replay handles recovery.

A full disk can prevent InfluxDB from writing its WAL or restarting.
Monitor actual capacity. The proposed shedding thresholds above provide
no protection in this build. Avoid manual deletion of managed media.

### Backup Guidance

Backup is an operator responsibility, not an automatic hub feature
in Phase 1. The hub documentation should include clear guidance on
what to back up and why.

**Must back up — loss is fatal or severely disruptive:**

- **SQLite database** (`NODEGARDEN_BASE/data/sqlite/`) — includes
  registrations, configuration, commands and alert history. It can
  contain plaintext secrets. Protect copies and account for pending WAL
  writes. A database copy alone cannot restore the installation.
- **Environment and install configuration** (`.env`, Compose
  overrides) — needed to recreate the stack.

**Should back up — loss is painful but hub continues working:**

- **Camera snapshots** (`/opt/nodegarden/data/snapshots/`) — the
  camera history. Irreplaceable captured images. If snapshots are
  lost, timelapses covering the lost period cannot be regenerated.
- **InfluxDB data** (`/opt/nodegarden/data/influxdb/`) — historical
  sensor graphs. Not regenerable from any other source. Hub state
  and commands are unaffected by InfluxDB loss, but all graph
  history disappears.

**Usually not needed — regenerable or negligible:**

- **Timelapse assets** — generated from snapshots. Can be re-rendered
  if snapshots are intact.
- **Mosquitto persistence** — session state and retained messages
  regenerate on next node connection cycle.

---

**Decisions:**

8–10. **Deferred proposals.** The five pressure levels, 3% hysteresis
and pressure-triggered deletion or suspension are design targets.
Time-based media retention is independent of these proposals.

11. **SQLite quick_check at startup** — Fails → hub does not start,
    operator must intervene. Full integrity_check is manual only
    via diagnostics API.
12. **Backup guidance in documentation** — SQLite and .env are
    critical. Snapshots and InfluxDB are important but non-fatal.
    Timelapse and Mosquitto are regenerable.

---

## Category 4 — Power Loss & Dirty Shutdown

Power loss is not a separate failure model — it is the simultaneous
occurrence of every container crash (Category 1) with no graceful
shutdown, followed by a full system boot including filesystem
recovery. The mechanisms from Categories 1–3 and Design Principles
already cover most of the recovery path. This category documents
what is unique to power loss: the compound effect, filesystem-level
recovery, init idempotency requirements, and time quality after a
cold boot.

### What is different from a container crash

When a single container crashes, Docker restarts it while everything
else keeps running. When the Pi loses power:

- **Everything dies simultaneously.** No container receives its
  `stop_grace_period`. InfluxDB does not get 60 seconds for WAL
  flush and TSM compaction. Mosquitto does not get its persistence
  autosave. FastAPI does not complete in-flight operations.
- **The full boot chain runs from scratch.** Host kernel boots,
  ext4 journal replays, Docker engine starts, and the Compose
  health chain executes: InfluxDB → nodegarden-init → Mosquitto →
  FastAPI → Nginx (see DOCKER_COMPOSE.md — Boot Chain).
- **First boot is noticeably slower.** InfluxDB WAL replay on a
  slow SD card can add 30–60 seconds to startup compared to a
  normal restart. Combined with host boot and the full Compose
  chain, the hub may take significantly longer to become available
  than after a single container restart. The UI should treat this
  as "hub starting" rather than "hub failed" until the health
  check window has elapsed.

Despite these differences, the recovery logic is identical.
Startup Reconciliation runs the same four checks regardless of
whether one container restarted or the entire system cold-booted.
The Durable vs. Ephemeral classification applies unchanged.

### Hub-only vs. site-wide outage

If only the Pi loses power, nodes continue operating. Wired nodes
buffer sensor readings in RAM and deliver them when the hub returns.
Battery nodes sleep through the outage and deliver on their next
wake cycle. The hub recovers the backlog via Mosquitto's persistent
session (see Category 2 — MQTT backlog recovery preconditions).

If the entire grow setup loses power (Pi, nodes, and peripherals),
wired nodes were also off and took no readings. There is no data
to recover — the gap is real. Battery and backup nodes may retain
buffered readings in RTC memory if their power source survived.
The hub cannot recover readings that were never taken.

### Filesystem-level recovery

**ext4 journal replay:** Raspberry Pi OS uses ext4 with journaling.
After an unclean shutdown, the kernel replays the filesystem
journal on mount. This is transparent to Docker and the
application layer — no hub-level intervention needed.

**SD card specifics:** SD cards lack the power-loss protection of
SSDs (no onboard capacitors to complete in-flight writes). A write
interrupted by power loss can leave a sector in an inconsistent
state. ext4 journaling protects filesystem metadata, and SQLite
WAL mode protects database consistency, but neither can guarantee
every data block written in the last milliseconds before power
loss. This is why `quick_check` runs at startup (Category 3) and
why backups are recommended for the SQLite database.

**Docker overlay filesystem:** Container images use Docker's
overlay filesystem. Power loss can theoretically corrupt overlay
layers, causing containers to fail to start. Recovery: `docker
compose pull` fetches fresh images, followed by `docker compose
up -d`. This is rare but should be documented as a troubleshooting
step for post-power-loss boot failures.

**Media temp files:** Snapshot fetches and timelapse renders write
to temporary files first, then atomic-rename to the final path.
SQLite metadata is updated only after the rename succeeds. Power
loss during a write leaves orphaned `.tmp` files on the filesystem
without corresponding finalized SQLite records. Startup
Reconciliation check 4 (Orphaned media files) cleans these up.
Without this cleanup, the filesystem would accumulate dead temp
files, and timelapse jobs would show a permanently stuck
"rendering" status in the UI.

### Init idempotency requirements

`nodegarden-init` runs on every stack start, including after power
loss. Each of its four responsibilities must be implemented as
safe-to-repeat operations — not assumed safe, but designed and
tested for it:

1. **SQLite migrations** — Each migration and its version-table
   entry must execute within a single SQLite transaction. If power
   is lost mid-migration, the transaction is either fully committed
   or fully rolled back on WAL replay. A migration that modifies
   the schema in one transaction and records its version in another
   risks an inconsistent state after power loss.

2. **MQTT credential validation** — Init checks whether
   `broker_credentials` entries exist and creates them only if
   missing. Re-running after a successful bootstrap is a no-op.
   The check-then-create pattern is inherently idempotent.

3. **Mosquitto password_file generation** — Written via temp file +
   atomic rename. The password_file is a derived artifact from
   SQLite — if it is missing or inconsistent after power loss,
   init regenerates it from the source of truth. Mosquitto reads
   the file only after init completes.

4. **InfluxDB setup** — Database, retention policies, and
   continuous queries are created using idempotent operations
   (`CREATE ... IF NOT EXISTS` or equivalent). Init must tolerate
   "already exists" responses without treating them as errors.
   The retry loop around InfluxDB operations (documented in
   DOCKER_COMPOSE.md) handles the case where InfluxDB's query
   engine is still warming up after WAL replay.

### Host services after power loss

Avahi and Chrony run as host services under systemd, not inside
Docker. After power loss, systemd restarts them during the host
boot sequence.

**Avahi** recovers automatically. mDNS advertisement of
`nodegarden.local` may be briefly unavailable during boot. Nodes
that stored the hub's IP address from their last successful
connection are unaffected. Nodes relying on mDNS discovery
reconnect once Avahi advertises again.

**Chrony** recovers automatically, but time quality may be
temporarily degraded. The Pi has no hardware real-time clock — its
system time after power loss is based on the last known timestamp
saved by `systemd-timesyncd`. Chrony syncs to an upstream NTP
source within seconds if internet is available. With `local
stratum 10`, Chrony serves time to nodes even without upstream,
preserving internal consistency.

If the hub receives sensor data before Chrony has synced and the
hub's clock is wrong, timestamps derived from hub receive-time
(used to anchor relative node timestamps) will also be wrong. The
drift is typically in the range of minutes, not hours, and is
corrected once Chrony syncs. This does not require hub-level
mitigation — the firmware's relative timestamp mechanism
(ARCHITECTURE_HAPPY_PATH.md Section B) ensures that inter-reading
intervals remain correct even if absolute timestamps shift.

---

**Decisions:**

13. **Init operations are idempotency requirements** — Each init
    task must be implemented as safe-to-repeat by design:
    single-transaction migrations, check-then-create credentials,
    atomic-rename password file, idempotent InfluxDB setup. These
    are implementation requirements, not assumptions.
14. **Atomic media writes** — Snapshot fetches and timelapse
    renders write to temp files first, atomic-rename on completion.
    SQLite metadata updates only after successful rename. Startup
    Reconciliation check 4 cleans orphaned temp files and resets
    stuck render jobs.
15. **No hub-level time correction after power loss** — Chrony
    handles clock recovery. Firmware-level relative timestamps
    preserve inter-reading intervals. Absolute timestamp quality
    degrades briefly after cold boot but corrects automatically.

---

## Category 5 — Hub Network & Host Services

The hub loses LAN connectivity or a host service degrades while
all containers are running normally. This category is short because
node-side recovery is comprehensive (ARCHITECTURE_HAPPY_PATH.md
Section C covers WiFi drops, MQTT broker unreachable, hub IP
changes, and buffer/flush behavior). The hub's responsibility
during network failures is not repair — it is observability and
alert hygiene.

### LAN outage

The Pi loses its LAN connection — Ethernet cable disconnected,
router reboot, DHCP lease not renewed.

**Node-side behavior (Layer 1, not repeated here):** Wired nodes
detect the MQTT disconnect and enter Tier 1 reconnect. Sensors
continue reading, measurements buffer in RAM. Battery nodes buffer
in RTC memory and deliver on their next successful connection.
Camera nodes continue capturing to SD or PSRAM. All nodes flush
their buffers oldest-first after reconnect.

**Hub-side behavior:**

- All containers continue running normally on the internal Docker
  bridge network. FastAPI, Mosquitto, InfluxDB, and Nginx are
  unaffected internally.
- No new MQTT connections arrive from the LAN. Existing MQTT
  connections to Mosquitto are broken at the TCP level.
- `node_runtime_state.last_seen_at` stops updating for all nodes.
  Their connectivity transitions follow the canonical
  [liveness and measurement-staleness contract](api_endpoints.md#liveness-and-measurement-staleness).
- The UI is unreachable from the LAN — browsers cannot connect to
  Nginx.
- When LAN returns, nodes reconnect automatically. FastAPI
  processes the MQTT backlog (see Category 2 — backlog recovery
  preconditions). Normal operation resumes without operator action.

**Observability:** The hub does not repair LAN outages, but it
surfaces them. If the host network interface is down or has no
active LAN address, the hub marks its own network status as
degraded. This distinction matters because "all nodes offline"
looks identical to a hub network outage from the dashboard — but
the cause and resolution are completely different. Node-offline
alerts triggered during a detected hub network outage are grouped
into a single hub-level alert ("hub network unavailable") instead
of firing individual per-node notifications. After LAN recovery,
individual node health is re-evaluated normally.

### Hub IP change

DHCP lease renewal assigns the Pi a new IP address. Nodes that
stored the old IP in NVS cannot connect directly.

Node firmware handles this via the hub discovery sequence (Layer 1):
stored address → mDNS fallback (`nodegarden.local`) → NVS update
with the confirmed IP. As long as Avahi is running and advertising
the hub's mDNS hostname, nodes find the hub automatically.

Implemented in `firmware/src/net/hub_endpoint.{h,cpp}`. The stored
address is always tried first. Discovery starts only after MQTT has
been unreachable for 30 seconds on a working WiFi link, so an
ordinary broker restart does not trigger it, and lookups are spaced
at least 60 seconds apart. Recovery therefore costs about half a
minute, not a few seconds — deliberately, because the alternative is
a node that re-resolves every time the broker blinks. NVS is written
only once the recovered address has actually carried a connection;
a lookup that resolves but does not connect changes nothing.

If Avahi is also not running during the IP change (compound
failure), nodes retry the stored address indefinitely and cannot
discover the new IP without manual intervention or Avahi recovery.
This is an edge case that does not justify hub-level mitigation —
the recommended install posture prevents it (see Decisions below).

### Burst recovery after network outage

When LAN returns after an outage, all nodes reconnect
simultaneously and flush their buffered readings. For Phase 1
garden sizes (3–15 nodes), these reconnect bursts are expected to
be small enough for Mosquitto, FastAPI, SQLite WAL mode, and
InfluxDB to handle without special coordination. The hub does not
implement staggered reconnect, per-node flow control, or a durable
burst spool in Phase 1.

If NodeGarden scales to significantly larger installations in later
phases, burst handling may need explicit backpressure or ingestion
throttling. This is noted as a future consideration, not a Phase 1
requirement.

### Host services — runtime degradation

Avahi and Chrony run as host services under systemd. If either
crashes at runtime (not during power loss — that is Category 4),
systemd restarts it automatically.

**Avahi:** mDNS discovery is briefly unavailable during restart.
Nodes with a stored hub IP address are unaffected. Nodes relying on
mDNS for initial or post-IP-change discovery experience a delay
until Avahi recovers.

**Chrony:** If Chrony crashes and restarts, time serving to nodes
is briefly interrupted. Nodes retain their last synced time and
continue with their internal clocks. If Chrony loses its upstream
NTP source (internet outage, not a crash), `local stratum 10`
ensures it continues serving a consistent local time to all nodes.
Absolute accuracy degrades, but internal consistency is preserved.

Both services are documented in HOST_SERVICES.md with their systemd
configuration. No additional hub-level recovery mechanism is needed.

---

**Decisions:**

16. **No burst-recovery mechanism in Phase 1** — Reconnect bursts
    from 3–15 nodes are handled by existing infrastructure.
    Staggered reconnect, flow control, or burst spools are future
    considerations for larger installations.
17. **Hub surfaces its own network state** — When the hub detects
    LAN degradation, node-offline alerts are grouped into a single
    hub-level alert instead of firing per-node. Individual node
    health is re-evaluated after LAN recovery.
18. **Recommended install posture: stable hub IP** — DHCP
    reservation or static LAN address for the Pi. Node firmware
    recovers from IP changes via mDNS, but stable addressing
    reduces reconnect latency and user confusion.

---

## Category 6 — Application Logic Failures

Containers are running, dependencies are reachable, storage is
healthy — but the application encounters unexpected input, failed
operations, or exception conditions in normal product logic. This
category defines how application code isolates these failures so
that a single malformed payload, failed fetch, or broken alert rule
does not cascade into a hub-wide problem.

The overarching principle is Core Mechanism 6 (Defensive parse +
retry / skip / log). This category specifies how that mechanism
applies to each failure area.

### Error surfacing strategy

Failures are surfaced where the user can act on them. Durable user
actions and user-visible media state are recorded in SQLite. Transient
infrastructure and protocol defects are logged, unless they cross an
API boundary or affect an existing user-visible object.

| Failure | User-visible? | Mechanism |
|---|---|---|
| Malformed MQTT payload (envelope) | No | Log + skip entire message |
| Malformed measurement in valid payload | No | Log + skip that measurement, process rest |
| Unknown node_id (normal telemetry) | No | Log + skip |
| Camera fetch failure | Yes | `fetch_status = 'fetch_failed'` + `last_error` in SQLite |
| Command ack timeout | Yes | `delivery_status` / `ack_status` visible in command history |
| Alert evaluation exception | No (Phase 1) | Rate-limited log + skip rule |
| Timelapse render failure | Yes | `render_status = 'failed'` in SQLite |
| WebSocket malformed message | No | Silently ignored (api_endpoints.md) |
| InfluxDB write failure | No | Log + drop (Category 2 Decision 5) |
| SQLite busy timeout | Partial | API returns 503, ingestion logs + drops (Category 2 Decision 6) |

### MQTT ingestion pipeline

The ingestion loop is the hub's most critical runtime path. Every
sensor reading, every status update, every camera notification, and
every command acknowledgment flows through it. A crash in the
ingestion loop silences the entire hub.

**The ingestion loop must never crash.** Every message is processed
inside a top-level exception handler. Failures are isolated at the
smallest safe unit — not every error discards the entire message.

Three isolation levels:

**Level 1 — Envelope failure.** The MQTT topic does not match any
expected pattern, the payload is not valid JSON, or the `node_id`
cannot be extracted. The entire message is logged and skipped.
Nothing can be salvaged.

**Level 2 — Partial payload failure.** The envelope is valid, the
node is known, but individual parts of the payload are malformed.
A single invalid sensor value, an unrecognized `measurement_id`,
or a field with an unexpected type is skipped. The remaining valid
parts of the payload are still processed: other sensor values,
diagnostics, battery data, and the `node_runtime_state` update
(last_seen_at, IP, firmware version, runtime_mode). This prevents a
single broken sensor from making the entire node appear offline.

**Level 3 — Unknown node_id.** A structurally valid payload arrives
from a node_id that does not exist in SQLite. For normal telemetry
and command-response topics, this is logged and skipped — the hub
does not auto-create node records from telemetry alone. Discovery
and onboarding payloads on `nodegarden/unprovisioned/{node_id}/...`
topics are handled by the onboarding path and are exempt from this
rule — they may create or refresh an unprovisioned node record.
This distinction is enforced by the MQTT topic subscription
structure, not by a node_id filter in the ingestion pipeline.

**Logging discipline:** Ingestion errors are logged with the
node_id (if extractable), the topic, a short error classification,
and the raw payload (truncated to a reasonable size for log
rotation). Logs are rate-limited per error class and node_id to
prevent a single misconfigured node from flooding the log file.

### Camera fetch failures

The [notification handler](../hub/nodegarden/camera/notification_handler.py)
validates the MQTT event and registration before requesting a fetch.
The [worker](../hub/nodegarden/camera/image_fetcher.py) admits at most
one active capture per node. It can decline work at capacity. There is
no waiting queue or guarantee that the next frame replaces the request.

For an admitted capture the worker records `pending_fetch` and requests
`/capture` by capture ID over HTTP at the validated runtime address.
Transient failures allow up to three attempts by default, with delays of
one then three seconds before retries. A permanent failure can stop sooner.
Check `fetch_status`, `retry_count` and `last_error`. A capture acknowledgement
alone cannot establish that the JPEG was stored. The wired path has no
battery `image_ack` handshake.

### Command delivery timeout

See [current command support](api_endpoints.md#current-command-support)
for timeouts, eligibility and retry identity. A missing reply cannot
establish whether a device performed an action. Check durable operation
state separately for OTA.

The only addition for Category 6: if a command delivery fails due
to an application-level error (malformed ack from node, unexpected
ack status), the error is logged and the command remains in its
current delivery state. The pipeline does not crash or skip all
remaining commands for that node — each command is processed
independently.

### Alert evaluation failures

The MQTT processor evaluates measurements with a numeric interpreted
value against matching enabled rules. If the threshold check
for a single rule throws an exception, it must not disrupt the
ingestion loop or other rules.

**Per-rule isolation:** Each rule evaluation is wrapped in its own
exception handler. A failing rule is logged and skipped. Other
rules for the same measurement and all subsequent measurements
continue processing normally.

**Rate-limited logging:** A broken rule that fails on every
incoming reading would generate thousands of log entries per day.
Alert evaluation exceptions are rate-limited per rule_id — at most
one log entry per rule per evaluation window (e.g. once per 5
minutes). The log includes the rule_id, the measurement_id, the
exception type, and a brief message.

**Phase 1 limitation:** Alert rule failures are not surfaced to the
user in Phase 1. They remain in the application log. If an operator
creates a misconfigured rule and no events fire, they check the
logs. A future enhancement may add a rule health indicator or
diagnostic event for persistently failing rules.

### Timelapse generation failures

Timelapse rendering runs as a background job, at most one per
camera node at a time (api_endpoints.md — Timelapse). Rendering
can fail for several reasons: FFmpeg process crash, insufficient
memory on the Pi, corrupt source snapshots, or I/O errors.

**Pre-render validation vs. render failure:** Validation errors
before the render starts (not enough snapshots in the requested
range, invalid parameters) are API-level errors — they return 409
or 422 and do not create a render job record. Only failures during
actual rendering produce a `render_status = 'failed'` record.

**After render failure:** The `timelapse_assets` record is set to
`render_status = 'failed'`. Partial output files are cleaned up
(deleted from the filesystem). The failure details are logged in
the application log. The UI shows "Render failed" with a retry
option. Phase 1 does not store error details in the
`timelapse_assets` table — if this proves insufficient, a
`last_error` field can be added later.

**Power loss during render:** Handled by Startup Reconciliation
check 4 (Design Principles) — orphaned temp files are deleted,
stuck `rendering` status is reset to `failed`.

### WebSocket malformed messages

Fully defined in api_endpoints.md — no additional specification
needed. Invalid JSON, missing `action` field, unknown action
values, and non-array `channels` are silently ignored. The hub does
not close the connection for a single invalid message. The
connection is only terminated for structurally abusive behavior
(messages exceeding size limits).

---

**Decisions:**

19. **Ingestion failures isolated at smallest safe unit** — Envelope
    broken → skip message. Single measurement broken → skip that
    measurement, process remaining payload (diagnostics, battery,
    runtime state). Unknown node_id → skip telemetry, but
    onboarding topics are exempt.
20. **Camera fetch runs in a worker** — see [admission and retry limits](#camera-fetch-failures).
21. **Alert evaluation is per-rule isolated** — Exception in one
    rule does not affect other rules or ingestion. Failures are
    rate-limited in logs. Phase 1 does not surface rule health to
    the user — future enhancement.
22. **Error surfacing principle** — Failures are surfaced where the
    user can act. Camera fetch failures, command status, and render
    failures are recorded in SQLite. Protocol and parse errors stay
    in logs. Infrastructure errors that cross an API boundary (503
    responses) are surfaced at the API level.

# Node Detail A4 telemetry/realtime failure boundary (2026-08-09)

Diagnostics and battery history validate node identity in SQLite before
querying InfluxDB. Missing nodes return 404 `node_not_found`; an existing node
with no points returns 200 with an empty array. An unavailable or erroring
InfluxDB query returns 503 `telemetry_unavailable` and is never masked as an
empty history. Invalid range, UTC time range, and resolution inputs return 422
with stable `invalid_range`, `invalid_time_range`, or `invalid_resolution`
codes in the Frozen `errors[]` validation envelope. Raw queries use
`LIMIT 10001` and reject more than 10,000 points with
422 `raw_exceeds_limit`; they never return a silently truncated series.

WebSocket events are post-fact invalidation hints. Diagnostics/battery raw
writes, camera fetch status, technical events, command state, and current Node
snapshot facts remain queryable from their canonical stores after missed
events. No replay buffer is required. Calibration timeout is also reflected on
the active REST session. Reconnect consumers invalidate active Node Detail
queries and reconcile through REST.
