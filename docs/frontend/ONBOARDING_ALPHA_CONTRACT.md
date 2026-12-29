# Onboarding — Alpha Contract

> The [P6.6 candidate note](FIRST_EXPERIENCE.md) records proposed changes to entry, placement, setup recovery and the first-data handoff. Earlier qualification below retains its original scope.

**Status: ONBOARDING — FROZEN ALPHA** (real-hardware qualified 2026-08-17, see §20).

Living contract for the NodeGarden Alpha onboarding journey. Implementation-grounded:
every rule below is enforced by code named here and by a test named here.

Related: [ONBOARDING_MEASUREMENT_FIRST.md](ONBOARDING_MEASUREMENT_FIRST.md) ·
[../WIRING_PLANNER.md](../WIRING_PLANNER.md) · [../WIRING_GUIDE.md](../WIRING_GUIDE.md) ·
[../SENSOR_RECIPE_CONTRACT.md](../SENSOR_RECIPE_CONTRACT.md) ·
[OVERVIEW_ENTRY_STATE_CONTRACT.md](OVERVIEW_ENTRY_STATE_CONTRACT.md)

---

## 1. Scope

Onboarding takes a node that has announced itself and makes it a configured,
provisioned member of a garden.

It ends when **the node has accepted its configuration**. It does not end when
the first reading arrives, and it never waits for one.

Out of scope, deliberately: Pro/custom pin planning, battery onboarding, camera
sensor setup, bulk provisioning, Find, calibration and scaling, hardware
verification, firmware flashing UX.

---

## 2. The Alpha step sequence

```
/onboarding                     select a discovered Node
  └─ /onboarding/{nodeId}
       ?step=identify           name it
       ?step=assign             Garden (required) · System (optional)
       ?step=measure            what do you want to measure?
       ?step=hardware           only where the catalog leaves a real choice
       ?step=wiring             the visual guide, from the Hub's plan
       ?step=camera             ESP32-CAM only — camera settings, not sensors
       ?step=intervals          how often
       ?step=review             what NodeGarden will configure
       ?step=apply&command=…&cv=…   what the Hub is doing about it
```

Steps are route-backed. `hardware` and `wiring` appear only when the selection
actually needs them (`OnboardingWizard.tsx`, `steps` memo). The step lives in
the URL so browser Back moves between steps instead of leaving the wizard, and
is excluded from the garden/system context identity so a step change never
re-applies query parameters over a choice the user has since made.

### The beginner benchmark

A first-time user completes this without knowing GPIO, ADC, I²C, OneWire,
drivers, MQTT, config files, command lifecycles or calibration coefficients.
They are asked only to recognise their sensor, read printed terminal labels,
follow wiring instructions, and wait.

---

## 3. Ownership boundaries

### Onboarding owns

Discovery → name → garden/system → measurement intent → hardware resolution →
WiringPlan → wiring guide → interval → review → config command creation →
delivery → ACK/rejection/expiry → **provisioned**.

### Overview owns

provisioned → waiting for first measurement → first measurement → reward →
settled monitoring.

**Onboarding success is: the configuration was accepted by the node and the node
is provisioned.** It is *not* first reading received, not BME280 working, not pH
calibrated, not garden healthy.

This boundary is why a node with a 30-minute interval, an uncalibrated pH probe
or an unplugged sensor still completes setup.

### Node Detail owns

Calibration (pH, EC) and scaling (soil). `CALIBRATION_REQUIRED` and
`SCALING_REQUIRED` are post-provision states and never block completion. Review
may show a calm note that a sensor will need calibrating later; the note is
derived from `recipe.interpretation.kind`, never from a local list of device
types.

---

## 4. Authority rules

| Question | Authority | Enforced by |
|---|---|---|
| What hardware exists, and what does it need? | Sensor recipe catalog (hub) | `test-sensor-recipes.mjs`, `test_sensor_recipes.py` |
| Which pin does a device get? | WiringPlanner (hub) | `test-wiring-plan.mjs`, `test_wiring_planner.py` |
| How is it wired, visually? | The stored WiringPlan | `test-wiring-guide.mjs` |
| Is the config accepted? | Command + config lifecycle (hub) | `test-onboarding-apply-lifecycle.mjs` |
| Which board is this? | Node's own NVS declaration | `test_board_identity_roundtrip.py` |

**The frontend has no hardware catalog.** No local recipe map, no sensor→driver
map, no sensor→GPIO map, no preferred-resource map, no `standard_pinout`. It
renders what the hub resolved and hands the same planner request back on apply.

`standard_pinout` — the pre-recipe device→pin table — is **removed**: module,
column (migration 014) and API field. There is one automatic device→pin
authority in the product.

---

## 5. Measurement-first

