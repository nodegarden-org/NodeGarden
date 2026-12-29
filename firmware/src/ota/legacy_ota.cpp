#include "legacy_ota.h"

#include <cstring>

namespace OtaLegacy {

namespace {

// The reply around the two identifiers (sizeof - 1: without the NUL).
const char kHead[] = "{\"cmd\":\"ota\",\"command_id\":\"";
const char kMid[] = "\",\"status\":\"rejected\",\"reason\":\"protocol_unsupported\",\"node_generation\":\"";
const char kTail[] = "\"}";
const size_t kCmdIdLen = 4 + 16;
const size_t kGenIdLen = 4 + 32;

static_assert(sizeof kHead - 1 + kCmdIdLen + sizeof kMid - 1 + kGenIdLen + sizeof kTail - 1 ==
                  kRejectionLen,
              "kRejectionLen is the length of every reply");

// `prefix` + exactly `n` lowercase hex digits, not all '0'.
bool prefixedHex(const char* s, size_t len, const char* prefix, size_t n) {
  if (s == nullptr || len != 4 + n || std::memcmp(s, prefix, 4) != 0) return false;
  bool nonZero = false;
  for (size_t i = 4; i < len; i++) {
    const char c = s[i];
    if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f'))) return false;
    if (c != '0') nonZero = true;
  }
  return nonZero;
}

char* put(char* p, const char* s, size_t n) {
  std::memcpy(p, s, n);
  return p + n;
}

}  // namespace

bool cmdId(const char* s, size_t len) { return prefixedHex(s, len, "cmd_", 16); }
bool genId(const char* s, size_t len) { return prefixedHex(s, len, "gen_", 32); }

size_t protocolUnsupported(const char* command_id, size_t command_id_len,
                           const char* node_generation, size_t node_generation_len,
                           char* out, size_t cap) {
  if (out == nullptr || cap < kRejectionCap || !cmdId(command_id, command_id_len) ||
      !genId(node_generation, node_generation_len)) {
    return 0;
  }
  char* p = out;
  p = put(p, kHead, sizeof kHead - 1);
  p = put(p, command_id, kCmdIdLen);
  p = put(p, kMid, sizeof kMid - 1);
  p = put(p, node_generation, kGenIdLen);
  p = put(p, kTail, sizeof kTail - 1);
  *p = '\0';
  return kRejectionLen;
}

}  // namespace OtaLegacy
