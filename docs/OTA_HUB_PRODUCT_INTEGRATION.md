# OTA Hub Product Integration (Closed Alpha Package 6)

On 2026-11-25 the owner authorized V1 production activation for controlled
Closed Alpha product qualification. P1–P7 are accepted for integration under
their recorded dispositions. P5 (`55e05d3`), P6 (`e995c50`) and P7
(`df46bd2`) each received independent ACCEPT. P6 and P7 were reviewed with
the production gate closed.

| Production path | At P7 | After owner activation |
|---|---|---|
| Command allowlist / executor | OTA excluded / none | OTA included / exactly `ready` |
| Eligible V1 node, compatible bound artifact | Blocked globally | Single and fleet requests can queue a V1 operation |
| Missing evidence, other executor, inactive grant, fence or incompatible artifact | Blocked | Blocked |
| Legacy OTA / M7 | Disabled / disabled | Disabled / disabled |
| USB installation and recovery / qualifying LAN re-anchor | Available | Available |

## 1. What changed

| Item | Where | What |
|---|---|---|
| H-4 eligibility | `ota/operations.py` `assess_node`; `ota/admission.py` `creation_problems` | Uses `admission.select_protocol` and `_eligibility_problems(protocol_v, now)`, i.e. the authorities and order of `create_operation`. v1 readiness reports every code; creation raises the first, so `reason_codes[0]` is creation's refusal. Readiness also requires the stored grant to be `registration: active` (`grant_not_active`, F2) and predicts `op_seq_exhausted` (F3). |
| H-5 action | `node_detail/actions.py` | `ota_update` = `immediate` iff `assess_node` is eligible, else `blocked` with `reason_codes[0]`. Production uses the live V1 assessment. |
| H-8 read side | `ota/api.py` `GET /api/ota`, `operations.py`, `admission.node_ota_state` | Per node: `pending_ota` (unresolved) and, separately, `latest_terminal_ota` (F1), plus `ota_session`, `ota_authority`, `ota_recovery`; capability adds `protocol_v`, `executor`. Summary adds `protocol_v`, `node_generation`; detail adds `protocol`. |
| H-9 compatibility | new `ota/image_identity.py`; `operations.bind_artifact`; upload | Hub port of the fwimage identity readers. Decided at binding on the bytes read through the verified descriptor and re-hashed (uploaded and bundled artifacts alike), recorded on `ArtifactBinding.v1_incompatibility`, refused only by a fresh v1 creation. Upload reports `ota_v1` but never refuses on it. A binding not made by `bind_artifact` is `artifact_not_checked` (fail closed). |
| Recovery | `ota/session.py`, `POST /api/ota/nodes/{node_id}/reanchor` | Wrapper around `SessionHandler.reanchor`. Its refusals, including `generation_exhausted` and `config_version_exhausted` (F3), are evaluated by one read-only plan (`_reanchor_plan`) that both the action and the availability (`reanchor_refusal`) use. |
| N-1 (part) | `create_operation(hub_base_url=)`, `trigger_update` | A fresh v1 creation refuses `hub_url_not_v1` when `HUB_BASE_URL` cannot form a v1 `url` (§4.2.3); a durable request-key replay is resolved first and returns its operation (F4). |

F1 ordering: `latest_terminal_ota` is the terminal operation whose `created`
event has the highest `ota_operation_events.event_id` (INTEGER PRIMARY KEY,
written in the creation transaction, rows never deleted). Wall-clock
timestamps do not decide it.

The USB contract is unchanged: the store's acceptance rules (magic byte,
size cap, identity conflicts), `describe_current` and the flash paths are
untouched; a non-OTA image uploads, becomes current and is flashed as before.
Node-side checks (D5/D6, §4.5.4) and runtime admission are unchanged; the Hub
checks only refuse earlier.

## 2. Owner decisions of 2026-11-25

**R-1 — accepted for Closed Alpha.** Retain the unauthenticated LAN
re-anchor endpoint and its frontend recovery action. Any client able to
reach the trusted LAN API may invoke it for a qualifying node. Keep the
appliance within a trusted network boundary. Direct exposure to untrusted
networks or the public internet is prohibited. The UI confirmation records
intent only and provides neither authentication nor authorization. The audit
operator `lan_api` identifies the entry point. The API has no caller identity.

The transaction enforces the existing provisioning, fence, live session,
reported configuration, stored configuration and counter preconditions (§4.5).
It opens a new generation, closes unresolved older operations without claiming
an installation outcome, records the audit and queues the recovery configuration.
The existing recovery configuration and grant publication paths continue.
Re-anchor creates no OTA operation.

