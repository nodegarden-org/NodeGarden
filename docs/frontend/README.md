# Frontend documentation

Use the contracts below for product behaviour and the
gate ledger (§7.1) (private record)
for acceptance and release status. Some contracts still describe the
candidate reviewed for a P6 package. The G6 decision (private record)
links the accepted P6 packages and records the limits of G0 and G1.
It supersedes earlier statements that G6 was open. When an approved change
revises a product contract, update this map in the same change.

For critical rules, follow the [case 28 operating restriction](LIVING_ASSESSMENT.md).
Read the retained findings (private record)
before supervised use. P7 field qualification (private record)
remains outstanding. G7 requires a separate release decision.

## Authority map

| Topic | Authority |
| --- | --- |
| Shared need for action at all levels · O01 | [Living Assessment](LIVING_ASSESSMENT.md) supersedes the page-specific verdict and OPEN eligibility clauses below |
| Overview (master) | [`OVERVIEW_CONTRACT.md`](OVERVIEW_CONTRACT.md) |
| Overview first-run / entry-state staircase | [`OVERVIEW_ENTRY_STATE_CONTRACT.md`](OVERVIEW_ENTRY_STATE_CONTRACT.md) — subordinate to the master contract |
| Garden Detail | [`GARDEN_DETAIL_CONTRACT.md`](GARDEN_DETAIL_CONTRACT.md) |
| Node Detail | [`NODE_DETAIL_CONTRACT.md`](NODE_DETAIL_CONTRACT.md) |
| Setup and onboarding | Read [First Experience](FIRST_EXPERIENCE.md) and [Onboarding](ONBOARDING_ALPHA_CONTRACT.md) with the P6.6 N1 acceptance (private record). [August hardware results](ONBOARDING_ALPHA_CONTRACT.md#20-qualification) apply to the tested build. See also [measurement-first setup](ONBOARDING_MEASUREMENT_FIRST.md). |
| Explore NodeGarden | P6.10 confirmed O05 (private record), superseding the provisional labels in [First Experience](FIRST_EXPERIENCE.md#explore-nodegarden-p610-candidate-provisional-o05) and [Overview entry §3](OVERVIEW_ENTRY_STATE_CONTRACT.md#3-demo-garden). The isolated, read-only demo leaves the installation unchanged. E1 mobile control overlap (private record) remains assigned to Beta. |
| USB installation | [Web Serial §17](../FIRMWARE_ALPHA_CONTRACT.md#17-web-serial) covers the A1 software correction and the supervised Hub-USB path. |
| Settings · Journal · Alerts · Fleet | [`SETTINGS_CONTRACT.md`](SETTINGS_CONTRACT.md) · [`JOURNAL_CONTRACT.md`](JOURNAL_CONTRACT.md) · [`ALERT_LIFECYCLE_CONTRACT.md`](ALERT_LIFECYCLE_CONTRACT.md) · [`FLEET_CONTRACT.md`](FLEET_CONTRACT.md) |
| Pages, navigation, IA | [`Frontend_Information_Architecture.md`](Frontend_Information_Architecture.md) |
| Design principles | [`nodegarden_DESIGN_PRINCIPLES_v0.1.md`](nodegarden_DESIGN_PRINCIPLES_v0.1.md) |

## Design tokens

| Artefact | Role |
| --- | --- |
| `frontend/src/styles/tokens.css` | Runtime source of truth for token **values** |
| [`DESIGN_TOKENS.md`](DESIGN_TOKENS.md) | The token **contract** — semantics and rationale |
| `docs/JSX/tokens(2).css` | Derived reference/evidence only, never runtime authority |

## Alpha design target and production boundary

The G2–G5 design decisions (private record)
build on the pinned v1.0-rc.2 UX (private record)
and design system (private record) contracts.
The A4 specimens (private record) and fixture
gallery in `frontend/reference/` document the design. Production routes
use selected [design system components](../../frontend/src/design-system/README.md).
For implementation evidence and limitations, follow the individual P6 records linked from G6.

## Frozen composition references

The frozen design artifacts live in `../JSX/` (private record), which is the
designated freeze archive. They are read, never imported.
