# Camera runtime contract

**Status: WIRED CAMERA — FROZEN ALPHA.**

Every physical gate passed on reference hardware on 2026-08-20; the board, the
measurements and the limits of that evidence are in §23. The one defect that
held the freeze open — media from earlier generations becoming unreachable and
unaccounted after a reinstall while still occupying disk — is resolved by the
media ownership model in §24, and the Garden Detail capability
misclassification found on the same bench is fixed. The ESP32 release artifact
has been re-stamped from a clean worktree so a fresh install seeds a
camera-capable firmware, and ESP32-CAM is offered in Standard Flash as a
camera-oriented board.

No physical re-test was required for the freeze: nothing in the firmware or in
the capture path changed after acceptance. The release binary is the same
source, rebuilt so its compiled build hash names the commit it came from.

What this freeze does **not** claim: multi-board qualification, a 24-hour soak,
any performance guarantee, battery support, camera plus sensors, microSD, any
on-device AI, or multi-viewer fanout. The scope is the wired Camera Alpha, on
one reference board, exactly as measured in §23.

This is the living contract for how a NodeGarden node produces camera
evidence. It describes what the firmware actually does today, and it is
deliberately explicit about the line between what has been *proved in
software* and what still needs a physical board.

This document was written before any ESP32-CAM existed, and that split still
shapes it: claims about pin mapping, state machines, scheduling, identity,
caching, HTTP shapes and MQTT shapes are executed by host tests against the
shipping implementation, and everything about a real sensor was once marked
HARDWARE-PENDING.

That second half is now settled. An AI-Thinker ESP32-CAM has been accepted on
the bench — see §23 for what was measured, and for what is still unmeasured
rather than merely unmentioned.

Related: [`FIRMWARE_ALPHA_CONTRACT.md`](FIRMWARE_ALPHA_CONTRACT.md) (flash and
recovery, frozen), [`frontend/NODE_DETAIL_CONTRACT.md`](frontend/NODE_DETAIL_CONTRACT.md)
(the Camera surface), [`api_endpoints.md`](api_endpoints.md) (hub routes).

---

## 1. Reference hardware

Closed Alpha targets exactly one camera class:

| | |
|---|---|
| Module | AI-Thinker-style ESP32-CAM |
| MCU | classic ESP32 |
| Sensor | OV2640 |
| PSRAM | **required** |
| Power | stable wired 5 V |
| Flashing | external USB-UART |
| Role | **camera only** |

A camera node runs no sensors. The ESP32-CAM's ten exposed GPIOs are almost
entirely claimed by the camera bus, the microSD slot, the console and the
strapping pins, so `standard_planning.enabled` stays `false` for this board and
the Standard planner refuses it. Camera **plus** sensors is post-Alpha work.

ESP32-CAM is offered in the Standard flash picker, as a deliberate revision of
the Flash/Recovery contract made after real hardware acceptance. It appears as
a camera-oriented board carrying an explicit "Camera only" role, flashes the
same universal binary and provisions the same Wi-Fi/Hub NVS keys as any other
board. It is never presented as a general-purpose sensor node, and no camera
GPIO reaches the UI or the provisioned NVS.

---

## 2. Three different truths

The single most important rule in this document. A camera has three separate
facts about it, and collapsing them into one `has_camera` boolean is what made
the hub record `camera: false` for an actual ESP32-CAM.

| Truth | Authority | Means |
|---|---|---|
| **Design capability** | `BoardProfile` (`boards/catalog.py`) | this board design *can host* a camera |
| **Intent** | applied config (`camera` object present) | a camera is *configured* for this node |
| **Runtime state** | provisioned `runtime_status.camera` | a camera *actually initialised*, or did not |

Only the third may enable a capture. A board id alone never means a working
camera, and a stored snapshot never means a currently available one.

---

## 3. Integrated camera BoardProfile

Two kinds of pin fact are kept apart:

```
EXPOSED GPIO            a pin on the header.
                        Lives in BoardProfile.pins.
                        The planner may allocate it, the API ships it,
                        React draws it.

INTEGRATED CAMERA BUS   factory wiring inside the module, between the
                        ESP32 and the image sensor.
                        Lives in BoardProfile.camera, and nowhere else.
                        No user ever wires it.
```

The camera block is:

```python
camera = {
    "driver_family":  "esp32_ov2640",
    "sensor":         "OV2640",
    "requires_psram": True,
    "pin_map":        {pwdn, reset, xclk, siod, sioc,
                       d7..d0, vsync, href, pclk},
    "flash_led_gpio": 4,
    "source":         "<where these numbers came from>",
}
```

It is **not** seeded into `board_profiles`, **not** projected by the board API,
and **not** present in `preferred_resources`. Nothing downstream of the catalog
can allocate, display or edit these numbers.

Where a camera signal also surfaces on the header — GPIO0 carries XCLK *and*
the BOOT strap on this module — the exposed pin carries its own `camera_bus`
restriction at `HARD` severity, so it is refused in every mode. The bus mapping
and the pin refusal are two separate statements and both are true.

`reset` is `-1` (`CAMERA_PIN_UNUSED`): the AI-Thinker ties it internally. Stated
explicitly rather than omitted, so "not wired" and "nobody established this"
stay distinguishable.

---

## 4. Pin source and generation

The sixteen camera GPIO numbers cannot be read off a silkscreen or measured
from the hub, so their provenance is recorded with them. They were taken from
the `CAMERA_MODEL_AI_THINKER` branch of:

```
framework-arduinoespressif32 3.20017.241212+sha.dcc1105b
libraries/ESP32/examples/Camera/CameraWebServer/camera_pins.h
```

— the mapping Espressif ships with the exact Arduino core this firmware links
against. Espressif's `Y2..Y9` naming is the sensor's `d0..d7` in
`esp_camera_config` order (Y2 is the least significant bit); that translation is
done once, in the catalog.

Copying it made **NodeGarden's catalog the authority**. The example file is a
provenance record, not a runtime dependency — nothing reads it again.

The firmware does not restate the mapping. It is generated:

```
hub/nodegarden/boards/catalog.py          ← the one place to edit
  └─ scripts/render_camera_board_profile.py
       └─ firmware/src/core/camera_board_profile.h   (generated, committed)
```

`hub/tests/test_camera_board_authority.py` re-renders the header and fails if
the checked-in text differs, and separately parses the generated C++ table back
out and compares it fact by fact against the catalog. Neither test restates a
pin number: comparing both copies against a third copy in a test proves only
that the test agrees with itself.

Regenerate with `python scripts/render_camera_board_profile.py`.

---

## 5. Runtime camera state

Published at discovery/recovery time in `hardware_info.camera`, then while
provisioned in the generation-bound `runtime_status.camera`. Three public
states, deliberately:

| State | Meaning |
|---|---|
| `not_supported` | this board hosts no camera; nothing was attempted |
| `ready` | initialised; captures may be scheduled and served |
| `failed` | a camera was expected here and could not be brought up |

`initializing` exists internally and is never published — the bounded init
attempt finishes before the first `hardware_info` goes out, so a hub that saw
it would have to invent a policy for a state that always resolves.

### Failure codes

The public state stays `failed`; the reason is a bounded, stable code:

| `failure_code` | Cause |
|---|---|
| `psram_required` | the board declares a camera and runtime PSRAM is absent |
| `sensor_not_detected` | the bus works, no sensor answered (cable, module) |
| `driver_init_failed` | the driver refused for some other reason |
| `unsupported_profile` | asked to initialise a board with no camera mapping |

Raw `esp_err_t` values stay in the technical log. They are never product
strings: `0x105` is not an answer to "what should I do now".

### Payload

```json
"camera": { "state": "ready",         "sensor": "OV2640", "failure_code": null }
"camera": { "state": "not_supported", "sensor": null,     "failure_code": null }
"camera": { "state": "failed",        "sensor": "OV2640", "failure_code": "sensor_not_detected" }
```

A failed camera still names the sensor it *expected*. "No OV2640 detected" tells
someone which cable to reseat; "no camera" does not.

