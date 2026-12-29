# Measurement-first Standard onboarding

Status: implemented transitional contract (Visual WiringGuide remains the next pass)

## Outcome

Standard onboarding asks what the grower wants to measure, resolves that intent
to supported physical hardware, and sends those physical recipe instances to
the Hub WiringPlanner. It does not ask the user to select pins, buses, drivers,
or device IDs.

The implemented sequence is:

```text
Identify → Garden → Measure → [Hardware] → Wiring → Intervals → Review
```

The Hardware step exists only when the catalog leaves a real choice. The
Wiring step is currently a readiness preview of the real Hub plan; visual board
art, wire drawing, and walkthrough mode are deliberately deferred.

## Authorities

- `GET /api/measurements` owns measurement vocabulary and the recipe options
  that can provide each measurement.
- `GET /api/sensor-recipes` owns compatibility classes, visual profiles,
  reference hardware, physical terminals, constraints, and recipe versions.
- Node discovery is evidence for a one-time initial suggestion. It is never an
  absence test for undetectable hardware.
- `POST /api/nodes/{node_id}/wiring-plan` is the only automatic device-to-pin
  authority.
- `POST /api/nodes/{node_id}/config` recomputes from `wiring_request`; the
  frontend sends empty `devices` and `intervals` maps on that path.

The frontend does not read `standard_pinout`, `pin_map`, or
`preferred_resources` in this flow and does not reconstruct
`config_devices` from a preview.

## State boundary

`OnboardingHardwareState` keeps the user-facing decision separately from the
Hub's plan:

- `selectedMeasurements`: the grower's explicit intent.
- `measurementsSeededFor`: the node for which discovery seeded intent once.
- `hardwareChoices`: answers only to questions that actually needed asking.
- `declinedMeasurements`: supported cards the user said do not match.
- `instanceCounts`: physical copies of a recipe.
- `instanceIntervals`: intervals keyed by stable physical instance identity.

No pin, bus, driver, or allocated device ID belongs in this state.

Instance keys are deterministic recipe ID plus ordinal. They survive rerender,
Back/Forward navigation, catalog refetch, and plan refetch. They are internal
and are never shown or editable.

## Discovery and user choice

Discovery seeds once per node after the measurement catalog is available.
Positive BME280 evidence seeds air temperature, humidity, and air pressure.
Positive BMP280 evidence seeds air temperature and air pressure, never
humidity. Empty discovery is no evidence and seeds nothing.

After seeding, checkbox state belongs to the user. A later node or discovery
refetch cannot restore a measurement the user removed. DS18B20 and BH1750
discovery are outside this pass.

## Multi-output hardware

Resolution is by physical recipe, not by checkbox. Air temperature, humidity,
and air pressure collapse to one BME280 instance. Selecting fewer outputs does
not pretend the physical chip produces fewer outputs; unselected real outputs
are disclosed without rewriting the user's presentation intent.

BMP280 remains detected-only and is never recommended when it was not
positively reported.

## Automatic and questioned hardware

The current catalog automatically resolves one Standard class for water
temperature, light, soil moisture, low-water switch, and pH. EC has two
qualified Standard choices, so it gets a hardware question:

- a budget continuous-monitoring probe, matched by the recipe's visual profile;
- a BNC probe, matched by its visual profile or a real catalog reference when
  such a reference is explicitly selected.

Industrial EC is not offered as a Standard choice. Primary choice copy does
not ask for GPIO, ADC, firmware driver names, K-values, or TDS factors.

## Unknown hardware and provenance

“Mine looks different” withdraws that measurement from Standard planning. It
never creates a `custom` match. The user can review supported hardware again or
leave the measurement out for now.

Visual profiles and exact references come from SensorRecipe records. Positive
discovery may produce an evidence-free `auto_detected` claim only for a recipe
that permits it; the Hub validates that claim against its own retained node
discovery and remains authoritative.

## Board gate

Guided sensor wiring starts only when board identity is `reported` or `manual`.
An unknown identity is confirmed before any measurement choice. A profile with
`standard_planning.enabled = false`, currently ESP32-CAM, stops sensor setup
early and may continue through the existing camera-capable onboarding path
without sensors.

The frontend performs no fine-grained resource feasibility calculation. Those
refusals belong to the WiringPlanner.

## Planner and apply behavior

The preview query is keyed by the canonical physical-device request. An
unchanged request reuses the exact plan across rerenders and browser step
navigation. A changed selection or interval creates a new query identity.

Review cannot apply a sensor configuration until the current request has a
successful real preview. Apply sends the same `wiring_request`; the Hub
recomputes and persists the plan beside the config revision.

Structured planner errors are translated into actionable grower copy. In
particular, shared-water pH/EC interference explains the bad readings and
offers measurement removal or separate nodes; resource exhaustion says the
board cannot carry all selected hardware; unknown board identity asks for
confirmation. Raw backend messages remain optional technical detail.

## Transition and exclusions

`PinConfigStep`, `PowerStep`, and the old discovery checklist are removed from
the Standard flow. Alpha onboarding is wired-only. Calibration and scaling
remain on Node Detail. Camera setup remains a separate capability path for a
camera node and is not a sensor recipe or planner input.

This pass does not implement the visual WiringGuide, board or sensor artwork,
wire drawing, walkthrough mode, Pro/custom hardware planning, battery setup,
camera-as-sensor setup, Find, bulk provisioning, calibration, scaling, EC
temperature compensation, DS18B20 discovery, or BH1750 discovery.

## Qualification artifacts

- `frontend/scripts/test-onboarding-measurements.mjs` exercises catalog order,
  one-time discovery seeding, user override, multi-output collapse, EC choice,
  provenance, stable instances, board gating, planner error copy, semantic
  controls, and the absence of a second wiring authority.
- `frontend/src/api/__fixtures__/wiring-request-devkit30.json` is the canonical
  frontend acceptance request.
- `hub/tests/test_wiring_plan_api.py` sends that same artifact through the real
  planner, binding the resolver and Hub at the API boundary.
