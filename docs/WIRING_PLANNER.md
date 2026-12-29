# WiringPlanner — Standard Planning and the Durable WiringPlan

> Status: **Implemented** — Standard planner, durable plan, planner API
>
> Planner: `hub/nodegarden/wiring/planner.py`
> Plan model: `hub/nodegarden/wiring/model.py`
> Refusals: `hub/nodegarden/wiring/errors.py`
> Tests: `hub/tests/test_wiring_planner.py`, `hub/tests/test_wiring_plan_api.py`
>
> The reference tables at the end are **generated**. Run
> `python scripts/render_wiring_planner_tables.py` after changing the planner or
> either catalog; `hub/tests/test_wiring_planner_docs_generated.py` fails if
> they drift.

---

## 1. Where this sits

```text
Measurement                 "I want to know the EC of my reservoir"
    ↓
Hardware selection          "with the budget TDS-style board I own"
    ↓
SensorRecipe instances      physical devices, with match provenance
    ↓
WiringPlanner  ← BoardProfile
    ↓
WiringPlan
   /        \
config      wiring guide  [future]
```

Each layer answers one question and is forbidden the next one's:

| Layer | Answers | Must never contain |
|---|---|---|
| Measurement | What does the user want to know? | hardware, drivers |
| SensorRecipe | What hardware class answers that, on what terms? | GPIO numbers, board identity |
| BoardProfile | What does this board physically expose? | sensor identity |
| **WiringPlanner** | **Which pin, on this board, for these devices?** | **what the user wants; which hardware they own** |

The planner does not choose hardware and does not ask what to measure. Both are
settled before it runs. It answers exactly:

> Given these actual supported hardware instances and this actual board, how
> can they be connected safely and deterministically?

---

## 2. The hub is the planner authority

The frontend must never independently select GPIOs, reconstruct preferred pins,
allocate buses, infer conflicts, or build a second copy of the plan. It may
render one, and it may hand the same planner request back on apply.

This is not a style preference. A second implementation of pin allocation is a
second authority, and the one that drifts is the one drawing pictures — because
nobody runs a test against a diagram. The frontend contract test
(`frontend/scripts/test-wiring-plan.mjs`) asserts the typed client allocates
nothing.

---

## 3. Planner input is physical devices

Not `["humidity", "ec"]`. A list of physical hardware instances:

```json
{
  "devices": [
    {
      "instance_key": "reservoir_probe",
      "recipe_id": "ec_budget_tds_analog_compatible",
      "recipe_version": 1,
      "match_provenance": {
        "match_method": "visual_match",
        "visual_profile": "small_analog_conductivity_board"
      },
      "operational_settings": { "interval_seconds": 120 }
    }
  ],
  "power_policy": "wired",
  "preserve_existing": true
}
```

`instance_key` is stable identity for **one physical thing**. Two DS18B20 probes
are two instances of one recipe and stay two devices — nothing is deduplicated
by `recipe_id`, because merging them would silently give the user one
temperature where they expected two.

It is also the planner's tie-break when two devices want the same class of pin,
so a client that wants a particular probe on the board's preferred pin controls
that by naming the instance. It is a meaningful handle, not an opaque one.

Conversely, **one BME280 is one device**, not three. It reports air temperature,
humidity and pressure whether or not all three were asked for. Collapsing those
requests onto one physical instance is the hardware-selection layer's job; the
planner receives the instance.

---

## 4. Match provenance: what Standard planning may act on

| Method | What it means | Standard? |
|---|---|---|
| `auto_detected` | The node read a chip ID and the **hub** has the evidence | yes |
| `exact_reference` | The user owns the named reference product | yes |
| `visual_match` | The user matched an identification hint by eye | yes |
| `custom` | The user declared the mapping themselves | **no** |

The first three are **evidence that a physical device was matched to a recipe**.
`custom` is not a weaker match — it is the *absence* of one.

That distinction did not matter while nothing acted on it. It matters now: a
Standard plan applies the recipe's wiring, supply and required parts to whatever
is actually plugged in. Accepting `custom` would mean telling a user to wire an
unknown board as though it were the qualified one, on no better basis than that
they picked the entry from a list.

`custom` remains a first-class, supported path — every recipe still offers it,
and a test enforces that. "Mine looks different" must lead *somewhere*: to
another supported recipe, or to Pro/custom planning. It must not lead to a
Standard plan built on assumptions nobody checked.

### `auto_detected` is hub-established, not client-asserted

