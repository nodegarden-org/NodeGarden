# NodeGarden — Architecture Reference

> For the current runtime, start with [How NodeGarden works](development/architecture.md).
> This reference also preserves design scenarios, including proposed
> clients, power modes and failure handling.

---

## Project Summary

NodeGarden is a self-hosted hydroponics monitoring platform.
ESP32 sensor/camera nodes talk to a local hub, which runs the backend,
database, and a web UI with a garden illustration and real-time data.

**Core principles:**
- FOSS core (AGPL-3.0-only), closed-source allowed for paid cloud layer
- Runs fully local — no cloud dependency for free tier
- Plugin API with hookable events from day one
- Multi-garden-aware data model from day one
- USB installs and provisions boards. [Controlled V1 updates](api_endpoints.md#current-ota-behavior)
  are available for eligible nodes during supervised Closed Alpha qualification.
- Zero-config where possible, guided setup where not, never "go edit a config file"

---

## High-Level Architecture

```
┌──────────────────────────────────────────────────────────────┐
│                         USERS                                │
│                                                              │
│  ┌──────────────┐  ┌─────────────┐  ┌──────────────────────┐ │
│  │ Web Browser  │  │ Mobile App  │  │ Remote Access        │ │
│  │ (local)      │  │ (local)     │  │ (tunnel, Pro tier)   │ │
│  └──────┬───────┘  └──────┬──────┘  └──────────┬───────────┘ │
└─────────┼─────────────────┼────────────────────┼─────────────┘
          │ HTTP/WS         │ HTTP/WS            │ Tunnel
          └────────┬────────┘                    │
                   ▼                             ▼
┌──────────────────────────────────────────────────────────────┐
│                     HUB (Raspberry Pi)                       │
│                                                              │
│  ┌─────────┐  ┌──────────┐  ┌─────────┐  ┌───────────┐       │
│  │ Frontend│  │ FastAPI  │  │ MQTT    │  │ InfluxDB  │       │
│  │ (React) │  │ Backend  │  │Mosquitto│  │   1.8     │       │
│  └─────────┘  └──────────┘  └─────────┘  │+ SQLite   │       │
│                                          └───────────┘       │
│  All services in Docker Compose                              │
└──────────────────────────▲───────────────────────────────────┘
                           │ MQTT over WiFi
            ┌──────────────┼─────────────┐
            │              │             │
       ┌────▼────┐   ┌─────▼───┐   ┌─────▼───┐
       │  Node   │   │  Node   │   │ Camera  │
       │ Devices │   │ Devices │   │ Snapshot│
       │ (ESP32) │   │ (ESP32) │   │(ESP32-  │
       │         │   │         │   │  CAM)   │
       └─────────┘   └─────────┘   └─────────┘
```

---

## Layer 1: ESP32 Node Firmware



### Firmware Fundamentals


#### Stack

- **Framework:** PlatformIO + Arduino
- **Language:** C/C++ (Arduino ecosystem)


#### One Firmware, Runtime Configuration

There is **one universal application binary per firmware target** that ships
with all sensor drivers included. Users do NOT compile firmware or select
variants.

A *firmware target* is one MCU family plus the build that serves it. Today
there is exactly one, `esp32`, shared by every supported board — the DevKit
30-pin and 38-pin, the FireBeetle 2 ESP32-E and the ESP32-CAM all run the
identical application image. Additional ESP32 MCU families can introduce
another firmware target without changing board-level provisioning semantics.

The application and the node's credentials live in separate areas of the
ESP32's flash memory:

```
ESP32 Flash Memory Layout:
┌─────────────────────┐
│ Bootloader          │  ← System, from the firmware target bundle
├─────────────────────┤
│ Partition Table     │  ← System, from the firmware target bundle
├─────────────────────┤
│ NVS (config data)   │  ← WiFi creds, hub address, board profile — per device
├─────────────────────┤
│ OTA data            │  ← Which app slot boots; initialised at factory flash
├─────────────────────┤
│ Firmware (app)      │  ← Universal within the firmware target
├─────────────────────┤
│ OTA slot            │  ← Second app slot for firmware updates
└─────────────────────┘
```

This separation means WiFi credentials can be flashed alongside the firmware
in a single operation — the node arrives on the network pre-configured.

##### Factory Flash vs OTA

These are different artifact sets and must not be conflated:

```
Factory flash  →  firmware target bundle + per-device NVS image
OTA            →  application image only
```

A factory flash starts from a fully erased chip, so it must write everything
the chip needs to boot: bootloader, partition table, OTA-data initialiser,
application and NVS. An OTA update replaces only the application, into the
inactive app slot — the boot artifacts are already in place.

The target bundle is static, non-secret and shared by every node of that
target. The NVS image is generated per physical device and holds live
credentials. That boundary is the reason the bundle can be cached and served
freely while the provisioning image is never cached, never logged and never
persisted.


#### Device & Driver Architecture

All device drivers are compiled into the universal application binary for its
firmware target at flash time. No driver is downloaded or pushed later. The
config push activates which drivers run and on which pins — the code is
already there.

##### Driver Layer

The driver layer is the only place in the firmware that knows about specific
hardware. Everything downstream — MQTT, the hub, the database, the UI — is
completely hardware-agnostic.

Every driver follows the same pattern: read hardware, apply conversion
parameters from NVS (if any), output one or more measurements, each 
measurement has value + unit. What varies is where the parameters come 
from and how often they change.

Three categories of conversion parameters:

- **Factory-calibrated** (BME280, DS18B20, BH1750): No parameters in NVS.
  The chip's internal calibration is sufficient. Nothing to configure.
- **Config-parametrised** (generic_analog, analog_soil):
  Scaling parameters (raw ADC anchors v_min/v_max, output range, unit)
  from the config push during onboarding. Only changes when the physical
  setup changes.
- **User-calibrated** (pH, EC): Slope + offset from the calibration
  wizard. Probes drift — recalibration needed every few weeks.

**Configuration is device-based.** A device is a hardware-backed driver
instance configured on the node. A measurement is a named output
channel emitted by a device.

Scheduling and intervals apply at the device level. MQTT publishing
applies at the measurement level.

For single-output drivers, device ID and measurement ID are identical
(e.g. ph_1 → ph_1). For multi-output drivers, measurement IDs are
derived deterministically from the **trailing integer of the device_id**
(prefix-agnostic), e.g. bme280_1 → air_temp_1, humidity_1, pressure_1
and bmp280_1 → air_temp_1, pressure_1 (no humidity — BMP280 has no
humidity sensor). A device_id like air_1 with type bmp280 also yields
air_temp_1, pressure_1. Multi-output types without a trailing integer
are rejected. See CONTRACT_FREEZE_custom_types.md for the full map.


```
                Configured device
      (e.g. ph_1, ec_1, water_temp_1, bme280_1)
                       │
                       ▼
┌──────────────────────────────────────────────────────────────┐
│                        Driver Layer                          │
│                                                              │
│  Every driver instance:                                      │
│  1. Reads hardware (ADC, I2C register, pulse, ...)           │
│  2. Applies conversion/calibration parameters from NVS       │
│  3. Emits measurements                                       │
│                                                              │
│  Single-output examples:                                     │
│  • ph_1         → ph_1                                       │
│  • ec_1         → ec_1                                       │
│  • water_temp_1 → water_temp_1                               │
│                                                              │
│  Multi-output examples:                                      │
│  • bme280_1     → air_temp_1, humidity_1, pressure_1         │
│  • bmp280_1     → air_temp_1, pressure_1  (no humidity)      │
│                                                              │
│  Parameter source varies per device:                         │
│  • Factory-calibrated: none needed                           │
│  • Config-parametrised: from config push (once)              │
│  • User-calibrated: from calibration push (periodic)         │
└───────────────────────────┬──────────────────────────────────┘
                            │
                            ▼
              ┌────────────────────────────────┐
              │          MQTT Publish          │
              │  one message per measurement   │
              │  value + unit                  │
              │  + raw (ADC-based only)        │
              └────────────────────────────────┘
```

##### Analog Devices

ADC-based drivers are all **single-output devices**. This means
the configured device emits exactly one measurement, so `device_id` and
`measurement_id` are identical.

Examples:

- `ph_1`             → device `analog_ph`      → emits measurement `ph_1`
- `ec_1`             → device `analog_ec`      → emits measurement `ec_1`
- `soil_moisture_1`  → device `analog_soil`    → emits measurement `soil_moisture_1`
- `generic_analog_1` → device `generic_analog` → emits measurement `generic_analog_1`

The driver reads the raw ADC integer (0-4095) and applies conversion
parameters stored in NVS. What those parameters are depends on the
driver category:

- **User-calibrated (`analog_ph`, `analog_ec`):** Slope + offset from the
  calibration wizard. `value = raw * slope + offset`. Before first
  calibration, the node publishes the raw ADC value with an
  `"uncalibrated": true` flag.
- **Config-parametrised (`analog_soil`, `generic_analog`):**
  Scaling parameters from the config push — `v_min`/`v_max` as **raw ADC
  anchors (0–4095, not volts)**, output range, unit. The driver maps the
  raw ADC reading through these anchors to the configured output range.
  Without scaling parameters the node publishes raw evidence flagged
  `unscaled`. A non-empty set requires `v_min`, `v_max`, `out_min`,
  `out_max` and `unit`. See [analog scaling](api_endpoints.md#analog-scaling--apinodesnode_iddevicesdevice_idanalog-scaling).

All measurements emitted by ADC-based devices include a `raw` field with
the ADC integer (0-4095). This enables retroactive recalibration from
historical data and provides a stable debugging baseline.

**ADC1 constraint:** All analog devices and power-signal ADC pins
(`battery_adc_pin`, `usb_detect_pin`) must be assigned to ADC1-capable
GPIOs. The ESP32's ADC2 block shares hardware with the WiFi radio — 
ADC2 pins return corrupted readings while WiFi is active. 

Since wired-policy and backup-policy nodes maintain a persistent WiFi 
connection, ADC2 pins are never usable for analog reads in these modes. 

Battery-policy nodes read devices before WiFi connect, but the universal 
firmware does not distinguish — ADC1 is required for all analog assignments 
regardless of power policy.

The board profile and pin compatibility guardrails enforce this: only
ADC1-capable pins appear in analog device dropdowns during onboarding.

##### I2C and One-Wire Devices

I2C and One-Wire drivers convert hardware data to real units internally
using the chip's factory calibration or protocol-defined conversion.

The node publishes the converted measurements directly. No `raw` field
is included — the pre-conversion register or bus value has no practical
use for the end user or the hub.

Most I2C and One-Wire drivers in Phase 1 are factory-calibrated and
require no conversion parameters in NVS.

These drivers follow the same device/measurement model as the rest of
the firmware:

- **Single-output devices** emit exactly one measurement, so
  `device_id` and `measurement_id` are identical.
- **Multi-output devices** emit multiple measurements from one device read.

Examples:

  - `water_temp_1` configured as `ds18b20` emits `water_temp_1`
  - `lux_1`        configured as `bh1750`  emits `lux_1`
  - `bme280_1`     configured as `bme280`  emits: `air_temp_1`, `humidity_1`, `pressure_1`

A multi-output device is read once per due interval. All measurements
emitted from that read share the same timestamp and are published
individually on their own MQTT topics.

For DS18B20, Phase 1 standard mode assumes one probe per configured
bus pin. If multiple DS18B20 probes are configured on the same bus in
custom mode, each probe becomes its own device entry and is bound by
ROM code.


#### Flashing Workflow

The ESP32 node is prepared for configuration through a single flashing step.
The chip is erased and then written from one **canonical flash plan**:

```
board profile
      ↓
firmware target        (explicit mapping — never guessed from a name)
      ↓
static target bundle   bootloader + partition table + OTA-data init
      +                application (the OTA unit, from the firmware store)
generated NVS image    WiFi creds + MQTT credentials + board profile
      ↓
canonical flash plan
      ↓
Hub Direct  |  Web Serial  |  Download Package
```

The Hub supplies the target layout. Preparing the plan before erase
reduces the risk of missing artifacts. Target checks differ by path,
and an interrupted write can leave a board unbootable.

So a single flash still delivers all four things at once:

- Application binary (universal within the firmware target)
- Board profile (hardware configuration)
- Initial node configuration (including WiFi credentials, if provided)
- MQTT Authentication Details

plus the system artifacts the erased chip needs in order to start at all.

**Flashing Sequence**


```
User plugs ESP32 into:
    │
    ├── Laptop / Desktop (Web Serial)
    │
    ├── Raspberry Pi (hub-direct flashing)
    │
    └── Offline Flashing (Edge Case)
           │
           ▼
User opens hub UI → "Flash New Nodes"
           │
           ▼
User selects board profile
           │
           ▼
User enters WiFi credentials (optional, recommended)
           │
           ▼
User starts flash
           │
           ▼
Firmware + config + board profile written to flash/NVS
           │
           ▼
User unplugs device
           │
           ▼
Node is ready for deployment
```

##### Flashing Paths

> [!WARNING]
> Confirm the physical board and reconcile any active or uncertain operation
> before erase. Only a [targeted Hub-direct reinstall](FIRMWARE_ALPHA_CONTRACT.md#10-reinstall-semantics)
> checks an expected node ID. The short ID alone cannot prove identity.
> Never use another path to bypass a refusal.


###### Path A: Browser Web Serial (Computer-connected)

The browser writes the Hub-supplied files over Web Serial on a compatible
computer. Use the [supervised installation guidance](user-guide/firmware-updates.md).
Software acceptance leaves physical verification open.

###### Path B: Hub-Direct Flashing (ESP32 connected to Raspberry Pi)

The Hub runs the flash worker and the browser follows the session.
A serial port alone cannot identify the attached board. See the
[Hub-direct request and guards](api_endpoints.md#flashing--apiflash).

###### Path C: Offline/manual flashing (edge case):

The downloaded package includes a Python flasher and a provisioning
image containing credentials. Protect the entire archive. This path
does not perform the targeted reinstall check.


#### Board Profiles

NodeGarden supports multiple ESP32-based boards. Within a firmware target the
application is one universal binary — board-specific behavior comes from a
**board profile** stored in the ESP32's NVS alongside WiFi credentials.

A board profile and a firmware target answer different questions, and every
flashable profile names its target explicitly:

```
Firmware Target  = processor / build / runtime compatibility
                   (which compiled artifacts this chip needs to boot)

Board Profile    = pins, buses, power hardware, camera capability,
                   board-specific runtime facts
```

Many board profiles reference one firmware target. All current profiles
reference `esp32`.

**Why Multi-Board?**

The ESP32 chip is identical across all supported boards — same silicon,
same instruction set, same WiFi/BLE stack. What differs is which GPIOs
are broken out to pins, what power management components surround the chip,
and the physical dimensions. Users should not be locked into a single board.

##### Board Profile Structure

A board profile is a small data structure written to NVS during the flash
step. It tells the firmware how to map devices to pins and what power
hardware is available.

For fixed shared interfaces such as I2C, the board profile defines the
physical bus pins. The firmware does not assume a global I2C pin pair.

Each board profile specifies exactly one supported I2C SDA/SCL pair.
Custom mode can assign devices to the I2C bus, but it cannot change
the underlying I2C pins.

The standard pinout and custom pin dropdowns in the hub UI adapt to the
selected board profile. Pin compatibility guardrails still apply — the
dropdowns only show devices electrically compatible with each pin, but
the available pins themselves come from the board profile.

###### Power-Signal Configuration

Power-related runtime decisions — battery percentage calculation, USB
presence detection, and backup mode switching — depend on a small set
of hardware signal inputs. Not every board exposes these signals, and
not every board exposes them on the same pins.

The board profile may provide **default values** for boards that expose
power signals in a known way — for example the FireBeetle's built-in
battery voltage divider on GPIO34. These defaults are used automatically
in standard mode.

In **custom mode**, the user may override or supplement these defaults —
for example by assigning a manually wired voltage divider on a generic
DevKit to a specific ADC pin.

A power-related feature is only unavailable when there is neither a
board-profile default nor a custom-mode override for the required
signal.

After onboarding, the hub resolves both sources into one final
**effective node configuration** and pushes it to the node. The firmware
evaluates only these final effective fields and does not distinguish
whether a value originated from the board profile or from custom mode.

Effective power-signal fields:

| Field                      | Required for        | Notes                                    |
|----------------------------|---------------------|------------------------------------------|
| `battery_adc_pin`          | `battery`, `backup` | ADC1-capable GPIO measuring battery voltage |
| `battery_voltage_divider`  | `battery`, `backup` | Multiplier: ADC voltage → real battery voltage |
| `usb_detect_pin`           | `backup`            | ADC1-capable GPIO on 5V line              |


##### Phase 1 Supported Boards

| Board                        | Reference layout              | Deep Sleep | Battery?            | Camera? | Notes                           |
|------------------------------|-------------------------------|------------|---------------------|---------|---------------------------------|
| ESP32 DevKit 30-pin          | DOIT ESP32 DEVKIT V1          | ~5-15 mA   | ext. voltage divider| No      | What most users already own     |
| ESP32 DevKit 38-pin          | Espressif ESP32-DevKitC V4    | ~5-15 mA   | ext. voltage divider| No      | Also breaks out GPIO0 and the six SPI-flash pins |
| DFRobot FireBeetle 2 ESP32-E | DFRobot DFR0654               | ~10 µA     | Excellent           | No      | Recommended for battery nodes; 20 GPIOs, no GPIO32/33 |
| ESP32-CAM (AI-Thinker)       | AI-Thinker ESP32-CAM          | N/A        | Wired recommended   | Yes     | Camera node; almost every pin is already spoken for |

A board profile names ONE concrete reference layout, not a class of boards.
Clones differ in silkscreen and occasionally in which pins reach the header, so
the guide's answer is "your board may look slightly different — match the
printed labels", which only works because the profile commits to a reference.

The two DevKits are the same silicon but NOT the same board: the 38-pin variant
brings GPIO0 and the SPI-flash pins (GPIO6-11) out to the header. Those flash
pins are physically present and electrically fatal, which is why a board profile
distinguishes "not on this board" from "on this board and not offered".

New boards are added as board profile definitions in
`hub/nodegarden/boards/catalog.py`. Community can contribute profiles.

---

### First Boot & Provisioning


#### First Boot Sequence

The main objective of a node after initial boot is to establish and maintain
a working wifi connection to enable communication with the hub. That way the
node is able to register for onboarding and to receive a config.


```
Node gets mounted in place
       │
       ▼
ESP32 powers on
       │
       ▼
Node derives Node ID
       │
       ▼
Wifi Credentials in NVS?
    │              │
   YES             NO
    │              │
    ▼              │
  Tier 1:          │
  Aggressive       │
  WiFi retry       │
  every 5 sec      │
  (0-2 min)        │
    │              │
  Connects?        │
  │       │        │
 YES      NO       │
  │    (after      │
  │    2 min)      │
  │       │        │
  │       └───┬────┘
  │           │
  │           ▼
  │     Tier 2: Recovery mode
  │     BLE + Captive Portal active
  │     WiFi retry every 30 sec
  │     (both run simultaneously,
  │      no button, no user action)
  │           │
  │           ▼ (WiFi connects at any point)
  ▼           │
Working ◄─────┘
as intended
  │
  ▼
Register with Node ID in hub → connect MQTT → report hardware → ready for configuration
```


#### Node ID

Node ID gets derived on boot from the ESP32's factory-burned MAC address — 
globally unique, never changes, survives flashing. The ID is the last 3 bytes of
the MAC address, hex-encoded, lowercase: `dd1e3f`.

Why last 3 bytes: the first 3 bytes are the manufacturer prefix (OUI),
often identical across ESP32s from the same batch. The last 3 bytes are
the unique part. 3 bytes = 16.7 million possible values — collision
probability across a single garden is essentially zero.

The user never interacts with the hex ID directly. They assign a human
name ("Lettuce Rack Sensor") during onboarding. The hex ID appears in
the onboarding wizard before naming as `NodeGarden-dd1e3f`, then becomes
internal plumbing.

The hub maintains a `node_id → IP address` mapping in SQLite.

This mapping is updated from the IP address explicitly published by the node
in its MQTT payloads.

- In the unprovisioned state, the node includes its local IP address in
  `hardware_info`.
- In the provisioned state, the node includes its local IP address in every
  measurement or status payload.

If the IP changes (for example after DHCP renewal, reconnect, or router reboot),
the hub updates the mapping from the next received payload automatically.

MQTT broker connection metadata may be used for diagnostics or plausibility
checks, but is not part of the primary protocol contract.


#### WiFi Provisioning

Node communication with hub is mainly based on a wireless network. Therefore,
a sufficient WiFi connection has first to be established. WiFi provisioning
includes the following three methods:

##### Method 1: USB Flash with Credentials (primary)

The default setup method. WiFi credentials are written to the ESP32's NVS
partition during the same flash operation as the firmware. The node boots
with WiFi already configured — no manual provisioning step needed.

Three flashing paths are available from the same hub UI page. All produce
identical results — same firmware, same config, same NVS contents.

See ##### Flashing Paths for further information.


##### Method 2: BLE Provisioning (automatic fallback)

Used when USB flash isn't available, or when a node needs new WiFi
credentials (wrong credentials entered at flashing, password change, new router).

The ESP32 has WiFi and BLE on the same chip. When node firmware boots with no
WiFi configured, it enters BLE advertising mode — broadcasting only its node ID 
and "I need provisioning."

**How BLE works:**
1. Hub initiates a BLE connection to the node
2. Both devices perform ECDH key exchange:
   - Hub sends its public key
   - Node sends its public key
   - Both independently derive the same shared secret
   - Protects against passive eavesdropping, not active
     man-in-the-middle
3. All further communication encrypted with the shared secret
4. Hub sends WiFi credentials over the encrypted channel
5. Node stores credentials, disconnects BLE, connects to WiFi

**Trade-off:** BLE + WiFi uses more memory on ESP32. Fine on standard ESP32,
tighter on ESP32-CAM. BLE is disabled after provisioning to free resources.
Bluetooth also only offers ~ 10m of range, therefore Node could be out of reach
for automatic self healing.

##### Method 3: Captive Portal (manual fallback)

The most hands-on option. Used when BLE isn't available, out of reach or 
as the paranoid-security option. Activates automatically alongside BLE when 
the node can't connect to WiFi.

**Flow:**
1. Node can't connect to WiFi → enters recovery mode
2. Node opens WiFi AP: `NodeGarden-dd1e3f`
3. User connects from phone/laptop
4. Captive portal serves a two-screen WiFi config flow
5. Node connects to WiFi, tries stored hub address from NVS, falls back to 
   mDNS discovery if address cannot be resolved or reached
6. Node enters normal operation
7. AP shuts down automatically once fully connected

The ESP32 runs in AP+STA mode throughout — its own access point stays
alive while it connects to the user's WiFi as a station. The user
stays connected to the captive portal and sees real-time feedback at
every step. AP and STA share one radio via time-slicing; the AP follows
the router's WiFi channel automatically on connect.

**Screen 1 — WiFi credentials (always shown):**

```
Welcome to NodeGarden!
WiFi Network: [ Select... ▼ ]
WiFi Password: [ ••••••••    ]
[ Connect ]
```

Two fields. No hub address, no device configuration. On submit, the
ESP32 attempts WiFi connection while the AP stays alive:

- WiFi fails → Screen 1 reloads: "Could not connect. Check password?"
- WiFi succeeds → node resolves the hub in three steps:
  1. Try stored hub address from NVS (IP or hostname from flashing)
  2. If that fails, try hardcoded mDNS default `nodegarden.local`
  3. If both fail → Screen 2 (manual entry)

**Screen 2 — Hub discovery failed (only if mDNS fails):**

```
Connected to WiFi ✓
Can't find your NodeGarden hub on this network.
Hub address: [ nodegarden.local     ]
ℹ If you renamed your hub, enter the custom
hostname (e.g. nodegarden-greenhouse.local).
You can also enter an IP address directly.
[ Retry ]
```

This screen only appears after a successful WiFi connection when the node cannot reach or resolve its stored hub address and fallback discovery also fails. Most users with the default hub hostname never see it. When it does appear, causes include: a changed or incorrect stored hub address, a custom hub hostname, mDNS blocked by the network (enterprise, VLANs), or the hub currently being offline.

> **Implementation status (D3.1).** Steps 1 and 2 of the discovery sequence,
> and the NVS write-back, are implemented in firmware — see *Hub endpoint
> recovery* below for exactly what the shipped code does. **Step 3 is not:**
> the captive portal has one screen today (WiFi credentials), and Screen 2
> is still a follow-up. A node that neither reaches its stored address nor
> resolves `nodegarden.local` keeps retrying both on a backoff; it does not
> currently offer manual hub entry. Every other statement about hub
> discovery in this document refers to the sequence described here.

#### Hub endpoint recovery — what the firmware actually does

`src/net/hub_endpoint.{h,cpp}` holds the policy; `main.cpp` performs the
lookup and the writes. The stored address is always the primary and is always
tried first; `nodegarden.local` is a recovery path and never replaces it
pre-emptively.

| Condition | Behaviour |
|-----------|-----------|
| MQTT connected | Nothing happens. No lookup, ever. |
| WiFi down | Nothing happens — that is WifiManager's Tier-1/Tier-2 problem. The outage window restarts when the link returns. |
| WiFi up, MQTT down < 30 s | Nothing yet. An ordinary broker restart or a slow Hub boot must not trigger discovery. |
| WiFi up, MQTT down ≥ 30 s | Resolve `nodegarden.local` over mDNS (`MDNS.queryHost`, 1.5 s). |
| Lookup returns a new address | Re-point MQTT *and* NTP at it, reconnect immediately. Nothing is written to NVS yet. |
| That address then connects | *Now* it is written to NVS, once, and becomes the primary for future boots. |
| Lookup fails, returns nothing, or returns the address already in use | Nothing changes. The known address is kept, nothing is persisted, and the existing MQTT retry/backoff continues. |
| Repeated failure | Lookups are spaced ≥ 60 s apart, so a Hub that is switched off does not become a query loop. |

mDNS is never started before WiFi is up. A resolution that never carried a
connection is never persisted, so a bad answer cannot poison NVS. Timings are
`NG_HUB_STALE_MS`, `NG_HUB_MDNS_RETRY_MS` and `NG_HUB_MDNS_QUERY_MS` in
`firmware/include/config.h`.

The name resolves only where something publishes it. An appliance install
(`--mode=appliance`) publishes and verifies `nodegarden.local`; a host-mode
install deliberately does not claim the name, so recovery there depends on the
Hub's address being stable by other means (a DHCP reservation). mDNS blocked
by the network has the same effect.

**Docker bridges and the published address.** Avahi registers address records
per interface — on an appliance that includes `docker0` and the Compose
bridge, so `nodegarden.local` has several A records. An mDNS responder answers
with the records relevant to the interface a query arrived on, so a node
querying over the LAN receives the LAN address; it is a lookup made *on the
appliance itself* that can come back with a bridge address, because that query
goes out every interface at once. The appliance install says so explicitly
when its own verification gets a bridge answer.

If a node ever did adopt an address it cannot route to, that is self-limiting:
nothing is written to NVS until the recovered address has actually carried a
connection, so the node keeps searching on the backoff and a reboot returns it
to the last address that genuinely worked.

On successful connection, the node stores the confirmed hub address in NVS and shows a confirmation:

```
Connected to WiFi ✓
This window will close in 5 seconds.
```

The AP shuts down, captive portal closes, node enters normal operation.


#### Node Registration & Hardware Reporting

Once on WiFi, the node connects to the hub's MQTT broker — a lightweight 
publish/subscribe message bus purpose-built for embedded devices. After that,
the node immediately publishes its hardware inventory to the unprovisioned topic:

```
nodegarden/unprovisioned/{node_id}/hardware_info
```

This is the hub's signal that a new node is present and ready for onboarding.
The hub adds the node to the discovery list in the onboarding wizard the moment
this message arrives.

**Board identity**

Board identity is selected at flash time, stored in NVS, and reported back by
the node. Chip-level hardware facts may refine capabilities but do not identify
the carrier board.

There is no silicon fact that distinguishes a bare 30-pin DevKit from a
FireBeetle or an ESP32-CAM — they can carry the same chip, the same flash size
and the same PSRAM, while wiring I2C to different pins. So the board is a
declaration, not a measurement: the hub writes the chosen `board_profile_id`
into `nvs.bin` at flash time, the firmware loads it at boot, and the node
publishes that exact id back in `hardware_info`. The hub stores a reported id it
recognises and records identity as `unknown` otherwise — it never guesses a
board from `chip_model`, `flash_size`, `psram_size`, or from which sensors,
camera or SD card happen to be attached.

**Hardware Inventory**

| Item                  | How detected                          | Reported to hub | Used locally for                          |
|-----------------------|---------------------------------------|-----------------|-------------------------------------------|
| Board profile id      | Flash-time declaration, read from NVS | ✓               | I2C pins, camera capability, pin validation |
| Node ID / MAC         | `esp_read_mac()`                      | ✓               | MQTT client ID, topic paths               |
| Firmware version      | Build constant                        | ✓               | OTA compatibility check                   |
| Firmware build hash   | Build constant                        | ✓               | Diagnostics                               |
| Chip model + revision | `esp_chip_info()`                     | ✓               | Diagnostics                               |
| Flash size            | `spi_flash_get_chip_size()`           | ✓               | Diagnostics                               |
| PSRAM size            | `esp_psram_get_size()`                | ✓               | Camera resolution gating                  |
| Reset reason          | `esp_reset_reason()`                  | ✓               | Crash detection, diagnostics              |
| USB present           | USB voltage ADC read                  | ✓               | Sleep behaviour, MQTT QoS                 |
| Battery voltage       | ADC read (if pin configured)          | ✓               | Battery % calculation                     |
| WiFi RSSI             | Post-connect `WiFi.RSSI()`            | ✓               | Signal quality display                    |
| Local IP address     | `WiFi.localIP()` after connect          | ✓               | Hub HTTP access, diagnostics              |
| Camera module         | `esp_camera_init()` success/fail      | ✓               | Enables camera code paths                 |
| MicroSD               | SPI mount attempt                     | ✓ (+ capacity)  | Storage mode selection                    |
| I2C bus scan          | Address scan 0x00–0x7F                | ✓ (device types)| Named driver activation, onboarding hints |
| 1-Wire bus scan       | ROM scan, match family code 0x28      | ✓ (ROM codes)   | DS18B20 binding, onboarding hints     |
| Free heap             | `esp_get_free_heap_size()`            | ✗               | Crash debugging, local log                |

For onboarding, the node also includes a reduced discovery summary 
in hardware_info. This is advisory only: it helps the hub identify likely 
attached hardware, but it does not create any device configuration automatically.


**Example `hardware_info` payload (reduced):**

```json
{
  "node_id": "dd1e3f",
  "board_profile_id": "bp_firebeetle",
  "ip": "192.168.1.47",
  "fw_version": "0.1.0",
  "fw_build_hash": "abc1234",
  "chip_model": "ESP32-D0WDQ6",
  "psram_size": 4194304,
  "discovered": {
    "i2c": ["bme280", "bh1750"],
    "onewire": { "ds18b20": ["28:FF:A1:B2:C3:01", "28:FF:D4:E5:F6:02"] }
  }
}
```

- Message is published with **retained flag** set - ensures the hub receives 
  hardware inventory if hub app restarts after the node has already published

- `board_profile_id` is the top-level board identity — the id this node was
  flashed with, verbatim from NVS. It is not part of `discovered`, which
  describes hardware found on the buses. Firmware older than this field simply
  omits it; the hub then records identity as unknown and asks during onboarding
  rather than assuming a DevKit.

- Analog pins are not scanned — they are config-driven. GPIO assignments come
  from the board profile stored in NVS.

- I2C and 1-Wire scans are used locally to determine which hardware is present
  and which driver paths are available. In custom mode, 1-Wire probe discovery
  can also serve as the basis for ROM-code-based DS18B20 device assignment.

- After publishing the hardware inventory, node waits indefinitely for a
  config push from the hub. No configured devices are read, no sleep cycles 
  run — the node just sits connected. 

- Wired and battery nodes behave identically here: the user is actively setting up, 
  so battery drain during onboarding is acceptable and not optimised against.


---

### Node Configuration

Once a node is on the network and registered, all technical configuration
happens from the hub's full web interface — not on the node itself. This
includes:

- Node naming
- Garden/system assignment
- Power Policy
- Camera settings (image quality, storage mode, buffer strategy)
- Pin mode selection (standard vs custom) / Device assignment per pin
- Device reading intervals
- Device calibration (pH, EC)

The hub pushes the configuration to the node over MQTT. The node stores it
in NVS (flash), instantiates the configured devices, and starts reporting
measurements.

**Configuration Sequence Workflow**

```
Pending node appears in onboarding wizard
(via nodegarden/unprovisioned/{node_id}/hardware_info)
       │
       ▼
┌──────────────────────────────────────────────────────────────┐
│                    HUB UI / WIZARD PHASE                    │
└──────────────────────────────────────────────────────────────┘
       │
       ▼
Identify & Name
       │
       ▼
Garden & System Assignment
       │
       ▼
Power Policy
       │
       ├─ wired
       ├─ battery
       └─ backup
       │
       ├─ If battery or backup:
       │    battery chemistry selected
       │    → hub builds battery_curve
       │
       ▼
Camera Settings (only if camera-capable board detected)
       │
       ├─ snapshot_resolution
       ├─ storage_mode
       ├─ snapshot_interval
       ├─ stream_resolution
       ├─ buffer_quality      (only if supported)
       └─ buffer_interval     (only if supported)
       │
       ▼
Pin Configuration
       │
       ├─ Standard Mode
       │    → hub expands standard wiring into devices object
       │
       └─ Custom Mode
            → hub builds devices object from user assignments
       │
       ▼
Reading Intervals
       │
       ├─ Standard Mode
       │    → one value copied to all configured devices
       │
       └─ Custom Mode
            → per-device interval map
       │
       ▼
Hub builds full runtime config payload
       │
       ├─ power_policy
       ├─ battery_curve      (if battery / backup)
       ├─ camera             (if camera enabled)
       ├─ devices
       ├─ intervals
       └─ config_version
       │
       ▼
Hub publishes config on:
nodegarden/unprovisioned/{node_id}/cmd
       │
       ▼
┌──────────────────────────────────────────────────────────────┐
│                 NODE APPLY / COMMIT PHASE                   │
└──────────────────────────────────────────────────────────────┘
       │
       ▼
Node validates config in RAM
       │
       ├─ ANY check fails
       │     │
       │     ▼
       │   Publish reject ack on:
       │   nodegarden/unprovisioned/{node_id}/status
       │
       │   Example:
       │   {"cmd":"config","status":"rejected","reason":"..."}
       │
       │   Stay unprovisioned
       │   Keep subscription:
       │   nodegarden/unprovisioned/{node_id}/cmd
       │
       └─ ALL checks pass
             │
             ▼
       Serialize config package
       (header + payload + crc32)
             │
             ▼
       Write blob to inactive NVS slot
             │
             ▼
       Read back and verify
       (length + crc32)
             │
             ├─ verification fails
             │    │
             │    ▼
             │  Publish reject ack on:
             │  nodegarden/unprovisioned/{node_id}/status
             │
             │  Active slot unchanged
             │  Stay unprovisioned
             │
             └─ verification passes
                  │
                  ▼
            Switch active_slot pointer
                  │
                  ▼
            Publish applied ack on:
            nodegarden/unprovisioned/{node_id}/status

            Example:
            {"cmd":"config","status":"applied","config_version":X}
                  │
                  ▼
            Unsubscribe from:
            nodegarden/unprovisioned/{node_id}/cmd
                  │
                  ▼
            Subscribe to:
            nodegarden/{node_id}/cmd
                  │
                  ▼
            All further command acknowledgments use:
            nodegarden/{node_id}/status
                  │
                  ▼
            Read all configured devices immediately
                  │
                  ▼
            Publish first emitted measurements
                  │
                  ▼
┌──────────────────────────────────────────────────────────────┐
│                 NODE ENTERS NORMAL OPERATION                │
└──────────────────────────────────────────────────────────────┘
                  │
                  ├─ wired   → continuous operation
                  ├─ battery → first publish done, then deep sleep cycle
                  └─ backup  → derive runtime_mode from usb_present
                  │
                  ▼
Optional device calibration needed?
       │
       ├─ NO
       │    ▼
       │  Configuration complete
       │
       └─ YES (pH / EC only)
            │
            ├─ Wired node:
            │    Hub sends calibration command immediately
            │
            └─ Battery node:
                 User wakes node via BOOT button first
                 (node enters On-Demand Mode)
                 Then hub sends calibration command
            │
            ▼
      Hub sends calibration command on:
      nodegarden/{node_id}/cmd
            │
            ▼
      Node enters calibration mode
      for the targeted device_id
            │
            ▼
      Node streams raw ADC readings
      (~1/sec, calibrating=true)
            │
            ▼
      Hub detects stable reference point(s)
      and computes slope + offset
            │
            ▼
      Hub sends calibrate_save on:
      nodegarden/{node_id}/cmd
            │
            ▼
      Node stores coefficients in NVS
            │
            ▼
      Publish cmd_ack on:
      nodegarden/{node_id}/status
            │
            ▼
      Resume normal operation
```


#### Onboarding Wizard

The guided flow binds the board, reviewed configuration and placement
to one [setup attempt](api_endpoints.md#guarded-configuration-requests).
The following examples illustrate device behavior. Use the API for
current request fields and recovery after an uncertain response.


##### Check pending nodes

Nodes appear as they connect and report their hardware, updating live 
via WebSocket with no page refresh needed.

See ### Onboarding Wizard for further details.


##### Identify & Name

User now has to identify and name pending nodes. Therfore, all pending nodes 
are listed and grouped by board type for easy identification. 

Within each group, reduced discovery data from hardware_info (for example 
detected I2C device types or DS18B20 probe count) helps narrow down which 
physical node is which.

```
nodegarden/unprovisioned/{node_id}/cmd
```

User simplify identifing a node with payload: `{"cmd": "find"}` to make 
the node flash its LED blue for 30 seconds.

Human names (e.g. "NFT Channel Sensor") are stored exclusively in SQLite on
the hub, mapped to the node's MAC-derived ID. The node itself never stores or
receives its name.

See ### Onboarding Wizard for further details.


##### Garden & System Assignment

Nodes are organised in two levels:

**Garden** — the top-level grouping, typically a physical location such as
"Main Greenhouse" or "Balcony Garden".

**System** — an optional sub-grouping within a garden, such as "NFT Channel"
or "Raised Bed". Useful for grouping nodes that belong to the same hydroponic
system in the dashboard, for example two nodes monitoring opposite ends of
a large NFT channel.

Both are UI concepts only — stored in SQLite on the hub, never pushed to the
node. The node has no knowledge of which garden or system it belongs to.
Reassigning a node to a different garden or system is a database-only update
with no node interaction required.

Both gardens and systems can be created inline during the onboarding wizard.


##### Power Policy

The node stores its **power policy** in NVS and derives its current
runtime behavior from that policy plus the current hardware state
(for example USB present or not).

Three power policies are available:

| Policy   | Value      | Meaning                                                                                 |
|----------|------------|-----------------------------------------------------------------------------------------|
| Wired    | `wired`    | Node is intended to run continuously with a persistent MQTT connection and no sleeping  |
| Battery  | `battery`  | Node is intended to run in deep-sleep cycles between readings                           |
| Backup   | `backup`   | Node runs continuously while USB is present and falls back to battery sleep on USB loss |

The availability of `battery` and `backup` depends on the final
effective node configuration, not the board profile alone. Board
profiles may provide default values for required power signals; in
custom mode these can be overridden or supplemented. Specifically:

- `battery` requires an effective `battery_adc_pin` and
  `battery_voltage_divider`.
- `backup` additionally requires an effective `usb_detect_pin`.

User also has the ability to enable / disable **smart battery mode**
here. If `sbm_enabled` is true in the node config, the node checks its
battery percentage against three tiers. See ##### Smart Battery Management.

See Power-Signal Configuration under Board Profile Structure for
the full model.

###### USB voltage detection

The node **detects USB presence via ADC on every cycle** — wake cycle 
for battery-policy nodes, device reading cycle for backup-policy nodes
running in continuous mode. The ADC read of the USB detect pin runs
after all device reads, before publishing.

This is what makes `backup` mode work seamlessly: the node checks the
hardware truth on each cycle and behaves accordingly. On USB loss or
return, the node immediately publishes a measurement payload that
reflects the new `runtime_mode` and `usb_present` reality before
switching behavior.

For backup-policy nodes in continuous mode, this means USB loss is
detected within one reading interval.

###### Battery curve

When power_policy is `battery` or `backup`, the hub also
pushes a battery curve as part of the config — 7 voltage-percentage
breakpoints (~56 bytes) stored in NVS. 

The node uses piecewise interpolation to calculate battery percentage from 
the raw ADC voltage reading. The hub owns the curve definition (based on 
chemistry selected during onboarding), the node owns the calculation.

Supported chemistries and their breakpoints:

**18650 Li-ion / LiPo (3.7V nominal)**
```json
[[4.20, 100], [4.00, 87], [3.80, 70],
 [3.60, 45], [3.40, 20], [3.20, 8], [2.70, 0]]
```

**2x NiMH AA (2.4V nominal)**
```json
[[2.80, 100], [2.65, 85], [2.50, 65],
 [2.40, 45], [2.30, 25], [2.20, 10], [2.00, 0]]
```

**2x Alkaline AA (3.0V nominal)**
```json
[[3.20, 100], [3.00, 80], [2.80, 60],
 [2.60, 40], [2.40, 20], [2.20, 8], [1.80, 0]]
```

NiMH and Alkaline nodes run through a boost converter. The node measures
voltage before the boost converter — the breakpoints above reflect
pre-converter voltage.

**Custom chemistry:** The user enters a min voltage (0%) and max voltage
(100%). The hub constructs a linear interpolation curve and pushes it in
the same 7-breakpoint format. Less accurate than a measured discharge curve
but functional for any chemistry not explicitly listed.


##### Camera Settings

By the time camera settings are configured, the hub already knows the node's
hardware capabilities from the inventory published at registration — specifically
PSRAM size (`esp_psram_get_size()`) and SD card presence (SPI mount attempt).
These determine which options the hub presents in the setup wizard and which
config values it pushes to the node. 

See #### Node Registration & Hardware Reporting for further details.

**Config pushed to node:**

| Setting              | Values                     | Effect on node                          |
|----------------------|----------------------------|-----------------------------------------|
| `snapshot_resolution`| `uxga` / `svga` / `vga`    | Sets camera frame size for snapshots    |
| `storage_mode`       | `sd` / `hub` / `both`      | Determines snapshot delivery path       |
| `snapshot_interval`  | seconds (e.g. `900`)       | Timer for periodic capture              |
| `stream_resolution`  | `svga` / `vga` / `qvga`    | Frame size for MJPEG live stream        |
| `buffer_quality`     | `high` / `medium` / `low`  | PSRAM buffer resolution during outage   |
| `buffer_interval`    | seconds or `same`          | Snapshot interval during WiFi outage    |

`buffer_quality` and `buffer_interval` are only sent when `storage_mode`
is `hub` and PSRAM was detected. Nodes with an SD card never receive these.

`stream_resolution` defaults to `vga` — good balance of quality and
bandwidth for a live feed. Independent from `snapshot_resolution` (snapshots),
which defaults to `uxga` for maximum detail in timelapse images.

The node stores all settings in NVS and activates its camera code paths accordingly.

##### Pin Configuration

At this point the node is physically built and connected — hardware is already
wired to the ESP32. This step maps those physical connections to the firmware
so it knows which device is configured on which pin or bus.

In technical terms, **each configured hardware element becomes a device** entry
in the node config. Single-output devices map 1:1 to one measurement.
Multi-output devices emit multiple measurements automatically.

Two modes are available: users who followed the official NodeGarden wiring guide
can select the standard pinout and simply confirm which hardware they connected.
Users who wired things their own way — different pins, additional hardware, or
custom setups — use custom mode and assign each pin or bus manually.

In the UI, users select hardware. In the technical config written to the node,
those selections become configured devices.

###### Standard Mode ("I followed the wiring guide")

Start from the measurements and physical devices, then review the
[generated wiring plan](WIRING_PLANNER.md) for this board. The planner
resolves resources and pin assignments. A device such as `bme280` can
produce several channels. A board profile alone cannot establish what
is connected.

**What a board profile knows**

A board profile answers exactly one question: *what physical and electrical
resources does this board expose?* It does not know what a pH probe needs —
that is a sensor's property, and keeping the two apart is what lets one board
serve any sensor and one sensor serve any board.

Three facts about a pin are kept separate, because collapsing them is what made
the old model lossy:

| Fact | Example |
|---|---|
| **Physical capability** — the pin exists and the silicon can do it | GPIO25 is ADC2_CH8, so it is analog-capable |
| **Standard support** — NodeGarden will hand it to a normal user | ADC2 is unreadable while Wi-Fi is on, so Standard never offers it for analog |
| **Pro warning** — possible, discouraged, allowed with a warning | GPIO12 works fine once booted, but decides flash voltage at reset |

A pin missing from a profile means *this board does not have that pin*. A pin
that is present but restricted means *this board has it and we are not offering
it*. Pro Mode informs rather than prevents: it blocks only what is structurally
impossible (SPI-flash pins, an output on an input-only GPIO) and warns about
the rest.

**Printed labels.** Users find pins by reading the silkscreen, not by counting
GPIOs. Every exposed pin therefore carries the label its reference board prints
— `VP` for GPIO36 on a DevKit, `A2` for GPIO34 on a FireBeetle — and the guide
speaks in labels while the config speaks in GPIOs. The labels are not
decoration: on an ESP32-DevKitC V4, the pin printed `D2` is GPIO9, not GPIO2.

**Restrictions** carry a severity (`hard`, `standard_exclusion`, `pro_warning`,
`conditional`), a reason, and optionally a condition naming a runtime fact.
Conditional restrictions are how shared hardware is represented honestly: on an
ESP32-CAM, GPIO13 is free *unless a microSD card is fitted*. An unresolved
condition counts as restricted — "we could not tell whether the card is using
this pin" must never read as "the pin is free".

**Power rails** are electrical identities (3V3, 5V/VIN, GND) with their printed
labels and how many pins carry them. The planner picks a rail; where multiple
GND pins exist the user is never asked to choose between them.

**Preferred resources** are the board's ordered opinion about which pin to
spend first per class (analog, 1-Wire, digital). One sensor takes the first, two
sensors take the first two. This replaces per-device board defaults like "pH is
always GPIO36" — the board owns resource *preference*, and a sensor recipe owns
resource *requirement*.

> `standard_pinout`, the pre-recipe device→pin table, is **gone** — module,
> column (migration 014) and API field, removed with the checklist that
> rendered it. Applied config revisions are untouched: the pins a node is
> actually running are historical fact and were never this table's to give.

**Sensor recipes** now hold the other half of that pairing — see
[SENSOR_RECIPE_CONTRACT.md](SENSOR_RECIPE_CONTRACT.md). A recipe answers *"what
physical hardware class does NodeGarden support for this measurement, and on
what terms?"*: terminals, supply rail, required external parts, interpretation
contract, detection reality, and the structured constraints between recipes.

The two layers stay strictly apart. A board profile never says what a pH module
needs; a recipe never names a GPIO. **The WiringPlanner** matches requirement to
resource and is the only automatic device→pin authority in the product — see
[WIRING_PLANNER.md](WIRING_PLANNER.md). It produces one deterministic WiringPlan
per config revision, carrying both the config the node receives and the resolved
physical connections a wiring guide will render.

**Untrusted board identity.** A node whose `board_identity_source` is `unknown`
must not drive automatic Standard assignment. Legacy rows kept the
`board_profile_id` the old discovery guessed, and those values look exactly like
established ones — displaying them is fine, choosing a pin because of them is
not. Only `reported` and `manual` identities are eligible.

No pin decisions, no confusion. Follow the guide, check the boxes.

See ##### Phase 1 Supported Boards for list of supported Boards.


<!-- BEGIN GENERATED board-reference (scripts/render_board_tables.py) -->

<!-- Generated from hub/nodegarden/boards/catalog.py. Do not edit by
     hand: hub/tests/test_board_profile_truth.py and
     test_board_docs_generated.py fail when this drifts. -->

Board identity is a flash-time declaration (see Board identity above).
These tables describe what each canonical board physically exposes;
which pins a given sensor gets is a planning decision made from the
preferred resources below, not a fact restated here.

**ESP32 DevKit 30-pin** — `bp_devkit30`

Reference layout: DOIT ESP32 DEVKIT V1 (30-pin)

- Exposed GPIOs: 25
- I2C bus: SDA D21 (GPIO21), SCL D22 (GPIO22)
- Power rails: 3V3 (3.3 V), VIN (5 V), GND (0 V, ×2)

Preferred resources, in the order Standard Mode should spend them:

- analog: D34 (GPIO34), D35 (GPIO35), D32 (GPIO32), D33 (GPIO33), VP (GPIO36), VN (GPIO39)
- 1-Wire: D4 (GPIO4)
- digital: D13 (GPIO13), D14 (GPIO14), D15 (GPIO15)

Exposed but not offered by Standard Mode:

| Pin | GPIO | Severity | Why |
|---|---|---|---|
| TX0 | 1 | `standard_exclusion` | UART0 — the USB serial console used for flashing and logs |
| RX0 | 3 | `standard_exclusion` | UART0 — the USB serial console used for flashing and logs |
| D12 | 12 | `standard_exclusion` | Sampled at reset to select flash voltage; an attached sensor can stop the board booting |
| D21 | 21 | `standard_exclusion` | Reserved for the board's shared I2C bus (SDA) |
| D22 | 22 | `standard_exclusion` | Reserved for the board's shared I2C bus (SCL) |

---

**ESP32 DevKit 38-pin** — `bp_devkit38`

Reference layout: Espressif ESP32-DevKitC V4 (38-pin)

- Exposed GPIOs: 32
- I2C bus: SDA IO21 (GPIO21), SCL IO22 (GPIO22)
- Power rails: 3V3 (3.3 V), 5V (5 V), GND (0 V, ×3)

Preferred resources, in the order Standard Mode should spend them:

- analog: IO34 (GPIO34), IO35 (GPIO35), IO32 (GPIO32), IO33 (GPIO33), VP (GPIO36), VN (GPIO39)
- 1-Wire: IO4 (GPIO4)
- digital: IO13 (GPIO13), IO14 (GPIO14), IO15 (GPIO15)

Exposed but not offered by Standard Mode:

| Pin | GPIO | Severity | Why |
|---|---|---|---|
| IO0 | 0 | `standard_exclusion` | Selects download mode at reset; holding it low prevents normal boot |
| TX0 | 1 | `standard_exclusion` | UART0 — the USB serial console used for flashing and logs |
| RX0 | 3 | `standard_exclusion` | UART0 — the USB serial console used for flashing and logs |
| CLK | 6 | `hard` | Wired to the SPI flash the chip executes from; using it halts the node |
| D0 | 7 | `hard` | Wired to the SPI flash the chip executes from; using it halts the node |
| D1 | 8 | `hard` | Wired to the SPI flash the chip executes from; using it halts the node |
| D2 | 9 | `hard` | Wired to the SPI flash the chip executes from; using it halts the node |
| D3 | 10 | `hard` | Wired to the SPI flash the chip executes from; using it halts the node |
| CMD | 11 | `hard` | Wired to the SPI flash the chip executes from; using it halts the node |
| IO12 | 12 | `standard_exclusion` | Sampled at reset to select flash voltage; an attached sensor can stop the board booting |
| IO21 | 21 | `standard_exclusion` | Reserved for the board's shared I2C bus (SDA) |
| IO22 | 22 | `standard_exclusion` | Reserved for the board's shared I2C bus (SCL) |

---

**DFRobot FireBeetle 2 ESP32-E** — `bp_firebeetle`

Reference layout: DFRobot FireBeetle 2 ESP32-E (DFR0654)

- Exposed GPIOs: 20
- I2C bus: SDA SDA (GPIO21), SCL SCL (GPIO22)
- Power rails: 3V3 (3.3 V), VCC (4.7 V), GND (0 V, ×2)

Preferred resources, in the order Standard Mode should spend them:

- analog: A2 (GPIO34), A3 (GPIO35), A0 (GPIO36), A1 (GPIO39)
- 1-Wire: D12 (GPIO4)
- digital: D7 (GPIO13), D6 (GPIO14), D2 (GPIO25), D3 (GPIO26)

Exposed but not offered by Standard Mode:

| Pin | GPIO | Severity | Why |
|---|---|---|---|
| D5 | 0 | `standard_exclusion` | Selects download mode at reset; holding it low prevents normal boot |
| TXD | 1 | `standard_exclusion` | UART0 — the USB serial console used for flashing and logs |
| RXD | 3 | `standard_exclusion` | UART0 — the USB serial console used for flashing and logs |
| D13 | 12 | `standard_exclusion` | Sampled at reset to select flash voltage; an attached sensor can stop the board booting |
| SDA | 21 | `standard_exclusion` | Reserved for the board's shared I2C bus (SDA) |
| SCL | 22 | `standard_exclusion` | Reserved for the board's shared I2C bus (SCL) |

---

**ESP32-CAM AI-Thinker** — `bp_esp32cam`

Reference layout: AI-Thinker ESP32-CAM

- Exposed GPIOs: 10
- I2C bus: SDA IO14 (GPIO14), SCL IO15 (GPIO15)
- Power rails: 3V3 (3.3 V), 5V (5 V), GND (0 V, ×3)

Preferred resources, in the order Standard Mode should spend them:

- analog: — none —
- 1-Wire: — none —
- digital: — none —

Exposed but not offered by Standard Mode:

| Pin | GPIO | Severity | Why |
|---|---|---|---|
| IO0 | 0 | `hard` | Wired to the camera module (XCLK) |
| U0T | 1 | `standard_exclusion` | UART0 — the USB serial console used for flashing and logs |
| IO2 | 2 | `conditional` | Shared with the on-board microSD slot (HS_DATA0) |
| U0R | 3 | `standard_exclusion` | UART0 — the USB serial console used for flashing and logs |
| IO4 | 4 | `conditional` | Shared with the on-board microSD slot (HS_DATA1) |
| IO12 | 12 | `standard_exclusion` | Sampled at reset to select flash voltage; an attached sensor can stop the board booting |
| IO13 | 13 | `conditional` | Shared with the on-board microSD slot (HS_DATA3) |
| IO14 | 14 | `standard_exclusion` | Reserved for the board's shared I2C bus (SDA) |
| IO15 | 15 | `standard_exclusion` | Reserved for the board's shared I2C bus (SCL) |
| IO16 | 16 | `conditional` | Wired to the PSRAM chip select; the camera needs that memory |

---

<!-- END GENERATED board-reference -->


###### Custom Mode ("I know what I'm doing")

For power users who want non-standard configurations: multiple pH devices,
float switches, persistent digital contacts, or other custom setups. Each pin gets a
dropdown showing only the device or device types electrically compatible with 
that pin. Available pins are determined by the board profile stored in NVS.

In technical terms, custom mode builds the node's `devices` object.
Single-output selections such as `analog_ph`, `analog_ec`, `ds18b20`,
or `bh1750` create one device that emits one measurement. Multi-output
selections such as `bme280` create one device that emits multiple
measurements automatically.

**Pin compatibility guardrails prevent wiring mistakes at the software level.**
The authoritative device-type taxonomy, params rules, and error codes are
frozen in CONTRACT_FREEZE_custom_types.md — this table is the human-readable
summary and must stay in sync with it.

| Pin type        | Compatible device types                                      |
|-----------------|--------------------------------------------------------------|
| ADC1 analog     | analog_ph, analog_ec, analog_soil, generic_analog            |
| Digital         | ds18b20 (one-wire), float_switch, generic_digital            |
| I2C (fixed)     | bme280, bmp280, bh1750                                       |
|                 | — fixed by selected board profile, not user-configurable     |
| ADC2 analog     | Never offered — excluded from all dropdowns                  |
|                 | (WiFi conflict, unreliable readings)                         |
| Boot-sensitive  | Never offered — excluded from all dropdowns                  |
|                 | (GPIO0, GPIO2, GPIO12 on DevKit)                             |

> **Not yet implemented (not valid device types):** `pir` (requires an
> interrupt/event driver; polling would miss transient motion), `ultrasonic`
> (HC-SR04 is trigger/echo, not an ADC read — needs a dedicated driver, not
> generic_analog) and `generic_i2c` (no read/register-conversion spec defined
> yet). If added later, they must be introduced through the frozen contract,
> not assumed.

Users cannot assign an ADC-based device to a digital-only pin — the dropdown
simply will not offer it. Likewise, digital-only devices never appear on
analog-only pins. The available pins in each category adapt automatically
to the selected board profile.

**Custom mode can override or supplement power-signal sources**:
 `battery_adc_pin`, `battery_voltage_divider`, `usb_detect_pin`. These are 
not devices in the `devices` object. They are part of the node's effective 
power configuration, resolved by the hub and pushed alongside the device config.

###### Wizard completion gate

Before the hub builds and pushes the final config payload, it validates 
that all power policy requirements are satisfiable from the effective node 
configuration. Specifically:

- `battery` selected → effective `battery_adc_pin` and
  `battery_voltage_divider` must exist (from board default or custom
  override)
- `backup` selected → additionally, effective `usb_detect_pin` must
   exist

If a requirement is unmet, the wizard highlights the missing
assignment and prevents completion. The user can either switch power
policy or assign the missing pin in custom mode.

##### Reading Intervals

Reading intervals define how often each configured device is read. The
measurements emitted by that device are then published to the hub.
Interval values are pushed by the hub via MQTT and stored in NVS — they
survive power loss and reboots. 

Timer state (when each configured device was last read) is held in RTC memory.

On any unexpected reboot, the node reloads interval values from NVS and
treats all configured devices as immediately due — every device gets one
early read, then resumes its normal schedule.

For multi-output devices, one early device read republishes all
measurements emitted by that device.

###### Standard Mode

The simplest case — one value applies to every configured device.
Internally identical to custom mode with all intervals set to the same
value. One code path for both.

| Power Policy | Default | Minimum  |
|--------------|---------|----------|
| Wired        | 30s     | 5s       |
| Battery      | 15 min  | 5 min    |

No upper limit is enforced. The UI displays a hint for intervals
above 60 minutes: longer intervals delay alert detection and offline
detection accordingly.

The hub builds a full interval object with all configured devices set to
the same value and pushes it to the node. The node has no concept of
"standard mode" — it simply receives and stores one interval per device.


```json
{
  "intervals": {
    "ph_1": 300,
    "ec_1": 300,
    "water_temp_1": 300
  },
  "camera": {
    "snapshot_interval": 300
  }
}
```

###### Custom Mode

Each configured device gets its own interval. The hub builds the same
interval object with different values per device. From the node's
perspective this is identical to standard mode — it receives and stores
one interval per device, with no distinction.

For multi-output devices, one interval controls the device read
operation. All measurements emitted by that device share that interval
and are published together in the same cycle.

```json
{
  "intervals": {
    "ph_1": 300,
    "ec_1": 480,
    "water_temp_1": 180,
    "bme280_1": 600
  },
  "camera": {
    "snapshot_interval": 900
  }
}
```

The firmware maintains one RTC memory timestamp per configured device.
On each cycle, the node compares `now` against each timestamp and reads
whatever device is due.

A due multi-output device is read once and emits all of its
measurements with the same timestamp.

##### Device Calibration (pH, EC)

pH and EC are the only device types that require user calibration.
Both use 2-point calibration: two known reference values yield
a slope and offset for a linear conversion.

Only `analog_ph` and `analog_ec` devices accept calibration commands.
A `calibrate` command targeting any other device type is rejected.

###### Calibration prerequisites

- **Wired nodes:** Calibration can start at any time — the node is
  always awake and reachable.
- **Battery nodes:** Calibration requires `runtime_mode = on_demand`.
  The node must be awake with a persistent MQTT connection before the
  hub sends `calibrate`. If the hub sends `calibrate` to a battery
  node that is not in On-Demand Mode, the node rejects immediately:
  `{"cmd": "calibrate", "status": "rejected", "reason": "requires_on_demand"}`

Battery calibration workflow: user presses the BOOT button (or the hub
sends `on_demand` during a normal wake cycle) → node enters On-Demand
Mode → hub sends `calibrate` → calibration session runs → hub sends
`calibrate_save` → node resumes normal schedule.


###### Calibration flow

The examples omit correlation and review fields. Follow the
[calibration API](api_endpoints.md#calibration--apinodesnode_idcalibration)
for stable samples, command binding and confirmation after reinstall.

1. Hub sends calibration command on the node's cmd topic:
   `{"cmd": "calibrate", "device": "ph_1"}`
2. Node acknowledges:
   `{"cmd": "calibrate", "status": "started", "device": "ph_1"}`
3. Node enters calibration mode for that device:
   - The target device's normal schedule is **suspended**.
   - The target device streams raw ADC values at ~1/sec with a
     `"calibrating": true` flag.
   - **All other devices continue their normal schedules unaffected.**
4. Hub monitors the stream and detects stability (<0.5% drift over 10
   seconds). User confirms each reference point via the hub UI.
   User can abort at any point via the hub UI. Hub sends:
   `{"cmd": "calibrate_abort", "device": "ph_1"}`
   Node stops streaming, resumes normal schedule for the target
   device. No coefficients written. Node acknowledges:
   `{"cmd": "calibrate_abort", "status": "applied", "device": "ph_1"}`
   `calibrate_abort` on a device not currently in calibration is
   rejected:
   `{"cmd": "calibrate_abort", "status": "rejected", "reason": "not_calibrating"}`
5. After both points are confirmed, the hub calculates slope and offset.
6. Hub pushes coefficients to the node:
   `{"cmd": "calibrate_save", "device": "ph_1", "slope": -0.00356, "offset": 14.29}`
   `calibrate_save` is only accepted while the target device is
   currently in calibration mode. Otherwise rejected:
   `{"cmd": "calibrate_save", "status": "rejected", "reason": "not_calibrating"}`
7. Node stores slope and offset in NVS, acknowledges:
   `{"cmd": "calibrate_save", "status": "applied", "device": "ph_1"}`
8. Node exits calibration mode — target device resumes its normal
   schedule with its next read marked as immediately due. From this
   point, the device publishes calibrated values with the raw ADC
   integer alongside.

**Calibration stream payload:**

```json
{
  "raw": 1985,
  "calibrating": true,
  "ts": 1710700000,
  "power_policy": "battery",
  "runtime_mode": "on_demand",
  "usb_present": false,
  "fw_version": "0.1.0",
  "rssi": -42
}
```

During calibration, the target device publishes only raw ADC values
and status fields — no converted `value` or `unit`. This is a
temporary payload variant. The hub uses the `raw` field to detect
stability and calculate coefficients.

On-Demand timeout is not suspended — calibration runs
within the On-Demand window. If neither `calibrate_save` nor
`calibrate_abort` is received before the timeout expires, the node
exits On-Demand mode normally: calibration is aborted (no
coefficients written), the node disconnects and returns to its
sleep cycle.


A `sleep` command received while calibration is active is **rejected**:
`{"cmd": "sleep", "status": "rejected", "reason": "calibration_active"}`

This prevents the user or an automated process from accidentally
terminating a calibration session.

###### Calibration coefficient storage

Calibration coefficients are stored in both places:

- **Node NVS:** slope + offset + timestamp. Applied locally on every reading.
- **Hub SQLite:** raw reference points + calculated coefficients. Used for
  "last calibrated" display and potential future recalibration from
  historical raw data.


#### Config Push & Transition to Normal Operation

After validation the Hub stores the desired revision and command. Delivery
requires contact. The device acknowledgement or a qualifying first-setup
confirmation establishes application separately. The initial command uses
the unprovisioned topic.

```
nodegarden/unprovisioned/{node_id}/cmd
```

The node writes the entire config to NVS in one operation — if anything
fails mid-write, nothing is committed and the node stays in its waiting
state. Once written successfully, the config is permanent across reboots
and power loss.


**Example config payload — battery node:**

```json
{
  "cmd": "config",
  "config_version": 1713100000,
  "power_policy": "battery",
  "sbm_enabled": true,
  "power_io": {
    "battery_adc_pin": 34,
    "battery_voltage_divider": 2.0,
    "usb_detect_pin": null
  },
  "battery_curve": [
    [4.20, 100], [4.00, 87], [3.80, 70],
    [3.60, 45], [3.40, 20], [3.20, 8], [2.70, 0]
  ],
  "devices": {
    "ph_1":         { "pin": 35, "type": "analog_ph" },
    "ec_1":         { "pin": 32, "type": "analog_ec" },
    "water_temp_1": { "pin": 4,  "type": "ds18b20" },
    "bme280_1":     { "bus": "i2c", "type": "bme280" }
  },
  "intervals": {
    "ph_1": 900,
    "ec_1": 900,
    "water_temp_1": 900,
    "bme280_1": 900
  }
}
```

`battery_curve` is only included when power_policy is battery or backup.

For camera nodes, a `camera` section is added:

```json
  "camera": {
    "snapshot_resolution": "uxga",
    "storage_mode": "both",
    "snapshot_interval": 900
  }
```

##### Config Parsing & Storage

The node stores configuration using a two-slot model in NVS.
At any time, exactly one slot is active. This guarantees the node
always runs either the previously active valid config or the newly
committed valid config — never a partially written mix.

**NVS layout:**

```
NVS Keys:
  active_slot       → "a" or "b" (single byte)
  config_slot_a     → complete config package
  config_slot_b     → complete config package
```

Each config package is a single binary blob — header and payload
written together in one NVS operation. No separate metadata keys
that could get out of sync.

```
┌──────────────────────────────────────┐
│ Header (fixed size)                  │
│   schema_version  (uint8)            │
│   config_version  (uint32)           │
│   payload_length  (uint16)           │
│   crc32           (uint32)           │
├──────────────────────────────────────┤
│ Payload                              │
│   serialized config (variable size)  │
└──────────────────────────────────────┘
```

CRC covers the payload only. Verification reads the blob, computes
CRC over the payload bytes, and compares against the stored CRC in
the header.

**Write sequence:**

```
New config payload arrives on cmd topic
       │
       ▼
① VALIDATE in RAM (nothing written yet)
       │
       ├─ All required fields present?
       ├─ config_version > current config_version (timestamp)
       │  / or no active config exists
       ├─ Every device_id has exactly one interval?
       ├─ Every interval has a matching device_id?
       ├─ No pin assigned to more than one device?
       ├─ All pins compatible with board profile?
       │  (analog device on analog-capable pin, etc.)
       ├─ No measurement_id collisions across all devices?
       ├─ Battery curve present if power_policy
       │  is battery or backup?
       ├─ Battery curve monotonic?
       │  (voltage descending ↔ percentage descending,
       │   exactly 7 breakpoints, no duplicate voltages)
       ├─ Camera settings only on camera-capable boards?
       ├─ Camera resolution within PSRAM capability?
       ├─ DS18B20: ROM code required when multiple
       │  probes share the same bus pin?
       ├─ power_policy is battery or backup?
       │    → battery_adc_pin must be present and ADC1-capable
       │    → battery_voltage_divider must be present and > 0
       ├─ power_policy is backup?
       │    → usb_detect_pin must be present and ADC1-capable
       ├─ power_io pins must not collide with device
       │  pin assignments
       ├─ At least one device or camera configured?
       │
       ├─ ANY check fails → reject immediately
       │    Publish cmd_ack:
       │    {"cmd": "config", "status": "rejected",
       │     "reason": "..."}
       │    Active slot untouched.
       │
       └─ ALL checks pass ↓
       │
       ▼
  ② SERIALIZE to binary blob
     Attach header: schema_version, config_version,
     payload_length, crc32
       │
       ▼
  ③ WRITE complete blob to INACTIVE slot
     (if active = A, write to B)
       │
       ▼
  ④ READ BACK and verify
     Re-read blob from NVS, check CRC + length
       │
       ├─ Verification fails → write error
       │    Active slot untouched. Reject.
       │
       └─ Verification passes ↓
       │
       ▼
  ⑤ SWITCH active_slot pointer
     (one NVS write: "a" → "b" or "b" → "a")
       │
       ▼
  ⑥ PUBLISH cmd_ack only now:
     {"cmd": "config", "status": "applied",
      "config_version": X}
```

Steps ①–④ can fail at any point without consequence — the active
slot is untouched. Step ⑤ is one NVS key write of a single byte —
the shortest possible critical window. Even if power is lost during
steps ②–④, the node reboots with the previous valid config.

**Boot sequence:**

```
Boot
  │
  ▼
  Read active_slot → load that blob
  → verify CRC + schema_version
       │           │
      PASS        FAIL
       │           │
       ▼           ▼
  Apply config   Try other slot → verify
                    │           │
                   PASS        FAIL (both corrupt)
                    │           │
                    ▼           ▼
                Apply with   Enter unprovisioned
                warning      waiting state
                (log event)  (re-onboarding needed)
```

On boot, the node loads only the active slot. It does not
assemble config from individual keys — the blob is the single
source of truth. If the active slot fails verification, the node
falls back to the other slot. If both are corrupt, the node
enters the same unprovisioned waiting state as a fresh-flashed
device. Both slots corrupt requires two separate write failures
across two different config pushes — an extreme edge case.

**Rollback:** The previous config lives in the inactive slot
until the next config push overwrites it. A future "revert config"
command could switch the active_slot pointer back — instant
rollback with zero writes.


##### Transition to Normal Operation

> **Implementation status (Node Detail A2, 2026-08-09):** The power-policy
> branches below remain target architecture. The current `esp32`-target
> firmware has no Deep Sleep/Wake scheduler and continues the same active loop
> for wired, battery, and backup configurations. It reports that observed reality
> as `runtime_mode=continuous`; only wired operation reports
> `sleep_phase=awake`. Battery/backup reports an explicit null phase because
> its configuration is not evidence of a sleep schedule or phase.

After successful NVS write:

1. Publishes `cmd_ack` on the unprovisioned status topic:
   
```
nodegarden/unprovisioned/{node_id}/status
`{"cmd": "config", "status": "applied"}`
```

2. Unsubscribes from `nodegarden/unprovisioned/{node_id}/cmd`
3. Publishes empty retained message on
   `nodegarden/unprovisioned/{node_id}/hardware_info` to clear the
   retained registration from the broker
4. Subscribes to its permanent command topic:
   `nodegarden/{node_id}/cmd`
5. Reads all configured devices immediately
6. Publishes the first emitted measurements
7. Enters normal operation:

   - `power_policy = wired`   → maintains a persistent MQTT connection and runs continuously
   - `power_policy = battery` → disconnects after the first publish and enters deep sleep
   - `power_policy = backup`  → derives runtime behavior from hardware state:
     - `usb_present = true`  → run continuously
     - `usb_present = false` → disconnect after publish and enter deep sleep


**Provisioning confirmation fallback**

A measurement alone cannot identify the configuration in use.
The [first-setup fallback](../hub/nodegarden/commands/finalize.py)
requires a newer revision than any previously confirmed for this registration.
As implemented (issue #48, R4e), the evidence is the node's own OTA
session hello: a *live* session (its connection proved by the
challenge) reporting `provisioned` with `cfg` whose `node_generation`
is the registration generation and whose `config_version` the hub sent
to the node under that generation. The hub then records that version
applied with `confirmation_source = 'traffic_observed'` (no ACK is
invented; the command keeps its own history), finalizes onboarding when
it is the desired version, supersedes in-flight config commands for
that version or an older one, and from then on routes commands to
`nodegarden/{node_id}/cmd`. This is the recovery path when the
onboarding ACK is `rejected` / `nvs_write_uncertain` (the node could not
tell which configuration its next boot applies) and the reboot applied
the new one.

---


### Normal Operation

After config push and transition, the node has a job. It knows its
configured devices, its intervals, and its power_policy.

From that point on, the firmware derives its current `runtime_mode`
from the configured `power_policy` plus the current hardware state
(for example whether USB is present).

The **core cycle** is the same regardless of runtime behavior:

```
  Grab timestamp (NTP-synced or RTC-derived)
         │
         ▼
  Read all devices that are due
  (sequential: ADC with settling delays, then I2C, then 1-Wire)
         │
         ▼
  Build MQTT payload per measurement
  (value + unit + status fields piggybacked on every reading)
         │
         ▼
  Publish to nodegarden/{node_id}/{measurement_id}
         │
         ▼
  If camera is due: take snapshot, notify hub
         │
         ▼
  Handle any pending commands from hub
         │
         ▼
  Hub receives data → InfluxDB + dashboard
```


What differs is everything around that core: how the node stays
connected, how it times the cycle, and what it does between cycles.

The biggest runtime distinction is between nodes operating in
continuous mode (**wired node**)and nodes operating in sleep cycles (**Battery Node**). 


#### Wired Node Cycle


A wired node runs one endless loop: wait for a timer, read devices,
publish, handle commands, repeat. 

The MQTT connection stays open the entire time — no reconnecting, 
no sleeping, no buffering under normal conditions.

```
         Node is on, WiFi connected, MQTT connected
              │
              ▼
    ┌─── DEVICE TIMER FIRES ◄───────────────────────────────┐
    │         │                                             │
    │         ▼                                             │
    │    Grab timestamp (NTP-synced system clock)           │
    │         │                                             │
    │         ▼                                             │
    │    Read all due devices sequentially                  │
    │    (ADC with settling delays → I2C → 1-Wire)          │
    │    ~200-500ms for a full cycle                        │
    │         │                                             │
    │         ▼                                             │
    │    Publish each measurement on its own MQTT topic     │
    │    Status fields piggybacked on every reading         │
    │         │                                             │
    │         ▼                                             │
    │    Camera snapshot due?                               │
    │      YES → capture, notify hub, hub fetches via HTTP  │
    │      NO  → skip                                       │
    │         │                                             │
    │         ▼                                             │
    │    Wait for next timer tick ──────────────────────────┘
    │    
    │
    ├─── COMMAND ARRIVES on cmd topic (anytime)
    │         │
    │         ▼
    │    Process immediately → publish cmd_ack
    │    (config, calibration, OTA, LED blink — no queuing)
    │
    └─── NTP RE-SYNC (every 6 hours, silent)
```

**Everything that can go wrong** — WiFi drops, MQTT failures, hub
unreachable — is covered in the Failure Handling section. This
section describes the normal, healthy operation loop.


##### Connection

The node maintains a **persistent MQTT connection** to the Mosquitto
broker — the TCP socket stays open 24/7. This is the defining
characteristic of a wired node: always connected, always reachable.

On connect, the node subscribes to one inbound topic:

```
nodegarden/{node_id}/cmd       ← hub-to-node commands
```

Commands share this channel. Session hellos and grants have their own
namespace. See the [MQTT contract](MQTT_CONTRACT.md#1-topic-authority)
for the complete routing table. Example outbound topics follow.

Measurement topics:
- `nodegarden/{node_id}/{measurement_id}`

Reserved operational topics:
- `nodegarden/{node_id}/camera`
- `nodegarden/{node_id}/status`

Examples:

- nodegarden/{node_id}/ph_1
- nodegarden/{node_id}/air_temp_1
- nodegarden/{node_id}/humidity_1
- nodegarden/{node_id}/pressure_1
- nodegarden/{node_id}/camera
- nodegarden/{node_id}/status


###### Heartbeat

There is no separate heartbeat timer. Status information (firmware
version, WiFi signal strength, diagnostics) is piggybacked on every
device reading. The hub receives status updates at the device reading
frequency automatically. 

**Example — a pH reading with piggybacked status:**

```json
{
  "value": 6.2,
  "unit": "pH",
  "ts": 1710700000,
  "raw": 1985,
  "ip": "192.168.1.47",
  "power_policy": "battery",
  "runtime_mode": "sleep_cycle",
  "usb_present": false,
  "battery": {
    "voltage": 3.72,
    "percent": 65
  },
  "fw_version": "0.1.0",
  "rssi": -42,
  "diagnostics": {
    "i2c_resets": 0,
    "heap_free": 45000,
    "heap_min": 32000,
    "wifi_reconnects": 0,
    "mqtt_reconnects": 0,
    "watchdog_resets": 0
  }
}
```

This means one less timer in the firmware, less MQTT traffic, 
and one unified offline detection model that works identically for 
wired and battery nodes.


##### Device Reading Cycle

The firmware runs a central scheduler loop. On each scheduler pass, 
the node evaluates all configured device intervals and reads the 
devices that are due.

See ##### Reading Intervals for default intervals.

**Device Reading Flowchart**

```
  Grab timestamp (NTP-synced)
       │
       ▼
  ┌─── ANALOG DEVICES (ADC) ────────────────────┐
  │                                             │
  │  Read pH (GPIO35)                           │
  │       │                                     │
  │       ▼                                     │
  │  ~10ms settling delay                       │
  │       │                                     │
  │       ▼                                     │
  │  Read EC (GPIO32)                           │
  │       │                                     │
  │       ▼                                     │
  │  ~10ms settling delay                       │
  │       │                                     │
  │       ▼                                     │
  │  Read next analog device (if any)           │
  │  ... repeat with settling delay between     │
  │      each channel switch                    │
  └─────────────────────┬───────────────────────┘
                        │
                        ▼
  ┌─── I2C BUS (board-profile-defined pins) ────┐
  │                                             │
  │  Read BME280 → air_temp, humidity, pressure │
  │       │                                     │
  │       ▼                                     │
  │  Read BH1750 → lux (if configured)          │
  │       │                                     │
  │       ▼                                     │
  │  Read next I2C device (if any)              │
  │  ... no settling delay needed,              │
  │      each device has its own address        │
  └─────────────────────┬───────────────────────┘
                        │
                        ▼
  ┌─── ONE-WIRE BUS (e.g. GPIO4) ───────────────┐
  │                                             │
  │  Read DS18B20 #1 → water_temp               │
  │       │                                     │
  │       ▼                                     │
  │  Read DS18B20 #2 (if configured)            │
  │  ... each probe has a unique hardware ID    │
  └─────────────────────┬───────────────────────┘
                        │
                        ▼
  All readings stamped with the same timestamp
  Total cycle: ~200-500ms

```

###### Timestamp

Node grabs the time once at the start of the read cycle and stamps every
measurement with that `ts`. Whether pH was physically read 50ms
before EC doesn't matter — they represent the same moment in the
context of hydroponics monitoring. 

This simplifies hub-side correlation: same `ts` + same `node_id` = same cycle.

A multi-output device is read once and may emit multiple measurements.
For example, one read of `bme280_1` emits `air_temp_1`, `humidity_1`,
and `pressure_1`.

###### Per-device intervals

For users who need different frequencies per device — for example,
`ph_1` every 5 minutes and `bme280_1` every 10 minutes.

On wired nodes this is straightforward: per-device intervals, centrally scheduled, 
no sleep/wake calculation needed. When multiple devices become due during the same 
scheduler pass, they are read together in one cycle and share one timestamp.

###### Reading Order

**Analog devices** are being served first (with a ~10ms settling delay 
between channels to let the ADC's sample-and-hold capacitor stabilize), 
then **I2C devices**, then **One-Wire devices.** 

The ESP32 has one ADC multiplexed across pins and shared buses for I2C
and One-Wire — only one device at a time.

See ##### Driver Layer for further details about device processing.

A full read cycle (pH + EC + DS18B20 + BME280) takes ~200-500ms.


##### Publishing

Measurement topics use this structure:

`nodegarden/{node_id}/{measurement_id}`

- `measurement_id`: unique emitted measurement channel with numeric
  suffix (e.g. `ph_1`, `ec_1`, `air_temp_1`, `humidity_1`, `pressure_1`)
- Single-output devices emit one measurement, so
  `device_id == measurement_id`
- Multi-output devices emit multiple measurements, each on its own
  topic (e.g. `bme280_1` → `air_temp_1`, `humidity_1`, `pressure_1`)

After each read cycle, the node publishes one MQTT message per emitted
measurement on its own topic:


```
nodegarden/{node_id}/ph_1          → pH measurement
nodegarden/{node_id}/ec_1          → EC measurement
nodegarden/{node_id}/water_temp_1  → DS18B20 measurement
nodegarden/{node_id}/air_temp_1    → BME280 temperature measurement
nodegarden/{node_id}/humidity_1    → BME280 humidity measurement
nodegarden/{node_id}/pressure_1    → BME280 pressure measurement
```

Reserved non-measurement topics:

- `nodegarden/{node_id}/cmd`
- `nodegarden/{node_id}/status`
- `nodegarden/{node_id}/camera`
- `nodegarden/unprovisioned/{node_id}/cmd`
- `nodegarden/unprovisioned/{node_id}/hardware_info`
- `nodegarden/unprovisioned/{node_id}/status`

Every published measurement carries status fields — firmware version, IP,
WiFi signal strength, diagnostics. No separate heartbeat message, no
dedicated status publish during normal operation. The hub receives fresh
status data with every published measurement automatically.

**Payload field presence rules:**

Fields present on **every node, every payload:**
- `value`, `unit` (measurement payloads only)
- `ts`, `ip`, `power_policy`, `runtime_mode`
- `fw_version`, `rssi`, `diagnostics`
- `raw` (ADC-based devices only)

Fields present **only when hardware is configured:**
- `usb_present` — included only on nodes with an effective
  `usb_detect_pin`. Omitted otherwise, not null.
- `battery` (`voltage` + `percent`) — included only on nodes with
  an effective `battery_adc_pin`. Omitted otherwise, not null.

Fields present **only in recovery scenarios:**
- `time_relative` — included only after complete power loss when
  NTP sync has not yet succeeded. When true, `ts` contains seconds
  since boot instead of a Unix timestamp. The hub anchors relative
  timestamps to receive time at ingestion. Omitted when the node
  has a valid NTP reference, not false.

**Payload for measurements emitted by ADC-based devices** (`analog_ph`,
`analog_ec`, `analog_soil`, `generic_analog`):

```json
{
  "value": 6.2,
  "unit": "pH",
  "ts": 1710700000,
  "raw": 1985,
  "ip": "192.168.1.47",
  "power_policy": "wired",
  "runtime_mode": "continuous",
  "usb_present": true,
  "fw_version": "0.1.0",
  "rssi": -42,
  "diagnostics": {
    "i2c_resets": 0,
    "heap_free": 45000,
    "heap_min": 32000,
    "wifi_reconnects": 0,
    "mqtt_reconnects": 0,
    "watchdog_resets": 0
  }
}
```

raw is the ADC integer (0-4095) and is included for measurements
emitted by ADC-based devices only. This enables retroactive
recalibration from historical data and provides a stable debugging
baseline.

**Payload for measurements emitted by I2C / One-Wire devices**
(e.g. `bme280`, `ds18b20`, `bh1750`):

```json
{
  "value": 22.3,
  "unit": "°C",
  "ts": 1710700000,
  "ip": "192.168.1.47",
  "power_policy": "wired",
  "runtime_mode": "continuous",
  "usb_present": true,
  "fw_version": "0.1.0",
  "rssi": -42,
  "diagnostics": {
    "i2c_resets": 0,
    "heap_free": 45000,
    "heap_min": 32000,
    "wifi_reconnects": 0,
    "mqtt_reconnects": 0,
    "watchdog_resets": 0
  }
}
```

No raw field is included — the pre-conversion register or bus value
has no practical use for the end user or the hub.

**Zero devices edge case**: If no measurement-emitting devices are
configured (unusual, but possible), the node publishes a bare status
message at the configured interval to stay visible to the hub.

```json
{
  "ts": 1710700000,
  "ip": "192.168.1.47",
  "power_policy": "wired",
  "runtime_mode": "continuous",
  "usb_present": true,
  "fw_version": "0.1.0",
  "rssi": -42,
  "diagnostics": {
    "heap_free": 45000,
    "heap_min": 32000,
    "wifi_reconnects": 0,
    "mqtt_reconnects": 0,
    "watchdog_resets": 0
  }
}
```

**Camera-only special case**: If no measurement-emitting devices are configured
but camera is enabled, camera.snapshot_interval is the authoritative liveness 
interval, and each notification published on:

```
nodegarden/{node_id}/camera
```
counts as the node's heartbeat.

The hub tracks camera-only node liveness using the same interval-based
offline detection model used for measurement-emitting nodes.

Without this, the node would go silent and the hub would mark it as offline.

##### Camera Operations

Camera behavior is independent of device readings — it runs on its
own timer. 

A wired node can have both devices and a camera, each on their own interval 
(e.g. devices every 30 seconds, snapshots every 15 minutes).

**Periodic snapshots:**

```
Camera timer fires
       │
       ▼
  Capture image
  (snapshot_resolution from config: VGA / SVGA / UXGA)
       │
       ▼
  Store to SD card (if configured)
       │
       ▼
  Publish notification on camera topic:
  nodegarden/{node_id}/camera
       │
       ▼
  Hub sees notification
  Hub fetches image via HTTP directly from node
  (hub uses  `ip` field from most recent payload)
       │
       ▼
  Hub stores image → filesystem
  Timelapse source, dashboard thumbnail
```

**Camera notification payload:**

```json
{
  "ts": 1710700000,
  "ip": "192.168.1.47",
  "snapshot_resolution": "uxga",
  "storage_mode": "both"
}
```

The `ip` field is critical for camera-only nodes — without measurement
payloads, this is the only source for the hub's IP mapping. The hub
uses this IP to fetch the image via HTTP.

###### HTTP Pull

Images are not sent over MQTT — MQTT is designed for small messages,
not multi-kilobyte image data. The node runs a lightweight HTTP
server with two endpoints:

```
GET http://{node_ip}/capture    → last captured JPEG snapshot
GET http://{node_ip}/stream     → continuous MJPEG live stream
```

The hub uses the `ip` field from the most recent payload received
from that node and calls `/capture` to pull the latest snapshot 
after receiving the notification on the camera topic.

- During onboarding, this IP comes from `hardware_info`.
- During normal operation, it comes from the most recent measurement or
  status payload received from that node. 

The `/stream` endpoint serves an endless multipart HTTP response 
that browsers and the hub UI can display as live video.

###### PSRAM Dependency

Most camera features require **PSRAM** — additional memory beyond the
ESP32's built-in RAM. The ESP32 has ~520 KB of built-in RAM. 

After WiFi stack, MQTT, device drivers, and firmware overhead, roughly
50-80 KB remain — enough for a single low-resolution frame (VGA, 640×480),
but not for high-resolution snapshots (~100-150 KB each). 

PSRAM adds 4 MB of additional memory that the camera uses for frame buffers.
The AI-Thinker ESP32-CAM ships with 4 MB PSRAM. 

The camera setup wizard during onboarding detects PSRAM size and adapts
available options accordingly. See #### Onboarding Wizard for more.

###### MJPEG Live Stream

Wired camera nodes can serve a live video stream over HTTP. The
stream is on-demand — zero overhead when nobody is watching.

```
/stream endpoint exists (always)
│
▼
No client connected?
→ Idle. No frame capture, no CPU, no bandwidth.
│
▼
Hub connects (user opened camera view in UI)?
→ Frames start flowing. Node captures at configured
stream_resolution, sends as multipart JPEG.
│
▼
Hub disconnects (user closed camera view)?
→ Frames stop. Back to idle.
```

The hub acts as a proxy between the node and the browser. The user
sees the stream in the hub UI — never connects to the node directly.
This means:

- One socket on the ESP32 regardless of how many users watch
- User doesn't need to know the node's IP address
- Compatible with tunnel-based remote access (Pro tier)
- Hub can tap the stream for recording or additional snapshots

**Requires PSRAM** — the node needs at least two frame buffers in
memory (one being captured, one being sent). Without PSRAM,
streaming is unavailable.

**Impact on measurements:** Measurements briefly pause the
stream (~200-500ms while the ADC and buses are read). At 5-10 FPS,
this is a barely noticeable stutter — acceptable for a monitoring
feed, not a security camera.

**Realistic frame rates:**

| Stream resolution | FPS    | Bandwidth   |
|-------------------|--------|-------------|
| QVGA (320×240)    | ~15-20 | ~100 KB/s   |
| VGA (640×480)     | ~10-15 | ~250 KB/s   |
| SVGA (800×600)    | ~5-8   | ~350 KB/s   |

Higher resolutions than SVGA are not offered for streaming — the
ESP32's WiFi throughput becomes the bottleneck and frame rate drops
below usable levels. For high-resolution needs, the periodic
snapshot at full `snapshot_resolution` covers it.

###### Timelapse continuity

If WiFi or MQTT drops, the camera keeps taking snapshots at the 
configured interval. Images are stored to the SD card (if present) 
or buffered in PSRAM. 

When connectivity returns, all buffered images are synced to the hub with
their original timestamps — no gaps in the timelapse. See Failure
Handling for details.

###### Storage Cost

Estimated storage per camera at recommended resolution (UXGA,
~100-150 KB per image):

| Interval | Per day  | Per month | Per grow cycle (~90 days) |
|----------|----------|-----------|--------------------------|
| 5 min    | ~36 MB   | ~1.1 GB   | ~3.2 GB                  |
| 15 min   | ~12 MB   | ~360 MB   | ~1.1 GB                  |
| 30 min   | ~6 MB    | ~180 MB   | ~540 MB                  |

Lower resolutions reduce storage proportionally: SVGA (~30-50 KB per
image) uses roughly a third of UXGA, VGA (~15-25 KB) roughly a sixth.

Multiply by number of cameras. Two cameras at 15-minute intervals
= ~24 MB/day, ~2.2 GB per grow cycle. The hub setup documentation
covers storage planning and retention policies.


##### Command Handling

Because the MQTT connection is persistent, the hub can push commands
**at any moment**. The node subscribes to its command topic on connect
and processes incoming messages immediately — no polling, no queuing,
no waiting for the next scheduled read cycle.

```
Hub sends command on nodegarden/{node_id}/cmd
       │
       ▼
  Node receives instantly
  (persistent MQTT subscription)
       │
       ▼
  Process command
       │
       ▼
  Publish cmd_ack on nodegarden/{node_id}/status
  {"cmd": "config", "status": "applied"}
       │
       ▼
  Hub receives ack → clears command from queue
```

The Hub tracks acknowledgements by command ID. Delivery and application
can remain uncertain after a timeout.

###### Command types:

See the [supported commands](api_endpoints.md#current-command-support).
Configuration, calibration, wired capture and controlled OTA have separate
result semantics. The battery, indicator and runtime-intent examples below
describe design targets.

Commands that target a specific configured hardware instance operate on
`device_id`, not on `measurement_id`. This applies to `calibrate` and
`calibrate_save`.

The `config` command is node-wide and carries the full `devices` and
`intervals` objects.

For single-output devices, `device_id` and `measurement_id` are
identical (for example `ph_1`). For multi-output devices, commands still
target the device (for example `bme280_1`), even though publishing
happens per measurement.

`find` is node-wide and does not target a specific device.

**Examples:**

```
{ "cmd": "calibrate", "device": "ph_1" }
```

```
{ "cmd": "calibrate_save", "device": "ph_1", "slope": -0.00356, "offset": 14.29 }
```

**Queue ordering (hub-side):** When the hub delivers multiple
commands in one batch, commands that trigger a reboot (`config`,
`ota`) must be last. The node processes commands sequentially as
they arrive — it has no internal queue and does not reorder.


###### Live Reconfiguration

A `config` command can arrive at any point during normal operation —
not just during initial onboarding. The user added a device, changed
an interval, switched power policy. The hub pushes a new full config
on the provisioned command topic:

```
nodegarden/{node_id}/cmd
{"cmd": "config", ...}
```

The node handles this identically to the initial config push — same
validation, same two-slot NVS commit — followed by a full reboot.

```
New config arrives on cmd topic
│
▼
Validate in RAM
(identical checks as initial config)
│
├─ Validation fails → reject
│    {"cmd": "config", "status": "rejected",
│     "reason": "..."}
│    Active slot untouched. No restart.
│
└─ Validation passes ↓
│
▼
Write to inactive NVS slot
Read-back + CRC verify
Switch active_slot pointer
(identical to initial config commit)
│
▼
Publish cmd_ack:
{"cmd": "config", "status": "applied",
"config_version": N, "restart": true}
│
▼
esp_restart()
│
▼
Full reboot
→ load config from NVS
→ connect WiFi + MQTT
→ immediate first read of all devices
→ normal operation resumes
```

**No new code path.** The entire boot → config load → runtime build
→ first read sequence is identical to what runs after the initial
config push. Reconfiguration reuses it exactly.

**`restart: true` flag:** The cmd_ack includes `"restart": true` so
the hub knows the upcoming MQTT disconnect is intentional — not a
crash or network failure. The hub suppresses offline alerts for a
short grace window after receiving this flag.

**Battery nodes in On-Demand Mode:** If the node is currently in
On-Demand Mode when a reconfig arrives, it writes an `on_demand`
flag to NVS before restarting. The boot path checks this flag,
enters On-Demand Mode instead of sleeping, and clears the flag.
The user's maintenance session continues uninterrupted after reboot.

##### Timekeeping

The ESP32 has a built-in RTC oscillator that runs continuously as
long as the chip has power. For wired nodes, that means the clock
never stops in normal operation. 

NTP sets the clock, the RTC keeps it ticking between syncs.

```
Boot → NTP sync against stored hub address
       │
       ▼
  System clock set. RTC oscillator maintains it.
  All emitted measurements get accurate timestamps.
       │
       ▼
  Every 6 hours (default)): NTP re-sync corrects RTC drift

```

###### NTP Source

Source is the hub, not the internet. The hub runs a lightweight 
NTP server as a Docker container. 

Nodes never need internet access for timekeeping. 

If the hub itself has internet, it syncs its own clock upstream 
via standard NTP. If not, the hub's clock is the reference — 
all nodes are at least consistent with each other, 
even if the absolute time is slightly off.

**Re-sync interval is configurable** per node in hub settings
(pushed via config command). Default 6 hours. ESP32 RTC drifts 
~0.5-2% — after 6h that's a few seconds at most.

For wired nodes there is no cost to syncing more often — 
the node is always on and connected.


##### Offline Detection

Offline detection is entirely hub-side — the node has no code for
this. The hub tracks incoming readings against its configured
intervals and flags nodes that miss their expected window. See
Layer 2: Hub Architecture for details.



#### Battery Node Cycle

> **Design scope.** The sleep cycle, battery camera handshake and command
> queue below are proposals. Current [wired capture](HUB_FAILURE_HANDLING.md#camera-fetch-failures)
> uses HTTP without `image_ack`. V1 OTA requires wired power.

A battery node spends 99.9% of its time in deep sleep to save power.

Each cycle is a full reboot — RAM gone, WiFi gone, everything starts fresh.
The only things that survive are NVS (flash, permanent config) and
RTC memory (~8 KB volatile RAM that stays powered during sleep).

One cycle follows a strict sequence: wake, read devices, connect,
publish, handle commands, calculate next wake time, sleep.

```
  DEEP SLEEP
       │
       │  RTC timer fires ─── or ─── BOOT button pressed
       │
       ▼
  ┌─── WAKE ─────────────────────────────────────────────┐
  │  ESP32 boots fresh                                   │
  │  Read board profile + config from NVS                │
  │  Read battery voltage → calculate percentage         │
  │  Smart Battery Management (derive runtime_mode)      │
  └──────────────────────┬───────────────────────────────┘
                         │
                         ▼
  ┌─── DEVICE READ ──────────────────────────────────────┐
  │  Check which devices are due (RTC timestamps)        │
  │  Batching: anything due within window → read it too  │
  │  Read due devices sequentially                       │
  │  Camera snapshot if due → hold in PSRAM              │
  │  All readings share one timestamp                    │
  └──────────────────────┬───────────────────────────────┘
                         │
                         ▼
  ┌─── Connection & Publishing ──────────────────────────┐
  │  Connect WiFi (~1-3 sec at ~120 mA)                  │
  │  Connect MQTT (QoS 1, mandatory)                     │
  │  Publish measurement payloads, wait for PUBACK       │
  │  Flush buffered readings from RTC memory             │
  │  Camera: notify hub → hub fetches → wait image_ack   │
  │  Check for pending commands (consent-based protocol) │
  │  NTP re-sync if 24h elapsed                          │
  │  MQTT disconnect                                     │
  └──────────────────────┬───────────────────────────────┘
                         │
                         ▼
  ┌─── SLEEP ────────────────────────────────────────────┐
  │  Calculate next wake time from per-device timestamps │
  │  Store timestamps + state in RTC memory              │
  │  Enter deep sleep                                    │
  └──────────────────────┬───────────────────────────────┘
                         │
                         ▼
               RTC timer fires → repeat
```

The key difference to wired: everything happens in one burst.
Devices are read before WiFi connects, data is published in one
shot, commands are collected in one pass, then the node disappears
again. 

Every second of wakefulness costs ~120 mA — efficiency is
the priority.

**Everything that can go wrong** — WiFi won't connect, MQTT fails,
hub unreachable — is covered in the Failure Handling section. This
section describes the normal, healthy cycle.


##### Wake

Deep sleep kills everything — RAM, WiFi, BLE, all gone. When the
ESP32 wakes, it boots from scratch. The only context from the
previous cycle lives in two places: NVS and RTC memory.

###### Wake sources

```
RTC timer fires                    BOOT button pressed
(normal scheduled wake)            (GPIO0, manual wake)
       │                                  │
       ▼                                  ▼
  TIMER_WAKEUP                      EXT0_WAKEUP
  → normal cycle                    → On-Demand Mode
  (continue below)                  (stay awake, wait
                                     for hub commands,
                                     see Maintenance Mode)
```

Two sources can wake a sleeping node: the **RTC timer** and 
the **BOOT button**. Both trigger a full reboot — the difference 
is what the firmware does after boot.

**RTC-Timer - Wake Source for Normal Operation**

RTC timer is the normal wake source. The node sets it before
entering deep sleep — "wake me in X minutes." 

Once set, the timer runs autonomously on the RTC oscillator at ~10 µA. 
It cannot be changed, cancelled, or triggered early from outside.
The node is unreachable until the timer fires. 

If the hub queues a command, it waits for the next scheduled wake. 

**BOOT Button (GPIO0) — Wake Source On Demand**

The BOOT button is the manual override. A physical press wakes the
node immediately, regardless of where the RTC timer stands.

The firmware checks the wake reason on boot — if it sees
`EXT0_WAKEUP` instead of `TIMER_WAKEUP`, the node enters
On-Demand Mode.

On-Demand Mode does not change the node's `power_policy`.
A node configured with `power_policy = battery` remains a battery-policy
node, but temporarily runs with `runtime_mode = on_demand`.

In this mode, the node stays awake, maintains a persistent MQTT
connection, reads devices continuously, and processes commands
immediately. Functionally this resembles continuous operation, but it
is a temporary runtime state rather than a policy change.

After a configurable timeout (default: 10 minutes), the node disconnects
and returns to its normal battery sleep cycle.

```
BOOT button pressed → EXT0_WAKEUP
       │
       ▼
  Connect WiFi + MQTT (on-demand mode)
  Start On-Demand timer (default: 10 min)
  LED: solid blue ("I'm awake")
       │
       ▼
  ┌─── ON-DEMAND LOOP ◄────────────────────────┐
  │                                            │
  │  Device timer fires → read + publish       │
  │                                            │
  │  Calibration active on a device?           │
  │    YES → target device streams raw ~1/sec  │
  │          other devices run normally        │      
  │                                            │
  │  Command arrives on cmd topic?             │
  │    YES → process, ack, reset timer         │
  │    NO  → continue                          │
  │                                            │
  │  Timer expired?                            │
  │    NO  → loop ─────────────────────────────┘
  │    YES ↓
  │
  ▼
  Disconnect MQTT
  Enter deep sleep
  (normal RTC timer cycle resumes)
```

On-Demand Mode is the required runtime state for battery node
calibration. See ##### Device Calibration for the full calibration flow.

GPIO0 is an RTC-capable pin present on virtually every ESP32 board
(generic DevKits, FireBeetle, ESP32-CAM). No extra hardware, no
wiring. 

A brief press wakes the chip — no conflict with flash mode
selection, because the boot ROM only checks GPIO0 during the first
milliseconds of a cold boot.

###### Read Board Profile + Config

After waking, firmware reads the full configuration from NVS: 
board profile, device assignments, intervals, power policy, 
calibration coefficients, battery curve. 

This is everything the hub pushed during onboarding — the node 
rebuilds its entire operational context from flash on every boot.

**This takes ~1-2ms**. The node now knows what it is, what devices it
has, and how to behave.

###### Read Battery Voltage

The node reads its supply voltage via ADC through a voltage divider
and maps it to a percentage using the hub-pushed battery curve —
voltage-percentage breakpoints stored in NVS, calculated via
piecewise interpolation.

```
ADC reads battery pin
       │
       ▼
  Raw voltage (e.g. 3.72V)
       │
       ▼
  Map against curve in NVS:
  [4.20→100%, 4.00→87%, 3.80→70%, 3.60→45%,
   3.40→20%, 3.20→8%, 2.70→0%]
       │
       ▼
  Battery percentage (e.g. 65%)
```

The percentage is used for two things: **the Smart Battery Management**
decision (next step), and the **battery fields** in every measurement payload
the node publishes during this cycle.

The voltage divider depends on the board. FireBeetle has one
built-in on GPIO34 (permanently reserved for battery ADC). Generic
ESP32 boards need two external resistors — documented in the wiring
guide.

###### Smart Battery Management

If `sbm_enabled` is true in the node config, the node checks its
battery percentage against three tiers:

```
Battery percentage calculated
       │
       ├─ > 85%  → runtime_mode = continuous
       │    Switch to wired behavior entirely.
       │    Persistent MQTT, continuous readings, no sleeping.
       │    Keep checking voltage each reading cycle.
       │    When battery drops below 75% → back to deep sleep.
       │
       ├─ 20-85% → runtime_mode = sleep_cycle
       │    Standard deep sleep cycle.
       │    Continue to device read phase.
       │
       └─ < 20%  → runtime_mode = conservation
            Double every configured reporting cadence.
            Continue to device read phase.
            Hub alert: "Battery low on [node name]."
```

**Full Power Mode** turns excess charge into data resolution. On a
sunny day with solar, the battery sits above 85% for hours — instead
of wasting that energy as trickle-charge stress on the cell, the
node runs continuously and delivers higher-frequency data. 

When clouds roll in and the battery drops below 75%, it returns to deep
sleep automatically. The 10% hysteresis band (85% on, 75% off)
prevents rapid toggling when the battery hovers near the threshold.

**Conservation Mode** extends remaining battery life by halving every
configured reporting cadence. Device intervals, `camera.snapshot_interval`,
and the zero-device status interval are all doubled uniformly. A camera
snapshot is the most expensive operation in a wake cycle; reducing sensor
reads while leaving snapshots untouched would save the least while retaining
the largest cost. The original device-only wording was an omission, not a
deliberate exclusion.

The fixed `safe_mode_status_interval` is not a configured cadence and is not
doubled. Safe Mode runs neither Smart Battery Management nor the normal
scheduler and sleep cycle.

The node reports this explicitly via `runtime_mode = conservation`,
so the hub does not need to infer conservation behavior from SBM
configuration and battery percentage.

See Layer 2: Hub Architecture for the detection logic.


##### Device Reading

The reading cycle is identical to wired in mechanics — same order
(analog with settling → I2C → One-Wire), same shared timestamp,
same driver behavior. 

See ###### Reading Order for more.

What differs is when and what gets read.

###### Which Devices Are Due

Not every device is read on every wake. Each device has a
timestamp in RTC memory recording when it was last read. On wake,
the firmware compares each timestamp against the current time and
reads only what's due.

```
Wake → grab current time (RTC-derived)
       │
       ▼
  For each configured device/ snapshot:
    last_read (from RTC memory) + interval ≤ now?
       │              │
      YES             NO
       │              │
       ▼              ▼
    Mark as due     Skip this cycle
```

This is what enables per-device intervals on battery nodes — pH
every 5 minutes, EC every 8 minutes, camera every 15 minutes, each
firing on its own schedule across separate wake cycles.

###### Batching

If a device is not due but will be within a short window (default:
30 seconds, configurable), the node reads it now instead of waking
up again only moments later.

```
Example: pH due now, EC due in 22 seconds.

Without batching:
  Wake now → read pH → sleep → wake in 22 sec → read EC → sleep
  Two WiFi connections for 22 seconds apart. Wasteful.

With batching (30-sec window):
  Wake now → read pH + EC → sleep
  One WiFi connection. One wake cycle saved.
```

Each avoided wake cycle saves ~1-3 seconds at ~120 mA of WiFi
reconnect overhead. Over days and weeks, this adds up to
meaningful battery life.

###### Reading Order

Identical to wired: analog devices first (with ~10ms settling
delay between ADC channels), then I2C, then One-Wire. Same
flowchart, same timing (~200-500ms for a full cycle). See the
Wired Node Device Reading Cycle for the detailed flowchart.

All readings share one timestamp — grabbed once at the start of
the read cycle.

###### Camera Snapshots

Camera snapshots are also taken during this phase. The image
is captured and held until the network phase delivers it to the
hub. Where it's held depends on available hardware:

- **SD card present:** written to SD.
- **PSRAM, no SD:** held in PSRAM buffer
- **No PSRAM, no SD:** low-resolution frame in internal RAM

```
  ┌─── DEVICE READ (no WiFi yet) ───────────────┐
  │                                             │
  │  Read all due devices (~200-500ms)          │
  │       │                                     │
  │       ▼                                     │
  │  Camera due?                                │
  │    NO  → skip                               │
  │    YES ↓                                    │
  │       ▼                                     │
  │    Capture image                            │
  │       │                                     │
  │       ├─ SD card? → write to SD             │
  │       │                                     │
  │       ├─ PSRAM?   → hold in PSRAM buffer    │
  │       │                                     │
  │       └─ Neither  → hold single frame in    │
  │                     internal RAM (VGA only) │
  │                                             │
  └─────────────────────┬───────────────────────┘
                        │
                        ▼
              Ready for network phase
```

Battery camera nodes take snapshots but cannot serve a live stream —
the node is asleep between cycles. MJPEG streaming is a wired-only
feature.

###### Devices Before WiFi

Battery nodes read all devices before connecting to WiFi. This is
a deliberate ordering choice:

- **If WiFi fails,** the node still has current readings to buffer
  in RTC memory. No wasted wake cycle.
- **Device reading is fast** (~200-500ms). WiFi connection is slow
  (~1-3 seconds). Reading first adds negligible time to the cycle
  but ensures data is always captured.
- **Parallel reading + WiFi is not possible.** The ESP32's ADC2 block
  is shared with the WiFi RF calibration — any analog pin on ADC2
  returns corrupted data while WiFi is active.


##### Connecting & Publishing

Battery nodes connect, do their job, and disconnect — all in one
burst. There is no persistent connection.

The exact sequence is:

```
1. Connect WiFi (~1-3 sec at ~120 mA)
2. Connect MQTT broker
3. Subscribe to nodegarden/{node_id}/cmd
4. Publish all emitted measurements (QoS 1, wait for PUBACK each)
5. Flush buffered readings from RTC memory (oldest first)
6. Camera delivery (if due): notify, wait for image_ack
7. Wait up to 10 seconds for command response on cmd topic
   - {"cmd": "none"}              → skip to step 9
   - {"cmd": "queue", "count": N} → continue
   - No response within 10 sec    → skip to step 9
8. Receive and process exactly N commands,
   publish cmd_ack for each on nodegarden/{node_id}/status
9. NTP re-sync (if due)
10. Unsubscribe from cmd topic
11. MQTT DISCONNECT, TCP teardown, WiFi off
    → Sleep phase
```

###### WiFi Connect

Every wake cycle starts the WiFi stack from scratch — deep sleep
killed the association. The node loads credentials from NVS, scans
for the configured SSID, associates, and receives a DHCP address.

**This takes ~1-3 seconds at ~120 mA**. It is the single biggest power
cost per cycle — more than device reading (~200-500ms) and MQTT
publish (~100ms) combined. 

This is also why batching nearby device readings into one 
cycle matters: every avoided wake saves one WiFi reconnect.

If WiFi doesn't connect within the Tier 1 window (default: 2
minutes), the node enters recovery. See Failure Handling for
details.

###### MQTT Connect

The topic structure is identical to wired.

The node publishes to two outbound topic classes:

```
MEASUREMENT TOPICS (publish — no subscription needed):
  Node → nodegarden/{node_id}/{measurement_id}  → Hub

Examples:
  Node → nodegarden/{node_id}/ph_1           → Hub
  Node → nodegarden/{node_id}/ec_1           → Hub
  Node → nodegarden/{node_id}/air_temp_1     → Hub
  Node → nodegarden/{node_id}/humidity_1     → Hub
  Node → nodegarden/{node_id}/pressure_1     → Hub

RESERVED OPERATIONAL TOPICS (publish — no subscription needed):
  Node → nodegarden/{node_id}/camera         → Hub
  Node → nodegarden/{node_id}/status         → Hub
```
The node also listens to cmd inbound topic:

```
INBOUND (subscription needed):
  Hub  → nodegarden/{node_id}/cmd            → Node
```

Measurement publishing always uses **one topic per emitted measurement**:

`nodegarden/{node_id}/{measurement_id}.`

Reserved topics such as camera and status are operational topics
and do not use measurement_id.

This is the same model as wired operation — the only difference is how
long the inbound subscription lives. Wired nodes stay subscribed 24/7.
Battery nodes keep the subscription open only for the short awake
window, typically a few seconds.

A typical subscription window lasts 3-5 seconds (image_ack
command handling) at ~120 mA — under 0.2 mAh per cycle.

**QoS 1 is mandatory for battery nodes**. The broker must confirm
receipt of every published message with a PUBACK before the node
disconnects.

Without confirmation, the node would go to sleep blind — no way
to know whether the data arrived.

QoS 1 also enables the **command protocol**. When the node publishes
a measurement, the hub sees that the node is awake right now.
Without delivery confirmation, the hub could not reliably push
commands during the brief connection window.

If PUBACK doesn't arrive within ~10 seconds, the node knows the
publish failed and enters the recovery path. See Failure Handling
for details.

###### Publishing Measurements

Same as wired — one MQTT message per emitted measurement on its own topic,
with status fields piggybacked on every reading. The difference is that
battery-related runtime fields are included in every payload, and the RTC
buffer is flushed.

**Battery-policy node payload (measurement emitted by an ADC-based device):**

```json
{
  "value": 6.2,
  "unit": "pH",
  "ts": 1710700000,
  "ip": "192.168.1.47",
  "raw": 1985,
  "power_policy": "battery",
  "runtime_mode": "sleep_cycle",
  "usb_present": false,
  "battery": {
    "voltage": 3.72,
    "percent": 65
  },
  "fw_version": "0.1.0",
  "rssi": -42,
  "diagnostics": {
    "i2c_resets": 0,
    "heap_free": 45000,
    "heap_min": 32000,
    "wifi_reconnects": 0,
    "mqtt_reconnects": 0,
    "watchdog_resets": 0
  }
}
```

**Battery-policy node payload (measurement emitted by an I2C / One-Wire device):**

```json
{
  "value": 22.3,
  "unit": "°C",
  "ts": 1710700000,
  "ip": "192.168.1.47",
  "power_policy": "battery",
  "runtime_mode": "sleep_cycle",
  "usb_present": false,
  "battery": {
    "voltage": 3.72,
    "percent": 65
  },
  "fw_version": "0.1.0",
  "rssi": -42,
  "diagnostics": {
    "i2c_resets": 0,
    "heap_free": 45000,
    "heap_min": 32000,
    "wifi_reconnects": 0,
    "mqtt_reconnects": 0,
    "watchdog_resets": 0
  }
}
```

No `raw` field on I2C / One-Wire — same rule as wired.

**Battery-related runtime fields:**

- `power_policy` — configured power strategy stored in NVS (battery or backup)
- `runtime_mode` — current runtime behavior, reported explicitly by the node
  (sleep_cycle, on_demand, continuous, or conservation)
- `usb_present` — whether USB power is currently detected
- `battery.voltage` — raw ADC reading from the voltage divider
- `battery.percent` — calculated locally from the hub-pushed battery curve

###### RTC Memory Buffer

If previous cycles failed to deliver — WiFi was down, MQTT
unreachable — those readings are stored in RTC memory (~8 KB,
holds ~50-100 readings depending on payload size). 

The battery design calls for a flush before disconnecting. The
[current buffer](../firmware/src/runtime/publish_buffer.cpp) keeps payloads in RAM. The Hub
uses receipt time for relative timestamps. Gaps are possible.

If the buffer fills up (many consecutive failures), the oldest
readings are overwritten. Newest data takes priority.

```
Current cycle readings (all due devices)
       │
       ▼
  PUBACK per reading
       │
       ▼
  Any buffered readings in RTC memory?
    NO  → continue to camera / commands
    YES → flush oldest first, PUBACK each
          (original timestamps preserved)
       │
       ▼
  Continue to camera / commands
```

Buffered readings from failed cycles are published after the current
readings with oldest first.

Each buffered reading gets its own PUBACK. If the connection drops
mid-flush, remaining buffered readings stay in RTC memory for the
next cycle.

**Zero devices edge case:** Identical to wired. If no measurement-emitting
devices are configured, the node publishes a bare status message with
the same battery-related runtime fields (`power_policy`, `runtime_mode`,
`usb_present`, and `battery`) to stay visible to the hub.

###### Camera Delivery

Snapshot delivery follows the same HTTP pull pattern as wired, but
with one critical addition: the node waits for explicit confirmation
before letting go of the image.

```
Snapshot already captured (device read phase)
       │
       ▼
  Publish notification on camera topic:
  nodegarden/{node_id}/camera
       │
       ▼
  Hub sees notification
  Hub fetches image via HTTP: GET http://{node_ip}/capture
       │
       ▼
  Hub sends image_ack on cmd topic:
  {"cmd": "image_ack", "ts": 1710700000}
       │
       ▼
  Node receives ack → image safely delivered
  Clear buffer, continue to command handling
```

**Why image_ack**: A wired node doesn't care if the hub is slow to fetch 
— the image sits in storage indefinitely, the node isn't going anywhere. 

A battery node is about to go to sleep. If it disconnects before the hub
finished fetching, the image is temporarly unavailable until next wake (SD) 
or completely gone (PSRAM & RAM).

The node holds the image and waits for the hub to explicitly confirm
receipt. The hub fetches, verifies, sends ack.

**Safety Timeout** If no image_ack arrives within 60 seconds (default), 
something went wrong — hub crashed, network stalled, fetch failed silently. 
The node cannot wait forever on battery power.

```
Waiting for image_ack...
       │
       ▼
  60 seconds (default), no ack
       │
       ▼
  SD card available?
    │           │
   YES          NO
    │           │
    ▼           ▼
  Save to SD.  Image lost.
  Hub syncs    Node logs
  on next      the failure.
  connection.
       │           │
       └─────┬─────┘
             ▼
  Continue to command handling
```

60 seconds default is generous — even a high-resolution image over weak
WiFi transfers in under 10 seconds. The timeout only fires when
the hub is genuinely unresponsive. Battery cost worst-case: ~2 mAh
for the extra wait.

###### Command Handling

A battery node is only reachable for seconds. The command protocol accounts 
for this with a consent-based approach: the node initiates, the hub responds.

Most handling is identical to wired behaviour. See ###### Command types and 
priority for more. 

**Consent-Based Protocol:** The node never blindly listens for commands. 
After publishing its measurements, it signals the hub: "I'm here, 
anything for me?" The hub checks its command queue in SQLite and responds.

| Response                       | Meaning                              |
|--------------------------------|--------------------------------------|
| `{"cmd": "none"}`              | No pending commands, node may sleep  |
| `{"cmd": "queue", "count": N}` | N commands follow, node stays awake  |

The node knows exactly how many commands to expect. Process N commands,
acknowledge each, move on.

```
Node publishes measurements
│
▼
Hub sees publish → checks SQLite for pending commands
│
├─ Nothing pending
│    Hub responds: {"cmd": "none"}
│    Node continues immediately
│
└─ Commands pending: Hub responds: {"cmd": "queue", "count": 3}
    │
    ▼
    Node knows: 3 commands incoming, stay awake
    │
    ▼
    Receive command #1 → process → publish cmd_ack
    │
    ▼
    Receive command #2 → process → publish cmd_ack
    │
    ▼
    Receive command #3 → process → publish cmd_ack
    │
    ▼
    Count reached → continue to NTP / sleep
```


**Command Priority:** When multiple commands are queued, the hub 
delivers them in priority order. See Hub Architecture for more.

**Current OTA boundary.** Battery operation is ineligible regardless of
charge level.

**No Response to Command Protocol**: If broker application does not
respond to command protocol, no "none", no "queue", node activates
10-second timeout for delayed messages, after that continues with
normal operation.

```
Node published readings ✅
Waiting for command response...
│
▼
10 seconds, no response
│
▼
Not a crisis.
data is safe — the broker stored it.
Log timeout, continue to NTP check, sleep.
Hub processes the data backlog when it restarts.
```

The node's data is safely in the broker. The hub will process it
and any queued commands on the next cycle when the app is back.

###### Timekeeping

Same NTP source as wired — the hub's built-in NTP server. The
difference is frequency and how the clock survives between syncs.

**RTC Offset Calculation**

Deep sleep kills the system clock, but the ESP32's RTC oscillator
keeps counting. The node stores the last NTP-synced time in RTC
memory before sleeping. On wake, it calculates the current time:

```
current_time = last_ntp_time + rtc_elapsed
```

`rtc_elapsed` comes from the RTC counter, which runs continuously
during deep sleep at ~10 µA. This gives the node a working clock
on every wake without touching the network.

If RTC memory is empty after a complete power loss (battery swap,
deep discharge), the node enters a recovery sequence to re-establish
its time reference before resuming normal operation. See Failure
Handling for details.

**Drift:** The ESP32 RTC crystal drifts ~0.5-2% depending on the
board. Over 24 hours, worst case is ~30 minutes. In practice, much
less.

**NTP Re-Sync**

Every 24 hours (default) (or the closest wake cycle after 24 hours pass), 
the node runs a full NTP sync against the hub to reset accumulated drift.

This happens at the end of the network phase, after publishing and
command handling.

```
Last NTP sync > 24h ago?
│                   │
YES                 NO
│                   │
▼                   ▼
NTP query           Skip, RTC offset
against stored      is accurate enough
hub address         │
│                   │
Update              │
last_ntp_time       │
in RTC memory       │
│                   │
└────┬──────────────┘
     ▼
     Continue to disconnect
```

**Configural Re-Sync Interval** Each NTP sync costs extra
wakefulness — a few hundred milliseconds of network time at ~120 mA.
The drift between 24 syncs is acceptable. If a specific board drifts 
noticeably, the user can reduce it (e.g. every 6 or 12 hours).

**Battery swap (complete power loss):** RTC memory is lost. The node
has no absolute clock reference on next boot. The normal cycle runs
unchanged — devices are read, WiFi connects, NTP is attempted during
the network phase. Devices are read before WiFi connects, so the
first cycle after power loss always publishes with relative
timestamps (`time_relative: true`, seconds since boot) regardless of
whether NTP succeeds. The hub anchors them to receive time. If NTP
succeeds, all subsequent cycles use normal absolute timestamps. No
special boot path, no delayed readings.

See Failure Handling for further details.


###### Disconnect

After publishing, camera delivery, command handling, and NTP sync,
the node's work is done. It tears down the connection in order:

```
Unsubscribe from nodegarden/{node_id}/cmd
│
▼
MQTT DISCONNECT (clean session close)
│
▼
TCP teardown
│
▼
WiFi off
│
▼
→ Sleep phase
```

**Clean disconnect matters.** Without it, the broker considers the
connection unexpectedly lost and may hold the session open for its
keepalive timeout — blocking the node's client ID from reconnecting
on the next cycle. 

WiFi is turned off explicitly after TCP teardown. On some boards,
the radio stays powered for a few hundred milliseconds after the
last network operation — turning it off saves a small but measurable
amount of power before entering deep sleep.


##### Sleep

The node's work is done — devices read, data published, commands
handled, clock synced, WiFi off. Last step: calculate when to wake
up next and shut everything down.

###### Sleep Calculation

The firmware checks all per-device timestamps in RTC memory and
finds the earliest next-due event. That determines the sleep
duration.

The node calculates the next wake time from two schedulers:

- the earliest next-due configured device from intervals
- the next camera snapshot time from camera.snapshot_interval 
  (if camera is enabled)

```
next_due = min(
  earliest_due_device,
  next_camera_snapshot)
```

When all intervals happen to be identical, everything is due at the 
same time and the result is trivially that shared interval. 

When they differ, the node sleeps until the earliest one is due.

Example: pH due in 3 min, EC due in 7 min, camera due in 12 min.
Node sleeps for 3 minutes. Next wake reads only pH. EC and camera
stay untouched until their time comes.

**Batching lookahead:** the node still sleeps until the earliest 
due timestamp. On that wake, it also reads any additional devices 
that will become due within the batching window (default: 30 seconds), 
so nearby due events can be served in the same wake cycle.

If another device becomes due within the batching window after 
the earliest wake point, it is pulled forward and read in the 
same wake cycle.

```
Example: pH due in 3:00, EC due in 3:22. The node still sleeps for 
3:00. With batching enabled, the 3:22 reading is pulled forward 
because it falls within the 30-second lookahead window.
```

Each avoided wake cycle saves ~1-3 seconds at ~120 mA of WiFi
reconnect overhead. Over days and weeks, this adds up to
meaningful battery life.

###### RTC Memory Contents

Before entering deep sleep, the node writes its state to RTC
memory — the only volatile storage that survives sleep:

| Data                        | Size           | Purpose                                    |
|-----------------------------|----------------|--------------------------------------------|
| Per-device last-read times  | 4 bytes each   | Sleep calculation on next wake              |
| Buffered readings (if any)  | ~80 bytes each | Failed deliveries, flushed on next success |
| Last NTP sync time          | 4 bytes        | RTC offset calculation                     |
| MQTT failure timestamps     | 8 bytes        | Tier 2 escalation timers                   |
| Boot counter                | 4 bytes        | Crash detection  |

~8 KB total available. With 10 devices, timestamps use 40 bytes.
Buffered readings use the bulk of the space — room for ~50-100
depending on payload size. Boot counter lives here instead of NVS
to avoid flash wear.

###### Enter Deep Sleep

After setting up next wakeup time and RTC memory, the node
falls asleep.

```
Set RTC timer to calculated sleep duration
Configure GPIO0 (BOOT button) as wake source
│
▼
esp_deep_sleep_start()
│
▼
Everything off.
RTC oscillator + RTC memory stay powered.
~10 µA (FireBeetle) / ~5-15 mA (generic DevKit)
│
▼
Timer fires → full reboot → next cycle
```

The deep sleep current depends entirely on the board, not the
firmware. FireBeetle's low-quiescent regulator achieves ~10 µA.
Generic DevKits with AMS1117 regulators and always-on USB-serial
chips draw 5-15 mA — a hardware limitation no firmware can fix.

See Board Profiles for per-board deep sleep measurements.


##### Offline Detection

Offline detection is entirely hub-side — the node has no code for
this. The hub tracks incoming readings against its configured
intervals and flags nodes that miss their expected window. See
Layer 2: Hub Architecture for details.



### Failure Handling & Recovery Paths

#### A — Flashing & Provisioning

Five things can go wrong between "user clicks Flash" and "node is on
the network talking to the hub."

##### Flash operation fails

Corrupt write, bad USB cable, disconnected mid-flash, unsupported
board. This is a flashing tool failure, not a firmware failure — the
node never boots into NodeGarden code.

An interrupted write can leave the device unbootable. Check the stage
reached, board identity and operation state with the test coordinator.
A lost session does not authorize another erase. Follow the
[reinstall safeguards](FIRMWARE_ALPHA_CONTRACT.md#10-reinstall-semantics).

##### WiFi credentials incorrect

The node was flashed with the wrong SSID or password. It boots,
loads credentials from NVS, and begins Tier 1 WiFi retry (every 5
seconds for 2 minutes). Every attempt fails.

After 2 minutes without a successful WiFi association, the node
escalates to Tier 2 recovery: BLE advertising and captive portal
activate simultaneously, without any user action required. The user
connects via the captive portal AP (`NodeGarden-{node_id}`) or BLE
and provides corrected credentials. The node stores the new
credentials in NVS, connects to WiFi, and proceeds to registration.

##### WiFi network not reachable

Router is off, out of range, SSID was changed, or the network is
otherwise unavailable. From the node's perspective this is identical
to incorrect credentials — Tier 1 retry fails, Tier 2 activates.

The difference is that the user must fix the network issue externally
(power on router, move node closer, update SSID via captive portal).
The node continues Tier 2 indefinitely for wired nodes. For battery
nodes, Tier 2 behavior is time-limited — see C (Normal Operation:
Connectivity) for battery-specific Tier 2 timeout.

##### Hub address not resolvable

WiFi connects successfully, but the node cannot reach the hub. This
happens when the stored hub address (from flashing) is wrong, the
hub's IP changed, mDNS is blocked (VLANs, enterprise networks), or
the hub is currently offline.

The captive portal handles this explicitly. After a successful WiFi
connection, the node attempts hub discovery in three steps:

1. Try stored hub address from NVS (IP or hostname from flashing)
2. If that fails, try hardcoded mDNS default `nodegarden.local`
3. If both fail → captive portal Screen 2 appears, asking for manual
   hub address entry

Once the hub is reached, the confirmed address is stored in NVS for
all future boots. Most users with the default hub hostname never see
Screen 2.

> **Implementation status (D3.1):** 1, 2 and the NVS write-back are
> implemented; 3 is not. See *Hub endpoint recovery — what the firmware
> actually does* under Provisioning Method 3 for the shipped behaviour,
> including the 30-second staleness window and the 60-second lookup backoff.

##### BLE provisioning fails

BLE range exceeded (~10m), pairing error, or memory pressure on
ESP32-CAM. BLE provisioning is never the only option — the captive
portal runs in parallel during Tier 2, providing an equivalent
fallback path. If BLE fails, the user connects to the node's AP and
provisions via the captive portal instead.

No firmware-side recovery needed beyond what Tier 2 already provides.


#### B — Registration & Onboarding

Six things can go wrong between "node is on WiFi" and "node enters
normal operation with a valid config."

##### MQTT broker not reachable

The node has WiFi but cannot connect to the MQTT broker — Mosquitto
is down, wrong port, firewall, or the hub's IP changed since
flashing.

The node follows the same hub discovery sequence used during first
boot and WiFi recovery:

1. Try stored hub address from NVS
2. If that fails, try mDNS fallback (`nodegarden.local`)
3. Once the recovered address has actually carried a connection, write
   it to NVS for future boots

> **Implementation status (D3.1):** implemented. NVS is written after the
> recovered address connects, not on the bare resolution — a lookup that
> never connected is never persisted. See *Hub endpoint recovery — what the
> firmware actually does*.

If the broker is still unreachable after discovery, the node retries
MQTT connection every 10 seconds indefinitely. WiFi is working, so
there is no Tier 2 escalation — this is purely an MQTT-level retry
loop. Sensors are not read and no sleep cycles run; the node is
unprovisioned and has no configured devices.

For battery nodes during onboarding, this is acceptable — the user
is actively setting up, battery drain is not optimised against.

##### hardware_info publish fails

If the local MQTT queue rejects a subscription or announcement,
the unprovisioned node retries after 5 seconds. A new connection
starts discovery immediately. While waiting for setup, the node
refreshes a successfully queued announcement every 60 seconds so
a missed Hub write can recover without a reboot. See the
[MQTT contract](MQTT_CONTRACT.md) for replay handling.

The `hardware_info` message is published with the retained flag.
This means even a single successful publish is sufficient — the
broker stores it and delivers it to the hub application whenever
the hub subscribes, even if the hub restarts hours later.

To avoid ghost nodes, Node publishes empty retained message on
`nodegarden/unprovisioned/{node_id}/hardware_info` after cmd ack to 
clear the retained registration from the broker.

##### Hub application not running

The MQTT broker is up and the node published `hardware_info`
successfully, but the hub application (FastAPI) is down. From the
node's perspective, nothing is wrong — it sits in the unprovisioned
waiting state, subscribed to `nodegarden/unprovisioned/{node_id}/cmd`,
waiting for a config push.

Because `hardware_info` is published with the retained flag, the hub
application receives it immediately when it starts up and subscribes
to `nodegarden/unprovisioned/+/hardware_info`. The node appears in
the onboarding wizard without any re-publish or user action.

The node waits indefinitely. No timeout, no escalation. The user is
in the setup flow — if the hub is down, fixing the hub is the user's
next step, not the node's problem.

##### Config push rejected by node

Already defined in the happy path. The node validates the incoming
config in RAM before writing anything. If any validation check fails,
the node publishes a reject acknowledgment with a reason string on
the unprovisioned status topic:

```
nodegarden/unprovisioned/{node_id}/status
{"cmd": "config", "status": "rejected", "reason": "..."}
```

The active NVS slot is untouched. The node stays unprovisioned and
continues waiting for a corrected config push. The hub UI surfaces
the rejection reason so the user can fix the configuration.

```
{"cmd": "config", "status": "rejected", "reason": "missing_field_intervals"}
```

The node stays unprovisioned. Investigate repeated NVS failures as a
possible storage fault before considering further writes.

##### Power loss during config write

The two-slot NVS model is designed for exactly this case. Steps 1–4
(validate, serialize, write to inactive slot, read-back verify) can
be interrupted at any point without consequence — the active slot
pointer has not been switched yet.

Step 5 (switch active_slot pointer) is a single-byte NVS write —
the shortest possible critical window. Even in the unlikely event of
power loss during this write, the pointer either switched or it
didn't.

The boot path handles any outcome safely. On boot, the node reads
the active slot pointer, loads the blob, and verifies CRC. If
verification fails, it tries the other slot. If both slots fail
verification — which on a fresh node means both are empty — the
node enters unprovisioned waiting state, identical to a freshly
flashed device. The user re-runs the onboarding wizard.

The existing boot fallback model covers this case without any
additional recovery code.

##### Config NVS write fails

The config passed validation but the physical write to the inactive
NVS slot failed, or the read-back CRC verification did not match.
The two-slot model guarantees safety: writes always target the
inactive slot, so the active slot is untouched regardless of where
the write fails.

The node publishes a reject acknowledgment:

```
{"cmd": "config", "status": "rejected", "reason": "nvs_write_failed"}
```

The node continues with its current state — unprovisioned if this
was the initial config push, or running on the previous valid config
if this was a live reconfiguration. Stop on repeated NVS errors and
investigate the device before another write.


#### C — Normal Operation: Connectivity

Six things can go wrong with the network connection during normal
operation — after the node is provisioned and running.

All connectivity failures share one principle: sensors never stop
reading. Data is buffered on a best-effort basis and delivered when 
connectivity returns. Buffer capacity is finite — oldest readings 
are overwritten when full. The only exception is Safe Mode (see K 
— Crash Recovery).

##### WiFi connection drops (wired node)

Router reboot, signal loss, interference, DHCP lease expired. The
node detects the disconnect immediately (TCP connection lost).

Recovery follows the same two-tier model as first boot:

- **Tier 1** (0–2 minutes): WiFi retry every 5 seconds. Sensors
  continue reading on schedule. Measurements are buffered in RAM.
  Camera continues capturing to SD or PSRAM. MJPEG live stream
  stops — it requires an active connection.
- **Tier 2** (after 2 minutes): BLE advertising and captive portal
  activate alongside WiFi retry every 30 seconds. Sensors and
  camera continue unaffected. The user can provide new WiFi
  credentials if the network changed.

On successful WiFi reconnect, the node runs the hub discovery
sequence (stored address → mDNS fallback → NVS update if new IP)
before reconnecting MQTT. The router may have assigned the hub a
new IP during the outage.

After MQTT reconnect, the node flushes all buffered readings
(oldest first, original timestamps preserved) and resumes normal
operation.

Tier 1 duration (default 2 minutes) is user-configurable via hub
settings.

##### WiFi fails on battery node wake

The node woke from deep sleep, read its devices, and now WiFi
won't connect. Router temporarily down, channel changed, or out
of range.

The node already has current readings from the device read phase
(battery nodes read devices before WiFi). These are stored in the
RTC memory buffer — no data is lost, only delivery is delayed.

Tier 1 and Tier 2 follow the same model as wired, with one
critical addition: a battery-aware timeout.

- **USB power detected:** Tier 2 runs indefinitely — the node is
  not draining its battery.
- **Battery only:** After 10 minutes in Tier 2 (default,
  user-configurable), the node stores its readings in RTC memory
  and returns to deep sleep. Next wake cycle retries from scratch.

The 10-minute limit prevents a single connectivity failure from
draining the battery. At ~120 mA active draw, 10 minutes costs
~20 mAh — acceptable as a one-time recovery attempt, but not
sustainable if repeated. The next normal wake cycle retries
automatically.

##### MQTT broker not reachable

WiFi is working but the MQTT broker is down — Mosquitto crashed,
Docker container restarting, firewall change, or the hub's IP
changed.

**Wired nodes:**

1. Run hub discovery sequence (stored address → mDNS → NVS update)
2. If broker still unreachable, retry MQTT connection every 10
   seconds
3. Sensors continue reading on schedule, measurements buffered in
   RAM
4. Camera continues capturing to SD or PSRAM

No Tier 2 escalation — WiFi is working, BLE and captive portal
cannot help with a broker-level issue.

**Battery nodes:**

1. Three MQTT reconnect attempts, 2 seconds apart
2. If all fail, run hub discovery sequence (mDNS fallback)
3. If still unreachable: store readings in RTC buffer, sleep
   on normal schedule

No special timers, no shortened intervals, no Tier 2 escalation.
The node continues its normal cycle — wake, read devices, attempt
MQTT, buffer if it fails, sleep. Readings are safe in RTC memory
and flushed when connectivity returns.

##### MQTT authentication rejected

The broker actively rejects the connection (CONNACK code 5 — not
authorized). This is a definitive failure, not a transient issue.
Retrying with the same credentials will never succeed.

Common cause: the hub was reinstalled or the MQTT password was
regenerated, but the node still has the old credentials.

Check the [rotation state](MQTT_CONTRACT.md#7-credential-ownership)
before considering supervised reprovisioning. The Hub builds NVS from
the canonical plaintext secret held in
`hub_secrets` (SQLite). Note that the Mosquitto password file
(`config/mosquitto/password_file`) holds *hashes*, not a usable
password: it is a derived artifact regenerated from `hub_secrets` on
every stack start and cannot be used to recover the credential.

**Wired nodes:** Retry every 60 seconds (not faster — the result
won't change, and frequent connection attempts add unnecessary
broker load). Sensors continue reading, measurements buffered in
RAM. LED signals authentication failure.

**Battery nodes:** Normal wake cycle, attempt MQTT connection each
wake. No shortened intervals — faster retries don't help. Readings
buffered in RTC memory as usual.

Both: no Tier 2 escalation. BLE and captive portal provision WiFi
credentials, not MQTT credentials. The hub detects the problem
via offline detection (node stops delivering data) and alerts the
user.

##### MQTT publish fails (no PUBACK)

The MQTT connection appeared healthy but a published message is not
acknowledged by the broker — network congestion, broker overloaded,
or connection silently broken.

**Wired nodes:** If no PUBACK arrives within 10 seconds, the node
treats the connection as lost. The unacknowledged reading is moved
to the RAM buffer. The node triggers MQTT reconnect, which follows
the same recovery path as "MQTT broker not reachable" above. On
successful reconnect, buffered readings are flushed.

**Battery nodes:** Already defined in the happy path. 10-second
PUBACK timeout, then buffer the reading in RTC memory and continue
with camera delivery and command handling if applicable. Buffered
readings are flushed on the next successful connection.

No new mechanism needed — PUBACK failure is treated as a connection
loss, reusing the existing buffer and reconnect flows.

##### Hub application down, broker running

The MQTT broker accepts connections and acknowledges publishes, but
the hub application (FastAPI) is not processing messages. The node
publishes successfully — PUBACK arrives, data is stored in the
broker.

From the node's perspective, nothing is wrong. The command protocol
response does not arrive (no `{"cmd": "none"}` or `{"cmd": "queue"}`),
triggering the 10-second command timeout. The node logs the timeout
and continues normally — NTP check, disconnect (battery: sleep).

Data is delivered to the broker. The hub application processes the
backlog when it restarts. No recovery action needed on the node
side.


#### D — Normal Operation: Device Reading

Three things can go wrong when the node reads its configured
devices during a normal cycle.

Device reading failures are isolated per device — a failing sensor
never blocks or delays other devices in the same cycle.

##### Sensor read fails (I2C / One-Wire)

I2C and One-Wire protocols have built-in integrity checks — I2C
uses ACK/NACK on every byte, One-Wire (DS18B20) uses CRC across
the full response. Either the data arrives correctly, or the read
fails with a clear error code. There is no ambiguous middle ground.

Common causes: loose wiring, corroded connector, power glitch,
defective sensor, or (for DS18B20) a conversion that was not ready
in time.

On a failed read, the node retries once immediately. If the retry
also fails, the node publishes an error payload on the affected
measurement topic instead of a normal reading:

```json
{
  "error": "read_failed",
  "device": "water_temp_1",
  "ts": 1710700000,
  "ip": "192.168.1.47",
  "power_policy": "wired",
  "runtime_mode": "continuous",
  "fw_version": "0.1.0",
  "rssi": -42,
  "diagnostics": { ... }
}
```

No `value`, no `unit`, no `raw` — just the error flag with standard
status fields. The hub receives proof that the node is alive and
attempted the read, and can alert the user that a specific sensor
is failing.

All other devices in the same cycle are unaffected. The failed
device is attempted again on its next scheduled interval as normal.

##### I2C bus lockup

I2C is a shared bus — all I2C devices (BME280, BH1750, etc.) share
the same two wires (SDA and SCL). If one device hangs and holds a
line low (for example after a power glitch), no other I2C device
on the bus can communicate. One stuck device blocks the entire bus.

The fix is a standard I2C bus recovery procedure defined in the
I2C specification:

1. I2C read times out (100ms per device)
2. Node clocks SCL manually 9 times — this forces any stuck device
   to release the bus
3. Full bus reinitialisation (`Wire.end()` + `Wire.begin()`)
4. Retry the read once

If the retry succeeds, the cycle continues normally. If the bus is
still stuck, all I2C devices are marked as errors for this cycle
(same error payload as above). The next scheduled cycle attempts
all I2C reads again from scratch.

The `i2c_resets` counter in the diagnostics payload tracks how
often bus recovery has been triggered. A rising count signals
a hardware issue — the hub can alert the user.

##### ADC delivers implausible values

ADC reads cannot fail — the hardware always returns an integer
between 0 and 4095. There is no error code, no integrity check.
A disconnected probe, a corroded connector, or a dead sensor all
produce a valid-looking number.

The node does not attempt to judge whether an ADC value is
plausible. It publishes the reading as-is, every cycle, with both
the converted `value` and the `raw` ADC integer.

Plausibility detection is hub-side:

- **Raw ADC stuck at 0 or 4095** across multiple readings indicates
  an open or shorted pin — detectable from the `raw` field.
- **Converted value outside expected range** (e.g. pH 14.8) is
  detected by user-configured threshold alerts on the hub.
- **Sudden jumps** in otherwise stable readings are detectable by
  hub-side anomaly logic.

No retry, no filtering, no suppression on the node. The node's job
is to report what the hardware says. The hub's job is to decide
what it means.


#### E — Normal Operation: Camera

Seven things can go wrong with camera operations during normal
operation.

Camera failures are always isolated — a camera problem never
blocks or delays sensor readings in the same cycle.

##### Camera initialisation fails

`esp_camera_init()` fails on boot or after deep sleep wake.
Known issue on ESP32-CAM boards, occurring in roughly 1–5% of
wake cycles — commonly caused by loose flex cable connections,
PSRAM timing issues, or power supply instability.

The node retries once (full deinit + reinit cycle). If the retry
also fails, the camera is deactivated for this cycle. The node
publishes an error on the camera topic:

```json
{
  "error": "camera_init_failed",
  "ts": 1710700000,
  "ip": "192.168.1.47",
  ...status fields...
}
```

All sensor readings proceed normally. The next scheduled cycle
attempts camera initialisation again from scratch.

##### Snapshot capture fails

The camera initialised successfully but frame capture returns null
— buffer allocation failed, timing error, or hardware glitch. This
is rare (~0.1% of captures) when init succeeded.

Same recovery as init failure: one retry. If the retry also fails,
publish an error on the camera topic, skip the snapshot for this
cycle, attempt again on the next scheduled interval. Sensor
readings are unaffected.

##### Hub cannot fetch image via HTTP

The hub receives the camera notification but fails to retrieve the
image from the node's HTTP endpoint (`GET /capture`). Three causes:

- **Stale IP address:** The node's IP changed after DHCP renewal.
  The hub uses the `ip` field from the camera notification payload
  itself, not a cached value — this is already handled by the happy
  path design.
- **HTTP timeout (wired node):** Network hiccup or node busy. The
  hub retries the fetch. This is hub-side logic (Layer 2).

For retry limits and missed captures see [camera fetch failures](HUB_FAILURE_HANDLING.md#camera-fetch-failures).

##### image_ack not received (battery node)

The following battery and local storage cases are design scenarios.
The wired Alpha path does not rely on these recovery mechanisms.

Already defined in the happy path. The battery node waits up to 60
seconds (default) for the hub to confirm image receipt. 60 seconds
is generous — even a high-resolution UXGA image (~150 KB) over weak
WiFi transfers in under 10 seconds. The timeout only fires when the
hub is genuinely unresponsive.

On timeout, the node follows a storage hierarchy:

1. **SD card available:** Save image to SD. Hub syncs it on the next
   successful connection. No image lost.
2. **No SD card:** Image is lost. Node logs the failure.

The node continues to command handling and sleep regardless of
outcome.

##### PSRAM buffer full (no SD, WiFi outage)

During a WiFi outage, the node continues capturing snapshots and
buffers them in PSRAM (if available and no SD card present). PSRAM
is finite — eventually the buffer fills up.

When the buffer is full, the oldest frames are overwritten in a
ring-buffer pattern. This matches the same principle used for
sensor data buffering in RTC memory: newest data takes priority.

The trade-off is accepted at setup time — the user chose a storage
mode without SD card, and the buffer settings (quality, interval)
determine how long the buffer lasts before overwriting begins. This
is clearly communicated during onboarding.

Future enhancement: intelligent thinning (drop every second frame
instead of the oldest, preserving wider timelapse coverage at
reduced resolution). Not in scope for Phase 1.

##### SD card full or defective

Two failure modes, same consequence:

- **Full:** Write returns an error. No more space.
- **Defective:** SPI write fails. Card unresponsive or corrupted.

On SD write failure, the node falls back automatically through the
storage hierarchy:

1. **PSRAM available:** Continue capturing to PSRAM buffer. No
   interruption in snapshot coverage.
2. **No PSRAM:** Snapshots are lost until the SD issue is resolved.

The node publishes an error on the camera topic:

```json
{
  "error": "sd_write_failed",
  "ts": 1710700000,
  "ip": "192.168.1.47",
  ...status fields...
}
```

The hub alerts the user. Sensor readings are completely unaffected.
The node does not retry SD writes within the same cycle — if the
card is full or defective, retrying won't help. Each subsequent
cycle attempts SD access again in case the issue was transient.

##### MJPEG live stream interrupted

The stream is on-demand — frames are only captured and sent while
a client is actively connected. If the client disconnects (user
closes browser, WiFi hiccup, hub proxy drops the connection),
frame capture stops immediately. Zero overhead when nobody is
watching.

A new client connection restarts the stream. No recovery needed,
no data loss — the stream is live, not buffered. This is a
wired-only feature; battery nodes cannot serve streams.


#### F — Normal Operation: Commands

The [command matrix](api_endpoints.md#current-command-support) and
[OTA operation rules](api_endpoints.md#current-ota-behavior) govern the
running implementation. The following earlier failure scenarios do not
establish support for battery queues, indicator commands or automatic
firmware recovery.

Five things can go wrong with hub-to-node command delivery and
execution during normal operation.

##### Command does not reach the node

The Hub keeps a pending intent in SQLite until it can attempt delivery
or the command expires. A transport retry uses the same command ID.
Check the correlated result before considering an explicit retry.

##### Command processing fails

The node received a command but cannot process it.

The [firmware handler](../firmware/src/config/config_handler.cpp) cannot
correlate invalid JSON and emits no acknowledgement for it. Unsupported
commands can also go unanswered.

**Command-specific failures** are handled by their respective
sections: config validation and NVS write failures in Section B,
calibration prerequisites in the happy path (requires on-demand
mode, correct device type), OTA failures below.

A correlated configuration rejection can retain its reason on the command
even when the [node summary](api_endpoints.md#configuration-rejection)
omits it.

##### Command acknowledgment lost

The table and version-only OTA guards below record an earlier proposal.
For current retries use the [command lifecycle](api_endpoints.md#current-command-support).
OTA binds an operation to an exact artifact and evaluates boot evidence.

The node processed the command successfully but the cmd_ack did not
reach the hub — MQTT connection dropped at exactly the wrong moment.
The hub does not know whether the command was applied.

The hub's response is to re-send the command after a timeout (Layer
2 logic). The node must handle receiving the same command again.
Earlier design assumptions for duplicate commands follow.

| Command          | Received again                          | Result           |
|------------------|-----------------------------------------|------------------|
| `config`         | config_version not > current → reject   | Safe             |
| `find`           | LED blinks again for 30 seconds         | Harmless         |
| `calibrate`      | Already in calibration mode             | Harmless         |
| `calibrate_save` | Node exited calibration → rejected      | Safe             |
| `on_demand`      | Timer resets                            | Harmless         |
| `sleep`          | Already in sleep cycle → no-op          | Harmless         |
| `ota`            | Version guard prevents re-download      | Safe (see below) |

OTA has two explicit guards to ensure idempotency:

**Guard 1 — already on target version:** The node compares the
`target_version` in the OTA command against its running
`fw_version`. If they match, the node responds
`{"cmd": "ota", "status": "already_current"}` without downloading
anything.

**Guard 2 — OTA already in progress:** If a download or partition
write is currently active, the node responds
`{"cmd": "ota", "status": "rejected", "reason": "ota_in_progress"}`.

Both guards are trivial checks (one string comparison, one boolean
flag) with zero overhead. Together they make OTA as safely
repeatable as every other command.

##### OTA update fails

> The battery threshold, failure responses and rollback timer in these
> scenarios are historical design assumptions. Check the [current V1
> operation](api_endpoints.md#current-ota-behavior) before recovery.
> A lost response cannot prove which image is running.

The OTA process writes a new firmware binary to the inactive app
partition — a large operation (~1–2 MB download) with multiple
failure points.

**Battery gate:** Nodes with less than 20% battery reject OTA
immediately:
`{"cmd": "ota", "status": "rejected", "reason": "battery_low"}`.
An OTA download interrupted by a dead battery could leave the
inactive partition in a partially written state — harmless for the
current boot (active partition untouched), but wasted time and
power.

**Download failure:** Network interruption, hub unreachable mid-
transfer, timeout. The active partition is untouched — the download
targets the inactive partition exclusively. The node reports:
`{"cmd": "ota", "status": "rejected", "reason": "download_failed"}`.
Hub can retry.

**Checksum mismatch:** Download completed but the binary does not
match the expected checksum. The node does not flash the corrupt
image:
`{"cmd": "ota", "status": "rejected", "reason": "checksum_mismatch"}`.
Hub can retry.

**Partition write failure:** Flash write error during the image
commit. Same safety model as config NVS writes — the active
partition is untouched:
`{"cmd": "ota", "status": "rejected", "reason": "write_failed"}`.

In all failure cases, the node continues running on its current
firmware. No reboot, no disruption. The hub can offer the user a
retry.

##### OTA rollback required

The OTA download and flash succeeded, the node rebooted into the
new firmware, but the new firmware is broken.

The ESP32 A/B partition scheme provides automatic rollback. After
flashing the new firmware to the inactive partition, the bootloader
boots into it on a provisional basis. The new firmware must call
`esp_ota_mark_app_valid()` within 60 seconds to confirm it is
working. If it does not — because it crashes, hangs, or fails to
reach that code path — the bootloader automatically reverts to the
previous partition on the next reboot.

The 60-second validation window ensures that a crash-looping
firmware never persists. The node returns to its previous working
firmware without user intervention.

Edge case: firmware that boots and marks itself valid but is subtly
broken (for example, MQTT connection fails due to a bug). This is
not caught by the 60-second rollback mechanism. See Section K
(Crash Recovery) for how the watchdog and Safe Mode handle
firmware that runs but misbehaves.


#### G - Normal Operation: Timekeeping

Three things can go wrong with the node's clock during normal
operation.

##### NTP server not reachable

The hub's NTP server is the node's time source. If the NTP container
is down or the hub is offline, the node cannot sync its clock.

This is rarely an isolated failure — if the hub is offline, the node
likely also has MQTT issues, handled by Section C. But if the broker
runs while the NTP container is down, the node has connectivity but
no time sync.

**Wired nodes:** The system clock continues running on the RTC
oscillator. Drift is ~0.5–2% — a few seconds after 6 hours. The
node retries NTP at the next configured sync interval (default: 6
hours). Timestamps become slightly inaccurate but remain usable for
hydroponics monitoring.

**Battery nodes:** The RTC offset calculation continues working
(`current_time = last_ntp_time + rtc_elapsed`). Drift accumulates
until the next successful sync. See "RTC drift accumulates" below.

NTP sync failure is logged silently. No tier escalation, no alert,
no interrupted readings. The node retries at the next scheduled
sync interval.

##### RTC memory lost after complete power loss (battery node)

Battery swap, deep discharge, or prolonged storage. RTC memory is
wiped — no `last_ntp_time`, no device timestamps, no buffer. The
node boots with no absolute time reference.

The normal battery cycle runs unchanged — no special boot path:

1. RTC counter starts at zero on boot
2. Devices are read, timestamped with seconds since boot
3. WiFi connects, MQTT connects
4. NTP sync is attempted during the network phase

**If NTP succeeds:** `has_ntp_reference` flips to true. The
readings from this cycle were taken before NTP, so they are
published with relative timestamps (`time_relative: true`). From
the next cycle onward, all timestamps are absolute.

**If NTP fails:** Readings are published with relative timestamps.
The relative `ts` value counts seconds since boot.

```
Payload with relative timestamp:
{
"value": 6.2,
"unit": "pH",
"ts": 2,
"time_relative": true,
...status fields...
}
```

The Hub records [receipt time](influxdb_measurement_design.md#sensor_data)
for each such message. It cannot reconstruct the original spacing of
a buffered batch from boot seconds across restarts.

This continues until NTP succeeds on a subsequent cycle, which may
be the very next wake or several cycles later. Once NTP is
available, the flag flips and normal absolute timestamps resume
immediately.

The entire mechanism is a single conditional in the publish path:

```
ts = has_ntp_reference ? absolute_ntp_time : seconds_since_boot
```

No special boot sequence, no delayed readings, no lost data.

##### RTC drift accumulates

The ESP32 RTC oscillator drifts ~0.5–2% depending on the board and
temperature. If NTP sync is missed over many cycles (hub repeatedly
offline during sync windows), drift accumulates.

Worst case: 24 hours without sync → up to ~30 minutes drift. 48
hours → up to ~60 minutes.

For hydroponics monitoring this is acceptable — trends are measured
over hours, not seconds. The hub can detect drift by comparing
node timestamps against broker receive timestamps. A growing
divergence signals missed NTP syncs.

No recovery code needed on the node. The next successful NTP sync
resets the drift to zero. The hub can optionally alert the user if
timestamp drift exceeds a configurable threshold (for example 5
minutes) — this is a Layer 2 concern.


#### H — Normal Operation: Power

Five things can go wrong with power management during normal
operation. None require node-side recovery code — the node reports
what its hardware says, the hub decides what it means.

##### Battery ADC delivers incorrect values

Voltage divider incorrectly wired, ADC pin defective, or cable
break. The node calculates battery percentage from garbage input.
Consequences range from premature conservation mode (percentage
reads too low) to unexpected death (percentage reads too high,
SBM stays in continuous mode on a nearly empty battery).

The node cannot detect this — ADC always returns a number (same
principle as analog sensor readings in Section D). The node
publishes `battery.voltage` and `battery.percent` in every payload.
The hub can detect anomalies over time: wild jumps, unrealistically
fast drops, voltage rising without a charge source.

No node-side recovery. Hub-side anomaly detection (Layer 2).

##### USB detection incorrect (backup mode)

The USB detect pin delivers a false signal — reads present when
absent or vice versa. Consequences:

- **False present:** Backup-policy node stays in continuous mode
  without external power. Battery drains at ~120 mA instead of
  sleeping.
- **False absent:** Backup-policy node sleeps despite having USB
  power. Unnecessary data frequency reduction.

Same principle: the node publishes `usb_present` in every payload.
The hub can correlate `usb_present`, `runtime_mode`, and
`battery.voltage` trends to detect inconsistencies.

No node-side recovery. Hub-side anomaly detection (Layer 2).

##### SBM hysteresis flapping

Battery percentage hovers exactly around the 85%/75% threshold,
causing rapid switching between continuous and sleep mode.

Already solved in the happy path: Smart Battery Management uses a
10% hysteresis band (continuous mode activates at 85%, deactivates
at 75%). This prevents oscillation by design.

The only scenario where flapping could still occur is if battery
ADC values are jumping erratically due to hardware issues (FP36).
That is an ADC problem, not a hysteresis problem — see above.

##### Battery fully depleted

The node cannot wake up. No firmware can help here.

Hub-side: offline detection triggers. The node stops delivering
data, the hub alerts the user. The last received payload contains
`battery.percent` and `runtime_mode`, allowing the hub to display
a specific cause: "Battery depleted on [node name], last seen at
3%."

No node-side recovery. Hub-side offline detection and alerting
(Layer 2).

##### Conservation mode insufficient

Battery is below 20%, configured reporting cadences are doubled, but the battery
continues dropping. This is expected behaviour — conservation mode
extends runtime, it does not prevent eventual depletion.

Hub-side: the node reports `runtime_mode: conservation` in every
payload. The hub alerts the user on entry to conservation mode.
The user's action is to replace the battery or connect a charge
source before the node reaches FP39 (full depletion).

No node-side recovery. Hub-side alerting (Layer 2).


#### I — Config Lifecycle (Post-Onboarding)

Three things can go wrong when the node's configuration is changed
after initial onboarding.

##### Live reconfiguration fails

Validation rejects the new config, NVS write fails, or power is
lost during the write. All failure modes and recovery paths are
identical to the initial config push — see Section B. The two-slot
NVS model guarantees the node continues running on its previous
valid config if anything fails.

##### Reboot after reconfiguration hangs

The node accepted and applied the new config, rebooted, but does
not return to normal operation. Two sub-cases:

**WiFi does not reconnect:** The router may be temporarily down or
the network situation changed during the reboot window. Normal
Tier 1 / Tier 2 WiFi recovery from Section C applies. The config
itself is not the cause — WiFi credentials are stored separately
in NVS and are not part of the config payload.

**Runtime crash with valid config:** The config passed all
validation checks but causes a crash at runtime — a firmware bug,
an edge case the validation did not catch, or a hardware
interaction that only manifests during operation. The watchdog
detects the crash loop and the node enters Safe Mode (see
Section K). From Safe Mode, the hub can push a corrected config.

Future enhancement: a `revert_config` command that switches the
active NVS slot pointer back to the previous config — instant
rollback with zero writes. The inactive slot already holds the
previous valid config until the next config push overwrites it.
Not in scope for Phase 1.

##### Both NVS config slots corrupt

Already defined in the happy path boot sequence. If the active
slot fails CRC verification, the node tries the other slot. If
both fail, the node enters unprovisioned waiting state — identical
to a freshly flashed device. The user re-runs the onboarding
wizard.

This requires two separate write failures across two different
config pushes — an extreme edge case. No additional recovery code
needed.


#### J — Calibration

Five things can go wrong during the pH/EC calibration process.
Three are already handled by explicit rejections in the happy path.

##### Calibration without on-demand mode (battery node)

Already defined in the happy path. A `calibrate` command sent to a
battery node that is not in on-demand mode is rejected immediately:

```json
{"cmd": "calibrate", "status": "rejected", "reason": "requires_on_demand"}
```

No recovery needed. The user must wake the node via the BOOT button
or send `on_demand` during a normal wake cycle before starting
calibration.

##### Probe settling takes too long

The hub monitors the raw ADC stream for stability (<0.5% drift over
10 seconds). If the probe never stabilises — defective probe, probe
not submerged, air bubbles, temperature fluctuations — the hub
cannot confirm a reference point.

This is entirely hub-side. The node streams raw values indefinitely
until it receives `calibrate_save` or `calibrate_abort`. It has no
timeout and no opinion on stability.

The hub UI can warn the user after a configurable period (for
example 5 minutes without stable readings). The user can then fix
the issue (reposition probe, wait for temperature to settle) or
abort the calibration.

Abort is an explicit command:

```json
{"cmd": "calibrate_abort", "device": "ph_1"}
```

The node stops streaming, resumes the normal reading schedule for
the target device, and acknowledges:

```json
{"cmd": "calibrate_abort", "status": "applied", "device": "ph_1"}
```

No coefficients are written. Previous calibration values (if any)
remain in NVS untouched. For battery nodes in on-demand mode, the
on-demand timeout resumes from where it was paused.

`calibrate_abort` on a device not currently in calibration is
rejected:

```json
{"cmd": "calibrate_abort", "status": "rejected", "reason": "not_calibrating"}
```

##### calibrate_save while not calibrating

Already defined in the happy path. Rejected immediately:

```json
{"cmd": "calibrate_save", "status": "rejected", "reason": "not_calibrating"}
```

##### Power loss during calibration

Two sub-cases, neither requires recovery code:

**Before calibrate_save:** No coefficients have been written. The
node reboots, loads config from NVS, and resumes normal operation
with its previous calibration values (or `uncalibrated: true` if
never calibrated). The user restarts calibration from scratch.

**During calibrate_save NVS write:** The write is small — slope,
offset, and timestamp. Either it completed or it didn't. If it
didn't, previous values remain in NVS. Same atomic principle as
config writes, but on a much smaller scale.

Calibration is stateless until the moment of save. No partial state
can persist across a reboot.

##### sleep command during calibration

Already defined in the happy path. Rejected to prevent accidental
termination of a calibration session:

```json
{"cmd": "sleep", "status": "rejected", "reason": "calibration_active"}
```


#### K — Crash Recovery & Safe Mode

The last line of defence when the node's firmware crashes repeatedly
and normal operation is not possible.

> **Implementation status (Node Detail A2, 2026-08-09):** This section remains
> target firmware architecture. Automatic crash-loop detection, Safe Mode
> entry/exit, and the periodic Safe Mode status loop are not implemented in the
> current firmware. The hub persists and projects `runtime_mode=safe_mode`, a
> stable nullable reason code, and nullable entered-at only when those facts are
> actually reported; diagnostic counters never synthesize them.

##### Watchdog

The ESP32's built-in Task Watchdog Timer (TWDT) monitors the
firmware's main loop. The node feeds the watchdog on every loop
iteration. If the main loop hangs — deadlock, infinite loop,
unhandled exception — the watchdog triggers a hardware reset after
30 seconds (configurable).

No external hardware needed. The TWDT is a hardware timer on the
ESP32 chip, activated via `esp_task_wdt_init()` and fed via
`esp_task_wdt_reset()` in the main loop.

##### Crash detection

On every boot, the node checks `esp_reset_reason()` to determine
why it started:

- **Planned wakes** (`DEEPSLEEP_RESET` from timer or GPIO) —
  normal battery cycle. Boot counter is not incremented.
- **Unplanned resets** (`TG0WDT_SYS_RESET`, `TG1WDT_SYS_RESET`,
  `SW_RESET`, `POWERON_RESET` after a watchdog event) — something
  went wrong. Boot counter in RTC memory is incremented.

The boot counter and a `last_crash_timestamp` are stored in RTC
memory (8 bytes total). On each unplanned reset, the node checks:
more than 5 unplanned boots within the last 10 minutes?

```
Boot
  │
  ▼
Check esp_reset_reason()
  │
  ├─ Planned wake (timer, GPIO)
  │    → boot counter unchanged
  │    → normal operation
  │
  └─ Unplanned reset (watchdog, software)
       │
       ▼
  Increment boot counter
  Record timestamp
       │
       ▼
  > 5 unplanned boots in 10 minutes?
       │           │
      NO          YES
       │           │
       ▼           ▼
  Normal        Enter Safe Mode
  operation
```

##### Safe Mode

Safe Mode is a minimal operating state. The node is alive and
reachable but does no productive work. Its sole purpose is to
accept a fix from the hub.

**What runs:**
- WiFi connection (Tier 1 / Tier 2 recovery if needed)
- MQTT connection to broker
- Subscription to `nodegarden/{node_id}/cmd`
- LED: fast blink red
- Periodic status publish: `{"runtime_mode": "safe_mode", ...}` every
  `safe_mode_status_interval` for as long as Safe Mode remains active

**What does not run:**
- No device readings
- No camera operations
- No sleep cycles
- No device, camera, or sleep scheduler timers

`safe_mode_status_interval` is a firmware constant fixed at **300 seconds**.
It is not part of node configuration because a node can enter Safe Mode with a
broken config. Conservation does not apply to this interval: Safe Mode does not
run Smart Battery Management, the normal scheduler, or a sleep cycle.

This periodic publish does not meaningfully worsen battery use. A battery node
in Safe Mode is already awake, holds an open MQTT connection, and does not
sleep; one small status message every five minutes is negligible beside that
baseline cost and keeps the node visible for OTA recovery.

The interval is a cadence source for hub-side liveness. Its effect on node
connectivity is defined in the
[API contract](api_endpoints.md#liveness-and-measurement-staleness); the hub
rule is not duplicated here.

The node stays awake and connected indefinitely, regardless of
power policy. A battery-policy node in Safe Mode does not sleep —
erreichbarkeit takes priority over battery conservation. If the
battery depletes while in Safe Mode, that is acceptable. A node
that sleeps in Safe Mode is unreachable and therefore unfixable.

##### Exiting Safe Mode

Two paths out of Safe Mode, both via hub commands:

**New config push:** The hub sends a corrected configuration. The
node processes it through the normal config validation and NVS
write path (Section B). On successful apply, the boot counter is
reset to zero and the node reboots into normal operation.

**OTA update (design scenario):** Safe mode does not grant admission.
Only a [verified operation result](api_endpoints.md#current-ota-behavior)
can establish success.

In this design both paths reset the boot counter implicitly — no separate
`reset_safe_mode` command needed.

**Manual reboot** (reset button, power cycle) without a prior fix
does not help. The boot counter is still high, the same firmware
and config are loaded, the same crash occurs, and the node re-enters
Safe Mode. This is correct and intentional — Safe Mode persists
until the root cause is fixed.

**Re-flash via USB** is the nuclear option. Erases everything,
writes fresh firmware and config. Always works, but requires
physical access to the node.

##### Recovery status report

After exiting Safe Mode and returning to normal operation, the
node's first published payload includes `runtime_mode: X`
(appropriate mode for its power policy). The hub can
detect the transition from `safe_mode` to normal and log the
recovery event.

The hub can display to the user:
- Node was in Safe Mode
- Cause: repeated crashes (watchdog resets)
- Resolution: new config / OTA applied
- Node is now operating normally

This is a Layer 2 UI concern — the node simply reports its
`runtime_mode` as it always does.
