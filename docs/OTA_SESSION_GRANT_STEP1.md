# OTA session/grant integration, step 1: live connection authority

Status: implemented and host-tested 2026-11-10. The Codex BLOCK was
remediated on 2026-11-11 (see "BLOCK remediation" below). Uncommitted, for
independent review. Production OTA stays disabled: nothing in the
production build constructs, feeds or reads the new component.

## Baseline and scope

* Branch `feature/alpha-ota`, HEAD `ed0bb30a99efc67241dc5fa6a5b11b81885f566e`
  (`feat(ota): add inert production V1 ingress handoff`, DCO-signed). The
  worktree and index were clean before this slice.
* The production V1 owner (`ignoreV1` in `net/mqtt_client.cpp`) is unchanged
  and inert. `Platform::executor` stays `Absent`. No production code calls
  `OtaCore::Core`.
* Contract: `docs/OTA_F1_B0_GENERATION_JOURNAL_ARCHITECTURE.md`:
  * §5.9 (node connection state machine);
  * §4.5.1 ("a new connection gets a new `session_nonce` and `conn_seq`");
  * §4.5.2 (grant and node acceptance) with C-6;
  * §4.5.13 (challenge);
  * §4.5.11 (stale challenge, grant or baseline are ignored);
  * §4.2.2, §4.2.3 (identifier domains, no all-zero identifier);
  * §4.2.4 (`conn_seq` exhaustion), §4.3 (identifiers), D-13 (entropy);
  * §4.4 (`ota_v`, execution versus evidence);
  * §5.3 with C-5;
  * §8.1 ("grant, receipt and recovery handlers post inputs and never write
    the record").

  No session protocol, wire field, status token, journal token or
  persisted state was added.

## BLOCK remediation (2026-11-11)

The independent Codex review returned BLOCK. The architecture owner
decided the open question on conflicting grants, and the review showed
that all-zero identifiers were accepted. Both are fixed here, narrowly.

* **Contract clarification C-6.** Recorded in the architecture header and
  applied to §4.5.2, §4.5.11 and §5.9. A codec-valid grant can match the
  live connection and carry the applied `grant_rev` with a different body.
  Such a grant:
  * is not applied;
  * is counted and logged locally;
  * revokes the connection's OTA authority at once.

  The previously applied grant stops counting. The node is not GRANTED; no
  `ota` and no new `baseline` decision is authorized; no `ota_v` is
  negotiated. An I1 that is already durable still completes (see "BLOCKED
  and the local I2" below). Every later
  grant of the connection is ignored, including a higher `grant_rev` and an
  identical duplicate. Only a new connection, with a fresh `conn_seq` and
  `session_nonce`, can be granted again.

  The node does not disconnect or restart. Nothing is persisted, and no
  wire message or field is added. §5.9 names the condition BLOCKED, a
  local RAM condition for the rest of one connection. It is not a wire
  state.
* **Implementation.** The existing representation could not express the
  required behaviour. With the conflicting body discarded and the applied
  grant cleared, the Tracker would look like HELLO_WAIT and would accept a
  higher `grant_rev`. Two private additions fix this:
  * a per-connection latch, `blocked_`;
  * a reportable `State::Blocked`.

  On the conflict, `Session.grant` is zeroed, so the exported snapshot has
  no applied grant. `OtaCore::granted`, `authorizeOta` step 2 and
  `authorizeBaseline` (`grant_mismatch`) then refuse through their accepted
  checks. Later grants of the connection return `Disposition::Blocked`.
  `clear()` drops the latch on every connect, refused or not, and on every
  disconnect. FENCED, NOT_ASSOCIATED and DISCONNECTED are not reused.
* **Local identifier boundaries.**
  * `begin()` refuses an all-zero `boot_id`.
  * `onConnected()` refuses an all-zero `session_nonce`.

  Neither substitutes a value or draws one. The caller (the future adapter)
  draws them (D-13). The clear-before-refusal order is kept, so a refused
  reconnect never leaves the previous grant's authority.
* **`conn_seq` exhaustion.** `onConnected()` now returns a `Connect` result:
  `Connected`, `NotBegun`, `Exhausted`, `InvalidNonce` or `NonceReused`.
  `Exhausted` is sticky for the boot and is reported before nonce errors.
  This host slice only exposes it: stopping OTA and the idle-point restart
  are the owner's (§4.2.4), and nothing restarts here.
* **The report** no longer lists settled requirements as open (see
  "Settled requirements").

## BLOCKED and the local I2 (Codex follow-up, 2026-11-11)

BLOCKED forbids new admissions, and only those:

* no new OTA admission: `authorizeOta` refuses `not_granted` (no T01);
* no new baseline admission decision: `authorizeBaseline` refuses
  `grant_mismatch` for a `baseline_id` the journal does not hold (no I1).

It does not forbid completing an I1 that is already durable. While the
journal is `initializing`, a replay of the held I1's decision on the live
connection (§4.5.3 idempotency) and the boot-time local I2 (§5.5.4, T15,
`authorizeLocalI2`) both give `CompleteI2`. Neither needs an applied
grant, so the revoked grant does not stop them. The accepted authorizer
decides this; BLOCKED does not disable it and nothing was changed there.
§5.9's BLOCKED note says the same. `test_ota_session` section 14 shows it
with the real authorizer and a real I1 built by `buildI1`.

## Ownership and responsibilities

The accepted types already define the session. `OtaJournal::Session` is
`{Connection, AppliedGrant, FinalReceipts}`, in `journal_authorize.h`. The
authorizer and the Core consume it. This slice adds the one owner that
keeps it current: `OtaSession::Tracker` (`firmware/src/ota/ota_session.h`).

| Responsibility | Owner |
|---|---|
| `node_id`, this boot's `boot_id` | given once to `Tracker::begin()`, which refuses an all-zero `boot_id`. Their sources (provisioning, the RF-backed RNG) are not wired. |
| `conn_seq` | `Tracker`, 1 for the first connection of the boot, +1 per connection, never reused. Above pos31: `Connect::Exhausted` for the rest of the boot. |
| `session_nonce` | drawn by the caller per connection (D-13). `Tracker` refuses null, all zero and the previous connection's value. |
| Grant acceptance (§4.5.2) and the applied grant | `Tracker` → `Session.grant` |
| Protocol error (§4.5.2, C-6) | `Tracker`: not applied, counted, grant revoked, connection BLOCKED. Logging is the owner's. |
| Latest challenge (§4.5.13) | `Tracker` (RAM, for the later hello builder) |
| Clearing on mqtt down (§5.9) | `Tracker`: identity, grant, challenge, block and receipts. Reassembly is already reset by `mqtt_client.cpp`. |
| §5.9 state | `Tracker::state()`, derived from the above, never stored |
| GRANTED with `ota_v = 1` (the execution gate) | `OtaCore::granted()`, unchanged |
| Applied grant vs. record association, C-5 | `authorizeOta` step 2, unchanged |
| Baseline binding | `authorizeBaseline`, unchanged |
| T16 adoption, fence writes (§5.3/§5.4) | later, the Core (the only journal writer) |

Active, pending and superseded grants are not separate slots:

* **Active:** the applied grant equals the record's association.
* **Pending:** the applied grant differs from the association. It stays
  pending until a later T16 makes it durable.
* **Superseded:** every lower `grant_rev` of this connection and every grant
  of an earlier connection. None of these is stored.

A protocol error revokes the applied grant whether it was active or
pending.

The authorizer already makes the C-5 decision from exactly this snapshot,
so no decision is duplicated.

## Implemented transitions

| Input | Effect |
|---|---|
| `begin(node_id, boot_id)` | once per boot; still DISCONNECTED. Refused for null ids or an all-zero `boot_id`. |
| `onConnected(nonce)` | clears any previous connection (including a block) first, then HELLO_WAIT with the next `conn_seq` (`Connected`). Otherwise it is refused with `NotBegun`, `Exhausted`, `InvalidNonce` (null or all zero) or `NonceReused`. A refused connect stays DISCONNECTED and consumes no `conn_seq`. |
| `onDisconnected()` | DISCONNECTED: nonce, grant, challenge, block and receipts are cleared. `conn_seq` is 0 in the snapshot, so no wire value can match. |
| grant channel, `challenge` matching the live identity | latest challenge kept (`ChallengeStored`), in any connected state including BLOCKED. It never changes authority. |
| grant channel, `grant` matching the live identity, first in the connection or higher `grant_rev`, not BLOCKED | applied (`GrantApplied`). The state is re-evaluated: GRANTED (active/ok), FENCED (active, `fenced_*` or `quarantined`) or NOT_ASSOCIATED (`removed`, `unknown`, `recovery_pending`). |
| the same `grant_rev` with the same body | `Duplicate`, no change |
| the same `grant_rev` with another body | `ProtocolError`: not applied, counted once, applied grant revoked, BLOCKED (C-6) |
| any matching `grant` while BLOCKED | `Blocked`, no change, not counted |
| a lower `grant_rev` | `StaleGrant`, no change. A delayed older grant cannot undo a revocation. |
| any `node_id` / `boot_id` / `conn_seq` / `session_nonce` mismatch | `SessionMismatch`, no change; it never blocks the live connection |
| not connected; wrong channel; codec verdict failed | `NotConnected` / `Invalid`, no change |
| a valid `baseline` | `NotSession`, no change (a later slice) |
| a value that fails to decode after the codec passed | `LocalFault`, counted, no change |

GRANTED arises only from a codec-valid `grant` with `registration = active`
and `authority = ok`, matching all four identity fields of the live
connection, in a connection that is not BLOCKED. Connectivity, a challenge
or a baseline never produce it.

## Intentionally not implemented

* **hello:** sending `connect`, `retry` and `refresh`, `hello_seq`, the
  15→60 s and 300 s timers, and the immediate retry after a challenge.
  BLOCKED is not GRANTED, so §5.9's "others" timing applies to it.
* **Wiring:** to `NgMqtt` connect/disconnect and to the ingress owner. The
  production owner stays `ignoreV1`.
* **Identifier sources:** the RF-backed `boot_id` and `session_nonce`
  generation and the `node_id` source.
* **Not this slice:** baseline handling, `ota_receipt` and FinalReceipts.
  The receipts stay zero, so `authorizeBaseline` refuses with
  `pending_receipts` whenever a record has present slots: it fails closed.
* **Journal:** T16 adoption, conflict/regression fence writes, and the §5.4
  phase effects.
* **Evidence:** the evidence flow in FENCED and NOT_ASSOCIATED.
* **Production reactions:** the protocol-error log and the exhaustion
  restart. See "Production owner obligations".
* **Excluded by the brief:** admission publication, T02–T16, download,
  activation, bootloader confirmation, H-1, recovery and restart.

## Security and reconnect guarantees (host-shown)

* **No authority without a grant.** No GRANTED from MQTT connectivity, a
  challenge or a baseline. No Core gate without `ota_v = 1`.
* **A protocol error revokes authority (C-6).** These were shown through
  the real `authorizeOta`, `authorizeBaseline` and `OtaCore::Core`:
  * **Before the conflict:**
    * `authorizeOta` → `AdmitT01` (with a test executor);
    * `authorizeBaseline` → `BaselineI1` (absent journal);
    * the Core reaches the nonce draw.
  * **After the rev-12 conflict:**
    * `authorizeOta` → `Ignore` / `not_granted`;
    * `authorizeBaseline` → `Ignore` / `grant_mismatch`;
    * the Core stops at the gate and draws no nonce.
  * **Within the connection:** nothing restores authority. That includes a
    higher `grant_rev`, the original grant repeated, the conflicting grant
    repeated, a lower `grant_rev`, `grant_rev` 2147483647 and a challenge.
  * **In a new connection** (explicit or implicit reconnect), a valid grant
    restores `AdmitT01`, `BaselineI1` and the nonce draw.
  * **The pending case:** a conflict while a newer grant is pending (C-5)
    also blocks, and a later grant back at the association does not
    restore authority.
* **No spurious blocks.** None of these block the live connection or
  change its authority:
  * an identical duplicate;
  * a lower `grant_rev`;
  * a conflicting body under another `conn_seq`, nonce, `boot_id` or
    `node_id`;
  * a codec-invalid conflicting message.

  `authorizeOta` still gives `AdmitT01` after each of them.
* **Disconnect clears authority.** Each of these clears the grant and the
  block:
  * a disconnect;
  * an implicit reconnect (a connect without a disconnect);
  * a refused reconnect: a reused, null or all-zero nonce, or exhaustion.

  The snapshot then fails `OtaCore::granted()` and `authorizeOta` step 2.
* **Old grants stay dead after a reconnect.** Every message of a previous
  connection is a `SessionMismatch`, including a delayed grant with a
  higher `grant_rev`. The connection identity changes on every connection:
  `conn_seq` strictly increases and the nonce must differ from the last
  one.
* **Identifier domains.** An all-zero `boot_id` or `session_nonce` never
  forms a session.
* **Defence in depth.** A hand-made hybrid session (an old grant under a new
  connection) is still refused by the authorizer, and the Tracker never
  exposes one.
* **C-5.** A newer ordinal or generation applied in RAM silences every `ota`
  (`authorizeOta` → `Ignore` / `NotGranted`, `Core` stage `Step2`). A later
  grant back at the association grants again, unless the connection is
  BLOCKED.
* **No side effects.** The component never touches the journal, publishes,
  allocates, blocks, recurses or calls out. It keeps decoded values only,
  never a pointer from a `V1Message`. It is driven from one task and does
  not pump MQTT. A future owner that feeds it inherits the ingress
  no-recursive-pump and no-retention rules (`ota_ingress.h`).

## Validation evidence

Evidence for step 1 is in `~/nodegarden-ota-session-evidence/`. The BLOCK
remediation evidence is in its `block/` folder: `validate.sh`, `logs/`,
`xt/`, `xt-prev/`, `mutants.py` and `mutants.log`.

* **`test_ota_session`: 375/0** (step 1 had 273). It passed under each of
  these builds:
  * C++11 and C++17 with `-Wall -Wextra -Werror`;
  * ASan/UBSan at C++11 and C++17.

  The thirteen sections are:
  1. initial state;
  2. connection identity;
  3. challenge;
  4. all 8 grant variants → state and gate;
  5. a mismatch of each identity field, in HELLO_WAIT and in GRANTED, as
     grant and as revocation;
  6. duplicate and stale grants (no revocation), each conflicting body field
     (revoked, BLOCKED, counted once), and re-evaluation in every
     direction;
  7. disconnect and reconnect invalidation;
  8. codec failures, wrong channel, null verdict, and baseline;
  9. the real `authorizeOta` over a real loaded journal (C-5, after
     disconnect and reconnect, hybrid);
  10. the real `OtaCore::Core`;
  11. C-6 through the real `authorizeOta`, `authorizeBaseline` and Core.
      This is the critical reproducer, plus the explicit, implicit and
      refused reconnect, the wrong-connection, stale, duplicate and
      codec-invalid cases, the pending (C-5) case, and the no-write and
      nonce-count checks;
  12. local identifier domains: all-zero `boot_id` and nonce, and a
      refused reconnect clearing authority;
  13. `conn_seq` 2147483647 is usable and grantable; then `Exhausted`,
      sticky, and reported first.

  Section 10 covers:
  * Gate in every non-GRANTED state;
  * `Step2` under C-5;
  * `rejected` / `executor_absent` with production evidence;
  * Gate after disconnect, after reconnect and after a late old grant;
  * no store read or write after `begin()`.

  Every ignored input is checked to leave the session bytes unchanged.
* **Strict:** `ota_session.cpp` at C++11 and C++17 with
  `-Wpedantic -Wshadow -Wconversion -Wsign-conversion -Wold-style-cast -Werror`.
* **Existing suites:**
  * ASan/UBSan: journal_authorize 23414/0 and ota_core 2096/0;
  * through the runner: ota_protocol 671/0 and mqtt_inbound 1181/0.
* **Full firmware runner** (external copy, pinned ArduinoJson 7.4.3): 26
  passed, 0 failed, 0 skipped. In the worktree itself, without
  `.pio/libdeps`, it gives 23 passed and 3 skipped (the ArduinoJson tests).
* **Negative controls: 40/41 mutants killed.** The 15 new ones are:
  * the conflict keeping the applied grant (it fails on real
    `admit_t01`, `baseline_i1` and Core-nonce results, not only on flags);
  * the conflict not blocking, applying its body, or being ignored only;
  * the conflict not counted;
  * a blocked connection accepting grants or a higher rev;
  * the block surviving clear();
  * the block hidden from `state()`;
  * a duplicate revoking;
  * a stale or wrong-connection grant blocking;
  * a challenge unblocking;
  * an all-zero `boot_id` or nonce accepted;
  * exhaustion off by one or misreported;
  * a refused connect keeping the grant.

  The step-1 controls were re-run as well. The survivor is again
  `ota_v_forced`, which is equivalent: the codec admits only `ota_v = 1`.
* **Xtensa, gnu++11, recorded release flags, `-Wall -Wextra -Werror`:**
  `ota_session`, `ota_core` and `journal_authorize` compiled with 0
  warnings.
* **Full release link: not redone for the remediation.** The step-1 replay
  of the recorded PlatformIO build (HEAD 150 compiles, worktree 151, both
  link) still applies:
  * nothing in the release build references the Tracker, before or after;
  * the only production file that changed is `ota_session.{h,cpp}`;
  * its `.eh_frame`, the only part of it that survived `--gc-sections`, is
    still 112 B.

  That last point is an inference from the object, not a new link. This is
  not a PlatformIO release build: it runs no image, slot gate or partition
  check, and it includes no hardware run.

## Memory and stack

| | HEAD | step 1 | remediation |
|---|---|---|---|
| ELF `.dram0.bss` / `.dram0.data` | 32208 / 29408 | +0 / +0 | +0 / +0 (unreferenced, inferred) |
| ELF `.flash.text` / `.iram0.text` | 784659 / 89611 | +0 / +0 | +0 / +0 (inferred) |
| ELF `.flash.rodata` | 194540 | +112 (`.eh_frame`) | +112 (object `.eh_frame` still 112 B) |

* **Flash.** Nothing references the Tracker, so `--gc-sections` drops all
  of its code and strings. No `OtaSession` symbol is linked. The +112 B is
  `ota_session.o`'s `.eh_frame` (0x70). The linker keeps its FDEs, with
  zeroed PC ranges, for the discarded functions (verified at step 1 by
  locating the inserted bytes).
* **Static RAM:** 0 B. There is no global.
* **Object size, unlinked, once wired (Xtensa).** `.text` plus `.literal`
  is 2266 B (step 1: 2102); `.rodata` is 479 B (step 1: 414).
* **Instance size.** One `Tracker` is 176 B (step 1: 172; +4 for the latch
  and padding). `Session` is 124 B and `AppliedGrant` 72 B. They are the
  same on host and Xtensa. A `Tracker` belongs in static storage or as an
  owner member.
* **Stack, static frames (`.su`), unchanged:**
  * `onGrantChannel` 176 B, with one `AppliedGrant`;
  * the helpers 48 B;
  * every other member 32 B, including `connectName`.

  The deepest chain, through `hexField`, `Parsed::getString` and
  `Parsed::find` into the member comparison, is about 370 B below the
  owner. It runs after `parseV1` has returned. These are compiler frame
  estimates, not a measured high-water mark.

## Settled requirements (previously listed as open, wrongly)

* **Protocol error (§4.5.2):** decided by the architecture owner as C-6
  and implemented (see above).
* **`conn_seq`:** §4.3 defines a node RAM counter from 1 per boot, for one
  connection. It is monotonic and never reused; refused connects consume
  none. At the limit, §4.2.4 requires stopping OTA for the boot and a
  restart at the next idle point. This slice exposes `Connect::Exhausted`
  and executes no restart.
* **Random identifiers (D-13):** the contract's 128-bit identifiers
  (`boot_id`, `session_nonce`, `admission_nonce`) come from
  `esp_fill_random` only after RF start, and all-zero draws are redrawn
  (§4.2.2). The production RF-backed generation is deferred to the
  adapter. The host tests' fixed identifiers are test fixtures, not an
  entropy implementation. The Tracker draws nothing and only refuses
  invalid values.
* **Challenge after GRANTED:** permitted by the contract (§4.5.13). A
  matching delayed challenge is stored and changes no grant authority,
  including in BLOCKED. No timing restriction is added. The extra
  `node_id` comparison only refuses messages addressed to another node's
  identity.

## Production owner obligations (not done here)

* **Report the protocol error.** On `Disposition::ProtocolError`, log it
  through the existing local logging. The log call must not pump the MQTT
  client or call back into the Tracker. `Counters::protocol_error` alone
  does not complete §4.5.2 "reported". No MQTT diagnostic is added.
* **Handle exhaustion.** On `Connect::Exhausted`, stop OTA for the boot
  and schedule `esp_restart()` at the next idle point (§4.2.4).
* **Draw valid identifiers.** Draw `boot_id` and every `session_nonce`
  with `esp_fill_random` after RF start, and redraw all-zero values (D-13).
  Handle `InvalidNonce` and `NonceReused` by drawing again, never by
  substituting a value.
* **Read the session at authorization time.** Pass `Tracker::session()` to
  the authorizer or Core at the moment of each authorization; never use a
  copy taken before a grant-channel input. `OtaCore::Core` already copies
  it per call.
* **Pump and pointer rules.** Feed the Tracker only from the ingress owner,
  under the no-recursive-pump and no-retention rules.

## Documentation follow-up (Codex final ingress review, item 6)

`docs/OTA_PRODUCTION_INTEGRATION_STEP2_INGRESS.md` no longer says the
broker "would not redeliver" a message dropped in a nested callback. The
corrected text, unchanged by the remediation, says:

* the pinned library tries to queue the PUBACK before the callback, and
  handles a failed enqueue;
* a queued PUBACK proves neither broker receipt nor guaranteed redelivery
  or its absence;
* redelivery after a dropped nested callback cannot be relied upon.

The ingress behaviour is unchanged.

## Changed files

* New: `firmware/src/ota/ota_session.h`, `firmware/src/ota/ota_session.cpp`,
  `firmware/test/test_ota_session.cpp`, this report.
* Modified:
  * `docs/OTA_F1_B0_GENERATION_JOURNAL_ARCHITECTURE.md`: C-6 in the
    header, §4.5.2, §4.5.11 and §5.9;
  * `scripts/ci/run-firmware-host-tests.sh` (the new test);
  * `firmware/src/ota/ota_core.h` and `firmware/src/ota/ota_ingress.h`
    (production-status comments only);
  * `docs/OTA_PRODUCTION_INTEGRATION_STEP2_INGRESS.md` (the redelivery
    wording).
* No other production `.cpp` changed. `mqtt_client.cpp`, `main.cpp`, the
  inert owner, the journal, codec, Core and inbound sources are untouched.
  No Hub, wire or vector file changed.

## Notes for review

1. **BLOCKED in §5.9.** The diagram gains a BLOCKED label, so that §4.5.2
   and §5.9 agree. It is explicitly local RAM, not a wire state or token.
   If the owner prefers no new label in §5.9, the text can say "not
   GRANTED, grants ignored until mqtt down" instead. The code would not
   change.
2. **A link without a usable identity** is reported as DISCONNECTED. That
   covers every refused connect; the `Connect` result names the reason.
3. **`node_id` is taken as given.** Its domain is `[0-9a-f]{6}` (§4.2.3),
   which the accepted codec does not restrict to non-zero. No stricter
   local rule was added.

## What none of this shows

This is host and compile evidence only. The release link was not
re-replayed for the remediation. Nothing ran on hardware or against a
broker. There was no flashing, NVS access, real reconnect timing, or
measured stack high-water mark. The previous slices' release and bench
obligations remain open: the P2 H3-B reply on hardware, and a normal
PlatformIO release build with image checks.
