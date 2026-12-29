# NodeGarden Design Principles v0.1

> Status: Alpha baseline  
> Purpose: One compact design reference for NodeGarden UI, brand, copy, and component decisions.  
> North Star: **Calm control for living systems.**

NodeGarden should feel **warm enough for growers** and **precise enough for technical users**. It is a local-first garden intelligence system, not a generic admin dashboard, cute plant app, growshop interface, or developer console.

---

## 1. Brand Personality

NodeGarden combines two worlds:

- **Node** — sensors, local intelligence, hardware, telemetry, precision
- **Garden** — plants, growth, calm, care, living systems

The product should feel:

- calm
- trustworthy
- guided
- precise
- local-first
- warm
- capable

It should not feel:

- loud
- childish
- corporate-heavy
- generic SaaS
- crypto-like
- growshop/neon-themed
- overly technical by default

**Internal mantra:**  
**Warm enough for growers. Precise enough for technical users.**

---

## 2. Core Product Principles

### Calm by default
Healthy gardens should look quiet. Use soft surfaces, clear hierarchy, restrained color, and minimal motion. Strong visual emphasis is reserved for things that need attention.

### Garden first, hardware second
Users think in gardens, systems, reservoirs, tents, balconies, racks, and plants before they think in node IDs, MQTT topics, GPIO pins, or config versions. Show physical context first; keep technical detail available one layer deeper.

### Guided setup, not configuration work
NodeGarden should never feel like “go edit a config file.” Use guided flows, recommended defaults, validation, and plain-language tradeoff explanations. Advanced paths should exist without becoming the default experience.

### Honest system state
Show what NodeGarden knows, what is stale, what is pending, what failed, and what is unknown. Do not fake certainty. Distinguish clearly between online, stale, offline, unknown, pending, rejected, and in sync.

### Every warning needs a next step
Warnings must explain what happened, what it means, and what the user should check next. Avoid raw backend errors as primary user-facing copy.

### Consistency beats cleverness
Reuse shared cards, buttons, badges, forms, tables, empty states, and status patterns. New pages should feel like they already belonged to NodeGarden.

### Standard path first, power path available
Most users should see the recommended path first. Power users should still have access to custom pin maps, diagnostics, command history, raw ADC data, config state, and advanced settings.

---

## 3. Visual Identity

Use the [Alpha identity](../../brand/README.md) across the Hub, demo and website.
Two green leaves sit to the left of **NodeGarden** in Inter Variable 650.
Keep the name on one line, with a capital N and G, normal spacing and
unmodified letters. Color **Garden** and the leaves alike.

| Surface | Node | Garden and leaves |
| --- | --- | --- |
| Light | `#182431` | `#6BA46B` |
| Dark | `#E8EDF4` | `#83B77A` |

The full logo uses a 24 px mark, an 8 px gap and 18 px type on a 26 px line.
Below 360 px, use 16 / 8 / 15 / 22 px respectively. Where only the mark
fits, keep the accessible name on the link. For app icons and the GitHub
organization avatar, use the standalone leaves on a solid `#121820` tile.
Browser tabs use the same leaves on a transparent background.

---

## 4. Color System

NodeGarden uses color calmly and functionally. Brand colors support identity; status colors communicate state; chart colors support readability.

### Shared palette · P6.1

Cloud Slate and Midnight Slate replace the earlier warm and green-tinted
canvases. Inter remains the common typeface. Keep green for branded and
primary actions, cyan for focus and interactive emphasis, amber for
attention and red for danger. Always pair status colour with text or a
recognisable symbol.

Use the same role names in both themes. See the
[design-token contract](DESIGN_TOKENS.md) for semantics and
[shared stylesheet](../../frontend/src/styles/tokens.css) for values.
The status of a sensor, installation or alarm comes from its domain
contract. Matching colours never imply matching device states.

### Color rules

1. Healthy UI should be quiet.
2. Green is the primary brand/action color, not decoration everywhere.
3. Amber means attention.
4. Red means real danger or failure.
5. Do not invent page-specific colors.
6. Charts must harmonize with cards and surfaces.
7. Dark mode must use tokens; no hardcoded white cards or chart backgrounds.

---

## 5. Typography

NodeGarden uses **Inter** as the preferred UI font.

```css
font-family:
  Inter,
  ui-sans-serif,
  system-ui,
  -apple-system,
  BlinkMacSystemFont,
  "Segoe UI",
  sans-serif;
```

Typography should create calm hierarchy and make sensor data readable at a glance.

### Type roles

```css
/* Page Title */
font-size: 28px;
line-height: 36px;
font-weight: 700;
letter-spacing: -0.02em;

/* Section Title */
font-size: 18px;
line-height: 26px;
font-weight: 650;
letter-spacing: -0.01em;

/* Card Title */
font-size: 15px;
line-height: 22px;
font-weight: 650;

/* Metric Value */
font-size: 32px;
line-height: 38px;
font-weight: 700;
letter-spacing: -0.03em;
font-variant-numeric: tabular-nums;

/* Body Text */
font-size: 14px;
line-height: 22px;
font-weight: 400;

/* Helper / Metadata / Badge */
font-size: 12px;
line-height: 17px;
font-weight: 500-650;
```

Use monospace only for genuine technical identifiers:

