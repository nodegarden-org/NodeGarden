# SensorRecipe — Hardware Compatibility Contract

> Status: **Implemented** — canonical catalog, read-only API, interpretation seam
>
> Canonical data: `hub/nodegarden/recipes/catalog.py`
> Semantics: `hub/nodegarden/recipes/model.py`
> Tests: `hub/tests/test_sensor_recipes.py`
>
> The recipe tables at the end of this document are **generated**. Run
> `python scripts/render_sensor_recipe_tables.py` after changing the catalog;
> `hub/tests/test_sensor_recipe_docs_generated.py` fails if they drift.

---

## 1. Where this sits

```text
Measurement                 "I want to know the pH of my reservoir"
    ↓
SensorRecipe                "that needs a BNC electrode + analog interface board"
    ↓
BoardProfile                "this board has these ADC1 pins and these rails"
    ↓
WiringPlanner               match the two
    ↓
WiringPlan
   /        \
config      guide  [future]
```

The planner is built — see **docs/WIRING_PLANNER.md**. The guide it feeds is
not.

Each layer answers exactly one question and is forbidden the next one's:

| Layer | Answers | Must never contain |
|---|---|---|
| Measurement | What does the user want to know? | hardware, drivers, units of implementation |
| **SensorRecipe** | **What hardware class can answer that, and on what terms?** | **GPIO numbers, board identity** |
| BoardProfile | What does this board physically expose? | sensor identity, "what a pH module needs" |
| WiringPlanner | Which pin, on this board, for this recipe? | what the user wants; which hardware they own |

A recipe that named a GPIO would be board truth wearing a sensor's name — the
exact layering the BoardProfile pass removed, and the reason the repository
once held four disagreeing pin maps.

---

## 2. A recipe is a compatibility class, not a SKU

`ph_gravity_v2_compatible` is **not** "the DFRobot Gravity pH V2". It is the
class of hardware NodeGarden can drive on that wiring and that calibration
contract. The original board, a known clone, and the unbranded board that
arrived in a bag with no documentation are all the same recipe — because the
node cannot tell them apart, and does not need to.

The alternative, one recipe per seller, is both unbuildable (there is no
bottom to that list) and dishonest (it implies NodeGarden verified a specific
listing it never saw).

**Manufacturer products appear as `reference_hardware`:** evidence and
examples beneath the class, never its identity. A test enforces that no
`recipe_id` is named after a manufacturer, and that reference entries carry no
purchase links or prices — both rot, and both turn a compatibility class into
a shopping recommendation.

### Clone and no-name compatibility

The standard hobby user owns original hardware, a clone, or something entirely
unbranded. The compatibility contract is therefore built from what a user can
actually check:

- physical form and connector type
- the labels printed on the terminals (and their common alternates — the same
  pad is `VCC` on one board and `VIN` on the next)
- supply requirement
- interface type
- interpretation expectation

Every recipe carries both `reference_hardware` (what NodeGarden qualified
against) and `identification` (structured hints a beginner can match by eye).
That split lets the product say *"this looks compatible with the standard
recipe"* without ever claiming *"this is definitely that exact product"* —
**visual similarity is not electrical proof.**

---

## 3. Three facts that are not the same fact

Conflating these is how "a driver exists" becomes "we recommend this hardware".

### Support level — does NodeGarden recommend and plan this?

| Level | Meaning |
|---|---|
| `standard` | Recommended. Standard Mode may plan it automatically; the future WiringGuide can represent it. |
| `detected_only` | The runtime supports it and NodeGarden honours it when discovery finds it — but Standard Mode never proposes it. |
| `pro` | The runtime may carry it; there is no guided Standard recipe. |
| `unsupported` | No honest runtime path exists today. |

### Qualification — how well is the hardware actually established?

`qualified` · `pending_reference_qualification` · `not_applicable`

A `standard` recipe must be `qualified` (tested). The industrial EC slot is
the counter-example: architecturally real, `pro`, explicitly unqualified.

### Detection — can NodeGarden positively recognise it?

`identified` · `bus_presence` · `undetectable`, plus a separate and harsher
field, `detection_reported`: whether NodeGarden's **current** discovery
actually surfaces it.

