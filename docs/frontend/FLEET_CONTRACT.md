# NodeGarden — Fleet Contract

> [P6.4 route and presentation changes](Frontend_Information_Architecture.md#p64--living-home-and-details) apply to this contract. Earlier layout and route descriptions remain here for context.

> **P6.5a · Hardware Workshop candidate** · The changes in §§5, 9–10, 25,
> 29–30 and 34–36 implement the accepted P5 direction (private record).
> The earlier Alpha freeze remains the baseline for verdicts and evidence.
>
> Route: `/nodes`
>
> The Workshop consumes `GET /api/fleet` with three additive fields (§29).
>
> Scope: what the Fleet surface is responsible for, what it shows, who owns the
> Operator Verdict, how Setup and Operational Nodes are separated, and what is
> deliberately excluded.
>
> This document is the canonical product contract for Fleet work. The
> [Frontend Information Architecture](Frontend_Information_Architecture.md)
> remains authoritative for routing and navigation; the
> [Node Detail Contract](NODE_DETAIL_CONTRACT.md) remains authoritative for
> per-Node evidence, Trust, Completeness and Action Availability; the
> [Alert Lifecycle Contract](ALERT_LIFECYCLE_CONTRACT.md) remains authoritative
> for Rules and Episodes; the [Overview](OVERVIEW_CONTRACT.md) and
> [Garden Detail](GARDEN_DETAIL_CONTRACT.md) contracts remain authoritative for
> Garden Health and Completeness.

## 1. Normative language

`must`, `must not`, `only` and `remains` are normative. Examples illustrate a
rule; they never silently widen it. Descriptions of the current runtime are not
permission to preserve behaviour that conflicts with this contract.

Where this contract states a backend shape, that shape is the implemented wire
semantics. The production frontend consumes that shape without deriving a
second Fleet verdict.

## 2. Responsibility

```text
Fleet = NodeGarden's technical / Operator surface
```

Fleet is the IA's **B-usecase**. Its one question is:

> Which physical Nodes does this Hub manage, and which of them need technical
> attention or setup work?

Fleet owns:

- the active Node inventory;
- Setup state for Nodes that are not yet operational;
- the broad technical/operator state of every operational Node;
- whether a Node deviates technically;
- one concise reason for that deviation;
- the everyday technical context an operator reads without clicking;
- the seam into the canonical evidence and action surfaces.

Fleet does **not** own:

- Plant Health;
- sensor values, units, curves, thresholds or bands;
- Alert severity or Alert counts;
- Garden Health or Garden Completeness;
- technical history;
- config diffs or config editing;
- firmware artifact management;
- the onboarding wizard;
- global Settings.

Fleet is a **verdict** surface. Every deeper answer lives one layer down.

## 3. Boundaries against frozen surfaces

| Surface | Its question | What it owns | Fleet's relationship |
| --- | --- | --- | --- |
| **Overview** | Does the grower need to act now? | Garden Health, Completeness, Grower Attention | Fleet must not duplicate Plant Health or restate a Garden verdict |
| **Garden Detail** | Which system needs attention? | spatial localisation down to System and garden-wide Node | Fleet must not become a second Garden Health view |
| **Node Detail** | Why is this Node in this technical state? | evidence, exact measurement state, Trust/Completeness detail, config desired/sent/applied, runtime facts, diagnostics, technical history, per-node actions | Fleet states the verdict and the reason; Node Detail carries the proof |
| **Journal** | When did it happen? | the temporal axis | Fleet must not carry an activity feed or technical timeline |
| **Onboarding** | How does a new Node become operational? | discovery, provisioning, setup progression, config push during setup, provisioning failure recovery | Fleet exposes Setup state and routes there; it never provisions |
| **Firmware** | How do I update the fleet? | artifacts, uploads, flash, OTA workflows, rollouts | Fleet may summarise firmware deviation only |
| **Settings** | How is the Hub configured? | hub-wide configuration | Fleet links nothing new here |

The Two-Sided Attention Model is unchanged: **Grower Attention** stays spatial
(Overview → Garden Detail → Node Detail), **technical attention** lives on
Fleet. Fleet must not become a fourth Grower Attention surface, and no Fleet
reason may be derived from Plant Health.

## 4. The Fleet atom

```text
The Fleet atom is the active Node registration
representing one physical Node managed by this Hub.
```

The atom is **not** a Device, a Measurement, a Sensor, a Garden, a firmware
artifact, or a registration generation.

Registration generation remains a backend integrity boundary. It is never a
public Fleet concept, is never rendered, and is never a filter.

## 5. Page structure

Nodes and Firmware share a Hardware header. Add node opens `/onboarding`.
The header shows the Hub's operational and technical attention counts when
available. An unanswered request supplies no numbers. The attention shortcut
on Firmware opens `/nodes?attention=true`. The firmware workflows and
`?reinstall_node` retain their existing routes.

Fleet has exactly two semantic sections.

### 5.1 Setup Nodes

Active registrations where:

```text
removed_at IS NULL
AND provisioning_state IN ('discovered', 'onboarding')
```

Canonical seam: **Onboarding**. Pending registrations open the wizard for
the selected Node. A running or rejected setup opens the [read-only attempt
lookup](ONBOARDING_ALPHA_CONTRACT.md#11-state-refresh-and-duplicate-submission).
Only an explicit selection starts the lookup. Each action uses the actual
registration's Node ID.

If zero Setup Nodes exist, the entire section — heading, lede and container —
disappears. It must not persist as an empty state, a zero count, or a
placeholder.

### 5.2 Your Nodes (Operational Nodes)

Active registrations where:

```text
removed_at IS NULL
AND provisioning_state = 'provisioned'
```

Canonical seam: **Node Detail**.

These Nodes remain operational regardless of their technical state. A Node that
is stale, offline, config-rejected, in safe mode, or currently unassessable is
still an operational Node.

```text
Technical deviation never changes section membership.
```

## 6. Section invariants

1. Every active registration belongs to exactly one Fleet section.
2. Removed registrations belong to neither and never appear.
3. Exactly one of `setup` and `operator` is non-null on a Fleet item:

```text
section = setup       → setup != null,    operator == null
section = operational → operator != null, setup == null
```

4. The frontend must never derive `section` from `provisioning_state` or from
   any other field. The backend owns the classification and states it.
5. A Fleet item's `section` and its non-null verdict object must agree. A
   mismatch is a backend defect, not a frontend fallback.

## 7. Setup model

Setup is a **derived projection**. No new stored setup state is required and
none may be introduced for it.

### 7.1 Stages

```text
discovered
awaiting_configuration
config_sending
config_awaiting_confirmation
config_rejected
awaiting_placement
```

### 7.2 Exact derivation

Evaluated in order, from the existing authoritative facts
`nodes.provisioning_state`, the Config State `sync_status`, and
`nodes.garden_id`:

| # | Condition | Stage |
| --- | --- | --- |
| 1 | `provisioning_state = 'discovered'` | `discovered` |
| 2 | `provisioning_state = 'onboarding'` and `sync_status = 'rejected'` | `config_rejected` |
| 3 | `provisioning_state = 'onboarding'` and `sync_status = 'pending_ack'` | `config_awaiting_confirmation` |
| 4 | `provisioning_state = 'onboarding'` and `sync_status = 'pending_delivery'` | `config_sending` |
| 5 | `provisioning_state = 'onboarding'` and `sync_status = 'in_sync'` | `awaiting_placement` |
| 6 | `provisioning_state = 'onboarding'`, otherwise (no Config State row, or `sync_status = 'unknown'`) | `awaiting_configuration` |

The derivation is total: every Setup Node resolves to exactly one stage.

`awaiting_placement` means *the Hub's part of setup is done and the wizard's
final step is outstanding*. It covers both remaining cases and the default
detail copy must distinguish them from `placement.scope`:

```text
placement.scope = unplaced  → the Node still needs a garden
placement.scope = garden_wide | system
                            → placement exists; promotion is outstanding
```

The copy for the second case must not claim a missing garden.

### 7.3 Setup severity

```text
discovered                     → info
awaiting_configuration         → info
config_sending                 → info
config_awaiting_confirmation   → info
awaiting_placement             → info
config_rejected                → warning
```

A newly discovered Node is **not** an operational technical error and must
never be presented as one.

### 7.4 Setup carries no Operator Verdict

Setup Nodes have no `operator` object, no `needs_attention`, no
`primary_reason` and no `secondary_reasons`. Setup work is not operator
technical attention (§13).

## 8. Setup connectivity honesty

The Liveness/Connectivity verdict is maintained only for provisioned Nodes.
Therefore a Setup item:

- **may** expose `technical_context.last_contact_at`;
- **must** expose `technical_context.connectivity_status = null`.

The frontend must not label a Setup Node Online, Offline or Stale from
non-authoritative retained runtime state. This holds until the architecture
explicitly extends maintained liveness to non-provisioned registrations, which
would be a separate contract decision.

This is a rule about the Fleet wire only. It does not change the frozen Node
Detail snapshot, where `connectivity_status` keeps its four-value enum, and it
does not change `/api/nodes`.

## 9. Selected information model

The Gallery and List share one card per operational Node and the same
order, status and link. Gallery is the default. List adds the System or
garden-wide placement, running firmware, power, contact and confirmed
board label. Show missing facts as unavailable. Report a battery percentage
only if the Hub provides one. The status ring and text reflect the primary
reason and its severity, with the count of additional reasons. Setup uses
separate continuation panels for pending, running and rejected work.

The browser stores the layout under `nodegarden.hardware.layout`. When storage
is blocked the selection still works during the visit. Switching layouts
preserves the visible anchor, focus and filters. Only visible cards take
part in the 280 ms transition. Reduced motion skips it.

## 10. Normal technical state

A normal operational Node must not require product copy such as:

```text
Operational · Healthy · Reliable · Complete · In sync
```

The canonical backend representation of a normal Node is:

```text
operator.needs_attention  = false
operator.primary_reason   = null
operator.secondary_reasons = []
```

The card shows **Connected** with a check only when the Hub also reports
`connectivity_status = online`. Otherwise the neutral label is **No reported
deviation**. Neither label assesses plants, measurement quality or the Garden.
A historical snapshot uses a neutral history symbol and a single **Last known**
prefix for each status.

The load-bearing invariant:

```text
primary_reason = null
  means  assessed, and no technical deviation worth showing
  never  not assessed
```

Not-assessed is itself a reason (`assessment_unavailable`,
`applied_coverage_unknown`, `connectivity_unknown`), never an absence.

## 11. Operator Verdict

The Operator Verdict is backend-owned. Its conceptual shape:

```text
operator:
  needs_attention: boolean
  primary_reason: Reason | null
  secondary_reasons: Reason[]
```

No frontend logic may derive:

- `needs_attention`;
- the primary reason;
- reason priority or ordering;
- severity;
- the issue count

from raw Fleet fields, from connectivity, from config state, from firmware
versions, or from anything else in the response.

`secondary_reasons` never repeats `primary_reason`.

### 11.1 Reason model

```text
Reason:
  code           stable semantic authority
  severity       backend-owned technical severity
  title          Alpha default copy
  detail         Alpha default short copy
  count          optional structured count | null
  evidence_tab   canonical Node Detail evidence destination | null
```

`code` is the semantic authority. `title` and `detail` are Alpha default copy
and fallback strings; the frontend must never use them as logic keys, identity
keys or switch discriminators. Later localisation works from `code`.

`count` is a structured integer where the reason legitimately counts something
(for example how many expected measurements are unavailable). It is `null`
otherwise and is never reconstructed from copy.

### 11.2 Reason copy versus structured facts

```text
Backend Reason      → semantic meaning
Technical context   → the structured fact (timestamps, values)
Frontend            → relative-time presentation
```

Reason `title` and `detail` must not duplicate dynamic relative-time
presentation that a structured timestamp on the same Fleet item already
represents. `last_contact_at` is the timestamp authority (§29.2) and the
frontend formats it — *Seen just now*, *Seen 7 min ago*, *Last seen 24 min
ago*. Embedding that formatting in backend copy would create two presentation
authorities, copy that silently goes stale between refetches, and a
time-formatting and localisation responsibility the backend should not carry.

This bans dynamic relative-time formatting, **not** concrete values. A reason
may state the values that *are* the reason:

```text
Firmware outdated
Running 0.7.1 · Hub artifact 0.8.0
```

The Hub owns the comparison. The running version can also appear separately
as the List fact from §29.2.

## 12. Operator severity vocabulary

Fleet uses its own technical/operator severity, separate from Alert/Grower
semantics:

```text
info | warning | error
```

There is no `critical` and no `none`. Severity exists **only on a Reason**;
there is no node-level severity field.

Alert severity (`info | warning | error | critical`) is a different vocabulary
belonging to the Alert Lifecycle Contract. The two must not be conceptually
merged, and Alert severity never contributes to a Fleet reason.

Presentation mapping stays frontend-owned. For example:

```text
error   → danger tone
warning → warning tone
info    → neutral / informational tone
```

The backend never emits CSS classes, tone names or colour names.

## 13. Needs-attention authority

```text
operator.needs_attention: boolean
```

This boolean is the authoritative predicate for:

- the **Needs attention** filter;
- the **Needs attention** count;
- every Fleet technical-attention semantic.

The frontend must not infer it from `primary_reason != null`, from severity, or
from a reason code. This matters because informational reasons are visible
without requiring operator attention — a Node with `firmware_outdated` shows a
reason and is **not** in the needs-attention set.

## 14. Frozen product decisions

| Decision | Visible | Severity | Needs attention | Reason code |
| --- | --- | --- | --- | --- |
| Firmware outdated | yes | `info` | **no** | `firmware_outdated` |
| Contact stale | yes | `warning` | **yes** | `contact_stale` |
| Assessment unavailable | yes | `warning` | **yes** | `assessment_unavailable` |
| Awaiting first readings | yes | `info` | **no** | `awaiting_first_readings` |

**Firmware outdated.** A real maintenance deviation, but OTA is not executable
in Alpha (§23). Uploading one new artifact must not suddenly mark the whole
fleet as needing immediate attention.

**Contact stale.** Stale remains distinct from Offline and must never be
collapsed into it.

**Assessment unavailable.** The copy must make clear that *NodeGarden's
assessment* is degraded. It must not imply the Node itself is necessarily
broken.

**Awaiting first readings.** A truthful post-provisioning transitional state. It
must not be converted into `expected_measurements_unavailable` until readings
previously existed or another concrete failure is known (§21).

**Secondary reasons.** The backend returns `secondary_reasons[]` as full
Reason objects of the same shape. The Alpha UI may initially render only
`+N additional issues`, but the ranking and the list remain backend-owned and
the data must be complete regardless of what the UI currently draws.

## 15. Primary-reason selection

```text
1. severity band          error > warning > info
2. fixed reason priority  the rank table in §16
3. reason code            deterministic final tiebreak
```

The same backend state must always yield the same `primary_reason` and the same
ordered `secondary_reasons`. The frontend never ranks.

## 16. Priority order

| Rank | Reason | Severity |
| --- | --- | --- |
| 1 | `safe_mode` | error |
| 2 | `no_contact` | error |
| 3 | `all_measurements_failed` | error |
| 4 | `config_rejected` | error |
| 5 | `contact_stale` | warning |
| 6 | `applied_coverage_unknown` | warning |
| 7 | `expected_measurements_unavailable` | warning |
| 8 | `assessment_unavailable` | warning |
| 9 | `connectivity_unknown` | info |
| 10 | `awaiting_first_readings` | info |
| 11 | `firmware_unknown` | info |
| 12 | `firmware_outdated` | info |

### 16.1 The freshness exception

One explicit, narrow exception:

```text
If connectivity_status = offline,
  no_contact outranks retained runtime-state reasons such as safe_mode.
```

Contact loss is the current technical truth; a retained runtime observation may
be arbitrarily stale. Therefore:

```text
online or stale Node reporting Safe Mode
  → safe_mode may be primary

offline Node with retained Safe Mode
  → no_contact becomes primary
  → safe_mode becomes the first secondary reason
```

This exception applies only to `no_contact` versus retained runtime-state
reasons. It must not be generalised into arbitrary observed-at scoring, a
freshness-weighted ranking, or a general staleness discount across the
taxonomy. Outside this rule the rank table in §16 is absolute.

### 16.2 Config versus contact

For a Node that is simultaneously offline and config-rejected:

```text
primary   → no_contact
secondary → config_rejected
```

A corrected config cannot currently be delivered while the Node has no contact,
so contact loss is the actionable truth. The config rejection stays visible as
secondary technical evidence and is never dropped.

## 17. Alpha reason taxonomy

Only reasons grounded in current runtime facts or frozen upstream semantics are
part of Alpha. The evidence destinations are semantic (§25), not routes.

### 17.1 Error

| Reason | Producer / source | Eligibility | Needs attention | Default title | Default detail | Evidence | Rank |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `safe_mode` | `node_runtime_state.runtime_mode = 'safe_mode'` (firmware-reported) | operational Node whose current runtime mode is safe mode | yes | Safe mode | Running with limited operation until it is cleared. | `node-info` | 1 |
| `no_contact` | Hub liveness `connectivity_status = 'offline'` | operational Node, offline | yes | No contact | see §20 for the two truthful variants | `node-info` | 2 |
| `all_measurements_failed` | Applied Inventory states, coverage known | `expected_count > 0` and `failed_count = expected_count` | yes | All readings failed | No expected reading could be obtained. | `readings` | 3 |
| `config_rejected` | Config State `sync_status = 'rejected'` | operational Node with a rejected desired revision | yes | Config rejected | The Node refused the last configuration it was sent. | `config` | 4 |

`all_measurements_failed` must never be produced by vacuous truth: an empty
expected set (`expected_count = 0`) can never satisfy it.

### 17.2 Warning

| Reason | Producer / source | Eligibility | Needs attention | Default title | Default detail | Evidence | Rank |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `contact_stale` | Hub liveness `connectivity_status = 'stale'` | operational Node, stale | yes | Contact stale | Expected contact has not arrived. | `node-info` | 5 |
| `applied_coverage_unknown` | Applied Revision / coverage projection | coverage cannot be established for this Node | yes | Expected readings unknown | NodeGarden cannot determine what this Node should be reporting. | `config` | 6 |
| `expected_measurements_unavailable` | Applied Inventory states, coverage known | coverage known; at least one expected measurement is either **stale after reporting or after a proven first deadline** or **failed**; `all_measurements_failed` does not apply | yes | Expected readings unavailable | {count} expected readings are not currently available. | `readings` | 7 |
| `assessment_unavailable` | telemetry read failure for this evaluation | coverage known, `expected_count > 0`, and measurement-derived assessment could not be evaluated for this Node | yes | Assessment unavailable | NodeGarden cannot assess this Node's readings right now. | `readings` | 8 |

`assessment_unavailable` applies only to Operational Nodes whose expected
measurement assessment actually requires the unavailable telemetry source. A
Node with known coverage and `expected_count = 0` does not receive this reason
solely because Influx is unavailable. If applied coverage cannot be
established, `applied_coverage_unknown` remains the more fundamental truth and
`assessment_unavailable` is not added.

`expected_measurements_unavailable` is produced only by concrete technical
availability deviation. Its contributing set is exactly:

```text
state = failed
+ state = stale AND (has_reported = true OR first_reading = overdue)
```

A generic measurement state of `unknown` is **not** sufficient evidence that an
expected measurement has failed or become unavailable. It must not produce this
reason, must not contribute to its `count`, and must not be replaced by a
generic `measurement_unknown` Fleet reason (§18). A future backend-owned
*concrete* technical cause may earn its own Fleet reason; until then, Fleet
stays silent about it and the composer must never reinterpret generic `unknown`.

`Reason.count` for this reason is the size of the contributing set above. It
excludes `unknown` measurements. Before first success the Hub must have
evidence of an error or an overdue first reading to include a channel.

Worked cases:

| Expected measurement states | Result |
| --- | --- |
| `ph` stale (`has_reported`), `ec` ok, `temp` ok | `expected_measurements_unavailable`, `count = 1` |
| `ph` failed, `ec` ok, `temp` unknown | `expected_measurements_unavailable`, `count = 1` — the unknown does not raise the count |
| `ph` failed, `ec` failed, `expected_count = 2` | `all_measurements_failed` — never `expected_measurements_unavailable` |
| every expected measurement represented as `unknown` because a concrete state such as Safe Mode already explains the situation | no `expected_measurements_unavailable`; the concrete reason (`safe_mode`) remains the Fleet truth |

### 17.3 Info

| Reason | Producer / source | Eligibility | Needs attention | Default title | Default detail | Evidence | Rank |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `connectivity_unknown` | Hub liveness `connectivity_status = 'unknown'` | operational Node whose liveness cannot be determined | no | Connectivity unknown | NodeGarden cannot currently tell whether this Node is reachable. | `node-info` | 9 |
| `awaiting_first_readings` | Applied Inventory, coverage known | a reading has never arrived and no current failure or proven overdue channel takes priority | no | Awaiting first readings | Set up — waiting for the first reading. | `readings` | 10 |
| `firmware_unknown` | firmware manifest + `node_runtime_state.fw_version` | a Hub artifact exists and the Node's running firmware version is unknown | no | Firmware unknown | NodeGarden does not know which firmware this Node is running. | `node-info` | 11 |
| `firmware_outdated` | firmware manifest + `node_runtime_state.fw_version` / `fw_build_hash` | a Hub artifact exists and the known running version or build hash differs from it | no | Firmware outdated | Running {running} · Hub artifact {artifact}. | `node-info` | 12 |

### 17.4 Mutual exclusion

These rules are normative and prevent contradictory claims:

- Connectivity produces **at most one** reason. `online` produces none;
  `stale`, `offline` and `unknown` produce exactly `contact_stale`,
  `no_contact` and `connectivity_unknown` respectively.
- Firmware produces **at most one** reason. With no uploaded Hub artifact it
  produces none.
- `applied_coverage_unknown` **suppresses** `all_measurements_failed`,
  `expected_measurements_unavailable` and `awaiting_first_readings`. A Node
  whose expected coverage is unknown must not simultaneously claim what is
  missing from it.
- `assessment_unavailable` **suppresses** every measurement-derived reason for
  that Node, for the same reason.
- `all_measurements_failed` and `expected_measurements_unavailable` are
  mutually exclusive; total failure is the stronger, more specific claim.
- A generic measurement state of **`unknown` alone never produces**
  `expected_measurements_unavailable`, and no replacement generic
  measurement-unknown reason exists:

```text
generic measurement unknown  ≠  expected_measurements_unavailable
```

  This holds however the `unknown` arose. In particular, where the assessment
  evaluation already represents expected measurements as `unknown` because a
  concrete state such as Safe Mode governs the Node, Fleet must not manufacture
  a synthetic missing-reading secondary reason out of that normalisation. The
  concrete reason stays the Fleet truth. This is a requirement on the emitted
  output only; it introduces no new Safe-Mode suppression architecture where the
  upstream evaluation already produces the correct result.

## 18. Excluded Alpha reasons

| Excluded reason | Why |
| --- | --- |
| `battery_low` | No firmware producer, no backend-owned threshold, no hysteresis contract. `battery_percent` is a value, not a verdict (§19). |
| `config_pending` | `pending_delivery` and `pending_ack` are normal transient lifecycle states. Surfacing them turns Fleet into config noise (§24). |
| `config_unknown` | Unreachable after proper promotion in the current lifecycle; surfacing it would advertise an impossible state. |
| `board_incompatible` | The firmware manifest carries no target authority, so compatibility is not derivable (§27). |
| `update_pending` | No OTA command lifecycle exists (§23). |
| `update_failed` | No OTA command lifecycle exists (§23). |
| `update_stuck` | No OTA command lifecycle exists (§23). |
| `trust_degraded` | Generic; Fleet emits the concrete technical reason instead (§26). |
| `completeness_partial` | Generic; Fleet emits the concrete technical reason instead (§26). |
| plant-health reasons | Plant Health belongs to Overview/Garden Detail/Node Detail. Alert severity never contributes to a Fleet reason (§2, §12). |

Fleet reason codes are their own namespace. They must not be confused with the
Node Detail Action Availability reason `low_battery`, with the OTA command
`ack_reason` `battery_low`, or with the Node Detail assessment codes
`node_offline` / `node_stale` — Fleet's operator-facing equivalents are
`no_contact` and `contact_stale`, derived from the same canonical Hub liveness
fact.

## 19. Battery

```text
technical_context.power_policy: wired | battery | backup | null
technical_context.battery_percent: number | null
```

The shape is future-ready. The producer is not: current firmware does not emit
`battery_percent`, `battery_voltage` or `usb_present` at all, so the field is
`null` for every Node today.

Therefore the production Fleet:

- renders `battery_percent` **only when actually present**;
- must never render `0%`, `—%`, `unknown battery`, an empty gauge, or any other
  fabricated placeholder.

### 19.1 No battery-low verdict

```text
battery_low is NOT an Alpha Fleet reason.
```

`battery_percent` is **a value**, not **a verdict**. A future Battery
workstream may introduce backend-owned threshold and hysteresis semantics and
only then introduce `battery_low` — as an additional Reason, without changing
the Fleet row architecture or this contract's verdict shape.

## 20. Power and sleep honesty

Fleet reuses the frozen Node Detail semantics unchanged:

```text
technical_context.expected_contact:
  sleep_schedule: expected | not_expected | unknown
  sleep_phase:    awake | sleeping | unknown
```

Current truth with current firmware:

| Operating state | `sleep_schedule` | `sleep_phase` |
| --- | --- | --- |
| wired, continuous | `not_expected` | `awake` where reported |
| battery or backup | `unknown` | `unknown` |

```text
"Sleeping as expected" may only be stated when sleep_phase = sleeping.
```

It must never be inferred from `power_policy = battery`, from
`sleep_schedule = expected`, or from elapsed time since last contact.

### 20.1 No-contact copy

The `no_contact` detail must stay truthful about what the Hub actually expects:

```text
sleep_schedule = not_expected
  → "Expected continuous connection"

sleep_schedule = unknown
  → "Has not checked in — reporting schedule unknown"
```

The second variant must not imply continuous contact, and Fleet must never
pretend a battery Node is expected to be asleep.

## 21. Measurement and evidence semantics

Measurement-derived Fleet reasons are **technical availability and evidence**
reasons. They are never Plant Health.

Allowed:

```text
all_measurements_failed
expected_measurements_unavailable
awaiting_first_readings
applied_coverage_unknown
```

Never used as, or folded into, a Fleet reason:

```text
pH warning · EC warning · temperature rule severity · Alert Episode severity
```

### 21.1 Awaiting first readings versus unavailable

The distinction is exact:

| Situation | Reason | Severity | Needs attention |
| --- | --- | --- | --- |
| no first report and a proven first deadline has passed | `expected_measurements_unavailable` | warning | yes |
| no first report, no proof of failure or overdue monitoring | `awaiting_first_readings` | info | no |
| an expected measurement reported before and is now `stale` | `expected_measurements_unavailable` | warning | yes |
| **some** expected measurements are `failed` | `expected_measurements_unavailable` | warning | yes |
| **all** expected measurements are `failed` (`expected_count > 0` and `failed_count = expected_count`) | `all_measurements_failed` | error | yes |
| an expected measurement is `unknown` | no measurement-derived reason | — | — |

This prevents a freshly provisioned Node from immediately looking broken, and it
keeps a deliberate `unknown` from being reported as a technical failure.

`failed` is concrete evidence in its own right and does not require
`has_reported = true`: a sensor that fails on its very first read is a read
failure. After a confirmed application the existing Liveness threshold
can also establish a missed first reading. See [O01](LIVING_ASSESSMENT.md).
Fleet continues to describe technical availability separately from the
action verdict. A firmware offer can have a Fleet reason of its own.

### 21.2 Applied coverage unknown

When the backend cannot determine expected measurement coverage for a Node it
emits `applied_coverage_unknown` (warning, needs attention). It suppresses every
measurement-derived claim that depends on knowing what is expected (§17.4).
Fleet must not simultaneously claim `expected_measurements_unavailable` while
admitting it does not know what is expected.

## 22. Safe Mode

Safe Mode semantics are frozen even though current firmware does not yet
produce them.

```text
safe_mode → severity error → needs_attention true
```

Fleet shows the label and one concise consequence. Node Detail owns
`safe_mode_reason_code`, `safe_mode_entered_at`, the diagnostic explanation and
recovery guidance.

Boot counters, watchdog resets and I²C reset counts must never become Fleet
reasons. They are Node Detail diagnostics.

The absence of a runtime producer is an implementation/runtime limitation and is
recorded as such (§27); it is not hidden, and it is not a contract gap.

## 23. Firmware and OTA

Fleet freezes exactly two firmware reasons.

**`firmware_unknown`** — a Hub artifact exists **and** the Node's firmware
version is unknown. Severity `info`, needs attention **no**.

**`firmware_outdated`** — a Hub artifact exists **and** the known running
version or build hash differs from the artifact. Severity `info`, needs
attention **no**.

With no uploaded Hub artifact, Fleet emits **no** firmware reason at all.

`evidence.firmware_artifact = absent` means that no Hub firmware artifact
exists. If artifact files are present but the required manifest cannot be
read, parsed or validated, that is a local storage-integrity failure: the Fleet
request fails rather than publishing the false claim `absent`.

The current runtime's `is_current = false` conflates "different version" with
"version not reported". Fleet must not label all such cases outdated; the split
into `firmware_unknown` and `firmware_outdated` is precisely that correction.

### 23.1 OTA exclusion

The current non-functional OTA shell must not be frozen as Fleet semantics.
Fleet introduces no `update_pending`, `update_failed` or `update_stuck` until an
actual OTA command lifecycle exists. The Firmware page remains the owner of
artifacts, rollouts and update state.

## 24. Config semantics

Operational behaviour:

| `sync_status` | Fleet behaviour |
| --- | --- |
| `in_sync` | silent |
| `pending_delivery` | silent |
| `pending_ack` | silent |
| `rejected` | `config_rejected`, error, needs attention |
| `unknown` | silent — unreachable after proper promotion in the current lifecycle |

Transient config states are not Fleet noise. Setup uses the same states
separately and for a different purpose: to derive the Setup stage (§7).

## 25. Evidence destination

```text
evidence_tab: readings | config | node-info | null
```

This is **not** a frontend route and must never be returned as one. It is
semantic guidance naming the canonical Node Detail evidence area for a reason.
The frontend owns route and tab mapping, and remains bound by the Node Detail
Contract's tab availability rules — an evidence hint never forces an unavailable
tab open.

The primary reason selects the destination. `readings` and `config` request
the corresponding Node Detail tab. `node-info`, an absent hint and a quiet
card open Overview, which carries connection and power. Node Detail checks
the current registration before normalising an absent tab, including a
camera without measurement channels.

## 26. Trust and Completeness projection

Fleet never emits a generic verdict:

```text
Trust degraded · Completeness partial
```

Where the Trust or Completeness assessment detects an actionable technical
condition, Fleet emits the concrete user-facing technical reason instead:

```text
Node offline                → No contact
sensor read failures        → Expected readings unavailable / All readings failed
safe mode                   → Safe mode
coverage not provable       → Expected readings unknown
```

The projection is deliberately lossy in one direction: Node Detail Completeness
counts a `stale`, `failed`, `unknown` or never-reported expected measurement as
`incomplete`, but Fleet only speaks where the condition is concrete and
actionable. A Node whose Completeness is `incomplete` solely because of
`unknown` measurements therefore carries **no** Fleet measurement reason (§17.2,
§17.4). That is not a Fleet gap — Node Detail remains the surface that shows
incomplete evidence in full, and a deliberate `unknown` (for example the outputs
of a device during an active calibration session) must not be reported to the
operator as a technical failure.

Trust and Completeness remain backend-owned Node Detail evidence abstractions,
with their own frozen public statuses. Fleet's concrete reasons must not rewrite
or shadow them, and the two vocabularies must not be presented as one axis.

## 27. Current runtime limitations

These are implementation realities, not contract gaps, and they do not block the
freeze:

| Area | State |
| --- | --- |
| Battery | Hub schema and public shape ready; firmware producer not implemented — `battery_percent` is null for every Node today. |
| Safe Mode | Hub schema and semantics exist; firmware producer not implemented — `runtime_mode` is always `continuous`. |
| OTA | API shell exists; OTA apply is not supported and eligibility is projected `firmware_not_supported`. |
| Firmware target compatibility | Not derivable — the manifest carries no target/board authority. |
| Sleep scheduler | No firmware deep-sleep scheduler, so `sleep_schedule` is `not_expected` for wired and `unknown` for battery/backup. |

## 28. Placement vocabulary

```text
placement.scope: system | garden_wide | unplaced
```

| Value | Meaning |
| --- | --- |
| `system` | assigned to a garden **and** a system |
| `garden_wide` | assigned to a garden, no system |
| `unplaced` | no garden — **Setup only** |

The word `unassigned` must not appear in the Fleet contract, in the Fleet wire,
or in Fleet UI copy. This matches the frozen Garden Detail rule that garden-wide
Nodes are never marked `Unassigned`.

An operational Node can only be `system` or `garden_wide`; the schema already
guarantees this (`provisioned` requires a garden). No operational Node may ever
be `unplaced`.

## 29. Public shapes

All shapes below are **implemented backend semantics**.
Nullable means JSON `null`, never an omitted key.

### 29.1 Identity

```text
identity:
  display_name: string | null      the user-given name
  fallback_label: string           stable, always present, node-id derived
  hardware_label: string | null    Setup items only; null for operational items
  board_identity_source: reported | manual | unknown
  board_profile_id: string | null
```

`fallback_label` is backend-owned and derived from stable identity. It is never
a fabricated friendly name and never a board marketing name.

A specific illustration requires a known catalog profile and a source of
`reported` or `manual`. The Hub returns a null profile for unconfirmed
identity. Older Hubs may omit both fields. Use the generic board in that
case, on missing provenance or for unknown profiles. Names, legacy labels
and artwork confer no capabilities.

### 29.2 Technical context

```text
technical_context:
  fw_version: string | null
  power_policy: wired | battery | backup | null
  battery_percent: number | null
  last_contact_at: timestamp | null
  connectivity_status: online | stale | offline | unknown | null
  expected_contact:
    sleep_schedule: expected | not_expected | unknown
    sleep_phase: awake | sleeping | unknown
```

`connectivity_status` is `null` only for Setup items (§8).

The existing runtime join provides `fw_version` for the current registration.
A missing version, including an omitted field from an older Hub, displays as
**Not reported**. Contact times use the response's `generated_at` as their
clock, including when showing history.

`last_contact_at` is the **timestamp authority** for the row. It is delivered as
a structured timestamp and the frontend owns its relative-time presentation; no
Reason may restate it as formatted copy (§11.2). The two zones therefore divide
cleanly:

```text
TECHNICAL CONTEXT             DEVIATION / REASON

Wired                         Contact stale
Last seen 7 min ago           Expected contact has not arrived.
```

Explicitly **not** in the Fleet technical context:

```text
RSSI · IP · MAC · battery_voltage · usb_present · offline_since
boot reason · heap · reconnect counters · capability list
```

Those belong to Node Detail and Node Info.

### 29.3 Item

```text
item:
  node_id: string
  section: setup | operational
  identity: Identity
  placement: Placement
  technical_context: TechnicalContext
  setup: Setup | null
  operator: Operator | null
```

```text
setup:
  stage: SetupStage
  severity: info | warning
  title: string
  detail: string
```

```text
operator:
  needs_attention: boolean
  primary_reason: Reason | null
  secondary_reasons: Reason[]
```

### 29.4 Response

```text
generated_at: timestamp
evidence:
  measurements: available | unavailable
  firmware_artifact: present | absent
counts:
  setup: integer
  operational: integer
  needs_attention: integer
items: Item[]
```

`generated_at` is only the time the Hub produced this evaluation. It is never
last contact, reading freshness, or observation freshness.

**One `items` array.** The response must not return two unrelated schemas as
`setup_nodes[]` and `operational_nodes[]`. Section classification is semantic
lifecycle knowledge and belongs to the backend; the frontend may group items
visually by `section`.

### 29.5 Counts

The three counts are backend-owned and sufficient for the selected Fleet.

`counts.needs_attention` **must** be produced by the same backend predicate as
`operator.needs_attention` and as `?attention=true`. The frontend must never
recount from reasons, from severity, or from rendered rows.

## 30. Dedicated endpoint

```text
GET /api/fleet          — implemented backend read model
```

`GET /api/nodes` must **not** be extended to carry Fleet semantics.

`/api/nodes` is a cheap shared inventory endpoint used by several unrelated
surfaces (Garden Detail node disclosure, onboarding context, camera
eligibility). Fleet needs operator semantics, batched measurement evidence,
firmware artifact comparison and reason ranking. Those must not alter the cost
or failure profile of `/api/nodes`.

### 30.1 Needs-attention filtering

```text
GET /api/fleet?attention=true
```

Expected behaviour: the response contains the operational items with
`operator.needs_attention = true`, and no Setup items.

Setup work is separate from operator technical attention and must not be
silently merged into it. Setup stays represented through its own section on the
unfiltered Fleet. `counts` on a filtered response describe the same Hub-wide
totals as the unfiltered response, so the filter's own count never depends on
what is currently rendered.

### 30.2 Search and filter scope

| Filter | Ownership |
| --- | --- |
| Search | frontend presentation filter over the loaded Fleet list is acceptable for Alpha |
| Garden / System | frontend or endpoint filtering; not core verdict authority |
| Needs attention | **must** be backend-owned |

Search matches display name, fallback label, Garden and System. The Garden
filter compares IDs. Clear filters removes the search, Garden and attention
constraints. Switching modes or returning from a detail retains the view.
There are no saved filter presets.

### 30.3 Stable sorting

The Hub supplies the default order within each section.

```text
1. display_name, case-insensitive ascending
2. unnamed Nodes after named Nodes
3. node_id as the final deterministic tiebreak
```

Fleet must never sort by severity automatically. A status change must not move a
row. **Positional memory is a product requirement**, consistent with the frozen
Overview garden-card and Node Detail reading-order rules.

Placement is an optional stable sort over operational Nodes. Grouping is
independent of sort. Garden and System groups use IDs even when labels
coincide. Technical groups use the Hub's attention flag, then presence of a
primary reason. A new Node joins its first reported group. Later status changes
update the card in place and offer **Regroup**. Only that action refreshes
the held grouping. The server's attention filter still changes membership.

## 31. Query-performance invariant

This invariant is critical and is a first-class part of the contract.

```text
The Fleet read model MUST be O(1) in backend query count
with respect to node count.
```

Forbidden:

- per-node `build_node_assessment()`;
- per-node Influx queries;
- per-node OTA/firmware queries;
- per-node measurement inventory calls.

Expected architecture:

```text
batched SQLite reads
+ one batched latest-measurement Influx query
+ one firmware manifest read
+ O(N) in-memory composition
```

The query count must stay approximately constant for 1, 5, 30 and 100 Nodes.
This will require a structural regression test at implementation time; the
existing fleet-wide `build_expected_measurement_inventory` batching is the
intended basis, not a per-node loop over the Node Detail assessment.

## 32. Telemetry degradation

Fleet is inventory plus operator state, **not** a telemetry rollup.

```text
Fleet must remain HTTP 200 wherever identity, placement, runtime,
config and firmware facts are still readable.
```

Fleet must not depend on Influx for identity, placement, last contact,
connectivity, config, firmware, or power/runtime facts. If Influx fails, those
facts remain visible and the whole inventory must not disappear.

Per affected operational Node:

```text
assessment_unavailable · warning · needs_attention true
```

For Alpha, *affected* means that applied coverage is known and
`expected_count > 0`. An Operational Node with known coverage and
`expected_count = 0` receives no measurement-assessment warning solely because
Influx is unavailable. Where applied coverage is unknown, Fleet emits
`applied_coverage_unknown` without also adding `assessment_unavailable`.

SQLite- and file-derived reasons remain valid, are still emitted, and are still
ranked normally alongside the degradation reason.

## 33. Current-generation invariant

All Fleet facts must apply to the **current active registration generation**.

Fleet must never mix in a previous generation's runtime state, config state,
sensor errors or measurement state. Removed generations and historical
identities remain excluded from the Fleet inventory entirely.

Generation stays a backend integrity boundary and is never public (§4).

## 34. Realtime

Fleet must reconcile after:

```text
node_discovered
node_provisioned
node_updated
node_removed
node_connectivity_changed
node_runtime_changed
config_sync_changed
```

and after topology changes:

```text
garden_updated
system_updated
system_removed
```

and after the Hub-wide firmware artifact changes:

```text
firmware_artifact_changed
```

REST reconciliation remains canonical; WebSocket events invalidate, they never
patch a Fleet verdict, and they never carry a second verdict computation.

### 34.1 Implementation status

- The frontend owns the stable Fleet query-key family `["fleet", "list"]`. Every
  node lifecycle/state event and topology event listed above invalidates that
  family. In particular, the former `node_runtime_changed` invalidation gap is
  resolved without changing its existing Node Detail invalidation.
- A successful canonical firmware upload or replacement emits exactly one
  `firmware_artifact_changed` event on the global `nodes` channel. The payload
  contains only artifact identity (`version`, `build_hash`); Fleet invalidates
  and refetches REST rather than comparing payload fields locally. Failed
  validation or storage writes emit no change event.
- The Production `NodeInventoryPage` mounts the canonical Fleet query, consumes
  `GET /api/fleet` and `?attention=true`, and subscribes to the low-volume
  `nodes` channel. Event handling invalidates the complete Fleet list family;
  the page never patches row verdicts locally and reconnect uses the shared
  all-active-query reconciliation.
- Nodes and Firmware share global counts and the `nodes` channel. The shell
  handles `gardens`. No card issues a detail query or subscribes to a
  measurement channel.
- Filter keys have separate caches. On entry or filter change a cached list
  stays historical pending confirmation. Only previously confirmed global
  counts can carry across tabs on an uninterrupted connection. Invalidation,
  connection loss and cancellation of obsolete reads precede reconciliation.
  A failed refresh retains the last list for that filter, marks it historical
  and offers a retry. On reconnect the new REST response must confirm the list.
- A measurement store outage reported in a successful response preserves
  the SQLite facts and the Hub's reasons. A failed request without prior data
  displays an unavailable view. Only a confirmed empty installation invites
  the first setup.

`garden_removed` is deliberately not a Fleet invalidation event: the backend
rejects Garden deletion while any active Node remains assigned, so a successful
removal cannot change a Fleet item's placement or name. `system_removed` does
change assigned Nodes to garden-wide placement and therefore remains required.

### 34.2 Measurement-event freshness tradeoff

```text
Fleet does NOT subscribe to one data:{node_id} channel per Node.
```

Measurement-derived reasons may refresh on the next Fleet REST reconciliation
rather than on every raw reading. This is deliberate: N subscriptions for a
fleet-wide surface is the wrong cost profile, and Node Detail already owns live
measurement evidence.

## 35. Design prototype status

The accepted Gallery and List supersede the earlier structured row prototype.
The production implementation shares the Hardware card and ring with the
design system and uses P6.4 board illustrations. Reference tooling stays
outside the production dependency graph.

The prototypes under `frontend/prototypes/` are design artifacts only. No
prototype JSX, screenshot, grid geometry or pixel measurement is normative, and
none of it may be adopted into the runtime as-is.

## 36. Alpha exclusions

Out of scope, and not gaps:

```text
Plant Health · Alert counts · sensor values or charts
raw diagnostics · IP / MAC / RSSI / heap
technical history · timeline or activity feed
bulk actions · multi-select · fleet OTA rollout management
saved views · enterprise filtering
a Battery-low verdict before threshold authority exists
capability-heavy rows · inferred board identities
System Detail · a global Alerts surface
```

## 37. Future-compatible, not Alpha requirements

```text
battery_percent becoming populated
battery_low once a backend-owned threshold exists
expected-asleep / sleeping semantics once a firmware scheduler exists
a Safe Mode producer
an OTA / update lifecycle
firmware target compatibility
pagination for larger fleets
Pro multi-garden fleet management
```

None of these is an Alpha requirement, and none may be anticipated through
fixtures, local fields or frontend heuristics.

## 38. Implementation sequence

```text
1. batched GET /api/fleet backend
2. contract tests and the query-count regression test
3. realtime invalidation (nodes channel + firmware artifact event)
4. production Fleet frontend using the Workshop cards
5. browser acceptance
```

## 39. Frozen invariants

The Fleet implementation is not contract-complete unless all of these hold:

1. every active registration appears in exactly one section, and removed
   registrations appear in neither;
2. exactly one of `setup` and `operator` is non-null per item, and it agrees
   with `section`;
3. the frontend derives neither section, nor `needs_attention`, nor reason
   ranking, nor severity;
4. `primary_reason = null` means assessed-and-quiet, never not-assessed;
5. a normal operational Node renders no deviation content and requires no
   reassurance copy;
6. the same backend state always yields the same primary reason and the same
   ordered secondary reasons;
7. an offline Node with retained Safe Mode reports `no_contact` as primary;
8. Setup Nodes expose no maintained `connectivity_status`;
9. `battery_percent` is rendered only when actually reported, and no
   `battery_low` verdict exists;
10. a generic measurement state of `unknown` never produces
    `expected_measurements_unavailable` and never raises its `count`;
11. no Reason `title` or `detail` embeds relative-time formatting of a
    structured timestamp the item already carries;
12. `online`, `stale`, `offline` and `unknown` are never collapsed;
13. Fleet stays HTTP 200 and keeps its SQLite-derived facts when Influx fails;
14. the backend query count stays approximately constant as node count grows;
15. all facts belong to the current registration generation;
16. sorting is stable and never reorders on a status change;
17. `unassigned` appears nowhere in the Fleet contract, wire or copy.
