// Host test: the firmware OTA protocol v1 codec against the shared golden
// vectors (test/vectors/ota_protocol_v1.txt), the same file the Hub codec is
// tested with (hub/tests/test_ota_protocol_v1.py).
//
// Run (from firmware/), or via scripts/ci/run-firmware-host-tests.sh:
//   g++ -std=c++17 -Wall -Wextra -I src test/test_ota_protocol.cpp
//       src/ota/protocol_v1.cpp src/ota/canonical_json.cpp src/ota/sha256.cpp
//       -o /tmp/t && /tmp/t
//
// Checks, per vector: the verdict and refused field; documented sizes; that
// MessageBuilder rebuilds every valid message byte for byte from its members
// added in reverse order; durable-event digests, and that eventDigest refuses
// every other valid message (a vector has a digest iff it is a durable event;
// the Hub test checks that against the payload); the ota fingerprint verdict.
// Then the fingerprint and SHA-256 known answers, and the event encoders fed
// with facts written here by hand from the contract's examples (§4.5.7), so
// the encoders are checked against bytes they did not produce.
//
// Exit status: 0 all checks passed, 1 a check failed, 2 the vectors could not
// be read (ota_protocol_mutations.py counts only 1 as a detected mutant).
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <map>
#include <string>
#include <vector>

#include "ota/protocol_v1.h"
#include "ota/sha256.h"

using namespace OtaProtocol;

static int failures = 0;
static int checks = 0;

static void check(bool ok, const std::string& id, const std::string& what) {
  ++checks;
  if (!ok) {
    ++failures;
    std::printf("FAIL %-50s %s\n", id.c_str(), what.c_str());
  }
}

typedef std::map<std::string, std::string> Vector;

static std::vector<Vector> loadVectors(const char* path) {
  std::vector<Vector> out;
  FILE* f = std::fopen(path, "rb");
  if (f == nullptr) {
    std::printf("cannot open %s\n", path);
    std::exit(2);
  }
  static char line[8192];
  while (std::fgets(line, sizeof(line), f) != nullptr) {
    size_t n = std::strlen(line);
    if (n > 0 && line[n - 1] == '\n') line[--n] = '\0';
    if (n == 0 || line[0] == '#') continue;
    if (line[0] == '[') {
      Vector v;
      v["id"] = std::string(line + 1, n - 2);
      out.push_back(v);
      continue;
    }
    const char* eqs = std::strchr(line, '=');
    if (eqs == nullptr || out.empty()) {
      std::printf("bad vector line: %s\n", line);
      std::exit(2);
    }
    std::string key(line, static_cast<size_t>(eqs - line));
    while (!key.empty() && key.back() == ' ') key.pop_back();
    const char* value = eqs + 1;
    if (*value == ' ') ++value;
    out.back()[key] = value;
  }
  std::fclose(f);
  return out;
}

static std::string fromHex(const std::string& h) {
  std::string out;
  for (size_t i = 0; i + 1 < h.size(); i += 2) out.push_back(static_cast<char>(std::strtol(h.substr(i, 2).c_str(), nullptr, 16)));
  return out;
}

static std::string payloadOf(const Vector& v) {
  auto p = v.find("payload");
  return p != v.end() ? p->second : fromHex(v.at("payload_hex"));
}

static bool channelOf(const std::string& name, Channel& ch) {
  if (name == "hello") ch = Channel::Hello;
  else if (name == "grant") ch = Channel::Grant;
  else if (name == "cmd") ch = Channel::Cmd;
  else if (name == "status") ch = Channel::Status;
  else return false;
  return true;
}

static Parsed parsed;   // large; static to keep it off the stack
static Parsed scratch;

// Rebuilds a parsed message with MessageBuilder, members added in reverse
// document order, so the writer must do its own sorting and nesting.
static std::string rebuild(const Parsed& p) {
  static char paths[kMaxMembers][kFieldMax * 2];
  MessageBuilder b;
  for (int i = p.doc.count - 1; i >= 0; --i) {
    const JMember& m = p.doc.m[i];
    if (m.type == JType::Object) continue;
    std::string path(m.key, m.keyLen);
    if (m.parent >= 0) path = std::string(p.doc.m[m.parent].key, p.doc.m[m.parent].keyLen) + "." + path;
    std::snprintf(paths[i], sizeof(paths[i]), "%s", path.c_str());
    switch (m.type) {
      case JType::String: b.addString(paths[i], m.str, m.strLen); break;
      case JType::Integer: b.addUint(paths[i], m.num); break;
      case JType::Bool: b.addBool(paths[i], m.flag); break;
      case JType::Array: b.addUintArray(paths[i], m.arr, m.arrLen); break;
      case JType::Object: break;
    }
  }
  static char out[2048];
  size_t n = b.write(out, sizeof(out));
  return std::string(out, n);
}

