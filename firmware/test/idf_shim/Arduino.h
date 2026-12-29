// Host shim: the Arduino clock for test/test_ota_execution.cpp (C++11). The
// E2E node finds test/shim/Arduino.h first (same millis()/delay() meaning).
#pragma once

inline unsigned long& ngShimClock() {
  static unsigned long t = 0;
  return t;
}
inline unsigned long millis() { return ngShimClock(); }
inline void delay(unsigned long ms) { ngShimClock() += ms; }