A client cannot claim auto-detection. The hub verifies its own discovery
evidence for this node and this device type, and constructs the provenance
record itself. A frontend attaching a chip ID it did not read is exactly what
this refuses (`invalid_match_provenance`, reason `auto_detection_not_evidenced`).

Today discovery reports a chip-ID-verified type name for the Bosch parts and
nothing else — a BH1750 ACKs on the scan and is dropped, and the OneWire array
is always empty. The planner models that honestly rather than pretending
detection is available where it is not.

### No confidence score

There is none, anywhere, and a test asserts the plan document contains no such
word. Nothing measures it, nothing validates it, and a number would license the
UI to claim certainty it does not have. **The method is the provenance.**

---

## 5. Board identity is mandatory

Standard planning requires a trusted board identity: `reported` or `manual`.
`unknown` is refused (`board_identity_required`), and no profile is guessed.

Migration 010 kept the `board_profile_id` that the old guessing path wrote on
legacy rows, marked `unknown`. Those values look exactly like real ones.
Displaying one is fine; wiring a probe because of one is not.

### Board eligibility is a board fact

Whether a board may be Standard-planned lives on the profile
(`standard_planning`, migration 012), not in the planner. The ESP32-CAM is
excluded: ten header GPIOs, and the camera bus, microSD slot, console and
strapping pins have claims on nearly all of them. There is no honest Standard
sensor plan to produce, and producing one anyway would mean handing out a pin
the camera needs.

A test tokenises `planner.py` and asserts no board id appears in executable
code. Comments may name boards; branches may not.

---

## 6. Resource requirement vs config default

The float switch forced these apart. They were one dict, and they answer
different questions:

| | Says | Affects |
|---|---|---|
| **Resource requirement** | the GPIO must have an internal pull-up | which pin the planner may pick |
| **Config default** | the firmware receives `pull=up`, `inverted=false` | what the node is told |

`inverted: false` is the clearest case: no board on earth is more or less able
to host it. Reading it as a resource requirement let a driver setting silently
participate in pin selection.

So a recipe now carries `resource_requirements[].params` (closed to board
capability questions — currently only `requires_internal_pull_up`) and a
separate `config_defaults` (closed to `pull` and `inverted`, and forbidden from
naming a pin, type or ROM). Both are validated, and a test asserts every config
default is something the real config validator accepts.

---

## 7. Terminal bindings are structured

The planner never infers electrical meaning from a printed label. `"A"` is an
analog output on the pH board, a pin name on a FireBeetle, and neither on a
BH1750; `"SDA"` is silkscreened on boards with no I2C bus. Matching those
strings would be a second, undeclared hardware authority hiding inside the
planner.

Every terminal declares a `binding`, and every binding that reserves something
must name a resource the recipe actually requires — otherwise a recipe could
bind a terminal to an ADC it never asked for, and the plan would name a pin
nothing allocated.

Two bindings mean "no node wire attaches here", and they are deliberately
different:

- `not_connected` — a visible pad Standard Mode leaves alone (BME280 `SDO`,
  BH1750 `ADDR`). Represented rather than omitted: the user can *see* it, and
  an instruction that skips a visible pin reads as one that forgot it.
- `module_local` — the pad connects to something on the module (the pH board's
  BNC socket). Calling that "unconnected" would tell the user to leave the
  electrode off.

---

## 8. The algorithm

Exact and deterministic. No AI, no heuristics, no environment-dependent
ordering.

1. Resolve the node and its trusted BoardProfile; check planning eligibility.
2. **Canonicalise the request by `instance_key`** — everything downstream is
   order-independent because of this one step.
3. Validate each request: recipe exists, version matches the catalog, support
   level is plannable, provenance holds up, operational settings are legal.
4. Detect compatibility conflicts, symmetrically and pairwise.
5. Allocate device ids (preserving still-valid ones from an installed plan).
6. Detect I2C address conflicts.
7. Reserve shared resources: the board's I2C pair, the supply rail, ground.
8. Build candidate sets for each exclusive requirement, in board preference
   order.
9. Allocate **most-constrained-first**, by exact bipartite matching.
10. Resolve every terminal, every shared net, every external part.
11. Project `config_devices` and `config_intervals`.
12. Validate the plan structurally **and** through the real config validator.

### Why allocation is a matching

