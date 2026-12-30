# Living Assessment · Closed Alpha O01

Owner decision on 22 December 2026, recorded before implementation on the
pre-alpha PR 68 baseline.
This decision governs the action question in UX S01–S05 and T15. It
supersedes earlier display and episode eligibility rules for that question.
See the gate ledger (private record)
for G1 acceptance. The field comparison for #50 (pre-alpha issue 50)
remains open in P7 · T15 (private record).

> **Supervised Closed Alpha · Case 28 remains a technical FAIL.** Leave
> `cooldown_seconds = null` on **all critical rules**, including existing ones.
> After recovery, a buffered normal reading with a relative timestamp can
> hide a new critical breach during cooldown. The Hub can report green and
> show the old normal value as current. No maximum duration is known.
> The owner accepted this risk for Closed Alpha. The [fix and automated
> regression coverage](../evidence/frontend/alpha-p6/p62/COOLDOWN.md) are required before Beta.

## Decision table

The same Hub decision applies to a measurement, its node, optional system,
garden and the overall overview. Direct garden nodes contribute once.
The four labels describe need for action. They make no agronomic claim.

| Case | Evidence | Result |
|---|---|---|
| 01 | Five current, interpretable readings within applicable limits | green · All good |
| 02 | Four within limits, one current without limits | green |
| 03 | One within limits, four current without limits | green |
| 04 | Only current readings without limits | neutral · Not assessed |
| 05 | Empty garden, system or node | neutral |
| 06 | Waiting for the first reading through its first deadline | neutral |
| 07 | Four within limits and one expected reading overdue | amber · Needs attention |
| 08 | Expected reading overdue without limits | amber |
| 09 | Four within limits and one critical | red · Critical |
| 10 | Warning and critical together | red |
| 11 | Open critical episode followed by loss of data | red, show the loss alongside the episode |
| 12 | Reconnected without confirmed recovery | keep the open episode and its severity |
| 13 | Confirmed recovery, complete evidence, at least one unremarkable assessment | green |
| 14 | Deliberately inactive output with other active readings within limits | green |
| 15 | All outputs deliberately inactive | neutral |
| 16 | Planned sleep with valid unremarkable readings | green |
| 17 | Firmware available | no independent change |
| 18 | Normal firmware operation | no automatic warning |
| 19 | Hub connection unknown or unavailable | neutral for now, retain explicitly last-known facts and open episodes |
| 20 | Warning or error, including a failed first sample, no critical finding | amber |
| 21 | Missing applied evidence, unknown interval, initial wait, raw value or missing interpretation beside green | neutral unless action is known |
| 22 | Stale or offline required node with established reporting, no stronger finding | amber, never red from silence alone |
| 23 | Unknown required contact or unproven first deadline | neutral unless action is known |
| 24 | Active calibration or exempt schedule | insufficient evidence, preserve open episodes |
| 25 | Administrative closure or change of scope | re-evaluate applicable evidence, preserve the actual closure reason |
| 26 | Removed or replaced registration | exclude its readings and episodes from the new identity |
| 27 | Disabled rule | no limit from that rule, monitoring can still be overdue |
| 28 | Current violation during cooldown | report the violation independently of delivery or episode creation |

### Case 28 · cooldown and delayed samples

The recorded failure above remains the baseline. Keep the critical-rule
restriction until this change is qualified. A confirmed measurement and
the receipt of a buffered point can have different orders. During cooldown,
the Hub retains a breach independently of the latest stored point. A
strictly later interpreted normal reading with a confirmed sample time and
compatible unit can clear it. Once a unit has been recorded, a suppressed
breach with a different unit can replace the fact only if the new unit
matches the applied output. A missing unit cannot replace a known one.
During cooldown a breach at the instant of recovery remains unresolved
without reopening the episode. A later receipt,
a tie, a reconnect and the end of cooldown cannot clear it. A newer breach
after cooldown can open an episode.

After an episode, a rule with cooldown keeps advancing its one confirmed
normal timestamp even after the timer expires. Extending the timer cannot
revive a disproved breach when the latest stored point changes. Read requests
never clear a stored breach. The evaluator confirms recovery in SQLite.