**R-2 / N-1 — accepted as a Closed Alpha limitation.** After a Hub IP change,
a syntactically valid but stale `HUB_BASE_URL` can cause a failed OTA download
or an unknown operation outcome. Artifact identity, length, SHA-256 and flash
readback checks remain mandatory. Use a stable Hub IP during direct product
qualification. In Q0, verify actual download reachability from the node to the
Hub's advertised artifact URL. Dynamic download-address resolution is deferred
beyond Closed Alpha.

## 3. N-1 artifact delivery

* **mDNS hostname: no defect on an installer-built appliance.** `install.sh`
  always writes `HUB_BASE_URL` into `.env` (derived `http://<HUB_ADDRESS>:<HTTP_PORT>`,
  preserved or override). The compose default `http://nodegarden.local:80`
  and the settings default `:8000` apply only when no value is set.
* **Stale IP: possible.** The boot convergence corrects the seed before
  `docker compose up` only in `auto` mode with the seed address gone and
  exactly one candidate. It stays stale when pinned (override or
  interactive), when dual-homed (two candidates), when the address changes
  while running (until the next boot), or with an unresolved journal. Nodes
  heal MQTT through mDNS (`hub_endpoint`), but the firmware downloads from the
  URL host as given (`http_get.cpp`). Effect: a failed download
  (node-reported failure, or silence → `unknown`), never wrong bytes (SHA-256
  and length are bound). A fix needs current LAN truth inside the Hub
  (provisioning architecture) or a node-side change to use its proven
  endpoint host (firmware, S-8); neither is in this package.
* **Fixed: an `HUB_BASE_URL` outside the v1 `url` domain** (`https://`, a
  path prefix, an uppercase host, more than 163 characters with the path).
  Before, the operation was created, the dispatch attempt recorded, the
  command failed to encode and was never sent, and the operation ended
  `unknown`, blocking the node. Now a fresh creation refuses
  `hub_url_not_v1` and writes nothing.

## 4. P7 frontend contract

All routes under `/api/ota`. Error bodies are `{"detail": {"error": <code>,
"message": <text>, ...}}`.

### 4.1 `GET /api/ota` — status (the single read model)

```
{ current_firmware: null | {version, build_hash, sha256, file_size, uploaded_at, changelog},
  current_firmware_state: "available" | "absent" | "unavailable",
  current_firmware_integrity: "not_established" | "not_applicable",
  ota_support: {enabled: bool, reason_code: null | "firmware_not_supported"},
  artifact_store: {state: "ok" | "degraded" | "failed" | "not_run", conflicts: [...]},
  nodes: [ {
    node_id, name, fw_version, fw_build_hash, is_current, connectivity_status,
    power_policy, battery_percent,
    ota_eligible: bool,
    ota_blocked_reason: code | null,                 // = ota_eligibility.reason_codes[0]
    ota_capability: {capable: bool, reason_code: null | "node_ota_unsupported" | "executor_not_accepted",
                     protocol_v: 1 | null, executor: "absent" | "test_fake" | "ready" | null},
    ota_eligibility: {eligible: bool, reason_codes: [code, ...]},
    pending_ota: Summary | null,                     // the unresolved operation (unknown included)
    latest_terminal_ota: Summary | null,             // newest terminal operation (creation order)
    held_commands: [{command_id, cmd_type, created_at, hold_reason: "ota_unresolved"}],
    ota_session: null | {session_v, ota_v, executor, journal_state, journal_problem,
                         running: {slot, img_state, fw_version, fw_build_hash, app_sha256, image_len},
                         last_seen_at},           // the node's own report, not a verification
    ota_authority: {fenced: bool, fence: null | "regressed" | "conflict" | "quarantined"},
    ota_recovery: {reanchor: {available: bool, reason_code: code | null}}
  } ] }
```

Both `pending_ota` and `latest_terminal_ota` are read from the database on
every call; a reloaded client needs no operation id. Nodes are sorted
outdated first, then by name.

**Summary** (in `pending_ota`, `latest_terminal_ota`, update results):

```
{ operation_id, command_id, node_generation, protocol_v: 1 | null,
  delivery_status,            // MQTT transport only, never an install result
  state, state_class, installation_outcome, explanation,
  outcome_class, outcome_reason, unknown_reason,
  artifact_sha256, target_version, target_build_hash,
  created_at, phase_deadline_at, terminal_at }
```

#### 4.1.1 Hardware Workshop library (P6.5b candidate)

`GET /api/ota?library=true` adds `library` for the current file. An optional
`artifact_sha256` selects a stored file for this read only and implies a
library read. Supply 64 lowercase hexadecimal characters. A malformed digest
returns 422 (`invalid_artifact`). Plain status keeps its wire contract.
The selected file never changes `current_firmware`, `nodes[].is_current`,
the published USB image or the binding of an existing operation.