The user is asked what they want to measure, not which driver to run.
Measurements resolve onto physical devices; a hardware question is asked only
where the catalog leaves a genuine choice (EC budget vs BNC), and never for
custom hardware — "mine looks different" declines the match rather than planning
something unqualified.

Discovery **seeds once** per node and is then the user's. A later poll reporting
an empty bus cannot clear a selection they made (`measurementSeed`,
`hardwareModel.ts`).

A BME280 is one physical device answering three measurements. It is planned,
wired and interval-set once.

---

## 6. Wired-only, camera-separate

Alpha onboarding is **wired-only**. `powerPolicy` is pinned to `"wired"`; there
is no power step, no battery rail, no USB detect, no sleep-between-measurements.
Backend battery capabilities remain for the rest of the product — this is about
onboarding's surface authority.

Camera is **not** part of sensor onboarding. An ESP32-CAM gets camera settings;
it is not offered guided sensor setup, because the board is not
standard-plannable (`standard_planning.enabled = false`).

### Camera-only completeness (Wired Camera Pass 3, 2026-08-19)

Measurement-first stands. A normal node still cannot finish the Measure step,
reach Review, or Apply without answering it.

**One** exception exists, and it is narrow. The Measure step is complete when
the user made an **explicit** camera-only decision on a board that really is
camera-only: the board refuses guided planning, the board can host the
reference camera, and the user pressed "Continue without sensors". All three.

It never keys off `selectedMeasurements.length === 0`. An empty selection is
the state every wizard starts in, so inferring consent from it would let any
half-filled form apply on any node — the exact class of defect the progress
model exists to prevent.

This closed a real product dead end: the wizard offered "Continue without
sensors" and then blocked Apply forever, so the camera-only path it advertised
could not be completed.

A camera is never a measurement, a device, or a fake sensor. A camera-only
config is `devices = {}` plus a `camera` object, applied through the ordinary
config revision, command and ACK — no camera command type, no camera
provisioning state, no camera generation.

The camera step is offered on **board** camera capability. `nodes.has_camera`
is derived from a `camera_module` field the firmware never publishes, so it is
`false` for a genuine ESP32-CAM; branching on it meant a real camera node was
never shown its camera step and its camera config was refused by validation.

Standard camera defaults are **SVGA** snapshots and **VGA** live. Storage is
stated rather than chosen — hub storage is the only implemented option, and
`sd`/`both` are no longer offered. No frame rate or data-volume figure appears
anywhere: none has been measured on real hardware.

Reading intervals belong to sensors, so a camera-only node is not asked for
one.

---

## 7. The Apply lifecycle

### Backend truth

```
node_commands.delivery_status   pending → sent → completed | failed | expired | superseded
node_config_state.sync_status   pending_delivery → pending_ack → in_sync | rejected
nodes.provisioning_state        discovered → onboarding → provisioned
```

`in_sync` and `provisioned` are **not** the same fact. `in_sync` means the node
applied the desired config version. `provisioned` additionally requires a garden
assignment and the promotion in `commands/finalize.py`. **Onboarding success
uses `provisioned`**, and `provisioned` cannot be reached without `in_sync`.

Retry is **automatic**: an unacknowledged command returns to `pending` after a
30 s ack deadline and is redelivered on a 5/15/30/60/300 s backoff until the
7-day config TTL expires.

### Presentation model

One model, `features/onboarding/applyModel.ts`, derives the phase from hub truth
about **one attempt** (`{commandId, configVersion}`). No component does its own
status arithmetic.

| Phase | Derived from | Shown as |
|---|---|---|
| `preparing` | request in flight / command not yet read | "Preparing setup…" |
| `sending` | `pending`, no attempt yet | "Sending configuration to your Node…" |
| `waiting` | `sent` | "Waiting for the Node to confirm…" |
| `retrying` | `pending` after ≥1 attempt / `ack_timeout` | "Still trying to reach your Node…" |
| `succeeded` | `completed` + `applied_version == attempted` + `provisioned` | "Setup complete" |
| `rejected` | `failed` + `ack_status == rejected` | "Your Node could not use this setup" |
| `expired` | `expired` | "The Hub couldn't finish setup with this Node" |
| `unsupported` | `failed` + `firmware_not_supported` | "This Node's firmware can't be set up here" |
| `superseded` | `superseded` | "This setup was replaced" |
| `attempt_gone` | command 404 (generation moved) | "This Node started over" |
| `plan_changed` | 409 `wiring_plan_changed` | "Your wiring plan changed" |
| `failed` | push failed before a command existed | "Setup could not be started" |

Backend enums never appear as primary copy. They are preserved under
**Technical details**, because "the node rejected it" without the reason is a
dead end for anyone who could act on it.

