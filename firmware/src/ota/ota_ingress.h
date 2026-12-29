// The v1 ingress seam (production integration step 2): the one place where
// the production MQTT sink hands a complete v1 message to its owner.
//
// Contract: docs/OTA_F1_B0_GENERATION_JOURNAL_ARCHITECTURE.md §4.6 rule 6,
// §5.9, §8.1 ("grant, receipt and recovery handlers post inputs").
//
// Ownership (verified, net/mqtt_client.cpp). espMqttClient runs without its
// internal task, so the library calls the message callback only from
// MqttClient::loop(), and only the application task (Arduino loop(),
// main.cpp) calls NgMqtt::loop(). publish() only enqueues. Reassembly,
// classification, the codec and this handoff therefore run synchronously on
// that one task, one message at a time, and that task is the owner context
// OtaCore::Core requires. There is no queue: nothing is deferred.
//
// Lifetime. A V1Message is a borrowed, synchronous, non-owning view, valid
// only until the owner returns. What it points at:
//   * a message delivered whole: `data` is the library's receive buffer
//     (MqttClient::_rxBuffer) and `topic` is the library parser's topic
//     storage (Parser::_packet.variableHeader.topic);
//   * an assembled message: `data` and `topic` are the reassembly context's
//     own buffers (NgMqtt::Reassembly, static);
//   * `parsed` is the sink's static codec result (s_v1); its key and string
//     slices point into `data`.
// These stay unchanged for the owner call only because nothing drives the
// MQTT client while it runs. Precondition (mandatory): the owner and
// everything it calls - nonce and store adapters, diagnostics, transport,
// any future dispatcher - MUST NOT call NgMqtt::loop() or MqttClient::loop()
// or otherwise pump the same client while a V1Message is being processed.
// A recursive pump makes the library read into _rxBuffer and parse into its
// parser before the sink is called back, so a whole message's `data` and
// `topic`, and every slice of `parsed`, can change underneath the owner;
// the sink's re-entry guard then refuses the nested callback, but only after
// the library has already reused its storage. The guard protects the
// sink's own storage (reassembly buffer, s_v1), not the library's.
// The production sink satisfies this: only the application loop pumps the
// client, and the production owner calls only the Tracker and the hello
// scheduler, neither of which pumps, publishes or keeps a pointer.
//
// Retention. Never keep a pointer from a V1Message, or a shallow copy of it
// or of *parsed, after the owner returns: the next message reuses all of
// that storage. Deferred handling needs owned bytes (and the topic) copied
// during the call, and must re-derive its views from that copy (parse it
// again, or keep decoded values); copied pointers into the original are
// never valid later.
//
// What reaches the owner: exactly the messages OtaInbound::route() sent V1
// (this node's cmd or session grant topic; never another node's topic, the
// unprovisioned topic, a legacy or an ambiguous payload), once each, with
// the codec's verdict as parseV1() left it, failed or not. A failed verdict
// is never authority for anything; it exists so the owner can apply step 1
// (§4.5.4: rejected / protocol_invalid behind the §5.9 gate).
//
// Production status: the owner is sessionOwner (net/mqtt_client.cpp,
// docs/OTA_SESSION_CONTROL_PLANE.md, docs/OTA_DURABLE_ADMISSION.md).
// Grant-channel messages go to the session tracker (ota/ota_session.h),
// then an applied grant or a baseline to OtaCore::Core; command-channel
// messages go to the Core. The Core and everything it calls (the NVS store,
// the nonce source, the evidence adapters) obey the no-recursive-pump and
// no-retention rules above: they read and write NVS and flash, never the
// MQTT client, and keep no pointer from the message. With the production
// executor `absent`, every `ota` is answered rejected / executor_absent.
#pragma once

#include <cstddef>
#include <cstdint>

#include "protocol_v1.h"

namespace OtaIngress {

struct V1Message {
  OtaProtocol::Channel channel;       // Cmd or Grant
  const char* topic;                  // NUL-terminated
  const uint8_t* data;                // the exact assembled bytes
  size_t len;
  const OtaProtocol::Parsed* parsed;  // the codec's verdict over `data`
};

// Called on the application task, synchronously inside NgMqtt::loop().
typedef void (*Owner)(void* ctx, const V1Message& m);

}  // namespace OtaIngress
