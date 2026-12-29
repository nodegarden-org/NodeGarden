#pragma once
// ============================================================================
//  Camera runtime — the node's camera, wired into the main loop.
//
//  This is the only camera file main.cpp knows about. It owns the driver, the
//  service and the HTTP server, and it decides three things the core cannot:
//  when to initialise, when to publish, and who currently holds port 80.
//
//  INITIALISATION TIMING
//  ---------------------
//  A camera-capable board initialises its camera during normal startup, BEFORE
//  any camera config exists. That is deliberate: whether an OV2640 answers is
//  a hardware fact, and the hub needs it in the very first hardware_info so
//  onboarding can tell a working camera node from a broken one before asking
//  anyone to configure it. A non-camera board does none of this and pays
//  nothing for it.
// ============================================================================
#include <Arduino.h>
#include <ArduinoJson.h>

#include "camera/camera_service.h"

namespace CameraRuntime {

// Resolve the camera for this board and, if it has one, bring it up. Safe and
// almost free on a board with no camera.
void begin();

// Apply the camera block of the stored config document (or its absence),
// read from the caller's one parse of it (main.cpp). Called wherever the
// device config is loaded. False: the block was not applied (no runtime, or a
// camera member parseConfig cannot read); the camera is then unscheduled.
// Camera hardware that did not come up is NOT a failure here: the block was
// taken and CameraService reports the hardware state itself.
bool applyConfig(JsonDocument& doc);

// Drive the schedule, the HTTP service and the announcement. `nodeId` is used
// for the MQTT topic; the network flags decide port ownership.
void tick(const String& nodeId, bool wifiConnected, bool portalActive,
          bool mqttConnected);

// Execute one manual command through the same CameraService/cache/event path.
// The returned result is used for the correlated command Ack.
Camera::ManualCaptureResult requestManualCapture(const String& nodeId,
                                                 const String& commandId);

// Runtime truth, for hardware_info.
const Camera::CameraService& service();

}  // namespace CameraRuntime