`psram_size` is **not** repeated inside the camera object. `hardware_info`
already reports it at the top level, and a fact with two homes can disagree.

---

## 6. Initialisation lifecycle

A camera-capable board initialises its camera **during normal startup, before
any camera config exists** (`CameraRuntime::begin()` in `setup()`, immediately
after the board profile resolves).

That is deliberate. Whether an OV2640 answers is a hardware fact, and the hub
needs it in the very first `hardware_info` so onboarding can tell a working
camera node from a broken one *before* asking anyone to configure it. Applied
config controls camera *behaviour*; it must not gate whether hardware existence
can be reported.

A board whose profile declares no camera returns immediately — no driver call,
no pin touched, no byte of PSRAM assumed.

### PSRAM

For the reference camera, PSRAM is **required**, and the check uses the
**runtime** fact (`ESP.getPsramSize()`), not the board profile's declaration: a
module sold as PSRAM-fitted can arrive without it.

The check runs **before** `esp_camera_init()`. Without PSRAM the state becomes
`failed` / `psram_required` and the driver is never initialised at all. Alpha
does not silently fall back to a low-memory camera mode nobody qualified.

---

## 7. Failure isolation

A camera failure must never take the node with it. Guaranteed today:

- MQTT, config commands, ACKs and the reboot/recovery lifecycle are untouched.
- Sensor measurement on non-camera boards is untouched.
- No reboot, no watchdog trip, no offline mark.
- The scheduler stops, and `/capture` answers `503 camera_not_ready`.

A node whose camera failed is still a fully functioning node. Conversely, a node
being online never implies its camera works.

**Repeat-failure policy (software, conservative):** one failed capture is a
glitch and changes nothing. Three consecutive failures move the state to
`failed` / `sensor_not_detected` and stop the scheduler, because continuing to
advertise `ready` would have the hub retrying a node that cannot produce a
frame. The camera is not automatically re-initialised. The threshold is a
software choice; the right value is a **HARDWARE-PENDING** measurement.

---

## 8. Config consumption

The firmware has validated and stored the `camera` object since the config
step. What it never did was *read* it. It does now.

| Field | Behaviour |
|---|---|
| `camera` object present | this IS the enable flag; there is no separate toggle |
| `snapshot_interval` | seconds → the scheduler's period |
| `snapshot_resolution` | applied to the sensor |
| `stream_resolution` | applied to the sensor while a live view is open, and put back on release |
| `storage_mode` | preserved; never routes a capture anywhere |

The scheduler runs only when **all** of: state is `ready`, a camera object
exists, and the config is operationally valid (a usable interval). A camera
object with no interval is intent without a schedule, and running it at an
invented cadence would be the node making up product behaviour.

### Hot-apply

- interval changed → applies from now; an in-flight capture is never interrupted
- snapshot resolution changed → a **sensor setter**, not a re-init
- camera config removed → scheduler stops; the camera stays initialised and
  `hardware_info` keeps reporting `ready`
- camera config added → scheduler starts, but only if the runtime is `ready`

Re-running `esp_camera_init()` for a resolution change risks not getting the
camera back, and a snapshot size is not a hardware fact.

`CameraService` applies all of the above without a reboot and is host-tested
for it. Note where the node's *current* reconfig path actually goes, though:
a config delivered to a provisioned node makes `ConfigHandler` ACK with
`restart: true` and reboot (`config_handler.cpp`) — the same path the
measurement scheduler has always taken. So in practice a camera reconfiguration
today takes effect after that restart, and the hot-apply capability is what
stops a future in-place reconfig from needing new camera code.

### Storage mode

Wired Alpha has **one** storage product: the hub fetches over HTTP. Historical
configs may carry `hub`, `sd` or `both`. All three parse; none of them route a
capture anywhere else, because there is no SD path to route it to. A non-`hub`
value is logged once.

**Pass 2/3 owe:** normalising legacy `sd`/`both` values in the hub and the
onboarding UI so they stop being offered as working configuration.

### Resolutions

Alpha snapshot sizes are **VGA** and **SVGA**, SVGA the default. Live is
**QVGA** and **VGA**, VGA the default.

Both defaults are now what the product actually offers. Onboarding previously
defaulted snapshots to **UXGA** and attached a frame-rate range to each live
option ("~10-15 FPS" and similar); no such rate has ever been measured on an
ESP32-CAM, so those numbers were invented and are gone. UXGA still parses
because existing configs carry it, and is shown as a kept legacy value in the
settings editor rather than silently rewritten.

`uxga` parses, because existing configs carry it (the onboarding wizard still
defaults to it) and refusing a config the hub considers valid would break a
correctly configured node. It stays **ADVANCED / HARDWARE-PENDING** and makes no
frame-rate or file-size promise. Any other value (`sxga`, `wxga`, something
future) falls back to the default and logs — a camera that stops working
because the hub added a frame size would be worse than one running at 800×600.

### JPEG quality

**One** conservative firmware constant: `Camera::JPEG_QUALITY = 12`
(`camera_service.h`). esp_camera's scale is inverted — lower is better quality
and a larger file — and 12 is the middle of the usable band.

It is deliberately **not** a config field. Exposing it would ask users to tune a
number whose effect nobody has measured on real hardware. Revisit it against
measured file sizes and capture latency once a board exists; it is one constant
in one place for exactly that reason.

---

## 9. Snapshot scheduler

**The firmware is the only periodic snapshot authority.** The hub reacts to a
camera event; it must never run a duplicate timer.

- monotonic (`millis()`-based), never dependent on wall-clock corrections
- wrap-safe across the ~49-day `millis()` rollover
- advances from the previous due point, so cadence does not drift
- a late tick captures **once**, then re-arms from now — never a catch-up burst
- captures never overlap; the camera is released between them
- at most **one** pending due capture, ever

MQTT being unavailable does not stop the schedule — the camera keeps proving it
works — but the announcement is dropped rather than replayed. The cached frame
then blocks the next due capture until it expires, so a broker outage costs at
most **one** uncollected frame and never a growing queue.

---

## 10. Capture identity

Every scheduled capture gets a unique, boot-scoped id:

```
<boot_id>:<counter>      e.g.  8f3a1c7d:12
```

- `boot_id` is 8 hex digits from `esp_random()`, drawn once per boot
- `counter` is a monotonic `uint32`, starting at 1 (0 is never issued, so
  "nothing captured yet" cannot be confused with "the first capture")
