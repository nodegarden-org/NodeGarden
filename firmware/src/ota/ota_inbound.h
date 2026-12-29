// Inbound MQTT routing for OTA protocol v1 (F1-B1B): the exact topic grammar,
// the v1/legacy split, and the boundary to the v1 codec.
//
// Contract: docs/OTA_F1_B0_GENERATION_JOURNAL_ARCHITECTURE.md §4.1 (topics),
// §4.2.1 (which messages are v1), §4.2.4 (caps), §4.6 rule 6 (dispatch).
//
// Topics a node accepts, each addressed to its own node_id ([0-9a-f]{6}):
//   nodegarden/{node_id}/cmd                 Cmd               v1 or legacy
//   nodegarden/session/{node_id}/grant       SessionGrant      v1 only (Grant channel)
//   nodegarden/unprovisioned/{node_id}/cmd   UnprovisionedCmd  legacy only (pre-existing)
// Everything else is refused with a TopicError, including the node → Hub
// topics (status, session hello): a node never consumes them.
//
// On Cmd, a message is v1 iff its top-level `cmd` is ota, ota_authorize or
// ota_receipt AND it has a top-level `ota_v` member (§4.2.1). The legacy
// handler parses with ArduinoJson, which decodes escapes and keeps one of
// duplicate keys, so the split fails closed (classifyCommand): a payload is
// Legacy only if its top-level object walks cleanly to its end with at most
// one `cmd` (unescaped if a string) and no `ota_v`. Keys count by what they
// decode to: one decoding to `cmd` or `ota_v` must be a plain '"'-quoted key
// (else Ambiguous); any other key may be escaped or '-quoted.
// Any `ota_v` makes it V1 (one OTA `cmd`) or Ambiguous; anything else the walk
// cannot settle is Ambiguous, and Ambiguous is dropped, never legacy. A v1
// message with, say, whitespace is still V1 and is refused by the codec as
// non_canonical. Ordinary legacy commands, including the H3-B `ota` shape
// without `ota_v`, keep going to the legacy handler unchanged; members nested
// below the top level never matter. UnprovisionedCmd passes Legacy only.
//
// Only complete messages may be routed (NgMqtt::Reassembly's sink). Nothing
// here executes or authorizes anything.
#pragma once

#include <cstddef>
#include <cstdint>

#include "protocol_v1.h"

namespace OtaInbound {

const size_t kTopicMax = 64;  // §4.6; longer topics are malformed for every route

enum class TopicKind : uint8_t { Invalid, Cmd, UnprovisionedCmd, SessionGrant };

enum class TopicError : uint8_t {
  None,
  Malformed,           // null, empty, too long, empty level, control/non-ASCII byte or wildcard
  WrongRoot,           // first level is not "nodegarden"
  WrongDepth,          // not the depth of any accepted topic for its second level
  BadNodeId,           // the node_id level is not [0-9a-f]{6}
  OtherNode,           // a valid node_id, but not this node's
  UnsupportedChannel,  // this node's id, but a leaf the node does not consume
};

struct TopicInfo {
  TopicKind kind;
  TopicError error;  // None iff kind != Invalid
};

bool validNodeId(const char* s, size_t len);
// `selfNodeId` must be a valid node_id; otherwise every topic is OtherNode.
TopicInfo classifyTopic(const char* topic, const char* selfNodeId);

// §4.2.1 on a cmd payload, fail closed (see above). Reads, never copies.
enum class Command : uint8_t { Legacy, V1, Ambiguous };
Command classifyCommand(const uint8_t* data, size_t len);

enum class Route : uint8_t { Drop, Legacy, V1 };

struct Decision {
  Route route;
  TopicKind topic;
  TopicError topicError;          // set when the topic is refused
  Command command;                // the payload's class; V1 on SessionGrant
  OtaProtocol::Channel channel;   // meaningful when route == V1
};

// Classifies one COMPLETE message. Reads `data`, never copies or parses it.
Decision route(const char* topic, const uint8_t* data, size_t len, const char* selfNodeId);

// For a V1 decision only: the channel's byte cap (§4.2.4), then the codec,
// then (session topics) payload node_id == the topic's node_id, which route()
// already required to be `selfNodeId` (§4.1); a mismatch is BadValue with
// field "topic.node_id", a rule id in the codec's style.
// `out` points into `data`, so it is valid only while `data` is (for the
// reassembly sink: during the sink call). A non-V1 decision never reaches
// the codec and yields UnknownMessage.
OtaProtocol::Error parseV1(const Decision& d, const uint8_t* data, size_t len,
                           const char* selfNodeId, OtaProtocol::Parsed& out);

const char* topicErrorName(TopicError e);
// Why a Drop decision was dropped: the topic error, else the payload's class.
const char* dropReason(const Decision& d);

}  // namespace OtaInbound
