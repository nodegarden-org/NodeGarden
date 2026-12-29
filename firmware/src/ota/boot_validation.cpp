#include "ota/boot_validation.h"

// Bench-only (see the header). Without NG_OTA_BENCH this translation unit is
// empty: no symbol, no override, no behaviour change.
#if defined(NG_OTA_BENCH)

#include <Arduino.h>
#include <esp_ota_ops.h>
#include <esp_partition.h>

#include "core/logging.h"

#ifndef NG_OTA_BENCH_CONFIRM_AFTER_MS
#define NG_OTA_BENCH_CONFIRM_AFTER_MS 0
#endif
#ifndef NG_OTA_BENCH_INVALIDATE_AFTER_MS
#define NG_OTA_BENCH_INVALIDATE_AFTER_MS 0
#endif

// The override itself. It must have C linkage: the framework declares the
// weak default in cores/esp32/esp32-hal-misc.c, a C file, so a C++
// definition without extern "C" would be a different, mangled symbol
// (_Z19verifyRollbackLaterv) and the weak default would still win —
// silently. Returning true makes initArduino() skip its whole automatic
// confirmation block.
extern "C" bool verifyRollbackLater() { return true; }

namespace {
bool     s_pending      = false;
bool     s_finished     = false;
uint32_t s_loopStartMs  = 0;

uint32_t runningState() {
    esp_ota_img_states_t state;
    const esp_partition_t* running = esp_ota_get_running_partition();
    if (!running || esp_ota_get_state_partition(running, &state) != ESP_OK)
        return 0xFFFFFFF0u;  // maps to "unknown"
    return static_cast<uint32_t>(state);
}
}  // namespace

void BootValidation::begin() {
    const esp_partition_t* running = esp_ota_get_running_partition();
    const esp_partition_t* boot = esp_ota_get_boot_partition();
    const esp_partition_t* invalid = esp_ota_get_last_invalid_partition();
    const uint32_t state = runningState();
    s_pending = state == ESP_OTA_IMG_PENDING_VERIFY;

    LOG_I("ota-bench: running=%s@0x%06x boot=%s img_state=%s "
          "last_invalid=%s reset_reason=%d",
          running ? running->label : "?",
          running ? (unsigned)running->address : 0u,
          boot ? boot->label : "?",
          imgStateToken(state),
          invalid ? invalid->label : "none",
          (int)esp_reset_reason());
    LOG_I("ota-bench: policy confirm_after_ms=%u invalidate_after_ms=%u",
          (unsigned)NG_OTA_BENCH_CONFIRM_AFTER_MS,
          (unsigned)NG_OTA_BENCH_INVALIDATE_AFTER_MS);
    if (s_pending) {
        LOG_W("ota-bench: image is PENDING_VERIFY; automatic confirmation "
              "was deferred (verifyRollbackLater)");
    }

    // A pending image that hangs must reset, or it stays pending forever:
    // pending-verify is a state, not a timer. Arduino leaves the loop task
    // off the task watchdog (loopTaskWDTEnabled = false); the pinned sdkconfig
    // panics (CONFIG_ESP_TASK_WDT_PANIC=y) after 5 s.
    enableLoopWDT();
    s_loopStartMs = millis();
}

void BootValidation::tick() {
    if (!s_pending || s_finished) return;
    const uint32_t elapsed = millis() - s_loopStartMs;

    if (NG_OTA_BENCH_CONFIRM_AFTER_MS > 0 &&
        elapsed >= NG_OTA_BENCH_CONFIRM_AFTER_MS) {
        const esp_err_t err = esp_ota_mark_app_valid_cancel_rollback();
        const uint32_t after = runningState();
        LOG_W("ota-bench: mark_app_valid -> %s, img_state now %s",
              esp_err_to_name(err), imgStateToken(after));
        // Only the persisted state counts, never the intent.
        s_finished = after == ESP_OTA_IMG_VALID;
        if (!s_finished) LOG_E("ota-bench: image did NOT become valid");
        return;
    }

    if (NG_OTA_BENCH_INVALIDATE_AFTER_MS > 0 &&
        elapsed >= NG_OTA_BENCH_INVALIDATE_AFTER_MS) {
        LOG_W("ota-bench: confirmation deadline passed -> "
              "mark_app_invalid_rollback_and_reboot");
        Serial.flush();
        const esp_err_t err = esp_ota_mark_app_invalid_rollback_and_reboot();
        // Only returns on failure (e.g. no other valid image to roll back to).
        LOG_E("ota-bench: rollback request failed: %s", esp_err_to_name(err));
        s_finished = true;
    }
}

#endif  // NG_OTA_BENCH
