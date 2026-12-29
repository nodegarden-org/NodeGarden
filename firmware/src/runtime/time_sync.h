#pragma once
// ============================================================================
//  Time sync — NTP against the hub (not the internet).
//
//  The hub runs an NTP server (Chrony). The node syncs against the stored hub
//  address, so timekeeping never needs internet access. Until the first sync
//  succeeds, measurements use relative timestamps (seconds since boot +
//  time_relative:true); the hub anchors those to its receive time. Once synced,
//  measurements carry absolute Unix epoch seconds. The ESP32 SNTP daemon
//  re-polls on its own to correct RTC drift.
// ============================================================================
#include <Arduino.h>

namespace TimeSync {

void begin(const String& ntpServer);  // configure SNTP against the hub
void tick();                           // flip `synced` once absolute time arrives

bool     synced();             // true once we have an absolute time reference
uint32_t nowEpoch();           // absolute Unix seconds (valid when synced())
uint32_t secondsSinceBoot();   // relative fallback (millis based)

}  // namespace TimeSync
