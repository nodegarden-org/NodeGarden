# OTA F1-B0 — Generation, journal and recovery architecture

Status: **F1-B0 Revision 3 – Closed-Alpha Design Baseline Candidate.**

Revision 3 records the original design against the H3-B and F1-A1
baselines. Its §1.1 facts and proposed deployment sequence (§14.5–6)
describe that review boundary. For current admission, dispatch and recovery
use the [V1 API guidance](api_endpoints.md#current-ota-behavior).

> **Closed Alpha production activation, 2026-11-25.** The owner authorized
> the production Hub gate for exactly `ready` after P5–P7 received independent
> ACCEPT. This supersedes only the production closure recorded in §0.5
> item 9, §10.7 Approval A and the earlier package restrictions.
> Legacy OTA and M7 remain disabled. R-1 retains trusted-LAN re-anchor and
> R-2 accepts the stale download address limitation. See the
> [owner decision and evidence boundaries](OTA_HUB_PRODUCT_INTEGRATION.md).

> **Acceptance note (2026-11-02).** The independent KISS architecture
> review of the Revision 3 bytes `0ba835f1…2d869f73`
> (`~/review-reports/nodegarden-ota-f1-b0-revision-3-kiss-architecture-review-2026-11-02.md`,
> sha256 `f6dc5709…26be5cc53`) returned **ACCEPT WITH TARGETED
> SIMPLIFICATIONS**. Its two required corrections are closed in this text:
>
> * **C-1 candidate challenge invalidation:** §5.2 (traces C1-a, C1-b).
> * **C-2 transaction-scoped journal predicates and terminal
>   transitions:** §7.5 (V15 split, truth table), §8.1 (T12, T16 and
>   the terminal rule), §9.1 and §9.3 (R-D1).
>
> The Closed-Alpha scope freeze is §0.5. Both corrections are design text
> checked by reasoning. They are not implementation- or hardware-tested,
> and the scratch model of Appendix A was not re-run for them. Appendix A
> is otherwise unchanged; its run counts are not an acceptance metric.
>
> **Correction C-3 (2026-11-04, F1-B2B review finding F1).** This corrects
> a demonstrated contradiction; it is not a redesign. With both keys
> VALID1 and `init_incomplete` (§7.4 S4), any I1 leaves two I1 records, so
> S4 stays selected: the operator baseline promised by S4 and §5.5.4 can
> never complete, while W4 reported the I1 DURABLE. That subcase of
> `inconsistent` is therefore **not** eligible for an operator baseline.
> It is resolved only by the local/USB recovery of §5.7. Neither I1 is
> chosen, nothing is erased, overwritten or retried, and selection S1–S11
> is unchanged. Every other `inconsistent` state keeps its operator
> baseline. W4 and W5 now share one "new record selected" test.
> Touched: §5.5.1, §5.5.3, §5.5.4, §5.5.5, §5.7, §7.3, §7.4 S4, §8.1 T14
> and the D-4 summary (§15).
>
> **Clarification C-4 (2026-11-05, F1-B2C-A review A-1; closed-Alpha
> architecture-owner decision).** This clarifies D5; it is not a redesign.
> An unavailable running slot or identity is not evidence that either
> differs. D5 holds only on a positive condition: an observed slot or a
> computed identity that differs from `last_running_*`, or an observed
> `img_state` other than `valid` (`error` and `no_entry` included). With
> no positive condition and some observation unavailable, the reported
> state stays `idle`, but it is **not operationally ready**: no new
> operation is admitted, and as `idle` it is no baseline state. Local
> diagnostics may say which evidence is unavailable. No journal token,
> error token or wire field is added. A positive condition wins over
> unavailable evidence. Selection S1–S11 and D1–D4 are unchanged.
> Touched: §4.5.4 step 6, §5.5.1, §7.4 D5/D6, §9.6.
>
> **Clarification C-5 (2026-11-06, F1-B2C-B1 review O1; closed-Alpha
> architecture-owner decision).** This clarifies a response policy; it is
> not a redesign. §4.5.4 step 2 holds only while the live grant's (`g`,
> `o`) equals the record's association (`ga`, `oa`), the §5.3 "nothing"
> row. While a newer grant is held in RAM and not yet durably adopted
> (§5.3 first row, or before its T16 is DURABLE), every `ota` is ignored
> without a reply, including a delayed duplicate of the active
> transaction under the old association. It is not replayed, it admits no
> T01 under either association and it never becomes a new operation.
> Independently authorized draining of durable events is unaffected. Once
> T16 has durably adopted the new association, the ordinary rules apply.
> No message, journal token or state is added. Touched: §4.5.4 step 2,
> §4.5.11, §5.3.
>
> **Clarification C-6 (2026-11-11, Session/Grant Step 1 review; closed-Alpha
> architecture-owner decision).** This clarifies the local consequence of
> the §4.5.2 protocol error; it is not a redesign. A codec-valid `grant`
> that matches the live connection, carries the `grant_rev` of the grant
> applied in this connection and differs from it in its body is not
> applied, is counted and is logged locally, and it revokes the
> connection's OTA authority at once: the previously applied grant stops
> authorizing (no GRANTED, no `ota`, no `baseline`, no `ota_v` for
> evidence), and every later `grant` of the same connection is ignored,
> a higher `grant_rev` or an identical duplicate included. Only a new
> connection (mqtt down, then mqtt up with a fresh `conn_seq` and
> `session_nonce`) can receive a grant again. The node does not drop the
> MQTT connection or restart because of it. No message, field, journal
> token or persisted state is added; the block is connection-local RAM.
> Touched: §4.5.2, §4.5.11, §5.9.
>
> **Owner approvals A and B (2026-11-15, Durable Admission acceptance;
> architecture-owner decisions).** The independent acceptance of the
> Durable Admission package
> (`~/review-reports/durable-admission-final-20261115/ACCEPTANCE_REVIEW.md`,
> sha256 `cf434651…c0c525eb0e`, ACCEPT WITH FOLLOW-UPS) recommended two
> decisions; the architecture owner approved both on 2026-11-15. They
> record the accepted implementation and add no message, field, token,
> state, task, queue, lock or randomness source:
>
> * **A — executor gate (§10.7).** The approved `OtaGate` signature and its
>   scope limits are recorded in §10.7.
> * **B — recovery timing (§9.1).** The boot-ID-dependent rows R-U, R-A1
>   and R-A2 may run after the RF-backed `boot_id` exists at the initial
>   MQTT CONNACK, under the conditions of Amendment B in §9.1.
>
> Neither approval enables production v1 creation, delivery, admission or
> firmware installation, and neither makes M7 ready (§10.6.1).
>
> **Owner approval Firmware Execution B-2 — Additive Identity
> (2026-11-16, architecture-owner decision).** F1-B images keep exactly one
> `NGFWID1` and add exactly one `NGFWID2` with matching labels. The
> normative text is in §10.3 (D-8) and §10.7. It is distinct from the
> BootValidation fact B-2 of §1.1, which is unchanged, and it
> enables nothing.

* **Review history.**
  * Revision 1: verdict REVISE BEFORE IMPLEMENTATION (P1-01..P2-12),
    `~/review-reports/nodegarden-ota-f1-b0-independent-architecture-review-2026-11-01.md`,
    sha256 `39798e57…a768daa454`.
  * Revision 2 (sha256 `98de6d42…29e8f9d6`): verdict REVISE BEFORE
    IMPLEMENTATION (F-01..F-12),
    `~/review-reports/nodegarden-ota-f1-b0-revision-2-independent-architecture-review-2026-11-01.md`,
    sha256 `1a3b02cf…b9387`.
* This revision was written on 2026-11-01 on `feature/alpha-ota` at
  committed HEAD `1ee9359dbbf48932ae7dc33a8713980209cdbcd7`. The worktree
  holds only this document, untracked.
* **Inputs**: both reviews, the Revision 2 text, and the code they cite,
  re-read for this revision:
  * `hub/nodegarden/ota/operations.py`, `commands/delivery.py`,
    `onboarding/discovery_handler.py`;
  * `firmware/scripts/otadata.py`, `firmware/src/ota/boot_validation.cpp`,
    `firmware/src/config/config_store.cpp`,
    `firmware/src/config/config_validate.cpp`, `firmware/partitions.csv`.

  Statements about pinned IDF 4.4.7 sources that are not mirrored in the
  repository are taken from the Revision 2 review, which cites them, and are
  marked **VERIFY**.
* **Execution.** No hardware, broker, Docker, build or flash was used. Three
  scratch scripts were executed (Appendix A):
  * a consistency model of `otadata`, journal, recovery, ledger and baseline
    with crash cuts;
  * a document validator for the JSON examples, field whitelists, sizes and
    layout;
  * a machine-readable trace matrix.

| Mark | Meaning |
|---|---|
| **FACT** | Read in this worktree (file:line) or in the pinned package. |
| **PROPOSAL** | What this revision recommends. |
| **DECISION** | Needs architectural approval (§15). |
| **VERIFY** | Relied on, but must be confirmed (host model, pinned source, or bench) before acceptance of the gate named. |

Nothing in this document, and nothing its simulations will show,
qualifies physical rollback, power-cut behaviour, NVS atomicity, flash
endurance or real broker behaviour (§14.6).

---

## 0. Revision 3 change log

### 0.1 What changed and why

Revision 3 closes the twelve inconsistencies F-01..F-12. It **narrows**
the design: no new feature was added, and the following were removed.

* **Removed (smaller contract):**
  * the higher-sequence "X-NONE proves no switch" rule and the overlapping
    `otadata` classes (replaced by one partitioning classifier, §9.2);
  * the explicit "blank `otadata` + `no_entry`" USB baseline;
  * the idle `otadata` snapshot, `source_img_state`, `bytes_written`,
    `dest_state_obs`, `trial_reset_reason`, `fail_phase` and the
    `baseline_established` / `strict_config` / `inconsistent` record flags;
  * the ROLLBACK_REQUESTED phase (a trial that rejects itself calls the
    rollback API directly);
  * the optional sticky `strict` configuration policy and `ng_prov/cfg_strict`
    (deferred, §5.8);
  * durable Hub rows for nodes that are not yet discovered;
  * the stale-boot ordering assumption TA-5 (replaced by a challenge).
* **Changed:**
  * the switch-intent boundary and the evidence rules (§8, §9);
  * T09 confirmation now requires positive post-call observation;
  * the UNRESOLVED grammar keeps any already-created event;
  * the baseline is a two-copy initialization bound to the current grant;
  * receipts are staged until predecessors are final;
  * every wire field has a closed domain and presence rule;
  * sessions are promoted only by a fresh challenge response;
  * restore is quarantined until re-anchor;
  * fences no longer block historical evidence exchange.

### 0.2 Findings closure matrix (F-01..F-12)

The full mapping, with the evidence each gate still needs, is §16.1.

| Finding | Closure in Revision 3 | Sections |
|---|---|---|
| F-01 `otadata` cannot reconstruct selection | **Switch-intent boundary.** VERIFIED is durable, the snapshot is re-checked and the predicted sector and sequence (IDF formula) are stored before `set_boot`. **One classifier**, NOSEL / SEL / AMBIG / FOREIGN / UNREAD, which partitions every case. `failed` after switch intent needs a **positive** non-selection witness. Sequence reuse after a rollback and an erased sector are **AMBIG** → UNRESOLVED. T07 uses the same classifier. Codex's counterexample is CX-17. The first USB boot is expected to be `valid`. | §1.1 B-3..B-5, §8, §9.2–§9.4, §12 |
| F-02 dispatch rejects its own operation | Creation readiness (§4.4 (2)) is separated from an **operation-relative** dispatch predicate (§4.4 (4)) that excludes the bound operation from the unresolved check. Full create → dispatch → admission trace. | §4.4, §6.7 |
| F-03 T09 claims VALID unobserved | CONFIRMED needs `ESP_OK`, a post-call API state `valid`, a raw entry `valid` at the predicted sector and sequence, and unchanged running slot, boot and identity. Otherwise there is no write and the node restarts; recovery decides from observation. | §8 T09, §9.3 |
| F-04 UNRESOLVED vs terminal evidence | Events are a grammar of their own. UNRESOLVED stores its entry phase and keeps its slots (zero to three). Authorization presence = slot 1 present. Terminal and UNRESOLVED records are quiescent, evaluated first. Rows are deterministic, with a final catch-all. Semantic validator V1–V15. | §7.5, §9.3 |
| F-05 baseline initialization and freshness | Two-copy initialization I1/I2 with `init_incomplete`, local completion, selection row S3. Decision keyed by (session, `grant_rev`, evidence digest) and bound to the current grant. Positive `valid` running evidence. Operator re-baseline transition T14 that keeps marks and Hub evidence. | §5.5, §7.4 |
| F-06 out-of-order inbox | Staged (`awaiting_predecessor`) versus final rows. A predecessor counts only when **final**. Dependents are applied only if the predecessor was **applied**. Fixed-point reconciliation in `event_seq` order. Final receipts dominate. Conflict receipts echo the incoming digest. | §10.1 |
| F-07 zero and empty values | Field-specific domains. `bytes` is `u31` and optional (omitted = unknown). `pending` is 0–3 elements. `admission_id` is absent only in an admission-phase `failed`. Examples for each. | §4.2, §4.5 |
| F-08 pre-discovery and stale hello | No Hub row before `hardware_info` (stateless `unknown` grant). Any live-session change needs a fresh challenge echo. Idempotent repeat and loss repair. | §4.5.13, §5.2 |
| F-09 NVS accounting | Corrected `free_entries` semantics. 53/79 kept as nominal counts only. Split overhead and other users stated as estimates. No terminal-write reservation claimed. | §1.1 N-4, §7.7 |
| F-10 restore guarantee | The "same restored operation re-admitted" claim is removed. The real limit (loss of knowledge and sequence reuse) is stated. Known restore → quarantine → operator re-anchor, which handles the surviving `config_version`. | §2.2, §3.3, §5.6 |
| F-11 strict mode and fenced evidence | Strict is deferred. Legacy is the only configuration policy and confers no OTA authority. `ota_v` is negotiated independently of the execution fence, so evidence and receipts always drain. | §4.4, §5.8 |
| F-12 grammar and limits | Complete per-message whitelists, unknown fields refused, closed tokens, all-zero ids excluded, integer widths and overflow, the refusal race, all timer anchors including the last pre-selection guard, the payload-identity invariant, subtraction-first fragment bounds, skip exit, zero-length fragments, topic NUL. | §4.2–§4.6, §6.1, §8.2, §15 D-10 |

### 0.3 Decisions whose recommendation changed

* **D-2**: legacy-only configuration; strict deferred.
* **D-3**: restore quarantine, bounded claim, `config_version`.
* **D-4**: two-copy baseline, binding, operator transition.
* **D-6**: no pre-discovery rows; staged receipts; session challenge
  columns.
* **D-10**: anchors.
* **D-13**: RF-before-id, all-zero redraw.
* **D-14**: staged receipts; conflict digest; evidence while fenced.
* **D-16**: operation-relative dispatch; `valid` USB expectation.
* **D-19**: rejected rule replaced by the partitioning classifier with
  positive witnesses.
* **D-20**: domains and whitelists.
* **New D-21**: challenge-promoted sessions.

D-1, D-5, D-7, D-8, D-9, D-11, D-12, D-15, D-17 and D-18 keep their
Revision 2 recommendation, with the narrowing noted in §15.

### 0.4 Revision 2 history

The Revision 2 changes (P1-01..P2-12) remain part of this design; their
status after Revision 3 is §16.2.

### 0.5 Closed-Alpha scope freeze (2026-11-02)

The implementation policy for F1-B1 onward:

1. Only OTA protocol version 1, fixed (`[1]` in every `supports.*`).
2. One OTA operation per node at a time.
3. The existing H1, H3-A, H3-B and ESP-IDF OTA mechanisms are reused.
4. The 752-byte A/B journal (§7.2) and its three event slots are kept.
5. No custom `otadata` writer and no historical boot-reconstruction
   machinery; the §9.2 classifier stays read-only and bounded.
6. Ambiguous or corrupt state may end in UNRESOLVED followed by guided
   operator or USB recovery (§5.5.5, §5.7). That recovery is never
   reported as a successful OTA.
7. Not built for Alpha:
   * a general multi-version migration framework;
   * an elaborate remote-repair framework;
   * a full NVS-GC emulator.
8. The trusted-LAN threat model (§2.3) stays explicit; no cryptographic
   security claim beyond it.
9. Every production OTA capability gate stays disabled
   (`PRODUCTION_GATE` false, executor `absent` in production builds).
10. Hardware qualification stays with the existing hardware gates
    F1-A2, F1-C, F1-D and F1-E.

Reducing code size never justifies removing a safety check. The
implementation keeps the nine mandatory invariants of the 2026-11-02
review:

1. Only the bound, canonical artifact may be selected.
2. Only the inactive slot is written; authorization is durable before
   erase, verified bytes before selection.
3. No trial confirms without the matching running identity, local health
   and a positively observed VALID.
4. At most one destructive execution per admitted operation; duplicates
   never renew rights.
5. Missing, damaged, incompatible or ambiguous state never authorizes
   another operation.
6. Published event identity is immutable; evidence is retired only after
   durable matching final receipts.
7. Hub success requires the installed and confirmed full identity, a
   distinct confirming boot and H3-B health; silence or ambiguity is
   `unknown`.
8. Association and marks never regress; lifecycle changes never relabel a
   running transaction or make a stale session authoritative.
9. Recovery preserves working firmware and provisioning where possible,
   has an explicit manual endpoint, and production stays gated.

---

## 1. Current-state facts versus proposed changes

### 1.1 Facts (re-verified for Revision 3)

T-4 and T-7 predate [fragment reassembly](../firmware/src/net/mqtt_client.cpp)
and the [Hub subscription](../hub/nodegarden/mqtt/client.py) to
`nodegarden/session/+/hello`. For the current build role and outstanding
hardware checks see [release enablement](OTA_RELEASE_ENABLEMENT.md) and
the P7 handoff (private record).

