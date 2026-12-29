#pragma once
// ============================================================================
//  Diagnostics — cumulative node-health counters for the payload.
//
//  heap is sampled live. wifi/mqtt reconnects count re-establishments since
//  boot (the first connect is not a reconnect). watchdog_resets survives soft/
//  watchdog resets via RTC memory (reset on power loss). i2c_resets is a real
//  0 until I2C bus-hang recovery exists.
// ============================================================================
#include <ArduinoJson.h>

namespace Diagnostics {

void begin();          // call early in setup(): reads the reset reason
void onWifiConnect();  // call on each WiFi (re)connect
void onMqttConnect();  // call on each MQTT (re)connect
void fill(JsonObject diagnostics);

}  // namespace Diagnostics