**No progress percentages.** The lifecycle is a set of states, not a fraction.

### Rules

- **HTTP 201 is not success.** Acceptance and application are different facts.
- **Success binds to the attempted revision.** A node already provisioned by an
  earlier revision cannot vouch for a later one — `applied_version` must equal
  the version this attempt created.
- **Pending is not failure.** Copy widens after ~15 s; nothing is ever declared
  failed by a client-side timer.
- **Every terminal state offers a next action.** No dead-end cards.

---

## 8. Leaving while pending

The user may always leave. The Apply screen says so, plainly:

> Setup will continue even if you leave this page — the Hub keeps trying to
> reach your node.

The Hub, not the browser, continues the operation. Navigating away **never**
cancels the command. There is no user Retry while the hub is still working — it
would race the hub's own retry and create a second lifecycle for one setup.

---

## 9. Success, and the handoff

A stable success state — not a toast. Two actions:

- **Go to Overview** (primary) → `/`
- **Set up another Node** (secondary) → `/onboarding`, sequential setup with a
  clean form. Garden context in the query string is retained deliberately; no
  measurements, hardware choices, plan or command status carry over.

Overview then owns the wait for the first reading and the reward when it
arrives. Onboarding creates no second reward.

---

## 10. Plan freshness — reviewed plan == applied plan

The user reviews a plan on one screen and applies it on another, and the hub
**recomputes** on apply from live truth (discovery report, board identity,
installed plan). Those can move. Recomputation alone therefore does not
guarantee the stored wiring is the wiring that was on screen.

Mechanism, and it is the smallest one that closes the gap:

1. Every plan the API serves carries a `plan_fingerprint` — a digest of its
   **electrical projection** (board, devices, buses, nets, config_devices),
   computed by the hub. Intervals are excluded: changing how often a sensor is
   read moves no wire, and the interval step legitimately runs after the guide.
2. The client carries it back as `expected_plan_fingerprint`.
3. On mismatch the hub returns **409 `wiring_plan_changed`** with the new plan,
   and creates no revision and no command.
4. The user is sent back to the wiring step to review the updated connections.

The fingerprint is **never stored** — it is transport, not content, so plans
written before it existed still read back whole. The frontend treats it as
opaque: deciding which parts of a plan are electrical is hardware knowledge, and
hardware knowledge lives in the hub.

**A wiring plan different from the reviewed one cannot be applied silently.**

---

## 11. State, refresh and duplicate submission

**Wizard form state** (name, garden, measurements, hardware, interval) is React
state, route-backed for step position, and survives browser Back/Forward before
Apply.

**Backend operation state** (revision, command, delivery, ACK) belongs to the
Hub from the moment Apply starts. The URL carries only the attempt's *identity*
(`?command=…&cv=…`) — never its outcome. A refresh re-reads the command, config
state and node, and reconstructs the phase. There is no server-side wizard
session and none is needed.

The P6.5a Workshop opens `/onboarding/:nodeId?resume=setup` for a running
or rejected configuration. This entry reads the current configuration and
latest registration-scoped config command. It requires a matching desired
version and either an active delivery or the matching rejected revision and
negative acknowledgement. It replaces the lookup URL with the existing
Apply URL containing `step=apply`, `command` and `cv`. Ambiguous or missing
evidence never initiates an operation. Opening, returning or reloading does
not submit or retry. A new visit cannot reconstruct unsent local form fields.

Duplicate submission is prevented at three levels:

1. The Apply handler returns early if a submit is already in flight.
2. `idx_commands_one_active_config` — a partial unique index — makes two live
   config commands per node **impossible**.
3. A 409 `config_pending` is recovered into "watch the command that is already
   running", not surfaced as an error.

Returning to Review while a command is active disables Apply and offers *See
setup progress* instead.

After a terminal failure the user's work is preserved: measurements, hardware
match, planner request and intervals stay intact so they can adjust and retry
without starting from zero.

---

## 12. Node generation safety

Commands, revisions and plans are generation-scoped. If a node reassociates
mid-setup, the watched command 404s and the phase resolves to `attempt_gone`
with a truthful explanation and a way forward — never a spinner and never a
stale success from the previous generation.

---

## 13. Errors and warnings — every one has a next step

| State | Next action |
|---|---|
| Board identity unknown | Explained on Measure; guided setup withheld rather than guessing |
| Board not standard-plannable (ESP32-CAM) | Camera settings; sensor setup honestly unavailable |
| Hardware not recognised ("mine looks different") | Declined, never planned as Standard |
| pH + EC conflict | Planner refusal with a drop-measurement remedy |
| Resource exhausted / unavailable | Refusal naming what to change |
| WiringPlan failure | Remedy routes back to Measure or Hardware |
| Config rejected | Try again · Review setup · Technical details |
| Config expired | Try again · check power and network |
| Hub/node unreachable | Setup could not be started; nothing was changed |
| Stale planner preview | Review updated wiring |
| No node available | Flash a Node · Check again |