The two are deliberately not merged. BH1750 ACKs on the I2C scan and is then
dropped, because the firmware only chip-IDs the Bosch addresses; DS18B20's
OneWire array is hardcoded empty. Modelling the *possibility* as if it were the
*practice* is how a UI ends up waiting forever for a detection that never
arrives.

A device can be perfectly detectable and not Standard (BMP280), and perfectly
Standard while physically undetectable (every analog probe).

---

## 4. Usage constraints vs compatibility constraints

Also deliberately separate, and deliberately **not** `warnings: string[]`.

| | Scope | Example |
|---|---|---|
| **Usage constraint** | a property of ONE recipe | `electronics_must_remain_dry` |
| **Compatibility constraint** | a relationship BETWEEN recipes | pH ✕ conductivity excitation |

Flattening both into prose makes the second unenforceable: a planner can act on
a structured constraint and cannot act on a sentence.

### The one real Alpha compatibility constraint

```text
ph_gravity_v2_compatible
  compatibility_constraints:
    - with_category:   conductivity_excitation
      standard_policy: blocked
      reason_code:     shared_water_interference
```

An EC probe works by pushing an AC excitation current through the solution; a
pH electrode is a high-impedance voltage source in that same solution. On a
shared ground with both probes in one reservoir, the excitation couples into
the pH signal and the pH reading moves with the EC drive rather than with the
water. Isolation hardware solves it; NodeGarden has none.

The constraint matches against **categories**, not recipe ids, so every
conductivity recipe carries `compatibility_tags: [conductivity_excitation]`
and a future EC recipe inherits the conflict by carrying the tag — it never
has to be listed by name. `standard_conflict()` resolves in **both
directions**: only pH declares the rule, and asking an EC recipe must still
find it, or the answer would depend on the order a planner happened to iterate
in.

This is intentionally the smallest model that expresses the one constraint
Alpha has. It is not a rules engine and should not become one until a second
real constraint exists.

---

## 5. Match provenance

Two questions that look alike and are not:

- **Recipe qualification** — how well has NodeGarden established this hardware
  *class*? (catalog fact)
- **Installation provenance** — why do we believe the thing plugged into *this
  node* belongs to that class? (per-install fact)

```json
{
  "recipe_id": "ph_gravity_v2_compatible",
  "recipe_version": 1,
  "match_method": "visual_match",
  "match_evidence": {
    "kind": "visual",
    "visual_profile": "small_bnc_analog_ph_board",
    "terminal_pattern": "- + A"
  }
}
```

| Method | Evidence kinds | Meaning |
|---|---|---|
| `auto_detected` | `i2c_chip_id`, `bus_address` | a machine established it |
| `exact_reference` | `reference` | the user owns the named reference product |
| `visual_match` | `visual` | the user matched an identification hint |
| `custom` | `user_declared` | Pro path; the user asserted the mapping |

A perfectly qualified recipe can be attached on the flimsiest evidence — most
hobby hardware is unbranded and there is nothing better to go on. That is a
supported outcome. What is not acceptable is **losing the distinction**: a
visual match recorded as if the hardware had been identified turns a guess into
a fact the next reader takes as verified.

**There is no confidence score.** Nothing measures it, nothing validates it,
and a percentage would license the UI to say "87% sure" about a judgement that
is really "the user looked at a picture and said yes". The *method* is the
provenance. `validate_provenance()` rejects `confidence`, `answers`,
`transcript`, `screenshot`, `seller`, `listing_url` and `price` outright.

**None of this reaches the ESP32.** The node needs a device type and a pin; how
a human decided which recipe that came from is Hub-side bookkeeping.

**"Mine looks different" is a normal outcome, not an error.** Every recipe
accepts `custom`, so no user is ever forced to falsely confirm a visual match.

---

## 6. Recipe versioning

Identity is `recipe_id` + `recipe_version`.

**Bump the version when** a change alters what the user must physically do or
what a stored match means:

- physical wiring changed
- a required external part was added, removed, or re-specified
- the interpretation contract changed (calibration ⇄ scaling, canonical unit)
- compatibility meaning changed (a new blocking constraint, a changed tag)

