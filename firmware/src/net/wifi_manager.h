#pragma once
// ============================================================================
//  WiFi (STA) connection — non-blocking two-tier state machine.
//
//  Tier-1 (0–2 min): retry every 5s. Tier-2 (after 2 min): captive portal
//  (SoftAP + web form) activates alongside a 30s STA retry. On connect the
//  portal tears down. Drives entirely from tick() — never blocks the loop, so
//  MQTT (and later sensors) keep running.
//
//  BLE provisioning (Method 2) is a separate step (4b).
// ============================================================================
#include <Arduino.h>

namespace WifiManager {

// Set credentials and start connecting (non-blocking, enters Tier-1).
void begin(const String& ssid, const String& pass);

// Drive the state machine + service the captive portal. Call every loop().
void tick();

bool   connected();
bool   inRecovery();   // true while Tier-2 (AP + portal) is active
String ip();
int    rssi();

// How many STA link losses the Wi-Fi driver has reported since boot: a
// disconnect, a lost or changed IP address, or the STA stopping. Counted in
// Arduino's event task when the event is delivered, so a loss is not
// missed however briefly the link was down, and whether or not tick() or
// WiFi.status() ever saw it. Only a change matters: a value differing from
// one read earlier means at least one loss in between. The counter is all
// the event task touches; any context may read it.
uint32_t lossCount();

// New WiFi credentials from the captive portal (or BLE later).
// Persists to NVS and triggers an immediate reconnect attempt.
void setCredentials(const String& ssid, const String& pass);

}  // namespace WifiManager
