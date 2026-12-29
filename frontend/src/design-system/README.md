# NodeGarden Design System v2 — React foundation (P1), daily experience (P2) and first experience (P3 reference)

Status: **A5 reference components with shared P6.1 values.** Target
contracts: `ALPHA_DESIGN_SYSTEM_V2_CONTRACT.md` (private record)
and `ALPHA_UX_ARCHITECTURE_CONTRACT.md` (private record),
both v1.0-rc.2. Living authorities stay `src/styles/tokens.css` (runtime
values) and [`DESIGN_TOKENS.md`](../../../docs/frontend/DESIGN_TOKENS.md)
(semantics). No production route
imports this directory (enforced by `scripts/test-ds-v2-isolation.mjs`).

## Layout

| Path | Role | Contract IDs |
| --- | --- | --- |
| `tokens.css` | Import-only bridge to the shared `src/styles/tokens.css` palette | DS-A01, DS-F01–F04 |
| `base.css` | Scoped base: font, box sizing, one focus indicator, `sr-only` | DS-P03, DS-Q01 |
| `foundations.ts` | Theme names and container-query widths (CSS cannot read custom properties in conditions) | DS-E02, DS-Q02 |
| `DesignSystemRoot.tsx`, `context.ts` | The scope resolves its own theme and motion settings independently of the document | DS-A01, DS-F04 |
| `primitives/` | Button, IconButton, ButtonLink · TextField, NumberField, TextAreaField, SelectField · Checkbox, RadioGroup, SelectionCardGroup, SwitchField · Tabs · Disclosure, ContextHelp · Dialog, ConfirmDialog · StateNotice | DS-P01–P04, DS-C08 |
| `product/types.ts` | Typed **presentation** data. Adapters supply assessments, reasons, limits, freshness and history | UX S02–S05, DS-C07 |
| `product/presentation.ts` | Pure presentation rules: density and treatment, which instrument the data justifies, sparkline geometry with gaps, descriptive statistics | DS-C01, DS-C03 |
| `product/MeasurementCard.tsx`, `MeasurementBoard.tsx`, `Instruments.tsx`, `HistoryChart.tsx` | Living Instruments: Compact, Standard, Expanded; Expanded inside the board with focus return | DS-C01–C05, UX W04.1, W05.1 |
| `product/Assessment.tsx` | AssessmentStatus (capsule), AssessmentLine, AssessmentIcon | UX S02, DS-C07 |
| `product/ObjectViews.tsx` | ObjectCard (Garden, System, Node), VisualAnchor with Assessment Aura, TechnicalFacts, CameraCard | DS-C06–C08, UX V02 |
| `product/SchematicArt.tsx` | Schematic placeholder art from the A4.3 specimen (documented token exception); P2 adds the camera board and the Living Circuit trace | DS-A02 (final assets deferred), DS-M01 |
| `product/MeasurementBoard.tsx` (P2 extension) | Opt-in `groups`, `filters`, `compare` and a controllable `view`; Focus/Compare restore filters, scroll and opener focus. P1 defaults unchanged | UX W04.1, W05.1, W06.1, DS-C05 |
| `product/CompareChart.tsx` | Two distinct channels: shared axis for the same quantity, otherwise labelled axes (EC left, pH right); each series on its own timestamps, gaps kept | UX W06.1, DS-C05 |
| `product/livingCircuit.ts` | Living Circuit reducer and hook: explicit receipt only, no replay, coalescing, reduced-motion glow, `CIRCUIT_MS` = `--motion-circuit` | DS-M01, DS-F04 |
| `layout/AppShell.tsx` | AppShell (brand, floating dock, skip link, focus kept clear of the bottom dock), UtilityCapsule, SpatialLayout (keyed persistent anchor + board), Breadcrumbs | UX N01–N03, DS-L01–L02 |
| `layout/LivingWelcome.tsx`, `layout/useShowcase.ts` | Living Welcome v3 copy column, dot selector and showcase rotation (priority, equal dwell, pause, reduced motion) | UX W01.1–2, DS-L03, O03 |
| `layout/AttentionPanel.tsx` | Global, non-modal Attention Panel: active, last known, recently closed; no lifecycle action | UX W10C, DS-L05 |
| `product/Setup.tsx` (P3) | `GrowthAnchor` (four growth stages, droop/kink poses, decorative entry catch-up, frozen when stale), `SemanticConnection` (lines end at printed labels; role by text, icon and pattern; “done” never claims verification), `WizardSteps` (no percentage) | UX W09A.2, W09C.08–09, DS-L04, DS-M02 |
| P3 additions elsewhere | `VisualAnchor` `operation` aura (working / confirmed / unknown, task state not health); `UtilityCapsule` `mode` context indicator (Demo); growth and sensor schematic art; Welcome reasons `readings_without_limits`, `sensor_error`; tokens `--operation-aura`, `--wire-power/ground/signal` | DS-M02, DS-L01, UX W09B.2, S02 |

