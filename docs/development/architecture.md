# How NodeGarden works

An ESP32 node takes readings or pictures near the plants. The local Hub
keeps records, evaluates alert rules and sends configuration changes.
The browser asks the Hub for the latest state of each garden and node.

## How the components communicate

```mermaid
flowchart TD
    S["Sensor<br/>node"] <-->|MQTT| M[Mosquitto]
    C["Camera<br/>node"] <-->|MQTT| M
    C <-->|HTTP| H[FastAPI]
    M <-->|MQTT| H
    H <--> D["SQLite<br/>InfluxDB<br/>Files"]
    H <--> N[nginx]
    N <-->|HTTP and WebSocket| B[Browser]
```

[nginx](../../frontend/nginx.conf) serves the React application and
proxies HTTP requests under `/api/` and WebSocket traffic on `/ws` to
[FastAPI](../../hub/nodegarden/main.py). The browser uses this single
entry point for both stored data and live updates.

Mosquitto routes MQTT messages between nodes and the Hub. Nodes publish
measurements, status and camera notifications. The Hub publishes commands.
For a snapshot, the [camera handler](../../hub/nodegarden/camera/notification_handler.py)
receives a notification and the [fetcher](../../hub/nodegarden/camera/image_fetcher.py)
requests the JPEG from the node over HTTP. For live video the Hub opens
an HTTP stream to the camera and relays it to the browser through nginx.

