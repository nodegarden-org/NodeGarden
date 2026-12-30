// The registration identity of a provisioned node, end to end in one process
// (issue #48, R2): the PRODUCTION code that loads the stored configuration,
// derives the session hello's cfg, publishes runtime_status, authorizes a
// manual camera command and attributes its camera event — extracted verbatim
// from main.cpp, config_handler.cpp and camera_runtime.cpp of the tree under
// test by test/registration_identity_extract.py — over the REAL config
// parsing, CameraService, ProvisionedStatus, camera event builder, manual
// capture journal and the V1 hello encoder. The tree is either the corrected
// one or the 8f2bdf1 baseline; this driver uses only what both have.
//
// It prints one OBS line per observation; the extractor holds the expected
// tables. Nothing here decides a verdict.
#include <ArduinoJson.h>

#include <cstdint>
#include <cstdio>
#include <cstring>
#include <string>
#include <vector>

#include "ota/codes.h"
#include "ota/journal_authorize.h"
#include "ota/journal_state.h"
#include "ota/ota_hello.h"
#include "ota/protocol_v1.h"

// ── provided by the extracted translation unit ──────────────────────────
struct XPub {
  std::string topic, payload;
};
std::vector<XPub>& xPubs();
void xReboot(bool cameraBoard);
void xProvision(bool provisioned);
void xStore(const std::string& json, uint32_t version);
void xLoop();                        // loop(): the stored-config build block
bool xHello(OtaHello::Evidence* e);  // main.cpp helloEvidence()
bool xAppReady();                    // main.cpp appReady()
bool xCheckDiscovery();
void xConnected();                   // main.cpp onMqttConnected()
void xRuntimeStatus();               // main.cpp publishRuntimeStatus()
int xCameraCommand(const std::string& generation, const std::string& commandId);
std::string xSchedulerGeneration();  // scheduler.cpp s_nodeGeneration
void xAdvance(unsigned long ms);

