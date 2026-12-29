// Host test: session/grant lifecycle, step 2A (src/ota/ota_session_link.cpp
// and its production hooks in src/net/mqtt_client.cpp): the accepted
// OtaSession::Tracker driven by the MQTT connection lifecycle, with the
// D-13 identifier draws behind a fake hardware RNG.
//
// Run (from firmware/), or via scripts/ci/run-firmware-host-tests.sh:
//   g++ -std=c++17 -Wall -Wextra -I test/shim -I include -I src
//       test/test_mqtt_session_link.cpp src/ota/ota_session.cpp
//       src/ota/ota_session_link.cpp src/net/mqtt_reassembly.cpp
//       src/ota/ota_inbound.cpp src/ota/protocol_v1.cpp
//       src/ota/canonical_json.cpp src/ota/sha256.cpp -o /tmp/t && /tmp/t
// The link list has no ota_core.cpp and no journal source: the production
// MQTT translation unit cannot invoke the Core or write the journal.
//
// Expectations come from the contract, not from the code under test:
//   §5.9  DISCONNECTED -mqtt up-> HELLO_WAIT(nonce, conn_seq); any -mqtt
//         down-> DISCONNECTED (nonce, challenge, grant, block cleared).
//   §4.3  boot_id: node RNG after RF start, one boot; session_nonce: node
//         RNG per connection; conn_seq from 1 per boot, never reused.
//   §4.2.2 an all-zero random identifier is drawn again.
//   §4.2.4 conn_seq exhaustion: OTA stops for the boot, restart at idle.
//   D-13  128-bit ids via esp_fill_random only after RF start; §11 item 14
//         no RF-backed RNG: no admission.
//   Step 2A scope (the session control plane since added grant reception
//         through sessionOwner; see test_mqtt_session_control.cpp), no
//         publication, no recursive pumping of the client.
// Sections:
//   1. arm(); 2. first connection, boot_id once, disconnect; 3. reconnect,
//   duplicate and unexpected notifications, old grants; 4. RNG not
//   RF-backed; 5. all-zero and repeated draws; 6. conn_seq exhaustion;
//   7. the production hooks in mqtt_client.cpp (shim client).
//
// Exit status: 0 all checks passed, 1 a check failed.

#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <deque>
#include <map>
#include <set>
#include <string>
#include <vector>

// The real translation unit, so its private state (s_mqtt, s_session,
// s_link, s_v1Owner, s_inCallback) is visible.
#include "net/mqtt_client.cpp"

#include "ota/ota_session.h"
#include "ota/ota_session_link.h"
#include "ota/protocol_v1.h"

namespace Diagnostics {
void onMqttConnect() {}
}  // namespace Diagnostics

// No Wi-Fi here: no link loss is ever reported (test_mqtt_session_control).
namespace WifiManager {
uint32_t lossCount() { return 0; }
}  // namespace WifiManager

using OtaSession::Connect;
using OtaSession::Disposition;
using OtaSession::Link;
using OtaSession::LinkEvent;
using OtaSession::State;
using OtaSession::Tracker;
typedef std::vector<uint8_t> Bytes;

static int failures = 0;
static int checks = 0;

static void check(bool ok, const std::string& id, const std::string& what) {
  ++checks;
  if (!ok) {
    ++failures;
    std::printf("FAIL %s: %s\n", id.c_str(), what.c_str());
  }
}

// ---- the fake hardware RNG (the D-13 boundary) -------------------------------------

struct FakeRng : OtaSession::IdSource {
  bool rf = true;
  std::deque<Bytes> script;  // the next draws; then distinct non-zero values
  uint32_t counter = 1;
  int rfChecks = 0, fills = 0, badSize = 0, drewWithoutRf = 0;
  int pumpedAtFill = 0, nestedAtFill = 0;  // section 7 only
  bool watchClient = false;

  bool rfBacked() override {
    ++rfChecks;
    return rf;
  }
  void fill(uint8_t* out, size_t n) override {
    ++fills;
    if (n != 16) ++badSize;
    if (!rf) ++drewWithoutRf;
    if (watchClient) {
      if (s_mqtt.loops != 0) ++pumpedAtFill;
      if (s_inCallback) ++nestedAtFill;
    }
    if (!script.empty()) {
      std::memcpy(out, script.front().data(), n);
      script.pop_front();
      return;
    }
    std::memset(out, 0xA5, n);
    for (int i = 0; i < 4; ++i) out[i] = static_cast<uint8_t>(counter >> (8 * i));
    ++counter;
  }
};

