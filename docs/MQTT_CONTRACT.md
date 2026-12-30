# MQTT contract

> **Status: living contract. This document is the MQTT protocol authority.**
>
> It describes what the hub and firmware actually do today. Where another
> document appears to define MQTT topic, QoS or retention behaviour, this one
> wins and the other is to be corrected.
>
> It deliberately does **not** restate every Camera topic payload or HTTP
> route. Specialised contracts own their own payload shapes:
> [`CAMERA_RUNTIME_CONTRACT.md`](CAMERA_RUNTIME_CONTRACT.md) (camera events and
> runtime status fields), [`api_endpoints.md`](api_endpoints.md) (hub HTTP),
> [`FIRMWARE_ALPHA_CONTRACT.md`](FIRMWARE_ALPHA_CONTRACT.md) (flash and
> recovery), [`ARCHITECTURE_HAPPY_PATH.md`](ARCHITECTURE_HAPPY_PATH.md)
> (system-level narrative).

## 1. Topic authority

The root is `nodegarden`. The [ingestion router](../hub/nodegarden/ingestion/router.py)
handles measurement and device traffic. Session negotiation uses a separate
[handler](../hub/nodegarden/ota/session.py) and its own four-segment namespace.

**Provisioned — three segments:**

| Topic | Direction | Meaning |
| --- | --- | --- |
| `nodegarden/{node_id}/{measurement_id}` | node → hub | measurement, error, calibration or bare reading |
| `nodegarden/{node_id}/status` | node → hub | command ack |
| `nodegarden/{node_id}/camera` | node → hub | camera notification |
| `nodegarden/{node_id}/runtime_status` | node → hub | provisioned runtime status |
| `nodegarden/{node_id}/cmd` | hub → node | command delivery |

**Unprovisioned — four segments:**

| Topic | Direction | Meaning |
| --- | --- | --- |
| `nodegarden/unprovisioned/{node_id}/hardware_info` | node → hub | discovery announcement |
| `nodegarden/unprovisioned/{node_id}/status` | node → hub | onboarding ack |
| `nodegarden/unprovisioned/{node_id}/cmd` | hub → node | command delivery before provisioning |

A node subscribes to exactly one `cmd` topic — the one matching its own
provisioning state — and the hub resolves the same choice when delivering
(`commands/delivery.py::_resolve_topic`). The two must agree: a node listening
on the wrong one is stranded, which is the defect
[`FIRMWARE_ALPHA_CONTRACT.md`](FIRMWARE_ALPHA_CONTRACT.md) recovery exists for.

**Session negotiation — four segments:**

| Topic | Direction | Meaning |
| --- | --- | --- |
| `nodegarden/session/{node_id}/hello` | node → hub | Connection, association and firmware evidence |
| `nodegarden/session/{node_id}/grant` | hub → node | Session authority for this connection |