static void messageVector(const Vector& v) {
  const std::string& id = v.at("id");
  Channel ch = Channel::Hello;
  if (!channelOf(v.at("channel"), ch)) {
    check(false, id, "unknown channel");
    return;
  }
  std::string data = payloadOf(v);
  Error e = parse(ch, data.data(), data.size(), parsed);
  std::string got = errorName(e);
  check(got == v.at("expect"), id, "verdict " + got + "/" + parsed.field + ", expected " + v.at("expect"));
  if (got == v.at("expect") && v.count("field")) {
    check(v.at("field") == parsed.field, id, std::string("field ") + parsed.field + ", expected " + v.at("field"));
  }
  for (const char* key : {"doc_size", "size"}) {
    if (v.count(key)) check(data.size() == std::stoul(v.at(key)), id, std::string(key) + " differs");
  }
  if (e == Error::None) check(rebuild(parsed) == data, id, "MessageBuilder does not reproduce the bytes");
  if (v.count("digest")) {
    char digest[65];
    check(eventDigest(data.data(), data.size(), scratch, digest) && v.at("digest") == digest, id, "event digest differs");
  } else if (e == Error::None) {
    char digest[65] = "x";
    check(!eventDigest(data.data(), data.size(), scratch, digest) && digest[0] == '\0', id,
          "eventDigest accepted a message that is not a durable event");
  }
  if (v.count("fingerprint_valid")) {
    parse(ch, data.data(), data.size(), parsed);
    check(verifyOtaFingerprint(parsed) == (v.at("fingerprint_valid") == "true"), id, "fingerprint verdict differs");
  }
}

static void fingerprintVector(const Vector& v) {
  OtaBinding b = {v.at("command_id").c_str(), v.at("node_generation").c_str(),
                  static_cast<uint32_t>(std::stoul(v.at("op_seq"))), v.at("artifact_sha256").c_str(),
                  static_cast<uint32_t>(std::stoul(v.at("size"))), v.at("target_version").c_str(),
                  v.at("target_build_hash").c_str(), v.at("firmware_target").c_str()};
  char pre[512];
  size_t n = fingerprintPreimage(b, pre, sizeof(pre));
  check(std::string(pre, n) == fromHex(v.at("preimage_hex")), v.at("id"), "preimage differs");
  char fp[65];
  check(fingerprint(b, fp) && v.at("expect") == fp, v.at("id"), "fingerprint differs");
}

static void sha256Vector(const Vector& v) {
  Sha256 s;
  const std::string& msg = v.at("message");
  unsigned long repeat = std::stoul(v.at("repeat"));
  for (unsigned long i = 0; i < repeat; ++i) s.update(msg.data(), msg.size());
  char hex[65];
  s.finishHex(hex);
  check(v.at("expect") == hex, v.at("id"), "sha256 differs");
}

static const Vector* byId(const std::vector<Vector>& all, const char* id) {
  for (const Vector& v : all) {
    if (v.at("id") == id) return &v;
  }
  return nullptr;
}

