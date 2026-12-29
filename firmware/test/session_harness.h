// Shared host harness for the session control plane tests
// (test_mqtt_session_control.cpp, session_e2e_node.cpp). Include it exactly
// once, first, in a test's translation unit.
//
// What is real: net/mqtt_client.cpp (included: its private state is
// visible), net/wifi_manager.cpp and the OTA sources (linked), and the
// pinned espMqttClient 1.7.3 client and parser (test/pinned_mqtt: only the
// transport is offline). Arduino's Wi-Fi event delivery is test/shim/WiFi.h;
// the clock is the shim's g_hostMillis. What is fake: the hardware RNG, the
// hello's platform evidence (a fixture), and the stubs wifi_manager.cpp links
// against. The application loop mirrors main.cpp's order.
//
// Broker side: everything the client writes is decoded here (PUBLISH,
// SUBSCRIBE); QoS 1 PUBLISH gets a PUBACK and SUBSCRIBE a SUBACK, queued
// behind any input the test queued, as a broker would answer. A test can
// make the broker withhold PUBACKs (H::g_brokerAcks) and send them later
// (H::puback), and can make the library refuse packet allocations the way
// it does on the target when memory is low (g_emcMinFreeMemory, used where
// the build force-includes test/pinned_mqtt/emc_host_memory.h).
#pragma once

// Each including program uses a different subset of the helpers below.
#pragma GCC diagnostic ignored "-Wunused-function"

#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <map>
#include <set>
#include <string>
#include <vector>

#include "net/mqtt_client.cpp"

#include <WiFi.h>  // test/shim: the event delivery wifi_manager.cpp sees

#include "net/wifi_manager.h"
#include "ota/codes.h"
#include "ota/ota_hello.h"
#include "ota/protocol_v1.h"

// The library's low-memory threshold (Packet::_allocate), when the build
// force-includes test/pinned_mqtt/emc_host_memory.h; the host's free memory
// reads as 10^9, so a larger value makes every packet allocation fail.
unsigned long g_emcMinFreeMemory = 16384;

// ---- what wifi_manager.cpp links against ----------------------------------------

namespace Diagnostics {
void onMqttConnect() {}
void onWifiConnect() {}
}  // namespace Diagnostics
namespace NodeIdentity {
const String& nodeId() {
  static const String id = "3c71bf";
  return id;
}
}  // namespace NodeIdentity
namespace NvsStore {
bool updateWifi(const String&, const String&) { return true; }
}  // namespace NvsStore
namespace CaptivePortal {
void start(const String&) {}
void tick() {}
void stop() {}
bool active() { return false; }
}  // namespace CaptivePortal

// ---- the hardware RNG (D-13 boundary): distinct non-zero draws ---------------------

struct CountingRng : OtaSession::IdSource {
  uint32_t counter = 1;
  int fills = 0;
  bool rf = true;
  bool rfBacked() override { return rf; }
  void fill(uint8_t* out, size_t n) override {
    ++fills;
    std::memset(out, 0x5A, n);
    for (int i = 0; i < 4; ++i) out[i] = static_cast<uint8_t>(counter >> (8 * i));
    ++counter;
  }
};
static CountingRng g_rng;
namespace OtaSession {
IdSource& hardwareIdSource() { return g_rng; }
struct TrackerTestProbe {
  static void setLastConnSeq(Tracker& t, uint32_t v) { t.last_conn_seq_ = v; }
};
}  // namespace OtaSession
namespace OtaHello {
struct SchedulerTestProbe {
  static void setSeq(Scheduler& s, uint32_t v) { s.seq_ = v; }
};
}  // namespace OtaHello

