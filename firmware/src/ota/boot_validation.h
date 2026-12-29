#pragma once
// ============================================================================
//  Boot validation — the application half of the bootloader's trial boot.
//
//  BENCH-ONLY IN THIS STEP (F1-A1). Everything here compiles to nothing unless
//  NG_OTA_BENCH is defined, which only the esp32-node-ota-bench-* envs do.
//  Production and release builds keep the framework's behaviour unchanged.
//
//  Why it exists: with CONFIG_APP_ROLLBACK_ENABLE (set in the pinned
//  Arduino-ESP32 2.0.17 sdkconfig), the bootloader starts a newly selected
//  image in ESP_OTA_IMG_PENDING_VERIFY and rolls back on the next reset
//  unless the app marks itself valid. But Arduino's initArduino() runs BEFORE
//  setup() and, unless the application overrides the weak
//  `verifyRollbackLater()` to return true, calls
//  esp_ota_mark_app_valid_cancel_rollback() on its own — so the image is
//  "confirmed" before NodeGarden has run a single line. See
//  docs/OTA_F1_A1_BUILD_PROVENANCE.md §5.
//
//  With NG_OTA_BENCH this module:
//    * provides the strong extern "C" verifyRollbackLater() { return true; },
//      so initArduino() skips its automatic confirmation entirely
//      (verifyOta() is then never consulted);
//    * reports the running slot and its image state on the serial log;
//    * applies an explicit, bench-selected confirmation policy:
//        NG_OTA_BENCH_CONFIRM_AFTER_MS     >0: mark valid that many ms (elapsed
//                                          millis()) after begin(); 0: never
//        NG_OTA_BENCH_INVALIDATE_AFTER_MS  >0: if still pending then, call
//                                          esp_ota_mark_app_invalid_rollback_
//                                          and_reboot(); 0: never
//    * subscribes the Arduino loop task to the task watchdog, so a hung loop
//      resets the chip (and a reset while pending rolls back).
//
//  A bench confirmation N ms after begin() is NOT a health policy; it
//  exists to qualify the bootloader mechanism. The production policy (Wi-Fi,
//  MQTT, config, bounded deadline) is F1-D and must replace it wholesale.
// ============================================================================
#include <stdint.h>

namespace BootValidation {

// The esp_ota_img_states_t of the running image, as the hub's `img_state`
// token (operations.py: [a-z][a-z0-9_]{0,63}). Mapping kept here, free of
// ESP-IDF headers, so it is identical everywhere it is used.
inline const char* imgStateToken(uint32_t state) {
    switch (state) {
        case 0x0: return "new";
        case 0x1: return "pending_verify";
        case 0x2: return "valid";
        case 0x3: return "invalid";
        case 0x4: return "aborted";
        case 0xFFFFFFFFu: return "undefined";
        default: return "unknown";
    }
}

#if defined(NG_OTA_BENCH)
// Call first thing in setup(): logs slot + state, arms the loop watchdog.
void begin();
// Call every loop(): applies the bench confirmation/invalidation policy.
void tick();
#endif

}  // namespace BootValidation
