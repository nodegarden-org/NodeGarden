#pragma once
// ============================================================================
//  Reading the camera block out of an applied device config.
//
//  The firmware has validated and stored this object since the config step;
//  what it has never done is READ it. Everything the node does with a camera —
//  whether it schedules at all, how often, at what size — comes from here.
//
//  Absent or null camera -> Config{} (present=false). Not an error: most
//                           nodes are sensor nodes (camera:null is how the
//                           Hub says "no camera").
//  Present camera object -> intent. Whether anything happens is then a
//                           question for CameraService, which also needs the
//                           hardware to have come up.
//  Anything else         -> not applied (false): a camera member the node
//                           cannot read is a configuration failure, never
//                           "no camera" (R4 F3).
// ============================================================================
#include <ArduinoJson.h>

#include "camera/camera_service.h"

namespace Camera {

// `doc` is the stored config document. Its node_generation is not read here:
// the camera event carries the applied config's generation, which
// ConfigIdentity reads from the same document whether or not it has a
// camera block. False: the camera member is neither absent, null nor an
// object; `out` is then Config{}.
bool parseConfig(JsonDocument& doc, Config& out);

}  // namespace Camera