```text
GPIO32
ADC1
analog_soil
nodegarden/90723c/ph_1
config_version: 1713100000
```

### Numeric formatting

Recommended precision:

```text
pH:              2 decimals    → 6.21 pH
Temperature:     1 decimal     → 21.8 °C
Humidity:        whole number  → 62 %
EC:              2 decimals    → 1.42 mS/cm
Battery:         whole number  → 78 %
RSSI:            whole number  → -61 dBm
Raw ADC:         whole number  → 1842 raw
```

**Typography mantra:**  
**Readable data. Calm hierarchy. Technical detail only where it helps.**

---

## 6. Component Guidelines

### Cards
Cards are the main layout unit. Use them for gardens, nodes, metrics, alerts, firmware status, onboarding steps, and settings sections.

A good card usually follows:

```text
Title                           Status Badge
Primary value or summary
Context line
Metadata or action
```

Healthy cards are quiet. Problem cards may use subtle colored accents, not full warning backgrounds by default.

### Metric tiles
The value is the visual focus. Labels, units, freshness, and trend context should be clear. Use tabular numbers. Avoid excessive precision outside diagnostic/calibration contexts.

### Buttons
Use clear action hierarchy:

- **Primary** — main safe action
- **Secondary** — alternative safe action
- **Tertiary** — low-emphasis action
- **Danger** — destructive/risky action

Good labels:

```text
Add Node
Start Calibration
Review Update
Apply Configuration
Retry Command
Remove from Hub
```

Avoid vague labels like `OK`, `Submit`, `Do It`, or casual wording for risky hardware actions.

### Status badges
Use stable labels product-wide:

```text
Online
Stale
Offline
Unknown
In Sync
Pending
Rejected
Wired
Battery
Backup
```

Do not use all caps by default. Do not show too many badges at once.

### Forms
Forms should use clear labels, helper text, recommended defaults, validation before applying, and field-level errors. Advanced fields should be grouped or collapsed.

### Tables
Tables are for dense inventory or history views, not the primary dashboard experience. Keep technical IDs secondary and provide detail views for deeper inspection.

### Charts
Charts should be calm and readable. Use consistent data colors, clear units, meaningful thresholds, and token-based backgrounds in both light and dark mode.

### Modals
Use modals for short confirmations or focused edits. Do not use modals for long onboarding, calibration, complex pin configuration, or firmware flashing flows. Long workflows should be route-backed.

### Empty states
Empty states should explain what is missing and what to do next.

Example:

```text
No nodes yet
Flash or connect your first ESP32 node to start monitoring your garden.
[ Add Node ]
```

---

## 7. Copy & Tone

NodeGarden speaks like a calm, competent grower-engineer.

Copy should be:

- clear
- specific
- honest
- actionable
- garden-first
- technically precise when needed

### Copy pattern

For warnings, errors, degraded states, and empty states, prefer:

```text
What happened.
What it means.
What to do next.
```

Good:

```text
Node Offline
pH Node Channel 1 has not checked in for 18 minutes.
Check power first, then WiFi signal.
```

Bad:

```text
MQTT client timeout exception.
```

Bad:

```text
Oopsie, your plant friend disappeared 🌱
```

### Serious actions
Firmware, config, calibration, and destructive actions should feel simple but safe.

Good:

```text
Apply Configuration
This will send the new configuration to the node.
The node may restart and briefly stop reporting telemetry.
```

For node deletion, prefer **Remove from Hub** over **Delete Node** when the physical ESP32 is not erased.

**Copy mantra:**  
**Say what happened. Say what it means. Say what to do next.**

---

## 8. Dark Mode

Dark mode is first-class.

Rules:

1. All surfaces, cards, forms, dropdowns, modals, tables, charts, and popovers must use tokens.
2. No hardcoded white backgrounds.
3. No hardcoded black text.
4. Chart backgrounds must match their containing cards.
5. Status colors must remain readable.
6. Dark mode should feel calm, not neon.

---

## 9. Required Logo Assets

- Use the light and dark SVG logos for static applications.
- Use the matching two-leaf mark with live Inter 650 text in the UI.
- Verify the adaptive SVG favicon, 16 / 32 / 48 px PNG fallbacks and ICO.
- Use the padded dark tile for touch icons, app icons and the organization avatar.

Check the result in the actual header at desktop and phone widths, on both
light and dark surfaces, and in a browser tab at its native size.

---

## 10. Acceptance Checklist

Before accepting a UI change, ask:

1. Does it feel calm by default?
2. Does it show garden/user context before technical detail?
3. Does it guide the normal user without blocking the advanced user?
4. Does it communicate system state honestly?
5. Does every warning include a useful next step?
6. Does it reuse existing NodeGarden patterns?
7. Does it work in light and dark mode?
8. Does it avoid unnecessary color noise?
9. Does it scale beyond one garden and one node?
10. Does it still feel like NodeGarden?

If the answer is “no” to several of these, revise the design.

---

## Final Internal Summary

```text
Calm control for living systems.
Garden first, hardware second.
Guide, do not expose config.
Healthy is quiet, problems are clear.
Readable data, calm hierarchy.
Reuse patterns, avoid visual noise.
Warm enough for growers, precise enough for technical users.
```
