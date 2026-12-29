#pragma once
// ============================================================================
//  Board profile — resolves board-specific behaviour from the NVS board id.
//
//  The universal binary stores only the board id (e.g. "bp_devkit30") in NVS.
//  This registry maps that id to the few things the firmware needs at runtime:
//  the board's I2C pins and camera capability. Pin capability checks for config
//  validation are chip-level (ADC1/input-only/flash), universal to the ESP32 —
//  the firmware does not replicate the hub's full per-board pin_map (the hub is
//  the authoritative pin validator; this is a safety net).
// ============================================================================
#include <Arduino.h>

#include "core/camera_board_profile.h"

namespace BoardProfile {

void begin(const String& boardProfId);  // resolve active profile from NVS id

// The exact id this node was flashed with, verbatim from NVS — including an
// id this build does not recognise. This is the node's board IDENTITY and the
// value reported to the hub in hardware_info; it must never be replaced by a
// fallback, or the hub would record a board the node does not have.
const char* configuredId();

// The profile actually driving runtime behaviour. Falls back to the 30-pin
// DevKit when configuredId() is unknown to this build, so pins stay defined.
const char* id();
uint8_t     i2cSda();
uint8_t     i2cScl();
bool        hasCamera();

// The integrated camera bus for the profile driving runtime behaviour, from
// the GENERATED table in camera_board_profile.h. Never null: a board with no
// camera resolves to a profile whose `supported` is false, so callers branch
// on one fact instead of on a pointer.
//
// This is static DESIGN capability ("this board can host a camera"), not
// runtime state ("a camera initialised"). CameraService owns the second.
const CameraBoard::Profile& camera();

// Chip-level pin capabilities (true for the ESP32 regardless of board).
bool isAdc1(int gpio);       // GPIO32-39 — safe with WiFi active
bool isInputOnly(int gpio);  // GPIO34-39 — no output, no internal pull
bool canDigital(int gpio);   // valid, not input-only, not flash-connected

}  // namespace BoardProfile