* `listable` reports whether the store could supply a usable listing.
  A separate current entry can remain visible during a listing failure.
  `entries[]` gives `sha256`, `version`, `build_hash`, `file_size`,
  `uploaded_at`, `changelog`, `current` and `verdict`. Preserve absent
  metadata and free text. The current entry comes first, followed by stored
  uploads in reverse chronological order with SHA as tiebreaker.
* Listing checks metadata, quarantine and file presence. Only the current
  and explicitly selected digests undergo binding during the status read.
  A null verdict means unchecked. A bound verdict carries `compatible` and
  `reason_code`. Neither listing nor a verdict for another digest establishes
  byte integrity or compatibility for this file.
* `selected_sha256`, `current_node_ids` and `ready_node_ids` refer to the
  requested file. An unavailable explicit selection supplies no targets.
  Compare the running SHA first, falling back to version and build together
  only where the SHA is absent. Library reads scope runtime data to the active
  registration. Provisioned nodes remain in status even with no ready target.
* The Hub intersects compatibility, activation, URL usability, per-node
  eligibility, unresolved operations and running identity. `blocked_reason`
  exposes `hub_url_not_v1` where applicable. `config_unconfirmed_node_ids`
  explains the existing configuration block when confirmation is uncertain.
  Request creation rebinds the supplied SHA and repeats the applicable checks.
  Admission, delivery, session fences and technical downgrade rules are unchanged.

### 4.2 `GET /api/ota/operations/{operation_id}` — detail

Nested, not the summary's flat fields:

```
{ operation_id, node_id, node_generation, command_id, request_key,
  protocol: {protocol_v, op_seq, fingerprint},            // all null for a legacy row
  artifact: {sha256, size, version, build_hash, download_path},
  target_policy: {source, board_profile_id, board_target, release_target,
                  verified_property_of_binary: false},
  from_firmware: {version, build_hash},
  state, state_class, installation_outcome, explanation,
  outcome: {class, reason, source},                       // class = Summary.outcome_class
  unknown_reason,
  transport: {note, delivery_status, ack_status, last_sent_at, acked_at,
              delivery_attempts, expires_at},
  timestamps: {created_at, dispatch_attempted_at, accepted_at, installed_at,
               confirmed_at, unknown_at, terminal_at, phase_deadline_at, updated_at},
  evidence: {dispatch_attempts, installed_boot_id, confirmed_boot_id,
             confirmed_fw_version, confirmed_fw_build_hash, health_observations,
             health_observations_required, events_recorded, events_dropped},
  events: [{seq, recorded_at, source, event, disposition, from_state, to_state}],  // latest 50, newest first
  events_truncated: bool }
```

`404 operation_not_found`.

### 4.3 `POST /api/ota/upload` (multipart: `firmware`, `version`, `build_hash`, `changelog?`)

`200 {version, build_hash, sha256, file_size, artifact_url, previous_version,
nodes_outdated, ota_v1: {compatible: bool, reason_code: code | null,
identity: null | {version, build_hash, target, session, ota, jr, jw, dv}}}`.
For a v1 candidate the labels must equal its NGFWID2 record (take them from
the exported `firmware.json`). Errors unchanged: `413 firmware_too_large`,
`409 firmware_identity_conflict`, `422 invalid_firmware`,
`500 firmware_publication_uncertain`, store refusals. An incompatible file
is still stored (USB).

### 4.4 `POST /api/ota/update` — create

Request `{node_ids: [1..64 ids], artifact_sha256?: hex64, request_key?: 1-128
printable ASCII}`. **Always send `artifact_sha256`** (the hash shown in the
confirmation; omitted means "current, resolved now") and **a fresh
`request_key` per confirmed request**, reused unchanged on retry of the same
request. A retry with the same key, artifact and node set returns
`replayed` with the original `operation_id`, even if the Hub's URL setting
changed since.

`202 {artifact_sha256, ota_support, results: [{node_id, status:
"created" | "replayed" | "already_current" | "rejected", reason_code, reason,
operation_id, operation: Summary | null}]}`. Whole-request errors:
`409 idempotency_conflict`, `409 no_firmware | firmware_unavailable`,
`422 invalid_request | invalid_artifact | invalid_request_key | <binding code>`,
`404 artifact_not_found`, `503 artifact_unreadable`.

### 4.5 `POST /api/ota/nodes/{node_id}/reanchor` — recovery (R-1)

No body. Offer it only when `ota_recovery.reanchor.available`. `200
{node_id, reanchored: true, generation, generation_number, op_seq_last,
config_version, config_command_id}`. `404 node_not_found`; `409` with
`node_not_provisioned | not_fenced | no_live_session |
no_reported_configuration | generation_exhausted | no_configuration |
config_version_exhausted`; `503 ota_sessions_unavailable`. The same codes
appear in `ota_recovery.reanchor.reason_code`. For the two `*_exhausted`
codes recovery is a USB reinstall.

