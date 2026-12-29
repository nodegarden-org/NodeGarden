#pragma once
// ============================================================================
//  Node identity.
//
//  Node ID = last 3 bytes of the factory-burned MAC, lowercase hex, no
//  separators (e.g. "dd1e3f"). Globally unique, survives reflashes and hub
//  DB wipes -> stable identity for MQTT client ID and topic paths.
//
//  Why the LAST 3 bytes: the first 3 are the manufacturer OUI (often identical
//  across a batch). The last 3 are the unique part (16.7M values).
// ============================================================================
#include <Arduino.h>

namespace NodeIdentity {

// Reads the factory MAC and derives the IDs. Call once in setup(),
// before anything that needs nodeId().
void begin();

// 6-char lowercase hex, e.g. "dd1e3f".
const String& nodeId();

// Full MAC "AA:BB:CC:DD:EE:FF" (diagnostics / logs only).
const String& macAddress();

}  // namespace NodeIdentity
