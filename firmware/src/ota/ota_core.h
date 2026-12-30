// OTA core, first integration path (F1-B2C step 1): one synchronous owner
// that takes a complete, codec-checked `ota` and runs it through the
// accepted components to a single disposition:
//
//   §5.9 gate -> step 1 result -> decode -> authorizeOta (steps 2, 4-9,
//   provisional) -> step 3 (verifyOtaFingerprint) -> nonce -> persistT01
//   -> Outcome
//
// Contract: docs/OTA_F1_B0_GENERATION_JOURNAL_ARCHITECTURE.md §5.9, §4.5.4
// (steps 1-9), §4.5.8, §4.5.11, §5.3 with C-5, §7.3 (W1, caller rules),
// §7.7, §8.1 (T01; "the OTA core executes transitions one at a time; grant,
// receipt and recovery handlers post inputs and never write the record"),
// §8.2 (admission_request only after ADMIT_REQUESTED is durable), with
// journal_authorize.h "Order of an `ota`" and journal_persist.h.
//
// Single owner. The Core owns the Journal and the Built scratch (members,
// so a static Core keeps them off every task stack) and is the only code
// that passes them to the writer. Nothing else gets a mutable Journal:
// readers use journal(). One context calls begin() and onOta(), one input
// at a time; producers (the MQTT sink) hand it complete messages and never
// call the authorizer, builder, coordinator or writer themselves. A call
// that re-enters the Core (from a port it is calling) is refused (Busy).
//
// Snapshot rules:
//   * `p` stays valid and unchanged for the call (it points into the
//     message being dispatched); `ev` and `s` are this boot's evidence and
//     the live session as of this input. The Core takes private, bounded
//     copies of evidence (including platform strings) and Session before
//     any port call. Producers must serialize changes with input delivery;
//     no concurrent caller is supported. Ports never receive mutable core
//     context and must not write the store independently.
//   * nothing is cached across calls: each call decodes its own request,
//     re-derives the state from the Journal as it is now and re-authorizes
//     (the builder does it once more, from the same inputs, before the
//     write). A decision, request or nonce from an earlier call is never
//     reused, so a reconnect, grant, receipt, write or new observation
//     between two inputs is always seen by the next one. begin() is guarded
//     against reentry and runs only once; the Core cannot be copied/moved.
//
// Order of one `ota` (journal_authorize.h; nothing has a side effect before
// the last step, and no step after a silent one runs):
//   1. Halted (a Restart disposition this boot) or Busy: silent.
//   2. §5.9: not GRANTED with ota_v 1 in this connection: silent (Gate).
//      Execution messages exist only in GRANTED; nothing below runs.
//   3. Step 1 (the codec's verdict in `p`): a failed `ota` whose
//      command_id, node_generation and op_seq are each in their v1 domain
//      is rejected / protocol_invalid; anything else failed is silent. A
//      valid v1 message other than `ota` is not this slice's (NotOta).
//   4. The request is decoded from `p` (values only; the codec already
//      checked every domain). A failure is a programming error: silent,
//      LocalFault.
//   5. authorizeOta, provisionally: Ignore (step 2, blocked, invariant,
//      C-5) is silent whatever the fingerprint.
//   6. Step 3 over `p` itself (verifyOtaFingerprint: every bound field of
//      the validated message): a mismatch is rejected / fingerprint_invalid
//      and replaces every provisional result of steps 4-9.
//   7. Steps 4-9 without a write: Reject (its token), Replay, AlreadyCurrent.
//   8. AdmitT01: draw a fresh admission_nonce (NonceSource), call
//      persistT01 once and map its Effect (below). The coordinator builds
//      again from the same inputs, so nothing decided in 5-7 is trusted
//      for the write.
//
// Effect of persistT01 -> Outcome (every Effect value):
//   SendAdmissionRequest (progress Durable) -> Intent::SendAdmissionRequest
//   RejectJournalWriteFailed -> Reject "journal_write_failed"
//   RejectFingerprintInvalid -> Reject "fingerprint_invalid"
//   LocalFault         -> silent, Diagnostic::LocalFault (counted)
//   ReportInconsistent -> silent, Diagnostic::Inconsistent (counted; §7.3 W1:
//                         the journal, its selection and hello's
//                         journal.state stay as stored; not journal_write_failed)
//   Restart            -> Intent::Restart, the Core halts for the boot
//   None               -> the builder's own fresh decision (`persist.auth`):
//                         Reject / Replay / AlreadyCurrent / silent; a
//                         meaningful refusal is never dropped
//   anything a T01 cannot return (RefreshHello, None with AdmitT01,
//   SendAdmissionRequest without Durable) -> fail closed: Restart, halted.
//
// Intents are not performed here: nothing publishes, logs, restarts,
// downloads or touches otadata. The owner sends the reply the intent names
// (built from the echo, the evidence or the selected record), logs the
// diagnostic, and on Restart stops OTA work and restarts. Replay is exposed
// only: its resend (§4.5.5 window, §4.5.11) is the later dispatcher's.
// Consume an Outcome once, synchronously before the next input. The echo
// is copied, and journal() supplies the durable replay/admission context;
// a retained Outcome is not authority to publish after a session change.
// The later transport must also enforce admission windows and reconnect
// rules; a Replay here grants neither a resend nor a renewed window.
//
// Durable admission (docs/OTA_DURABLE_ADMISSION.md). The Core is the one
// owner of the boot's Journal; hello reads journal() (no second copy). The
// production v1 owner (net/mqtt_client.cpp) hands it, on the application
// task, one input at a time:
//   * begin(): load, then the boot rows that need no boot_id: R-I (I2 of a
//     held I1, persistLocalI2 once) and R-D1 (degraded survivor with a
//     transaction -> UNRESOLVED);
//   * setBoot(): this boot's boot_id, once the Link has drawn it (D-13),
//     with the recovery evidence observed then (§9.3 R-U);
//   * onOta() (T01), onAuthorize() (T02 / T03), onReceipt() (§4.5.9),
//     onGrant() (T16, §5.3/§5.4), onBaseline() (T13/T14/T15); the
//     consequential writes among them (T01, T02, T16, baselines) first ask
//     the owner's AuthorityProbe whether the input's connection still holds;
//   * service(): the timed and connection-bound rows: T03 when the
//     admitting connection is gone (disconnect, reconnect; R-A1 after a
//     reboot) or admission_wait_s elapsed (journal_write_failed after a T02
//     DEFINITE_NOT_WRITTEN, §7.7); R-A2 (AUTHORIZED of an earlier boot);
//     R-U before both; T05 install_timeout when start_within_s elapses with
//     no executor bound (bindExecutor); T11 retirement once every present
//     slot has a final receipt; and the bounded retry
//     (kRetryFirstMs..kRetryMaxMs) of any of these, or of a T16, after
//     DEFINITE_NOT_WRITTEN. UNCERTAIN alone restarts.
// Outbound bytes (admission_request, durable events) are built here from
// the record and only from it (§4.5.5, §4.5.7), and sent by the owner
// outside the MQTT pump after it re-checks the connection; the resend
// schedules are here so they are host-testable.
//
// Firmware Execution (docs/OTA_FIRMWARE_EXECUTION.md). With an executor
// bound (bindExecutor: an OtaExec::Transfer over its Download and Flash
// ports), execute() carries an AUTHORIZED transaction of THIS boot forward,
// one bounded unit per call, on the owner's application task outside the
// MQTT pump (called whatever the MQTT state; the download does not need it):
//   * esp_ota_begin and the GET only after T02 is DURABLE, within
//     start_within_s of it, for the armed command (the URL of its T01), with
//     no newer generation known (§5.4); else T05 (download, bytes 0);
//   * install_within_s at every unit; any failure, timeout, or a newer
//     generation known from the live grant or a held T16 verdict -> T05
//     with the contract's phase, reason and exact bytes (omitted when the
//     failed write left them unknown); the slot write is aborted and the
//     running image is never touched;
//   * D1-D7 pass (OtaExec::Transfer), raw otadata equals the snapshot and
//     install_within_s has not elapsed on the clock read after them -> T04
//     VERIFIED (switch intent; otadata changed -> T05 otadata_changed;
//     elapsed -> T05 verify install_timeout with the full size; T04
//     DEFINITE -> T05 journal_write_failed, no set_boot);
//   * in the next call (the switch mutex: no grant can run between the
//     guard and set_boot on the one task; a grant before it meets §5.4's
//     VERIFIED row): the last guard (install_within_s, no newer generation;
//     else T05 phase switch), set_boot, a raw re-read and the §9.2
//     classifier: SEL with NEW -> T06/T07 SELECTED + `installed`; NOSEL ->
//     T07 DONE_FAILED switch_rejected; AMBIG / UNREAD -> UNRESOLVED
//     switch_ambiguous, FOREIGN -> foreign_otadata, any other SEL ->
//     unclassified;
//   * then the activation boundary: activationRestartDue() turns true when
//     the created event has a final receipt or 10 s after its write (no
//     event: at once); the owner restarts. Any write failure after set_boot
//     restarts at once (recovery decides, R-P / R-V).
// A grant adopting o > oa (T16) in AUTHORIZED, or in VERIFIED before
// set_boot of this boot, writes §5.4's DONE_FAILED generation_replaced with
// the executor's exact position and stops the transfer. A transaction of an
// earlier boot is never continued: R-A2 (AUTHORIZED); VERIFIED / SELECTED /
// TRIAL are the post-boot rows below.
//
// Post-boot validation, confirmation and recovery
// (docs/OTA_POST_BOOT_RECOVERY.md; §8.1 T08-T10, §9.1, §9.3, §9.4):
//   * recoverEarly(), right after begin() and before MQTT, with the running
//     partition and raw otadata observed then: the §9.3 row of an earlier
//     boot's VERIFIED / SELECTED / TRIAL record (OtaPostBoot::decide). A row
//     that writes UNRESOLVED (R-F, R-V1, R-S1, R-P1, R-P8, R-Z) is written
//     here; a row whose write names this boot (R-V2, R-P2..R-P7: an event
//     boot or trial_boot_id) waits for the boot_id (D-13: "recovery defers
//     current-boot event creation") and is decided again, on the evidence
//     setBoot() received, by the first service() of the boot, which runs
//     before the boot's first hello (the Amendment B barrier, as R-A1/R-A2).
//     R-U (otadata unread or H(R) unknown) writes nothing this boot.
//   * validate(), every loop pass on the owner's task outside the MQTT pump,
//     whatever the connectivity, while the running image is pending_verify
//     or not yet positively known not to be (OtaPostBoot::supervision; only
//     builds that bind a BootControl: NG_OTA_DEFERRED_VALIDATION). An
//     inconclusive observation decides nothing and is repeated after
//     kReobserveMs; it never ends the supervision:
//     - a TRIAL written in this boot: T09 once the trial health holds
//       (trialHealthy: GRANTED with ota_v 1 echoing the live connection, i.e.
//       registration active and authority ok, no fence verdict, and the
//       owner's local application readiness), the T09 guards
//       (OtaPostBoot::confirmGuards) and the deadline kTrialDeadlineMs on a
//       fresh clock; then, at the decision boundary right before the call,
//       the deadline, the readiness and the owner's AuthorityProbe (no
//       Wi-Fi loss pending, the live connection is still this one) again;
//       mark valid; CONFIRMED only on the positive post-call observation
//       (confirmObserved), else no write and restart (recovery decides:
//       R-P3 / R-P4 / R-P7). A guard that positively failed, or the
//       deadline, is T10; an unread guard waits;
//     - T10 and §9.4 latch (reject_): once either is selected, this boot
//       never enters T09 again (no later grant, health, retry, backoff or
//       unavailable read reopens it);
//     - the deadline latches too (deadlinePassed): once observed passed it
//       stays passed (a 32-bit clock wrap cannot reopen it), and the R-P2
//       TRIAL deferred to the first CONNACK is not written once it passed
//       (PB-1): the row then stays SELECTED and §9.4 local safety decides;
//     - anything else (no TRIAL of this boot, and no R-P2 still due before
//       the deadline) is §9.4 local safety: never confirm;
//     - T10 / §9.4 roll back (rollbackOrHold) only on positive evidence
//       (OtaPostBoot::rollbackCheck Safe and esp_ota_check_rollback_is_possible):
//       a definite failure of the call (both raw entries unchanged) is
//       retried after kRetryFirstMs, at most kRollbackAttempts calls, then a
//       restart (the bootloader aborts the pending entry); any change of the
//       raw entries after a failed call (landed, erased, torn) restarts at
//       once and never calls again. Unsafe: hold pending, refuse OTA, report
//       once, and reassess on fresh evidence (kRetryFirstMs doubling to
//       kRetryMaxMs); a hold never ends the supervision by itself.
//   * after the confirmed event of THIS boot has its final receipt, the
//     owner emits the H3-B health observations (healthObservationDue): the
//     planned F1 telemetry fields boot_id / uptime_s / identity /
//     node_generation that the Hub's existing health lifecycle counts, each
//     a distinct observation (a strictly greater uptime_s), paced from the
//     previous actual publication, inside the window.
// Nothing here confirms because the firmware reached setup() or loop().
// Production builds bind no executor and report Platform::executor Absent
// (§0.5 item 9): every `ota` ends at §4.5.4 step 7 (`rejected` /
// executor_absent), so no T01 is written and nothing below T01 is reachable
// from the wire. Host tests and the cross-language E2E use the test-only
// TestFake executor value (NG_OTA_TEST_EXECUTOR, host builds only) with the
// real Transfer over controlled ports.
//
// Memory: nothing allocates; no recursion. Keep Core in static storage:
// it owns Journal (7372 B), Built (1460 B), request and input snapshots.
// No second Journal or large automatic copy. See the integration report
// for measured target sizes and static frames; runtime high-water and the
// eventual store/RNG adapter frames remain hardware integration work.
#pragma once