### 4.6 Reason codes

* Hub/gate: `firmware_not_supported` (gate closed),
  `node_not_found`, `node_not_provisioned`.
* Capability: `node_ota_unsupported` (no v1 session), `executor_not_accepted`
  (V1 session with an executor other than `ready`).
* Node, v1 readiness (§4.4 (2)), in this order: `session_snapshot_stale`,
  `journal_not_ready`, `running_image_unconfirmed`, `association_mismatch`,
  `grant_not_active` (the grant says `recovery_pending`, or none exists;
  finish onboarding/recovery), `authority_fenced`, `node_fenced`,
  `op_seq_exhausted` (USB reinstall). Fenced → offer re-anchor; journal or
  image problems → USB reinstall.
* Node, common: `ota_in_progress`, `ota_outcome_unknown` (with
  `operation_id`), `target_unknown`, `target_mismatch`,
  `power_policy_not_eligible`, `config_pending`, `ota_transport_active`,
  `command_pending`.
* Request (per node in `results`): `artifact_not_checked`,
  `artifact_too_large`, `artifact_not_esp32_image`,
  `artifact_identity_missing`, `artifact_identity_mismatch`,
  `artifact_target_mismatch`, `artifact_protocol_unsupported`,
  `artifact_dv_missing`, `hub_url_not_v1`, `labels_not_v1`,
  `op_seq_exhausted`, `invalid_artifact`, `idempotency_conflict`.

### 4.7 States and outcomes

| state | state_class | installation_outcome |
|---|---|---|
| queued, dispatched, downloading, installed, verifying | active | pending |
| unknown | unresolved (blocks the node) | unknown |
| succeeded | terminal | installed_and_verified |
| failed, declined, expired, cancelled | terminal | not_installed |
| rolled_back | terminal | rolled_back |
| abandoned | terminal | unknown |

`outcome_class` (terminal only): `verified_success`, `node_reported_failure`,
`hub_predispatch_failure`, `node_reported_rollback`, `node_declined`,
`never_dispatched` (expired, cancelled), `administrative_closure`
(abandoned; not an installation result). Show `explanation`. No progress
percentage exists; never show success without `succeeded`.

### 4.8 Invalidation

WebSocket `ota_operation_changed` on `commands:{node_id}` and `nodes`:
`{node_id, operation_id, event, source, from_state, state, state_class,
installation_outcome, recorded_at}` for every creation and applied state
change (API, delivery tick, ack handler, admission, lifecycle triggers,
re-anchor closures). `firmware_artifact_changed` on `nodes` after upload.
Best effort: refetch `GET /api/ota` (and an open detail) on either event, on
every (re)connect and after every POST. Session, grant, fence and
eligibility changes from node hellos emit **no** event: poll `GET /api/ota`
while the OTA view is open (e.g. every 30 s).

## 5. Limitations

* Seed N/N+1 and integrated appliance qualification Q0–Q9 remain pending.
  T1–T5 cover bench rollback and confirmation. P4-HW-01 covers local rejection
  of a pending image with an absent journal. Reuse is limited to those cases.
  Exhaustive F1-E qualification is deferred. Distribution requires separate
  final owner authorization.
* Node eligibility remains artifact-agnostic. Upload and the optional library
  read report compatibility. The update request enforces its own binding.
* The Hub check reads identity records only; full image structure
  (`fwimage.inspect_app_image`) stays a build-time and node-side check.
* All four Issue #34 defects remain open as owner-accepted residual Closed
  Alpha risks. The independent P4 verdict remains **CHANGES REQUIRED**.
  PB-1 through PB-7 remain independently unapproved.

## 6. Controlled activation evidence

Loopback HTTP tests used the production gate, a migrated SQLite database,
a verified candidate artifact and challenge-promoted synthetic sessions.
Both single-node and mixed-fleet requests queued the eligible V1 operation.
The fleet refused the legacy node. After reopening SQLite and changing the
current artifact, replay returned the original operation and SHA. Reusing
the key with the new SHA returned HTTP 409. The default delivery engine
emitted the original bound command to an in-memory MQTT recorder, and the
default admission service authorized the matching synthetic request.
[Production-path tests](../hub/tests/test_ota_product_integration.py)

The P7 node and fleet controls consumed actual Hub responses generated by
the fixture suite. A separate closed-gate fixture exercises the disabled
presentation. These checks exercised software only. The hardware evidence
and remaining qualification are scoped in §5.
[Fixture generator](../hub/tests/test_ota_frontend_contract.py) ·
[Frontend contract checks](../frontend/scripts/test-ota-product.mjs)
