#include "camera/camera_runtime.h"

#include <ArduinoJson.h>
#include <esp_random.h>

#include "camera/camera_config.h"
#include "camera/camera_event.h"
#include "camera/camera_http.h"
#include "camera/esp_camera_driver.h"
#include "config/config_identity.h"
#include "core/board_profile.h"
#include "core/logging.h"
#include "net/mqtt_client.h"
#include "runtime/time_sync.h"

namespace {
Camera::CameraService  s_service;
Camera::EspCameraDriver s_driver;
bool                   s_begun = false;

void publish(const String& nodeId, const Camera::CaptureEvent& event) {
    Camera::EventFacts facts;
    facts.captureId      = event.captureId;
    facts.resolution     = event.resolution;
    // The registration the capture belongs to: the applied config's own
    // generation (config/config_identity.h). Omitted when it has none.
    const ConfigIdentity::Identity& cfg = ConfigIdentity::effective();
    facts.nodeGeneration = cfg.known ? cfg.nodeGeneration : String("");
    facts.triggerType     = event.manual ? "manual" : "scheduled";

    // The node's one clock authority, expressed exactly as measurements do.
    const bool synced   = TimeSync::synced();
    facts.ts            = synced ? TimeSync::nowEpoch()
                                 : TimeSync::secondsSinceBoot();
    facts.timeRelative  = !synced;

    const String topic   = Camera::eventTopic(nodeId);
    const String payload = Camera::buildEvent(facts);
    if (NgMqtt::publish(topic, payload)) {
        LOG_I("cam: announced capture %s", event.captureId.c_str());
    } else {
        // The frame stays cached for its normal lifetime and the next due
        // capture coalesces behind it, so a broker outage costs at most one
        // uncollected frame — never a growing queue.
        LOG_W("cam: could not announce capture %s (broker unavailable)",
              event.captureId.c_str());
    }
}

}  // namespace

Camera::ManualCaptureResult CameraRuntime::requestManualCapture(
    const String& nodeId, const String& commandId) {
    Camera::ManualCaptureResult result =
        s_service.requestManualCapture(commandId, millis());
    if (result.status == Camera::ManualCaptureStatus::Captured &&
        result.newExecution) {
        publish(nodeId, result.event);
    }
    return result;
}

void CameraRuntime::begin() {
    // esp_random() is seeded by hardware and available before WiFi, which is
    // what makes the boot scope of a capture id independent of the clock.
    const uint32_t bootId = esp_random();
    s_service.begin(BoardProfile::camera(), &s_driver, bootId, millis());
    CameraHttp::begin(&s_service);
    s_begun = true;
}

bool CameraRuntime::applyConfig(JsonDocument& doc) {
    if (!s_begun) return false;

    Camera::Config config;
    if (!Camera::parseConfig(doc, config)) {
        s_service.clearConfig();
        return false;
    }
    s_service.applyConfig(config, millis());
    return true;
}

void CameraRuntime::tick(const String& nodeId, bool wifiConnected,
                         bool portalActive, bool mqttConnected) {
    if (!s_begun) return;

    // Port ownership first: a node that has just dropped into recovery must
    // release :80 before the portal tries to take it.
    CameraHttp::ensureOwnership(wifiConnected, portalActive);
    CameraHttp::tick();

    // The schedule runs regardless of MQTT, so a broker outage does not stop
    // the camera proving it still works; only the announcement needs a broker.
    const Camera::CaptureEvent event = s_service.tick(millis());
    if (!event.produced) return;

    if (mqttConnected) publish(nodeId, event);
    else LOG_W("cam: captured %s with no broker connection; not announced",
               event.captureId.c_str());
}

const Camera::CameraService& CameraRuntime::service() { return s_service; }
