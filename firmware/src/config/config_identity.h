#pragma once
// ============================================================================
//  The applied registration identity (issue #48, R2).
//
//  node_generation and config_version of the configuration this boot RUNS:
//  the committed document ConfigStore::load() returned and the version stored
//  with it, read together from that one document, so the pair can never
//  describe two different configurations.
//
//  This is the one owner. The identity-bound consumers read it from here:
//  the OTA session hello's `cfg`, the post-boot health observation,
//  runtime_status, the manual camera command's generation check and camera
//  event attribution. It is never taken from the optional camera block
//  (whose parsed copy a camera:null config used to clear, leaving every one
//  of those consumers with an empty generation), from a grant, or from any
//  other subsystem.
//
//  Fail closed: a document without a well-formed node_generation, or whose
//  config_version is not the stored one, yields no identity (known = false).
//  Nothing is invented and nothing is substituted; the consumers then
//  withhold what needs an identity (no hello, no health observation, no
//  runtime_status, every camera command refused).
// ============================================================================
#include <Arduino.h>
#include <ArduinoJson.h>

namespace ConfigIdentity {

struct Identity {
    bool     known = false;
    String   nodeGeneration;     // "gen_" + 32 lowercase hex; empty unless known
    uint32_t configVersion = 0;  // > 0; 0 unless known
};

// The V1 codec's gen_id rule (protocol_v1.cpp kGenId): "gen_" followed by 32
// lowercase hex digits, not all zero. The Hub issues nothing else
// (lifecycle.new_generation_id, migration 006).
bool wellFormedGeneration(const String& generation);

// The same rule over a JSON value's WHOLE decoded length (R4 F5): false
// unless `v` is a string, so no C-string conversion can turn
// "<gen>\u0000<anything>" into "<gen>" before it is judged.
bool wellFormedGenerationValue(JsonVariantConst v);

// A JSON string member without an embedded NUL (judged over its decoded
// length). `out` (optional) receives the value only when true.
bool fullString(JsonVariantConst v, String* out);

// Whether a command carries a node_generation member at all (R4c F5). Only
// an ABSENT member is the compatible "no generation" case; a present value
// that is not well formed (an explicit JSON null included) is invalid.
bool generationPresent(JsonVariantConst v);

// The command's generation as an ACK may echo it: the value when it is well
// formed (wellFormedGenerationValue: "gen_" + 32 lowercase hex, so it needs
// no JSON escaping), else empty and the ACK omits it (R4c F5). Correlation is
// the command_id's, never the generation's.
String echoGeneration(JsonVariantConst v);

// The identity of a committed configuration document. `storedVersion` is the
// version ConfigStore stored with it; the document's own config_version must
// equal it.
Identity fromCommitted(JsonDocument& doc, uint32_t storedVersion);
Identity fromCommitted(const String& configJson, uint32_t storedVersion);

// The running boot's identity: adopted where the stored configuration is
// loaded and applied (main.cpp, once per boot). Until then, and after a
// rejected adoption, it is unknown.
void adopt(const Identity& identity);
const Identity& effective();

// A committed configuration was applied this boot (adopt() ran), with or
// without a usable identity.
bool applied();

// The configuration transition barrier (R4 F2). A newer configuration has
// been committed durably while this boot still runs the one it applied; the
// boot ends with the controlled restart (ConfigHandler::restartPending():
// main.cpp flushes MQTT, so the commit's ACK is delivered, then restarts).
// From the commit to that restart the superseded runtime starts no
// identity-bound work: effective() is unknown (no hello, no health
// observation, no runtime_status, appReady() false), authorizes() refuses
// every command, calibration commands are refused (CalibrationHandler), and
// the OTA owner starts no new identity-bound OTA work (NgMqtt::OtaPorts::
// authority_hold: no `ota` admission, no T02 authorization, no baseline),
// while the safety rows of work already in the journal still run (T16 fence
// and association, T03, recovery, T10 rollback; R4c F2.1). The restart
// itself waits while the OTA core supervises a pending running image (R4c
// F2.2, NgMqtt::restartSelection). The new configuration is NOT adopted
// in this boot: effective() stays unknown until the restart whatever adopt()
// is given; the next boot loads and applies it.
void supersede();
bool superseded();

// A new boot's state (host harnesses model a reboot with it).
void clear();

// Registration authorization of an identity-bound command: its generation is
// the effective one, compared over the command value's whole decoded length
// (R4 F5). Says nothing about whether the subsystem is ready.
bool authorizes(JsonVariantConst commandGeneration);

}  // namespace ConfigIdentity