- alphabet is `[0-9a-f:]` only — safe as a URL query value, as MQTT JSON, and
  (after the hub's own sanitisation) as part of a filename, with no escaping

**Deliberately not timestamp-based.** A node publishes captures long before NTP
syncs, and two boots inside the same second are ordinary after a reboot loop — a
wall-clock id would collide exactly when the node is least stable.

Why this exists at all: without correlation the hub's only request is "give me
whatever you have now", so a periodic capture landing between the notification
and the fetch gets stored under the earlier notification's record. The image is
real, the row is wrong, and nothing reports a problem.

---

## 11. Frame ownership

**Every framebuffer acquired from the driver is released exactly once.** This is
a hard invariant, not a convention. `esp_camera` hands out pointers into a fixed
pool: fail to return one and the next capture blocks forever; return one twice
and the pool corrupts.

It is enforced structurally by `Camera::FrameGuard`, an RAII owner that releases
on every exit path — the empty-frame branch, the cache-store failure, the
oversized-frame refusal, the success path. Host tests assert it by counting:
the fake driver tracks every frame issued and returned and reports leaks,
double releases and foreign releases.

---

## 12. Capture cache

A completed capture is **copied** out of the framebuffer, which is then returned
immediately.

The obvious alternative — hold the framebuffer until the hub collects it — means
pinning a pool buffer across an MQTT round trip, hub worker admission, a TCP
connect and bounded fetch retries, during which the camera cannot
take another frame and a hub that never returns wedges the node until reboot.

| Property | Value |
|---|---|
| Slots | **one**, always |
| Retention | `CACHE_TTL_MS` = **120 s** |
| Max frame | `CACHE_MAX_BYTES` = 512 KiB |
| Backing memory | PSRAM on camera hardware, heap on host |

The hub uses at most three attempts with 0/1/3-second scheduling and a 10-second
request timeout (`hub/nodegarden/camera/image_fetcher.py`). The resulting retry
window remains comfortably inside 120 seconds while leaving room for broker and
worker scheduling. Deterministic 4xx, identity, size, MIME and JPEG failures are
not retried.

**Coalescing.** While an announced capture is still cached and uncollected,
every later due tick sets one pending flag and captures nothing. When the frame
is served (or expires), exactly **one** overdue capture runs. Memory is bounded
by construction: the worst case is one cached JPEG.

---

## 13. Camera ownership and arbitration

One logical owner at a time: `NONE`, `CAPTURE`, `STREAM`.

Both owners are real as of Pass 3. The frozen rule:

```
stream owns camera
  → a due periodic capture coalesces, once
  → repeated due ticks build no queue
  → stream released
  → exactly one overdue snapshot runs
```

A lease is never granted while the camera is not `ready`, and releasing under
the wrong owner is a no-op.

`requestStream()` is **strictly exclusive**, where `acquire()` is re-entrant
for its own owner. That difference is the point: re-entrancy is right for a
capture re-entering its own critical section and exactly wrong for a second
viewer, who must be refused rather than silently joined to the first one's
socket. It is the only door to a live session, so the HTTP layer never grows a
camera lock of its own to disagree with.

---

## 14. `/capture`

The node's operational HTTP service. Port 80.

### Port ownership

The firmware already runs a `WebServer` on port 80: the captive portal that
recovers WiFi credentials. Two listeners on one port produce no error anybody
sees — the second bind fails and that server is silently dead until reboot. So
ownership is a stated rule (`camera_port_owner.h`), evaluated every loop:

| Portal | WiFi | Camera | Owner |
|---|---|---|---|
| active | any | any | **captive portal** |
| down | connected | `ready` | **camera HTTP** |
| down | anything else | any | nobody |

The portal always wins: it is how a user rescues a node from a bad network, and
a camera endpoint is worthless on a node nobody can reach. A node dropping into
recovery releases the port before the portal wants it. A node with no usable
camera never opens the port at all.

### Success

```
GET /capture?capture_id=<id>

200 OK
Content-Type: image/jpeg
Content-Length: <exact bytes>
X-NodeGarden-Capture-Id: <id>

<one complete cached JPEG>
```

The endpoint returns **the frame that id names, or an error**. It never
substitutes a newer capture — that substitution is the entire reason correlation
exists.

### Failures

Small JSON, stable machine code, nothing internal disclosed:

| Status | Body | When |
|---|---|---|
| 400 | `{"error":"malformed_capture_id"}` | wrong shape — refused before any lookup |
| 404 | `{"error":"unknown_capture_id"}` | never issued, or already replaced |
| 404 | `{"error":"capture_expired"}` | issued, TTL passed |
| 404 | `{"error":"no_capture_available"}` | ready, nothing captured yet |
| 409 | `{"error":"camera_busy"}` | another owner holds the camera |
| 503 | `{"error":"camera_not_ready"}` | camera runtime is not `ready` |
| 500 | `{"error":"capture_service_failed"}` | internal failure |

"Malformed" and "unknown" are separate answers to the caller and are not merged;
`/capture?capture_id=../../etc/passwd` is a 400 that never touches the cache.

### Plain `GET /capture`

Returns the **current cached frame**, for technical diagnostics. It **never
creates a capture** — a second way to produce a product frame would give the hub
two capture semantics and no way to tell the resulting images apart. With
nothing cached it answers honestly (404/503).

The correlated form is the product contract.

---

## 14b. `/stream`

The live view, on the same operational HTTP service, on the same port 80,
under the same port-ownership rule. No second server is started.

### Wire contract

```
GET /stream

200 OK
Content-Type: multipart/x-mixed-replace; boundary=frame
Cache-Control: no-store
Connection: close

--frame\r\n
Content-Type: image/jpeg\r\n
Content-Length: <exact>\r\n
\r\n
<JPEG bytes>\r\n
--frame\r\n
...
```

Exact CRLF throughout. A stray bare LF is a stream some decoders accept and
others silently drop frames from. Content-Length is exact on every part,
because a reader that has to hunt for the next boundary instead of counting
bytes cannot tell a slow frame from a truncated one.

### Failures

| Status | Body | When |
|---|---|---|
| 409 | `{"error":"stream_in_use"}` | a viewer already holds the camera |
| 409 | `{"error":"camera_busy"}` | a scheduled capture holds it this moment |
| 503 | `{"error":"camera_not_ready"}` | the camera runtime is not `ready` |

`stream_in_use` and `camera_busy` are deliberately separate. One is a product
state with an obvious retry; the other is the mirror image of `/capture`'s own
busy answer. Collapsing them would make "someone else is watching" read like a
camera problem.

### One frame per main-loop pass

The socket is **detached** from the `WebServer` and pumped from the main loop,
one frame per iteration.

This is not an optimisation. `WebServer` drops its client by assignment rather
than `stop()`, and `WiFiClient` holds its file descriptor in a `shared_ptr`, so
a copy taken in the handler keeps the connection open after the handler
returns. A handler that instead looped until the viewer left would hold the
main loop for minutes — and `NgMqtt::loop()`, config delivery and the
measurement scheduler all run from it. A node that stops answering its broker
because someone is watching it is not a live view, it is an outage.

Requests are still served while streaming, which is how a second viewer gets a
prompt 409 rather than a connection that hangs in the accept backlog.

### Framebuffer ownership

`FrameGuard` scopes each frame inside the pump, so a viewer vanishing between
the part header and the JPEG returns the buffer on the way out. Host tests
assert it by counting frames issued and returned, including on write failure,
disconnect, camera loss and session shutdown.

### Failure policy

A single failed frame is a glitch and the session survives it. Three
consecutive failures move the camera to `failed` / `sensor_not_detected` under
the same repeated-failure rule a scheduled capture uses — one policy, one
counter — and the session then ends honestly as `camera_lost`. No reboot, no
watchdog trip, no offline mark, MQTT untouched.

### Live resolution

Opening a stream applies the configured `stream_resolution`; closing it puts
`snapshot_resolution` back, so a scheduled capture can never start at the live
frame size. A sensor that refuses the change still gets a stream, at whatever
size it is already set to — honest, and still a picture.

### Concurrency with snapshots

The frozen rule, executed rather than described: fifty due ticks during a live
view coalesce into **one** pending capture, and closing the stream runs exactly
**one** overdue snapshot. No queue, no catch-up burst. A capture already cached
and uncollected stays retrievable throughout.

---

## 15. Camera MQTT event

Topic: `nodegarden/{node_id}/camera` — the hub's existing camera topic, through
the existing MQTT client. No second client, no new topic.

This section owns the camera **payload shape**. The topic grammar, QoS and
retention rules it sits inside are owned by
[`MQTT_CONTRACT.md`](MQTT_CONTRACT.md).

```json
{
  "capture_id": "0badf00d:3",
  "snapshot_resolution": "svga",
  "node_generation": "gen_7",
  "ts": 1755500000
}
```

**Notify then pull.** The payload never carries JPEG bytes, never a URL, never a
path.

Field notes, all of them following existing repository vocabulary rather than
inventing a parallel one:

- **`snapshot_resolution`** — the name the hub's reader already uses
  (`image_fetcher.py`), not a new word for the same fact.
- **`node_generation`** — the same key measurements, ACKs and lifecycle
  messages carry, and the key `lifecycle.accepts_generation()` actually reads. A
  differently-named generation would be treated as absent and fail closed on a
  strict registration. This is what stops a frame captured before a reinstall
  being presented as current evidence.
- **`ts` / `time_relative`** — the firmware's one clock authority is TimeSync
  (NTP against the hub), and every measurement already expresses it this way:
  absolute epoch seconds once synced, otherwise seconds-since-boot with
  `"time_relative": true`. No ISO `captured_at` is fabricated. **While
  `time_relative` is true, the hub's receive time remains authoritative.**

`ip`, if sent by older firmware, is ignored. A Camera event cannot choose a
URL, scheme, host, port or path. The accepted provisioned Runtime Status is the
only network-address authority.

### Provisioned Runtime Status

Topic: `nodegarden/{node_id}/runtime_status`.

```json
{
  "node_generation": "gen_7",
  "ip": "192.168.8.42",
  "camera": {
    "state": "ready",
    "sensor": "OV2640",
    "failure_code": null
  }
}
```

Firmware publishes this complete normalized state after entering normal
provisioned runtime, after MQTT reconnect, when its assigned IPv4 changes, and
when Camera state changes. Identical state is deduplicated. Runtime Status is
valid contact evidence, but is not a periodic heartbeat.

The Hub accepts it only for an existing, active, provisioned Node whose
`node_generation` matches. It updates the existing runtime row and never
creates a Node, generation, config revision or recovery transition.
`nodegarden/unprovisioned/{node_id}/hardware_info` remains exclusively
discovery/reinstall evidence.

---

## 16. Non-camera boards

DevKit30, DevKit38 and FireBeetle are unaffected, and this is enforced rather
than assumed:

- no camera initialisation, ever — the driver is not called at all
- no camera HTTP service, no port opened
- no camera scheduler, no capture, even with a camera config applied
- `hardware_info.camera.state` is `not_supported`
- no PSRAM requirement is introduced
- no pin, restriction or preferred resource changed
- same binary, same environment, same behaviour

---

## 17. Pass 2 Hub ingestion contract

### HISTORICAL PASS-2 STATE — SUPERSEDED

> **This block describes the state of the world during Pass 2 and is retained
> as history. It is NOT current contract truth.** Every claim in it has since
> been overtaken. For the current position see the status banner at the top of
> this document, §23 (hardware acceptance) and §24 (media ownership); for the
> release/build rules see
> [`RELEASE_SECURITY_CONTRACT.md`](RELEASE_SECURITY_CONTRACT.md).
>
> Current truth, point by point:
>
> | Pass-2 statement | Current truth |
> | --- | --- |
> | the release still holds the pre-camera build | the tracked release is camera-capable and re-stamped from a clean worktree |
> | the post-build step rewrites the release on every build | only `env:esp32-node-release` exports; an ordinary development build exports nothing |
> | ESP32-CAM is hidden from Standard Flash | ESP32-CAM is offered in Standard Flash as a camera-oriented board |
> | no camera build has passed hardware acceptance | accepted on reference hardware 2026-08-20 (§23) |

*Retained verbatim as Pass-2 history:*

> `hub/firmware_targets/esp32/release/` still holds the pre-camera build. The
> PlatformIO post-build step rewrites it on every build, and it was restored from
> HEAD after each measurement here on purpose: the released artifact is what the
> hub flashes onto nodes, ESP32-CAM is still hidden from Standard flash, and no
> camera build has passed hardware acceptance. Re-stamping the frozen
> Flash/Recovery release is a deliberate act for its own pass, not a side effect
> of camera code.

### Pass 2 Hub ingestion contract (current)

The Hub constructs exactly
`http://<accepted-runtime-ip>/capture?capture_id=<encoded-id>` on fixed Camera
port 80. It accepts only normalized private IPv4 targets and rejects invalid,
public, unspecified, loopback, link-local, multicast and reserved addresses.
It never follows redirects. Container routing is not treated as LAN subnet
authority; exact local-interface/subnet matching remains a Closed-Alpha
deployment limitation.

`capture_id` must be canonical `<8 lower-case hex>:<uint32 1..4294967295>` and
is unique in SQLite by `(node_id, generation_id, capture_id)`. The response must
be 200 `image/jpeg` and return an exact matching
`X-NodeGarden-Capture-Id`. A declared or actual body over 2 MiB is refused.
Reads occur in 64 KiB chunks. Structural JPEG validation checks marker lengths,
quantization/frame/scan structure, entropy marker escaping and terminal EOI.

The body streams to a random `.partial` beside the final path while SHA-256 is
computed. After validation and `fsync`, it is atomically renamed to a filename
derived from safe UTC time plus a hash of Node/generation/capture identity. The
DB becomes `stored` only after rename; a DB finalization failure removes the new
final file. Validation/fetch/rename failures remove the partial. Startup removes
only owned `.partial`/`.tmp` suffixes.

Execution uses four global workers with one active fetch per Node and no
per-Node queue. Duplicate active events and distinct events arriving behind an
active capture are dropped; a late duplicate is stopped by the unique index.
Different Nodes may use the worker bound concurrently. Process restart loses
in-memory work honestly: pending rows remain pending and no partial final JPEG
is presented as stored.

Stable final failures include `fetch_timeout`, `connection_failed`,
`http_error`, `content_type_invalid`, `capture_id_mismatch`, `too_large`,
`jpeg_invalid`, `storage_failed`, `runtime_ip_unavailable`, `unsafe_target` and
`registration_ended`. `snapshot_fetch_failed` is emitted once after retries;
`snapshot_available` only after both final file and stored metadata exist.

---

## 17b. Pass 3 Hub live-stream contract

**One upstream per Node**, held by a lock-protected lease released in `finally`
on every path: normal end, upstream failure, browser cancellation, timeout and
exception. **Per Node, not global** — two cameras in two gardens may both be
watched; one camera cannot serve two viewers. The previous documentation
claimed viewers shared one upstream. They did not: two tabs opened two streams
against hardware that serves one.

The target is built from persisted runtime truth alone — fixed port 80, fixed
path, no host/port/path parameter anywhere in the live path — and redirects are
refused rather than followed.

Status, content type and boundary are validated **before the response starts**,
which is the last moment an honest status code is available. A single JPEG, a
JSON error, a captive-portal HTML page and a 302 all arrive as a valid 200 and
none of them is a live view.

Two timeouts, answering different questions: a connect/header bound and a
frame-stall bound. There is deliberately **no maximum session length**.

Relaying is incremental via `read1()`. `read()` on a buffered response blocks
until it has the whole chunk, which held every frame smaller than the chunk
size hostage to the next ones and discarded the buffer if the stall timeout
fired first.

Failures are a bounded taxonomy — `camera_not_ready`, `node_unreachable`,
`stream_in_use`, `stream_connect_failed`, `stream_timeout`,
`stream_invalid_response`, `stream_ended` — with calm copy carrying no IP,
port, status number or urllib text.

`GET /api/nodes/{id}/camera/live` answers whether a live view can start,
without taking a lease or contacting the node.

### Disconnect propagation needed three things, and two were defects

A browser leaving must close the node connection, because that is what lets the
node release its camera. Measured, not assumed:

1. **Starlette 1.3's `StreamingResponse` has no disconnect listener** on the
   ASGI 2.4+ path — it awaits the body iterator and relies on `send()` raising
   `OSError`, and Uvicorn does not raise, it discards writes for a connection
   already gone. The Hub polls the disconnect itself.
2. **nginx buffers proxied responses**, and kept draining the upstream after
   the browser was gone. The stream has its own unbuffered location.
3. **Removing an `<img>` does not end an in-flight multipart load.** The live
   image clears its `src` on the way out.

Before: the lease survived more than 24 seconds after a viewer pressed Stop.
After: 0.4 s.

---

## 17c. Pass 3 product contract

### Camera-only onboarding

The Pass-2 defect is fixed, and it had **two** causes, not one.

`MeasureStep` offered "Continue without sensors" while
`onboardingProgress.stepComplete` still required a measurement, so
`applyBlockers` prevented the sensor-free config from applying. The step is now
complete when the user made an **explicit** camera-only decision on a board
that really is camera-only — a non-plannable board, camera-capable, and
`sensorFreeChoice` recorded where the user made it. It never keys off
`selectedMeasurements.length === 0`: an empty selection is where every wizard
starts, so inferring consent from it would let a half-filled form apply on any
node. Measurement-first is intact for every normal node.

The second cause was worse and was not recorded before: **a real ESP32-CAM
could not be configured at all.** `nodes.has_camera` is derived from a
`camera_module` field the firmware has never published, so it is false for
exactly the board Alpha supports — and config validation refused the camera
object with "Node has no camera", for a node whose camera had already reported
`ready`. Camera configurability now asks the BOARD profile. The legacy flag is
still honoured where true, so this only widens what validates.

A camera-only config remains `devices = {}` plus a `camera` object. The camera
is never a measurement, never a device, never a fake sensor.

Apply uses the ordinary lifecycle: one `config` command, one revision, one ACK,
the normal generation. No camera command type, no camera provisioning state, no
camera epoch.

### Node Detail

The Camera tab is present for a **configured** camera whatever its runtime
state, including failed and offline — a tab that disappears when the camera
breaks takes the explanation and the stored history with it.

Five states, kept apart: ready, failed, offline, not supported, and unknown.
Reachability is evaluated **before** camera state, so an unreachable node reads
as offline rather than as a broken camera; its last reported camera state is
shown as history, explicitly not as now. Stored snapshots and timelapses stay
visible throughout — live availability and historical media are separate
truths.

Failure codes become grower language with a next step; the raw code stays under
technical details. A failed camera still names the sensor it expected.

Live is **never** started automatically: it takes the node's camera for as long
as it is open. Every failure state offers a retry that works without a reload,
and a retry is a new attempt with a new URL so the browser cannot reuse a dead
response. Busy is calm and distinct — another viewer is not a broken camera and
not an offline node.

`camera_state_changed` invalidates the node resources that carry that state. No
camera event writes a value into the cache; REST stays authority.

### Ongoing settings

Snapshot interval, snapshot resolution and live resolution are editable under
Node Detail → Camera. They edit the applied revision and push a **normal config
revision** — no camera settings store, no direct write to a node — and the copy
says the node applies it when it next accepts one rather than implying it
changed on save. Storage is stated, not offered: `sd` and `both` were
selectable and neither was ever implemented. Legacy values are shown as kept
rather than silently rewritten, and normalised to `hub` on save.

### Manual snapshot — implemented in Pass 4

Pass 4 added the generation-bound `camera_capture` command, firmware ownership
handler, `captured` ACK, ordinary Camera event/ingestion path, and correlated
UI state. The current normative details are in §21.

---

## 18. Not implemented in this pass

24 h physical stress · SD storage · OTA ·
battery/deep-sleep camera · pan/tilt · camera + sensors · multiple cameras per
Node · multiple simultaneous viewers · stream fan-out · ESP32-CAM re-entry into
Standard flash · **hardware acceptance**.

---

## 19. Software-provable vs hardware-pending

**SOFTWARE-PROVABLE (executed by host tests against the shipping code):**
board profile resolution and the generated mapping · not_supported/ready/failed
transitions · the PSRAM precondition · failure taxonomy · the `hardware_info`
camera payload · config parsing, gating and hot-apply · capture identity ·
frame-ownership accounting · cache retention, expiry and coalescing · scheduler
monotonicity, no-overlap and no-catch-up-burst · owner arbitration including a
simulated stream lease · `/capture` status codes, headers and error bodies ·
the MQTT payload shape · port-80 ownership · that non-camera boards do none of
this · provisioned Runtime Status lifecycle isolation · persisted runtime IP
and Camera state · Camera-state event deduplication · strict Camera-event
normalization · safe fixed fetch targets and redirect refusal · capture
correlation/idempotency · bounded HTTP/JPEG validation · atomic media/DB
consistency · bounded worker admission/retry · NodeSim → CameraFixture → Hub →
REST/event end-to-end ingestion · the `/stream` multipart framing byte for byte
· strict single-viewer stream admission and its HTTP mapping · stream
framebuffer acquire/release accounting under write failure, disconnect, camera
loss and shutdown · live resolution applied and restored · coalescing of fifty
due snapshots during a live view and exactly one overdue capture after it ·
Hub one-lease-per-Node with concurrent different Nodes · upstream status,
content-type and boundary validation · redirect refusal on the live path ·
incremental relay with no whole-stream buffering · connect and frame-stall
timeouts · lease release on every failure path · browser-disconnect
propagation observed AT the producer · the live availability probe taking no
lease · camera-only onboarding completeness and its explicit-decision
requirement · measurement-first remaining intact for normal nodes · camera
configurability from board capability · the ordinary config command/ACK
lifecycle for a camera-only node and for a settings change · Standard
SVGA/VGA defaults and the absence of SD/both/UXGA from the product UI · live
session start/stop/retry/busy transitions · rendered browser behaviour at
1440/1024/390 including real proxied MJPEG frames.

**HARDWARE-PROVEN (measured on the board in §21):**
OV2640 initialisation · real PSRAM detection and allocation · real decodable
JPEGs at VGA, SVGA and UXGA · real OV2640 streaming at QVGA and VGA · measured
frame rate and first-frame latency · HTTP throughput · Wi-Fi stream stability
across 32 start/stop cycles · watchdog and brownout behaviour under a 61-minute
soak · the external USB-UART flash procedure on this board.

**STILL UNMEASURED (not claimed, and not implied by the above):**
heap fragmentation over a long live session — the node publishes no `diag_*`
telemetry, so only serial-observed free heap exists · thermal behaviour, which
was never instrumented · 24-hour and multi-day stability · unit-to-unit
variation, since exactly one board has been accepted · behaviour on a network
materially worse than a −34 to −55 dBm 2.4 GHz link.

---

## 20. Universal binary

One universal binary still serves DevKit30, DevKit38, FireBeetle and
ESP32-CAM. Camera code is compiled in and dormant on non-camera boards. The
release env (`esp32-node-release`) extends the development env rather than
forking it, so the distributable binary is the same firmware in this respect —
only its credential source differs
([`RELEASE_SECURITY_CONTRACT.md`](RELEASE_SECURITY_CONTRACT.md)).

Measured at Pass 1, and again after hardware acceptance — which added PSRAM
support to the build, because without it no ESP32-CAM could ever start its
camera (§23):

| | Pass 1 before | Pass 1 after | Accepted build | Δ from Pass 1 |
|---|---:|---:|---:|---:|
| Application image | 949,168 B | 1,024,480 B | **1,056,384 B** | +31,904 B |
| OTA app slot | 1,310,720 B | 1,310,720 B | 1,310,720 B | — |
| Slot used | 72.42 % | 78.16 % | **80.60 %** | +2.44 pp |
| Slot remaining | 361,552 B | 286,240 B | **254,336 B (19.40 %)** | −31,904 B |
| `.text` | 781,781 B | 835,525 B | +53,744 B |
| `.data` | 183,120 B | 204,700 B | +21,580 B |
| `.bss` | 23,945 B | 24,193 B | +248 B |
| Internal RAM (static) | 48,956 B | 53,568 B | +4,612 B |

Every percentage in that table is the linked application image over the app
slot, which is the figure the flash plan and the OTA store both bound. Do not
confuse it with PlatformIO's own `Checking size` line, which counts ELF program
bytes and reports 1,049,785 B / 80.09 % for the very same build; static RAM
there reads 53,784 B (16.41 % of 327,680 B).

Measured at Pass 3, after the MJPEG producer linked:

| | Pass 2 | Pass 3 | Δ |
|---|---:|---:|---:|
| Application image | 1,026,400 B | **1,030,256 B** | **+3,856 B (+0.38 %)** |
| OTA app slot | 1,310,720 B | 1,310,720 B | — |
| Slot used | 78.31 % | **78.60 %** | +0.29 pp |
| Slot remaining | 284,320 B | **280,464 B (21.40 %)** | −3,856 B |
| `.text` | — | 839,257 B | — |
| `.data` | — | 206,736 B | — |
| `.bss` | — | 24,265 B | — |
| Internal RAM (static) | 53,584 B | **53,640 B** | **+56 B** |

MJPEG cost under 4 KiB because the expensive part — JPEG encoding — already
lives in the camera driver, and the multipart framing is a handful of strings.
The size gate was run immediately after `/stream` first linked, as required,
and the headroom never came into question.

The image fits with meaningful headroom and the universal-binary model stands.
The `esp32-camera` library is not a new dependency: the pinned Arduino core
already ships `libesp32-camera.a` and links it by default, so nothing floating
was introduced and offline builds keep working.

Camera framebuffers are configured for PSRAM (`CAMERA_FB_IN_PSRAM`,
`fb_count = 1`) and the capture cache allocates from PSRAM where it exists. A
non-camera board allocates none of it, because it never initialises the camera.

Splitting into a camera-specific firmware target remains an acceptable future
outcome if measurement forces it. It was not needed here and must not be decided
silently.

---

## 21. Wired Camera Pass 4 — manual capture and timelapse lifecycle

This section supersedes the Pass-3 manual-snapshot deferral and matching
deferred-work entry. The frozen board, sensor, ownership, storage,
generation, cache, ingestion, live-stream, and Standard-product decisions above
do not change.

### Manual snapshot command

`POST /api/nodes/{node_id}/camera/snapshots` creates a normal, durable,
current-generation `camera_capture` command after the existing provisioned,
capability, applied-config, runtime-ready, online, and Hub-live-lease gates pass.
There is no Camera epoch and no direct media shortcut. Firmware verifies the
exact applied generation again, asks `CameraService` for the same single-owner
capture/cache used by the scheduler, and returns one of the stable results
`captured`, `camera_not_ready`, `camera_busy`, `capture_failed`, or
`invalid_command`.

Live remains the owner when active. A manual request during Live, a periodic
capture, or another manual capture fails fast as `camera_busy`; it is not queued
behind an unbounded session. Execution intent and the terminal result are
journaled to NVS before/after Camera ownership. Same-boot redelivery replays the
prior result and capture ID without a second physical capture or event. After a
reboot, an uncertain or formerly captured command fails closed as
`capture_failed` because its RAM frame cache no longer exists; it never
recaptures. Reinstall generation safety is still the ordinary command lifecycle:
a stale-generation command cannot execute or advance node state.

On success the firmware publishes the ordinary Camera event with
`trigger_type: "manual"`; scheduled events use `"scheduled"`. Both share the
capture ID, fixed fetch target, JPEG validation, 2 MiB bound, atomic snapshot
persistence, REST resources, and `snapshot_available` invalidation. An ACK of
`captured` means the firmware executed and announced the capture. It never
means “saved”: grower-visible success requires the correlated capture ID to
become a `stored` REST snapshot.

### Timelapse lifecycle

Admission runs in one SQLite write transaction. The selected source set is
current-generation, `stored`, JPEG-metadata-valid, and ordered by
`captured_at, snapshot_id`; at least two rows are required. The transaction
inserts both the `pending` job and ordered `timelapse_snapshot_leases`. A
partial unique index makes one `pending`/`rendering` job per Node a database
invariant, so two Hub workers cannot both admit a render.

Leases are persistence authority. Retention skips leased rows and manual
snapshot deletion returns `409 snapshot_in_use`. Missing or structurally
invalid selected files fail the job rather than being silently omitted. Every
terminal path releases leases.

ffmpeg receives only validated settings and Hub-owned paths through a fixed
argv, never a shell. The concat list and output are owned temporary files in
the target filesystem. Render timeout scales for the selected corpus and is
bounded; timeout cleanup is terminate → wait → kill if needed → reap. A zero
exit code is insufficient: the output must exist, exceed the minimum size, and
carry an MP4 `ftyp` signature. Only then does fsync + atomic replace create the
final path. Database `completed` finalization is last; if it fails the final
file is removed.

Persisted states are `pending`, `rendering`, `completed`, and `failed`.
Failure codes are `source_missing`, `source_invalid`, `ffmpeg_failed`,
`storage_failed`, and `hub_restarted`; `invalid_range` and
`not_enough_frames` reject admission without a job. Raw stderr is bounded log
detail, never normal product state. Startup terminalizes abandoned
`pending`/`rendering` work as `failed/hub_restarted`, clears its media claim,
releases its leases, and removes only NodeGarden-owned temporary names. There
is deliberately no fabricated process resume.

### Synthetic stress boundary

Host qualification generates deterministic JPEG corpora at test time; no
large binary corpus is committed. The exercised renderer sizes are 10, 100,
and 500 frames, with canonical ordering (including same-second ties), actual
ffmpeg/ffprobe container and duration checks, missing/corrupt sources, lease
coordination, timeout child-process cleanup, restart reconciliation, and temp
cleanup. Camera ingestion tests exercise 500 unique stored events, a 500-event
duplicate storm, and four concurrent Camera Nodes under the existing global
worker bound. These are accelerated software tests on the development host,
not Pi 4 performance claims and not physical Camera evidence.

### Qualification boundary

The Pass-4 implementation does not change the physical-evidence boundary in
§19. Software may be called qualified only after the repository's complete
Hub/frontend/firmware/NodeSim/fixture/compose/browser regression and the final
PlatformIO image/size gate are green. A constrained environment that prevents
those gates must be reported as unexecuted, not converted into a pass.

## 22. Physical Camera acceptance matrix — satisfied

No row in this matrix is passed by host fixtures or synthetic JPEGs, and none
had been passed at all until 2026-08-20. Every row below has now been executed
on the reference board; §23 records the measurements and names the three rows
that were only partly closed.

| Area | Pending physical checks |
|---|---|
| Flash / Boot | external USB-UART; GPIO0 boot mode; full flash; normal boot; Node identity; runtime `ready`; real OV2640 identity; actual PSRAM size |
| Capture | VGA; SVGA; supported legacy/advanced UXGA; actual JPEG-size distribution; 512 KiB cache margin; `/capture`; periodic; manual; repeated capture |
| Live | QVGA; VGA; measured FPS; latency; Start/Stop; dozens of sessions; second-viewer rejection; disconnect cleanup |
| Concurrency | Live + periodic due; Live + manual attempt; MQTT/config responsiveness during Live; exactly one overdue scheduled snapshot after Live |
| Lifecycle | reboot; Wi-Fi loss/return; MQTT loss/return; DHCP/IP change; Camera-state re-report; Hub reboot |
| Media | real snapshot storage; Timelapse from real frames; mixed manual/periodic Timelapse |
| Stability | multi-hour and preferably 24-hour snapshot run; repeated Live; heap; PSRAM; watchdog; brownout; observable temperature |
| Electrical | stable 5 V supply; no brownout during capture/stream; USB-UART procedure; power-cycle behaviour |

Physical acceptance must also measure detailed/noisy-scene JPEG sizes before
changing the 512 KiB firmware cache or 2 MiB Hub ingestion policies. Neither
limit changes: the measurements in §23 clear both by a wide margin, so there is
nothing to revise.

---

## 23. Hardware acceptance

Accepted 2026-08-20 on one AI-Thinker ESP32-CAM, flashed and driven through the
ordinary product paths — Hub Direct Flash, the config command lifecycle, the
manual-capture command, the Hub stream proxy. Nothing below came from a fixture.

### Board under test

| | |
|---|---|
| MCU | ESP32-D0WD-V3 rev 3.1, dual core, 240 MHz, 40 MHz crystal |
| Flash | 4 MB, DIO, 40 MHz |
| PSRAM | 4,192,107 B reported at runtime |
| Sensor | OV2640, PID `0x26` |
| Board profile | `bp_esp32cam`, reported by the node, never guessed by the Hub |
| Programmer | CH340 USB-UART (`1a86:7523`) |
| Firmware | 0.1.0 / `c1f3f0c`, 1,056,384 B |

The board's MAC identifies this individual sample and is deliberately not part
of the contract; it lives in the acceptance record instead.

> **Note on the firmware identifier above.** `c1f3f0c` refers to the pre-scrub
> history and no longer resolves: that build was made before the credential
> incident was found, from a dirty tree, and it carried developer credentials —
> it is one of the artifacts the Pass-0B scrub removed. The row is left as
> measured because it records what was actually on the bench, not what should
> be flashed. **It is not current traceability and must not be rebuilt or
> distributed.** The current distributable release is identified in
> `hub/firmware_targets/esp32/release/firmware.json`; the rules that now make
> such a build impossible are in
> [`RELEASE_SECURITY_CONTRACT.md`](RELEASE_SECURITY_CONTRACT.md).

### What the hardware changed in the firmware

Three defects were found that no host test could reach, because all three live
below the fake driver:

1. **PSRAM was never initialised on any board.** The build targets
   `board = esp32dev`, which does not define `BOARD_HAS_PSRAM`, and the Arduino
   core's `esp32-hal-psram.h` `#undef`s `CONFIG_SPIRAM`/`CONFIG_SPIRAM_SUPPORT`
   when that flag is absent — exactly the macros gating `psramInit()`. Every
   board reported 0 bytes and every ESP32-CAM failed `psram_required`.
2. **The Hub could not receive a firmware it could flash.** nginx set no
   `client_max_body_size`, so its 1 MiB default sat below the 1,310,720 B
   application partition the OTA store sizes itself from.
3. **A resolution change arrived one capture late.** `set_framesize()` returns
   success immediately, but esp_camera hands out the frame already held in its
   single buffer, so the first capture after a change was the previous size
   while the Hub labelled it with the requested one.

### Measured capture

| Resolution | Pixels | n | Min | Median | Max | Max / 512 KiB | Max / 2 MiB |
|---|---|---:|---:|---:|---:|---:|---:|
| VGA | 640 × 480 | 3 | 12,838 | 17,311 | 17,376 | 3.31 % | 0.83 % |
| SVGA | 800 × 600 | 3 | 22,537 | 25,210 | 25,334 | 4.83 % | 1.21 % |
| UXGA | 1600 × 1200 | 3 | 92,797 | 93,558 | 94,844 | 18.09 % | 4.52 % |

Across the 61-minute soak, 58 further stored JPEGs ranged 8,655 – 29,098 B.
Pixel dimensions were verified by decoding each file, never by trusting the
stored `resolution` field — which is what made defect 3 visible at all.

### Measured live view

Observed in this lab, on this board, on a −34 to −55 dBm 2.4 GHz link. These
are not product guarantees and must not become UI copy.

| Resolution | Frames/s | First frame | Throughput |
|---|---|---|---|
| QVGA 320 × 240 | 4.2 – 5.2 | 0.18 – 0.34 s | — |
| VGA 640 × 480 | 1.9 – 2.2 | 0.29 – 0.35 s | 32.8 KiB/s |

Direct-from-node and Hub-proxied rates agree, so the proxy costs nothing
measurable. A single VGA session ran 150 s and delivered 291 frames.

### Soak

61.1 minutes, snapshot interval forced to 120 s and eight config changes
applied — an aggressive cadence chosen to stress the restart path, not a
representative one.

| | |
|---|---|
| Live sessions | 37 attempted, 37 successful, 791 frames, 0 failures |
| Capture commands | 39 issued: 35 captured, 4 correctly refused `camera_busy` |
| Snapshots stored | 58 of 60 rows |
| Duplicate capture ids | 0 |
| Stuck commands | 0 |
| Camera state | `ready` throughout; never left it |
| Reboots | 9, all accounted for: 1 power-on, 8 contracted config restarts |
| Watchdog / brownout / panic | none — `watchdog_resets=0`, every reset `reason=3` (software) |

The two snapshots that did not store both failed at the exact second a config
command was acked — a capture announced moments before a contracted restart
cannot be collected. Inherent to the restart contract, and invisible at any
normal config cadence.

### Reinstall

One controlled reinstall executed through the production Flash/Recovery path —
`POST /api/flash/hub-direct` carrying `node_id`, so the session opened with
`intent: reinstall` and the Hub recorded the intent before the erase. All five
roles were written and hash-verified in 35.5 s, application 1,056,384 B at
`0x10000`, `erase_before_write` true. No physical button press was needed on
this CH340 board.

| | Before | After |
|---|---|---|
| `node_id` | `7ace14` | `7ace14` |
| `registration_generation` | generation 4 | generation 5 — changed |
| Name / Garden / System | `ESP32-CAM Bench` / Test Garden / none | preserved |
| Board profile | `bp_esp32cam` | `bp_esp32cam` |
| PSRAM | 4,192,107 B | 4,192,107 B |
| Node rows | one | one — no duplicate, no ghost |

Recovery replayed the configuration by itself: a `recovery`-origin revision, an
ordinary config command, `confirmation_source: cmd_ack`, back to `in_sync` with
the Standard camera block (SVGA snapshot, Hub storage, 900 s, VGA live) and
`camera.state = ready` on the new generation. Capture and live view both work
afterwards, and the first frame after a resolution change is still the new size
(defect 3 survives a reflash). Zero commands were left non-terminal.

**What this exposed, and how it was settled.** Snapshot rows and files survived
the reinstall, but every Camera read path pinned `generation_id` to
`nodes.registration_generation`, so the moment a node was reinstalled its entire
media history left the product. Measured immediately after this reinstall: 94
snapshot rows and 91 files on disk (3.2 MB) plus one rendered timelapse (294 KB),
against a Camera surface reporting **3 snapshots, 49,755 B, 0 timelapses**. A
pre-reinstall JPEG and the pre-reinstall timelapse both answered 404.

It was not only an unexposed view. The retention pruner is deliberately *not*
generation-scoped — it prunes on `captured_at` alone — so orphaned media stayed
on disk for its full 90-day (snapshot) or 365-day (timelapse) window while the
storage summary that was supposed to account for it could not see it. One
subsystem reclaimed what the other denied existed.

It also sat badly against the Flash/Recovery contract's own promise that a
recovered node is "the same node … never presented as a new device": sensor
readings are keyed by `node_id` and survive a reinstall, while camera media was
keyed by generation and did not.

**Resolved in §24.** Camera media is owned by the logical node and read across
its reinstall lineage; the retention pruner's generation-blind behaviour is now
correct rather than contradictory. No hardware re-test was required, because
nothing in the firmware or in the capture path changed.

### Also found on hardware, not blocking

Two smaller truths the bench exposed, recorded so they are not rediscovered:

- **Garden Detail decided "this node has a camera" from the legacy
  `nodes.has_camera` column**, which is `false` on a genuine ESP32-CAM because
  the firmware never publishes the `camera_module` field it derives from. The
  Hub already worked around exactly this for config validation
  (`onboarding/api.py::_camera_configurable` prefers the board profile), and
  Node Detail's Camera tab uses `camera_capable` and was unaffected — but
  `gardenDetailModel.ts` read the legacy flag for the node's "Camera" role, its
  camera shortcut and the system camera thumbnail, so the one real camera board
  Alpha supports got none of them. **Fixed:** the node list API now projects
  `camera_capable` from the board profile and Garden Detail reads it through a
  single `isCameraCapable` helper. The legacy flag stays on the wire as the
  discovery fact it is, and is never product truth about a board's capability.

- **A capture command can ack `captured` with no snapshot to show for it.**
  Still true, still non-blocking, and unchanged by the media lifecycle work —
  the contract already separates "the firmware captured a frame" from "the Hub
  stored one", and the command history never claims a stored snapshot. If a
  capture is announced moments before a contracted config restart, the Hub's
  fetch of that now-lost frame stays active across the reboot, and the *next*
  capture's announce is dropped behind it by the documented one-active-fetch
  rule. Twice in 39 soak commands the command history therefore says `captured`
  while no row exists. Both instances were reboot-race only; the 33 manual
  captures outside a restart window all stored.

### Not established

Stated plainly, because these are the claims this acceptance does **not**
support:

- **Heap fragmentation over long sessions.** The node publishes no `diag_*`
  telemetry, so `diag_heap_free` and `diag_watchdog_resets` are null on the Hub.
  Free heap was read from the serial console (flat, 182 – 192 KB) and nothing
  finer was measured.
- **Thermal behaviour.** Never instrumented, so no temperature is claimed.
- **Dedicated Wi-Fi loss and DHCP-change tests.** Not executed; neither has a
  safe node-only mechanism on this bench.
- **24-hour stability, and unit-to-unit variation.** One board, one hour.
- **Reboot and power-cycle transitions as observed events.** Recovery was
  verified from the resulting state; the Hub's `connectivity_status` does not
  flip for an outage this short, so the transition itself was not captured.

---

## 24. Camera media ownership

Frozen. This is the answer to the reinstall defect in §23, and it is a product
decision before it is an implementation one.

### Media belongs to the logical node

A snapshot or a timelapse belongs to the **logical node** — the plant, the pot
and the person — not to the generation that happened to capture it. Every row
still records the `generation_id` that produced it; that is provenance, and it
is never rewritten. What changed is which rows a node's Camera surface may see.

### Reinstall — history follows the node

A reinstall is a repair. The firmware was erased and rewritten; nothing about
what the camera is pointed at changed. So it opens a new **operational**
generation and carries the **history** across:

| | Reinstall |
|---|---|
| Old snapshots | still listed, openable, deletable |
| Old timelapses | still listed, playable, deletable |
| New media | appears in the same history |
| Generation | stored as provenance, never shown as a history boundary |

Reads scope themselves with `lifecycle.generation_lineage()` — the current
generation plus every previous one linked by `continuity='reinstall'` — through
the shared `lineage_sql_filter()` helper. Covered: snapshot list, detail, image,
delete; timelapse list, detail, video, delete; per-node storage; and timelapse
source admission.

Ordering and pagination are unchanged and stay deterministic across the
boundary: `captured_at DESC, snapshot_id DESC`, with the same cursor contract.
A reinstall does not reset the visible history and does not reorder it.

### Operational generation fencing — unchanged, and strict

Widening a read must never widen a write. These remain pinned to the exact
current `nodes.registration_generation`:

- runtime status and runtime IP
- Camera event admission and snapshot ingestion
- `capture_id` correlation, and the
  `(node_id, generation_id, capture_id)` uniqueness index
- snapshot fetch and finalize
- manual capture command creation, delivery and ack
- config ack
- live view
- timelapse render finalization
- Camera WebSocket / current events

A stale pre-reinstall event under a newer generation creates no row, writes no
file, makes no HTTP contact, executes no command and mutates no config. That is
what makes a reflashed node safe, and none of it moved.

The split in one line: **historical visibility is a read concern; generation
safety is a write concern.**

### Timelapse across a reinstall

A requested range may use stored frames from **every generation in the same
reinstall lineage**, ordered by capture time. A node repaired halfway through a
grow does not produce a silently truncated clip.

The render itself is created and owned by the **current** generation, and
finalization stays fenced against it: if the generation changes mid-render, the
job fails rather than publishing an asset into a lifecycle that no longer
exists. Source leases, the minimum-frame rule, the fixed ffmpeg invocation, the
one-active-render-per-node index, startup recovery and retention protection are
all unchanged.

No new schema was required. The leases table already joins each clip to its
exact source snapshot rows, and each of those rows carries its own
`generation_id`, so source provenance is derivable from relations that already
exist. No "source generation coverage" column was added.

### Reassociation — a hard boundary

Reassociation means the board has deliberately become a **different logical
node**. `generation_lineage()` stops there, and so does everything built on it.

The subtlety that makes this load-bearing: reassociation **reuses the
`node_id`**. The same row in `nodes` is now a different logical node, so
`node_id` alone is not ownership — only the lineage is.

The new node does not list, open, count or build timelapses from the previous
node's media, and nothing is silently transferred. Reassociation itself also
deletes nothing.

In practice it is only reachable *through* a removal — the discovery handler
takes that branch when `removed_at` is set — so by the time a board is
repurposed, the registration has ended and media disposal is irreversible, even
if the Hub is still finishing cleanup. A database upgraded from the previous contract may still hold
media belonging to a previously removed node; it stays owned by that generation,
stays counted hub-wide because the bytes are real, and is never attributed to
the new node. Surfacing and managing that residue is a bounded non-Camera
lifecycle follow-up, not Camera scope.

### Delete Node — destructive, and warned about first

Deleting a node **permanently deletes that node's Camera media**, across every
generation in its lineage: snapshot rows and files, timelapse rows and files,
and the leases between them.

This is deliberately asymmetrical with the rest of the node's history. Readings,
journal entries, alert episodes, commands, config revisions and calibrations
keep their existing retention. Camera media is the bulk of what a hub stores, it
is a common reason to delete a node at all, and once the registration ends
nothing can reach it — leaving it would create exactly the silent orphan the
invariant below forbids.

The removal dialog states this before the confirm button, in the existing danger
treatment, and no longer claims that retained media is kept. The copy does not
say "all historical data will be deleted", because that is not true.

The registration commit is the irreversible boundary. The single Hub
process serializes staging with manual file deletion and retention and
refuses in-flight captures and renders. New assets invalidate the final
inventory check. For each stored JPEG or completed MP4 the Hub creates a
temporary hard link beside the original using a unique camera event ID,
then unlinks the original. A filesystem without hard links refuses removal.
Each interrupted move can be undone without overwriting a replacement file.
Before recording a removal marker the Hub checks every target name and
requires accessible media directories. It records how many stored files
were already absent. Their metadata survives cancellation and leaves with
successful cleanup. A different number of missing files on rollback keeps
recovery pending. A missing directory or failed directory fsync also blocks
completion. Directory entries are synced after staging, before the
registration commit, and again before releasing the recovery marker.

Use dedicated, stable local storage. This does not identify a substituted
mount at the same path, protect against external writers replacing files,
or recover data lost before the attempt. Directory fsync alone cannot
guarantee durability on damaged media or a device that ignores flushes.

| Interruption | Registration | Files and metadata | Next action |
| --- | --- | --- | --- |
| Staging or registry failure | Active if unchanged | Original names restored, rows and leases retained | Check storage before another explicit removal. |
| Restoration still blocked | Active if unchanged | Keep staged files, marker and rows. Block conflicting operations. | Keep storage connected and seek support. |
| Cleanup after commit | Ended | Release leases and dispose of staged names. Failed files retain their rows and remain counted. | The Hub retries automatically. Do not remove a replacement. |
| Cleanup complete | Ended | The owned files, rows and leases are gone. | No further action. |

Startup and retention recover from the persisted event and generation-owned
rows. The Hub never scans for arbitrary files to delete. A reboot restores
a pre-commit move, including one interrupted with both names present. The
Hub resumes post-commit cleanup even after reassociation. Media unavailable
during recovery reports `409 media_busy`. See the [status readback](api_endpoints.md#registration-removal).
Hardware qualification still needs to cover abrupt power loss and SD card
failure. Do not downgrade a Hub with pending camera operations.

### Retention

Retention skips generations reserved for removal or recovery. Otherwise
it asks only how old a frame is. A reinstall does not prune media, does not
reset its age, and neither extends nor shortens its window; `captured_at` and
`created_at` remain the only clocks. Lease protection, transaction and file
safety, and row restoration on unlink failure are untouched.

### Storage accounting invariant

Every retained Camera media byte is in exactly one explicit state.

Outside the removal and recovery window, active media is **listable, openable,
deletable, counted in per-node storage, counted in hub-wide storage, and
eligible for retention** — the same set, by the same lineage, on every path.
`GET /api/nodes/{id}/camera/storage` and what the node's Camera surface can open
agree on membership by construction.

`GET /api/settings/media-storage` stays deliberately unscoped: it counts every
retained byte on disk and never understates real usage. For an active node the
two totals agree. Pending cleanup and an earlier logical node's retained media
can account for the difference after a reassociation.

There must be no silent retained bytes — media that occupies disk, appears in no
product path, and is eventually pruned without ever having been discoverable.

### Three events, deliberately different

| Event | Logical node | Camera media |
|---|---|---|
| **Reinstall** | same | follows the lineage; nothing deleted |
| **Reassociation** | different | stays with the previous node; nothing transferred, nothing deleted |
| **Delete Node** | ended | permanently deleted, after an explicit warning |

Tests: `hub/tests/test_camera_generation_lineage.py` pins all three apart, plus
the stale-write fencing, the accounting invariant and the delete-failure path.
