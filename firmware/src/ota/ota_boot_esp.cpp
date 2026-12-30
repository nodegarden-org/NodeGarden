// ESP32 trial controls. See ota_boot_esp.h. Empty unless
// NG_OTA_DEFERRED_VALIDATION.
#include "ota/ota_boot_esp.h"

#if defined(NG_OTA_DEFERRED_VALIDATION)

#include <esp_ota_ops.h>
#include <esp_partition.h>
#include <esp_system.h>
#include <esp_task_wdt.h>
#include <esp_timer.h>

#include <atomic>
#include <cstring>

#include "ota/codes.h"
#include "ota/post_boot.h"

// The override. C linkage: the framework's weak default lives in the C file
// esp32-hal-misc.c (a C++ definition would be a different, mangled symbol and
// the weak default would silently win; docs/OTA_F1_A1_BUILD_PROVENANCE.md
// §5.3). Returning true makes initArduino() skip its automatic confirmation.
extern "C" bool verifyRollbackLater() { return true; }

namespace OtaBootEsp {

namespace {

// esp_ota_img_states_t -> OtaCodes img_state code: the §4.4 mapping of
// OtaEvidence::running() (no_entry only for ESP_ERR_NOT_FOUND, error for any
// other failure or an undefined value).
uint8_t imgCode(esp_err_t err, esp_ota_img_states_t st) {
  if (err == ESP_ERR_NOT_FOUND) return OtaCodes::kImgNoEntry;
  if (err != ESP_OK) return OtaCodes::kImgError;
  switch (st) {
    case ESP_OTA_IMG_NEW: return OtaCodes::kOtaNew;
    case ESP_OTA_IMG_PENDING_VERIFY: return OtaCodes::kOtaPendingVerify;
    case ESP_OTA_IMG_VALID: return OtaCodes::kOtaValid;
    case ESP_OTA_IMG_INVALID: return OtaCodes::kOtaInvalid;
    case ESP_OTA_IMG_ABORTED: return OtaCodes::kOtaAborted;
    case ESP_OTA_IMG_UNDEFINED: return OtaCodes::kOtaUndefined;
    default: return OtaCodes::kImgError;
  }
}

class EspBootControl : public OtaCore::BootControl {
 public:
  OtaJournal::RunningEvidence identity;

  void observe(OtaJournal::RunningEvidence* run, OtaJournal::OtadataEvidence* od) override {
    std::memset(run, 0, sizeof *run);
    std::memset(od, 0, sizeof *od);
    run->slot = OtaJournal::kRunningSlotUnknown;
    run->img_state = OtaCodes::kImgError;
    run->identity_known = identity.identity_known;
    if (identity.identity_known) {
      std::memcpy(run->sha256, identity.sha256, 32);
      run->len = identity.len;
    }
    const esp_partition_t* p = esp_ota_get_running_partition();
    if (p != nullptr) {
      if (p->subtype == ESP_PARTITION_SUBTYPE_APP_OTA_0) run->slot = OtaJournal::kRunningOta0;
      else if (p->subtype == ESP_PARTITION_SUBTYPE_APP_OTA_1) run->slot = OtaJournal::kRunningOta1;
      esp_ota_img_states_t st = ESP_OTA_IMG_UNDEFINED;
      const esp_err_t err = esp_ota_get_state_partition(p, &st);
      run->img_state = imgCode(err, st);
    }
    const esp_partition_t* o =
        esp_partition_find_first(ESP_PARTITION_TYPE_DATA, ESP_PARTITION_SUBTYPE_DATA_OTA, nullptr);
    if (o == nullptr) return;
    od->read_ok = esp_partition_read(o, 0, od->entry[0], 32) == ESP_OK &&
                  esp_partition_read(o, 0x1000, od->entry[1], 32) == ESP_OK;
    if (!od->read_ok) std::memset(od->entry, 0, sizeof od->entry);
  }

  bool markValid() override { return esp_ota_mark_app_valid_cancel_rollback() == ESP_OK; }

