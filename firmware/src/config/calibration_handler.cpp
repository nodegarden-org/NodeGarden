#include "config/calibration_handler.h"

#include "config/calibration_store.h"
#include "config/config_identity.h"
#include "core/logging.h"
#include "net/mqtt_client.h"
#include "runtime/scheduler.h"

namespace {
// Serialized by ArduinoJson, so command values are escaped; the generation is
// echoed only when well formed (R4c F5).
void publish(const String& statusTopic, JsonDocument& ack, const String& nodeGeneration) {
    if (!nodeGeneration.isEmpty()) ack["node_generation"] = nodeGeneration;
    if (ack.overflowed()) {
        LOG_E("cal: ACK not built (out of memory)");
        return;
    }
    String p;
    serializeJson(ack, p);
    NgMqtt::publish(statusTopic, p);
}

void ackStatus(const String& statusTopic, const String& cmd, const char* status,
               const String& commandId, const String& device,
               const String& nodeGeneration) {
    JsonDocument ack;
    ack["cmd"] = cmd;
    ack["command_id"] = commandId;
    ack["status"] = status;
    ack["device"] = device;
    publish(statusTopic, ack, nodeGeneration);
    LOG_I("cal: ACK %s %s device=%s", cmd.c_str(), status, device.c_str());
}

void ackRejected(const String& statusTopic, const String& cmd,
                 const String& commandId, const char* reason,
                 const String& nodeGeneration) {
    JsonDocument ack;
    ack["cmd"] = cmd;
    ack["command_id"] = commandId;
    ack["status"] = "rejected";
    ack["reason"] = reason;
    publish(statusTopic, ack, nodeGeneration);
    LOG_W("cal: ACK %s rejected reason=%s", cmd.c_str(), reason);
}
}  // namespace

bool CalibrationHandler::handle(const String& cmd, JsonDocument& doc,
                                const String& statusTopic) {
    const String device = String((const char*)(doc["device"] | ""));
    const String commandId = String((const char*)(doc["command_id"] | ""));
    const String nodeGeneration = ConfigIdentity::echoGeneration(doc["node_generation"]);
    if (commandId.isEmpty()) return false;

    // R4c F2.4: a newer configuration is committed and the restart that
    // applies it is pending (ConfigIdentity::superseded). Calibration belongs
    // to the superseded runtime: no calibration mode starts or ends here and,
    // above all, no coefficients are persisted from it (they are keyed by
    // device id and would outlive the configuration). The restart ends any
    // calibration in progress; the operator calibrates again under the new
    // configuration.
    if (ConfigIdentity::superseded()) {
        ackRejected(statusTopic, cmd, commandId, "restart_pending", nodeGeneration);
        return true;
    }

    if (cmd == "calibrate") {
        // Defensive (the hub gates these before sending):
        if (device.isEmpty() || !Scheduler::isCalibratable(device)) {
            ackRejected(statusTopic, cmd, commandId, "not_calibratable", nodeGeneration);
            return true;
        }
        if (!Scheduler::calibratingDevice().isEmpty()) {
            ackRejected(statusTopic, cmd, commandId, "already_calibrating", nodeGeneration);
            return true;
        }
        // (Battery on_demand precondition would go here; wired is always ready.)
        Scheduler::startCalibration(device);
        ackStatus(statusTopic, cmd, "started", commandId, device, nodeGeneration);
        return true;
    }

    if (cmd == "calibrate_abort") {
        if (device.isEmpty() || Scheduler::calibratingDevice() != device) {
            ackRejected(statusTopic, cmd, commandId, "not_calibrating", nodeGeneration);
            return true;
        }
        Scheduler::stopCalibration();  // no coefficients written
        ackStatus(statusTopic, cmd, "applied", commandId, device, nodeGeneration);
        return true;
    }

    if (cmd == "calibrate_save") {
        if (device.isEmpty() || Scheduler::calibratingDevice() != device) {
            ackRejected(statusTopic, cmd, commandId, "not_calibrating", nodeGeneration);
            return true;
        }
        bool hasSlope  = doc["slope"].is<float>()  || doc["slope"].is<int>();
        bool hasOffset = doc["offset"].is<float>() || doc["offset"].is<int>();
        if (!hasSlope || !hasOffset) {
            ackRejected(statusTopic, cmd, commandId, "invalid_coefficients", nodeGeneration);
            return true;
        }
        float slope  = doc["slope"].as<float>();
        float offset = doc["offset"].as<float>();
        if (!CalibrationStore::save(device, slope, offset)) {
            // NVS unconfirmed -> keep previous coefficients, stay in cal mode.
            ackRejected(statusTopic, cmd, commandId, "nvs_write_failed", nodeGeneration);
            return true;
        }
        Scheduler::stopCalibration();  // resume normal schedule with new coeffs
        ackStatus(statusTopic, cmd, "applied", commandId, device, nodeGeneration);
        return true;
    }

    return false;
}
