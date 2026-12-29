// Host test: the production inbound MQTT path, src/net/mqtt_client.cpp itself,
// compiled against an offline espMqttClient (test/shim/espMqttClient.h) that
// calls the registered message callback the way the library's parser does.
//
//  * OTA-marked payloads that ArduinoJson (the legacy parser) would read as an
//    actionable legacy command - through escapes, duplicate keys or quoting the
//    routing could misread - never reach the legacy handler, on the
//    provisioned and on the unprovisioned cmd topic. Each probe is first shown
//    to be actionable with the real ArduinoJson and ConfigValidate::validate,
//    so a probe can not pass by being harmless.
//  * A complete v1 message is validated by the v1 codec in the production
//    sink (cap, canonical form, schema, grant node_id); neither a valid nor an
//    invalid one reaches the legacy handler or publishes anything.
//  * Ordinary legacy commands still reach the legacy handler, byte for byte.
//  * An H3-B `ota` (no ota_v) reaches the legacy handler, whose `ota` branch
//    (OtaLegacy::reply, legacy_ota_json.h, over the same ArduinoJson parse)
//    answers rejected / protocol_unsupported only on the provisioned cmd
//    topic with both identifiers valid (§4.5.12, P2); nothing else does.
//  * Step 2 ingress (ota/ota_ingress.h): every V1-routed message, and only
//    those, reaches the v1 owner exactly once - whole, at every split, in
//    1-byte fragments - with the exact bytes and the codec's verdict, failed
//    or not; nested sink callbacks during the owner call are dropped and
//    counted before they can rewrite NodeGarden's own scratch (reassembly
//    buffer, s_v1); the production owner (sessionOwner) publishes nothing
//    and, without a live session here, changes nothing. The shim delivers from caller-owned buffers, so this does not
//    show that pumping the real library from an owner is safe: it is not
//    (it reuses the library's receive/topic storage first), and the owner
//    contract forbids it (ota_ingress.h, "Lifetime").
//
// The legacy handler and the v1 owner are spies: no NVS write, ack, reboot or
// OTA core call happens here.
//
// Run (from firmware/), or via scripts/ci/run-firmware-host-tests.sh:
//   g++ -std=c++17 -Wall -Wextra -I test/shim -I include -I src -I <ArduinoJson/src>
//       test/test_mqtt_inbound.cpp src/net/mqtt_reassembly.cpp src/ota/ota_inbound.cpp
//       src/ota/legacy_ota.cpp src/ota/protocol_v1.cpp src/ota/canonical_json.cpp src/ota/sha256.cpp
//       src/config/config_validate.cpp src/core/board_profile.cpp -o /tmp/t && /tmp/t
//
// Exit status: 0 all checks passed, 1 a check failed, 2 the vectors could not
// be read.
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <map>
#include <string>
#include <vector>

#include <ArduinoJson.h>

// The real translation unit, so its private state (s_mqtt, s_v1) is visible.
#include "net/mqtt_client.cpp"

#include "config/config_validate.h"
#include "ota/legacy_ota_json.h"

namespace Diagnostics {
void onMqttConnect() {}
}  // namespace Diagnostics

// No Wi-Fi here: no link loss is ever reported (test_mqtt_session_control).
namespace WifiManager {
uint32_t lossCount() { return 0; }
}  // namespace WifiManager

// No RF here: every connection stays without a session (DISCONNECTED). The
// lifecycle itself is test_mqtt_session_link's.
namespace OtaSession {
struct NoRf : IdSource {
  bool rfBacked() override { return false; }
  void fill(uint8_t*, size_t) override { std::abort(); }
};
IdSource& hardwareIdSource() {
  static NoRf s;
  return s;
}
}  // namespace OtaSession

static int failures = 0;
static int checks = 0;

static void check(bool ok, const std::string& id, const std::string& what) {
  ++checks;
  if (!ok) {
    ++failures;
    if (failures <= 60) std::printf("FAIL %-44s %s\n", id.c_str(), what.c_str());
  }
}

using OtaProtocol::Error;

static const char* kSelf = "3c71bf";
static const std::string kCmd = "nodegarden/3c71bf/cmd";
static const std::string kUnprov = "nodegarden/unprovisioned/3c71bf/cmd";
static const std::string kGrant = "nodegarden/session/3c71bf/grant";

static const uint8_t* bytes(const std::string& s) {
  return reinterpret_cast<const uint8_t*>(s.data());
}

// ---- the legacy handler (spy) and the codec's scratch --------------------------

static std::vector<std::string> s_legacy;  // payloads the legacy handler received
static std::vector<std::string> s_legacyTopics;  // and their topics

static void legacySpy(const String& topic, const String& payload) {
  s_legacy.push_back(payload);
  s_legacyTopics.push_back(topic);
}

const Error kNotRun = static_cast<Error>(0xEE);

// ---- the v1 owner (spy) ----------------------------------------------------------

// The sink's codec result as text: every member's key and string slice, read
// through the pointers, so a rewritten buffer or Parsed shows as a change.
static std::string render(const OtaProtocol::Parsed& p) {
  std::string r = std::to_string(static_cast<int>(p.error)) + "/" +
                  std::to_string(static_cast<int>(p.kind)) + "/" + p.field + "/" +
                  std::to_string(p.doc.count);
  for (uint16_t i = 0; i < p.doc.count && i < OtaProtocol::kMaxMembers; i++) {
    const OtaProtocol::JMember& m = p.doc.m[i];
    r += "|" + std::string(m.key, m.keyLen);
    if (m.type == OtaProtocol::JType::String) r += "=" + std::string(m.str, m.strLen);
  }
  return r;
}

static bool within(const char* s, size_t n, const uint8_t* data, size_t len) {
  const char* b = reinterpret_cast<const char*>(data);
  return s >= b && n <= len && static_cast<size_t>(s - b) <= len - n;
}

struct Owned {
  OtaProtocol::Channel channel;
  std::string topic, bytes;
  Error error;
  OtaProtocol::Kind kind;
  std::string field;
  std::string parsed;  // render(*m.parsed) on entry
  bool consistent;     // see ownerSpy
  bool stable;         // nothing it was handed changed during s_duringOwner
};
static std::vector<Owned> s_owned;
static void (*s_duringOwner)() = nullptr;  // runs inside the owner call
static OtaProtocol::Parsed s_check;        // an independent parse of the same bytes

