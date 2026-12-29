#include "runtime/time_sync.h"

#include <time.h>

#include "core/logging.h"

namespace {
bool     s_synced    = false;
uint32_t s_lastCheck = 0;
// Any real epoch is far above this (≈ 2020-09); before sync time() is tiny.
const time_t EPOCH_THRESHOLD = 1600000000;
}  // namespace

void TimeSync::begin(const String& ntpServer) {
    // UTC (gmt/dst offset 0). Starts the SNTP daemon, which then auto-polls
    // to keep the clock synced and correct RTC drift over time.
    configTime(0, 0, ntpServer.c_str());
    LOG_I("ntp: configured against hub %s", ntpServer.c_str());
}

void TimeSync::tick() {
    if (s_synced) return;
    if (millis() - s_lastCheck < 1000) return;  // poll once a second
    s_lastCheck = millis();

    time_t now = time(nullptr);
    if (now > EPOCH_THRESHOLD) {
        s_synced = true;
        LOG_I("ntp: synced (epoch=%lu)", (unsigned long)now);
    }
}

bool     TimeSync::synced()         { return s_synced; }
uint32_t TimeSync::nowEpoch()       { return (uint32_t)time(nullptr); }
uint32_t TimeSync::secondsSinceBoot() { return (uint32_t)(millis() / 1000); }