**Do not bump for** copy fixes, typos, added identification hints, added
reference hardware, or added non-blocking usage notes.

The rule matters because a persisted WiringPlan carries
`recipe_id` + `recipe_version` as provenance. A version bump is a claim that
the recorded plan may no longer describe what is physically installed;
spending it on a typo makes that signal worthless. The planner refuses a
request naming a version the catalog no longer carries rather than silently
upgrading it, which is what gives the signal teeth.

---

## 7. Interpretation — one authority, two modules

Two modules share this subject and they are **not** duplicates:

| Module | Owns |
|---|---|
| `analog/interpretation.py` | **Runtime state.** READY / CALIBRATION_REQUIRED / SCALING_REQUIRED. Alerts and health read this. |
| `recipes/interpretation.py` | **Product contract.** What the shared wizard says, in what units, with which reference values. The UI reads this. |

Neither restates the other; a test binds them (`expected_kind`): a calibration
profile's device type must be in `CALIBRATED_TYPES`, a scaling profile's in
`SCALED_TYPES`.

**Profiles are keyed by `device_type`, not by recipe**, and this is
load-bearing. Three recipes resolve to `analog_ec`; a node's config records
only the device type, so per-recipe calibration copy would be unresolvable at
read time. The recipe *references* the shared profile and may not contradict it
— tested. When match provenance is persisted, `recipe_id` becomes recoverable
per device and this could legitimately become per-recipe.

The payload shape mirrors the frontend's `SensorInterpretationProfile` field
for field, so `profileFromRecipe()` is a rename, not a translation.

### EC unit semantics (unchanged)

Canonical storage, API, firmware and alert thresholds: **µS/cm**. Display for
reference values people read off a bottle or a handheld meter: **mS/cm**.
Presets are canonical (`1413`, `2760`). There is deliberately no "did that
number come from a solution or a meter?" step — NodeGarden does not need to
know, and asking adds a decision that changes nothing downstream.

---

## 8. Budget EC: what NodeGarden does *not* do

| Vendor chain | NodeGarden |
|---|---|
| raw → voltage → TDS ppm → ÷ conversion factor → "EC" | raw ADC → two-point linear calibration → EC |

The vendor chain multiplies an unqualified constant (the 0.5 / 0.64 / 0.7 ppm
factor — a different number per vendor and per solution) by an uncalibrated
curve. Calibrating the raw signal directly against a known EC skips both. The
output is EC **because it was calibrated against EC**, not because a ppm number
was divided by something.

`ec_budget_tds_analog_compatible` is therefore `analog_ec` — no new device
type, no new driver, no conversion factor anywhere in the chain (tested).

**No measurement range is frozen.** No concrete budget board has been qualified
in-repo, so `measurement_range` is `null` and `range_qualification` is
`pending_reference_qualification`. A banded span of "good" and "warning" values
would be invented numbers presented as hardware truth, and they would look
entirely credible on screen.

---

## 9. Supply policy

Every Standard recipe qualified so far runs at **3V3**. That is a fact about
*these recipes*, not a law of NodeGarden — a future qualified recipe may
legitimately need 5V, and there is deliberately **no validator forbidding it**
(tested). The float switch names no rail at all, because a passive dry contact
is not powered.

---

## 10. API

Read-only, static catalog data. Recipes ship with the hub and change only
through a hub update, so there is no seeding step and no table to drift away
from the catalog — a second copy of hardware truth in a database is exactly the
failure this catalog ends.

```
GET /api/sensor-recipes
  Purpose:   The whole catalog (10 records)
  Source:    hub/nodegarden/recipes/catalog.py
  Response:  { "items": [ <recipe>, ... ] }

GET /api/sensor-recipes/{recipe_id}
  Purpose:   One recipe
  Response:  <recipe>   ·   404 on unknown id

GET /api/sensor-recipes/{recipe_id}/conflicts
  Purpose:   Which recipes Standard Mode refuses to plan alongside this one
  Response:  { "recipe_id": "...", "items": [
               { "with_recipe": "...", "declared_by": "...",
                 "with_category": "...", "standard_policy": "blocked",
                 "reason_code": "...", "note": "..." } ] }

GET /api/measurements
  Purpose:   The measurement vocabulary, each with the recipes that deliver it
  Response:  { "items": [ { "measurement": "ec", "label": "EC",
                            "tier": "primary", "semantic_type": "conductivity",
                            "canonical_unit": "µS/cm", "note": null,
                            "recipes": [ { "recipe_id": "...",
                                           "support_level": "standard",
                                           "device_type": "analog_ec",
                                           "output": null,
                                           "also_provides": [] } ] } ] }
```

