// Host test: the production session control plane (docs/
// OTA_SESSION_CONTROL_PLANE.md): connection lifecycle, the Wi-Fi-loss
// authority barrier, hello / challenge / grant negotiation and its timers,
// all through the REAL net/mqtt_client.cpp, net/wifi_manager.cpp, the
// accepted Tracker and Link, the hello module and the pinned espMqttClient
// 1.7.3 client and parser (test/session_harness.h; only the transport, the
// RNG, the clock and the platform evidence are fakes).
//
// Run (from firmware/), or via scripts/ci/run-firmware-host-tests.sh, with
// AJ = .pio/libdeps/<env>/ArduinoJson/src, EMC = .pio/libdeps/<env>/espMqttClient/src:
//   g++ -std=c++17 -Wall -Wextra -I test/pinned_mqtt -I test/shim -I include
//       -I src -isystem $AJ -isystem $EMC test/test_mqtt_session_control.cpp
//       src/net/wifi_manager.cpp src/ota/ota_hello.cpp src/ota/ota_session.cpp
//       src/ota/ota_session_link.cpp src/ota/journal_state.cpp
//       src/ota/journal_write.cpp src/ota/journal_select.cpp
//       src/ota/journal_record.cpp src/net/mqtt_reassembly.cpp
//       src/ota/ota_inbound.cpp src/ota/protocol_v1.cpp
//       src/ota/canonical_json.cpp src/ota/sha256.cpp
//       $EMC/MqttClient.cpp $EMC/TypeDefs.cpp $EMC/Packets/*.cpp
//       $EMC/Transport/ClientPosixIPAddress.cpp -o /tmp/t && /tmp/t
// The link list has no ota_core.cpp, no journal writer adapter and no
// journal_persist/build/authorize: GRANTED cannot reach an OTA execution
// path because none is linked.
//
// The authority is examined where the production owner decides
// (sessionOwner -> Tracker::onGrantChannel); the test only records each
// decision (H::recordingOwner) and never decides itself.
//
// Sections:
//   1. Wi-Fi event wiring; 2. the full negotiation (connect hello, challenge,
//   echo, grant, GRANTED, refresh); 3. retry timing without an answer;
//   4. wrong node / connection / nonce; 5. grant_rev, C-6 BLOCKED and its
//   recovery; 6. registration not active, FENCED; 7. malformed and invalid
//   input; 8. MQTT disconnect and duplicate CONNACK; 9. Wi-Fi loss before,
//   during and after negotiation, buffered input, fast down/up; 10. repeated
//   and delayed events; 11. restart flush; 12. evidence unavailable;
//   13. OTA stays disabled, legacy keeps working; 14. no recursion, the
//   event never touches the Tracker; 14a. hello and discovery budgets; 14c. packet
//   ids are not identities (id reuse across wraps); 14d. liveness when the
//   library removes hellos without a callback under continuous traffic;
//   14b. a loss while the hello is built; 15. hello_seq exhaustion.
//
// Exit status: 0 all checks passed, 1 a check failed.

#include "session_harness.h"

#include <fcntl.h>
#include <unistd.h>

#include <algorithm>
#include <chrono>
#include <functional>
#include <iostream>
#include <thread>

using namespace H;
using OtaSession::Disposition;
using OtaSession::State;

static int failures = 0;
static int checks = 0;

static void check(bool ok, const std::string& id, const std::string& what) {
  ++checks;
  if (!ok) {
    ++failures;
    std::printf("FAIL %s: %s\n", id.c_str(), what.c_str());
  }
}

// ---- hello inspection through the accepted codec ----------------------------------------

static OtaProtocol::Parsed g_p;

struct Hello {
  bool ok;
  std::string reason, boot, nonce, challenge, journal_state;
  uint32_t conn_seq, hello_seq;
};

static std::string str(const char* path) {
  const char* s;
  size_t n;
  return g_p.getString(path, s, n) ? std::string(s, n) : std::string();
}

static Hello parseHello(const Pub& p) {
  Hello h = Hello();
  h.ok = OtaProtocol::parse(OtaProtocol::Channel::Hello, p.payload.data(), p.payload.size(), g_p) ==
             OtaProtocol::Error::None &&
         p.qos == 1 && !p.retain;
  if (!h.ok) return h;
  uint64_t v = 0;
  h.reason = str("reason");
  h.boot = str("boot_id");
  h.nonce = str("session_nonce");
  h.challenge = str("challenge");
  h.journal_state = str("journal.state");
  g_p.getUint("conn_seq", v);
  h.conn_seq = static_cast<uint32_t>(v);
  g_p.getUint("hello_seq", v);
  h.hello_seq = static_cast<uint32_t>(v);
  return h;
}

static size_t helloCount() { return hellos().size(); }

// Hellos built for connection `conn_seq` (T-2 replays of earlier ones are
// excluded by construction: they carry their own, earlier conn_seq).
static size_t helloCountFor(uint32_t conn_seq) {
  const std::vector<Pub> h = hellos();
  size_t n = 0;
  for (size_t i = 0; i < h.size(); ++i) {
    OtaProtocol::parse(OtaProtocol::Channel::Hello, h[i].payload.data(), h[i].payload.size(), g_p);
    uint64_t v = 0;
    if (g_p.getUint("conn_seq", v) && v == conn_seq) ++n;
  }
  return n;
}
static Hello lastHello() {
  const std::vector<Pub> h = hellos();
  return h.empty() ? Hello() : parseHello(h.back());
}

// The hello matches the Tracker's live identity exactly.
static bool liveIdentity(const Hello& h) {
  const Head l = liveHead();
  return h.ok && h.boot == l.boot && h.nonce == l.nonce && h.conn_seq == l.conn_seq;
}

static Disposition grantNow(uint32_t rev, const char* reg = "active", const char* auth = "ok") {
  const size_t n = g_decisions.size();
  // An `unknown` grant is stateless: no ota_v (§5.2, grant.unknown_stateless).
  deliver(kGrantTopic, grantFor(liveHead(), rev, reg, auth, kGen, 3, std::string(reg) != "unknown"));
  appIteration();
  return g_decisions.size() == n + 1 ? g_decisions.back().d : Disposition::NotConnected;
}

static Disposition challengeNow(const std::string& c) {
  const size_t n = g_decisions.size();
  deliver(kGrantTopic, challengeFor(liveHead(), c));
  appIteration();
  return g_decisions.size() == n + 1 ? g_decisions.back().d : Disposition::NotConnected;
}

static bool noSession() {
  return s_session.state() == State::Disconnected && s_session.session().conn.conn_seq == 0 &&
         !s_session.session().grant.applied;
}

static const std::string kC1 = "e3b0c44298fc1c149afbf4c8996fb924";
static const std::string kC2 = "0123456789abcdef0123456789abcdef";

// Negotiates a fresh session to GRANTED (connect hello, challenge, echo, grant).
static bool negotiate(uint32_t rev = 12) {
  if (!s_mqtt.connected() && !establish()) return false;
  return challengeNow(kC1) == Disposition::ChallengeStored && grantNow(rev) == Disposition::GrantApplied &&
         s_session.state() == State::Granted;
}

// ---- 1. Wi-Fi event wiring (wifi_manager.cpp) -----------------------------------------------

static void testWiring() {
  check(WiFi.callbacks.size() == 1, "wiring/one", "exactly one Wi-Fi event callback");
  check(WiFi.modeCalls >= 1 && WiFi.callbacksAtFirstMode == 1, "wiring/before_mode",
        "registered before the first WiFi.mode(): no event in flight while Arduino's list grows");
  check(!WiFi.callbacks.empty() && WiFi.callbacks[0].event == ARDUINO_EVENT_MAX, "wiring/all_events",
        "for every event");
  struct Case {
    arduino_event_id_t id;
    bool changed;
    bool loss;
    const char* name;
  } cases[] = {
      {ARDUINO_EVENT_WIFI_STA_START, false, false, "sta_start"},
      {ARDUINO_EVENT_WIFI_STA_CONNECTED, false, false, "sta_connected"},
      {ARDUINO_EVENT_WIFI_STA_GOT_IP, false, false, "got_ip_same"},
      {ARDUINO_EVENT_WIFI_STA_GOT_IP6, false, false, "got_ip6"},
      {ARDUINO_EVENT_WIFI_AP_START, false, false, "ap_start"},
      {ARDUINO_EVENT_WIFI_AP_STOP, false, false, "ap_stop"},
      {ARDUINO_EVENT_WIFI_STA_DISCONNECTED, false, true, "sta_disconnected"},
      {ARDUINO_EVENT_WIFI_STA_LOST_IP, false, true, "sta_lost_ip"},
      {ARDUINO_EVENT_WIFI_STA_STOP, false, true, "sta_stop"},
      {ARDUINO_EVENT_WIFI_STA_GOT_IP, true, true, "got_ip_changed"},
  };
  for (size_t i = 0; i < sizeof cases / sizeof cases[0]; ++i) {
    const uint32_t before = WifiManager::lossCount();
    WiFi.deliver(cases[i].id, cases[i].changed);
    check(WifiManager::lossCount() - before == (cases[i].loss ? 1u : 0u), std::string("wiring/") + cases[i].name,
          cases[i].loss ? "counted as a loss" : "not a loss");
  }
  WiFi.deliver(ARDUINO_EVENT_WIFI_STA_DISCONNECTED);
  appIteration();
  check(!WifiManager::connected(), "wiring/down", "Wi-Fi down");
}