// Every owner call checks, on entry: the message is one route() sends V1 on
// that topic, `parsed` is the sink's own codec result, an independent parseV1
// of the handed bytes gives the same verdict, and every slice lies inside
// the handed bytes. After s_duringOwner (nested-callback probes) the bytes and
// the verdict must be exactly as on entry.
static void ownerSpy(void* ctx, const OtaIngress::V1Message& m) {
  Owned o;
  o.channel = m.channel;
  o.topic = m.topic;
  o.bytes.assign(reinterpret_cast<const char*>(m.data), m.len);
  o.error = m.parsed->error;
  o.kind = m.parsed->kind;
  o.field = m.parsed->field;
  o.parsed = render(*m.parsed);
  const OtaInbound::Decision d = OtaInbound::route(m.topic, m.data, m.len, kSelf);
  const Error e = OtaInbound::parseV1(d, m.data, m.len, kSelf, s_check);
  bool inside = true;
  for (uint16_t i = 0; i < m.parsed->doc.count && i < OtaProtocol::kMaxMembers; i++) {
    const OtaProtocol::JMember& j = m.parsed->doc.m[i];
    inside = inside && within(j.key, j.keyLen, m.data, m.len);
    if (j.type == OtaProtocol::JType::String) inside = inside && within(j.str, j.strLen, m.data, m.len);
  }
  o.consistent = ctx == nullptr && d.route == OtaInbound::Route::V1 && d.channel == m.channel &&
                 m.parsed == &s_v1 && e == o.error && render(s_check) == o.parsed && inside &&
                 (m.channel == OtaProtocol::Channel::Grant ? kGrant : kCmd) == o.topic;
  void (*during)() = s_duringOwner;  // once: a nested owner call must not probe again
  s_duringOwner = nullptr;
  if (during != nullptr) during();
  o.stable = o.bytes == std::string(reinterpret_cast<const char*>(m.data), m.len) &&
             render(*m.parsed) == o.parsed && o.topic == m.topic;
  s_owned.push_back(o);
}

// Before each delivery: nothing seen, codec scratch marked "not run".
static void arm() {
  s_legacy.clear();
  s_legacyTopics.clear();
  s_mqtt.published.clear();
  s_owned.clear();
  s_v1.error = kNotRun;
  s_v1.kind = OtaProtocol::Kind::None;
}

static bool codecRan() { return s_v1.error != kNotRun; }

static void send(const std::string& topic, const std::string& p) {
  s_mqtt.deliver(topic.c_str(), bytes(p), p.size(), 0, p.size());
}

static void sendSplit(const std::string& topic, const std::string& p, size_t cut) {
  s_mqtt.deliver(topic.c_str(), bytes(p), cut, 0, p.size());
  s_mqtt.deliver(topic.c_str(), bytes(p) + cut, p.size() - cut, cut, p.size());
}

// What the real legacy parser makes of a payload.
struct LegacyView {
  bool json = false;
  std::string cmd;
  std::string commandId;
  bool otaV = false;         // a top-level ota_v after decoding
  bool configValid = false;  // ConfigValidate accepts it (cmd == config)
};

static LegacyView legacyView(const std::string& p) {
  LegacyView v;
  JsonDocument doc;
  v.json = !deserializeJson(doc, p);
  if (!v.json) return v;
  v.cmd = doc["cmd"] | "";
  v.commandId = doc["command_id"] | "";
  v.otaV = !doc["ota_v"].isNull();
  if (v.cmd == "config") v.configValid = ConfigValidate::validate(doc, 1).ok;
  return v;
}

static bool actionable(const LegacyView& v) {
  return v.json && ((v.cmd == "config" && v.configValid) || v.cmd == "calibrate" ||
                    v.cmd == "calibrate_save" || v.cmd == "calibrate_abort" ||
                    v.cmd == "camera_capture");
}

// ---- F-01: OTA-marked payloads never reach the legacy handler ------------------

static const std::string kCfg =
    "\"command_id\":\"review\",\"config_version\":2,\"power_policy\":\"wired\","
    "\"devices\":{\"x\":{\"type\":\"bme280\"}},\"intervals\":{\"x\":60}}";

