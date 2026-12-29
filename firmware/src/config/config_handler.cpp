#include "config/config_handler.h"

#include <ArduinoJson.h>

#include "config.h"
#include "core/logging.h"
#include "config/config_identity.h"
#include "config/config_store.h"
#include "config/config_validate.h"
#include "config/calibration_handler.h"
#include "camera/camera_runtime.h"
#include "camera/manual_capture_journal.h"
#include "net/mqtt_client.h"
#include "hardware/hardware_info.h"
#include "ota/legacy_ota_json.h"

namespace {
String s_nodeId;
bool   s_provisioned   = false;  // cached; avoids re-reading NVS every heartbeat
bool   s_restartPending = false;
String s_manualCommandThisBoot;

String unprovCmd()    { return "nodegarden/unprovisioned/" + s_nodeId + "/cmd"; }
String unprovStatus() { return "nodegarden/unprovisioned/" + s_nodeId + "/status"; }
String provCmd()      { return "nodegarden/" + s_nodeId + "/cmd"; }
String provStatus()   { return "nodegarden/" + s_nodeId + "/status"; }

// Every ACK is serialized by ArduinoJson (R4c F5): command_id and the other
// echoed strings are escaped, so no command value can make the ACK invalid
// JSON. The generation is echoed only when well formed
// (ConfigIdentity::echoGeneration), else omitted.
void publishAck(const String& statusTopic, JsonDocument& ack, const String& nodeGeneration) {
    if (!nodeGeneration.isEmpty()) ack["node_generation"] = nodeGeneration;
    if (ack.overflowed()) {
        LOG_E("cfg: ACK not built (out of memory); the Hub redelivers");
        return;
    }
    String p;
    serializeJson(ack, p);
    NgMqtt::publish(statusTopic, p);
}

void ackApplied(const String& statusTopic, const String& commandId,
                uint32_t version, bool restart, const String& nodeGeneration) {
    JsonDocument ack;
    ack["cmd"] = "config";
    ack["command_id"] = commandId;
    ack["status"] = "applied";
    ack["config_version"] = version;
    if (restart) ack["restart"] = true;
    publishAck(statusTopic, ack, nodeGeneration);
    LOG_I("cfg: ACK applied v=%u restart=%d", (unsigned)version, restart ? 1 : 0);
}

void ackRejected(const String& statusTopic, const String& commandId,
                 const String& reason, const String& nodeGeneration) {
    JsonDocument ack;
    ack["cmd"] = "config";
    ack["command_id"] = commandId;
    ack["status"] = "rejected";
    ack["reason"] = reason;
    publishAck(statusTopic, ack, nodeGeneration);
    LOG_W("cfg: ACK rejected reason=%s", reason.c_str());
}

void ackCameraCapture(const String& statusTopic, const String& commandId,
                      const String& nodeGeneration,
                      const Camera::ManualCaptureResult& result) {
    JsonDocument ack;
    ack["cmd"] = "camera_capture";
    ack["command_id"] = commandId;
    if (result.status == Camera::ManualCaptureStatus::Captured) {
        ack["status"] = "captured";
        ack["capture_id"] = result.event.captureId;
    } else {
        const char* reason = "invalid_command";
        if (result.status == Camera::ManualCaptureStatus::CameraNotReady)
            reason = "camera_not_ready";
        else if (result.status == Camera::ManualCaptureStatus::CameraBusy)
            reason = "camera_busy";
        else if (result.status == Camera::ManualCaptureStatus::CaptureFailed)
            reason = "capture_failed";
        ack["status"] = "rejected";
        ack["reason"] = reason;
    }
    publishAck(statusTopic, ack, nodeGeneration);
}
}  // namespace

void ConfigHandler::begin(const String& nodeId) {
    s_nodeId      = nodeId;
    s_provisioned = ConfigStore::hasConfig();  // one NVS read at boot
    s_restartPending = false;
    s_manualCommandThisBoot = "";
}

