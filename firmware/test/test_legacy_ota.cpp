// Host test: the H3-B `ota` answer (src/ota/legacy_ota.cpp, P2, §4.5.12):
// the exact rejected / protocol_unsupported bytes of the contract example,
// the identifier domains of §4.2.3 position by position, and the buffer
// bounds. Linked with legacy_ota.cpp alone: the answer depends on no
// session, journal, OTA core, executor or RNG code.
//
// The ArduinoJson branch the legacy handler runs (legacy_ota_json.h) is
// tested on the production MQTT path in test/test_mqtt_inbound.cpp.
//
// Run (from firmware/), or via scripts/ci/run-firmware-host-tests.sh:
//   g++ -std=c++17 -Wall -Wextra -I src test/test_legacy_ota.cpp
//       src/ota/legacy_ota.cpp -o /tmp/t && /tmp/t
//
// Exit status: 0 all checks passed, 1 a check failed, 2 the contract could
// not be read.
#include <cstdio>
#include <cstring>
#include <fstream>
#include <sstream>
#include <string>
#include <vector>

#include "ota/legacy_ota.h"

using OtaLegacy::kRejectionCap;
using OtaLegacy::kRejectionLen;

static int failures = 0;
static int checks = 0;

static void check(bool ok, const std::string& id, const std::string& what) {
  ++checks;
  if (!ok) {
    ++failures;
    if (failures <= 60) std::printf("FAIL %-44s %s\n", id.c_str(), what.c_str());
  }
}

static const std::string kId = "cmd_5a1b2c3d4e5f6071";
static const std::string kGen = "gen_7c2e9a41d05b38f6e1a2c3d4b5f60718";
static const std::string kGolden =
    "{\"cmd\":\"ota\",\"command_id\":\"cmd_5a1b2c3d4e5f6071\",\"status\":\"rejected\","
    "\"reason\":\"protocol_unsupported\",\"node_generation\":\"gen_7c2e9a41d05b38f6e1a2c3d4b5f60718\"}";

// The reply for (id, gen) as a string, or "" when there is none.
static std::string answer(const std::string& id, const std::string& gen) {
  char out[kRejectionCap];
  const size_t n = OtaLegacy::protocolUnsupported(id.data(), id.size(), gen.data(), gen.size(),
                                                  out, sizeof out);
  return n == 0 ? std::string() : std::string(out, n);
}

static std::string expected(const std::string& id, const std::string& gen) {
  return "{\"cmd\":\"ota\",\"command_id\":\"" + id +
         "\",\"status\":\"rejected\",\"reason\":\"protocol_unsupported\",\"node_generation\":\"" +
         gen + "\"}";
}

// The §4.5.12 example (<!-- legacy-example: ota/protocol_unsupported -->).
static bool contractExample(std::string& out) {
  std::ifstream f("../docs/OTA_F1_B0_GENERATION_JOURNAL_ARCHITECTURE.md");
  if (!f) return false;
  std::stringstream ss;
  ss << f.rdbuf();
  const std::string text = ss.str();
  const std::string marker = "<!-- legacy-example: ota/protocol_unsupported -->";
  size_t at = text.find(marker);
  if (at == std::string::npos || text.find(marker, at + 1) != std::string::npos) return false;
  at = text.find("```json\n", at);
  if (at == std::string::npos) return false;
  at = text.find('{', at);
  const size_t end = text.find('\n', at);
  if (at == std::string::npos || end == std::string::npos) return false;
  out = text.substr(at, end - at);
  return true;
}

// ---- the reply -------------------------------------------------------------------