static void testOtaMarkedNeverLegacy() {
  const std::string probes[] = {
      // The review's counterexamples: escaped marker plus duplicate cmd ...
      "{\"cmd\":\"ota\",\"cmd\":\"config\",\"ota\\u005fv\":1," + kCfg,
      "{\"cmd\":\"\\u006fta\",\"cmd\":\"config\",\"ota_v\":1," + kCfg,
      // ... and the plain duplicate that reached the unprovisioned topic.
      "{\"cmd\":\"ota\",\"cmd\":\"config\",\"ota_v\":1," + kCfg,
      // Mixed escaped and unescaped markers, other orders.
      "{\"cmd\":\"\\u006fta\",\"ota_v\":1,\"cmd\":\"config\"," + kCfg,
      "{\"cmd\":\"ota\",\"ota_v\":1,\"\\u0063md\":\"config\"," + kCfg,
      "{\"cmd\":\"ota\",\"ota_v\":1,'cmd':'config'," + kCfg,
      // Conflicting or duplicate versions; a version on a legacy command.
      "{\"cmd\":\"config\",\"ota_v\":1,\"ota_v\":2," + kCfg,
      "{\"cmd\":\"config\",\"ota\\u005fv\":1," + kCfg,
      "{\"ota_v\":1,\"cmd\":\"config\"," + kCfg,
      // A nested single-quoted string that would desynchronise a '"'-only scan.
      "{\"a\":{'k':'\"'},\"cmd\":\"config\",\"ota_v\":1," + kCfg,
      // Calibration (provisioned topic) behind OTA markers.
      "{\"cmd\":\"ota\",\"ota_v\":1,\"cmd\":\"calibrate_abort\",\"command_id\":\"review\"}",
      "{\"cmd\":\"ota\",\"ota\\u005fv\":1,\"cmd\":\"calibrate_abort\",\"command_id\":\"review\"}",
      // Duplicate discriminators under other escape spellings (final review P2
      // fix: keys count by their decoded name). A lone high surrogate decodes
      // to nothing in ArduinoJson.
      "{\"cmd\":\"ota\",\"ota_v\":1,\"\\ud800cmd\":\"config\"," + kCfg,
      "{\"cmd\":\"ota\",\"ota_v\":1,\"cmd\\ud800\":\"config\"," + kCfg,
      "{\"cmd\":\"ota\",\"ota_v\":1,\"\\u0063\\u006D\\u0064\":\"config\"," + kCfg,
      "{\"cmd\":\"ota\",\"\\ud800ota_v\":1,\"cmd\":\"config\"," + kCfg,
      "{\"cmd\":\"config\",\"\\u006F\\u0074\\u0061\\u005F\\u0076\":1," + kCfg,
  };
  int n = 0;
  for (const std::string& p : probes) {
    const std::string id = "f01/" + std::to_string(n++);
    const LegacyView v = legacyView(p);
    check(actionable(v) && v.otaV, id + "/actionable",
          "precondition: ArduinoJson reads an OTA-marked, actionable '" + v.cmd + "'");
    for (const std::string* topic : {&kCmd, &kUnprov}) {
      const std::string where = id + (topic == &kCmd ? "/cmd" : "/unprov");
      arm();
      send(*topic, p);
      check(s_legacy.empty() && s_mqtt.published.empty(), where + "/whole",
            "never reaches the legacy handler");
      check(!codecRan(), where + "/no_codec", "an ambiguous payload is not a v1 message either");
      arm();
      sendSplit(*topic, p, p.size() / 2);
      check(s_legacy.empty() && s_mqtt.published.empty(), where + "/split",
            "never reaches the legacy handler, fragmented");
    }
  }
}

// ---- legacy compatibility: still reaches the legacy handler, unchanged ----------

static void testLegacyStillLegacy() {
  // A spaced configuration of ~1.9 KiB: fragmented by the library at 1400.
  std::string devices, intervals;
  for (int i = 0; devices.size() + intervals.size() < 1700; ++i) {
    const std::string sep = i ? ", " : "";
    devices += sep + "\"d" + std::to_string(i) + "\": {\"type\": \"bme280\"}";
    intervals += sep + "\"d" + std::to_string(i) + "\": 60";
  }
  const std::string big = "{\"cmd\": \"config\", \"command_id\": \"big\", \"config_version\": 2, "
                          "\"power_policy\": \"wired\", \"devices\": {" + devices +
                          "}, \"intervals\": {" + intervals + "}}";
  struct Case {
    std::string payload;
    bool provisionedOnly;  // only meaningful on the provisioned topic
  };
  const Case cases[] = {
      {"{\"cmd\": \"config\", " + kCfg, false},
      {"{\"cmd\":\"config\"," + kCfg, false},
      {big, false},
      {"{\"cmd\":\"calibrate_abort\",\"command_id\":\"c1\"}", true},
      {"{\"cmd\":\"camera_capture\",\"command_id\":\"c2\",\"node_generation\":\"g\"}", true},
      {"{\"cmd\":\"ota\",\"command_id\":\"c3\"}", false},  // H3-B: the handler ignores it
      {"{\"cmd\":\"config\",\"command_id\":\"c4\",\"devices\":{\"x\":{\"cmd\":\"ota\",\"ota_v\":1}}}",
       false},
      {"not json", false},  // ambiguous: dropped; the handler did nothing with it either
  };
  check(legacyView(cases[0].payload).configValid && legacyView(big).configValid,
        "legacy/fixtures", "the config fixtures are valid configurations");
  int n = 0;
  for (const Case& c : cases) {
    const std::string id = "legacy/" + std::to_string(n++);
    const bool expectLegacy = c.payload != "not json";
    for (const std::string* topic : {&kCmd, &kUnprov}) {
      if (c.provisionedOnly && topic == &kUnprov) continue;
      const std::string where = id + (topic == &kCmd ? "/cmd" : "/unprov");
      arm();
      send(*topic, c.payload);
      check(expectLegacy ? (s_legacy.size() == 1 && s_legacy[0] == c.payload) : s_legacy.empty(),
            where + "/whole", expectLegacy ? "reaches the legacy handler unchanged" : "dropped");
      check(!codecRan() && s_mqtt.published.empty(), where + "/no_codec",
            "a legacy command never reaches the v1 codec");
      arm();
      sendSplit(*topic, c.payload, c.payload.size() > 1400 ? 1400 : c.payload.size() / 2);
      check(expectLegacy ? (s_legacy.size() == 1 && s_legacy[0] == c.payload) : s_legacy.empty(),
            where + "/split", "the same when fragmented");
    }
  }
}

// ---- final review P2: escaped ordinary top-level keys stay legacy ----------------