A normal measurement dated after its arrival cannot confirm recovery, even
for an open episode. A measurement that conflicts with the applied unit
cannot resolve that episode. The Hub does not convert units. A persistently
fast node clock can delay recovery until a confirmed normal sample arrives.

A fresh actionable breach uses its current rule severity and its own
liveness window. After expiry, an unresolved conflict prevents green and
carries a data gap. An open episode still has its usual priority. The
inventory exposes the conflicting value and its time source separately
from `latest`. A receipt alone never becomes a confirmed measurement time.
There is no reconstruction of points lost before migration 026.

### Order and boundaries

1. Only provisioned, present registrations participate. Applied outputs define
   expected measurements. A removed output, an empty group or a media-only
   capability supplies no positive evidence and creates no gap. A lost
   applied configuration is unknown evidence. Keep valid unresolved episodes
   visible through loss of evidence. Separate trigger time and current value.
2. Combine actionable findings across all applicable scopes. Critical wins
   over warning/error and proven monitoring failure. Informational rules
   alone imply no action and cannot attest that a channel is within limits.
3. In the absence of action, uncertainty about required evidence blocks
   green at every level. A valid reading without applicable limits is
   neutral on its own and does not block green elsewhere. At least one
   actual successful assessment is necessary. Empty groups do not veto it.
4. For a never-reported channel use the existing liveness threshold from
   confirmed application of the matching configuration. Include the exact
   boundary in the waiting interval. No reliable anchor means no invented
   deadline. A new contact does not reset the anchor. A fresh reading or
   an error follows normal liveness. Do not infer a pause from power
   policy or firmware progress. No client timers decide freshness.
5. The browser presents loaded Hub evidence only. A disconnected, failed,
   unconfirmed or mismatched snapshot cannot support current green.
   Reconnect requires refreshed evidence. A partial response is not an
   empty success. History, technical trust, operations, delivery and
   alert closure retain their separate authorities.

## Product contract and compatibility

The Hub computes the four states in `nodegarden/assessment.py`. The read
starts with the existing applied inventory, its interpretation and the
latest point per channel. Each applicable enabled global, garden, system
or node rule uses the AlertEvaluator predicate. An OPEN rule already
supplies an evaluated condition. No duplicate test for that rule or
predicate in the browser. Cooldown and notification delivery must never make
a current threshold breach look normal. Rule edits affect the next read,
even before a new sample. A read never creates, closes or notifies an
episode. See [Alert Lifecycle §§3 and 14](ALERT_LIFECYCLE_CONTRACT.md).

All existing read routes retain their technical fields. Each new `living`
object has the same contract.

| Field | Meaning |
|---|---|
| `status` | `green`, `amber`, `red` or `neutral` |
| `reason` | `open_alert`, `threshold`, `overdue`, `failed`, `offline`, `stale`, `unknown`, `uninterpreted`, `waiting`, `no_limits`, `empty` or `within_limits` |
| `message` | User-facing primary explanation |
| `node_id`, `measurement_id` | Source IDs when available, otherwise null |
| `data_gap` | One accompanying loss of evidence, or null. Render identical text once. |
| `open_alert_count` | Total contributing OPEN warning, error and critical episodes. Excludes info, history and threshold-only findings. |

At equal action severity an open episode leads, followed by a current
breach, then technical loss. In an inventory row, order OPEN by critical,
error, warning, info, then most recent start and event ID descending.
Other findings remain available at their source. The summary count
does not enumerate unrelated missing channels.

- `GET /api/garden-health` adds `living` at root, garden, system,
  system node and direct node. The Hub reduces each scope over its
  participating nodes. Legacy `status`, `health` and `completeness`
  retain their distinct purposes. For example, an `ok` point without
  limits can still count towards the old Health axis.
- `GET /api/nodes/{node_id}`, `/assessment` and `/measurement-inventory`
  share an opaque `registration_id` for equality only. It is the SHA-256
  of the registration generation. It conveys no command authority.
  Assessment and inventory add the same node `living`. Inventory items
  add `living` and complete `open_episodes[]` with the public event shape.
  When coverage is unknown there are no fabricated rows. The node still
  retains its open finding and count. A proven removal of an output
  removes it from this projection, without inventing recovery.
