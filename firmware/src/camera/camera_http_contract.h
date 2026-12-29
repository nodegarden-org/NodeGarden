#pragma once
// ============================================================================
//  The /capture wire contract, as pure data.
//
//  Kept apart from the WebServer so the status codes, headers and error bodies
//  can be host-tested against the real CameraService without a network stack.
//  camera_http.cpp does nothing but copy these fields onto a response.
//
//  Errors are small JSON objects with a STABLE machine code. Two rules:
//  no raw esp_err_t reaches a product string (0x105 is not an answer to "what
//  should I do"), and no internal path, buffer or address is disclosed to
//  anything on the LAN.
// ============================================================================
#include <Arduino.h>

#include "camera/camera_types.h"

namespace Camera {

// The header that lets the hub prove the bytes it received are the bytes it
// asked for. Without it a correlated fetch is only correlated by hope.
constexpr const char* CAPTURE_ID_HEADER = "X-NodeGarden-Capture-Id";

constexpr const char* JPEG_CONTENT_TYPE = "image/jpeg";
constexpr const char* JSON_CONTENT_TYPE = "application/json";

struct HttpOutcome {
    int         status      = 500;
    const char* contentType = JSON_CONTENT_TYPE;
    // Set only for a 200: the caller then writes the cached bytes, and this
    // is the id it must echo in CAPTURE_ID_HEADER.
    bool        serveFrame  = false;
    String      captureId;
    String      body;  // error JSON; empty when serveFrame is true
};

// Map a cache lookup onto the wire. The single place a camera result becomes
// an HTTP status, so the two cannot drift.
HttpOutcome outcomeFor(CaptureLookup lookup, const String& captureId);

// Map a stream admission onto the wire. Granted produces no outcome the HTTP
// layer sends — a live response head is written by the session itself — so it
// is reported as 200 with no body and the caller must not use it.
HttpOutcome streamOutcomeFor(StreamAdmission admission);

// A capture the service could not produce or store at all.
HttpOutcome internalFailure();

}  // namespace Camera
