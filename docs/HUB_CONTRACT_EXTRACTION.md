# NodeGarden — Hub Contract Extraction from Layer 1

> **Status: Historical contract-extraction record.** This preserves the
> point-in-time obligations derived in April 2026; it is not a competing
> current authority. Current architecture, API, and firmware-build truth live
> in `ARCHITECTURE_HAPPY_PATH.md`, `api_endpoints.md`, and
> `../firmware/README.md` respectively.
>
> Derived from ARCHITECTURE_HAPPY_PATH.md (Layer 1: ESP32 Node Firmware)
> Every item below is an obligation the hub MUST fulfill based on Layer 1's design.
> Generated: 2026-04-14

---

## 1 — Flashing & Firmware Delivery

### 1.1 Serve Flash UI Page
- **What:** Hub serves a "Flash New Nodes" page in the web UI
- **Trigger:** User navigates to flash page
- **Details:**
  - Detect Web Serial API support in browser → show Path A (browser flash) option
  - Detect USB serial device on Pi's ports → show Path B (hub-direct flash) option
  - Always show Path C (download flash package) link at bottom
  - Board profile selector (4 boards in Phase 1)
  - WiFi SSID auto-detected from hub's own network
  - WiFi password field — cached after first entry for all future nodes
  - Hub address auto-filled (hostname or IP)

### 1.2 Provide Firmware Binary
- **What:** Hub stores and serves the universal firmware binary
- **Trigger:** Flash operation initiated
- **Details:** Single binary, same for all boards. Hub must version-track this for OTA later.

### 1.3 Generate Config Blob for Flashing
- **What:** Hub builds the NVS config blob (board profile + WiFi credentials + hub address + MQTT Authentication Details)
- **Trigger:** User clicks Flash
- **Details:** Written to ESP32 alongside firmware. Must include hub's own address (IP or hostname). For convenience, the hub may cache WiFi credentials, but only encrypted at rest with a key stored outside SQLite.

### 1.4 Hub-Direct Flashing (Path B)
- **What:** Hub backend runs esptool (Python) server-side when ESP32 is plugged into Pi USB
- **Trigger:** ESP32 detected on Pi USB port
- **Details:**
  - Detect new serial device
  - Show "ESP32 detected on hub USB. Ready to flash." in UI
  - Stream flash progress to browser via WebSocket
  - Any browser works (no Web Serial needed)

### 1.5 Download Flash Package (Path C)
- **What:** Hub generates downloadable zip: firmware binary + config binary + standalone flasher
- **Trigger:** User clicks download link
- **Details:** Standalone flasher bundled via PyInstaller (no Python required on target machine)

### 1.6 Board Profile Storage
- **What:** Hub stores board profile definitions for all supported boards
- **Trigger:** Board selection in flash UI and onboarding wizard
- **Details:**
  - Pin maps per board (which GPIOs are available, their types)
  - I2C SDA/SCL pair per board
  - Power signal defaults (battery_adc_pin, voltage_divider, usb_detect_pin)
  - Deep sleep characteristics
  - Camera capability flag
  - Standard pinout definitions per board

---

## 2 — MQTT Infrastructure

### 2.1 Run Mosquitto Broker
- **What:** Hub runs Mosquitto as a Docker container, always available
- **Trigger:** Hub startup
- **Details:** Nodes depend on broker for all communication. Broker must survive hub app restarts.

### 2.2 MQTT Topic Subscriptions (Hub Application)

The hub application must subscribe to these topic patterns:

| Topic Pattern | Purpose | When |
|---|---|---|
| `nodegarden/unprovisioned/+/hardware_info` | Discover new nodes | Always |
| `nodegarden/unprovisioned/+/status` | Config ack/reject from unprovisioned nodes | Always |
| `nodegarden/+/+` | All measurement data from provisioned nodes | Always |
| `nodegarden/+/status` | Command acks from provisioned nodes | Always |
| `nodegarden/+/camera` | Camera notifications from provisioned nodes | Always |