#include <cstdint>

#include "ota/codes.h"
#include "ota/journal_authorize.h"
#include "ota/journal_build.h"
#include "ota/journal_persist.h"
#include "ota/journal_txn.h"
#include "ota/journal_write.h"
#include "ota/ota_exec.h"
#include "ota/post_boot.h"
#include "ota/protocol_v1.h"

namespace OtaCore {

// Where the call stopped (diagnostics and tests; the owner acts on intent).
enum class Stage : uint8_t {
  Halted,       // a Restart disposition this boot: nothing processed
  Busy,         // re-entered during a call: nothing processed
  Gate,         // §5.9: not GRANTED with ota_v 1
  NotOta,       // a valid v1 message other than `ota` (not this slice)
  Schema,       // step 1 failed
  Decode,       // the codec passed but the request did not decode (programming error)
  Uninitialized, // begin() has not completed; local fault, no work
  Step2,        // authorizeOta: Ignore
  Fingerprint,  // step 3 failed
  Authorized,   // steps 4-9 decided without a write
  Nonce,        // no admission_nonce could be drawn
  Revoked,      // the owner's authority check failed right before T01: nothing written or sent
  Persist,      // persistT01 ran; see `persist`
};

// What the owner may do next. At most one.
enum class Intent : uint8_t {
  None,                  // send nothing
  Reject,                // stateless `rejected` / `reason`, with the echo (§4.5.8)
  AlreadyCurrent,        // stateless `already_current`, with the echo (§4.5.4 step 8)
  Replay,                // duplicate of the active transaction (§4.5.11); no write
  SendAdmissionRequest,  // ADMIT_REQUESTED is DURABLE: send admission_request from it
  Restart,               // stop OTA work; esp_restart() (§7.3); the Core is halted
};

// Mandatory local diagnostic (log and counter), never a wire message.
enum class Diagnostic : uint8_t {
  None,
  LocalFault,    // a local input or programming fault; no reply
  Inconsistent,  // §7.3 W1: the proposed record failed the semantic validator
};

// The fields a reply echoes (§4.5.8), in binary.
struct Echo {
  uint8_t command_id[8];
  uint8_t node_generation[16];
  uint32_t op_seq;
};

struct Outcome {
  Stage stage;
  Intent intent;
  Diagnostic diag;
  bool echoed;                       // `echo` holds the request's fields (Schema reject, or decoded)
  const char* reason;                // Reject: the §4.2.3 reject_reason token; else null
  Echo echo;
  OtaJournal::Authorization auth;    // step 5's decision (stage Step2 and later); else zero
  bool persisted;                    // persistT01 ran; `persist` is its result
  OtaJournal::PersistResult persist;
};

// 16 fresh bytes from esp_fill_random while the RNG is RF-backed (D-13),
// for one T01. False: nothing drawn. No production implementation yet.
class NonceSource {
 public:
  virtual bool draw(uint8_t out[16]) = 0;

