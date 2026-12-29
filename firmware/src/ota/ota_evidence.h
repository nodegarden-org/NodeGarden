// Platform evidence for the session hello (§4.5.1) and for admission
// (§4.5.4 steps 7-9, §5.5.3), ESP32 builds only (ota/ota_evidence_esp.cpp).
// Read-only: nothing here writes NVS, flash or otadata, marks an image,
// publishes or restarts. The journal is not here: the one copy of the boot
// is the OtaCore::Core's (net/mqtt_client.cpp, NgMqtt::otaJournal()).
//
//   * begin(): once in setup(), before the first MQTT connection. Computes
//     the running identity H(R) once per boot (§10.3, ota/image_identity.h:
//     canonical length L and SHA-256 over [0, L) of the running partition,
//     the appended image digest verified). A failure leaves it unknown
//     (identity_known false): no admission (identity_unavailable), no
//     baseline (RunningUnavailable) - never a guessed value.
//   * running(): esp_ota_get_running_partition() and
//     esp_ota_get_state_partition() now (§4.4 img_state: no_entry only for
//     ESP_ERR_NOT_FOUND, error for any other failure), with the boot's H(R).
//   * otadata(): both raw 32-byte otadata entries, read now through
//     esp_partition_read (B-3); read_ok false on any failure.
//   * nvsFreeEntries(): nvs_get_stats() of the default partition now; 0 when
//     the call fails (the storage filter then refuses, §7.7).
//   * inactiveSlotSize(): the size of esp_ota_get_next_update_partition();
//     0 when unknown (image_too_large refuses every size).
//   * nonceSource(): the admission_nonce draw (D-13): esp_fill_random only
//     while the RNG is RF-backed (the Link's test), drawn again on all zero.
//   * resetReasonToken(), uptimeS(): as before.
#pragma once

#include <cstdint>

#include "ota/journal_authorize.h"
#include "ota/journal_state.h"
#include "ota/ota_core.h"

namespace OtaEvidence {

void begin();
OtaJournal::RunningEvidence running();
void otadata(OtaJournal::OtadataEvidence* out);
uint32_t nvsFreeEntries();
uint32_t inactiveSlotSize();
bool rfBacked();
OtaCore::NonceSource& nonceSource();
const char* resetReasonToken();
uint32_t uptimeS();

}  // namespace OtaEvidence
