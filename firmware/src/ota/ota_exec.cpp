// Firmware Execution transfer. See ota_exec.h.
#include "ota/ota_exec.h"

#include <cstring>

#include "ota/codes.h"
#include "ota/journal_state.h"

namespace OtaExec {

using OtaJournal::Record;

namespace {

uint8_t slotIndex(const OtaJournal::PartSlot& s) {
  if (s.subtype == OtaCodes::kSubtypeOta0 && s.offset == OtaJournal::kOta0Offset) return OtaJournal::kRunningOta0;
  if (s.subtype == OtaCodes::kSubtypeOta1 && s.offset == OtaJournal::kOta1Offset) return OtaJournal::kRunningOta1;
  return OtaJournal::kRunningSlotUnknown;
}

template <size_t N>
void label(const uint8_t (&raw)[N], char (&out)[N + 1]) {
  std::memcpy(out, raw, N);
  out[N] = '\0';
}

}  // namespace

Transfer::Transfer(Download& dl, Flash& fl, const char* target)
    : dl_(dl), fl_(fl), target_(target), state_(State::Idle), status_(Status::Idle), failure_(), cmd_(),
      armed_(false), url_(), dl_open_(false), fl_open_(false), bytes_(0), bytes_known_(true), rb_off_(0),
      dest_(), sha_(), check_(), buf_() {}

void Transfer::arm(const uint8_t command_id[8], const char* url, size_t len) {
  cancel();
  armed_ = url != nullptr && len > 0 && len < kUrlCap;
  if (!armed_) return;
  std::memcpy(cmd_, command_id, 8);
  std::memcpy(url_, url, len);
  url_[len] = '\0';
}

bool Transfer::armedFor(const uint8_t command_id[8]) const {
  return armed_ && std::memcmp(cmd_, command_id, 8) == 0;
}

void Transfer::cancel() {
  if (dl_open_) dl_.close();
  if (fl_open_) fl_.abort();
  dl_open_ = fl_open_ = false;
  state_ = State::Idle;
  status_ = Status::Idle;
  std::memset(&failure_, 0, sizeof failure_);
  bytes_ = 0;
  bytes_known_ = true;
  rb_off_ = 0;
}

Status Transfer::fail(uint8_t phase, uint8_t reason, bool known, uint32_t bytes) {
  if (dl_open_) dl_.close();
  if (fl_open_) fl_.abort();  // the partial slot is never selectable: no esp_ota_end, no set_boot
  dl_open_ = fl_open_ = false;
  state_ = State::Done;
  failure_.phase = phase;
  failure_.reason = reason;
  failure_.bytes_known = known;
  failure_.bytes = known ? bytes : 0;
  status_ = Status::Failed;
  return status_;
}

uint8_t Transfer::phase() const {
  return state_ == State::Download || state_ == State::Idle ? OtaCodes::kFailedDownload : OtaCodes::kFailedVerify;
}

bool Transfer::start(const Record& r) {
  cancel();
  if (!armed_ || std::memcmp(cmd_, r.command_id, 8) != 0 || r.phase != OtaCodes::kPhaseAuthorized ||
      r.artifact_size == 0) {
    fail(OtaCodes::kFailedDownload, OtaCodes::kReasonHttpError, true, 0);
    return false;
  }
  dest_ = r.dest_slot;
  // Never the running slot: the adapter refuses it too (and esp_ota_begin
  // itself refuses the running partition).
  const uint8_t dest = slotIndex(dest_), running = fl_.runningSlot();
  if (dest == OtaJournal::kRunningSlotUnknown || running == OtaJournal::kRunningSlotUnknown || dest == running ||
      !fl_.begin(dest_, r.artifact_size)) {
    fail(OtaCodes::kFailedDownload, OtaCodes::kReasonWriteFailed, true, 0);
    return false;
  }
  fl_open_ = true;
  if (!dl_.open(url_, r.artifact_size)) {
    fail(OtaCodes::kFailedDownload, OtaCodes::kReasonHttpError, true, 0);
    return false;
  }
  dl_open_ = true;
  sha_ = OtaProtocol::Sha256();
  state_ = State::Download;
  status_ = Status::Busy;
  return true;
}

Status Transfer::step(const Record& r) {
  switch (state_) {
    case State::Idle: return status_;
    case State::Download: return download(r);
    case State::Readback: return readback(r);
    case State::Done: return status_;
  }
  return status_;
}

// D1 while the bytes arrive: at most kBlock per unit, never past `size`.
Status Transfer::download(const Record& r) {
  const uint32_t size = r.artifact_size;
  const size_t want = size - bytes_ < kBlock ? size - bytes_ : kBlock;
  const int n = dl_.read(buf_, want);
  if (n == kReadPending) return status_;  // nothing arrived this unit
  if (n == kReadClosed) return fail(OtaCodes::kFailedDownload, OtaCodes::kReasonShortBody, true, bytes_);
  if (n < 0 || static_cast<size_t>(n) > want)
    return fail(OtaCodes::kFailedDownload, OtaCodes::kReasonHttpError, true, bytes_);
  if (!fl_.write(buf_, static_cast<size_t>(n))) {
    // The failed call may have written part of this block: exact count unknown.
    bytes_known_ = false;
    return fail(OtaCodes::kFailedDownload, OtaCodes::kReasonWriteFailed, false, 0);
  }
  sha_.update(buf_, static_cast<size_t>(n));
  bytes_ += static_cast<uint32_t>(n);
  if (bytes_ < size) return status_;
  // Exactly `size` bytes received (Content-Length = size, never read past it).
  dl_.close();
  dl_open_ = false;
  uint8_t digest[32];
  sha_.finish(digest);
  if (std::memcmp(digest, r.artifact_sha256, 32) != 0)
    return fail(OtaCodes::kFailedVerify, OtaCodes::kReasonChecksumMismatch, true, size);
  // D2: esp_ota_end() flushes the adapter and verifies the written image.
  fl_open_ = false;
  if (!fl_.end()) return fail(OtaCodes::kFailedVerify, OtaCodes::kReasonImageInvalid, true, size);
  check_.reset(size);
  rb_off_ = 0;
  state_ = State::Readback;
  return status_;
}

// D3-D6 input: the destination read back after D2, one chunk per unit.
Status Transfer::readback(const Record& r) {
  const uint32_t size = r.artifact_size;
  const size_t n = size - rb_off_ < kBlock ? size - rb_off_ : kBlock;
  if (!fl_.read(rb_off_, buf_, n)) return fail(OtaCodes::kFailedVerify, OtaCodes::kReasonReadbackMismatch, true, size);
  check_.feed(buf_, n);
  rb_off_ += static_cast<uint32_t>(n);
  if (rb_off_ < size) return status_;
  return finishChecks(r);
}

// §10.3, in order: D3, D4, D5, D6, D7.
Status Transfer::finishChecks(const Record& r) {
  const uint32_t size = r.artifact_size;
  uint8_t digest[32];
  check_.readback(digest);
  if (!check_.complete() || std::memcmp(digest, r.artifact_sha256, 32) != 0)
    return fail(OtaCodes::kFailedVerify, OtaCodes::kReasonReadbackMismatch, true, size);
  if (check_.policy() != OtaImage::Policy::Ok || check_.length() != size)
    return fail(OtaCodes::kFailedVerify, OtaCodes::kReasonNoncanonicalImage, true, size);
  OtaImage::Fwid2 id;
  char ver[33], build[41];
  label(r.target_version, ver);
  label(r.target_build_hash, build);
  if (!check_.identity(&id) || std::strcmp(id.version, ver) != 0 || std::strcmp(id.build_hash, build) != 0 ||
      target_ == nullptr || std::strcmp(id.target, target_) != 0)
    return fail(OtaCodes::kFailedVerify, OtaCodes::kReasonTargetLabelMismatch, true, size);
  if (!OtaImage::compatibleV1(id))
    return fail(OtaCodes::kFailedVerify, OtaCodes::kReasonIncompatibleTargetProtocol, true, size);
  const uint8_t dest = slotIndex(dest_), running = fl_.runningSlot();
  if (dest_.subtype != r.dest_slot.subtype || dest_.offset != r.dest_slot.offset ||
      dest == OtaJournal::kRunningSlotUnknown || running == OtaJournal::kRunningSlotUnknown || dest == running)
    return fail(OtaCodes::kFailedVerify, OtaCodes::kReasonImageInvalid, true, size);
  state_ = State::Done;
  status_ = Status::Verified;
  return status_;
}

}  // namespace OtaExec