// Facts typed from the contract's examples (§4.5.7); the vectors hold the
// expected bytes and digests.
static void encoderChecks(const std::vector<Vector>& all) {
  static char out[768];
  const EventHead head = {"cmd_5a1b2c3d4e5f6071", "gen_7c2e9a41d05b38f6e1a2c3d4b5f60718", 5,
                          "adm_3e5f7a9b1c2d4e6f8091a2b3c4d5e6f7", "9f2c4e1a7b3d5f6081a2b3c4d5e6f708"};
  const ImageIdentity target = {"0.2.0", "4be1c7d",
                                "6f0c2a7d9e1b4c3a8d5f6e7a0b1c2d3e4f5a6b7c8d9e0f1a2b3c4d5e6f708192", 1084704};
  const ImageIdentity source = {"0.1.0", "859c94d",
                                "a937489aaf4a0e39cf85ed00e159f8a6534aa3eeeb977bb36bcec6945c5ad08b", 1055952};
  EventHead confirmedHead = head;
  confirmedHead.boot_id = "41d7a9c3e5b2f8060a1b2c3d4e5f6071";
  EventHead rolledHead = head;
  rolledHead.boot_id = "c8e1f20a9b7d35460f1e2d3c4b5a6978";
  EventHead admissionHead = head;
  admissionHead.admission_id = nullptr;

  const char* const ids[] = {"doc.accepted.all", "doc.installed.all", "doc.confirmed.all",
                             "doc.rolled_back.all", "doc.failed.post", "doc.failed.admission"};
  for (int k = 0; k < 6; ++k) {
    size_t n = 0;  // each encoder writes into `out`; compare right after the call
    switch (k) {
      case 0: n = encodeAccepted(head, "0a9b8c7d6e5f40312a3b4c5d6e7f8091", out, sizeof(out), scratch); break;
      case 1: n = encodeInstalled(head, "ota_1", target, out, sizeof(out), scratch); break;
      case 2: n = encodeConfirmed(confirmedHead, "sw", target, out, sizeof(out), scratch); break;
      case 3: n = encodeRolledBack(rolledHead, "trial_reset", "aborted", source, out, sizeof(out), scratch); break;
      case 4: n = encodeFailed(head, "verify", "checksum_mismatch", true, 1084704, out, sizeof(out), scratch); break;
      case 5: n = encodeFailed(admissionHead, "admission", "not_authorized", true, 0, out, sizeof(out), scratch); break;
    }
    const Vector* v = byId(all, ids[k]);
    check(v != nullptr, ids[k], "vector missing");
    if (v == nullptr) continue;
    check(std::string(out, n) == v->at("payload"), ids[k], "encoder bytes differ from the vector");
    char digest[65];
    check(eventDigest(out, n, scratch, digest) && v->at("digest") == digest, ids[k], "encoder digest differs");
  }
  // Two digests the contract itself states (§4.5.9 receipt examples).
  char digest[65];
  size_t n = encodeInstalled(head, "ota_1", target, out, sizeof(out), scratch);
  check(eventDigest(out, n, scratch, digest) &&
            std::strcmp(digest, "f54e90036210adc0aa4ac529f60fc1e79c0131f0ef3f2829e3d3299a11f1d34c") == 0,
        "contract.installed_digest", "differs from s.4.5.9");
  n = encodeConfirmed(confirmedHead, "sw", target, out, sizeof(out), scratch);
  check(eventDigest(out, n, scratch, digest) &&
            std::strcmp(digest, "46eea2f8c8a20cabbe9cb392996b89df196cb3d33f50a9618020fd075c699537") == 0,
        "contract.confirmed_digest", "differs from s.4.5.9");

  // Invalid facts are refused, not encoded.
  EventHead zeroBoot = head;
  zeroBoot.boot_id = "00000000000000000000000000000000";
  check(encodeAccepted(zeroBoot, "0a9b8c7d6e5f40312a3b4c5d6e7f8091", out, sizeof(out), scratch) == 0,
        "encoder.zero_boot_id", "encoded");
  check(encodeFailed(head, "verify", "http_error", true, 1, out, sizeof(out), scratch) == 0,
        "encoder.reason_wrong_phase", "encoded");
  check(encodeFailed(head, "admission", "not_authorized", true, 0, out, sizeof(out), scratch) == 0,
        "encoder.admission_with_admission_id", "encoded");
  check(encodeFailed(admissionHead, "admission", "not_authorized", false, 0, out, sizeof(out), scratch) == 0,
        "encoder.admission_without_bytes", "encoded");
  check(encodeConfirmed(confirmedHead, "sw", target, out, 100, scratch) == 0, "encoder.buffer_too_small", "encoded");
  // bytes by phase (s.4.5.7): verify and switch need a positive count;
  // download may omit it or report 0.
  for (const char* phase : {"verify", "switch"}) {
    const char* reason = phase[0] == 'v' ? "checksum_mismatch" : "switch_rejected";
    check(encodeFailed(head, phase, reason, false, 0, out, sizeof(out), scratch) == 0,
          std::string("encoder.") + phase + "_without_bytes", "encoded");
    check(encodeFailed(head, phase, reason, true, 0, out, sizeof(out), scratch) == 0,
          std::string("encoder.") + phase + "_zero_bytes", "encoded");
    check(encodeFailed(head, phase, reason, true, 1, out, sizeof(out), scratch) > 0,
          std::string("encoder.") + phase + "_one_byte", "refused");
  }
  check(encodeFailed(head, "download", "interrupted", false, 0, out, sizeof(out), scratch) > 0,
        "encoder.download_without_bytes", "refused");
  check(encodeFailed(head, "download", "http_error", true, 0, out, sizeof(out), scratch) > 0,
        "encoder.download_zero_bytes", "refused");
  check(encodeRolledBack(rolledHead, "trial_reset", "aborted", source, out, sizeof(out), scratch) > 0 &&
            !eventDigest(out, 10, scratch, digest) && digest[0] == '\0',
        "digest.truncated_event", "accepted");
  // The valid messages of the status channel that are not durable events
  // (s.4.5.7) have no payload_sha256.
  for (const char* id : {"doc.progress.all", "doc.rejected.all", "doc.admission_request.all",
                         "doc.already_current.all"}) {
    const Vector* v = byId(all, id);
    check(v != nullptr, id, "vector missing");
    if (v == nullptr) continue;
    const std::string& data = v->at("payload");
    std::strcpy(digest, "x");
    check(parse(Channel::Status, data.data(), data.size(), scratch) == Error::None, id, "not a valid status message");
    check(!eventDigest(data.data(), data.size(), scratch, digest) && digest[0] == '\0', id,
          "eventDigest accepted a non-event");
  }

  // The fingerprint stated in the contract (§4.5.4).
  OtaBinding b = {"cmd_5a1b2c3d4e5f6071", "gen_7c2e9a41d05b38f6e1a2c3d4b5f60718", 5,
                  "6f0c2a7d9e1b4c3a8d5f6e7a0b1c2d3e4f5a6b7c8d9e0f1a2b3c4d5e6f708192", 1084704,
                  "0.2.0", "4be1c7d", "esp32"};
  char fp[65];
  check(fingerprint(b, fp) && std::strcmp(fp, "63f63d93b6ffc225789630a1aba7fc295fc59784a611f0b208417cde09f3f72e") == 0,
        "contract.fingerprint", "differs from s.4.5.4");
}

