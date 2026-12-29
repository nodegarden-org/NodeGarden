// Journal persistence orchestration (F1-B2C-B2 step 2): one synchronous
// OTA-core step that authorizes, builds, writes and checks one journal
// transition, and says which dependent action the result allows. It covers
// T01 (admission), T13/T14 (baseline: I1, then I2) and T15 (I2 of a held
// I1, at boot or on a replay of the held decision).
//
// Contract: docs/OTA_F1_B0_GENERATION_JOURNAL_ARCHITECTURE.md §8.1 T01 and
// T13-T15 ("After DURABLE", "On DEFINITE / UNCERTAIN"), §7.3 (W1-W5 and the
// caller rules), §7.7 (fail-closed rules), §4.5.4 (step order; "If all hold,
// write ADMIT_REQUESTED. When it is DURABLE, send admission_request.
// Otherwise rejected / journal_write_failed"), §5.5.4 (I1 DURABLE -> I2;
// I2 DURABLE -> idle, then a refresh), §9.3 R-I, with C-3, C-4 and C-5.
//
// One context. Each call takes the journal, this boot's evidence, the live
// session and the request, and within that one call:
//   1. builds through buildT01 / buildI1, which re-derive the authorization
//      from exactly these inputs (journal_build.h). No call accepts an
//      Authorization, a Record or a Built, so a decision or a record from
//      an earlier moment (another journal, connection, grant, receipt set
//      or observation) cannot reach the writer;
//   2. passes the record at once to the accepted writer with the same
//      Journal, with no load, other write or input change in between;
//   3. after DURABLE, checks that the journal now selects exactly what was
//      built (bytes, key, selection row, derived state);
//   4. zeroes `*scratch` before returning, so no built record outlives the
//      call.
// The caller (the OTA-core task) must not change `*j`, `ev`, `s`, the
// request or `*scratch` during a call: nothing else runs in that task
// while it lasts, and MQTT or grant handlers only post inputs (§8.1).
//
// Preconditions of persistT01 (the dispatcher's, §5.9 and §4.5.4; see
// journal_authorize.h "Order of an `ota`"): GRANTED with ota_v 1; step 1
// passed; authorizeOta returned AdmitT01; step 3 (verifyOtaFingerprint on
// the wire bytes) passed; `admission_nonce` is 16 bytes drawn from
// esp_fill_random for this call only. The builder repeats steps 2 and 4-9
// and step 3 over the decoded fields as a second line of defense, which is
// not a substitute for the dispatcher's order.
//
// What may follow (Effect). Only an intent: nothing here publishes,
// schedules, downloads, erases, sets a boot partition, confirms or restarts.
// The caller acts on `effect` (and `progress`), never on `build` or `auth`
// alone: a replay that completes I2 reports build NotAuthorized.
//   * T01 DURABLE: SendAdmissionRequest (§8.1). DEFINITE_NOT_WRITTEN after
//     W3-W5, or refused by the writer's gate or W1 sequence rule:
//     RejectJournalWriteFailed, nothing else sent (§7.7).
//   * T01 not built from this boot's own inputs (`build` Label: a source
//     label outside its v1 domain; Nonce: an all-zero admission_nonce):
//     LocalFault. Nothing written, nothing sent: neither
//     journal_write_failed (no write was attempted) nor rng_unavailable
//     (step 9 found the RNG RF-backed; a zero draw is another fault). A
//     malformed target label is the dispatcher's step 1 (protocol_invalid).
//   * A record this call built fails the semantic validator (§7.3 W1, a
//     programming error): `build` Encode (T01 / I1, `check`), a writer
//     W1Invalid (`record` / `i2` basis and check) or the expected I2 image
//     (`check`): ReportInconsistent. Nothing written by it, nothing sent,
//     not journal_write_failed; the caller must report the record
//     `inconsistent` locally (no wire token exists for it: a log and a
//     diagnostic counter, as §4.5.7 does for event_encoding_mismatch).
//     The report changes neither the store nor the journal: they stay
//     what `progress` says (I1 held: Initializing), never S4.
//   * Baseline: I1 DURABLE -> I2 in the same call (§5.5.4), from the I1
//     record now selected; never assumed done. I2 DURABLE: RefreshHello.
//     I1 not written: nothing (retry I1 in a later session, the decision
//     is replayed). I1 DURABLE, I2 not written: Progress::Initializing,
//     nothing; I2 is completed at the next boot (persistLocalI2, R-I) or
//     on a same-session replay of the decision (persistBaseline).
//   * UNCERTAIN, at any write: Restart. No dependent step and no new
//     publication (no `rejected` either); the writer has latched
//     Journal::blocked, so every later call this boot writes nothing.
//   * A DURABLE result that fails step 3 above is a programming error:
//     Progress::Invariant, Journal::blocked is set, Restart.
// One write is decided once: UNCERTAIN and Invariant (Restart) apply to
// the write they come from, ReportInconsistent to a W1 failure; an I2 runs
// only after a DURABLE I1, so no two of them meet in one result.
// Writes are never retried here: one call is at most one T01, or one I1
// and one I2. Nor by the caller: persistLocalI2 runs once at boot (R-I),
// and persistBaseline again only for a replayed decision; a NotWritten
// result is not a reason to call again.
//
// Out of scope: the dispatcher itself (§5.9 gate, codec, step 3, replies),
// MQTT, T02-T12, T16, R-D1, retirement (T11), §9.3 rows other than R-I,
// downloads, otadata and the bootloader.
//
// Memory: nothing allocates and nothing is static. The Journal (7.4 KB) and
// `*scratch` (Built, 1.46 KB) are caller-owned, long-lived storage; keep
// both off the 8 KiB loop-task stack. Nothing large is copied by value.
#pragma once

