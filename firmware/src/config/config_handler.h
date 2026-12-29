#pragma once
// ============================================================================
//  Config handler — routes inbound `config` commands.
//
//  Flow: parse -> validate -> commit (dual-slot NVS) -> ack on the status topic.
//  On a successful INITIAL config (unprovisioned/cmd): transition to provisioned
//  (unsubscribe unprovisioned cmd, clear retained hardware_info, subscribe the
//  permanent cmd topic). On a successful RECONFIG (provisioned cmd): ack with
//  restart:true, then esp_restart().
//
//  Reading devices / publishing measurements is the next step (drivers).
// ============================================================================
#include <Arduino.h>

namespace ConfigHandler {

void begin(const String& nodeId);

// Entry point from the MQTT message callback.
void handleMessage(const String& topic, const String& payload);

// True if a valid config is stored (node is provisioned).
bool isProvisioned();

// True after a live-reconfig ack: main must flush MQTT then esp_restart().
bool restartPending();

}  // namespace ConfigHandler