Assigning one pin per exclusive requirement, with no pin used twice, IS maximum
bipartite matching. It is solved as one rather than searched, because candidate
sets overlap — a digital-capable pin can serve OneWire too, and the ADC1 pins
that are also output-capable belong to three pools at once. On a DevKit that
makes capacity a property of the *union*: six analog pins and sixteen digital
pins, but only twenty distinct pins between them.

This replaced a bounded depth-first walk. That walk answered correctly whenever
it answered at all, but near the joint capacity it could spend its whole node
budget proving one deep subtree infeasible and then report `resource_exhausted`
— for a request whose valid plan was a single backtrack away. Five soil probes
and fifteen float switches on a DevKit is exactly twenty devices for twenty
pins, and it was refused.

The answer is unchanged: the **first feasible assignment** in (requirement
order, board preference order). Each requirement takes its most-preferred pin
that still leaves every remaining requirement placeable, which is the same
assignment an unbounded search would reach — verified against the old walk over
5178 allocator cases with zero divergence, which is why no stored plan moved
and `planner_version` did not need to change.

A request is capped at 256 devices. No board exposes forty usable pins, so an
order of magnitude past that is a payload rather than a node someone is
building, and the pairwise compatibility check that follows is quadratic in
devices — as comparing every pair has to be.

### Candidate ordering

Physical existence comes from `pin_map`. Preference comes from
`preferred_resources`. A pin absent from the preference list is still there and
still offerable; it simply ranks after the ones the board would rather spend.
Treating an omitted preferred pin as nonexistent would be a second existence
test.

Standard Mode offers a pin only when it carries **no active restriction at
all** — including an unresolved conditional, because "we could not tell whether
the SD card owns this pin" must not read as "the pin is free".

---

## 9. Shared buses and shared nets

**I2C** is one bus per board, shared. A BME280 and a BH1750 resolve to the same
SDA and the same SCL, and the plan records the bus membership explicitly — the
guide must not have to notice two devices happen to carry equal GPIO numbers.

**3V3 and GND are shared electrical nets**, not repeated point connections. Four
sensors on a header with one 3V3 pin is a *branch*, and the plan says so:

```json
{
  "net_id": "3v3", "kind": "power", "board_rail": "3v3",
  "board_labels": ["3V3"], "board_pin_count": 1,
  "fanout": 4, "distribution_required": true,
  "members": [ { "device_id": "air_1", "terminal": "VCC" }, "..." ]
}
```

`distribution_required` is a topology fact, **not** exhaustion — power rails are
electrically shareable, and what is finite is holes in the header. It is also
not a product recommendation: breadboard rail, terminal block, distribution
board or splitter is the WiringGuide's decision, and this pass does not make it.

---

## 10. I2C addresses

The firmware config contract has **no address field**. Drivers probe their
candidate addresses in a fixed order and verify the chip ID. The plan models
that (`address_mode: "runtime_probed"`) rather than inventing config the node
cannot use.

Standard Mode leaves every address-select terminal unconnected — that is what
the recipe says and what the guide will tell the user — so each module really
does answer at its default. Two modules sharing that default is a structured
`i2c_address_conflict`, not a problem to be "solved" by assuming the user's
ADDR/SDO strap is different. A future Hardware/Wiring UI may teach the user to
change an address once a recipe models that operation; nothing here pretends it
already has.

---

## 11. Config projection

`config_devices` is built from the recipe's device type, the resolved pin and
the recipe's typed config defaults — and from nothing else:

```json
{
  "air_1":        { "type": "bme280",      "pin": null, "rom": null },
  "ec_1":         { "type": "analog_ec",   "pin": 34,   "rom": null },
  "soil_1":       { "type": "analog_soil", "pin": 35,   "rom": null },
  "water_temp_1": { "type": "ds18b20",     "pin": 4,    "rom": null },
  "level_1":      { "type": "float_switch","pin": 13,   "rom": null,
                    "params": { "pull": "up", "inverted": false } }
}
```

No `recipe_id`, no `match_method`, no `visual_profile`, no fabricated ROM, no
invented address. The node needs a driver and a pin; everything else is
provenance leaking onto a device that cannot use it. Tests assert both halves:
the plan carries the provenance, and the config text does not contain it.

The projection is then run through **the same config validator the apply path
uses**. Planner validation is additive; runtime config validation stays
authoritative for config shape. Maintaining two independent copies of the rules
is how a planner starts emitting configs the apply path rejects — which the user
would meet as a failure *after* wiring everything up.

---

## 12. Device ids

Allocated by the hub. A user never types one in Standard Mode.

