#include "runtime/provisioned_status.h"

#include <ArduinoJson.h>

#include "camera/camera_capability.h"
#include "config.h"

String ProvisionedStatus::topic(const String& nodeId) {
    return String(NG_TOPIC_ROOT) + "/" + nodeId + "/runtime_status";
}

String ProvisionedStatus::build(const String& nodeGeneration, const String& ip,
                                const Camera::CameraService& camera) {
    JsonDocument doc;
    doc["node_generation"] = nodeGeneration;
    doc["ip"] = ip;
    Camera::fillCapability(doc["camera"].to<JsonObject>(), camera);
    String out;
    serializeJson(doc, out);
    return out;
}