 protected:
  ~NonceSource() {}
};

// The owner's check, immediately before a consequential journal write
// (T01, T02, T16, T13/T14/T15), that the authority the input was decided
// under still holds: no Wi-Fi loss pending and the live connection is the
// one in `s` (control-plane report §8.4). Evidence collection can be
// lengthy and a loss is counted on another task, so the check made before
// the input was dispatched is not enough. False: the Core writes nothing
// and sends nothing for this input. A loss after this check (during the
// write itself, or in the instants before it) cannot be excluded by any
// check; the next service() then sees the connection gone (T03).
class AuthorityProbe {
 public:
  virtual bool current(const OtaJournal::Session& s) = 0;

 protected:
  ~AuthorityProbe() {}
};

// The running image's trial controls (docs/OTA_POST_BOOT_RECOVERY.md), bound
// only by a build that defers its own validation (NG_OTA_DEFERRED_VALIDATION:
// ota/ota_boot_esp.h). Each call is synchronous on the owner's task.
class BootControl {
 public:
  // Fresh: the running slot and the API img_state of the running partition
  // (§4.4 mapping), this boot's H(R) (computed once at boot), and both raw
  // otadata entries read now (read_ok false on any failure).
  virtual void observe(OtaJournal::RunningEvidence* run, OtaJournal::OtadataEvidence* otadata) = 0;
  // esp_ota_mark_app_valid_cancel_rollback() returned ESP_OK.
  virtual bool markValid() = 0;
  // esp_ota_check_rollback_is_possible().
  virtual bool rollbackPossible() = 0;
  // Retire the startup timer before entering a supervised rollback HOLD.
  virtual void onRollbackHold() = 0;
  // esp_ota_mark_app_invalid_rollback_and_reboot(). On a device it returns
  // only on failure (false). A host model returns true when the device would
  // now restart into the other image.
  virtual bool rollback() = 0;

