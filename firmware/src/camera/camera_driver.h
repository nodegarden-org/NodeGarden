#pragma once
// ============================================================================
//  CameraDriver — the whole of the camera hardware surface, in one interface.
//
//  Everything below this line is ESP32-CAM-specific and untestable without a
//  board: esp_camera_init(), esp_camera_fb_get(), esp_camera_fb_return(),
//  sensor_t setters, PSRAM-dependent buffer choices. Everything ABOVE it —
//  states, ownership, scheduling, capture identity, cache lifetime, HTTP and
//  MQTT shapes — is ordinary logic that runs fine on a laptop.
//
//  So the hardware is injected rather than mocked wholesale. Host tests build
//  the real CameraService against a fake driver and exercise the real state
//  machine; the Arduino implementation is a thin translation layer with no
//  policy in it. Nothing here pretends to emulate an OV2640.
//
//  FRAME OWNERSHIP IS THE HARD INVARIANT
//  -------------------------------------
//  esp_camera hands out a pointer into a fixed pool of framebuffers. Fail to
//  return one and the next capture blocks forever; return one twice and the
//  pool corrupts. capture() therefore hands back a Frame that MUST be passed to
//  releaseFrame() exactly once, and FrameGuard below makes that automatic on
//  every path including early returns.
// ============================================================================
#include <stddef.h>
#include <stdint.h>

#include "camera/camera_types.h"
#include "core/camera_board_profile.h"

namespace Camera {

// One borrowed framebuffer. `handle` is the driver's own token (an esp_camera
// camera_fb_t* in the Arduino build); nothing above the driver interprets it.
struct Frame {
    const uint8_t* data   = nullptr;
    size_t         length = 0;
    void*          handle = nullptr;

    bool valid() const { return data != nullptr && length > 0; }
};

// What the driver was asked to bring up. The pin map comes from the generated
// board profile; the driver never contains pin numbers of its own.
struct DriverConfig {
    const CameraBoard::Profile* board      = nullptr;
    Resolution                  resolution = Resolution::Svga;
    int                         jpegQuality = 0;
};

class CameraDriver {
  public:
    virtual ~CameraDriver() = default;

    // Bring the sensor up. Returns Failure::None on success. Must not be
    // called for a board whose profile declares no camera — the service
    // enforces that, and a driver asked anyway answers UnsupportedProfile.
    virtual Failure init(const DriverConfig& config) = 0;

    // Runtime PSRAM in bytes. A runtime fact, deliberately not the board
    // profile's declaration: a module can be sold as PSRAM-fitted and arrive
    // without it, and the node has to be honest about the one it actually has.
    virtual size_t psramBytes() const = 0;

    // Acquire one frame. Returns an invalid Frame on failure. Every valid
    // Frame must reach releaseFrame() exactly once.
    virtual Frame capture() = 0;
    virtual void  releaseFrame(const Frame& frame) = 0;

    // Change frame size on the live sensor. Kept separate from init() because
    // a resolution change is a sensor register write, not a reason to tear the
    // camera down and risk not getting it back.
    //
    // Implementations must ensure the NEXT capture() is at the new size. The
    // register write alone does not guarantee that: a buffered frame captured
    // at the old size can still be handed out first, so a driver that buffers
    // has to flush before returning.
    virtual bool applyResolution(Resolution resolution) = 0;

    // The sensor this driver actually talks to, e.g. "OV2640", or nullptr
    // before a successful init.
    virtual const char* sensorName() const = 0;

    // Release hardware. Called when a camera-capable node's config removes the
    // camera; safe to call when never initialised.
    virtual void shutdown() {}
};

// RAII for the hard invariant. Constructed from a capture, releases on every
// exit path — early return, error branch, a client vanishing mid-response.
//
// Non-copyable, movable: exactly one guard owns a frame at a time, which is
// what makes "released exactly once" a property of the type rather than of
// whoever remembered to write the call.
class FrameGuard {
  public:
    FrameGuard() = default;
    FrameGuard(CameraDriver* driver, const Frame& frame)
        : driver_(driver), frame_(frame) {}

    FrameGuard(const FrameGuard&)            = delete;
    FrameGuard& operator=(const FrameGuard&) = delete;

    FrameGuard(FrameGuard&& other) noexcept
        : driver_(other.driver_), frame_(other.frame_) {
        other.driver_ = nullptr;
        other.frame_  = Frame{};
    }
    FrameGuard& operator=(FrameGuard&& other) noexcept {
        if (this != &other) {
            release();
            driver_       = other.driver_;
            frame_        = other.frame_;
            other.driver_ = nullptr;
            other.frame_  = Frame{};
        }
        return *this;
    }

    ~FrameGuard() { release(); }

    const Frame& frame() const { return frame_; }
    bool         valid() const { return driver_ != nullptr && frame_.valid(); }

    void release() {
        if (driver_ != nullptr && frame_.valid()) driver_->releaseFrame(frame_);
        driver_ = nullptr;
        frame_  = Frame{};
    }

  private:
    CameraDriver* driver_ = nullptr;
    Frame         frame_;
};

}  // namespace Camera
