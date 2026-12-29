#pragma once
// ============================================================================
//  The ONE translation unit that talks to camera hardware.
//
//  Everything esp_camera-shaped lives here: esp_camera_init(),
//  esp_camera_fb_get(), esp_camera_fb_return(), the sensor_t setters, and the
//  PSRAM-dependent buffer choices. It contains no policy — no state machine,
//  no schedule, no retry rule, no HTTP status — because policy that lives
//  behind a hardware boundary cannot be tested until the hardware exists.
//
//  It also contains no pin numbers. The mapping arrives in DriverConfig from
//  the GENERATED board profile, which comes from the hub's canonical catalog.
//
//  The esp32-camera library is not a new dependency: the pinned Arduino core
//  (framework-arduinoespressif32 3.20017) already ships libesp32-camera.a and
//  links it by default, so nothing floating is introduced and an offline build
//  keeps working.
// ============================================================================
#include "camera/camera_driver.h"

namespace Camera {

class EspCameraDriver : public CameraDriver {
  public:
    Failure init(const DriverConfig& config) override;
    size_t  psramBytes() const override;
    Frame   capture() override;
    void    releaseFrame(const Frame& frame) override;
    bool    applyResolution(Resolution resolution) override;
    const char* sensorName() const override;
    void    shutdown() override;

  private:
    // Frames discarded after a frame-size change, to flush the buffer of
    // images captured at the previous size. See applyResolution().
    static constexpr int STALE_FRAMES_AFTER_RESIZE = 2;

    bool        initialised_ = false;
    const char* sensorName_  = nullptr;
};

}  // namespace Camera
