#include "runtime/diagnostics.h"

#include <Arduino.h>
#include <esp_system.h>

#include "core/logging.h"

// RTC memory: survives soft/watchdog resets, lost on power loss. The magic
// guard distinguishes a cold boot (garbage RTC) from a warm one regardless of
// how the toolchain treats RTC initializers.
RTC_DATA_ATTR static uint32_t rtc_magic;
RTC_DATA_ATTR static uint32_t rtc_watchdogResets;

namespace {
const uint32_t RTC_MAGIC = 0x4E474447;  // "NGDG"

uint32_t s_wifiReconnects = 0;
uint32_t s_mqttReconnects = 0;
bool     s_wifiEver = false;
bool     s_mqttEver = false;
}  // namespace

void Diagnostics::begin() {
    if (rtc_magic != RTC_MAGIC) {  // cold boot -> RTC memory is not ours
        rtc_magic = RTC_MAGIC;
        rtc_watchdogResets = 0;
    }
    esp_reset_reason_t r = esp_reset_reason();
    bool wdt = (r == ESP_RST_TASK_WDT) || (r == ESP_RST_INT_WDT) || (r == ESP_RST_WDT);
    if (wdt) {
        rtc_watchdogResets++;
        LOG_W("diag: watchdog reset (count=%u)", (unsigned)rtc_watchdogResets);
    }
    LOG_I("diag: reset_reason=%d watchdog_resets=%u", (int)r,
          (unsigned)rtc_watchdogResets);
}

void Diagnostics::onWifiConnect() {
    if (s_wifiEver) s_wifiReconnects++;
    else            s_wifiEver = true;
}

void Diagnostics::onMqttConnect() {
    if (s_mqttEver) s_mqttReconnects++;
    else            s_mqttEver = true;
}

void Diagnostics::fill(JsonObject d) {
    d["i2c_resets"]      = 0;  // no I2C bus-recovery yet -> genuinely 0
    d["heap_free"]       = (uint32_t)ESP.getFreeHeap();
    d["heap_min"]        = (uint32_t)ESP.getMinFreeHeap();
    d["wifi_reconnects"] = s_wifiReconnects;
    d["mqtt_reconnects"] = s_mqttReconnects;
    d["watchdog_resets"] = rtc_watchdogResets;
}
