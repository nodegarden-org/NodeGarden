# NodeGarden — Design Tokens (spatial layer)

> Status · The owner accepted P6.1 including N1 (private record)
> for the Closed Alpha on 2026-12-22.
> Use [Design Principles §4](nodegarden_DESIGN_PRINCIPLES_v0.1.md) for the
> palette direction and the design decision (private record)
> §8.70 for scope. Values live in `frontend/src/styles/tokens.css`.

> **Design-token authority — frozen.**
>
> | Artefact | Role |
> | --- | --- |
> | `frontend/src/styles/tokens.css` | **Runtime source of truth** for the actual token *values*. |
> | This document | **The design-token contract**: semantics, rules and rationale. |
> | `docs/JSX/tokens(2).css` | Derived/reference/evidence only. **Never runtime authority** — its values have drifted. |
>
> A conformance audit resolves token values against `tokens.css`, never
> against the archived artifact sheet. Deliberately unreconciled differences
> are recorded in
> `../evidence/design/VISUAL_DELTAS.md` (private record).

## Appearance and theme

Cloud Slate and Midnight Slate replace the legacy canvases. Inter stays
local. Apply `--bg-app`, `--bg-surface` and `--bg-surface-soft` according
to elevation. Separate structural borders from interactive boundaries.
Pair `--action-bg` and `--action-hover` with `--action-text`. The destructive
pair uses `--danger-fill` and `--danger-on`. Selection and focus use the
information accent. Never infer a health assessment from a display colour.

Set the theme synchronously before the stylesheet link in the built HTML.
Once the stylesheet loads, read the canvas and set the browser bar colour.
The store reads the current choice again before rendering each entry,
including both standalone onboarding paths. Use the browser's existing
`nodegarden.theme` choice. Honour light and dark, including values stored
by older releases. Missing, unknown and system values follow the local
OS. Only user actions persist preferences. An OS change never replaces an
explicit choice. A change in another tab updates the document without a
remount or echo write. Blocked storage leaves the local choice usable for
the visit. Keep the browser bar colour in sync with the resolved canvas.

The shell toggle still selects the opposite explicit theme. The settings
picker follows in its own slice. A reference scope can choose the other
theme independently and never writes the production preference.

## Keyboard focus

Use a solid 2 px `--focus-color` outline with a 3 px offset. Preserve a
visible indicator for grouped inputs and use an inset ring or the enclosing
frame where clipping would hide the outside edge. Check contrast of at
least 3:1 against neighbouring colours. Test visible focus and return
after closing dialogs. The old `--focus-ring` shadow has no consumers.

## Domain and role tokens

These product-specific roles fill deliberate gaps in the frozen primitives.
Each has light and dark values where the role needs them.

- `--sidebar-bg` — translucent background of the application sidebar.
- `--sidebar-text` — default sidebar navigation and label text.
- `--sidebar-muted` — secondary metadata and de-emphasized sidebar text.
- `--sidebar-hover` — hover background for an available sidebar item.
- `--sidebar-active` — background that identifies the current sidebar item.
- `--sidebar-active-text` — foreground of the current sidebar item.
- `--chart-panel-bg` — surface behind a chart or chart tooltip panel.
- `--chart-panel-border` — structural border around chart panels.
- `--chart-grid` — low-emphasis Cartesian grid lines.
- `--chart-axis` — axis lines, tick labels, and chart reference text.
- `--chart-tooltip-bg` — opaque-enough surface behind chart tooltip content.
- `--brand-garden-strong` — stronger garden-green stop for brand gradients.
- `--brand-garden-soft` — quiet garden-green tint for selected and highlighted surfaces.
- `--brand-garden-text` — dark garden-brand foreground on light branded surfaces.
- `--brand-on-garden` — readable foreground placed directly on garden-green actions.
- `--brand-data` — primary data-visualization accent.
- `--brand-data-soft` — quiet data-accent tint for data surfaces.
- `--focus-color`, `--focus-ring-width` and `--focus-ring-offset` — keyboard focus.

## Spacing — base-4 grid, 8px rhythm

Eight steps (`--space-2xs` 4px → `--space-3xl` 64px). Constraint is the engine:
more steps = more chances to be inconsistent. Base-4 harmonizes with the locked
type line-heights (36/26/22/38 are near 4-multiples); 8px is the primary rhythm.
Covers every real case from "icon next to text" (4) to "page break" (64) with no
in-between value ever invented.