  bool rollbackPossible() override { return esp_ota_check_rollback_is_possible(); }

  void onRollbackHold() override { disarmStartupBackstop(); }

  bool rollback() override {
#if defined(NG_HOST_IDF_SHIM)
    // The host shim records the restart instead of performing it.
    return esp_ota_mark_app_invalid_rollback_and_reboot() == ESP_OK;
#else
    // Restarts on success; returns only on failure.
    (void)esp_ota_mark_app_invalid_rollback_and_reboot();
    return false;
#endif
  }
};

EspBootControl s_control;

// The timer task can already have dispatched the callback when the loop
// task stops the timer. Only a callback that claims it before disarm wins.
std::atomic<uint32_t> s_backstop(0);
esp_timer_handle_t s_backstopTimer = nullptr;
// The startup supervision applies (the image was not positively witnessed
// not pending) and its deadline on the 64-bit esp_timer clock.
bool s_guard = false;
int64_t s_deadlineUs = 0;
// esp_timer task: restart unless loop() disarmed it meanwhile.
void backstopFired(void*) {
  if (s_backstop.exchange(0)) esp_restart();
}

}  // namespace

OtaCore::BootControl& control(const OtaJournal::RunningEvidence& identity) {
  s_control.identity = identity;
  return s_control;
}

void armStartupBackstop(uint32_t deadline_ms) {
  OtaJournal::RunningEvidence run;
  OtaJournal::OtadataEvidence od;
  OtaPostBoot::Supervision sup = OtaPostBoot::Supervision::Unknown;
  for (int i = 0; i < 3 && sup == OtaPostBoot::Supervision::Unknown; ++i) {
    s_control.observe(&run, &od);  // H(R) is not needed for the supervision
    sup = OtaPostBoot::supervision(run, od);
  }
  // Only a positive not-pending witness leaves startup unsupervised; an
  // inconclusive observation is supervised like a pending image.
  s_guard = sup != OtaPostBoot::Supervision::NotPending;
  if (!s_guard || s_backstop) return;
  s_deadlineUs = static_cast<int64_t>(deadline_ms) * 1000;
  const int64_t left_us = s_deadlineUs - esp_timer_get_time();
  esp_timer_create_args_t args;
  std::memset(&args, 0, sizeof args);
  args.callback = backstopFired;
  args.name = "ota_backstop";
  if (esp_timer_create(&args, &s_backstopTimer) != ESP_OK) {
    s_backstopTimer = nullptr;
  } else {
    s_backstop = 1;  // the callback may run before start_once returns
    if (esp_timer_start_once(s_backstopTimer, static_cast<uint64_t>(left_us > 0 ? left_us : 1)) == ESP_OK) return;
    s_backstop = 0;
    (void)esp_timer_delete(s_backstopTimer);
    s_backstopTimer = nullptr;
  }
  // No timer for a positively pending image: nothing could bound a startup
  // that never reaches loop(). Fail closed now: the bootloader aborts the
  // pending entry and the next boot's row reports the rollback. (Not for an
  // inconclusive observation: that may be a valid source, and a restart
  // per boot would be a storm; its known halt still polls startupHalted().)
  if (!s_backstop && sup == OtaPostBoot::Supervision::Pending) esp_restart();
}

void disarmStartupBackstop() {
  s_backstop = 0;
  s_guard = false;
  if (s_backstopTimer == nullptr) return;
  (void)esp_timer_stop(s_backstopTimer);
  (void)esp_timer_delete(s_backstopTimer);
  s_backstopTimer = nullptr;
}

void startupHalted() {
  if (s_guard && esp_timer_get_time() >= s_deadlineUs) esp_restart();
}

void loopHandoff(bool core_started, bool pending) {
  if (s_backstop && core_started && (!pending || esp_task_wdt_status(nullptr) == ESP_OK)) disarmStartupBackstop();
}

bool startupBackstopArmed() { return s_backstop; }

}  // namespace OtaBootEsp

#endif  // NG_OTA_DEFERRED_VALIDATION
