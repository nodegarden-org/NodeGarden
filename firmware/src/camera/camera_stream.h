#pragma once
// ============================================================================
//  The /stream wire contract and the live session that drives it.
//
//  Same split as /capture: the protocol and the loop live here, as ordinary
//  logic over an injected sink, and camera_http.cpp does nothing but hand it a
//  socket. So the framing bytes, the lease, the framebuffer accounting and the
//  disconnect path are all executed on the host against the real CameraService.
//
//  ONE FRAME PER PUMP
//  ------------------
//  pump() sends at most one frame and returns. That is not an optimisation —
//  it is what keeps the node alive during a live view. A loop that streamed
//  until the client left would sit inside the HTTP handler for minutes, and
//  NgMqtt::loop(), the config handler and the measurement scheduler are all
//  driven from the same main loop. A node that stops answering its broker
//  because someone is watching it is not a live view, it is an outage.
//
//  NOT A SECURITY CAMERA
//  ---------------------
//  Best-effort, one viewer, low frame rate, on demand. No frame rate is
//  promised anywhere in this file, because no frame rate has been measured on
//  hardware that does not yet exist.
// ============================================================================
#include <stddef.h>
#include <stdint.h>

#include <Arduino.h>

#include "camera/camera_service.h"

namespace Camera {

// The frozen boundary. One word, no quoting question, and the hub validates
// the upstream carries exactly this before it forwards a byte to a browser.
constexpr const char* STREAM_BOUNDARY = "frame";
constexpr const char* STREAM_CONTENT_TYPE =
    "multipart/x-mixed-replace; boundary=frame";

// The 200 response head, terminated by its own blank line.
String streamResponseHead();

// The part header that precedes each JPEG: boundary, type, exact length, blank
// line. Exact CRLF throughout — a stray bare LF is a stream some decoders
// accept and others silently drop frames from.
String streamPartHeader(size_t jpegLength);

// The CRLF that terminates a part's body, before the next boundary.
constexpr const char* STREAM_PART_TERMINATOR = "\r\n";

// Where a live session writes. A WiFiClient on the node, a recording buffer in
// a host test. Nothing above this interface knows which.
class StreamSink {
  public:
    virtual ~StreamSink() = default;

    // Is the viewer still there? Checked before each frame so a client that
    // left during the gap costs one check rather than one wasted capture.
    virtual bool connected() const = 0;

    // ALL of `length`, or false. A partial write is a failure, not a retry:
    // half a multipart part desynchronises the boundary for everything after
    // it, and a closed stream is easier to recover from than a corrupt one.
    virtual bool write(const uint8_t* data, size_t length) = 0;

    // Drop the connection. Called exactly once, when the session ends.
    virtual void close() = 0;
};

// One live view, from admission to cleanup.
//
// The destructor closes. That is the whole leak story: however the session
// ends — a return, an early exit, the port being taken away — the lease is
// released and the sink is closed, and the framebuffer was already returned by
// the guard inside pump().
class StreamSession {
  public:
    StreamSession(CameraService& service, StreamSink& sink)
        : service_(service), sink_(sink) {}
    ~StreamSession() { close(lastMs_); }

    StreamSession(const StreamSession&)            = delete;
    StreamSession& operator=(const StreamSession&) = delete;

    // Take the camera and write the response head. Anything but Granted leaves
    // the session inactive and takes nothing.
    StreamAdmission open(uint32_t nowMs);

    // Send at most one frame. False means the session has ended and reason()
    // says why; the caller then destroys or closes it.
    bool pump(uint32_t nowMs);

    // Release the lease and the socket. Idempotent.
    void close(uint32_t nowMs);

    bool      active() const { return active_; }
    StreamEnd reason() const { return reason_; }
    uint32_t  framesSent() const { return framesSent_; }

  private:
    bool end(StreamEnd reason, uint32_t nowMs);

    CameraService& service_;
    StreamSink&    sink_;
    bool           active_     = false;
    StreamEnd      reason_     = StreamEnd::Active;
    uint32_t       framesSent_ = 0;
    uint32_t       lastMs_     = 0;
};

}  // namespace Camera
