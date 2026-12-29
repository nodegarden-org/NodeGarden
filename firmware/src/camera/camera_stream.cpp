#include "camera/camera_stream.h"

#include <stdio.h>

#include "camera/camera_http_contract.h"
#include "core/logging.h"

String Camera::streamResponseHead() {
    String head;
    head.reserve(160);
    head += "HTTP/1.1 200 OK\r\n";
    head += "Content-Type: ";
    head += STREAM_CONTENT_TYPE;
    head += "\r\n";
    // A live view is by definition never the right thing to serve from a
    // cache, and a proxy holding one open would hold the node's camera too.
    head += "Cache-Control: no-store\r\n";
    head += "Pragma: no-cache\r\n";
    // One viewer, one connection, closed when the session ends. Keep-alive on
    // a stream whose length is unknowable buys nothing.
    head += "Connection: close\r\n";
    head += "\r\n";
    return head;
}

String Camera::streamPartHeader(size_t jpegLength) {
    String header;
    header.reserve(80);
    header += "--";
    header += STREAM_BOUNDARY;
    header += "\r\n";
    header += "Content-Type: ";
    header += JPEG_CONTENT_TYPE;
    header += "\r\n";
    // Exact, always. A reader that has to hunt for the next boundary instead
    // of counting bytes cannot tell a slow frame from a truncated one.
    header += "Content-Length: ";
    char length[16];
    snprintf(length, sizeof(length), "%u", (unsigned)jpegLength);
    header += length;
    header += "\r\n\r\n";
    return header;
}

Camera::StreamAdmission Camera::StreamSession::open(uint32_t nowMs) {
    lastMs_ = nowMs;
    if (active_) return StreamAdmission::InUse;

    const StreamAdmission admission = service_.requestStream(nowMs);
    if (admission != StreamAdmission::Granted) return admission;

    const String head = streamResponseHead();
    if (!sink_.write((const uint8_t*)head.c_str(), head.length())) {
        // The viewer left between the request and the first byte. Give back
        // both the socket and the camera rather than opening a session nobody
        // reads — `active_` stays false, so close() will not do it later.
        sink_.close();
        service_.releaseStream(nowMs);
        reason_ = StreamEnd::WriteFailed;
        return StreamAdmission::Granted;
    }

    active_ = true;
    reason_ = StreamEnd::Active;
    LOG_I("cam: live view opened (%s)",
          resolutionName(service_.config().streamResolution));
    return StreamAdmission::Granted;
}

bool Camera::StreamSession::pump(uint32_t nowMs) {
    if (!active_) return false;
    lastMs_ = nowMs;

    // Cheapest check first: a viewer that has gone costs no capture at all.
    if (!sink_.connected()) return end(StreamEnd::ClientClosed, nowMs);

    // The camera can leave `ready` underneath a live view — three failed
    // frames do exactly that. Say so rather than looping on a dead sensor.
    if (service_.state() != State::Ready)
        return end(StreamEnd::CameraLost, nowMs);

    {
        // Scoped so the framebuffer is returned before anything else happens,
        // including the failure paths below: the guard releases on every exit
        // from this block, and nothing outside it holds a pointer into the
        // pool. This is what stops a frame staying borrowed across an
        // arbitrary network stall.
        FrameGuard guard = service_.borrowStreamFrame();
        if (!guard.valid()) {
            // borrowStreamFrame() has already applied the repeated-failure
            // policy. If that pushed the camera out of `ready`, the next line
            // ends the session honestly; if it was a single glitch, the
            // session survives and tries again on the next pump.
            if (service_.state() != State::Ready)
                return end(StreamEnd::CameraLost, nowMs);
            return true;
        }

        const String header = streamPartHeader(guard.frame().length);
        if (!sink_.write((const uint8_t*)header.c_str(), header.length()))
            return end(StreamEnd::WriteFailed, nowMs);
        if (!sink_.write(guard.frame().data, guard.frame().length))
            return end(StreamEnd::WriteFailed, nowMs);
        if (!sink_.write((const uint8_t*)STREAM_PART_TERMINATOR, 2))
            return end(StreamEnd::WriteFailed, nowMs);
    }

    framesSent_++;
    return true;
}

bool Camera::StreamSession::end(StreamEnd reason, uint32_t nowMs) {
    reason_ = reason;
    close(nowMs);
    return false;
}

void Camera::StreamSession::close(uint32_t nowMs) {
    if (!active_) return;
    active_ = false;
    if (reason_ == StreamEnd::Active) reason_ = StreamEnd::ServerClosed;

    // Order matters: drop the socket first so the viewer's read returns, then
    // give the camera back — releasing the lease is what re-arms the single
    // coalesced overdue snapshot, and it must not race a still-open write.
    sink_.close();
    service_.releaseStream(nowMs);

    LOG_I("cam: live view closed after %u frames (%s)", (unsigned)framesSent_,
          streamEndName(reason_));
}
