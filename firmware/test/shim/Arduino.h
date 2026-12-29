#pragma once
// Minimal host shim so pure-logic firmware translation units can be compiled
// and tested with g++ instead of being mirrored by hand in a fake. Only what
// the tested sources actually use lives here — this is not an Arduino
// emulation, and anything touching real hardware does not belong in a host
// test.

// Marks a translation unit as compiled for a host test rather than for the
// ESP32. Used only where a hardware facility has no host equivalent at all
// (PSRAM allocation); it must never guard behaviour under test.
#define NG_HOST_BUILD 1

#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>

#include <string>

// Arduino's String supports everything the tested code does (construction
// from const char*, == against const char*, c_str()) with identical semantics.
using String = std::string;

// The host clock: 0 unless a test advances it (timer tests only).
inline unsigned long g_hostMillis = 0;
inline unsigned long millis() { return g_hostMillis; }
// A wait advances the host clock (the executor's bounded HTTP wait).
inline void delay(unsigned long ms) { g_hostMillis += ms; }

struct HostSerial {
    void printf(const char* fmt, ...) {
        va_list args;
        va_start(args, fmt);
        vfprintf(stderr, fmt, args);
        va_end(args);
    }
};

inline HostSerial Serial;