The recipe payload **is** the catalog record, unreshaped (tested), so a
frontend type written against this response cannot describe a field the catalog
does not have.

`/api/measurements` is a separate resource rather than a field on the recipe
list because the question is asked in the other direction. A frontend that
inverted the recipe list itself would be rebuilding a mapping the catalog
already owns.

---

## 11. Registry consolidation

| Map | Layer | Status |
|---|---|---|
| `DEVICE_OUTPUTS` | Hub | **Runtime-only.** Canonical output/unit taxonomy. Recipes *bind to* it (`provides[].output`), never restate it. |
| `KNOWN_TYPES` / `ANALOG_TYPES` / `DIGITAL_TYPES` / `I2C_TYPES` | Hub | **Runtime-only.** Config validation vocabulary. Recipes are tested against it. |
| `CALIBRATABLE` | Hub | **Legacy/deferred.** Duplicates `CALIBRATED_TYPES`; both are `{analog_ph, analog_ec}`. Removable independently of recipes. |
| `CALIBRATED_TYPES` / `SCALED_TYPES` | Hub | **Runtime-only.** Interpretation state. Bound to recipe interpretation kinds by test. |
| `ANALOG_SCALABLE`, `PARAMS_OPTIONAL_DIGITAL` | Hub | **Runtime-only.** Config-shape rules, not product truth. |
| `standard_pinout` | — | **Removed.** The pre-recipe device→pin table, its module and its column are gone (migration 014), together with the checklist that rendered them. The WiringPlanner is the only automatic device→pin authority. See `hub/tests/test_standard_pinout_retirement.py`. |
| `sensorProfiles.ts` | Frontend | **Derived from recipe.** Now built by `profileFromRecipe()`; the built-in payload is a typed mirror of the API record, bound by test. |
| `DEVICE_LABELS`, `DEVICE_DESCRIPTIONS`, `TYPE_BASENAME` | — | **Removed** with `PinConfigStep`. Measurement-first onboarding reads the recipe catalog; a test asserts no frontend source reintroduces them. |
| `UNSUPPORTED_TYPES`, `DRIVER_BACKED_I2C` | — | **Removed** with the same file. |
| Firmware driver dispatch | Firmware | **Runtime-only, legitimately separate.** Firmware keeps its own type registry; the hub never drives its dispatch. Recipes are tested against it in the *other* direction — a Standard recipe may not name a type the firmware cannot run. |

---

## 12. What this pass deliberately did not build

- **No WiringGuide, no Measurement step, no Hardware picker.**
- **No EC temperature compensation**, no pH/EC isolation hardware.
- **No new discovery.** DS18B20 and BH1750 detection remain unimplemented; the
  catalog models that truth rather than hiding it.

### Built since, by the WiringPlanner pass

The planner and the persistence seam this section recommended both exist now —
see **docs/WIRING_PLANNER.md**. The seam was taken as described: a sibling
`wiring_plan_json` column on `node_config_revisions` (migration 013), never
inside the config body, because the node must never be sent
`match_method: "visual_match"`. One plan per revision, no new lifecycle, no
second write path.

Two corrections that pass made to the contract defined here:

- **`custom` is not a Standard match.** It is the absence of a match, not a
  weak one, and a Standard plan may not apply a recipe's wiring to hardware
  nothing tied to it. The path stays; where it leads changed.
- **Resource requirements and config defaults are separate fields.** The float
  switch previously carried `{"pull": "up", "inverted": False}` as a resource
  requirement. `inverted` is a driver setting and was able to influence pin
  selection; the board question — "does this pad have an internal pull-up?" —
  is now stated as one.