static void testEscapedOrdinaryKeys() {
  const std::string tail =
      "\"config_version\":2,\"power_policy\":\"wired\","
      "\"devices\":{\"x\":{\"type\":\"bme280\"}},\"intervals\":{\"x\":60}}";
  // The review's 135-byte reproducer, then each escaped form and its plain control.
  const std::string reproducer = "{\"cmd\":\"config\",\"command\\u005fid\":\"c\"," + tail;
  const std::string cases[] = {
      reproducer,
      "{\"cmd\":\"config\",\"command_id\":\"c\"," + tail,
      "{\"cmd\":\"config\",\"command_id\":\"c\",\"config_version\":2,\"power\\u005fpolicy\":"
      "\"wired\",\"devices\":{\"x\":{\"type\":\"bme280\"}},\"intervals\":{\"x\":60}}",
      "{\"cmd\":\"config\",\"command_id\":\"c\",\"\\u0078\":0," + tail,
      "{\"cmd\":\"config\",\"command_id\":\"c\",\"x\":0," + tail,
      "{\"cmd\":\"config\",\"command_id\":\"c\",'x':0," + tail,
      // Escaped nested keys and escaped string contents.
      "{\"cmd\":\"config\",\"command_id\":\"c\\u0031\\\"\\\\\",\"config_version\":2,"
      "\"power_policy\":\"wired\",\"devices\":{\"\\u0078\":{\"type\":\"bme\\u0032\\u0038\\u0030\"}},"
      "\"intervals\":{\"\\u0078\":60}}",
      "{\"cmd\":\"config\",\"command_id\":\"c1\\\"\\\\\",\"config_version\":2,"
      "\"power_policy\":\"wired\",\"devices\":{\"x\":{\"type\":\"bme280\"}},"
      "\"intervals\":{\"x\":60}}",
  };
  check(reproducer.size() == 135, "p2/reproducer_size", "the review's exact 135 bytes");
  int n = 0;
  for (const std::string& p : cases) {
    const std::string id = "p2/" + std::to_string(n++);
    const LegacyView v = legacyView(p);
    check(v.json && v.cmd == "config" && !v.commandId.empty() && v.configValid && !v.otaV,
          id + "/valid", "precondition: ArduinoJson + ConfigValidate accept it as a config");
    for (const std::string* topic : {&kCmd, &kUnprov}) {
      const std::string where = id + (topic == &kCmd ? "/cmd" : "/unprov");
      arm();
      send(*topic, p);
      check(s_legacy.size() == 1 && s_legacy[0] == p && !codecRan() &&
                s_mqtt.published.empty(),
            where + "/whole", "reaches the legacy handler byte for byte");
      bool allSplits = true;
      for (size_t cut = 1; cut < p.size(); ++cut) {
        arm();
        sendSplit(*topic, p, cut);
        allSplits = allSplits && s_legacy.size() == 1 && s_legacy[0] == p && !codecRan();
      }
      check(allSplits, where + "/split", "the same at every two-fragment split");
    }
  }
}

// How each top-level key spelling is classified, against what ArduinoJson
// decodes it to: a spelling decoding to cmd/ota_v other than the plain one is
// Ambiguous; any other decodable key is Legacy; `undecidable` ones (which the
// classifier refuses to guess at) are Ambiguous whatever ArduinoJson does.
static void testKeySpellings() {
  struct Case {
    const char* key;  // as on the wire, quotes included
    bool undecidable;
  };
  const Case cases[] = {
      {"\"command_id\"", false},        {"\"command\\u005fid\"", false},
      {"\"\\u0078\"", false},           {"'x'", false},
      {"\"\\u0043md\"", false},         {"\"\\\"cmd\\\"\"", false},
      {"\"\\/cmd\"", false},            {"\"cmdx\"", false},
      {"\"\\u0063mdx\"", false},        {"\"ota\\u005fv2\"", false},
      {"\"K\\u00fcche\"", false},       {"\"\\ud83c\\udf31\"", false},
      {"\"\\udc00cmd\"", false},        {"\"\\ud800\\udc00cmd\"", false},
      {"\"\\u0063md\"", false},         {"\"\\u0063\\u006D\\u0064\"", false},
      {"\"\\ud800cmd\"", false},        {"\"cmd\\ud800\"", false},
      {"\"\\ud800\\u0063md\"", false},  {"'cmd'", false},
      {"\"ota\\u005fv\"", false},       {"\"\\u006F\\u0074\\u0061\\u005F\\u0076\"", false},
      {"\"\\ud800ota_v\"", false},      {"'ota_v'", false},
      {"\"c\\md\"", true},              {"\"\\q\"", true},
      {"\"\\u00zz\"", true},
      {"\"\\u00:3\"", true},            {"\"cmd\\u0000\"", true},
  };
  int n = 0;
  for (const Case& c : cases) {
    const std::string id = std::string("key/") + std::to_string(n++) + "/" + c.key;
    const std::string p = std::string("{") + c.key + ":1,\"command_id\":\"c\"}";
    JsonDocument doc;
    const bool json = !deserializeJson(doc, p);
    std::string name;
    if (json) {
      for (JsonPair kv : doc.as<JsonObject>()) {
        name.assign(kv.key().c_str(), kv.key().size());
        break;
      }
    }
    const bool disc = json && (name == "cmd" || name == "ota_v");
    using OtaInbound::Command;
    const Command got = OtaInbound::classifyCommand(bytes(p), p.size());
    if (c.undecidable) {
      check(got == Command::Ambiguous, id, "an undecidable key fails closed");
    } else {
      check(json, id + "/json", "precondition: ArduinoJson reads it");
      check(got == (disc ? Command::Ambiguous : Command::Legacy), id,
            disc ? "a non-plain cmd/ota_v spelling is ambiguous"
                 : "an ordinary key, however spelled, is legacy");
    }
  }
}

// ---- F-02: v1 messages are validated in the production sink ---------------------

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

static std::string unhex(const std::string& h) {
  std::string out;
  for (size_t i = 0; i + 1 < h.size(); i += 2) {
    out += static_cast<char>(std::strtoul(h.substr(i, 2).c_str(), nullptr, 16));
  }
  return out;
}

static std::string s_okCmd, s_okGrant;  // the first valid cmd / grant vector