static FakeRng g_hw;  // the production hooks' source (section 7)

namespace OtaSession {
IdSource& hardwareIdSource() { return g_hw; }
// The tracker's friend: sets the conn_seq counter so the limit is reachable.
struct TrackerTestProbe {
  static void setLastConnSeq(Tracker& t, uint32_t v) { t.last_conn_seq_ = v; }
};
}  // namespace OtaSession

static Bytes zero16() { return Bytes(16, 0); }
static Bytes val16(uint8_t b) { return Bytes(16, b); }
static Bytes nonceOf(const Tracker& t) {
  return Bytes(t.session().conn.session_nonce, t.session().conn.session_nonce + 16);
}
static Bytes bootOf(const Tracker& t) { return Bytes(t.session().conn.boot_id, t.session().conn.boot_id + 16); }
static bool isZero(const Bytes& b) {
  for (size_t i = 0; i < b.size(); ++i)
    if (b[i]) return false;
  return true;
}
static bool disconnected(const Tracker& t) {
  return t.state() == State::Disconnected && t.session().conn.conn_seq == 0 && isZero(nonceOf(t)) &&
         !t.session().grant.applied;
}

// ---- grant fixtures over the live identity -------------------------------------------

static std::string hexOf(const uint8_t* b, size_t n) {
  static const char* d = "0123456789abcdef";
  std::string s;
  for (size_t i = 0; i < n; ++i) {
    s += d[b[i] >> 4];
    s += d[b[i] & 15];
  }
  return s;
}

// A canonical v1 grant (§4.5.2) for the identity in `s`: active / ok, ota_v 1.
static std::string grantFor(const OtaJournal::Session& s, uint32_t rev) {
  std::map<std::string, std::string> f;
  f["msg"] = "\"grant\"";
  f["session_v"] = "1";
  f["node_id"] = "\"" + hexOf(s.conn.node_id, 3) + "\"";
  f["boot_id"] = "\"" + hexOf(s.conn.boot_id, 16) + "\"";
  f["conn_seq"] = std::to_string(s.conn.conn_seq);
  f["session_nonce"] = "\"" + hexOf(s.conn.session_nonce, 16) + "\"";
  f["grant_rev"] = std::to_string(rev);
  f["registration"] = "\"active\"";
  f["node_generation"] = "\"gen_0123456789abcdef0123456789abcdef\"";
  f["generation_ordinal"] = "3";
  f["authority"] = "\"ok\"";
  f["ota_v"] = "1";
  std::string out = "{";
  for (std::map<std::string, std::string>::const_iterator it = f.begin(); it != f.end(); ++it) {
    if (out.size() > 1) out += ",";
    out += "\"" + it->first + "\":" + it->second;
  }
  return out + "}";
}

static OtaProtocol::Parsed g_parsed;  // ~3.6 KiB: static

// Feeds `bytes` to the tracker as the (future) ingress owner would.
static Disposition feedGrant(Tracker& t, const std::string& bytes) {
  const OtaProtocol::Error e =
      OtaProtocol::parse(OtaProtocol::Channel::Grant, bytes.data(), bytes.size(), g_parsed);
  if (e != OtaProtocol::Error::None) {
    std::printf("SETUP grant fixture does not parse (%s %s): %s\n", OtaProtocol::errorName(e), g_parsed.field,
                bytes.c_str());
    std::exit(2);
  }
  const OtaIngress::V1Message m = {OtaProtocol::Channel::Grant, "nodegarden/session/3c71bf/grant",
                                   reinterpret_cast<const uint8_t*>(bytes.data()), bytes.size(), &g_parsed};
  return t.onGrantChannel(m);
}

static const char* kNode = "3c71bf";

// ---- 1. arm() -----------------------------------------------------------------------------