static void testGolden(const std::string& doc) {
  check(answer(kId, kGen) == kGolden, "golden/bytes", "the exact H3-B rejected bytes");
  check(doc == kGolden, "golden/contract", "the §4.5.12 example, byte for byte");
  check(kGolden.size() == kRejectionLen && kRejectionCap == kRejectionLen + 1 && kRejectionLen == 158,
        "golden/length", "158 bytes plus the NUL");
  for (const char* banned : {"ota_v", "op_seq", "session", "journal", "boot_id", "app_sha256",
                             "fingerprint", "admission", "state", "fw_"}) {
    check(kGolden.find(banned) == std::string::npos, std::string("golden/no_") + banned,
          "carries nothing but the echo, cmd, status and reason");
  }
  // Exactly five members: cmd, command_id, status, reason, node_generation.
  size_t colons = 0;
  for (char c : kGolden) colons += c == ':';
  check(colons == 5, "golden/members", "five members");
}

static void testEcho() {
  const std::vector<std::pair<std::string, std::string>> ids = {
      {"cmd_0000000000000001", "gen_00000000000000000000000000000001"},
      {"cmd_1000000000000000", "gen_10000000000000000000000000000000"},
      {"cmd_ffffffffffffffff", "gen_ffffffffffffffffffffffffffffffff"},
      {"cmd_0123456789abcdef", "gen_0123456789abcdef0123456789abcdef"},
      {"cmd_fedcba9876543210", "gen_aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaab"},
  };
  int n = 0;
  for (const auto& p : ids) {
    const std::string id = "echo/" + std::to_string(n++);
    const std::string got = answer(p.first, p.second);
    check(got == expected(p.first, p.second), id, "echoes both identifiers exactly");
    check(got.size() == kRejectionLen, id + "/len", "every reply is 158 bytes");
    check(OtaLegacy::cmdId(p.first.data(), p.first.size()) &&
              OtaLegacy::genId(p.second.data(), p.second.size()),
          id + "/domain", "both in their domain");
  }
}

// ---- the identifier domains (§4.2.3) ---------------------------------------------

// Every way `good` can leave its domain: each length but its own, each
// prefix byte, each hex position with every character but lowercase hex,
// and all zero. None is answered, in either slot.
static void testDomain(const std::string& good, bool isCmd) {
  const std::string what = isCmd ? "cmd_id" : "gen_id";
  auto inDomain = [&](const std::string& s) {
    return isCmd ? OtaLegacy::cmdId(s.data(), s.size()) : OtaLegacy::genId(s.data(), s.size());
  };
  auto refused = [&](const std::string& s, const std::string& id) {
    check(!inDomain(s), id + "/domain", what + " refuses it");
    const std::string got = isCmd ? answer(s, kGen) : answer(kId, s);
    check(got.empty(), id + "/silent", "no reply");
  };
  check(inDomain(good), what + "/good", "the reference is in the domain");
  check(!(isCmd ? OtaLegacy::cmdId(nullptr, 0) : OtaLegacy::genId(nullptr, 0)), what + "/null",
        "a missing identifier is refused");
  check((isCmd ? answer(std::string(), kGen) : answer(kId, std::string())).empty(),
        what + "/missing", "no reply without the identifier");

  for (size_t len = 0; len <= good.size() + 2; len++) {
    if (len == good.size()) continue;
    std::string s = good.substr(0, len < good.size() ? len : good.size());
    while (s.size() < len) s += 'a';
    refused(s, what + "/len" + std::to_string(len));
  }
  const std::string otherPrefix = isCmd ? "gen_" : "cmd_";
  refused(otherPrefix + good.substr(4), what + "/other_prefix");
  for (size_t i = 0; i < 4; i++) {
    for (char c : {'X', 'C', 'G', '-', '\0', '"'}) {
      std::string s = good;
      if (s[i] == c) continue;
      s[i] = c;
      refused(s, what + "/prefix" + std::to_string(i) + "_" + std::to_string(int(c)));
    }
  }
  const std::string bad = std::string("ABCDEFGgxz:/`@ \t\"\\{}\0", 21) + "\x7f\x80\xff";
  for (size_t i = 4; i < good.size(); i++) {
    for (char c : bad) {
      std::string s = good;
      s[i] = c;
      refused(s, what + "/hex" + std::to_string(i) + "_" + std::to_string(int((unsigned char)c)));
    }
    for (char c : std::string("0123456789abcdef")) {
      std::string s = good;
      s[i] = c;
      check(inDomain(s), what + "/hexok" + std::to_string(i), "lowercase hex is accepted");
    }
  }
  // §4.2.3 "not all 0" (and §4.2.2 sentinels): all zero is outside the
  // domain; one non-zero digit anywhere is inside.
  std::string zero = good.substr(0, 4) + std::string(good.size() - 4, '0');
  refused(zero, what + "/all_zero");
  for (size_t i = 4; i < good.size(); i++) {
    std::string s = zero;
    s[i] = '1';
    check(inDomain(s), what + "/one_nonzero" + std::to_string(i), "one non-zero digit suffices");
  }
  // A valid identifier followed by more bytes (as a NUL-terminated reader
  // would cut it) is the wrong length.
  refused(good + std::string(1, '\0'), what + "/trailing_nul");
  refused(good + "0", what + "/trailing_digit");
}