| # | Fact | Reference |
|---|---|---|
| T-1 | The node's MQTT client uses a **clean session** (`espMqttClient` 1.7.3 `_cleanSession(true)`; the firmware never calls `setCleanSession`). The broker queues nothing for an offline node. Retained messages and the client's RAM-held publishes remain possible. | pinned lib `MqttClient.cpp:32` |
| T-2 | Unacknowledged QoS 1 PUBLISH packets stay in the client's RAM outbox across a reconnect and are resent; they are lost on reboot. | pinned lib `MqttClient.cpp:306,507,718-748` |
| T-3 | PUBACK only means the broker has the message. | `firmware/src/net/mqtt_client.cpp:40-43` |
| T-4 | The parser emits one PUBLISH at a time; the payload callback may deliver consecutive **fragments** (`index`, `len`, `total`) of it. The firmware discards every fragment with `len != total`. The library topic buffer is 128 B. | pinned lib `Packets/Parser.cpp:304-313`; `mqtt_client.cpp:45-52` |
| T-5 | Client id = node id = the last three MAC bytes in hex. | `core/node_identity.cpp:20` |
| T-6 | The Hub uses a persistent session; the broker has `message_size_limit 262144`, credentials required, no TLS or ACL (checked-in configuration, not proof of the deployed broker). | `config/mosquitto/mosquitto.conf` |
| T-7 | The Hub subscribes `nodegarden/+/+`; four-level topics do not match. | `mqtt/client.py:202-217` |
| G-1 | `generation_number` is `UNIQUE (node_id, generation_number)`, `> 0`, allocated `MAX + 1`; strictly increasing within one database; a restored database regresses it. | migration `006`; `discovery_handler.py:182`; `flash/recovery.py:146` |
| G-2 | Reinstall recovery opens a new generation and restores config with `config_version = max(time(), prev + 1)`. | `flash/recovery.py` |
| G-3 | The node accepts a config whose `config_version` is a non-zero `uint32` strictly newer than its own; generation is not checked. | `config_validate.cpp:14-21` |
| D-a | `still_dispatchable()` requires `delivery_status = 'pending'`; `_deliver_one` publishes and then sets `sent`; after the ack timeout `sent` returns to `pending` and the same command is redelivered. | `operations.py:909-936`; `delivery.py` |
| D-b | Delivery requires `operation.state ∈ {queued, dispatched}`, then `global_enabled()` **and** `node_capable(conn, node)`, a node-only predicate. Creation separately yields `ota_in_progress` for any unresolved operation before calling `node_capable`. `node_reports_ota_capability()` returns `False`. | `delivery.py:408-413`; `operations.py:222-245,563-585` |
| D-c | `mark_dispatch_attempt()` commits the dispatch intent before the publish. | `operations.py:742-772` |
| D-d | `db.transaction()` is `BEGIN IMMEDIATE`, not nested-safe. | `db/sqlite.py:65-78` |
| D-e | Discovery inserts the `nodes` row in its own transaction on the first `hardware_info`; before that no `nodes` row exists. | `discovery_handler.py:150-163` |
| E-a | H3-B's event log is bounded (64 non-applied events). | `operations.py:327-356` |
| E-b | `installed` requires only `boot_id`; `confirmed` checks labels only, requires `img_state = valid` and a boot ≠ the installed boot. | `operations.py:1256-1301` |
| E-c | Creation returns `already_current` on label equality. | `operations.py:698-701` |
| N-1 | `nvs` 0x5000 (5 pages); app slots 0x140000; **no factory partition**. | `firmware/partitions.csv` |
| N-2 | `ng_cfg` stores two config blobs and `active_slot` as a **string** (`"a"`/`"b"`); blob length is not fixed. `ng_cal` grows per calibrated device. | `config_store.cpp:40-47,112-120` |
| N-3 | `initArduino()` erases NVS on `NO_FREE_PAGES` or `NEW_VERSION_FOUND`. | pinned `esp32-hal-misc.c:249-257` |
| N-4 | IDF 4.4.7 `nvs_get_stats().free_entries` adds `ENTRY_COUNT − used` per page, i.e. it **includes erased entries** awaiting garbage collection and the reserved free page. A free-entry count is not immediately writable tail space. | review F-09, pinned `nvs_page.cpp`, `nvs_pagemanager.cpp` (**VERIFY** in the host model, D-15) |
| U-1 | The Hub USB flasher writes a provisioning NVS image and the full bundle; whole-chip erase is the default. The bundle's `ota_data_initial` artifact is the **erased** `otadata` partition (8192 × `0xFF` at `0xE000`, sha256 `7d2c7ac4…`), so B-4's initial-contents path applies. | `flash/plan.py`, `flash/targets.py` |
| U-2 | The pinned PlatformIO upload writes bootloader, partition table, `boot_app0.bin` and the app; NVS is kept. **`boot_app0.bin` is not blank `otadata`** (corrected, issue #48): sector 0 holds `{seq 1, UNDEFINED}` with a valid CRC, sector 1 `{seq 0, UNDEFINED}` (sha256 `f94c5d78…`). That record is selectable, so the bootloader selects `ota_0` from it, never takes the initial-contents path, never writes VALID, and the running image reads `undefined`. The 0.2.0 / 0.2.1 bundles shipped this file as `ota_data_initial`; nodes installed from them are refused a baseline (correctly) until reinstalled from an erased-`otadata` bundle. | pinned `platform-build.py:209-215`; `hub/tests/fixtures/otadata/boot_app0-seq1-undefined.bin` |
| B-1 | Rollback enabled, no anti-rollback; deferred validation only with `NG_OTA_BENCH`. | `boot_validation.cpp:5-26` |
| B-2 | `BootValidation` maps any `esp_ota_get_state_partition()` error to `unknown`. The bench confirm path reads the post-call state and treats only VALID as success. | `boot_validation.cpp:33-38,76-87` |
| B-3 | `otadata` entry `{seq u32, label[20], state u32, crc u32}`; CRC covers `seq` only. **CRC-intact** = `seq ≠ 0xFFFFFFFF` and CRC correct. **Selectable** = CRC-intact and state ∉ {INVALID, ABORTED}. **Active** = the selectable entry with the higher `seq` (sector 0 on a tie). Slot = `(seq − 1) % 2`. | `otadata.py:69-110` (mirror of pinned IDF; **VERIFY**) |
| B-4 | At every boot the bootloader rewrites each PENDING_VERIFY entry as ABORTED, then selects the active entry and rewrites NEW as PENDING_VERIFY. With no selectable entry and no factory partition it boots `ota_0`; if both entries are blank or CRC-bad (initial contents) it then writes `{seq 1, VALID}` into sector 0 (`set_actual_ota_seq`). **A normal blank-`otadata` USB first boot therefore leaves `ota_0` VALID.** Each rewrite erases the sector and then programs it. | `otadata.py:150-203` (`after_load_writes`); review F-01 (**VERIFY**) |
| B-5 | `esp_ota_set_boot_partition(dest)` takes `seq` of the active entry, computes the smallest `new = (dest+1)%2 + 2i ≥ seq`, erases sector `1 − active` and programs `{new, NEW}`. A sequence is **reused** after a rollback: with `{1 VALID, 2 ABORTED}` the next selection of `ota_1` rewrites sector 1 with seq 2. `mark_valid` / `mark_invalid` rewrite the active entry's state in place. | review F-01, pinned `esp_ota_ops.c` (**VERIFY**) |
| I-1 | Embedded identity `NGFWID1|<version ≤64>|<build_hash ≤128>|`; build hashes include `-dirty`, `nogit`, `unknown`. | `build_identity.cpp:19`; `fwimage.py:546-553` |
| I-2 | Seed artifact: 1,055,952 B, SHA-256 `a937489a…5ad08b`, appended digest `a0d4afbc…d59f6a`. | `firmware.json`; both reviews |
| P-1 | A release node whose NVS was erased has no credentials (only dev builds seed them). | `main.cpp:211-225` |

### 1.2 Drift (recorded, not corrected here)

* Contract §2.4.5 speaks of the node's persistent session; the node uses
  a clean session (T-1).
* The `still_dispatchable()` docstring describes "the node's own session"
  queuing QoS 1 beyond the Hub's reach.
* The contract still describes F1-A1 as uncommitted.
* `current delivery.py` serialises commands with `json.dumps` and spaces;
  v1 commands need the canonical codec (B3).

---

## 2. Threat and failure model

### 2.1 Fault classes

| Class | What can happen | Required property | Mechanism |
|---|---|---|---|
| QoS 1 delay, reordering, duplication | Redelivery (D-a); DUP; RAM-outbox replay (T-2); loss after PUBACK; fragmentation (T-4). | Every message idempotent; no evidence counts as delivered on PUBACK; no order assumed. | Replay rules (§4.5.11); reassembly (§4.6); stop-and-wait outbox plus staged/final receipts (§10.1). |
| Hub restart | Crash between commit and publish. | Every decision the node depends on is committed before it is published and replayable. | §6.3, §10.1.3. |
| Hub database restored, or Hub replaced | Ordinal, sequence, grant revision, admissions, receipts regress. | Detect what surviving node evidence shows; a **known** restore is quarantined; recovery only through an operator re-anchor. No claim about histories both authorities lost. | §5.6. |
| Node reboot, watchdog, power loss | RAM state lost. | Every irreversible step is preceded by a durable record; recovery claims only what positive evidence shows. | §7, §8, §9. |
| NVS corruption, loss, format, full | One copy torn; namespace deleted; partition formatted (N-3); NVS full. | Absence never means "never executed"; no idle without a baseline; no failure claim from an older surviving record. | §5.5, §7.4, §9. |
| USB flashing | Full bundle; PlatformIO upload (U-2); raw app write. | Each path is recognised from evidence; none restores OTA eligibility by itself. | §5.7. |
| Hub generation change while offline | Removal, reassociation, recovery. | The boundary is the next grant; committed authorizations are not revoked. | §5.4, §6.5. |
| Old commands after recovery | In-flight or foreign messages. | OTA cannot start without a fresh session-bound Hub decision. Configuration freshness is **not** guaranteed (legacy, §5.8). | §5.8, §6. |
| Trusted LAN vs malicious client | Shared credentials, no TLS, no ACL. | Nothing in F1-B authenticates origin. | §2.3, D-12. |

### 2.2 Guarantees (PROPOSAL) and their limits

"Benign" means every participant follows the protocol, NVS, `otadata` and
the bootloader behave as modelled (TA-3), and nonces are unique and
unpredictable.

| # | Guarantee | Scope |
|---|---|---|
| G1 | A node erases its destination slot only after durably recording an authorization the Hub committed for that exact operation, boot, connection and admission nonce. | benign |
| G2 | A late, duplicated or post-recovery `ota` cannot cause a second destructive execution of the same operation while the node's mark, or the Hub's admission row for that operation, survives. After node journal loss, every operation the surviving Hub knows is fenced by the baseline floor. | benign; not across loss of both authorities (§5.6.4) |
| G3 | At most one positive admission decision per operation in the surviving Hub history; replay is byte-identical and never renews a window. | benign, one consistent database |
| G4 | The selected bytes equal the bound artifact hash and canonical length, verified at download and after readback; embedded labels equal the binding. | benign, also against an HTTP-only attacker |
| G5 | The node's association ordinal and operation mark never decrease. A baseline never lowers either. | benign |
| G6 | `succeeded` requires `installed` and positively observed `confirmed` evidence with the full binding identity, a different confirming boot and H3-B health. | node-reported evidence |
| G7 | Every durable node event that reaches a receipt-issuing Hub is retained there before the node retires it; it is applied to H3-B at most once and only after its predecessors were applied. | while the node journal survives |
| G8 | No terminal outcome is claimed without positive evidence for it (§9.1). Ambiguity is UNRESOLVED and becomes `unknown` at the Hub. | under TA-3 |
| G9 | Removal, generation change, TTL expiry or gate closure before the admission commit prevents execution; nothing revokes a committed authorization (D-11). | bounded window |
| G10 | Automatic rollback of a non-confirming image depends on the bootloader (F1-A2) and is qualified only physically (F1-E). | — |

Not guaranteed:

* exactly one completed installation;
* configuration freshness (legacy policy);
* any execution-once property after both the node journal and the Hub
  database are lost or regressed. Lost histories cannot be reconstructed,
  and a regressed Hub may reuse a lost operation's sequence number for a
  different command;
* anything against an authenticated malicious client.

### 2.3 Trust assumptions

* **TA-1** Trusted operator Hub, broker and LAN; every credentialed client
  follows the protocol; node ids are unique.
* **TA-2** 128-bit ids come from the hardware RNG after the RF subsystem
  started (D-13). **VERIFY** on bench.
* **TA-3** An interrupted NVS single-key write leaves the old value, the
  new value or an unreadable value; an interrupted `otadata` erase or
  program leaves the sector blank or not CRC-intact, never a CRC-intact
  entry with a different sequence; the bootloader and the OTA API behave as
  B-3..B-5 state. **VERIFY** (F1-A2/F1-E).
* **TA-4** Both images that can run during one transaction implement the
  same journal schema and event encoding (§10.4).
* **TA-5** (Revision 2's broker-ordering assumption) is **withdrawn**.
  Session promotion uses a challenge (§5.2); no safety property depends on
  delivery order.
* **TA-6** The Hub's SQLite file is honest and durable once committed.

---

## 3. Authority model

### 3.1 Who decides what

| Question | Authority | Others hold |
|---|---|---|
| Registration and generation | Hub SQLite (`nodes`, lifecycle history); `hardware_info` discovery is the only registration path. | The node's association is a cache, changed only by an accepted grant or baseline. |
| Order of generations | `generation_ordinal` = `generation_number`. | The node keeps the highest ordinal it accepted. |
| Operation order | Hub `op_seq_last`, never reused **within one surviving database**. | Node mark `hw_op_seq`, never decreasing. |
| Whether an operation may start | One immutable `ota_admissions` row. | The node records request, authorization and consumption. |
| Whether an operation already ran | Node mark and tombstone, Hub admission ledger. Neither proves non-execution. | — |
| What runs and what is selected | Bootloader, `otadata`, the node's hash of the running partition. | The Hub knows only what the node reports. |
| Installation outcome | H3-B, driven only by final ledger rows (§10.1). | — |
| Artifact bytes | H3-A store (SHA-256 and size). | The node verifies against the binding. |
| Time | Hub clock for TTL and deadlines; node monotonic clock for its windows. | — |

### 3.2 What a nonce does and does not prove

An echoed nonce or challenge proves that the answer was produced after the
question and lets the receiver match it. It does not prove the sender's
identity, and it does not prove that the sender's state is unchanged when
the answer arrives. Generation changes are therefore checked in the Hub's
admission transaction and again by the node before it uses an
authorization (G9).

### 3.3 Limits of a restored or replaced Hub database

A restored database is an older authority. It can be **detected** only
where the node's surviving evidence (ordinal, mark, configuration
generation) is newer than the database (§5.6.1). A restore that the
operator performs knowingly is **quarantined** by procedure until an
operator re-anchor (§5.6.3). An undetected restore combined with node
journal loss cannot be recognised automatically. The design then
guarantees only what §5.6.4 states, and never fabricates an outcome.

---

## 4. Wire protocol

### 4.1 Topics

All F1-B messages are QoS 1 and never retained.

| Topic | Direction | Messages | Why here |
|---|---|---|---|
| `nodegarden/session/{node_id}/hello` | node → Hub | `hello` | Four levels: not matched by `nodegarden/+/+` (T-7). Independent of provisioning state. |
| `nodegarden/session/{node_id}/grant` | Hub → node | `challenge`, `grant`, `baseline` | Same. |
| `nodegarden/{node_id}/cmd` (existing) | Hub → node | `ota` (v1), `ota_authorize`, `ota_receipt` | Existing provisioned command path. Old firmware ignores unknown `cmd` values without an ack (G-3). |
| `nodegarden/{node_id}/status` (existing) | node → Hub | `cmd:"ota"` messages: `admission_request`, durable events, stateless replies, `progress` | Existing OTA event route; v1 messages carry `ota_v`. |

The topic `node_id` must equal the payload `node_id` (session topics) or
the addressed node (command and status topics). A mismatch is dropped and
counted. The longest topic is 35 B.

### 4.2 Encoding, value domains and schema rules (v1)

Canonical encoding and schema validation are **separate** requirements.
A message is accepted only if it passes both, in this order: cap, canonical
re-serialisation, schema.

#### 4.2.1 Canonical encoding

* A JSON object of printable ASCII 0x20–0x7E.
* Keys sorted by byte value, no duplicates.
* Separators `,` and `:`, no whitespace.
* Integers in decimal, without sign, leading zero, fraction or exponent.
* Booleans `true` / `false`; no `null` (an optional field is omitted).
* Arrays contain only integers; nesting depth ≤ 2.

This is Python's `json.dumps(obj, sort_keys=True, separators=(",", ":"))`
for the permitted values. A receiver parses the bytes, re-serialises them
canonically and refuses anything that does not reproduce byte for byte.
No permitted string contains `"`, `\` or a control character, so no escape
ever occurs, and a message's length is the sum of its parts.

The canonical rule applies **only** to v1 OTA messages. They are
recognised by:

* a session topic; or
* `cmd` ∈ {`ota`, `ota_authorize`, `ota_receipt`} together with an `ota_v`
  field.

Legacy commands (`config`, `calibrate*`, `camera_capture`, `sleep`,
`on_demand`) keep their existing parser, spacing and limits.

#### 4.2.2 Schema rules

* **Whitelist.** Each message lists every field it may carry (§4.5). A
  field not listed for the message's variant is refused, as is a missing
  required field.
* **Types are exact.** A boolean is never an integer, an integer is never
  a string, and nothing is coerced.
* **Variants.** Where a message has variants, the variant is determined by
  one named field (`decision`, `phase`, `final`, `registration` or the
  presence of `journal.command_id`). Its field set is then fixed.
* **Versions.** `session_v` and `ota_v` must equal the version negotiated
  for the connection (§4.4); otherwise the message is refused.
* **Sentinels.** No identifier may be all zero: the record encoding uses
  all-zero bytes for "absent" (§7.2). A node or Hub that draws an all-zero
  random identifier draws again.

#### 4.2.3 Value domains

| Domain | Definition | Max bytes |
|---|---|---|
| `node_id` | `[0-9a-f]{6}` | 6 |
| `hex128` | `[0-9a-f]{32}`, not all `0` | 32 |
| `gen_id` | `gen_` + `hex128` | 36 |
| `adm_id` | `adm_` + `hex128` | 36 |
| `bsl_id` | `bsl_` + `hex128` | 36 |
| `cmd_id` | `cmd_` + `[0-9a-f]{16}`, not all `0` | 20 |
| `sha256` | `[0-9a-f]{64}` | 64 |
| `version_label` | `[0-9A-Za-z][0-9A-Za-z._+-]{0,31}` | 32 |
| `build_label` | `[0-9A-Za-z][0-9A-Za-z._+-]{0,39}` (covers `859c94d`, `-dirty`, `nogit`, `unknown`) | 40 |
| `target` | `[a-z0-9_]{1,16}` | 16 |
| `slot` | `ota_0` or `ota_1` | 5 |
| `url` | `http://` host [`:` port] `/api/ota/artifacts/` `sha256` `.bin`; host ≤ 63 B of `[a-z0-9.-]` (DNS labels) or dotted IPv4; port 1–65535 without leading zero; no userinfo, query or fragment; no redirect followed (D-9) | 163 |
| `u31` | integer 0 … 2147483647 | 10 |
| `pos31` | integer 1 … 2147483647 | 10 |
| `u32pos` | integer 1 … 4294967295 | 10 |
| `ver` | integer 1 … 255 | 3 |
| `window_s` | integer 1 … 86400 | 5 |
| `event_seq` | integer 1 … 3 | 1 |
| `bool` | `true` or `false` | 5 |
| `ver_set` | array of 1–4 distinct ascending `ver` | 17 |
| `seq_set0` | array of 0–3 distinct ascending `event_seq` (the empty array is legal) | 7 |
| `seq_set1` | array of 1–3 distinct ascending `event_seq` | 7 |
| `tok:<set>` | exactly one token of the closed set below | longest token |
| `="x"` / `=n` | that exact constant | its length |

**Closed token sets.** Every token matches `[a-z][a-z0-9_]{0,31}`. A code
table in `firmware/src/ota/codes.h` and `hub/nodegarden/ota/protocol.py`
maps each token to its record code; codes are append-only and never
reused (§7.2.1).

| Set | Tokens |
|---|---|
| `hello_reason` | `connect`, `retry`, `refresh` |
| `reset_reason` | `poweron`, `ext`, `sw`, `panic`, `int_wdt`, `task_wdt`, `wdt`, `deepsleep`, `brownout`, `sdio`, `unknown` |
| `img_state` | `valid`, `pending_verify`, `new`, `invalid`, `aborted`, `undefined`, `no_entry`, `error` |
| `journal_state` | `absent`, `initializing`, `idle`, `active`, `unresolved`, `degraded`, `external_change`, `exhausted`, `protocol_error`, `corrupt`, `conflict`, `inconsistent`, `unreadable`, `read_error` |
| `phase` | `admit_requested`, `authorized`, `verified`, `selected`, `trial`, `confirmed`, `done_failed`, `done_rolled_back`, `unresolved` |
| `unresolved_reason` | `journal_degraded`, `switch_ambiguous`, `foreign_otadata`, `identity_mismatch`, `selection_contradiction`, `unclassified` |
| `fence` | `regressed`, `conflict` |
| `executor` | `absent`, `test_fake`, `ready` |
| `registration` | `active`, `removed`, `unknown`, `recovery_pending` |
| `authority` | `ok`, `fenced_regressed`, `fenced_conflict`, `quarantined` |
| `baseline_kind` | `automatic`, `operator` |
| `baseline_from` | `absent`, `degraded`, `external_change`, `unresolved`, `exhausted`, `corrupt`, `conflict`, `inconsistent`, `protocol_error` |
| `decision` | `authorized`, `refused` |
| `admission_refusal` | `unknown_operation`, `binding_mismatch`, `operation_not_admissible`, `transport_closed`, `dispatch_expired`, `registration_changed`, `authority_fenced`, `session_mismatch`, `gate_closed`, `source_mismatch`, `nonce_reused`, `artifact_unavailable`, `already_admitted`, `admission_conflict` |
| `failed_phase` | `admission`, `download`, `verify`, `switch` |
| `failed_reason` | `not_authorized`, `admission_timeout`, `admission_interrupted`, `generation_replaced`, `journal_write_failed`, `http_error`, `short_body`, `write_failed`, `install_timeout`, `interrupted`, `checksum_mismatch`, `image_invalid`, `readback_mismatch`, `noncanonical_image`, `target_label_mismatch`, `incompatible_target_protocol`, `otadata_changed`, `interrupted_before_switch`, `switch_rejected` |
| `rollback_reason` | `trial_reset`, `trial_rejected`, `not_confirmed`, `fallback_boot`, `rollback_unspecified` |
| `dest_img_state` | `pending_verify`, `aborted`, `invalid`, `not_intact` |
| `reject_reason` | `protocol_unsupported`, `protocol_invalid`, `fingerprint_invalid`, `fingerprint_conflict`, `stale_operation`, `ota_in_progress`, `journal_not_ready`, `target_mismatch`, `image_too_large`, `url_invalid`, `running_image_unconfirmed`, `executor_absent`, `storage_insufficient`, `journal_write_failed`, `otadata_precondition`, `record_seq_reserve`, `rng_unavailable`, `identity_unavailable` |
| `disposition` | `applied`, `retained`, `superseded`, `orphan`, `rejected_protocol`, `conflict`, `awaiting_predecessor` |

**`protocol_unsupported`** keeps its place and code in `reject_reason`;
the v1 schema is unchanged. Firmware sends it only for an H3-B `ota`
without `ota_v`, in the H3-B event envelope of §4.5.12, never in a v1
`rejected` (§4.5.8): such a command has no `op_seq` to echo. A v1 `ota`
that fails step 1 of §4.5.4 is `protocol_invalid`.

**Which `failed` reason belongs to which phase** (checked by the schema
and by record validation, V14):

| `phase` | Permitted `reason` |
|---|---|
| `admission` | `not_authorized`, `admission_timeout`, `admission_interrupted`, `generation_replaced`, `journal_write_failed` |
| `download` | `http_error`, `short_body`, `write_failed`, `install_timeout`, `interrupted`, `generation_replaced`, `journal_write_failed` |
| `verify` | `checksum_mismatch`, `image_invalid`, `readback_mismatch`, `noncanonical_image`, `target_label_mismatch`, `incompatible_target_protocol`, `otadata_changed`, `install_timeout`, `generation_replaced`, `journal_write_failed` |
| `switch` | `install_timeout`, `generation_replaced`, `interrupted_before_switch`, `switch_rejected` |

**Label limits.** The v1 limits are stricter than H3-B (label 128) and the
F1-A1 identity parser (version 64). An artifact whose labels do not fit v1
cannot be bound to a v1 operation: creation refuses with
`label_not_v1_encodable` (§10.5). Legacy behaviour is unchanged.

#### 4.2.4 Integer widths and exhaustion

| Value | Width at the source | At the limit |
|---|---|---|
| `conn_seq`, `hello_seq` | node RAM `u32`, wire `pos31` | the node stops OTA for the boot and restarts at the next idle point; unreachable in practice |
| `uptime_s` | wire `u31` | saturates at 2147483647 (diagnostic only) |
| `grant_rev` | Hub `u31` | a transaction that would exceed it aborts (fail closed); unreachable in practice |
| `generation_ordinal` | Hub lifecycle number | a number above 2147483647 cannot be granted: `authority: quarantined`; no automatic recovery is defined (unreachable) |
| `op_seq` | Hub `op_seq_last` | creation refuses `op_seq_exhausted` (§6.6) |
| `record_seq` | node `u32` | admission needs `record_seq ≤ 0xFFFFFFE0` (`record_seq_reserve`); an idle record above it reports `exhausted`, which a baseline resets (§5.5.4); no write beyond 0xFFFFFFFE |
| `config_version` | node `uint32` (G-3) | re-anchor refuses if the next version would exceed 4294967295 (§5.6.3) |
| IDF `ota_seq` | `u32` | admission refuses `otadata_precondition` if the active `seq` exceeds 0xFFFFFFF0 |

**Message caps (canonical bytes; refused before parsing when larger).**

| Direction | Cap | Largest v1 message, worst case |
|---|---|---|
| Hub → node, any v1 message | 768 B | `ota` 646 B |
| node → Hub, `hello` | 1536 B | 1228 B |
| node → Hub, any other v1 message | 768 B | `admission_request` 677 B; largest durable event `rolled_back` 550 B |
| Hub ledger `payload_json` | 768 B | same |

"Worst case" is computed from the whitelists of §4.5: every field of a
variant present, strings at their domain maximum, the longest token of
each closed set, integers at their maximum width and arrays at their
maximum length (Appendix A).

### 4.3 Identifiers

| Field | Created by | Lifetime / uniqueness | Persisted by the node? |
|---|---|---|---|
| `boot_id` | node RNG, after RF start (D-13) | one boot | yes, in the transaction fields that need it |
| `conn_seq` | node RAM counter from 1 per boot | one connection | no |
| `hello_seq` | node RAM counter per connection | orders hellos in a connection | no |
| `session_nonce` | node RNG per connection | one connection | yes (admitting connection) |
| `challenge` | Hub RNG per candidate session | one promotion | no |
| `grant_rev` | Hub, per node, never decreasing | one grant body | yes (diagnostic) |
| `generation_ordinal` | Hub `generation_number` | per node, increasing in one database | yes |
| `baseline_id` | Hub RNG | one baseline decision | yes |
| `command_id` | Hub (`cmd_` + 16 hex) | one operation | yes |
| `op_seq` | Hub, per node | one operation | yes |
| `fingerprint` | both | immutable per operation | yes |
| `admission_nonce` | node RNG | one admission attempt | yes |
| `admission_id` | Hub RNG | the positive decision | yes |
| `event_seq` | fixed: 1 `accepted`, 2 `installed`, 3 terminal | one event | yes |
| `payload_sha256` | node | SHA-256 of the event's canonical bytes | yes |

**Fingerprint** (unchanged): lowercase hex SHA-256 over the ASCII bytes

```
"NGOTA-FP1\n" command_id "\n" node_generation "\n" op_seq "\n"
artifact_sha256 "\n" size "\n" url_path "\n" target_version "\n"
target_build_hash "\n" firmware_target "\n"
```

where `url_path` = `/api/ota/artifacts/<artifact_sha256>.bin`. The host is
excluded. No domain contains LF. The fingerprint detects canonicalisation
drift and conflicting reuse; it is not authentication.

### 4.4 Versions, execution versus evidence, and the four predicates

**Negotiation.** The hello lists exact sets `supports.session`,
`supports.ota`, `supports.journal_r` and `supports.journal_w`. For each
protocol the Hub selects the **highest value present in both** its own set
and the node's, and never uses `≥`.

`ota_v` is present in a grant whenever a common OTA version exists **and**
the registration is `active`, `removed` or `recovery_pending`, **whatever
the authority**. A negotiated `ota_v` permits:

* **evidence exchange** in every such grant: durable events from node to
  Hub, and `ota_receipt` from Hub to node;
* **execution** only when `registration = active` and `authority = ok`:
  `ota`, `admission_request` and `ota_authorize`.

A fenced or quarantined node therefore drains the evidence of a
previously authorized transaction, but starts nothing new (F-11). An
`unknown` registration (no `nodes` row) negotiates no `ota_v`; its events
wait in the node journal.

`executor` (hello) is separate from protocol support. The table and
predicates below are the design proposal. Under the later
[build decision](OTA_RELEASE_ENABLEMENT.md#2-superseded-historical-restrictions),
`ready` describes the executor and deferred validation flags. It certifies
no hardware result. [Current creation and dispatch checks](../hub/nodegarden/ota/admission.py)
also enforce the active grant. Creation checks the operation counter.
Dispatch rechecks the grant, authority and fences for that operation.

| `executor` | Meaning | Who may send it |
|---|---|---|
| `absent` | No executor in this build | every production build until F1-E |
| `test_fake` | Fake executor behind a test-only build flag | dev/test builds; accepted only by an injected test gate, never by `PRODUCTION_GATE` |
| `ready` | Qualified executor | only after F1-C/D and F1-A2/F1-E, with a separate enablement decision |

**Predicates (PROPOSAL).** All are evaluated on the **live** session
(§5.2).

1. **Protocol compatibility** `ota_protocol_compatible(node)`:
   * live session with `session_v = 1` and `ota_v = 1`;
   * `journal_r` and `journal_w` include 1.
2. **Creation readiness** `ota_creation_ready(node)`. This defines O-14,
   replaces `node_reports_ota_capability()` at creation, and is called by
   `_eligibility_problems()` **after** the existing H3-B unresolved-operation
   check, which stays separate. It requires:
   * (1), and the gate accepts the session's `executor`;
   * the snapshot is at most 900 s old;
   * `journal.state = idle`;
   * `running.img_state = valid` with running identity reported;
   * association = active generation and ordinal;
   * no Hub fence or quarantine and no node fence;
   * the global gate is open.
3. **Continuation eligibility** `ota_may_continue(node, op)`, used only by
   admission (A7). It requires (1), the request from the live session, the
   gate accepting that session's `executor`, and the global gate open. It
   does **not** require `idle`.
4. **Dispatch eligibility** `ota_dispatch_eligible(node, op)`, which
   replaces the node-only `node_capable(conn, node)` call at
   `delivery.py:410-413` with an **operation-relative** gate callable.
   Production returns false. It requires all of:
   * the global gate is open and the gate accepts the session's
     `executor`;
   * (1);
   * no Hub fence or quarantine;
   * `op.protocol_v = 1`, `op.state ∈ {queued, dispatched}`, and
     `registration_generation = op.node_generation`;
   * `unresolved_operation(node)` is `op` itself: no **other** unresolved
     operation exists;
   * the snapshot shows either:
     * `journal.state = idle`, at most 900 s old (first dispatch, or a
       redelivery the node never received); or
     * a transaction with `journal.command_id = op.command_id` (the node
       already holds this operation, and redelivery only triggers its
       replay rules).

   Any other snapshot holds the transport without publishing. This
   includes a transaction for another command, any non-idle state not
   bound to `op`, or a snapshot that is missing or stale.

**Refresh.** The node sends a `refresh` hello every 300 s once granted,
and immediately after:

* a journal state change;
* a baseline or retirement write;
* an association change.

The Hub updates the snapshot in place. A refresh never creates a session
and never reopens an admission.

**`img_state`.** The value is reported from `esp_ota_get_state_partition`
of the running partition:

* `no_entry` is reported only for `ESP_ERR_NOT_FOUND`;
* `error` is reported for any other API error;
* every other value is the state token.

Only `valid` is ready or baseline-eligible. Under B-4, `no_entry` is not
the expected result of a USB install: it is reported, refused, and
resolved only by a USB reinstall (§5.7).

### 4.5 Message catalogue

Examples are pretty-printed; the wire form is §4.2.1. Every message has a
field table: **Presence** names the variants in which the field exists
(`all` = every variant) and whether it is `req` or `opt`. Sizes are
canonical bytes.

#### 4.5.1 `hello` (node → Hub)

Variants: `idle` (no transaction fields) and `txn` (the selected journal
record holds a transaction).

**Fields of `hello`**

| Field | Domain | Presence |
|---|---|---|
| `msg` | `="hello"` | all: req |
| `session_v` | `ver` | all: req |
| `node_id` | `node_id` | all: req |
| `boot_id` | `hex128` | all: req |
| `conn_seq` | `pos31` | all: req |
| `hello_seq` | `pos31` | all: req |
| `session_nonce` | `hex128` | all: req |
| `reason` | `tok:hello_reason` | all: req |
| `challenge` | `hex128` | all: opt |
| `reset_reason` | `tok:reset_reason` | all: req |
| `uptime_s` | `u31` | all: req |
| `provisioned` | `bool` | all: req |
| `cfg.node_generation` | `gen_id` | all: opt |
| `cfg.config_version` | `u32pos` | all: opt |
| `assoc.node_generation` | `gen_id` | all: opt |
| `assoc.generation_ordinal` | `pos31` | all: opt |
| `assoc.grant_rev` | `u31` | all: opt |
| `assoc.baseline_id` | `bsl_id` | all: opt |
| `assoc.fence` | `tok:fence` | all: opt |
| `running.slot` | `slot` | all: req |
| `running.img_state` | `tok:img_state` | all: req |
| `running.fw_version` | `version_label` | all: req |
| `running.fw_build_hash` | `build_label` | all: req |
| `running.app_sha256` | `sha256` | all: opt |
| `running.image_len` | `pos31` | all: opt |
| `journal.state` | `tok:journal_state` | all: req |
| `journal.op_seq_mark` | `u31` | all: opt |
| `journal.problem` | `tok:unresolved_reason` | all: opt |
| `journal.command_id` | `cmd_id` | txn: req |
| `journal.op_seq` | `pos31` | txn: req |
| `journal.phase` | `tok:phase` | txn: req |
| `journal.pending` | `seq_set0` | txn: req |
| `supports.session` | `ver_set` | all: req |
| `supports.ota` | `ver_set` | all: req |
| `supports.journal_r` | `ver_set` | all: req |
| `supports.journal_w` | `ver_set` | all: req |
| `executor` | `tok:executor` | all: req |

**Conditional rules.**

* `challenge` is present in every hello sent after a challenge for this
  connection was received.
* `cfg` (both fields) is present iff a configuration is stored.
* `assoc.*` is present iff a journal record was selected (§7.4): states
  `initializing`, `idle`, `active`, `unresolved`, `degraded`,
  `external_change`, `exhausted` and `protocol_error`.
  * `assoc.fence` is present iff a fence is recorded or held in RAM.
* `running.app_sha256` and `running.image_len` are present together, iff
  the running identity was computed (§10.3).
* `journal.op_seq_mark` is present iff a mark is known:
  * the selected record's mark;
  * for `conflict` and `inconsistent`, the maximum mark of every
    CRC-correct schema-1 copy;
  * absent for `absent`, `corrupt`, `unreadable` and `read_error`.
* `journal.problem` is present iff `journal.state = unresolved`.
* `journal.pending` lists the present slots without a final receipt in
  this boot. It is empty (`[]`) in ADMIT_REQUESTED and once every slot is
  final.

**Sending.** After each MQTT connection and subscription the node sends:

* `connect`;
* then `retry` every 15 s, backing off to 60 s, until a grant with
  `registration = active` answers;
* then `refresh` (§4.4).

A new connection gets a new `session_nonce` and `conn_seq`. Nothing is
written to send a hello.

<!-- example: hello/idle -->
```json
{
  "msg": "hello",
  "session_v": 1,
  "node_id": "3c71bf",
  "boot_id": "9f2c4e1a7b3d5f6081a2b3c4d5e6f708",
  "conn_seq": 1,
  "hello_seq": 2,
  "session_nonce": "5d1f0c9e8a7b6c5d4e3f2a1b0c9d8e7f",
  "reason": "retry",
  "challenge": "e3b0c44298fc1c149afbf4c8996fb924",
  "reset_reason": "poweron",
  "uptime_s": 22,
  "provisioned": true,
  "cfg": {
    "node_generation": "gen_7c2e9a41d05b38f6e1a2c3d4b5f60718",
    "config_version": 1793600000
  },
  "assoc": {
    "node_generation": "gen_7c2e9a41d05b38f6e1a2c3d4b5f60718",
    "generation_ordinal": 3,
    "grant_rev": 12,
    "baseline_id": "bsl_1a2b3c4d5e6f708192a3b4c5d6e7f809"
  },
  "running": {
    "slot": "ota_0",
    "img_state": "valid",
    "fw_version": "0.1.0",
    "fw_build_hash": "859c94d",
    "app_sha256": "a937489aaf4a0e39cf85ed00e159f8a6534aa3eeeb977bb36bcec6945c5ad08b",
    "image_len": 1055952
  },
  "journal": {
    "state": "idle",
    "op_seq_mark": 4
  },
  "supports": {
    "session": [
      1
    ],
    "ota": [
      1
    ],
    "journal_r": [
      1
    ],
    "journal_w": [
      1
    ]
  },
  "executor": "test_fake"
}
```

<!-- example: hello/txn -->
```json
{
  "msg": "hello",
  "session_v": 1,
  "node_id": "3c71bf",
  "boot_id": "9f2c4e1a7b3d5f6081a2b3c4d5e6f708",
  "conn_seq": 1,
  "hello_seq": 3,
  "session_nonce": "5d1f0c9e8a7b6c5d4e3f2a1b0c9d8e7f",
  "reason": "refresh",
  "challenge": "e3b0c44298fc1c149afbf4c8996fb924",
  "reset_reason": "poweron",
  "uptime_s": 341,
  "provisioned": true,
  "cfg": {
    "node_generation": "gen_7c2e9a41d05b38f6e1a2c3d4b5f60718",
    "config_version": 1793600000
  },
  "assoc": {
    "node_generation": "gen_7c2e9a41d05b38f6e1a2c3d4b5f60718",
    "generation_ordinal": 3,
    "grant_rev": 12,
    "baseline_id": "bsl_1a2b3c4d5e6f708192a3b4c5d6e7f809"
  },
  "running": {
    "slot": "ota_0",
    "img_state": "valid",
    "fw_version": "0.1.0",
    "fw_build_hash": "859c94d",
    "app_sha256": "a937489aaf4a0e39cf85ed00e159f8a6534aa3eeeb977bb36bcec6945c5ad08b",
    "image_len": 1055952
  },
  "journal": {
    "state": "active",
    "op_seq_mark": 5,
    "command_id": "cmd_5a1b2c3d4e5f6071",
    "op_seq": 5,
    "phase": "admit_requested",
    "pending": []
  },
  "supports": {
    "session": [
      1
    ],
    "ota": [
      1
    ],
    "journal_r": [
      1
    ],
    "journal_w": [
      1
    ]
  },
  "executor": "test_fake"
}
```

**Size.** Examples 873 B (`idle`) and 964 B (`txn`); worst case
1228 B; cap 1536 B.

#### 4.5.2 `grant` (Hub → node, `nodegarden/session/{id}/grant`)

Variants: `active` (`registration = active`) and `other`.

**Fields of `grant`**

| Field | Domain | Presence |
|---|---|---|
| `msg` | `="grant"` | all: req |
| `session_v` | `ver` | all: req |
| `node_id` | `node_id` | all: req |
| `boot_id` | `hex128` | all: req |
| `conn_seq` | `pos31` | all: req |
| `session_nonce` | `hex128` | all: req |
| `grant_rev` | `u31` | all: req |
| `registration` | `tok:registration` | all: req |
| `node_generation` | `gen_id` | active: req |
| `generation_ordinal` | `pos31` | active: req |
| `authority` | `tok:authority` | active: req |
| `ota_v` | `ver` | all: opt |

* `registration`:
  * `active`: a `nodes` row without `removed_at`;
  * `removed`;
  * `unknown`: no `nodes` row. A stateless answer with `grant_rev = 0`
    (§5.2);
  * `recovery_pending`: the hello reports `provisioned: false` or no
    `cfg` while the Hub records a provisioned registration.
* `ota_v`: §4.4.
* **Node acceptance.** The exact `node_id`, `boot_id`, `conn_seq` and
  `session_nonce` of the live connection, and a `grant_rev` not lower than
  the last grant applied in this connection. An equal `grant_rev` with a
  different body is a protocol error for the connection: ignored, counted
  and reported. Generation rules are in §5.3.
* **Protocol error: authority revoked for the connection (C-6).** "Ignored"
  means the conflicting body is never applied. "Counted and reported"
  means a node counter and a local log entry; no wire message reports it.
  The protocol error also ends the connection's OTA authority at once:
  the grant applied before it no longer counts as applied, so the node is
  not GRANTED, no `ota` or `baseline` is authorized and no `ota_v` is
  negotiated, and every later `grant` of this connection is ignored (a
  higher `grant_rev` and an identical duplicate included). A grant is
  accepted again only in a new connection, with a new `conn_seq` and
  `session_nonce`. The node neither disconnects nor restarts for it, and
  nothing is persisted. An identical duplicate of the applied grant, a
  lower `grant_rev` and a grant for another connection are not protocol
  errors and change nothing.

<!-- example: grant/active -->
```json
{
  "msg": "grant",
  "session_v": 1,
  "node_id": "3c71bf",
  "boot_id": "9f2c4e1a7b3d5f6081a2b3c4d5e6f708",
  "conn_seq": 1,
  "session_nonce": "5d1f0c9e8a7b6c5d4e3f2a1b0c9d8e7f",
  "grant_rev": 12,
  "registration": "active",
  "node_generation": "gen_7c2e9a41d05b38f6e1a2c3d4b5f60718",
  "generation_ordinal": 3,
  "authority": "ok",
  "ota_v": 1
}
```

<!-- example: grant/other -->
```json
{
  "msg": "grant",
  "session_v": 1,
  "node_id": "3c71bf",
  "boot_id": "9f2c4e1a7b3d5f6081a2b3c4d5e6f708",
  "conn_seq": 1,
  "session_nonce": "5d1f0c9e8a7b6c5d4e3f2a1b0c9d8e7f",
  "grant_rev": 0,
  "registration": "unknown"
}
```

**Size.** Examples 303 B / 196 B; worst case 357 B.

#### 4.5.3 `baseline` (Hub → node, `nodegarden/session/{id}/grant`)

**Fields of `baseline`**

| Field | Domain | Presence |
|---|---|---|
| `msg` | `="baseline"` | all: req |
| `session_v` | `ver` | all: req |
| `node_id` | `node_id` | all: req |
| `boot_id` | `hex128` | all: req |
| `conn_seq` | `pos31` | all: req |
| `session_nonce` | `hex128` | all: req |
| `grant_rev` | `pos31` | all: req |
| `baseline_id` | `bsl_id` | all: req |
| `kind` | `tok:baseline_kind` | all: req |
| `node_generation` | `gen_id` | all: req |
| `generation_ordinal` | `pos31` | all: req |
| `op_seq_floor` | `u31` | all: req |
| `expect_journal` | `tok:baseline_from` | all: req |
| `expect_slot` | `slot` | all: req |
| `expect_app_sha256` | `sha256` | all: req |
| `expect_image_len` | `pos31` | all: req |

* **Meaning.** One immutable Hub decision for one context (session,
  `grant_rev`, evidence digest; §5.5.2). It lets the node leave state
  `expect_journal` by a two-copy initialization (§5.5.4) that sets:
  * association = (`node_generation`, `generation_ordinal`);
  * mark = max(every surviving mark, `op_seq_floor`).
* **Binding.** The node accepts it only under §5.5.3: the `grant_rev`
  applied in this connection, with the same generation and ordinal, and
  matching evidence.
* **Idempotency.**
  * The same context is answered with the same bytes.
  * A node that already holds this `baseline_id` writes nothing, unless it
    is `initializing`; then it completes I2 locally (§5.5.4).
  * A different context produces a different decision. The node accepts
    only the one that matches its present grant and evidence.

<!-- example: baseline/all -->
```json
{
  "msg": "baseline",
  "session_v": 1,
  "node_id": "3c71bf",
  "boot_id": "9f2c4e1a7b3d5f6081a2b3c4d5e6f708",
  "conn_seq": 1,
  "session_nonce": "5d1f0c9e8a7b6c5d4e3f2a1b0c9d8e7f",
  "grant_rev": 12,
  "baseline_id": "bsl_1a2b3c4d5e6f708192a3b4c5d6e7f809",
  "kind": "automatic",
  "node_generation": "gen_7c2e9a41d05b38f6e1a2c3d4b5f60718",
  "generation_ordinal": 3,
  "op_seq_floor": 4,
  "expect_journal": "absent",
  "expect_slot": "ota_0",
  "expect_app_sha256": "a937489aaf4a0e39cf85ed00e159f8a6534aa3eeeb977bb36bcec6945c5ad08b",
  "expect_image_len": 1055952
}
```

**Size.** Example 506 B; worst case 555 B.

#### 4.5.4 `ota` (Hub → node, `nodegarden/{id}/cmd`), v1

**Fields of `ota`**

| Field | Domain | Presence |
|---|---|---|
| `cmd` | `="ota"` | all: req |
| `ota_v` | `ver` | all: req |
| `command_id` | `cmd_id` | all: req |
| `node_generation` | `gen_id` | all: req |
| `op_seq` | `pos31` | all: req |
| `artifact_sha256` | `sha256` | all: req |
| `size` | `pos31` | all: req |
| `url` | `url` | all: req |
| `target_version` | `version_label` | all: req |
| `target_build_hash` | `build_label` | all: req |
| `firmware_target` | `target` | all: req |
| `fingerprint` | `sha256` | all: req |

<!-- example: ota/all -->
```json
{
  "cmd": "ota",
  "ota_v": 1,
  "command_id": "cmd_5a1b2c3d4e5f6071",
  "node_generation": "gen_7c2e9a41d05b38f6e1a2c3d4b5f60718",
  "op_seq": 5,
  "artifact_sha256": "6f0c2a7d9e1b4c3a8d5f6e7a0b1c2d3e4f5a6b7c8d9e0f1a2b3c4d5e6f708192",
  "size": 1084704,
  "url": "http://nodegarden.local:8000/api/ota/artifacts/6f0c2a7d9e1b4c3a8d5f6e7a0b1c2d3e4f5a6b7c8d9e0f1a2b3c4d5e6f708192.bin",
  "target_version": "0.2.0",
  "target_build_hash": "4be1c7d",
  "firmware_target": "esp32",
  "fingerprint": "63f63d93b6ffc225789630a1aba7fc295fc59784a611f0b208417cde09f3f72e"
}
```

This is H3-B's payload plus `ota_v`, `op_seq` and `fingerprint`. The
fingerprint is computed from these exact values (Appendix A).

**Node validation, in order** (nothing durable before step 9):

1. Cap, canonical form, schema (§4.2) and a negotiated `ota_v`. If
   `command_id`, `node_generation` and `op_seq` parse, the answer is
   stateless `rejected` / `protocol_invalid`; otherwise the command is
   ignored.
2. A granted connection with `registration = active`, `authority = ok`,
   `node_generation` = association, and no node fence. Otherwise it is
   ignored without a reply; the Hub's transport retries. The live grant's
   (`g`, `o`) must equal the association; while a newer grant awaits
   adoption (§5.3), a duplicate is ignored too (C-5).
3. The recomputed fingerprint equals the received one; otherwise
   `rejected` / `fingerprint_invalid`.
4. Same `command_id` as the active transaction: the same fingerprint is a
   replay (§4.5.11); a different one is `rejected` /
   `fingerprint_conflict`.
5. `op_seq ≤ hw_op_seq` and not the active transaction: `rejected` /
   `stale_operation`.
6. Journal not `idle`: `rejected` / `ota_in_progress` (a transaction) or
   `journal_not_ready` (every other state). `idle` with the running slot
   unobserved is `journal_not_ready` too (§7.4, C-4); an uncomputed
   identity is refused at step 9.
7. Target checks, refusing with:
   * `target_mismatch` if `firmware_target` is not this build's;
   * `image_too_large` if `size` exceeds the inactive slot;
   * `url_invalid` if the URL path is not `url_path`;
   * `running_image_unconfirmed` if the running `img_state` is not
     `valid`;
   * `executor_absent`.
8. Running `app_sha256` and `image_len` equal the artifact →
   `already_current`. Labels alone never qualify.
9. Admission preconditions, refusing with:
   * `storage_insufficient`: the storage filter (§7.7) fails;
   * `record_seq_reserve`: `record_seq > 0xFFFFFFE0`;
   * `rng_unavailable`: the RNG is not RF-backed;
   * `identity_unavailable`: the running identity is not computed;
   * `otadata_precondition`: the raw `otadata` read fails, there is no
     active entry, the active entry is not `valid`, it is not in the
     running (source) slot, or its `seq` exceeds 0xFFFFFFF0.

   If all hold, write ADMIT_REQUESTED (T01). When it is DURABLE, send
   `admission_request`. Otherwise `rejected` / `journal_write_failed`.

**Size.** Example 513 B; worst case 646 B.

#### 4.5.5 `admission_request` (node → Hub, status topic)

**Fields of `admission_request`**

| Field | Domain | Presence |
|---|---|---|
| `cmd` | `="ota"` | all: req |
| `status` | `="admission_request"` | all: req |
| `ota_v` | `ver` | all: req |
| `command_id` | `cmd_id` | all: req |
| `node_generation` | `gen_id` | all: req |
| `op_seq` | `pos31` | all: req |
| `fingerprint` | `sha256` | all: req |
| `boot_id` | `hex128` | all: req |
| `session_nonce` | `hex128` | all: req |
| `admission_nonce` | `hex128` | all: req |
| `source_slot` | `slot` | all: req |
| `source_app_sha256` | `sha256` | all: req |
| `source_image_len` | `pos31` | all: req |
| `source_fw_version` | `version_label` | all: req |
| `source_fw_build_hash` | `build_label` | all: req |
| `dest_slot` | `slot` | all: req |

<!-- example: admission_request/all -->
```json
{
  "cmd": "ota",
  "status": "admission_request",
  "ota_v": 1,
  "command_id": "cmd_5a1b2c3d4e5f6071",
  "node_generation": "gen_7c2e9a41d05b38f6e1a2c3d4b5f60718",
  "op_seq": 5,
  "fingerprint": "63f63d93b6ffc225789630a1aba7fc295fc59784a611f0b208417cde09f3f72e",
  "boot_id": "9f2c4e1a7b3d5f6081a2b3c4d5e6f708",
  "session_nonce": "5d1f0c9e8a7b6c5d4e3f2a1b0c9d8e7f",
  "admission_nonce": "0a9b8c7d6e5f40312a3b4c5d6e7f8091",
  "source_slot": "ota_0",
  "source_app_sha256": "a937489aaf4a0e39cf85ed00e159f8a6534aa3eeeb977bb36bcec6945c5ad08b",
  "source_image_len": 1055952,
  "source_fw_version": "0.1.0",
  "source_fw_build_hash": "859c94d",
  "dest_slot": "ota_1"
}
```

* **Kind.** A request/response exchange, not a durable event: no
  `event_seq`, no receipt; correlated by `admission_nonce`.
* **Persistence.** ADMIT_REQUESTED holds every field above plus the
  `otadata` snapshot and its prediction; it is durable before the first
  send.
* **Retries.** Identical bytes every 15 s and on a duplicate `ota`,
  within `admission_wait_s` (60 s) of the first send (monotonic, never
  extended). Never resent after a disconnect or reboot: the transaction
  then ends `failed` / `admission_interrupted` (T03, R-A1).

**Size.** Example 603 B; worst case 677 B.

#### 4.5.6 `ota_authorize` (Hub → node, `nodegarden/{id}/cmd`)

Variants: `authorized` and `refused` (by `decision`).

**Fields of `ota_authorize`**

| Field | Domain | Presence |
|---|---|---|
| `cmd` | `="ota_authorize"` | all: req |
| `ota_v` | `ver` | all: req |
| `decision` | `tok:decision` | all: req |
| `admission_nonce` | `hex128` | all: req |
| `boot_id` | `hex128` | all: req |
| `session_nonce` | `hex128` | all: req |
| `command_id` | `cmd_id` | all: req |
| `node_generation` | `gen_id` | all: req |
| `op_seq` | `pos31` | all: req |
| `fingerprint` | `sha256` | all: req |
| `admission_id` | `adm_id` | authorized: req |
| `start_within_s` | `window_s` | authorized: req |
| `install_within_s` | `window_s` | authorized: req |
| `reason` | `tok:admission_refusal` | refused: req |

<!-- example: ota_authorize/authorized -->
```json
{
  "cmd": "ota_authorize",
  "ota_v": 1,
  "decision": "authorized",
  "admission_id": "adm_3e5f7a9b1c2d4e6f8091a2b3c4d5e6f7",
  "admission_nonce": "0a9b8c7d6e5f40312a3b4c5d6e7f8091",
  "boot_id": "9f2c4e1a7b3d5f6081a2b3c4d5e6f708",
  "session_nonce": "5d1f0c9e8a7b6c5d4e3f2a1b0c9d8e7f",
  "command_id": "cmd_5a1b2c3d4e5f6071",
  "node_generation": "gen_7c2e9a41d05b38f6e1a2c3d4b5f60718",
  "op_seq": 5,
  "fingerprint": "63f63d93b6ffc225789630a1aba7fc295fc59784a611f0b208417cde09f3f72e",
  "start_within_s": 60,
  "install_within_s": 780
}
```

<!-- example: ota_authorize/refused -->
```json
{
  "cmd": "ota_authorize",
  "ota_v": 1,
  "decision": "refused",
  "reason": "gate_closed",
  "admission_nonce": "0a9b8c7d6e5f40312a3b4c5d6e7f8091",
  "boot_id": "9f2c4e1a7b3d5f6081a2b3c4d5e6f708",
  "session_nonce": "5d1f0c9e8a7b6c5d4e3f2a1b0c9d8e7f",
  "command_id": "cmd_5a1b2c3d4e5f6071",
  "node_generation": "gen_7c2e9a41d05b38f6e1a2c3d4b5f60718",
  "op_seq": 5,
  "fingerprint": "63f63d93b6ffc225789630a1aba7fc295fc59784a611f0b208417cde09f3f72e"
}
```

* **Node acceptance.** All must hold:
  * the transaction is in ADMIT_REQUESTED, in this connection;
  * every echoed field equals the record;
  * it arrives within `admission_wait_s` of the first request.
* **Effect.** An authorization writes AUTHORIZED with `accepted` (T02); a
  refusal writes DONE_FAILED / `not_authorized` (T03). `hub_reason` is
  logged, not stored.
* **Duplicates and the refusal race.** The node acts on the **first**
  response that is valid in ADMIT_REQUESTED. Every later response is
  ignored, because the phase has changed.
  * A refusal is not a stored decision (§6.1). Two in-flight copies of
    one request can straddle a gate change. Then the Hub may publish a
    refusal and also commit an authorization.
  * If the refusal arrives first, the node ends `failed` /
    `not_authorized` without an `admission_id`, and the stored decision is
    never used.
  * If the authorization arrives first, the refusal is ignored.
  * Neither order creates a second decision.

**Size.** Examples 488 B / 411 B; worst cases 504 B / 438 B.

#### 4.5.7 Durable events (node → Hub, status topic)

Common rules:

* `node_generation` is the **transaction's** generation.
* `admission_id` is present in every event except a `failed` of phase
  `admission`.
* `boot_id` is the boot named per event below.

**Fields of `accepted`** (event_seq 1, created at T02; boot = admitting boot)

| Field | Domain | Presence |
|---|---|---|
| `cmd` | `="ota"` | all: req |
| `status` | `="accepted"` | all: req |
| `ota_v` | `ver` | all: req |
| `command_id` | `cmd_id` | all: req |
| `node_generation` | `gen_id` | all: req |
| `op_seq` | `pos31` | all: req |
| `admission_id` | `adm_id` | all: req |
| `event_seq` | `=1` | all: req |
| `boot_id` | `hex128` | all: req |
| `admission_nonce` | `hex128` | all: req |

<!-- example: accepted/all -->
```json
{
  "cmd": "ota",
  "ota_v": 1,
  "command_id": "cmd_5a1b2c3d4e5f6071",
  "node_generation": "gen_7c2e9a41d05b38f6e1a2c3d4b5f60718",
  "op_seq": 5,
  "status": "accepted",
  "admission_id": "adm_3e5f7a9b1c2d4e6f8091a2b3c4d5e6f7",
  "event_seq": 1,
  "boot_id": "9f2c4e1a7b3d5f6081a2b3c4d5e6f708",
  "admission_nonce": "0a9b8c7d6e5f40312a3b4c5d6e7f8091"
}
```

**Fields of `installed`** (event_seq 2; created at T06/T07, or by recovery
on proven selection; boot = admitting boot; labels, hash and length = the
binding verified by D1–D7)

| Field | Domain | Presence |
|---|---|---|
| `cmd` | `="ota"` | all: req |
| `status` | `="installed"` | all: req |
| `ota_v` | `ver` | all: req |
| `command_id` | `cmd_id` | all: req |
| `node_generation` | `gen_id` | all: req |
| `op_seq` | `pos31` | all: req |
| `admission_id` | `adm_id` | all: req |
| `event_seq` | `=2` | all: req |
| `boot_id` | `hex128` | all: req |
| `slot` | `slot` | all: req |
| `fw_version` | `version_label` | all: req |
| `fw_build_hash` | `build_label` | all: req |
| `app_sha256` | `sha256` | all: req |
| `image_len` | `pos31` | all: req |

<!-- example: installed/all -->
```json
{
  "cmd": "ota",
  "ota_v": 1,
  "command_id": "cmd_5a1b2c3d4e5f6071",
  "node_generation": "gen_7c2e9a41d05b38f6e1a2c3d4b5f60718",
  "op_seq": 5,
  "status": "installed",
  "admission_id": "adm_3e5f7a9b1c2d4e6f8091a2b3c4d5e6f7",
  "event_seq": 2,
  "boot_id": "9f2c4e1a7b3d5f6081a2b3c4d5e6f708",
  "slot": "ota_1",
  "fw_version": "0.2.0",
  "fw_build_hash": "4be1c7d",
  "app_sha256": "6f0c2a7d9e1b4c3a8d5f6e7a0b1c2d3e4f5a6b7c8d9e0f1a2b3c4d5e6f708192",
  "image_len": 1084704
}
```

**Fields of `confirmed`** (event_seq 3; boot = the boot that **observed**
`valid` after its own mark-valid call, T09, or at recovery, R-P3)

| Field | Domain | Presence |
|---|---|---|
| `cmd` | `="ota"` | all: req |
| `status` | `="confirmed"` | all: req |
| `ota_v` | `ver` | all: req |
| `command_id` | `cmd_id` | all: req |
| `node_generation` | `gen_id` | all: req |
| `op_seq` | `pos31` | all: req |
| `admission_id` | `adm_id` | all: req |
| `event_seq` | `=3` | all: req |
| `boot_id` | `hex128` | all: req |
| `img_state` | `="valid"` | all: req |
| `reset_reason` | `tok:reset_reason` | all: req |
| `fw_version` | `version_label` | all: req |
| `fw_build_hash` | `build_label` | all: req |
| `app_sha256` | `sha256` | all: req |
| `image_len` | `pos31` | all: req |

<!-- example: confirmed/all -->
```json
{
  "cmd": "ota",
  "ota_v": 1,
  "command_id": "cmd_5a1b2c3d4e5f6071",
  "node_generation": "gen_7c2e9a41d05b38f6e1a2c3d4b5f60718",
  "op_seq": 5,
  "status": "confirmed",
  "admission_id": "adm_3e5f7a9b1c2d4e6f8091a2b3c4d5e6f7",
  "event_seq": 3,
  "boot_id": "41d7a9c3e5b2f8060a1b2c3d4e5f6071",
  "img_state": "valid",
  "reset_reason": "sw",
  "fw_version": "0.2.0",
  "fw_build_hash": "4be1c7d",
  "app_sha256": "6f0c2a7d9e1b4c3a8d5f6e7a0b1c2d3e4f5a6b7c8d9e0f1a2b3c4d5e6f708192",
  "image_len": 1084704
}
```

**Fields of `rolled_back`** (event_seq 3; boot = the boot that observed
the source running with the recorded source identity; labels, hash and
length = the recorded source identity)

| Field | Domain | Presence |
|---|---|---|
| `cmd` | `="ota"` | all: req |
| `status` | `="rolled_back"` | all: req |
| `ota_v` | `ver` | all: req |
| `command_id` | `cmd_id` | all: req |
| `node_generation` | `gen_id` | all: req |
| `op_seq` | `pos31` | all: req |
| `admission_id` | `adm_id` | all: req |
| `event_seq` | `=3` | all: req |
| `boot_id` | `hex128` | all: req |
| `reason` | `tok:rollback_reason` | all: req |
| `dest_img_state` | `tok:dest_img_state` | all: req |
| `fw_version` | `version_label` | all: req |
| `fw_build_hash` | `build_label` | all: req |
| `app_sha256` | `sha256` | all: req |
| `image_len` | `pos31` | all: req |

`reason` (§9.3, rows R-P4..R-P7):

| `reason` | Meaning |
|---|---|
| `trial_reset` | TRIAL was durable; the trial reset before deciding |
| `trial_rejected` | the trial image marked itself invalid |
| `not_confirmed` | selected at least once, ABORTED, no durable TRIAL; it may or may not have run |
| `fallback_boot` | the bootloader selected the destination in this boot and booted the source |
| `rollback_unspecified` | selection proven, the source runs, and the entry is INVALID without a TRIAL, or not CRC-intact |

None of them claims that candidate code executed.

<!-- example: rolled_back/all -->
```json
{
  "cmd": "ota",
  "ota_v": 1,
  "command_id": "cmd_5a1b2c3d4e5f6071",
  "node_generation": "gen_7c2e9a41d05b38f6e1a2c3d4b5f60718",
  "op_seq": 5,
  "status": "rolled_back",
  "admission_id": "adm_3e5f7a9b1c2d4e6f8091a2b3c4d5e6f7",
  "event_seq": 3,
  "boot_id": "c8e1f20a9b7d35460f1e2d3c4b5a6978",
  "reason": "trial_reset",
  "dest_img_state": "aborted",
  "fw_version": "0.1.0",
  "fw_build_hash": "859c94d",
  "app_sha256": "a937489aaf4a0e39cf85ed00e159f8a6534aa3eeeb977bb36bcec6945c5ad08b",
  "image_len": 1055952
}
```

**Fields of `failed`** (event_seq 3). Variants: `admission` (no
`admission_id`) and `post`. Boot = the boot that determined the failure.

| Field | Domain | Presence |
|---|---|---|
| `cmd` | `="ota"` | all: req |
| `status` | `="failed"` | all: req |
| `ota_v` | `ver` | all: req |
| `command_id` | `cmd_id` | all: req |
| `node_generation` | `gen_id` | all: req |
| `op_seq` | `pos31` | all: req |
| `admission_id` | `adm_id` | post: req |
| `event_seq` | `=3` | all: req |
| `boot_id` | `hex128` | all: req |
| `phase` | `tok:failed_phase` | all: req |
| `reason` | `tok:failed_reason` | all: req |
| `bytes` | `u31` | all: opt |

* `phase = admission` ⇔ variant `admission` ⇔ no slot 1.
* `bytes` is the exact number of bytes written to the destination when
  known; **omitted** when unknown (for example after a reboot during
  download).
  * Phase `admission`: always present and 0.
  * Phases `verify` and `switch`: the full `size`.
* `failed` is created only from a positive proof that no selection was or
  can be made by this transaction (§9.1).

<!-- example: failed/post -->
```json
{
  "cmd": "ota",
  "ota_v": 1,
  "command_id": "cmd_5a1b2c3d4e5f6071",
  "node_generation": "gen_7c2e9a41d05b38f6e1a2c3d4b5f60718",
  "op_seq": 5,
  "status": "failed",
  "admission_id": "adm_3e5f7a9b1c2d4e6f8091a2b3c4d5e6f7",
  "event_seq": 3,
  "boot_id": "9f2c4e1a7b3d5f6081a2b3c4d5e6f708",
  "reason": "checksum_mismatch",
  "phase": "verify",
  "bytes": 1084704
}
```

<!-- example: failed/admission -->
```json
{
  "cmd": "ota",
  "ota_v": 1,
  "command_id": "cmd_5a1b2c3d4e5f6071",
  "node_generation": "gen_7c2e9a41d05b38f6e1a2c3d4b5f60718",
  "op_seq": 5,
  "status": "failed",
  "event_seq": 3,
  "boot_id": "9f2c4e1a7b3d5f6081a2b3c4d5e6f708",
  "reason": "not_authorized",
  "phase": "admission",
  "bytes": 0
}
```

**Rules for all durable events.**

* The node builds the canonical bytes once, from facts frozen in the same
  record write that creates the event (§7.2), and stores their SHA-256
  there.
* Every publication re-serialises from the stored facts and must
  reproduce that digest. Otherwise nothing is published, and the record is
  reported `inconsistent` (`event_encoding_mismatch` counter).
* **Payload identity invariant.** Once an event's record write is
  DURABLE, its payload never changes. No event is published before that
  write.
  * A recovery attempt cut before persistence may later create the event
    with different current-boot facts (boot id, reset reason). That is
    legitimate, because nothing was published.

| Event | Example size | Worst case |
|---|---|---|
| `accepted` | 313 B | 324 B |
| `installed` | 423 B | 497 B |
| `confirmed` | 448 B | 529 B |
| `rolled_back` | 460 B | 550 B |
| `failed` | 320 B / 260 B | 348 B / 294 B |

#### 4.5.8 Stateless replies: `rejected`, `already_current`, `progress`

**Fields of `rejected`**

| Field | Domain | Presence |
|---|---|---|
| `cmd` | `="ota"` | all: req |
| `status` | `="rejected"` | all: req |
| `ota_v` | `ver` | all: req |
| `command_id` | `cmd_id` | all: req |
| `node_generation` | `gen_id` | all: req |
| `op_seq` | `pos31` | all: req |
| `reason` | `tok:reject_reason` | all: req |

<!-- example: rejected/all -->
```json
{
  "cmd": "ota",
  "ota_v": 1,
  "command_id": "cmd_5a1b2c3d4e5f6071",
  "node_generation": "gen_7c2e9a41d05b38f6e1a2c3d4b5f60718",
  "op_seq": 5,
  "status": "rejected",
  "reason": "stale_operation"
}
```

**Fields of `already_current`**

| Field | Domain | Presence |
|---|---|---|
| `cmd` | `="ota"` | all: req |
| `status` | `="already_current"` | all: req |
| `ota_v` | `ver` | all: req |
| `command_id` | `cmd_id` | all: req |
| `node_generation` | `gen_id` | all: req |
| `op_seq` | `pos31` | all: req |
| `fw_version` | `version_label` | all: req |
| `fw_build_hash` | `build_label` | all: req |
| `app_sha256` | `sha256` | all: req |
| `image_len` | `pos31` | all: req |

<!-- example: already_current/all -->
```json
{
  "cmd": "ota",
  "ota_v": 1,
  "command_id": "cmd_5a1b2c3d4e5f6071",
  "node_generation": "gen_7c2e9a41d05b38f6e1a2c3d4b5f60718",
  "op_seq": 5,
  "status": "already_current",
  "fw_version": "0.2.0",
  "fw_build_hash": "4be1c7d",
  "app_sha256": "6f0c2a7d9e1b4c3a8d5f6e7a0b1c2d3e4f5a6b7c8d9e0f1a2b3c4d5e6f708192",
  "image_len": 1084704
}
```

**Fields of `progress`**

| Field | Domain | Presence |
|---|---|---|
| `cmd` | `="ota"` | all: req |
| `status` | `="progress"` | all: req |
| `ota_v` | `ver` | all: req |
| `command_id` | `cmd_id` | all: req |
| `node_generation` | `gen_id` | all: req |
| `op_seq` | `pos31` | all: req |
| `bytes` | `u31` | all: req |
| `total` | `pos31` | all: req |

<!-- example: progress/all -->
```json
{
  "cmd": "ota",
  "ota_v": 1,
  "command_id": "cmd_5a1b2c3d4e5f6071",
  "node_generation": "gen_7c2e9a41d05b38f6e1a2c3d4b5f60718",
  "op_seq": 5,
  "status": "progress",
  "bytes": 524288,
  "total": 1084704
}
```

These carry no `event_seq`, are never journaled and get no receipt.

* `rejected` and `already_current` are recomputed on every redelivery.
* `progress` is rate-limited (≥ 10 s), has `bytes ≤ total`, and is
  dropped on reconnect.

Examples: `rejected` 174 B, `already_current` 301 B, `progress` 178 B.
Worst cases: `rejected` 195 B, `already_current`
375 B, `progress` 196 B.

#### 4.5.9 `ota_receipt` (Hub → node, `nodegarden/{id}/cmd`)

Variants: `final` (`final: true`) and `staged` (`final: false`,
`disposition = awaiting_predecessor`).

**Fields of `ota_receipt`**

| Field | Domain | Presence |
|---|---|---|
| `cmd` | `="ota_receipt"` | all: req |
| `ota_v` | `ver` | all: req |
| `command_id` | `cmd_id` | all: req |
| `node_generation` | `gen_id` | all: req |
| `event_seq` | `event_seq` | all: req |
| `payload_sha256` | `sha256` | all: req |
| `disposition` | `tok:disposition` | all: req |
| `final` | `bool` | all: req |
| `need` | `seq_set1` | staged: req |

<!-- example: ota_receipt/final -->
```json
{
  "cmd": "ota_receipt",
  "ota_v": 1,
  "command_id": "cmd_5a1b2c3d4e5f6071",
  "node_generation": "gen_7c2e9a41d05b38f6e1a2c3d4b5f60718",
  "event_seq": 2,
  "payload_sha256": "f54e90036210adc0aa4ac529f60fc1e79c0131f0ef3f2829e3d3299a11f1d34c",
  "disposition": "applied",
  "final": true
}
```

<!-- example: ota_receipt/staged -->
```json
{
  "cmd": "ota_receipt",
  "ota_v": 1,
  "command_id": "cmd_5a1b2c3d4e5f6071",
  "node_generation": "gen_7c2e9a41d05b38f6e1a2c3d4b5f60718",
  "event_seq": 3,
  "payload_sha256": "46eea2f8c8a20cabbe9cb392996b89df196cb3d33f50a9618020fd075c699537",
  "disposition": "awaiting_predecessor",
  "final": false,
  "need": [
    1
  ]
}
```

* `payload_sha256` is the digest the receipt answers.
  * For `conflict` it is the **incoming** (conflicting) digest, so the
    node can match it (§10.1.2).
  * A receipt whose digest is not the stored digest of that slot is
    ignored and counted.
* **Final dominates.** Once a slot has a final receipt in RAM, a later
  staged receipt for it is ignored. A node never retires on a staged
  receipt.
* `need` lists the predecessor `event_seq` values absent from the Hub
  ledger. The node republishes them, even if they were final-receipted
  earlier (a Hub ledger regression).

**Size.** Examples 259 B / 284 B; worst cases 275 B / 290 B.

#### 4.5.10 Message summary

| Message | Topic | Direction | Idempotency | Node persistence | After node reboot |
|---|---|---|---|---|---|
| `hello` | session/hello | N→H | (`boot_id`, `conn_seq`, nonce); refresh updates the snapshot | none | new boot, new candidate session |
| `challenge` | session/grant | H→N | same bytes per candidate until expiry or invalidation by another promotion (§5.2) | none | void (nonce) |
| `grant` | session/grant | H→N | `grant_rev`; equal rev means equal body | association, only on a change (§5.3) | void (nonce) |
| `baseline` | session/grant | H→N | one decision per context | two-copy initialization | void (nonce) |
| `ota` v1 | cmd | H→N | `command_id` + fingerprint + mark | ADMIT_REQUESTED once | stale or replay rules |
| `admission_request` | status | N→H | `admission_nonce` | before the first send | never resent |
| `ota_authorize` | cmd | H→N | stored response bytes | AUTHORIZED + `accepted` | void |
| durable events | status | N→H | ledger key + digest | before the first send | replayed until final receipt |
| stateless replies | status | N→H | recomputed | none | recomputed |
| `ota_receipt` | cmd | H→N | final row bytes immutable; staged bytes may be superseded once by the final | at retirement only | Hub resends on replay |

#### 4.5.11 Duplicates and replays (node)

| Situation | Response | Write? |
|---|---|---|
| Duplicate `ota`, ADMIT_REQUESTED, same connection | resend the identical `admission_request` (within the window) | no |
| Duplicate `ota`, transaction past ADMIT_REQUESTED | publish the lowest non-final present slot, if any | no |
| `ota` with `op_seq` ≤ mark, not the active transaction | `rejected` / `stale_operation` | no |
| Same `command_id`, different fingerprint | `rejected` / `fingerprint_conflict` | no |
| Generation ≠ association, no grant, fenced or quarantined | ignored | no |
| Duplicate `ota` while a newer grant awaits adoption (§5.3, C-5) | ignored | no |
| Duplicate or late `ota_authorize` | ignored | no |
| Duplicate receipt; staged receipt after a final one | ignored | no |
| Stale `challenge`, `grant` or `baseline` (session mismatch) | ignored | no |
| `grant` with the applied `grant_rev` and another body (§4.5.2, C-6) | ignored, counted, logged; the connection's authority is revoked | no |
| Any `grant` after that protocol error, same connection (C-6) | ignored | no |

**No duplicate ever causes an NVS write.**

#### 4.5.12 Versioning and existing commands

* No existing command is redefined; `config`, `calibrate*`,
  `camera_capture`, `sleep` and `on_demand` keep their payloads and
  acceptance (§5.8).
* A v1 `ota` is distinguishable by `ota_v`. An `ota` without `ota_v` (the
  H3-B shape, contract §2.4.5) is a legacy message (§4.2.1), not a v1
  execution message: it lies outside the session gate (§5.9), and whether
  it is answered never depends on GRANTED. Current firmware ignores it.
* v1 firmware answers it only when it arrives on the provisioned command
  topic `nodegarden/{node_id}/cmd` and `command_id` is a `cmd_id` and
  `node_generation` a `gen_id` (§4.2.3). The answer is the H3-B event
  envelope (contract §2.4.6, the H3-B `rejected` acknowledgement) on the
  existing status topic `nodegarden/{node_id}/status`, not the v1
  `rejected` of §4.5.8, which would need an `op_seq`:

  <!-- legacy-example: ota/protocol_unsupported -->
  ```json
  {"cmd":"ota","command_id":"cmd_5a1b2c3d4e5f6071","status":"rejected","reason":"protocol_unsupported","node_generation":"gen_7c2e9a41d05b38f6e1a2c3d4b5f60718"}
  ```

  * The identifiers' received (decoded) values are echoed unchanged, in
    this field order (that of the legacy `config` acknowledgements);
    nothing is added: no `ota_v`, `op_seq`, session, journal or
    running-image information. The answer is always 158 B.
  * Any other such `ota` (an identifier missing, not a string or outside
    its domain, or on another topic) is ignored without a reply.
  * The answer is stateless and recomputed for every delivery: one per
    received command. It executes, authorizes, reads and writes nothing,
    and is not a privileged operation.
  * An H3-B Hub applies it only to its `dispatched` operation with that
    `command_id` and `node_generation`, as `declined` /
    `protocol_unsupported`. It is never installation or success evidence.

#### 4.5.13 `challenge` (Hub → node, `nodegarden/session/{id}/grant`)

**Fields of `challenge`**

| Field | Domain | Presence |
|---|---|---|
| `msg` | `="challenge"` | all: req |
| `session_v` | `ver` | all: req |
| `node_id` | `node_id` | all: req |
| `boot_id` | `hex128` | all: req |
| `conn_seq` | `pos31` | all: req |
| `session_nonce` | `hex128` | all: req |
| `challenge` | `hex128` | all: req |

<!-- example: challenge/all -->
```json
{
  "msg": "challenge",
  "session_v": 1,
  "node_id": "3c71bf",
  "boot_id": "9f2c4e1a7b3d5f6081a2b3c4d5e6f708",
  "conn_seq": 1,
  "session_nonce": "5d1f0c9e8a7b6c5d4e3f2a1b0c9d8e7f",
  "challenge": "e3b0c44298fc1c149afbf4c8996fb924"
}
```

* **Purpose.** Before a hello can change the Hub's live session, its
  sender must prove it is alive in that connection (§5.2).
* **Node acceptance.** The challenge must match the live connection's
  `boot_id`, `conn_seq` and `session_nonce`. The node keeps the latest
  matching challenge in RAM, sends a `retry` hello with it at once, and
  echoes it in every later hello of the connection.
* **Persistence.** None.

**Size.** Example 208 B; worst case 219 B.

### 4.6 MQTT reassembly (node)

**FACT basis:** T-4. One reassembly context:
`{mode ∈ {idle, active, skip}, topic[65] (64 + NUL), total, next,
buffer[2048]}`. All bound checks use subtraction before any addition or
copy.

1. **Bounds first.** On every callback `(topic, payload, len, index,
   total)`:
   * require `index ≤ total` and `len ≤ total − index`;
   * otherwise reset to `idle` (count `rx_inconsistent`) and stop.
2. **`index == 0`** (a new PUBLISH):
   * any `active` or `skip` context is dropped (count `rx_truncated`);
   * if `len == total`, the message is whole:
     * it goes directly to dispatch, unchanged from today's behaviour for
       any size;
     * the context stays `idle`;
     * a message with `total == 0` is dispatched as empty and refused by
       every parser;
   * else if `total ≤ 2048` and `strlen(topic) ≤ 64`:
     * mode `active`: copy the topic with its NUL, set `total`, copy `len`
       bytes, set `next = len`;
   * else mode `skip`, with `total` and `next = len` (count
     `rx_oversize`).
3. **`index > 0`:**
   * `active`:
     * require the same topic, the same `total` and `index == next`;
       otherwise reset to `idle` (count `rx_inconsistent`);
     * copy `len` bytes at `buffer + next`. Because `next ≤ total ≤ 2048`
       and `len ≤ total − next`, this cannot overflow;
     * `next += len`. When `next == total`, dispatch and reset.
   * `skip`:
     * require the same `total` and `index == next`; otherwise reset;
     * `next += len`. **Skip exits** when `next == total`, at the next
       `index == 0`, or on disconnect.
   * `idle`: ignore (count `rx_orphan`).
4. **Zero-length fragments** with `index > 0` pass rule 1, make no
   progress and change nothing.
5. **Disconnect, connect or reboot** resets to `idle` (counted).
6. **Dispatch.** The complete message is classified (§4.2.1).
   * v1 messages get their cap, canonical and schema checks.
   * Legacy messages go to their existing handler.

**Compatibility limit (stated, not proved).** Legacy messages up to
2048 B now survive fragmentation. Fragmented legacy messages above 2048 B
are dropped, exactly as today. The largest legacy configuration the Hub
can emit is not bounded in the inspected code; B3 measures it, and a
larger one is a known limitation, not an OTA defect.

**B1 tests.** Every v1 golden vector and the largest measured legacy
configuration:

* every single split;
* every two-split pair for *n* ≤ 768;
* 1-byte fragments;
* zero-length fragments;
* two messages back to back;
* a disconnect at every split;
* an early new `index 0`;
* a changed topic or total;
* gaps and overlaps;
* `index > total`;
* `len > total − index`, including values whose naive sum overflows
  `size_t`;
* `total` = 2048 and 2049;
* topic 64 and 65;
* cap and cap + 1.

---

## 5. Sessions, generations, baselines and recovery boundaries

### 5.1 Node-side lifecycle state (persisted in the journal record, §7.2)

| Element | Meaning | Changed only by |
|---|---|---|
| `assoc_generation`, `assoc_ordinal` | Highest-ordinal generation accepted | an accepted grant in `idle`/`active` (§5.3); a baseline (§5.5) |
| `baseline_id`, `baseline_floor` | The Hub decision that created this record lineage | a baseline |
| `hw_op_seq` | Operation high-water mark | T01 (raise to `op_seq`); a baseline (max with the floor and every surviving mark). **Never decreases.** |
| `last_*` tombstone | Last retired transaction: `command_id`, `op_seq`, outcome, reason | retirement; a baseline that retires an UNRESOLVED transaction |
| `last_running_*` | The **expected** running slot and identity: measured at a baseline; at retirement, the identity the outcome implies (target for `confirmed`, source otherwise) | baseline, retirement |
| fence flags + `fence_generation`/`ordinal` | A grant contradicted the association | §5.3 (idle/active only); cleared by a grant with a strictly higher ordinal |
| `protocol_error` flag | A slot received `rejected_protocol` or `conflict` | retirement; cleared only by an operator baseline |

The **association** is not the configuration generation. Telemetry,
runtime status and acks keep using the stored configuration's
`node_generation` (G-3); the hello reports both. Their difference is
diagnostic only.

### 5.2 Hub session handling (PROPOSAL, new `SessionHandler`)

> **Status (2026-11-12).** Implemented as
> `hub/nodegarden/ota/session.py` over migration 019 (§10.6), except grant
> step 3 (baseline decisions), which is part of the durable admission
> package. See `OTA_SESSION_CONTROL_PLANE.md` §6–§8.

**Pre-discovery (no `nodes` row).**

* The Hub answers the hello statelessly with `grant` / `registration:
  unknown`, `grant_rev = 0`, no `ota_v`, echoing the session fields.
* It writes **no** row: no session, no authority, no baseline.
* `hardware_info` discovery stays the only registration authority. It
  inserts the `nodes` row and, in the **same** transaction, the
  `ota_node_authority` row.
* The node keeps retrying (≤ 60 s); its first hello after discovery
  follows the registered path.

This removes the foreign-key conflict F-08.

**Registered node: candidate and live sessions.** `node_sessions` rows
are keyed `(node_id, boot_id, conn_seq)`, with a state among `candidate`,
`live`, `superseded` and `expired`.

| Incoming hello | Result (one `BEGIN IMMEDIATE`) |
|---|---|
| Row `live`, same nonce, `hello_seq` > last | Snapshot update (refresh); answer the current grant and any baseline for the current context |
| Row `live`, same nonce, `hello_seq` ≤ last | Answer the current grant; no update |
| Row `live` or `candidate`, different nonce | Protocol conflict: recorded (bounded), ignored |
| Row `candidate`, same nonce, `challenge` = the row's **stored** challenge, issued ≤ 60 s ago | **Promote**: the row → `live`; the previous live row → `superseded`; **every other `candidate` row of the node is invalidated** (below). Then run the grant steps below |
| Row `candidate`, same nonce, any other echo: absent, wrong, an invalidated earlier challenge, or the stored challenge issued > 60 s ago | **Fresh-challenge path.** If the stored challenge was issued ≤ 60 s ago, publish it (the same bytes; after an invalidation, its first publication). Otherwise draw a new challenge, store it with `challenge_issued_at` = now, and publish it. Nothing else changes; the live row stays authoritative |
| Row `superseded` or `expired` | Ignored, counted |
| No row; the live row has the same `boot_id` and a higher `conn_seq` | Ignored (older connection, T-2) |
| No row, otherwise | Insert a `candidate` with a fresh challenge (at most 4 candidates per node; the oldest becomes `expired`); publish `challenge` |

A delayed hello from a dead boot or connection can only create a
candidate. Its challenge is addressed to that dead context, so the live
node ignores it, and the live session is never superseded. No ordering
assumption about the broker is needed (TA-5 withdrawn).

**Candidate invalidation (C-1, 2026-11-02).** An echo proves only that its
sender was alive in that connection *after* the challenge was issued. It
does not prove that this connection is still the newest one when the echo
arrives. Therefore:

* **On promotion.** In the same `BEGIN IMMEDIATE` transaction, every
  other `candidate` row of the node gets a newly drawn `challenge`, with
  `challenge_issued_at` = now. The new value is not published then. The
  row stays `candidate`. No other column changes.
* **Old challenges are dead.** A challenge value promotes only while it is
  its row's stored value. Once replaced it is never stored again, so an
  echo of it can never promote (128-bit RNG; trusted-LAN model, §2.3).
* **Path back for a current candidate.** A candidate whose challenge was
  invalidated or has expired keeps answering through the fresh-challenge
  row. Its next `retry` (≤ 60 s, §4.5.1) receives a challenge it can echo,
  and the node echoes it at once (§4.5.13).
* **Who stays live.** The live row stays authoritative until another row
  completes the promotion row with its own stored, unexpired challenge.
  Invalidation, fresh challenges and ignored hellos never change it.
* **Kept unchanged:**
  * the session correlation `(node_id, boot_id, conn_seq)` and its
    nonce;
  * the older-connection row (T-2);
  * the 4-candidate cap;
  * the rule that only discovery creates registration authority.

No message, column or state is added.

**Trace C1-a: delayed old echo after a newer connection became live.**
Connection A (`boot_id` X, `conn_seq` 1) is a candidate with challenge
`ca`.

1. A sends its echo of `ca`. The echo is delayed, for example in the
   T-2 RAM outbox.
2. A's connection drops.
3. Connection B (X, 2) inserts a candidate with challenge `cb`, echoes
   it, and is **promoted**. In the same transaction A's stored challenge
   becomes `ca′`.
4. A's delayed echo of `ca` arrives within 60 s of issue. `ca` is not
   A's stored value, so it takes the fresh-challenge row: `ca′` is
   published to A's context. B is untouched.
5. A's context no longer exists (nonce and challenge are cleared on
   disconnect, §5.9), so nobody can echo `ca′`. Each further delayed A
   message produces at most one more publication to that dead context.

*Result:* B stays live, its refreshes keep matching the live row, and no
reconnect is needed. Under the previous rule, step 4 promoted A and
superseded B, and every later B refresh was ignored.

**Trace C1-b: a current candidate invalidated by another promotion, then
recovering.**

1. A (X, 1) is a candidate with challenge `ca`. It echoes `ca`, and the
   echo is delayed.
2. A drops. B (X, 2) becomes a candidate with challenge `cb` and is
   waiting in HELLO_WAIT.
3. A's delayed echo arrives within 60 s, before B's promotion. `ca` is
   still A's stored, unexpired value, so A is **promoted**. In the same
   transaction B's stored challenge becomes `cb′`.
4. B's next `retry` still echoes `cb` (or B's own echo of `cb` arrives
   now). `cb` is not B's stored value, so the Hub takes the
   fresh-challenge row:
   * if `cb′` was issued ≤ 60 s ago, it publishes `cb′`;
   * otherwise it draws `cb″` and publishes that.
