# OTA Durable Admission: integration report

Functional package 2 of the original NodeGarden OTA plan, on
`feature/alpha-ota` at `1d85b5b` (“feat(ota): integrate Hub and firmware
session control plane”, DCO-signed). Everything below is **uncommitted and
unstaged**. The consolidated independent acceptance of 2026-11-15
(`~/review-reports/durable-admission-final-20261115/ACCEPTANCE_REVIEW.md`)
returned **ACCEPT WITH FOLLOW-UPS**. The architecture owner approved both
open decisions the same day (§R.3, §R.4), and the review's documentation
follow-ups are closed (§R.12). The package is ready for one local DCO
commit.

Contract: `docs/OTA_F1_B0_GENERATION_JOURNAL_ARCHITECTURE.md` (§§4–10, with
C-3 … C-6) and `docs/OTA_SESSION_CONTROL_PLANE.md`. No wire field, journal
record version, token, state, task, queue or protocol version was added.
Every interpretation that is not a direct reading of the contract is listed
in §R.11 and §14.

Section **R** is the acceptance remediation of the independent review of
2026-11-14 (verdict CHANGES REQUIRED,
`~/review-reports/durable-admission-20261114/ACCEPTANCE_REVIEW.md`). Sections
1–14 describe the package as it now is; where the first version of this
report was wrong, the text is corrected in place and the correction is
named in §R.

## R. Acceptance remediation (review of 2026-11-14)

### R.1 The seven findings: closure evidence

Each finding is closed in the code named, has permanent regression tests
(firmware `test_ota_admission.cpp`, Hub `tests/test_ota_admission.py`, the
cross-language `admission_e2e.py`), and was re-run with the review's own
probe (the probe files unchanged except for paths and the two API changes
listed under R.1.8; adapted copies and logs in the session scratchpad).

| # | Finding | Probe before (review) | Probe after |
|---|---|---|---|
| 1 | P1 Hub admission under stale authority | `CURRENT_AUTHORITY`: `authorized` with grant body `recovery_pending` | `refused` / `registration_changed` |
| 2 | P1 sticky node fences | `sticky_*`: request due 1, T02 written 1; `failed_fence`: RAM fence 0 | request due 0, T02 written 0 (both kinds); RAM fence 1 |
| 3 | P1 no recheck before durable writes | `LOSS_DURING_EVIDENCE`: journal idle → **active** (T01) | journal stays `idle 0 0 2`, no publication, session disconnected |
| 4 | P2 T11/T16 not retried | `T16_RETRY`: stuck at ordinal 1; `T11_RETRY`: stuck `active` | ordinal 2 adopted (record 2 → 3) in the same connection; retired `idle` (record 5 → 6) |
| 5 | P2 recovery priority / DEFINITE semantics | `R_U`: R-A1 / R-A2 written | `row=R-U`, nothing written (both) |
| 6 | P2 ledger identity | `ACCEPTED_BINDING` op_seq / boot: `applied`, `downloading`; `FAILED_BINDING`: `applied`, `failed` | `rejected_protocol` / `retained`, still `dispatched`; `rejected_protocol`, still `downloading` |
| 7 | P2 migration 020 not append-only | `INSERT OR REPLACE` replaced the operator; duplicate boundary rows 2 | both refused (`ota_reanchors: append-only`); rows 1; failed 020 still rolls back to 19 |

#### R.1.1 P1 Hub: current durable authority (`hub/nodegarden/ota/admission.py`)

`_first_ineligible` (S3, inside the §6.3 `BEGIN IMMEDIATE`) now reads the
**committed grant body** that the last registration, generation, fence or
hello transaction computed (`ota_node_authority.grant_body_json`, §5.2), in
addition to the `nodes` row:

* **A4** `registration_changed` unless `removed_at IS NULL`,
  `registration_generation = op.node_generation`, **and** the grant body says
  `registration: active` with `node_generation = op.node_generation` and
  `generation_ordinal` = the active lifecycle ordinal;
* **A5** `authority_fenced` unless the Hub fence is NULL **and** the body
  says `authority: ok`;
* **A6** `session_mismatch` additionally unless the body negotiated `ota_v` 1;
* **A5 (node side)** `authority_fenced` unless the live session's own
  `assoc` equals the grant's (generation and ordinal) and reports no node
  fence (§5.3, C-5).

S1/S2 are unchanged: the **lookup-first replay** of an already committed
immutable decision still precedes every eligibility check, so the node's
exact retry gets the stored bytes even after the authority changed (a new
decision is never made). Publication still follows the commit.

Tests: `test_admission_requires_the_current_durable_authority` (the probe:
dispatched under active authority, then a live hello makes the registration
`recovery_pending`; the old request is refused, no decision row),
`test_authority_committed_during_the_artifact_check_is_seen` (a change
committed during P2, which runs outside the transaction, is read by S3),
`test_a_node_reported_fence_refuses_admission`,
`test_a_committed_decision_is_replayed_lookup_first`; unchanged
`test_first_ineligible_refuses_statelessly` (A2–A10), E2E `AC-1` (quarantine
after publication), `HR-1`/`HR-2` (rollback before COMMIT publishes nothing;
the retry is decided once).

#### R.1.2 P1 Sticky node fences (`firmware/src/ota/ota_core.cpp`)

* `Core::mayExecute` replaces the old `executes()`: GRANTED with the record's
  association (§5.9, C-5) **and** no stored fence bit (`life_flags`
  regression/conflict) **and** no RAM fence verdict **and** no held T16
  verdict. It gates request (re)transmission (`admissionRequestDue`, also a
  replayed `ota`) and T02 (`onAuthorize`). `run()` ignores an `ota` (no
  reply, no T01) while a RAM or held verdict exists (the authorizer sees only
  the record, which already refuses a stored fence at step 2).
* A fence is cleared only by adopting a grant with a **strictly higher
  ordinal** (§5.1) or by a baseline. A grant naming the stored association,
  at any `grant_rev`, writes nothing and clears nothing.
* T16 `DEFINITE_NOT_WRITTEN` keeps the verdict in RAM for the boot
  (`t16_pending_`; `ramFence()` reports 1/2 in `assoc.fence`), refuses
  execution, and is **retried**: at the next grant that does not adopt, the
  held verdict (not the new grant) is written; an adopting grant writes the
  adoption instead (it clears fences anyway); `service()` also retries it
  after the retry wait (R.1.4).
* The §5.3 first-row RAM verdict (journal not idle/active, or R-U) is
  sticky within its connection: a later same-association grant does not
  clear it; a new contradiction or an ordinal above the association
  replaces it.
* Preserved: C-5, C-6 (BLOCKED has no applied grant; `BL-5` still completes
  a held I1), the local end of an open admission (T03 needs no new authority:
  `SF-*` end with `admission_timeout`), §5.4 adoption.

Tests: `SF-regression`, `SF-conflict`, `SF-idle` (the review's probe: fence,
then the original association at `grant_rev` + 2, replay request: no request,
no T02, no new `ota`, T03 still local, only `o > oa` clears), `HV-1`…`HV-8`
(failed fence write kept in RAM for the boot; retried at the next grant
and never cleared by it; retried by `service()`; held adoption retried
without a disconnect; adoption replaces a held fence; R-U RAM verdict refuses
an open admission; held adoption refuses execution under the old
association).

#### R.1.3 P1 Authority re-checked immediately before consequential writes