static void testV1Validated(const char* path) {
  std::string okCmd, okGrant;
  int used = 0, validated = 0;
  for (const Vector& v : loadVectors(path)) {
    if (v.count("type") || !v.count("channel")) continue;
    const std::string ch = v.at("channel");
    if (ch != "cmd" && ch != "grant") continue;
    const std::string p = v.count("payload_hex") ? unhex(v.at("payload_hex")) : v.at("payload");
    const std::string want = v.at("expect");
    const std::string& topic = ch == "cmd" ? kCmd : kGrant;
    const std::string id = "v1/" + v.at("id");
    ++used;
    arm();
    send(topic, p);
    if (OtaInbound::route(topic.c_str(), bytes(p), p.size(), kSelf).route ==
        OtaInbound::Route::V1) {
      ++validated;
      check(codecRan() && want == OtaProtocol::errorName(s_v1.error), id,
            std::string("production verdict ") +
                (codecRan() ? OtaProtocol::errorName(s_v1.error) : "<codec not run>") +
                ", want " + want);
      check(s_legacy.empty() && s_mqtt.published.empty(), id + "/inert",
            "a v1 message reaches neither the legacy handler nor the broker");
      check(s_owned.size() == 1 && s_owned[0].consistent && s_owned[0].stable &&
                s_owned[0].bytes == p && want == OtaProtocol::errorName(s_owned[0].error),
            id + "/owner", "handed to the v1 owner once, bytes and codec verdict intact");
      if (want == "ok" && ch == "cmd" && okCmd.empty()) okCmd = p;
      if (want == "ok" && ch == "grant" && okGrant.empty()) okGrant = p;
    } else {
      check(!codecRan() && want != "ok", id + "/not_v1", "only invalid vectors are not v1");
      check(s_owned.empty(), id + "/no_owner", "only a V1 route reaches the owner");
    }
  }
  s_okCmd = okCmd;
  s_okGrant = okGrant;
  std::printf("vectors: %d cmd/grant through the production sink, %d validated as v1\n", used,
              validated);
  check(used >= 100 && validated >= 90 && !okCmd.empty() && !okGrant.empty(), "v1/coverage",
        "vectors loaded");
  if (okCmd.empty() || okGrant.empty()) return;

  // Fragmented, as the library delivers it: still validated, once.
  arm();
  sendSplit(kCmd, okCmd, okCmd.size() / 2);
  check(codecRan() && s_v1.error == Error::None && s_v1.kind != OtaProtocol::Kind::None &&
            s_legacy.empty(),
        "v1/fragmented", "an assembled v1 message is validated");
  // A disconnect between fragments: nothing reaches the codec.
  arm();
  s_mqtt.deliver(kCmd.c_str(), bytes(okCmd), 10, 0, okCmd.size());
  s_mqtt.disconnect(true);
  s_mqtt.connect();
  s_mqtt.deliver(kCmd.c_str(), bytes(okCmd) + 10, okCmd.size() - 10, 10, okCmd.size());
  check(!codecRan() && s_legacy.empty(), "v1/reconnect", "a broken assembly is never validated");

  // Malformed: the same command, one space added, is refused as non-canonical.
  std::string spaced = okCmd;
  spaced.insert(spaced.find(',') + 1, " ");
  arm();
  send(kCmd, spaced);
  check(codecRan() && s_v1.error == Error::NonCanonical && s_legacy.empty(), "v1/malformed",
        "a non-canonical v1 command is refused by the codec");

  // Cap (§4.2.4): 769 bytes are refused before the codec's grammar.
  for (size_t extra : {0u, 1u}) {
    std::string p = "{\"cmd\":\"ota\",\"ota_v\":1,\"x\":\"";
    p += std::string(OtaProtocol::channelCap(OtaProtocol::Channel::Cmd) + extra - p.size() - 2, 'a');
    p += "\"}";
    arm();
    send(kCmd, p);
    check(codecRan() && (extra ? s_v1.error == Error::TooLarge : s_v1.error != Error::TooLarge) &&
              s_legacy.empty(),
          "v1/cap+" + std::to_string(extra), OtaProtocol::errorName(s_v1.error));
  }

  // Grant: the payload's node_id must be this node's (§4.1).
  arm();
  send(kGrant, okGrant);
  check(codecRan() && s_v1.error == Error::None, "v1/grant_ok", "this node's grant is valid");
  std::string other = okGrant;
  other.replace(other.find("\"node_id\":\"3c71bf\""), 18, "\"node_id\":\"3c71be\"");
  arm();
  send(kGrant, other);
  check(codecRan() && s_v1.error == Error::BadValue && std::strcmp(s_v1.field, "topic.node_id") == 0 &&
            s_legacy.empty(),
        "v1/grant_other_node", "a grant for another node on this node's topic is refused");
  arm();
  send("nodegarden/session/3c71be/grant", other);
  check(!codecRan() && s_legacy.empty(), "v1/grant_other_topic", "another node's topic is dropped");

  // v1 on the legacy-only unprovisioned topic: dropped, not validated, not legacy.
  arm();
  send(kUnprov, okCmd);
  check(!codecRan() && s_legacy.empty() && s_mqtt.published.empty(), "v1/unprov",
        "a v1 command on the unprovisioned topic goes nowhere");
}

// ---- P2: the H3-B `ota` answered rejected / protocol_unsupported (§4.5.12) -------

static const std::string kId = "cmd_5a1b2c3d4e5f6071";
static const std::string kGen = "gen_7c2e9a41d05b38f6e1a2c3d4b5f60718";
static const std::string kReply =
    "{\"cmd\":\"ota\",\"command_id\":\"cmd_5a1b2c3d4e5f6071\",\"status\":\"rejected\","
    "\"reason\":\"protocol_unsupported\",\"node_generation\":\"gen_7c2e9a41d05b38f6e1a2c3d4b5f60718\"}";
// The H3-B payload (contract §2.4.5) of the §4.5.4 example: no ota_v, op_seq or fingerprint.
static const std::string kH3b =
    "{\"cmd\": \"ota\", \"artifact_sha256\": "
    "\"6f0c2a7d9e1b4c3a8d5f6e7a0b1c2d3e4f5a6b7c8d9e0f1a2b3c4d5e6f708192\", \"size\": 1084704, "
    "\"url\": \"http://nodegarden.local:8000/api/ota/artifacts/"
    "6f0c2a7d9e1b4c3a8d5f6e7a0b1c2d3e4f5a6b7c8d9e0f1a2b3c4d5e6f708192.bin\", "
    "\"target_version\": \"0.2.0\", \"target_build_hash\": \"4be1c7d\", \"firmware_target\": \"esp32\", "
    "\"command_id\": \"cmd_5a1b2c3d4e5f6071\", "
    "\"node_generation\": \"gen_7c2e9a41d05b38f6e1a2c3d4b5f60718\"}";

// The legacy handler's `ota` branch (config_handler.cpp) on what the spy
// received: the same ArduinoJson parse of the same bytes, then
// OtaLegacy::reply with "is this the provisioned cmd topic". "" = no reply.
static std::string legacyAnswer(const std::string& topic, const std::string& payload) {
  JsonDocument doc;
  if (deserializeJson(doc, payload)) return "";
  char out[OtaLegacy::kRejectionCap];
  const size_t n = OtaLegacy::reply(topic == kCmd, doc, out, sizeof out);
  return std::string(out, n);
}

