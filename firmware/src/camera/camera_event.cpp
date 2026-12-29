#include "camera/camera_event.h"

#include <ArduinoJson.h>

#include "config.h"

String Camera::eventTopic(const String& nodeId) {
    return String(NG_TOPIC_ROOT) + "/" + nodeId + "/camera";
}

String Camera::buildEvent(const EventFacts& facts) {
    JsonDocument doc;

    doc["capture_id"] = facts.captureId;

    // Field name follows the hub's existing camera reader
    // (hub/nodegarden/camera/image_fetcher.py), not a new word for the same
    // fact. One vocabulary, even where a shorter one would read better.
    doc["snapshot_resolution"] = resolutionName(facts.resolution);
    doc["trigger_type"] = facts.triggerType;

    // Same key the measurement payload uses. The hub's accepts_generation()
    // reads exactly this; a differently-named generation would be silently
    // treated as absent and fail closed on a strict registration.
    if (facts.nodeGeneration.length() > 0)
        doc["node_generation"] = facts.nodeGeneration;

    doc["ts"] = facts.ts;
    if (facts.timeRelative) doc["time_relative"] = true;

    String out;
    serializeJson(doc, out);
    return out;
}
