// Candidate image checks D3-D6 (§10.3, Firmware Execution): one streaming
// pass over the bytes READ BACK from the destination slot after
// esp_ota_end() (D2), fed in order from offset 0, that yields
//
//   D3  the SHA-256 over [0, size) (the caller compares it with the bound
//       artifact_sha256: readback_mismatch);
//   D4  the verdict of the F1-A1 candidate policy (firmware/scripts/fwimage.py
//       inspect_app_image, ported rule for rule) and the canonical length L,
//       which must equal `size` (noncanonical_image);
//   D5  the one `NGFWID2|` record (D-8): exactly one marker in [0, size) and
//       its parsed fields (the caller compares version, build hash and target
//       with the bound target_version / target_build_hash / firmware_target:
//       target_label_mismatch);
//   D6  the record's declared sets and deferred-validation flag (the caller
//       requires session, ota, jr and jw to contain 1 and dv = 1:
//       incompatible_target_protocol).
//
// Contract: docs/OTA_F1_B0_GENERATION_JOURNAL_ARCHITECTURE.md §10.3
// ("Canonical length L and image policy", "Checks before selection", the
// NGFWID2 grammar), §4.2.3 (version_label, build_label, target, ver,
// ver_set), D-8. Order of evaluation is the caller's (D3, D4, D5, D6); this
// class only computes every verdict, so a later check never hides an
// earlier one.
//
// The rules of D4, each as fwimage.py names it (BOOTLOADER / IDF-API /
// POLICY): magic 0xE9; chip id ESP32; 1..16 segments; hash_appended = 1;
// per segment a length that is a multiple of 4 and below 16 MiB; a mapped
// segment (IROM/DROM) whose image offset equals its load address modulo the
// 64 KiB MMU page; no non-loaded segment (unmapped, below 0x10000000); every
// loaded segment in a region verify_load_addresses() accepts (bootloader
// stack test excluded, as in fwimage.py); segment 0 in mapped DROM and long
// enough for esp_app_desc_t, starting with ESP_APP_DESC_MAGIC_WORD; the
// checksum byte (0xEF xor every segment byte) at the 16-byte padded end; the
// appended SHA-256 over [0, end) equal to the stored digest; and nothing
// after the digest (L = end + 32 = size). A short stream is `Truncated`.
//
// NGFWID2 (exact grammar, D-8):
//   NGFWID2|<version>|<build_hash>|target=<t>|session=<set>|ota=<set>|jr=<set>|jw=<set>|dv=<0|1>|\0
// <version> is a version_label, <build_hash> a build_label, <t> a target,
// each <set> 1..4 distinct ascending decimal `ver` values (1..255, no
// leading zero), comma separated. Anything else (another order, a missing
// or extra field, a bad value, no terminating NUL within the record bound)
// is malformed. The record is a claim about the bytes it sits in, not an
// attestation (§10.3).
//
// Pure: no platform, no allocation; ~0.6 KiB of state (two SHA-256 contexts
// and the captured record). Keep an instance in static storage.
#pragma once

#include <cstddef>
#include <cstdint>

#include "ota/sha256.h"

namespace OtaImage {

enum class Policy : uint8_t {
  Ok,
  Magic,          // not 0xE9
  Chip,           // chip id not ESP32
  Segments,       // 0 or more than 16 segments
  NoHash,         // hash_appended != 1
  SegmentLength,  // a length not a multiple of 4, or >= 16 MiB
  MmuAlignment,   // a mapped segment's offset != load address modulo 64 KiB
  NonLoaded,      // a non-loaded (padding/reserved) segment
  LoadAddress,    // a loaded segment outside the loadable regions
  NotDrom,        // segment 0 not in mapped DROM
  NoAppDesc,      // segment 0 too short, or no esp_app_desc_t magic
  Checksum,       // the checksum byte differs
  Digest,         // the appended SHA-256 differs
  Truncated,      // the stream ended inside the image
  Trailing,       // bytes after the digest (L < size)
};

const size_t kFwid2Max = 256;  // the captured record, NUL included

struct Fwid2 {
  char version[33];
  char build_hash[41];
  char target[17];
  // bit v set: `ver` v (1..7) is in the set; higher values are recorded in
  // `high` (a set containing any value above 7 is still well formed).
  uint8_t session, ota, jr, jw;
  bool high;
  uint8_t dv;  // 0 or 1
};

class CandidateCheck {
 public:
  CandidateCheck() { reset(0); }
  // A new pass over an image of `size` bytes.
  void reset(uint32_t size);
  // The next bytes, in order. Bytes beyond `size` are ignored (the caller
  // never reads past the artifact).
  void feed(const uint8_t* p, size_t n);

  bool complete() const { return fed_ == size_; }
  uint32_t fed() const { return fed_; }
  // D3: SHA-256 of the `size` bytes fed. Only after complete().
  void readback(uint8_t out[32]) const;
  // D4: the policy verdict over the whole stream (Truncated before complete()).
  Policy policy() const;
  uint32_t length() const { return policy() == Policy::Ok ? size_ : 0; }
  // D5/D6 input: the number of `NGFWID2|` markers (saturating at 255) and the
  // parsed record of the first; false unless exactly one well-formed record.
  uint8_t markers() const { return markers_; }
  bool identity(Fwid2* out) const;

 private:
  enum class St : uint8_t { Header, SegHeader, SegData, Pad, Digest, Tail, Failed };
  void byte(uint8_t b);
  void fail(Policy p);
  void scan(uint8_t b);
  void segmentHeader();

  uint32_t size_, fed_;
  OtaProtocol::Sha256 all_;    // [0, fed)
  OtaProtocol::Sha256 image_;  // [0, end) once the end is known
  St st_;
  Policy verdict_;
  uint8_t hdr_[24];
  uint8_t seg_[8];
  uint8_t digest_[32];
  uint8_t computed_[32];
  uint32_t pos_;        // offset of the next byte
  uint32_t need_;       // bytes left in the current field
  uint8_t count_;       // segments in the header
  uint8_t index_;       // current segment
  uint8_t checksum_;
  uint32_t seg_off_;    // data offset of the current segment
  uint32_t seg_len_;
  uint32_t end_;        // padded end (checksum byte at end_ - 1)
  uint8_t desc_[4];     // first word of segment 0
  // NGFWID2 scan.
  uint8_t match_;       // bytes of the marker matched so far
  uint8_t markers_;
  bool capturing_;
  size_t rec_len_;
  char rec_[kFwid2Max];
};

// D6: every set contains 1 and dv = 1.
bool compatibleV1(const Fwid2& f);

const char* policyName(Policy p);

}  // namespace OtaImage
