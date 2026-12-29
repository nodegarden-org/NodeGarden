#pragma once
// ============================================================================
//  CameraService — camera runtime state, ownership and scheduling.
//
//  This is the whole camera brain, and it deliberately contains no Arduino,
//  no esp_camera, no WiFi and no clock. Hardware arrives through CameraDriver,
//  time arrives as a `nowMs` parameter, and publishing is the caller's job. So
//  every rule below is exercised on the host against a fake driver, running
//  the same code the node runs.
//
//  WHAT IT OWNS
//    - the public runtime state (not_supported / ready / failed) and its cause
//    - one camera owner at a time (none / capture / stream)
//    - the periodic snapshot schedule, which the firmware alone drives
//    - capture identity and the single-slot capture cache
//
//  WHAT IT DOES NOT OWN
//    - MQTT (it returns an event; the runtime publishes it)
//    - HTTP (camera_http maps its results onto status codes)
//    - the decision to have a camera at all (BoardProfile) or to use one
//      (applied config)
// ============================================================================
#include <stdint.h>

#include <Arduino.h>

#include "camera/camera_driver.h"
#include "camera/camera_types.h"
#include "camera/capture_cache.h"
#include "camera/capture_id.h"
#include "core/camera_board_profile.h"

namespace Camera {

// ONE conservative firmware default, on purpose. Exposing jpeg_quality as a
// setting would be asking users to tune a number whose effect nobody has
// measured on real hardware yet. esp_camera's scale is inverted — lower is
// better quality and a bigger file — and 12 is the middle of the usable band.
// Revisit it against measured file sizes and capture latency once a board
// exists; it is one constant in one place for exactly that reason.
constexpr int JPEG_QUALITY = 12;

// Consecutive failed captures before a camera that initialised is no longer
// called ready. One failure is a glitch; three in a row is a camera that has
// stopped answering, and continuing to advertise `ready` would make the hub
// retry a node that cannot produce a frame. Software policy — the real
// threshold is a HARDWARE-PENDING measurement.
constexpr uint8_t CAPTURE_FAILURE_LIMIT = 3;

// The applied camera configuration, as the runtime uses it.
struct Config {
    // Presence of the `camera` object IS the enable flag; the hub has no
    // separate toggle and inventing one here would create a second truth.
    bool       present            = false;
    uint32_t   snapshotIntervalMs = 0;
    Resolution snapshotResolution = Resolution::Svga;
    // Applied to the sensor for the duration of a live session, and put back
    // afterwards. A live view and a stored snapshot are different products
    // with different size trade-offs, so they get different frame sizes.
    Resolution streamResolution   = Resolution::Vga;
    // Historical configs carry hub | sd | both. Wired Alpha implements hub
    // storage only; the value is retained for compatibility and never routes
    // a capture anywhere else.
    String     storageMode;
    // No node_generation here: the registration identity belongs to the
    // applied configuration (config/config_identity.h), not to this optional
    // block. clearConfig() used to clear it with the camera (issue #48).

    // Operationally usable? A camera object with no usable interval is intent
    // without a schedule, and running it at a made-up cadence would be the
    // node inventing product behaviour.
    bool schedulable() const {
        return present && snapshotIntervalMs > 0;
    }
};

// What a due tick produced. `produced` false means nothing was captured —
// not due, coalesced, camera busy, or a capture failure.
struct CaptureEvent {
    bool       produced   = false;
    String     captureId;
    Resolution resolution = Resolution::Svga;
    bool       manual     = false;
};

enum class ManualCaptureStatus : uint8_t {
    Captured,
    CameraNotReady,
    CameraBusy,
    CaptureFailed,
    InvalidCommand,
};

struct ManualCaptureResult {
    ManualCaptureStatus status = ManualCaptureStatus::InvalidCommand;
    CaptureEvent        event;
    // False for a redelivery of the same command_id. The original result is
    // replayed, but no second physical capture or Camera event is produced.
    bool                newExecution = false;
};

class CameraService {
  public:
    // `driver` may be null, which is how a non-camera board is expressed in a
    // host test; a null driver is never called either way.
    void begin(const CameraBoard::Profile& board, CameraDriver* driver,
               uint32_t bootId, uint32_t nowMs);

