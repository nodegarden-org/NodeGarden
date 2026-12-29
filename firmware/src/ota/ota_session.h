// Session/grant lifecycle, step 1: the RAM authority of the live MQTT
// connection (§5.9), kept as the accepted OtaJournal::Session snapshot that
// authorizeOta, authorizeBaseline and OtaCore::Core already consume.
//
// Contract: docs/OTA_F1_B0_GENERATION_JOURNAL_ARCHITECTURE.md §5.9 (node
// connection state machine), §4.5.1 ("a new connection gets a new
// session_nonce and conn_seq"), §4.5.2 (grant acceptance), §4.5.13
// (challenge acceptance), §4.5.11 (stale challenge/grant ignored), §4.4
// (ota_v), §5.3 with C-5 (a newer grant waits in RAM for adoption), and
// §8.1 ("grant, receipt and recovery handlers post inputs and never write
// the record").
//
// What this owns, and only this:
//   * the live connection identity: provisioned node_id and this boot's
//     boot_id (both given once to begin()), conn_seq (counted here, §4.3:
//     1 for the first connection of the boot, never reused) and
//     session_nonce (given per connection by the caller);
//   * the last grant applied in this connection (§4.5.2), stored as
//     AppliedGrant, and the latest matching challenge (§4.5.13);
//   * the connection-local block after a §4.5.2 protocol error (C-6);
//   * the §5.9 state derived from those.
// A disconnect clears the identity, the grant, the challenge, the block and
// the receipt RAM (§5.9). Nothing here survives to the next connection
// except the conn_seq counter and the previous nonce (to refuse its reuse).
//
// Identifiers. boot_id and session_nonce are hex128 (§4.2.3): 16 bytes, not
// all zero (§4.2.2). D-13: the caller draws them with esp_fill_random after
// RF start and draws again on all zero; this component draws nothing and
// refuses an all-zero value rather than substituting one. node_id is the
// provisioned `[0-9a-f]{6}` id, taken as given. conn_seq exhaustion
// (§4.2.4): once pos31 is used up, every later connect of the boot is
// refused (Connect::Exhausted); the owner stops OTA for the boot and
// schedules the restart at the next idle point (not done here).
//
// Protocol error (§4.5.2, C-6). A grant of the live connection with the
// applied grant_rev and another body is not applied, is counted, and
// revokes the applied grant at once: session() then holds no applied grant
// (so OtaCore::granted, authorizeOta and authorizeBaseline refuse), the
// state is Blocked, and every later grant of the connection is ignored
// (Disposition::Blocked). Only a new connection clears it. The owner logs
// the ProtocolError disposition through the local log, outside any MQTT
// pump; nothing here disconnects, restarts, publishes or persists.
// BLOCKED forbids new admissions: no `ota` (authorizeOta: NotGranted) and
// no new baseline decision (authorizeBaseline: GrantMismatch). It does not
// forbid completing an I1 that is already durable: a replay of the held
// I1's decision (authorizeBaseline, §4.5.3) and the local I2
// (authorizeLocalI2, §5.5.4) still give CompleteI2, since neither needs an
// applied grant. The authorizer decides this; BLOCKED changes nothing there.
//
// What this does not decide. Authorization stays in journal_authorize:
// GRANTED with ota_v 1 is OtaCore::granted(), the comparison of the
// applied grant with the record's association (C-5: a newer grant pending
// adoption silences every `ota`) is authorizeOta step 2, and baseline
// binding is authorizeBaseline. This component never reads or writes the
// journal, so it also does not adopt a generation (§5.3 / §5.4, T16) or
// write a fence; the grant it applies is the "grant held in RAM" of §5.3.
// "Active", "pending" and "superseded" grants are therefore not separate
// slots: the applied grant is active when it equals the association,
// pending when it differs (until a later T16 writes it), and every older
// grant_rev of this connection and every grant of an earlier connection is
// superseded, i.e. no longer stored at all.
//
// Not here: sending hello and its timers (ota/ota_hello.h), baseline
// handling, deciding whether an ota_receipt matches (OtaCore::Core does;
// noteFinalReceipt only stores the result in this connection's RAM), T16.
// Production wiring
// (docs/OTA_SESSION_CONTROL_PLANE.md): net/mqtt_client.cpp owns the one
// static Tracker; ota_session_link.h drives its identity (RF-backed boot_id
// and nonce, connect / disconnect), the Wi-Fi-loss barrier drops it, and the
// production v1 owner (sessionOwner) calls onGrantChannel for every
// grant-channel message, on the application task only.
//
// Single owner. One context (the application task that pumps the MQTT
// client) calls every member, one input at a time; nothing here calls out,
// allocates, blocks or recurses. A V1Message is read during the call only:
// decoded values are copied, no pointer from it is kept. session() returns
// a reference to the live state; a consumer that needs a stable snapshot
// across its own work copies it (OtaCore::Core does).
//
// Memory: one Tracker is sizeof(Session) + about 50 bytes, in static
// storage or as a member; every call's frame holds one AppliedGrant.
#pragma once

