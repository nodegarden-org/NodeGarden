#pragma once
// ============================================================================
//  hardware_info — the reduced discovery payload published on each fresh
//  MQTT connection and refreshed while the node is unprovisioned.
//
//  Topic:  nodegarden/unprovisioned/{node_id}/hardware_info   (retained)
//  Signals the hub that a new node is present and ready for onboarding.
//
//  I2C discovery scans the board-profile bus and classifies Bosch sensors by
//  chip ID. 1-Wire discovery remains empty until it has an explicit bus pin.
// ============================================================================
#include <Arduino.h>

namespace HardwareInfo {

String buildJson();  // serialized reduced hardware_info
String topic();      // nodegarden/unprovisioned/{node_id}/hardware_info

}  // namespace HardwareInfo
