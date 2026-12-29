// ESP-IDF journal port with the one write W3 needs (F1-B2B). ESP32 builds
// only; the host tests use a fake JournalStore and
// test_journal_nvs_esp_write an NVS stub. See journal_write.h.
//
// Reads are EspNvsJournalReader's, unchanged (journal_nvs_esp.cpp). The write
// is nvs_open(kNamespace, NVS_READWRITE) on the default partition, which
// creates the namespace when it is absent, then nvs_set_blob and nvs_commit,
// then nvs_close on every path after a successful open. Only jrnl_a and
// jrnl_b, and only 752 bytes, are ever written.
//
// Pinned IDF 4.4.7: nvs_set_blob writes the flash entries itself and
// nvs_commit only checks the handle, so a value can be in flash although an
// error was returned (ESP_ERR_NVS_REMOVE_FAILED says so). The caller
// therefore treats false as "unknown" and decides by reading (W5).
#include <nvs.h>

#include <cstring>

#include "ota/journal_write.h"

namespace OtaJournal {

ReadStatus EspNvsJournalStore::readBlob(const char* key, uint8_t* buf, size_t cap, size_t* len) {
  EspNvsJournalReader reader;
  return reader.readBlob(key, buf, cap, len);
}

bool EspNvsJournalStore::writeBlob(const char* key, const uint8_t* buf, size_t len) {
  if (len != kRecordSize || (std::strcmp(key, kKeyA) != 0 && std::strcmp(key, kKeyB) != 0)) return false;
  nvs_handle_t h;
  if (nvs_open(kNamespace, NVS_READWRITE, &h) != ESP_OK) return false;
  esp_err_t err = nvs_set_blob(h, key, buf, len);
  if (err == ESP_OK) err = nvs_commit(h);
  nvs_close(h);
  return err == ESP_OK;
}

}  // namespace OtaJournal