namespace H {

typedef std::vector<uint8_t> Bytes;
static const char* const kNode = "3c71bf";
static const char* const kCmd = "nodegarden/3c71bf/cmd";
static const char* const kGrantTopic = "nodegarden/session/3c71bf/grant";
static const char* const kHelloTopic = "nodegarden/session/3c71bf/hello";
static const char* const kGen = "gen_7c2e9a41d05b38f6e1a2c3d4b5f60718";

// ---- hello evidence fixture ------------------------------------------------------

static OtaHello::Evidence g_ev;
static bool g_evOk = true;
static int g_evCalls = 0;

static void defaultEvidence() {
  std::memset(&g_ev, 0, sizeof g_ev);
  g_ev.reset_reason = "poweron";
  g_ev.provisioned = true;
  g_ev.has_cfg = true;
  g_ev.cfg_generation = kGen;
  g_ev.cfg_version = 1793600000u;
  g_ev.running_slot = OtaJournal::kRunningOta0;
  g_ev.img_state = OtaCodes::kOtaValid;
  g_ev.fw_version = "0.1.0";
  g_ev.fw_build_hash = "859c94d";
  g_ev.journal.state = OtaJournal::JournalState::Absent;  // no record: a never-baselined node
}

// The configuration part of the evidence from production code instead of the
// fixture (test/baseline_e2e.py: main.cpp's helloEvidence(), extracted): it
// sets provisioned / has_cfg / cfg_*, or returns false (no hello). Unset in
// every other harness.
static bool (*g_cfgEvidence)(OtaHello::Evidence* out) = nullptr;

static bool evidenceFn(OtaHello::Evidence* out) {
  ++g_evCalls;
  if (!g_evOk) return false;
  *out = g_ev;
  out->uptime_s = static_cast<uint32_t>(g_hostMillis / 1000);
  if (g_cfgEvidence != nullptr && !g_cfgEvidence(out)) return false;
  return true;
}

// ---- broker -> node ------------------------------------------------------------------

static Bytes connack() { return Bytes{0x20, 0x02, 0x00, 0x00}; }

static void remLen(Bytes& out, size_t rl) {
  do {
    uint8_t b = static_cast<uint8_t>(rl % 128);
    rl /= 128;
    if (rl) b = static_cast<uint8_t>(b | 0x80);
    out.push_back(b);
  } while (rl);
}

static Bytes publish(const std::string& topic, const std::string& payload, uint16_t pid) {
  Bytes body;
  body.push_back(static_cast<uint8_t>(topic.size() >> 8));
  body.push_back(static_cast<uint8_t>(topic.size() & 0xFF));
  body.insert(body.end(), topic.begin(), topic.end());
  body.push_back(static_cast<uint8_t>(pid >> 8));
  body.push_back(static_cast<uint8_t>(pid & 0xFF));
  body.insert(body.end(), payload.begin(), payload.end());
  Bytes out;
  out.push_back(0x32);  // PUBLISH, QoS 1
  remLen(out, body.size());
  out.insert(out.end(), body.begin(), body.end());
  return out;
}

static void queue(const Bytes& b) { s_mqtt.io.incoming.insert(s_mqtt.io.incoming.end(), b.begin(), b.end()); }
static void deliver(const std::string& topic, const std::string& payload, uint16_t pid = 9) {
  queue(publish(topic, payload, pid));
}

// ---- node -> broker ------------------------------------------------------------------

struct Pub {
  std::string topic, payload;
  uint8_t qos;
  bool retain;
  bool dup;
  uint16_t pid;  // 0 for QoS 0
  int socket;    // the TCP connection it was written on
};
static std::vector<Pub> g_pubs;         // every PUBLISH, in order
static std::vector<std::string> g_subs;  // every SUBSCRIBE filter, in order
// The broker's subscriptions per connection (a clean session: a new socket
// starts with none; UNSUBSCRIBE removes), for E2E rows that deliver only what
// a broker would route (issue #48, R4e).
static std::vector<std::pair<int, std::string>> g_subActive;
static bool subscribedNow(const std::string& topic) {
  for (const auto& s : g_subActive)
    if (s.first == s_mqtt.io.socket && s.second == topic) return true;
  return false;
}
static std::vector<std::string> g_order;  // "S:<filter>" / "P:<topic>", in order
static size_t g_outPos = 0;
static bool g_brokerAcks = true;         // false: QoS 1 PUBLISH gets no PUBACK ...
static std::vector<uint16_t> g_withheld;  // ... and its packet id is kept here, once
                                          // per packet (a DUP resend adds nothing)

// A withheld PUBACK, now (late). Answers in order, as a broker does.
static void puback(uint16_t pid) {
  queue(Bytes{0x40, 0x02, static_cast<uint8_t>(pid >> 8), static_cast<uint8_t>(pid & 0xFF)});
  for (size_t i = 0; i < g_withheld.size(); ++i) {
    if (g_withheld[i] == pid) {
      g_withheld.erase(g_withheld.begin() + static_cast<long>(i));
      break;
    }
  }
}

// Decodes what the client wrote since the last call and answers like a broker.
static void collect() {
  const Bytes& w = s_mqtt.io.written;
  while (g_outPos < w.size()) {
    size_t i = g_outPos;
    const uint8_t b0 = w[i++];
    size_t rl = 0, mul = 1;
    while (i < w.size()) {
      const uint8_t b = w[i++];
      rl += (b & 0x7F) * mul;
      mul *= 128;
      if (!(b & 0x80)) break;
    }
    if (i + rl > w.size()) break;  // partial packet: wait
    const size_t end = i + rl;
    const uint8_t type = b0 & 0xF0;
    if (type == 0x30) {
      const uint8_t qos = (b0 >> 1) & 3;
      const size_t tl = static_cast<size_t>(w[i]) << 8 | w[i + 1];
      Pub p;
      p.topic.assign(reinterpret_cast<const char*>(&w[i + 2]), tl);
      size_t j = i + 2 + tl;
      uint16_t pid = 0;
      if (qos) {
        pid = static_cast<uint16_t>(w[j] << 8 | w[j + 1]);
        j += 2;
      }
      p.payload.assign(reinterpret_cast<const char*>(&w[j]), end - j);
      p.qos = qos;
      p.retain = b0 & 1;
      p.dup = (b0 & 0x08) != 0;
      p.pid = pid;
      p.socket = s_mqtt.io.socket;
      g_pubs.push_back(p);
      g_order.push_back("P:" + p.topic);
      if (qos == 1 && g_brokerAcks) {
        queue(Bytes{0x40, 0x02, static_cast<uint8_t>(pid >> 8), static_cast<uint8_t>(pid & 0xFF)});
      } else if (qos == 1 && !p.dup) {
        // A packet's first send; its resends after a reconnect carry DUP.
        // Ids alone cannot tell packets apart: 1.7.3 can give a new packet
        // the id of an older one still outstanding.
        g_withheld.push_back(pid);
      }
    } else if (type == 0x80) {
      const uint16_t pid = static_cast<uint16_t>(w[i] << 8 | w[i + 1]);
      const size_t tl = static_cast<size_t>(w[i + 2]) << 8 | w[i + 3];
      const std::string f(reinterpret_cast<const char*>(&w[i + 4]), tl);
      g_subs.push_back(f);
      g_subActive.push_back({s_mqtt.io.socket, f});
      g_order.push_back("S:" + f);
      queue(Bytes{0x90, 0x03, static_cast<uint8_t>(pid >> 8), static_cast<uint8_t>(pid & 0xFF), 0x01});
    } else if (type == 0xA0) {  // UNSUBSCRIBE: recorded only (no UNSUBACK, as before)
      size_t j = i + 2;
      while (j + 2 <= end) {
        const size_t tl = static_cast<size_t>(w[j]) << 8 | w[j + 1];
        const std::string f(reinterpret_cast<const char*>(&w[j + 2]), tl);
        j += 2 + tl;
        for (size_t k = 0; k < g_subActive.size(); ++k)
          if (g_subActive[k].first == s_mqtt.io.socket && g_subActive[k].second == f) {
            g_subActive.erase(g_subActive.begin() + static_cast<long>(k));
            break;
          }
      }
    }
    g_outPos = end;
  }
}

// The hellos published so far.
static std::vector<Pub> hellos() {
  std::vector<Pub> h;
  for (size_t i = 0; i < g_pubs.size(); ++i)
    if (g_pubs[i].topic == kHelloTopic) h.push_back(g_pubs[i]);
  return h;
}

// ---- the application loop (main.cpp's order) -----------------------------------------

static int g_inCb = 0;  // > 0 while a library callback runs (s_mqtt.io.busy)
static int g_connectCbs = 0, g_disconnectCbs = 0;
static int g_legacy = 0;
static std::vector<std::string> g_legacyTopics;

struct Decision {
  OtaSession::Disposition d;
  int socket;
};
static std::vector<Decision> g_decisions;  // every grant-channel input the production owner decided

// Every identity the Tracker opened, conn_seq -> session_nonce (hex), and
// every challenge it stored, conn_seq -> challenges, for the hello
// invariant: a hello carries exactly one opened identity and only a
// challenge stored for that same connection. T-2 (§1.1): the library keeps
// unacknowledged QoS 1 PUBLISH packets across a reconnect and resends them,
// so a hello of an earlier connection may appear on a later TCP connection,
// unchanged; it is never rebuilt with another identity.
static std::map<uint32_t, std::string> g_identities;
static std::map<uint32_t, std::set<std::string> > g_storedChallenges;
static void noteIdentity() {
  if (s_session.state() != OtaSession::State::Disconnected) {
    const OtaJournal::Session& s = s_session.session();
    static const char* d = "0123456789abcdef";
    std::string n;
    for (int i = 0; i < 16; ++i) {
      n += d[s.conn.session_nonce[i] >> 4];
      n += d[s.conn.session_nonce[i] & 15];
    }
    g_identities[s.conn.conn_seq] = n;
  }
}

// Test wrapper around the production owner: records each decision.
static void recordingOwner(void* ctx, const OtaIngress::V1Message& m) {
  sessionOwner(ctx, m);
  if (m.channel != OtaProtocol::Channel::Grant) return;
  g_decisions.push_back(Decision{s_lastDisposition, s_mqtt.io.socket});
  uint8_t c[16];
  if (s_lastDisposition == OtaSession::Disposition::ChallengeStored && s_session.challenge(c)) {
    static const char* d = "0123456789abcdef";
    std::string h;
    for (int i = 0; i < 16; ++i) {
      h += d[c[i] >> 4];
      h += d[c[i] & 15];
    }
    g_storedChallenges[s_session.session().conn.conn_seq].insert(h);
  }
}

// main.cpp's esp_restart(), recorded: the first restart selection the loop
// acted on (None: none yet) and how many passes acted on one. The harness
// keeps running afterwards (tests inspect the state the restart would end).
static NgMqtt::Restart g_restart = NgMqtt::Restart::None;
static int g_restartPasses = 0;

static void noteRestart(NgMqtt::Restart r) {
  if (g_restart == NgMqtt::Restart::None) g_restart = r;
  ++g_restartPasses;
}

// The application's part of main.cpp's loop, bound only by a harness that
// links it (test/baseline_e2e.py, issue #48 R4 F7): the stored-config load
// block before the network, onMqttConnected() on a new MQTT connection, and
// publishRuntimeStatus() after the pump. Null: inert.
static void (*g_appLoad)() = nullptr;
static void (*g_appConnected)() = nullptr;
static void (*g_appAfter)() = nullptr;
static bool g_appMqttUp = false;
// main.cpp's connected restart condition, extracted verbatim by the harness
// that links the application (test/baseline_e2e.py, issue #48 R4c F2.2: the
// configuration's restart joins the OTA selection there). Null: the OTA
// selection alone.
static bool (*g_appRestartAfterFlush)() = nullptr;

static void loopBody() {
  WifiManager::tick();
  NgMqtt::applyWifiLoss();
  if (g_appLoad != nullptr) g_appLoad();
  // As main.cpp: the executor unit whatever the connectivity (no executor:
  // nothing), then the restart selection offline, and connected after the
  // pump.
  NgMqtt::serviceExecution();
  if (NgMqtt::restartSelection(WifiManager::connected()) == NgMqtt::Restart::Now) {
    noteRestart(NgMqtt::Restart::Now);
    return;
  }
  if (WifiManager::connected()) {
    const bool up = NgMqtt::ensureConnected();
    if (up && !g_appMqttUp && g_appConnected != nullptr) g_appConnected();
    g_appMqttUp = up;
    NgMqtt::loop();
    if (g_appRestartAfterFlush != nullptr ? g_appRestartAfterFlush()
                                          : NgMqtt::restartSelection(true) == NgMqtt::Restart::AfterFlush)
      noteRestart(NgMqtt::Restart::AfterFlush);
  } else {
    g_appMqttUp = false;
  }
  if (g_appAfter != nullptr) g_appAfter();
}

// Two consecutive passes of main.cpp's loop at the same instant: publish()
// and subscribe() only enqueue, and the library writes on its next loop(),
// so the second pass puts on the wire what the first one enqueued.
static void appIteration() {
  loopBody();
  loopBody();
  collect();
}

static void advance(uint32_t ms) { g_hostMillis += ms; }

// Boots the node: Wi-Fi manager, MQTT client, evidence, callback wrappers.
// `record`: wrap the production owner (it still decides everything).
static void boot(bool record) {
  defaultEvidence();
  s_mqtt.io.busy = &g_inCb;
  WifiManager::begin("ssid", "pass");
  NgMqtt::begin("offline", 1883, "", "", kNode);
  NgMqtt::onHelloEvidence(evidenceFn);
  NgMqtt::onMessage([](const String& t, const String&) {
    ++g_legacy;
    g_legacyTopics.push_back(t);
  });
  s_mqtt.onConnect([](bool sp) {
    ++g_inCb;
    ++g_connectCbs;
    cbConnect(sp);
    noteIdentity();
    --g_inCb;
  });
  s_mqtt.onDisconnect([](espMqttClientTypes::DisconnectReason r) {
    ++g_inCb;
    ++g_disconnectCbs;
    cbDisconnect(r);
    --g_inCb;
  });
  s_mqtt.onMessage([](const espMqttClientTypes::MessageProperties& p, const char* t, const uint8_t* d, size_t l,
                      size_t i, size_t n) {
    ++g_inCb;
    cbMessage(p, t, d, l, i, n);
    --g_inCb;
  });
  if (record) s_v1Owner = recordingOwner;
}

// Wi-Fi up if needed, pump until the client waits for CONNACK, answer it,
// and run one more iteration (subscription and the `connect` hello).
static bool establish() {
  if (WiFi.status() != WL_CONNECTED) WiFi.deliver(ARDUINO_EVENT_WIFI_STA_GOT_IP);
  for (int i = 0; i < 8 && !(s_mqtt.state() == 3 && s_mqtt.io.up); ++i) {
    appIteration();
    if (!(s_mqtt.state() == 3 && s_mqtt.io.up)) advance(5000);  // the reconnect throttle
  }
  if (s_mqtt.state() != 3) return false;
  queue(connack());
  appIteration();
  return s_session.state() == OtaSession::State::HelloWait && s_mqtt.connected();
}

// ---- the Hub side of a session message ------------------------------------------------

static std::string hexOf(const uint8_t* b, size_t n) {
  static const char* d = "0123456789abcdef";
  std::string s;
  for (size_t i = 0; i < n; ++i) {
    s += d[b[i] >> 4];
    s += d[b[i] & 15];
  }
  return s;
}

struct Head {
  std::string node, boot, nonce;
  uint32_t conn_seq;
};

static Head liveHead() {
  const OtaJournal::Session& s = s_session.session();
  return Head{hexOf(s.conn.node_id, 3), hexOf(s.conn.boot_id, 16), hexOf(s.conn.session_nonce, 16),
              s.conn.conn_seq};
}

static std::string canonical(const std::map<std::string, std::string>& f) {
  std::string out = "{";
  for (std::map<std::string, std::string>::const_iterator it = f.begin(); it != f.end(); ++it) {
    if (out.size() > 1) out += ",";
    out += "\"" + it->first + "\":" + it->second;
  }
  return out + "}";
}

static std::map<std::string, std::string> headFields(const char* msg, const Head& h) {
  std::map<std::string, std::string> f;
  f["msg"] = std::string("\"") + msg + "\"";
  f["session_v"] = "1";
  f["node_id"] = "\"" + h.node + "\"";
  f["boot_id"] = "\"" + h.boot + "\"";
  f["conn_seq"] = std::to_string(h.conn_seq);
  f["session_nonce"] = "\"" + h.nonce + "\"";
  return f;
}

static std::string challengeFor(const Head& h, const std::string& c) {
  std::map<std::string, std::string> f = headFields("challenge", h);
  f["challenge"] = "\"" + c + "\"";
  return canonical(f);
}

// registration "active": authority given; other registrations: no body fields.
static std::string grantFor(const Head& h, uint32_t rev, const char* registration = "active",
                            const char* authority = "ok", const char* gen = kGen, uint32_t ordinal = 3,
                            bool ota_v = true) {
  std::map<std::string, std::string> f = headFields("grant", h);
  f["grant_rev"] = std::to_string(rev);
  f["registration"] = std::string("\"") + registration + "\"";
  if (std::string(registration) == "active") {
    f["node_generation"] = std::string("\"") + gen + "\"";
    f["generation_ordinal"] = std::to_string(ordinal);
    f["authority"] = std::string("\"") + authority + "\"";
  }
  if (ota_v) f["ota_v"] = "1";
  return canonical(f);
}

}  // namespace H