 protected:
  ~BootControl() {}
};

struct Counters {
  uint32_t local_fault;
  uint32_t inconsistent;
  uint32_t event_encoding_mismatch;  // §4.5.7: a stored event did not reproduce its digest
  uint32_t receipt_ignored;          // §4.5.9: a receipt for no present slot / another digest
  uint32_t authorize_ignored;        // §4.5.6: not valid in ADMIT_REQUESTED of this connection
  uint32_t rollback_hold;            // §9.4 / T10: rollback not possible: the image stays pending
};

// One admission-side input or service row (everything but onOta).
enum class StepEffect : uint8_t {
  None,          // nothing written
  Written,       // one record write is DURABLE (`row`); refresh the hello now (§4.4)
  NotWritten,    // DEFINITE_NOT_WRITTEN: retried by its own rule
  Inconsistent,  // §7.3 W1 / §4.5.7: counted local `inconsistent`; nothing written or sent
  Restart,       // UNCERTAIN or an invariant: stop OTA work, esp_restart(); the Core is halted
};

struct Step {
  StepEffect effect;
  const char* row;  // "T02", "T03", "R-A1", "R-A2", "T05", "T11", "T16", "R-D1", "R-I", "T13", ...; or null
  const char* why;  // a token for the local log: the reason / refusal; or null
};

// A receipt the Core matched against the record (§4.5.9). The owner stores
// a Final one in the Tracker's receipt RAM (noteFinalReceipt), then calls
// service(), which retires when every present slot is final (T11).
struct Receipt {
  enum Kind : uint8_t { Ignored, Final, Staged } kind;
  uint8_t slot;       // 0-based
  bool protocol;      // disposition rejected_protocol / conflict
  uint8_t need_mask;  // Staged: bit i = republish slot i
  uint8_t command_id[8];
};

class Core {
 public:
  // Admission timing (§4.5.5, §8.2), in the owner's millisecond clock.
  static const uint32_t kAdmissionWaitMs = 60000;
  static const uint32_t kAdmissionResendMs = 15000;
  static const uint32_t kEventResendFirstMs = 15000;
  static const uint32_t kEventResendMaxMs = 300000;
  // A DEFINITE_NOT_WRITTEN row (T03, T05, R-A1, R-A2, T11, T16) is retried
  // by service() after this wait, doubling to the cap; one attempt per due
  // time, never a loop. A DURABLE write ends the wait.
  static const uint32_t kRetryFirstMs = 15000;
  static const uint32_t kRetryMaxMs = 300000;