**Note:** The `+` wildcard must correctly distinguish measurement topics from reserved topics (cmd, status, camera). The hub must parse topic structure to route messages correctly.

### 2.3 MQTT Publishing (Hub → Node)

| Topic | Payload | When |
|---|---|---|
| `nodegarden/unprovisioned/{node_id}/cmd` | Config payload, find command | During onboarding |
| `nodegarden/{node_id}/cmd` | All commands (config, calibrate, calibrate_save, calibrate_abort, ota, find, on_demand, sleep, image_ack) | During normal operation |

### 2.4 Retained Message Handling
- **What:** Hub must handle retained messages correctly
- **Details:**
  - `hardware_info` is published with retained flag by node
  - On hub app startup, retained `hardware_info` messages are delivered immediately
  - Hub must process these to populate the discovery list
  - After node transitions to provisioned, the node publishes an empty retained message to clear `hardware_info` — hub must not show cleared nodes as pending
  - Hub-side deduplication against SQLite needed (Layer 2 follow-up from earlier session)

---

## 3 — Node Discovery & Registration

### 3.1 Process hardware_info
- **What:** Parse and store hardware inventory from new nodes
- **Trigger:** Message on `nodegarden/unprovisioned/{node_id}/hardware_info`
- **Payload fields to consume:**
  - `node_id`, `ip`, `fw_version`, `fw_build_hash`
  - `board_profile_id` — board identity (see below)
  - `chip_model`, `psram_size`
  - `discovered.i2c` (array of device type strings)
  - `discovered.onewire.ds18b20` (array of ROM code strings)
  - Plus: flash_size, reset_reason, usb_present, battery_voltage, rssi, camera_module, microsd (capacity), local IP
- **Board identity:** selected at flash time, stored in NVS, and reported back
  by the node. Chip-level hardware facts may refine capabilities but do not
  identify the carrier board. The hub stores a reported id that exists in
  `board_profiles` and sets `nodes.board_identity_source = 'reported'`. A
  missing, blank, or unrecognised id is recorded as `'unknown'` with
  `board_profile_id = NULL` and logged — never mapped to a fallback board.
  `camera_module` and `microsd` gate capabilities only; they are not identity.
- **Storage:** SQLite (node registry)
- **UI effect:** Node appears in onboarding wizard immediately (WebSocket push to frontend)

### 3.2 Maintain node_id → IP Mapping
- **What:** Update IP address for each node from every received payload
- **Trigger:** Any MQTT message containing an `ip` field from a known node
- **Storage:** SQLite
- **Used for:** Camera HTTP fetch, diagnostics display

### 3.3 Deduplication
- **What:** If a node re-publishes hardware_info (reboot, reconnect), hub must not create duplicate entries
- **Trigger:** hardware_info from already-known node_id
- **Details:** Update existing record, don't insert new one. Flag in UI if hardware changed since last registration.

---

## 4 — Onboarding Wizard

### 4.1 Pending Node List
- **What:** Show all unprovisioned nodes, grouped by board type
- **Trigger:** User opens onboarding wizard
- **Details:**
  - Live-updating via WebSocket (new nodes appear without refresh)
  - Show reduced discovery data (I2C devices, DS18B20 probe count) per node
  - Display as `NodeGarden-{node_id}` before naming

### 4.2 Find/Identify Node
- **What:** Send find command to make node blink LED
- **Trigger:** User clicks identify button
- **Topic:** `nodegarden/unprovisioned/{node_id}/cmd`
- **Payload:** `{"cmd": "find"}`
- **Effect:** Node blinks LED blue for 30 seconds

### 4.3 Node Naming
- **What:** Store human-readable name mapped to node_id
- **Trigger:** User enters name in wizard
- **Storage:** SQLite only — never pushed to node
- **Details:** Node itself never stores or receives its name