// ---- 2. the full negotiation ------------------------------------------------------------------

static void testNegotiation() {
  check(establish(), "neg/connect", "MQTT up: HELLO_WAIT with a fresh identity");
  check(s_session.session().conn.conn_seq == 1, "neg/seq1", "conn_seq 1");
  // Subscription, then exactly one `connect` hello on the session topic.
  check(!g_subs.empty() && g_subs.back() == kGrantTopic, "neg/subscribed", "session grant topic subscribed (QoS 1)");
  size_t sub = 0, pub = 0;
  for (size_t i = 0; i < g_order.size(); ++i) {
    if (g_order[i] == std::string("S:") + kGrantTopic && !sub) sub = i + 1;
    if (g_order[i] == std::string("P:") + kHelloTopic && !pub) pub = i + 1;
  }
  check(sub && pub && sub < pub, "neg/subscribe_first", "the grant topic is subscribed before the first hello");
  check(helloCount() == 1, "neg/one_hello", "one hello");
  Hello h = lastHello();
  check(h.ok && h.reason == "connect" && h.hello_seq == 1 && h.challenge.empty() && liveIdentity(h) &&
            h.journal_state == "absent",
        "neg/connect_hello", "connect, hello_seq 1, no challenge, the live identity, QoS 1, not retained");
  appIteration();
  check(helloCount() == 1, "neg/no_repeat", "nothing more before the retry interval");

  // The Hub's challenge for this connection: stored, echoed at once.
  check(challengeNow(kC1) == Disposition::ChallengeStored, "neg/challenge", "challenge stored");
  check(helloCount() == 2, "neg/echo_now", "a retry hello in the same iteration");
  h = lastHello();
  check(h.reason == "retry" && h.hello_seq == 2 && h.challenge == kC1 && liveIdentity(h), "neg/echo",
        "retry, hello_seq 2, echoing the challenge");
  check(s_session.state() == State::HelloWait, "neg/not_granted_yet", "a challenge grants nothing");

  // The grant: GRANTED; the next hello is a refresh in 300 s.
  check(grantNow(12) == Disposition::GrantApplied && s_session.state() == State::Granted, "neg/granted",
        "grant applied: GRANTED");
  check(s_session.session().grant.ota_v == 1 && s_session.session().grant.grant_rev == 12, "neg/grant_fields",
        "ota_v 1, grant_rev 12 held in RAM");
  check(NgMqtt::sessionState() == State::Granted, "neg/exposed", "the exposed state is GRANTED");
  advance(299000);
  appIteration();
  check(helloCount() == 2, "neg/refresh_early", "no hello before 300 s");
  advance(2000);
  appIteration();
  h = lastHello();
  check(helloCount() == 3 && h.reason == "refresh" && h.hello_seq == 3 && h.challenge == kC1, "neg/refresh",
        "refresh at 300 s, still echoing the challenge");
  // A later challenge (the Hub re-challenges): the latest one is echoed.
  check(challengeNow(kC2) == Disposition::ChallengeStored && lastHello().challenge == kC2 &&
            s_session.state() == State::Granted,
        "neg/rechallenge", "latest challenge echoed at once; GRANTED unchanged");
}

// ---- 3. retry timing without an answer ----------------------------------------------------------

static void dropMqtt() {
  s_mqtt.io.up = false;
  for (int i = 0; i < 3; ++i) appIteration();
}

static void testRetryTiming() {
  dropMqtt();
  advance(5000);
  check(establish(), "retry/connect", "reconnected");
  const size_t n = helloCount();
  const uint32_t gaps[] = {15000, 30000, 60000, 60000};
  for (size_t i = 0; i < 4; ++i) {
    advance(gaps[i] - 1000);
    appIteration();
    check(helloCount() == n + i, "retry/early" + std::to_string(i), "nothing before the interval");
    advance(1000);
    appIteration();
    const Hello h = lastHello();
    check(helloCount() == n + i + 1 && h.reason == "retry" && h.hello_seq == i + 2 && liveIdentity(h),
          "retry/" + std::to_string(i), "retry at 15, 30, 60, 60 s, counting hello_seq");
  }
}

// ---- 4. wrong node / connection / nonce ---------------------------------------------------------

static void testMismatch() {
  const Head live = liveHead();
  const size_t n = helloCount();
  Head h = live;
  h.boot[0] = h.boot[0] == 'a' ? 'b' : 'a';
  check(challengeNow(kC1) == Disposition::ChallengeStored, "mis/setup", "own challenge stored");
  const size_t m = helloCount();
  // A payload node_id other than the topic's is refused at ingress (§4.1:
  // dropped), so the Tracker sees a failed verdict: Invalid.
  struct Case {
    const char* id;
    Head head;
    Disposition want;
  } cases[] = {
      {"boot", h, Disposition::SessionMismatch},
      {"conn_seq", Head{live.node, live.boot, live.nonce, live.conn_seq + 1}, Disposition::SessionMismatch},
      {"conn_seq_old", Head{live.node, live.boot, live.nonce, live.conn_seq - 1}, Disposition::SessionMismatch},
      {"nonce", Head{live.node, live.boot, std::string(32, 'f'), live.conn_seq}, Disposition::SessionMismatch},
      {"node_payload", Head{"aaaaaa", live.boot, live.nonce, live.conn_seq}, Disposition::Invalid},
  };
  for (size_t i = 0; i < sizeof cases / sizeof cases[0]; ++i) {
    const size_t d = g_decisions.size();
    deliver(kGrantTopic, challengeFor(cases[i].head, kC2));
    deliver(kGrantTopic, grantFor(cases[i].head, 20));
    appIteration();
    check(g_decisions.size() == d + 2 && g_decisions[d].d == cases[i].want && g_decisions[d + 1].d == cases[i].want,
          std::string("mis/") + cases[i].id, "challenge and grant of another session: refused");
    check(s_session.state() == State::HelloWait && helloCount() == m, std::string("mis/") + cases[i].id + "/inert",
          "no authority, no echo");
  }
  uint8_t c[16];
  check(s_session.challenge(c) && hexOf(c, 16) == kC1, "mis/challenge_kept", "the own challenge is unchanged");
  // Another node's topic never reaches the owner.
  const size_t d = g_decisions.size();
  deliver("nodegarden/session/aaaaaa/grant", grantFor(live, 20));
  appIteration();
  check(g_decisions.size() == d && s_session.state() == State::HelloWait, "mis/other_topic",
        "another node's topic is dropped before the owner");
  (void)n;
}

// ---- 5. grant_rev, C-6 and recovery -------------------------------------------------------------

static void testGrantRev() {
  check(grantNow(12) == Disposition::GrantApplied && s_session.state() == State::Granted, "rev/granted", "GRANTED");
  check(grantNow(11) == Disposition::StaleGrant && s_session.state() == State::Granted, "rev/stale",
        "a lower grant_rev changes nothing");
  check(grantNow(12) == Disposition::Duplicate && s_session.state() == State::Granted, "rev/dup",
        "an identical duplicate changes nothing");
  check(grantNow(13, "active", "fenced_conflict") == Disposition::GrantApplied && s_session.state() == State::Fenced,
        "rev/higher", "a higher grant_rev is re-evaluated (FENCED)");
  const uint32_t pe = s_session.counters().protocol_error;
  check(grantNow(13, "active", "ok") == Disposition::ProtocolError && s_session.state() == State::Blocked &&
            !s_session.session().grant.applied && s_session.counters().protocol_error == pe + 1,
        "rev/c6", "the applied grant_rev with another body: BLOCKED, grant revoked, counted");
  check(grantNow(14) == Disposition::Blocked && s_session.state() == State::Blocked, "rev/blocked_higher",
        "BLOCKED ignores a higher grant_rev");
  check(grantNow(13, "active", "fenced_conflict") == Disposition::Blocked, "rev/blocked_dup",
        "BLOCKED ignores the identical duplicate too");
  check(s_mqtt.connected() && s_session.session().conn.conn_seq != 0, "rev/no_disconnect",
        "C-6 neither disconnects nor drops the identity");
  // BLOCKED is not registered: retry hellos at 15 s.
  const size_t n = helloCount();
  advance(15000);
  appIteration();
  check(helloCount() == n + 1 && lastHello().reason == "retry", "rev/blocked_retry", "BLOCKED: retry");
  // Only a new connection clears it.
  const uint32_t seq = s_session.session().conn.conn_seq;
  dropMqtt();
  advance(5000);
  check(negotiate(14) && s_session.session().conn.conn_seq == seq + 1, "rev/recovered",
        "a new connection negotiates GRANTED again");
}

// ---- 6. registration not active, FENCED -----------------------------------------------------------

static void testRegistration() {
  dropMqtt();
  advance(5000);
  establish();
  check(grantNow(0, "unknown", "ok") == Disposition::GrantApplied && s_session.state() == State::NotAssociated,
        "reg/unknown", "pre-discovery stateless grant: NOT_ASSOCIATED");
  const size_t n = helloCount();
  advance(15000);
  appIteration();
  check(helloCount() == n + 1 && lastHello().reason == "retry", "reg/unknown_retry", "not active: keeps retrying");
  check(grantNow(1, "active", "ok") == Disposition::GrantApplied && s_session.state() == State::Granted,
        "reg/discovered", "after discovery the active grant: GRANTED");
  check(grantNow(2, "removed", "ok") == Disposition::GrantApplied && s_session.state() == State::NotAssociated,
        "reg/removed", "removed: not GRANTED");
  check(grantNow(3, "active", "quarantined") == Disposition::GrantApplied && s_session.state() == State::Fenced,
        "reg/quarantined", "quarantined: FENCED, not GRANTED");
  const size_t m = helloCount();
  advance(300000);
  appIteration();
  check(helloCount() == m + 1 && lastHello().reason == "refresh", "reg/fenced_refresh",
        "FENCED (registration active): refresh");
}

