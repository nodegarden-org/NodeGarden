#pragma once

#include <Arduino.h>

#include "camera/camera_service.h"

namespace Camera {

// One durable manual-command record. Command delivery is serialized, so the
// only command that can need recovery after a reboot is the latest accepted
// one. The record is written before Camera ownership is requested: an
// uncertain recovered execution fails closed rather than taking a second
// physical frame.
struct ManualCaptureRecord {
    ManualCaptureStatus status = ManualCaptureStatus::CaptureFailed;
    String captureId;
    bool executing = false;
};

namespace ManualCaptureJournal {

bool begin(const String& generation, const String& commandId);
bool finish(const String& generation, const String& commandId,
            const ManualCaptureResult& result);
bool load(const String& generation, const String& commandId,
          ManualCaptureRecord& out);

}  // namespace ManualCaptureJournal
}  // namespace Camera
