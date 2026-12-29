# NodeGarden — Node Firmware

ESP32 firmware for NodeGarden sensor/camera nodes. **One universal application
binary per firmware target**; board-specific behaviour comes at runtime from
the board profile in NVS.

Supported Phase 1 boards: Generic ESP32 DevKit, FireBeetle 2 ESP32-E, ESP32-CAM.
All of them are classic ESP32s and therefore share the single firmware target
`esp32`. Additional ESP32 MCU families would introduce another firmware target
without changing board-level provisioning semantics.

### Which environment to build

| Env | Use | Credentials | Exports |
| --- | --- | --- | --- |
| `esp32-node` | day-to-day development (default) | your `include/dev_secrets.h` | nothing |
| `esp32-node-debug` | development, louder logs | same | nothing |
| `esp32-node-release` | the distributable release | `dev_secrets.example.h` only | the tracked bundle |

`pio run` builds the development env and **exports nothing** — it cannot modify
the tracked release seed. Producing a distributable release is a deliberate act:

```
pio run -e esp32-node-release
```

which refuses to export unless the tree is clean and the linked image is proven
free of local credentials.

**Rules, and the incident behind them:**
[`../docs/RELEASE_SECURITY_CONTRACT.md`](../docs/RELEASE_SECURITY_CONTRACT.md).

## What gets flashed onto a node

A factory flash starts from a fully erased chip, so it writes the complete
artifact set — not just the application:

```
Firmware target bundle          shared by every node of this target
  bootloader.bin                first-stage boot code
  partition-table.bin           the flash map the bootloader reads
  ota_data_initial.bin          the OTA-data partition, ERASED (8192 x 0xFF):
                                the bootloader selects ota_0 and records it
                                VALID after loading it. Never PlatformIO's
                                boot_app0.bin (issue #48).
  firmware.bin                  the application. Identical on every node,
                                and the image OTA replaces later.

Per-device                      unique to one physical node
  nvs.bin                       ESP-IDF NVS partition with this node's WiFi
                                and MQTT credentials plus its board profile.
                                It contains secrets.
```

Erasing a chip removes the bootloader and partition table along with
everything else, so writing only `firmware.bin` + `nvs.bin` leaves a node that
never boots. The bundle exists to make "erase, then write this" complete.

### Where the bundle comes from

`scripts/export_release.py` runs as a PlatformIO post-build step and exports
the static artifacts plus a flash manifest (`target.json`) into
`hub/firmware_targets/esp32/`. It reads the offsets out of PlatformIO's own
upload plan (`FLASH_EXTRA_IMAGES`, `ESP32_APP_OFFSET`) and reads the partition
layout back out of the built `partitions.bin`. The export uses PlatformIO's
offsets but supplies erased OTA data for the Hub bundle.

