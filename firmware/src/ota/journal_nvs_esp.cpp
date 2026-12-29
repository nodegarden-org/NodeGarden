// Read-only ESP-IDF port for the journal keys (F1-B2A). ESP32 builds only;
// the host tests use a fake JournalReader and test_journal_nvs_esp an NVS stub.
// See journal_select.h.
//
// Only read calls are made: nvs_open(NVS_READONLY), nvs_get_blob,
// nvs_get_used_entry_count, the entry iterator and nvs_close. The handle
// cannot write. Error mapping (§7.4): ESP_ERR_NVS_NOT_FOUND from nvs_open (the
// namespace) is NotFound; every other error is Error, including
// ESP_ERR_NVS_INVALID_LENGTH for a blob longer than cap, whose bytes are then
// never read.
//
// ESP_ERR_NVS_NOT_FOUND from nvs_get_blob is not proof of absence: in IDF
// 4.4.7 it is also returned when the key exists under another type
// (Storage::findItem drops the page's TYPE_MISMATCH). So the key is NotFound
// only when an any-type walk of the namespace does not list it either.
#include <nvs.h>

#include <cstring>

#include "ota/journal_select.h"

namespace OtaJournal {

namespace {

ReadStatus confirmAbsent(nvs_handle_t h, const char* key) {
  size_t used = 0;
  if (nvs_get_used_entry_count(h, &used) != ESP_OK) return ReadStatus::Error;
  nvs_iterator_t it = nvs_entry_find(NVS_DEFAULT_PART_NAME, kNamespace, NVS_TYPE_ANY);
  // NULL is also what a failed iterator allocation returns; only an empty
  // namespace explains it. An iterator over an empty namespace explains nothing.
  if ((it == nullptr) != (used == 0)) {
    nvs_release_iterator(it);  // NULL is allowed
    return ReadStatus::Error;
  }
  while (it != nullptr) {
    nvs_entry_info_t info;
    nvs_entry_info(it, &info);
    if (std::strncmp(info.namespace_name, kNamespace, sizeof info.namespace_name) != 0 ||
        std::strncmp(info.key, key, sizeof info.key) == 0) {
      nvs_release_iterator(it);
      return ReadStatus::Error;  // stored under another type, or unreadable as a blob
    }
    it = nvs_entry_next(it);  // releases the iterator when it returns NULL
  }
  return ReadStatus::NotFound;
}

}  // namespace

ReadStatus EspNvsJournalReader::readBlob(const char* key, uint8_t* buf, size_t cap, size_t* len) {
  nvs_handle_t h;
  esp_err_t err = nvs_open(kNamespace, NVS_READONLY, &h);
  if (err == ESP_ERR_NVS_NOT_FOUND) return ReadStatus::NotFound;
  if (err != ESP_OK) return ReadStatus::Error;
  size_t n = cap;
  err = nvs_get_blob(h, key, buf, &n);
  ReadStatus st = ReadStatus::Error;
  if (err == ESP_ERR_NVS_NOT_FOUND) {
    st = confirmAbsent(h, key);
  } else if (err == ESP_OK && n <= cap) {
    *len = n;
    st = ReadStatus::Ok;
  }
  nvs_close(h);
  return st;
}

}  // namespace OtaJournal