### 4.4 Garden & System Assignment
- **What:** Assign node to a garden and optionally a system
- **Storage:** SQLite only — never pushed to node
- **Details:**
  - Both creatable inline during wizard
  - Reassignment is a DB-only update, no node interaction
  - Garden = top-level grouping (physical location)
  - System = optional sub-grouping within garden (e.g. "NFT Channel")

### 4.5 Power Policy Configuration
- **What:** Present power policy options based on effective node configuration
- **Details:**
  - `wired` — always available
  - `battery` — only if effective `battery_adc_pin` + `battery_voltage_divider` exist
  - `backup` — additionally requires effective `usb_detect_pin`
  - Effective = board profile default OR custom mode override
  - If battery/backup selected → show battery chemistry selector
  - `sbm_enabled` - available on `battery` and `backup`
  - Hub builds battery_curve (7 breakpoints) from selected chemistry
  - Custom chemistry: user enters min/max voltage → hub builds linear curve

### 4.6 Camera Settings (Conditional)
- **What:** Configure camera if hardware detected
- **Trigger:** Only shown if `camera_module = true` in hardware_info
- **Details:**
  - Gate options based on `psram_size` and `microsd` from hardware_info
  - `buffer_quality` and `buffer_interval` only offered when storage_mode = `hub` AND PSRAM detected
  - Resolution options gated by PSRAM (no UXGA without PSRAM)
  - Defaults: snapshot_resolution = uxga, stream_resolution = vga, snapshot_interval = 900

### 4.7 Pin Configuration UI
- **What:** Build the devices object from user selections
- **Standard mode:** Show board's predefined pinout as checklist. Each checked item → device entry.
- **Custom mode:** Per-pin dropdown, filtered by pin compatibility guardrails:
  - ADC1 pins → analog_ph, analog_ec, analog_soil, generic_analog
  - Digital pins → ds18b20, float_switch, generic_digital
  - I2C → bme280, bmp280, bh1750 (fixed pins from board profile)
  - ADC2 and boot-sensitive pins → never offered
- **Custom mode extras:**
  - Override/supplement power_io fields (battery_adc_pin, battery_voltage_divider, usb_detect_pin)
  - DS18B20 ROM code binding when multiple probes share a bus pin

### 4.8 Reading Interval Configuration
- **Standard mode:** Single value, applied to all devices
  - Default: 30s (wired), 15min (battery)
  - Minimum: 5s (wired), 5min (battery)
  - No upper limit. UI hint for intervals > 60min.
- **Custom mode:** Per-device interval map
- **Output:** Hub builds `intervals` object (one entry per device_id)

### 4.9 Wizard Completion Gate
- **What:** Validate before building config
- **Checks:**
  - battery policy → effective battery_adc_pin + battery_voltage_divider must exist
  - backup policy → additionally effective usb_detect_pin must exist
  - At least one device or camera configured
- **On failure:** Highlight missing assignment, prevent completion

### 4.10 Build & Push Config Payload
- **What:** Assemble complete config JSON and publish to node
- **Topic:** `nodegarden/unprovisioned/{node_id}/cmd`
- **Payload structure:**
  ```json
  {
    "cmd": "config",
    "node_generation": "gen_<server-issued lifecycle id>",
    "config_version": 1713100000,
    "power_policy": "wired|battery|backup",
    "sbm_enabled": true|false,
    "power_io": {
      "battery_adc_pin": <gpio>,
      "battery_voltage_divider": <float>,
      "usb_detect_pin": <gpio|null>
    },
    "battery_curve": [[v, pct], ...],  // only if battery/backup
    "devices": {
      "<device_id>": { "pin": <gpio>, "type": "<driver_type>" },
      ...
    },
    "intervals": {
      "<device_id>": <seconds>,
      ...
    },
    "camera": { ... }  // only if camera enabled
  }
  ```