#include <cstdint>

#include "ota/journal_authorize.h"
#include "ota/journal_build.h"
#include "ota/journal_write.h"

namespace OtaJournal {

enum class Progress : uint8_t {
  Refused,       // nothing written: the authorization taken in this call (`auth`), the builder
                 // (`build`), for I2 the local gate, or W1 over the expected I2 image (`check`)
                 // refused; no write was attempted
  Durable,       // T01: ADMIT_REQUESTED selected (active). Baseline / I2: the I2 record selected
  Initializing,  // baseline only: I1 DURABLE and selected, I2 not written (see the effect)
  NotWritten,    // DEFINITE_NOT_WRITTEN after W3-W5 (a storage failure; both keys as before)
  WriteRefused,  // DEFINITE_NOT_WRITTEN before W3: writer gate, W1 or C-3 (see the WriteResult;
                 // W1Invalid: ReportInconsistent)
  Uncertain,     // UNCERTAIN: Journal::blocked; stop OTA work and restart
  Invariant,     // DURABLE, but not the record this call built; Journal::blocked; restart
};

enum class Effect : uint8_t {
  None,
  SendAdmissionRequest,      // T01 DURABLE (§8.1)
  RejectJournalWriteFailed,  // T01 not written: `rejected` / journal_write_failed (§4.5.4 step 9, §7.7)
  RejectFingerprintInvalid,  // T01: step 3 over the stored fields failed: `rejected` / fingerprint_invalid
  RefreshHello,              // I2 DURABLE (T13 / T14 / T15)
  Restart,                   // no dependent step, no publication; esp_restart(), recovery decides (§7.3)
  LocalFault,                // T01 local input (`build` Label / Nonce): no reply, a local diagnostic
  ReportInconsistent,        // §7.3 W1 failed: no reply; report the record `inconsistent` (mandatory)
};

struct PersistResult {
  Progress progress;
  Effect effect;
  Authorization auth;    // the decision taken in this call (authorizeLocalI2 for persistLocalI2)
  BuildError build;      // T01 / I1 builder result; None when no builder ran or it built
  Check check;           // the failed W1 check of BuildError::Encode or the expected I2 image, else Ok
  bool record_written;   // a T01 / I1 write was attempted; `record` is its result
  bool i2_written;       // an I2 write was attempted; `i2` is its result
  WriteResult record;
  WriteResult i2;
};

// T01 for `r` (see the preconditions above).
PersistResult persistT01(JournalStore& port, Journal* j, const NodeEvidence& ev, const Session& s,
                         const OtaRequest& r, const uint8_t admission_nonce[16], Built* scratch);

// T13 / T14 for the decision `b`: I1, then I2. A replay of the held I1's
// decision while initializing (authorizeBaseline: CompleteI2) runs I2 only.
PersistResult persistBaseline(JournalStore& port, Journal* j, const NodeEvidence& ev, const Session& s,
                              const BaselineRequest& b, Built* scratch);

// T15 / R-I at boot: I2 of the held I1 record, no Hub decision.
PersistResult persistLocalI2(JournalStore& port, Journal* j, Built* scratch);

const char* progressName(Progress o);
const char* effectName(Effect e);

}  // namespace OtaJournal