static void testArm() {
  const char* bad[] = {"", "3c71b", "3c71bf0", "3C71BF", "3c71bg", "3c 1bf", "-c71bf"};
  for (size_t i = 0; i < sizeof bad / sizeof bad[0]; ++i) {
    Tracker t;
    Link l(t);
    FakeRng r;
    check(!l.arm(bad[i], &r), std::string("arm/bad/") + bad[i], "not a [0-9a-f]{6} node id: refused");
    check(l.onConnected() == LinkEvent::NotArmed && r.rfChecks == 0 && r.fills == 0 && disconnected(t),
          std::string("arm/bad_no_session/") + bad[i], "no session, no RNG use");
  }
  {
    Tracker t;
    Link l(t);
    FakeRng r;
    check(!l.arm(nullptr, &r) && !l.arm(kNode, nullptr), "arm/null", "null id or source refused");
    check(l.onConnected() == LinkEvent::NotArmed && r.fills == 0 && disconnected(t), "arm/not_armed",
          "a connection before arm(): no session");
    check(l.arm(kNode, &r), "arm/ok", "the provisioned id");
    FakeRng other;
    check(!l.arm("abcdef", &other), "arm/once", "a second arm() is refused");
    check(l.onConnected() == LinkEvent::Connected && other.fills == 0, "arm/first_source_kept",
          "the first source is used");
    const uint8_t want[3] = {0x3c, 0x71, 0xbf};
    check(std::memcmp(t.session().conn.node_id, want, 3) == 0, "arm/node_id", "node_id 3c71bf");
  }
  {
    // A boot_id the Link did not draw (the Tracker begun elsewhere) never
    // opens a session.
    Tracker t;
    const uint8_t node[3] = {0x3c, 0x71, 0xbf};
    const Bytes fixed = val16(0x5a);
    t.begin(node, fixed.data());
    Link l(t);
    FakeRng r;
    l.arm(kNode, &r);
    check(l.onConnected() == LinkEvent::Refused && disconnected(t), "arm/foreign_boot_id",
          "no session on a boot_id that was not drawn here");
    check(l.onConnected() == LinkEvent::Refused && disconnected(t), "arm/foreign_boot_id_again", "still none");
  }
}

// ---- 2. first connection, boot_id once, disconnect ---------------------------------------------

static void testFirstConnection() {
  Tracker t;
  Link l(t);
  FakeRng r;
  l.arm(kNode, &r);
  check(disconnected(t) && isZero(bootOf(t)), "first/before", "nothing drawn before the first connection");
  r.script.push_back(val16(0x11));  // boot_id
  r.script.push_back(val16(0x22));  // session_nonce
  check(l.onConnected() == LinkEvent::Connected, "first/connected", "first connection");
  check(t.state() == State::HelloWait && t.session().conn.conn_seq == 1, "first/hello_wait",
        "HELLO_WAIT with conn_seq 1");
  check(bootOf(t) == val16(0x11) && nonceOf(t) == val16(0x22), "first/ids",
        "boot_id is the first draw, session_nonce the second");
  check(r.fills == 2 && r.badSize == 0 && r.rfChecks == 1 && r.drewWithoutRf == 0, "first/draws",
        "two 16-byte draws after one RF check");
  check(!t.session().grant.applied && !l.restartWanted(), "first/no_grant", "no grant, no restart");

  l.onDisconnected();
  check(disconnected(t) && bootOf(t) == val16(0x11), "first/disconnect",
        "mqtt down: DISCONNECTED; boot_id kept for the boot");
  l.onDisconnected();
  check(disconnected(t) && r.fills == 2, "first/disconnect_twice", "a second disconnect is harmless, draws nothing");

  r.script.push_back(val16(0x33));
  check(l.onConnected() == LinkEvent::Connected && t.session().conn.conn_seq == 2, "first/reconnect",
        "conn_seq 2");
  check(r.fills == 3 && bootOf(t) == val16(0x11) && nonceOf(t) == val16(0x33), "first/boot_id_once",
        "only a new nonce is drawn; boot_id is drawn once per boot");
}

// ---- 3. reconnect, duplicate and unexpected notifications, old grants ---------------------------

