# CONTRACT FREEZE — Custom Device Types

**Status:** FROZEN (Step 2)
**Source of truth:** `nodegarden/onboarding/config_validator.py` (hub) +
firmware driver layer. This document mirrors the validated hub code
exactly. If the code and this doc ever disagree, the code wins and this
doc is the bug — update it atomically with any contract change.

The hub is the **authoritative** validator. The node validates
defensively and rejects bad configs, but the hub must never build a
config the node would reject. Every rule here is enforced by the hub's
`validate()` before a config is pushed.

---

## 1. Device Type Taxonomy

| Class | Types | Pin requirement | Multi-output |
|-------|-------|-----------------|--------------|
| **analog** | `analog_ph`, `analog_ec`, `analog_soil`, `generic_analog` | ADC1 pin | No (single) |
| **digital** | `ds18b20`, `float_switch`, `generic_digital` | digital-capable pin | No (single) |
| **i2c** | `bme280`, `bmp280`, `bh1750` | fixed SDA/SCL (board profile) | bme280, bmp280 = yes |

Any type not in these three sets is an `unknown_type` hard-reject.
This explicitly includes the old/typo name `analog_generic` — the
correct name is `generic_analog`.

**Not part of this contract (not valid types):**
- `pir` — transient motion requires an interrupt/event driver. The current
  scheduler has no such end-to-end path, so Hub and firmware reject it rather
  than accepting a device that cannot publish reliable measurements.
- `ultrasonic` — HC-SR04 is trigger/echo timing, not an ADC read. Needs
  a dedicated driver, not `generic_analog`. Removed in Step 2.
- `generic_i2c` — no read/register-conversion spec defined. Removed in
  Step 2. If added later, must come in through this frozen contract.

---

## 2. Params Rules

Devices carry an optional `params` object inside the device entry:
`{"pin": <gpio>, "type": "<type>", "params": { ... }}`.

### 2.1 Analog config-parametrised (REQUIRED params)

Applies to: `generic_analog`, `analog_soil`.

Required keys: `v_min`, `v_max`, `out_min`, `out_max`, `unit`.

> **`v_min`/`v_max` are raw ADC anchors (0–4095), NOT physical volts.**
> The name is historical. The node maps a raw ADC reading through
> `v_min`/`v_max` → `out_min`/`out_max` internally; the hub never converts
> ADC counts to voltage. This keeps the feature board-independent (no
> Vref/attenuation knowledge crosses the hub/firmware boundary). A future
> rename to `raw_min`/`raw_max` is possible but deferred while firmware and
> hub already use `v_min`/`v_max`.
>
> **Firmware obligation:** the analog driver MUST treat `v_min`/`v_max` as
> raw ADC counts and apply the output mapping directly on the raw reading.
> It MUST NOT convert the raw value to volts first. (Hardware-validated
> 2026-07-05: the raw→volt factor `k = Vref/4095` cancels out of the
> linear mapping `(raw − v_min)/(v_max − v_min)·span`, so raw and volt
> anchors yield identical output — but only if both sides use the same
> unit. Raw is chosen because it needs no shared Vref constant and stays
> board-independent.)

| Rule | Violation code |
|------|----------------|
| params object present and non-empty | `missing_params` |
| all five keys present | `missing_params` |
| `v_min`, `v_max` numeric | `invalid_params` |
| `v_min < v_max` (strict) | `invalid_params` |
| `out_min`, `out_max` numeric | `invalid_params` |
| `out_min != out_max` | `invalid_params` |
| `unit` non-empty string | `invalid_params` |

**Inverted scales are allowed on purpose.** `out_min > out_max` is
valid — capacitive soil sensors often read a high raw value when dry and
low when wet, so the output range legitimately runs "backwards". Only
`out_min == out_max` (a flat, meaningless mapping) is rejected.

Example (valid, inverted — typical capacitive soil sensor):
```json
"soil_1": {
  "pin": 32, "type": "analog_soil",
  "params": { "v_min": 200, "v_max": 2300,
              "out_min": 100, "out_max": 0, "unit": "%" }
}
```
Hardware-validated (2026-07-05, DevKit node, GPIO32): wet reads raw ≈ 200,
dry reads raw ≈ 2300. `out_min`/`out_max` are inverted (100→0) because the
sensor reads a higher raw value when dry. A live raw of 1720 then maps to
`(2300 − 1720)/(2300 − 200)·100 ≈ 27.6 %`. These raw anchors can be set by
hand or derived automatically by the analog-scaling feature (§9).