The reference gallery lives outside `src/` in [`../../reference/`](../../reference/)
with its deterministic fixture adapter; see "Gallery" below.

## Rules the components keep

- **No derived judgment.** Components render the supplied `AssessmentPresentation`;
  they never compare a value with a limit, roll up a parent or infer freshness.
  The canonical hub adapter supplies it in A6, the fixture adapter in P1.
- **Missing stays missing.** Waiting, overdue, hub-unavailable and
  calibration-required readings render an em dash with a named reason; a
  retained value is "Last known"; history comes only from supplied samples and a
  `null` sample is a gap that is never joined.
- **Instruments only where justified.** `encodingFor()` allows the 0–100 fill for
  relative humidity in % and a range bar only with both configured limits; pH, EC,
  soil moisture and switches never get a fictitious scale.
- **Shared behaviour is reused, not rewritten.** `SwitchField` wraps the existing
  `components/Switch` (`role="switch"`, `aria-checked`); `Dialog` *is* the existing
  `components/ModalDialog` (initial focus on Close, trap, Escape, focus return).
  v2 only restyles them inside the scope.
- **Charts.** The Expanded history uses the existing Recharts dependency. The card
  sparkline is a small SVG glyph (gaps and the latest sample), not a second chart
  stack.
- **Tokens only.** Component CSS uses roles from `tokens.css`: no raw colour, raw
  type size, legacy token name or `!important`; spacing outside the scale carries a
  visible `ds-lint-allow` reason (`scripts/test-ds-v2-tokens.mjs`).

## Token vocabulary