- **config_version:** Must be incrementing. Node rejects if not > current version (or first config).
- **node_generation:** Server-internal lifecycle correlation. Firmware persists
  it with the accepted Config and echoes it on subsequent Acks, status,
  measurements, calibration streams and camera notifications. It is not a
  user-facing Node ID.

### 4.11 Handle Config Acknowledgment
- **What:** Listen for config ack on `nodegarden/unprovisioned/{node_id}/status`
- **Responses:**
  - `{"cmd":"config","command_id":"...","node_generation":"gen_...","status":"applied","config_version":N}` → success, move node to provisioned state
  - `{"cmd":"config","command_id":"...","node_generation":"gen_...","status":"rejected","reason":"..."}` → show error in UI, allow retry
- **Fallback:** If no ack received, monitor provisioned measurement topics. Traffic there = proof of successful transition. Must NOT re-send config once provisioned traffic observed.

---

## 5 — Data Ingestion (Normal Operation)

### 5.1 Ingest Measurement Payloads
- **What:** Receive, parse, and store measurement data
- **Trigger:** Message on `nodegarden/{node_id}/{measurement_id}`
- **Storage split:**
  - **InfluxDB:** value, unit, ts, raw (if present), measurement_id, node_id
  - **SQLite:** Update node last-seen plus each delivered valid runtime fact
    and that fact's own observation timestamp. Omitted facts retain value/time;
    explicit protocol null updates only its own fact.
- **Payload fields (always present):**
  - `value`, `unit`, `ts`, `ip`, `power_policy`, `runtime_mode`,
    `sleep_phase`, `fw_version`, `fw_build_hash`, `rssi`, `diagnostics`,
    `node_generation` for A5-capable strict registrations
- **Conditional fields:**
  - `raw` — ADC-based devices only
  - `usb_present` — only if node has usb_detect_pin configured
  - `battery` (voltage + percent) — only if node has battery_adc_pin configured
  - `time_relative` — only after power loss, before NTP sync
  - `uncalibrated` — pH/EC before first calibration
  - `error` — device read failure (no value/unit in this case)
  - `calibrating` — during calibration stream

### 5.2 Handle time_relative Timestamps
- **What:** Convert relative timestamps to absolute on ingestion
- **Trigger:** Payload contains `time_relative: true`
- **Logic:**
  - Single reading: replace ts with hub's current time
  - Batch of buffered readings: anchor newest on receive time, calculate older readings backwards using relative ts differences
  - Store absolute timestamp in InfluxDB — discard time_relative flag after conversion

### 5.3 Handle Error Payloads
- **What:** Process device error reports
- **Trigger:** Payload contains `error` field instead of `value`/`unit`
- **Details:**
  - Store as event in SQLite (not InfluxDB — no numeric value)
  - Trigger alert if configured
  - Display in UI: "Sensor read failed on [device] on [node]"

### 5.4 Handle Uncalibrated Flag
- **What:** Display warning for uncalibrated pH/EC readings
- **Trigger:** Payload contains `"uncalibrated": true`
- **Details:** Show in UI that raw ADC values are being reported, prompt user to calibrate

### 5.5 Handle Diagnostics
- **What:** Track node health from piggybacked diagnostics
- **Fields:** `i2c_resets`, `heap_free`, `heap_min`, `wifi_reconnects`, `mqtt_reconnects`, `watchdog_resets`
- **Storage:** SQLite (latest values per node), optionally InfluxDB for trends
- **Alerts:** Rising `i2c_resets` or `watchdog_resets` should trigger user notification