### 2.2 Digital (OPTIONAL params)

Applies to: `generic_digital`, `float_switch`.

Optional keys: `pull` ∈ {`up`, `down`, `none`}, `inverted` (bool).

| Rule | Violation code |
|------|----------------|
| params, if present, is an object | `invalid_params` |
| `pull`, if present, ∈ {up, down, none} | `invalid_params` |
| `inverted`, if present, is a boolean | `invalid_params` |

Omitting params entirely is valid (driver uses its defaults).

---

## 3. Multi-Output Map & measurement_id Derivation

The index is the **trailing integer of the `device_id`**, extracted
prefix-agnostically (regex `(\d+)$`). The device_id prefix is
irrelevant — only the trailing integer drives channel naming.

| Type | Channels (measurement_id = `<channel>_<idx>`) |
|------|-----------------------------------------------|
| `bme280` | `air_temp_<idx>`, `humidity_<idx>`, `pressure_<idx>` |
| `bmp280` | `air_temp_<idx>`, `pressure_<idx>` — **no humidity** (BMP280 has no humidity sensor; chip ID 0x58 vs BME280's 0x60) |
| all others | single output: `measurement_id == device_id` |

Examples:
- `air_1` + `bmp280` → `air_temp_1`, `pressure_1`
- `air_1` + `bme280` → `air_temp_1`, `humidity_1`, `pressure_1`
- `bmp280_2` + `bmp280` → `air_temp_2`, `pressure_2`
- `ph_1` + `analog_ph` → `ph_1`

**Multi-output without a trailing integer** (e.g. `air` + `bmp280`) →
`multi_output_needs_index`.

**measurement_id collision** across the expanded output set →
`measurement_id_collision`. Example: a `bme280` at index 1 and a
`bmp280` at index 1 both claim `air_temp_1` and `pressure_1` → rejected.

---

## 4. Pin Compatibility

Derived from `board_profiles.pin_map_json`. Each pin entry:
`{"gpio": <n>, "adc": null|"adc1"|"adc2", "types": [...]}`.

| Device class | Requirement | Violation code |
|--------------|-------------|----------------|
| analog | pin `adc == "adc1"` | `adc2_not_allowed` (adc2), `not_analog_capable` (adc null) |
| digital | `"digital"` in pin `types` | `not_digital_capable` |
| any (non-i2c) | pin exists in pin_map | `invalid_pin` |
| any (non-i2c) | pin required if not i2c | `required` |
| any (non-i2c) | pin not used twice | `duplicate` |
| i2c | no user pin (fixed SDA/SCL) | — (pin ignored) |

**ADC2 is never analog-usable** while WiFi is active (shared radio
hardware → corrupted reads). Wired and backup nodes hold WiFi
permanently, so ADC2 analog is categorically excluded.

**Input-only pins** (GPIO 34–39: `types: ["analog_input_only"]`) are
analog-capable on ADC1 but cannot be digital → analog OK,
`not_digital_capable` if a digital device is assigned.

### 4.1 pin_map fallback — TECH DEBT (Alpha only)

When no board profile / no `pin_map_json` is present, the validator
falls back to a hardcoded ADC1 set (`{32,33,34,35,36,39}`) and cannot
check digital capability. This is acceptable for Alpha because every
seeded board profile ships a valid pin_map.

**Mid-term hardening (not yet implemented):** if a board profile *exists*
but its `pin_map_json` is missing or unparseable, the hub should **hard
fail** rather than validate laxly. The fallback is meant only for genuine
legacy / no-board-profile cases, never for a broken profile.

---

## 5. Error Codes (complete set)

| Code | Meaning |
|------|---------|
| `unknown_type` | device type not in the frozen taxonomy |
| `missing_params` | required analog params absent/incomplete |
| `invalid_params` | params present but a value/range/type is invalid |
| `multi_output_needs_index` | multi-output device_id has no trailing integer |
| `measurement_id_collision` | two devices produce the same measurement_id |
| `not_analog_capable` | analog device on a non-analog pin |
| `adc2_not_allowed` | analog device on an ADC2 pin |
| `not_digital_capable` | digital device on a non-digital pin |
| `invalid_pin` | pin not present on the board |
| `required` | pin required for a non-i2c device |
| `duplicate` | pin already used by another device |

(Power-policy and interval codes — `too_low`, `empty`, `not_available`,
`psram_required`, etc. — are documented in Obligation 4.9, unchanged.)

---

## 6. Unit Strings

Telemetry storage is **unit-agnostic**: it stores whatever `unit` string the
node sends, verbatim, as an InfluxDB tag. Public Applied Inventory metadata is
instead derived from the Hub's canonical `DEVICE_OUTPUTS` taxonomy next to
`derive_measurement_ids()`; it does not trust the latest Influx tag.

Known node-emitted units:

| Source | unit |
|--------|------|
| BH1750 (light) | `lux` |
| digital (float_switch, generic_digital) | `state` (value 0/1) |
| BME280/BMP280 air_temp | `°C` |
| BME280 humidity | `%RH` |
| BME280/BMP280 pressure | `hPa` |
| pH | `pH` |
| EC | `µS/cm` |
| generic_analog / analog_soil | operator-defined via params.unit |

Firmware-emitted and Hub-metadata units must stay aligned. Regression tests
cover the fixed taxonomy; dynamic analog units come from Applied params.

---

## 7. Error Payloads (ingestion)

On sensor loss/glitch the node sends `{"error": "<reason>"}` on the
measurement topic — **no value, no unit** — instead of a fabricated
reading. The hub:

- classifies it as `PayloadType.ERROR`,
- writes a `node_events` row (category `sensor`, severity `warning`,
  `event_code` = the error reason),
- emits a `sensor_error` WebSocket event,
- does **NOT** write an InfluxDB data point.

The measurement series shows a genuine gap, not a spike. Verified by test
(`tests/test_config_e2e.py`).

---

## 8. I2C Driver Robustness Note

I2C drivers (bme280, bmp280, bh1750) follow a defensive read pipeline on
the node. The hub does not implement this — it is a firmware contract
recorded here so hub-side expectations (gaps, error payloads) stay
aligned with node behaviour:

1. **present-check** — verify the device ACKs at its address before
   reading (BME280 0x60 / BMP280 0x58 chip-ID discrimination happens
   here).
2. **finite** — reject NaN/inf conversions.
3. **range** — sanity-bound each channel (e.g. plausible air temp /
   pressure / lux windows).
4. **jump-guard** — reject implausible instantaneous jumps vs the last
   good reading.
5. **self-reinit** — on repeated failure, re-initialise the bus/device
   and retry before giving up.

When the pipeline fails, the node emits an `{"error": ...}` payload
(§7) rather than a fabricated value.

---

## Changelog

- **Step 2 (this freeze):** taxonomy corrected (`analog_generic` →
  `generic_analog`, `analog_soil` added, `generic_digital` added,
  `bmp280` added). `ultrasonic` + `generic_i2c` removed. Params rules,
  multi-output map, error codes, unit strings, error-payload semantics,
  I2C robustness note, and pin_map fallback tech-debt all frozen.

---

## 9. Analog Scaling (hub-side param calibration)

A pure hub feature for deriving the raw ADC anchors of a
config-parametrised analog device (`analog_soil`, `generic_analog`)
from two live readings. No node code, no new sensor_class, no
`calibration_records` row — the pH/EC calibration path is untouched.

**Mechanics:**
1. The node already sends `raw` (ADC 0–4095) in every analog payload.
2. The operator captures two anchors — conventionally `dry` and `wet`.
   Each capture grabs the *latest* raw reading, validated for freshness
   (see below).
3. On apply, the hub sets `v_min = min(raw_dry, raw_wet)`,
   `v_max = max(raw_dry, raw_wet)` and **pairs the output values by raw
   ordering**: each anchor carries its own target output (`out_dry`,
   `out_wet`); the target of the lower-raw anchor becomes `out_min`, the
   target of the higher-raw anchor becomes `out_max`. This preserves the
   config contract's `v_min ↔ out_min`, `v_max ↔ out_max` pairing. When
   the dry raw is higher than the wet raw (typical capacitive soil), the
   resulting `out_min`/`out_max` are inverted — which is valid (§2.1).

   Worked example (capacitive soil, dry=0 %, wet=100 %):
   ```
   captured: dry_raw=3200, wet_raw=1200
   sorted:   v_min=1200 (the wet anchor), v_max=3200 (the dry anchor)
   paired:   out_min=100 (wet's target), out_max=0 (dry's target)
   result:   { v_min:1200, v_max:3200, out_min:100, out_max:0, unit:"%" }
   ```
   Resistive soil (dry reads low) inverts the ordering and yields
   `out_min=0, out_max=100` — both are correct because output follows raw.
4. The new params are merged into the device's current config and pushed
   through the **normal config POST path** — same validation, same
   revision, same command pipeline. Nothing about this bypasses `validate()`.

**Freshness guard:** a capture reads the latest raw via InfluxDB `LAST`.
If the newest reading is older than `max_age_seconds` (default 60), the
capture is rejected with `stale_reading` and the actual age is returned.
This prevents calibrating against a stale value — critical for battery
nodes on long intervals, where the operator should trigger an on-demand
read first.

**Apply request fields:** `out_dry`, `out_wet`, `unit` — the target
output values at the dry and wet anchors. These are deliberately NOT named
`out_min`/`out_max`, because those names belong to the raw-sorted result
params; conflating them is the trap this design avoids.

**Presets:**
- `analog_soil`: default `out_dry=0` (dry = 0 %), `out_wet=100`
  (wet = 100 %), `unit="%"`.
- `generic_analog`: no preset — `out_dry`, `out_wet`, `unit` must be
  supplied on apply.

**Preconditions & rejections:**
- **Config must be `in_sync`.** apply reads raw from the *running* node
  (its applied config). If `desired != applied`
  (`pending_delivery`/`pending_ack`/`rejected`/`unknown`), patching would
  compute anchors against a config base the node isn't running →
  `409 config_not_in_sync`. apply itself pushes a new config, so the node
  leaves `in_sync` until it acks — a second calibration must wait for that ack.
- `raw_dry == raw_wet` → `422 raw_equality` (no scale derivable).
- Missing anchor → `409 incomplete`.
- Device not a config-parametrised analog type → `422 unsupported_type`.
- Device not in the node's current config → `409 device_not_configured`.
- generic_analog without `out_dry`/`out_wet`/`unit` → `422 params_required`.

Session state is in-memory (per node_id + device_id). A hub restart
loses uncaptured anchors only; nothing irreversible happens before
apply, and apply's result is a normal config revision.


**Tech-debt (Alpha shortcut):** the capture points are named `dry`/`wet`,
which is soil-specific vocabulary living on a generic scaling route. For
Alpha this is a deliberate soil preset on a generic substrate. The cleaner
long-term model is a generic two-anchor scheme where each capture carries
its own `target_value` (e.g. `capture(target_value=0)` /
`capture(target_value=100)`), dropping the `dry`/`wet` labels entirely and
removing all soil-specific vocabulary from the core. Deferred — revisit
when a second config-parametrised use case (e.g. a TDS/ppm reference
calibration) actually needs it.

---

## 10. Migration — existing volt-based configs (2026-07-05)

Before hardware validation, some firmware builds treated `v_min`/`v_max`
as **volts** and applied a raw→volt conversion in the analog driver. That
conversion has been removed: firmware now reads raw ADC counts directly
(§2.1 firmware obligation).

**Action required for any node configured under the old volt assumption:**
its stored params hold volt values (e.g. `v_min: 0.161, v_max: 1.854`) that
the new firmware would misread as raw counts ≈ 0. Re-push a raw config:

- **Automatic:** run the analog-scaling capture/apply flow (§9) — it reads
  live `raw` and writes correct raw anchors. Cleanest path.
- **Manual:** multiply the old volt anchors by `4095/Vref` (≈ `4095/3.3`)
  to recover the raw counts, or just re-measure wet/dry raw.

The hub cannot auto-migrate: it can't tell whether a stored `0.161` was an
intended raw count or a stale volt value. Recalibration is a node-level
action.

## Changelog (addendum)

- **2026-07-05 (hardware validation):** Confirmed `v_min`/`v_max` are raw
  ADC anchors on real hardware (DevKit, GPIO32 soil sensor). Firmware
  raw→volt conversion removed (Path B). Hub unchanged — analog-scaling
  already emits raw. Docs strengthened: explicit firmware obligation, the
  k-cancellation rationale, real-hardware example (raw 200/2300 → %),
  and this migration note. No hub code change.