// ---- 7. malformed and invalid input -----------------------------------------------------------------

static void testMalformed() {
  dropMqtt();
  advance(5000);
  establish();
  const Head live = liveHead();
  const size_t n = helloCount();
  const std::string good = grantFor(live, 30);
  std::string spaced = good;
  spaced.insert(1, " ");
  std::string zeroChallenge = challengeFor(live, std::string(32, '0'));
  std::string upper = challengeFor(live, "E3B0C44298FC1C149AFBF4C8996FB924");
  std::map<std::string, std::string> f = headFields("grant", live);
  f["grant_rev"] = "30";
  f["registration"] = "\"active\"";  // active without its body: missing_field
  const std::string missing = canonical(f);
  std::map<std::string, std::string> u = headFields("grant", live);
  u["grant_rev"] = "\"30\"";  // wrong type
  u["registration"] = "\"unknown\"";
  const std::string wrongType = canonical(u);
  std::map<std::string, std::string> s = headFields("grant", live);
  s["grant_rev"] = "0";
  s["registration"] = "\"unknown\"";
  s["session_v"] = "2";
  const std::string version2 = canonical(s);
  std::map<std::string, std::string> x = headFields("hello", live);
  const std::string wrongMsg = canonical(x);
  const std::string tooLarge = std::string(800, ' ');
  const char* bad[] = {spaced.c_str(), zeroChallenge.c_str(), upper.c_str(), missing.c_str(), wrongType.c_str(),
                       version2.c_str(), wrongMsg.c_str(), tooLarge.c_str(), "{}", "not json"};
  for (size_t i = 0; i < sizeof bad / sizeof bad[0]; ++i) {
    const size_t d = g_decisions.size();
    deliver(kGrantTopic, bad[i]);
    appIteration();
    check(g_decisions.size() == d + 1 && g_decisions.back().d == Disposition::Invalid,
          "bad/" + std::to_string(i), "the codec refused it: Invalid, nothing changes");
  }
  uint8_t c[16];
  check(s_session.state() == State::HelloWait && !s_session.challenge(c), "bad/state",
        "still HELLO_WAIT, no challenge stored");
  check(helloCount() == n, "bad/no_echo", "nothing echoed");
  // A valid baseline is not this package's: NotSession, ignored.
  std::map<std::string, std::string> b = headFields("baseline", live);
  b["grant_rev"] = "1";
  b["baseline_id"] = "\"bsl_1a2b3c4d5e6f708192a3b4c5d6e7f809\"";
  b["kind"] = "\"automatic\"";
  b["node_generation"] = std::string("\"") + kGen + "\"";
  b["generation_ordinal"] = "3";
  b["op_seq_floor"] = "0";
  b["expect_journal"] = "\"absent\"";
  const size_t d = g_decisions.size();
  deliver(kGrantTopic, canonical(b));
  appIteration();
  check(g_decisions.size() == d + 1 && (g_decisions.back().d == Disposition::NotSession ||
                                        g_decisions.back().d == Disposition::Invalid),
        "bad/baseline", "a baseline is not handled here (no write)");
  check(s_session.state() == State::HelloWait, "bad/baseline_state", "and changes nothing");
  // A grant-channel message on the cmd topic is not a grant input.
  const size_t e = g_decisions.size();
  deliver(kCmd, good);
  appIteration();
  check(g_decisions.size() == e && s_session.state() == State::HelloWait, "bad/cmd_topic",
        "a grant on the cmd topic never reaches the Tracker");
}

// ---- 8. MQTT disconnect and duplicate CONNACK -----------------------------------------------------

static void testDisconnect() {
  check(negotiate(), "disc/granted", "GRANTED");
  const OtaJournal::Session before = s_session.session();
  const size_t n = helloCount();
  s_mqtt.io.up = false;  // the broker closed the connection
  appIteration();
  appIteration();
  appIteration();
  check(noSession() && NgMqtt::sessionState() == State::Disconnected, "disc/dropped",
        "MQTT down: DISCONNECTED, grant and challenge gone");
  advance(400000);
  appIteration();
  check(helloCount() == n, "disc/silent", "no hello without a connection");
  advance(5000);
  check(establish(), "disc/reconnect", "reconnected");
  const Hello h = lastHello();
  check(h.ok && h.reason == "connect" && h.hello_seq == 1 && h.challenge.empty() &&
            h.conn_seq == before.conn.conn_seq + 1 && liveIdentity(h) && h.nonce != hexOf(before.conn.session_nonce, 16),
        "disc/fresh_hello", "connect, hello_seq 1, no old challenge, next conn_seq, fresh nonce");
  // The old grant on the new connection: SessionMismatch.
  const size_t d = g_decisions.size();
  Head old = Head{hexOf(before.conn.node_id, 3), hexOf(before.conn.boot_id, 16),
                  hexOf(before.conn.session_nonce, 16), before.conn.conn_seq};
  deliver(kGrantTopic, grantFor(old, 12));
  deliver(kGrantTopic, challengeFor(old, kC1));
  appIteration();
  check(g_decisions.size() == d + 2 && g_decisions[d].d == Disposition::SessionMismatch &&
            g_decisions[d + 1].d == Disposition::SessionMismatch && s_session.state() == State::HelloWait,
        "disc/old_messages", "delayed messages of the old connection: SessionMismatch");

  // Duplicate CONNACK on a GRANTED connection: a new connection.
  check(challengeNow(kC1) == Disposition::ChallengeStored && grantNow(12) == Disposition::GrantApplied,
        "dup/granted", "GRANTED");
  const uint32_t seq = s_session.session().conn.conn_seq;
  queue(connack());
  appIteration();
  const Hello d2 = lastHello();
  check(s_session.state() == State::HelloWait && s_session.session().conn.conn_seq == seq + 1, "dup/new_identity",
        "second CONNACK: grant dropped, next conn_seq");
  check(d2.reason == "connect" && d2.hello_seq == 1 && d2.challenge.empty() && liveIdentity(d2), "dup/connect_hello",
        "a connect hello for the new identity, without the old challenge");
}

// ---- 9. Wi-Fi loss before, during and after negotiation --------------------------------------------

