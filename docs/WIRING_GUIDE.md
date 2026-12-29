# Visual Wiring Guide

## Status and responsibility

The Visual Wiring Guide is the beginner-facing presentation of a resolved
`WiringPlan`. It answers one physical question: which labeled terminal on each
supported sensor connects to which labeled place in the finished Standard
Node, including any required external component.

The guide does not plan hardware. The frozen authority chain is:

```text
Measurement → hardware resolution → SensorRecipe instances
            → Hub WiringPlanner → WiringPlan → Visual Wiring Guide
```

The Hub `WiringPlan` is the only electrical source. The guide never reads board
capabilities, recipe resource requirements, preferred pins, legacy Standard
pinouts, or the config projection to reconstruct a connection. Stored plans can
therefore be rendered later even if the current catalogs change.

## Architecture

`buildVisualGuideModel(plan)` is a pure presentation projection. It may contain
copied labels, accessible sentences, device groups, artwork-family names,
highlight membership, and layout geometry. It cannot contain a newly selected
pin, bus, net, terminal target, or external part. The input plan is never
mutated.

`WiringDiagram` is the only diagram renderer. Full Plan passes no active device.
Walkthrough passes the active physical-device key to the same mounted component,
which changes emphasis only. All devices, shared connections, resolved parts,
and topology remain in the DOM, preventing a second walkthrough truth from
drifting away from the finished plan.

The onboarding boundary remains separate from the reusable renderer:

```text
WiringPlanStep → WiringGuide → WiringDiagram
                           └→ semantic wiring list
```

That boundary permits a future Node Detail “View wiring” surface to pass a
stored current or historical plan into the same `WiringGuide` without
replanning. Node Detail integration is intentionally deferred.

## Full Plan and walkthrough

The default is the complete finished setup. The optional “Walk me through it”
mode advances one physical device at a time in stable plan order. It keeps the
same spatial layout, strongly emphasizes the current device and every relevant
shared connection, and dims unrelated devices. Required external parts remain
owned by and highlighted with their physical device.

Moving on from the Wiring step is not verification. The guide does not display
a wired, detected, or working state and does not require an “I wired this”
checkbox.

## Artwork model

All artwork is original repository-local React/SVG. No photographs, remote
images, product drawings, or bundled fonts are used.

Board artwork has a presentation-only map from a printed label to a coordinate
in the drawing. Changing that coordinate can move a callout but cannot change a
planned target. The supported Standard layouts are:

- DOIT ESP32 DEVKIT V1 30-pin
- Espressif ESP32-DevKitC V4 38-pin
- DFRobot FireBeetle 2 ESP32-E

ESP32-CAM remains outside guided Standard sensor wiring. An unknown board
layout receives no substitute board drawing; the guide states that artwork is
unavailable and retains the complete plan-derived textual wiring list.

Sensor artwork follows the same rule. The artwork family changes only the
recognition silhouette. Terminal names and their targets always come from the
plan. Current visual families cover environmental breakouts, waterproof
three-wire temperature probes, pH interface and BNC probe chains, budget EC
modules and separate probes, BNC EC interfaces, light breakouts, capacitive
soil probes, and two-wire float switches. An unknown family becomes a neutral
labeled block rather than an incorrect sensor illustration.

## Shared connections

A shared two-line sensor connection is rendered once, with every plan member
named beneath the same pair of board labels. Primary language says that the
sensors share two signal connections; the technical bus name is not required
to complete the task.

Power and Ground use the plan’s `shared_nets`. When
`distribution_required=true`, the diagram explicitly shows one board
connection, a neutral shared connection point, and separate member branches.
The copy allows a breadboard, terminal block, or splitter without prescribing
one product. It never depicts several wires entering one header hole.

## External and special terminals

Resolved external parts are first-class diagram and text objects. Their
descriptions and both endpoints come from `device.external_parts`; the guide
does not rediscover placement from a recipe. In particular, the waterproof
temperature-probe resistor remains visible in the complete diagram, its device
walkthrough, and the semantic list even when recipe data is unavailable.

Every visible `not_connected` terminal is retained and labeled “Leave empty.”
Every `module_local` terminal is retained and labeled as a probe attachment on
the module. A module-local connector is never presented as a board target or as
unused.

## Accessibility and responsive behavior

The SVG artwork has a title and description, but visual artwork is not the only
representation. A semantic ordered list states every terminal target, required
external part, intentionally unconnected terminal, module-local attachment,
and shared connection from the same presentation model.

Full/walkthrough, Previous, Next, exit, and details controls are native keyboard
controls with visible focus. Entering and advancing walkthrough focuses and
announces the current physical-device heading; exiting restores focus to the
walkthrough entry control.

The guide reflows rather than shrinking a fixed desktop canvas. At narrow
widths the board, shared infrastructure, devices, terminal rows, and text list
stack vertically inside `minmax(0, 1fr)` containers. Interactive targets remain
at least 44px high and the page does not require horizontal scrolling.

## Beginner benchmark

Primary copy uses the words printed on the physical hardware: board labels,
terminal labels, wire labels, and part names. GPIO numbers and planner metadata
are secondary Hardware details. The user is never asked to understand ADC,
OneWire, bus allocation, firmware drivers, config files, or pull-up theory.

The calm recognition disclaimer is intentional: compatible modules may look
slightly different, so the user should match printed terminal labels rather
than treating canonical artwork as vendor identity evidence.

## Qualification boundaries

Contract tests cover presentation grouping, stable order, printed-label
selection, artwork anchors, shared connections, distribution, external parts,
unconnected and module-local terminals, semantic text, input immutability,
forbidden authority imports, and the single-renderer invariant. Browser
qualification additionally covers real responsive layout, interaction, focus,
and the visual honesty of branch topology.