static void testReconnect() {
  Tracker t;
  Link l(t);
  FakeRng r;
  l.arm(kNode, &r);
  l.onConnected();
  // A future owner applies a grant to the live connection (the accepted Tracker).
  const std::string g1 = grantFor(t.session(), 12);
  check(feedGrant(t, g1) == Disposition::GrantApplied && t.state() == State::Granted, "re/granted",
        "control: the live identity can be granted");
  const Bytes n1 = nonceOf(t);

  // Unexpected reconnect: a second CONNACK without a disconnect.
  check(l.onConnected() == LinkEvent::Connected, "re/unexpected", "a new connection");
  check(t.state() == State::HelloWait && !t.session().grant.applied && t.session().conn.conn_seq == 2 &&
            nonceOf(t) != n1,
        "re/unexpected_clears", "the old grant is gone; new conn_seq and nonce");
  check(feedGrant(t, g1) == Disposition::SessionMismatch && !t.session().grant.applied, "re/old_grant",
        "the previous connection's grant cannot restore authority");

  // Normal reconnect.
  feedGrant(t, grantFor(t.session(), 13));
  check(t.state() == State::Granted, "re/granted2", "control");
  const std::string g2 = grantFor(t.session(), 13);
  l.onDisconnected();
  check(disconnected(t), "re/down", "mqtt down drops the grant at once");
  check(feedGrant(t, g2) == Disposition::NotConnected && disconnected(t), "re/grant_while_down",
        "nothing is accepted while DISCONNECTED");
  l.onConnected();
  check(t.session().conn.conn_seq == 3 && feedGrant(t, g2) == Disposition::SessionMismatch &&
            t.state() == State::HelloWait,
        "re/old_grant_after_reconnect", "conn_seq 3; the old grant is stale");

  // Many connections: conn_seq strictly increasing, no nonce ever reused.
  std::set<Bytes> seen;
  seen.insert(nonceOf(t));
  bool fresh = true, ordered = true;
  uint32_t last = t.session().conn.conn_seq;
  for (int i = 0; i < 200; ++i) {
    if (i % 3 == 0) l.onDisconnected();
    if (l.onConnected() != LinkEvent::Connected) fresh = false;
    if (!seen.insert(nonceOf(t)).second) fresh = false;
    if (t.session().conn.conn_seq != last + 1) ordered = false;
    last = t.session().conn.conn_seq;
  }
  check(fresh && ordered && last == 203, "re/sequence", "200 more connections: fresh nonces, conn_seq 4..203");
}

// ---- 4. RNG not RF-backed ----------------------------------------------------------------

static void testNoRf() {
  {
    Tracker t;
    Link l(t);
    FakeRng r;
    r.rf = false;
    l.arm(kNode, &r);
    check(l.onConnected() == LinkEvent::RngUnavailable && r.fills == 0 && disconnected(t) && isZero(bootOf(t)),
          "rf/first", "no RF: nothing drawn, no boot_id, no session");
    r.rf = true;
    check(l.onConnected() == LinkEvent::Connected && t.session().conn.conn_seq == 1, "rf/later",
          "the next RF-backed connection starts the boot's identity, conn_seq 1");
  }
  {
    Tracker t;
    Link l(t);
    FakeRng r;
    l.arm(kNode, &r);
    l.onConnected();
    feedGrant(t, grantFor(t.session(), 12));
    check(t.state() == State::Granted, "rf/granted", "control");
    r.rf = false;
    const int fills = r.fills;
    check(l.onConnected() == LinkEvent::RngUnavailable && disconnected(t) && r.fills == fills, "rf/reconnect",
          "a reconnect without RF: the previous grant is dropped, nothing drawn");
    check(r.drewWithoutRf == 0, "rf/never_drawn", "no draw was ever made without RF");
    r.rf = true;
    check(l.onConnected() == LinkEvent::Connected && t.session().conn.conn_seq == 2, "rf/recovered",
          "a refused connect consumed no conn_seq");
  }
}

// ---- 5. all-zero and repeated draws --------------------------------------------------------