static void testWifiLoss() {
  // Before: after the challenge, before the grant; the grant arrives buffered.
  if (!s_mqtt.connected()) establish();
  check(challengeNow(kC1) == Disposition::ChallengeStored, "wl/before_setup", "challenge stored");
  const Head live = liveHead();
  deliver(kGrantTopic, grantFor(live, 12));  // buffered on the old transport
  const size_t d = g_decisions.size(), n = helloCount();
  WiFi.deliver(ARDUINO_EVENT_WIFI_STA_DISCONNECTED);
  check(s_session.state() == State::HelloWait && NgMqtt::sessionState() == State::Disconnected, "wl/before_exposed",
        "the event alone: Tracker untouched, but every outside reader sees DISCONNECTED");
  appIteration();
  check(noSession(), "wl/before_dropped", "dropped while Wi-Fi is down");
  WiFi.deliver(ARDUINO_EVENT_WIFI_STA_GOT_IP);
  appIteration();
  appIteration();
  check(g_decisions.size() == d && helloCount() == n, "wl/before_buffered",
        "the buffered grant is never read; nothing sent on the old identity");
  check(establish() && lastHello().reason == "connect" && lastHello().challenge.empty(), "wl/before_renegotiate",
        "a fresh negotiation starts (connect, no challenge)");

  // During: the loss is observed while the library processes one buffer:
  // challenge (before), then grant, duplicate CONNACK, grant (after).
  check(challengeNow(kC1) == Disposition::ChallengeStored, "wl/during_setup", "challenge stored");
  const Head h2 = liveHead();
  deliver(kCmd, "{\"cmd\":\"ping\"}");
  deliver(kGrantTopic, grantFor(h2, 12));
  queue(connack());
  deliver(kGrantTopic, grantFor(h2, 13));
  const size_t d2 = g_decisions.size(), n2 = helloCount();
  const int legacy = g_legacy, fills = g_rng.fills;
  // The event task preempts while the legacy handler runs.
  NgMqtt::onMessage([](const String& t, const String&) {
    ++g_legacy;
    g_legacyTopics.push_back(t);
    WiFi.deliver(ARDUINO_EVENT_WIFI_STA_DISCONNECTED);
  });
  NgMqtt::loop();
  collect();
  NgMqtt::onMessage([](const String& t, const String&) {
    ++g_legacy;
    g_legacyTopics.push_back(t);
  });
  check(g_legacy == legacy + 1, "wl/during_legacy", "the legacy message before the loss keeps its path");
  check(g_decisions.size() == d2 && !s_session.session().grant.applied, "wl/during_no_grant",
        "no grant after the observed loss reaches the decision point");
  check(g_rng.fills == fills && noSession() && !s_mqtt.connected(), "wl/during_connack",
        "the duplicate CONNACK opens no session; the client stops reading");
  check(helloCount() == n2, "wl/during_no_hello", "no hello after the loss (serviceSession applies it first)");
  WiFi.deliver(ARDUINO_EVENT_WIFI_STA_GOT_IP);
  appIteration();
  appIteration();
  check(establish() && negotiate(), "wl/during_renegotiate", "renegotiated to GRANTED on a new connection");

  // During, with a hello due and nothing in the buffer that ends the
  // session itself: the loss observed in the pump must end the session
  // before serviceSession (same NgMqtt::loop() call) could send a hello
  // with the old identity.
  deliver(kCmd, "{\"cmd\":\"ping\"}");
  uint32_t seqBefore = 0, seqAfter = 0;
  const uint32_t connBefore = s_hello.conn();
  s_hello.nextSeq(&seqBefore);
  g_hostMillis += 400000;  // a refresh is due; no iteration runs meanwhile
  NgMqtt::onMessage([](const String& t, const String&) {
    ++g_legacy;
    g_legacyTopics.push_back(t);
    WiFi.deliver(ARDUINO_EVENT_WIFI_STA_DISCONNECTED);
  });
  NgMqtt::loop();
  NgMqtt::onMessage([](const String& t, const String&) {
    ++g_legacy;
    g_legacyTopics.push_back(t);
  });
  s_hello.nextSeq(&seqAfter);
  check(noSession() && s_hello.conn() == connBefore && seqAfter == seqBefore, "wl/during_due",
        "the session is dropped first: the due hello is never built or counted with the old identity");
  WiFi.deliver(ARDUINO_EVENT_WIFI_STA_GOT_IP);
  appIteration();
  appIteration();
  check(establish() && negotiate(), "wl/during_due_renegotiate", "renegotiated");

  // Inside the grant handler: the loss arrives after the dispatch gate let a
  // grant through, while the Tracker applies it (the event task preempts the
  // owner). That grant is applied, but no reader may see authority from it:
  // sessionState() reports Disconnected at once, the next buffered grant of
  // the same pump is never decided, no hello carries the identity, and the
  // session is retired in the same NgMqtt::loop().
  {
    static State seenInHandler = State::Granted;
    static bool fired = false;
    fired = false;
    const Head h5 = liveHead();
    deliver(kGrantTopic, grantFor(h5, 20));
    deliver(kGrantTopic, grantFor(h5, 21));
    const size_t d5 = g_decisions.size(), n5 = helloCount();
    s_v1Owner = [](void* ctx, const OtaIngress::V1Message& m) {
      recordingOwner(ctx, m);
      if (!fired && m.channel == OtaProtocol::Channel::Grant) {
        fired = true;
        WiFi.deliver(ARDUINO_EVENT_WIFI_STA_DISCONNECTED);
        seenInHandler = NgMqtt::sessionState();
      }
    };
    NgMqtt::loop();
    collect();
    s_v1Owner = recordingOwner;
    check(g_decisions.size() == d5 + 1 && g_decisions.back().d == Disposition::GrantApplied, "wl/in_handler_one",
          "only the grant already inside the handler was decided; the next one never reached it");
    check(seenInHandler == State::Disconnected, "wl/in_handler_masked",
          "from the loss on, sessionState() reports no authority, even before retirement");
    check(noSession() && !s_mqtt.connected() && helloCount() == n5, "wl/in_handler_retired",
          "retired in the same loop(); no hello with the old identity");
    WiFi.deliver(ARDUINO_EVENT_WIFI_STA_GOT_IP);
    appIteration();
    appIteration();
    check(establish() && negotiate(), "wl/in_handler_renegotiate", "renegotiated on a new connection");
  }

  // After: GRANTED, then a fast down/up between two loop iterations that
  // polling never sees, with a buffered grant and a stray CONNACK on the
  // surviving socket.
  const OtaJournal::Session g = s_session.session();
  const int socket = s_mqtt.io.socket, modeCalls = WiFi.modeCalls;
  deliver(kGrantTopic, grantFor(liveHead(), 14));
  queue(connack());
  const size_t d3 = g_decisions.size();
  const int fills3 = g_rng.fills;
  WiFi.deliver(ARDUINO_EVENT_WIFI_STA_DISCONNECTED);
  WiFi.deliver(ARDUINO_EVENT_WIFI_STA_GOT_IP, false);
  check(WiFi.status() == WL_CONNECTED && s_mqtt.io.up, "wl/flap_status", "WiFi.status() WL_CONNECTED again");
  appIteration();
  check(WiFi.modeCalls == modeCalls && WifiManager::connected(), "wl/flap_polling_missed",
        "control: WifiManager's polling never left CONNECTED");
  check(noSession() && g_decisions.size() == d3 && g_rng.fills == fills3, "wl/flap_dropped",
        "GRANTED dropped; buffered grant and CONNACK never processed");
  appIteration();
  check(!s_mqtt.io.up && s_mqtt.io.incoming.empty(), "wl/flap_retired", "the old socket closed, buffer dropped");
  check(establish() && s_mqtt.io.socket > socket && s_session.session().conn.conn_seq == g.conn.conn_seq + 1,
        "wl/flap_new", "only a new TCP connection gives a new identity");
  const Hello h = lastHello();
  check(h.reason == "connect" && h.challenge.empty() && h.nonce != hexOf(g.conn.session_nonce, 16), "wl/flap_hello",
        "and a fresh connect hello: the old challenge and nonce are gone");
  check(s_session.state() == State::HelloWait, "wl/flap_not_granted", "not GRANTED until a new grant");
  // The old identity's grant cannot apply.
  const size_t d4 = g_decisions.size();
  Head old = Head{hexOf(g.conn.node_id, 3), hexOf(g.conn.boot_id, 16), hexOf(g.conn.session_nonce, 16),
                  g.conn.conn_seq};
  deliver(kGrantTopic, grantFor(old, 15));
  appIteration();
  check(g_decisions.size() == d4 + 1 && g_decisions.back().d == Disposition::SessionMismatch, "wl/old_grant",
        "SessionMismatch at the decision point");
}

// ---- 10. repeated and delayed events ---------------------------------------------------------------

static void testRepeated() {
  check(negotiate(), "rep/granted", "GRANTED");
  const int stops = s_mqtt.io.stops, discb = g_disconnectCbs;
  for (int i = 0; i < 3; ++i) WiFi.deliver(ARDUINO_EVENT_WIFI_STA_DISCONNECTED);
  WiFi.deliver(ARDUINO_EVENT_WIFI_STA_LOST_IP);
  for (int i = 0; i < 3; ++i) appIteration();
  check(noSession() && s_mqtt.io.stops == stops, "rep/down", "dropped; no pump while down");
  WiFi.deliver(ARDUINO_EVENT_WIFI_STA_GOT_IP, true);
  appIteration();
  appIteration();
  check(s_mqtt.io.stops == stops + 1 && g_disconnectCbs == discb + 1, "rep/once",
        "several losses in one outage: one retirement, one disconnect callback");
  check(negotiate(), "rep/renegotiated", "GRANTED again");
  const uint32_t seq = s_session.session().conn.conn_seq;
  WiFi.deliver(ARDUINO_EVENT_WIFI_STA_LOST_IP);  // delivered late, after the new connection is up
  WiFi.deliver(ARDUINO_EVENT_WIFI_STA_GOT_IP);
  appIteration();
  check(noSession(), "rep/delayed", "a delayed loss event still drops the session (conservative)");
  check(establish() && s_session.session().conn.conn_seq == seq + 1, "rep/delayed_fresh", "next conn_seq");
}

// ---- 11. restart flush -----------------------------------------------------------------------------

static void testRestartFlush() {
  check(negotiate(), "flush/granted", "GRANTED");
  deliver(kGrantTopic, grantFor(liveHead(), 15));
  const size_t d = g_decisions.size(), n = helloCount();
  const int reads = s_mqtt.io.nonEmptyReads;
  WiFi.deliver(ARDUINO_EVENT_WIFI_STA_DISCONNECTED);
  WiFi.deliver(ARDUINO_EVENT_WIFI_STA_GOT_IP);
  for (int i = 0; i < 10; ++i) NgMqtt::loop();  // main.cpp's flush loop
  collect();
  check(noSession() && g_decisions.size() == d && helloCount() == n, "flush/retired",
        "the flush loop's pumps retire first: nothing decided, nothing sent");
  check(s_mqtt.io.nonEmptyReads == reads, "flush/not_read",
        "the old transport is not even read: retirement precedes the pump");
  establish();
}

// ---- 12. evidence unavailable ----------------------------------------------------------------------

static void testEvidence() {
  dropMqtt();
  advance(5000);
  g_evOk = false;
  establish();
  const uint32_t c = s_session.session().conn.conn_seq;
  check(helloCountFor(c) == 0 && s_session.state() == State::HelloWait, "ev/deferred",
        "no evidence: no hello (the session stays HELLO_WAIT)");
  g_evOk = true;
  advance(14000);
  appIteration();
  check(helloCountFor(c) == 0, "ev/held", "held 15 s after a failed attempt");
  advance(1000);
  appIteration();
  check(helloCountFor(c) == 1 && lastHello().reason == "connect" && lastHello().hello_seq == 1, "ev/recovered",
        "then the connect hello, hello_seq not consumed");
  g_ev.running_slot = OtaJournal::kRunningSlotUnknown;  // not reportable (factory / unknown partition)
  check(challengeNow(kC1) == Disposition::ChallengeStored && helloCountFor(c) == 1, "ev/unencodable",
        "an unreportable value: no hello at all, nothing guessed");
  defaultEvidence();
  advance(15000);
  appIteration();
  check(helloCountFor(c) == 2 && lastHello().challenge == kC1 && lastHello().hello_seq == 2, "ev/after",
        "once reportable: the retry with the echo, hello_seq 2");
}