In [Compose](../../docker-compose.yml), InfluxDB starts first. The
one-shot [initialization service](../../hub/nodegarden/init/__main__.py)
migrates SQLite, seeds reference data, prepares broker access and sets
up InfluxDB. Once initialization succeeds, Mosquitto can start. FastAPI
waits for both InfluxDB and Mosquitto to be healthy. nginx waits for the
[API health check](../dev/local-stack.md#health-check).

## Follow a reservoir pH reading

1. **Sample.** The [universal firmware](../../firmware/src/main.cpp) uses
   the provisioned board profile and saved configuration to select devices
   and intervals. The [scheduler](../../firmware/src/runtime/scheduler.cpp)
   calls the [analog driver](../../firmware/src/drivers/analog_driver.cpp).
   Without calibration, the probe can report a raw signal without a pH value.
2. **Publish.** The node publishes ordinary readings to
   `nodegarden/{node_id}/{measurement_id}` or buffers them while offline.
   The Hub's [MQTT client](../../hub/nodegarden/mqtt/client.py) passes
   messages to registered handlers. The [ingestion router](../../hub/nodegarden/ingestion/router.py)
   separates measurement topics from status and camera traffic.
3. **Record and evaluate.** The [processor](../../hub/nodegarden/ingestion/processor.py)
   checks that the reading belongs to the active registration, then
   updates runtime facts in SQLite. For a measurement it attempts a
   synchronous InfluxDB write, schedules a `sensor_reading` event and
   calls the [alert evaluator](../../hub/nodegarden/alerts/evaluator.py) for
   an interpreted numeric value. Raw counts never trigger a pH rule.
4. **Refresh the screen.** The [Hub](../../hub/nodegarden/ws/events.py)
   sends reading events to subscribers on `data:{node_id}`. The
   [WebSocket provider](../../frontend/src/providers/WebSocketProvider.tsx)
   dispatches them to listeners and maps them to
   [React Query keys](../../frontend/src/providers/wsEventMap.ts).
   [Invalidation](../../frontend/src/providers/queryInvalidation.ts) marks
   affected data stale and can group rapid changes into one refresh.
   Active queries can then fetch fresh data over HTTP.

> [!IMPORTANT]
> A live event or an alert can still occur after an InfluxDB write fails.
> WebSocket delivery is asynchronous. If a chart misses a point, compare
> the node, measurement and time in the HTTP response with the Hub's write
> result before investigating the chart.

**Current readings** come from the [measurement inventory](../../hub/nodegarden/api/nodes.py).
It combines channels from the applied configuration with recent samples,
errors and freshness. A channel can exist before its first reading.

**History** comes from [`GET /api/data/sensors`](../../hub/nodegarden/api/data.py).
The [chart](../../frontend/src/features/nodes/ReadingsTab.tsx) requests
a [time window](../../frontend/src/hooks/useSensorData.ts) of individual
samples or 15-minute aggregates.

**Hardware** uses [`GET /api/fleet`](../../hub/nodegarden/api/fleet.py).
The [Fleet client](../../frontend/src/api/fleet.ts) reads the Hub's
assessment of setup and operational issues separately from garden health.

## Follow a configuration change

Consider changing **Reading frequency** in a node's **Configuration**.

1. The [editor](../../frontend/src/features/nodes/useConfiguration.ts)
   submits the edited configuration for validation, then requests the
   change. It includes the registration and the applied and desired
   versions it started from.
2. The [Hub](../../hub/nodegarden/onboarding/api.py) checks that base
   again and validates the settings. For a changed configuration it saves
   the revision, desired version and pending command together in SQLite.
   An identical request can return existing state.
3. The [delivery worker](../../hub/nodegarden/commands/delivery.py) waits
   for node contact and a broker connection. An unresolved firmware
   update can hold the command. After publication, `pending_ack` means
   the Hub is waiting for the node's reply.
4. The [node](../../firmware/src/config/config_handler.cpp) validates and
   saves the configuration. For this edit it acknowledges the save before
   restarting to use it. The [Hub](../../hub/nodegarden/commands/ack_handler.py)
   matches the acknowledgement to the sent command and registration.
   It records the applied version and reports `in_sync` if that version
   is still desired. Rejection leaves the previous applied version in place.

An accepted request can still be waiting for delivery. Check the applied
version and a fresh reading at the new interval. First setup
also has a [separate confirmation path](../../hub/nodegarden/commands/finalize.py)
for a previously sent configuration reported by a verified live session.

## Where state lives

Paths below are relative to `NODEGARDEN_BASE` on the Compose host.

| Store | Responsibility |
| --- | --- |
| [SQLite](../../hub/nodegarden/init/migrations/) · `data/sqlite` | Registrations, runtime state, configuration revisions, commands, alert rules and episodes, manual Journal entries and media records. |
| [InfluxDB](../influxdb_measurement_design.md) · `data/influxdb` | Sampled time series and aggregates used for latest readings and history. |
| [Camera files](../../hub/nodegarden/camera/) | Snapshots in `data/snapshots` and rendered videos in `data/timelapse`. |
| [Firmware store](../../hub/nodegarden/ota/firmware_store.py) · `data/firmware` | Firmware artifacts and their metadata. The Hub tracks individual update operations in SQLite. |

The [Journal](../../hub/nodegarden/api/journal.py) combines manual entries
with alert history. Look for the underlying episode when an alert is missing.

## Where to start a change

| Task | Start here |
| --- | --- |
| Add a sensor | [Drivers](../../firmware/src/drivers/), [recipes](../SENSOR_RECIPE_CONTRACT.md) and [wiring planner](../WIRING_PLANNER.md) |
| Trace missing data | [MQTT contract](../MQTT_CONTRACT.md), [ingestion](../../hub/nodegarden/ingestion/) and [inventory](../../hub/nodegarden/liveness/inventory.py) |
| Inspect an endpoint | [Registered routes](../../hub/nodegarden/main.py) and [HTTP reference](../api_endpoints.md) |
| Change a screen | [Frontend checks](../../frontend/README.md), [routes](../../frontend/src/app/routes.tsx) and [screen contracts](../frontend/README.md) |
| Investigate alerts | [Assessment](../../hub/nodegarden/assessment.py) and [alert lifecycle](../frontend/ALERT_LIFECYCLE_CONTRACT.md) |
| Diagnose a camera | [Camera runtime](../CAMERA_RUNTIME_CONTRACT.md) and [stream proxy](../../hub/nodegarden/camera/stream.py) |
| Trace a firmware update | [USB installation](../../hub/nodegarden/flash/), [wireless eligibility](../OTA_HUB_PRODUCT_INTEGRATION.md#1-what-changed) and [operation results](../../hub/nodegarden/ota/operations.py) |

USB installation writes firmware and provisions a board. For a controlled
over-the-air update, the Hub checks eligibility and coordinates over MQTT.
The node [downloads the firmware](../../firmware/src/ota/http_get.cpp)
over HTTP. Check the confirmed outcome for each node separately.

## Work without a live installation

- Start with [focused tests](../dev/local-stack.md#start-with-a-focused-test)
  or [frontend checks](../../frontend/README.md). The [design gallery](../../frontend/src/design-system/README.md)
  documents reference work and reuse boundaries.
- [Explore](../../frontend/src/app/App.tsx) loads built-in, read-only
  examples separately from the installed application's queries and
  WebSocket connection.
- For integration work, use an [isolated stack](../dev/local-stack.md#before-starting-compose).
  The [simulator](../dev/local-stack.md#simulate-nodes) sends real MQTT
  traffic. The [liveness tests](../dev/frontend-demo-dataset.md#hub-tests)
  use a temporary SQLite database and synthetic node profiles.
- Keep supervised Alpha installations separate. Physical qualification
  requires the [assigned setup and checks](../README.md#qualifying-an-image).

[Documentation](../README.md) · [Local development](../dev/local-stack.md) · [Contributing](../../CONTRIBUTING.md)
