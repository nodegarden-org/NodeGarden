#include "protocol_v1.h"

#include <cstring>

#include "sha256.h"

namespace OtaProtocol {

namespace {

// ---- closed token sets (§4.2.3); each list ends with nullptr -----------------

const char* const kHelloReason[] = {"connect", "retry", "refresh", nullptr};
const char* const kResetReason[] = {"poweron", "ext", "sw", "panic", "int_wdt", "task_wdt", "wdt",
                                    "deepsleep", "brownout", "sdio", "unknown", nullptr};
const char* const kImgState[] = {"valid", "pending_verify", "new", "invalid", "aborted",
                                 "undefined", "no_entry", "error", nullptr};
const char* const kJournalState[] = {"absent", "initializing", "idle", "active", "unresolved",
                                     "degraded", "external_change", "exhausted", "protocol_error",
                                     "corrupt", "conflict", "inconsistent", "unreadable",
                                     "read_error", nullptr};
const char* const kPhase[] = {"admit_requested", "authorized", "verified", "selected", "trial",
                              "confirmed", "done_failed", "done_rolled_back", "unresolved", nullptr};
const char* const kUnresolvedReason[] = {"journal_degraded", "switch_ambiguous", "foreign_otadata",
                                         "identity_mismatch", "selection_contradiction",
                                         "unclassified", nullptr};
const char* const kFence[] = {"regressed", "conflict", nullptr};
const char* const kExecutor[] = {"absent", "test_fake", "ready", nullptr};
const char* const kRegistration[] = {"active", "removed", "unknown", "recovery_pending", nullptr};
const char* const kAuthority[] = {"ok", "fenced_regressed", "fenced_conflict", "quarantined", nullptr};
const char* const kBaselineKind[] = {"automatic", "operator", nullptr};
const char* const kBaselineFrom[] = {"absent", "degraded", "external_change", "unresolved",
                                     "exhausted", "corrupt", "conflict", "inconsistent",
                                     "protocol_error", nullptr};
const char* const kDecision[] = {"authorized", "refused", nullptr};
const char* const kAdmissionRefusal[] = {
    "unknown_operation", "binding_mismatch", "operation_not_admissible", "transport_closed",
    "dispatch_expired", "registration_changed", "authority_fenced", "session_mismatch",
    "gate_closed", "source_mismatch", "nonce_reused", "artifact_unavailable", "already_admitted",
    "admission_conflict", nullptr};
const char* const kFailedPhase[] = {"admission", "download", "verify", "switch", nullptr};
const char* const kFailedReason[] = {
    "not_authorized", "admission_timeout", "admission_interrupted", "generation_replaced",
    "journal_write_failed", "http_error", "short_body", "write_failed", "install_timeout",
    "interrupted", "checksum_mismatch", "image_invalid", "readback_mismatch",
    "noncanonical_image", "target_label_mismatch", "incompatible_target_protocol",
    "otadata_changed", "interrupted_before_switch", "switch_rejected", nullptr};
const char* const kRollbackReason[] = {"trial_reset", "trial_rejected", "not_confirmed",
                                       "fallback_boot", "rollback_unspecified", nullptr};
const char* const kDestImgState[] = {"pending_verify", "aborted", "invalid", "not_intact", nullptr};
const char* const kRejectReason[] = {
    "protocol_unsupported", "protocol_invalid", "fingerprint_invalid", "fingerprint_conflict",
    "stale_operation", "ota_in_progress", "journal_not_ready", "target_mismatch",
    "image_too_large", "url_invalid", "running_image_unconfirmed", "executor_absent",
    "storage_insufficient", "journal_write_failed", "otadata_precondition",
    "record_seq_reserve", "rng_unavailable", "identity_unavailable", nullptr};
const char* const kDisposition[] = {"applied", "retained", "superseded", "orphan",
                                    "rejected_protocol", "conflict", "awaiting_predecessor", nullptr};

// Which `failed` reason belongs to which phase (§4.2.3).
const char* const kReasonsAdmission[] = {"not_authorized", "admission_timeout",
                                         "admission_interrupted", "generation_replaced",
                                         "journal_write_failed", nullptr};
const char* const kReasonsDownload[] = {"http_error", "short_body", "write_failed",
                                        "install_timeout", "interrupted", "generation_replaced",
                                        "journal_write_failed", nullptr};
const char* const kReasonsVerify[] = {"checksum_mismatch", "image_invalid", "readback_mismatch",
                                      "noncanonical_image", "target_label_mismatch",
                                      "incompatible_target_protocol", "otadata_changed",
                                      "install_timeout", "generation_replaced",
                                      "journal_write_failed", nullptr};
const char* const kReasonsSwitch[] = {"install_timeout", "generation_replaced",
                                      "interrupted_before_switch", "switch_rejected", nullptr};

// ---- field tables (§4.5), in contract order ----------------------------------

enum Dom : uint8_t {
  kNodeId, kHex128, kGenId, kAdmId, kBslId, kCmdId, kSha256, kVersionLabel, kBuildLabel,
  kTarget, kSlot, kUrl, kU31, kPos31, kU32pos, kVer, kProtoVer, kWindowS, kEventSeq, kBool,
  kVerSet, kSeqSet0, kSeqSet1, kToken, kConstStr, kConstInt,
};

const uint8_t V0 = 1, V1 = 2, ALL = 3;  // variant masks

struct FieldSpec {
  const char* path;
  Dom dom;
  uint8_t variants;
  bool required;
  const char* const* tokens;  // kToken
  const char* text;           // kConstStr
  uint8_t number;             // kConstInt
};

constexpr FieldSpec fld(const char* p, Dom d, uint8_t v = ALL, bool req = true) {
  return FieldSpec{p, d, v, req, nullptr, nullptr, 0};
}
constexpr FieldSpec opt(const char* p, Dom d) { return FieldSpec{p, d, ALL, false, nullptr, nullptr, 0}; }
constexpr FieldSpec tok(const char* p, const char* const* t, uint8_t v = ALL, bool req = true) {
  return FieldSpec{p, kToken, v, req, t, nullptr, 0};
}
constexpr FieldSpec text(const char* p, const char* s) { return FieldSpec{p, kConstStr, ALL, true, nullptr, s, 0}; }
constexpr FieldSpec num(const char* p, uint8_t n) { return FieldSpec{p, kConstInt, ALL, true, nullptr, nullptr, n}; }

// hello: V0 = idle, V1 = txn
const FieldSpec kHello[] = {
    text("msg", "hello"), fld("session_v", kProtoVer), fld("node_id", kNodeId),
    fld("boot_id", kHex128), fld("conn_seq", kPos31), fld("hello_seq", kPos31),
    fld("session_nonce", kHex128), tok("reason", kHelloReason), opt("challenge", kHex128),
    tok("reset_reason", kResetReason), fld("uptime_s", kU31), fld("provisioned", kBool),
    opt("cfg.node_generation", kGenId), opt("cfg.config_version", kU32pos),
    opt("assoc.node_generation", kGenId), opt("assoc.generation_ordinal", kPos31),
    opt("assoc.grant_rev", kU31), opt("assoc.baseline_id", kBslId),
    tok("assoc.fence", kFence, ALL, false), fld("running.slot", kSlot),
    tok("running.img_state", kImgState), fld("running.fw_version", kVersionLabel),
    fld("running.fw_build_hash", kBuildLabel), opt("running.app_sha256", kSha256),
    opt("running.image_len", kPos31), tok("journal.state", kJournalState),
    opt("journal.op_seq_mark", kU31), tok("journal.problem", kUnresolvedReason, ALL, false),
    fld("journal.command_id", kCmdId, V1), fld("journal.op_seq", kPos31, V1),
    tok("journal.phase", kPhase, V1), fld("journal.pending", kSeqSet0, V1),
    fld("supports.session", kVerSet), fld("supports.ota", kVerSet),
    fld("supports.journal_r", kVerSet), fld("supports.journal_w", kVerSet),
    tok("executor", kExecutor),
};
const char* const kHelloObjects[] = {"cfg", "assoc", "running", "journal", "supports", nullptr};

const FieldSpec kChallenge[] = {
    text("msg", "challenge"), fld("session_v", kProtoVer), fld("node_id", kNodeId),
    fld("boot_id", kHex128), fld("conn_seq", kPos31), fld("session_nonce", kHex128),
    fld("challenge", kHex128),
};

// grant: V0 = active, V1 = other
const FieldSpec kGrant[] = {
    text("msg", "grant"), fld("session_v", kProtoVer), fld("node_id", kNodeId),
    fld("boot_id", kHex128), fld("conn_seq", kPos31), fld("session_nonce", kHex128),
    fld("grant_rev", kU31), tok("registration", kRegistration),
    fld("node_generation", kGenId, V0), fld("generation_ordinal", kPos31, V0),
    tok("authority", kAuthority, V0), opt("ota_v", kProtoVer),
};

const FieldSpec kBaseline[] = {
    text("msg", "baseline"), fld("session_v", kProtoVer), fld("node_id", kNodeId),
    fld("boot_id", kHex128), fld("conn_seq", kPos31), fld("session_nonce", kHex128),
    fld("grant_rev", kPos31), fld("baseline_id", kBslId), tok("kind", kBaselineKind),
    fld("node_generation", kGenId), fld("generation_ordinal", kPos31), fld("op_seq_floor", kU31),
    tok("expect_journal", kBaselineFrom), fld("expect_slot", kSlot),
    fld("expect_app_sha256", kSha256), fld("expect_image_len", kPos31),
};

const FieldSpec kOta[] = {
    text("cmd", "ota"), fld("ota_v", kProtoVer), fld("command_id", kCmdId),
    fld("node_generation", kGenId), fld("op_seq", kPos31), fld("artifact_sha256", kSha256),
    fld("size", kPos31), fld("url", kUrl), fld("target_version", kVersionLabel),
    fld("target_build_hash", kBuildLabel), fld("firmware_target", kTarget),
    fld("fingerprint", kSha256),
};

// ota_authorize: V0 = authorized, V1 = refused
const FieldSpec kOtaAuthorize[] = {
    text("cmd", "ota_authorize"), fld("ota_v", kProtoVer), tok("decision", kDecision),
    fld("admission_nonce", kHex128), fld("boot_id", kHex128), fld("session_nonce", kHex128),
    fld("command_id", kCmdId), fld("node_generation", kGenId), fld("op_seq", kPos31),
    fld("fingerprint", kSha256), fld("admission_id", kAdmId, V0),
    fld("start_within_s", kWindowS, V0), fld("install_within_s", kWindowS, V0),
    tok("reason", kAdmissionRefusal, V1),
};

// ota_receipt: V0 = final, V1 = staged
const FieldSpec kOtaReceipt[] = {
    text("cmd", "ota_receipt"), fld("ota_v", kProtoVer), fld("command_id", kCmdId),
    fld("node_generation", kGenId), fld("event_seq", kEventSeq), fld("payload_sha256", kSha256),
    tok("disposition", kDisposition), fld("final", kBool), fld("need", kSeqSet1, V1),
};

#define OTA_HEAD(status)                                                              \
  text("cmd", "ota"), text("status", status), fld("ota_v", kProtoVer),                \
      fld("command_id", kCmdId), fld("node_generation", kGenId), fld("op_seq", kPos31)

const FieldSpec kAdmissionRequest[] = {
    OTA_HEAD("admission_request"), fld("fingerprint", kSha256), fld("boot_id", kHex128),
    fld("session_nonce", kHex128), fld("admission_nonce", kHex128), fld("source_slot", kSlot),
    fld("source_app_sha256", kSha256), fld("source_image_len", kPos31),
    fld("source_fw_version", kVersionLabel), fld("source_fw_build_hash", kBuildLabel),
    fld("dest_slot", kSlot),
};
const FieldSpec kAccepted[] = {
    OTA_HEAD("accepted"), fld("admission_id", kAdmId), num("event_seq", 1),
    fld("boot_id", kHex128), fld("admission_nonce", kHex128),
};
const FieldSpec kInstalled[] = {
    OTA_HEAD("installed"), fld("admission_id", kAdmId), num("event_seq", 2),
    fld("boot_id", kHex128), fld("slot", kSlot), fld("fw_version", kVersionLabel),
    fld("fw_build_hash", kBuildLabel), fld("app_sha256", kSha256), fld("image_len", kPos31),
};
const FieldSpec kConfirmed[] = {
    OTA_HEAD("confirmed"), fld("admission_id", kAdmId), num("event_seq", 3),
    fld("boot_id", kHex128), text("img_state", "valid"), tok("reset_reason", kResetReason),
    fld("fw_version", kVersionLabel), fld("fw_build_hash", kBuildLabel),
    fld("app_sha256", kSha256), fld("image_len", kPos31),
};
const FieldSpec kRolledBack[] = {
    OTA_HEAD("rolled_back"), fld("admission_id", kAdmId), num("event_seq", 3),
    fld("boot_id", kHex128), tok("reason", kRollbackReason), tok("dest_img_state", kDestImgState),
    fld("fw_version", kVersionLabel), fld("fw_build_hash", kBuildLabel),
    fld("app_sha256", kSha256), fld("image_len", kPos31),
};
// failed: V0 = admission, V1 = post
const FieldSpec kFailed[] = {
    OTA_HEAD("failed"), fld("admission_id", kAdmId, V1), num("event_seq", 3),
    fld("boot_id", kHex128), tok("phase", kFailedPhase), tok("reason", kFailedReason),
    opt("bytes", kU31),
};
const FieldSpec kRejected[] = {OTA_HEAD("rejected"), tok("reason", kRejectReason)};
const FieldSpec kAlreadyCurrent[] = {
    OTA_HEAD("already_current"), fld("fw_version", kVersionLabel),
    fld("fw_build_hash", kBuildLabel), fld("app_sha256", kSha256), fld("image_len", kPos31),
};
const FieldSpec kProgress[] = {OTA_HEAD("progress"), fld("bytes", kU31), fld("total", kPos31)};

#undef OTA_HEAD

struct KindSpec {
  Kind kind;
  Channel channel;
  const char* name;
  const FieldSpec* fields;
  uint8_t count;
  const char* v0;
  const char* v1;
};

#define OTA_KIND(k, ch, name, table, v0, v1) \
  { Kind::k, Channel::ch, name, table, sizeof(table) / sizeof(table[0]), v0, v1 }

const KindSpec kKinds[] = {
    OTA_KIND(Hello, Hello, "hello", kHello, "idle", "txn"),
    OTA_KIND(Challenge, Grant, "challenge", kChallenge, "all", "all"),
    OTA_KIND(Grant, Grant, "grant", kGrant, "active", "other"),
    OTA_KIND(Baseline, Grant, "baseline", kBaseline, "all", "all"),
    OTA_KIND(Ota, Cmd, "ota", kOta, "all", "all"),
    OTA_KIND(OtaAuthorize, Cmd, "ota_authorize", kOtaAuthorize, "authorized", "refused"),
    OTA_KIND(OtaReceipt, Cmd, "ota_receipt", kOtaReceipt, "final", "staged"),
    OTA_KIND(AdmissionRequest, Status, "admission_request", kAdmissionRequest, "all", "all"),
    OTA_KIND(Accepted, Status, "accepted", kAccepted, "all", "all"),
    OTA_KIND(Installed, Status, "installed", kInstalled, "all", "all"),
    OTA_KIND(Confirmed, Status, "confirmed", kConfirmed, "all", "all"),
    OTA_KIND(RolledBack, Status, "rolled_back", kRolledBack, "all", "all"),
    OTA_KIND(Failed, Status, "failed", kFailed, "admission", "post"),
    OTA_KIND(Rejected, Status, "rejected", kRejected, "all", "all"),
    OTA_KIND(AlreadyCurrent, Status, "already_current", kAlreadyCurrent, "all", "all"),
    OTA_KIND(Progress, Status, "progress", kProgress, "all", "all"),
};

#undef OTA_KIND

static_assert(sizeof(kHello) / sizeof(kHello[0]) + 5 < kMaxMembers,
              "kMaxMembers must exceed the largest whitelist (see JDoc)");

// ---- small helpers -----------------------------------------------------------

bool eq(const char* s, size_t len, const char* lit) {
  size_t n = std::strlen(lit);
  return len == n && std::memcmp(s, lit, n) == 0;
}

bool inList(const char* s, size_t len, const char* const* list) {
  for (; *list != nullptr; ++list) {
    if (eq(s, len, *list)) return true;
  }
  return false;
}

bool isHex(char c) { return (c >= '0' && c <= '9') || (c >= 'a' && c <= 'f'); }
bool isDigit(char c) { return c >= '0' && c <= '9'; }
bool isLower(char c) { return c >= 'a' && c <= 'z'; }
bool isAlnum(char c) { return isDigit(c) || isLower(c) || (c >= 'A' && c <= 'Z'); }

bool hexN(const char* s, size_t len, size_t n) {
  if (len != n) return false;
  for (size_t k = 0; k < n; ++k) {
    if (!isHex(s[k])) return false;
  }
  return true;
}

bool hexNonZero(const char* s, size_t len, size_t n) {
  if (!hexN(s, len, n)) return false;
  for (size_t k = 0; k < n; ++k) {
    if (s[k] != '0') return true;
  }
  return false;
}

bool prefixedHex(const char* s, size_t len, const char* prefix, size_t n) {
  return len == 4 + n && std::memcmp(s, prefix, 4) == 0 && hexNonZero(s + 4, len - 4, n);
}

bool label(const char* s, size_t len, size_t max) {
  if (len < 1 || len > max || !isAlnum(s[0])) return false;
  for (size_t k = 1; k < len; ++k) {
    char c = s[k];
    if (!isAlnum(c) && c != '.' && c != '_' && c != '+' && c != '-') return false;
  }
  return true;
}

bool target(const char* s, size_t len) {
  if (len < 1 || len > 16) return false;
  for (size_t k = 0; k < len; ++k) {
    if (!isLower(s[k]) && !isDigit(s[k]) && s[k] != '_') return false;
  }
  return true;
}

// DNS labels or dotted IPv4; same interpretation as protocol.py's _host().
bool host(const char* h, size_t len) {
  if (len < 1 || len > 63) return false;
  bool onlyDigitsAndDots = true;
  for (size_t k = 0; k < len; ++k) {
    char c = h[k];
    if (!isLower(c) && !isDigit(c) && c != '.' && c != '-') return false;
    if (!isDigit(c) && c != '.') onlyDigitsAndDots = false;
  }
  size_t start = 0;
  int labels = 0;
  for (size_t k = 0; k <= len; ++k) {
    if (k < len && h[k] != '.') continue;
    const char* p = h + start;
    size_t n = k - start;
    ++labels;
    if (onlyDigitsAndDots) {
      if (n < 1 || n > 3 || (n > 1 && p[0] == '0')) return false;
      unsigned v = 0;
      for (size_t j = 0; j < n; ++j) v = v * 10 + unsigned(p[j] - '0');
      if (v > 255) return false;
    } else if (n < 1 || n > 63 || p[0] == '-' || p[n - 1] == '-') {
      return false;
    }
    start = k + 1;
  }
  return !onlyDigitsAndDots || labels == 4;
}

const char kUrlPath[] = "/api/ota/artifacts/";
const size_t kUrlPathLen = sizeof(kUrlPath) - 1;

bool url(const char* s, size_t len) {
  if (len > 163 || len < 7 || std::memcmp(s, "http://", 7) != 0) return false;
  const char* rest = s + 7;
  size_t restLen = len - 7;
  const char* slash = static_cast<const char*>(std::memchr(rest, '/', restLen));
  if (slash == nullptr) return false;
  size_t hostportLen = static_cast<size_t>(slash - rest);
  const char* colon = static_cast<const char*>(std::memchr(rest, ':', hostportLen));
  size_t hostLen = colon != nullptr ? static_cast<size_t>(colon - rest) : hostportLen;
  if (colon != nullptr) {
    const char* port = colon + 1;
    size_t portLen = hostportLen - hostLen - 1;
    if (portLen < 1 || portLen > 5 || port[0] < '1' || port[0] > '9') return false;
    unsigned long v = 0;
    for (size_t k = 0; k < portLen; ++k) {
      if (!isDigit(port[k])) return false;
      v = v * 10 + unsigned(port[k] - '0');
    }
    if (v > 65535) return false;
  }
  if (!host(rest, hostLen)) return false;
  const char* path = slash;
  size_t pathLen = restLen - hostportLen;
  return pathLen == kUrlPathLen + 64 + 4 && std::memcmp(path, kUrlPath, kUrlPathLen) == 0 &&
         hexN(path + kUrlPathLen, 64, 64) && std::memcmp(path + kUrlPathLen + 64, ".bin", 4) == 0;
}

bool intIn(const JMember& m, uint64_t lo, uint64_t hi) { return !m.big && m.num >= lo && m.num <= hi; }

bool setIn(const JMember& m, uint8_t minLen, uint8_t maxLen, uint32_t lo, uint32_t hi) {
  if (m.arrLen < minLen || m.arrLen > maxLen || m.arrBig) return false;
  for (uint8_t k = 0; k < m.arrLen; ++k) {
    if (m.arr[k] < lo || m.arr[k] > hi) return false;
    if (k > 0 && m.arr[k - 1] >= m.arr[k]) return false;
  }
  return true;
}

JType typeOf(Dom d) {
  switch (d) {
    case kU31: case kPos31: case kU32pos: case kVer: case kProtoVer: case kWindowS:
    case kEventSeq: case kConstInt:
      return JType::Integer;
    case kBool:
      return JType::Bool;
    case kVerSet: case kSeqSet0: case kSeqSet1:
      return JType::Array;
    default:
      return JType::String;
  }
}

Error checkValue(const FieldSpec& f, const JMember& m) {
  if (m.type != typeOf(f.dom)) return Error::WrongType;
  const char* s = m.str;
  size_t n = m.strLen;
  bool ok = true;
  switch (f.dom) {
    case kNodeId: ok = hexN(s, n, 6); break;
    case kHex128: ok = hexNonZero(s, n, 32); break;
    case kGenId: ok = prefixedHex(s, n, "gen_", 32); break;
    case kAdmId: ok = prefixedHex(s, n, "adm_", 32); break;
    case kBslId: ok = prefixedHex(s, n, "bsl_", 32); break;
    case kCmdId: ok = prefixedHex(s, n, "cmd_", 16); break;
    case kSha256: ok = hexN(s, n, 64); break;
    case kVersionLabel: ok = label(s, n, 32); break;
    case kBuildLabel: ok = label(s, n, 40); break;
    case kTarget: ok = target(s, n); break;
    case kSlot: ok = eq(s, n, "ota_0") || eq(s, n, "ota_1"); break;
    case kUrl: ok = url(s, n); break;
    case kU31: ok = intIn(m, 0, 2147483647u); break;
    case kPos31: ok = intIn(m, 1, 2147483647u); break;
    case kU32pos: ok = intIn(m, 1, 4294967295u); break;
    case kVer: ok = intIn(m, 1, 255); break;
    case kProtoVer: return intIn(m, 1, 1) ? Error::None : Error::UnsupportedVersion;
    case kWindowS: ok = intIn(m, 1, 86400); break;
    case kEventSeq: ok = intIn(m, 1, 3); break;
    case kBool: break;
    case kVerSet: ok = setIn(m, 1, 1, 1, 1); break;  // §0.5 item 1: exactly [1] in the Alpha
    case kSeqSet0: ok = setIn(m, 0, 3, 1, 3); break;
    case kSeqSet1: ok = setIn(m, 1, 3, 1, 3); break;
    case kToken: ok = inList(s, n, f.tokens); break;
    case kConstStr: ok = eq(s, n, f.text); break;
    case kConstInt: ok = intIn(m, f.number, f.number); break;
  }
  return ok ? Error::None : Error::BadValue;
}

bool hasDot(const char* s, size_t n) { return std::memchr(s, '.', n) != nullptr; }

// Does member i have the path "key" (top level) or "object.key"?
bool memberIs(const JDoc& d, int i, const char* path) {
  const JMember& m = d.m[i];
  const char* dot = std::strchr(path, '.');
  if (dot == nullptr) return m.parent == -1 && !hasDot(m.key, m.keyLen) && eq(m.key, m.keyLen, path);
  if (m.parent < 0) return false;
  const JMember& p = d.m[m.parent];
  size_t al = static_cast<size_t>(dot - path);
  return p.keyLen == al && std::memcmp(p.key, path, al) == 0 && eq(m.key, m.keyLen, dot + 1);
}

const FieldSpec* specFor(const KindSpec& k, uint8_t mask, const JDoc& d, int i) {
  for (uint8_t f = 0; f < k.count; ++f) {
    if ((k.fields[f].variants & mask) != 0 && memberIs(d, i, k.fields[f].path)) return &k.fields[f];
  }
  return nullptr;
}

void setField(Parsed& out, const char* a, size_t al, const char* b = nullptr, size_t bl = 0) {
  size_t n = 0;
  for (size_t k = 0; k < al && n + 1 < kFieldMax; ++k) out.field[n++] = a[k];
  if (b != nullptr) {
    if (n + 1 < kFieldMax) out.field[n++] = '.';
    for (size_t k = 0; k < bl && n + 1 < kFieldMax; ++k) out.field[n++] = b[k];
  }
  out.field[n] = '\0';
}

Error fail(Parsed& out, Error e, const char* field) {
  out.error = e;
  setField(out, field, std::strlen(field));
  return e;
}

Error failMember(Parsed& out, Error e, int i) {
  const JMember& m = out.doc.m[i];
  out.error = e;
  if (m.parent >= 0) {
    const JMember& p = out.doc.m[m.parent];
    setField(out, p.key, p.keyLen, m.key, m.keyLen);
  } else {
    setField(out, m.key, m.keyLen);
  }
  return e;
}

bool topString(const Parsed& p, const char* key, const char* lit) {
  const char* s;
  size_t n;
  return p.getString(key, s, n) && eq(s, n, lit);
}

bool stateIn(const char* s, size_t n, const char* const* list) { return inList(s, n, list); }

const char* const kSelectedStates[] = {"initializing", "idle", "active", "unresolved", "degraded",
                                       "external_change", "exhausted", "protocol_error", nullptr};
const char* const kNoMarkStates[] = {"absent", "corrupt", "unreadable", "read_error", nullptr};
const char* const kAssocCore[] = {"assoc.node_generation", "assoc.generation_ordinal",
                                  "assoc.grant_rev", "assoc.baseline_id", nullptr};

// Cross-field rules (§4.5.1, §4.5.2, §4.2.3/§4.5.7, §4.5.8, §4.5.9), in the
// order of protocol.py. Returns the failing rule id or nullptr.
const char* rules(const Parsed& p, bool v1) {
  switch (p.kind) {
    case Kind::Hello: {
      const char* st = "";
      size_t sn = 0;
      p.getString("journal.state", st, sn);
      if ((p.find("cfg.node_generation") >= 0) != (p.find("cfg.config_version") >= 0))
        return "hello.cfg_pair";
      if (stateIn(st, sn, kSelectedStates)) {
        for (const char* const* c = kAssocCore; *c != nullptr; ++c) {
          if (p.find(*c) < 0) return "hello.assoc";
        }
      } else if (p.find("assoc") >= 0) {
        return "hello.assoc";
      }
      if ((p.find("running.app_sha256") >= 0) != (p.find("running.image_len") >= 0))
        return "hello.running_identity";
      bool mark = p.find("journal.op_seq_mark") >= 0;
      if (stateIn(st, sn, kNoMarkStates) && mark) return "hello.op_seq_mark";
      if ((stateIn(st, sn, kSelectedStates) || eq(st, sn, "conflict")) && !mark)
        return "hello.op_seq_mark";
      if ((p.find("journal.problem") >= 0) != eq(st, sn, "unresolved")) return "hello.problem";
      bool active = eq(st, sn, "active"), unresolved = eq(st, sn, "unresolved");
      if (v1 && !active && !unresolved && !eq(st, sn, "degraded")) return "hello.txn_state";
      if (!v1 && (active || unresolved)) return "hello.txn_state";
      if (v1) {
        const char* ph = "";
        size_t pn = 0;
        p.getString("journal.phase", ph, pn);
        bool phaseUnresolved = eq(ph, pn, "unresolved");
        if ((active && phaseUnresolved) || (unresolved && !phaseUnresolved)) return "hello.phase_state";
        int pending = p.find("journal.pending");
        if (eq(ph, pn, "admit_requested") && p.doc.m[pending].arrLen != 0) return "hello.pending_admit";
      }
      return nullptr;
    }
    case Kind::Grant: {
      uint64_t rev = 0;
      p.getUint("grant_rev", rev);
      if (topString(p, "registration", "unknown") && (rev != 0 || p.find("ota_v") >= 0))
        return "grant.unknown_stateless";
      return nullptr;
    }
    case Kind::Failed: {
      const char *ph = "", *rs = "";
      size_t pn = 0, rn = 0;
      p.getString("phase", ph, pn);
      p.getString("reason", rs, rn);
      const char* const* allowed = eq(ph, pn, "admission")  ? kReasonsAdmission
                                   : eq(ph, pn, "download") ? kReasonsDownload
                                   : eq(ph, pn, "verify")   ? kReasonsVerify
                                                            : kReasonsSwitch;
      if (!inList(rs, rn, allowed)) return "failed.reason_phase";
      uint64_t bytes;
      if (eq(ph, pn, "admission") && (!p.getUint("bytes", bytes) || bytes != 0))
        return "failed.admission_bytes";
      // verify and switch follow a complete download: bytes is the full size,
      // never unknown or 0. Equality to the bound size needs the operation.
      if ((eq(ph, pn, "verify") || eq(ph, pn, "switch")) && (!p.getUint("bytes", bytes) || bytes == 0))
        return "failed.image_bytes";
      return nullptr;
    }
    case Kind::Progress: {
      uint64_t bytes = 0, total = 0;
      p.getUint("bytes", bytes);
      p.getUint("total", total);
      return bytes > total ? "progress.bytes_total" : nullptr;
    }
    case Kind::OtaReceipt: {
      bool staged = topString(p, "disposition", "awaiting_predecessor");
      if (staged != v1) return "receipt.disposition";
      // need lists predecessors (§4.5.9): never the event itself or a later
      // one, so no staged receipt exists for event 1. Which are missing is the
      // ledger's business.
      if (v1) {
        uint64_t seq = 0;
        p.getUint("event_seq", seq);
        const JMember& need = p.doc.m[p.find("need")];
        for (uint8_t k = 0; k < need.arrLen; ++k) {
          if (need.arr[k] >= seq) return "receipt.need_predecessor";
        }
      }
      return nullptr;
    }
    default:
      return nullptr;
  }
}

const KindSpec* kindOf(Channel ch, const Parsed& p, const char*& disc) {
  const char* key = (ch == Channel::Hello || ch == Channel::Grant) ? "msg" : "cmd";
  if (ch == Channel::Status) {
    if (!topString(p, "cmd", "ota")) {
      disc = "cmd";
      return nullptr;
    }
    key = "status";
  }
  disc = key;
  const char* s;
  size_t n;
  if (!p.getString(key, s, n)) return nullptr;
  for (size_t k = 0; k < sizeof(kKinds) / sizeof(kKinds[0]); ++k) {
    if (kKinds[k].channel == ch && eq(s, n, kKinds[k].name)) return &kKinds[k];
  }
  return nullptr;
}

// true = variant V1 (txn, other, refused, post, staged)
bool variantIsV1(const Parsed& p) {
  switch (p.kind) {
    case Kind::Hello: {
      int j = p.find("journal");
      return j >= 0 && p.doc.m[j].type == JType::Object && p.find("journal.command_id") >= 0;
    }
    case Kind::Grant: return !topString(p, "registration", "active");
    case Kind::OtaAuthorize: return !topString(p, "decision", "authorized");
    case Kind::Failed: return !topString(p, "phase", "admission");
    case Kind::OtaReceipt: {
      int f = p.find("final");
      return !(f >= 0 && p.doc.m[f].type == JType::Bool && p.doc.m[f].flag);
    }
    default: return false;
  }
}

bool isObjectName(const KindSpec& k, const char* key, size_t n) {
  return k.kind == Kind::Hello && inList(key, n, kHelloObjects);
}

}  // namespace

// ---- public ------------------------------------------------------------------

size_t channelCap(Channel ch) { return ch == Channel::Hello ? 1536 : 768; }

const char* errorName(Error e) {
  switch (e) {
    case Error::None: return "ok";
    case Error::TooLarge: return "too_large";
    case Error::NonCanonical: return "noncanonical";
    case Error::UnknownMessage: return "unknown_message";
    case Error::UnknownField: return "unknown_field";
    case Error::MissingField: return "missing_field";
    case Error::WrongType: return "wrong_type";
    case Error::BadValue: return "bad_value";
    case Error::UnsupportedVersion: return "unsupported_version";
  }
  return "?";
}

const char* kindName(Kind k) {
  for (size_t i = 0; i < sizeof(kKinds) / sizeof(kKinds[0]); ++i) {
    if (kKinds[i].kind == k) return kKinds[i].name;
  }
  return "";
}

int Parsed::find(const char* path) const {
  for (int i = 0; i < doc.count; ++i) {
    if (memberIs(doc, i, path)) return i;
  }
  return -1;
}

bool Parsed::getString(const char* path, const char*& s, size_t& len) const {
  int i = find(path);
  if (i < 0 || doc.m[i].type != JType::String) return false;
  s = doc.m[i].str;
  len = doc.m[i].strLen;
  return true;
}

bool Parsed::getUint(const char* path, uint64_t& v) const {
  int i = find(path);
  if (i < 0 || doc.m[i].type != JType::Integer || doc.m[i].big) return false;
  v = doc.m[i].num;
  return true;
}

Error parse(Channel ch, const char* data, size_t len, Parsed& out) {
  out.error = Error::None;
  out.kind = Kind::None;
  out.variant = "";
  out.field[0] = '\0';
  out.doc.count = 0;
  out.doc.total = 0;
  if (len > channelCap(ch)) return fail(out, Error::TooLarge, "");
  if (!parseCanonical(data, len, out.doc)) return fail(out, Error::NonCanonical, "");
  // More members than JDoc stores: the discriminator may be among the dropped
  // ones, so refuse before looking for it. No v1 message comes close (JDoc).
  if (out.doc.total > out.doc.count) return fail(out, Error::UnknownField, "");

  const char* disc = "";
  const KindSpec* k = kindOf(ch, out, disc);
  if (k == nullptr) return fail(out, Error::UnknownMessage, disc);
  out.kind = k->kind;
  bool v1 = variantIsV1(out);
  out.variant = v1 ? k->v1 : k->v0;
  uint8_t mask = v1 ? V1 : V0;

  for (int i = 0; i < out.doc.count; ++i) {
    const JMember& m = out.doc.m[i];
    if (m.parent == -1 && m.type == JType::Object) {
      if (isObjectName(*k, m.key, m.keyLen)) {
        if (m.children == 0) return failMember(out, Error::BadValue, i);
        continue;  // its members follow
      }
      return failMember(out, specFor(*k, mask, out.doc, i) ? Error::WrongType : Error::UnknownField, i);
    }
    if (m.parent == -1 && isObjectName(*k, m.key, m.keyLen)) return failMember(out, Error::WrongType, i);
    const FieldSpec* f = specFor(*k, mask, out.doc, i);
    if (f == nullptr) return failMember(out, Error::UnknownField, i);
    Error e = checkValue(*f, m);
    if (e != Error::None) return failMember(out, e, i);
  }
  for (uint8_t f = 0; f < k->count; ++f) {
    const FieldSpec& s = k->fields[f];
    if ((s.variants & mask) != 0 && s.required && out.find(s.path) < 0)
      return fail(out, Error::MissingField, s.path);
  }
  const char* rule = rules(out, v1);
  if (rule != nullptr) return fail(out, Error::BadValue, rule);
  return Error::None;
}

// ---- fingerprint ---------------------------------------------------------------

namespace {

struct Text {
  char* p;
  size_t cap;
  size_t len;
  bool ok;
  void put(const char* s, size_t n) {
    if (!ok || cap - len < n) {
      ok = false;
      return;
    }
    std::memcpy(p + len, s, n);
    len += n;
  }
  void line(const char* s) {
    put(s, s != nullptr ? std::strlen(s) : 0);
    put("\n", 1);
    if (s == nullptr) ok = false;
  }
  void lineUint(uint32_t v) {
    char buf[10];
    size_t k = sizeof(buf);
    do {
      buf[--k] = static_cast<char>('0' + v % 10);
      v /= 10;
    } while (v != 0);
    put(buf + k, sizeof(buf) - k);
    put("\n", 1);
  }
};

}  // namespace

size_t fingerprintPreimage(const OtaBinding& b, char* out, size_t cap) {
  Text t = {out, cap, 0, true};
  t.line("NGOTA-FP1");
  t.line(b.command_id);
  t.line(b.node_generation);
  t.lineUint(b.op_seq);
  t.line(b.artifact_sha256);
  t.lineUint(b.size);
  t.put(kUrlPath, kUrlPathLen);  // url_path; the host is excluded
  if (b.artifact_sha256 != nullptr) t.put(b.artifact_sha256, std::strlen(b.artifact_sha256));
  t.line(".bin");
  t.line(b.target_version);
  t.line(b.target_build_hash);
  t.line(b.firmware_target);
  return t.ok ? t.len : 0;
}

bool fingerprint(const OtaBinding& b, char out[65]) {
  char pre[384];
  size_t n = fingerprintPreimage(b, pre, sizeof(pre));
  out[0] = '\0';
  if (n == 0) return false;
  sha256Hex(pre, n, out);
  return true;
}

bool verifyOtaFingerprint(const Parsed& p) {
  if (p.error != Error::None || p.kind != Kind::Ota) return false;
  // Copy each value into a NUL-terminated buffer; the domains bound them.
  char cmd[21], gen[37], art[65], ver[33], build[41], tgt[17], given[65];
  struct Item { const char* path; char* buf; size_t cap; } items[] = {
      {"command_id", cmd, sizeof(cmd)}, {"node_generation", gen, sizeof(gen)},
      {"artifact_sha256", art, sizeof(art)}, {"target_version", ver, sizeof(ver)},
      {"target_build_hash", build, sizeof(build)}, {"firmware_target", tgt, sizeof(tgt)},
      {"fingerprint", given, sizeof(given)},
  };
  for (size_t k = 0; k < sizeof(items) / sizeof(items[0]); ++k) {
    const char* s;
    size_t n;
    if (!p.getString(items[k].path, s, n) || n >= items[k].cap) return false;
    std::memcpy(items[k].buf, s, n);
    items[k].buf[n] = '\0';
  }
  uint64_t op_seq, size;
  if (!p.getUint("op_seq", op_seq) || !p.getUint("size", size)) return false;
  OtaBinding b = {cmd, gen, static_cast<uint32_t>(op_seq), art, static_cast<uint32_t>(size),
                  ver, build, tgt};
  char fp[65];
  return fingerprint(b, fp) && std::memcmp(fp, given, 65) == 0;
}

// ---- durable events ------------------------------------------------------------

namespace {

void addHead(MessageBuilder& m, const EventHead& h, const char* status, uint32_t event_seq) {
  m.addString("cmd", "ota");
  m.addString("status", status);
  m.addUint("ota_v", 1);
  m.addString("command_id", h.command_id);
  m.addString("node_generation", h.node_generation);
  m.addUint("op_seq", h.op_seq);
  if (h.admission_id != nullptr) m.addString("admission_id", h.admission_id);
  m.addUint("event_seq", event_seq);
  m.addString("boot_id", h.boot_id);
}

void addImage(MessageBuilder& m, const ImageIdentity& id) {
  m.addString("fw_version", id.fw_version);
  m.addString("fw_build_hash", id.fw_build_hash);
  m.addString("app_sha256", id.app_sha256);
  m.addUint("image_len", id.image_len);
}

size_t finishEvent(const MessageBuilder& m, Kind kind, char* out, size_t cap, Parsed& scratch) {
  size_t n = m.write(out, cap);
  if (n == 0) return 0;
  if (parse(Channel::Status, out, n, scratch) != Error::None || scratch.kind != kind) return 0;
  return n;
}

}  // namespace

size_t encodeAccepted(const EventHead& h, const char* admission_nonce, char* out, size_t cap,
                      Parsed& scratch) {
  MessageBuilder m;
  addHead(m, h, "accepted", 1);
  m.addString("admission_nonce", admission_nonce);
  return finishEvent(m, Kind::Accepted, out, cap, scratch);
}

size_t encodeInstalled(const EventHead& h, const char* slot, const ImageIdentity& target,
                       char* out, size_t cap, Parsed& scratch) {
  MessageBuilder m;
  addHead(m, h, "installed", 2);
  m.addString("slot", slot);
  addImage(m, target);
  return finishEvent(m, Kind::Installed, out, cap, scratch);
}

size_t encodeConfirmed(const EventHead& h, const char* reset_reason, const ImageIdentity& target,
                       char* out, size_t cap, Parsed& scratch) {
  MessageBuilder m;
  addHead(m, h, "confirmed", 3);
  m.addString("img_state", "valid");
  m.addString("reset_reason", reset_reason);
  addImage(m, target);
  return finishEvent(m, Kind::Confirmed, out, cap, scratch);
}

size_t encodeRolledBack(const EventHead& h, const char* reason, const char* dest_img_state,
                        const ImageIdentity& source, char* out, size_t cap, Parsed& scratch) {
  MessageBuilder m;
  addHead(m, h, "rolled_back", 3);
  m.addString("reason", reason);
  m.addString("dest_img_state", dest_img_state);
  addImage(m, source);
  return finishEvent(m, Kind::RolledBack, out, cap, scratch);
}

size_t encodeFailed(const EventHead& h, const char* phase, const char* reason, bool bytes_known,
                    uint32_t bytes, char* out, size_t cap, Parsed& scratch) {
  MessageBuilder m;
  addHead(m, h, "failed", 3);
  m.addString("phase", phase);
  m.addString("reason", reason);
  if (bytes_known) m.addUint("bytes", bytes);
  return finishEvent(m, Kind::Failed, out, cap, scratch);
}

namespace {

void addReplyHead(MessageBuilder& m, const ReplyHead& h, const char* status) {
  m.addString("cmd", "ota");
  m.addString("status", status);
  m.addUint("ota_v", 1);
  m.addString("command_id", h.command_id);
  m.addString("node_generation", h.node_generation);
  m.addUint("op_seq", h.op_seq);
}

}  // namespace

size_t encodeAdmissionRequest(const AdmissionRequest& r, char* out, size_t cap, Parsed& scratch) {
  MessageBuilder m;
  addReplyHead(m, r.op, "admission_request");
  m.addString("fingerprint", r.fingerprint);
  m.addString("boot_id", r.boot_id);
  m.addString("session_nonce", r.session_nonce);
  m.addString("admission_nonce", r.admission_nonce);
  m.addString("source_slot", r.source_slot);
  m.addString("source_app_sha256", r.source.app_sha256);
  m.addUint("source_image_len", r.source.image_len);
  m.addString("source_fw_version", r.source.fw_version);
  m.addString("source_fw_build_hash", r.source.fw_build_hash);
  m.addString("dest_slot", r.dest_slot);
  return finishEvent(m, Kind::AdmissionRequest, out, cap, scratch);
}

size_t encodeRejected(const ReplyHead& h, const char* reason, char* out, size_t cap, Parsed& scratch) {
  MessageBuilder m;
  addReplyHead(m, h, "rejected");
  m.addString("reason", reason);
  return finishEvent(m, Kind::Rejected, out, cap, scratch);
}

size_t encodeAlreadyCurrent(const ReplyHead& h, const ImageIdentity& running, char* out, size_t cap,
                            Parsed& scratch) {
  MessageBuilder m;
  addReplyHead(m, h, "already_current");
  addImage(m, running);
  return finishEvent(m, Kind::AlreadyCurrent, out, cap, scratch);
}

size_t encodeProgress(const ReplyHead& h, uint32_t bytes, uint32_t total, char* out, size_t cap,
                      Parsed& scratch) {
  MessageBuilder m;
  addReplyHead(m, h, "progress");
  m.addUint("bytes", bytes);
  m.addUint("total", total);
  return finishEvent(m, Kind::Progress, out, cap, scratch);
}

bool eventDigest(const char* data, size_t len, Parsed& scratch, char out[65]) {
  out[0] = '\0';
  if (parse(Channel::Status, data, len, scratch) != Error::None) return false;
  switch (scratch.kind) {
    case Kind::Accepted: case Kind::Installed: case Kind::Confirmed: case Kind::RolledBack:
    case Kind::Failed:
      sha256Hex(data, len, out);
      return true;
    default:
      return false;
  }
}

}  // namespace OtaProtocol