  Core(OtaJournal::JournalStore& store, NonceSource& rng);
  Core(const Core&) = delete;
  Core& operator=(const Core&) = delete;

  // The owner's authority check (AuthorityProbe). Production binds it before
  // any input; unbound (host tests of the Core alone), nothing is revoked.
  void bindAuthority(AuthorityProbe* probe) { authority_ = probe; }

  // The executor (Firmware Execution). Bound only by a build that has one;
  // unbound, an AUTHORIZED transaction ends T05 install_timeout at
  // start_within_s (nothing written). Before begin(). `now_ms`: the same
  // monotonic millisecond clock the owner passes to every call (millis()),
  // read again where an execution unit did slow work before a consequential
  // decision (acceptance F3): after the final readback, D3-D7 and the
  // otadata read, immediately before T04; and at the last guard before
  // set_boot. Without a clock nothing is bound.
  void bindExecutor(OtaExec::Transfer* x, uint32_t (*now_ms)()) {
    x_ = now_ms != nullptr ? x : nullptr;
    clock_ = x_ != nullptr ? now_ms : nullptr;
  }

  // §5.4 activation boundary after set_boot (T06 / T07): restart once the
  // created event has a final receipt (`s.receipts`) or 10 s after its write;
  // at once when no event was created.
  static const uint32_t kSelectedReceiptWaitMs = 10000;
  // §4.5.8 progress: at most one per connection every 10 s.
  static const uint32_t kProgressEveryMs = 10000;

  // Boot: read/select once, then R-I (persistLocalI2, once) and R-D1. False
  // on repeated/reentrant calls, including after Restart; no reload can
  // replace an active operation's Journal. `boot` receives the row run.
  bool begin(Step* boot = nullptr);

  // This boot's boot_id (the Tracker's, drawn RF-backed at the first
  // connection, D-13) and the recovery evidence observed then. Once; the
  // rows that create an event need it. §9.3 R-U: when H(R) was not
  // computable (`run.identity_known` false) or otadata was not read, the
  // rows that recover an earlier boot's transaction (R-A1, R-A2, the
  // post-boot rows) write nothing this boot, and no association is written
  // (RAM verdict only). `reset_reason`: OtaCodes::ResetReason of this boot
  // (a `confirmed` event names it).
  bool setBoot(const uint8_t boot_id[16], const OtaJournal::RunningEvidence& run,
               const OtaJournal::OtadataEvidence& otadata, uint8_t reset_reason = OtaCodes::kResetUnknown);
  bool bootKnown() const { return boot_known_; }

