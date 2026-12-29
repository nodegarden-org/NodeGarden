#include "camera/camera_service.h"

#include "core/logging.h"

namespace {
// Wrap-safe "has this moment passed", the same idiom the measurement scheduler
// uses. millis() rolls over every ~49 days; a node is expected to outlive that.
inline bool reached(uint32_t nowMs, uint32_t deadlineMs) {
    return (int32_t)(nowMs - deadlineMs) >= 0;
}
}  // namespace

void Camera::CameraService::begin(const CameraBoard::Profile& board,
                                  CameraDriver* driver, uint32_t bootId,
                                  uint32_t nowMs) {
    board_  = &board;
    driver_ = driver;
    ids_.begin(bootId);
    bootScope_          = ids_.bootScope();
    cache_.clear();
    owner_              = Owner::None;
    pendingDue_         = false;
    consecutiveFailures_ = 0;
    lastManualCommandId_  = "";
    lastManualResult_     = ManualCaptureResult{};
    nextDueMs_          = nowMs;

    // A board that hosts no camera stops here. No driver call, no allocation,
    // no PSRAM expectation — a DevKit must not pay for a camera it does not
    // have, and must not report a failure for one it was never asked to find.
    if (!board.supported) {
        state_   = State::NotSupported;
        failure_ = Failure::None;
        phase_   = Phase::Uninitialized;
        LOG_I("cam: board %s hosts no camera -> not_supported",
              board.boardProfileId);
        return;
    }

    if (driver_ == nullptr) {
        state_   = State::Failed;
        failure_ = Failure::UnsupportedProfile;
        phase_   = Phase::Uninitialized;
        LOG_E("cam: board %s expects a camera but no driver is present",
              board.boardProfileId);
        return;
    }

    phase_ = Phase::Initializing;

    // PSRAM is checked BEFORE init, against the runtime fact rather than the
    // board profile's declaration. A module sold as PSRAM-fitted can arrive
    // without it, and esp_camera would then either fail obscurely or come up
    // in a low-memory mode nobody qualified. Alpha refuses that trade.
    if (board.requiresPsram && driver_->psramBytes() == 0) {
        state_   = State::Failed;
        failure_ = Failure::PsramRequired;
        phase_   = Phase::Uninitialized;
        LOG_E("cam: %s requires PSRAM and none was detected -> failed "
              "(psram_required)", board.boardProfileId);
        return;
    }

    DriverConfig driverConfig;
    driverConfig.board       = board_;
    driverConfig.resolution  = config_.snapshotResolution;
    driverConfig.jpegQuality = JPEG_QUALITY;

    const Failure result = driver_->init(driverConfig);
    if (result != Failure::None) {
        state_   = State::Failed;
        failure_ = result;
        phase_   = Phase::Uninitialized;
        LOG_E("cam: initialisation failed -> %s", failureName(result));
        return;
    }

    state_             = State::Ready;
    failure_           = Failure::None;
    phase_             = Phase::Idle;
    appliedResolution_ = driverConfig.resolution;
    LOG_I("cam: ready (sensor=%s, psram=%u bytes)",
          sensor() ? sensor() : "unknown", (unsigned)driver_->psramBytes());
}

const char* Camera::CameraService::sensor() const {
    if (driver_ != nullptr && state_ == State::Ready) {
        const char* name = driver_->sensorName();
        if (name != nullptr) return name;
    }
    if (board_ != nullptr && board_->supported) return board_->sensor;
    return nullptr;
}

void Camera::CameraService::applyConfig(const Config& config, uint32_t nowMs) {
    const bool wasSchedulable = config_.schedulable();
    const Resolution previousResolution = config_.snapshotResolution;
    const uint32_t previousInterval = config_.snapshotIntervalMs;

    config_ = config;

    if (!config_.present) {
        clearConfig();
        return;
    }

    // A resolution change is a sensor register write, not a reason to tear the
    // camera down: re-running esp_camera_init() risks not getting the camera
    // back, and a snapshot size is not a hardware fact.
    if (state_ == State::Ready && driver_ != nullptr &&
        config_.snapshotResolution != previousResolution) {
        if (driver_->applyResolution(config_.snapshotResolution)) {
            appliedResolution_ = config_.snapshotResolution;
            LOG_I("cam: snapshot resolution -> %s",
                  resolutionName(config_.snapshotResolution));
        } else {
            LOG_W("cam: sensor refused resolution %s; keeping the previous one",
                  resolutionName(config_.snapshotResolution));
        }
    }

    if (!config_.schedulable()) {
        pendingDue_ = false;
        LOG_I("cam: camera configured without a usable snapshot interval -> "
              "scheduler idle");
        return;
    }

    // A new interval takes effect from now, and an in-flight capture is never
    // interrupted — tick() runs a capture to completion before returning, so
    // the new value simply applies to the next one.
    if (!wasSchedulable || config_.snapshotIntervalMs != previousInterval) {
        nextDueMs_ = nowMs + config_.snapshotIntervalMs;
        LOG_I("cam: snapshot every %us", (unsigned)(config_.snapshotIntervalMs / 1000));
    }
}