`OtaCore::AuthorityProbe` (one virtual `current(const Session&)`) is asked by
the Core **immediately before** every consequential journal write: T01 (after
evidence collection, decode, authorization and the nonce draw, right before
`persistT01`), T02, T16 (adoption or fence) and baselines (T13/T14/T15). A
`false` writes nothing and sends nothing (`Stage::Revoked` for `ota`,
`why = authority_lost` for the steps). The production probe
(`net/mqtt_client.cpp`, `OwnerAuthority`) answers true only with no Wi-Fi
loss pending (the event task's counter), the client connected, the session
not Disconnected, and the live `conn_seq`, `session_nonce` and `boot_id`
equal to the input's. It is bound in `beginOta()`; nothing else changed in
the ownership model: one application task, no recursive pump, no new task,
queue or lock. T03/T05/R-A1/R-A2/T11 are not gated: they end a transaction
locally and need no new authority.

**What the check covers.** A loss that the event task counts **before**
the final probe prevents the consequential write. This includes a loss
during evidence collection or the nonce draw. A superseding grant that the
application task processes before the action is evaluated against the
current session; grant processing and Core calls share that task, so no
grant callback can supersede the applied grant during a Core call.

**The interval after the final check (residual race, stated
precisely).** The probe is **not atomic with the NVS write or with the
link**. After the final check the following steps still run:

1. bounded construction of the record or event;
2. its encoding and validation;
3. the journal I/O itself;
4. later, the publication.

A link loss counted at any point in that interval cannot be excluded by a
check on this task. So T01, T02, T16 or I1 can become durable in a
connection that is already lost. The publication path re-reads the loss
barrier and the connection identity right before the enqueue and drops a
stale publication unsent. A packet that was already enqueued before the
loss can still outlive that check. The consequences follow the contract's
existing failure and recovery paths:

* a T01 ends locally by T03 (`admission_interrupted` at the next
  `service()`, `AR-5`) or, after a reboot, by R-A1;
* a T02 follows the specified failure/recovery path: AUTHORIZED is
  ordinary evidence that drains in a later connection and ends by T05, or
  by R-A2 after a reboot;
* a committed association (T16) or baseline (I1) is the journal's durable
  state from then on, handled by journal recovery, including a permitted
  local I2;
* a Hub admission that is already committed survives a later revocation
  (§6.5 of the architecture).

These are contract failure/recovery cases. Nothing here claims
instantaneous or atomic revocation tied to the physical link.

Tests: `AR-1` (loss during evidence: no T01, nothing sent, a later live
input admits), `AR-2` (no T02; T03 at the next service), `AR-3` (no T16),
`AR-4` (no baseline), `AR-5` (loss after the check: T01 durable, nothing
sent, T03); E2E `RR-LOSS-1..3` with the production owner: the E2E node's
`loss_in_evidence` delivers `STA_DISCONNECTED` on the event "task" *while*
the admission evidence is collected; the journal is unchanged, nothing is
published, the Hub decided nothing.

#### R.1.4 P2 T11 / T16 retries (bounded, non-busy)

One bounded **service-retry backoff** in the Core: after a
`DEFINITE_NOT_WRITTEN` of T03, T05, R-A1, R-A2, T11 or T16, `service()`
attempts no row again before 15 s, then 30, 60, 120, 240 and 300 s (cap).
It makes one attempt per due time, from the existing `service()` call after
every pump. A DURABLE write ends the wait. There is no new scheduler and no
loop, and a `DEFINITE_NOT_WRITTEN` leaves nothing durable.

The backoff governs `service()` only. **T16 may also be retried when a
newly applied grant arrives**, as §8.1 permits ("retried at the next
grant"): `onGrant()` does not wait for the backoff, and a failed attempt
there advances it. The Tracker filters identical grants, so only a new
grant triggers such an attempt. At the 300 s cap, the service path makes
at most 12 attempts per hour. That figure describes the steady-state
service rate only. It is not a global bound on write attempts, because it
excludes the shorter initial waits and the grant-triggered T16 retries.

* **T11** no longer waits for a new receipt (the receipt RAM of the
  connection already holds them): `WF-3` (fails twice, retires on the third
  attempt, idempotent afterwards), `WF-3b` (restart while waiting: retires
  after the next boot's receipts), `WF-3c` (nine failures: attempts at
  exactly 0, 15, 45, 105, 225, 465, 765, 1065, 1365 s, the tenth at 1665 s
  retires).
* **T16** is retried at the next newly applied grant (outside the backoff)
  or by `service()` within the backoff (R.1.2): `HV-2`,
  `HV-4`, `HV-5`; E2E `RR-T16-1/2` (re-anchor, first adoption write fails,
  adopted in the same connection at the next service: no disconnect).
* E2E `RR-T11-1..3` (the review's held-receipt scenario: the retirement
  write fails once, the node retires without a new receipt; Hub `failed`).

#### R.1.5 P2 Recovery priority and write-failure semantics

* **R-U before R-A1/R-A2 (§9.3).** `Core::setBoot(boot_id, running,
  otadata)` receives this boot's recovery evidence once, at the first
  connection (the owner observes it then; unavailable evidence is passed as
  unavailable, never filled in). With H(R) not computable or `otadata`
  unread, an earlier boot's ADMIT_REQUESTED / AUTHORIZED is **not recovered
  this boot** (`row = "R-U"`, nothing written, nothing invented), and T16
  holds its verdict in RAM only (no association write this boot). The next
  boot with evidence recovers (`RU-1`…`RU-5`, E2E `RR-RU-1`).
* **DEFINITE is not UNCERTAIN** (§8.1 last column "on DEFINITE · on
  UNCERTAIN"; §7.7):
  * T02 `DEFINITE_NOT_WRITTEN`: no erase, no `accepted`, ADMIT_REQUESTED
    stays; no further `admission_request` and no second T02; at the window's
    end (60 s from the first send, or the admitting connection ending) T03
    with **`journal_write_failed`**, phase `admission` (`WF-1`, `WF-1b`); if
    that T03 also fails it is retried with the same reason (`WF-1c`), and
    after a reboot R-A1 applies (the Hub reaches `unknown` at its deadline
    otherwise).
  * T03 / T05 / R-A1 / R-A2 `DEFINITE_NOT_WRITTEN`: "hello reports": the
    state stays, the hello reports it, the same row is retried with the same
    reason after the retry wait (`WF-1d`, `WF-5`, `WF-6`).
  * Only UNCERTAIN (and an invariant failure) restarts (`WF-2` unchanged:
    torn T02 → restart → R-D1).
* `WF-1` asserted the wrong behaviour (restart, then R-A1
  `admission_interrupted`); it is rewritten to the contract's.

#### R.1.6 P2 Ledger identity and admission binding (`admission.py`)

* **L3** (`_bound`, `rejected_protocol`): the strict v1 schema of its kind
  (M1: every required field in its domain), `protocol_v` 1, the operation's
  generation, **the operation's `op_seq`**; an event that names an admission
  (every event but an admission-phase `failed`; the codec enforces the
  split) other than `accepted` must name **this operation's decided
  admission**; `installed` must come from the **admitting boot** and write
  the **admitted destination slot**.
* **L6** `accepted` is applied only with the admission row of this
  operation with its `admission_id`, `admission_nonce` **and the admitting
  `boot_id`** (T02 is written only in the admitting connection, §4.5.6);
  otherwise `retained` / `admission_unknown` (contract wording kept).
* **No blanket same-boot rule**: failures carry no boot constraint (R-A1 and
  R-A2 name the boot that determined them, §4.5.7) —
  `test_recovery_failures_from_a_later_boot_apply`,
  `test_admission_phase_failure_from_a_later_boot_applies`.
* Invalid events never advance H3-B and never get an `applied` receipt; they
  get the final receipt of their disposition (the node retires them and
  records `protocol_error` for `rejected_protocol`).

Tests: `test_accepted_must_match_its_admission` (op_seq, boot, nonce,
admission_id), `test_a_failure_must_name_its_operation_and_admission`
(op_seq, admission_id, both), `test_installed_binding_is_l3` (boot, slot,
admission_id, op_seq).

#### R.1.7 P2 Migration 020 genuinely append-only

The application runs SQLite with `recursive_triggers = 0`, so a REPLACE
conflict resolution deletes the old row **without** firing a DELETE trigger.
`020_ota_reanchor_audit.sql` (never applied outside development; corrected
before commit) now has:

* `ota_reanchors_insert_guard` (BEFORE INSERT): aborts when the new row
  would collide with an existing one — the same `reanchor_id`, the same
  `new_generation`, or the same (`node_id`, `generation_number`). BEFORE
  triggers run before conflict resolution, so `INSERT OR REPLACE`,
  `REPLACE INTO` and `INSERT OR IGNORE` can neither replace, delete nor
  silently drop a record;
* UNIQUE indexes on `new_generation` and (`node_id`, `generation_number`):
  each re-anchor opens exactly one generation (§5.6.3 step 2), so these
  identify the authority boundary;
* foreign keys on `previous_generation` / `new_generation` →
  `node_lifecycle_history`, and `ota_reanchors_binding` (both generations
  belong to the node, the new one has the recorded number, the session is
  the node's), `CHECK (new_generation <> previous_generation)`;
* the UPDATE / DELETE guards as before.

Tests: `test_reanchor_audit_cannot_be_replaced_or_duplicated` (INSERT,
INSERT OR REPLACE, REPLACE, INSERT OR IGNORE of the existing row; a
duplicate boundary under a new id; the same (node, number) under another
generation; UPDATE; DELETE — all refused; `recursive_triggers = 0` asserted;
the row unchanged), `test_reanchor_audit_binds_node_generation_and_session`,
`test_a_failed_audit_insert_rolls_the_reanchor_back` (six tables unchanged),
`test_migration_020_upgrades_a_populated_019_database` (019 database with a
live v1 admission and operations in all ten H3-B states → every table
unchanged, `foreign_key_check` empty, `integrity_check` ok, version 20).
`git diff --quiet HEAD -- …/018_ota_operations.sql …/019_ota_session_authority.sql`
holds: 018 and 019 are untouched. M7 is not activated.

#### R.1.8 Probe adaptations

* `probe-fences.cpp`: `onGrant` takes the owner's clock (`, 0` added); in
  the R-U case the evidence is made unavailable **before** the reboot,
  because recovery evidence is now observed once at the first connection
  (`setBoot`), where the production owner observes it. The scenario is the
  review's.
* `probe-hub.py`: the two `ota_reanchors` writes it expected to succeed now
  raise; a copy that catches them completes the remaining cases.
* `probe-production.py`: paths only (the E2E node now has the review's
  `fault fail` and `loss_in_evidence` commands itself).

### R.2 M1–M3 execution ledger; M4/M5 status

Control Plane report §8.1 assigns the staged ledger and M1–M3 to this
package; the first version dropped `installed` / `confirmed` /
`rolled_back` without a row (`execution_event_deferred`). Now **every
durable event enters the ledger** (L1–L8 unchanged in shape):

* **M1**: the strict v1 codec requires every field of §10.5 M1; a missing or
  invalid one is `rejected_protocol` at L3 (`test_a_missing_required_field_is_rejected_protocol_m1`).
* **M2** (`_v1_mismatch`): labels, hash and length against the binding
  (`installed`, `confirmed`) or against the admission's source identity
  (`rolled_back`). A mismatch is not an L3 error.
* **M3**: `installed` mismatch → `unknown` / `installed_identity_mismatch`
  from `dispatched`/`downloading` (else `rejected_evidence` → `retained`);
  `rolled_back` mismatch → `unknown` / `rollback_identity_mismatch` from
  `installed`/`verifying`; a `confirmed` hash/length mismatch takes the
  existing contradiction path → `unknown` / `confirmed_identity_mismatch`.
  The 018 transition guard already permits these transitions (no migration).
* Predecessors, staging, `need`, out-of-order 3 → 2 → 1, duplicates (L1
  replay), conflicts (same key, other digest), orphans (≤ 16) and
  `superseded` behave as for `accepted`/`failed`; a missing matching row
  stays `admission_unknown` / `predecessor_not_applied` (`retained`).
* **M4/M5.** Migration 019 (committed) already enforces the reported pairs:
  a v1 row enters `installed` only with its installed pair and
  `verifying`/`succeeded` only with both, each equal to the binding and
  write-once. Applying M1–M3 therefore requires M4's code side: the applied
  `installed` / `confirmed` transition writes the **reported** pair (never
  the expected one; M2 has just proven it equal) in the same UPDATE. M5
  needs no further code: `succeeded` is reachable only from `verifying`,
  which already holds both pairs, and the 019 trigger refuses otherwise.
  **Remaining M4/M5 scope: none in the Hub.** What remains is the executor
  side that produces these events (node encoders, D1–D7, T04–T10).

Tests: `test_execution_chain_installed_then_confirmed`,
`test_execution_events_out_of_order_3_2_1`,
`test_installed_identity_mismatch_is_unknown_m3` (4 fields),
`test_confirmed_hash_or_length_mismatch_is_unknown_m2`,
`test_rollback_to_the_source_identity_m2`,
`test_rollback_identity_mismatch_is_unknown`, `test_execution_orphan_is_bounded`,
`test_installed_binding_is_l3`, the M1 test above. No v1 operation can
reach `installed` in production: no executor exists and the production gate
is closed.

### R.3 Executor gate: approved by the architecture owner (2026-11-15)

§10.7 listed the gate signature change under "approval". The architecture
owner **approved** it on 2026-11-15, after the consolidated acceptance
recommended it. The decision is recorded normatively in the architecture
(§10.7, "Approval A", and the clarification list at its head).

* **Approved signature.** `OtaGate(global_enabled, node_capable,
  accepts_executor=_no_executor)`. The third parameter is optional and
  **positional-or-keyword** (a field with a default on the frozen
  dataclass `operations.OtaGate`), not keyword-only. Its type is
  `Callable[[str], bool]`.
* **Approved scope.**
  * Executor eligibility is default-deny: `_no_executor` refuses every
    value.
  * The existing two-argument construction stays compatible.
  * The legacy predicates and legacy behaviour are preserved.
  * `PRODUCTION_GATE` refuses every executor value, including `ready`.
  * `test_fake` is accepted only by explicitly injected test gates.
* **How the code uses it.** The three v1 predicates of §4.4 call it with
  the **live session's** `executor`: creation readiness, continuation (A7)
  and dispatch eligibility. The legacy `node_capable` predicate and every
  legacy caller are unchanged.
* **Not approved by this decision.** Production v1 creation, delivery,
  admission or firmware installation. Future executor acceptance and
  product API activation each remain separately gated.
* **Correction.** The first version of this section called the new
  argument keyword-only. It is positional-or-keyword, and the approval
  covers that signature. No code was changed for the correction.
* **Compatibility impact.** Existing `OtaGate(global_enabled,
  node_capable)` constructions keep their meaning, because the new
  argument has a refusing default. Legacy creation, dispatch and every
  H3-B transition are unchanged. Production behaviour is unchanged: both
  gates are closed.
* **Tests (present).** `test_a_gate_accepts_no_executor_unless_told`,
  `test_creation_refuses_a_stale_snapshot_and_the_production_gate`, E2E
  `PG-1`/`PG-2`, the admission refusal `gate_closed`, and mutant `H15`
  (production gate accepting an executor) is killed.

### R.4 Recovery order: ordering proof and the approved §9.1 amendment

§9.1: "Boot recovery runs once per boot, before MQTT. Writes that create an
event for the current boot wait until the RNG is RF-backed (D-13)." R-A1 and
R-A2 create such an event and need this boot's `boot_id`, drawn RF-backed
at the first CONNACK; no weak pre-Wi-Fi randomness is used. The
implementation:

* runs the rows that need no new event (R-I, R-D1) in `begin()`, before MQTT;
* runs R-U / R-A1 / R-A2 at the **first CONNACK of the boot**, in
  `serviceOta` → `setBoot` → `service()`.

**Ordering proof (production callbacks).**

1. `beginOta()` runs before Wi-Fi and MQTT. The CONNACK creates the
   connection identity. After the pump, `serviceSession()` calls
   `serviceOta()` (`setBoot`, then `service()`) before the hello path in
   the same function. The first hello of a connection is only ever sent
   from there, after `serviceOta()` returned. If the session subscription
   cannot be allocated, `serviceSession()` returns before both, so it
   delays recovery and hello together.
2. MQTT callbacks **can** run before recovery completes. Stale input may be
   received, decoded and rejected there. No grant **applies** before a
   hello of the connection, because the Tracker's challenge/grant exchange
   answers that hello. `ota` and `ota_authorize` require GRANTED, and a
   `baseline` binds to the connection's applied grant. Before `setBoot`
   the Core writes no association (`no_boot_id`), and with an earlier
   boot's open transaction a verdict stays in RAM only. So no admission,
   association write, baseline or hello evidence can precede the recovery
   decision, and no input received earlier is consumed as authorization.
3. E2E `RR-ORD-1`: after a reboot in ADMIT_REQUESTED, the **first hello of
   the boot already reports `done_failed`**. `RR-ORD-2`: the R-A1 event
   drains (`failed`, retired). The recovery decision is made in that first
   call: the write is durable, R-U decides "none this boot", or the write
   is DEFINITE_NOT_WRITTEN and is retried within the bounded retries while
   the hello reports the pending state.

**Approved amendment (architecture owner, 2026-11-15).** The owner
approved the narrow amendment that the acceptance recommended. It is now
normative text in architecture §9.1 ("Amendment B"), and its first
sentence points to it. In summary:

* journal selection, R-I and R-D1 keep their ordering before MQTT;
* R-U's assessment and R-A1/R-A2 may run after the RF-backed `boot_id` is
  created at the initial CONNACK, provided they complete before:
  * the first hello is published;
  * any new consequential OTA action using that connection;
  * any newly authorizing OTA grant or admission state is consumed;
* callbacks may receive and reject stale input before then;
* R-U still prohibits new recovery journal writes in a boot whose
  hardware evidence is unavailable;
* a definite recovery-write failure keeps an accurately reported pending
  state with bounded retries;
* it authorizes no new concurrency, no weaker randomness and no protocol
  mechanism. Future execution recovery remains separately scoped.

The implementation already meets this text, so no production ordering
change was needed. The proposal in the first version of this section was
broader: "before any grant-, command- or baseline-channel input is
processed". The approved wording replaces it, because callbacks can
process (and reject) such input earlier.

### R.5 Production API versus test-only capability

* The product API (`hub/nodegarden/ota/api.py`, the create handler at the
  `ota_ops.create_operation(...)` call) creates **legacy** operations
  through `PRODUCTION_GATE`, which refuses them (global gate closed). The
  overview's `ota_capability` uses the legacy predicate. Neither was
  changed.
* v1 creation (`create_operation(protocol_v=1)`), v1 dispatch, admission
  and the ledger are reachable from the Hub's service code with an injected
  gate (tests and the E2E only). In production no v1 operation can be
  created, dispatched or admitted.
* **Remaining Firmware Execution integration boundary**: the API selecting
  v1 creation when `ota_creation_ready` holds, its readiness/capability view
  on the v1 predicates, and an executor that can carry an admitted operation
  forward. Wiring the API now would expose a path that can never complete
  (no executor) and is not needed by the admission contract; it is a
  precondition of M7.

### R.6 Migration 020 and M7 status (corrected)

020 is as in R.1.7. **The first version of this report and the
architecture status note were premature**: they said M7's first
precondition held. It does not: a v1 creation *service* exists, but no
working replacement path (R.5). M7 stays disabled until that path exists
and M7 has its own approval; it then takes the next free version. Both
texts are corrected (§6 below; architecture §10.6 and §10.6.1 status
notes, marked as status records, not normative changes).

### R.7 Validation and mutation evidence

| Suite | Result |
|---|---|
| firmware `test_ota_admission` C++17 | **187 checks, 0 failed** (was 115) |
| same, C++11 with ASan + UBSan (`-fno-sanitize-recover=all`) | **187, 0 failed** |
| reviewer probes (fences, Hub, production) after | all closed (R.1 table) |
| `admission_e2e.py` (production `mqtt_client.cpp` + production Hub) | **56 checks, 0 failed** (was 45) |
| firmware host runner (`run-firmware-host-tests.sh`, pinned libdeps) | **34 passed, 0 failed, 0 skipped** (incl. `mqtt_session_control` 226, `session_e2e` 19 + 173, `mqtt_inbound` 1181, `ota_hello` 117, image identity 27) |
| Hub `tests/test_ota_admission.py` | **72 passed** (was 39) |
| Hub per-module suite (all modules except camera/appliance/release) | **3120 passed / 98 failed / 4 errors**; the failure set is **identical** to `1d85b5b`'s (environment: files outside the mirrored tree); every OTA, session, setup-state, command and MQTT module that the package touches passes |
| Xtensa strict compile, recorded `esp32-node-release` flags, gnu++11, `-Wall -Wextra -Werror` | 23 OTA sources + `mqtt_client.cpp`: 0 errors, 0 warnings |
| Xtensa offline link (replayed PlatformIO release build) | 157 compiles, 0 failed; `firmware.elf` linked |

Appliance suites were not rerun (resource exhaustion; nothing they cover
changed).

**Mutation testing, with the classification the review asked for**
(`/tmp/claude-1000/da/mutants2.py`; one exact replacement per mutant; the
unmutated controls pass). Only an assertion of the test counts as a kill:

| Class | Meaning |
|---|---|
| KILLED-ASSERT | a test check failed (firmware `FAIL <id>`, pytest `AssertionError` / `DID NOT RAISE`, E2E `FAIL <id>`) |
| KILLED-EXC | the suite failed only through an exception raised by the implementation |
| FIXTURE / CRASH / INVALID | setup exit only / signal / did not compile |
| SURVIVED | the suite passed |

Final run (after the gaps below were closed): **81 mutants — 76
KILLED-ASSERT, 4 KILLED-EXC, 1 SURVIVED (equivalent), 0 FIXTURE / CRASH /
INVALID**; controls (firmware, Hub, E2E) pass.

| Suite | Mutants | Assert | Exc | Survived |
|---|---|---|---|---|
| firmware host test (F1–F20 kept where still meaningful; R1–R24 for the remediation) | 42 | 42 | 0 | 0 |
| Hub `test_ota_admission.py` (H1–H20; HR1–HR16) | 36 | 31 | 4 | 1 |
| E2E, production owner wiring (E1 probe always true, E2 recovery evidence faked, E3 probe unbound) | 3 | 3 | 0 | 0 |

* **KILLED-EXC (4), stated as such, not counted as assertion kills:**
  `H17` (baseline without H(R): the implementation raises `KeyError`, so no
  baseline is written — fail-closed, but by exception); `H20` (A9 removed:
  the 019 `UNIQUE (node_id, admission_nonce)` refuses the insert);
  `HR11` (confirmed hash/length mismatch ignored) and `HR12` (M4 pair not
  written): the 019 reported-pair triggers refuse the transition. These are
  schema backstops doing their job; the tests do not assert them.
* **SURVIVED (1, equivalent):** `HR1` drops `registration == "active"` from
  A4; a grant body carries `node_generation`/`generation_ordinal` only when
  it is `active` (`session.grant_body`), so the generation checks of A4
  already refuse every reachable non-active body. Kept as defence in depth.
* `F9` failed its assertion (`RT-4`) before a later fixture precondition
  stopped the run; classified KILLED-ASSERT with that note.
* **First run's gaps, closed before the final run:** `R2`/`R3` survived
  (no test held a RAM-only verdict over an open admission, or a held
  *adoption* under the old association) → `HV-7`, `HV-8`; the same tests
  found that a RAM-only verdict was overwritten by a later same-association
  grant in its connection — fixed (R.1.2) and pinned by `R24`. `H6`, `HR2`,
  `HR13` were killed only by test-expression errors (`KeyError`, tuple
  unpacking) → the tests now assert (`.get`, `receipt1`). `HR14`/`HR16`
  survived because other constraints masked the guard under test → the
  migration tests now isolate the `reanchor_id` collision and the binding
  trigger, with an accepted control row.
* The review's own mutation observations: the reviewed `F11`/`F17`
  asserted the defective DEFINITE behaviour and are replaced by `R10`,
  `R22`, `R13`; the remaining `F*`/`H*` were re-pointed at the current code.

### R.8 Resources (offline target link; no hardware measurement)

| | `1d85b5b` | reviewed package | remediated package |
|---|---|---|---|
| `.dram0.data` | 29 424 | 29 456 | 29 456 |
| `.dram0.bss` | 41 416 | 49 480 | 49 560 |
| **static DRAM (data + bss)** | 70 840 | 78 936 (**+8 096**) | **79 016 (+8 176)** |
| `.flash.text` | 803 431 | — | 832 007 (+28 576) |
| `.flash.rodata` | 196 892 | — | 200 396 (+3 504) |
| `.iram0.text` | 89 611 | — | 89 611 (0) |

The remediation adds 80 B: `s_core` 13 944 → 14 024 B (held T16 verdict
with its running evidence, T02/T03 retry state, retry wait, recovery flag)
and the 4-B `OwnerAuthority` object (`.data`, vtable pointer).

Static frames (`-fstack-usage`, gnu++11): `Core::admissionRequest` 496,
`OtaImage::measure` 432, `onBaseline` 256, `onAuthorize` 224, `eventBytes`
208, `onOta` 176, `onReceipt` 160, `association` 144, `admit` 128,
`service` 96, `OwnerAuthority::current` 32; owner `serviceSession` 320,
`sessionOwner` 144. The deepest nested chain is unchanged: owner 144 →
`onAuthorize` 224 → `buildAuthorized` ≤ 256 → `freeze` 160 → `encodeSlot`
256 → `encodeAccepted` 2 352 → `parse` 128 → `parseCanonical` 112 ≈ 3.6 KiB
plus the library pump. The Core allocates nothing; no heap use was added.
Runtime stack high-water marks, heap and timing are **not measured** (no
hardware run).

### R.9 Software versus hardware qualification

Shown in software: every row and invariant above, over the real Core,
codec, builders, writer and selector with a fault-injecting fake NVS; the
production `mqtt_client.cpp` owner over the pinned espMqttClient with an
offline transport and synthetic Wi-Fi events; the production Hub over
SQLite; the target compile and link. **Not shown**: real NVS
write/commit/power-cut behaviour and `DEFINITE_NOT_WRITTEN` classification on
flash; the timing of the residual race in R.1.3 on real Wi-Fi events; H(R)
read time and watchdog; raw `otadata` reads on IDF; RNG quality; runtime
stack/heap; a PlatformIO build; real broker behaviour; NVS wear under the
retry schedule; everything of F1-A2 / F1-C/D/E (§10).

### R.10 Changed files and Git status

Branch `feature/alpha-ota`, HEAD `1d85b5b`; **37 entries: 25 modified, 12
untracked**, nothing staged or committed (the first version of this report
said 13 new files; it is 12). The remediation added no file; it changed:

* firmware: `src/ota/ota_core.{h,cpp}`, `src/net/mqtt_client.cpp`,
  `test/test_ota_admission.cpp`, `test/admission_e2e_node.cpp`,
  `test/admission_e2e.py`;
* hub: `nodegarden/ota/admission.py`, `nodegarden/ota/operations.py`,
  `nodegarden/init/migrations/020_ota_reanchor_audit.sql`,
  `tests/test_ota_admission.py`;
* docs: this report; the architecture's two status notes (§10.6, §10.6.1);
  after the 2026-11-15 acceptance, the two owner approvals (architecture
  head, §9.1 Amendment B, §10.7 Approval A; see R.12).

Full lists in §13. No stage, commit, push, fetch, merge or rebase; no
broker, flashing or physical NVS write. Firmware Execution was not begun.

### R.11 Contract decisions: approved and still open

1. **Executor gate signature** (R.3): **approved by the architecture
   owner on 2026-11-15** (architecture §10.7, Approval A). It does not
   cover production v1 creation, delivery, admission or installation,
   executor acceptance, or product API activation.
2. **§9.1 recovery at the first CONNACK** (R.4): **approved by the
   architecture owner on 2026-11-15**; normative Amendment B in
   architecture §9.1.
3. **M7**: still deferred. M7 is **not ready and not activated**. It needs
   a working v1 path and its own approval later (R.5, R.6).
4. Interpretations to confirm (not contradictions):
   * after a T02 `DEFINITE_NOT_WRITTEN`, the window also ends by a
     disconnect, and T03 then still says `journal_write_failed` (§7.7 names
     that reason "at window end");
   * under R-U, T16 also holds its verdict in RAM only for the boot;
   * a T16 verdict whose write failed is held for the boot (a RAM-only
     first-row verdict for its connection);
   * an `accepted` from another boot than the admission's is
     `retained/admission_unknown` (L6 wording) rather than L3
     `rejected_protocol`; an `installed` binding mismatch is L3 (contract);
   * the retry wait 15 s → 300 s reuses the event resend schedule;
   * M4's pair write is done here because 019 already requires it.

### R.12 Acceptance (2026-11-15) and documentation reconciliation

The consolidated independent acceptance
(`~/review-reports/durable-admission-final-20261115/ACCEPTANCE_REVIEW.md`,
sha256 `cf434651…c0c525eb0e`) returned **ACCEPT WITH FOLLOW-UPS**. It
independently closed all seven findings and found no remaining
implementation blocker. Its follow-ups were documentation only, and this
documentation-only change closes them:

| Follow-up | Closed in |
|---|---|
| Record owner decision A (executor gate) | R.3; architecture §10.7 Approval A and head clarification list |
| Correct the §R.3 signature (positional-or-keyword, not keyword-only) | R.3 |
| Record owner decision B; amend §9.1 narrowly | R.4; architecture §9.1 Amendment B and first sentence; head clarification list |
| §R.1.3: whole interval after the final check | R.1.3 |
| §R.1.4: service-retry backoff vs grant-triggered T16; "12/hour" is not a global bound | R.1.4 |

**Scope of this reconciliation.** Two files changed:
`docs/OTA_DURABLE_ADMISSION.md` and
`docs/OTA_F1_B0_GENERATION_JOURNAL_ARCHITECTURE.md`. The normative text
records the accepted implementation and adds no behavioural requirement.
No source, test, migration, build configuration or dependency changed, so
the validation results of R.7 still apply unchanged. M7 remains deferred,
**not ready and not activated** (R.6). Firmware Execution has not begun.

## 1. Capability achieved

In a controlled software environment (real Hub code over SQLite, real
firmware code over a fake NVS, the script as broker) a contract-valid v1 OTA
operation now goes from authorized Hub intent to a durable, acknowledged
firmware admission decision, and on to a final, reconciled outcome:

1. The Hub decides an **automatic baseline** for a node whose journal is
   `absent` (grant step 3); the node writes I1/I2 and reports `idle`.
2. An operator creates a **v1 operation** (`protocol_v 1`, `op_seq`
   allocated in the creation transaction, §4.3 fingerprint) — through the
   service layer; the product API is not wired (R.5).
3. Delivery's **operation-relative gate** (§4.4 (4)) on the live session
   commits the dispatch intent and publishes the **canonical v1 `ota`**.
4. The node's OtaCore validates steps 1–9 against hardware evidence (H(R),
   raw `otadata`, NVS stats, RNG), re-checks the connection's authority, and
   writes **T01 durably before** it sends `admission_request`.
5. The Hub runs the **§6.3 admission transaction** against its **current**
   durable authority and commits one immutable decision before it publishes
   `ota_authorize`.
6. The node writes **T02 (AUTHORIZED + `accepted`)** or **T03
   (`not_authorized`)**; events are published only from their durable record,
   with the frozen digest re-checked.
7. The Hub's **receipt ledger** binds every event to its operation and
   admission and applies it to H3-B (`downloading`, `failed`; `installed`,
   `verifying`, `rolled_back`, `unknown` for execution events) and answers
   with final receipts; the node **retires (T11)** once every present slot is
   final.

Because no executor exists, an AUTHORIZED transaction ends by **T05
`install_timeout`** after `start_within_s` (nothing written, `bytes` 0): the
Hub operation ends `failed`, never success. Rejection, lost/duplicate
messages, Hub rollback, node write faults (definite and uncertain), reboots,
missing recovery evidence, Wi-Fi loss (also during evidence collection),
authority changes after publication, quarantine, fences and re-anchor are
exercised end to end (§8, §9).

**In production nothing changes on the wire beyond the session plane:** the
build's executor is `absent`, so every `ota` ends at §4.5.4 step 7
(`rejected` / `executor_absent`) with no write, and the Hub's production gate
creates, dispatches and admits nothing (§11). What production *does* gain:
the Core owns the one journal, the boot rows R-I and R-D1, R-U, T16
association and fence writes (with retries), automatic/operator baselines
and the running identity.

## 2. Hub operation and admission lifecycle

| Step | Code | Transaction | Notes |
|---|---|---|---|
| Creation readiness (§4.4 (2)) | `admission.creation_problems` | inside creation | live session, `session_v`/`ota_v` 1, `journal_r/w ∋ 1`, gate accepts the session's `executor`, snapshot ≤ 900 s, `journal.state = idle`, `img_state = valid` with H(R), association = active generation **and** ordinal, no Hub fence/quarantine, no node fence, global gate. Called by `_eligibility_problems` after the unresolved-operation check (D-b), replacing the legacy capability for v1 only. |
| v1 creation (§6.6) | `operations.create_operation(protocol_v=1)` → `admission.allocate_v1` | the existing creation transaction | `UPDATE … op_seq_last + 1 WHERE op_seq_last < 2³¹−1` (0 rows → `op_seq_exhausted`), fingerprint over the bound values, labels proven v1-encodable (`labels_not_v1`); the 019 insert guard checks `op_seq = op_seq_last`. M6: no label-equality suppression for v1. Not reachable from the product API (R.5). |
| Dispatch (§6.7) | `delivery._prepare_ota` → `admission.ota_dispatch_eligible`; `admission.v1_command`; `protocol.encode("cmd")` | intent (`mark_dispatch_attempt`) before publish, unchanged | eligible on the live session: gate + executor, compatible, no fence, `queued`/`dispatched`, generation equal, the unresolved operation is this one, snapshot `idle` ≤ 900 s **or** the node already holds this `command_id`. Same canonical bytes on every redelivery. Legacy rows keep `node_capable`. |
| Admission (§6.1–§6.4) | `AdmissionService._admission` | P2 outside (artifact verify), then one `BEGIN IMMEDIATE` S1–S5 | S2 (lookup first): exact context → stored bytes; same nonce, other context → `admission_conflict` (recorded, bounded); otherwise `already_admitted`. S3: A1–A10 in order against the **committed grant body** and registration (R.1.1), refusals stateless and logged as bounded `admission_refused` evidence. S4: `adm_` + 128-bit, `start_within_s` 60, `install_within_s` 780, row + `admission_authorized` evidence; publish after COMMIT. |
| Ledger (§10.1.3) | `AdmissionService._ledger` / `_bound` / `_reconcile` | one `BEGIN IMMEDIATE` | every durable event (R.2). L1 replay / conflict (incoming digest, original untouched), L2 orphan (≤ 16, then counted), L3 binding (`rejected_protocol`, R.1.6), L4 `superseded`, L5 staged insert, L6 fixed point in `event_seq` order (predecessors must be **final**; `accepted` needs its admission row with nonce and admitting boot, else `retained/admission_unknown`; M2/M3), H3-B through the shared `operations.apply_node_event` in the same transaction, L7/L8 receipts. |
| v1 replies (§10.2) | `AdmissionService._reply` | one transaction | `rejected` / `already_current` → `declined`; v1 `already_current` must carry the binding's hash and length, else `rejected_evidence`. |
| Routing | `AckHandler._process` | — | every `cmd: ota` with `ota_v` on `nodegarden/{id}/status` goes whole to the service **before** the legacy generation filter (an old-generation event must still reach L4). |
| Baseline (§5.5.2) | `session.decide_baseline` in grant steps; `SessionHandler.operator_baseline`; CLI `baseline` | the hello transaction / one operator transaction | one immutable row per (`session_id`, `grant_rev`, evidence digest); the same context is always answered with the same bytes. |
| Re-anchor (§5.6.3) | `session.reanchor`; `SessionHandler.reanchor`; CLI `reanchor` | one transaction | see §5; audit row in migration 020 (R.1.7). |

The Hub decides on its **committed** authority (registration row, grant
body, fence, live session, transport), never on the last published grant
(control-plane §8.4).

## 3. Firmware Core and JournalStore production wiring

| Where | What |
|---|---|
| `ota/ota_core.{h,cpp}` | The one owner. Existing T01 path unchanged except the authority re-check right before `persistT01`. Inputs: `begin()` (load, R-I once, R-D1), `setBoot()` (boot id + recovery evidence, R-U), `onAuthorize()` (T02/T03), `onReceipt()`, `onGrant()` (T16 with held verdicts), `onBaseline()` (T13/T14/T15 via the accepted `persistBaseline`), `service()` (T03 disconnect/reconnect/timeout/journal_write_failed, R-U, R-A1, R-A2, T05, T11, bounded retries incl. T16), the outbound schedules (`admissionRequestDue`, `eventDue`, …) and `bindAuthority()` (the owner's `AuthorityProbe`). |
| `ota/journal_txn.{h,cpp}` (new, pure) | Exact records for T02, T03/R-A1/T16-§5.4, R-A2/T05, T11, T16, R-D1; event bytes of a slot from its frozen facts (`accepted`, `failed`); `persistTxn` (writer + "the built record is selected" check, else blocked/restart). Builders write into the caller's `Built` (no on-stack `Record`). |
| `ota/image_identity.{h,cpp}` (new, pure) | H(R): structural ESP32 image parse (fwimage.py order) + appended-digest check, SHA-256 over `[0, L)`. |
| `ota/ota_evidence{.h,_esp.cpp}` | No journal any more. H(R) once in `begin()` (1 KiB static chunk), raw `otadata` (both 32-byte entries), `nvs_get_stats().free_entries`, inactive slot size, RF-backed test (the Link's), the admission `NonceSource` (`esp_fill_random`, redraw on zero). |
| `net/mqtt_client.{h,cpp}` | Owns the static Core (`beginOta` ports: `EspNvsJournalStore`, nonce source, evidence; binds `OwnerAuthority`). `sessionOwner`: grant → Tracker → Core (T16 / baseline); cmd → Core. `serviceOta` after the pump: at the first connection `setBoot` with the recovery evidence observed then, `service()`, then at most one OTA status publication (reply, request, event) in a 2-in-flight status budget, re-checking the loss barrier and connection identity right before the enqueue. Hello journal view = the Core's journal + receipts + RAM fence. Restart dispositions join `sessionRestartWanted()`. |
| `ota/ota_session.{h,cpp}` | `noteFinalReceipt()`: the receipt RAM of the connection (cleared at disconnect). `FinalReceipts.protocol_mask` added (RAM only). |
| `ota/ota_hello.{h,cpp}` | `running.app_sha256/image_len` when H(R) is known; `journal.pending` excludes final-receipted slots; RAM fence; `refreshNow()` (§4.4 refresh triggers); `kExecutorToken`/`kBuildExecutor` (`absent`; `test_fake` only with the host-only `NG_OTA_TEST_EXECUTOR`, which `#error`s on a target build). |
| `ota/protocol_v1.{h,cpp}` | Encoders for `admission_request`, `rejected`, `already_current` (parsed back by the codec). |
| `main.cpp` | `OtaEvidence::begin()` then `NgMqtt::beginOta()`; admission evidence callback (target `esp32`, executor `Absent`); hello evidence carries H(R). |

Ownership: unchanged single application task; every Core call is in
`sessionOwner` (inside the pump, after `dispatchComplete`'s loss check and a
second `lossPending()` check right before the decision; the Core asks the
owner's probe again right before a write) or in `serviceOta` (after the
pump). Nothing pumps the client recursively; no pointer from a `V1Message`
is kept.

## 4. Baseline, T01/I1, receipts and recovery flow

| Row | Trigger | Implemented | Event |
|---|---|---|---|
| T13/T14 | matching `baseline` (§5.5.3), authority re-checked | accepted `persistBaseline` (I1 then I2) | — |
| T15 / R-I | `initializing` at boot, or a replayed decision (also while BLOCKED, C-6) | `persistLocalI2` once in `begin()` | — |
| T01 | valid `ota`, authority re-checked | accepted `persistT01`; window anchored | — |
| T02 | first valid `authorized` in ADMIT_REQUESTED, this connection, `mayExecute`, ≤ 60 s from the first send, every echo equal, authority re-checked | `buildAuthorized` | slot 1 `accepted` (boot = admitting boot) |
| T03 | refusal; disconnect/reconnect; 60 s from the first send (or from T01 if never sent); after a T02 DEFINITE: window end | `buildFailed(admission)` | slot 3 `failed` / `not_authorized` · `admission_interrupted` · `admission_timeout` · `journal_write_failed` |
| R-U | earlier boot's ADMIT_REQUESTED/AUTHORIZED, H(R) not computable or `otadata` unread | nothing this boot | — |
| R-A1 | ADMIT_REQUESTED of an earlier boot | at the first `service()` with this boot's id | slot 3 `failed` / `admission_interrupted` (boot = this boot) |
| R-A2 | AUTHORIZED of an earlier boot | same | slot 3 `failed` / `interrupted`, phase `download`, `bytes` omitted |
| T05 (admission boundary) | AUTHORIZED, `start_within_s` elapsed, no executor start | `buildFailed(download, install_timeout, bytes 0)` | slot 3 `failed` (E3fp) |
| T16 | applied grant, `idle`/`active`, not R-U, authority re-checked: `o > oa` adopt (fence cleared; ADMIT_REQUESTED/AUTHORIZED → DONE_FAILED `generation_replaced` in the same write); `o = oa, g ≠ ga` conflict fence; `o < oa` regression fence; written once; a held verdict first | `buildAssociation` | slot 3 only in the §5.4 rows |
| §5.3 row 1 | any other journal state, or R-U | RAM verdict (sticky in the connection), reported in `assoc.fence` | — |
| T11 | CONFIRMED/DONE_* and every present slot final this connection | `buildRetired` (tombstone = slot 3, mark kept, `last_running_*` = implied identity, `protocol_error` on a protocol final) | — |
| R-D1 | degraded survivor with a transaction | `buildDegraded` in `begin()` | — |

Caller rules (§7.3, §7.7, §8.1, last column "DEFINITE · UNCERTAIN"):
DURABLE → dependent step (refresh hello / publish). T01 DEFINITE →
`rejected/journal_write_failed`. T02 DEFINITE → stays ADMIT_REQUESTED, no
more requests or T02, T03 `journal_write_failed` at the window's end. T03,
T05, R-A1, R-A2, T11 DEFINITE → stay (the hello reports them), retried after
the bounded wait (15 s doubling to 300 s, one attempt per due time). T16
DEFINITE → RAM verdict held for the boot, retried at the next grant or by
`service()`. UNCERTAIN, or a DURABLE that is not the built record →
`Journal::blocked`, restart. Publication: stop-and-wait, lowest present
non-final slot, 15 s doubling to 300 s, restart per connection, `need`
republishes; a stored event that does not reproduce its digest is never sent
(`event_encoding_mismatch`, `inconsistent`).

## 5. Generation, grant, session and fence invariants

* Execution inputs (`ota`, `ota_authorize`, `admission_request` sending)
  require GRANTED with `ota_v` 1, the applied grant equal to the record's
  association (C-5), **no stored fence, no RAM fence verdict and no held
  T16 verdict** (`mayExecute`). BLOCKED (C-6) has no applied grant: no T01,
  T02 or new baseline, but a held I1 is still completed (test `BL-5`).
* Evidence (events, receipts) flows in any connection whose grant
  negotiated `ota_v`, including FENCED/quarantined (`AC-4`, `AC-5`).
* `admission_request` is bound to (`admit_boot_id`, `session_nonce`) of the
  record and is never sent in another connection or after 60 s; any change
  of connection ends the transaction (T03 / R-A1).
* Every consequential write (T01, T02, T16, baseline) is preceded by the
  owner's authority check (R.1.3).
* The transaction's generation is immutable; events carry it; adoption never
  relabels (`GN-2`).
* Fences are written once and are sticky: a fenced record admits nothing;
  only a strictly higher ordinal (re-anchor) or a baseline clears them; a
  same-association grant at a higher revision does not.
* Hub: one immutable decision per operation, made against the current
  committed authority; refusals stateless; a stored decision answers exact
  retries even after TTL/closure or an authority change; a different context
  never gets a second decision.
* Re-anchor: new random generation, `generation_number = max(o_n, hub_max) +
  1`, older-generation operations closed by the 018 lifecycle trigger
  (`abandoned`/`cancelled`), `op_seq_last = max(m_n, op_seq_last)`, recovery
  configuration `config_version = max(time, prev + 1, v_n + 1)` (≤ 2³²−1),
  fence cleared, grant recomputed (`grant_rev` + 1), one append-only audit
  row; refused for a node that is not fenced or has no live session/reported
  `cfg`.

## 6. Migration changes and M7 status

* **New: `020_ota_reanchor_audit.sql`** — one append-only table
  `ota_reanchors` with its indexes and guards (R.1.7). Needed because
  §5.6.3 step 6 requires a durable re-anchor record and no 019 table holds
  it. Nothing else changed; 018 and 019 are **not** edited. Head version is
  20 (four version assertions in existing tests updated accordingly).
* All other writers use the 019 schema as is (`ota_baselines`,
  `ota_admissions`, `ota_event_receipts`, v1 columns incl. the reported
  pairs, conflict kinds `admission`/`ledger`).
* **M7 is not applied and not ready** (corrected; R.6): a v1 creation
  service exists, but no working replacement path (the product API creates
  legacy operations, the production gate refuses v1, no executor exists).
  M7 needs that path **and** its own approval. Legacy creation and every
  legacy transition are unchanged (all H3-B suites pass).

## 7. Journal memory consolidation and resource impact

See R.8 for the full static DRAM (`.dram0.data` + `.dram0.bss`, +8 176 B
against `1d85b5b`) and the frames. One journal per boot: the Core's; the
hello reads it.

| Static symbol | `1d85b5b` | package |
|---|---|---|
| `OtaEvidence::s_journal` (the hello's copy) | 7 372 | **removed** |
| `s_core` (Journal 7 372 + Built 1 460 + codec scratch 3 648 + event text 768 + RAM state) | — | 14 024 |
| `OtaEvidence::s_chunk` / `s_identity` (H(R)) | — | 1 024 / 40 |
| `s_reply` / `s_nodeEv` / `s_authority` | — | 264 / 132 / 4 |

The Core's own codec scratch (3.6 KiB) exists because events are frozen
inside the pump while `s_v1` holds the incoming message; sharing it is a
later optimization. Runtime high-water marks are hardware work.

## 8. Durable interruption / replay test evidence

`firmware/test/test_ota_admission.cpp` — **187 checks, 0 failed** (C++17;
C++11 with ASan/UBSan, 0 failed). Real router, codec, authorizer, builders,
coordinator, writer, selector, Core; fake NVS with `fail`/`torn` faults; a
fake `AuthorityProbe`. Covers: T01 durable before any send; request
bytes/timing/never across connections; duplicate `ota` → replay, no NVS
write; executor absent; T02 with frozen digest = re-serialised bytes; every
echoed field, other connection, late, C-5, BLOCKED, unsent → ignored;
refusal → T03; stop-and-wait and backoff; wrong-digest and staged receipts
never retire; T11 tombstone; protocol_error at retirement;
disconnect/reconnect/timeout/never-sent; reboot R-A1 (boot = new boot) and
R-A2 (bytes omitted); T05; T16 adopt/§5.4/conflict/regression/quarantined/
RAM-only; **sticky fences (`SF-*`), held verdicts and their retries
(`HV-1`…`HV-8`), R-U (`RU-1`…`RU-5`), authority re-checks (`AR-1`…`AR-5`),
DEFINITE semantics and bounded retries (`WF-1`…`WF-1d`, `WF-3`…`WF-3c`,
`WF-5`, `WF-6`)**; T02 torn → restart → R-D1 UNRESOLVED; T01 not written →
`journal_write_failed`; digest mismatch never published; baselines (I2 fault
→ R-I, BLOCKED, missing H(R)/otadata); every missing-evidence refusal.

`firmware/test/test_image_identity.cpp` — **27 checks, 0 failed**:
synthetic images and every adversarial change by name; the shipped release
image measured in a 0x140000 slot gives `L = 1 055 952` (= `fwimage.py`
`image_length`) and H(R) = the artifact SHA-256.

`hub/tests/test_ota_admission.py` — **72 passed**: creation/op_seq/
rollback/exhaustion/labels/M6, readiness, dispatch eligibility, canonical
command, S2 idempotency incl. after transport closure and after an
authority change, A2–A10 refusals, current durable authority, refusal
evidence, ledger (applied, replay, retained/admission_unknown, bindings,
out-of-order, conflict, orphan, superseded), the execution ledger (M1–M4),
v1 replies, routing, baselines, operator baseline + CLI, re-anchor, and
migration 020 (append-only under REPLACE, binding, rollback, upgrade from a
populated 019).

Mutation evidence: R.7.

## 9. Real cross-language integration evidence

`firmware/test/admission_e2e.py` with `admission_e2e_node.cpp` —
**56 checks, 0 failed**. Node: production `mqtt_client.cpp` (Tracker, Link,
hello, `sessionOwner` → Core, `serviceOta`, `OwnerAuthority`) over the
pinned espMqttClient 1.7.3 with an offline transport, a file-backed fake NVS
(a reboot is a new process over the same file; `fault fail [n]`, `fault
torn`), `loss_in_evidence` and `evidence unread`. Hub: production discovery,
`patch_node`, `SessionHandler`, `create_operation(protocol_v=1)` with a real
`FirmwareStore`, `DeliveryEngine._deliver_pending`, `AckHandler` →
`AdmissionService`, `quarantine_all`, `reanchor`. Scenarios: baseline →
idle; creation → canonical dispatch → T01 → authorize → T02 → `accepted`
applied (`downloading`) → T05 → `failed`/`install_timeout` → T11; duplicate
`ota`; Hub gate closing after dispatch → `refused/gate_closed`; lost
authorization → stored bytes, one decision; reboot in ADMIT_REQUESTED →
R-A1 → `failed`; Wi-Fi loss → T03; quarantine after publication →
`authority_fenced`, evidence drains while fenced; re-anchor → T16 adoption;
Hub transaction failing before COMMIT; node T02 torn → restart → R-D1 →
automatic baseline; production gate refuses creation; and the review's
regressions `RR-T16-*`, `RR-LOSS-*`, `RR-T11-*`, `RR-RU-1`, `RR-ORD-*`.

Regression runs: R.7.

## 10. Remaining hardware-only qualification

Not shown by any of the above: real NVS write/commit/power-cut behaviour of
the journal adapter and the classification of its failures as DEFINITE or
UNCERTAIN; NVS wear under the retry schedule; the H(R) read time over ~1 MB
at boot (§10.3 VERIFY) and the task watchdog; raw `otadata` reads against
IDF on hardware; RF-backed RNG quality (TA-2); the timing of Wi-Fi loss
events relative to the authority check; runtime stack high-water marks and
heap; a PlatformIO release build (only an offline link replay was done);
real broker ordering, fragmentation and PUBACK behaviour; H-1; physical
rollback (F1-A2), F1-C/D/E.

## 11. Executor-disabled proof

* `OtaHello::kBuildExecutor` is `Executor::Absent` and the hello reports
  `absent` in every target build; `NG_OTA_TEST_EXECUTOR` `#error`s on
  ESP32/Arduino builds. `NgMqtt` overrides the evidence callback's executor
  with the build's value (single source).
* With `Absent`, §4.5.4 step 7 rejects every `ota` (`executor_absent`) before
  a nonce is drawn or anything is written (`EX-1`, `EX-2`).
* The Hub's `PRODUCTION_GATE` has the command-service global gate (closed)
  and `accepts_executor = False`: creation refuses (`PG-1`, unit tests),
  dispatch is ineligible, admission refuses (`gate_closed`). The product API
  creates only legacy operations, which the same gate refuses (R.5).
* No code path calls `esp_ota_begin`, `esp_ota_write`, `esp_ota_end`,
  `esp_ota_set_boot_partition`, `esp_ota_mark_app_*` or `esp_restart` into a
  new image; the only new flash access is a **read** of the running
  partition and of `otadata` (`esp_partition_read`). The OTA-mutating
  symbols linked into the ELF are the framework's, identical to `1d85b5b`;
  `esp_ota_begin/write/end/set_boot_partition` are not linked; no object
  under `src/ota/`, nor `mqtt_client.cpp`, references any of them.
* No fabricated install: AUTHORIZED ends by T05/R-A2 (`failed`), never by an
  `installed`/`confirmed` event (the Core cannot encode them). M7 is not
  applied.

## 12. Next-package dependencies (Firmware Execution)

* The executor (download, D1–D7 including the fwimage.py **policy** port for
  candidates, `esp_ota_*`), its `start_within_s`/`install_within_s` timers
  replacing the admission-boundary T05, T04/T06/T07/T08/T09/T10.
* §9.2 switch classifier and the R-V/R-S/R-P/R-F/R-Z rows (VERIFIED …
  TRIAL are not handled in `service()`: no write, quiescent).
* Event encoding for slots 2/3 on the node (`installed`, `confirmed`,
  `rolled_back`); the Hub's ledger and M1–M4 for them now exist (R.2).
* The switch mutex with T16 (VERIFIED row of §5.4, currently refused).
* The product API's v1 path (R.5); M7 approval afterwards; a separate
  enablement decision for `ready`. The executor gate and the §9.1 timing
  are already approved (R.11); execution-phase recovery timing remains
  separately scoped.

## 13. Changed files and Git status

Branch `feature/alpha-ota`, HEAD `1d85b5b`, nothing staged or committed;
37 entries in `git status` (25 modified, 12 untracked).

Modified (25 files; +2 110 / −175 against `1d85b5b` as accepted on
2026-11-15, before the documentation reconciliation of R.12):

* docs: `OTA_F1_B0_GENERATION_JOURNAL_ARCHITECTURE.md` (two status notes:
  §10.6 writers, §10.6.1 M7 status, corrected, not normative; and the two
  normative owner approvals of 2026-11-15: a clarification-list entry,
  §9.1 Amendment B and §10.7 Approval A)
* firmware: `src/main.cpp`, `src/net/mqtt_client.{h,cpp}`,
  `src/ota/journal_authorize.h` (`FinalReceipts.protocol_mask`),
  `src/ota/ota_core.{h,cpp}`, `src/ota/ota_evidence.h`,
  `src/ota/ota_evidence_esp.cpp`, `src/ota/ota_hello.{h,cpp}`,
  `src/ota/ota_ingress.h` (comment), `src/ota/ota_session.{h,cpp}`,
  `src/ota/protocol_v1.{h,cpp}`
* hub: `commands/ack_handler.py`, `commands/delivery.py`, `main.py`,
  `ota/operations.py`, `ota/session.py`; tests
  `test_ota_operations_lifecycle.py`, `test_ota_session.py`,
  `test_setup_state.py` (head-version pins 019 → 020 only)
* `scripts/ci/run-firmware-host-tests.sh`

Untracked (12 files):

* `docs/OTA_DURABLE_ADMISSION.md`
* `firmware/src/ota/image_identity.{h,cpp}`, `firmware/src/ota/journal_txn.{h,cpp}`
* `firmware/test/test_ota_admission.cpp`, `test_image_identity.cpp`,
  `admission_e2e.py`, `admission_e2e_node.cpp`
* `hub/nodegarden/ota/admission.py`,
  `hub/nodegarden/init/migrations/020_ota_reanchor_audit.sql`,
  `hub/tests/test_ota_admission.py`

Not touched: `main`, D4.5.2, migrations 018/019, the pinned libraries.
No stage, commit, push, fetch, merge or rebase was performed.

Scratch tooling (outside the repository, not evidence of record):
`/tmp/claude-1000/da/{sync.sh,fwa.sh,e2e.sh,hubsuite.sh,mutants2.py}`;
Xtensa trees `/tmp/claude-1000/xt2` (package) and `/tmp/claude-1000/xtb`
(`1d85b5b`); adapted probes and their logs in the session scratchpad
(`probe/`).

## 14. Interpretations and open points for review

Owner decisions and the remediation's interpretations are in R.11. Earlier
points that still stand:

1. **T05 at the admission boundary**: with no executor, AUTHORIZED ends by
   `install_timeout` (phase `download`, `bytes` 0 known) when
   `start_within_s` elapses. The executor package replaces the trigger.
2. **R-U / R-A1 / R-A2 at the first CONNACK** (R.4): closed; §9.1
   Amendment B approved 2026-11-15.
3. **T16 in AUTHORIZED** writes `bytes` 0 (known): nothing was written by an
   absent executor.
4. **Same context, same bytes** also across baseline kinds: an operator
   request for a context that already has a decision returns it.
5. **Gate signature** (R.3): closed; approved 2026-11-15
   (positional-or-keyword third parameter).
6. **Migration 020** for the re-anchor audit (R.1.7).
7. **Re-anchor preconditions** (fenced/quarantined, live session, reported
   `cfg`, a stored configuration revision; lineage `continuity = reinstall`;
   older-generation pending commands superseded).
8. Creation-readiness refusal codes (`journal_not_ready`,
   `executor_not_accepted`, …) are Hub-internal API codes, not wire tokens.
9. The OTA status budget (2 unacknowledged status PUBLISHes) counts legacy
   status publications too; one pending stateless reply (a second replaces
   it, counted; the Hub's redelivery repeats it).
10. H(R) uses the structural parse plus the appended-digest check, not the
    candidate load-address policy (that is D4, next package).
11. The firmware target is the build constant `NG_FIRMWARE_TARGET`
    (default `esp32`, the Hub's `store_release_target`).