Basenames are keyed by **runtime device type**, not by recipe: three recipes
resolve to `analog_ec` and all produce `ec_1`, which is correct — the config,
the measurement ids and the stored history know the device type, and nothing
downstream should change because the user owns a different EC board. *Which*
recipe it was lives in the WiringPlan.

Ids are deterministic, unique inside a node's config, and preserved across
replanning where they still fit — see §14.

---

## 13. Persistence

```text
node_config_revisions
  payload_json       the config the node receives, byte for byte
  wiring_plan_json   the resolved plan that produced it   (NULL for legacy)
```

**Sibling, not nested.** The plan is not folded into the config body: the ESP32
must never receive recipe provenance, and a config carrying it would make the
node a place hardware history is stored.

**One revision, one plan, one write.** There is no plan lifecycle and no
"current wiring plan" table. The active plan is whichever plan hangs off the
applied revision, so it follows the config lifecycle for free:

- apply succeeds → that revision's plan becomes the installed one
- apply rejected → the rejected revision keeps its plan *historically*; the
  previously applied plan stays current
- reassociation → the previous generation's plan is history, and is never
  presented as the current node's setup

**NULL is a truthful answer.** Legacy and manual revisions have no plan and are
never given one — what the hub knows about them is a pin number someone typed,
not how the hardware was matched or where the resistor went. Readers report
`legacy_config_without_wiring_plan` rather than inferring.

**The snapshot is resolved, not recomputed.** Exact GPIOs, printed labels, bus
allocation, shared nets, external-part placement, recipe id and version, match
provenance, and the final config devices. A planner change or a recipe revision
six months from now must not silently redraw a guide for wires that are already
in a box.

---

## 14. Replanning stability

The guarantee: **the same canonical request produces a byte-identical plan.**
Nothing in a plan is timestamped, so equality really does mean "the same
physical allocation".