    // ── Runtime truth ──────────────────────────────────────────
    State       state() const { return state_; }
    Failure     failure() const { return failure_; }
    // The sensor the driver reports once up, else the profile's expectation,
    // else nullptr. A `failed` camera still names the sensor it expected —
    // "no OV2640 found" is a more useful message than "no camera found".
    const char* sensor() const;

    // ── Applied config ─────────────────────────────────────────
    void applyConfig(const Config& config, uint32_t nowMs);
    void clearConfig();
    const Config& config() const { return config_; }
    bool schedulerActive() const;

    // ── Scheduling ─────────────────────────────────────────────
    // Drive from the main loop. Captures at most one frame per call.
    CaptureEvent tick(uint32_t nowMs);
    // Execute one logical manual capture. `commandId` is also the idempotency
    // key used by the normal command lifecycle; no second camera token exists.
    ManualCaptureResult requestManualCapture(const String& commandId,
                                             uint32_t nowMs);
    bool     duePending() const { return pendingDue_; }
    uint32_t nextDueMs() const { return nextDueMs_; }

    // ── Ownership ──────────────────────────────────────────────
    bool  acquire(Owner owner, uint32_t nowMs);
    void  release(Owner owner, uint32_t nowMs);
    Owner owner() const { return owner_; }

    // ── Live stream ────────────────────────────────────────────
    // The camera's ONE stream lease. Deliberately not `acquire(Owner::Stream)`:
    // acquire() is re-entrant for its own owner, which is right for a capture
    // re-entering its own critical section and exactly wrong for a second
    // viewer — that must be refused, not silently joined. This is strict, and
    // it is the only door to a live session, so the HTTP layer never grows a
    // camera lock of its own.
    //
    // Granting also applies the configured `stream_resolution` to the sensor.
    StreamAdmission requestStream(uint32_t nowMs);

    // Release the lease and put the sensor back on the snapshot resolution.
    // Idempotent, and safe when the lease was never granted.
    void releaseStream(uint32_t nowMs);

    // Borrow one frame for the active live session.
    //
    // The returned guard releases the framebuffer exactly once on every exit
    // path, which is what makes a viewer vanishing mid-frame a non-event. An
    // invalid guard means no frame was produced; the same repeated-failure
    // policy a scheduled capture uses applies, so a camera that has stopped
    // answering ends up `failed` whether it stopped during snapshots or during
    // a live view.
    FrameGuard borrowStreamFrame();

    // ── Cached captures ────────────────────────────────────────
    CaptureLookup lookup(const String& captureId, uint32_t nowMs) const;
    // The current cached frame, for the plain diagnostic endpoint. Never
    // triggers a capture.
    CaptureLookup current(uint32_t nowMs) const;
    const CaptureCache& cache() const { return cache_; }

    // The hub collected the announced capture. Frees the slot, and — exactly
    // as releasing a stream lease does — makes a coalesced overdue capture due
    // immediately rather than waiting out another whole interval.
    void markServed(uint32_t nowMs);

    const String& bootScope() const { return bootScope_; }
    uint8_t consecutiveFailures() const { return consecutiveFailures_; }

  private:
    CaptureEvent capture(uint32_t nowMs);
    void         noteCaptureFailure();

    const CameraBoard::Profile* board_  = nullptr;
    CameraDriver*               driver_ = nullptr;

    State   state_   = State::NotSupported;
    Failure failure_ = Failure::None;
    Phase   phase_   = Phase::Uninitialized;
    Owner   owner_   = Owner::None;

    Config             config_;
    CaptureCache       cache_;
    CaptureIdGenerator ids_;
    String             bootScope_;

    // Which resolution the sensor is currently set to, so a live session can
    // put back what it changed without assuming the snapshot value was ever
    // applied in the first place.
    Resolution appliedResolution_ = Resolution::Svga;

    uint32_t nextDueMs_          = 0;
    bool     pendingDue_         = false;
    uint8_t  consecutiveFailures_ = 0;

    String              lastManualCommandId_;
    ManualCaptureResult lastManualResult_;
};

}  // namespace Camera
