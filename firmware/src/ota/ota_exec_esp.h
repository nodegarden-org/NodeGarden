// ESP32 executor adapter (Firmware Execution): the OtaExec::Download and
// OtaExec::Flash ports over the pinned Arduino-ESP32 2.0.17 / ESP-IDF 4.4.7
// APIs: a non-blocking lwIP socket and lwIP's asynchronous DNS resolver (the
// download socket of ota/http_get.h), esp_ota_ops and esp_partition.
// (esp_http_client is deliberately not used: it links the esp-tls / mbedTLS
// client, ~143 KB, which pushed the qualification image past the 0x140000
// OTA slot. WiFiClient is not used either: as pinned, connect(host) waits
// in WiFiGenericClass::hostByName for up to 16 s + 15 s and in select() for
// its connect timeout, and write() retries select() up to 10 x 1 s; the
// application task could not run MQTT or the Core meanwhile. Acceptance
// F1.)
//
// Compiled only with NG_OTA_EXECUTOR_ESP: the regular firmware (every env
// that keeps the base env's flags, release included; Package 5,
// docs/OTA_RELEASE_ENABLEMENT.md), the qualification environments, or a host
// test over test/idf_shim. Without it (the bench envs remove it) this header
// declares nothing and ota_exec_esp.cpp is empty: no esp_ota_begin / write /
// end / set_boot caller. Linking it does not admit anything by itself: the
// build's executor value (ota/ota_hello.h) decides §4.5.4 step 7.
//
// What each port does (ota/ota_exec.h states the contract):
//   * Download: OtaHttp::Get (ota/http_get.h) over EspSocket: one HTTP/1.1
//     GET of the bound URL, no redirect followed (D-9), cooperative (one
//     non-blocking socket operation per read()), an absolute acquisition
//     deadline for resolve + connect + request + head, a body stall limit,
//     status 200 with exactly Content-Length = the bound size. EspSocket:
//     the name is resolved by dns_gethostbyname_addrtype (IPv4; the
//     resolver hostByName uses, with its mDNS ".local" support), started
//     and polled on the tcpip thread through tcpip_api_call, so a pending
//     lookup is never waited for; the socket is O_NONBLOCK before connect;
//     the connect is polled by a zero-timeout select; send / recv use
//     MSG_DONTWAIT.
//   * Flash::begin: the app partition the record names (subtype AND
//     offset); it must not be the running partition, must be
//     esp_ota_get_next_update_partition(NULL) and must hold `len`. Then
//     esp_ota_begin(.., OTA_WITH_SEQUENTIAL_WRITES, ..): the slot is erased
//     sector by sector as bytes arrive (no multi-second erase in one call).
//     write = esp_ota_write; end = esp_ota_end (it runs esp_image_verify on
//     the written image: D2); abort = esp_ota_abort; read =
//     esp_partition_read of the destination; setBoot =
//     esp_ota_set_boot_partition(destination); otadata = both raw 32-byte
//     entries (esp_partition_read at 0 and 0x1000 of the otadata partition);
//     runningSlot = esp_ota_get_running_partition() as ota_0 / ota_1 at the
//     partitions.csv offsets.
// No API here marks an image valid or invalid or restarts (Post-Boot
// Recovery and the owner do).
#pragma once

#if defined(NG_OTA_EXECUTOR_ESP)

#include "ota/ota_exec.h"

namespace OtaExecEsp {

// The one transfer of this build over the ESP32 ports (static storage).
// `target`: this build's firmware target (NG_FIRMWARE_TARGET).
OtaExec::Transfer& transfer(const char* target);

}  // namespace OtaExecEsp

#endif  // NG_OTA_EXECUTOR_ESP
