#pragma once
// ============================================================================
//  Minimal leveled logging over Serial. Compile-time gated by NG_LOG_LEVEL,
//  so disabled levels cost zero bytes and zero cycles.
//
//  Usage: LOG_I("wifi connected, rssi=%d", rssi);
// ============================================================================
#include <Arduino.h>
#include "config.h"

#define NG_LOG_PRINT(tag, fmt, ...) \
    Serial.printf("[%8lu][" tag "] " fmt "\n", (unsigned long)millis(), ##__VA_ARGS__)

#if NG_LOG_LEVEL >= 1
  #define LOG_E(fmt, ...) NG_LOG_PRINT("E", fmt, ##__VA_ARGS__)
#else
  #define LOG_E(fmt, ...) do {} while (0)
#endif

#if NG_LOG_LEVEL >= 2
  #define LOG_W(fmt, ...) NG_LOG_PRINT("W", fmt, ##__VA_ARGS__)
#else
  #define LOG_W(fmt, ...) do {} while (0)
#endif

#if NG_LOG_LEVEL >= 3
  #define LOG_I(fmt, ...) NG_LOG_PRINT("I", fmt, ##__VA_ARGS__)
#else
  #define LOG_I(fmt, ...) do {} while (0)
#endif

#if NG_LOG_LEVEL >= 4
  #define LOG_D(fmt, ...) NG_LOG_PRINT("D", fmt, ##__VA_ARGS__)
#else
  #define LOG_D(fmt, ...) do {} while (0)
#endif
