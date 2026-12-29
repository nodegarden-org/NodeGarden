// Session hello (node -> Hub, §4.5.1): what it reports, its canonical bytes,
// and when it is sent. Pure: nothing here reads NVS or flash, publishes,
// draws randomness or keeps a clock. Session control plane, docs/
// OTA_SESSION_CONTROL_PLANE.md.
//
// Contract: docs/OTA_F1_B0_GENERATION_JOURNAL_ARCHITECTURE.md §4.1 (topic
// nodegarden/session/{node_id}/hello, QoS 1, not retained), §4.5.1 (fields,
// conditional rules, sending), §4.4 (supports, executor, refresh), §4.3
// (hello_seq), §4.2.4 (hello_seq exhaustion), §4.5.13 (challenge echo),
// §5.9 (GRANTED -> refresh; others -> retry), §7.4 / §4.5.1 (journal and
// assoc presence), §0.5 item 9 (executor `absent`).
//
// What is reported. Every value is an observation, never a default:
//   * the session head comes from the live OtaSession::Tracker at send
//     time (node_id, boot_id, conn_seq, session_nonce) and its stored
//     challenge; hello_seq from the Scheduler of that connection;
//   * the platform values (reset reason, uptime, provisioning, stored
//     configuration, running slot, img_state, firmware labels) come from
//     the application's Evidence at send time;
//   * the journal values come from journalView(): the Core's one journal
//     (OtaCore::Core::journal(), loaded once and kept current by its own
//     writes) and its derived state (deriveState, F1-B2C-A) under this
//     boot's running evidence; pending excludes the slots with a final
//     receipt in this connection, and a RAM fence verdict (§5.3 first row)
//     is reported when the record holds none.
// running.app_sha256 / image_len are reported iff the running identity was
// computed this boot (§10.3, ota/image_identity.h); otherwise omitted (C-4).
// supports.* are [1] (§0.5 item 1). executor (kExecutorToken below) is
// `ready` in the regular firmware (Package 5), `absent` (§0.5 item 9) in a
// build without the executor or without deferred validation, and `test_fake`
// in a host test build with NG_OTA_TEST_EXECUTOR (§4.4: accepted only by an
// injected test gate). All three
// are constants of the build, not parameters.
//
// Fail closed. encode() writes nothing unless every value is in its domain
// and the bytes parse back through the accepted v1 codec as a valid hello
// (cap 1536 B, canonical, schema, the cross-field rules). A value that
// cannot be reported truthfully therefore stops the hello; no field is
// guessed, substituted or dropped to make it fit.
//
// Variants. `txn` iff the selected record holds a transaction (phase not
// NONE) and the state is one the codec allows with transaction fields
// (active, unresolved, degraded: protocol.py _r_txn_state); else `idle`.
// journal.pending lists the present outbox slots: no final receipt is held
// in this build (ota_receipt is not processed), so none is excluded.
//
// Scheduler (§4.5.1 "Sending", §5.9). Per connection: `connect` first, then
// `retry` 15 s after, doubling to at most 60 s, until the applied grant has
// registration `active` (Tracker state GRANTED or FENCED); from then
// `refresh` every 300 s. A grant that is no longer active (another grant,
// BLOCKED) returns to `retry`, starting at 15 s. An accepted challenge sends
// a `retry` at once (§4.5.13). hello_seq counts 1, 2, ... per connection;
// after 2147483647 hellos the scheduler stops and reports exhaustion
// (§4.2.4: OTA stops for the boot, restart at the next idle point; the
// owner acts, Link::stop()).
// Times are the caller's millisecond clock; differences are wrap-safe.
//
// Memory: nothing allocates; no static state. Evidence holds borrowed
// NUL-terminated strings valid for the call; encode() uses the caller's
// output buffer and Parsed scratch (~3.6 KiB: never on the task stack).
#pragma once

#include <cstddef>
#include <cstdint>

#include "ota/journal_state.h"
#include "ota/journal_write.h"
#include "ota/ota_session.h"
#include "ota/protocol_v1.h"