- `GET /api/alerts/events` keeps its existing history, filters, ordering,
  cursor and limit. The Hub reads all OPEN episodes for present,
  provisioned registrations from SQLite. Node Detail reads its OPEN
  facts with the inventory and pages resolved history separately.
- The old measurement states and timestamps remain available. A technical
  `stale` before first success alone proves no missed deadline. The
  earliest matching applied or traffic-confirmed config command for that
  registration supplies the anchor. With no such record, use the state
  timestamp only for the confirmed in-sync revision. Missing, future or
  invalid anchors cannot establish lateness. Never use discovery, desired
  revision creation or last contact as a substitute. See
  [API and liveness](../api_endpoints.md) and [Fleet §21](FLEET_CONTRACT.md).
- An incomplete telemetry query or a detected change of registration,
  applied revision, placement or runtime mode during evaluation uses the
  existing unavailable response. A valid empty statement is evidence
  that no point was found. Data-store unavailability yields no new
  assessment. The separate history API remains available when SQLite is.

## Production presentation

`src/lib/livingAssessment.ts` maps the Hub verdict to the four P5 labels
and roles. Overview, Garden, System, node rows, Node Detail and Readings
use this projection. The scope is the existing production pages. P5
reference routes, illustrations, motion and full page migrations are
outside P6.2. Instrument trust, evidence counts, communication, firmware
and operations retain their own technical meaning.

An unconfirmed Hub connection or a failed or paused assessment refresh
makes the current answer unavailable. Preserve the loaded label and
open facts explicitly as last known using neutral styling. Missing
`living` degrades to unavailable. Reconnect cancels pending assessment
reads, invalidates queries and requires fresh REST evidence. Node Detail
also reconciles registration and applied revision. Its header and rows
use one inventory result. The existing event invalidations and 30 second
refresh cadence request new Hub evaluations. No client freshness clock
or threshold arithmetic participates in the verdict.

## Changes from the PR 68 baseline

| Situation | Earlier production behaviour | O01 |
|---|---|---|
| All points current, no rules | Health could be green | Neutral |
| One assessed point, other current points without limits | No distinction between limited and unlimited | Green, other rows neutral |
| Initial silence | Never reported could keep the waiting message indefinitely | Neutral until a proven missed deadline, then amber |
| Missing expected point alongside valid points | Health and Completeness could diverge | Amber if overdue or failed, neutral for uncertain evidence |
| Critical episode followed by loss | The Health axis excluded the non-current row | Red with a gap and a separate last trigger |
| Reconnect with older buffered samples | Delivery order could change the episode | Require evidence after the latest breach for recovery |
| Unconfirmed Hub | A cached verdict could look current | Explicitly last known, neutral presentation |

## Verification and rollback

Run `python3 -m pytest tests/test_living_assessment.py` in `hub` for the
table, mixed hierarchies and isolated HTTP. The liveness, measurement
inventory, fleet, lifecycle and registration suites exercise timing,
error, replay and replacement boundaries. The Overview, Garden, Node and
episode frontend scripts cover label and refresh behaviour. Evaluate
T15 on both direct and system paths. Physical disconnection, device
sleep scheduling, OTA hardware and release qualification remain open.
The universal firmware has no proven periodic sleep scheduler. Sleep
does not extend validity beyond the existing power-aware threshold.
Independent HTTP requests and the two data stores are not an atomic
snapshot. A missing network signal can only be reflected once detected.
No cold-start reconstruction of unobserved historical facts is promised.

The original O01 rollout had no schema migration. The cooldown candidate
requires [migration 026](../sqlite_files.md#cooldown-evidence) and matching
Hub and frontend builds. Run `tests/test_cooldown_evidence.py` and
`tests/test_threshold_evidence_lifecycle.py` alongside the original suite.
Test rollback with an isolated pre-upgrade backup. The earlier code can
reproduce the false all-clear.