// ---- 13. OTA stays disabled, legacy keeps working ---------------------------------------------------

static const char* kOtaV1 =
    "{\"artifact_sha256\":\"6f0c2a7d9e1b4c3a8d5f6e7a0b1c2d3e4f5a6b7c8d9e0f1a2b3c4d5e6f708192\",\"cmd\":\"ota\","
    "\"command_id\":\"cmd_5a1b2c3d4e5f6071\",\"fingerprint\":"
    "\"63f63d93b6ffc225789630a1aba7fc295fc59784a611f0b208417cde09f3f72e\",\"firmware_target\":\"esp32\","
    "\"node_generation\":\"gen_7c2e9a41d05b38f6e1a2c3d4b5f60718\",\"op_seq\":5,\"ota_v\":1,\"size\":1084704,"
    "\"target_build_hash\":\"4be1c7d\",\"target_version\":\"0.2.0\",\"url\":\"http://nodegarden.local:8000/api/ota/"
    "artifacts/6f0c2a7d9e1b4c3a8d5f6e7a0b1c2d3e4f5a6b7c8d9e0f1a2b3c4d5e6f708192.bin\"}";

static void testOtaDisabled() {
  check(negotiate(), "ota/granted", "GRANTED with ota_v 1");
  const size_t pubs = g_pubs.size(), d = g_decisions.size();
  const int legacy = g_legacy;
  deliver(kCmd, kOtaV1);
  appIteration();
  check(s_v1.error == OtaProtocol::Error::None && s_v1.kind == OtaProtocol::Kind::Ota, "ota/valid",
        "control: a codec-valid v1 `ota` for this node reached the owner");
  check(g_pubs.size() == pubs && g_decisions.size() == d && g_legacy == legacy, "ota/ignored",
        "ignored: nothing published (no admission_request, no rejected), no session input, not legacy");
  check(s_session.state() == State::Granted, "ota/state", "the session is unchanged");
  // Legacy commands, including the H3-B `ota` without ota_v, keep the legacy path.
  deliver(kCmd, "{\"cmd\":\"ota\",\"url\":\"http://x/y.bin\"}");
  deliver(kCmd, "{\"cmd\":\"config\",\"config_version\":2}");
  appIteration();
  check(g_legacy == legacy + 2, "ota/legacy", "legacy commands still reach the legacy handler (P2 route intact)");
}

// ---- 14. no recursion, the event never touches the Tracker -------------------------------------------

static void testNoRecursion() {
  check(s_mqtt.io.usedWhileBusy == 0, "rec/transport", "no callback touched the transport (no nested pump)");
  check(s_reentered == 0, "rec/reentered", "no nested message callback");
  if (s_session.state() != State::Granted) negotiate();
  const OtaJournal::Session before = s_session.session();
  for (int i = 0; i < 4; ++i)
    WiFi.deliver(i % 2 ? ARDUINO_EVENT_WIFI_STA_GOT_IP : ARDUINO_EVENT_WIFI_STA_DISCONNECTED);
  check(std::memcmp(&before, &s_session.session(), sizeof before) == 0 && s_mqtt.connected(), "rec/event_inert",
        "events alone change neither the Tracker nor the client");
  appIteration();
  check(noSession(), "rec/applied", "the application task applies them");
  establish();
}

// ---- 14a. the outbound budget: at most two unacknowledged hellos ----------------------------------------

// A fresh connection whose `connect` hello the broker acknowledged.
static bool freshConnection() {
  g_brokerAcks = true;
  dropMqtt();
  advance(5000);
  const bool ok = establish();
  appIteration();
  return ok && heldHellos() == 0;
}

// The oldest withheld PUBACK, now (none withheld: nothing).
static void ackOldest() {
  if (!g_withheld.empty()) puback(g_withheld.front());
}

// The most recent PUBLISH / hello as the broker saw it (none: empty).
static Pub lastPub() { return g_pubs.empty() ? Pub() : g_pubs.back(); }
static Pub lastHelloPub() {
  const std::vector<Pub> h = hellos();
  return h.empty() ? Pub() : h.back();
}

// Every withheld PUBACK, in order, and the broker acknowledges again.
static void ackAll() {
  g_brokerAcks = true;
  while (!g_withheld.empty()) puback(g_withheld.front());
  appIteration();
  appIteration();
}

static void testOutboundBudget() {
  check(freshConnection() && s_mqtt.queueSize() == 0, "budget/acked",
        "an acknowledged hello holds no slot and leaves nothing in the outbox");
  const uint32_t conn = s_session.session().conn.conn_seq;

  // No PUBACK: the retries at 15 s and 30 s take both slots; every later
  // retry waits. No hello_seq is used while waiting, nothing is counted.
  g_brokerAcks = false;
  const size_t n = helloCount();
  advance(15000);
  appIteration();
  advance(30000);
  appIteration();
  const uint32_t seq2 = lastHello().hello_seq;
  check(helloCount() == n + 2 && heldHellos() == 2 && s_mqtt.queueSize() == 2, "budget/two_held",
        "two unacknowledged retries: both slots held, two packets in the outbox");
  const uint32_t waits = s_helloWaits;
  size_t maxQueue = 0;
  for (int i = 0; i < 1000; ++i) {
    advance(60000);
    appIteration();
    if (s_mqtt.queueSize() > maxQueue) maxQueue = s_mqtt.queueSize();
  }
  std::printf("budget: 1000 retry intervals without PUBACK: hellos +%zu, outbox max %zu, waits %u\n",
              helloCount() - n, maxQueue, (unsigned)(s_helloWaits - waits));
  check(helloCount() == n + 2 && maxQueue == 2 && s_helloWaits >= waits + 1000 && s_mqtt.connected() &&
            s_session.state() == State::HelloWait,
        "budget/bounded", "1000 retry intervals without PUBACK: no third hello, the outbox stays at 2, still HELLO_WAIT");

  // A late PUBACK frees one slot; the waiting retry goes out on the next
  // service with the next hello_seq.
  ackOldest();
  appIteration();
  check(helloCount() == n + 3 && lastHello().hello_seq == seq2 + 1 && lastHello().reason == "retry" &&
            liveIdentity(lastHello()) && heldHellos() == 2 && s_mqtt.queueSize() == 2,
        "budget/late_puback", "a late PUBACK frees one slot: the waiting retry is sent, hello_seq not skipped");

  // Reconnect with both slots held: the library keeps both PUBLISH packets
  // and resends them on the new connection (T-2 replays, unchanged). The new
  // connection's `connect` waits for a slot instead of adding a third packet.
  dropMqtt();
  advance(5000);
  check(establish(), "budget/reconnect", "a new connection");
  appIteration();
  const uint32_t conn2 = s_session.session().conn.conn_seq;
  check(conn2 == conn + 1 && helloCountFor(conn2) == 0 && heldHellos() == 2 && s_mqtt.queueSize() == 2 &&
            g_withheld.size() == 2,
        "budget/reconnect_held", "both old hellos resent, still held; the new connect hello waits");
  ackAll();
  const Hello c2 = lastHello();
  check(helloCountFor(conn2) == 1 && c2.reason == "connect" && c2.hello_seq == 1 && liveIdentity(c2) &&
            heldHellos() == 0 && s_mqtt.queueSize() == 0,
        "budget/reconnect_progress", "their PUBACKs on the new connection free both slots; connect follows");

  // Challenge echo under the budget: the `connect` hello unacknowledged, the
  // echo still goes out at once (second slot). A further challenge while
  // both are held waits for a PUBACK, then the echo of the newest goes out.
  check(freshConnection(), "budget/echo_fresh", "a fresh connection");
  g_brokerAcks = false;
  dropMqtt();
  advance(5000);
  check(establish() && heldHellos() == 1, "budget/echo_connect_held", "connect hello unacknowledged");
  check(challengeNow(kC1) == Disposition::ChallengeStored && lastHello().challenge == kC1 &&
            lastHello().reason == "retry" && heldHellos() == 2,
        "budget/echo_sent", "the echo uses the second slot at once");
  const size_t e = helloCount();
  check(challengeNow(kC2) == Disposition::ChallengeStored && helloCount() == e, "budget/echo_waits",
        "a newer challenge while both slots are held: its echo waits");
  ackOldest();
  appIteration();
  check(helloCount() == e + 1 && lastHello().challenge == kC2 && liveIdentity(lastHello()),
        "budget/echo_after_puback", "after a PUBACK the echo of the stored challenge goes out");
  ackAll();
  check(grantNow(31) == Disposition::GrantApplied && s_session.state() == State::Granted, "budget/granted",
        "the handshake completes: GRANTED");

  // Refresh under the budget: GRANTED stays GRANTED while refreshes wait;
  // nothing is acknowledged or granted on the node's own initiative.
  g_brokerAcks = false;
  const size_t r = helloCount();
  for (int i = 0; i < 3; ++i) {
    advance(300000);
    appIteration();
  }
  check(helloCount() == r + 2 && heldHellos() == 2 && s_session.state() == State::Granted &&
            s_session.session().grant.grant_rev == 31,
        "budget/refresh", "two unacknowledged refreshes, the third waits; the grant is unchanged");
  ackAll();
  check(helloCount() == r + 3 && lastHello().reason == "refresh" && heldHellos() == 0, "budget/refresh_resumes",
        "acknowledged: the waiting refresh goes out");

  // Publication refused by the library (low memory): no slot is held, no
  // hello_seq used, the next attempt waits kRetryFirstMs.
  check(freshConnection(), "budget/fail_fresh", "a fresh connection");
  const uint32_t s1 = lastHello().hello_seq;
  const size_t f = helloCount();
  g_emcMinFreeMemory = ~0ul;
  advance(15000);
  appIteration();
  g_emcMinFreeMemory = 16384;
  check(helloCount() == f && heldHellos() == 0 && s_mqtt.queueSize() == 0, "budget/fail_none",
        "a refused publish holds no slot and queues nothing");
  advance(14999);
  appIteration();
  check(helloCount() == f, "budget/fail_wait", "the next attempt waits 15 s after the failure");
  advance(1);
  appIteration();
  appIteration();  // the broker's PUBACK is read
  check(helloCount() == f + 1 && lastHello().hello_seq == s1 + 1 && heldHellos() == 0, "budget/fail_recovers",
        "then it is sent, with the hello_seq the refused attempt did not use");

  // Packets gone without a PUBACK (the library's clearQueue(true), which
  // NodeGarden never calls): hellos no longer in the outbox hold nothing.
  g_brokerAcks = false;
  advance(30000);
  appIteration();
  advance(60000);
  appIteration();
  check(heldHellos() == 2, "budget/orphan_held", "two unacknowledged retries held");
  s_mqtt.clearQueue(true);
  g_withheld.clear();
  check(heldHellos() == 0, "budget/orphan_freed", "hellos cleared from the outbox hold nothing");
  const size_t o = helloCount();
  advance(60000);
  appIteration();
  check(helloCount() == o + 1 && liveIdentity(lastHello()), "budget/orphan_progress", "the next retry is sent");
  ackAll();
}