namespace OtaHello {

// §4.5.1 hello cap (§4.2.4).
const size_t kHelloCap = 1536;

// The journal part of a hello, from journalView().
struct JournalView {
  OtaJournal::JournalState state;
  bool mark_present;  // journal.op_seq_mark
  uint32_t mark;
  uint8_t problem;  // journal.problem: an UnresolvedReason code iff state unresolved, else 0
  bool assoc;       // assoc.* (a record is selected)
  uint8_t assoc_generation[16];
  uint32_t assoc_ordinal;
  uint32_t assoc_grant_rev;
  uint8_t baseline_id[16];
  uint8_t fence;  // 0 none, 1 regressed, 2 conflict (assoc.fence)
  bool txn;       // the txn variant
  uint8_t command_id[8];
  uint32_t op_seq;
  uint8_t phase;    // OtaCodes::Phase
  uint8_t pending;  // bit i: outbox slot i present (event_seq i + 1)
};

// The journal fields of `j` under `run`; `receipts` (this connection's) and
// `ram_fence` (OtaCore::Core::ramFence) as described above.
void journalView(const OtaJournal::Journal& j, const OtaJournal::RunningEvidence& run, JournalView* out,
                 const OtaJournal::FinalReceipts* receipts = nullptr, uint8_t ram_fence = 0);

// §4.4 executor of this build. `ready` iff the real ESP32 executor is linked
// and bound (NG_OTA_EXECUTOR_ESP, docs/OTA_FIRMWARE_EXECUTION.md §2) AND the
// image confirms itself only through the Core's T08-T10 (NG_OTA_DEFERRED_
// VALIDATION, NGFWID2 dv=1, docs/OTA_POST_BOOT_RECOVERY.md): the regular
// firmware since the owner's enablement decision (Package 5,
// docs/OTA_RELEASE_ENABLEMENT.md), which supersedes the earlier rule that
// `ready` needs F1-C/D, F1-A2/F1-E first. The executor alone
// (esp32-node-ota-qual) still reports `absent` and refuses every `ota` at
// §4.5.4 step 7. A host test executor (NG_OTA_TEST_EXECUTOR) wins over both.
#if defined(NG_OTA_TEST_EXECUTOR)
#if defined(ARDUINO_ARCH_ESP32) || defined(ESP_PLATFORM) || defined(ARDUINO)
#error "NG_OTA_TEST_EXECUTOR is a host-test-only build flag"
#endif
const char* const kExecutorToken = "test_fake";
const OtaJournal::Executor kBuildExecutor = OtaJournal::Executor::TestFake;
#elif defined(NG_OTA_EXECUTOR_ESP) && defined(NG_OTA_DEFERRED_VALIDATION)
const char* const kExecutorToken = "ready";
const OtaJournal::Executor kBuildExecutor = OtaJournal::Executor::Ready;
#else
const char* const kExecutorToken = "absent";
const OtaJournal::Executor kBuildExecutor = OtaJournal::Executor::Absent;
#endif

// The platform part of a hello, observed at send time.
struct Evidence {
  const char* reset_reason;  // §4.2.3 reset_reason token
  uint32_t uptime_s;         // saturated to u31 by encode()
  bool provisioned;
  bool has_cfg;                // a configuration is stored
  const char* cfg_generation;  // gen_id; read only when has_cfg
  uint32_t cfg_version;        // u32pos; read only when has_cfg
  uint8_t running_slot;        // OtaJournal::kRunningOta0 / kRunningOta1 / kRunningSlotUnknown
  uint8_t img_state;           // OtaCodes img_state code 1..9
  const char* fw_version;      // version_label
  const char* fw_build_hash;   // build_label
  bool identity_known;         // H(R) computed this boot (§10.3)
  uint8_t app_sha256[32];      // read only when identity_known
  uint32_t image_len;
  JournalView journal;
};

enum class Reason : uint8_t { Connect, Retry, Refresh };
const char* reasonName(Reason r);

// The canonical hello for session `s` (live), or 0. `challenge` is null when
// none was accepted in this connection.
size_t encode(const OtaJournal::Session& s, uint32_t hello_seq, Reason reason, const uint8_t* challenge,
              const Evidence& e, char* out, size_t cap, OtaProtocol::Parsed& scratch);

class Scheduler {
 public:
  static const uint32_t kRetryFirstMs = 15000;
  static const uint32_t kRetryMaxMs = 60000;
  static const uint32_t kRefreshMs = 300000;

  Scheduler();

  // The Tracker's live connection, every service call: a conn_seq other than
  // the current one (0 = none) starts that connection's schedule (`connect`
  // due at once, hello_seq from 1, retry interval 15 s); 0 stops it.
  void track(uint32_t conn_seq, uint32_t now_ms);

  // An accepted challenge of the tracked connection: `retry` due at once.
  void onChallenge();
  // §4.4: the journal changed (state, baseline, retirement, association):
  // the next hello (`refresh` once registered, else `retry`) is due at once.
  void refreshNow();

  // The hello due now under the Tracker's `state`, if any. Does not count it.
  bool due(OtaSession::State state, uint32_t now_ms, Reason* reason);

  // The hello_seq for the hello about to be sent; false once exhausted
  // (§4.2.4): nothing may be sent in this connection.
  bool nextSeq(uint32_t* hello_seq) const;

  // A hello of `reason` was handed to the client at now_ms.
  void sent(Reason reason, OtaSession::State state, uint32_t now_ms);

  // The due hello could not be built or enqueued (evidence unavailable,
  // encode refused, outbox full): nothing counted; the next attempt waits
  // kRetryFirstMs, whatever is due.
  void failed(uint32_t now_ms);

  uint32_t conn() const { return conn_; }
  bool exhausted() const { return exhausted_; }

 private:
  static bool registered(OtaSession::State s) {
    return s == OtaSession::State::Granted || s == OtaSession::State::Fenced;
  }
  uint32_t conn_;      // conn_seq of the tracked connection; 0 none
  uint32_t seq_;       // hello_seq of the last hello sent
  uint32_t last_ms_;   // when the last hello was sent
  uint32_t wait_ms_;   // interval to the next hello after last_ms_
  bool connect_due_;   // `connect` not yet sent
  bool now_;           // a challenge asks for `retry` at once
  bool soon_;          // a journal change asks for the next hello at once
  bool refreshing_;    // the schedule is in refresh mode
  bool exhausted_;
  bool held_;          // failed(): nothing before fail_ms_ + kRetryFirstMs
  uint32_t fail_ms_;

  friend struct SchedulerTestProbe;  // host tests only (hello_seq exhaustion)
};

}  // namespace OtaHello