static std::string ota(const std::string& members) { return "{\"cmd\":\"ota\"" + members + "}"; }
static std::string ids(const std::string& id, const std::string& gen) {
  return ",\"command_id\":" + id + ",\"node_generation\":" + gen;
}
static std::string q(const std::string& s) { return "\"" + s + "\""; }

static void testH3bOta() {
  struct Case {
    std::string payload;
    bool reply;  // on the provisioned cmd topic: kReply, else nothing
  };
  const std::string Q = q(kId), G = q(kGen);
  const Case cases[] = {
      {kH3b, true},
      {ota(ids(Q, G)), true},                                             // the identifiers suffice
      {"{\"command_id\":" + Q + ",\"node_generation\":" + G + ",\"cmd\":\"ota\"}", true},
      {"{\"cmd\":\"ota\",\"command\\u005fid\":" + Q + ",\"node_generation\":" + G + "}", true},
      {ota(ids("\"cmd_5a1b2c3d4e5f607\\u0031\"", G)), true},              // the value as decoded
      {ota(ids("\"cmd_0000000000000001\"", G) + ",\"command_id\":" + Q), true},  // last key wins
      // Malformed: silent.
      {ota(""), false},
      {"{\"cmd\":\"ota\",\"command_id\":\"c3\"}", false},
      {ota(",\"command_id\":" + Q), false},
      {ota(",\"node_generation\":" + G), false},
      {ota(ids("5", G)), false},
      {ota(ids("null", G)), false},
      {ota(ids("{}", G)), false},
      {ota(ids("[" + Q + "]", G)), false},
      {ota(ids("true", G)), false},
      {ota(ids(Q, "1")), false},
      {ota(ids(Q, "\"\"")), false},                                       // pre-A5: no generation
      {ota(ids(q("CMD_5A1B2C3D4E5F6071"), G)), false},
      {ota(ids(q("cmd_5A1B2C3D4E5F6071"), G)), false},
      {ota(ids(Q, q("gen_7C2E9A41D05B38F6E1A2C3D4B5F60718"))), false},
      {ota(ids(q("gen_5a1b2c3d4e5f6071"), G)), false},
      {ota(ids(G, Q)), false},
      {ota(ids(q("cmd_5a1b2c3d4e5f607"), G)), false},
      {ota(ids(q("cmd_5a1b2c3d4e5f60711"), G)), false},
      {ota(ids(Q, q("gen_7c2e9a41d05b38f6e1a2c3d4b5f6071"))), false},
      {ota(ids(q("cmd_0000000000000000"), G)), false},
      {ota(ids(Q, q("gen_00000000000000000000000000000000"))), false},
      {ota(ids("\"cmd_5a1b2c3d4e5f6071\\u0000\"", G)), false},            // NUL kept by ArduinoJson
      {ota(ids("\"cmd_5a1b2c3d4e5f607\\\"\"", G)), false},
      {ota(ids("\"cmd_5a1b2c3d4e5f6071 \"", G)), false},
      {"{\"cmd\":\"OTA\"" + ids(Q, G) + "}", false},
      {"{\"cmd\":\"ota \"" + ids(Q, G) + "}", false},
      {"{\"cmd\":\"o\\u0074a\"" + ids(Q, G) + "}", false},                // escaped cmd: dropped
      {"[" + ota(ids(Q, G)) + "]", false},
      // Other legacy commands with valid identifiers: unchanged, never this reply.
      {"{\"cmd\":\"config\"" + ids(Q, G) + "}", false},
      {"{\"cmd\":\"calibrate_abort\"" + ids(Q, G) + "}", false},
      {"{\"cmd\":\"camera_capture\"" + ids(Q, G) + "}", false},
      {"{\"cmd\":\"find\"" + ids(Q, G) + "}", false},
      {"{\"cmd\":\"sleep\"" + ids(Q, G) + "}", false},
      {"{\"cmd\":\"on_demand\"" + ids(Q, G) + "}", false},
      {"{\"cmd\":\"ota_authorize\"" + ids(Q, G) + "}", false},
      {"{\"cmd\":\"ota_receipt\"" + ids(Q, G) + "}", false},
      // v1 (an ota_v member): never the legacy handler.
      {ota(",\"ota_v\":1" + ids(Q, G)), false},
      {ota(",\"ota_v\":null" + ids(Q, G)), false},
      {ota(",\"ota\\u005fv\":1" + ids(Q, G)), false},
  };
  int n = 0, replied = 0;
  for (const Case& c : cases) {
    const std::string id = "h3b/" + std::to_string(n++);
    for (const std::string* topic : {&kCmd, &kUnprov}) {
      const bool expect = c.reply && topic == &kCmd;
      for (int split = 0; split < 2; split++) {
        const std::string where = id + (topic == &kCmd ? "/cmd" : "/unprov") + (split ? "/split" : "");
        arm();
        if (split) {
          sendSplit(*topic, c.payload, c.payload.size() / 2);
        } else {
          send(*topic, c.payload);
        }
        std::string answer;
        for (size_t i = 0; i < s_legacy.size(); i++) answer += legacyAnswer(s_legacyTopics[i], s_legacy[i]);
        check(answer == (expect ? kReply : std::string()), where,
              expect ? "rejected / protocol_unsupported, exactly" : "no reply");
        check(s_mqtt.published.empty() && !(expect && codecRan()), where + "/sink",
              "the sink publishes nothing and an H3-B ota never reaches the codec");
        check(s_owned.size() == (codecRan() ? 1u : 0u) && (s_owned.empty() || s_legacy.empty()),
              where + "/owner", "only a v1 row reaches the v1 owner, and never also legacy");
        if (expect) {
          check(s_legacy.size() == 1 && s_legacy[0] == c.payload && s_legacyTopics[0] == kCmd,
                where + "/legacy", "the legacy handler receives it unchanged, once");
          ++replied;
        }
      }
    }
  }
  check(replied == 2 * 6, "h3b/coverage", "every answered case answered on cmd, whole and split");

  // The handler's branch itself, beyond what routing lets through.
  char out[OtaLegacy::kRejectionCap + 8];
  auto direct = [&](bool provisioned, const std::string& p, size_t cap) {
    JsonDocument doc;
    if (deserializeJson(doc, p)) return std::string("<json>");
    std::memset(out, 0x5a, sizeof out);
    const size_t len = OtaLegacy::reply(provisioned, doc, out, cap);
    return std::string(out, len);
  };
  const std::string h = ota(ids(Q, G));
  check(direct(true, h, OtaLegacy::kRejectionCap) == kReply, "branch/ok", "answered");
  check(direct(false, h, OtaLegacy::kRejectionCap).empty(), "branch/unprovisioned",
        "only the provisioned cmd topic");
  check(direct(true, h, OtaLegacy::kRejectionCap - 1).empty() && out[0] == 0x5a, "branch/cap",
        "a short buffer: no reply, nothing written");
  check(direct(true, ota(",\"ota_v\":1" + ids(Q, G)), OtaLegacy::kRejectionCap).empty() &&
            direct(true, ota(",\"ota_v\":null" + ids(Q, G)), OtaLegacy::kRejectionCap).empty() &&
            direct(true, ota(",\"ota\\u005fv\":2" + ids(Q, G)), OtaLegacy::kRejectionCap).empty(),
        "branch/ota_v", "any ota_v member: never the legacy answer");
  check(direct(true, "[" + h + "]", OtaLegacy::kRejectionCap).empty() &&
            direct(true, "\"ota\"", OtaLegacy::kRejectionCap).empty(),
        "branch/not_object", "only an object");
  // config_handler.cpp's own pre-check reads command_id through `| ""`,
  // which stops at a NUL; the branch reads the exact length and refuses it.
  JsonDocument nul;
  deserializeJson(nul, ota(ids("\"cmd_5a1b2c3d4e5f6071\\u0000\"", G)));
  check(std::string((const char*)(nul["command_id"] | "")) == kId &&
            direct(true, ota(ids("\"cmd_5a1b2c3d4e5f6071\\u0000\"", G)), OtaLegacy::kRejectionCap).empty(),
        "branch/nul", "an identifier with a NUL is not echoed truncated");
}