void Camera::CameraService::clearConfig() {
    // The camera stays initialised: removing the config removes the schedule,
    // not the hardware fact the node reports in hardware_info.
    config_     = Config{};
    pendingDue_ = false;
    LOG_I("cam: camera config removed -> scheduler stopped");
}

bool Camera::CameraService::schedulerActive() const {
    return state_ == State::Ready && config_.schedulable();
}

bool Camera::CameraService::acquire(Owner owner, uint32_t nowMs) {
    (void)nowMs;
    if (owner == Owner::None) return false;
    if (state_ != State::Ready) return false;
    if (owner_ != Owner::None) return owner_ == owner;
    owner_ = owner;
    return true;
}

void Camera::CameraService::release(Owner owner, uint32_t nowMs) {
    if (owner_ != owner) return;
    owner_ = Owner::None;

    // The frozen concurrency rule: while another owner held the camera, at
    // most ONE due snapshot accumulated. Releasing makes that single overdue
    // capture due immediately — not a burst of everything that was missed.
    if (pendingDue_ && schedulerActive()) {
        nextDueMs_ = nowMs;
        LOG_I("cam: camera released -> one overdue snapshot is due");
    }
}

Camera::StreamAdmission Camera::CameraService::requestStream(uint32_t nowMs) {
    // A camera that never came up, or that has since failed, has nothing to
    // stream. This is checked first so a broken camera reads as broken rather
    // than as busy.
    if (state_ != State::Ready || driver_ == nullptr)
        return StreamAdmission::NotReady;

    // Strictly exclusive. A second viewer is refused rather than joined: one
    // Camera, one framebuffer pipeline, one client. Fanout is post-Alpha and
    // pretending otherwise here would put two writers on one socket.
    if (owner_ == Owner::Stream) return StreamAdmission::InUse;
    if (owner_ != Owner::None)   return StreamAdmission::Busy;

    owner_ = Owner::Stream;
    phase_ = Phase::Streaming;

    // Live runs at its own configured size. A refusal is not fatal — the
    // session simply streams at whatever the sensor is already set to, which
    // is honest and still a picture.
    if (config_.streamResolution != appliedResolution_) {
        if (driver_->applyResolution(config_.streamResolution)) {
            appliedResolution_ = config_.streamResolution;
            LOG_I("cam: live resolution -> %s",
                  resolutionName(config_.streamResolution));
        } else {
            LOG_W("cam: sensor refused live resolution %s; streaming at %s",
                  resolutionName(config_.streamResolution),
                  resolutionName(appliedResolution_));
        }
    }
    (void)nowMs;
    return StreamAdmission::Granted;
}

void Camera::CameraService::releaseStream(uint32_t nowMs) {
    if (owner_ != Owner::Stream) return;

    // Put the sensor back before the lease goes, so the next scheduled capture
    // cannot start at the live frame size. Attempted even when the camera has
    // since failed — the driver refusing is fine, a wrong stored resolution is
    // not.
    if (driver_ != nullptr && appliedResolution_ != config_.snapshotResolution) {
        if (driver_->applyResolution(config_.snapshotResolution)) {
            appliedResolution_ = config_.snapshotResolution;
        }
    }

    phase_ = state_ == State::Ready ? Phase::Idle : Phase::Uninitialized;
    // release() is what re-arms the single coalesced overdue snapshot.
    release(Owner::Stream, nowMs);
}

Camera::FrameGuard Camera::CameraService::borrowStreamFrame() {
    if (owner_ != Owner::Stream || driver_ == nullptr ||
        state_ != State::Ready) {
        return FrameGuard{};
    }

    FrameGuard guard(driver_, driver_->capture());
    if (!guard.valid()) {
        // An invalid guard owns nothing, so returning it releases nothing —
        // and a camera that has stopped answering during a live view reaches
        // `failed` on exactly the same three-strike rule as one that stopped
        // between snapshots.
        LOG_W("cam: live frame produced no image");
        noteCaptureFailure();
        return FrameGuard{};
    }
    consecutiveFailures_ = 0;
    return guard;
}

Camera::CaptureEvent Camera::CameraService::tick(uint32_t nowMs) {
    if (!schedulerActive()) return CaptureEvent{};
    if (!reached(nowMs, nextDueMs_)) return CaptureEvent{};

    // Another owner (a live stream) holds the camera. Remember that a capture
    // came due — once — and do not build a queue behind it.
    if (owner_ != Owner::None) {
        if (!pendingDue_) {
            pendingDue_ = true;
            LOG_I("cam: snapshot due while the camera is busy -> coalesced");
        }
        return CaptureEvent{};
    }

    // The previous capture is still cached and unfetched. Overwriting it would
    // strand a hub that is mid-retry, and keeping both would start the
    // unbounded queue this design exists to avoid. Coalesce instead.
    if (cache_.occupied(nowMs)) {
        if (!pendingDue_) {
            pendingDue_ = true;
            LOG_I("cam: previous capture not yet collected -> coalesced");
        }
        // Re-arm so the due check does not spin every loop iteration.
        nextDueMs_ = nowMs + config_.snapshotIntervalMs;
        return CaptureEvent{};
    }

    // Advance from the previous due point so the cadence does not drift, but
    // never leave the next deadline in the past: a capture that overran its
    // interval must not produce a catch-up burst.
    nextDueMs_ += config_.snapshotIntervalMs;
    if (reached(nowMs, nextDueMs_)) nextDueMs_ = nowMs + config_.snapshotIntervalMs;
    pendingDue_ = false;

    return capture(nowMs);
}