static void testDraws() {
  check(Link::kMaxDraws == 4, "draw/budget", "four draws per identifier");
  {
    Tracker t;
    Link l(t);
    FakeRng r;
    l.arm(kNode, &r);
    for (int i = 0; i < 3; ++i) r.script.push_back(zero16());
    r.script.push_back(val16(0x44));  // boot_id, fourth draw
    r.script.push_back(zero16());
    r.script.push_back(val16(0x55));  // nonce, second draw
    check(l.onConnected() == LinkEvent::Connected && bootOf(t) == val16(0x44) && nonceOf(t) == val16(0x55) &&
              r.fills == 6,
          "draw/zero_redrawn", "all-zero draws are drawn again (§4.2.2)");
  }
  {
    Tracker t;
    Link l(t);
    FakeRng r;
    l.arm(kNode, &r);
    for (int i = 0; i < 4; ++i) r.script.push_back(zero16());
    check(l.onConnected() == LinkEvent::RngFailed && r.fills == 4 && disconnected(t) && isZero(bootOf(t)),
          "draw/zero_boot_refused", "four all-zero boot_id draws: no boot_id, no session, no fifth draw");
    check(l.onConnected() == LinkEvent::Connected && t.session().conn.conn_seq == 1 && !isZero(bootOf(t)),
          "draw/zero_boot_later", "a later connection draws boot_id again");
  }
  {
    Tracker t;
    Link l(t);
    FakeRng r;
    l.arm(kNode, &r);
    l.onConnected();
    feedGrant(t, grantFor(t.session(), 12));
    check(t.state() == State::Granted, "draw/granted", "control");
    for (int i = 0; i < 4; ++i) r.script.push_back(zero16());
    const int fills = r.fills;
    check(l.onConnected() == LinkEvent::RngFailed && disconnected(t) && r.fills == fills + 4, "draw/zero_nonce",
          "four all-zero nonces: the previous grant is dropped, no session");
    check(l.onConnected() == LinkEvent::Connected && t.session().conn.conn_seq == 2, "draw/zero_nonce_no_seq",
          "the failed connect consumed no conn_seq");
  }
  {
    Tracker t;
    Link l(t);
    FakeRng r;
    l.arm(kNode, &r);
    r.script.push_back(val16(0x11));
    r.script.push_back(val16(0x22));
    l.onConnected();
    l.onDisconnected();
    r.script.push_back(val16(0x22));  // the previous nonce
    r.script.push_back(zero16());
    r.script.push_back(val16(0x66));
    check(l.onConnected() == LinkEvent::Connected && nonceOf(t) == val16(0x66) && t.session().conn.conn_seq == 2,
          "draw/reuse_redrawn", "the previous nonce is drawn again, never reused");
    for (int i = 0; i < 4; ++i) r.script.push_back(val16(0x66));
    check(l.onConnected() == LinkEvent::RngFailed && disconnected(t), "draw/reuse_refused",
          "the previous nonce four times: no session");
    check(l.lastConnect() == Connect::NonceReused, "draw/reuse_reason", "the tracker refused the reuse");
    r.script.push_back(val16(0x77));
    check(l.onConnected() == LinkEvent::Connected && t.session().conn.conn_seq == 3, "draw/reuse_no_seq",
          "conn_seq 3: refused connects consumed none");
  }
  {
    // boot_id equal to a later nonce is no reuse (different identifiers).
    Tracker t;
    Link l(t);
    FakeRng r;
    l.arm(kNode, &r);
    r.script.push_back(val16(0x11));
    r.script.push_back(val16(0x11));
    check(l.onConnected() == LinkEvent::Connected, "draw/boot_eq_nonce", "accepted");
  }
}

// ---- 6. conn_seq exhaustion (§4.2.4) ---------------------------------------------------------

static void testExhaustion() {
  Tracker t;
  Link l(t);
  FakeRng r;
  l.arm(kNode, &r);
  l.onConnected();
  OtaSession::TrackerTestProbe::setLastConnSeq(t, 0x7FFFFFFE);
  check(l.onConnected() == LinkEvent::Connected && t.session().conn.conn_seq == 0x7FFFFFFFu && !l.restartWanted(),
        "seq/max", "pos31 max is usable, no restart yet");
  feedGrant(t, grantFor(t.session(), 12));
  check(t.state() == State::Granted, "seq/granted", "control");
  check(l.onConnected() == LinkEvent::Exhausted && disconnected(t) && l.restartWanted(), "seq/exhausted",
        "no conn_seq left: no session, the grant dropped, restart wanted");
  check(l.lastConnect() == Connect::Exhausted, "seq/reason", "the tracker's verdict");
  const int fills = r.fills, rf = r.rfChecks;
  l.onDisconnected();
  check(l.onConnected() == LinkEvent::Exhausted && disconnected(t) && l.restartWanted(), "seq/sticky",
        "OTA stays stopped for the boot");
  check(r.fills == fills && r.rfChecks == rf, "seq/no_draws", "nothing drawn once stopped");
  r.rf = false;
  check(l.onConnected() == LinkEvent::Exhausted, "seq/first", "exhaustion is reported before RNG state");
}

// ---- 7. the production hooks (net/mqtt_client.cpp, shim client) --------------------------------

