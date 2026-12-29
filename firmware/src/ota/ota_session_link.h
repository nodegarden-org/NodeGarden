// Session/grant lifecycle, step 2A: the MQTT connection lifecycle of the
// accepted OtaSession::Tracker, with the identifier draws of D-13.
//
// Contract: docs/OTA_F1_B0_GENERATION_JOURNAL_ARCHITECTURE.md §5.9
// (DISCONNECTED -mqtt up-> HELLO_WAIT(nonce, conn_seq); any -mqtt down->
// DISCONNECTED), §4.3 (boot_id: node RNG after RF start, one boot;
// session_nonce: node RNG per connection; conn_seq from 1 per boot), §4.2.2
// (an all-zero random identifier is drawn again), §4.2.4 (conn_seq
// exhaustion: OTA stops for the boot, restart at the next idle point), D-13
// (128-bit ids via esp_fill_random only after RF start) and §11 item 14 (no
// RF-backed RNG: no admission).
//
// What this does, and only this:
//   * arm(): once, at application start, with the provisioned node id;
//   * onConnected(): one successful MQTT connection (CONNACK accepted). It
//     checks that the RNG is RF-backed, draws this boot's boot_id at the
//     first such connection (Tracker::begin), then a fresh session_nonce,
//     and hands it to Tracker::onConnected, which counts conn_seq;
//   * onDisconnected(): the MQTT connection is gone;
//   * the restart intent of §4.2.4, sticky for the boot.
// Every refusal leaves the Tracker DISCONNECTED with the previous
// connection's identity, grant, challenge and block already cleared; no
// connection without a fresh RF-backed identity can be granted.
//
// Why boot_id is drawn at the first connection and not at arm(): setup()
// calls WifiManager::begin() before NgMqtt::begin() (main.cpp), but that
// only starts an association that completes later, so a draw at arm() would
// not be RF-backed. A successful MQTT connection runs over an associated
// Wi-Fi station. rfBacked() is checked once per onConnected() call, before
// its first draw; the draws of that call (boot_id, nonce, retries) follow
// synchronously in the same call and are not checked one by one.
//
// Draws (§4.2.2). A draw is 16 bytes from IdSource::fill. An all-zero draw
// is drawn again; so is a session_nonce equal to the previous connection's
// (Connect::NonceReused). After kMaxDraws draws without a usable value the
// connection gets no session (LinkEvent::RngFailed): a 128-bit hardware RNG
// returning zero, or the same value, twice in a row is broken, and nothing
// is substituted. The next connection tries again; boot_id, once drawn, is
// never drawn again in the boot.
//
// What this does not do: no grant or challenge reception (the production
// V1 owner, net/mqtt_client.cpp sessionOwner, feeds the Tracker), no hello
// or timers (ota/ota_hello.h), no journal, no Core, no publication, no
// restart. The application performs the restart.
//
// Single owner. Every member runs in the application task that pumps the
// MQTT client: espMqttClient is built with UseInternalTask::NO, and its
// onConnect / onDisconnect / onMessage callbacks run synchronously inside
// MqttClient::loop(), which only NgMqtt::loop() calls (net/mqtt_client.cpp).
// Nothing here pumps the client, blocks, allocates or calls back.
//
// Memory: a Link is a reference, a pointer and 8 bytes of state; each call
// holds one 16-byte draw on the stack.
#pragma once

#include <cstddef>
#include <cstdint>

#include "ota/ota_session.h"

namespace OtaSession {

// The hardware RNG boundary (D-13). Production: hardwareIdSource().
class IdSource {
 public:
  // True only while the RNG is RF-backed (D-13: after RF start).
  virtual bool rfBacked() = 0;
  // `n` bytes from the hardware RNG. Called only within an onConnected()
  // whose rfBacked() check returned true.
  virtual void fill(uint8_t* out, size_t n) = 0;

 protected:
  ~IdSource() {}
};

// esp_fill_random while Wi-Fi is started and associated (ota/ota_rng_esp.cpp,
// target builds only; host tests supply their own).
IdSource& hardwareIdSource();

// What one onConnected() did. Only Connected opens a session.
enum class LinkEvent : uint8_t {
  Connected,       // HELLO_WAIT with a fresh session_nonce and the next conn_seq
  NotArmed,        // arm() has not succeeded: no node id
  RngUnavailable,  // the RNG is not RF-backed: nothing drawn
  RngFailed,       // kMaxDraws draws without a usable value
  Refused,         // the Tracker refused otherwise (lastConnect() says why)
  Exhausted,       // §4.2.4: no conn_seq left; OTA stopped, restart wanted
};

class Link {
 public:
  static const unsigned kMaxDraws = 4;

  explicit Link(Tracker& t);
  Link(const Link&) = delete;
  Link& operator=(const Link&) = delete;

  // Once. `node_id` is the provisioned id, exactly 6 characters [0-9a-f]
  // (§4.2.3). False (and nothing set) on a repeated call, a null source or
  // another id.
  bool arm(const char* node_id, IdSource* rng);

  LinkEvent onConnected();
  void onDisconnected();

  // §4.2.4: set by the first Exhausted connect and never cleared in the
  // boot. The application restarts at its next idle point.
  bool restartWanted() const { return stopped_; }

  // §4.2.4 for a counter the owner keeps (hello_seq): the same stop as
  // conn_seq exhaustion. The session is dropped now, every later connect of
  // the boot is refused (Exhausted), and restartWanted() becomes true.
  void stop() {
    stopped_ = true;
    t_.onDisconnected();
  }

  // The Tracker's verdict on the last onConnected() that reached it.
  Connect lastConnect() const { return last_; }

 private:
  LinkEvent refuse(LinkEvent e);
  bool drawNonZero(uint8_t out[16]);

  Tracker& t_;
  IdSource* rng_;
  uint8_t node_id_[3];
  bool armed_;
  bool booted_;   // Tracker::begin succeeded: boot_id drawn
  bool stopped_;  // §4.2.4, sticky
  Connect last_;
};

const char* linkEventName(LinkEvent e);

}  // namespace OtaSession
