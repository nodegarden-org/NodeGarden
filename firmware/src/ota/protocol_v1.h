// OTA protocol v1 codec (F1-B1A): strict validation of every v1 message, the
// operation fingerprint, and the node's durable-event encoders and digests.
//
// Contract: docs/OTA_F1_B0_GENERATION_JOURNAL_ARCHITECTURE.md §4.2-§4.5. This
// is the firmware twin of hub/nodegarden/ota/protocol.py: for the same bytes
// both report the same error and the same field, checked against the shared
// vectors in test/vectors/ota_protocol_v1.txt (test/test_ota_protocol.cpp).
//
// Check order (identical in both codecs; see protocol.py for the details):
//   1. byte cap of the channel                       -> TooLarge
//   2. canonical grammar (canonical_json.h)          -> NonCanonical
//   3. message kind from msg / cmd / status          -> UnknownMessage
//   4. variant, then every member in document order  -> UnknownField,
//      WrongType, UnsupportedVersion, BadValue
//   5. required fields of the variant, table order   -> MissingField
//   6. cross-field rules of the kind                 -> BadValue (field = rule id)
//
// Not here: MQTT topics and reassembly (§4.1, §4.6), session and admission
// state, the NVS journal record, and everything the node does with a valid
// message. Nothing allocates; a Parsed's values point into the caller's bytes.
#pragma once

#include <cstddef>
#include <cstdint>

#include "canonical_json.h"

namespace OtaProtocol {

enum class Channel : uint8_t { Hello, Grant, Cmd, Status };

enum class Error : uint8_t {
  None,
  TooLarge,
  NonCanonical,
  UnknownMessage,
  UnknownField,
  MissingField,
  WrongType,
  BadValue,
  UnsupportedVersion,
};

enum class Kind : uint8_t {
  None,
  Hello,
  Challenge,
  Grant,
  Baseline,
  Ota,
  OtaAuthorize,
  OtaReceipt,
  AdmissionRequest,
  Accepted,
  Installed,
  Confirmed,
  RolledBack,
  Failed,
  Rejected,
  AlreadyCurrent,
  Progress,
};

// The canonical byte cap of a channel (§4.2.4): 1536 for Hello, else 768.
size_t channelCap(Channel ch);
// Names as used by the vectors and the Hub codec ("too_large", "hello", ...).
const char* errorName(Error e);
const char* kindName(Kind k);

const size_t kFieldMax = 48;  // a longer path is truncated to 47 bytes, as protocol.py FIELD_MAX

struct Parsed {
  JDoc doc;
  Error error;
  Kind kind;
  const char* variant;  // "idle"/"txn", "active"/"other", ...; "" when unknown
  char field[kFieldMax];  // the refused field path or rule id; "" if none

  // Lookups by "key" or "object.key"; false if absent or of another type.
  bool getString(const char* path, const char*& s, size_t& len) const;
  bool getUint(const char* path, uint64_t& v) const;
  int find(const char* path) const;  // member index or -1
};

// Validates `len` bytes received on `ch`. Returns out.error.
Error parse(Channel ch, const char* data, size_t len, Parsed& out);

// ---- fingerprint (§4.3) ---------------------------------------------------

struct OtaBinding {
  const char* command_id;
  const char* node_generation;
  uint32_t op_seq;
  const char* artifact_sha256;
  uint32_t size;
  const char* target_version;
  const char* target_build_hash;
  const char* firmware_target;
};

// The exact ASCII preimage; returns its length, 0 if it does not fit.
size_t fingerprintPreimage(const OtaBinding& b, char* out, size_t cap);
// Lowercase hex SHA-256 of the preimage, NUL-terminated. false if the
// preimage does not fit its internal buffer (never for v1 domains).
bool fingerprint(const OtaBinding& b, char out[65]);
// True iff `p` is a valid `ota` whose fingerprint matches its own fields.
bool verifyOtaFingerprint(const Parsed& p);

// ---- durable events (§4.5.7) -------------------------------------------------
//
// Each encoder writes the canonical event and returns its length, or 0 unless
// the bytes are a valid event of that kind (`scratch` is used to check). All
// strings are NUL-terminated and in their v1 domains.

struct EventHead {
  const char* command_id;
  const char* node_generation;  // the transaction's generation
  uint32_t op_seq;
  const char* admission_id;  // nullptr only for a `failed` of phase admission
  const char* boot_id;
};

struct ImageIdentity {
  const char* fw_version;
  const char* fw_build_hash;
  const char* app_sha256;
  uint32_t image_len;
};

size_t encodeAccepted(const EventHead& h, const char* admission_nonce,
                      char* out, size_t cap, Parsed& scratch);
size_t encodeInstalled(const EventHead& h, const char* slot, const ImageIdentity& target,
                       char* out, size_t cap, Parsed& scratch);
size_t encodeConfirmed(const EventHead& h, const char* reset_reason, const ImageIdentity& target,
                       char* out, size_t cap, Parsed& scratch);
size_t encodeRolledBack(const EventHead& h, const char* reason, const char* dest_img_state,
                        const ImageIdentity& source, char* out, size_t cap, Parsed& scratch);
size_t encodeFailed(const EventHead& h, const char* phase, const char* reason,
                    bool bytes_known, uint32_t bytes, char* out, size_t cap, Parsed& scratch);

// payload_sha256 of a durable event: false (and out = "") unless `data` is a
// valid accepted/installed/confirmed/rolled_back/failed message.
bool eventDigest(const char* data, size_t len, Parsed& scratch, char out[65]);

// ---- request and stateless replies (§4.5.5, §4.5.8) ---------------------------
//
// Same rules as the event encoders: canonical bytes of exactly that kind, or 0.

// The operation a reply echoes (§4.5.8).
struct ReplyHead {
  const char* command_id;
  const char* node_generation;
  uint32_t op_seq;
};

struct AdmissionRequest {
  ReplyHead op;
  const char* fingerprint;
  const char* boot_id;
  const char* session_nonce;
  const char* admission_nonce;
  const char* source_slot;
  ImageIdentity source;
  const char* dest_slot;
};

size_t encodeAdmissionRequest(const AdmissionRequest& r, char* out, size_t cap, Parsed& scratch);
size_t encodeRejected(const ReplyHead& h, const char* reason, char* out, size_t cap, Parsed& scratch);
size_t encodeAlreadyCurrent(const ReplyHead& h, const ImageIdentity& running, char* out, size_t cap,
                            Parsed& scratch);
// §4.5.8 `progress`: `bytes` of `total` written to the destination so far.
size_t encodeProgress(const ReplyHead& h, uint32_t bytes, uint32_t total, char* out, size_t cap,
                      Parsed& scratch);

}  // namespace OtaProtocol