5. B accepts the challenge, because it matches B's connection, and
   sends a `retry` with the echo at once.
6. That echo equals B's stored, unexpired value, so B is **promoted** and
   A becomes `superseded`.
7. If that echo is lost or arrives late, step 4 repeats. This is the
   same repair as "challenge expired before the echo" below.

*Result:* service returns after at most one more `retry` round trip, with
no reconnect.

**Why neither trace loses liveness for good or authorizes from a stale
challenge.**

* **Liveness.** A genuinely current candidate is never left without an
  echoable challenge. Every hello it sends takes either the promotion row
  or the fresh-challenge row, and the fresh-challenge row always publishes
  an unexpired stored value addressed to its own connection.
* **No stale authority.**
  * Invalidation makes every challenge issued before a promotion unable
    to promote.
  * The only stale-but-valid case left is the window in C1-b step 3. There
    the echo was the row's own, uninvalidated, unexpired challenge, which
    is exactly what §4.5.13 proves.
  * While dead connection A is live, nothing can execute:
    * the node is in HELLO_WAIT for B and processes no execution message
      (§5.9);
    * an `ota_authorize` would be bound to A's connection (T02);
    * admission from B fails A6 (`session_mismatch`).
  * Promotion grants no authority by itself. A1–A10 and the grant steps
    still apply.