static void testSwapped() {
  check(answer(kGen, kId).empty(), "swapped", "each identifier only in its own slot");
  check(answer(kId, kId).empty() && answer(kGen, kGen).empty(), "same_twice", "no reply");
}

// ---- buffer bounds ----------------------------------------------------------------

static void testBounds() {
  const unsigned char kFill = 0xA5;
  for (size_t cap = 0; cap <= kRejectionCap + 2; cap++) {
    const std::string id = "cap/" + std::to_string(cap);
    // Exactly `cap` bytes on the heap (ASan sees any write past it), plus a
    // guard copy to see that nothing is written on refusal.
    std::vector<char> buf(cap + 8, char(kFill));
    char* out = cap == 0 ? nullptr : new char[cap];
    if (out) std::memset(out, kFill, cap);
    const size_t n = OtaLegacy::protocolUnsupported(kId.data(), kId.size(), kGen.data(), kGen.size(),
                                                    out, cap);
    const bool fits = cap >= kRejectionCap;
    check(n == (fits ? kRejectionLen : 0), id + "/result", fits ? "written" : "refused");
    if (fits) {
      check(std::string(out, n) == kGolden && out[n] == '\0', id + "/bytes", "the reply and its NUL");
      bool guard = true;
      for (size_t i = kRejectionCap; i < cap; i++) guard = guard && (unsigned char)out[i] == kFill;
      check(guard, id + "/guard", "nothing past the NUL");
    } else if (out) {
      bool untouched = true;
      for (size_t i = 0; i < cap; i++) untouched = untouched && (unsigned char)out[i] == kFill;
      check(untouched, id + "/untouched", "a refusal writes nothing");
    }
    delete[] out;
  }
  check(OtaLegacy::protocolUnsupported(kId.data(), kId.size(), kGen.data(), kGen.size(), nullptr,
                                       kRejectionCap) == 0,
        "cap/null_out", "no buffer, no reply");
  // A refused identifier leaves a large buffer untouched, too.
  char out[kRejectionCap + 16];
  std::memset(out, kFill, sizeof out);
  const std::string zero = "cmd_0000000000000000";
  check(OtaLegacy::protocolUnsupported(zero.data(), zero.size(), kGen.data(), kGen.size(), out,
                                       sizeof out) == 0,
        "cap/refused_id", "refused");
  bool untouched = true;
  for (char c : out) untouched = untouched && (unsigned char)c == kFill;
  check(untouched, "cap/refused_untouched", "a refused identifier writes nothing");
}

int main() {
  std::string doc;
  if (!contractExample(doc)) {
    std::printf("cannot read the §4.5.12 example from ../docs (run from firmware/)\n");
    return 2;
  }
  testGolden(doc);
  testEcho();
  testDomain(kId, true);
  testDomain(kGen, false);
  testSwapped();
  testBounds();
  std::printf("%d checks, %d failures\n", checks, failures);
  if (failures == 0) std::printf("ALL TESTS PASSED (0 failures)\n");
  return failures == 0 ? 0 : 1;
}
