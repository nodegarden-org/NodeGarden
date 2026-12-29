#pragma once
// ============================================================================
//  Camera vocabulary — the words the rest of the firmware, MQTT and the hub
//  all use for the same facts.
//
//  Three DIFFERENT truths exist about a camera and this file keeps them apart,
//  because collapsing them into one `has_camera` boolean is what made the hub
//  record "camera: false" for an actual ESP32-CAM:
//
//    1. BoardProfile::camera().supported  — this board design CAN host one.
//    2. an applied camera config           — one is INTENDED for this node.
//    3. CameraState                        — one actually initialised, or did
//                                            not, and why.
//
//  Only the third is runtime truth, and it is the only one that may enable a
//  capture.
// ============================================================================
#include <stdint.h>

namespace Camera {

// The public runtime state, published in hardware_info and consumed by the
// hub. Deliberately three values: a user needs to know whether the camera is
// usable, unusable, or not part of this node at all, and everything finer is
// a `failure_code`, not a state.
enum class State : uint8_t {
    NotSupported,  // this board hosts no camera; nothing was attempted
    Ready,         // initialised; captures may be scheduled and served
    Failed,        // a camera was expected here and could not be brought up
};

// Internal-only phases. They exist so the service can refuse re-entrant work,
// and they are NEVER published — a hub that saw "initializing" would have to
// invent a policy for it, and the bounded init attempt finishes before the
// first hardware_info goes out anyway.
enum class Phase : uint8_t {
    Uninitialized,
    Initializing,
    Idle,        // initialised, camera free
    Capturing,   // a frame is being acquired right now
    Streaming,   // a live view holds the camera
};

// Why a camera that was expected did not come up. Bounded on purpose: these
// strings reach a person, and `ESP_ERR_NOT_FOUND (0x105)` is not an answer to
// "what do I do now". Raw esp_err_t stays in the technical log.
enum class Failure : uint8_t {
    None,
    PsramRequired,     // board declares a camera; runtime PSRAM is absent
    SensorNotDetected, // bus works, no sensor answered — cable or module
    DriverInitFailed,  // the driver refused for some other reason
    UnsupportedProfile,// asked to initialise a board with no camera mapping
};

// Snapshot/stream frame sizes NodeGarden actually configures. Deliberately not
// the full OV2640 ladder: every value here is a product promise someone has to
// stand behind, and the ones below are the ones the onboarding UI offers.
//
// Alpha direction: SVGA is the snapshot default and VGA the live default. UXGA
// is parsed because existing configs carry it, and remains ADVANCED /
// HARDWARE-PENDING — no frame-rate or file-size claim is made for it.
enum class Resolution : uint8_t {
    Qvga,  // 320x240  — live only
    Vga,   // 640x480
    Svga,  // 800x600
    Uxga,  // 1600x1200 — advanced, hardware-pending
};

// Which owner currently holds the camera. One owner at a time, always: two
// users of one framebuffer is the bug this type exists to make impossible.
//
// Pass 1 only ever takes Capture. Stream is declared now — and host-tested
// through a simulated lease — so that adding MJPEG in a later pass does not
// mean rewriting capture ownership underneath it.
enum class Owner : uint8_t {
    None,
    Capture,
    Stream,
};

// Result of asking the service for a cached frame.
enum class CaptureLookup : uint8_t {
    Found,
    MalformedId,   // -> HTTP 400
    UnknownId,     // -> HTTP 404 (never served, or expired and replaced)
    Expired,       // -> HTTP 404
    NotReady,      // -> HTTP 503 (camera runtime is not ready)
    Busy,          // -> HTTP 409 (another owner holds the camera)
    Empty,         // -> HTTP 404 (ready, but nothing has been captured yet)
};

// Result of asking the service to open a live stream. Kept apart from
// CaptureLookup because the questions differ: a capture asks "do you still
// have that frame", a stream asks "may I have the camera for a while".
enum class StreamAdmission : uint8_t {
    Granted,
    NotReady,  // -> HTTP 503 (camera runtime is not ready)
    InUse,     // -> HTTP 409 (another live viewer already holds the camera)
    Busy,      // -> HTTP 409 (a scheduled capture holds the camera)
};

// Why a live session stopped. The node reports this to nobody — the socket is
// already gone in most cases — but it is what host tests assert against, and
// what the log line says.
enum class StreamEnd : uint8_t {
    Active,         // still running
    ClientClosed,   // the viewer went away
    WriteFailed,    // a socket write did not complete
    CaptureFailed,  // the camera stopped producing frames
    CameraLost,     // the camera runtime left `ready` underneath the session
    ServerClosed,   // the node ended it (port ownership changed, shutdown)
};

const char* stateName(State state);
const char* failureName(Failure failure);     // nullptr for Failure::None
const char* resolutionName(Resolution value);
const char* streamEndName(StreamEnd reason);

// Parse a config resolution string. Unknown values do NOT fail the node: they
// fall back to `fallback` and are logged, because a camera that stops working
// when the hub adds a frame size is worse than one running at 800x600.
Resolution parseResolution(const char* value, Resolution fallback);

}  // namespace Camera