**Grant steps** (on promotion and on refresh of the live session):

1. Evaluate the authority fence (§5.6.1) from the reported association
   and mark; set or keep `ota_node_authority.fence`.
2. Compute the grant body (registration, generation, ordinal, authority,
   negotiated versions). If it differs from the stored body, store it and
   increment `grant_rev`.
3. If the node is baseline-eligible (§5.5.2), insert the decision for the
   current context if none exists.
4. Commit; then publish the grant and that baseline.

**Invariants.**

* A hello **never** changes registration, generation or configuration,
  and never runs recovery.
* Every transaction that changes registration, generation, fence or
  quarantine recomputes the grant body and increments `grant_rev` in the
  **same** transaction: discovery, recovery, removal, re-anchor,
  quarantine. Discovery and recovery need helpers that take the open
  transaction (D-d).
* After such a commit the Hub publishes the new grant to the live session,
  if one exists.

**Liveness and loss.**

| Loss | Repair |
|---|---|
| Challenge lost | the node's `retry` (≤ 60 s) gets the same challenge again |
| Echo lost | the next `retry` carries the echo |
| Grant lost | the next `retry` or `refresh` gets it |
| Challenge expired before the echo | a new challenge is issued (also for a correct but expired echo) |
| Challenge invalidated by another promotion | the next `retry` takes the fresh-challenge row (trace C1-b) |
| Hub restart | candidate rows and challenges are committed state |

This holds in every registration state.

### 5.3 Node grant processing (generation rules)

A grant is considered only if it matches the live connection (§4.5.2).
Then, comparing the grant's (`g`, `o`) with the record's association
(`ga`, `oa`):

| Case | Node action | Persisted? |
|---|---|---|
| Journal not `idle`/`active` (absent, initializing, degraded, external_change, unresolved, exhausted, protocol_error, or an unselected state) | Hold `g`/`o` and the fence verdict of this table in RAM only. Only a baseline writes an association. | no |
| `o > oa` | Adopt in one record write, together with §5.4. A fence is cleared. | yes |
| `o == oa`, `g == ga` | nothing | no |
| `o == oa`, `g ≠ ga` | **Conflict fence** (written once) | yes, once |
| `o < oa` | **Regression fence** (written once) | yes, once |
| `registration ≠ active` or `authority ≠ ok` | no association change; no execution in this connection; evidence still flows if `ota_v` | no |

The mark is untouched in every row.

While the grant held in RAM differs from the association (first row, or
`o > oa` before its write is DURABLE), no `ota` message is admitted or
answered, not even a duplicate of the active transaction (C-5).

### 5.4 Generation change during an active transaction

`txn_generation` and `txn_ordinal` are immutable from T01. Adopting
`o > oa` is **one** record write that also applies:

| Phase | Same write also sets | Then |
|---|---|---|
| ADMIT_REQUESTED | DONE_FAILED; slot 3 `failed` / `generation_replaced`, phase `admission`, `bytes` 0 | publish slot 3 |
| AUTHORIZED | (the OTA task first stops at a block boundary) DONE_FAILED; `failed` / `generation_replaced`, phase `download` or `verify`, exact `bytes` | publish slots 1, 3 |
| VERIFIED, `set_boot` not called | DONE_FAILED; `failed` / `generation_replaced`, phase `switch`, `bytes` = size | Switch mutex: the grant handler and the "last guard → `set_boot`" step (§8.2) exclude each other |
| SELECTED, TRIAL, CONFIRMED, DONE_* | association only | local safety continues under `txn_generation`; no new admission while the transaction exists |
| UNRESOLVED | nothing (RAM only, §5.3 first row) | the next baseline carries the new association |

The transaction's events are never relabelled. The Hub retains them as
`superseded` (final), so the outbox drains. A record with `txn_ordinal >
assoc_ordinal` fails validation (V8).

### 5.5 Baseline: leaving states that need one

#### 5.5.1 States and who may resolve them

| Reported state | How it arises | Resolved by |
|---|---|---|
| `absent` | Both keys missing: first F1-B boot on preserved NVS, `ng_ota` lost, full-bundle flash, NVS format. **Never read as "never executed".** | automatic baseline |
| `degraded` | One copy VALID, the other missing or bad, and **no** transaction (a transaction is first written UNRESOLVED, R-D1) | automatic baseline |
| `external_change` | `idle`, but the observed running slot or identity ≠ `last_running_*`, or the observed running `img_state ≠ valid` (derived every boot; unavailable evidence alone is not a difference, §7.4 C-4) | automatic baseline |
| `unresolved` | A transaction ended UNRESOLVED | automatic baseline, only when `journal.pending` is empty |
| `exhausted` | `idle` with `record_seq > 0xFFFFFFE0` | automatic baseline (the initialization resets `record_seq`) |
| `initializing` | I1 durable, I2 not yet | **the node itself** (§5.5.4); no Hub action |
| `corrupt`, `conflict`, `inconsistent`, `protocol_error` | §7.4; a `rejected_protocol` or `conflict` receipt (§7.6) | **operator** baseline (T14); `inconsistent` with two I1 records (§7.4 S4): USB full-bundle flash only (§5.5.5, C-3) |
| `unreadable` (future schema), `read_error` | §7.4 | never overwritten by this image; an image reading the schema, or a USB reinstall; `read_error` retries each boot |

#### 5.5.2 Hub decision (inside the hello transaction)

**Automatic eligibility.** All of:

* a live session;
* `registration = active` and `authority = ok`;
* the reported state is automatic per §5.5.1;
* `running.img_state = valid`, with running slot and identity reported;
* no fence condition (§5.6.1) holds. In particular, the reported mark ≤
  `op_seq_last`, and any reported association has an ordinal ≤ the active
  ordinal and, if equal, the same generation;
* for `unresolved`: `journal.pending = []`.

**Operator eligibility** (T14, Hub API action, recorded with the operator
identity). All of:

* a live session;
* `registration = active` and `authority = ok`;
* the state is an operator state per §5.5.1;
* `running.img_state = valid` with identity;
* for `protocol_error`: `journal.pending = []`.

**The decision.**

* `op_seq_floor = op_seq_last`.
* `kind` is `automatic` or `operator`.
* The `expect_*` fields are the reported evidence.
* The context key is (`session_id`, `grant_rev`, `evidence_sha256`), where
  the digest is SHA-256 over the canonical JSON of the reported `journal`,
  `assoc` and `running` objects.

One immutable row exists per context (`UNIQUE`), and the same context
gets the same bytes. A changed grant or changed evidence is a new context,
and so a new decision. Decisions for an older context are never deleted,
and they are never accepted by the node (§5.5.3).

A baseline never touches H3-B operations. An operation that might have
run before the loss resolves through its own deadlines to `unknown`, never
to an outcome.

#### 5.5.3 Node acceptance

The node accepts a `baseline` only if all hold:

* the session matches;
* `grant_rev` equals the grant applied in this connection, and the
  baseline's generation and ordinal equal that grant's. That grant had
  `registration = active` and `authority = ok`;
* the record's association (if one was selected) has an ordinal ≤ the
  baseline's; if equal, the generation is equal. **A baseline never lowers
  the association**;
* the present journal state equals `expect_journal`;
* the running slot and identity equal `expect_*`;
* **positive** running evidence:
  * `esp_ota_get_state_partition(running)` returns `ESP_OK` with `valid`;
  * the raw active `otadata` entry is CRC-intact, `valid` and selects the
    running slot.

  Neither `error`, `no_entry` nor an unreadable `otadata` is accepted;
* no present slot lacks a final receipt in this boot;
* the journal is not `inconsistent` with both keys VALID1 and
  `init_incomplete` (§7.4 S4, C-3). Such a decision is not applied, and
  nothing is written.

A delayed G1 decision after a G2 grant therefore fails the `grant_rev`
check (trace CX-12).

#### 5.5.4 Two-copy initialization (every baseline, T13/T14)

A baseline always replaces both keys. Let `R` be the new record:

* association, `baseline_id` and floor from the decision;
* `hw_op_seq = max(floor, every surviving mark)`, where a surviving mark
  is the mark of any CRC-correct schema-1 copy;
* tombstone:
  * the retired transaction, if any, with outcome = its slot 3 kind or
    `unresolved`;
  * otherwise the surviving tombstone, if one exists;
* `last_running_*` = the measured running slot and identity;
* phase NONE, all-zero transaction and outbox.

| Step | Action | Result |
|---|---|---|
| I1 | Write `R` with `record_seq = 1` and `init_incomplete = 1` to the key that is missing, bad or older (for `absent`: `jrnl_a`); read it back | DURABLE → I2; otherwise retry I1 in a later session (the decision is replayed) |
| I2 | Write the same `R` with `record_seq = 2` and `init_incomplete = 0` to the **other** key; read it back | DURABLE → state `idle`; then send a refresh |

Selection row S3 (§7.4) ranks an `init_incomplete` record above the other
key's old content: an I1 record wins over the old one. The only legal
write from an `init_incomplete` record is I2. Therefore:

* cut before or during I1: the old state, or I1's key BAD, is selected
  again (absent → absent or corrupt; degraded → degraded; and so on). The
  next session gets the same or a new decision;
* cut after I1, before or during I2: state `initializing`. The next boot
  completes I2 **locally**, with no new Hub decision. A same-session
  replay of the decision is also answered by completing I2;
* the journal is reported ready (`idle`) only after I2 reads back
  correctly. An old record can never be resurrected (S3 compares against
  the exact I2 image);
* I1 is DURABLE only when the journal is then `initializing` on I1's key
  (§7.3 W4/W5). Two I1 records (S4) never reach that, whichever key is
  replaced, so no baseline starts from them (§5.5.3, C-3).

#### 5.5.5 Operator re-baseline (T14)

For `corrupt`, `conflict`, `inconsistent` and `protocol_error`:

* The operator decision is the only remote way out. It is recorded with
  the operator identity and the node's evidence snapshot
  (`node_evidence_json`).
* The node applies §5.5.4. The surviving marks are kept (maximum over
  every CRC-correct copy); copies that are not CRC-correct contribute
  nothing.
* Unpublished events in a corrupt or conflicting record are lost from the
  node. The Hub retains everything it received. The affected H3-B
  operation resolves by deadline to `unknown`.
* **An operator baseline is not evidence of any outcome.** The tombstone
  outcome is `operator_cleared` when no final slot 3 is known.
* **Exception (C-3): two I1 records.** `inconsistent` with both keys
  VALID1 and `init_incomplete` is not remotely recoverable: whichever key
  an I1 replaces, two I1 records remain. The node applies no baseline
  decision there (§5.5.3). It completes or chooses neither old I1, and it
  writes and erases nothing. It stays `inconsistent` (OTA refused, a trial
  does not confirm, §5.5.6) until the USB full-bundle flash (§5.7)
  replaces NVS. The journal is then `absent` and is baselined
  automatically.

#### 5.5.6 A live trial without a usable journal

When the running image is `pending_verify` and the journal is `absent`,
`corrupt`, `conflict`, `inconsistent`, `unreadable`, `read_error` or
`degraded`:

* it **never** marks itself valid;
* if rollback is possible it calls
  `esp_ota_mark_app_invalid_rollback_and_reboot()`;
* otherwise it stays pending, refuses OTA and reports.

This is local safety and produces no outcome claim.

#### 5.5.7 Full NVS loss and credentials

A format or full erase also loses `ng_prov`; a release node cannot
reconnect (P-1). Recovery is the USB full-bundle flash. F1-B guarantees
only that the absent journal is classified `absent` and baselined after
the node is reachable again.

### 5.6 Hub restore, regression and re-anchor

#### 5.6.1 Detection (in the hello transaction)

| Reported by the node | Fence |
|---|---|
| `assoc.generation_ordinal` > the Hub's maximum `generation_number` for the node | `regressed` |
| equal ordinal, different `assoc.node_generation` | `conflict` |
| `journal.op_seq_mark` > `op_seq_last` | `regressed` |
| `cfg.node_generation` absent from the node's lifecycle history | `regressed` |
| ordinal lower than the Hub's | none (the node adopts the newer generation, §5.3) |

A fenced or quarantined node:

* gets `authority: fenced_*` / `quarantined`;
* is not creation-ready and not dispatch-eligible;
* is refused admission (`authority_fenced`);
* keeps `ota_v` for evidence (§4.4).

Configuration flows as today (legacy).

#### 5.6.2 The regression trace

1. In G1 (ordinal 1) operation A executes with `op_seq` 8.
2. The node moves to G2 (ordinal 2).
3. A backup is restored in which A is `dispatched`.

The node holds `oa = 2` and a mark ≥ 8. It refuses the ordinal-1 grant and
fences, and the Hub fences itself from the reported ordinal. A redelivered
A is refused three ways: generation ≠ association, 8 ≤ mark, and no
admission while fenced.

#### 5.6.3 Known restore: quarantine, then re-anchor (D-3)

**Procedure.** Restoring or replacing the Hub database is an operator
procedure. Before the Hub services start on the restored database, the
procedure sets `fence = 'quarantined'` for every node (a B3 command). A
restored database cannot know it was restored, so this step is part of the
documented procedure, not automatic detection.

**Re-anchor** (operator, one Hub transaction per node, on the live
session):

1. Read the reported ordinal `o_n`, mark `m_n` and `cfg.config_version`
   `v_n` (trusted under TA-1).
2. Open a new generation through the existing lifecycle code:
   * a **fresh random** `gen_` id;
   * `generation_number = max(o_n, Hub maximum) + 1`.
3. `op_seq_last = max(m_n, op_seq_last)`.
4. The lifecycle boundary closes every unresolved operation of older
   generations: `abandoned` if possibly sent, `cancelled` if never sent.
   No outcome is claimed.
5. The recovery configuration uses `config_version = max(time(), Hub
   previous + 1, v_n + 1)`, so the node accepts it. If that exceeds
   4294967295 the re-anchor refuses. Keep the node blocked. A USB erase
   cannot reset Hub counters.
6. Clear the fence or quarantine, recompute the grant, increment
   `grant_rev`, and record the re-anchor (audit evidence).

The node adopts the higher ordinal (§5.3), keeps its mark, and its
surviving events drain under `superseded`. A re-anchor creates a **new
authority boundary**. It does not prove that any historical ordinal was
the global maximum, because a random new generation is not a monotonic
clock.

#### 5.6.4 Limits (stated, not solved)

| Combination | What still protects | Residual |
|---|---|---|
| Restored Hub, node journal intact | fences (ordinal, mark, config generation) | none beyond G9 |
| Restored Hub that knows the node's configuration generation, `ng_ota` lost, config kept | Possibly undetected. The node is `absent` and cannot admit. The baseline floor is the restored `op_seq_last`, and every operation in the restored database was allocated at or below it, so a restored operation is refused `stale_operation` after the baseline, and `journal_not_ready` before it. **The same restored operation cannot be admitted twice.** | Operations allocated **after** the backup are unknown to the restored Hub. Their evidence and outcome are lost, and their sequence numbers may be reused for **different** new commands. Nothing reconstructs them. |
| Restored Hub and full NVS erase | the node announces itself unprovisioned; recovery opens a new generation whose boundary abandons restored operations | outcomes `abandoned` (unknown) |
| An old node journal written back | — | out of scope; not a supported operation |

No unconditional at-most-once guarantee is claimed across loss or
regression of both authorities.

### 5.7 USB and flash paths