Camera::ManualCaptureResult Camera::CameraService::requestManualCapture(
    const String& commandId, uint32_t nowMs) {
    if (commandId.length() == 0) {
        // Field assignment, not aggregate init: the struct carries default
        // member initialisers, so it is not an aggregate under the gnu++11
        // the Arduino core builds with.
        ManualCaptureResult invalid;
        invalid.status       = ManualCaptureStatus::InvalidCommand;
        invalid.newExecution = false;
        return invalid;
    }
    if (commandId == lastManualCommandId_) {
        ManualCaptureResult replay = lastManualResult_;
        replay.newExecution = false;
        return replay;
    }

    ManualCaptureResult result;
    result.newExecution = true;
    if (state_ != State::Ready || !config_.present || driver_ == nullptr) {
        result.status = ManualCaptureStatus::CameraNotReady;
    } else if (owner_ != Owner::None || cache_.occupied(nowMs)) {
        // Live, a periodic capture, or a frame waiting for Hub collection owns
        // the one Camera/cache. Manual work never queues behind a long stream.
        result.status = ManualCaptureStatus::CameraBusy;
    } else {
        result.event = capture(nowMs);
        if (result.event.produced) {
            result.event.manual = true;
            result.status = ManualCaptureStatus::Captured;
        } else {
            result.status = ManualCaptureStatus::CaptureFailed;
        }
    }

    lastManualCommandId_ = commandId;
    lastManualResult_ = result;
    return result;
}

Camera::CaptureEvent Camera::CameraService::capture(uint32_t nowMs) {
    if (!acquire(Owner::Capture, nowMs)) return CaptureEvent{};
    phase_ = Phase::Capturing;

    CaptureEvent event;
    {
        // FrameGuard returns the framebuffer on EVERY path out of this scope —
        // the empty-frame branch, the cache-store failure, and the success
        // path alike. That is the hard invariant made structural.
        FrameGuard guard(driver_, driver_->capture());

        if (!guard.valid()) {
            LOG_W("cam: capture produced no frame");
            phase_ = Phase::Idle;
            release(Owner::Capture, nowMs);
            noteCaptureFailure();
            return event;
        }

        const String id = ids_.next();
        if (!cache_.store(id, guard.frame().data, guard.frame().length,
                          config_.snapshotResolution, nowMs)) {
            phase_ = Phase::Idle;
            release(Owner::Capture, nowMs);
            noteCaptureFailure();
            return event;
        }

        event.produced   = true;
        event.captureId  = id;
        event.resolution = config_.snapshotResolution;
    }

    phase_ = Phase::Idle;
    release(Owner::Capture, nowMs);
    consecutiveFailures_ = 0;
    LOG_D("cam: captured %s (%u bytes, %s)", event.captureId.c_str(),
          (unsigned)cache_.length(), resolutionName(event.resolution));
    return event;
}

void Camera::CameraService::noteCaptureFailure() {
    if (consecutiveFailures_ < 0xff) consecutiveFailures_++;
    if (consecutiveFailures_ < CAPTURE_FAILURE_LIMIT) return;

    // A camera that has stopped answering is no longer ready, and saying so is
    // the only way the hub stops treating the node as a working camera. The
    // node itself keeps running: no reboot, no offline mark, MQTT and config
    // untouched.
    state_      = State::Failed;
    failure_    = Failure::SensorNotDetected;
    phase_      = Phase::Uninitialized;
    pendingDue_ = false;
    LOG_E("cam: %u consecutive capture failures -> failed (sensor_not_detected)",
          (unsigned)consecutiveFailures_);
}

void Camera::CameraService::markServed(uint32_t nowMs) {
    cache_.markServed();
    if (pendingDue_ && schedulerActive()) {
        nextDueMs_ = nowMs;
        LOG_I("cam: capture collected -> one overdue snapshot is due");
    }
}

Camera::CaptureLookup Camera::CameraService::lookup(const String& captureId,
                                                    uint32_t nowMs) const {
    if (state_ == State::NotSupported || state_ == State::Failed)
        return CaptureLookup::NotReady;
    if (!ids_.wellFormed(captureId)) return CaptureLookup::MalformedId;
    return cache_.lookup(captureId, nowMs);
}

Camera::CaptureLookup Camera::CameraService::current(uint32_t nowMs) const {
    if (state_ == State::NotSupported || state_ == State::Failed)
        return CaptureLookup::NotReady;
    if (!cache_.everStored()) return CaptureLookup::Empty;
    if (cache_.data() == nullptr) return CaptureLookup::Expired;
    return cache_.lookup(cache_.captureId(), nowMs);
}
