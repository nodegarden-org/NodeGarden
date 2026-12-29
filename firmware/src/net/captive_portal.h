#pragma once
// ============================================================================
//  Captive portal (Tier-2 WiFi recovery, Method 3).
//
//  Opens SoftAP "NodeGarden-{node_id}", hijacks DNS to the AP, and serves a
//  one-screen WiFi credential form. On submit it hands the new credentials to
//  WifiManager (which persists them + reconnects). Runs in AP+STA so the user
//  keeps seeing live status while the node retries the real network.
//
//  Screen 2 (hub address / mDNS) is a later follow-up — not in this step.
// ============================================================================
#include <Arduino.h>

namespace CaptivePortal {

void start(const String& nodeId);  // bring up AP + DNS + HTTP
void tick();                        // service DNS + HTTP; call every loop while active
void stop();                        // tear everything down
bool active();

}  // namespace CaptivePortal