**Current USB scope.** U-2 supersedes “as above” in the historical
PlatformIO row. That upload keeps NVS and writes `boot_app0.bin`, leaving
the image `undefined` and ineligible for a baseline. Check the physical
target and reconcile any active or unknown operation before considering
[a full erase](FIRMWARE_ALPHA_CONTRACT.md#10-reinstall-semantics).

| Path | NVS | `otadata` after the first boot | Node classification | Hub effect |
|---|---|---|---|---|
| Hub full-bundle flash | replaced (`ng_ota` absent) | blank → bootloader writes `{1, VALID}` (B-4) | `absent`, running `valid` → automatic baseline after discovery/recovery | recovery generation, then baseline |
| PlatformIO upload (U-2) | kept | as above | idle: `external_change` if the identity differs, else `idle`; active transaction: FOREIGN (sector 0 rewritten) or identity mismatch → UNRESOLVED | baseline |
| Raw app write (`esptool write_flash 0x10000`) | kept | kept | if `ota_0` runs with new bytes: `external_change` (idle) or identity mismatch (active) | baseline |
| First F1-B install on preserved NVS | kept, `ng_ota` absent | as the path used | `absent` → baseline | baseline only |
| Manual install of a pre-F1 image | ignores `ng_ota` | per path | no guarantee while it runs; re-entry of an F1-B image sees `external_change` or a mismatch | — |

`no_entry` or `error` for the running image is never ready nor
baseline-eligible. Its only resolution is a USB reinstall. The two-I1
subcase of `inconsistent` (§7.4 S4, C-3) is likewise resolved only by the
Hub full-bundle flash, which replaces NVS (`absent`). A PlatformIO upload
or a raw app write keeps NVS, and so keeps the state. Whether the
bootloader falls back after a first-cycle trial failure is a hardware gate
(F1-A2, **VERIFY**).

### 5.8 Configuration policy: legacy only (strict deferred)

Revision 3 **defers** Revision 2's optional sticky `strict` policy, with
its `ng_prov/cfg_strict` key and `config_policy` fields (D-2). For the
closed Alpha:

* The node accepts `config`, `calibrate*` and `camera_capture` exactly as
  today, with or without a grant.
* Configuration freshness after an NVS loss or a Hub restore is **not**
  claimed: the G-3 weakness remains, explicitly.
* **No configuration confers OTA authority.** OTA requires a live granted
  session, the association, a mark check and an admission decision,
  whatever the configuration says.
* Old Hubs keep provisioning F1-B nodes: no grant arrives, configuration
  works, OTA is impossible.

A later strict mode needs its own reviewed design: a durable
acknowledgement, both storage locations, failure repair and downgrade
prevention.

### 5.9 Node connection state machine

```
DISCONNECTED ──mqtt up──► HELLO_WAIT(nonce, conn_seq)        (hello 'connect')
HELLO_WAIT ──challenge──► HELLO_WAIT (echo stored; 'retry' at once)
HELLO_WAIT ──grant(active, ok)──► GRANTED
HELLO_WAIT ──grant(removed|unknown|recovery_pending)──► NOT_ASSOCIATED
HELLO_WAIT ──grant(active, fenced_*|quarantined)──► FENCED
GRANTED | NOT_ASSOCIATED | FENCED ──grant with a higher grant_rev──► re-evaluated
                                  (eligible connected states only; never
                                  BLOCKED, see the next two lines)
any connected state ──grant, applied grant_rev, other body──► BLOCKED
                                  (§4.5.2, C-6: grant revoked, counted, logged)
BLOCKED ──any grant──► BLOCKED   (ignored, until mqtt down)
GRANTED | FENCED ──every 300 s──► refresh hello; others ──15→60 s──► retry hello
                                  (§4.5.1: refresh once a grant with
                                  registration = active answered, whatever
                                  the authority; retry 15 → 30 → 60 s)
any ──mqtt down──► DISCONNECTED  (nonce, challenge, reassembly, unused
                                  authorization, receipt RAM, block cleared)
any ──Wi-Fi link loss observed──► DISCONNECTED  (as mqtt down, and the
                                  MQTT transport is closed: see below)
```

* **Wi-Fi link loss is "mqtt down".** The node does not wait for the
  MQTT disconnect callback, which may come after input still buffered
  from the old transport, or not at all when a short outage leaves the
  TCP connection intact. A loss reported by the Wi-Fi driver (STA
  disconnected, IP lost or changed, STA stopped) drops the session, and
  the node closes the old MQTT transport before it reads any more input.
  From the loss on, no v1 input from that transport is processed, and no
  CONNACK from it starts a session. Authority returns only with a new TCP
  connection, a new CONNACK, the next `conn_seq` and a fresh nonce.
  Legacy (non-v1) messages keep their path. (Session & Control Plane,
  `OTA_SESSION_CONTROL_PLANE.md` §3.)

* BLOCKED is local RAM for the rest of one connection, not a wire state,
  token or persisted state. It holds no applied grant, so it authorizes
  nothing and negotiates no `ota_v`. It is not GRANTED, so the "others"
  hello timing applies; it neither disconnects nor restarts. A matching
  `challenge` is still kept (§4.5.13) and changes no authority.
  "Authorizes nothing" means no new admission: no `ota` (T01) and no new
  baseline decision (T13/T14). It does not stop the completion of an I1
  that is already durable: a replay of the held I1's decision (§4.5.3)
  and the local I2 (§5.5.4, T15) still give `CompleteI2`, since neither
  needs an applied grant.

* Execution messages are processed only in GRANTED with `ota_v = 1`.
* Evidence (events, receipts) flows in any state whose grant negotiated
  `ota_v`.
* Configuration and telemetry are unaffected by session state.

---

## 6. Admission and dispatch

### 6.1 Semantics

* **One immutable positive decision per operation.**
  `ota_admissions.operation_id` is UNIQUE. The row, including its exact
  `response_json` bytes, never changes and is never deleted.
* **Retransmission ≠ re-decision.** The stored bytes answer every
  **exact** retry. A retry never creates a second row, never re-runs
  eligibility against an existing row and never changes a window. The
  node's own window (anchored at its first request) and its
  boot/connection context stay binding, so a replay renews nothing.
* **Refusals are stateless and are not decisions.** A refusal is
  computed, logged as bounded H3-B evidence (`admission_refused`) and
  published.
  * Because nothing is stored, two in-flight copies of one request can
    get different answers if a gate changes between them. The first may
    be refused and the second authorized.
  * The node resolves the race locally: it acts on the first valid
    response in ADMIT_REQUESTED and ignores the rest (§4.5.6).
  * A refusal can therefore coexist with an unused stored authorization.
    The H3-B operation then ends `failed` through the node's
    `not_authorized` event. The stored decision is historical and never
    executed.
  * This does not weaken the unique positive decision.
* **Execution context** of a decision:
  * the operation: node, generation, `command_id`, `op_seq`, fingerprint;
  * `boot_id`, `session_nonce` and `admission_nonce`;
  * the source identity (slot, hash, length, labels) and the destination
    slot.

  "Exact retry" means every one of these is equal.

### 6.2 Predicates

`admission_existing(txn, op)` finds the decision row. It is evaluated
first.

`admission_first_eligible(txn, op, req, now)` applies only when no row
exists. **All** of the following must hold, otherwise the request is
refused with the given reason:

| # | Condition | Refusal `reason` |
|---|---|---|
| A1 | The operation exists, belongs to the topic's node, `protocol_v = 1`, `command_id`/`node_generation`/`op_seq`/`fingerprint` equal the request | `unknown_operation` / `binding_mismatch` |
| A2 | `op.state = 'dispatched'` **and** `op.dispatch_attempted_at IS NOT NULL` (the intent was committed, D-c) | `operation_not_admissible` |
| A3 | The transport row exists for `op.command_id`, `delivery_status IN ('pending','sent')` (**not** `pending` only), and `expires_at IS NULL OR expires_at > now` | `transport_closed` / `dispatch_expired` |
| A4 | The registration is active, `removed_at IS NULL`, and `registration_generation = op.node_generation` | `registration_changed` |
| A5 | `ota_node_authority.fence IS NULL` | `authority_fenced` |
| A6 | `(boot_id, session_nonce)` is the live session, and that session negotiated `ota_v = 1` | `session_mismatch` |
| A7 | `ota_may_continue(node, op)` (§4.4 (3)): the global gate is open and the gate accepts the session's `executor` | `gate_closed` |
| A8 | `req.source_app_sha256`/`source_image_len` equal the live snapshot's running identity, and `dest_slot ≠ source_slot` | `source_mismatch` |
| A9 | No `ota_admissions` row has `(node_id, admission_nonce)` = the request's | `nonce_reused` |
| A10 | The artifact bound to the **operation** (not the currently published firmware pointer) passed `verify_bound_artifact()` **before** the transaction, and the binding columns are unchanged inside it | `artifact_unavailable` |

The admission predicate does **not** call `still_dispatchable()`, does not
require `pending`, and does not require `idle` or any readiness state.

### 6.3 Exact transaction order (Hub)

```
outside any transaction:
  P1  strict parse + canonical check of admission_request      (no I/O on failure)
  P2  read-only: SELECT the decision row by command_id → if none,
      verify_bound_artifact(op)  (file hash; may take time; no lock held)

BEGIN IMMEDIATE
  S1  op := SELECT ota_operations WHERE command_id = req.command_id
        missing / wrong node → REFUSE(unknown_operation)
  S2  dec := SELECT ota_admissions WHERE operation_id = op.operation_id
        if dec exists:
          if context(dec) == context(req):  RESPONSE := dec.response_json   (no writes)
          elif dec.admission_nonce == req.admission_nonce:
                INSERT ota_protocol_conflicts(admission_context_conflict)   (bounded)
                RESPONSE := refused(admission_conflict)
          else: RESPONSE := refused(already_admitted)
          goto S5
  S3  check A1..A10 in order; first failure → RESPONSE := refused(reason);
        _record(op, event='admission_refused', disposition='rejected_evidence', bounded)
        goto S5
  S4  admission_id := 'adm_' + 32 hex (secrets);  RESPONSE := canonical(authorized …)
      INSERT ota_admissions(…, response_json = RESPONSE)
      _record(op, event='admission_authorized', disposition='applied',
              to_state = op.state)      -- no H3-B state change; never dropped (applied)
S5 COMMIT
publish RESPONSE  (QoS 1, nodegarden/{id}/cmd)
```

* A failure before the commit sends nothing.
* A publish failure after the commit leaves a stored decision. The node's
  exact retry gets the same bytes.
* The handler uses helpers that accept the open transaction. It never
  nests `db.transaction()`.

### 6.4 Case table

| Case | Result |
|---|---|
| Normal: intent committed → `ota` published → transport `sent` → request arrives | A3 accepts `sent` → authorized (the review's first trace). |
| Request while transport is back to `pending` after an ack timeout and redelivery | A3 accepts `pending` → authorized. |
| Hub crash before S5 | No row. The exact retry is evaluated afresh (S3). |
| Hub crash after S5, before publish; or publish lost | Row exists. The exact retry gets the stored bytes (S2), even if the TTL has since expired, the transport closed, or the operation moved to `unknown`. **The decision is historical and immutable.** |
| Retry after the node reconnected or rebooted (new `session_nonce` or `boot_id`) | The node never retries across a connection (§4.5.5). A request with a new context against an existing row → `already_admitted`. No second decision. |
| Same `admission_nonce`, different source or fingerprint | `admission_conflict` + conflict record. |
| Generation change, removal or TTL expiry **before** the first decision | A2/A3/A4 refuse. |
| Generation change **after** the decision | The decision stands (D-11). The node aborts locally only if it has seen the newer grant (§5.4). This is the bounded window of G9. |
| Operation `unknown`, `abandoned` or terminal, no row | A2 refuses. **No new authorization.** |
| Operation bound to artifact A while the Hub now publishes B | The binding is A. Admission authorizes A, or refuses if A's bytes are no longer verifiable (A10). B never supersedes a bound operation. |

### 6.5 Revocation limits

| When | Revocable? | How |
|---|---|---|
| Before dispatch intent | yes | H3-B `cancelled` |
| After intent, before the decision commit | yes | removal, generation change, TTL or gate closure → A2–A7 refuse |
| After the decision commit | **no** (D-11) | none. A later lifecycle change makes the Hub outcome `abandoned` (unknown); it never claims that the authorized work did not run. |
| After the node consumed the authorization | no | node-local safety aborts only (§5.4 pre-switch rows, timeouts) |

### 6.6 Operation sequence allocation and creation

The sequence is allocated in the existing operation-creation transaction:

* `UPDATE ota_node_authority SET op_seq_last = op_seq_last + 1 WHERE
  node_id = ? AND op_seq_last < 2147483647`;
* zero rows → refuse creation (`op_seq_exhausted`);
* then INSERT the operation with that `op_seq`.

Constraints: `UNIQUE(node_id, op_seq)`; immutable after insert;
`op_seq_last` never decreases (trigger). A sequence is never rolled back
independently of its operation.

Creating a v1 operation requires, in `_eligibility_problems()` order:

1. the existing H3-B checks, including "no unresolved operation" (D-b);
2. `ota_creation_ready(node)` (§4.4 (2)), which includes a completed
   baseline (`journal.state = idle`) and no fence or quarantine;
3. labels that fit v1 (§4.2.3).

### 6.7 Dispatch: from creation to admission

Delivery calls `ota_dispatch_eligible(node, op)` (§4.4 (4)) where today it
calls `node_capable(conn, node)`. The bound operation is excluded from the
unresolved check, so a newly created operation does not disqualify
itself.

| Case | Operation / transport | Snapshot | Dispatch? |
|---|---|---|---|
| First dispatch | `queued`, `pending`, no intent | `idle`, ≤ 900 s | **yes**: intent committed (D-c), `still_dispatchable` (unchanged, requires `pending`), canonical publish, `sent` |
| Redelivery after ack timeout, node never got it | `dispatched`, back to `pending` | `idle`, ≤ 900 s | yes (same bytes) |
| Redelivery while the node holds it | `dispatched`, `pending` | transaction with `command_id = op` (any phase, including ADMIT_REQUESTED, AUTHORIZED, UNRESOLVED) | yes: the node only replays (§4.5.11), and admission still runs on the `pending` or `sent` transport (A3) |
| A different unresolved operation exists | — | — | no: impossible by the creation guard; fail closed |
| The node holds a different command | — | transaction with another `command_id` | no: held; the transport TTL applies |
| Node not idle and not holding `op` (`absent`, `degraded`, …) | — | — | no: held |
| Snapshot missing or older than 900 s | — | — | no: held until a refresh |
| `op.state` ∈ {downloading, installed, verifying, unknown} or terminal | transport complete or closed | — | no: delivery already requires `queued`/`dispatched` |
| Fence or quarantine; gate closed; production gate | — | — | no |
| `test_fake` executor under an injected test gate (B3/B4) | as above | as above | as above; `PRODUCTION_GATE` stays false |

**End-to-end trace (CX-05, test gate only).**

1. Operator creation:
   * H3-B checks pass (no unresolved operation);
   * `ota_creation_ready` holds;
   * the transaction allocates `op_seq`, binds the artifact and inserts
     the operation `queued` with a `pending` transport.
2. Delivery picks the transport: `state ∈ {queued, dispatched}` (D-b),
   then `ota_dispatch_eligible`:
   * `unresolved_operation(node)` is this operation;
   * the snapshot is `idle`;
   * the result is **true**.
3. `mark_dispatch_attempt` commits `queued → dispatched` and
   `dispatch_attempted_at`.
4. `still_dispatchable` (requires `pending`) holds; the canonical v1
   bytes are published; the transport becomes `sent`.
5. The node validates `ota` (§4.5.4) and writes ADMIT_REQUESTED: mark
   raised, `otadata` snapshot and prediction stored. It sends
   `admission_request` and refreshes its hello (`active`, this
   `command_id`).
6. The Hub's admission (§6.3), on the `sent` transport, checks:
   * A2: `dispatched` with intent;
   * A3: `sent` is accepted;
   * A6: the live session;
   * A7: `ota_may_continue` (it does not require `idle`).

   It inserts the decision and publishes the authorization.
7. If the ack timeout first returns the transport to `pending` and it is
   redelivered (row 3 of the table), the node replays, and admission still
   accepts `pending`.
8. The node writes AUTHORIZED with `accepted`. The ledger applies
   `accepted`; H3-B goes to `downloading` and the transport completes
   `started`, which ends redelivery.

---

## 7. Durable journal

### 7.1 Shape

* **Keys.** Namespace `ng_ota`, keys `jrnl_a` and `jrnl_b`.
* **Value.** One fixed-size binary record, `NGJ1` schema 1, 752 B,
  little-endian, written with `nvs_set_blob` + `nvs_commit` through a
  typed-error port (not `Preferences`). A fixed-endian codec encodes every
  field explicitly; a native C++ struct layout is not the definition.
* **One record holds everything:** association, baseline, mark, tombstone,
  the one active transaction and its three-slot outbox. Every state change
  is one record write.
* There is no history and no remote clear. Revision 3 adds no key outside
  `ng_ota` (`cfg_strict` is removed with strict mode, §5.8).

### 7.2 Record layout `NGJ1` schema 1 (752 B)

Field types:

* `gen16` / `id16`: the 16 binary bytes of the 32-hex part of a
  `gen_`/`adm_`/`bsl_` identifier, or of a `boot_id` or nonce.
* `cmd8`: the 8 bytes of the `cmd_` hex.
* `lbl32` / `lbl40`: ASCII, NUL-padded; every byte after the first NUL
  is NUL.
* `slot8`: `{subtype u8, reserved u8[3] = 0, offset u32}`.
* An all-zero id field means "absent". The wire domains exclude all-zero
  ids (§4.2.2), so absence is never ambiguous.

| Offset | Size | Field | Section |
|---|---|---|---|
| 0 | 4 | magic `NGJ1` | header |
| 4 | 1 | schema = 1 | header |
| 5 | 1 | reserved = 0 | header |
| 6 | 2 | `rec_len` = 752 | header |
| 8 | 4 | `record_seq` (1 … 0xFFFFFFFE) | header |
| 12 | 4 | reserved = 0 | header |
| 16 | 2 | `life_flags`: bit0 `init_incomplete`, bit1 `fence_regression`, bit2 `fence_conflict`, bit3 `protocol_error`; others 0 | lifecycle |
| 18 | 2 | reserved = 0 | lifecycle |
| 20 | 16 | `assoc_generation` (gen16) | lifecycle |
| 36 | 4 | `assoc_ordinal` | lifecycle |
| 40 | 4 | `assoc_grant_rev` (diagnostic) | lifecycle |
| 44 | 16 | `baseline_id` (id16) | lifecycle |
| 60 | 4 | `baseline_floor` | lifecycle |
| 64 | 16 | `fence_generation` (gen16) | lifecycle |
| 80 | 4 | `fence_ordinal` | lifecycle |
| 84 | 32 | `last_running_sha256` (expected) | lifecycle |
| 116 | 4 | `last_running_len` | lifecycle |
| 120 | 1 | `last_running_slot` (0 = `ota_0`, 1 = `ota_1`) | lifecycle |
| 121 | 11 | reserved = 0 | lifecycle |
| 132 | 4 | `hw_op_seq` (mark, never decreases) | mark |
| 136 | 8 | `last_command_id` (cmd8) | mark |
| 144 | 4 | `last_op_seq` | mark |
| 148 | 1 | `last_outcome`: 0 none, 1 failed, 2 rolled_back, 3 confirmed, 4 unresolved, 5 operator_cleared | mark |
| 149 | 1 | `last_reason` (code) | mark |
| 150 | 2 | reserved = 0 | mark |
| 152 | 1 | `phase` (§7.2.1; 0 = NONE, which zeroes bytes 152–743) | txn |
| 153 | 1 | `entry_phase` (UNRESOLVED only: the phase it was entered from) | txn |
| 154 | 1 | `unres_reason` (code; UNRESOLVED only) | txn |
| 155 | 1 | reserved = 0 | txn |
| 156 | 16 | `txn_generation` (gen16) | txn |
| 172 | 4 | `txn_ordinal` | txn |
| 176 | 8 | `command_id` (cmd8) | txn |
| 184 | 4 | `op_seq` | txn |
| 188 | 32 | `fingerprint` | txn |
| 220 | 16 | `admission_id` (id16; non-zero ⇔ slot 1 present) | txn |
| 236 | 16 | `admission_nonce` (id16) | txn |
| 252 | 16 | `session_nonce` (id16, admitting connection) | txn |
| 268 | 16 | `admit_boot_id` (id16) | txn |
| 284 | 32 | `artifact_sha256` | txn |
| 316 | 4 | `artifact_size` (= canonical length L) | txn |
| 320 | 32 | `target_version` (lbl32) | txn |
| 352 | 40 | `target_build_hash` (lbl40) | txn |
| 392 | 8 | `source_slot` (slot8) | txn |
| 400 | 8 | `dest_slot` (slot8) | txn |
| 408 | 32 | `source_sha256` | txn |
| 440 | 4 | `source_len` | txn |
| 444 | 32 | `source_version` (lbl32) | txn |
| 476 | 40 | `source_build_hash` (lbl40) | txn |
| 516 | 4 | `snap_seq0` (sector 0 `seq`; 0 if not CRC-intact) | txn |
| 520 | 4 | `snap_seq1` | txn |
| 524 | 4 | `pred_seq` (the sequence `set_boot` will write) | txn |
| 528 | 1 | `snap_state0` (state code; 0 if not CRC-intact) | txn |
| 529 | 1 | `snap_state1` | txn |
| 530 | 1 | `snap_flags`: bit0/bit1 sector 0/1 CRC-intact, bit2/bit3 sector 0/1 blank, bit4 `pred_sector`; others 0 | txn |
| 531 | 1 | reserved = 0 | txn |
| 532 | 16 | `trial_boot_id` (id16) | txn |
| 548 | 4 | reserved = 0 | txn |
| 552 | 64 | outbox slot 1 (`accepted`) | outbox |
| 616 | 64 | outbox slot 2 (`installed`) | outbox |
| 680 | 64 | outbox slot 3 (terminal) | outbox |
| 744 | 4 | reserved = 0 | trailer |
| 748 | 4 | CRC-32 (IEEE 802.3, reflected, init 0xFFFFFFFF, final xor) over bytes 0 … 747 | trailer |

**Outbox slot (64 B)**

| Offset | Size | Field |
|---|---|---|
| 0 | 1 | `kind`: 0 empty, 1 `accepted`, 2 `installed`, 3 `failed`, 4 `confirmed`, 5 `rolled_back` |
| 1 | 1 | `slot_flags`: bit0 `bytes_known` (`failed` only); others 0 |
| 2 | 1 | `reason` (code; `failed` / `rolled_back`) |
| 3 | 1 | `aux8`: `phase` (`failed`) / `img_state` = valid (`confirmed`) / `dest_img_state` (`rolled_back`) |
| 4 | 4 | `aux32`: `bytes` when `bytes_known`; else 0 |
| 8 | 16 | `event_boot_id` (id16) |
| 24 | 1 | `reset_reason` (code; `confirmed`) |
| 25 | 7 | reserved = 0 |
| 32 | 32 | `payload_sha256` |

**How each event derives from the record.**

| Event | From the transaction (immutable) | From the slot (frozen at creation) |
|---|---|---|
| `accepted` | `command_id`, `txn_generation`, `op_seq`, `admission_id`, `admission_nonce` | `event_boot_id` (= `admit_boot_id`) |
| `installed` | the above, plus `dest_slot`, target labels, `artifact_sha256`, `artifact_size` | `event_boot_id` (= `admit_boot_id`) |
| `confirmed` | the above (target identity) | `event_boot_id`, `reset_reason` |
| `rolled_back` | the above, plus the source identity | `event_boot_id`, `reason`, `dest_img_state` |
| `failed` | `command_id`, `txn_generation`, `op_seq`, `admission_id` iff slot 1 present | `event_boot_id`, `reason`, `phase`, `bytes` iff `bytes_known` |

#### 7.2.1 Codes

* **`phase`:** 0 NONE, 1 ADMIT_REQUESTED, 2 AUTHORIZED, 3 VERIFIED,
  4 SELECTED, 5 TRIAL, 6 CONFIRMED, 7 DONE_FAILED, 8 DONE_ROLLED_BACK,
  9 UNRESOLVED. Tokens (§4.2.3) are the lowercase names.
* **Raw `otadata` state** (snapshot): 1 `new`, 2 `pending_verify`,
  3 `valid`, 4 `invalid`, 5 `aborted`, 6 `undefined`, 7 any other value.
* **`img_state`:** the raw codes plus 8 `no_entry` and 9 `error`.
* **`dest_img_state`:** codes 2, 4, 5 and 10 `not_intact`.
* **Reason codes** for `failed`, `rolled_back` and UNRESOLVED, and the
  `reset_reason` mapping, are append-only tables (§4.2.3). An unknown code
  makes the record INVALID1.

### 7.3 Write protocol (one transition = one record write)

| Step | Action | Outcome |
|---|---|---|
| W1 | Build the new record in RAM: `record_seq` = current + 1. Refuse if the current one is ≥ 0xFFFFFFFE (handled as DEFINITE_NOT_WRITTEN). Run the semantic validator (§7.5) on the new record; failure is a programming error: no write, and the record is reported `inconsistent`. | — |
| W2 | Target key: the one **not** holding the selected record. When `degraded` or `initializing`, the other key. When `absent`, `jrnl_a`. | — |
| W3 | `nvs_set_blob(target)`, then `nvs_commit`. | error → W5 |
| W4 | `nvs_get_blob(target)`; compare byte for byte; select it with the other key as last read (§7.4). | equal, and the new record is selected → **DURABLE**; else → W5 |
| W5 | Re-read both keys and select (§7.4). | the new record is selected → **DURABLE**; the previous record is selected and the other key is unchanged → **DEFINITE_NOT_WRITTEN**; otherwise **UNCERTAIN** |

**W1 failure.** A semantic failure of the proposed RAM record is reported
`inconsistent` through a mandatory local diagnostic (log and counter). It
does not change the stored journal or its selection (no S4), nor the
`journal.state` that hello reports; it requires no immediate publication
or request reply, and it is not the ordinary `journal_write_failed`
disposition.

**"The new record is selected" (W4 and W5, C-3)** means:

* the target key holds exactly the new bytes;
* the selection is normal or `initializing`, held by the target key. A
  `degraded` survivor does not count.

For an I1 this means `initializing` on I1's key (§5.5.4). The same bytes
therefore give the same answer through W4 and W5.

| Result | Caller rule |
|---|---|
| DURABLE | Perform the dependent step (publish, erase, `set_boot`, mark valid, …). |
| DEFINITE_NOT_WRITTEN | The previous record stays selected; the dependent step is not performed (§7.7). |
| UNCERTAIN | No dependent step, no new publication, stop OTA work, `esp_restart()`; recovery decides. |

Writes happen only on a real transition. A duplicate message, a
retransmission or a receipt never writes.

### 7.4 Reading and selecting the record

**Per key:**

| Class | Condition |
|---|---|
| MISSING | `ESP_ERR_NVS_NOT_FOUND` |
| READ_ERROR | any other read error |
| BAD | length < 16, magic ≠ `NGJ1`, `rec_len` ≠ blob length, or CRC wrong |
| FUTURE | CRC right, schema > 1 |
| PAST | CRC right, schema < 1 (reserved) |
| INVALID1 | schema 1, CRC right, semantic validation (§7.5) fails |
| VALID1 | schema 1, 752 B, CRC right, validation passes |

**Selection (first matching row):**

| # | Classes found | Journal state | Behaviour |
|---|---|---|---|
| S1 | any READ_ERROR | `read_error` | nothing written this boot; OTA refused; a trial image does not confirm; retried next boot |
| S2 | any FUTURE | `unreadable` | **never write either key**; OTA refused; a trial image does not confirm |
| S3 | exactly one VALID1 with `init_incomplete` | the other key is VALID1, equal byte for byte to its I2 image (same content, `record_seq` + 1, flag clear) → **that record, normal**; otherwise **`initializing`** | `initializing`: complete I2 over the other key (§5.5.4); nothing else is written |
| S4 | any INVALID1 or PAST (both `init_incomplete` → also here) | `inconsistent` | OTA refused; operator baseline. Not when both keys are VALID1 `init_incomplete`: every I1 leaves two I1 records, so USB full-bundle flash only (§5.5.5, C-3) |
| S5 | VALID1 + VALID1, `record_seq` differ by 1 | the higher record's state | normal |
| S6 | VALID1 + VALID1, equal `record_seq`, identical bytes | that state | normal (accepted, not expected) |
| S7 | VALID1 + VALID1, equal `record_seq`, different bytes | `conflict` | OTA refused; operator baseline |
| S8 | VALID1 + VALID1, differ by more than 1 | `inconsistent` | as S4 |
| S9 | VALID1 + MISSING or BAD | `degraded` on top of the survivor | the survivor is a **lower bound**. With a transaction: R-D1 (no new event, UNRESOLVED). Idle: wait for a baseline; no other write |
| S10 | MISSING + MISSING | `absent` | §5.5 |
| S11 | BAD + BAD, or BAD + MISSING | `corrupt` | OTA refused; trial does not confirm; operator baseline |

**Derived states on a normally selected record** (first match):

1. `protocol_error` flag set → `protocol_error`.
2. Phase UNRESOLVED → `unresolved`.
3. Any other transaction → `active`.
4. Idle, `record_seq > 0xFFFFFFE0` → `exhausted`.
5. Idle, and the observed running slot or computed identity ≠
   `last_running_*`, or the observed running `img_state ≠ valid` →
   `external_change`.
6. Otherwise `idle`.

These states are disjoint, and only `idle` permits a new operation.

**Unavailable running evidence (C-4).** An unobserved running slot or an
identity not computed this boot is neither a difference (D5) nor a match.
A positive D5 condition still gives `external_change`, whatever else is
unavailable. Without one, the reported state is `idle` (D6), but it is
not operationally ready: it permits no new operation, and as `idle` it is
no baseline state (`baseline_from`). The node may keep which evidence is
unavailable as a local diagnostic; nothing is reported for it beyond
`journal_state`. Four things stay separate: the reported `journal_state`
(this list), evidence completeness (all three observations made), the
permission for a new operation (`idle` with complete, matching evidence
and no UNCERTAIN write this boot, §7.3), and baseline authorization,
which only the later gates of §5.5.2–§5.5.3 grant, on evidence
re-evaluated when the decision is applied.

### 7.5 Event grammar and semantic validator (schema 1)

**Event sets.** The slots hold one of exactly seven event sets:

| Set | Slot 1 | Slot 2 | Slot 3 |
|---|---|---|---|
| E0 | — | — | — |
| E1 | `accepted` | — | — |
| E2 | `accepted` | `installed` | — |
| E3c | `accepted` | `installed` | `confirmed` |
| E3r | `accepted` | `installed` | `rolled_back` |
| E3fa | — | — | `failed` (phase `admission`) |
| E3fp | `accepted` | — | `failed` (phase ≠ `admission`) |

**Phase → permitted sets.**

| Phase | Sets |
|---|---|
| NONE (no transaction) | E0 (with V7's all-zero transaction area) |
| ADMIT_REQUESTED | E0 |
| AUTHORIZED, VERIFIED | E1 |
| SELECTED, TRIAL | E2 |
| CONFIRMED | E3c |
| DONE_ROLLED_BACK | E3r |
| DONE_FAILED | E3fa, E3fp |
| UNRESOLVED | the sets of its `entry_phase` (any of ADMIT_REQUESTED … DONE_ROLLED_BACK); E0 to E3* are all representable |

**Rules.**

* A slot is written at most once per transaction.
* **No write ever changes or clears an occupied slot**, except retirement
  and a baseline, which end the transaction.
* Authorization presence is a **fact**, not a phase number:
  `admission_id ≠ 0` ⇔ slot 1 present.
* Three slots suffice: `admission_request`, `progress` and the stateless
  replies are not events; there is no `failed` after `installed`; there is
  no second terminal event. Later uncertainty never replaces slot 3; it
  only changes the phase to UNRESOLVED.

**Semantic validator V1–V15.** This is exactly what B1's record codec
implements.

**Scope (C-2, 2026-11-02).**

* **Every record:** V1–V7, V9–V14 and V15a.
* **Only with a transaction** (phase ≠ NONE): V8 and V15b.
* **Phase NONE** instead requires the canonical zeroed transaction area,
  bytes 152–743 (V7). Its slots are then E0 and every transaction field
  is 0, so V9–V14 hold (V14 constrains occupied slots only).
* **Any transaction phase,** UNRESOLVED included, must pass every rule in
  full. The scoping weakens no check on an actual transaction.

| # | Rule |
|---|---|
| V1 | Reserved bytes are 0; label padding is canonical; every code is known. |
| V2 | `baseline_id ≠ 0`, `assoc_generation ≠ 0`, `assoc_ordinal ≥ 1`. |
| V3 | `hw_op_seq ≥ baseline_floor`. |
| V4 | At most one fence flag. Fence fields are non-zero ⇔ a fence flag is set. |
| V5 | `init_incomplete` ⇒ phase NONE and `record_seq = 1`. |
| V6 | `last_outcome = 0` ⇔ the tombstone fields are all 0; `last_op_seq ≤ hw_op_seq`. |
| V7 | Phase NONE ⇔ bytes 152–743 are all zero. |
| V8 | With a transaction: `txn_generation ≠ 0`; `1 ≤ txn_ordinal ≤ assoc_ordinal` (equal ⇒ same generation); `command_id`, `admission_nonce`, `session_nonce` and `admit_boot_id` non-zero; `1 ≤ op_seq ≤ hw_op_seq`; `artifact_size ≥ 1`; non-empty labels; distinct source and destination slots matching the partition table. |
| V9 | Slot kinds sit in their slot (1 `accepted`, 2 `installed`, 3 `failed`/`confirmed`/`rolled_back`); the slots form one of E0..E3fp. |
| V10 | `admission_id ≠ 0` ⇔ slot 1 present. |
| V11 | The event set is permitted for the phase (table above; UNRESOLVED uses `entry_phase`). |
| V12 | `entry_phase ≠ 0` ⇔ `unres_reason ≠ 0` ⇔ phase UNRESOLVED; phase UNRESOLVED ⇒ `entry_phase` ∈ ADMIT_REQUESTED … DONE_ROLLED_BACK. |
| V13 | Phase TRIAL or CONFIRMED ⇒ `trial_boot_id ≠ 0`; `trial_boot_id ≠ 0` ⇒ phase ∈ {TRIAL, CONFIRMED, DONE_ROLLED_BACK, UNRESOLVED}. |
| V14 | Slot facts. `accepted`/`installed`: boot = `admit_boot_id`, other facts 0. `failed`: the reason is permitted for its phase (§4.2.3), phase `admission` ⇔ slot 1 empty, phase `admission` ⇒ `bytes_known` and `bytes = 0`, `bytes ≤ artifact_size`. `confirmed`: `img_state = valid`, boot ≠ `admit_boot_id`. `rolled_back`: reason ∈ `rollback_reason`, `dest_img_state` ∈ its set. Every event boot is non-zero. |
| V15 | **V15a**, every record: `1 ≤ record_seq ≤ 0xFFFFFFFE`. **V15b**, with a transaction only: the snapshot is canonical (a sector that is not CRC-intact stores `seq` 0 and state 0); the snapshot's active entry is in the source slot with state `valid`; `pred_sector` = the other sector; `pred_seq` = the formula of B-5. A transaction whose snapshot is missing (all zero) or fails any of these clauses is invalid. Phase NONE has no snapshot; its bytes 516–531 are zero by V7. |

**C-2 truth table.** "n/a" means the rule does not apply to that record
under the scope above.

| Record | V7 | V8 | V11 | V12 | V15a | V15b | Verdict |
|---|---|---|---|---|---|---|---|
| Complete idle baseline (I2 image: NONE, `record_seq` 2, `init_incomplete` 0, bytes 152–743 zero); likewise the I1 image (`record_seq` 1, V5) | pass (all zero) | n/a | pass (NONE → E0) | pass (all 0, not UNRESOLVED) | pass | n/a | VALID1 → `idle` / `initializing` |
| Active transaction (for example ADMIT_REQUESTED, E0) with a canonical snapshot, active entry in `S` `valid`, correct `pred_sector`/`pred_seq` | pass (not all zero) | pass | pass | pass | pass | pass | VALID1 → `active` |
| The same transaction with the snapshot all zero, the active entry not `S`/`valid`, or a wrong prediction | pass | pass | pass | pass | pass | **fail** | INVALID1: never written (W1); on read S4 → `inconsistent`, OTA refused, operator baseline |
| R-D1: degraded survivor in DONE_ROLLED_BACK (E3r) written UNRESOLVED (`journal_degraded`, `entry_phase` DONE_ROLLED_BACK); bytes 155–743 unchanged | pass | pass | pass (E3r under `entry_phase`) | pass | pass (`record_seq` + 1) | pass (snapshot unchanged) | VALID1 → `unresolved`; all three slots kept, slot 3 `rolled_back` still published and later the tombstone outcome (§5.5.4) |
| T16 on CONFIRMED (E3c): grant with `o > oa` | pass | pass (`txn_ordinal` < new `assoc_ordinal`) | pass | pass | pass | pass | VALID1 → `active`; only association/fence bytes and `record_seq` differ, so the outcome `confirmed` is unchanged |

V1–V15 judge one record. That R-D1 and T16 leave every other byte
unchanged is a **transition** rule (§8.1, I11), checked against the
record being replaced.

**Stop-and-wait publication.**

* The node publishes the lowest present slot without a final receipt
  (RAM), and the next only after that receipt.
* Resend runs every 15 s, backing off to 300 s, and restarts on a new
  connection.
* After a reboot every present slot is non-final in RAM and is replayed
  in order; the Hub answers with stored final receipts.
* A `need` list makes the node republish the named slots.

### 7.6 Retirement (T11)

* **When.** The phase is CONFIRMED, DONE_FAILED or DONE_ROLLED_BACK, and
  every present slot has a **final** receipt (any final disposition) in
  RAM, this boot.
* **One write:**
  * zero the transaction and outbox;
  * set the tombstone, with outcome = slot 3 kind;
  * set `last_running_*` to the identity the outcome implies: the target
    slot and artifact identity for `confirmed`, the source slot and
    identity otherwise;
  * set `protocol_error` if any slot's final receipt was
    `rejected_protocol` or `conflict`;
  * keep `hw_op_seq`.
* **After it**, a refresh hello. If the running image does not match the
  implied identity, the next evaluation reports `external_change` (§7.4),
  so a discrepancy is never absorbed into the baseline.
* **UNRESOLVED** is retired only by a baseline (§5.5).
* Nothing is retired with a non-final or staged slot.

### 7.7 NVS capacity, wear and fail-closed storage

**Nominal entry costs** (IDF 4.4.7 v2 format; 32-B entries, 126 per page;
**VERIFY** in the B2 model, D-15):

* single-chunk blob = 1 index + 1 chunk header + ⌈len/32⌉ data entries.
  `NGJ1`: 1 + 1 + 24 = **26**;
* a blob that does not fit the active page is split into chunks: one more
  header entry per extra chunk, and placement depends on page state and
  garbage collection;
* a string must fit one page; a namespace costs 1.

**`ng_ota` nominal counts** (single-chunk, before garbage collection):

| State | Entries | Status |
|---|---|---|
| steady (2 × 26 + namespace) | 53 | nominal |
| during one rewrite (new copy before the old is erased) | 79 | nominal |
| all three copies split, using Revision 2's +4 per blob | 3 × 30 + 1 = 91 | an envelope from an unproved per-blob allowance, **not** a derived bound; the B2 model derives the real joint bound from pinned chunk placement and GC relocation |

**Partition.** 5 pages × 126 = 630 entries; one page is kept free for
GC, leaving **504** nominal live-entry capacity.

**Competing users** (estimates, **none measured**):

| Namespace | Entries |
|---|---|
| `ng_prov` | ≥ 24 under the proposed caps (Hub-generated: namespace 1, SSID 3, PSK 4, host 3, port 1, three 64-B strings 12); unbounded for existing long values |
| `ng_cfg` | namespace + 2 × (1 + 1 + 44) + `active_slot` string (2) = 95 for 1.4-KiB blobs; blob length not bounded in the inspected store |
| `ng_cal` | grows per calibrated device |
| `ng_camcmd` | one record |
| `phy`, Wi-Fi | unmeasured |

A margin computed from these is an estimate only. No terminal-write
reservation is claimed.

**Runtime filter (before T01).**

* `F = nvs_get_stats().free_entries − 126`. Under N-4 this counts erased
  entries and the GC page, so `F` is an **upper bound** on what GC could
  make available, not immediately writable space.
* Require `F ≥ 104` (4 × 26); otherwise `rejected` /
  `storage_insufficient`.
* This filter refuses obviously full partitions. It proves nothing, and
  every write is still checked (§7.3).

**Bounding competing writes.** While a transaction exists, the node
defers:

* `config`, `calibrate` and `calibrate_save` (ignored, no ack; the Hub
  already holds them during an unresolved OTA);
* camera journal writes (busy).

This also satisfies R-J5. The Hub image builder gains v1 caps (B3).

**Fail-closed rules.**

| Situation | Behaviour |
|---|---|
| Filter fails | `rejected` / `storage_insufficient`; nothing written |
| T01 DEFINITE_NOT_WRITTEN | `rejected` / `journal_write_failed`; nothing sent |
| T02 DEFINITE_NOT_WRITTEN | no erase, no `accepted`; stays ADMIT_REQUESTED; at window end T03 with `journal_write_failed` (phase `admission`); if that fails too, the Hub reaches `unknown` by deadline |
| T04 DEFINITE_NOT_WRITTEN | no `set_boot`; T05 with `journal_write_failed` (phase `verify`) if writable |
| T06 DEFINITE_NOT_WRITTEN (selection happened) | restart anyway; recovery derives selection from the snapshot classifier (R-P) |
| T08 (TRIAL) not written | no confirmation; restart (the bootloader aborts the trial) |
| T09 (CONFIRMED) not written after an observed VALID | restart; recovery confirms from a positive observation (R-P3) |
| Any UNCERTAIN | restart; recovery decides |
| All writes fail after the switch | local safety only: no confirm, roll back if possible; no event fabricated; the Hub reaches `unknown` |
| Occupied slot targeted | impossible by grammar; the validator refuses it (W1) |

**Wear (estimate).**

* A success costs 7 writes: T01, T02, T04, T06, T08, T09, T11.
* Failure paths cost 3–5; a baseline costs 2.
* Hellos, receipts and duplicates cost 0.
* Only bench measurement with competing users qualifies wear (F1-E).

| Claim | Basis |
|---|---|
| Entry costs, 504 nominal capacity | mathematical, from the format (VERIFY) |
| Selection, write classification, deferral, exhaustion | host model (B2) |
| Real `free_entries`, GC timing, power-cut atomicity, endurance, other users | **unmeasured**; bench (F1-E) |

---

## 8. Node OTA state machine

### 8.1 Transition table

The OTA core executes transitions one at a time. Grant, receipt and
recovery handlers post inputs to it and never write the record themselves.
Every write is one §7.3 write, validated by V1–V15 first.

| # | From | Trigger and guard | Write (one record) | After DURABLE | On DEFINITE / UNCERTAIN |
|---|---|---|---|---|---|
| T01 | NONE (`idle`) | Valid `ota` (§4.5.4 steps 1–9) | → ADMIT_REQUESTED: transaction identity; `txn_generation`/`ordinal` = association; source identity and slot; destination; **raw `otadata` snapshot**, `pred_sector`, `pred_seq` (B-5); `admit_boot_id`; `session_nonce`; fresh `admission_nonce`; `hw_op_seq = op_seq` | send `admission_request` | `rejected` / `journal_write_failed` · restart |
| T02 | ADMIT_REQUESTED | first valid authorization (§4.5.6), same connection, association unchanged | → AUTHORIZED: `admission_id`; slot 1 `accepted` | publish slot 1; `esp_ota_begin` within `start_within_s` | §7.7 · restart |
| T03 | ADMIT_REQUESTED | refusal / window elapsed / disconnect / generation change | → DONE_FAILED: slot 3 `failed`, phase `admission`, reason `not_authorized` / `admission_timeout` / `admission_interrupted` / `generation_replaced` / `journal_write_failed`, `bytes` 0 | publish slot 3 | hello reports · restart |
| T04 | AUTHORIZED | download complete; D1–D7 pass (§10.3); raw `otadata` **equals the snapshot**; `install_within_s` not elapsed | → VERIFIED (**switch intent**) | under the switch mutex: last guard (§8.2), then `esp_ota_set_boot_partition(dest)` | no `set_boot`; T05 if writable · restart |
| T05 | AUTHORIZED, or VERIFIED before `set_boot` | failure, timeout, generation change, or `otadata` changed (`otadata_changed`, phase `verify`); in VERIFIED: last guard failed (phase `switch`, `install_timeout` / `generation_replaced`) | → DONE_FAILED: slot 3 `failed` with phase, reason and exact `bytes` | publish | hello reports · restart |
| T06 | VERIFIED | `set_boot` returned `ESP_OK` **and** a raw re-read shows sector `pred_sector` = {`pred_seq`, NEW} CRC-intact, with the other sector unchanged | → SELECTED: slot 2 `installed` | publish slot 2; wait ≤ 10 s for its receipt; restart | restart (recovery: R-P) |
| T07 | VERIFIED | `set_boot` error, or the T06 re-read differs | classify (§9.2): NOSEL → DONE_FAILED (`switch_rejected`, phase `switch`, `bytes` = size); SEL with state NEW → as T06; AMBIG / FOREIGN / UNREAD → UNRESOLVED (`switch_ambiguous` / `foreign_otadata`) | publish if an event was created; restart | restart |
| T08 | VERIFIED or SELECTED, at boot recovery (R-P2) | destination running with `H(R) = Ha`; observed state `pending_verify` | → TRIAL: `trial_boot_id` = this boot; slot 2 if missing | run trial health (F1-D) | no confirmation; restart |
| T09 | TRIAL, same boot | health passed; running slot = destination; `H(R) = Ha` (computed this boot; the running partition is never written); labels = target; boot = `trial_boot_id`; pre-call state `pending_verify` | call `esp_ota_mark_app_valid_cancel_rollback()`. **Only if** it returned `ESP_OK`, **and** the post-call API state is `valid`, **and** the raw entry at `pred_sector` is CRC-intact {`pred_seq`, VALID}, **and** the other sector is unchanged: → CONFIRMED with slot 3 `confirmed` (this boot, `img_state` valid as observed, reset reason) | publish slot 3 | any other result: **no write**; restart; recovery decides from observation (R-P3 / R-P4 / R-P7) |
| T10 | TRIAL, same boot | health failed, or a T09 guard failed before the call | `esp_ota_mark_app_invalid_rollback_and_reboot()` without a write; recovery yields `trial_rejected` (or `trial_reset` if the call did not land) | — | — |
| T11 | CONFIRMED / DONE_* | final receipts for every present slot | retirement (§7.6) | refresh hello | stay; retry |
| T12 | ADMIT_REQUESTED … TRIAL (a §9.3 row or T07); additionally, **by R-D1 only**, a degraded survivor in CONFIRMED / DONE_* | §9.3 row without positive evidence, or R-D1 | → UNRESOLVED: `entry_phase` = the phase left, `unres_reason`; only bytes 152–154 and `record_seq` change; **every occupied slot unchanged** | publish existing slots; refresh hello | hello reports |
| T13 | `absent` / `degraded` / `external_change` / `unresolved` (pending empty) / `exhausted` | accepted automatic `baseline` (§5.5.3) | I1, then I2 (§5.5.4) | refresh hello | retry I1 in a later session; I2 locally |
| T14 | `corrupt` / `conflict` / `inconsistent` (not two I1 records, C-3) / `protocol_error` | accepted operator `baseline` | I1, then I2 | refresh hello | as T13 |
| T15 | `initializing` | boot, or a replay of the held decision | I2 | refresh hello | retry next boot |
| T16 | `idle` / `active` (CONFIRMED and DONE_* included) | grant with `o > oa` (with §5.4), or a new fence | one record write of the association and fence fields (§5.1) and `record_seq`. Only the §5.4 rows for ADMIT_REQUESTED, AUTHORIZED and unswitched VERIFIED also write DONE_FAILED with slot 3 `generation_replaced`. From SELECTED, TRIAL, CONFIRMED and DONE_* the phase and bytes 152–743 stay unchanged, so an established outcome is never altered | refresh hello | RAM verdict kept; retried at the next grant |

**Terminal records (C-2).** From CONFIRMED, DONE_FAILED or
DONE_ROLLED_BACK only three writes exist, and none of them changes or
clears an occupied slot:

* T11, retirement;
* T16, association and fence metadata only;
* R-D1 (T12), a degraded survivor wrapped in UNRESOLVED with the terminal
  phase as `entry_phase`.

UNRESOLVED is left only by a baseline (T13/T14). No write from a terminal
or UNRESOLVED record returns to a non-terminal phase, creates a slot, or
rewrites terminal evidence. Recovery never creates slot 1, never moves to
AUTHORIZED or VERIFIED, and never calls `esp_ota_begin` or `set_boot`.

### 8.2 Persistence timing and timer anchors

| Outward or irreversible step | Durable before it |
|---|---|
| send `admission_request` | ADMIT_REQUESTED (mark, snapshot, prediction, nonces) |
| `esp_ota_begin` (slot erase) | AUTHORIZED with `accepted` |
| `esp_ota_set_boot_partition` | VERIFIED (all checks passed; snapshot re-checked) |
| reboot into the candidate | SELECTED with `installed`, or recovery-derivable (R-P) |
| mark valid | TRIAL (`trial_boot_id`) |
| mark invalid | nothing (rollback is the safe direction) |
| publish a durable event | its slot, with digest |
| retirement | final receipts for every present slot |

| Timer | Anchor (node monotonic clock) | Checked |
|---|---|---|
| `admission_wait_s` = 60 | first send of `admission_request` | before T02 accepts; at expiry → T03 |
| `start_within_s` (≤ 60) | completion of the T02 write | `esp_ota_begin` must start before it; else T05 (`install_timeout`, phase `download`) |
| `install_within_s` (≤ 780) | completion of the T02 write | at every block; before the T04 write; and the **last guard**, inside the switch mutex immediately before `set_boot`. If elapsed there, T05 with phase `switch` and no `set_boot` |
| SELECTED receipt wait 10 s | T06 DURABLE | then restart regardless |
| Hub phase deadline | Hub clock, from the `accepted` ledger commit (H3-B, 900 s) | transport latency may still make the Hub `unknown`; no node timer guarantees timely delivery |

---

## 9. Crash and replay recovery

### 9.1 Principles

Boot recovery runs once per boot, before MQTT, except for the rows that
Amendment B below permits after the initial CONNACK. Writes that create an
event for the **current** boot wait until the RNG is RF-backed (D-13). Its
inputs:

* the selected record (§7.4);
* the running slot `R`, its identity `H(R)` (hash over `[0, L)`) and the
  API state;
* the raw `otadata` sectors (`esp_partition_read`).

1. **Positive evidence only.** An outcome event is created only from
   positive evidence:
   * `failed`: either the write-ahead rule (set_boot is never called
     before a durable VERIFIED, so a non-degraded record in
     ADMIT_REQUESTED or AUTHORIZED proves no selection was attempted), or
     a NOSEL witness (§9.2);
   * `installed`: a durable SELECTED, or a SEL witness;
   * `rolled_back`: proven selection, plus the source running with the
     recorded identity, plus an observed destination state;
   * `confirmed`: the destination running with the artifact identity,
     after a durable TRIAL, with the API and the raw entry both `valid`.

   **Equality of `otadata` with the snapshot is never by itself evidence
   of no selection.**
2. **Existing events are immutable.** Terminal and UNRESOLVED records are
   quiescent. The one recovery write on a terminal record is R-D1, which
   changes only the phase to UNRESOLVED and keeps every slot. Recovery
   adds only slot 2 and/or slot 3 to a non-terminal phase, and only in the
   combinations of §7.5.
3. **A degraded journal creates nothing.** In S9 the survivor's phase is
   a lower bound: the lost newer copy may have created and published an
   event. A survivor with a transaction is written UNRESOLVED
   (`journal_degraded`), keeping its slots, and local safety applies.
4. **Default UNRESOLVED.** Every combination not matched by a row is
   UNRESOLVED (`unclassified`), with local safety.

> **Amendment B — recovery timing of the boot-ID-dependent rows (approved
> by the architecture owner, 2026-11-15).** This is normative. It records
> the accepted Durable Admission ordering. It is not a redesign.
>
> 1. **Unchanged ordering.** Journal selection (§7.4), R-I and R-D1 keep
>    their existing ordering: they run before MQTT.
> 2. **Permitted later.** R-U's assessment and the R-A1/R-A2 recovery need
>    this boot's `boot_id`, which is drawn RF-backed (D-13) when the
>    initial MQTT CONNACK creates the connection identity. They may run
>    after that point, provided they complete before all of the following:
>    * the first `hello` of the boot is published;
>    * any new consequential OTA action that uses that connection;
>    * any newly authorizing OTA grant or admission state is consumed.
> 3. **Completion.** A row is complete when one of these holds:
>    * its write is durable;
>    * R-U decided that no recovery write happens this boot;
>    * its write was DEFINITE_NOT_WRITTEN. Then the record keeps its
>      pending phase, the node reports that state accurately, and the row
>      is retried within the bounded retries.
> 4. **R-U is unchanged.** If the required hardware evidence is
>    unavailable (`otadata` unread or `H(R)` not computable), no new
>    recovery journal write is made during that boot.
> 5. **Callbacks before completion.** MQTT callbacks can run before
>    recovery completes, and they may receive, decode and reject stale
>    input. Input received before completion is not consumed as OTA
>    authorization and starts no consequential OTA action.
> 6. **Scope.** This amendment covers only the timing of R-U, R-A1 and
>    R-A2. It changes no other row and does not change local safety
>    (§9.4). It authorizes no new concurrency, no weaker randomness and no
>    protocol mechanism.

### 9.2 `otadata` evidence and the switch classifier

**Definitions per sector** (B-3):

* **blank**: all 32 entry bytes are 0xFF;
* **CRC-intact**: `seq ≠ 0xFFFFFFFF` and the CRC is correct;
* **selectable**: CRC-intact and state ∉ {INVALID, ABORTED};
* **active**: the selectable entry with the higher `seq`;
* the **running partition** is the partition executing now. The
  **configured next** partition (`esp_ota_get_boot_partition`) is a
  projection of the active entry and may differ after a fallback.

**Switch-intent snapshot.**

* T01 stores both sectors (CRC-intact flag, `seq` and state code, blank
  flag).
* It requires the active entry to be `valid` and in the source slot.
* It stores `pred_sector = 1 − active` and `pred_seq` from the B-5
  formula.
* T04 re-reads and requires equality, so the snapshot is exact
  immediately before `set_boot`.

Let `p`/`q` be the snapshot of the predicted and the other sector, and
`P`/`Q` their present contents. Let `N(p)` be the states the predicted
sector can show **without** any selection by this transaction: `{p.state}`,
plus `aborted` if `p.state = pending_verify` (the bootloader's rewrite).

**Classifier** (evaluated in this order; the five classes partition every
input):

| Class | Condition | Meaning |
|---|---|---|
| UNREAD | the raw read failed | nothing is known |
| FOREIGN | `Q ≠ q`; or `P` CRC-intact with a `seq` that is neither `pred_seq` nor `p.seq`; or `P.seq = p.seq ≠ pred_seq` with `P.state ∉ N(p)` | a writer outside this transaction (USB upload, another tool) |
| AMBIG | `P` not CRC-intact (blank or garbage); or `P.seq = pred_seq = p.seq` and `P.state ∈ N(p)` | selection and non-selection both explain the bytes: an erase cut after a completed selection leaves a blank sector, and **sequence reuse after a rollback** can restore the exact snapshot (CX-17) |
| SEL(s) | `P` CRC-intact, `P.seq = pred_seq`, and not AMBIG | a selection write completed: `set_boot` is the only writer of `pred_seq` into that sector; `s = P.state` |
| NOSEL | `p` CRC-intact with `p.seq ≠ pred_seq`, and `P.seq = p.seq`, `P.state ∈ N(p)` | **positive non-selection witness**: a selection would have erased `p` irreversibly (TA-3) |

Consequences, deliberately conservative:

* After a previous rollback (`{1 VALID, 2 ABORTED}`, destination `ota_1`),
  `pred_seq = 2 = p.seq`. A crash between switch intent and SELECTED can
  never produce NOSEL; it ends SEL or AMBIG.
* After a first USB install (sector 1 blank), no NOSEL exists either:
  blank is AMBIG.
* NOSEL exists when the predicted sector holds an older entry with another
  sequence, for example after a successful update.

The model in Appendix A enumerates these histories.

T07 uses this classifier in the same boot. It does not use the extra
knowledge that no bootloader ran since `set_boot`.

### 9.3 Decision procedure (first matching row)

`S`/`D` are the recorded source and destination; `Hs` and `Ha` are the
recorded source and artifact identities. **Running class:**

* `S-ok`: running slot `S` and `H(R) = Hs`;
* `D-ok`: running slot `D` and `H(R) = Ha`;
* otherwise `mismatch`.

`dest_obs`:

* SEL or AMBIG on an intact `pred_seq` entry: its state;
* `P` not CRC-intact: `not_intact`.

| # | Condition | Action (one write unless "none") | Events created | H3-B result |
|---|---|---|---|---|
| R-J | selection state `read_error`, `unreadable`, `inconsistent`, `conflict`, `corrupt`, `absent` | none; local safety (§9.4) | — | — |
| R-I | `initializing` | T15 (I2) | — | — |
| R-D1 | `degraded`, survivor with a transaction not in UNRESOLVED (ADMIT_REQUESTED … DONE_ROLLED_BACK, terminal phases included) | → UNRESOLVED (`journal_degraded`, `entry_phase` = the survivor's phase); every occupied slot kept byte for byte, terminal slot 3 included | none | as already retained, else `unknown` |
| R-D2 | `degraded`, idle or UNRESOLVED survivor | none (await a baseline) | — | — |
| R-Q | phase CONFIRMED, DONE_FAILED, DONE_ROLLED_BACK or UNRESOLVED | none; drain; T11 when final | — | as retained |
| R-U | `otadata` UNREAD, or `H(R)` not computable | none this boot; local safety; retry next boot | — | — |
| R-A1 | ADMIT_REQUESTED | → DONE_FAILED, phase `admission`, `admission_interrupted`, `bytes` 0 | slot 3 | `failed` |
| R-A2 | AUTHORIZED | → DONE_FAILED, phase `download`, `interrupted`, `bytes` omitted (unknown) | slot 3 | `failed` |
| R-F | VERIFIED, SELECTED or TRIAL; class FOREIGN | → UNRESOLVED (`foreign_otadata`) | none | `unknown` |
| R-V1 | VERIFIED; AMBIG | → UNRESOLVED (`switch_ambiguous`) | none | `unknown` |
| R-V2 | VERIFIED; NOSEL | → DONE_FAILED, phase `switch`, `interrupted_before_switch`, `bytes` = size | slot 3 | `failed` |
| R-S1 | SELECTED or TRIAL; NOSEL | → UNRESOLVED (`selection_contradiction`) | none | `unknown` |
| R-P1 | VERIFIED + SEL, or SELECTED/TRIAL + SEL or AMBIG; running `mismatch` | → UNRESOLVED (`identity_mismatch`) | none | `unknown` (D-18) |
| R-P2 | same; `D-ok`; `dest_obs = pending_verify`; phase VERIFIED or SELECTED | → TRIAL (T08); slot 2 if missing | slot 2 | `installed` |
| R-P3 | same; `D-ok`; `dest_obs = valid`; phase TRIAL; API state `valid` | → CONFIRMED; slot 3 `confirmed` with **this** boot (it observes `valid`) | slot 3 | `verifying` → health |
| R-P4 | same; `S-ok`; `dest_obs = aborted` | → DONE_ROLLED_BACK; slot 2 if missing; reason `trial_reset` (TRIAL) or `not_confirmed` (VERIFIED/SELECTED) | slot 2?, slot 3 | `rolled_back` |
| R-P5 | same; `S-ok`; `dest_obs = invalid` | → DONE_ROLLED_BACK; `trial_rejected` (TRIAL) or `rollback_unspecified` | slot 2?, slot 3 | `rolled_back` |
| R-P6 | same; `S-ok`; `dest_obs = pending_verify`; phase VERIFIED or SELECTED | → DONE_ROLLED_BACK; `fallback_boot` | slot 2?, slot 3 | `rolled_back` |
| R-P7 | same; `S-ok`; `dest_obs = not_intact`; phase SELECTED or TRIAL (VERIFIED with it is AMBIG, R-V1) | → DONE_ROLLED_BACK; `rollback_unspecified` | slot 3 | `rolled_back` |
| R-P8 | same; any other `dest_obs` / phase / running combination (for example `D-ok` with `aborted`, `S-ok` with `new` or `valid`, `D-ok` with `pending_verify` in TRIAL) | → UNRESOLVED (`selection_contradiction`) | none | `unknown` |
| R-Z | anything not matched above | → UNRESOLVED (`unclassified`) | none | `unknown` |

Every row is evaluated on the record selected **now**. Its write passes
V1–V15 by construction (scope of §7.5):

* R-I (I2) writes phase NONE with the zeroed transaction area, so V8 and
  V15b do not apply;
* UNRESOLVED keeps the entry phase's event set, including a terminal one
  from R-D1, and the unchanged snapshot (V15b);
* R-A1/R-A2/R-V2 produce E3fa/E3fp;
* R-P2 produces E2;
* R-P3 produces E3c;
* R-P4..R-P7 produce E3r.

The executable model checks this property on every write (Appendix A),
on its abstraction. Its validator already used the transaction-only
scope of C-2 and does not model the V15b snapshot clauses.

### 9.4 Local safety (independent of the row)

After the row's write, if the running image's API state is
`pending_verify` and the record is not a TRIAL written in this boot:

* never confirm;
* call `esp_ota_mark_app_invalid_rollback_and_reboot()` if rollback is
  possible;
* otherwise stay pending, refuse OTA and report.

The same applies in every journal state where no row applies (R-J,
§5.5.6).

### 9.5 Idempotency and repeated cuts

* **Quiescence.** Rows R-Q and R-D2 write nothing. Every other row's write
  leads to a phase whose next evaluation is R-Q, or to TRIAL, which after
  the next reset is R-P4/R-P5/R-P7, or to `idle` (R-I).
* **Cut before a row's write.** The next boot re-evaluates from the same
  record. Physical evidence may have moved on in between: for example
  `fallback_boot` becomes `not_confirmed` once the bootloader has rewritten
  `pending_verify` as `aborted`. Both are truthful, and nothing was
  published.
* **Cut during a row's write.** The write is DEFINITE (old record) or the
  torn key makes the journal `degraded`. Then R-D1 writes UNRESOLVED,
  keeping the survivor's slots. No event is ever re-created from a
  lower-bound record.
* **Payload identity.** An event is published only after its record is
  DURABLE, so a persisted or published event id never changes payload
  (§4.5.7).
* **Retirement then copy loss.** The terminal record survives in the
  other key → S9 with a terminal survivor → R-D1 keeps every slot,
  including slot 3, under UNRESOLVED. The Hub answers with its stored
  final receipts, and an automatic baseline (pending empty) retires it.
  The tombstone keeps the slot 3 kind (§5.5.4).

### 9.6 Conditions without a transaction

| Condition | Action |
|---|---|
| `idle` and the running image matches `last_running_*` with `valid` | normal |
| `idle`, mismatch or not `valid` | `external_change` (derived, no write) until a baseline |
| `idle`, slot or identity unavailable, no mismatch, `valid` | `idle`, not ready: no new operation, no baseline, no write (§7.4 C-4) |
| `absent`, `degraded` | §5.5 |
| `corrupt` / `conflict` / `inconsistent` / `unreadable` / `read_error` | OTA refused; never overwritten automatically; a trial image does not confirm |
| NVS format (N-3) | `absent` plus no credentials (§5.5.7) |
| Target image unreadable | no event needs it: the target identity is in the transaction |
| Generation change during a trial | §5.4 |

---

## 10. Hub receipts, H3-B reconciliation, identity and schema

### 10.1 Inbox / receipt ledger

#### 10.1.1 Key and contents

`ota_event_receipts` holds one row per durable node event.

* **Key:** `UNIQUE (node_id, node_generation, command_id, event_seq)`.
* **Immutable content:** `event`, `payload_sha256` (of the exact canonical
  bytes received), `payload_json` (≤ 768 B), `operation_id` (NULL for an
  orphan) and `received_at`.
* **State:** `final` (0 = staged, 1 = final), `disposition`, `applied`,
  `h3b_disposition`, `need_json`, `receipt_json` and `finalized_at`.
  * A staged row may be updated **once**, to final.
  * A final row is immutable (trigger).
  * Rows are never deleted.

The ledger is independent of H3-B's bounded evidence log (E-a) and is
the receipt authority.

#### 10.1.2 Dispositions

| Disposition | `final` | `applied` | Meaning | Node reaction |
|---|---|---|---|---|
| `awaiting_predecessor` | 0 | 0 | **staged**: a required predecessor is missing from the ledger, or present but not yet final | republish `need`; never retire |
| `applied` | 1 | 1 | the H3-B transition happened | slot final |
| `retained` | 1 | 0 | held; not applied. `h3b_disposition` gives the reason: the H3-B state refuses it (`out_of_order`, `ignored_terminal`, `rejected_evidence`), a predecessor was final but not applied (`predecessor_not_applied`), or `accepted` without a matching admission row (`admission_unknown`) | slot final |
| `superseded` | 1 | 0 | the event's generation is no longer the registration's | slot final |
| `orphan` | 1 | 0 | no operation with this `command_id` (bounded per node) | slot final |
| `rejected_protocol` | 1 | 0 | structurally invalid or binding-mismatched (L3); payload retained (bounded) | slot final; `protocol_error` at retirement |
| `conflict` | 1 | 0 | same key, different digest. The original row is untouched; the conflicting payload is kept in `ota_protocol_conflicts`; the receipt echoes the **incoming** digest | slot final; `protocol_error` at retirement |

`final` means **durably held by the Hub**, which is all retirement needs.
Whether H3-B advanced is the separate fact `applied`.

#### 10.1.3 Transaction order

```
outside a transaction: cap; canonical check; schema (§4.2) on the key fields;
   unparsable key fields → drop, count, no receipt (the node keeps retrying)
   d := SHA-256(payload bytes)
BEGIN IMMEDIATE
  L1  row := ledger[key]
      row and row.digest = d:
          row.final        → RESPONSE := row.receipt_json            (no writes)
          row staged       → go to L6 (reconcile), then RESPONSE := current receipt of row
      row and row.digest ≠ d:
          c := ota_protocol_conflicts[key, d]; if none: INSERT (bounded) with
               receipt_json := canonical(conflict receipt, payload_sha256 = d, final)
          RESPONSE := c.receipt_json; the original row is untouched   → COMMIT
  L2  op := operation(command_id, node); none → INSERT row(orphan, final) (bounded) → L8
  L3  structural binding fails → INSERT row(rejected_protocol, final) → L8.  L3 checks:
          op.protocol_v = 1; node_generation = op.node_generation;
          admission_id present ⇔ not (failed ∧ phase = admission);
          installed.boot_id = the admission's boot_id; installed.slot = the admission's dest_slot.
      L3 does NOT compare measured identity (app_sha256, image_len, labels) with the
      binding: a well-formed contradicting identity reaches L6, where M3 projects it to
      `unknown` (§10.5).
  L4  op.node_generation ≠ active registration generation → INSERT row(superseded, final) → L8
  L5  INSERT row(staged)
  L6  reconcile the group (node, generation, command) to a fixed point, in event_seq order:
          for k = 1, 2, 3 with row k staged:
             required predecessors P(k): accepted → none (needs the admission row);
                 installed → {1}; confirmed / rolled_back → {2} (and so {1});
                 failed → {1} if admission_id present, else none
             if every p ∈ P(k) has a FINAL row:
                 k = 1 and no admission row with this admission_id and nonce
                                                → retained(admission_unknown)
                 any p ∈ P(k) not applied       → retained(predecessor_not_applied)
                 else (disp, to_state) := h3b_apply_v1(txn, op, event)
                                                → applied | retained(h3b reason)
          repeat until no row changes (at most three passes)
  L7  for each row still staged: need := the predecessors of its chain absent from the ledger
  L8  receipt_json for every row inserted or finalized in this transaction
COMMIT
publish RESPONSE, and the final receipts of every row finalized by L6
```

* The ledger insert, the H3-B transition, the transport completion (H3-B's
  `("complete", "started")` for `accepted`), the disposition and the
  receipt bytes commit together. Publication follows the commit.
* L5 inserts; L6 **updates** existing staged rows. There is never a second
  INSERT for a key.
* A crash before COMMIT loses nothing; the node replays. A crash after it
  loses only publications; L1 replays the stored bytes.

#### 10.1.4 Out-of-order arrival: 2 → 3 → 1 (CX-31)

1. `installed`/2 arrives. P(2) = {1} is absent → staged, `need [1]`.
2. `confirmed`/3 arrives. Row 2 is present but **staged**, so it does not
   count → staged, `need [1]`. No H3-B call is made.
3. `accepted`/1 arrives. It is applied (`downloading`). L6 then finalizes
   row 2 (applied, `installed`) and row 3 (applied, `verifying`) in the
   same transaction. Three final receipts are published.
4. The node, holding slots 1..3, retires only after all three final
   receipts. A delayed staged receipt for slot 3 is ignored (final
   dominates).

The executable model replays every permutation of the three events, with
duplicates, and checks the result each time (Appendix A):

* the order of application;
* that no final receipt ever precedes a final predecessor;
* the end state `verifying`;
* that final receipt bytes never change.

The same model with Revision 2's "predecessor present" rule reproduces the
defect.

#### 10.1.5 Bounds

* At most three ledger rows per operation.
* `ota_protocol_conflicts`: ≤ 16 per node, then a counter; the conflict
  receipt is still produced from the stored row when one exists.
* Orphans ≤ 16 per node, then no row and no receipt (`orphans_dropped`);
  the node keeps the events.
* `payload_json` ≤ 768 B.

#### 10.1.6 Grants do not retire events

Only receipts naming the exact digest retire node events.

### 10.2 H3-B reconciliation (v1 events)

| v1 message | H3-B behaviour preserved | Versioned extension (v1 only, approval D-5/D-17) |
|---|---|---|
| `admission_request` | not an H3-B node event | new handler (§6); evidence `admission_authorized` / `admission_refused`; no state change; no transport completion |
| `accepted` | `dispatched → downloading`; transport completes `started` | applied only with a matching admission row (L6), else `retained(admission_unknown)` |
| `installed` | `dispatched`/`downloading`/`unknown`-without-install → `installed`, `installed_boot_id` | applied only after `accepted` was **applied**. L3 binds boot and slot. A hash, length or label mismatch → `unknown` (`installed_identity_mismatch`) if permitted, else `retained`. Persists `installed_app_sha256`/`installed_image_len`. |
| `confirmed` | `installed` (or resumable `unknown`) → `verifying`; boot ≠ installed boot; `img_state = valid`; write-once | applied only after `installed` was applied; full identity equal to the binding; persists `confirmed_app_sha256`/`confirmed_image_len`; a mismatch takes the existing contradiction path → `unknown` |
| health telemetry | unchanged (`operations.py:1426-1525`) | v1 `succeeded` additionally requires the confirmed pair equal to the binding (M5) |
| `rolled_back` | `installed`/`verifying` (or `unknown` with installed evidence) → `rolled_back`; boot ≠ installed boot | applied only after `installed` was applied; hash, length and labels equal the admission's source identity, else `unknown` (`rollback_identity_mismatch`) |
| `failed` | `dispatched`/`downloading`, or `unknown` without installed → `failed` | unchanged mapping. The node creates it only from the positive proofs of §9.1; an admission-phase `failed` has no predecessor |
| `rejected` / `already_current` | `dispatched → declined` | v1 `already_current` must carry hash and length equal to the binding, else `rejected_evidence`; no ledger row (stateless) |
| `progress` | `downloading` progress, bounded | unchanged; no ledger |
| timeouts, removal, generation replacement | unchanged (contract §2.4.8) | old-generation events are `superseded` and never touch the new registration |

**Mismatch precedence.** L3 (structure and binding of the boot, slot,
generation and admission) comes first and yields `rejected_protocol`.
Measured-identity contradictions are never L3 errors: they reach H3-B and
M3, and become `unknown`.

### 10.3 Image identity (P2-12)

| Object | Meaning |
|---|---|
| `FW_VERSION` / `FW_BUILD_HASH` | Build labels: claims. The build hash is a short git revision or `-dirty`/`nogit`/`unknown`. |
| `NGFWID1` / `NGFWID2` record | An embedded self-description, checked by the build tooling. A claim about the bytes it sits in; neither a signature nor proof of the behaviour it declares. |
| ELF `app_elf_sha256` | ELF identity; not `.bin` identity. |
| Appended image digest | SHA-256 of the image bytes before it (excluding itself). |
| Artifact SHA-256 (H3-A) | SHA-256 of every served byte, including the appended digest. |
| Running identity | SHA-256 of partition bytes `[0, L)`, with `L` the independently parsed canonical length. |

**Canonical length `L` and image policy.** Only the unsigned ESP32 profile
that F1-A1's `fwimage.py` accepts is admissible: header, chip, segment
count and addresses, checksum alignment and the appended digest. `L` is
the header and segments, plus padding to the 16-byte checksum boundary,
plus the 32-byte digest. The artifact size must equal `L`: trailing bytes,
overflowing lengths, unsupported profiles and ambiguous identity markers
are refused.

The node uses a C++ port of those exact rules. B1/B2 host tests compare it
with `fwimage.py` on shared valid and adversarial images. Comparison with
the pinned IDF `esp_image_verify()` on hardware is F1-C/F1-E (**VERIFY**).

**Checks before selection (node, AUTHORIZED → VERIFIED).** All must pass,
in this order:

| # | Check | Failure `reason` |
|---|---|---|
| D1 | Streamed SHA-256 of the received bytes = `artifact_sha256`; exactly `size` bytes received | `checksum_mismatch` / `short_body` |
| D2 | `esp_ota_end()` returns OK. This flushes the adapter's buffered writes; nothing below reads before it. | `image_invalid` |
| D3 | Readback SHA-256 over the destination `[0, size)` = `artifact_sha256` | `readback_mismatch` |
| D4 | The port of the F1-A1 policy accepts the written image, and `L = size` | `noncanonical_image` |
| D5 | Exactly one `NGFWID2|` record in the image. Its version and build hash equal the **bound** `target_version` / `target_build_hash`, and its target equals `firmware_target`. | `target_label_mismatch` |
| D6 | `NGFWID2` sets include `session_v` 1, `ota` 1, `jr` 1, `jw` 1, `dv` 1 (deferred validation: the image does not auto-confirm) | `incompatible_target_protocol` |
| D7 | Destination slot = the recorded `dest_slot` ≠ running slot | `image_invalid` |

**After reboot.** Before confirming, the candidate recomputes `H(R)` and
requires it to equal `artifact_sha256` and `artifact_size`. It also
requires its compile-time labels to equal the target labels (T09).

The running identity is computed once per boot: a ~1 MB flash read whose
time is a bench **VERIFY**. It must be bounded below the task-watchdog
budget, or computed in chunks with yields.

**`NGFWID2` (D-8).** It is added **beside** `NGFWID1` in F1-B images
(additive identity; Firmware Execution B-2, §10.7). An F1-B image carries
**exactly one** valid `NGFWID1` record and **exactly one** valid `NGFWID2`
record, both inside the hashed image:

```
NGFWID2|<version>|<build_hash>|target=<t>|session=<set>|ota=<set>|jr=<set>|jw=<set>|dv=<0|1>|\0
```

* A set is ascending, comma-separated decimal values.
* The patterns of §4.2 apply.
* The marker must be unique in the image.
* `fwimage.py` validates it at build and export, and refuses a build whose
  declared sets disagree with the compiled protocol constants.
* The `<version>` and `<build_hash>` of the two records are identical. A
  build or export whose records disagree, or that has zero or more than one
  of either record, is refused.
* `NGFWID1` remains the identity/provenance interface for the existing F1-A1
  export and compatibility consumers (build metadata, export, provenance).
  D5, D6 and every v1 decision read only `NGFWID2`; `NGFWID1` is never
  evidence for v1 admission or execution.
* V1 OTA execution requires exactly one unique, valid `NGFWID2` correctly
  bound to the admitted operation (D5, D6), plus every other D1–D7 check.
* An image with only `NGFWID1` (every pre-F1 build, including the seed)
  remains valid as a legacy/provenance input, and is **never** a valid v1
  OTA installation target.
* Removing `NGFWID1` from F1-B images requires a separate, future
  architecture-owner approval.

### 10.4 Schema compatibility across rollback

* **R-J1** The admitting (source) image chooses the transaction's journal
  schema and event encoding. Every image that writes the record before
  retirement uses that schema.
* **R-J2** A target is admissible only if its `jr` **and** `jw` sets
  include that schema (D6).
* **R-J3** A reader that finds an unknown schema never rewrites or deletes
  it (S2). A trial image in that position does not confirm.
* **R-J4** Any layout or encoding change is a new schema number. There are
  no minor versions.
* **R-J5** While a transaction exists, no image migrates `ng_cfg`,
  `ng_cal`, `ng_prov` or `ng_ota` to a format the other image cannot read
  (§7.7 deferral).
* **R-J6** The NVS **engine** format is separate from the journal schema.
  The framework stays pinned, because `initArduino` would erase NVS on
  `NEW_VERSION_FOUND` before an old image's reader runs (N-3). A framework
  change that alters the NVS format is a new compatibility class, out of
  scope for F1-B.

### 10.5 Minimum H3-B changes (approval required; not applied here)

1. **M1** v1 `_REQUIRED`:
   * `installed`: `boot_id`, `slot`, `fw_version`, `fw_build_hash`,
     `app_sha256`, `image_len`;
   * `confirmed`: + `app_sha256`, `image_len`;
   * `rolled_back`: + `fw_version`, `fw_build_hash`, `app_sha256`,
     `image_len`;
   * `already_current`: + `app_sha256`, `image_len`.

   A missing or invalid field is a ledger `rejected_protocol` (L3). It
   never reaches a sanitizer default, an alias or a duplicate branch.
2. **M2** `_identity_matches_v1(op, clean)`: labels and hash and length
   equal the binding. It is called by `installed` (new: today `installed`
   checks nothing, E-b), by `confirmed` (instead of labels only), by v1
   `already_current`, and, against the admission source identity, by
   `rolled_back`.
3. **M3** v1 `installed` mismatch → `unknown`
   (`installed_identity_mismatch`). v1 `rolled_back` mismatch → `unknown`
   (`rollback_identity_mismatch`). The transition guard must permit
   `installed`/`verifying → unknown` for these reasons (**VERIFY**
   against `ota_operation_transition_guard` when B3 writes the
   migration).
4. **M4** `installed_app_sha256`/`installed_image_len` and
   `confirmed_app_sha256`/`confirmed_image_len` are written in the same
   UPDATE as their transition, all-or-none per pair, write-once, equal to
   the binding (trigger). They are required for `verifying`/`succeeded`
   on v1 rows.
5. **M5** v1 `succeeded` requires M4's confirmed pair (trigger plus code).
   The health rules are unchanged.
6. **M6** Creation-time `already_current` (E-c) is removed. Creation never
   suppresses an operation on label equality. A node that already runs the
   artifact answers `already_current` with hash and length (→ `declined`).
   This is a behaviour change to H3-B creation.
7. **M7** Legacy rows: `protocol_v IS NULL`. M7 is **not** part of
   migration 019. It is its own later, versioned migration (§10.6.1),
   applied only once the v1 creation path (§6.6) exists **and** M7 has its
   separate approval. Until then legacy creation and transitions stay
   exactly as today.
   * Once the M7 migration is applied, no legacy operation can be created.
   * A legacy row can no longer enter `verifying`/`succeeded` (trigger).
     Its other transitions (to `unknown`, `failed`, `abandoned`,
     `cancelled`, …) stay as today.
   * Existing rows, including any terminal history, are not modified.
   * **No backfill**: expected artifact hashes are never copied into
     reported-evidence columns.
   * Production never dispatched a legacy operation (both gates closed,
     D-b), so legacy rows exist only in development and test databases.
     The migration test proves that their history is unchanged.

### 10.6 Migration 019: tables, fields, transactions and constraints

Migration 019 is `hub/nodegarden/init/migrations/019_ota_session_authority.sql`.
It installs every table, field and constraint below, and **not** M7: the
legacy transition triggers are a separate later migration (§10.6.1). Every
new table references `nodes(node_id)`, and **no** row is written for a node
without a `nodes` row (§5.2).

> **Status (2026-11-12).** Implemented, with session, authority and hello
> conflict writers (`OTA_SESSION_CONTROL_PLANE.md` §6–§7). Legacy creation
> and every legacy transition are unchanged by 019.
>
> **Status (2026-11-14, durable admission).** The remaining writers exist
> (`OTA_DURABLE_ADMISSION.md`): `ota_baselines` (grant step 3, operator
> baseline), `ota_admissions` (§6.3), `ota_event_receipts` (§10.1.3, every
> durable event, with the L3 bindings and M1–M3), the v1 operation columns
> (§6.6), the reported-evidence pairs written with their transition (M4's
> code side; 019 already enforces the pairs) and the admission/ledger
> conflict kinds. The re-anchor's audit record (§5.6.3 step 6), which no
> 019 table holds, is migration `020_ota_reanchor_audit.sql` (one
> append-only table, its indexes and guards; nothing else changed). This
> note is a status record, not a normative change.

| Table.field | Written by (transaction) | Constraints |
|---|---|---|
| `ota_node_authority.node_id` | migration 019 (one row per existing node); discovery (same transaction as the `nodes` insert) | PK, FK `nodes` |
| `.op_seq_last` | creation (§6.6); re-anchor (§5.6.3) | 0 … 2³¹−1; never decreases (trigger) |
| `.grant_rev`, `.grant_body_json` | promotion/refresh (§5.2); every lifecycle, fence or quarantine transaction | rev 0 … 2³¹−1, never decreases; a body change ⇔ rev + 1 (trigger) |
| `.live_session_id` | promotion | FK `node_sessions` |
| `.fence`, `.fence_evidence_json` | hello transaction (`regressed`/`conflict`); restore procedure (`quarantined`); re-anchor (clear) | `IN ('regressed','conflict','quarantined')` or NULL |
| `.conflicts_dropped`, `.orphans_dropped` | ledger transaction | ≥ 0, never decrease |
| `node_sessions.(session_id, node_id, boot_id, conn_seq, session_nonce, session_v, ota_v, executor, first_seen_at)` | hello transaction (candidate insert) | `UNIQUE(node_id, boot_id, conn_seq)`; `UNIQUE(node_id, session_nonce)`; domains of §4.2; immutable |
| `node_sessions.(state, challenge, challenge_issued_at, promoted_at, superseded_at)` | hello transaction | `state IN ('candidate','live','superseded','expired')`; candidate → live / expired; live → superseded; nothing returns; at most one live row per node (partial unique index); `challenge` is `hex128`; a promotion replaces the `challenge`/`challenge_issued_at` of every other candidate of the node in the same transaction (C-1) |
| `node_sessions.(hello_seq_last, snapshot_json, last_seen_at)` | refresh | `hello_seq_last` strictly increases; snapshot ≤ 1536 B |
| `ota_baselines.(baseline_id, node_id, session_id, grant_rev, evidence_sha256, kind, node_generation, generation_ordinal, op_seq_floor, expect_*, operator, node_evidence_json, decided_at, response_json)` | promotion/refresh (`automatic`); operator API (`operator`) | PK `baseline_id`; `UNIQUE(session_id, grant_rev, evidence_sha256)`; floor = `op_seq_last` at insert; immutable; no delete |
| `ota_admissions.*` (§6.1 context, `admission_id`, `decided_at`, `response_json`) | admission S4 | PK `admission_id`; `UNIQUE(operation_id)`; `UNIQUE(node_id, admission_nonce)`; immutable; no delete |
| `ota_operations.protocol_v` | creation | NULL (legacy) or 1; immutable |
| `ota_operations.op_seq`, `.fingerprint` | creation | required iff `protocol_v = 1`; `UNIQUE(node_id, op_seq)` (partial index); immutable |
| `ota_operations.installed_app_sha256`, `.installed_image_len` | ledger L6 (with `installed`) | pair all-or-none; write-once; NULL-safe equality with the binding; NULL on legacy rows |
| `ota_operations.confirmed_app_sha256`, `.confirmed_image_len` | ledger L6 (with `verifying`) | as above; required for `verifying`/`succeeded` when `protocol_v = 1` |
| `ota_event_receipts.*` | ledger (§10.1.3) | key §10.1.1; content immutable; staged → final once; final immutable; no delete |
| `ota_protocol_conflicts.(kind, key_json, original_sha256, conflicting_sha256, payload_json, receipt_json, received_at)` | admission S2, ledger L1, hello | append-only; `UNIQUE(key_json, conflicting_sha256)` for ledger conflicts; bounded in code |

**Migration 019 tests (B3):**

* row hashes of every existing table are unchanged;
* every new trigger has a positive and a negative test;
* foreign keys hold and the 018 triggers still fire;
* legacy creation and every legacy transition behave as under 018;
* a v1 row cannot succeed without its pair;
* conflicting admission, ledger, baseline and session inserts fail;
* a staged receipt can be finalized once; a final one cannot change.

#### 10.6.1 The M7 migration (later, separately approved)

M7 (§10.5) is a **separate, versioned migration after 019**. It is applied
only when both hold: the v1 creation path (§6.6) is implemented, so legacy
creation has its replacement, and M7 has its own approval (§10.7). Until
then nothing changes for legacy rows.

> **Status (2026-11-14, corrected after the acceptance review).** M7 is
> **not ready**. The v1 creation service exists
> (`operations.create_operation(protocol_v=1)`), but it is not a working
> replacement path: the product API (`ota/api.py`) still creates legacy
> operations, every v1 operation is refused by the closed production gate,
> and no executor exists to carry one past admission
> (`OTA_DURABLE_ADMISSION.md` §R.5–§R.6). M7 therefore stays disabled until
> a working v1 path is in place **and** M7 has its own approval. Version
> 020 is taken (the re-anchor audit); M7 takes the next free version then.

* **File:** `hub/nodegarden/init/migrations/NNN_ota_legacy_transition_gate.sql`.
  NNN is the next free version when M7 is approved: versions are
  contiguous from 001 (`test_migrations_have_unique_contiguous_versions`),
  so it is 020 only if no other migration lands first. The number is
  assigned then, not now.
* **Never by editing 019.** `run_migrations` records applied versions in
  `schema_version` and never runs an applied file again (there is no
  checksum), so triggers appended to 019 would never reach a Hub that
  already runs it, and fresh and upgraded Hubs would diverge.
* **Contents:** the two M7 triggers only, on `ota_operations`. No table
  rebuild, no backfill and no change to any 019 table or constraint.
  1. No legacy creation: a `BEFORE INSERT` that refuses
     `protocol_v IS NULL`.
  2. **Transition-only** legacy guard: it fires only on an `UPDATE` that
     moves a `protocol_v IS NULL` row **into** `verifying` or `succeeded`.
     It never re-validates existing rows, so historical legacy terminal
     or verifying rows stay valid and unchanged. The 018 terminal-final
     and write-once guards are kept.
* **Its tests:** a legacy unresolved row cannot reach `succeeded` or
  `verifying`; its other transitions still work; no legacy row can be
  inserted; v1 creation still works; row hashes of every existing table
  are unchanged; a populated 019 database upgrades without a rebuild.

### 10.7 Compatibility matrix and changes to existing contracts

| Firmware \ Hub | Hub today (H3-B) | Hub with F1-B |
|---|---|---|
| Current firmware | unchanged | no hello → no session; OTA ineligible |
| F1-B firmware, `executor: absent` | no grant; configuration, calibration and camera as today; OTA impossible; journal `absent`, harmless | challenge, session, baseline, grants; protocol compatible; **not ready** |
| F1-B firmware, `executor: test_fake` | — | dev/test only: ready only under an injected test gate |
| F1-B firmware, `executor: ready` | — | only after F1-C/D, F1-A2/F1-E and a separate enablement decision |

| Element | Change | Kind |
|---|---|---|
| `ota` payload (contract §2.4.5) | v1 adds `ota_v`, `op_seq`, `fingerprint`; the H3-B shape is unchanged | versioned addition |
| Node event fields | v1 adds `event_seq`, `op_seq`, `admission_id`, `admission_nonce`, `slot`, `image_len`, `phase`, `dest_img_state`; `bytes` optional | versioned addition |
| Success identity (contract §2.4.7) | M1–M5 | **semantic tightening: approval** |
| Creation `already_current` | M6 | **behaviour change: approval** |
| Legacy operations | M7 (transition-only), its own migration after 019 once the v1 creation path exists (§10.6.1) | **behaviour change: approval** |
| `node_reports_ota_capability()` / `OtaGate` | creation readiness (§4.4 (2)); a new operation-relative `dispatch_eligible` callable at delivery (§4.4 (4)) | definition of O-14; **gate signature change: approved 2026-11-15 (Approval A below)** |
| New Hub state | migration 019 (§10.6) | **schema: approval** |
| Discovery/recovery | open-transaction helpers; authority row insert; grant revision bump | refactor plus new publish |
| Delivery serialisation | the canonical codec for v1 commands | B3 |
| Hub provisioning image | v1 string caps | additive |
| F1-A1 identity record | `NGFWID2` added beside `NGFWID1` (D-8, additive) | **F1-A1 contract change: approved 2026-11-16 (Firmware Execution B-2 below)** |
| Deadlines (contract §2.4.8) | unchanged | — |

> **Approval A — executor gate (approved by the architecture owner,
> 2026-11-15).** This is normative for the Hub gate.
>
> * **Signature.** `OtaGate(global_enabled, node_capable,
>   accepts_executor=_no_executor)`. The third parameter is optional and
>   **positional-or-keyword**, not keyword-only. Its type is
>   `Callable[[str], bool]`.
> * **Approved scope.**
>   * Executor eligibility is default-deny: `_no_executor` refuses every
>     value.
>   * The existing two-argument construction
>     `OtaGate(global_enabled, node_capable)` stays compatible.
>   * The legacy predicates and legacy behaviour are preserved.
>   * The production gate refuses every executor value, including `ready`.
>   * `test_fake` is accepted only by explicitly injected test gates.
> * **Not approved by this decision.** Production v1 creation, delivery,
>   admission or firmware installation. Future acceptance of an executor
>   (the `ready` row above) and product API activation each remain
>   separately gated.

> **Firmware Execution B-2 — Additive Identity (approved by the
> architecture owner, 2026-11-16).** Firmware Execution B-2 — Additive
> NGFWID1/NGFWID2 identity: **APPROVED**. This is normative for the F1-A1
> identity record. It is **not** the BootValidation fact B-2 of §1.1
> (`esp_ota_get_state_partition()` errors map to `unknown`),
> which it leaves unchanged.
>
> 1. F1-B firmware images retain exactly one valid `NGFWID1` provenance
>    record and additionally contain exactly one valid `NGFWID2` record.
> 2. The version and build labels in both records must match.
> 3. `NGFWID1` remains the identity/provenance interface for existing
>    F1-A1 export and compatibility consumers.
> 4. V1 OTA execution requires exactly one unique, valid and correctly bound
>    `NGFWID2` record, plus every existing D1–D7 validation.
> 5. Legacy `NGFWID1`-only firmware images remain valid as
>    legacy/provenance inputs but are never valid v1 OTA installation
>    targets.
> 6. Removal of `NGFWID1` requires a separate future architecture-owner
>    approval.
> 7. This decision does not authorize executor enablement, product API
>    activation, M7, physical flashing, bench qualification or production
>    OTA installation.
>
> The architecture owner granted this approval; the independent reviewer
> did not. It records the additive implementation examined by the Firmware
> Execution re-acceptance of 2026-11-16
> (`~/nodegarden-ota-fe-reacceptance-20261116-independent/ACCEPTANCE.md`,
> sha256 `7b7065c3…86fc451d7`). It adds no message, field, token, state,
> task, queue or lock, and changes no other identity or BootValidation
> contract.

---

## 11. Operations that must fail closed

**Node.** None of these deletes or overwrites evidence:

1. A v1 message that is over its cap, non-canonical, has an unknown or
   unnegotiated version, an unknown field, a missing required field, a
   wrong type, an out-of-domain value, an all-zero id or an unknown token.
2. An `ota` outside GRANTED, with a generation ≠ the association, a fence
   or quarantine, or `authority ≠ ok`.
3. A new operation in any state but `idle`.
4. A failed admission precondition (§4.5.4 step 9), or a
   DEFINITE_NOT_WRITTEN or UNCERTAIN write before an irreversible step.
5. An authorization that is late, from another connection or boot, or
   mismatched; any response after the first valid one.
6. Any check D1–D7 failing, `otadata` changing before the switch, or the
   last guard failing: no `set_boot`.
7. A trial whose running identity ≠ the artifact: no confirmation.
8. A mark-valid call without `ESP_OK` and a positively observed `valid`
   state at the predicted entry: no CONFIRMED.
9. A pending image with no usable journal: no confirmation; rollback if
   possible (§5.5.6).
10. Physical evidence without a positive witness: UNRESOLVED, no outcome
    event (§9).
11. A degraded journal: no new event (R-D1).
12. A future schema: never written.
13. An event re-serialisation that does not reproduce its stored digest:
    nothing published.
14. An RNG that is not RF-backed, or a running identity that cannot be
    computed: no new admission and no current-boot event creation.
15. A `baseline` that does not match the applied grant, the association
    floor, the journal state, the running identity or positive `valid`
    evidence.
16. A staged receipt: never retires a slot.

**Hub.** None of these creates, extends or revokes a decision:

1. Admission when any of A1–A10 fails; an existing decision is replayed
   only to an exact context.
2. v1 creation without readiness, while fenced or quarantined, with
   labels that are not v1-encodable, or with `op_seq` exhausted.
3. Dispatch without operation-relative eligibility.
4. Ledger events that are invalid (`rejected_protocol`) or that conflict
   with a stored digest (`conflict`).
5. Application of an event whose predecessors are not final and applied.
6. Success without the full confirmed pair (M5).
7. A session change without a fresh challenge echo, or from a challenge
   invalidated by another promotion (C-1).
8. Any row for a node that has no `nodes` row.
9. A baseline for a context other than the current grant and evidence.
10. Grant or lifecycle transactions that cannot bump `grant_rev`
    atomically: the whole transaction aborts.

---

## 12. Adversarial traces

### 12.1 The independent review's 46 traces under Revision 3

The numbering follows the Revision 2 review's ledger (R10). The **Check**
column says how each row was established:

* **model**: by the executable model (Appendix A);
* **vector**: by the validator;
* **logic**: by the stated rule only. These rows are B1–B4 test
  obligations.

| # | Trace | Revision 3 result | Rule | Check |
|---:|---|---|---|---|
| CX-01 | intent → publish → `sent` → request | authorized (A3 accepts `sent`) | §6.2, §6.7 | logic |
| CX-02 | decision committed → publish lost → TTL expires → exact retry | stored bytes replayed; node window unchanged | §6.1, §6.3 | logic |
| CX-03 | decision committed → node reboots before the response | R-A1: `failed` / `admission_interrupted`, `bytes` 0 (now encodable) | §9.3, §4.5.7 | model, vector |
| CX-04 | duplicates straddle a gate change after a refusal | both responses may be published; the first valid one wins locally; no second decision | §6.1, §4.5.6 | logic |
| CX-05 | create queued → dispatch | operation-relative dispatch: eligible; full trace | §4.4 (4), §6.7 | logic |
| CX-06 | G1 op → G2 → restore, journal intact | ordinal and mark fences on both sides | §5.6.2 | logic |
| CX-07 | equal ordinal, different generation | conflict fence | §5.3 | logic |
| CX-08 | `ng_ota` lost, config kept, Hub intact | `absent` → two-copy baseline, floor = `op_seq_last` | §5.5 | model (init) |
| CX-09 | restore with dispatched A; `ng_ota` lost; matching config generation | undetected, but A ≤ floor → `stale_operation`; never admitted twice | §5.6.4 | logic |
| CX-10 | restore before a later allocation; journal lost | lost history; possible sequence reuse for a different command; stated limit | §5.6.4, §2.2 | logic |
| CX-11 | first baseline writes one key, same-session refresh | `initializing` → I2 completes locally; no second decision needed | §5.5.4, S3 | model (init) |
| CX-12 | G1 baseline delayed → G2 grant applied → G1 baseline arrives | refused (`grant_rev` and ordinal binding) | §5.5.3 | model (binding) |
| CX-13 | baseline while the image-state API errors | not eligible on Hub or node (`valid` required) | §5.5.2–3 | logic |
| CX-14 | AUTHORIZED + `accepted` durable → publish lost → reboot | slot 1 replayed byte-identically | §7.2, §7.5 | model |
| CX-15 | download crashes before any byte | R-A2: `failed` / `interrupted`, `bytes` omitted (unknown) | §9.3, §4.5.7 | model, vector |
| CX-16 | VERIFIED → selection → SELECTED lost → trial reset → source | SEL(`aborted`) → `rolled_back` / `not_confirmed`, after `installed` | R-P4 | model |
| CX-17 | CX-16 after a previous rollback (`{1 VALID, 2 ABORTED}`); `otadata` byte-identical to the snapshot | **AMBIG → UNRESOLVED** (`switch_ambiguous`); never `failed` | §9.2, R-V1 | model (named) |
| CX-18 | `set_boot` error after a torn write | T07 classifier: AMBIG → UNRESOLVED | T07 | model |
| CX-19 | candidate unbootable after selection | `fallback_boot` (same boot) or `not_confirmed` (later); neither claims execution | R-P6/R-P4 | model |
| CX-20 | mark-valid fails, NVS write would succeed | no CONFIRMED write; recovery observes PV→ABORTED or not intact → `rolled_back` | T09, R-P4/R-P7 | model |
| CX-21 | mark-valid succeeds, CONFIRMED write lost | R-P3: `confirmed` by the observing boot | R-P3 | model |
| CX-22 | newest copy corrupt, survivor holds a terminal event | R-D1: UNRESOLVED keeps slot 3 (E3* legal under `entry_phase`) | V11, R-D1 | model |
| CX-23 | newest copy corrupt, survivor ADMIT_REQUESTED | UNRESOLVED with E0 and `admission_id = 0` (valid: V10 uses slot 1) | V10, R-D1 | model |
| CX-24 | equal `record_seq`, unequal content | `conflict`; operator | S7 | model (selection) |
| CX-25 | future-schema copy plus a valid copy | `unreadable`; never written | S2 | logic |
| CX-26 | commit/readback uncertain | restart; reselection | §7.3 | model (torn cuts) |
| CX-27 | confirmed terminal followed by foreign `otadata` | R-Q first: quiescent; slot 3 kept; any mismatch after retirement → `external_change` | R-Q, §7.6 | logic |
| CX-28 | generation changes during a live trial | association only; `superseded` events drain | §5.4 | logic |
| CX-29 | `installed` committed, receipt lost, identical replay | L1 returns the final receipt; no H3-B call | §10.1.3 | model (ledger) |
| CX-30 | same event id, different payload | original kept; conflict receipt echoes the incoming digest; node `protocol_error` at retirement | §10.1.2 | logic |
| CX-31 | arrival 2 → 3 → 1 | staged, staged, then a fixed point applies 1, 2, 3; `verifying` | §10.1.4 | model (ledger) |
| CX-32 | delayed staged receipt after a final one | ignored (final dominates) | §4.5.9 | logic |
| CX-33 | retirement then loss of the newer copy | R-D1 keeps every slot; stored final receipts; automatic baseline | §9.5 | model (loss) |
| CX-34 | 504 live entries + one free page | `126 − 126 = 0 < 104` → refused | §7.7 | logic |
| CX-35 | many erased entries, little tail room | the filter passes; the write may fail; the write is checked → fail closed per §7.7; no reservation claimed | §7.7 | logic |
| CX-36 | old Hub + F1-B firmware | no grant; legacy configuration; OTA impossible | §5.8 | logic |
| CX-37 | unknown grant → discovery → lost re-grant | stateless `unknown` before discovery; afterwards retry → challenge → grant | §5.2 | logic |
| CX-38 | unseen stale-boot hello after the current boot | candidate only; its challenge is never echoed; the live session is unaffected | §5.2 | logic |
| CX-39 | strict opt-in during a transaction, then journal lost | not applicable: strict deferred | §5.8 | — |
| CX-40 | all messages at every split | rules unchanged; B1 vectors | §4.6 | logic (B1) |
| CX-41 | gap, overlap, changed topic/total, disconnect | subtraction-first bounds; skip exit; reset | §4.6 | logic (B1) |
| CX-42 | non-canonical, duplicate keys, escapes, null, floats | canonical check, then schema | §4.2 | vector |
| CX-43 | wrong embedded label, hash or length | D1–D7 refuse before selection | §10.3 | logic |
| CX-44 | rollback source hash differs | `mismatch` → UNRESOLVED (node) / `unknown` (Hub) | R-P1, §10.2 | logic |
| CX-45 | legacy terminal success exists at migration | transition-only trigger; history unchanged | §10.6 | logic (B3) |
| CX-46 | CONFIRMED receipted, node retires, Hub still verifying | creation is blocked by the H3-B unresolved guard until health or lifecycle resolution | §6.6 | logic |

### 12.2 Mandatory end-to-end traces

Each trace is executed by the model (scenario names in Appendix A).

**E2E-1 Ordinary successful update** (`first_ota/success`, also from
`after_success` and `after_rollback`):

1. T01 ADMIT_REQUESTED: snapshot `{1 VALID, blank}`, prediction sector 1,
   seq 2.
2. T02 AUTHORIZED with `accepted` → download, D1–D7.
3. T04 VERIFIED: re-read equals the snapshot; last guard; `set_boot`.
4. Re-read shows `{2 NEW}` → T06 SELECTED with `installed`; restart.
5. The bootloader turns NEW into PENDING_VERIFY and boots the destination.
6. R-P2 → T08 TRIAL; health.
7. T09: mark valid, `ESP_OK`, API `valid`, raw `{2 VALID}` → CONFIRMED.
8. Receipts → T11 retirement (`last_running` = target).
9. Hub: `accepted` → `downloading`, `installed` → `installed`, `confirmed`
   → `verifying`, then health → `succeeded`.

**E2E-2 Genuine pre-switch failure** (`*/download_fail`): T02 → the
download fails → T05 `failed` (phase `download`, `http_error`, exact
`bytes`) → retirement. A power cut during the download instead gives R-A2
`failed` / `interrupted` with `bytes` omitted.

* **Witness case** (`after_success/verify_err`): the predicted sector
  holds an older `{1 VALID}`. `set_boot` refuses before writing, so T07
  sees NOSEL → `failed` / `switch_rejected`.
* **No-witness case** (`first_ota/verify_err`, `after_rollback/verify_err`):
  the same refusal is AMBIG → UNRESOLVED, by design.

**E2E-3 Selected, then rolled back** (`*/health_fail`): T08 TRIAL → health
fails → T10 marks invalid and reboots → the source boots → R-P5
`rolled_back` / `trial_rejected`, with source identity → retirement. With
a reset during the trial instead: R-P4 `trial_reset`.

**E2E-4 Unresolved multi-cut** (`after_rollback/success`, cuts at the
SELECTED write and again at the trial boot):

1. VERIFIED durable; selection rewrites sector 1 `{2 NEW}`; SELECTED cut.
2. The candidate boots (PENDING_VERIFY); a cut before TRIAL.
3. The bootloader writes ABORTED, and the sectors equal the snapshot.
4. R-V1: AMBIG → UNRESOLVED (`switch_ambiguous`) with E1 kept.
5. Receipts for slot 1; the Hub reaches `unknown` by deadline.
6. Automatic baseline once `pending` is empty.

A further cut during the UNRESOLVED write leaves either the VERIFIED
record (same row again) or a torn key, which is `degraded` → R-D1.

### 12.3 Revision 2 traces AT-01..AT-32

Their intentions remain test obligations, with these corrections:

* **AT-09** is replaced by CX-16 and CX-17.
* **AT-21** expected `no_entry` + blank. The normal first USB boot is
  `valid` (B-4).
* **AT-25.** The trial never restarts in a later boot: the bootloader
  aborts it (R-P4).
* **AT-26** is now FOREIGN (sector 0 rewritten) or an identity mismatch.
* **AT-28** follows §10.1.4.
* **AT-29.** Record exhaustion is prevented by the admission reserve and
  repaired by a baseline (§4.2.4).
* **AT-31** is unchanged.

---


## 13. Alternatives considered

### 13.1 Freshness and start authority (unchanged recommendation, refined)

| Criterion | A: extend today (generation from config, node `op_seq`) | B: session grant + nonce stamped into `ota` | **C: B + per-operation admission (recommended)** |
|---|---|---|---|
| A stale queued command starts an install | possible after NVS loss | no (other session) | no |
| A late delivery within one session starts after removal or TTL | possible | possible | no (decision at the Hub) |
| Execution-once after node journal loss | none | node only | node mark **or** Hub decision row |
| Extra messages per OTA | 0 | 0 | 2 |
| Complexity | low | medium | medium |

### 13.2 Journal representation

| Option | Verdict |
|---|---|
| Store raw canonical JSON for each event (≈ 1.6 KB record) | Rejected: ~52 entries per copy, ~160 peak; tight against the estimated competing users |
| Separate write-once key per event | Rejected for Alpha: more keys, more crash orderings (event key vs txn pointer) |
| **One record: frozen facts + per-event digest (752 B, recommended)** | One write per transition; immutable content provable by digest; 26 entries per copy |
| Revision 1 (464 B, rebuild from current firmware) | Rejected: cannot reproduce events (P1-04) |

### 13.3 Restore defence

| Option | Verdict |
|---|---|
| Adopt any granted generation (Revision 1) | Rejected (P1-02) |
| Authoritative ordinal + never-decreasing mark + fences + explicit re-anchor (**recommended**) | Small; honest about the "both lost" limit |
| Hub-side monotonic epoch stored outside the database (file/TPM) | Deferred: helps when the Hub DB is restored but the epoch file is not; adds operational complexity |
| Authenticated grants (per-node HMAC) | Deferred with D-12; solves impersonation, not restore |

### 13.4 Event delivery

| Option | Verdict |
|---|---|
| Trust PUBACK | Rejected (T-6) |
| Grant summaries retire events (Revision 1) | Rejected (P1-06) |
| **Ledger receipts naming the exact digest, stop-and-wait (recommended)** | One Hub publish per event; idempotent |

### 13.5 Configuration freshness

| Option | Verdict |
|---|---|
| Require grants for all commands (Revision 1) | Rejected: breaks old-Hub provisioning |
| Sticky opt-in `strict` (Revision 2) | **Deferred**: needs durable acknowledgement, two storage locations, repair and downgrade rules (F-11) |
| **Legacy only, no OTA authority from configuration (recommended for the Alpha)** | Smallest; the weaker configuration freshness is stated (§5.8) |

### 13.6 Switch evidence

| Option | Verdict |
|---|---|
| Higher sequence / unchanged sectors prove no switch (Revision 2) | **Rejected**: disproved by sequence reuse and erase cuts (CX-17, §9.2) |
| **Snapshot + IDF prediction + partitioning classifier with positive witnesses; AMBIG → UNRESOLVED (recommended)** | No new writer; honest; some genuine pre-switch crashes become `unknown` |
| Durable witness written by the node into `otadata`, or "preparing" the destination sector before switch intent | Not approved: a new `otadata` writer with its own crash semantics; would need its own review and hardware qualification |
| Write SELECTED **before** `set_boot` (intent = selected) | Rejected: it claims `installed` for a selection that may never happen |

---

## 14. Verification strategy, implementation phases and deployment

### 14.1 Host ports (firmware core, `NG_HOST_BUILD`)

| Port | Operations | Fake |
|---|---|---|
| `KvStore` | `get_blob`, `set_blob` + commit, `erase_key`, `stats` with typed errors | NVS page model: entries, chunked blobs, erased entries counted by `stats` (N-4), GC reserve page and relocation. Faults: fail the Nth write before or after effect, torn write (old / new / BAD), commit error with the value written, readback error, full partition, format. |
| `OtaPartitions` | `running`, `boot`, `state(p)` (including `NOT_FOUND`), `begin`, `write`, `end`, `set_boot`, `mark_valid`, `mark_invalid_and_reboot`, `check_rollback_possible`, `read` | slots plus the two-sector model below |
| `OtadataReader` | raw read of both sectors | same model, plus a read error |
| `Bootloader` (sim) | `reset()` → next running slot | B-4/B-5: PV→ABORTED on every boot; NEW→PV on selection; `set_actual_ota_seq` on initial contents; fallback order; **every rewrite = erase step + program step, each a cut point**. A model, not the bootloader. |
| `Clock`, `Rng`, `Sha256`, `Restart` | — | manual time; deterministic values including all-zero draws; NIST vectors; power-cycle boundary |
| `MqttPort` | publish, subscribe, fragment callback, connection | fake broker: duplicates, reordering, drop after PUBACK, RAM-outbox replay, every split |
| `HttpSource` | open, read, status | short/long body, stalls, wrong bytes, redirects (refused) |

### 14.2 Fault injection and invariants

The sweep:

* every port call, and every erase or program step, is a numbered step;
* a single cut at every step;
* a second cut at every step of the recovery run;
* loss of the newer journal copy at every step, followed by a cut;
* initial `otadata` histories:
  * first USB install;
  * after a rollback (sequence reuse);
  * after a success;
  * after a rejected trial;
  * a same-boot fallback, which must be refused at T01.

Invariants:

1. **I1** At most one slot erase per (`node_id`, `op_seq`) across boots,
   within the surviving authority (§5.6.4).
2. **I2** No erase without a durable AUTHORIZED; no `set_boot` without a
   durable VERIFIED and an equal snapshot; no mark valid without a durable
   TRIAL and `H(R) = Ha`.
3. **I3** No `failed` after a completed selection write. No `installed`
   without one. No `rolled_back` unless selected and the source runs with
   `Hs`. No `confirmed` unless the destination runs with `Ha` and the
   active entry is `valid`.
4. **I4** One digest per event id across all boots.
5. **I5** The mark and the association ordinal never decrease.
6. **I6** No retirement with a non-final or staged slot.
7. **I7** No `idle` without both copies of a baseline. No new event from a
   degraded journal.
8. **I8** No NVS write on any duplicate or replay.
9. **I9** Ledger key ↔ digest is a function. No ledger row is deleted. A
   final receipt never changes. No final receipt precedes a final
   predecessor.
10. **I10** `succeeded` ⇒ the confirmed pair equals the binding, a
    different boot, and health.
11. **I11** Every record written passes V1–V15. Every write preserves
    every occupied slot of the record it replaces, except retirement and
    baseline.
12. **I12** Recovery never creates slot 1 and never calls `esp_ota_begin`
    or `set_boot`.
13. **I13** No quiescent state with a `pending_verify` image.

The Revision 3 scratch model already checks I2 (partly), I3, I4, I6, I7,
I9, I11, I12 and I13 on its abstraction (Appendix A). B2 must re-establish
all of them on the real C++ core.

### 14.3 Golden vectors (B1)

* Every message variant of §4.5: canonical bytes, parse result,
  fingerprint and digest. Every closed token at least once, every
  optional field both present and absent, `bytes` 0 and omitted,
  `pending []`, and both `failed` variants.
* Invalid variants:
  * non-canonical forms (key order, whitespace, escapes, leading zeros,
    `1.0`, `1e3`, `-0`, `null`);
  * duplicate keys;
  * an unknown field, a missing required field, a field from another
    variant;
  * `true` for an integer and `1` for a boolean;
  * each field one byte over its maximum;
  * 2³¹, 0 for `pos31`, an all-zero id;
  * nesting depth 3;
  * an unknown version or token;
  * a topic/payload `node_id` mismatch;
  * a `failed` reason from the wrong phase.
* C++ and Python give identical verdicts.
* Record vectors: every phase × event set of §7.5, every V1–V15 violation,
  S1–S11 including S3 with old content in the other key.

### 14.4 Phase plan

Each phase ends with:

* green tests;
* an inspected diff;
* a summary;
* an independent review;
* a human DCO commit.

No phase enables production OTA, advertises `executor: ready`, flashes a
device, runs against a live broker or deploys.

| Phase | Builds | Qualifying evidence | Not shown |
|---|---|---|---|
| **F1-B1** Executable contracts | codecs; §4.2 schema tables as data; fingerprint; digests; reassembler; `NGJ1` codec with V1–V15; code tables | §14.3 vectors agree across languages; §4.6 split matrix; CX-03/15/17/22/23 record-level vectors | no transport, NVS or state machine |
| **F1-B2** Recoverable journal and outbox | OTA core §8, recovery §9, A/B writer and selection §7.3–7.4, two-copy baseline, storage policy, against the §14.1 fakes | every §9.3 row and §7.4 row tested; the §14.2 sweep holds I1–I8, I11–I13; the budget model derives the §7.7 bounds from pinned allocation. **Schema 1 is frozen only after this passes.** | real NVS, GC, `otadata` or bootloader behaviour |
| **F1-B3** Hub protocol, fake executor | migration 019; `SessionHandler` with challenge; pre-discovery stateless grant; baseline contexts and operator baseline; quarantine and re-anchor (with `config_version`); admission; staged ledger; operation-relative dispatch gate; M1–M7 behind approval (M7 as its own migration after 019, §10.6.1); canonical delivery codec | 018 → 019 migration tests; real delivery `pending → sent` through operation-relative dispatch (CX-05, never a preconstructed `sent` row as end-to-end proof); lookup-first decisions; stale hello and lost challenge (CX-37/38); delayed echo and invalidated candidate (§5.2 C1-a/C1-b); 2→3→1; `PRODUCTION_GATE` false, `test_fake` only under an injected gate | no live broker, flash or production executor |
| **F1-B4** End-to-end durability and success | the real Hub (SQLite, delivery, session, admission, ledger) driving the **C++ core** through the fake broker, with the Python model as an oracle | E2E-1..4; lost PUBACKs and receipts; every split; commit/publish crashes; conflicting event ids; generation change in each phase; restarts at every step; identity contradictions; restore floors; old-Hub legacy provisioning; the H3-B invariant suite with the approved changes; I9, I10 | passing authorizes F1-C/D work only |

**Hardware gates outside F1-B:**

* F1-A2: both slot directions, actual first USB boot (`valid`
  expectation), first-cycle rollback, fallback state, the `set_boot`
  sequence reuse;
* F1-C: downloader, parser versus `esp_image_verify`, hash timing;
* F1-D: health, watchdog during the trial;
* F1-E:
  * power cuts in NVS and in both `otadata` sectors, including repeated
    rollback and erase-only cuts;
  * GC, occupancy and wear;
  * RNG;
  * real fragmentation, reconnect and ordering.

### 14.5 Acyclic deployment sequence

The sequence and closed gates below record the original proposal.
[Controlled V1 activation](OTA_HUB_PRODUCT_INTEGRATION.md) subsequently
opened the Hub gate for `ready` with the [four residual risks](OTA_POST_BOOT_RECOVERY.md)
tracked in pre-alpha issue 34.

```
S1  Hub F1-B deployed       — sessions with challenge, baselines, admission, staged ledger;
                              legacy configuration unchanged; PRODUCTION_GATE false
S2  F1-B firmware by USB    — executor 'absent'; journal 'absent'; first boot leaves ota_0 VALID
S3  hello → challenge → grant → automatic baseline (I1, I2) — 'idle'; protocol compatible; NOT ready
S4  (later) firmware with a qualified executor, by USB — 'ready' only after F1-C/D + F1-A2/F1-E
S5  separate enablement decision — global gate; capability; first OTA
```

* Every arrow points forward.
* Discovery, grants and baselines never need OTA capability.
* Capability never needs a prior OTA.
* An unknown hello never blocks discovery.
* A Hub rollback to H3-B is supported: F1-B nodes keep working without
  OTA.
* A known Hub restore runs the quarantine procedure (§5.6.3) before S1
  services start.

### 14.6 What none of this shows

Simulator and host-test success is **not** physical qualification. It
does not show:

* NVS or `otadata` behaviour under power loss on real flash;
* bootloader rollback;
* flash timing, heap or stack use;
* watchdog behaviour;
* the Wi-Fi/HTTP stack;
* real broker queueing and ordering;
* RNG quality;
* endurance.

The production gates stay closed throughout:

* `ota` is not added to `FIRMWARE_SUPPORTED_COMMANDS`;
* `PRODUCTION_GATE` stays false;
* production builds report `executor: absent`.


---

## 15. Decisions D-1 … D-21

"Gate" is the first phase whose contract depends on the decision.
"Review verdict" is the Revision 2 review's (R9).

| ID | Review verdict | Revision 3 recommendation | Gate | Deferred | Evidence for acceptance |
|---|---|---|---|---|---|
| D-1 Freshness | ACCEPT | **C**: session grant + one immutable per-operation decision, lookup first, `sent` allowed; refusals are stateless, and the refusal race is documented (§6.1). | B1; B3/B4 | — | CX-01, 02, 04 |
| D-2 Configuration | MODIFY | **Legacy only for the Alpha; strict deferred** (§5.8). No configuration confers OTA authority. | B1 | strict mode with a reviewed durability design | CX-36; legacy provisioning test in B4 |
| D-3 Regression / restore | MODIFY | Ordinal authoritative; mark never decreases; fences; **baseline bound to the grant**; **known-restore quarantine** → operator re-anchor with a fresh generation, `op_seq_last = max`, `config_version` above the node's; bounded claim (§5.6.4). | B1; B2/B3 | automatic restore reconciliation; an external monotonic epoch | CX-06, 09, 10, 12; re-anchor test |
| D-4 Journal reset | MODIFY | No remote clear. **Two-copy initialization** (I1/I2, S3, local completion). Automatic baseline for absent/degraded/external_change/unresolved/exhausted; operator baseline T14 for corrupt/conflict/inconsistent/protocol_error (not two I1 records: USB only, C-3), keeping every surviving mark; positive `valid` evidence; never during `pending_verify`; never over `unreadable`. | B1; B2/B3 | remote reset with physical preconditions | CX-08, 11, 12, 13; init model |
| D-5 Success identity | ACCEPT | M1–M6, plus T09 positive observation (F-03). | B1; B3/B4 | — | CX-20, 21; mismatch tests |
| D-6 Migration 019 | MODIFY | §10.6: no pre-discovery rows; authority row created by discovery; candidate/live sessions with challenge; baseline context key; staged → final receipts; conflict receipts. The transition-only legacy trigger (M7) is a later, separately approved migration (§10.6.1), never an edit of 019. | schema B1; migration B3 | rich history and UI tables | §10.6 tests |
| D-7 Topics | ACCEPT | Four-level session topics; subtraction-first reassembly with defined skip, zero-length and topic-NUL rules. | B1; B3 | per-node ACLs | §4.6 vectors |
| D-8 `NGFWID2` | ACCEPT | Exact sets, read **and** write schema, deferred-validation marker, unique marker; a claim, not attestation. | B1; B2; tooling before F1-C | — | `fwimage.py` tests |
| D-9 URL | ACCEPT | Trusted Alpha only; bounded host/port/path; no redirects. | B1; F1-C | HTTPS | URL vectors |
| D-10 Timers | MODIFY | Anchors in §8.2: request window from the first send; `start_within_s` and `install_within_s` from the T02 write; install checked per block, before T04 and at the **last guard** before `set_boot`; Hub deadline from the `accepted` commit. No timer guarantees delivery. | B1; B2/B4 | production tuning | B4 timing scenarios |
| D-11 Revocation | ACCEPT | None after the commit; node-local aborts only. | B1 | post-admission cancel | §6.5 tests |
| D-12 Authentication | DEFER | Closed trusted LAN only (TA-1). | boundary B1 | HMAC, TLS, ACL | — |
| D-13 Entropy | MODIFY | 128-bit ids via `esp_fill_random` only after RF start. Recovery defers current-boot event creation until then; local safety does not wait. All-zero draws are redrawn. No admission without an RF-backed RNG. | B1/B3; F1-E | — | bench RNG check |
| D-14 Receipts | MODIFY | §10.1: staged versus final; predecessors final **and** applied; fixed point; final dominance; conflict receipt echoes the incoming digest; evidence exchange under fences (§4.4). | B1; B2/B3/B4 | — | CX-29..33; ledger model |
| D-15 NVS fidelity | ACCEPT | B2 page model including erased-entry statistics and GC; no physical claim. | B2; F1-E | — | CX-34, 35 |
| D-16 Capability | MODIFY | Four predicates (§4.4), including **operation-relative dispatch**; `valid` as the only ready USB state. | B1; B3; F1-A2 | — | CX-05; dispatch table tests |
| D-17 Admission-bound evidence | ACCEPT | Ledger dependencies bind `accepted` to the admission row; dependents applied only after applied predecessors. | B1; B3/B4 | — | §10.1.4 |
| D-18 Rollback source identity | ACCEPT | Measured full source identity; mismatch → UNRESOLVED / `unknown`; physical rollback never blocked. | B1/B2; B4 | — | CX-44 |
| D-19 `otadata` evidence | REJECT as specified | **Replaced**: the T01 snapshot with IDF prediction, re-checked at T04; the partitioning classifier (§9.2); `failed` only from write-ahead or NOSEL; AMBIG → UNRESOLVED; T07 uses the same classifier; no new `otadata` writer. | B1 (record), B2 (model); F1-A2/F1-E | a durable switch witness (§13.6) | CX-16..19; model scenarios |
| D-20 Canonical JSON and limits | MODIFY | Canonical encoding separate from schema; per-message whitelists; closed tokens; field domains with zero and empty values; sentinel exclusion; integer widths (§4.2). | B1 | — | §14.3 vectors; Appendix A |
| **D-21 (new)** Session promotion | — | Any live-session change requires a fresh Hub challenge echoed by the node (§5.2, §4.5.13); a promotion invalidates every other candidate's challenge, and an invalidated or expired candidate gets a fresh one (C-1); stateless `unknown` grants before discovery. | B1; B3/B4 | real broker qualification | CX-37, 38; C1-a, C1-b |

---

## 16. Acceptance mapping

### 16.1 Revision 2 review findings F-01..F-12

| Finding | Mandatory items | Resolved in | Remaining evidence (gate) |
|---|---|---|---|
| **F-01** | Remove the X-NONE proof. Pinned behaviour including sequence reuse. CRC-intact / selectable / state / running / configured next defined separately. Switch-intent boundary. UNRESOLVED when indistinguishable. Never infer from an unchanged snapshot. Repair the overlapping classes, Revision 2 rows 04/07, T07 and precedence. Codex's counterexample as a trace. First USB boot `valid`. No new writer. | §1.1 B-3..B-5; §8.1 T01/T04/T06/T07; §9.1–§9.3; §12 CX-17; §5.7; §13.6 | B2 model on the real core; F1-A2/F1-E (sequence formula, erase-cut behaviour, first boot) |
| **F-02** | Creation readiness vs dispatch; self-exclusion; first dispatch; redelivery; a different unresolved operation; continuation; `pending`/`sent`; unknown/terminal; `test_fake` with the production gate closed; full trace | §4.4 (2)/(4); §6.6; §6.7 | B3 delivery tests through the real path |
| **F-03** | Check the API result; observe VALID; unchanged running, boot and identity; persist only then; conservative otherwise | §8.1 T09; R-P3; §11 node 8 | B2; F1-D/F1-E on hardware |
| **F-04** | Separate uncertainty from events; UNRESOLVED with 0–3 slots; no overwrite; authorization not from phase order; repair Revision 2 rows 00, 14, 16, 20, 21, 22 and T12; precedence and catch-all; validator acceptance; second cuts; degraded copies; terminal evidence after retirement; three slots justified | §7.5 (event sets, V1–V15); §9.3 (R-Q first, R-Z); §9.5; model I11 | B1 codec; B2 sweep |
| **F-05** | A/B initialization with every cut; no same-session stranding; binding to grant and authority; positive evidence; operator recovery keeping marks and evidence; no outcome from an operator grant | §5.5.2–§5.5.5; §7.4 S3; T13/T14/T15 | B2 init sweep; B3 contexts |
| **F-06** | 2→3→1; staged ≠ applied; provisional vs final receipts; fixed point; final dominance; conflict digest; one transaction | §10.1.2–§10.1.4; §4.5.9 | B3 SQL; B4 |
| **F-07** | Zero bytes; unknown bytes; empty `pending`; admission failure without an id; every state | §4.2.3; §4.5.1; §4.5.7 (`failed` variants); examples | B1 vectors |
| **F-08** | Pre-discovery handling without rows; challenge before promotion; discovery authority; idempotent hello; loss recovery | §5.2; §4.5.13; §10.6 | B3; B4; broker later |
| **F-09** | Correct statistics; 53/79 nominal; cfg_strict, split and GC accounting; no reservation claim; fail-closed writes; no physical claim | §1.1 N-4; §7.7 | B2 page model; F1-E |
| **F-10** | Remove the disproved replay; state the real limit; quarantine; re-anchor; marks; no fabrication; `config_version`; no global at-most-once | §2.2; §3.3; §5.6.3–§5.6.4 | B3 restore tests |
| **F-11** | Defer strict; legacy weaker freshness; no OTA authority from config; evidence under fences | §5.8; §4.4 | B3/B4 |
| **F-12** | Whitelists; closed tokens; sentinels; widths and overflow; refusal race; timer anchors and the last guard; payload invariant; subtraction-first fragments; skip, zero-length, reconnect, NUL; references; all variants; encoding ≠ schema | §4.2, §4.5, §4.6, §6.1, §8.2, §4.5.7 | B1 vectors |

### 16.2 Revision 1 findings (P1-01..P2-12) after Revision 3

| Finding | Review status of Revision 2 | Revision 3 |
|---|---|---|
| P1-01 | FIXED | unchanged; refusal race qualified (F-12) |
| P1-02 | PARTIALLY | baseline binding and monotonic association (F-05); restore claim corrected (F-10) |
| P1-03 | PARTIALLY | two-copy initialization; positive evidence (F-05) |
| P1-04 | FIXED | unchanged; the layout was reworked, at the same 752 B |
| P1-05 | NOT FIXED | §9.2 classifier and positive-evidence rules (F-01) |
| P1-06 | PARTIALLY | staged/final ledger (F-06) |
| P1-07 | PARTIALLY | pre-discovery and challenge (F-08); strict deferred (F-11) |
| P1-08 | FIXED | unchanged |
| P2-09 | PARTIALLY | statistics and estimates corrected (F-09) |
| P2-10 | PARTIALLY | zero and empty domains, overflow-safe bounds (F-07, F-12) |
| P2-11 | PARTIALLY | operation-relative dispatch; USB expectation (F-02, F-01) |
| P2-12 | FIXED | unchanged; L3/M3 precedence stated (§10.2) |

---

## 17. Remaining assumptions and cases that cannot be reconstructed

Each item below is stated as a limit, not forced into PASS or FAIL.

1. **IDF semantics (TA-3, B-3..B-5).** The selection predicate, the
   sequence formula, the in-place state rewrites, PV→ABORTED at every
   boot, `set_actual_ota_seq`, and the erase-then-program order with its
   cut outcomes. They come from `otadata.py` and the review's reading of
   pinned sources. **VERIFY** on pinned source (B2) and hardware (F1-A2,
   F1-E).
2. **No NOSEL after a rollback or a first install.** A crash between the
   VERIFIED write and the SELECTED write then always ends UNRESOLVED or
   SEL. A genuine pre-switch failure in that window is reported `unknown`.
   This is the intended price of not inventing an `otadata` writer.
3. **Whether candidate code ran** is never established by `otadata`
   alone: ABORTED means only "selected at least once". `fallback_boot`,
   `not_confirmed` and `rollback_unspecified` claim selection and source
   running, not execution.
4. **Lost newer journal copy.** A degraded survivor cannot tell what the
   lost copy published. The Hub ledger may hold events the node no longer
   has. The node stays UNRESOLVED until a baseline, and the H3-B outcome
   is whatever the ledger proved, else `unknown`.
5. **Both authorities lost or regressed** (§5.6.4): lost operations
   cannot be reconstructed, and sequence numbers can be reused for
   different commands. Only a known restore is quarantined.
6. **NVS.** `free_entries` semantics, chunk placement, GC relocation,
   competing writers (`phy`, Wi-Fi, calibration growth, legacy
   configuration size) and power-cut atomicity are unmeasured. The filter
   is not a reservation.
7. **Legacy configuration size** above 2048 B, if fragmented, is dropped
   as today. Its maximum is unmeasured (B3).
8. **RNG** quality and the RF-backed condition are bench items (D-13).
9. **Running-identity hash time** (about 1 MB at boot) must fit the
   watchdog budget or be chunked (F1-C/F1-E).
10. **Trusted LAN.** Every guarantee assumes TA-1. A credentialed
    malicious client can forge anything.
11. **The scratch model is an abstraction.** It has two slots, abstract
    digests, receipts that arrive immediately, no generation changes, no
    external writer, and no real NVS pages. It checks the contract's
    internal consistency, not an implementation.

---

## Appendix A. Validation of this document

Three scratch scripts in session scratch (`scratchpad/f1b0r3/`) were
executed. None of them is a repository file.

**A.1 `validate.py`: document consistency** (exit 0, 0 problems).

* **Examples.** 21 JSON examples, each tagged with its message
  and variant. For each one:
  * duplicate keys are rejected and the canonical re-serialisation is
    checked;
  * the field set equals the variant's whitelist from the §4.5 tables
    (required present, nothing extra);
  * every value is in its §4.2.3 domain, with tokens from the parsed
    closed sets;
  * the `failed` reason is permitted for its phase;
  * the stated example size equals the computed one.
* **Computed values.**
  * The fingerprint was recomputed from the `ota` example:
    `63f63d93…09f3f72e`. It equals the value in every example that
    carries it.
  * The `installed` digest is `f54e9003…11f1d34c` and the `confirmed`
    digest `46eea2f8…5c699537`. They equal the receipts' `payload_sha256`.
* **Worst cases** are computed per variant from the parsed tables
  (§4.2.2 rule) and compared with every stated worst case and cap:

| Variant | Worst case (B) | Cap (B) |
|---|---|---|
| `accepted/all` | 324 | 768 |
| `admission_request/all` | 677 | 768 |
| `already_current/all` | 375 | 768 |
| `baseline/all` | 555 | 768 |
| `challenge/all` | 219 | 768 |
| `confirmed/all` | 529 | 768 |
| `failed/admission` | 294 | 768 |
| `failed/post` | 348 | 768 |
| `grant/active` | 357 | 768 |
| `grant/other` | 237 | 768 |
| `hello/idle` | 1127 | 1536 |
| `hello/txn` | 1228 | 1536 |
| `installed/all` | 497 | 768 |
| `ota/all` | 646 | 768 |
| `ota_authorize/authorized` | 504 | 768 |
| `ota_authorize/refused` | 438 | 768 |
| `ota_receipt/final` | 275 | 768 |
| `ota_receipt/staged` | 290 | 768 |
| `progress/all` | 196 | 768 |
| `rejected/all` | 195 | 768 |
| `rolled_back/all` | 550 | 768 |

* **Domain table.** The domain names and maximum lengths in §4.2.3 match
  the validator's patterns, and every `tok:` set used in a table exists.
* **Layout.** The `NGJ1` rows are contiguous from 0 to 752; the slot rows
  from 0 to 64; 552 + 3 × 64 + 8 = 752.
* **NVS arithmetic.** 26 entries per copy, 53 steady and 79 per rewrite;
  3 × 30 + 1 = 91; 5 × 126 − 126 = 504; filter 4 × 26 = 104; `ng_cfg`
  1 + 2 × 46 + 2 = 95; `ng_prov` caps 1 + 3 + 4 + 3 + 1 + 12 = 24.
* **References.** Every `§n.m` reference resolves to a heading, and every
  `R-…`, `S…`, `T…`, `V…`, `CX-…` and `D-…` label used is defined.

**A.2 `model.py`: executable consistency model** (exit 0).

* **Scope.** 50 scenarios: 5 initial `otadata` histories ×
  9 outcomes (success, download failure, `set_boot` verify / erase / write
  error, unbootable candidate, health failure, mark-valid erase / write
  error).
* **Runs.** 71,820 runs:
  * every single cut;
  * every second cut within 44 steps after the first;
  * loss of the newer journal copy at every step, with and without a
    later cut.
* **Checks on every write and event:**
  * V-rules (I11);
  * slot preservation;
  * no recovery-created admission or phase advance (I12);
  * truth of every `failed`, `installed`, `rolled_back` and `confirmed`
    against the simulated flash (I3);
  * digest stability (I4);
  * no quiescent `pending_verify` image (I13).
* **Result.** 0 failures.
* **End states.**
  * Uncut: success → `retired-confirmed`; health or mark-valid failure →
    `retired-rolled_back`; download failure → `retired-failed`.
  * `set_boot` refusal: `retired-failed` where a NOSEL witness exists
    (`after_success`), UNRESOLVED otherwise.
  * Same-boot fallback: refused at T01 (`otadata_precondition`). The
    model found this precondition: without it, the destination's
    `pending_verify` entry is the IDF-active entry.
* **Named traces.** CX-17 (Codex's sequence-reuse counterexample:
  `otadata` byte-identical to the snapshot) classifies AMBIG; the
  first-install erase cut classifies AMBIG.
* **Ledger.** 80 arrival orders (every permutation of the three
  events, with duplicates, including 2→3→1). Every order applies in order,
  no final precedes its predecessors, final receipts never change, and
  each ends `verifying`.
* **Baseline.** 64 initialization runs (absent, corrupt, old
  record, old adjacent record × every cut of I1 and I2). Never ready
  without both copies, never an old record resurrected, always completed;
  the stale G1 decision is refused.
* **Mutations** (each reintroduces one Revision 2 rule; each must fail):

| Mutation | Failures detected |
|---|---|
| Revision 2 X-NONE rule (unchanged sectors ⇒ no switch) | 42 |
| Revision 2 T09 (confirm without post-call observation) | 8 |
| Revision 2 grammar (UNRESOLVED requires an empty slot 3) | 2441 |
| Revision 2 ledger (a present predecessor suffices) | 64 |

**A.3 `trace_matrix.json`: machine-readable trace matrix.**

* 78 entries: F-01..F-12, CX-01..CX-46, E2E-1..E2E-4.
* Each entry has the findings it covers, preconditions, durable writes,
  cut points, the allowed recovery classification, the grammar set of the
  resulting record, whether events are preserved, whether new execution is
  authorized, the rule section and the check type (`model`, `vector` or
  `logic`).
* 38 entries are backed by model runs, 3 by the
  validator, and 37 are stated-rule obligations for B1–B4.

**Not validated by execution:** H3-B, SQL and C++ behaviour; anything
physical; every **VERIFY** item.
