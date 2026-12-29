#include "camera/camera_types.h"

#include <string.h>

namespace {
struct ResolutionName {
    Camera::Resolution value;
    const char*        name;
};

// The wire vocabulary, shared with the hub's camera config. Lower-case because
// that is what onboarding stores.
const ResolutionName RESOLUTIONS[] = {
    {Camera::Resolution::Qvga, "qvga"},
    {Camera::Resolution::Vga,  "vga"},
    {Camera::Resolution::Svga, "svga"},
    {Camera::Resolution::Uxga, "uxga"},
};
}  // namespace

const char* Camera::stateName(State state) {
    switch (state) {
        case State::NotSupported: return "not_supported";
        case State::Ready:        return "ready";
        case State::Failed:       return "failed";
    }
    return "not_supported";
}

const char* Camera::failureName(Failure failure) {
    switch (failure) {
        case Failure::None:               return nullptr;
        case Failure::PsramRequired:      return "psram_required";
        case Failure::SensorNotDetected:  return "sensor_not_detected";
        case Failure::DriverInitFailed:   return "driver_init_failed";
        case Failure::UnsupportedProfile: return "unsupported_profile";
    }
    return nullptr;
}

const char* Camera::resolutionName(Resolution value) {
    for (const auto& entry : RESOLUTIONS)
        if (entry.value == value) return entry.name;
    return "svga";
}

Camera::Resolution Camera::parseResolution(const char* value,
                                           Resolution fallback) {
    if (value == nullptr || value[0] == '\0') return fallback;
    for (const auto& entry : RESOLUTIONS)
        if (strcmp(value, entry.name) == 0) return entry.value;
    return fallback;
}

const char* Camera::streamEndName(StreamEnd reason) {
    switch (reason) {
        case StreamEnd::Active:        return "active";
        case StreamEnd::ClientClosed:  return "client_closed";
        case StreamEnd::WriteFailed:   return "write_failed";
        case StreamEnd::CaptureFailed: return "capture_failed";
        case StreamEnd::CameraLost:    return "camera_lost";
        case StreamEnd::ServerClosed:  return "server_closed";
    }
    return "active";
}