The node subscribes to its grant topic on reconnect. A grant alone does
not authorize an update. See [current OTA behavior](api_endpoints.md#current-ota-behavior).

The Hub requests a persistent broker session (`clean_session=False`) and
[resubscribes](../hub/nodegarden/mqtt/client.py) on each connection.

```
nodegarden/+/+                              all provisioned 3-segment topics
nodegarden/unprovisioned/+/hardware_info    discovery
nodegarden/unprovisioned/+/status           onboarding acks
nodegarden/session/+/hello                  session negotiation
```

## 2. QoS

The four Hub subscriptions, firmware publications, session exchange and
normal Hub command publications use QoS 1. Session messages are non-retained.

There is no QoS 0 or QoS 2 path. Duplicate delivery is therefore possible and
handlers must be idempotent; the camera ingestion path relies on a unique index
over `(node_id, generation_id, capture_id)` rather than on at-most-once
delivery.

## 3. Retained vs non-retained

**Non-retained is the default.** `NgMqtt::publish` and the hub's `publish()`
both default to `retain=False`. Measurements, acks, camera notifications,
runtime status and commands are all non-retained: they are events, and a
replayed stale event would be a lie about the present.

**Exactly one retained topic:** `nodegarden/unprovisioned/{node_id}/hardware_info`.

An unprovisioned node subscribes to its setup commands and announces on
each new connection. It retries after 5 seconds if it cannot queue the
subscription or announcement. After a successful enqueue it refreshes the
retained announcement every 60 seconds while still unprovisioned. Refreshes
reuse the scan for that connection. This lets a late Hub receive the broker's
copy immediately and gives it another chance after a missed database write.

The node keeps at most two unacknowledged discovery reports in the MQTT
outbox, including across reconnects. A full pair delays the next attempt
by 5 seconds. The empty retained message that clears discovery after setup
is exempt from this limit.

Current firmware chooses a `discovery_id` of 16 lowercase hexadecimal
characters once per boot. A repeat from the current boot can update a
pending node's IP. After setup or removal the Hub ignores it. The Hub also
ignores previously accepted IDs for that node, even across registrations,
reinstalls and Hub restarts. A previously unseen boot can still start a
new registration or recovery. This marker grants no authority over commands,
registrations or OTA sessions.

The [Hub database](sqlite_files.md#discovery-boot-history) must have seen
and retained the ID to recognize a delayed report. IDs missing from an old
database or a restored backup cannot be reconstructed.

Upgrade the Hub first. It still accepts older firmware without the field,
which cannot distinguish replays and sends only on connection. Older Hubs
can read the new payload but may treat a refresh as a new registration after
removal or as a reinstall after setup.

That retention is cleared explicitly. On provisioning, the firmware publishes
an **empty retained payload** to the same topic
(`config/config_handler.cpp`: `publishRetained(HardwareInfo::topic(), "")`),
which removes the retained message. A provisioned node must not keep
advertising itself as awaiting onboarding.

## 4. Generation semantics

`node_generation` is carried in the payload, never in the topic. Topics are
stable per node; the generation distinguishes one registration lifetime from
the next.

The hub validates it on arrival: a camera notification is accepted only if it
belongs to the node's active registration generation
(`lifecycle.accepts_generation`), and a mismatch is rejected and logged rather
than stored. Only a valid current-generation event counts as contact evidence.

New and reassociated registrations require the generation. The
[legacy exception](../hub/nodegarden/lifecycle.py) allows an omitted
generation only where `generation_required` is false. Current readings
and [historical queries](influxdb_measurement_design.md#lifecycle-generation-and-legacy-compatibility)
have distinct boundaries. Media ownership is defined in
[`CAMERA_RUNTIME_CONTRACT.md`](CAMERA_RUNTIME_CONTRACT.md).

## 5. `runtime_status`

`nodegarden/{node_id}/runtime_status` carries the provisioned node's live
self-report: its `node_generation`, its IP, and its camera state.

It is published non-retained, only while provisioned and MQTT-connected, and
only once the generation and a usable IP are both known. The firmware
suppresses an unchanged payload, so it is edge-triggered rather than a
heartbeat, and forces a republish on every fresh MQTT connection.

The IP it reports is the authority the hub uses to reach the node's camera. The
hub never accepts a host, port or path from a message — see the camera
contract's target-construction rules.

## 6. Discovery and provisioning

Discovery is the retained `hardware_info` announcement above. The onboarding
exchange then runs over the unprovisioned `cmd`/`status` pair until the node
transitions to provisioned, at which point it clears its retained announcement
and moves to the three-segment topics.

**MQTT is not the provisioning transport for credentials.** A node's WiFi and
MQTT credentials arrive in its NVS partition at flash time, not over MQTT and
not compiled into the application. See
[`RELEASE_SECURITY_CONTRACT.md`](RELEASE_SECURITY_CONTRACT.md) §NVS
provisioning.

## 7. Credential ownership

Broker credentials are not defined here. They are owned by
[`RELEASE_SECURITY_CONTRACT.md`](RELEASE_SECURITY_CONTRACT.md) and
[`DOCKER_COMPOSE.md`](DOCKER_COMPOSE.md). In summary:

* two roles — `node_shared` (`nodegarden_nodes`) and `hub_internal`
  (`nodegarden_hub`)
* canonical plaintext lives in `hub_secrets`; the Mosquitto hash in
  `broker_credentials`; the `password_file` is derived from the plaintext
* `allow_anonymous false`, single authenticated listener on **1883**
* [rotation](../hub/nodegarden/settings/api.py) commits both SQLite
  representations together. File regeneration is best effort after commit
  and repeated by init. Check `password_file_regenerated` separately.
  Mosquitto must restart with the updated file. Changing `node_shared`
  requires reprovisioning existing nodes.

## 8. Commands and acks

A command is delivered by the hub on the node's `cmd` topic and acknowledged by
the node on its `status` topic. The ack handler matches both the 3-segment
(`nodegarden/{node_id}/status`) and 4-segment
(`nodegarden/unprovisioned/{node_id}/status`) forms, so an ack is attributable
regardless of which lifecycle stage the node was in when it answered.

Delivery is driven by a background engine polling SQLite, so the durable record
of a command is the database row, not the MQTT message. Command payload shapes,
retry policy and ack semantics belong to
[`api_endpoints.md`](api_endpoints.md#current-command-support).

Ordinary readings can enter the [firmware buffer](../firmware/src/runtime/scheduler.cpp)
while disconnected. The [RAM buffer](../firmware/src/runtime/publish_buffer.h)
drops the oldest entry at capacity and is lost on reboot. Live calibration
samples are sent only while connected.
Neither a broker acknowledgement nor local buffering proves durable storage
in the Hub. A command reply is matched by node, active registration, type
and `command_id`. The [handler](../hub/nodegarden/commands/ack_handler.py)
ignores duplicate or conflicting ordinary replies to terminal commands.
V1 OTA replies use the provisioned status topic and separate
[admission checks](../hub/nodegarden/ota/admission.py).

## 9. Broker limits

From `config/mosquitto/mosquitto.conf`:

| Setting | Value |
| --- | --- |
| `message_size_limit` | 262144 (256 KiB) |
| `max_queued_messages` | 8000 |
| `max_queued_bytes` | 8388608 (8 MiB) |
| `persistence` | on, autosaved every 60s |

Camera frames are **not** transported over MQTT — the hub fetches them over
HTTP from the node. The 256 KiB limit is a deliberate consequence of that
choice, not a constraint anything currently pushes against.