## Radii — the Node↔Garden balance in pixels

Sharp (0–2px) reads corporate/cold; round (20px+) reads childish — both on the
brand's "avoid" list. The middle *is* the brand: **Node** (precise) pulls
sharper, **Garden** (warm) pulls rounder. Card radius **12px** (`--radius-md`)
is that middle.

**Nested-radius rule (load-bearing):** an element *inside* a container takes a
**smaller** radius than the container. A badge (`sm` 8px) inside a card (`md`
12px) looks right; the same radius at an edge creates an ugly concentric
offset. Inner element = one step down from its container.

## Elevation — borders for structure, shadows for transience

The locked `--border-subtle`/`--border-strong` tokens are a statement:
NodeGarden separates surfaces with **borders**, not drop-shadows. Border-driven
separation is calm, flat, precise; shadow-driven is "floating," more generic
SaaS.

**Rule:** a shadow means "this genuinely floats above the page" — true only for
*temporary* layers (dropdowns, popovers, modals, toasts). A resting card does
not float; it sits in the plane, bounded by its border → `--elevation-none`.

Use the theme's `--elevation-overlay` for temporary layers. During migration
legacy `--shadow-card`, `--elevation-sm` and `--elevation-lg` keep existing
production depth. The embedded rule dialog keeps the flat P5 treatment.
Use borders to distinguish dark surfaces.

## Motion — continuity and life, never decoration

New animation work is deferred to Beta (§8.70). Keep existing feedback
accessible without motion. In reduced motion the shared duration and
travel values collapse to zero. The legacy screen reset also limits
literal animation and transition durations. Motion roles reserved for
the reference do not introduce animation into the application.

Existing feedback serves two purposes.

- **Continuity** — when state changes, motion shows *why/where from* (a panel
  slides from its trigger; a value cross-fades so you see it *changed*, not
  blinked). Prevents the cognitive jolt of "suddenly everything's different."
- **Life** — the greenhouse feeling, translated not as water animations but as
  *soft liveness*: live data breathes rather than hard-jumps. Living systems
  update like living things — continuous, slow, no alarm.

What motion must **not** do: create attention where there's no urgency. Sliding
dashboards, bouncing cards, spinner carousels are motion that *shouts* — and
shouting is reserved for "it's on fire," done with color and weight, not
wiggling.

Durations are calibrated, not arbitrary: <100ms reads as instant (hover/press
must feel reactive, not "animated"); ~160ms is the visible-but-not-blocking
sweet spot; >400ms feels sluggish, so even "breathing" is capped at 400ms.
`--ease-out` (fast in, soft out) carries ~80% of the "feels polished"
perception — it makes the UI feel like it's *reacting to you*.

## Layout — two contexts, not a spectrum

Not "responsive for all sizes" but two real situations from the IA:

- **Desktop/laptop** — operator (Mode B) dense session, or grower at a big
  screen. Sidebar visible, wide tables, multi-column grids.
- **Phone-in-greenhouse** — Mode A under constraint. On-site, one hand, wants a
  *current value* not a table. Sidebar collapsed, one column, value-first.

The existing shell switches at **860 px** in `AppShell.css` and
`Sidebar.css`. At that width and below, navigation runs horizontally
above the content. The desktop top bar is hidden. At 861 px the sidebar
and top bar return. The legacy `--bp-md` value (960 px) is unused by
this switch. Preserve the shell until its own migration. The 850 px
starting point in §8.70 belongs to the new navigation.

### Filling width without the "content island"

The lonely centered column with empty gutters comes from applying a *reading*
rule (cap line length ~68ch) to content that isn't prose. Three tools, and the
skill is knowing which:

1. **Limit (max-width)** — for a single thing you *read* (article, form,
   settings). → `--measure-prose` (68ch). Wrong for dashboards.
2. **Reflow** — grids grow *column count* with width (2 garden cards → 3 → 4).
   Each card keeps its good width; the gutter fills with *more cards*, not
   stretched ones. The default answer for most screens.
3. **Adapt** — width *earns more information*: extra table columns (firmware,
   last value, uptime) appear on wide screens that were collapsed on narrow.
   Width buys density, not emptiness. Fits Mode B.

**Principle: max-width is for readability, not layout.** Cap prose; let
dashboards fill width via reflow + adapt. Dashboards intentionally have *no*
hard max-width for now — add a brake only if ultrawide testing demands it.

### Touch targets

