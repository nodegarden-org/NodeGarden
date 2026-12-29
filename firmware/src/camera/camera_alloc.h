#pragma once
// ============================================================================
//  Where a cached capture's bytes live.
//
//  On an ESP32-CAM that is PSRAM: a UXGA JPEG is tens of kilobytes and the
//  internal heap is already carrying WiFi, MQTT, TLS buffers and the web
//  server. On a host test it is the ordinary heap. The seam is here rather
//  than inside CaptureCache so the cache stays plain, testable logic.
//
//  Non-camera boards never reach this file at runtime — the service returns
//  NotSupported before anything is allocated — so no DevKit pays for it.
// ============================================================================
#include <stddef.h>
#include <stdlib.h>

namespace Camera {

// PSRAM if there is any, internal heap otherwise. ps_malloc() answers null on
// a chip without PSRAM, and the fallback keeps a host build (and a hypothetical
// PSRAM-less diagnostic) working rather than silently failing to cache.
inline void* cameraAlloc(size_t bytes) {
#if defined(NG_HOST_BUILD)
    return malloc(bytes);
#else
    void* p = ps_malloc(bytes);
    return p != nullptr ? p : malloc(bytes);
#endif
}

inline void cameraFree(void* p) { free(p); }

}  // namespace Camera