---

<!-- BEGIN GENERATED sensor-recipes (scripts/render_sensor_recipe_tables.py) -->

<!-- Generated from hub/nodegarden/recipes/catalog.py. Do not edit by
     hand: hub/tests/test_sensor_recipe_docs_generated.py fails when
     this drifts. -->

A recipe is a hardware COMPATIBILITY CLASS, not a manufacturer SKU.
Reference hardware below is the evidence NodeGarden qualified against;
clones and unbranded boards matching the same terminals, connector and
supply belong to the same recipe.

### Measurement → recipe

| Measurement | Tier | Recipes (support level) |
|---|---|---|
| Air temperature (`air_temperature`) | primary | `air_bme280_compatible` — standard<br>`air_bmp280_detected` — detected_only |
| Humidity (`humidity`) | primary | `air_bme280_compatible` — standard |
| Water temperature (`water_temperature`) | primary | `water_temp_ds18b20_3wire` — standard |
| pH (`ph`) | primary | `ph_gravity_v2_compatible` — standard |
| EC (`ec`) | primary | `ec_budget_tds_analog_compatible` — standard<br>`ec_bnc_k1_analog_compatible` — standard<br>`ec_industrial_continuous_unqualified` — pro |
| Light (`light`) | primary | `light_bh1750_compatible` — standard |
| Air pressure (`air_pressure`) | show_more | `air_bme280_compatible` — standard<br>`air_bmp280_detected` — detected_only |
| Low-water switch (`water_level_switch`) | show_more | `level_float_switch_2wire` — standard |
| Soil moisture (`soil_moisture`) | show_more | `soil_capacitive_v12_compatible` — standard |

### Recipes

**BME280 climate sensor** — `air_bme280_compatible` v1

- Compatibility class: BME280 I2C breakout
- Support level: `standard` · qualification: `qualified`
- Runtime device type: `bme280`
- Provides: air_temperature (`air_temp`), humidity (`humidity`), air_pressure (`pressure`)
- Interface: `i2c` · supply: 3v3
- Terminals: VCC / VIN / 3V3, GND, SCL / SCK, SDA / SDI, (SDO), (CSB)
- Interpretation: `ready`
- Detection: `identified` · reported by discovery today: yes
- I2C addresses: `0x76`, `0x77`
- Reference hardware (evidence, not identity):
  - Bosch Sensortec BME280 — `verified_reference`
- Usage constraints:
  - `condensing_humidity_not_supported` — Keep the module out of spray and standing condensation; the humidity element does not recover well from being wetted.
- Match methods: `auto_detected`, `exact_reference`, `visual_match`, `custom`

---

**BMP280 pressure/temperature sensor** — `air_bmp280_detected` v1

- Compatibility class: BMP280 I2C breakout
- Support level: `detected_only` · qualification: `qualified`
- Runtime device type: `bmp280`
- Provides: air_temperature (`air_temp`), air_pressure (`pressure`)
- Interface: `i2c` · supply: 3v3
- Terminals: VCC / VIN / 3V3, GND, SCL / SCK, SDA / SDI
- Interpretation: `ready`
- Detection: `identified` · reported by discovery today: yes
- I2C addresses: `0x76`, `0x77`
- Reference hardware (evidence, not identity):
  - Bosch Sensortec BMP280 — `verified_reference`
- Usage constraints:
  - `no_humidity_output` — This sensor has no humidity element. If humidity is wanted, the hardware has to be a BME280 — no configuration adds it.
- Match methods: `auto_detected`, `exact_reference`, `custom`
- Note: Shares 0x76/0x77 with the BME280, so the two cannot sit on one bus at the same address.

---

**DS18B20 waterproof temperature probe** — `water_temp_ds18b20_3wire` v1

- Compatibility class: Waterproof DS18B20 probe, three-wire
- Support level: `standard` · qualification: `qualified`
- Runtime device type: `ds18b20`
- Provides: water_temperature
- Interface: `onewire` · supply: 3v3
- Terminals: VDD / RED / VCC, GND / BLACK / BLUE, DQ / DATA / YELLOW / WHITE
- Interpretation: `ready`
- Detection: `bus_presence` · reported by discovery today: no
- Required external parts:
  - **4.7 kΩ resistor** — Between the probe's data wire (DQ) and the 3V3 rail. Without it the bus never reaches a valid idle level and every read fails.