  // Post-boot (header comment). The trial deadline counts from the boot
  // (the owner's millisecond clock starts at 0 there); provisional policy,
  // a bench item (F1-D).
  static const uint32_t kTrialDeadlineMs = 300000;
  // An inconclusive observation (OtaPostBoot Unknown / Unavailable) is
  // repeated after this wait: never a decision, never a busy loop.
  static const uint32_t kReobserveMs = 1000;
  // T10 / §9.4: mark-invalid calls per boot after definite failures.
  static const uint8_t kRollbackAttempts = 3;
  // H3-B health observations after the confirmed event's final receipt
  // (OTA_IMPLEMENTATION_CONTRACT §2.4.7/§2.4.8: >= 60 s after confirmation
  // and of uptime, 2 distinct within 600 s, strictly greater uptime_s): the
  // first at +65 s, each next one kHealthEveryMs after the previous actual
  // publication and only with a strictly greater uptime_s, while the
  // receipt is less than kHealthWindowMs old; at most kHealthCount.
  static const uint32_t kHealthFirstMs = 65000;
  static const uint32_t kHealthEveryMs = 30000;
  static const uint32_t kHealthWindowMs = 600000;
  static const uint8_t kHealthCount = 18;

  // The trial controls, this build's own labels (T09 "labels = target") and
  // the owner's local application readiness (trial health; null: never
  // ready, nothing confirms), with the owner's monotonic clock, read fresh
  // for every deadline decision. Before recoverEarly(). Without a clock
  // nothing is bound.
  void bindBoot(BootControl* bc, uint32_t (*now_ms)(), const char* fw_version, const char* fw_build_hash,
                bool (*app_ready)());
  // Once, right after begin(), before MQTT: the early post-boot row (header
  // comment) on the evidence observed now; notes whether the running image is
  // pending_verify. A DEFINITE_NOT_WRITTEN row is retried by service().
  Step recoverEarly(const OtaJournal::RunningEvidence& run, const OtaJournal::OtadataEvidence& otadata);
  // T09 / T10 / §9.4 for a pending running image (header comment): at most
  // one decision per call; Restart when the owner must restart now.
  Step validate(const OtaJournal::Session& s, uint32_t now_ms);
  // validate() still supervises the running image: pending_verify, or not
  // yet positively known not to be (false once confirmed or rolled back,
  // positively not pending, or halted). A hold is still supervised.
  bool validationPending() const {
    return sup_ != OtaPostBoot::Supervision::NotPending && early_done_ && !halted_;
  }
  OtaPostBoot::Supervision supervision() const { return sup_; }
  // PB-7: the Core halted for an UNCERTAIN journal write alone (§7.3; R-I,
  // R-D1, T01-T05, the §9.3 rows of a source, T11-T16). False for every
  // other halt: an invariant result or a fail-closed T01, and every
  // boot-state restart whatever its write did (after set_boot: T06 / T07;
  // the T08 of a pending trial; T09 after mark valid; T10 / §9.4 after mark
  // invalid); and when not halted.
  bool storageRestartOnly() const { return halted_ && cause_ == Cause::Storage; }
  bool rollbackHeld() const { return hold_; }
  // H3-B health observations: due by time (the window, the first delay, the
  // pacing from the previous publication, the count); then sendable only
  // with a strictly greater uptime_s than the previous one.
  bool healthObservationDue(uint32_t now_ms) const;
  bool healthUptimeNew(uint32_t uptime_s) const;
  void healthObservationSent(uint32_t now_ms, uint32_t uptime_s);
  const uint8_t* bootId() const { return boot_known_ ? boot_ : nullptr; }

  // One complete message from the cmd channel that OtaInbound routed V1 and
  // parseV1 checked (`p` holds its verdict, failed or not). Supply evidence
  // and session current at processing time, never cached at enqueue time.
  // A DURABLE T01 starts this boot's admission window at now_ms.
  Outcome onOta(const OtaProtocol::Parsed& p, const OtaJournal::NodeEvidence& ev, const OtaJournal::Session& s,
                uint32_t now_ms = 0);

  // §4.5.6: the first valid response in ADMIT_REQUESTED of this connection,
  // GRANTED with the record's association (C-5), within admission_wait_s of
  // the first request: authorized -> T02, refused -> T03 not_authorized.
  // Anything else is ignored and counted (a duplicate or late one too).
  Step onAuthorize(const OtaProtocol::Parsed& p, const OtaJournal::Session& s, uint32_t now_ms);

  // §4.5.9 for the record's transaction. Evidence flows in any connection
  // whose applied grant negotiated ota_v (§4.4). Writes nothing.
  Receipt onReceipt(const OtaProtocol::Parsed& p, const OtaJournal::Session& s);

  // §5.3 / §5.4 (T16) after the Tracker applied a grant of this connection;
  // `run` is observed now (idle versus external_change decides the row).
  // T16 DEFINITE_NOT_WRITTEN: the verdict is kept in RAM (ramFence, and no
  // execution) and the write is retried at the next grant or by service()
  // after the retry wait; a grant that does not adopt retries the kept
  // verdict, never clears it.
  Step onGrant(const OtaJournal::Session& s, const OtaJournal::RunningEvidence& run, uint32_t now_ms);

  // §4.5.3 / §5.5.3: a `baseline` of the grant channel (T13 / T14, or I2 of
  // a held I1 on a replayed decision).
  Step onBaseline(const OtaProtocol::Parsed& p, const OtaJournal::NodeEvidence& ev, const OtaJournal::Session& s);

