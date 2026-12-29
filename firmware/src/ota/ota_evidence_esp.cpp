// Platform evidence for the session hello and admission, ESP32 builds only.
// See ota_evidence.h.
#include "ota/ota_evidence.h"

#include <esp_ota_ops.h>
#include <esp_partition.h>
#include <esp_random.h>
#include <esp_system.h>
#include <esp_timer.h>
#include <nvs.h>

#include <cstring>

#include "ota/codes.h"
#include "ota/image_identity.h"
#include "ota/ota_session_link.h"

namespace OtaEvidence {

namespace {

bool s_begun = false;
OtaImage::Identity s_identity;  // H(R) of this boot (§10.3); result != Ok: unknown
uint8_t s_chunk[1024];          // static: the measurement's read buffer

// esp_ota_img_states_t -> OtaCodes img_state code (as journal_authorize's
// otadataState, plus no_entry / error for the API result).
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
    default: return OtaCodes::kImgError;  // not a state the API defines
  }
}

// Partition-relative reads of the running partition (read only).
class PartitionReader : public OtaImage::FlashReader {
 public:
  explicit PartitionReader(const esp_partition_t* p) : p_(p) {}
  bool read(uint32_t offset, uint8_t* buf, size_t n) override {
    return esp_partition_read(p_, offset, buf, n) == ESP_OK;
  }

 private:
  const esp_partition_t* p_;
};

class EspNonceSource : public OtaCore::NonceSource {
 public:
  bool draw(uint8_t out[16]) override {
    if (!rfBacked()) return false;
    for (int attempt = 0; attempt < 4; ++attempt) {  // §4.2.2: an all-zero draw is drawn again
      esp_fill_random(out, 16);
      for (int i = 0; i < 16; ++i)
        if (out[i] != 0) return true;
    }
    return false;
  }
};

EspNonceSource s_nonce;

}  // namespace

void begin() {
  if (s_begun) return;  // once per boot (§10.3: computed once)
  s_begun = true;
  std::memset(&s_identity, 0, sizeof s_identity);
  s_identity.result = OtaImage::Result::ReadError;
  const esp_partition_t* p = esp_ota_get_running_partition();
  if (p == nullptr) return;
  PartitionReader r(p);
  s_identity = OtaImage::measure(r, p->size, s_chunk, sizeof s_chunk);
}

OtaJournal::RunningEvidence running() {
  OtaJournal::RunningEvidence r;
  std::memset(&r, 0, sizeof r);
  r.slot = OtaJournal::kRunningSlotUnknown;
  r.img_state = OtaCodes::kImgError;
  const esp_partition_t* p = esp_ota_get_running_partition();
  if (p == nullptr) return r;
  if (p->subtype == ESP_PARTITION_SUBTYPE_APP_OTA_0) r.slot = OtaJournal::kRunningOta0;
  else if (p->subtype == ESP_PARTITION_SUBTYPE_APP_OTA_1) r.slot = OtaJournal::kRunningOta1;
  esp_ota_img_states_t st = ESP_OTA_IMG_UNDEFINED;
  const esp_err_t err = esp_ota_get_state_partition(p, &st);
  r.img_state = imgCode(err, st);
  r.identity_known = s_identity.result == OtaImage::Result::Ok;
  if (r.identity_known) {
    std::memcpy(r.sha256, s_identity.sha256, 32);
    r.len = s_identity.len;
  }
  return r;
}

void otadata(OtaJournal::OtadataEvidence* out) {
  std::memset(out, 0, sizeof *out);
  const esp_partition_t* p =
      esp_partition_find_first(ESP_PARTITION_TYPE_DATA, ESP_PARTITION_SUBTYPE_DATA_OTA, nullptr);
  if (p == nullptr) return;
  out->read_ok = esp_partition_read(p, 0, out->entry[0], 32) == ESP_OK &&
                 esp_partition_read(p, 0x1000, out->entry[1], 32) == ESP_OK;
  if (!out->read_ok) std::memset(out->entry, 0, sizeof out->entry);
}

uint32_t nvsFreeEntries() {
  nvs_stats_t st;
  if (nvs_get_stats(nullptr, &st) != ESP_OK) return 0;
  return static_cast<uint32_t>(st.free_entries);
}

uint32_t inactiveSlotSize() {
  const esp_partition_t* p = esp_ota_get_next_update_partition(nullptr);
  return p == nullptr ? 0 : p->size;
}

bool rfBacked() { return OtaSession::hardwareIdSource().rfBacked(); }

OtaCore::NonceSource& nonceSource() { return s_nonce; }

const char* resetReasonToken() {
  switch (esp_reset_reason()) {
    case ESP_RST_POWERON: return "poweron";
    case ESP_RST_EXT: return "ext";
    case ESP_RST_SW: return "sw";
    case ESP_RST_PANIC: return "panic";
    case ESP_RST_INT_WDT: return "int_wdt";
    case ESP_RST_TASK_WDT: return "task_wdt";
    case ESP_RST_WDT: return "wdt";
    case ESP_RST_DEEPSLEEP: return "deepsleep";
    case ESP_RST_BROWNOUT: return "brownout";
    case ESP_RST_SDIO: return "sdio";
    default: return "unknown";
  }
}

uint32_t uptimeS() {
  const int64_t s = esp_timer_get_time() / 1000000;
  return s < 0 ? 0 : s > 0x7FFFFFFF ? 0x7FFFFFFFu : static_cast<uint32_t>(s);
}

}  // namespace OtaEvidence