// Retained discovery uses the same client as the session, with a separate budget.
static void testDiscoveryBudget() {
  const char* topic = "nodegarden/unprovisioned/3c71bf/hardware_info";
  check(freshConnection() && s_mqtt.queueSize() == 0, "discovery/fresh", "nothing outstanding");
  g_brokerAcks = false;
  check(NgMqtt::publishRetained(topic, "first") && NgMqtt::publishRetained(topic, "refresh"),
        "discovery/enqueue", "initial announcement and refresh accepted");
  appIteration();
  const Pub refresh = lastPub();
  check(refresh.topic == topic && refresh.qos == 1 && refresh.retain && refresh.payload == "refresh",
        "discovery/retained", "retained QoS 1 refresh reached the broker");
  size_t extra = 0;
  for (int i = 0; i < 180; ++i) extra += NgMqtt::publishRetained(topic, "refresh");
  check(extra == 0 && s_mqtt.queueSize() == 2, "discovery/bounded", "no third announcement without PUBACK");

  dropMqtt();
  advance(5000);
  check(establish(), "discovery/reconnect", "reconnected");
  appIteration();
  check(heldHellos() == 1 && !NgMqtt::publishRetained(topic, "new scan"), "discovery/held",
        "reconnect preserves both discovery slots without blocking the session hello");
  ackOldest();
  appIteration();
  check(NgMqtt::publishRetained(topic, "new scan") && !NgMqtt::publishRetained(topic, "refresh"),
        "discovery/resume", "one late PUBACK frees exactly one slot for the current scan");
  appIteration();
  check(lastPub().topic == topic && lastPub().payload == "new scan",
        "discovery/retry", "the new announcement reached the broker after reconnect");
  const size_t beforeClear = g_pubs.size();
  check(NgMqtt::publishRetained(topic, "") && NgMqtt::publish("nodegarden/3c71bf/status", "ready"),
        "discovery/clear", "provisioning can still clear the retained report and publish status");
  appIteration();
  check(std::any_of(g_pubs.begin() + beforeClear, g_pubs.end(), [topic](const Pub& p) {
          return p.topic == topic && p.payload.empty() && p.retain && p.qos == 1;
        }), "discovery/cleared", "the broker received the empty retained message");
  ackAll();
  check(s_mqtt.queueSize() == 0, "discovery/drained", "the outbox drains after PUBACKs");
}

// ---- 14c. packet ids are not identities: another packet's PUBACK frees no hello slot ---------------------

// The library and the wrapper log every refused allocation; tens of
// thousands of them stay out of the test log (stdout and stderr).
struct Quiet {
  int saved[2];
  Quiet() {
    std::fflush(stdout);
    std::fflush(stderr);
    std::cout.flush();
    const int null = open("/dev/null", O_WRONLY);
    for (int fd = 1; fd <= 2; ++fd) {
      saved[fd - 1] = dup(fd);
      dup2(null, fd);
    }
    close(null);
  }
  ~Quiet() {
    std::fflush(stdout);
    std::fflush(stderr);
    std::cout.flush();
    for (int fd = 1; fd <= 2; ++fd) {
      dup2(saved[fd - 1], fd);
      close(saved[fd - 1]);
    }
  }
};

// Uses up packet ids without leaving a packet, so that the library's next
// allocation gets `target` (`last` is the id it allocated most recently),
// after `wraps` further full turns of the id space (1..65535). Each is a
// legacy publish, SUBSCRIBE or UNSUBSCRIBE through the production wrapper
// whose allocation the library refuses (low memory): 1.7.3 draws the id
// first. Returns how many the library accepted (0 expected).
static int burnIdsTo(uint16_t last, uint16_t target, uint32_t wraps = 0) {
  const uint32_t n = (target + 2u * 65535u - last - 1u) % 65535u + wraps * 65535u;
  int accepted = 0;
  Quiet q;
  g_emcMinFreeMemory = ~0ul;
  for (uint32_t i = 0; i < n; ++i) {
    switch (i % 3) {
      case 0: accepted += NgMqtt::publish("nodegarden/3c71bf/status", "legacy"); break;
      case 1: accepted += NgMqtt::subscribe("nodegarden/3c71bf/x", 1); break;
      default: accepted += NgMqtt::unsubscribe("nodegarden/3c71bf/x"); break;
    }
  }
  g_emcMinFreeMemory = 16384;
  return accepted;
}

static void dropWithheld(uint16_t pid) {
  for (size_t i = 0; i < g_withheld.size(); ++i) {
    if (g_withheld[i] == pid) {
      g_withheld.erase(g_withheld.begin() + static_cast<long>(i));
      return;
    }
  }
}

