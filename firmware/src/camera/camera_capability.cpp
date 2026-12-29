#include "camera/camera_capability.h"

void Camera::fillCapability(JsonObject target, const CameraService& service) {
    target["state"] = stateName(service.state());

    // A failed camera still names the sensor it expected to find: "no OV2640
    // detected" tells a user which cable to reseat, "no camera" does not.
    const char* sensor = service.sensor();
    if (sensor != nullptr) target["sensor"] = sensor;
    else                   target["sensor"] = nullptr;

    // Explicit null rather than an absent key: the hub reads three fields and
    // a missing one would be indistinguishable from an older firmware.
    const char* failure = failureName(service.failure());
    if (failure != nullptr) target["failure_code"] = failure;
    else                    target["failure_code"] = nullptr;
}