- Reference hardware (evidence, not identity):
  - Maxim/Analog Devices DS18B20 — `verified_reference`
- Usage constraints:
  - `three_wire_only` — Three-wire only. Parasite power (two-wire) is not supported.
  - `one_probe_per_pin` — One probe per pin. NodeGarden does not address multiple probes on a shared bus yet, and a second probe would read as the first.
  - `cable_entry_must_stay_dry` — The stainless tube is sealed; the cable entry into the reservoir lid is not. Route the cable so water cannot track down it.
- Match methods: `exact_reference`, `visual_match`, `custom`

---

**Analog pH probe and interface board** — `ph_gravity_v2_compatible` v1

- Compatibility class: BNC pH electrode with analog interface board
- Support level: `standard` · qualification: `qualified`
- Runtime device type: `analog_ph`
- Provides: ph
- Interface: `analog` · supply: 3v3
- Terminals: - / G / GND, + / V / VCC, A / S / PO / OUT, (BNC)
- Interpretation: `calibration`
- Detection: `undetectable` · reported by discovery today: no
- Reference hardware (evidence, not identity):
  - DFRobot Gravity analog pH V2 — `verified_reference`
- Usage constraints:
  - `long_term_immersion_recommendation` — For permanent reservoir monitoring, use an industrial probe rated for continuous immersion. A lab probe wires identically and calibrates identically, but is built for intermittent use and degrades if left in solution.
  - `probe_must_not_dry_out` — Store the electrode wet. A pH bulb that dries out may never calibrate correctly again.
- Compatibility tags: `high_impedance_potentiometric`
- Compatibility constraints:
  - `blocked` with `conductivity_excitation` — `shared_water_interference`
- Match methods: `exact_reference`, `visual_match`, `custom`

---

**Budget analog conductivity probe** — `ec_budget_tds_analog_compatible` v1

- Compatibility class: Budget TDS-style analog conductivity module
- Support level: `standard` · qualification: `qualified`
- Runtime device type: `analog_ec`
- Provides: ec
- Interface: `analog` · supply: 3v3
- Terminals: GND / - / G, VCC / + / V, AOUT / A / S / OUT / TDS, (PROBE)
- Interpretation: `calibration`
- Detection: `undetectable` · reported by discovery today: no
- Reference hardware: — none qualified —
- Measurement range: **not qualified** — no range is frozen for this class yet
- Usage constraints:
  - `budget_grade` — Hobby-grade hardware. Good enough to watch a reservoir trend day to day; not a laboratory instrument.
  - `estimated_uncompensated` — Readings are uncompensated for temperature. Conductivity moves roughly 2% per °C, so calibrate at the temperature the probe actually works at and compare readings taken at similar temperatures.
  - `continuous_monitoring_intent` — Intended for continuous in-reservoir monitoring rather than spot checks.
- Compatibility tags: `conductivity_excitation`
- Match methods: `visual_match`, `custom`
- Note: Calibration maps raw ADC straight to EC. No TDS ppm value and no vendor conversion factor exists anywhere in the chain.

---

**BNC K=1 analog EC probe** — `ec_bnc_k1_analog_compatible` v1

- Compatibility class: K=1 conductivity electrode with analog interface board
- Support level: `standard` · qualification: `qualified`
- Runtime device type: `analog_ec`
- Provides: ec
- Interface: `analog` · supply: 3v3
- Terminals: - / G / GND, + / V / VCC, A / S / PO / OUT, (BNC)
- Interpretation: `calibration`
- Detection: `undetectable` · reported by discovery today: no
- Reference hardware (evidence, not identity):
  - DFRobot Gravity analog EC (DFR0300-class, K=1) — `verified_reference`
- Measurement range: **not qualified** — no range is frozen for this class yet
- Usage constraints:
  - `long_term_immersion_not_recommended` — Lab-grade cell. It is accurate, but it is not built to sit in a nutrient reservoir permanently — expect drift and fouling if it is left immersed.
  - `estimated_uncompensated` — Readings are uncompensated for temperature. Calibrate at the temperature the probe actually works at.
