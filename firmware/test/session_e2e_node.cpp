// The node side of test/session_e2e.py: the production session control plane
// (test/session_harness.h: real mqtt_client.cpp, wifi_manager.cpp, Tracker,
// Link, hello, pinned espMqttClient over an offline transport), driven line by
// line from stdin. No network.
//
// The production V1 owner decides every grant-channel input; the harness's
// recording wrapper only notes each decision (`decisions`).
//
// Commands (one per line; every command ends with a line "END"):
//   establish                 Wi-Fi up if needed, connect, CONNACK
//   iter <n>                  n application-loop iterations
//   advance <ms>              advance the clock, then one iteration
//   deliver <topic> <payload> queue one QoS 1 PUBLISH (payload: rest of line)
//   connack                   queue a CONNACK (duplicate on a live connection)
//   mqtt_drop                 the broker closes the TCP connection
//   wifi_down | wifi_up       STA_DISCONNECTED | STA_GOT_IP
//   flap                      STA_DISCONNECTED and STA_GOT_IP before the next iteration
//   loss_on_read              STA_DISCONNECTED from inside the next transport read that
//                             serves buffered bytes (a loss during the library pump)
//   unprovision               hello evidence: provisioned false, no cfg
//   cfg <gen_id>              hello evidence: provisioned, cfg.node_generation = gen_id
//   degraded <ord> <gen> <mark>  hello evidence: journal degraded with an association
//                             (ordinal, generation) and op_seq_mark
//   acks <0|1>                the broker withholds (0) or sends (1) PUBACKs from now on
//   ackall                    every withheld PUBACK now (late), in order; acks 1
//   budget                    print "BUDGET <held hellos> <outbox packets> <waits>"
//   state                     print "STATE <tracker state> <conn_seq> <restart 0|1>"
//   decisions                 print "DEC <disposition>" for every decision since the last call
// Output: every PUBLISH the client wrote since the last command, as
// "PUB <topic> <payload>", then "CLOCK <node millis>", then "END".
//
// Build: as test_mqtt_session_control.cpp, with this file as the test source.

#include "session_harness.h"

#include <iostream>
#include <sstream>

using namespace H;

static size_t g_printed = 0;
static size_t g_decided = 0;
static bool g_lossArmed = false;
static std::string g_cfgGen;

static void flushPubs() {
  for (; g_printed < g_pubs.size(); ++g_printed)
    std::cout << "PUB " << g_pubs[g_printed].topic << " " << g_pubs[g_printed].payload << "\n";
  std::cout << "CLOCK " << g_hostMillis << "\n";
  std::cout << "END" << std::endl;
}

static bool hex16(const std::string& s, uint8_t out[16]) {
  if (s.size() != 32) return false;
  for (int i = 0; i < 16; ++i) {
    unsigned v = 0;
    if (std::sscanf(s.c_str() + 2 * i, "%2x", &v) != 1) return false;
    out[i] = static_cast<uint8_t>(v);
  }
  return true;
}

int main() {
  boot(true);  // the production owner, with the decision recorder around it
  s_mqtt.io.onRead = [] {
    if (g_lossArmed && !s_mqtt.io.incoming.empty()) {
      g_lossArmed = false;
      WiFi.deliver(ARDUINO_EVENT_WIFI_STA_DISCONNECTED);
    }
  };
  std::string line;
  while (std::getline(std::cin, line)) {
    std::istringstream in(line);
    std::string cmd;
    in >> cmd;
    if (cmd == "establish") {
      establish();
    } else if (cmd == "iter") {
      int n = 1;
      in >> n;
      for (int i = 0; i < n; ++i) appIteration();
    } else if (cmd == "advance") {
      unsigned long ms = 0;
      in >> ms;
      advance(static_cast<uint32_t>(ms));
      appIteration();
    } else if (cmd == "deliver") {
      std::string topic;
      in >> topic;
      std::string payload;
      std::getline(in, payload);
      if (!payload.empty() && payload[0] == ' ') payload.erase(0, 1);
      deliver(topic, payload);
    } else if (cmd == "connack") {
      queue(connack());
    } else if (cmd == "mqtt_drop") {
      s_mqtt.io.up = false;
    } else if (cmd == "wifi_down") {
      WiFi.deliver(ARDUINO_EVENT_WIFI_STA_DISCONNECTED);
    } else if (cmd == "wifi_up") {
      WiFi.deliver(ARDUINO_EVENT_WIFI_STA_GOT_IP);
    } else if (cmd == "flap") {
      WiFi.deliver(ARDUINO_EVENT_WIFI_STA_DISCONNECTED);
      WiFi.deliver(ARDUINO_EVENT_WIFI_STA_GOT_IP);
    } else if (cmd == "loss_on_read") {
      g_lossArmed = true;
    } else if (cmd == "unprovision") {
      g_ev.provisioned = false;
      g_ev.has_cfg = false;
    } else if (cmd == "cfg") {
      in >> g_cfgGen;
      g_ev.provisioned = true;
      g_ev.has_cfg = true;
      g_ev.cfg_generation = g_cfgGen.c_str();
    } else if (cmd == "degraded") {
      std::string gen;
      unsigned long ord = 0, mark = 0;
      in >> ord >> gen >> mark;
      OtaHello::JournalView& j = g_ev.journal;
      std::memset(&j, 0, sizeof j);
      j.state = OtaJournal::JournalState::Degraded;
      j.assoc = gen.size() == 36 && hex16(gen.substr(4), j.assoc_generation);
      j.assoc_ordinal = static_cast<uint32_t>(ord);
      std::memset(j.baseline_id, 0x5B, sizeof j.baseline_id);
      j.mark_present = true;
      j.mark = static_cast<uint32_t>(mark);
      if (!j.assoc) std::cout << "ERROR bad generation\n";
    } else if (cmd == "acks") {
      int on = 1;
      in >> on;
      g_brokerAcks = on != 0;
    } else if (cmd == "ackall") {
      g_brokerAcks = true;
      while (!g_withheld.empty()) puback(g_withheld.front());
      appIteration();
    } else if (cmd == "budget") {
      std::cout << "BUDGET " << heldHellos() << " " << s_mqtt.queueSize() << " " << s_helloWaits << "\n";
    } else if (cmd == "state") {
      std::cout << "STATE " << OtaSession::stateName(NgMqtt::sessionState()) << " "
                << s_session.session().conn.conn_seq << " " << (NgMqtt::sessionRestartWanted() ? 1 : 0) << "\n";
    } else if (cmd == "decisions") {
      for (; g_decided < g_decisions.size(); ++g_decided)
        std::cout << "DEC " << OtaSession::dispositionName(g_decisions[g_decided].d) << "\n";
    } else if (!cmd.empty()) {
      std::cout << "ERROR unknown command " << cmd << "\n";
    }
    flushPubs();
  }
  return 0;
}