#include <cstdint>

#include "ota/journal_authorize.h"
#include "ota/ota_ingress.h"

namespace OtaSession {

// §5.9 states. Disconnected also covers a live MQTT link without a usable
// session identity (every refused connect): no message is accepted for it
// and no hello could be sent.
enum class State : uint8_t {
  Disconnected,
  HelloWait,      // identity live, no grant applied in this connection
  Granted,        // applied grant: registration active, authority ok
  NotAssociated,  // applied grant: removed / unknown / recovery_pending
  Fenced,         // applied grant: active with fenced_* or quarantined
  Blocked,        // C-6: a protocol error revoked this connection's grant
};

// What one onConnected() did. Only Connected opens a session; every other
// value leaves the tracker Disconnected, with the previous connection's
// state already cleared.
enum class Connect : uint8_t {
  Connected,     // a new identity with the next conn_seq
  NotBegun,      // begin() has not succeeded
  InvalidNonce,  // null or all zero (§4.2.2, §4.2.3 hex128)
  NonceReused,   // equal to the previous connection's nonce
  Exhausted,     // conn_seq would exceed pos31: no OTA this boot (§4.2.4)
};

// What one grant-channel input did. Only ChallengeStored, GrantApplied and
// ProtocolError change state; every other value leaves the session exactly
// as it was.
enum class Disposition : uint8_t {
  NotConnected,     // no live session identity: ignored
  Invalid,          // not the grant channel, or the codec refused it: ignored
  NotSession,       // a valid `baseline`: not this component's (later slice)
  SessionMismatch,  // node_id, boot_id, conn_seq or session_nonce differ: ignored (§4.5.11)
  StaleGrant,       // grant_rev lower than the one applied in this connection: ignored
  Duplicate,        // the applied grant_rev with the same body: nothing changes
  ProtocolError,    // the applied grant_rev with another body: not applied, counted, grant revoked (C-6)
  Blocked,          // a grant after a protocol error in this connection: ignored (C-6)
  LocalFault,       // the codec passed but a value did not decode: ignored, counted
  ChallengeStored,  // §4.5.13: kept as the latest challenge of this connection
  GrantApplied,     // §4.5.2: this grant is now the applied grant
};

struct Counters {
  uint32_t protocol_error;  // §4.5.2 "counted"; the owner logs each ProtocolError (reporting)
  uint32_t local_fault;
};

class Tracker {
 public:
  Tracker();
  Tracker(const Tracker&) = delete;
  Tracker& operator=(const Tracker&) = delete;

  // Once per boot. False (and nothing set) on a repeated call, a null id or
  // an all-zero boot_id.
  bool begin(const uint8_t node_id[3], const uint8_t boot_id[16]);

  // MQTT is up. Any previous connection's state is cleared first (as by
  // onDisconnected), then a new identity is formed with the next conn_seq
  // and `session_nonce`; see Connect for the refusals.
  Connect onConnected(const uint8_t session_nonce[16]);

  // MQTT is down: identity, grant, challenge, block and receipts cleared
  // (§5.9).
  void onDisconnected();

  // The receipt RAM of this connection (§4.5.9, §7.6, §5.9): a final
  // receipt the Core matched to slot `slot` (0-based) of the transaction
  // `command_id`; `protocol` for rejected_protocol / conflict. Only the Core
  // decides that a receipt matches (OtaCore::Core::onReceipt); this only
  // stores it, and a disconnect clears it. False when not connected, or the
  // slot already had a final receipt (the first one stands).
  bool noteFinalReceipt(const uint8_t command_id[8], uint8_t slot, bool protocol);

  // One complete message the ingress owner received on the session grant
  // channel (`m.parsed` is the codec's verdict over `m.data`).
  Disposition onGrantChannel(const OtaIngress::V1Message& m);

  State state() const;

  // The live session for the authorizer and the Core, read at the time of
  // each authorization. While Disconnected: conn_seq 0 (no wire message can
  // carry it, pos31) and no applied grant; while Blocked: no applied grant.
  const OtaJournal::Session& session() const { return s_; }

  // The latest challenge of this connection; false if none.
  bool challenge(uint8_t out[16]) const;

  Counters counters() const { return n_; }

 private:
  void clear();

  OtaJournal::Session s_;
  uint8_t prev_nonce_[16];
  uint8_t challenge_[16];
  uint32_t last_conn_seq_;
  bool begun_;
  bool live_;
  bool had_conn_;
  bool has_challenge_;
  bool blocked_;  // C-6, this connection only
  Counters n_;

  friend struct TrackerTestProbe;  // host tests only (conn_seq exhaustion)
};

const char* stateName(State s);
const char* connectName(Connect c);
const char* dispositionName(Disposition d);

}  // namespace OtaSession