---

## 14. No-node entry state

`/onboarding` with nothing to set up explains that a Node appears by itself a
few seconds after being flashed and powered on, and offers **Flash a Node**
(existing `/firmware` route) and **Check again**. There is no network search —
Find is Beta.

---

## 15. Empty-state setup

A fresh install has no garden. The Assign step offers **+ New Garden** so the
garden can be created inside the flow; the user never has to leave for Settings.
System remains optional.

---

## 16. Accessibility

- Every step's errors are `role="alert"` and take focus.
- The Apply lifecycle announces through a single `role="status"` `aria-live="polite"`
  region, reused so phases replace rather than stack.
- When the operation resolves, focus moves to the outcome heading; while it
  runs, focus is left where the user put it.
- Complete keyboard journey, visible focus, no traps.
- The Apply spinner respects `prefers-reduced-motion`.

---

## 17. Responsive

Qualified at 1440, 1024 and 390. No horizontal page overflow at any width and at
any step. At 390 the Apply actions stack full-width with 44 px targets.

---

## 18. Accepted Alpha limitations

These remain true after audit:

- In-progress **form** state is not server-persisted. A refresh mid-form returns
  to a recoverable step. An in-flight **operation** always reconstructs from the
  Hub — the part that matters is durable.
- Calibration sessions are not restart-persisted (Node Detail concern).
- **Find** is Beta. **Bulk provisioning** is Beta.
- Battery onboarding is post-Alpha; onboarding is wired-only.
- Custom/Pro hardware planning is post-Alpha.
- DS18B20 and BH1750 are not surfaced by discovery — they are chosen, not
  detected (`detection_reported = false`).
- There is **no electrical connection verification**. A plan is knowledge about
  wiring, not proof of wiring.
- No EC temperature compensation.
- Reconfiguring an already-provisioned node through `/onboarding/{nodeId}`
  works, and the Apply phase reports it truthfully, but the wizard's copy is
  written for first-time setup.

---

## 19. Post-Alpha

Pro Mode pin planner · custom hardware planner · battery onboarding · camera
sensor onboarding · bulk provisioning · Find · in-flow calibration · EC
temperature compensation · connection verification · DS18B20/BH1750 discovery ·
OneWire multidrop.

---

## 20. Qualification

| Layer | Command |
|---|---|
| Hub | `pytest hub/tests` |
| Apply lifecycle | `npm run test:onboarding-apply` |
| Measurement-first | `npm run test:onboarding-measurements` |
| Wiring plan / guide | `npm run test:wiring-plan`, `npm run test:wiring-guide` |
| Recipes | `npm run test:sensor-recipes` |
| Pin authority retirement | `pytest hub/tests/test_standard_pinout_retirement.py` |
| Plan freshness | `pytest hub/tests/test_wiring_plan_api.py` |

Live qualification uses `tools/nodesim` for delivery, delayed ACK, rejection,
expiry, reconnect and revision cases, and a real ESP32 for the happy path.

### Real-hardware qualification record

| | |
|---|---|
| **Date** | 2026-08-17 |
| **Board** | ESP32-D0WD-V3 (rev v3.1), DevKit 30-pin, `bp_devkit30`, identity `reported` from NVS |
| **Firmware** | `0.1.0` / build `8d982bc`, flashed via the product's hub-direct USB flow |
| **Real sensors** | BME280 I2C breakout (auto-detected) · capacitive soil probe, v1.2-style clone (`visual_match`) |
| **Key path** | discovery → measurement seeding → recipe resolution → WiringPlanner → WiringGuide → reviewed-plan fingerprint → Apply |
| **Planner result** | BME `SDA→D21 / SCL→D22`, matching the pre-existing physical wiring; soil `AOUT→D34` (ADC1), chosen by the planner, not by the user |
| **Fingerprint** | reviewed == applied; Apply accepted (201), no `wiring_plan_changed` |
| **ACK** | real `cmd_ack` from the node; `provisioned_at` == ACK instant; desired == sent == applied |
| **Readings** | real BME temperature, humidity and pressure `READY`; soil raw ADC present and `SCALING_REQUIRED` |
| **Reboot** | config, board identity and both sensor paths survived; no duplicate onboarding, no new generation |
| **Verdict** | **A — ONBOARDING FROZEN FOR ALPHA** |

The soil path was qualified unscaled on purpose: real analog raw evidence must
survive provisioning while semantic interpretation stays honestly unavailable
until scaling. Raw counts are physical and deliberately not recorded here.