// Random edits of valid messages must never crash or read out of bounds; the
// result only has to be some verdict.
static void mutationFuzz(const std::vector<Vector>& all) {
  std::vector<std::string> seeds;
  for (const Vector& v : all) {
    if (v.count("expect") && v.at("expect") == "ok") seeds.push_back(payloadOf(v));
  }
  uint32_t x = 20261102u;
  auto rnd = [&x]() {
    x ^= x << 13;
    x ^= x >> 17;
    x ^= x << 5;
    return x;
  };
  const char alphabet[] = "{}[]\",:0123456789az\\ -.";
  const Channel channels[] = {Channel::Hello, Channel::Grant, Channel::Cmd, Channel::Status};
  for (int round = 0; round < 3000; ++round) {
    std::string d = seeds[rnd() % seeds.size()];
    int edits = 1 + static_cast<int>(rnd() % 4);
    for (int k = 0; k < edits; ++k) {
      size_t pos = rnd() % (d.size() + 1);
      switch (rnd() % 3) {
        case 0: if (pos < d.size()) d[pos] = static_cast<char>(rnd() & 0xFF); break;
        case 1: d.insert(pos, 1, alphabet[rnd() % (sizeof(alphabet) - 1)]); break;
        default: if (pos < d.size()) d.erase(pos, 1); break;
      }
    }
    for (Channel ch : channels) {
      // Exact-size heap copy so a sanitizer build catches any overread.
      std::vector<char> buf(d.begin(), d.end());
      parse(ch, buf.data(), buf.size(), parsed);
    }
  }
  check(true, "fuzz", "");
}

int main(int argc, char** argv) {
  const char* path = argc > 1 ? argv[1] : "test/vectors/ota_protocol_v1.txt";
  std::vector<Vector> all = loadVectors(path);
  int messages = 0, fps = 0, shas = 0;
  for (const Vector& v : all) {
    std::string type = v.count("type") ? v.at("type") : "message";
    if (type == "message") {
      messageVector(v);
      ++messages;
    } else if (type == "fingerprint") {
      fingerprintVector(v);
      ++fps;
    } else if (type == "sha256") {
      sha256Vector(v);
      ++shas;
    } else {
      check(false, v.at("id"), "unknown vector type");
    }
  }
  check(messages >= 250 && fps == 3 && shas == 4, "vectors", "unexpected vector counts");
  encoderChecks(all);
  mutationFuzz(all);
  std::printf("ota protocol v1: %d message, %d fingerprint, %d sha256 vectors; %d checks, %d failed\n",
              messages, fps, shas, checks, failures);
  return failures == 0 ? 0 : 1;
}