bool ConfigHandler::isProvisioned() { return s_provisioned; }

bool ConfigHandler::restartPending() { return s_restartPending; }

void ConfigHandler::handleMessage(const String& topic, const String& payload) {
    const bool fromProvisioned = topic.equals(provCmd());
    const String statusTopic   = fromProvisioned ? provStatus() : unprovStatus();

    LOG_I("cfg: cmd on %s (%u bytes)", topic.c_str(), (unsigned)payload.length());

    JsonDocument doc;
    if (deserializeJson(doc, payload)) {
        LOG_W("cfg: invalid JSON cannot be correlated; no command ack emitted");
        return;
    }

    const String cmd = String((const char*)(doc["cmd"] | ""));
    const String commandId = String((const char*)(doc["command_id"] | ""));
    // Echoed only when well formed (no embedded NUL, R4 F5; nothing that
    // would need escaping, R4c F5); authorization below reads the member
    // itself, never this copy.
    const String nodeGeneration = ConfigIdentity::echoGeneration(doc["node_generation"]);
    if (commandId.isEmpty()) {
        LOG_W("cfg: ignoring uncorrelated cmd '%s'", cmd.c_str());
        return;
    }

    // Calibration commands (provisioned cmd topic only).
    if (fromProvisioned &&
        (cmd == "calibrate" || cmd == "calibrate_save" || cmd == "calibrate_abort")) {
        CalibrationHandler::handle(cmd, doc, statusTopic);
        return;
    }

    if (cmd == "camera_capture") {
        Camera::ManualCaptureResult result;
        // A command from another generation cannot operate this boot's
        // Camera, even if a stale broker delivery reaches it. Authorization
        // is the registration's (the applied config's own generation), not
        // the camera's: a current-generation command reaches CameraService,
        // which answers camera_not_ready for an unconfigured or failed
        // camera (issue #48). Compared over the member's whole length (R4
        // F5), and refused for every generation once a newer configuration
        // is committed and the restart is pending (R4 F2): neither the
        // superseded one nor the committed one runs a capture in this boot.
        if (!fromProvisioned || !ConfigIdentity::authorizes(doc["node_generation"])) {
            result.status = Camera::ManualCaptureStatus::InvalidCommand;
        } else {
            Camera::ManualCaptureRecord stored;
            if (Camera::ManualCaptureJournal::load(
                    nodeGeneration, commandId, stored)) {
                if (s_manualCommandThisBoot == commandId) {
                    // Same-boot MQTT duplicate: CameraService replays the exact
                    // result/capture ID without touching hardware.
                    result = CameraRuntime::requestManualCapture(s_nodeId, commandId);
                    Camera::ManualCaptureJournal::finish(
                        nodeGeneration, commandId, result);
                } else {
                    // Recovered after reboot. A formerly captured frame no
                    // longer exists in the RAM cache, and an in-progress write
                    // is uncertain; both fail closed instead of recapturing.
                    result.status = (stored.executing ||
                                     stored.status == Camera::ManualCaptureStatus::Captured)
                        ? Camera::ManualCaptureStatus::CaptureFailed
                        : stored.status;
                    result.newExecution = false;
                    Camera::ManualCaptureJournal::finish(
                        nodeGeneration, commandId, result);
                }
            } else if (!Camera::ManualCaptureJournal::begin(
                           nodeGeneration, commandId)) {
                result.status = Camera::ManualCaptureStatus::CaptureFailed;
            } else {
                result = CameraRuntime::requestManualCapture(s_nodeId, commandId);
                s_manualCommandThisBoot = commandId;
                Camera::ManualCaptureJournal::finish(
                    nodeGeneration, commandId, result);
            }
        }
        ackCameraCapture(statusTopic, commandId, nodeGeneration, result);
        return;
    }

    // An H3-B `ota` (no ota_v; v1 never reaches this handler): rejected /
    // protocol_unsupported in the H3-B event envelope (§4.5.12), whatever
    // the v1 session; silent unless both identifiers are valid.
    if (cmd == "ota") {
        char reply[OtaLegacy::kRejectionCap];
        if (OtaLegacy::reply(fromProvisioned, doc, reply, sizeof reply) == 0) {
            LOG_W("cfg: ignoring H3-B ota without valid identifiers");
            return;
        }
        NgMqtt::publish(statusTopic, String(reply));
        LOG_W("cfg: H3-B ota rejected (protocol_unsupported)");
        return;
    }

    if (cmd != "config") {
        LOG_W("cfg: ignoring unsupported cmd '%s'", cmd.c_str());
        return;  // find/... are future steps
    }

    // The committed document is the next boot's registration identity: a
    // node_generation it carries must be usable over its whole length (R4
    // F5), or the node would ACK `applied` for a configuration under which
    // it could never send a hello. Only an absent member is the compatible
    // no-generation case; an explicit null is a present, invalid value (R4c).
    if (ConfigIdentity::generationPresent(doc["node_generation"]) &&
        !ConfigIdentity::wellFormedGenerationValue(doc["node_generation"])) {
        ackRejected(statusTopic, commandId, "invalid_node_generation", nodeGeneration);
        return;
    }

    ConfigValidate::Result vr =
        ConfigValidate::validate(doc, ConfigStore::currentVersion());
    if (!vr.ok) {
        ackRejected(statusTopic, commandId, vr.reason, nodeGeneration);
        return;
    }

    const uint32_t version = doc["config_version"].as<uint32_t>();
    String stored;
    serializeJson(doc, stored);  // store the validated config payload

    // `applied` only with positive evidence that the next boot applies this
    // configuration (ConfigStore::CommitResult, R4c F2.3).
    const ConfigStore::CommitResult committed =
        ConfigStore::commit(stored, NG_CONFIG_SCHEMA_VERSION, version);
    if (committed == ConfigStore::CommitResult::NotCommitted) {
        // The previous configuration is still the selected one: nothing
        // changed, the running boot carries on under it.
        ackRejected(statusTopic, commandId, "nvs_write_failed", nodeGeneration);
        return;
    }
    if (committed == ConfigStore::CommitResult::Uncertain) {
        // The store can no longer show which configuration the next boot
        // applies, so neither `applied` nor the running one: not ACKed as
        // applied, the running configuration superseded (nothing
        // identity-bound under it any more) and the restart pending, after
        // which the hello reports whatever the boot path actually loaded.
        ConfigIdentity::supersede();
        ackRejected(statusTopic, commandId, "nvs_write_uncertain", nodeGeneration);
        s_restartPending = true;
        LOG_E("cfg: commit outcome uncertain -> restart pending");
        return;
    }

    if (fromProvisioned || ConfigIdentity::applied()) {
        // Live reconfiguration (or a late initial-topic delivery after this
        // boot already applied a configuration) -> the commit supersedes the
        // running configuration at once (R4 F2): nothing identity-bound runs
        // under it any more, and the committed one is adopted only by the
        // next boot. Ack now, restart from the main loop once the ack has
        // actually flushed (espMqttClient publishes asynchronously).
        ConfigIdentity::supersede();
        ackApplied(statusTopic, commandId, version, /*restart=*/true, nodeGeneration);
        s_restartPending = true;
        LOG_W("cfg: reconfig applied -> restart pending (flush then reboot)");
    } else {
        // Initial config -> transition in place to provisioned.
        ackApplied(statusTopic, commandId, version, /*restart=*/false, nodeGeneration);
        s_provisioned = true;
        NgMqtt::unsubscribe(unprovCmd());
        NgMqtt::publishRetained(HardwareInfo::topic(), "");  // clear registration
        NgMqtt::subscribe(provCmd(), 1);
        LOG_I("cfg: provisioned -> cleared hw_info, subscribed %s", provCmd().c_str());
        // Step 6: read configured devices + start publishing measurements.
    }
}
