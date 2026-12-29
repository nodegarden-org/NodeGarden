// The legacy handler's `ota` branch (config/config_handler.cpp) over the
// ArduinoJson document it has already parsed, kept here so that the host
// tests run the production decision itself (test/test_mqtt_inbound.cpp).
// See legacy_ota.h for the contract.
#pragma once

#include <ArduinoJson.h>

#include "ota/legacy_ota.h"

namespace OtaLegacy {

// A string member's exact bytes and length; null for any other type.
inline JsonString legacyString(JsonVariantConst v) {
  return v.is<JsonString>() ? v.as<JsonString>() : JsonString();
}

// The reply for one legacy command `doc` received on the provisioned
// command topic (`provisionedCmd`), else 0 with `out` untouched: only an
// object whose `cmd` is exactly "ota", with no `ota_v` member (OtaInbound
// already routes every such message V1 or drops it), and whose command_id
// and node_generation are strings in their v1 domains.
inline size_t reply(bool provisionedCmd, const JsonDocument& doc, char* out, size_t cap) {
  if (!provisionedCmd) return 0;
  const JsonObjectConst msg = doc.as<JsonObjectConst>();
  if (msg.isNull() || legacyString(msg["cmd"]) != JsonString("ota")) return 0;
  for (JsonPairConst member : msg) {
    if (member.key() == JsonString("ota_v")) return 0;
  }
  const JsonString id = legacyString(msg["command_id"]);
  const JsonString gen = legacyString(msg["node_generation"]);
  return protocolUnsupported(id.c_str(), id.size(), gen.c_str(), gen.size(), out, cap);
}

}  // namespace OtaLegacy