### 5.6 Bare Status Messages
- **What:** Accept status-only payloads from nodes with no measurement devices
- **Trigger:** Node has no measurement-emitting devices configured
- **Details:** Same payload minus `value`, `unit`, `raw`. Its role as a node-cadence source is defined by the canonical [liveness contract](api_endpoints.md#liveness-and-measurement-staleness).

### 5.7 Camera-Only Heartbeat
- **What:** Track liveness of camera-only nodes via camera notifications
- **Trigger:** Message on `nodegarden/{node_id}/camera` from a node with no measurement devices
- **Details:** Cadence and connectivity derivation are defined by the canonical [liveness contract](api_endpoints.md#liveness-and-measurement-staleness).

---

## 6 — Camera Operations

### 6.1 Receive Camera Notification
- **What:** Process snapshot notification
- **Trigger:** Message on `nodegarden/{node_id}/camera`
- **Payload:** `{ "ts": ..., "ip": ..., "snapshot_resolution": ..., "storage_mode": ... }`

### 6.2 Fetch Image via HTTP
- **What:** Pull snapshot from node's HTTP endpoint
- **Trigger:** Camera notification received
- **Endpoint:** `GET http://{node_ip}/capture` (IP from notification payload or latest known)
- **Details:**
  - Retry on failure (hub-side logic)
  - Store to hub filesystem
  - Used for timelapse and dashboard thumbnail

### 6.3 Send image_ack (Battery Nodes)
- **What:** Confirm image receipt so battery node can sleep
- **Trigger:** Successful image fetch from battery node
- **Topic:** `nodegarden/{node_id}/cmd`
- **Payload:** `{"cmd": "image_ack", "ts": <original_ts>}`
- **Timing:** Must send within 60 seconds (node's safety timeout)

### 6.4 MJPEG Stream Proxy
- **What:** Proxy live stream from node to browser
- **Trigger:** User opens camera view in UI
- **Endpoint on node:** `GET http://{node_ip}/stream`
- **Details:**
  - One socket to ESP32 regardless of viewer count
  - User never connects to node directly
  - Compatible with tunnel-based remote access
  - Wired nodes only (battery nodes cannot stream)

### 6.5 Image Storage & Management
- **What:** Store snapshots, manage retention
- **Details:**
  - Storage estimate: ~12 MB/day/camera at UXGA/15min interval
  - Timelapse generation from stored snapshots
  - Retention policy needed (user-configurable)

---

## 7 — Command Queue & Delivery

### 7.1 Command Queue (SQLite)
- **What:** Store pending commands for nodes
- **Details:**
  - Per-node queue in SQLite
  - Priority ordering (hub decides delivery order)
  - Commands that trigger reboot (config, ota) must be delivered last in a batch
  - Track acknowledgment status per command

### 7.2 Wired Node Command Delivery
- **What:** Push commands immediately via MQTT
- **Topic:** `nodegarden/{node_id}/cmd`
- **Details:**
  - Node processes immediately (persistent connection)
  - Hub tracks ack on `nodegarden/{node_id}/status`
  - If no ack within timeout → re-send (all commands are idempotent)

### 7.3 Battery Node Command Protocol (Consent-Based)
- **What:** Respond to battery node's implicit "anything for me?" after publish
- **Trigger:** Battery node publishes measurements (node is briefly awake)
- **Responses:**
  - `{"cmd": "none"}` — no pending commands
  - `{"cmd": "queue", "count": N}` — N commands follow
- **Then:** Deliver exactly N commands sequentially, wait for ack on each
- **Timeout:** Node waits 10 seconds for initial response. No response = node continues normally.

### 7.4 Command Types Hub Must Support

> **A3 implementation status (2026-08-09):** The current universal firmware
> implements only Config and Calibration handlers. Find, `on_demand`, Sleep,
> OTA apply, and Snapshot Request remain planned contract entries and are
> projected/returned as `firmware_not_supported`; no fake command is created.
> Every implemented command and Ack carries the same persistent `command_id`.
> Battery/Backup delivery is permitted whenever canonical connectivity is
> online; otherwise the SQLite row remains pending until contact or expiry.

| Command | Hub Builds | Hub Sends On | Expects Ack |
|---|---|---|---|
| `config` | Full config payload | `{node_id}/cmd` | `applied` or `rejected` + reason |
| `calibrate` | `{"cmd":"calibrate","device":"<id>"}` | `{node_id}/cmd` | `started` or `rejected` |
| `calibrate_save` | slope + offset | `{node_id}/cmd` | `applied` or `rejected` |
| `calibrate_abort` | device_id | `{node_id}/cmd` | `applied` or `rejected` |
| `ota` | target_version + download URL | `{node_id}/cmd` | `applied`, `rejected`, or `already_current` |
| `find` | `{"cmd":"find"}` | either cmd topic | `applied` |
| `on_demand` | `{"cmd":"on_demand"}` | `{node_id}/cmd` | `applied` |
| `sleep` | `{"cmd":"sleep"}` | `{node_id}/cmd` | `applied` or `rejected` (if calibrating) |
| `image_ack` | `{"cmd":"image_ack","ts":...}` | `{node_id}/cmd` | None expected |

### 7.5 Command Idempotency Awareness
- **What:** Hub must handle re-delivery gracefully
- **Details:**
  - `config`: node rejects if config_version timestamp
 not > current
  - `ota`: node returns `already_current` if already on target version, or `ota_in_progress`
  - `find`: harmless repeat
  - `on_demand`: timer resets
  - All others: safe to re-send

### 7.6 OTA-Specific Requirements
- **What:** Host firmware binary, manage OTA delivery
- **Details:**
  - Serve firmware binary via HTTP (node downloads from hub)
  - Include target_version and checksum in OTA command
  - Battery gate: nodes < 20% reject OTA — hub should not attempt
  - Track OTA status per node
  - 60-second validation window after OTA reboot — if node doesn't call esp_ota_mark_app_valid(), automatic rollback
  - OTA Command Payload:

```
{
  "cmd": "ota",
  "target_version": "0.2.0",
  "url": "http://nodegarden.local/api/ota/firmware.bin",
  "checksum": "sha256:ab3f..."
}
```

---

## 8 — Calibration

### 8.1 Initiate Calibration
- **What:** Send calibrate command for a specific device
- **Prerequisite check:** If battery node, verify node is in on_demand runtime_mode before sending
- **Topic:** `nodegarden/{node_id}/cmd`
- **Payload:** `{"cmd": "calibrate", "device": "<device_id>"}`

### 8.2 Monitor Calibration Stream
- **What:** Receive and analyze raw ADC stream during calibration
- **Trigger:** Node publishes calibration payloads with `"calibrating": true`
- **Topic:** `nodegarden/{node_id}/{measurement_id}` (same measurement topic)
- **Stability detection:** < 0.5% drift over 10 seconds
- **UI:** Show live raw values, stability indicator, reference point confirmation buttons

### 8.3 Calculate Coefficients
- **What:** Compute slope + offset from two confirmed reference points
- **Formula:** Linear 2-point calibration
- **Storage:** Hub stores raw reference points + calculated coefficients in SQLite

### 8.4 Push Coefficients
- **What:** Send calibrate_save with slope + offset
- **Payload:** `{"cmd": "calibrate_save", "device": "<id>", "slope": <float>, "offset": <float>}`

### 8.5 Abort Calibration
- **What:** Cancel calibration session
- **Payload:** `{"cmd": "calibrate_abort", "device": "<id>"}`

### 8.6 Calibration Timeout Warning
- **What:** Warn user if probe never stabilises
- **Trigger:** 5 minutes (configurable) without stable reading during calibration
- **Details:** Hub-side only. Node streams indefinitely.

---

## 9 — Offline Detection

### 9.1 Track Liveness and Flag Offline Nodes
- **What:** Apply the canonical [liveness and measurement-staleness contract](api_endpoints.md#liveness-and-measurement-staleness).
- **Hub-specific details:**
  - `"restart": true` in cmd_ack suppresses offline alerts during the reboot grace window.
  - Offline transitions notify the user through the configured notification channel.

### 9.2 Detect Safe Mode
- **What:** Recognize node in safe_mode
- **Trigger:** Payload contains `"runtime_mode": "safe_mode"`
- **UI:** Display safe mode status and only a reported stable reason code;
  never infer repeated crashes from diagnostics.
- **Current implementation:** Hub persistence, Assessment normalization,
  lifecycle events, and runtime reconciliation are implemented. Automatic
  firmware Safe Mode detection/entry/exit is not; Safe Mode is externally or
  firmware reported only.

### 9.3 Detect Conservation Mode
- **What:** Recognize battery node in conservation mode
- **Trigger:** Payload contains `"runtime_mode": "conservation"`
- **UI:** Alert user that battery is low, intervals are doubled

---

## 10 — Live Reconfiguration

### 10.1 Push Updated Config
- **What:** Send new config to provisioned node
- **Topic:** `nodegarden/{node_id}/cmd` (provisioned topic, not unprovisioned)
- **Details:**
  - Same config payload structure as initial push
  - config_version must increment
  - Same validation rules apply on node side
  - Node reboots after successful apply

### 10.2 Handle Reboot Grace Window
- **What:** Suppress false offline alerts after reconfig
- **Trigger:** cmd_ack contains `"restart": true`
- **Details:** Grace window covers WiFi reconnect + first read cycle

### 10.3 On-Demand Flag Awareness
- **What:** If node is in on_demand mode when reconfig sent, node writes on_demand flag to NVS before restarting
- **Hub implication:** After reboot, node re-enters on_demand mode. Hub should expect this and maintain the session context.

---

## 11 — Timekeeping

### 11.1 Run NTP Server
- **What:** Hub runs a lightweight NTP server as a Docker container
- **Trigger:** Hub startup
- **Details:**
  - Nodes sync against hub, not the internet
  - If hub has internet → syncs upstream via standard NTP
  - If no internet → hub clock is the reference (all nodes consistent with each other)

### 11.2 NTP Re-Sync Configuration
- **What:** Configurable NTP re-sync interval per node
- **Defaults:** 6 hours (wired), 24 hours (battery)
- **Pushed via:** Config command

### 11.3 Timestamp Drift Detection (Optional)
- **What:** Compare node timestamps against broker receive timestamps
- **Trigger:** Growing divergence signals missed NTP syncs
- **Alert:** User notification if drift exceeds configurable threshold (e.g. 5 minutes)

---

## 12 — BLE Provisioning (Hub-Initiated)

### 12.1 BLE Connection to Nodes
- **What:** Hub initiates BLE connection on demand (when ever node offline
  detection triggers or user klicks "reprovisioning" in ui)to nodes in Tier 2 
  recovery
- **Details:**
  - ECDH key exchange for encrypted channel
  - Send WiFi credentials over encrypted BLE
  - ~10m range limitation
- **Open question:** Does the Pi have BLE hardware? If using Bluetooth adapter, Docker container needs access.

---

## 13 — Data Model Requirements (Derived)

### SQLite Tables (at minimum)

| Table | Key Fields | Purpose |
|---|---|---|
| nodes | node_id, name, garden_id, system_id, board_type, fw_version, ip, last_seen, power_policy, runtime_mode, provisioned | Node registry |
| gardens | garden_id, name | Garden grouping |
| systems | system_id, garden_id, name | System sub-grouping |
| node_configs | node_id, config_version, config_json, pushed_at, status | Config history |
| command_queue | node_id, cmd_type, payload, status, created_at, acked_at | Pending commands |
| calibrations | node_id, device_id, slope, offset, raw_ref_points, calibrated_at | Calibration history |
| board_profiles | board_id, name, pin_map, power_defaults, i2c_pins | Board definitions |

### InfluxDB Measurements

| Measurement | Tags | Fields |
|---|---|---|
| sensor_data | node_id, measurement_id, unit | value, raw (if ADC) |
| diagnostics | node_id | i2c_resets, heap_free, heap_min, wifi_reconnects, mqtt_reconnects, watchdog_resets |