static void testPacketIdAlias() {
  // The review's counterexample. 1.7.3 increments and wraps its packet id
  // without looking at the outbox, also for an allocation it then refuses,
  // so a hello can get the id of an older legacy packet still outstanding.
  // Nothing private is set and no callback is called by the test: the
  // broker's bytes go through the library's parser to cbPublish.
  check(freshConnection() && s_mqtt.queueSize() == 0, "alias/fresh", "nothing outstanding");
  g_brokerAcks = false;
  check(NgMqtt::publish("nodegarden/3c71bf/status", "legacy"), "alias/legacy", "a legacy QoS 1 publish");
  appIteration();
  const uint16_t legacyId = lastPub().pid;
  check(s_mqtt.queueSize() == 1 && g_withheld.size() == 1, "alias/legacy_held", "its PUBACK withheld");
  check(burnIdsTo(legacyId, legacyId) == 0 && s_mqtt.queueSize() == 1, "alias/wrapped",
        "65534 refused publish / SUBSCRIBE / UNSUBSCRIBE allocations leave no packet; the legacy one stays "
        "outstanding across the wrap");
  advance(60000);
  appIteration();
  const Pub h1 = lastHelloPub();
  check(h1.pid == legacyId && !h1.dup && heldHellos() == 1 && s_mqtt.queueSize() == 2, "alias/same_id",
        "the next hello gets the id of the legacy packet still outstanding");
  advance(60000);
  appIteration();
  const Pub h2 = lastHelloPub();
  check(heldHellos() == 2 && s_mqtt.queueSize() == 3, "alias/two_held", "legacy + two hellos, both slots held");

  // The legacy packet's PUBACK: the library removes the legacy packet (the
  // first PUBLISH) and reports its id, the id h1 also has. No slot frees.
  puback(legacyId);
  appIteration();
  std::printf("alias: legacy PUBACK id %u: outbox %zu (hellos), held %zu\n", (unsigned)legacyId,
              s_mqtt.queueSize(), heldHellos());
  check(s_mqtt.queueSize() == 2 && heldHellos() == 2, "alias/legacy_ack",
        "the legacy PUBACK removes the legacy packet and frees no hello slot");
  const size_t n = helloCount();
  size_t maxQueue = 0;
  for (int i = 0; i < 100; ++i) {
    advance(60000);
    appIteration();
    if (s_mqtt.queueSize() > maxQueue) maxQueue = s_mqtt.queueSize();
  }
  check(helloCount() == n && maxQueue == 2 && heldHellos() == 2, "alias/bounded",
        "100 further retry intervals: every retry waits, never a third hello in the outbox");

  // The hello's own PUBACK (same id) frees exactly its slot; the waiting
  // retry goes out.
  puback(h1.pid);
  appIteration();
  const Pub h3 = lastHelloPub();
  check(helloCount() == n + 1 && heldHellos() == 2 && s_mqtt.queueSize() == 2 && liveIdentity(lastHello()),
        "alias/hello_ack", "the first hello's PUBACK frees one slot; the waiting retry is sent");

  // A duplicate of that PUBACK and an unrelated SUBACK carrying a held
  // hello's id: the library removes nothing, no slot frees.
  queue(Bytes{0x40, 0x02, static_cast<uint8_t>(h1.pid >> 8), static_cast<uint8_t>(h1.pid & 0xFF)});
  queue(Bytes{0x90, 0x03, static_cast<uint8_t>(h2.pid >> 8), static_cast<uint8_t>(h2.pid & 0xFF), 0x01});
  appIteration();
  check(helloCount() == n + 1 && heldHellos() == 2 && s_mqtt.queueSize() == 2, "alias/dup_unrelated",
        "a duplicate PUBACK and a SUBACK with a held hello's id change nothing");

  // An UNSUBSCRIBE (config_handler's, on provisioning) that gets h2's id:
  // the library's UNSUBACK removes the first packet with that id of any
  // type, here h2, without an onPublish. The budget reads the outbox: h2 is
  // gone, h3 is still there.
  check(burnIdsTo(h3.pid, h2.pid) == 0 && NgMqtt::unsubscribe("nodegarden/unprovisioned/3c71bf/cmd") &&
            s_mqtt.queueSize() == 3,
        "alias/unsub_same_id", "an UNSUBSCRIBE with h2's id");
  appIteration();
  queue(Bytes{0xB0, 0x02, static_cast<uint8_t>(h2.pid >> 8), static_cast<uint8_t>(h2.pid & 0xFF)});
  appIteration();
  dropWithheld(h2.pid);  // gone from the outbox: the broker will not see it again
  check(s_mqtt.queueSize() == 2 && heldHellos() == 1 && helloCount() == n + 1, "alias/unsuback",
        "the UNSUBACK removes h2 without a callback: only h3 counts");
  advance(60000);
  appIteration();
  check(heldHellos() == 2 && s_mqtt.queueSize() == 3 && helloCount() == n + 2, "alias/after_unsuback_retry",
        "the next retry takes h2's place: two hellos in the outbox, never three");
  advance(60000);
  appIteration();
  check(helloCount() == n + 2 && heldHellos() == 2 && s_mqtt.queueSize() == 3, "alias/after_unsuback_waits",
        "the retry after it waits");
  puback(h3.pid);
  appIteration();
  check(helloCount() == n + 3 && heldHellos() == 2 && s_mqtt.queueSize() == 3 && liveIdentity(lastHello()),
        "alias/after_unsuback_ack", "h3's PUBACK removes h3; the waiting retry is sent");

  // A reconnect drops the UNSUBSCRIBE and keeps the hellos (resent, DUP);
  // their PUBACKs empty the outbox and the connect hello follows.
  dropMqtt();
  advance(5000);
  check(establish(), "alias/reconnect1", "a new connection");
  ackAll();
  check(heldHellos() == 0 && s_mqtt.queueSize() == 0 && helloCountFor(s_session.session().conn.conn_seq) == 1,
        "alias/drained1", "nothing held, the new connect hello acknowledged");

  // Across a reconnect, three further turns of the id space, a refused
  // hello, and the legacy packet's PUBACK arriving first on the new
  // connection. Ids repeat; accounting does not use them.
  g_brokerAcks = false;
  check(NgMqtt::publish("nodegarden/3c71bf/status", "legacy"), "alias/legacy2", "a legacy QoS 1 publish");
  appIteration();
  const uint16_t legacy2 = lastPub().pid;
  check(burnIdsTo(legacy2, legacy2, 2) == 0 && s_mqtt.queueSize() == 1, "alias/wrapped3",
        "65534 + 2 x 65535 refused allocations; the legacy packet stays");
  advance(60000);
  appIteration();
  const Pub ha = lastHelloPub();
  check(ha.pid == legacy2 && heldHellos() == 1 && s_mqtt.queueSize() == 2, "alias/same_id2",
        "a hello with the legacy packet's id");
  const size_t r = helloCount();
  g_emcMinFreeMemory = ~0ul;
  advance(60000);
  appIteration();
  g_emcMinFreeMemory = 16384;
  check(helloCount() == r && heldHellos() == 1 && s_mqtt.queueSize() == 2, "alias/refused",
        "a refused hello: nothing queued, nothing held");
  advance(15000);
  appIteration();
  check(helloCount() == r + 1 && heldHellos() == 2 && s_mqtt.queueSize() == 3, "alias/two_held2",
        "the retry after the refusal takes the second slot");
  dropMqtt();
  advance(5000);
  check(establish(), "alias/reconnect2", "a new connection");
  appIteration();
  const uint32_t conn = s_session.session().conn.conn_seq;
  check(heldHellos() == 2 && s_mqtt.queueSize() == 3 && helloCountFor(conn) == 0 && g_withheld.size() == 3,
        "alias/reconnect_held", "legacy and both hellos resent (DUP), still held; the connect hello waits");
  puback(legacy2);
  appIteration();
  check(heldHellos() == 2 && s_mqtt.queueSize() == 2 && helloCountFor(conn) == 0, "alias/reconnect_legacy_ack",
        "the legacy PUBACK on the new connection frees no slot");
  puback(ha.pid);
  appIteration();
  check(helloCountFor(conn) == 1 && lastHello().reason == "connect" && liveIdentity(lastHello()) &&
            heldHellos() == 2 && s_mqtt.queueSize() == 2,
        "alias/reconnect_hello_ack", "the old hello's PUBACK (same id) frees its slot; connect is sent");
  ackAll();
  check(heldHellos() == 0 && s_mqtt.queueSize() == 0, "alias/drained", "every PUBACK in: nothing held");
  check(negotiate(), "alias/granted", "the session still negotiates to GRANTED");
}

// ---- 14d. liveness: hellos removed without a callback, under continuous traffic ------------------------

// Packets of `type` (high nibble) the client has written so far.
static size_t sentOfType(uint8_t type) {
  const Bytes& w = s_mqtt.io.written;
  size_t pos = 0, count = 0;
  while (pos < w.size()) {
    const uint8_t t = w[pos++] & 0xF0;
    size_t len = 0, mul = 1;
    uint8_t b = 0;
    do {
      b = w[pos++];
      len += static_cast<size_t>(b & 0x7F) * mul;
      mul *= 128;
    } while ((b & 0x80) && pos < w.size());
    if (t == type) ++count;
    pos += len;
  }
  return count;
}

// Hellos the broker received as a first send (a resend carries DUP).
static size_t firstSends() {
  size_t n = 0;
  for (const Pub& p : hellos()) n += p.dup ? 0 : 1;
  return n;
}

static void unsuback(uint16_t id) {
  queue(Bytes{0xB0, 0x02, static_cast<uint8_t>(id >> 8), static_cast<uint8_t>(id & 0xFF)});
}

// Past the library's own ack timeout (the 10 s default; NodeGarden never
// changes it). Its timers read steady_clock on Linux, not the test's clock.
static void waitLibraryTimeout() { std::this_thread::sleep_for(std::chrono::milliseconds(10100)); }