- Compatibility tags: `conductivity_excitation`
- Match methods: `exact_reference`, `visual_match`, `custom`

---

**Industrial continuous EC chain** — `ec_industrial_continuous_unqualified` v1

- Compatibility class: Industrial continuous-immersion conductivity chain
- Support level: `pro` · qualification: `pending_reference_qualification`
- Runtime device type: `analog_ec`
- Provides: ec
- Interface: `analog` · supply: none (passive)
- Terminals: — not specified —
- Interpretation: `calibration`
- Detection: `undetectable` · reported by discovery today: no
- Reference hardware: — none qualified —
- Measurement range: **not qualified** — no range is frozen for this class yet
- Usage constraints:
  - `pending_hardware_qualification` — Industrial continuous EC reference hardware is pending qualification. NodeGarden does not yet name a probe, transmitter or signal-conditioning chain for this class.
- Compatibility tags: `conductivity_excitation`
- Match methods: `custom`
- Note: Architectural slot only. Standard Mode must not offer this, and no wiring guidance exists for it.

---

**BH1750 ambient light sensor** — `light_bh1750_compatible` v1

- Compatibility class: BH1750 I2C light breakout
- Support level: `standard` · qualification: `qualified`
- Runtime device type: `bh1750`
- Provides: light
- Interface: `i2c` · supply: 3v3
- Terminals: VCC / VIN / 3V3, GND, SCL, SDA, (ADDR)
- Interpretation: `ready`
- Detection: `bus_presence` · reported by discovery today: no
- I2C addresses: `0x23`, `0x5C`
- Reference hardware (evidence, not identity):
  - ROHM BH1750FVI — `verified_reference`
  - Generic GY-302 breakout — `documented_example`
- Usage constraints:
  - `sensor_window_must_stay_clean` — Dust or condensation on the sensor window reads as less light. Mount it where it can be wiped.
- Match methods: `exact_reference`, `visual_match`, `custom`

---

**Capacitive soil moisture sensor** — `soil_capacitive_v12_compatible` v1

- Compatibility class: Capacitive soil moisture probe, v1.2-style
- Support level: `standard` · qualification: `qualified`
- Runtime device type: `analog_soil`
- Provides: soil_moisture
- Interface: `analog` · supply: 3v3
- Terminals: VCC / + / V, GND / - / G, AOUT / A / SIG / OUT
- Interpretation: `scaling`
- Detection: `undetectable` · reported by discovery today: no
- Reference hardware (evidence, not identity):
  - DFRobot SEN0193 capacitive soil moisture — `verified_reference`
- Measurement range: **not qualified** — no range is frozen for this class yet
- Usage constraints:
  - `electronics_must_remain_dry` — Only the lower blade goes into the soil. The top section with the connector and components must stay above the surface and dry.
  - `capacitive_only` — Capacitive sensors only. Resistive two-prong probes corrode in continuous use and are Pro/custom, not Standard.
- Match methods: `exact_reference`, `visual_match`, `custom`

---

**Water level switch** — `level_float_switch_2wire` v1

- Compatibility class: Two-wire passive reed float switch
- Support level: `standard` · qualification: `qualified`
- Runtime device type: `float_switch`
- Provides: water_level_switch
- Interface: `digital` · supply: none (passive)
- Terminals: W1 / either wire, W2 / either wire
- Interpretation: `ready`
- Detection: `undetectable` · reported by discovery today: no
- Reference hardware (evidence, not identity):
  - Generic Two-wire reed float switch — `documented_example`
- Usage constraints:
  - `guided_mounting_orientation` — Mount it the way the guide shows. NodeGarden reads the contact the canonical way round; an inverted mounting reports the opposite state and is corrected in Node Detail, not here.
  - `switch_not_continuous_level` — This reports two states — above or below the float. It is not a continuous reservoir level and cannot report how full the tank is.
- Match methods: `exact_reference`, `visual_match`, `custom`

---

<!-- END GENERATED sensor-recipes -->
