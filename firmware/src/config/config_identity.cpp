#include "config/config_identity.h"

#include <cstring>

namespace {
ConfigIdentity::Identity s_effective;
bool s_applied    = false;
bool s_superseded = false;

bool lowerHex(char c) { return (c >= '0' && c <= '9') || (c >= 'a' && c <= 'f'); }

// The rule over exactly `n` bytes (an embedded NUL is not lowercase hex).
bool wellFormed(const char* s, size_t n) {
    if (s == nullptr || n != 4 + 32) return false;
    if (s[0] != 'g' || s[1] != 'e' || s[2] != 'n' || s[3] != '_') return false;
    bool nonZero = false;
    for (size_t i = 4; i < n; ++i) {
        if (!lowerHex(s[i])) return false;
        if (s[i] != '0') nonZero = true;
    }
    return nonZero;
}
}  // namespace

bool ConfigIdentity::wellFormedGeneration(const String& generation) {
    return wellFormed(generation.c_str(), generation.length());
}

bool ConfigIdentity::wellFormedGenerationValue(JsonVariantConst v) {
    if (!v.is<JsonString>()) return false;
    const JsonString s = v.as<JsonString>();
    return wellFormed(s.c_str(), s.size());
}

bool ConfigIdentity::fullString(JsonVariantConst v, String* out) {
    if (!v.is<JsonString>()) return false;
    const JsonString s = v.as<JsonString>();
    if (s.c_str() == nullptr || std::strlen(s.c_str()) != s.size()) return false;
    if (out != nullptr) *out = String(s.c_str());
    return true;
}

bool ConfigIdentity::generationPresent(JsonVariantConst v) { return !v.isUnbound(); }

String ConfigIdentity::echoGeneration(JsonVariantConst v) {
    return wellFormedGenerationValue(v) ? String(v.as<const char*>()) : String();
}

ConfigIdentity::Identity ConfigIdentity::fromCommitted(JsonDocument& doc,
                                                       uint32_t storedVersion) {
    Identity id;
    if (storedVersion == 0 || !doc["config_version"].is<uint32_t>() ||
        doc["config_version"].as<uint32_t>() != storedVersion)
        return id;
    // Judged over the whole decoded value first; only a value that passed
    // (36 bytes, no NUL) is converted.
    if (!wellFormedGenerationValue(doc["node_generation"])) return id;
    id.known          = true;
    id.nodeGeneration = String(doc["node_generation"].as<const char*>());
    id.configVersion  = storedVersion;
    return id;
}

ConfigIdentity::Identity ConfigIdentity::fromCommitted(const String& configJson,
                                                       uint32_t storedVersion) {
    JsonDocument doc;
    if (deserializeJson(doc, configJson)) return Identity();
    return fromCommitted(doc, storedVersion);
}

void ConfigIdentity::adopt(const Identity& identity) {
    s_applied   = true;
    s_effective = identity.known ? identity : Identity();
}

const ConfigIdentity::Identity& ConfigIdentity::effective() {
    static const Identity kNone;
    return s_superseded ? kNone : s_effective;
}

bool ConfigIdentity::applied() { return s_applied; }

void ConfigIdentity::supersede() { s_superseded = true; }

bool ConfigIdentity::superseded() { return s_superseded; }

void ConfigIdentity::clear() {
    s_effective  = Identity();
    s_applied    = false;
    s_superseded = false;
}

bool ConfigIdentity::authorizes(JsonVariantConst commandGeneration) {
    const Identity& id = effective();
    if (!id.known || !commandGeneration.is<JsonString>()) return false;
    const JsonString g = commandGeneration.as<JsonString>();
    return g.size() == id.nodeGeneration.length() &&
           std::memcmp(g.c_str(), id.nodeGeneration.c_str(), g.size()) == 0;
}
