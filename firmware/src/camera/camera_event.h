#pragma once
// ============================================================================
//  The camera MQTT notification: "a frame exists, here is its name".
//
//  Topic:  nodegarden/{node_id}/camera   (the hub's existing camera topic)
//
//  NOTIFY THEN PULL. The payload never carries JPEG bytes — a retained-ish
//  broker path is the wrong transport for a hundred kilobytes, and the hub
//  already fetches over HTTP. It also never carries a URL or a path: a node
//  that could name its own fetch target could point the hub anywhere.
//
//  TIME. The firmware's one clock authority is TimeSync (NTP against the hub),
//  and every measurement already expresses it the same way: `ts` plus
//  `time_relative` when the value is seconds-since-boot rather than an epoch.
//  The camera event reuses that exactly rather than inventing an ISO
//  `captured_at` the node cannot honestly produce before NTP syncs. When
//  `time_relative` is true, the hub's receive time remains authoritative.
// ============================================================================
#include <stdint.h>

#include <Arduino.h>

#include "camera/camera_types.h"

namespace Camera {

struct EventFacts {
    String     captureId;
    Resolution resolution = Resolution::Svga;
    // The node's current registration generation, taken from the applied
    // config — the SAME value measurements, ACKs and lifecycle messages carry.
    // The hub rejects a payload from a stale generation, which is what stops a
    // frame captured before a reinstall being presented as current evidence.
    String     nodeGeneration;
    uint32_t   ts           = 0;
    bool       timeRelative = true;
    const char* triggerType = "scheduled";
};

String buildEvent(const EventFacts& facts);
String eventTopic(const String& nodeId);

}  // namespace Camera