static void testLiveness() {
  // The independent review's case (2026-11-13, ordinal budget): both held
  // hellos leave the outbox through UNSUBACKs carrying their id (the library
  // matches the id on any packet type and calls no onPublish), while valid
  // inbound QoS 1 traffic keeps an outgoing PUBACK queued at every service,
  // so the outbox is never empty. Every acknowledgement is broker bytes the
  // real library parses; the UNSUBSCRIBE is resent by the library's own
  // timeout. Nothing private is set.
  check(freshConnection() && s_mqtt.queueSize() == 0, "live/fresh", "nothing outstanding");
  const size_t u0 = sentOfType(0xA0);
  g_brokerAcks = false;
  advance(60000);
  appIteration();
  const Pub h1 = lastHelloPub();
  const int burned1 = burnIdsTo(h1.pid, h1.pid);
  advance(60000);
  appIteration();
  const Pub h2 = lastHelloPub();
  check(burned1 == 0 && h2.pid == h1.pid && heldHellos() == 2 && s_mqtt.queueSize() == 2, "live/two_held",
        "two unacknowledged hellos with one id");
  // config_handler's provisioning sequence under low memory: both status
  // publications refused, the smaller UNSUBSCRIBE accepted with the hellos' id.
  const int burned2 = burnIdsTo(h2.pid, static_cast<uint16_t>(h1.pid - 1));
  g_emcMinFreeMemory = ~0ul;
  const bool refused1 = !NgMqtt::publish("nodegarden/unprovisioned/3c71bf/status", "config applied");
  g_emcMinFreeMemory = 16384;
  const bool unsub = NgMqtt::unsubscribe("nodegarden/unprovisioned/3c71bf/cmd");
  g_emcMinFreeMemory = ~0ul;
  const bool refused2 = !NgMqtt::publishRetained("nodegarden/unprovisioned/3c71bf/hardware_info", "");
  g_emcMinFreeMemory = 16384;
  appIteration();
  check(burned2 == 0 && refused1 && unsub && refused2 && s_mqtt.queueSize() == 3 && sentOfType(0xA0) == u0 + 1,
        "live/unsubscribe", "an UNSUBSCRIBE with the hellos' id is sent");
  unsuback(h1.pid);
  appIteration();
  check(s_mqtt.queueSize() == 2 && heldHellos() == 1, "live/unsuback1",
        "the UNSUBACK removes h1 (the first packet with its id): one hello held");
  waitLibraryTimeout();
  appIteration();
  check(sentOfType(0xA0) == u0 + 2, "live/unsub_resent", "the library resends the UNSUBSCRIBE after its timeout");
  unsuback(h1.pid);
  appIteration();
  check(s_mqtt.queueSize() == 1 && heldHellos() == 0, "live/unsuback2",
        "the answer to the resend removes h2: no hello in the outbox, none held");
  puback(h1.pid);
  puback(h2.pid);
  appIteration();
  check(s_mqtt.queueSize() == 1 && heldHellos() == 0, "live/late_pubacks",
        "both hellos' delayed PUBACKs find nothing to remove");

  // Valid inbound QoS 1 legacy traffic on every read from now on: each pump
  // sends the PUBACK of the previous one and reads the next.
  uint16_t inbound = 30000;
  const std::function<void()> traffic = [&inbound]() { queue(publish(kCmd, "{}", inbound++)); };
  s_mqtt.io.onRead = traffic;
  const int legacy0 = g_legacy;
  waitLibraryTimeout();
  appIteration();
  unsuback(h1.pid);
  appIteration();
  check(sentOfType(0xA0) == u0 + 3 && s_mqtt.queueSize() == 1 && heldHellos() == 0, "live/unsub_done",
        "the second resend's UNSUBACK removes the UNSUBSCRIBE; one outgoing PUBACK stays queued");

  // The Hub's challenge: its echo is due at once and goes out.
  const size_t n = firstSends();
  deliver(kGrantTopic, challengeFor(liveHead(), "112233445566778899aabbccddeeff01"));
  appIteration();
  uint8_t stored[16];
  check(s_session.challenge(stored) && firstSends() == n + 1 && lastHello().reason == "retry" &&
            liveIdentity(lastHello()) && heldHellos() == 1,
        "live/echo", "the echoing hello is sent although the outbox never empties");
  size_t maxHeld = 0, maxQueue = 0;
  bool alwaysConnected = true;
  {
    Quiet q;
    for (int i = 0; i < 1000; ++i) {
      advance(60000);
      appIteration();
      maxHeld = std::max(maxHeld, heldHellos());
      maxQueue = std::max(maxQueue, s_mqtt.queueSize());
      alwaysConnected = alwaysConnected && s_mqtt.connected();
    }
  }
  std::printf("liveness: 1000 retry intervals under inbound QoS 1 traffic: first sends %zu, held %zu (max %zu), "
              "queue max %zu, legacy inputs %d\n",
              firstSends() - n, heldHellos(), maxHeld, maxQueue, g_legacy - legacy0);
  check(firstSends() == n + 2 && heldHellos() == 2 && maxHeld == 2 && maxQueue <= 3 && alwaysConnected &&
            g_legacy - legacy0 >= 2000,
        "live/retry", "one more retry, then the budget holds at two hellos; legacy input keeps flowing");

  // Valid delayed PUBACKs, oldest first: each removes one hello and lets the
  // waiting retry out.
  ackOldest();
  appIteration();
  check(firstSends() == n + 3 && heldHellos() == 2 && liveIdentity(lastHello()), "live/delayed_ack1",
        "the first delayed PUBACK frees one place; the waiting retry is sent");
  ackOldest();
  appIteration();
  check(firstSends() == n + 3 && heldHellos() == 1, "live/delayed_ack2",
        "the second frees another place; no retry is due yet");
  advance(60000);
  appIteration();
  check(firstSends() == n + 4 && heldHellos() == 2, "live/next_retry", "the next retry interval sends one");

  // A reconnect with a valid CONNACK sequence (no input before the CONNACK;
  // the traffic resumes right after it). The two hellos still unacknowledged
  // are resent; once acknowledged, the connect hello goes out.
  s_mqtt.io.onRead = nullptr;
  dropMqtt();
  advance(5000);
  const bool up = establish();
  s_mqtt.io.onRead = traffic;
  const uint32_t conn = s_session.session().conn.conn_seq;
  appIteration();
  check(up && helloCountFor(conn) == 0 && heldHellos() == 2, "live/reconnect_held",
        "a new connection; the resent hellos are still held, its connect hello waits");
  ackAll();
  check(helloCountFor(conn) == 1 && lastHello().reason == "connect" && liveIdentity(lastHello()) &&
            heldHellos() == 0 && s_mqtt.queueSize() >= 1,
        "live/reconnect", "their PUBACKs let the connect hello out and it is acknowledged; traffic continues");

  s_mqtt.io.onRead = nullptr;
  appIteration();
  check(negotiate(), "live/granted", "the session negotiates to GRANTED");
}

// ---- 14b. a loss while the hello is built: never published ------------------------------------------

static int g_lateMode = 0;
static bool lateEvidence(OtaHello::Evidence* out) {
  const bool ok = evidenceFn(out);
  if (g_lateMode == 1) WiFi.deliver(ARDUINO_EVENT_WIFI_STA_DISCONNECTED);
  if (g_lateMode == 2) s_mqtt.disconnect(true);  // the client left `connected`
  if (g_lateMode == 3) {                         // another connection's identity
    s_link.onDisconnected();
    s_link.onConnected();
    noteIdentity();
  }
  return ok;
}

static void testLateLoss() {
  const char* const ids[] = {"", "late/wifi_loss", "late/client_down", "late/identity"};
  for (int mode = 1; mode <= 3; ++mode) {
    check(freshConnection(), std::string(ids[mode]) + "_fresh", "a fresh connection");
    const size_t q = s_mqtt.queueSize();
    const uint32_t stale = s_helloStale, built = s_session.session().conn.conn_seq;
    const size_t before = helloCountFor(built);
    NgMqtt::onHelloEvidence(lateEvidence);
    g_lateMode = mode;
    advance(15000);
    NgMqtt::loop();  // the retry is due: evidence is collected, then the check before publish()
    g_lateMode = 0;
    NgMqtt::onHelloEvidence(evidenceFn);
    check(s_mqtt.queueSize() == q && s_helloStale == stale + 1 && heldHellos() == 0, ids[mode],
          "the hello built while the connection was lost or changed is not enqueued");
    if (mode == 1) {
      check(NgMqtt::sessionState() == State::Disconnected, "late/masked", "sessionState() already Disconnected");
      NgMqtt::loop();
      check(noSession(), "late/retired", "the next pump retires the session");
      WiFi.deliver(ARDUINO_EVENT_WIFI_STA_GOT_IP);
    }
    appIteration();
    appIteration();
    check(helloCountFor(built) == before, std::string(ids[mode]) + "_never",
          "no further hello of that connection reaches the wire, not even after a reconnect");
    dropMqtt();
  }
  check(freshConnection() && negotiate(), "late/renegotiate", "a new connection negotiates to GRANTED");
}

// ---- 15. hello_seq exhaustion (last: it stops OTA for the boot) -----------------------------------------

static void testExhaustion() {
  if (!s_mqtt.connected()) establish();
  check(!NgMqtt::sessionRestartWanted(), "exh/none", "no restart intent yet");
  OtaHello::SchedulerTestProbe::setSeq(s_hello, 0x7FFFFFFEu);
  check(challengeNow(kC1) == Disposition::ChallengeStored, "exh/challenge", "challenge");
  const Hello h = lastHello();
  check(h.ok && h.hello_seq == 0x7FFFFFFFu, "exh/last", "the last pos31 hello_seq is sent");
  check(NgMqtt::sessionRestartWanted() && noSession(), "exh/stopped",
        "exhausted: session dropped, restart intent (§4.2.4)");
  const uint32_t last = h.conn_seq;
  dropMqtt();
  advance(5000);
  appIteration();
  queue(connack());
  appIteration();
  advance(400000);
  appIteration();
  check(noSession() && helloCountFor(last + 1) == 0 && NgMqtt::sessionRestartWanted(), "exh/sticky",
        "sticky for the boot: no session, no new hello on a new connection");
}

// ---- 16. every hello of the whole run ----------------------------------------------------------------

static void testHelloInvariant() {
  const std::vector<Pub> h = hellos();
  const std::string boot = hexOf(s_session.session().conn.boot_id, 16);  // one boot_id per boot
  size_t bad = 0, late = 0;
  uint32_t maxSeq = 0;
  for (size_t i = 0; i < h.size(); ++i) {
    const Hello x = parseHello(h[i]);
    const bool known = g_identities.count(x.conn_seq) && g_identities[x.conn_seq] == x.nonce;
    const bool chalOk = x.challenge.empty() || g_storedChallenges[x.conn_seq].count(x.challenge);
    if (!x.ok || !known || !chalOk || x.boot != boot) ++bad;
    if (x.conn_seq < maxSeq) ++late;  // a T-2 replay, written after a later connection's hello
    if (x.conn_seq > maxSeq) maxSeq = x.conn_seq;
  }
  check(!h.empty() && bad == 0, "inv/identity",
        "every hello: codec-valid, QoS 1, not retained, one opened identity, only its own stored challenge");
  std::printf("hellos: %zu (written after a later connection's hello, T-2: %zu)\n", h.size(), late);
}

int main() {
  check(s_v1Owner == sessionOwner, "prod/owner", "the production v1 owner is sessionOwner, fixed at build time");
  boot(true);
  testWiring();
  testNegotiation();
  testRetryTiming();
  testMismatch();
  testGrantRev();
  testRegistration();
  testMalformed();
  testDisconnect();
  testWifiLoss();
  testRepeated();
  testRestartFlush();
  testEvidence();
  testOtaDisabled();
  testNoRecursion();
  testOutboundBudget();
  testDiscoveryBudget();
  testPacketIdAlias();
  testLiveness();
  testLateLoss();
  testExhaustion();
  testHelloInvariant();
  std::printf("mqtt session control: %d checks, %d failed\n", checks, failures);
  return failures == 0 ? 0 : 1;
}