`--touch-target-min: 44px` applies to **all** touch contexts — phone *and* large
Pi touch-LCDs (7" official display, 5–10" HDMI touchscreens). Those large LCDs
are **not a new mode**: they're the phone/greenhouse layout + the touch-target
minimum. No new breakpoint.

## Accessibility strand (cross-cutting value commitment)

FOSS means everyone can use it. Beyond `prefers-reduced-motion` (already in
`tokens.css`) and touch targets, three pillars keep "everyone" honest. Recorded
here as an explicit, value-driven work strand — not a token, and **surfaced in
the Phase 3 README/marketing, never as an in-app "we're inclusive!" banner**
(the best accessibility is unnoticed; a badge would make a quiet necessity a
show):

1. **Keyboard navigation** — everything operable without a mouse (Fleet Console,
   onboarding, danger confirmations). Visible focus states.
2. **Screen-reader semantics** — real labels on status pills and icons. A blind
   grower must *hear* "Reservoir node: warning, EC over target," not just see a
   colored dot.
3. **Contrast (WCAG AA)** — verify the locked colors, especially `--text-muted`
   and status colors on their surfaces, in **both** light and dark mode.

## Where the tokens live, and how drift is caught

The application imports `frontend/src/styles/tokens.css` in `main.tsx`.
The reference imports the same declarations through an import-only
stylesheet. A scoped root resolves its own theme even when its enclosing
document uses the opposite scheme. Do not add component-specific copies
of the palette. Local component state can still supply derived properties.

Resolve temporary colour aliases on the document and on each scoped
root. Keep legacy page typography outside that scope. For small green
labels on light canvases and tinted surfaces, use the darker approved
action shade through `--brand-garden-on-surface`. Selected wizard
options use the selection roles and primary text in either theme.

The token test checks palette values, role contrast, scale, scope and
legacy raw hex counts. Keep the historical baseline of 41 literals in the
old value file and two outside it as evidence. Report the shared palette
separately. An outside increase in any file fails. The original two
exceptions are in the legacy canvas and onboarding styles. Check spacing,
type, token purpose and computed styles during review. See the
[migration notes](../../frontend/src/design-system/README.md) for aliases.

## Parked (visual scope, deliberate)

- **Wall-display / ambient mode** — a TV on the shed wall at 3–5m read distance:
  a *fourth read-distance*, not a wide monitor. Own (much larger) type scale,
  read-only, curated (not reflowed) content, a `/wall` kiosk route. The purest
  form of "see from afar if it's on fire." Post-Alpha; strong Phase-3 marketing
  moment. (Detail in the IA parking lot.)
- **Mini SPI/I²C displays** (0.96" OLED, 2.4" ST7789) — **not a browser target**;
  driven directly by firmware/LVGL, share zero frontend code. A separate
  "physical mini-display output" feature, deliberately *outside* the web
  frontend. (Detail in the IA parking lot.)

The dividing line for both: **"does it run in a browser?"** — not screen size.
Browser-capable (laptop, phone, large touch-LCD, someday wall-TV) → the frontend
+ responsiveness. Not browser-capable (mini OLED) → a separate firmware path.

## Change log

| Version | Date | Change |
| --- | --- | --- |
| P6.1 N1 | 2026-12-22 | Owner accepted the foundations including initial theme selection before CSS, Wizard selection visibility and Journal primary action contrast. |
| P6.1 | 2026-12-21 | Shared Slate palette, theme ownership, outline focus and legacy limits. |
| v0.3 | 2026-08-12 | Recorded the canonical token location (`frontend/src/styles/tokens.css`, imported by `main.tsx`), the role-not-resemblance consumption rule, and the absence of Stylelint enforcement. Absorbed from the retired `FRONTEND_TOKEN_AUDIT.md`, whose findings were a point-in-time snapshot. |
| v0.2 | 2026-07-30 | Promoted sidebar, chart, brand-step, and focus-ring roles into the canonical domain vocabulary, with explicit purposes and light/dark values. |
| v0.1 | 2026-07-13 | Spatial token layer frozen: spacing (base-4/8), radii (12px card + nested rule), elevation (borders-for-structure/shadows-for-transience, brand-dark shadow), motion (continuity+life, capped 400ms, reduced-motion), layout (two contexts, bp-md boundary, reflow/adapt/limit, two max-widths, touch targets). Accessibility strand recorded. Wall-mode + mini-displays parked. Emitted `tokens.css`. |
