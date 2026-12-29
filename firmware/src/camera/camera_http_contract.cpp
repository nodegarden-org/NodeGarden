#include "camera/camera_http_contract.h"

namespace {
Camera::HttpOutcome error(int status, const char* code) {
    Camera::HttpOutcome out;
    out.status      = status;
    out.contentType = Camera::JSON_CONTENT_TYPE;
    out.serveFrame  = false;
    out.body        = String("{\"error\":\"") + code + "\"}";
    return out;
}
}  // namespace

Camera::HttpOutcome Camera::outcomeFor(CaptureLookup lookup,
                                       const String& captureId) {
    switch (lookup) {
        case CaptureLookup::Found: {
            HttpOutcome out;
            out.status      = 200;
            out.contentType = JPEG_CONTENT_TYPE;
            out.serveFrame  = true;
            out.captureId   = captureId;
            return out;
        }
        // The request itself is wrong — wrong shape, not a frame we lost.
        case CaptureLookup::MalformedId:
            return error(400, "malformed_capture_id");
        // Asked for a frame this node never issued, or one already replaced.
        // Answering with a NEWER frame instead is the exact substitution the
        // correlated endpoint exists to prevent, so it is a 404.
        case CaptureLookup::UnknownId:
            return error(404, "unknown_capture_id");
        case CaptureLookup::Expired:
            return error(404, "capture_expired");
        case CaptureLookup::Empty:
            return error(404, "no_capture_available");
        // Another owner holds the camera; the caller may retry.
        case CaptureLookup::Busy:
            return error(409, "camera_busy");
        // Not a lost frame: this node's camera is not usable at all.
        case CaptureLookup::NotReady:
            return error(503, "camera_not_ready");
    }
    return internalFailure();
}

Camera::HttpOutcome Camera::streamOutcomeFor(StreamAdmission admission) {
    switch (admission) {
        case StreamAdmission::Granted: {
            HttpOutcome out;
            out.status = 200;
            return out;
        }
        // A viewer already has it. Distinct from camera_busy on purpose: this
        // is a product state with a retry, not a camera that is unwell, and
        // the hub turns the two into different things for the user to read.
        case StreamAdmission::InUse:
            return error(409, "stream_in_use");
        // A scheduled capture holds the camera for the moment. The same code
        // /capture uses for the mirror-image case.
        case StreamAdmission::Busy:
            return error(409, "camera_busy");
        case StreamAdmission::NotReady:
            return error(503, "camera_not_ready");
    }
    return internalFailure();
}

Camera::HttpOutcome Camera::internalFailure() {
    return error(500, "capture_service_failed");
}
