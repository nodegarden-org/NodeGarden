#include "camera/esp_camera_driver.h"

#include <Arduino.h>
#include <esp_camera.h>

#include "core/logging.h"

namespace {
framesize_t frameSizeFor(Camera::Resolution resolution) {
    switch (resolution) {
        case Camera::Resolution::Qvga: return FRAMESIZE_QVGA;
        case Camera::Resolution::Vga:  return FRAMESIZE_VGA;
        case Camera::Resolution::Svga: return FRAMESIZE_SVGA;
        case Camera::Resolution::Uxga: return FRAMESIZE_UXGA;
    }
    return FRAMESIZE_SVGA;
}

// esp_camera's errors, translated into the bounded product vocabulary once,
// here. A raw esp_err_t must never reach a user-facing string.
Camera::Failure failureFor(esp_err_t err) {
    switch (err) {
        case ESP_ERR_CAMERA_NOT_DETECTED:  return Camera::Failure::SensorNotDetected;
        case ESP_ERR_CAMERA_NOT_SUPPORTED: return Camera::Failure::UnsupportedProfile;
        default:                           return Camera::Failure::DriverInitFailed;
    }
}

const char* sensorModel(int pid) {
    switch (pid) {
        case OV2640_PID: return "OV2640";
        case OV3660_PID: return "OV3660";
        case OV5640_PID: return "OV5640";
        case OV7725_PID: return "OV7725";
        case OV7670_PID: return "OV7670";
        default:         return nullptr;
    }
}
}  // namespace

Camera::Failure Camera::EspCameraDriver::init(const DriverConfig& config) {
    if (config.board == nullptr || !config.board->supported)
        return Failure::UnsupportedProfile;

    const CameraBoard::Pins& pins = config.board->pins;

    camera_config_t cfg = {};
    cfg.pin_pwdn      = pins.pwdn;
    cfg.pin_reset     = pins.reset;
    cfg.pin_xclk      = pins.xclk;
    cfg.pin_sccb_sda  = pins.siod;
    cfg.pin_sccb_scl  = pins.sioc;
    cfg.pin_d7        = pins.d7;
    cfg.pin_d6        = pins.d6;
    cfg.pin_d5        = pins.d5;
    cfg.pin_d4        = pins.d4;
    cfg.pin_d3        = pins.d3;
    cfg.pin_d2        = pins.d2;
    cfg.pin_d1        = pins.d1;
    cfg.pin_d0        = pins.d0;
    cfg.pin_vsync     = pins.vsync;
    cfg.pin_href      = pins.href;
    cfg.pin_pclk      = pins.pclk;

    cfg.xclk_freq_hz  = 20000000;
    cfg.ledc_timer    = LEDC_TIMER_0;
    cfg.ledc_channel  = LEDC_CHANNEL_0;
    cfg.pixel_format  = PIXFORMAT_JPEG;
    cfg.frame_size    = frameSizeFor(config.resolution);
    cfg.jpeg_quality  = config.jpegQuality;

    // ONE framebuffer, in PSRAM, latest-frame grab. Single-buffer keeps the
    // memory bill flat and the ownership rule simple: exactly one frame is
    // ever borrowed. Double buffering is a throughput optimisation and there
    // is no measured throughput to optimise against yet.
    cfg.fb_count      = 1;
    cfg.fb_location   = CAMERA_FB_IN_PSRAM;
    cfg.grab_mode     = CAMERA_GRAB_LATEST;

    const esp_err_t err = esp_camera_init(&cfg);
    if (err != ESP_OK) {
        // The numeric code stays in the technical log where it is useful, and
        // goes no further.
        LOG_E("cam: esp_camera_init failed (esp_err 0x%x)", (unsigned)err);
        return failureFor(err);
    }

    sensor_t* sensor = esp_camera_sensor_get();
    sensorName_ = (sensor != nullptr) ? sensorModel(sensor->id.PID) : nullptr;
    initialised_ = true;
    LOG_I("cam: esp_camera up (sensor pid=0x%02x)",
          sensor ? (unsigned)sensor->id.PID : 0u);
    return Failure::None;
}

size_t Camera::EspCameraDriver::psramBytes() const {
    return ESP.getPsramSize();
}

Camera::Frame Camera::EspCameraDriver::capture() {
    if (!initialised_) return Frame{};

    camera_fb_t* fb = esp_camera_fb_get();
    if (fb == nullptr) return Frame{};

    Frame frame;
    frame.data   = fb->buf;
    frame.length = fb->len;
    frame.handle = fb;
    return frame;
}

void Camera::EspCameraDriver::releaseFrame(const Frame& frame) {
    if (frame.handle == nullptr) return;
    esp_camera_fb_return(static_cast<camera_fb_t*>(frame.handle));
}

bool Camera::EspCameraDriver::applyResolution(Resolution resolution) {
    if (!initialised_) return false;
    sensor_t* sensor = esp_camera_sensor_get();
    if (sensor == nullptr || sensor->set_framesize == nullptr) return false;
    if (sensor->set_framesize(sensor, frameSizeFor(resolution)) != 0) return false;

    // The register write lands immediately, but the framebuffer still holds
    // the frame captured at the PREVIOUS size, and esp_camera hands that one
    // out first. Measured on an AI-Thinker ESP32-CAM: after switching SVGA to
    // VGA the next capture was still 800x600 and only the one after it was
    // 640x480. A caller asking for VGA and storing an 800x600 JPEG is exactly
    // the kind of quiet lie this codebase refuses elsewhere, so the stale
    // frame is dropped here rather than left for every call site to remember.
    //
    // One frame is what the single buffer can hold, so one is what has to go;
    // the second discard covers a capture already in flight when the register
    // write landed. Bounded and unconditional: a sensor that returns nothing
    // must not turn a resolution change into a loop.
    for (int i = 0; i < STALE_FRAMES_AFTER_RESIZE; ++i) {
        const Frame stale = capture();
        if (!stale.valid()) break;
        releaseFrame(stale);
    }
    return true;
}

const char* Camera::EspCameraDriver::sensorName() const { return sensorName_; }

void Camera::EspCameraDriver::shutdown() {
    if (!initialised_) return;
    esp_camera_deinit();
    initialised_ = false;
    sensorName_  = nullptr;
}
