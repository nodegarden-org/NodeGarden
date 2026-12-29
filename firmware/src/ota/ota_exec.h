// Firmware Execution (functional package 3): the executor's ports and the
// bounded transfer that takes an AUTHORIZED transaction to verified bytes in
// the destination slot. The journal transitions around it (T04, T05, T06,
// T07, §5.4) are the OtaCore::Core's; this file decides no phase, writes no
// record and never selects a boot partition itself.
//
// Contract: docs/OTA_F1_B0_GENERATION_JOURNAL_ARCHITECTURE.md §8.1 T02
// ("esp_ota_begin within start_within_s"), T04/T05, §8.2 (persistence
// before each irreversible step; timers), §10.3 D1-D7, §4.5.7 (`failed`
// bytes: exact when known, omitted when unknown; full size for verify),
// §4.2.3 failed_phase / failed_reason, D-9 (trusted LAN, http only, bounded
// URL, no redirects), §0.5 invariants 1 and 2 (only the bound canonical
// artifact; only the inactive slot; authorization durable before erase,
// verified bytes before selection).
//
// Ports (the ESP32 adapter is ota/ota_exec_esp.cpp, qualification builds
// only; host tests bind fakes or that adapter over an IDF shim):
//   * Download: one HTTP GET of the bound URL, cooperative. open() only
//     checks and records the request (no I/O); each read() does one
//     non-blocking unit and returns > 0 body bytes, kReadPending (no body
//     byte this unit: connecting, sending, receiving the head, or nothing
//     arrived yet), kReadClosed (the peer closed before the bound size:
//     short_body) or kReadFailed (refused, malformed or non-200 head, an
//     acquisition or stall timeout: http_error). It hands out body bytes
//     only after a status 200 head with Content-Length equal to the bound
//     size, and never follows a redirect.
//   * Flash: the destination slot through esp_ota_* and the raw otadata.
//     begin() checks the partition the record names (subtype and offset)
//     is an app partition that is not running and is the next update
//     partition, and that `len` fits it, before esp_ota_begin (which erases
//     incrementally: OTA_WITH_SEQUENTIAL_WRITES). end() is esp_ota_end (D2:
//     it verifies the image the adapter wrote). read() reads the
//     destination back; setBoot() is esp_ota_set_boot_partition of the
//     destination; otadata() re-reads both raw entries; runningSlot() is
//     the slot executing now (D7).
//
// Transfer: one bounded unit of work per step() (one non-blocking download
// unit and, when it yields bytes, their write of at most kBlock; or one
// readback chunk), so the application task keeps pumping MQTT between units
// and no step waits for the network. No task, queue, lock or allocation.
// States:
//   Idle -> (start) Download -> (size bytes, D1, D2) Readback -> (D3-D7)
//   Verified. Any failure aborts the slot write (esp_ota_abort), closes the
//   download and reports Failed with the contract's phase, reason and bytes;
//   the running firmware is never touched. A Verified transfer is the only
//   input from which the Core may write T04.
#pragma once

#include <cstddef>
#include <cstdint>

#include "ota/candidate_image.h"
#include "ota/journal_authorize.h"
#include "ota/journal_record.h"
#include "ota/sha256.h"

namespace OtaExec {

const size_t kBlock = 1024;    // download / readback unit (bounded buffer)
const size_t kUrlCap = 164;    // §4.2.3 url: at most 163 bytes

// Download::read() results besides a byte count.
const int kReadPending = 0;    // no body byte this unit; call again
const int kReadClosed = -1;    // the peer closed before the bound size
const int kReadFailed = -2;    // anything else: refused, malformed, timed out

class Download {
 public:
  virtual bool open(const char* url, uint32_t expected_len) = 0;
  virtual int read(uint8_t* buf, size_t cap) = 0;
  virtual void close() = 0;

 protected:
  ~Download() {}
};

class Flash {
 public:
  virtual bool begin(const OtaJournal::PartSlot& dest, uint32_t len) = 0;
  virtual bool write(const uint8_t* data, size_t n) = 0;
  virtual bool end() = 0;
  virtual void abort() = 0;
  virtual bool read(uint32_t offset, uint8_t* buf, size_t n) = 0;
  virtual bool setBoot() = 0;
  virtual void otadata(OtaJournal::OtadataEvidence* out) = 0;
  virtual uint8_t runningSlot() = 0;  // OtaJournal::kRunningOta0 / kRunningOta1 / kRunningSlotUnknown

 protected:
  ~Flash() {}
};

enum class Status : uint8_t {
  Idle,       // nothing started
  Busy,       // a unit was done; call step() again
  Failed,     // see failure(); the slot write is aborted
  Verified,   // D1-D7 passed; the bytes in the slot are the bound artifact
};

struct Failure {
  uint8_t phase;   // OtaCodes::FailedPhase (download / verify)
  uint8_t reason;  // OtaCodes::FailedReason
  bool bytes_known;
  uint32_t bytes;
};

class Transfer {
 public:
  // `target`: this build's firmware target (NUL-terminated; the bound
  // firmware_target equals it, §4.5.4 step 7).
  Transfer(Download& dl, Flash& fl, const char* target);
  Transfer(const Transfer&) = delete;
  Transfer& operator=(const Transfer&) = delete;

  // The URL of a DURABLE T01 of this boot, kept in RAM for its transaction
  // (the record holds no URL; a reboot ends the transaction by R-A2).
  void arm(const uint8_t command_id[8], const char* url, size_t len);
  bool armedFor(const uint8_t command_id[8]) const;

  // Begin the destination write and the download for `r` (AUTHORIZED, the
  // armed command). False with failure() set; nothing is left open.
  bool start(const OtaJournal::Record& r);
  // One bounded unit of the started transfer for `r`.
  Status step(const OtaJournal::Record& r);
  // Abort whatever is open (esp_ota_abort, close) and forget the transfer.
  void cancel();

  // The Core's own access for the switch (T04 re-read, set_boot, T06 re-read).
  Flash& flash() { return fl_; }
  Status status() const { return status_; }
  bool started() const { return status_ != Status::Idle; }
  bool downloading() const { return state_ == State::Download; }
  const Failure& failure() const { return failure_; }
  // §5.4 / progress: phase download while bytes arrive, verify afterwards;
  // bytes written to the destination so far and whether that is exact.
  uint8_t phase() const;
  uint32_t bytes() const { return bytes_; }
  bool bytesKnown() const { return bytes_known_; }

 private:
  enum class State : uint8_t { Idle, Download, Readback, Done };
  Status fail(uint8_t phase, uint8_t reason, bool known, uint32_t bytes);
  Status download(const OtaJournal::Record& r);
  Status readback(const OtaJournal::Record& r);
  Status finishChecks(const OtaJournal::Record& r);

  Download& dl_;
  Flash& fl_;
  const char* target_;
  State state_;
  Status status_;
  Failure failure_;
  uint8_t cmd_[8];
  bool armed_;
  char url_[kUrlCap];
  bool dl_open_, fl_open_;
  uint32_t bytes_;
  bool bytes_known_;
  uint32_t rb_off_;
  OtaJournal::PartSlot dest_;
  OtaProtocol::Sha256 sha_;
  OtaImage::CandidateCheck check_;
  uint8_t buf_[kBlock];
};

}  // namespace OtaExec