Beyond that, a plan may carry the installed plan forward. Device ids survive
where the instance still holds the same recipe (a *replaced* device gets a new
id — inheriting the old one would attach the new probe's readings to the old
probe's history), and installed GPIO allocations are **reserved** rather than
merely preferred, so new sensors allocate around existing wires instead of
displacing them.

This is why the plan records no "preserved" marker: a plan reached with a hint
must be byte-identical to the same plan reached without one, or the no-op
guarantee stops being checkable.

---

## 15. Planner versioning

Bump `planner_version` when deterministic physical allocation semantics change
in a way that could give the same request a different pin: allocation order,
candidate filtering, preference handling, sharing rules.

Do **not** bump it for a typo, user-facing copy, or an unrelated API addition. A
version that moves for cosmetic reasons stops meaning anything — and this one
has to survive being read as "your wiring may differ from this plan".

`plan_schema_version` is separate and tracks the shape of the stored document.

---

## 16. API

```text
POST /api/nodes/{node_id}/wiring-plan          compute a plan (preview)
GET  /api/nodes/{node_id}/wiring-plan/current  the applied revision's plan
POST /api/nodes/{node_id}/config               apply, carrying wiring_request
GET  /api/nodes/{node_id}/config/revisions/{v} historical plan on a revision
```

There is deliberately **no "apply wiring" call**. The existing config endpoint
takes the same planner request under `wiring_request`, recomputes the plan
hub-side, and stores it beside the revision it creates — reusing the delivery,
ACK, retry and rejection lifecycle rather than growing a parallel one.

When `wiring_request` is present the hub owns `devices` and `intervals`; sending
either alongside it is refused (`planner_owns_devices`) rather than silently
discarded. The board always comes from the node, never from the client.

The hub **recomputes rather than trusting a submitted plan**. A preview can be
stale (the node reassociated, discovery changed) or edited in transit, and
checking a plan as thoroughly as producing one costs more than producing it.

---

## 17. `standard_pinout` is gone

`standard_pinout` predated SensorRecipe and predated the planner: a device→pin
table on the board profile, rendered by onboarding's old Standard checklist.
Through this pass it survived as a derived, drift-tested projection because
that screen still existed.

It does not any more. `PinConfigStep` was replaced by the Measurement-first
flow, and the module (`wiring/legacy_pinout.py`), the `standard_pinout_json`
column (migration 014) and the `standard_pinout` API field were removed
together — exactly the condition the module's own removal note named.

**There is now one automatic device→pin authority in the product, and it is the
WiringPlanner.**

What removal did not touch: applied config revisions. A node wired from the old
checklist keeps the pins it was actually configured with, because those live in
`node_config_revisions` and are historical fact. What was dropped is a table of
*suggestions*, never a config anyone's hardware is running.

`hub/tests/test_standard_pinout_retirement.py` holds the proof — that no code
path can reach a second pin table, and that board profiles, migrations and old
revisions all still work without it.

---

## 18. What this pass does not do

Out of scope and deliberately absent: the WiringGuide itself, Measurement-first
onboarding, hardware picker UI, board or sensor artwork, Pro/custom pin
planning, EC temperature compensation, pH/EC isolation or time multiplexing,
address-change wiring flows, OneWire multidrop, and fixes to BH1750/DS18B20
discovery.

The plan carries the structured truth those need. It draws none of it.

---

## 19. Known limitations

- **One I2C bus.** The board model has one SDA/SCL pair and the planner uses it.
  A second bus needs board truth to describe one first.
- **OneWire is one probe per pin.** The driver reads index 0 of whatever
  answers, so multidrop would silently return the first probe's temperature.
  The resource is exclusive until ROM addressing is honoured.
- **Detection covers the Bosch parts only.** BH1750 and DS18B20 are physically
  detectable and are not reported, so `auto_detected` is unavailable for them.
  The catalog states this; the planner acts on it.
- **Exhaustion names the set that ran out, not the whole request.** A failed
  allocation reports the devices that genuinely have nowhere to go and the pins
  they compete for — Hall's deficiency theorem applied to the same matching
  that failed. On a DevKit, where the analog and digital pools share the
  output-capable ADC1 pins, that set spans both classes; on a FireBeetle, whose
  ADC1 pins are input-only and therefore disjoint from the digital pool, it is
  confined to whichever class actually ran short. Counting one class at a time
  could describe neither, and used to produce refusals that contradicted
  themselves ("room for 6, and 5 were asked for"). Pins reserved from an
  installed plan are excluded from the supply and reported separately as
  `reserved_gpios`.
- **Incremental replanning is preservation, not optimisation.** Installed pins
  are held; the planner does not reshuffle to find a better global fit.

---

<!-- BEGIN GENERATED wiring-planner (scripts/render_wiring_planner_tables.py) -->

<!-- Generated from hub/nodegarden/wiring/. Do not edit by hand:
     hub/tests/test_wiring_planner_docs_generated.py fails when this
     drifts. -->

### Versions

- Plan schema version: **1** — the SHAPE of the stored document.
- Planner version: **1** — the ALGORITHM's physical allocation semantics. A bump means the same request could now be given a different pin.

### Board resource pools

| Board | Standard planning | ADC inputs | OneWire | Digital (pull-up) |
|---|---|---|---|---|
| ESP32 DevKit 30-pin | yes | D34 (34), D35 (35), D32 (32), D33 (33), VP (36), VN (39) | D4 (4), D2 (2), D5 (5), D13 (13), D14 (14), D15 (15), RX2 (16), TX2 (17), D18 (18), D19 (19), D23 (23), D25 (25), D26 (26), D27 (27), D32 (32), D33 (33) | D13 (13), D14 (14), D15 (15), D2 (2), D4 (4), D5 (5), RX2 (16), TX2 (17), D18 (18), D19 (19), D23 (23), D25 (25), D26 (26), D27 (27), D32 (32), D33 (33) |
| ESP32 DevKit 38-pin | yes | IO34 (34), IO35 (35), IO32 (32), IO33 (33), VP (36), VN (39) | IO4 (4), IO2 (2), IO5 (5), IO13 (13), IO14 (14), IO15 (15), IO16 (16), IO17 (17), IO18 (18), IO19 (19), IO23 (23), IO25 (25), IO26 (26), IO27 (27), IO32 (32), IO33 (33) | IO13 (13), IO14 (14), IO15 (15), IO2 (2), IO4 (4), IO5 (5), IO16 (16), IO17 (17), IO18 (18), IO19 (19), IO23 (23), IO25 (25), IO26 (26), IO27 (27), IO32 (32), IO33 (33) |
| DFRobot FireBeetle 2 ESP32-E | yes | A2 (34), A3 (35), A0 (36), A1 (39) | D12 (4), D9 (2), D7 (13), D6 (14), A4 (15), SCK (18), MISO (19), MOSI (23), D2 (25), D3 (26) | D7 (13), D6 (14), D2 (25), D3 (26), D9 (2), D12 (4), A4 (15), SCK (18), MISO (19), MOSI (23) |
| ESP32-CAM AI-Thinker | no — `board_resources_reserved` | — none — | — none — | — none — |

Order is the planner's own preference order: the board's `preferred_resources` first, then every other safe pin in ascending GPIO order. Restricted pins never appear.

### Plannable hardware

| Recipe | Device type | Reserves | Unwired terminals | External parts |
|---|---|---|---|---|
| `air_bme280_compatible` | `bme280` | `i2c_bus`, `supply`, `ground` | SDO (`standard_default`), CSB (`standard_default`) | — |
| `air_bmp280_detected` | `bmp280` | `i2c_bus`, `supply`, `ground` | — | — |
| `water_temp_ds18b20_3wire` | `ds18b20` | `onewire_bus`, `supply`, `ground` | — | 4.7 kΩ resistor |
| `ph_gravity_v2_compatible` | `analog_ph` | `adc_input`, `supply`, `ground` | BNC (`electrode_attachment`) | — |
| `ec_budget_tds_analog_compatible` | `analog_ec` | `adc_input`, `supply`, `ground` | PROBE (`probe_attachment`) | — |
| `ec_bnc_k1_analog_compatible` | `analog_ec` | `adc_input`, `supply`, `ground` | BNC (`electrode_attachment`) | — |
| `light_bh1750_compatible` | `bh1750` | `i2c_bus`, `supply`, `ground` | ADDR (`standard_default`) | — |
| `soil_capacitive_v12_compatible` | `analog_soil` | `adc_input`, `supply`, `ground` | — | — |
| `level_float_switch_2wire` | `float_switch` | `digital_input`, `ground` | — | — |

### Terminal bindings

| Terminal binding | Reserves |
|---|---|
| `supply` | `supply` |
| `ground` | `ground` |
| `adc_input` | `adc_input` |
| `digital_input` | `digital_input` |
| `onewire_data` | `onewire_bus` |
| `i2c_sda` | `i2c_bus` |
| `i2c_scl` | `i2c_bus` |
| `not_connected` | — nothing on the board — |
| `module_local` | — nothing on the board — |

### Resolved terminal targets

| Target kind | Means |
|---|---|
| `gpio` | An exclusive pin, with its logical number, printed label and role. |
| `shared_bus_line` | One line of a shared bus — the SDA or SCL every I2C module lands on. |
| `shared_net` | A shared electrical net: the supply rail or ground. |
| `not_connected` | A visible pad Standard Mode deliberately leaves alone. |
| `module_local` | A pad wired to something on the module, never to the node. |

### Device id allocation

| Runtime device type | device_id stem |
|---|---|
| `analog_ec` | `ec_N` |
| `analog_ph` | `ph_N` |
| `analog_soil` | `soil_N` |
| `bh1750` | `light_N` |
| `bme280` | `air_N` |
| `bmp280` | `air_N` |
| `ds18b20` | `water_temp_N` |
| `float_switch` | `level_N` |
| `generic_analog` | `analog_N` |
| `generic_digital` | `digital_N` |

### Planner refusals

| Code | What the user can do |
|---|---|
| `board_identity_required` | Establish the board — reflash with an identity, or select it by hand. |
| `board_not_standard_plannable` | Use a different board. Standard Mode does not plan this one. |
| `unknown_recipe` | Choose hardware from the catalog. |
| `recipe_version_mismatch` | Re-select the hardware; the catalog entry has moved on. |
| `recipe_not_standard_supported` | Choose a Standard alternative, or wait for Pro planning. |
| `detected_only_not_detected` | Connect the device and let discovery find it, or choose a Standard one. |
| `invalid_recipe_contract` | Report it — the catalog entry is incomplete. |
| `invalid_match_provenance` | Re-answer the hardware question; the evidence does not fit this recipe. |
| `custom_hardware_requires_pro` | Pick a supported recipe, or use Pro/custom planning. |
| `recipe_compatibility_conflict` | Split the two sensors across nodes, or drop one. |
| `i2c_address_conflict` | Drop one of the two modules; Standard Mode does not strap addresses. |
| `resource_unavailable` | This board has no pin that can do it. |
| `resource_exhausted` | Remove a sensor, or add a second node. |
| `duplicate_instance_key` | Client bug — two devices share one key. |
| `invalid_operational_setting` | Correct the setting; it is not a hardware fault. |
| `empty_plan_request` | Select at least one device. |
| `config_projection_invalid` | Report it — the planner produced a config the hub rejects. |

<!-- END GENERATED wiring-planner -->
