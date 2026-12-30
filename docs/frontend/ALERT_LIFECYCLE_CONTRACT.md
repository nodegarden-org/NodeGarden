# NodeGarden — Alert Lifecycle Contract

> [P6.4 route and presentation changes](Frontend_Information_Architecture.md#p64--living-home-and-details) apply to this contract. Earlier layout and route descriptions remain here for context.

> Status: **Frozen Alpha**
>
> Scope: Alert Rules, Alert Episodes, their spatial and temporal projections,
> lifecycle reconciliation, Health participation, and notification ownership.
>
> This document is the canonical product contract for Alert Lifecycle work.
> The existing [Overview](OVERVIEW_CONTRACT.md),
> [Garden Detail](GARDEN_DETAIL_CONTRACT.md), and
> [Node Detail](NODE_DETAIL_CONTRACT.md) contracts remain authoritative for
> their frozen surfaces. The
> [Frontend Information Architecture](Frontend_Information_Architecture.md)
> remains authoritative for routing and navigation.

## 1. Normative language and boundaries

`must`, `must not`, and `remains` are normative. Descriptions of the current
runtime are not permission to preserve behavior that conflicts with this
contract.

This contract freezes product semantics, not a database migration, response
shape, or implementation technique. Runtime implementation begins in phase 2B.

## 2. Canonical model

| Term | Frozen meaning |
| --- | --- |
| **Alert Rule** | Persistent configuration defining when a specific measurement condition is violated, for example `EC < 1.2`, `temperature > 30`, or `pH outside 5.5–6.5`. |
| **Alert Episode** | One concrete, continuous occurrence of a Rule violation. It is derived from readings and persisted in `alert_events`. |
| **Alert Event** | Current schema/API name for the persisted Episode record. Product semantics use “Episode” to make continuity explicit; it is not a separate concept. |
| **Current attention** | The spatial projection of eligible OPEN Episodes through Overview → Garden Detail → Node Detail. It is not a separately authored object or top-level navigation concept. |
| **Historical/time projection** | The projection of Alert Episodes onto Journal's grow timeline/calendar without copying them into `journal_entries`. |
| **Notification** | Delivery caused by lifecycle activity. It is not the Rule, Episode, Health verdict, or Journal record. |
| **Health** | Backend-owned current verdict. Eligible OPEN Episodes are one input; Health is not an open-event count. |
| **Completeness** | Whether expected evidence is sufficiently present. It remains separate from Health. |
| **Acknowledgement** | A human workflow state such as seen, read, assigned, or accepted. It does not exist in Alpha. |

An Alert Rule is configuration. An Alert Episode is an occurrence. A
Notification is delivery. None of these terms is interchangeable.

## 3. Episode lifecycle

One continuous measurement problem must be represented by one Episode:

```text
normal
  ↓ first violating reading
OPEN EPISODE
  ↓ repeated violating readings
same OPEN EPISODE is updated
  ↓ first non-violating reading measured after the latest breach
CLOSED EPISODE (measurement_recovered)
```

For O01 a buffered sample cannot move the last breach backwards. A
reading at or before that breach cannot demonstrate physical recovery.
After physical recovery a replay at or before the recovery time cannot
reopen that episode. These checks compare instants in the same registration.
Ingress binds the original generation through alert and sensor-error writes,
including re-registration during telemetry I/O.

The first violating reading opens the Episode. Repeated violating readings
must not create another OPEN Episode and must not repeatedly notify unless a
future notification contract explicitly introduces reminders.
Neither product copy nor implementation may call every bad sample a new Alert.

`resolved` means that the Episode is no longer an active representation of
the monitored condition. Normal physical resolution is automatic when the
measurement returns to a non-violating state. Closed Episodes remain history.

## 4. Spatial attention ownership

Alert is not a top-level navigation concept. Current attention follows the
existing spatial hierarchy:

```text
Overview
  → Which garden needs attention?
Garden Detail
  → Which system needs attention?
Node Detail
  → Which measurement is the cause?
```

The projection is:

```text
measurement Alert Episode
  → Node evidence
  → System verdict
  → Garden verdict
```

No frontend surface may independently recompute Garden or System Health from
Alert Episodes. `GET /api/garden-health` remains the authority.

## 5. Temporal ownership

Journal is NodeGarden's canonical time axis. `alert_events` remains the
authoritative Alert Episode store; Journal projects those Episodes into the
Grow calendar/timeline.

Alert Episodes must not be copied into `journal_entries`. Journal projection
must use the Episode identity and lifecycle authority rather than create a
second persistent truth.

The same Episode intentionally has two orthogonal projections:

```text
WHERE → Node Detail and spatial rollups
WHEN  → Journal
```

## 6. Node Detail responsibility

Node Detail is the canonical evidence surface for a specific active Episode.
For an affected measurement it must ultimately make the following
understandable together:

- current value and unit;
- Reading Health and severity;
- violated threshold and Rule identity;
- Episode start time or “since”;
- relevant threshold-band and graph context;
- current OPEN state versus historical CLOSED state.

Rule actions remain contextual through the shared Rule editor. Node Detail may
also show measurement-local Episode history.

This does not duplicate Journal. Node Detail answers “What happened to this
measurement?” Journal answers “What happened over time in my grow?”

## 7. Journal responsibility

P6.7 projects one read-only card on the hub day of the opening trigger.
Keep the opening value and limit distinct from the latest trigger, severity,
status and reason for closure. Derive closed duration from complete instants.
Rule changes, disabling and removal do not establish recovery. Never infer
past placement or a missing unit from today's topology or Health.

Only a proven binding to the same registration, placement, applied revision,
device instance, measurement and compatible unit can connect this historical
evidence to current Readings. Recheck the episode on the requested hub day
and the live inventory at the destination. Keep unproven legacy episodes
readable in Journal. See [Journal](JOURNAL_CONTRACT.md) for the Alpha
calendar and day panel.

The longer-term concept has two views:

```text
Journal
├── Calendar
└── Timeline
```

Alerts are a filterable event type alongside manual entries, camera/timelapse,
system events, and future event classes. Alerts are not a separate Journal
tab. Filters may include Garden, System, Node where supported, and event type.

This contract does not redesign Journal. Alert Episodes belong to its time
axis. Implementation may first project them through the currently available
Journal view and later through Timeline. Pulling Timeline into Alpha requires
an explicit Journal roadmap decision; it must not happen accidentally as part
of Alert work.

## 8. Rule ownership and scope

Rules remain managed through the single shared contextual Rule editor,
currently `RuleScopeDialog`, invoked from Settings, Garden, System, and Node
contexts. Notification configuration remains in Settings.

The existing Rule scopes remain:

```text
global | garden | system | node
```

Measurement is not a scope. Persisted Rule scope remains immutable. This
contract does not reopen either decision.

## 9. Resolution and acknowledgement

Normal Alpha users must not manually mark an actively violated physical
condition as resolved. There is no normal Manual Resolve UI.

The existing backend manual-resolve endpoint may remain temporarily for
compatibility and debugging during migration, but it is not part of the
intended Alpha product UX and must not be interpreted as acknowledgement.

```text
ACKNOWLEDGEMENT MODEL DOES NOT EXIST IN ALPHA.
```

Alpha must not add `acknowledged`, `seen`, `read`, `dismissed`, `assigned`, or
`snoozed` without a future product workflow that requires them.

## 10. Truthful user escape hatch and Rule reconciliation

The Alpha escape hatch for a faulty or unwanted Alert is:

```text
Edit Rule | Disable Rule | Delete Rule
```

These actions must deterministically reconcile OPEN Episodes. They must never
leave a zombie OPEN Episode.

| Operation | Required OPEN-Episode behavior |
| --- | --- |
| Disable Rule | Immediately close every OPEN Episode belonging to the Rule with reason `rule_disabled`. Future readings must not trigger it while disabled. |
| Delete Rule | Close every OPEN Episode belonging to the Rule with reason `rule_deleted` before or atomically with removal. Preserve historical Episodes. Never leave an OPEN orphan. |
| Change threshold/operator | Close Episodes belonging to the previous monitoring definition with reason `rule_changed`. Future readings use the updated Rule. Never evaluate a frozen old Episode with new live semantics. |
| Change `measurement_id` | If retargeting remains editable, close OPEN Episodes created for the old target with a non-physical Rule-change reason. Implementation may instead make this field immutable. |

Changes to name, severity, notification preference, or cooldown must preserve
truthful historical Episode meaning. Exact reconciliation for fields that do
not change the monitored condition is an implementation decision, provided it
does not rewrite history or strand an Episode.

## 11. Topology reconciliation

No topology mutation may leave an Episode OPEN forever after its Rule can no
longer legitimately match the Node/Measurement context.

This invariant covers, where applicable:

- Node removal;
- System or Garden deletion;
- Node assignment or movement;
- Rule cleanup caused by topology deletion;
- Node generation/lifecycle changes.

Historical Episodes remain attributable. Implementation detail belongs to 2B;
the invariant is:

```text
NO STRANDED OPEN EPISODES.
```

## 12. Closure reason

Episode history must preserve why an Episode ended. At minimum, the
implementation must distinguish:

```text
measurement_recovered
rule_disabled
rule_changed
rule_deleted
```

It must also preserve any topology or Node-lifecycle closure reason needed to
meet §11. Exact enum, schema, and wire names are decided in implementation.
User-visible semantics must never collapse an administrative closure into
“the measurement returned to normal.”

The current `user`/`auto` distinction is insufficient as the final contract.

## 13. Episode identity and deduplication

At most one OPEN Episode may exist for the same:

```text
Rule + Node + Measurement + current Node generation
```

The backend must robustly enforce this invariant. Application-only lookup is
not the final guarantee. Repeated bad samples update the existing Episode;
they do not create parallel OPEN Episodes.

## 14. Health, Completeness, and severity

[O01](LIVING_ASSESSMENT.md) governs the action verdict. Current-generation
OPEN episodes for expected outputs retain their severity through loss of
contact, errors, missing points or loss of interpretation. Unavailable
coverage cannot prove that a channel was removed. An OPEN critical episode
remains red alongside the evidence gap. Warning and error imply amber.
Info alone supplies no action. A last trigger is historical evidence.
Validated recovery or an existing administrative closure ends the episode.
No read, reconnect or acknowledgement closes it.

Inventory includes the complete active set per expected output.
The history cursor and delivery status do not determine action. A current
breach can require action even during cooldown without creating an episode.
Migration 026 retains suppressed violations separately. They contribute no
OPEN count, journal item, delivery or recovery notification. Committed
changes to this evidence invalidate the assessment reads. A new episode
takes over its own rule and output atomically. See [case 28](LIVING_ASSESSMENT.md).

The following paragraph describes the retained technical `health` field only.
Only eligible OPEN Episodes affect current Health. Eligibility remains
backend-owned and consistent with the Overview contract, including:

- active, provisioned Node;
- current Node generation;
- expected Measurement from Applied Config;
- current Measurement State `ok`;
- actionable severity.

Closed Episodes and Journal history never affect current Health. Journal must
never calculate Health. Completeness remains a separate axis.

The existing severity model remains unchanged:

```text
info | warning | error | critical
```

Severity-to-Health mapping remains owned by the backend contracts.

### 14.1 Measurements consumer in the P6.3 candidate

Readings uses the [P6.2 assessment](LIVING_ASSESSMENT.md) and the
inventory's open episodes for each channel. A stale reading can still
have a critical episode. The last confirmed episode stays historical
during loss of contact. Resolved pages are scoped to the selected node
and channel, cached per registration and deduplicated by episode ID.
A chart, a rule boundary or a successful history request cannot open,
resolve or downgrade an episode. Rule evaluation, cooldown, the O01
case 28 decision and the required Beta follow-up remain unchanged.

## 15. Notifications

Notification authority remains Settings:

```text
Rule notify
  + global notification gate
  + enabled channel with an active, structurally usable credential pair
  → eligible for automatic delivery
```

Notification configuration must not move to Journal or Episode surfaces.
Automatic physical recovery may continue to produce an all-clear notification
according to the notification contract.

Administrative closures such as `rule_disabled`, `rule_changed`, and
`rule_deleted` must not be presented as “measurement returned to normal.”
Whether they produce a distinct notification is decided in 2B.

Settings sends the chosen initial `enabled` value explicitly, including false.
Muting delivery leaves Episodes visible. An explicit Telegram test bypasses
both switches and requires an active linked secret with a usable pair. Only
the test response can confirm that test. A refreshed list alone cannot do so.
See [Settings §§15–17](SETTINGS_CONTRACT.md#15-notification-gate-model).
The shared global Rule editor remains accessible from Notifications.

## 16. History contract

Alert history is useful Grow history, not an immutable regulatory audit log.
For Alpha an Episode must preserve enough information to understand:

- the involved Measurement and Rule;
- severity;
- when it began;
- when and why it ended;
- useful threshold context.

Alpha does not require notification-delivery audit, multi-user
acknowledgement, incident assignment, or regulatory immutable history.

## 17. Legacy `/alerts` surface — removal complete

`/alerts` is classified as:

```text
REMOVED — RESPONSIBILITY MIGRATION COMPLETE
```

The route, its page component, and its stylesheet no longer exist, and no
product surface links to it. It must not return, in this or any renamed form.
Its responsibilities migrated as follows:

| Current responsibility | Canonical destination |
| --- | --- |
| current/open attention | Overview → Garden Detail → Node Detail |
| Alert history | Journal time projection; measurement-local history may remain on Node Detail |
| Rule management | shared contextual Rule editor and Settings |
| Notifications | Settings |
| Manual Resolve | not part of normal Alpha UX |

The removal gate required all of the following to be proven, and each was
verified against the runtime before deletion:

1. current attention remains fully represented through Overview/Garden/Node —
   Overview and Garden Detail render the backend `GET /api/garden-health`
   verdict, which is driven by eligible OPEN Episodes, and Node Detail renders
   the concrete active Episode per Reading;
2. Rule management remains reachable — the shared `RuleScopeDialog` opens from
   Settings, Garden Detail, System cards, Node Config, and Node Readings;
3. notification management remains reachable in Settings — global gate,
   Telegram channels, enable/disable, and send-test;
4. Alert history is available through Journal — the 2D Calendar/day-panel
   Episode projection with the Alerts filter and Node evidence navigation;
5. no wanted Manual Resolve workflow depends on the page — §9 excludes normal
   Manual Resolve UX;
6. no unique useful Event functionality is lost — the page's notification-gate
   summary is owned by Settings, and its Episode fields are superseded by Node
   Detail's live value, threshold context, and graph.

Removal covered the route, page/component and stylesheet, the frontend
manual-resolve client wrapper and mutation hook, orphaned `al-*` styles, and
the affected IA/reference text. UI routing and the API namespace are distinct:
backend `/api/alerts/**` is unaffected and remains required by the consumers
named in §6, §7, §8, and §15.

The historical rationale for the page is preserved above: `/alerts` predates
the spatial/temporal split and briefly carried attention, history, Rules, and
notifications together before each found a canonical home.

## 18. Implementation sequence

```text
2A Contract Freeze
  → this document

2B Backend Lifecycle Correctness
  → deterministic reconciliation
  → no stranded Episodes
  → robust OPEN uniqueness protection
  → transition tests
  → Telegram initial-enabled fix

2C Contextual Current Episode UX
  → Node Detail

2D Journal Alert Projection
  → Alert Episodes on the time axis
  → use existing Journal architecture
  → Timeline roadmap decision separately

2E Legacy /alerts Removal
  → complete: route, page, and frontend manual-resolve exposure removed
  → §17 acceptance proven before deletion
```

## 19. Alpha exclusions

The following remain out of scope:

- acknowledgement, snooze, assignment, and multi-user incident workflow;
- escalation or PagerDuty-like behavior;
- repeated reminder notifications;
- a new System Detail route;
- frontend Health recomputation;
- merging Health and Completeness;
- hardware or network acceptance;
- Journal redesign beyond required Alert time projection;
- enterprise or regulatory audit logging.

## 20. Frozen invariants

Implementation is not contract-complete unless all of these hold:

1. one continuous violation produces one OPEN Episode;
2. physical recovery closes it automatically and truthfully;
3. administrative and topology changes cannot strand it;
4. closure preserves why the Episode ended;
5. current Health remains backend-owned and excludes history;
6. Node Detail owns concrete current evidence;
7. Journal owns temporal projection without duplicating persistence;
8. Settings owns notification configuration;
9. Alpha has neither normal Manual Resolve UX nor acknowledgement;
10. `/alerts` is removed and no product surface reintroduces a global Alert
    list page under any name.

## Living Attention

P6.9 connects the approved P5 shell to the Hub. The bell uses current
[O01](LIVING_ASSESSMENT.md) evidence across gardens, including while
closed. The panel makes a separate, read-only request on opening. It shows
all open episodes in Hub order and up to ten of the most recent closures
in the last 168 hours. A partial section keeps its evidence and loses its
total. Only measurement recovery gets positive closure treatment. No
panel interaction acknowledges, closes or snoozes an episode.

Both complete sections, zero active episodes, a matching current green
assessment and no monitoring reason or data gap are required for the
rule-scoped empty message. Retained evidence during a failure is historical.
An actionable Hub assessment can exist without an episode. Show monitoring
only for an explicit matching Hub finding. Keep a data gap visible alongside
an unresolved critical finding. Delivery controls, history and technical
Fleet attention have separate meanings.

The last trigger and its recorded unit and limits are historical. A
measurement link requires the original registration, placement, applied
revision, device, channel and unit. Verify again at the destination. A
registered Node alone can be a fallback. Preserve original context even
after removal. The [Journal](JOURNAL_CONTRACT.md) day follows the opening
instant in the Hub zone. Its Alerts filter works without an episode ID.

The shared Rule editor uses applied outputs in the selected scope, the
existing impact preview and the exact measurement key. Clear incompatible
limits on a scope or channel change. Keep ambiguous units unknown. An
explicit rule mutation refreshes rules, assessment, inventory, episodes
and Journal. Notify and global mute only control delivery.

When editing an existing Rule, keep an immutable copy of the Rule as
opened. Send only changed fields. If any condition field is present, add
`expected_condition` with the original `measurement_id`, `operator`,
`threshold_value`, `threshold_min` and `threshold_max`, including nulls.
A concurrent Notify edit leaves this precondition valid. Metadata-only
edits need no condition. A missing or invalid precondition on a condition
edit returns 422, including for older clients.

On 409 the entire edit was refused. Keep the editor, draft, measurement,
unit and original comparison values intact. Show the conflict in the
existing error area and refresh confirmed Rule data. Never retry or
rebase automatically. Cancel and reopen to edit the latest saved Rule.
Only a confirmed change can cause administrative closure.

The original Living Attention change used schema 025. The subsequent
cooldown change requires [schema 026](../sqlite_files.md#cooldown-evidence)
and matching Hub and frontend builds. The [API contract](../api_endpoints.md#attention-reads) describes
the additive reads and invalidation event.
