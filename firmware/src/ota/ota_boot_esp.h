// ESP32 trial controls (docs/OTA_POST_BOOT_RECOVERY.md): the
// OtaCore::BootControl port over the pinned Arduino-ESP32 2.0.17 /
// ESP-IDF 4.4.7 app_update API, and this build's deferred validation.
//
// Compiled only with NG_OTA_DEFERRED_VALIDATION: the regular firmware (every
// env that keeps the base env's flags, release included; Package 5,
// docs/OTA_RELEASE_ENABLEMENT.md), esp32-node-ota-qual-dv, or a host test
// over test/idf_shim. Without it (the bench envs and esp32-node-ota-qual
// remove it) this header declares nothing and ota_boot_esp.cpp is empty: that
// build keeps Arduino's automatic confirmation in initArduino() and declares
// dv=0 in NGFWID2 (it is never a v1 target, D6). A bench build that defines
// it does not compile.
//
// With it:
//   * the strong extern "C" verifyRollbackLater() returns true, so
//     initArduino() does not confirm a PENDING_VERIFY image before setup()
//     (pinned esp32-hal-misc.c; docs/OTA_F1_A1_BUILD_PROVENANCE.md §5); the
//     image is confirmed only by the Core's T09, and NGFWID2 declares dv=1
//     (build_identity.cpp);
//   * observe(): esp_ota_get_running_partition() as ota_0 / ota_1,
//     esp_ota_get_state_partition() of it (§4.4: no_entry only for
//     ESP_ERR_NOT_FOUND, error for any other failure), the H(R) measured at
//     boot (given to begin(); never recomputed), and both raw otadata
//     entries (esp_partition_read at 0 and 0x1000);
//   * markValid(): esp_ota_mark_app_valid_cancel_rollback() == ESP_OK.
//     Pinned, it rewrites the ACTIVE otadata entry VALID, whichever image
//     runs: the Core calls it only after OtaPostBoot::confirmGuards;
//   * rollbackPossible(): esp_ota_check_rollback_is_possible();
//   * rollback(): esp_ota_mark_app_invalid_rollback_and_reboot(); on the
//     device it restarts and returns only on failure (false). Over the host
//     shim it returns true when the shim recorded the restart.
// Nothing here writes NVS or the journal, or restarts otherwise (the
// startup backstop below restarts only an unconfirmed startup).
#pragma once

#if defined(NG_OTA_DEFERRED_VALIDATION)

#if defined(NG_OTA_BENCH)
#error "NG_OTA_DEFERRED_VALIDATION and NG_OTA_BENCH both override verifyRollbackLater(); pick one"
#endif

#include "ota/journal_state.h"
#include "ota/ota_core.h"

namespace OtaBootEsp {

// The one BootControl of this build (static storage). `identity`: this
// boot's H(R) (OtaEvidence::running() after OtaEvidence::begin()).
OtaCore::BootControl& control(const OtaJournal::RunningEvidence& identity);

// Startup backstop (docs/OTA_POST_BOOT_RECOVERY.md, startup finding): the
// first statement of setup(). Unless the running image is positively
// witnessed not pending (OtaPostBoot::supervision, up to three
// observations), a one-shot esp_timer restarts the device at `deadline_ms`
// after boot unless disarmStartupBackstop() ran first. Startup paths before
// the Core takes the supervision (the provisioning-load halt, driver and
// camera init, the H(R) measurement) can then no longer strand a pending
// candidate: the restart lets the bootloader abort the pending entry, and
// recovery reports what it observes. If the timer cannot be created or
// started, a positively pending image restarts at once (fail closed); an
// inconclusive one continues, its known halt bounded by startupHalted(). A
// source witnessed not pending is never armed, so a deliberate degraded
// mode there (the provisioning halt) is kept. Nothing is written.
void armStartupBackstop(uint32_t deadline_ms);
void disarmStartupBackstop();
bool startupBackstopArmed();
// Every loop() pass: disarms the backstop once the started Core
// (`core_started`) supervises AND the calling (loop) task is verifiably on
// the task watchdog, or nothing is pending any more (`!pending`). Never on
// the strength of enableLoopWDT() alone (it can fail and return nothing):
// if enrollment fails the deadline remains armed until the live Core
// explicitly retires it on rollback HOLD or nothing is pending.
void loopHandoff(bool core_started, bool pending);
// Every pass of a startup halt loop: restarts once the deadline passed when
// the startup supervision applies (on the esp_timer clock; no timer needed).
void startupHalted();

}  // namespace OtaBootEsp

#endif  // NG_OTA_DEFERRED_VALIDATION