// ---- step 2: the v1 ingress handoff (ota/ota_ingress.h) -------------------------

// Every way to deliver `p` in two fragments, plus 1-byte fragments: exactly
// one owner call each, with the bytes and verdict of the whole delivery.
static void checkEverySplit(const std::string& name, const std::string& topic,
                            const std::string& p) {
  arm();
  send(topic, p);
  const bool whole = s_owned.size() == 1 && s_owned[0].consistent && s_owned[0].bytes == p;
  check(whole, name + "/whole", "one owner call");
  if (!whole) return;
  const Owned ref = s_owned[0];
  int bad = 0;
  for (size_t cut = 1; cut < p.size(); cut++) {
    arm();
    sendSplit(topic, p, cut);
    if (!(s_owned.size() == 1 && s_owned[0].consistent && s_owned[0].stable &&
          s_owned[0].bytes == p && s_owned[0].parsed == ref.parsed && s_legacy.empty())) {
      if (++bad <= 3) check(false, name + "/cut" + std::to_string(cut), "one identical owner call");
    }
  }
  arm();
  for (size_t i = 0; i < p.size(); i++) s_mqtt.deliver(topic.c_str(), bytes(p) + i, 1, i, p.size());
  check(bad == 0 && s_owned.size() == 1 && s_owned[0].parsed == ref.parsed && s_owned[0].bytes == p,
        name + "/splits", std::to_string(p.size() - 1) + " cuts and 1-byte fragments");
}

// Inside the owner: nested sink callbacks (a whole v1 message, a legacy one,
// the first fragment of a message that would be reassembled into the buffer
// the owner is reading, and a continuation). The shim calls cbMessage
// directly from these caller-owned strings; it does not model a recursive
// MqttClient::loop(), which would first overwrite the library's receive
// buffer and topic storage - a whole message's views - and which the owner
// contract therefore forbids (ota_ingress.h; Codex's real-library probe,
// review-reports/ota-ingress-20261110/real-mqtt-contract.log, shows it).
static void reenter() {
  const std::string cfg = "{\"cmd\":\"config\"," + kCfg;
  const std::string x(1500, 'x');
  s_mqtt.deliver(kCmd.c_str(), bytes(s_okCmd), s_okCmd.size(), 0, s_okCmd.size());
  s_mqtt.deliver(kCmd.c_str(), bytes(cfg), cfg.size(), 0, cfg.size());
  s_mqtt.deliver(kCmd.c_str(), bytes(x), 1000, 0, 2000);
  s_mqtt.deliver(kCmd.c_str(), bytes(x), 500, 1000, 2000);
}

