#pragma once
// ============================================================================
//  Publish buffer — wired-node RAM buffer for readings taken while offline.
//
//  When MQTT is down, the scheduler stores each measurement here instead of
//  dropping it. On reconnect the buffer is flushed oldest-first; the original
//  timestamp is preserved because it's baked into the stored payload. Ring
//  buffer: at capacity the oldest entry is dropped (newest data takes priority).
//
//  (Battery nodes use an RTC-memory buffer instead — a later power-policy step.)
// ============================================================================
#include <Arduino.h>

namespace PublishBuffer {

void   push(const String& topic, const String& payload);  // ring; drops oldest at cap
void   flush(size_t maxCount);                            // publish oldest-first while connected
size_t size();
bool   empty();

}  // namespace PublishBuffer
