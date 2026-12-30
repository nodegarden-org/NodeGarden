// Host shim of the ESP-IDF OTA, partition, lwIP socket and DNS APIs the executor
// adapter (src/ota/ota_exec_esp.cpp) calls: one fake ESP32 with a 4 MiB
// flash holding the partitions.csv layout (otadata 0xE000, ota_0 0x10000,
// ota_1 0x150000), a running partition, and one HTTP artifact server. Every
// fault the executor must survive is a knob here. It is a model of the IDF
// contract as pinned (esp_ota_ops.c of IDF 4.4.7; lwIP 2.1 non-blocking
// sockets and dns.c), not the IDF: what it cannot show (real erase/program
// timing, the real esp_image_verify, the bootloader, TCP and lwIP timing)
// stays a bench item.
//
// Modelled:
//   * esp_ota_begin refuses the running partition (PARTITION_CONFLICT) and
//     with OTA_WITH_SEQUENTIAL_WRITES erases each 4 KiB sector when the
//     first byte of it is written; esp_ota_write refuses a first byte other
//     than 0xE9 (VALIDATE_FAILED); esp_ota_end verifies the written image
//     (structure + appended digest, via OtaImage::measure) and frees the
//     handle; esp_ota_abort frees it.
//   * esp_ota_set_boot_partition verifies the image like esp_ota_end, then
//     B-5: takes the active entry's seq, computes the smallest
//     (dest + 1) % 2 + 2i >= seq, erases the other sector and programs
//     {new, NEW, crc}. Knobs replace that write by nothing, a blank sector,
//     a foreign seq, or report an error after a completed write.
//   * lwIP (test/idf_shim/lwip/): one non-blocking TCP socket to one
//     artifact server that answers a GET with a raw HTTP/1.1 response
//     (status line, headers, body), recording the request; and lwIP's
//     asynchronous resolver. Clock: millis() of the Arduino.h shim found
//     first. Knobs: the lookup answering at once, after a delay, never, or
//     failing; the connect completing after a delay, never, or refused; the
//     socket taking at most N request bytes per send, or none until a time;
//     the response arriving N bytes per gap; status, Content-Length, extra
//     or replaced head; the connection closing or stalling after N body
//     bytes; short reads. Every call that could wait on a real stack is
//     counted in `blocking` (a select with a timeout, a connect on a
//     blocking socket, a send / recv without MSG_DONTWAIT on one).
//   * every flash program is counted per partition, so a test can prove
//     that the running partition and otadata were never written except by
//     set_boot.
//   * Post-boot (docs/OTA_POST_BOOT_RECOVERY.md): the pinned bootloader's
//     boot (bootloaderBoot(), bootloader_utility.c
//     bootloader_utility_get_selected_boot_partition + load_boot_image +
//     set_actual_ota_seq with CONFIG_BOOTLOADER_APP_ROLLBACK_ENABLE, no
//     anti-rollback, no factory app; the same rules as
//     firmware/scripts/otadata.py next_boot): every PENDING_VERIFY entry is
//     rewritten ABORTED; with no selectable entry ota_0 is tried (blank or
//     CRC-bad pair: then {index + 1, VALID} is written into sector 0 after
//     the load); else the active entry's slot, NEW rewritten PENDING_VERIFY;
//     an image that does not load (knob `unbootable`, or a failed
//     structural check) falls back to the lower, then the higher slots,
//     with otadata unchanged. esp_ota_get_state_partition (first CRC-intact
//     sector whose (seq - 1) % 2 is the partition), mark_app_valid /
//     mark_app_invalid (rewrite the ACTIVE entry in place: erase, then
//     program; invalid only if esp_ota_check_rollback_is_possible: the other
//     sector selectable and its slot's image loads) as pinned
//     esp_ota_ops.c. A successful rollback records `restart_requested`
//     instead of restarting. Knobs cut or fail those rewrites.
//   * save() / load(): the flash and the running slot in a file, so a
//     multi-process E2E node "reboots" over the same device.
#pragma once

#include <cstdint>
#include <string>
#include <vector>

#include "esp_ota_ops.h"
#include "esp_partition.h"