static void testIngress() {
  const std::string& okCmd = s_okCmd;
  const std::string& okGrant = s_okGrant;
  if (okCmd.empty() || okGrant.empty()) return;  // v1/coverage already failed

  // A failed `ota` that still carries in-domain identifiers (step 1 material):
  // the owner gets the codec's refusal with the parsed members.
  std::string unknown = okCmd;
  unknown.insert(unknown.size() - 1, ",\"zz\":1");
  arm();
  send(kCmd, unknown);
  check(s_owned.size() == 1 && s_owned[0].consistent && s_owned[0].error == Error::UnknownField &&
            s_owned[0].bytes == unknown,
        "ingress/refused_verdict", "a refused v1 command reaches the owner with its verdict");

  checkEverySplit("ingress/cmd", kCmd, okCmd);
  checkEverySplit("ingress/grant", kGrant, okGrant);
  checkEverySplit("ingress/refused", kCmd, unknown);

  // No duplicate processing: one owner call per delivered PUBLISH. A repeated
  // last fragment is an orphan; a restarted message is handed over once.
  arm();
  sendSplit(kCmd, okCmd, 40);
  s_mqtt.deliver(kCmd.c_str(), bytes(okCmd) + 40, okCmd.size() - 40, 40, okCmd.size());
  check(s_owned.size() == 1, "ingress/dup_tail", "a repeated last fragment is not processed again");
  arm();
  s_mqtt.deliver(kCmd.c_str(), bytes(okCmd), 40, 0, okCmd.size());
  sendSplit(kCmd, okCmd, 40);
  check(s_owned.size() == 1 && s_owned[0].bytes == okCmd, "ingress/restart",
        "a message restarted mid-way is handed over once");
  arm();
  send(kCmd, okCmd);
  send(kCmd, okCmd);
  check(s_owned.size() == 2, "ingress/redelivery",
        "a broker redelivery is a second input (replay is the owner's, not the sink's)");

  // Nested sink callbacks: dropped and counted before s_rx.feed(), so
  // NodeGarden's own scratch is untouched - the reassembly buffer an
  // assembled message lives in, and s_v1 (both cases). The whole case's
  // bytes and topic are the test's own here; with the real library they
  // would be its buffers, which only the no-recursive-pump precondition
  // protects.
  for (size_t cut : {size_t(0), size_t(37)}) {
    const std::string name = std::string("ingress/nested_callback") + (cut ? "/assembled" : "/whole");
    const uint32_t before = s_reentered;
    arm();
    s_duringOwner = reenter;
    if (cut) {
      sendSplit(kCmd, unknown, cut);
    } else {
      send(kCmd, unknown);
    }
    s_duringOwner = nullptr;
    check(s_owned.size() == 1 && s_owned[0].stable && s_owned[0].consistent &&
              s_owned[0].bytes == unknown && s_owned[0].error == Error::UnknownField,
          name, "nested callbacks leave the reassembly buffer and s_v1 untouched");
    check(s_reentered - before == 4 && s_legacy.empty() && s_mqtt.published.empty() &&
              s_rx.idle() && !s_inCallback,
          name + "/dropped", "every nested callback dropped and counted");
    arm();
    send(kCmd, okCmd);
    check(s_owned.size() == 1 && s_owned[0].error == Error::None, name + "/after",
          "the next message is processed normally");
  }

  // Nothing but this node's v1 reaches the owner.
  const std::string Q = q(kId), G = q(kGen);
  struct Off {
    std::string topic, payload;
  };
  std::string otherGrant = okGrant;
  otherGrant.replace(otherGrant.find("\"node_id\":\"3c71bf\""), 18, "\"node_id\":\"3c71be\"");
  const Off off[] = {
      {kCmd, kH3b},                                                       // P2: legacy handler
      {kCmd, ota(ids(Q, G))},
      {kCmd, "{\"cmd\":\"config\"," + kCfg},
      {kCmd, "{\"cmd\":\"config\",\"ota_v\":1," + kCfg},                    // ambiguous
      {kCmd, "{\"cmd\":\"ota\",\"cmd\":\"ota\",\"ota_v\":1}"},             // ambiguous
      {kUnprov, okCmd},                                                    // legacy-only topic
      {kUnprov, kH3b},
      {"nodegarden/3c71be/cmd", okCmd},                                    // another node
      {"nodegarden/session/3c71be/grant", otherGrant},
      {"nodegarden/3c71bf/status", okCmd},                                 // not consumed
      {"nodegarden/session/3c71bf/hello", okCmd},
      {"nodegarden/3c71bf/cmd/x", okCmd},
      {"nodegarden/+/cmd", okCmd},
      {"other/3c71bf/cmd", okCmd},
  };
  int n = 0;
  for (const Off& o : off) {
    for (int split = 0; split < 2; split++) {
      arm();
      if (split) {
        sendSplit(o.topic, o.payload, o.payload.size() / 2);
      } else {
        send(o.topic, o.payload);
      }
      check(s_owned.empty() && !codecRan() && s_mqtt.published.empty(),
            "ingress/off/" + std::to_string(n) + (split ? "/split" : ""),
            o.topic + ": never the v1 owner");
    }
    ++n;
  }
  arm();
  send(kCmd, kH3b);
  check(s_legacy.size() == 1 && s_legacy[0] == kH3b && legacyAnswer(kCmd, s_legacy[0]) == kReply,
        "ingress/p2", "the H3-B ota still reaches the P2 handler and its answer");
  // On this node's grant topic a payload for another node is refused by the
  // codec (topic.node_id) and arrives only as that refusal.
  arm();
  send(kGrant, otherGrant);
  check(s_owned.size() == 1 && s_owned[0].consistent && s_owned[0].error == Error::BadValue &&
            s_owned[0].field == "topic.node_id",
        "ingress/grant_other_node", "only as a refusal");

  // The production owner (sessionOwner): nothing is published, nothing
  // reaches the legacy handler, whatever the verdict (no session here: the
  // Tracker answers NotConnected; OTA commands are ignored).
  s_v1Owner = sessionOwner;
  const std::string* production[] = {&okCmd, &unknown, &okGrant};
  for (const std::string* p : production) {
    arm();
    send(p == &okGrant ? kGrant : kCmd, *p);
    check(codecRan() && s_owned.empty() && s_legacy.empty() && s_mqtt.published.empty() &&
              s_mqtt.subscribed.empty() && s_mqtt.unsubscribed.empty(),
          "ingress/production_inert", "the production owner sends and changes nothing");
  }
  s_v1Owner = ownerSpy;
}

int main(int argc, char** argv) {
  const char* path = argc > 1 ? argv[1] : "test/vectors/ota_protocol_v1.txt";
  // The build's own v1 owner is the inert one, with no context.
  check(s_v1Owner == sessionOwner && s_v1OwnerCtx == nullptr && !s_inCallback && s_reentered == 0,
        "ingress/production_owner", "production hands v1 to sessionOwner only");
  NgMqtt::begin("offline", 1883, "", "", kSelf);
  NgMqtt::onMessage(legacySpy);
  s_v1Owner = ownerSpy;
  s_mqtt.connect();
  testOtaMarkedNeverLegacy();
  testLegacyStillLegacy();
  testEscapedOrdinaryKeys();
  testKeySpellings();
  testV1Validated(path);
  testH3bOta();
  const uint32_t reentered = s_reentered;
  testIngress();
  check(reentered == 0, "ingress/no_reentry", "no other test re-entered the sink");
  std::printf("mqtt inbound (production sink): %d checks, %d failed\n", checks, failures);
  return failures == 0 ? 0 : 1;
}