Existing names are reused where the meaning is unchanged (DS-E02 "no second theme
vocabulary"): `--bg-*`, `--border-*`, `--text-*`, `--brand-*`, `--space-*`,
`--radius-*`, `--motion-*`, `--touch-target-min`, `--font-sans`. New roles exist
only where the legacy set conflates meanings:

| Role family | Tokens | Why separate |
| --- | --- | --- |
| Action | `--action-bg`, `--action-hover`, `--action-text`, `--danger-fill`, `--danger-hover`, `--danger-on` | Brand green is not a button fill by default (DS-F01) |
| Assessment | `--assessment-ok`, `--assessment-attention`, `--assessment-critical`, `--assessment-not-assessed` | Not assessed ≠ technical offline (`--status-offline` conflated them) |
| Information | `--info` | A process/data role, not a fifth KISS state |
| Selection and focus | `--selection-indicator`, `--selection-bg`, `--focus-color`, `--focus-ring-width`, `--focus-ring-offset` | Selected ≠ healthy (DS-P03) |
| Data | `--data-series-1`, `--data-limit`, `--data-band`, `--data-gridline` | Series colour independent of status (DS-C03) |
| Type roles | `--font-page` … `--font-helper`, plus named Living Instruments variants | No magic numbers (DS-F02) |
| Motion | `--motion-circuit` (1100 ms candidate, reserved for P2 Living Circuit), `--motion-process`, `--motion-travel` | Event vs UI motion (DS-F04) |

## P6.1 migration · DS-E02, DS-E03

The production entry and the reference import the same values. Keep the
scoped root for comparison and for simultaneous light and dark samples.
A shared stylesheet supplies no React components, fixtures or routes.
The gallery continues to own its preferences. Keep the old 860 px sidebar
breakpoint while its screens are in use. The 850 px starting point applies
to the later shell migration.

The original 24 overlapping differences are accounted for below.
Aliases are temporary. Replace each use by intent during the route's
migration and remove the alias with its last caller. The token test
reports current legacy callers when run with `NG_TOKEN_USAGE=1`.

| Previous roles | P6.1 decision and retirement |
| --- | --- |
| Three `--bg-*`, two `--border-*`, three `--text-*` and `--brand-garden` | Apply the approved two-theme values to both roots. Preserve distinction between structural and control borders. |
| `--status-ok`, `--status-warning`, `--status-danger`, `--status-offline`, `--status-info` | Existing badges and technical status use matching assessment or info colours. Retire per badge once its domain state and text are explicit. Offline retains its own meaning. |
| `--brand-garden-strong` | Existing switches, gradients and controls use `--action-bg`. Retire as controls migrate. |
| `--ease-calm`, four UI `--motion-*` durations | Alias to `--ease-out` and adopt zero-duration reduced motion. Keep the legacy fallback for literal timings. Retire the easing alias after the last switch and control. |
| `--elevation-sm`, `--shadow-card` | Temporary production shadows for existing panels and controls. Scoped controls stay flat and their overlays use `--elevation-overlay`. Retire per panel when its depth is explicit. |
| `--font-mono` | Use one identifier stack. Verify wrapping at narrow widths. |
| `--focus-ring` | Retired. Both shadow and outline callers now use width, colour and offset, retaining focus-within on groups. |

The embedded rule dialog uses legacy `--elevation-lg`. Keep it flat in
the reference while preserving the production dialog shadow. Resolve
legacy foreground and surface aliases at each theme boundary. Check both
stylesheet load orders in mixed pages.

Older `--color-*` and `--dark-*` callers move to foreground, surface, border
or action roles with their pages. Migrate `--sidebar-*` with the shell and
`--shadow-soft` with the last legacy elevation consumer. The migration
guard checks old names as well as colour literals. Keep the original A4
specimens and P5 records intact.

Before integrating, compare the existing app and the reference in both
themes on mobile and desktop. Check both onboarding paths and entry
states, dialog focus, zoom, reduced motion and a mixed-theme screen.
Build production before rerunning isolation so all chunks are checked.
Revert the whole foundations change to roll back. No preference key is
deleted or renamed. Older clients only understand fixed light/dark
preferences and may persist the resolved colour on first load.

## Gallery and Daily Experience

```sh
cd frontend
npm run reference            # dev server: gallery http://localhost:5174/
npm run reference:daily      # dev server, opens http://localhost:5174/daily.html
npm run reference:first      # dev server, opens the P3 first experience (daily.html?journey=first)
npm run reference:build      # static build of both pages into reference/dist (ignored)
npm run reference:preview    # serves the build on http://localhost:4174/ (and /daily.html)
```

The **Daily Experience** (`reference/daily/`, P2) is the connected application:
AppShell, Living Welcome, Garden → optional System → Node, Focus/Compare, the
Attention Panel and Living Circuit over a deterministic fixture world
(`reference/daily/world.ts`, built on the P1 fixture adapter). Its reference
band (dashed, outside the product) switches the scenario, simulates reduced
motion and receipts, and links back to the gallery. Evidence and provisional
decisions: `docs/evidence/frontend/alpha-p2/` (private record).

The **First Experience** (`reference/first/`, P3) runs on the same entry with
`?journey=first`: Living Bootstrap, Welcome, the isolated demo (the P2
experience with a Demo indicator), hardware entry and discovery, Meet your node,
Select & Resolve, Guided Wiring, Review, Unified Living Apply and the handoff into
the P2 pages with a genuine first-data reward. A fixture hub (`reference/first/hub.ts`)
answers over fixture adapters, including real WiringPlanner output bound to the
hub by `hub/tests/test_alpha_p3_reference_plans.py`. Evidence and provisional
decisions: `docs/evidence/frontend/alpha-p3/` (private record).

Controls: theme, garden (Terrace, Backyard), scenario (normal, needs attention,
critical, unassessed, initial waiting, overdue, hub unavailable, calibration
required), board density, treatment (review tool), camera state, section and a
reduced-motion simulation. Every view is a URL (`?theme=dark&scenario=critical…`).

## Tests

`npm run test:ds-v2-tokens`, `test:ds-v2-components`, `test:ds-v2-isolation`,
`test:ds-v2-daily`, `test:ds-v2-first` (run in CI with the other `test:*` scripts). Browser evidence:
`scripts/ds-v2-reference-evidence.mjs` (gallery) and `scripts/ds-v2-daily-evidence.mjs`
(Daily Experience journeys) and `scripts/ds-v2-first-evidence.mjs` (First Experience
journeys T01–T12); they need a separate Playwright install and are not
CI. Results: `alpha-p1/` (private record),
`alpha-p2/` (private record),
`alpha-p3/` (private record).
