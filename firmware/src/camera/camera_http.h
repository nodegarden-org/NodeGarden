#pragma once
// ============================================================================
//  The node's operational camera HTTP service.
//
//  PORT 80 HAS EXACTLY ONE OWNER AT A TIME
//  ---------------------------------------
//  The firmware already runs a WebServer on port 80: the captive portal that
//  recovers WiFi credentials. Two listeners on one port is not a race that
//  shows up in testing — the second bind simply fails, and whichever server
//  lost is silently dead for the rest of the boot.
//
//  So ownership is stated rather than hoped for, and it follows the WiFi state
//  machine that already decides when the portal exists:
//
//    RECOVERY  (portal up, AP+STA)   -> portal owns :80, camera HTTP is down
//    CONNECTED (portal torn down)    -> camera HTTP may own :80
//    anything else                   -> camera HTTP is down
//
//  ensureOwnership() is called every loop and moves the service to whichever
//  side of that rule currently holds. A transition back into recovery stops
//  the camera server BEFORE the portal starts, because the portal is how a
//  user rescues a node and it must never be the one that loses the bind.
// ============================================================================
#include <Arduino.h>

#include "camera/camera_service.h"

namespace CameraHttp {

// `service` must outlive this module; the runtime owns both.
void begin(Camera::CameraService* service);

// Bring the operational server up or down to match the current network state.
// `portalActive` is the captive portal's own view of itself — the one fact
// that decides who may hold the port.
void ensureOwnership(bool wifiConnected, bool portalActive);

// Service pending requests. Cheap no-op while the server is not running.
void tick();

bool running();

}  // namespace CameraHttp