  // Connection- and time-bound rows (see the header comment), at most one
  // write per call; the owner calls it after every pump.
  Step service(const OtaJournal::Session& s, uint32_t now_ms);

  // Firmware Execution (header comment): one bounded unit of this boot's
  // AUTHORIZED transaction, or the switch; `s` is the live session as of now
  // (disconnected is fine). The owner calls it on its task, outside the
  // MQTT pump, every iteration. Returns the last row written, if any.
  Step execute(const OtaJournal::Session& s, uint32_t now_ms);
  bool activationRestartDue(const OtaJournal::Session& s, uint32_t now_ms) const;
  // §4.5.8 progress of a running download (stateless, never journaled).
  bool progressDue(const OtaJournal::Session& s, uint32_t now_ms) const;
  size_t progress(char* out, size_t cap, OtaProtocol::Parsed& scratch) const;
  void progressSent(const OtaJournal::Session& s, uint32_t now_ms);

  // Outbound, built from the record only. admission_request: due in
  // ADMIT_REQUESTED of this connection at the first service, then every
  // 15 s and once on a replayed `ota`, all within 60 s of the first send
  // (never after a disconnect or reboot). Events: the lowest present slot
  // without a final receipt (stop-and-wait, 15 s doubling to 300 s,
  // restarting per connection; a `need` makes the named slots due now), in
  // any connection with a negotiated ota_v.
  bool admissionRequestDue(const OtaJournal::Session& s, uint32_t now_ms) const;
  size_t admissionRequest(char* out, size_t cap, OtaProtocol::Parsed& scratch) const;
  void admissionRequestSent(uint32_t now_ms);
  void replayRequested(uint32_t now_ms);  // Intent::Replay: one resend now (§4.5.11)
  int eventDue(const OtaJournal::Session& s, uint32_t now_ms) const;  // slot or -1
  size_t eventBytes(int slot, char* out, size_t cap, OtaProtocol::Parsed& scratch);  // 0: inconsistent
  void eventSent(int slot, uint32_t now_ms);

  // §5.3: a fence verdict held in RAM (0 none, 1 regressed, 2 conflict), for
  // hello's assoc.fence: the first row's (journal not idle/active, this
  // connection), or a fence whose T16 write was DEFINITE_NOT_WRITTEN (this
  // boot, until written). Either refuses execution like a stored fence.
  uint8_t ramFence(const OtaJournal::Session& s) const;

  const OtaJournal::Journal& journal() const { return j_; }
  bool halted() const { return halted_; }
  Counters counters() const { return n_; }

 private:
  Outcome run(const OtaProtocol::Parsed& p, const OtaJournal::NodeEvidence& ev, const OtaJournal::Session& s);
  void admit(const OtaJournal::NodeEvidence& ev, const OtaJournal::Session& s, Outcome* o);
  void note(Outcome* o);
  Step write(const char* row, const char* why, bool degraded, OtaJournal::TxnError built);
  Step failAdmission(uint8_t reason, const char* row, const char* why);
  Step association(const OtaJournal::Session& s, const OtaJournal::RunningEvidence& run);
  bool mayExecute(const OtaJournal::Session& s, const OtaJournal::Record& r) const;
  bool stillCurrent(const OtaJournal::Session& s);
  bool retryDue(uint32_t now_ms) const;
  void noteRetry(StepEffect e, uint32_t now_ms);
  void endAdmission();
  bool sameConnection(const OtaJournal::Session& s) const;
  void resetOutbound() const;
  void trackConnection(const OtaJournal::Session& s) const;
  // Firmware Execution.
  Step executeAuthorized(const OtaJournal::Session& s, uint32_t now_ms);
  Step executeSwitch(const OtaJournal::Session& s, uint32_t now_ms);
  Step failExec(const OtaExec::Failure& f);
  bool newerGeneration(const OtaJournal::Session& s) const;
  bool execProgress(const OtaJournal::Record& r, OtaJournal::ExecProgress* p) const;
  void activate(int slot, uint32_t now_ms);
  // Post-boot.
  Step postBootRow(const OtaJournal::RunningEvidence& run, const OtaJournal::OtadataEvidence& otadata,
                   bool* trial_due);
  Step confirmTrial(const OtaJournal::Session& s);
  Step rollbackOrHold(const char* row, const char* why, uint32_t now_ms);
  bool trialHealthy(const OtaJournal::Session& s, const OtaJournal::Record& r) const;
  void reassessAfter(uint32_t now_ms, uint32_t wait_ms);
  bool deadlinePassed();
  // Every halt: Storage only for an UNCERTAIN write; Mandatory for anything
  // else (invariant, fail-closed, boot-state); Mandatory is never
  // downgraded (a boot-state site's own write may halt first).
  enum class Cause : uint8_t { None, Storage, Mandatory };
  void haltFor(Cause c);