The hub ships that bundle and consumes it; it never runs PlatformIO. A
production hub on a Pi flashes released artifacts and generates only the
per-device `nvs.bin`. When it loads a bundle it parses `partition-table.bin`
itself and refuses a manifest whose partitions, or whose artifact offsets and
extents, disagree with that binary (issue #48, R4 F6).

**A raw `pio run -t upload` is a developer convenience, not a supported
installation.** PlatformIO's upload writes its own `boot_app0.bin` at the
otadata offset: the historical `{seq 1, UNDEFINED}` seed (issue #48). A node
installed that way can run with preserved NVS, but its UNDEFINED image
cannot establish a V1 baseline. Use supervised Hub USB for Alpha installs.
For a registered node, check the physical target and all pending operations
before considering a [targeted reinstall](../docs/FIRMWARE_ALPHA_CONTRACT.md#10-reinstall-semantics).
Browser USB and a downloaded package lack that target check.

The hub builds `nvs.bin` itself (Espressif's official NVS partition
generator, a normal Python dependency of the hub image) and writes it at the
`nvs` partition offset the manifest reports. A user never creates a CSV,
never runs `nvs_partition_gen.py` and never edits NVS by hand — they pick a
board, enter network details, and flash.

### Rebuilding the released bundle

Only the release env exports, and only from a clean tree:

```bash
cd firmware
pio run -t clean -e esp32-node-release
pio run -e esp32-node-release   # re-exports hub/firmware_targets/esp32/
```

The exporter refuses a dirty tree. Match the embedded identity and
[manifest](../hub/firmware_targets/esp32/release/firmware.json) to the
build and check the file's SHA-256. A clean source revision alone does
not establish byte identity or authorize distribution.

The export is idempotent: identical artifacts produce no file changes. Commit
`hub/firmware_targets/` whenever the bootloader, the partition table or the
toolchain changes — the hub image is built from those files.

Building `esp32-node` instead is the normal development path and rewrites
nothing here. See
[`../docs/RELEASE_SECURITY_CONTRACT.md`](../docs/RELEASE_SECURITY_CONTRACT.md).

The firmware has exactly one persistent configuration authority: Arduino
`Preferences`, i.e. ESP-IDF NVS. There is intentionally **no** JSON bootstrap
parser and no second config store. The NVS contract the hub must satisfy is
declared in `src/storage/nvs_store.h` (namespace `ng_prov`); the hub's
mirror of it lives in `hub/nodegarden/flash/nvs_image.py` and a test binds
the two so they cannot drift.

Only `ng_prov` is written at flash time. The device-config (`ng_cfg`) and
calibration (`ng_cal`) namespaces stay empty, so a freshly flashed node boots
*unprovisioned*, connects to the broker and goes through normal discovery and
onboarding.

## Build status — Step 10d: BMP280 driver

BMP280 support (temp + pressure, no humidity).

- **`drivers/bmp280_driver.*`** — I2C, 2-output: `air_temp_<idx>`,
  `pressure_<idx>` (units °C, hPa). Factory-calibrated, no raw. Uses board I2C
  pins, addresses 0x76/0x77.
- **Why the bme280 driver failed on a BMP280:** different chip id — BMP280 =
  `0x58`, BME280 = `0x60`. The Adafruit BME280 library checks the id and rejects
  a BMP280, so `begin()` fails → `read_failed` every cycle. Not a wiring issue.
  The BMP280 also has no humidity sensor, so it's genuinely a 2-output device.
- Validator now classifies `bmp280` as I2C (pin:null, no pin check).

### >> New device type — hub obligations

These were the original Step 10d Hub requirements. Today the
[validator](../hub/nodegarden/onboarding/config_validator.py) supports BMP280
over I2C and the [recipe](../hub/nodegarden/recipes/catalog.py) is
`DETECTED_ONLY` with temperature and pressure outputs.

The original checklist follows.

1. Offer `bmp280` in the custom-mode I2C dropdown (alongside bme280/bh1750).
2. Validate it as I2C.
3. Expect exactly **two** measurement ids for it: `air_temp_<idx>`,
   `pressure_<idx>` (no humidity).

Done: 1-5 · 6a/6b/7 · 8a-d · 9 · 10 BH1750 · 10b generic_analog ·
10c generic_digital · 10d BMP280.

BH1750 publishes the canonical unit `lux`. PIR is not a supported device type:
transient motion needs an interrupt/event driver, and the current scheduler has
no end-to-end PIR path. Hub and firmware Config validation therefore reject it.

## Known firmware contract gaps

This README is the firmware implementation-status tracker. The following
behaviour is specified in `docs/ARCHITECTURE_HAPPY_PATH.md` but is not yet
implemented:

- Safe Mode, including the periodic status publish every
  `safe_mode_status_interval` (300 seconds).
- Smart Battery Management and Conservation Mode, including applying the
  conservation factor to device intervals, `camera.snapshot_interval`, and the
  zero-device status interval.
- The architecture describes a configured bare-status interval for nodes with
  no measurement devices, but the canonical config schema has no such field.
  The hub therefore treats a node with neither devices nor camera as having an
  unknown cadence. If introduced later, the config field should be named
  `status_interval`.
- Battery deep-sleep operation and wake scheduling.
- The battery-node RTC publish buffer. The current `PublishBuffer` is a
  volatile RAM ring buffer (`src/runtime/publish_buffer.h`) and does not survive
  reboot or deep sleep.
- Find/indicator and Runtime Intent (`on_demand`/`sleep`).

The [Hub command service](../hub/nodegarden/commands/service.py) lists
`config`, `calibrate`, `calibrate_save` and `calibrate_abort` as user-retryable
types. Acknowledgements identify their command by `command_id`. Two more
types have distinct handling.

- `camera_capture` requests a frame. A capture acknowledgement does not
  establish stored media. The [wired camera](../docs/CAMERA_RUNTIME_CONTRACT.md)
  also supports scheduled capture, HTTP `/capture` and single-viewer `/stream`.
- `ota` uses the [controlled V1 path](../docs/api_endpoints.md#current-ota-behavior).
  The node downloads and applies the image, then validates it after reboot.
  Check the operation result for each device.

The Hub also includes its server-internal `node_generation`. Updated firmware
stores it as part of the accepted Config and echoes it on Config/Calibration
Acks and measurement/calibration payloads. This prevents late work from an
old registration from mutating a later registration with the same hardware
`node_id`. Legacy firmware remains usable only for its once-migrated active
generation; a strict reassociation requires generation-capable firmware.

The current runtime loop is continuous for every configured power policy. Its
measurement and calibration payloads therefore report
`runtime_mode=continuous`. Wired operation reports `sleep_phase=awake`;
battery/backup reports an explicit null phase because no periodic sleep
lifecycle exists. Battery policy is not aliased to `sleep_cycle`
(`src/runtime/payload.cpp`). Runtime payloads also report the firmware build
hash. Safe Mode remains externally/firmware reported only on the hub side
because this firmware has no automatic Safe Mode entry/exit lifecycle.

## Test

Historical Step 10d example for a BMP280 fixture and a newer
`config_version` on an isolated test broker.
```json
"devices": { "air_1": {"pin":null,"type":"bmp280","rom":null} },
"intervals": { "air_1": 30 }
```
Example observations on `nodegarden/90723c/#` follow.

- `air_temp_1` → `{"value":22.4,"unit":"°C",...}`
- `pressure_1` → `{"value":1013.2,"unit":"hPa",...}`
- (no `humidity_1` — BMP280 has no humidity)

Boot log: `bmp280[idx=1]: found`. Without the sensor: both channels
`read_failed`.

## Layout (new/changed in Step 10d marked *)

```
platformio.ini               + Adafruit BMP280 Library
src/drivers/
  bmp280_driver.{h,cpp}      * I2C temp+pressure (no humidity)
src/runtime/scheduler.cpp    * bmp280 in I2C factory
src/config/config_validate.cpp * bmp280 classified as I2C
```