namespace {

const char* const G1 = "gen_7c2e9a41d05b38f6e1a2c3d4b5f60718";
const char* const G2 = "gen_1f00d5e6a7b8c9d0e1f2a3b4c5d6e7f8";
const char* const G0 = "gen_00000000000000000000000000000abc";  // a removed registration

OtaProtocol::Parsed g_scratch;
char g_buf[OtaHello::kHelloCap + 64];
int g_seq = 0;

OtaJournal::Session session() {
  OtaJournal::Session s;
  std::memset(&s, 0, sizeof s);
  const uint8_t node[3] = {0x3c, 0x71, 0xbf};
  std::memcpy(s.conn.node_id, node, 3);
  for (int i = 0; i < 16; ++i) {
    s.conn.boot_id[i] = static_cast<uint8_t>(0x10 + i);
    s.conn.session_nonce[i] = static_cast<uint8_t>(0x50 + i);
  }
  s.conn.conn_seq = 1;
  return s;
}

std::string hello(std::string* healthGen) {
  OtaHello::Evidence ev;
  std::memset(&ev, 0, sizeof ev);
  *healthGen = "withheld";
  if (!xHello(&ev)) return "withheld";
  // mqtt_client.cpp's health-observation precondition on the same evidence
  // (the real path runs in test/baseline_e2e.py).
  if (ev.has_cfg && ev.cfg_generation != nullptr && ev.cfg_generation[0] != '\0')
    *healthGen = ev.cfg_generation;
  ev.journal.state = OtaJournal::JournalState::Absent;  // NgMqtt fills it
  const size_t n = OtaHello::encode(session(), 1, OtaHello::Reason::Connect, nullptr, ev, g_buf, sizeof g_buf,
                                    g_scratch);
  if (n == 0) return "encode_fail";
  JsonDocument doc;
  if (deserializeJson(doc, g_buf, n)) return "unparsable";
  if (!doc["provisioned"].as<bool>()) return doc["cfg"].isNull() ? "unprovisioned" : "unprovisioned_with_cfg";
  if (doc["cfg"].isNull()) return "provisioned_without_cfg";
  return std::string(doc["cfg"]["node_generation"].as<const char*>()) + "/" +
         std::to_string(doc["cfg"]["config_version"].as<uint32_t>());
}

std::string findGeneration(const char* topicSuffix, bool* found) {
  *found = false;
  for (const XPub& p : xPubs()) {
    if (p.topic.size() < std::strlen(topicSuffix) ||
        p.topic.compare(p.topic.size() - std::strlen(topicSuffix), std::string::npos, topicSuffix) != 0)
      continue;
    *found = true;
    JsonDocument doc;
    if (deserializeJson(doc, p.payload)) return "unparsable";
    return doc["node_generation"].is<const char*>() ? doc["node_generation"].as<const char*>() : "-";
  }
  return "-";
}

const char* statusName(int s) {
  switch (s) {
    case 0: return "captured";
    case 1: return "camera_not_ready";
    case 2: return "camera_busy";
    case 3: return "capture_failed";
    case 4: return "invalid_command";
    default: return "no_ack";
  }
}

void observe(const char* scenario, const char* step, const std::string& current, const std::string& stale) {
  std::string health;
  const std::string h = hello(&health);
  xPubs().clear();
  xConnected();  // a (re)connect: forces runtime_status, as onMqttConnected does
  bool rtFound = false;
  const std::string rt = findGeneration("/runtime_status", &rtFound);
  xAdvance(600000);  // any earlier frame has expired from the capture cache
  xPubs().clear();
  const int staleStatus = xCameraCommand(stale, std::string("cmd_s") + std::to_string(++g_seq));
  const int curStatus = xCameraCommand(current, std::string("cmd_c") + std::to_string(++g_seq));
  bool evFound = false;
  const std::string ev = findGeneration("/camera", &evFound);
  const std::string sched = xSchedulerGeneration();
  std::printf("OBS %s %s hello=%s health=%s rt=%s ready=%d sched=%s cam_stale=%s cam_cur=%s event=%s\n", scenario,
              step, h.c_str(), health.c_str(), rtFound ? rt.c_str() : "withheld", xAppReady() ? 1 : 0,
              sched.empty() ? "-" : sched.c_str(), statusName(staleStatus), statusName(curStatus),
              evFound ? ev.c_str() : "none");
}

std::string doc(uint32_t version, const std::string& genMember, const std::string& camera) {
  std::string d = "{\"config_version\":" + std::to_string(version) + ",\"power_policy\":\"wired\"";
  if (!genMember.empty()) d += ",\"node_generation\":" + genMember;
  if (!camera.empty()) d += ",\"camera\":" + camera;
  return d + ",\"devices\":{},\"intervals\":{}}";
}
std::string q(const char* s) { return std::string("\"") + s + "\""; }

const char* const kCam = "{\"snapshot_interval\":900,\"snapshot_resolution\":\"svga\"}";

// A boot from what is stored: setup() (provisioned iff a config is stored)
// then loop()'s build block.
void bootStored(bool cameraBoard) {
  xReboot(cameraBoard);
  xProvision(true);
  xLoop();
}

}  // namespace