  OtaJournal::JournalStore& store_;
  NonceSource& rng_;
  AuthorityProbe* authority_;
  OtaExec::Transfer* x_;
  uint32_t (*clock_)();  // bound with x_
  OtaJournal::Journal j_;
  OtaJournal::Built scratch_;
  OtaJournal::OtaRequest req_;  // this call's request; zeroed after every call
  OtaJournal::NodeEvidence evidence_;
  OtaJournal::Session session_;
  OtaProtocol::Parsed parsed_;  // event check scratch (owner thread only)
  char text_[OtaJournal::kEventCap];
  // One extra character beyond each domain lets an overlong local label
  // remain invalid rather than silently truncating it into a valid label.
  char target_[18], version_[34], build_[42];
  uint8_t boot_[16];
  bool boot_known_;
  bool recovery_unread_;  // §9.3 R-U this boot (setBoot)
  bool initialized_;
  bool busy_;
  bool halted_;
  // Admission window of a T01 of this boot (RAM; a reboot ends it, R-A1).
  bool window_;
  bool sent_;
  bool replay_;
  // §7.7: T02 DEFINITE_NOT_WRITTEN; stays ADMIT_REQUESTED, nothing more is
  // requested or adopted, and the window's end writes T03 journal_write_failed.
  bool t02_failed_;
  // A T03 / R-A1 decided but DEFINITE_NOT_WRITTEN: its reason, retried as is.
  uint8_t t03_reason_;
  uint32_t t01_ms_, first_send_ms_, last_send_ms_;
  // AUTHORIZED in this boot: start_within_s and install_within_s from the T02
  // write (§8.2).
  bool start_timer_;
  uint32_t t02_ms_, start_within_ms_, install_within_ms_;
  // Firmware Execution, this boot: a decided failure whose T05 was not yet
  // written (retried as is); VERIFIED written here; set_boot called here;
  // the activation restart (slot of the created event, -1 none) and when.
  bool x_failed_;
  OtaExec::Failure x_failure_;
  bool verified_here_, switched_;
  bool act_;
  int act_slot_;
  uint32_t act_ms_;
  mutable uint32_t prog_conn_;
  uint32_t prog_ms_;
  // Bounded retry of a DEFINITE_NOT_WRITTEN row (kRetryFirstMs..kRetryMaxMs;
  // 0: none outstanding).
  uint32_t retry_at_ms_, retry_wait_ms_;
  // T16 DEFINITE_NOT_WRITTEN: the grant values to write, and the running
  // evidence of that grant (constant within a boot without an executor).
  bool t16_pending_;
  uint8_t t16_gen_[16];
  uint32_t t16_ord_, t16_rev_;
  OtaJournal::RunningEvidence t16_run_;
  // Event resend (RAM, per connection).
  mutable uint32_t out_conn_;
  mutable uint8_t out_nonce_[16];
  mutable uint8_t ev_need_;
  mutable bool ev_kick_;
  mutable bool ev_sent_;
  mutable int ev_slot_;
  mutable uint32_t ev_last_ms_, ev_wait_ms_;
  // RAM fence verdict of this connection (§5.3 first row).
  uint8_t ram_fence_;
  uint32_t ram_fence_conn_;
  // Post-boot, this boot: the trial controls; the evidence setBoot() saw (the
  // deferred rows decide on it); whether recoverEarly() ran, found R-U, or
  // left an R-P2 to write once the boot_id exists; the running image
  // pending_verify at boot, held pending (rollback impossible); and the
  // health observations of a confirmation made by this boot.
  BootControl* boot_ctl_;
  uint32_t (*boot_clock_)();
  char boot_ver_[34], boot_build_[42];
  OtaJournal::RunningEvidence boot_run_;
  OtaJournal::OtadataEvidence boot_od_;
  uint8_t reset_;
  bool early_done_, pb_unread_, trial_due_, hold_;
  bool (*app_ready_)();
  OtaPostBoot::Supervision sup_;
  // Bounded reassessment of validate() (0: none outstanding); the hold's
  // backoff; definite mark-invalid failures this boot.
  uint32_t pb_at_ms_, pb_wait_ms_, hold_wait_ms_;
  uint8_t rb_failed_;
  // T10 / §9.4 selected this boot; the deadline observed passed; why the
  // Core halted.
  bool reject_, deadline_passed_;
  Cause cause_;
  bool beacon_armed_;
  uint8_t beacon_n_;
  uint32_t beacon_ms_, beacon_last_ms_, beacon_up_;
  Counters n_;
};

// §5.9: GRANTED with ota_v 1 in this connection (the applied grant is
// active / ok and echoes the live connection).
bool granted(const OtaJournal::Session& s);

const char* stageName(Stage s);
const char* intentName(Intent i);
const char* diagnosticName(Diagnostic d);

}  // namespace OtaCore