static void testProduction() {
  check(s_v1Owner == sessionOwner && s_v1OwnerCtx == nullptr, "prod/owner", "the v1 owner is sessionOwner");
  check(s_session.state() == State::Disconnected && !s_link.restartWanted(), "prod/initial", "DISCONNECTED");

  // A connection before NgMqtt::begin (no arm): no session, nothing drawn.
  s_mqtt.connect();
  check(disconnected(s_session) && g_hw.fills == 0 && g_hw.rfChecks == 0, "prod/not_armed",
        "no node id yet: no session");
  s_mqtt.disconnect(true);

  NgMqtt::begin("offline", 1883, "", "", kNode);
  check(g_hw.fills == 0 && disconnected(s_session), "prod/begin_draws_nothing",
        "setup() draws nothing (RF is not up yet)");

  g_hw.watchClient = true;
  s_mqtt.loops = 0;
  s_mqtt.connect();  // the library's onConnect, as on CONNACK
  check(s_session.state() == State::HelloWait && s_session.session().conn.conn_seq == 1 && g_hw.fills == 2,
        "prod/connect", "cbConnect: boot_id and nonce drawn, HELLO_WAIT, conn_seq 1");
  check(g_hw.pumpedAtFill == 0 && g_hw.nestedAtFill == 0 && s_mqtt.loops == 0, "prod/no_pump",
        "identity generation never pumps the client and runs outside any message callback");

  // A valid grant for exactly the live identity, delivered by the library:
  // the production owner hands it to the Tracker (session control plane):
  // GRANTED. Nothing is published or subscribed from inside the pump (the
  // hello and the subscription are serviceSession's, after NgMqtt::loop(),
  // which this test never calls).
  const std::string g = grantFor(s_session.session(), 12);
  s_mqtt.deliver("nodegarden/session/3c71bf/grant", reinterpret_cast<const uint8_t*>(g.data()), g.size(), 0,
                 g.size());
  check(s_v1.error == OtaProtocol::Error::None && s_v1.kind == OtaProtocol::Kind::Grant, "prod/grant_valid",
        "control: the grant is codec-valid for this node");
  check(s_session.state() == State::Granted && s_session.session().grant.applied, "prod/granted",
        "the production owner applies it: GRANTED");
  check(s_mqtt.published.empty() && s_mqtt.subscribed.empty(), "prod/no_publish",
        "nothing published or subscribed from inside the pump");

  // Unexpected reconnect (second CONNACK), disconnects, reconnects.
  const Bytes n1 = nonceOf(s_session);
  s_mqtt.connect();
  check(s_session.session().conn.conn_seq == 2 && nonceOf(s_session) != n1, "prod/second_connack",
        "a second CONNACK is a new connection");
  s_mqtt.disconnect(true);
  check(disconnected(s_session), "prod/disconnect", "cbDisconnect: DISCONNECTED");
  s_mqtt.disconnect(true);
  check(disconnected(s_session), "prod/disconnect_twice", "a disconnect without a connection is harmless");
  s_mqtt.connect();
  check(s_session.session().conn.conn_seq == 3 && g_hw.fills == 4, "prod/reconnect", "conn_seq 3, one new draw");

  // RNG failure on a reconnect.
  g_hw.rf = false;
  s_mqtt.connect();
  check(disconnected(s_session) && g_hw.drewWithoutRf == 0, "prod/no_rf", "no RF: no session, nothing drawn");
  g_hw.rf = true;
  for (int i = 0; i < 4; ++i) g_hw.script.push_back(zero16());
  s_mqtt.connect();
  check(disconnected(s_session), "prod/zero_draws", "only all-zero draws: no session");
  s_mqtt.connect();
  check(s_session.session().conn.conn_seq == 4, "prod/recovered", "conn_seq 4");

  // Exhaustion: the restart intent reaches the application.
  OtaSession::TrackerTestProbe::setLastConnSeq(s_session, 0x7FFFFFFF);
  check(!NgMqtt::sessionRestartWanted(), "prod/no_restart_yet", "no restart before exhaustion is seen");
  s_mqtt.connect();
  check(disconnected(s_session) && NgMqtt::sessionRestartWanted(), "prod/exhausted",
        "Exhausted: no session, the restart intent is exposed");
  s_mqtt.disconnect(true);
  s_mqtt.connect();
  check(disconnected(s_session) && NgMqtt::sessionRestartWanted(), "prod/exhausted_sticky", "sticky");
  check(g_hw.pumpedAtFill == 0 && g_hw.nestedAtFill == 0 && s_mqtt.loops == 0 && s_reentered == 0,
        "prod/never_pumped", "no callback pumped the client or re-entered");
  check(s_mqtt.published.empty() && s_v1Owner == sessionOwner, "prod/inert",
        "still nothing published from a callback; owner unchanged");
}

int main() {
  testArm();
  testFirstConnection();
  testReconnect();
  testNoRf();
  testDraws();
  testExhaustion();
  testProduction();
  std::printf("mqtt session link: %d checks, %d failed\n", checks, failures);
  return failures == 0 ? 0 : 1;
}