int main() {
  if (!xCheckDiscovery()) {
    std::puts("FAIL unprovisioned discovery retry");
    return 1;
  }

  // 1. camera:null — initial provisioning without a reset, reconnect, cold boot.
  xReboot(true);
  xProvision(false);
  xLoop();
  observe("camnull", "unprovisioned", G1, G0);
  xStore(doc(1793600000u, q(G1), "null"), 1793600000u);  // ConfigHandler commit
  xProvision(true);                                        // in place, no reset
  xLoop();
  observe("camnull", "provisioned_in_place", G1, G0);
  observe("camnull", "reconnect", G1, G0);
  bootStored(true);
  observe("camnull", "cold_boot", G1, G0);

  // 2. camera field omitted, on a board without a camera and on a camera board.
  xStore(doc(1793600001u, q(G1), ""), 1793600001u);
  bootStored(false);
  observe("camomit", "cold_boot_devkit", G1, G0);
  bootStored(true);
  observe("camomit", "cold_boot_cam_board", G1, G0);

  // 3. configured camera; 4. camera without an active schedule.
  xStore(doc(1793600002u, q(G1), kCam), 1793600002u);
  bootStored(true);
  observe("camconf", "cold_boot", G1, G0);
  observe("camconf", "reconnect", G1, G0);
  xStore(doc(1793600003u, q(G1), "{}"), 1793600003u);
  bootStored(true);
  observe("camnosched", "cold_boot", G1, G0);
  xStore(doc(1793600004u, q(G1), kCam), 1793600004u);
  bootStored(false);
  observe("camconf_devkit", "cold_boot", G1, G0);

  // 5. camera removal and re-addition (each a live reconfig: commit, restart).
  xStore(doc(1793600010u, q(G1), kCam), 1793600010u);
  bootStored(true);
  observe("readd", "with_camera", G1, G0);
  xStore(doc(1793600011u, q(G1), "null"), 1793600011u);
  bootStored(true);
  observe("readd", "camera_removed", G1, G0);
  xStore(doc(1793600012u, q(G1), kCam), 1793600012u);
  bootStored(true);
  observe("readd", "camera_readded", G1, G0);

  // 6. generation replacement: the new registration's config, the old
  //    registration's commands are stale.
  xStore(doc(1793600020u, q(G2), "null"), 1793600020u);
  bootStored(true);
  observe("genreplace", "camnull", G2, G1);
  xStore(doc(1793600021u, q(G2), kCam), 1793600021u);
  bootStored(true);
  observe("genreplace", "camconf", G2, G1);

  // 7. missing and malformed generation, version disagreement: no identity.
  xStore(doc(1793600030u, "", kCam), 1793600030u);
  bootStored(true);
  observe("badgen", "missing", "", G1);
  const char* malformed[] = {"\"g1\"", "\"GEN_7C2E9A41D05B38F6E1A2C3D4B5F60718\"",
                             "\"gen_7C2E9A41D05B38F6E1A2C3D4B5F60718\"", "\"gen_00000000000000000000000000000000\"",
                             "\"gen_7c2e9a41d05b38f6e1a2c3d4b5f607180\"", "\"\"", "5", "null"};
  const char* names[] = {"short", "upper_prefix", "upper_hex", "all_zero", "too_long", "empty", "number", "null"};
  for (int i = 0; i < 8; ++i) {
    xStore(doc(1793600031u + i, malformed[i], kCam), 1793600031u + i);
    bootStored(true);
    // The command carries the document's own (malformed) value: equal to it
    // is still not an identity.
    std::string own = malformed[i];
    own = own[0] == '"' ? own.substr(1, own.size() - 2) : "";
    observe("badgen", names[i], own, G1);
  }
  xStore(doc(1793600050u, q(G1), kCam), 1793600049u);  // stored version != document's
  bootStored(true);
  observe("badgen", "version_mismatch", G1, G0);

  // 8. R4 F5: the whole decoded value. Stored: G1, NUL, "abc" (a valid
  //    prefix with an embedded NUL and trailing data); the command carries
  //    the same bytes. Then a well-formed stored G1 against a command G1 +
  //    NUL + "abc" (stale) and one without node_generation (stale).
  const std::string nul = std::string(G1) + std::string(1, '\0') + "abc";
  xStore(doc(1793600051u, "\"" + std::string(G1) + "\\u0000abc\"", kCam), 1793600051u);
  bootStored(true);
  observe("badgen", "nul_suffix", nul, G1);
  xStore(doc(1793600060u, q(G1), kCam), 1793600060u);
  bootStored(true);
  observe("f5", "nul_command", G1, nul);
  observe("f5", "absent_command", G1, "<absent>");
  std::printf("END\n");
  return 0;
}