namespace IdfShim {

enum class SetBoot : uint8_t {
  Normal,           // B-5 write, ESP_OK
  ErrorNoWrite,     // ESP_FAIL, otadata untouched
  ErrorAfterWrite,  // B-5 write completed, then ESP_FAIL
  OkNoWrite,        // ESP_OK, otadata untouched (a lost write)
  EraseOnly,        // the target sector erased (blank), ESP_FAIL
  ForeignSeq,       // the target sector programmed with another seq, ESP_OK
};

// An in-place rewrite of the active entry (mark valid / mark invalid).
enum class Rewrite : uint8_t {
  Normal,        // erase, program, ESP_OK
  ErrorNoWrite,  // ESP_FAIL, otadata untouched
  OkNoWrite,     // ESP_OK, otadata untouched (a lost write)
  EraseOnly,     // the sector erased (blank), then a cut: ESP_FAIL
  ErrorAfterWrite,  // the rewrite completed, then ESP_FAIL
};

struct Http {
  std::vector<uint8_t> body;
  int status = 200;
  long content_length = -2;  // -2: the body's size; -1: no Content-Length header
  std::string extra_headers;  // appended to the head, each "Name: v\r\n"
  std::string raw_head;       // non-empty: replaces the generated head entirely
  long drop_at = -1;          // after this many body bytes: no more data, still connected (timeout)
  long eof_at = -1;           // after this many body bytes: the peer closes
  int max_chunk = 0;          // > 0: at most this many bytes per read
  bool open_fail = false;     // the connect is refused (ECONNREFUSED)
  enum class Dns : uint8_t { Now, Later, Never, Fail } dns = Dns::Now;
  uint32_t dns_ms = 0;        // Later: the callback this long after the query
  bool dns_no_address = false;  // the callback reports no address
  uint32_t connect_ms = 0;    // the connect completes this long after it started
  bool connect_never = false;
  size_t send_max = 0;        // > 0: a send takes at most this many bytes
  uint32_t send_ms = 0;       // a send takes nothing until this long after connecting
  uint32_t gap_ms = 0;        // > 0: the response arrives gap_bytes per gap_ms ...
  size_t gap_bytes = 1;
  long gap_from = 0;          // ... from this response offset on
  // observations
  int opens = 0, reads = 0, live = 0, lookups = 0, blocking = 0, sends = 0, polls = 0;
  std::string host, request;
  int port = 0;
  std::string response() const;  // the head + body the server sends
  size_t headLen() const;
};

struct Device {
  std::vector<uint8_t> flash;
  int running = 0;  // 0: ota_0, 1: ota_1
  bool begin_fail = false;
  long write_fail_at = -1;  // esp_ota_write fails when it would reach this offset (writes half the call first)
  bool end_fail = false;
  long read_fail_at = -1;   // esp_partition_read of an app slot fails at/after this offset
  bool corrupt_after_end = false;  // flip one image byte after a successful esp_ota_end
  void (*on_app_read)() = nullptr;  // runs after every esp_partition_read of an app slot (a test clock)
  SetBoot set_boot = SetBoot::Normal;
  uint32_t foreign_seq = 77;
  // observations
  int begins = 0, writes = 0, ends = 0, aborts = 0, set_boots = 0;
  bool handle_open = false;
  uint32_t pos = 0;
  int target = -1;  // 0 / 1: the partition begun
  uint64_t programmed[3] = {0, 0, 0};  // bytes programmed: otadata, ota_0, ota_1
  int otadata_writes = 0;
  Http http;
  // Post-boot knobs and observations.
  bool unbootable[2] = {false, false};  // the bootloader cannot load this slot's image
  bool otadata_read_fail = false;       // esp_partition_read of otadata fails (the app's reads only)
  // esp_ota_get_state_partition answers ESP_ERR_NOT_FOUND although an entry
  // exists, as pinned IDF does when its own otadata read fails: > 0 for that
  // many calls, < 0 for every call.
  int state_read_fail = 0;
  Rewrite mark_valid = Rewrite::Normal;
  Rewrite mark_invalid = Rewrite::Normal;
  int mark_valids = 0, mark_invalids = 0, boots = 0;
  bool restart_requested = false;  // a successful mark_invalid_rollback_and_reboot
  bool dirty = false;              // flash changed since the last save()
  // Startup backstop (esp_timer / esp_restart / esp_task_wdt_status).
  int64_t time_us = 0;        // esp_timer_get_time()
  int timer_fault = 0;        // 1: esp_timer_create fails, 2: esp_timer_start_once fails
  bool wdt_enrolled = false;  // esp_task_wdt_status(NULL) answers ESP_OK
  int timer_creates = 0, timer_starts = 0, timer_stops = 0, restarts = 0;
  uint64_t timer_due_us = 0;  // the last esp_timer_start_once timeout
  bool timer_running = false;
  bool timer_fire_on_stop = false;  // an already dispatched callback runs during stop
};

Device& dev();
// The pinned bootloader's next boot over the current flash (header comment):
// rewrites otadata as it does, sets `running` and returns the slot loaded,
// or -1 when no slot loads (the device would not start).
int bootloaderBoot();
// The device (flash, running slot) to / from a file; false on I/O failure.
bool save(const std::string& path);
bool load(const std::string& path);
// A fresh device: flash erased, ota_0 running, otadata sector 0 {1, VALID},
// sector 1 blank (a first USB boot, B-4).
void reset();
void resetNet();  // the socket and the pending lookup only (reset() includes it)
// Raw IDF states: 0 NEW, 1 PENDING_VERIFY, 2 VALID, 3 INVALID, 4 ABORTED.
void setEntry(int sector, uint32_t seq, uint32_t state);
void blankEntry(int sector);
void rawEntry(int sector, uint8_t out[32]);
// The one-shot esp_timer started last fires now (its callback runs, as on the
// esp_timer task); false when none is running.
bool fireTimer();
// 0: otadata, 1: ota_0, 2: ota_1.
const esp_partition_t* part(int i);
uint32_t seqCrc(uint32_t seq);
// Bytes of app slot `slot` (0 / 1).
std::vector<uint8_t> slot(int slot, uint32_t len);

}  // namespace IdfShim
