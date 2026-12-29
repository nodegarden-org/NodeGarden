#pragma once
// ============================================================================
//  The `camera` object inside hardware_info.
//
//  Three shapes, one per public state:
//
//    {"state":"not_supported","sensor":null,"failure_code":null}
//    {"state":"ready","sensor":"OV2640","failure_code":null}
//    {"state":"failed","sensor":"OV2640","failure_code":"sensor_not_detected"}
//
//  Note what is NOT here: psram_size. hardware_info already reports it at the
//  top level, and a second copy inside the camera object would be a fact with
//  two homes that can disagree.
//
//  Split into its own translation unit so the exact JSON can be host-tested
//  against the real CameraService. hardware_info.cpp itself scans I2C and
//  cannot leave the ESP32.
// ============================================================================
#include <ArduinoJson.h>

#include "camera/camera_service.h"

namespace Camera {

// Fill `target` with the camera capability object for this runtime state.
void fillCapability(JsonObject target, const CameraService& service);

}  // namespace Camera
